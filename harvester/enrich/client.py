from __future__ import annotations

import json
import logging
import re
import threading
import time
import unicodedata
from collections.abc import Callable
from typing import Any

import httpx
from pydantic import ValidationError

from harvester.access import strip_notices
from harvester.config import ProfileConfig, T2GateItem
from harvester.enrich.prompts import (
    PROMPT_VERSION,
    bounded_article_body,
    build_system_prompt,
    build_user_message,
)
from harvester.enrich.schemas import EnrichmentResult
from harvester.enrich.t1_floor import t1_floor
from harvester.enrich.t2_figures import check_figures
from harvester.taste import resolve_taste_match

log = logging.getLogger(__name__)

_REQUEST_TIMEOUT = 120.0
_PROBE_TIMEOUT = 60.0  # a one-token reply, which may queue behind the other slots
_RETRY_WAIT = 2.0


class ServerError(RuntimeError):
    """A call failed because of the server, not the model's reply: unreachable, timed out or 5xx."""


def _is_server_error(exc: Exception) -> bool:
    if isinstance(exc, httpx.HTTPStatusError):
        return exc.response.status_code >= 500
    return isinstance(exc, httpx.TransportError)


# Follow-up turn for the llamacpp retry (the model's bad output is the preceding
# assistant turn).
_RETRY_FEEDBACK = (
    "Your JSON was invalid: {error}\n\n"
    "Output ONLY the corrected JSON object. No markdown, no explanation."
)

_BRIEFING_SYSTEM = (
    "You are writing a short morning news briefing for one reader who already has a full "
    "dashboard — this is just the highlight reel, sent as a Discord message. You'll be given "
    "today's stories grouped by editorial tier: CRITICAL (top priority), NOTABLE, and "
    "BACKGROUND (included for context/breadth, not necessarily important). "
    "Write 3-6 short paragraphs of plain prose. Stay under 350 words. "
    "No markdown headers or emoji; a couple of plain bullet points are fine if useful. "
    "Base this ONLY on the summaries provided — do not add details, context, or claims that "
    "aren't in them.\n\n"
    "You are an editor, not an aggregator — these rules exist because a plain concatenation "
    "of the input reads like a wire feed, not a briefing:\n"
    "1. DEDUPLICATE: each real-world SITUATION appears in exactly ONE paragraph, told completely, "
    "and never mentioned again after that paragraph ends. Multiple input items about the same "
    "unfolding situation (a strike, the retaliation it provoked, the market reaction to it, a "
    "third country's response) are ONE story, not several — merge everything about it into that "
    "single paragraph, in chronological or causal order, then move on for good. Before writing "
    "each new paragraph, check: does this repeat or continue a situation I already covered? If "
    "yes, that content belongs back in the earlier paragraph, not here. WRONG (repeats itself): "
    "'Para 2: The US and Saudi Arabia struck Iran-backed militias in Iraq, raising fears of a "
    "wider war.' ... 'Para 4: Iran responded to the US-Saudi strikes in Iraq by launching "
    "missiles, further escalating the conflict.' RIGHT (one paragraph, whole arc, told once): "
    "'The US and Saudi Arabia struck Iran-backed militias in Iraq; Iran responded by launching "
    "missiles at a US base in Jordan, its first such attack since strikes were paused — the "
    "exchange raises fears of a wider regional war.'\n"
    "2. LEAD WITH THE LEDE: open with the single most important story in 1-2 sentences, before "
    "any grouping. Never open with a throat-clearing line like 'The day started with...' or "
    "'A series of events...' — name the biggest story immediately.\n"
    "3. ONE THEME PER PARAGRAPH: every paragraph covers one theme (e.g. a specific conflict, "
    "markets, a natural disaster, technology). A natural disaster and a geopolitical conflict "
    "are always different themes, even if adjacent in your source list — put them in separate "
    "paragraphs. A story that doesn't fit the paragraph's current theme starts a NEW paragraph; "
    "it does not get bridged into the current one with a transition word.\n"
    "4. NO CRUTCH TRANSITIONS: never write 'meanwhile,' 'separately,' 'in other news,' "
    "'notably,' or 'in a separate development.' If you reach for one of these, the two stories "
    "are in the wrong paragraph — move one of them instead of bridging them. Before your final "
    "answer, reread your own draft and delete/rewrite any sentence containing one of these "
    "words — this check is mandatory, not optional.\n"
    "5. PROPORTION TO SIGNIFICANCE: word count tracks real-world importance, not how much "
    "source material or how many outlets covered it. A heavily-reported minor story does not "
    "outrank a major story with a thinner writeup. A non-event (an alert that didn't pan out, a "
    "warning that produced nothing) gets a clause, not a sentence.\n"
    "6. ORDER BY GRAVITY WITHIN A PARAGRAPH: inside each paragraph, sequence stories from most "
    "to least serious. Never place a violent or tragic story immediately after something "
    "lighthearted or commercial.\n"
    "7. STAKES FOR THE TOP STORIES: for the 2-3 biggest stories, add a short clause on "
    "consequence or what to watch next — facts without stakes are a wire feed, not a briefing.\n\n"
    "If a story is tagged '[reader has watched/rated/on watchlist this on Letterboxd/Trakt]', "
    "briefly note that personal connection in passing. If given the reader's ongoing interests "
    "(soccer, US politics, economy, AI, films/TV, basketball), a story that touches one earns "
    "modest extra prominence and a brief why-you-care note — integrated into its natural "
    "paragraph, never split into its own section. If given yesterday's top stories and one "
    "continues today, frame it as ongoing ('Rescue operations continued after yesterday's "
    "quake...') instead of re-introducing it as new."
)

_STOPWORDS = frozenset({
    "the", "a", "an", "and", "or", "in", "on", "at", "to", "for", "of", "with",
    "by", "from", "is", "was", "are", "were", "has", "have", "had", "this", "that",
    "it", "its", "be", "been", "but", "not", "as", "up", "do", "did", "will",
    "would", "could", "should", "may", "might", "can", "than", "then", "into",
    "over", "out", "after", "before", "about", "all", "also", "new", "more",
    "one", "two", "three", "said", "says", "say", "get", "got", "set", "use",
    "used", "via", "per", "both", "who", "what", "when", "where", "how", "which",
})


def _content_tokens(text: str) -> set[str]:
    return {w for w in re.findall(r'\b[a-z]{3,}\b', text.lower()) if w not in _STOPWORDS}


def _is_on_topic(summary: str, title: str, text: str) -> bool:
    """Return False if the summary shares no meaningful tokens with the article."""
    article_tokens = _content_tokens(title + " " + text[:500])
    if len(article_tokens) < 5:
        return True  # too sparse to judge reliably
    return bool(article_tokens & _content_tokens(summary))


_T2_GATE_SYSTEM = (
    "You check whether one news story deserves the NOTABLE tier. It does only if the article "
    "reports that something happened that meets exactly one item of the list below.\n\n"
    "Items:\n{items}\n\n"
    "Opinion, analysis, previews, forecasts, statements, plans, proposals, warnings, explainers "
    "and profiles do not qualify: answer none. If you are unsure, answer none.\n\n"
    "Some items ask for figures. Copy each figure exactly as the article states it (a number, or "
    "the word asked for), or use null if the article does not give it. Never calculate, convert "
    "or estimate a figure; the thresholds are applied afterwards by other code.\n\n"
    'Reply with JSON only: {{"criterion": "<item id, or none>", "evidence_quote": "<one sentence '
    'copied word for word from the article that shows the event happened; empty if none>", '
    '"figures": {{"<figure name>": <value or null>, ...}}}}'
)


def _parse_gate_reply(reply: str) -> dict[str, Any]:
    """The first JSON object in a second-pass reply. Text after it (a second object, a note) is
    ignored; no object, or one that is not valid JSON, raises ValueError."""
    start = reply.find("{")
    if start < 0:
        raise ValueError("no JSON object in the second-pass reply")
    data, _ = json.JSONDecoder().raw_decode(reply[start:])
    if not isinstance(data, dict):
        raise ValueError("the second-pass reply is not a JSON object")
    return data


def _gate_items_text(gate: list[T2GateItem]) -> str:
    lines = []
    for item in gate:
        line = f"- {item.id}: {item.text}"
        if item.figures:
            line += "\n    figures to return: " + "; ".join(f"{name} = {desc}" for name, desc in item.figures.items())
        lines.append(line)
    return "\n".join(lines)


_FFFD = "\ufffd"
_QUOTE_WORD_MATCH = 0.85  # share of the quote's words that must appear in one article sentence
_QUOTE_MIN_WORDS = 4


def _normalize_for_match(text: str) -> str:
    """Normalize text so a quote the model copied from the article still matches despite
    typographic differences: Unicode (NFKC) form, curly quotes, dash variants, case and
    whitespace. U+FFFD replacement characters (mojibake in scraped text) are kept as markers
    so _quote_in_article can treat them as wildcards."""
    text = unicodedata.normalize("NFKC", text)
    text = re.sub(r"[\u2018\u2019\u201a\u201b\u02bc`\u00b4]", "'", text)
    text = re.sub(r"[\u201c\u201d\u201e\u201f]", '"', text)
    text = re.sub(r"[\u2010-\u2015\u2212]", "-", text)
    return " ".join(text.lower().split())


def _words(text: str) -> list[str]:
    """Words of a normalized string. Apostrophes are dropped (so "huang's" and a mojibaked
    "huang<U+FFFD>s" both reduce to a form that matches); every other punctuation splits."""
    return re.findall(rf"[\w{_FFFD}]+", _normalize_for_match(text).replace("'", ""))


def _word_matches(quote_word: str, article_word: str) -> bool:
    """Equal words, where a run of U+FFFD in either one stands for up to three characters
    (a UTF-8 character can decode to several replacement characters)."""
    if quote_word == article_word:
        return True
    if _FFFD not in quote_word and _FFFD not in article_word:
        return False

    def pattern(word: str) -> str:
        return "".join(r"\w{0,3}" if part.startswith(_FFFD) else re.escape(part)
                       for part in re.findall(rf"{_FFFD}+|[^{_FFFD}]+", word))

    return bool(re.fullmatch(pattern(article_word), quote_word) or re.fullmatch(pattern(quote_word), article_word))


def _gate_verdict(data: dict[str, Any], by_id: dict[str, T2GateItem], source_text: str) -> tuple[str, str, str, str | None]:
    """(result, criterion, quote, figures detail) for one parsed second-pass reply."""
    criterion = str(data.get("criterion", "none")).strip()
    quote = str(data.get("evidence_quote", "")).strip()
    if criterion not in by_id:
        return "demoted_no_item", criterion, quote, None
    if len(quote) < 15 or not _quote_in_article(quote, source_text):
        return "demoted_bad_quote", criterion, quote, None
    passes, detail = check_figures(by_id[criterion], data.get("figures"), quote)
    return ("kept" if passes else "demoted_figures"), criterion, quote, detail


def _reroute_feedback(item: T2GateItem, data: dict[str, Any], by_id: dict[str, T2GateItem]) -> str | None:
    """If the model put a story in an item's deliberate "belongs elsewhere" kind (params.reroute_kind),
    the feedback that sends it to the item named in params.reroute_to; otherwise None."""
    kind, target = item.params.get("reroute_kind"), item.params.get("reroute_to")
    figures = data.get("figures")
    given = str(figures.get("event_kind", "")).strip().lower() if isinstance(figures, dict) else ""
    if not kind or given != kind or target not in by_id:
        return None
    hint = item.params.get("reroute_hint", f"This belongs to item {target}.")
    return f'{hint} If it does not fit item {target} either, answer with criterion "none". Reply with JSON only.'


def _wrong_kind(item: T2GateItem, detail: str | None) -> bool:
    """True when a kind_min item failed because the model picked the wrong event kind (or gave the
    kind but no amount), which a second look can fix. A missing or low amount for the right kind
    is a real failure."""
    if item.rule != "kind_min" or not detail:
        return False
    return detail.startswith("event kind") or detail == "amount missing"


def _wrong_kind_feedback(item: T2GateItem, criterion: str, detail: str | None) -> str:
    return (
        f"Your answer for item {criterion} does not fit: {detail}. Look at the article again. "
        f"The kinds this item accepts are: {', '.join(_item_kinds(item))}. If one of them describes "
        "what the article reports, answer again with that kind and the figures the article states. "
        'If none does, answer with criterion "none". Reply with JSON only.'
    )


def _item_kinds(item: T2GateItem) -> list[str]:
    kinds = list(item.params.get("free_kinds", []))
    if item.params.get("numeric_kind"):
        kinds.append(item.params["numeric_kind"])
    return kinds


def _quote_in_article(quote: str, article_text: str) -> bool:
    """True if the model's evidence quote really comes from the article.

    Exact match after normalization passes. Otherwise the quote passes when at least 85% of
    its words appear in a single article sentence: models drop a comma or a word when they
    copy, and scraped text contains replacement characters. A quote about something the
    article never says shares far fewer words with any one sentence."""
    if _normalize_for_match(quote) in _normalize_for_match(article_text):
        return True
    quote_words = _words(quote)
    if len(quote_words) < _QUOTE_MIN_WORDS:
        return False
    for sentence in re.split(r"(?<=[.!?])\s+|\n+", article_text):
        sentence_words = set(_words(sentence))
        if not sentence_words:
            continue
        hits = sum(1 for qw in quote_words if any(_word_matches(qw, sw) for sw in sentence_words))
        if hits / len(quote_words) >= _QUOTE_WORD_MATCH:
            return True
    return False


class EnrichmentClient:
    def __init__(self, cfg: ProfileConfig) -> None:
        self._cfg = cfg
        self._system_prompt = build_system_prompt(cfg)
        # llama-server OpenAI-compatible chat endpoint (base_url keeps its /v1).
        self._chat_url = cfg.llm.base_url.rstrip("/") + "/chat/completions"
        # Retry outcome counters (enrichment runs on a thread pool when concurrency > 1).
        self._retry_lock = threading.Lock()
        self._retry_attempts = 0
        self._retry_recovered = 0
        # Set once check_server() finds the server gone. Later calls then fail at once.
        self.server_down = threading.Event()

    def check_server(self) -> bool:
        """True if the server still answers. A hung server still lists its models, so
        health_check() is not enough here: this also asks for a one-token reply."""
        if not self.server_down.is_set() and not self._replies():
            self.server_down.set()
        return not self.server_down.is_set()

    def _replies(self) -> bool:
        if not self.health_check():
            return False
        # Two tries, so one dropped connection can't end the day's run. A time-out
        # gets only one: waiting again would just repeat it.
        for attempt in range(2):
            try:
                httpx.post(
                    self._chat_url,
                    json={
                        "model": self._cfg.llm.model,
                        "messages": [{"role": "user", "content": "ok"}],
                        "max_tokens": 1,
                        "chat_template_kwargs": {"enable_thinking": False},
                    },
                    timeout=_PROBE_TIMEOUT,
                ).raise_for_status()
                return True
            except httpx.TimeoutException:
                return False
            except httpx.HTTPError as exc:
                if not _is_server_error(exc):
                    return True
            if attempt == 0:
                time.sleep(_RETRY_WAIT)
        return False

    def health_check(self, timeout: float = 5.0) -> bool:
        """Quick, cheap probe of the backend before committing to a full
        enrichment run. Without this, an unreachable backend (llama-server
        crashed, not yet restarted) is only discovered per-article — 3 retries
        x every article in the batch, turning a dead backend into a 30-60
        minute run that enriches nothing instead of an immediate, actionable
        failure. Real incident: llama-server crashed and stayed down across
        two separate scheduled runs (2026-07-24 23:38 through 2026-07-25
        16:15+) before anyone noticed, burning ~800 failed enrichment
        attempts total."""
        url = self._chat_url.rsplit("/chat/completions", 1)[0] + "/models"
        try:
            resp = httpx.get(url, timeout=timeout)
            return resp.status_code < 500
        except httpx.HTTPError:
            return False

    def summarize_briefing(
        self,
        stories: list[dict[str, Any]],
        *,
        previous_headlines: list[str] | None = None,
    ) -> str:
        """Free-text narrative summary of today's top stories for the Discord
        morning briefing (Task 4.1) — a different shape of call than enrich():
        no JSON schema, no per-article validation/repair, just prose. Reuses
        the same chat plumbing (and the same model/generation
        config) as enrichment, just with an overridden system prompt.

        `stories` should already be capped by the caller (see
        stages/briefing.py's `_select_briefing_stories`) — this doesn't itself
        limit how many are sent to the model. `previous_headlines` (see
        stages/briefing.py's `_yesterdays_top_headlines`) lets the model frame a
        still-developing story as ongoing instead of re-introducing it as
        new — no separate storage needed, since T1/T2 titles are already
        persisted and queryable by date.
        """
        tier_label = {"T1": "CRITICAL", "T2": "NOTABLE", "T3": "BACKGROUND"}
        lines = []
        for s in stories:
            label = tier_label.get(s.get("tier", ""), s.get("tier", ""))
            summary = (s.get("enrich_summary") or "").strip()
            line = f"[{label}] {s.get('title', '')} ({s.get('feed_name', '')})"
            niches = s.get("niches") or []
            if niches:
                line += f" [touches reader interest: {', '.join(niches)}]"
            taste = s.get("taste_match")
            if taste:
                line += f" [reader has {taste['status']} this on {taste['source'].capitalize()}]"
            if summary:
                line += f" — {summary}"
            lines.append(line)
        user_msg = "Today's stories:\n\n" + "\n".join(lines)
        if previous_headlines:
            user_msg += "\n\nYesterday's top stories were:\n" + "\n".join(f"- {h}" for h in previous_headlines)

        return self._call_llamacpp(user_msg, override_system=_BRIEFING_SYSTEM).strip()

    def enrich(
        self,
        article: dict[str, Any],
        cfg: ProfileConfig,
        taste_candidates: list[dict[str, Any]] | None = None,
    ) -> dict[str, Any]:
        # Both passes and their checks read the text without player and consent notices.
        if article.get("extracted_text"):
            article = {**article, "extracted_text": strip_notices(article["extracted_text"])}
        raw = self._enrich_llamacpp(article, cfg, taste_candidates)
        result = _parse_and_validate(raw, article)
        storage = result.to_storage_dict(
            model=cfg.llm.model,
            prompt_version=PROMPT_VERSION,
            raw_response=raw,
        )
        # Drop any niche name the model returned that isn't one of this
        # profile's actually-configured niches (schemas.py validates niches
        # as free-text since it has no access to cfg) — a hallucinated or
        # stale niche name should never reach the DB.
        storage["niches"] = [n for n in storage.get("niches", []) if n in cfg.niches]
        # Resolve the LLM's echoed title back to the richer taste-profile
        # record (type/status/rating/source) it can't know on its own —
        # same reasoning as the niches filter above: only trust what the
        # model returns against ground truth we already have, never store
        # an unresolvable/hallucinated title.
        storage["taste_match"] = (
            resolve_taste_match(storage["taste_match"], taste_candidates or [])
            if storage.get("taste_match")
            else None
        )
        self._check_t2(article, cfg, storage)
        return storage

    def _check_t2(self, article: dict[str, Any], cfg: ProfileConfig, storage: dict[str, Any]) -> None:
        """Second pass for stories the first pass marked T2 (profiles with a tiers.T2_gate list).

        The 8B model over-promotes T2 and its stated rationale often contradicts the tier, so
        a first-pass T2 stays T2 only if a second, closed-choice call names one list item AND
        quotes a sentence that really appears in the article. No item, or a quote that is not
        in the text (a made-up justification), demotes the story to T3. A failed call or
        unparseable reply keeps T2, so a backend hiccup never costs a real T2. The outcome
        goes in storage["_t2_gate"] (not persisted; used by logging and the benchmark)."""
        gate = cfg.tiers.T2_gate
        if storage.get("tier") != "T2" or not gate or not cfg.tiers.T2_gate_enabled:
            return
        text = article.get("extracted_text") or article.get("summary") or ""
        text = text[: cfg.llm.max_article_tokens * 4]
        title = article.get("title", "")
        by_id = {item.id: item for item in gate}
        system = _T2_GATE_SYSTEM.format(items=_gate_items_text(gate))
        info: dict[str, Any] = {"first_pass": "T2", "criterion": None, "quote": None, "result": "error"}
        source = f"{title}\n{text}"
        criterion = "none"
        try:
            user_msg = f"Title: {title}\n\n{text}"
            data = self._gate_reply(user_msg, system, article.get("id", "?"))
            result, criterion, quote, detail = _gate_verdict(data, by_id, source)
            feedback = None
            if result == "demoted_figures":
                # An item can send a story to another item (a disease outbreak is not a disaster); or
                # the model picked the right item but the wrong event kind (a plant shutdown answered
                # as "breach"). Either way it looks again once, then the second answer is judged.
                feedback = _reroute_feedback(by_id[criterion], data, by_id)
                if feedback is None and _wrong_kind(by_id[criterion], detail):
                    feedback = _wrong_kind_feedback(by_id[criterion], criterion, detail)
            if feedback:
                info["repicked"] = {"criterion": criterion, "detail": detail}
                try:
                    again = self._gate_followup(user_msg, system, data, feedback)
                    result, criterion, quote, detail = _gate_verdict(again, by_id, source)
                    data = again
                except (RuntimeError, ValueError, TypeError, AttributeError) as exc:
                    log.warning("t2_gate_repick_failed id=%s error=%s - keeping the first verdict", article.get("id", "?"), exc)
            info["criterion"], info["quote"], info["result"] = criterion, quote, result
            if result in ("kept", "demoted_figures"):
                info["figures"] = data.get("figures")
                info["figures_detail"] = detail
        except (RuntimeError, ValueError, TypeError, AttributeError) as exc:
            log.warning("t2_gate_error id=%s error=%s - keeping T2", article.get("id", "?"), exc)
            info["result"] = "error"
        if info["result"].startswith("demoted"):
            floor = t1_floor(storage.get("tier_rationale", ""), source)
            if floor:
                # The first pass argued a T1-level fact: never demote below T2.
                info["t1_floor"] = floor
                info["demoted_result"] = info["result"]
                info["result"] = "kept_t1_floor"
        if info["result"].startswith("demoted"):
            why = {
                "demoted_no_item": "no T2 criterion applies",
                "demoted_bad_quote": "the evidence quote is not in the article",
                "demoted_figures": f"{criterion}: {info.get('figures_detail')}",
            }[info["result"]]
            storage["tier"] = "T3"
            storage["tier_rationale"] = f"T2 not confirmed ({why}). {storage.get('tier_rationale', '')}"[:500]
        storage["_t2_gate"] = info

    def _gate_followup(self, user_msg: str, system: str, data: dict[str, Any], feedback: str) -> dict[str, Any]:
        """One more look: shows the model its own answer and the feedback, and asks for the JSON again."""
        history = [
            {"role": "assistant", "content": json.dumps(data)},
            {"role": "user", "content": feedback},
        ]
        reply = self._call_llamacpp(
            user_msg, override_system=system, history=history, temperature=self._cfg.llm.t2_gate_temperature
        )
        return _parse_gate_reply(reply)

    def _gate_reply(self, user_msg: str, system: str, article_id: str) -> dict[str, Any]:
        """One second-pass call, parsed. A malformed reply gets one retry with the parse error
        fed back (as the first pass does); a second bad reply raises ValueError, and the caller
        keeps T2."""
        temp = self._cfg.llm.t2_gate_temperature
        reply = self._call_llamacpp(user_msg, override_system=system, temperature=temp)
        try:
            return _parse_gate_reply(reply)
        except ValueError as exc:
            log.warning("t2_gate_malformed_reply id=%s error=%s - retrying once", article_id, exc)
            history = [
                {"role": "assistant", "content": reply},
                {"role": "user", "content": _RETRY_FEEDBACK.format(error=exc)},
            ]
            retry = self._call_llamacpp(user_msg, override_system=system, history=history, temperature=temp)
            return _parse_gate_reply(retry)

    audit_source: Callable[[str, str, str], None] | None = None

    def _enrich_llamacpp(
        self,
        article: dict[str, Any],
        cfg: ProfileConfig,
        taste_candidates: list[dict[str, Any]] | None = None,
    ) -> str:
        """One call, then one retry (with the validation error fed back) if the output
        doesn't validate. Grammar-constrained decoding is deliberately not used — see
        _call_llamacpp."""
        user_msg = build_user_message(article, max_tokens=cfg.llm.max_article_tokens, taste_candidates=taste_candidates)
        if self.audit_source is not None:
            self.audit_source(
                article["id"], article.get("title", "(no title)"),
                bounded_article_body(article, cfg.llm.max_article_tokens),
            )
        raw = self._call_llamacpp(user_msg)
        try:
            _parse_and_validate(raw, article)
        except (ValueError, ValidationError) as exc:
            art_id = article.get("id", "?")
            error = _format_validation_error(exc)
            log.warning("llamacpp_output_invalid id=%s error=%s — one retry", art_id, error)
            # Tell the model what was wrong (and show it its own bad output) rather
            # than resending the identical prompt, which tends to reproduce the
            # same mistake.
            retry_raw = self._call_llamacpp(
                user_msg,
                history=[
                    {"role": "assistant", "content": raw[:2000]},
                    {"role": "user", "content": _RETRY_FEEDBACK.format(error=error)},
                ],
            )
            try:
                _parse_and_validate(retry_raw, article)
                recovered = True
            except (ValueError, ValidationError):
                recovered = False
            self._record_retry(recovered)
            log.info("llamacpp_retry id=%s recovered=%s", art_id, recovered)
            raw = retry_raw
        return raw

    def _record_retry(self, recovered: bool) -> None:
        with self._retry_lock:
            self._retry_attempts += 1
            if recovered:
                self._retry_recovered += 1

    def retry_stats(self) -> tuple[int, int]:
        """(retries attempted, retries that produced valid output) so far."""
        with self._retry_lock:
            return self._retry_attempts, self._retry_recovered

    def _check_context_budget(self, backend: str, total_tokens: Any) -> None:
        """Warn when a call's token usage is closing in on num_ctx — an early
        signal that articles/prompt are about to get silently truncated by
        the model rather than by build_user_message()'s max_article_tokens.
        Threshold is 90% of the configured num_ctx, not a hardcoded number,
        so it stays correct if num_ctx is changed in the profile."""
        if not isinstance(total_tokens, int):
            return
        num_ctx = self._cfg.llm.num_ctx
        budget = int(num_ctx * 0.9)
        if total_tokens > budget:
            log.warning(
                "context_budget_warning backend=%s total_tokens=%d (%.0f%% of num_ctx=%d) — "
                "consider truncating articles or bumping num_ctx",
                backend, total_tokens, total_tokens / num_ctx * 100, num_ctx,
            )

    def _call_llamacpp(
        self,
        user_msg: str,
        *,
        override_system: str | None = None,
        history: list[dict[str, str]] | None = None,
        temperature: float | None = None,
    ) -> str:
        payload: dict[str, Any] = {
            "model": self._cfg.llm.model,
            "messages": [
                {"role": "system", "content": override_system or self._system_prompt},
                {"role": "user", "content": user_msg},
                *(history or []),
            ],
            "temperature": self._cfg.llm.temperature if temperature is None else temperature,
            "top_p": self._cfg.llm.top_p,
            "top_k": self._cfg.llm.top_k,
            "repeat_penalty": self._cfg.llm.repeat_penalty,
            "max_tokens": 1024,
            # Qwen3: send tokens to JSON, not chain-of-thought.
            # We skip response_format/json_schema here because the GBNF grammar
            # sampler (which evaluates minLength/maxLength string constraints at
            # every token step) is ~20x slower than free generation on this build.
            # Pydantic validation + one retry catches any structural issues.
            "chat_template_kwargs": {"enable_thinking": False},
        }
        if self._cfg.llm.seed is not None:
            payload["seed"] = self._cfg.llm.seed

        last_exc: Exception | None = None
        server_fault = False
        for attempt in range(3):
            if self.server_down.is_set():
                raise ServerError("llama-server is down")
            try:
                resp = httpx.post(self._chat_url, json=payload, timeout=_REQUEST_TIMEOUT)
                resp.raise_for_status()
                body = resp.json()
                usage = body.get("usage", {})
                prompt_tok = usage.get("prompt_tokens", "?")
                completion_tok = usage.get("completion_tokens", "?")
                total_tok = usage.get("total_tokens", "?")
                log.debug(
                    "llamacpp_tokens prompt=%s completion=%s total=%s",
                    prompt_tok, completion_tok, total_tok,
                )
                self._check_context_budget("llamacpp", total_tok)
                content = body["choices"][0]["message"]["content"]
                if content and content.strip():
                    return content
                last_exc, server_fault = ValueError("llama-server returned empty content"), False
            except (httpx.HTTPError, KeyError, ValueError) as exc:
                last_exc, server_fault = exc, _is_server_error(exc)
                # A hung server would cost every story 3 time-outs: look after the first.
                if isinstance(exc, httpx.TimeoutException) and not self.check_server():
                    raise ServerError(f"llama-server stopped replying: {exc}") from exc
            if attempt < 2:
                time.sleep(_RETRY_WAIT)
        error = ServerError if server_fault else RuntimeError
        raise error(f"llama-server /v1/chat/completions failed after 3 attempts: {last_exc}")


def _format_validation_error(exc: Exception, limit: int = 400) -> str:
    """Compact, model-readable description of why output was rejected. Pydantic's
    own str() embeds the whole offending input, which is long and noisy."""
    if isinstance(exc, ValidationError):
        msg = "; ".join(
            f"{'.'.join(str(p) for p in err['loc']) or 'root'}: {err['msg']}"
            for err in exc.errors(include_input=False, include_url=False)
        )
    else:
        msg = str(exc)
    return msg[:limit]


def _parse_and_validate(raw: str, article: dict[str, Any] | None = None) -> EnrichmentResult:
    text = raw.strip()
    # Strip <think>...</think> blocks produced by reasoning models
    text = re.sub(r"<think>.*?</think>", "", text, flags=re.DOTALL).strip()
    # Strip markdown code fences if present
    fence_match = re.search(r"```(?:json)?\s*(\{.*?\})\s*```", text, re.DOTALL)
    if fence_match:
        text = fence_match.group(1)
    # Find the outermost JSON object
    obj_match = re.search(r"\{.*\}", text, re.DOTALL)
    if not obj_match:
        raise ValueError(f"No JSON object found in response (length={len(raw)})")
    try:
        data = json.loads(obj_match.group(0))
    except json.JSONDecodeError as exc:
        raise ValueError(f"Invalid JSON: {exc}") from exc
    result = EnrichmentResult.model_validate(data)

    # Sanity guard: if the summary shares no meaningful tokens with the article,
    # the model likely hallucinated content from training data.
    if article is not None:
        title = article.get("title", "")
        text_body = article.get("extracted_text") or article.get("summary") or ""
        if not _is_on_topic(result.summary, title, text_body):
            raise ValueError(
                f"confabulation_detected: summary shares no content tokens with article "
                f"(title={title[:60]!r}, summary={result.summary[:60]!r})"
            )

    return result
