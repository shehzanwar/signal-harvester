from __future__ import annotations

import json
import logging
import re
import threading
import time
from typing import Any

import httpx
from pydantic import ValidationError

from harvester.config import ProfileConfig
from harvester.enrich.prompts import PROMPT_VERSION, build_system_prompt, build_user_message
from harvester.enrich.schemas import (
    COMMENT_SENTIMENT_SCHEMA,
    ENRICHMENT_JSON_SCHEMA,
    CommentSentimentResult,
    EnrichmentResult,
)
from harvester.taste import resolve_taste_match

log = logging.getLogger(__name__)

# Qwen3 / ChatML prompt template — used when calling /api/generate directly.
# This bypasses the apply-template and tokenize subprocesses in Ollama's OpenAI
# compat layer, which crash repeatedly on Windows (observed with 0.32.0).
#
# The empty <think>\n\n</think> prefill is the canonical way to suppress Qwen3's
# chain-of-thought mode via /api/generate (where the "think: false" API param
# is not available). Without it the model fills num_predict with thinking tokens
# and produces no JSON output.
_CHATML = (
    "<|im_start|>system\n{system}\n<|im_end|>\n"
    "<|im_start|>user\n{user}\n<|im_end|>\n"
    "<|im_start|>assistant\n<think>\n\n</think>\n"
)

# Multi-turn repair prompt: re-sends the original user message + the model's
# bad response so it can correct its JSON without losing the article context.
# Without this, the repair call had no article content and the model fabricated
# a summary from its training data (observed: golf article → AI chip summary).
_CHATML_REPAIR = (
    "<|im_start|>system\n{system}\n<|im_end|>\n"
    "<|im_start|>user\n{user}\n<|im_end|>\n"
    "<|im_start|>assistant\n<think>\n\n</think>\n"
    "{bad_response}\n<|im_end|>\n"
    "<|im_start|>user\n"
    "Your JSON was invalid: {error}\n\n"
    "Output ONLY the corrected JSON object. No markdown, no explanation.\n"
    "<|im_end|>\n"
    "<|im_start|>assistant\n<think>\n\n</think>\n"
)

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

_COMMENT_SENTIMENT_SYSTEM = (
    "You are a public sentiment analyst. Given a news article summary and social media comments, "
    "assess how the general public is reacting to this news.\n\n"
    "Analyze ONLY what the comments actually express — do not infer from the article content. "
    "If comments are sparse or ambiguous, use confidence: \"low\".\n\n"
    "Respond in English regardless of the language the comments are written in.\n\n"
    "Respond with JSON ONLY — no markdown, no explanation. Use EXACTLY these field names:\n"
    '{"label": "positive|negative|neutral|mixed", '
    '"score": <float -1.0 to 1.0>, '
    '"dominant_emotion": "anger|approval|concern|indifference|amusement|fear|sadness|enthusiasm", '
    '"confidence": "high|medium|low", '
    '"rationale": "<one sentence>"}'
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


class EnrichmentClient:
    def __init__(self, cfg: ProfileConfig) -> None:
        self._cfg = cfg
        self._system_prompt = build_system_prompt(cfg)
        # Ollama /api/generate URL (strip /v1 if present).
        base = cfg.llm.base_url.rstrip("/")
        if base.endswith("/v1"):
            base = base[:-3]
        self._generate_url = f"{base}/api/generate"
        # llama-server OpenAI-compatible chat endpoint (base_url keeps its /v1).
        self._chat_url = cfg.llm.base_url.rstrip("/") + "/chat/completions"
        # Retry outcome counters (enrichment runs on a thread pool when concurrency > 1).
        self._retry_lock = threading.Lock()
        self._retry_attempts = 0
        self._retry_recovered = 0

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
        url = self._chat_url.rsplit("/chat/completions", 1)[0] + "/models" \
            if self._cfg.llm.backend == "llamacpp" else self._generate_url.rsplit("/api/generate", 1)[0] + "/api/tags"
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
        the same chat/generate plumbing (and the same model/generation
        config) as enrichment, just with an overridden system prompt.

        `stories` should already be capped by the caller (see
        pipeline.py's `_select_briefing_stories`) — this doesn't itself
        limit how many are sent to the model. `previous_headlines` (see
        pipeline.py's `_yesterdays_top_headlines`) lets the model frame a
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

        if self._cfg.llm.backend == "llamacpp":
            return self._call_llamacpp(user_msg, override_system=_BRIEFING_SYSTEM).strip()
        prompt = _CHATML.format(system=_BRIEFING_SYSTEM, user=user_msg)
        return self._call_llm(prompt).strip()

    def enrich(
        self,
        article: dict[str, Any],
        cfg: ProfileConfig,
        taste_candidates: list[dict[str, Any]] | None = None,
    ) -> dict[str, Any]:
        if cfg.llm.backend == "llamacpp":
            raw = self._enrich_llamacpp(article, cfg, taste_candidates)
        else:
            raw = self._enrich_ollama(article, cfg, taste_candidates)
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
        return storage

    def _enrich_ollama(
        self,
        article: dict[str, Any],
        cfg: ProfileConfig,
        taste_candidates: list[dict[str, Any]] | None = None,
    ) -> str:
        """Legacy path: raw ChatML + stream-salvage + multi-turn repair, needed to
        survive the Ollama 0.32/Windows wsarecv crash. Returns the raw response
        that _parse_and_validate then re-checks (the repair here pre-validates)."""
        user_msg = build_user_message(article, max_tokens=cfg.llm.max_article_tokens, taste_candidates=taste_candidates)
        initial_prompt = _CHATML.format(system=self._system_prompt, user=user_msg)

        raw = self._call_llm(initial_prompt)
        try:
            _parse_and_validate(raw, article)
        except (ValueError, ValidationError) as first_exc:
            log.warning(
                "llm_output_invalid id=%s error=%s — attempting repair",
                article.get("id", "?"),
                first_exc,
            )
            repair_prompt = _CHATML_REPAIR.format(
                system=self._system_prompt,
                user=user_msg,
                bad_response=raw[:2000],
                error=str(first_exc)[:200],
            )
            raw = self._call_llm(repair_prompt)
        return raw

    def _enrich_llamacpp(
        self,
        article: dict[str, Any],
        cfg: ProfileConfig,
        taste_candidates: list[dict[str, Any]] | None = None,
    ) -> str:
        """Clean path: one call, native json_schema grammar, one retry. No ChatML,
        no stream-salvage, no crash sleeps — llama-server doesn't crash like Ollama."""
        user_msg = build_user_message(article, max_tokens=cfg.llm.max_article_tokens, taste_candidates=taste_candidates)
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
    ) -> str:
        payload: dict[str, Any] = {
            "model": self._cfg.llm.model,
            "messages": [
                {"role": "system", "content": override_system or self._system_prompt},
                {"role": "user", "content": user_msg},
                *(history or []),
            ],
            "temperature": self._cfg.llm.temperature,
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
        for attempt in range(3):
            try:
                resp = httpx.post(self._chat_url, json=payload, timeout=120.0)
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
                last_exc = ValueError("llama-server returned empty content")
            except (httpx.HTTPError, KeyError, ValueError) as exc:
                last_exc = exc
            if attempt < 2:
                time.sleep(2)
        raise RuntimeError(
            f"llama-server /v1/chat/completions failed after 3 attempts: {last_exc}"
        )

    def _call_llm(self, prompt: str, *, json_schema: dict[str, Any] | None = None) -> str:
        payload: dict[str, Any] = {
            "model": self._cfg.llm.model,
            "prompt": prompt,
            # raw=True: skip Ollama's apply-template IPC call to llama-server.
            # On Ollama 0.32.0/Windows, llama-server crashes when apply-template is
            # invoked (wsarecv: connection forcibly closed).  Since we build the full
            # ChatML template ourselves in _CHATML, Ollama's template step is redundant
            # and we can safely bypass it.
            "raw": True,
            # stream=True: tokens are forwarded to us as they arrive from llama-server.
            # llama-server crashes after generating the response (before Ollama can return
            # it in non-streaming mode).  With streaming we receive each token in-flight,
            # so the full response is already in our buffer when the crash happens.
            "stream": True,
            # format: grammar-constrained decoding — forces the model to produce tokens
            # that conform to the JSON schema.  Orthogonal to raw/stream; reduces repair
            # retries by eliminating malformed JSON at the source.
            "format": json_schema if json_schema is not None else ENRICHMENT_JSON_SCHEMA,
            "options": {
                "temperature": self._cfg.llm.temperature,
                "top_p": self._cfg.llm.top_p,
                "top_k": self._cfg.llm.top_k,
                "repeat_penalty": self._cfg.llm.repeat_penalty,
                "num_ctx": self._cfg.llm.num_ctx,
                "num_predict": 1024,
            },
        }
        if self._cfg.llm.seed is not None:
            payload["options"]["seed"] = self._cfg.llm.seed

        last_exc: Exception | None = None
        for attempt in range(3):
            full_response = ""
            final_chunk: dict[str, Any] = {}
            try:
                with httpx.stream("POST", self._generate_url, json=payload, timeout=120.0) as resp:
                    resp.raise_for_status()
                    for line in resp.iter_lines():
                        line = line.strip()
                        if not line:
                            continue
                        try:
                            chunk = json.loads(line)
                        except json.JSONDecodeError:
                            continue
                        full_response += chunk.get("response", "")
                        if chunk.get("done"):
                            final_chunk = chunk
                            break
            except httpx.HTTPStatusError as exc:
                last_exc = exc
                if attempt < 2:
                    # 500s = llama-server crash; it respawns in ~1.77s but extended
                    # episodes can take up to ~35s. 35s sleep gives safe margin.
                    wait = 35
                    log.warning(
                        "ollama_http_error attempt=%d status=%s — sleeping %ds",
                        attempt, exc.response.status_code, wait,
                    )
                    time.sleep(wait)
                    continue
                raise RuntimeError(f"Ollama /api/generate failed after 3 attempts: {exc}") from exc
            except (httpx.RequestError, httpx.TimeoutException) as exc:
                last_exc = exc
                is_timeout = isinstance(exc, httpx.TimeoutException)
                # Transport error mid-stream: if we collected content before the crash,
                # use it — the model already finished generating before crashing.
                if full_response.strip():
                    log.debug("stream_salvaged length=%d after transport error: %s", len(full_response), exc)
                    break
                if attempt < 2:
                    # Timeouts = Ollama deadlocked (not a crash to wait for respawn).
                    # Retry immediately after a brief pause; don't waste 35s.
                    wait = 5 if is_timeout else 35
                    log.warning(
                        "ollama_%s attempt=%d — sleeping %ds",
                        "timeout" if is_timeout else "transport_error",
                        attempt, wait,
                    )
                    time.sleep(wait)
                    continue
                raise RuntimeError(f"Ollama /api/generate failed after 3 attempts: {exc}") from exc

            if full_response.strip():
                # prompt_eval_count/eval_count are only present on the final
                # (done=True) chunk of an Ollama /api/generate stream.
                prompt_tok = final_chunk.get("prompt_eval_count", "?")
                completion_tok = final_chunk.get("eval_count", "?")
                total_tok = (
                    prompt_tok + completion_tok
                    if isinstance(prompt_tok, int) and isinstance(completion_tok, int)
                    else "?"
                )
                log.debug(
                    "ollama_tokens prompt=%s completion=%s total=%s",
                    prompt_tok, completion_tok, total_tok,
                )
                self._check_context_budget("ollama", total_tok)
                break
            # Empty response from a clean stream — unlikely but retry
            last_exc = ValueError("Ollama streaming returned empty response")
            if attempt < 2:
                wait = 8 * (2 ** attempt)
                log.warning("ollama_empty_response attempt=%d — sleeping %ds", attempt, wait)
                time.sleep(wait)
            else:
                raise RuntimeError("Ollama returned empty response after 3 attempts") from last_exc

        return full_response

    def assess_comments(
        self,
        summary: str,
        comments: list[dict[str, Any]],
    ) -> CommentSentimentResult | None:
        """Assess public sentiment from stored comments. Returns None on any failure.

        Caller should fall back to predicted_reaction when this returns None.
        """
        if not comments:
            return None
        user_msg = _build_comment_user_msg(summary, comments)
        try:
            if self._cfg.llm.backend == "llamacpp":
                raw = self._call_llamacpp(user_msg, override_system=_COMMENT_SENTIMENT_SYSTEM)
            else:
                prompt = _CHATML.format(system=_COMMENT_SENTIMENT_SYSTEM, user=user_msg)
                raw = self._call_llm(prompt, json_schema=COMMENT_SENTIMENT_SCHEMA)
            return _parse_comment_sentiment(raw)
        except Exception as exc:
            log.debug("comment_sentiment_failed err=%s", exc)
            return None


def _build_comment_user_msg(summary: str, comments: list[dict[str, Any]]) -> str:
    sources = sorted({c.get("source", "social") for c in comments})
    source_str = " + ".join(sources) if sources else "social media"
    lines = [
        f"ARTICLE SUMMARY: {summary[:400]}",
        "",
        f"COMMENTS (from {source_str}):",
    ]
    for i, c in enumerate(comments[:10], 1):
        lines.append(f"{i}. {c['text'][:300]}")
    return "\n".join(lines)


def _parse_comment_sentiment(raw: str) -> CommentSentimentResult:
    text = raw.strip()
    text = re.sub(r"<think>.*?</think>", "", text, flags=re.DOTALL).strip()
    fence_match = re.search(r"```(?:json)?\s*(\{.*?\})\s*```", text, re.DOTALL)
    if fence_match:
        text = fence_match.group(1)
    obj_match = re.search(r"\{.*\}", text, re.DOTALL)
    if not obj_match:
        raise ValueError(f"No JSON object in comment sentiment response (length={len(raw)})")
    data = json.loads(obj_match.group(0))
    return CommentSentimentResult.model_validate(data)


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
