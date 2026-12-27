from __future__ import annotations

import os
import re
from pathlib import Path
from typing import Any, Literal

import yaml
from pydantic import BaseModel, Field, PrivateAttr, field_validator, model_validator


class FeedConfig(BaseModel):
    name: str
    url: str
    trust: Literal["high", "medium", "low"] = "medium"
    # Coarse topic bucket used for the dashboard's category navigation. Free-form
    # so other profiles can define their own buckets; the default profile uses
    # technology / finance / politics / sports / world.
    category: str = "general"
    # Optional second-level bucket within category, e.g. category=technology,
    # subcategory=security. Empty string (not None) when unset — every feed in
    # a category doesn't need one; the dashboard only shows the subcategory row
    # when a category actually has 2+ distinct non-empty values.
    subcategory: str = ""
    max_articles: int | None = None  # per-feed override; falls back to ProfileConfig.max_articles_per_feed
    # What a reader can see without paying. Only "free" feeds get a reader view.
    access: Literal["free", "metered", "paywalled"] = "free"


class RetiredFeed(BaseModel):
    """A feed that is no longer fetched but still has stories in the database."""
    name: str
    category: str
    subcategory: str = ""


class T2GateItem(BaseModel):
    id: str
    text: str
    # Numeric items only (see harvester/enrich/t2_figures.py): `figures` maps the field names
    # the second pass must copy out of the article to a description shown to the model;
    # `rule` names the check applied to them in code, with its thresholds in `params`.
    figures: dict[str, str] = Field(default_factory=dict)
    rule: str | None = None
    params: dict[str, Any] = Field(default_factory=dict)
    # Regexes; if set, the evidence quote must match one of them for the item's rule to pass.
    quote_cues: list[str] = Field(default_factory=list)


class TierCriteria(BaseModel):
    T1: str
    T2: str
    T3: str
    # Optional closed list for the T2 second pass (EnrichmentClient._check_t2): a story the
    # first pass marks T2 stays T2 only if the model names one of these items and quotes
    # the article sentence that shows it. Runs only when T2_gate_enabled is true and the
    # list is not empty; off by default.
    T2_gate: list[T2GateItem] = Field(default_factory=list)
    T2_gate_enabled: bool = False


class LLMConfig(BaseModel):
    # llama-server (llama.cpp) is the only supported backend: OpenAI-compatible
    # /v1/chat/completions. See EnrichmentClient.
    backend: Literal["llamacpp"] = "llamacpp"
    model: str = "qwen3:8b"
    base_url: str = "http://127.0.0.1:11435/v1"
    num_ctx: int = 16384
    max_article_tokens: int = 3500
    temperature: float = 0.2
    # The T2 second pass is a closed-choice check that cites a quote: the same article should
    # always get the same answer, so it samples greedily (and benchmarks repeat).
    t2_gate_temperature: float = 0.0
    top_p: float = 0.9
    top_k: int = 40
    repeat_penalty: float = 1.05
    seed: int | None = None
    # Parallel enrichment workers. Requires -np N on llama-server to match.
    concurrency: int = 1
    # Seconds to rest after each story the model handles during enrichment. On this PC the
    # name "localhost" used to add a 2-second wait to every request, which also gave the
    # graphics card a break; 127.0.0.1 removes that wait, so the rest is set here instead.
    # Lower it once the card has run a week without trouble; 0 turns it off.
    pause_secs: float = Field(default=1.0, ge=0)


class EmbeddingsConfig(BaseModel):
    """CPU embedding model for matching stories by meaning (harvester/embed.py)."""

    enabled: bool = False
    model_path: str = "~/models/nomic-embed-text-v2-moe.Q8_0.gguf"
    server_path: str = "~/llama.cpp-b13032/llama-server.exe"
    # 127.0.0.2, not 127.0.0.1: this PC resets a share of new connections to 127.0.0.1.
    host: str = "127.0.0.2"
    port: int = 11436
    threads: int = 4
    recipe: Literal["title+text", "title+summary"] = "title+summary"
    batch_size: int = Field(default=16, ge=1)
    startup_timeout: int = 90
    # The daily stage gives up after this long; the backfill finishes the rest.
    budget_secs: int = 100
    # Raw cosine mapped onto 0-1 (harvester/embed.py calibrate); measured by match_test.
    sim_lo: float = 0.30
    sim_hi: float = 0.80


class PromptsConfig(BaseModel):
    enrichment: str = "prompts/enrichment.md"


class OutputConfig(BaseModel):
    root: str = "output"
    formats: list[Literal["json", "markdown"]] = ["json", "markdown"]
    digest_time: str = "07:00"
    obsidian_vault: str | None = None


class ScheduleConfig(BaseModel):
    interval: Literal["daily", "hourly"] = "daily"


class RetentionConfig(BaseModel):
    # Days to keep T2 (and untiered) articles/enrichments. 0 = keep forever.
    # T1 is always exempt — see Database.prune(). T3/NOISE use the shorter
    # windows below since they're high-volume and low future value.
    article_days: int = 90
    # Days to keep T3 (background) articles — shorter than T2 since there are
    # far more of them and they're rarely revisited.
    t3_days: int = 21
    # Days to keep NOISE (filtered) articles — kept briefly for debugging only.
    noise_days: int = 3
    # Days to keep the heavy extracted_text/raw_response columns after
    # enrichment. Summary, tier, sentiment, and tags are kept per the windows
    # above; only the raw text (only useful during enrichment/debugging) is
    # cleared early. 0 = never slim.
    raw_data_days: int = 7
    # Days to keep feed_health records (cheaper to keep longer).
    health_days: int = 30


class NicheConfig(BaseModel):
    """A personal interest lens layered on top of the generic category
    taxonomy — a named group of tags/titles the reader actually follows,
    distinct from the categories the LLM classifies articles into (which
    stay generic and profile-agnostic on purpose). Deterministic matching
    (tags list here) is mechanism 1; the LLM niche flag in the enrichment
    prompt (built from this config, see prompts.py) is mechanism 2."""
    label: str
    emoji: str = ""
    tags: list[str] = Field(default_factory=list)


class FollowConfig(BaseModel):
    """A team, competition or person the reader follows (matched by harvester/follows.py)."""
    id: str = Field(pattern=r"^[a-z0-9][a-z0-9-]*$")
    label: str = Field(min_length=1)
    kind: Literal["team", "competition", "person", "other"] = "other"
    # Always match.
    names: list[str] = Field(min_length=1)
    # Only count when one of `needs` is in the same story.
    guarded: list[str] = Field(default_factory=list)
    needs: list[str] = Field(default_factory=list)
    # Phrases cut out of the story before matching ("Scottish Premier League").
    ignore: list[str] = Field(default_factory=list, alias="not")

    @field_validator("names", "guarded", "needs", "ignore")
    @classmethod
    def phrases_have_words(cls, v: list[str]) -> list[str]:
        bad = [p for p in v if not any(c.isalnum() for c in p)]
        if bad:
            raise ValueError(f"empty phrase: {bad}")
        return v

    @model_validator(mode="after")
    def guarded_needs_words(self) -> FollowConfig:
        if self.guarded and not self.needs:
            raise ValueError(f"follow {self.id}: guarded names require `needs`")
        return self


class ScoreTeam(BaseModel):
    """Which source holds a followed team's matches (harvester/scores/)."""
    source: Literal["football-data", "nba", "nfl"]
    # football-data.org's team id, or BALLDONTLIE's team abbreviation.
    team_id: int | None = None
    abbreviation: str | None = None

    @model_validator(mode="after")
    def names_the_team(self) -> ScoreTeam:
        if self.source == "football-data" and self.team_id is None:
            raise ValueError("scores: a football-data team needs team_id")
        if self.source != "football-data" and not self.abbreviation:
            raise ValueError("scores: an nba or nfl team needs abbreviation")
        return self


class ScoresConfig(BaseModel):
    """Fixtures, scores and race weekends on the private site. Off unless switched on."""
    enabled: bool = False
    # {follow id: where its matches come from}
    teams: dict[str, ScoreTeam] = Field(default_factory=dict)
    # Following any of these shows the race weekend card.
    f1_follows: list[str] = Field(default_factory=list)


class HouseTradesConfig(BaseModel):
    """House members' stock trades from the House Clerk's filings, private site only.
    Off until the trial has passed. Not part of the audit's captured settings."""
    enabled: bool = False
    # How far back the Markets tab looks, in days (the legal reporting limit is 45).
    lookback_days: int = 60
    # At most this many new reports are read per night, and for at most this long;
    # the rest wait for the next night.
    max_new_per_run: int = 60
    max_seconds: int = 300
    # Path to poppler's pdftotext (22 or newer). Found automatically when empty.
    pdftotext: str | None = None


class SenateTradesConfig(BaseModel):
    """Senators' trades from the Senate's disclosure site, private site only.
    Off until the trial has passed. Not part of the audit's captured settings."""
    enabled: bool = False
    lookback_days: int = 60
    max_new_per_run: int = 60
    max_seconds: int = 300


class OgeTradesConfig(BaseModel):
    """Executive-branch trades, from Open Cabinet's files of OGE filings
    (harvester/disclosures/cabinet.py), private site only. Not part of the audit's
    captured settings."""
    enabled: bool = False
    # Trades made this recently are kept.
    lookback_days: int = 184
    # Most officials' files read in one run, for new filings' posting dates.
    max_new_per_run: int = 40


class CompanyInsidersConfig(BaseModel):
    """Company insiders' large open-market trades, from Form4API with sales checked
    against Equibles (harvester/insiders), private site only. Keys come from .env.
    Not part of the audit's captured settings."""
    enabled: bool = False


class FundName(BaseModel):
    name: str
    cik: str
    # Hundreds of changes a quarter: show the counts and only the largest few.
    compact: bool = False


class BigFundsConfig(BaseModel):
    """What the named funds bought and sold last quarter, from Equibles
    (harvester/funds), private site only. Not part of the audit's captured settings."""
    enabled: bool = False
    funds: list[FundName] = Field(default_factory=list)


class TopTradersConfig(BaseModel):
    """The short Markets page: who traded the most (harvester/disclosures/traders.py).
    Not part of the audit's captured settings."""
    count: int = 10
    months: int = 6
    # "New from top traders": reports public this recently, with at least this much in
    # one company.
    new_days: int = 7
    new_min: int = 50_000
    new_lines: int = 5
    # "Several members, same company": how many, over how many days of trades.
    together_members: int = 3
    together_days: int = 30
    together_lines: int = 2
    # The President is always shown, not ranked. Only what one report says about one
    # company, bought or sold, adding to this much is listed, and this many new lines.
    president_min: int = 1_001_000  # more than one trade of the $1M range
    president_new_lines: int = 2


class StoryTradesConfig(BaseModel):
    """Reported trades on an opened story (harvester/disclosures/story_trades.py), private
    site only. Not part of the audit's captured settings."""
    enabled: bool = False


class RelatedConfig(BaseModel):
    """Related stories by meaning (harvester/related.py), private site only. Uses the
    model and server in `embeddings`. Not part of the audit's captured settings."""
    enabled: bool = False
    # Where the vectors are kept, apart from the main database.
    vectors: str = "output/related/vectors.db"
    # Raw cosine similarity two stories need to be listed with each other.
    floor: float = Field(default=0.55, gt=0, le=1)
    # All of it, inside the upload, stops after this long.
    budget_secs: int = Field(default=100, ge=0)


class EventsConfig(BaseModel):
    """One event, one story (harvester/events.py), private site only. Needs `related`,
    whose vectors it reads. Not part of the audit's captured settings."""
    enabled: bool = False
    # How alike two groups of reports must be, on average over every pair: meaning, shared
    # words and time together (events.py). Chosen with scripts/event_pairs.py.
    floor: float = Field(default=0.46, gt=0, le=1)
    # All of it, inside the upload, stops after this long.
    budget_secs: int = Field(default=20, ge=0)


class PreviousConfig(BaseModel):
    """Previous coverage (harvester/previous.py), private site only. Uses the model and
    server in `embeddings`. Not part of the audit's captured settings."""
    enabled: bool = False
    # The older stories and their vectors, kept a year. In the nightly backup.
    archive: str = "output/related/archive.db"
    # Raw cosine similarity an older story needs, together with a shared name.
    floor: float = Field(default=0.60, gt=0, le=1)
    # The same, when the only shared names are broad ones such as a country.
    broad_floor: float = Field(default=0.70, gt=0, le=1)
    # All of it, inside the upload, stops after this long.
    budget_secs: int = Field(default=40, ge=0)


class BackupConfig(BaseModel):
    """Nightly zip to a Google Drive folder (harvester/backup.py). The folder is set by
    SH_BACKUP_DIR, never here. Not part of the audit's captured settings."""
    enabled: bool = False


class AgentBriefingConfig(BaseModel):
    """The private morning briefing for the reader's own AI assistant
    (harvester/agent_briefing.py). The folder it is copied to is set by SH_BRIEFING_DIR,
    never here. Not part of the audit's captured settings."""
    enabled: bool = False
    # The file is "<title> briefing.md"; empty uses dashboard_title.
    title: str = ""
    # The local copy and the list of stories already shown.
    local: str = "output/briefing"


class TasteConfig(BaseModel):
    """Letterboxd/Trakt usernames for the "Screen" niche's taste profile
    (see harvester/taste.py). Both optional and independent — either can be
    set alone. Letterboxd uses its public diary RSS (no key); Trakt needs
    a TRAKT_CLIENT_ID env var (a free app registration at
    https://trakt.tv/oauth/applications) — silently skipped if absent."""
    letterboxd_username: str | None = None
    trakt_username: str | None = None


class LibraryConfig(BaseModel):
    """A public library whose card opens some paywalled outlets. Holds only the
    library's name and its access pages, never a card number."""
    name: str
    # {outlet domain: access page URL}
    links: dict[str, str] = Field(default_factory=dict)


class Personal(BaseModel):
    """What only configs/my-settings.yaml can set (harvester/settings.py). Profiles have no
    such block, so it is kept off the profile's settings and out of its fingerprint."""
    muted_topics: list[str] = Field(default_factory=list)
    muted_sources: list[str] = Field(default_factory=list)
    # Empty: SH_BRIEFING_DIR is used.
    briefing_folder: str = ""
    # {feed name: pack}, to spread the first edition over the chosen packs.
    feed_packs: dict[str, str] = Field(default_factory=dict)


class ProfileConfig(BaseModel):
    profile: str
    dashboard_title: str = "Signal Harvester"
    max_articles_per_feed: int = 20  # cap applied to every feed unless overridden per-feed
    feeds: list[FeedConfig]
    # Only keeps old stories under their category: not fetched, not counted, no health.
    retired_feeds: list[RetiredFeed] = Field(default_factory=list)
    watch_topics: list[str]
    sentiment_target: str
    tiers: TierCriteria
    llm: LLMConfig = Field(default_factory=LLMConfig)
    prompts: PromptsConfig = Field(default_factory=PromptsConfig)
    embeddings: EmbeddingsConfig = Field(default_factory=EmbeddingsConfig)
    output: OutputConfig = Field(default_factory=OutputConfig)
    schedule: ScheduleConfig = Field(default_factory=ScheduleConfig)
    retention: RetentionConfig = Field(default_factory=RetentionConfig)
    # {niche_key: NicheConfig} — empty dict (no niches configured) is the
    # default so this is opt-in per profile, not a breaking change to
    # profiles that don't want it.
    niches: dict[str, NicheConfig] = Field(default_factory=dict)
    taste: TasteConfig = Field(default_factory=TasteConfig)
    follows: list[FollowConfig] = Field(default_factory=list)
    scores: ScoresConfig = Field(default_factory=ScoresConfig)
    house_trades: HouseTradesConfig = Field(default_factory=HouseTradesConfig)
    senate_trades: SenateTradesConfig = Field(default_factory=SenateTradesConfig)
    oge_trades: OgeTradesConfig = Field(default_factory=OgeTradesConfig)
    top_traders: TopTradersConfig = Field(default_factory=TopTradersConfig)
    company_insiders: CompanyInsidersConfig = Field(default_factory=CompanyInsidersConfig)
    big_funds: BigFundsConfig = Field(default_factory=BigFundsConfig)
    story_trades: StoryTradesConfig = Field(default_factory=StoryTradesConfig)
    related: RelatedConfig = Field(default_factory=RelatedConfig)
    events: EventsConfig = Field(default_factory=EventsConfig)
    previous: PreviousConfig = Field(default_factory=PreviousConfig)
    backup: BackupConfig = Field(default_factory=BackupConfig)
    agent_briefing: AgentBriefingConfig = Field(default_factory=AgentBriefingConfig)
    # Daily T1 budget (Part 3, Move 1 of the niches/T2-T3 proposal): a
    # deterministic ceiling on how many T1 articles can stand at once for
    # "today," independent of how generous the LLM's own tier calls run on
    # a busy news day. Enforced post-hoc in stages/social.py (_apply_t1_budget),
    # not in the enrichment prompt alone — the prompt's own "T1 is rare"
    # framing (see prompts/enrichment.md rule 2) is a soft target the model
    # can still miss on volatile days; this is the hard backstop.
    t1_daily_cap: int = 15
    # Ways of writing one name, for Rising and the daily totals (harvester/names.py):
    # {the name shown: [other spellings]}.
    joined_names: dict[str, list[str]] = Field(default_factory=dict)
    # Outlets whose text the private site must not show, whatever feed linked them.
    paywalled_domains: list[str] = Field(default_factory=list)
    # Usually set in the git-ignored configs/library.local.yaml (see load_profile).
    libraries: dict[str, LibraryConfig] = Field(default_factory=dict)

    _personal: Personal | None = PrivateAttr(default=None)

    @property
    def personal(self) -> Personal | None:
        """None for a profile; set when the settings came from my-settings.yaml."""
        return self._personal

    @field_validator("follows")
    @classmethod
    def follow_ids_unique(cls, v: list[FollowConfig]) -> list[FollowConfig]:
        ids = [f.id for f in v]
        if len(ids) != len(set(ids)):
            raise ValueError("follows: ids must be unique")
        return v

    @field_validator("feeds")
    @classmethod
    def feeds_not_empty(cls, v: list[FeedConfig]) -> list[FeedConfig]:
        if not v:
            raise ValueError("feeds: at least one feed must be configured")
        return v

    def _known_feeds(self) -> list[FeedConfig | RetiredFeed]:
        """Retired first, so a feed that is listed again wins."""
        return [*self.retired_feeds, *self.feeds]

    def feed_category_map(self) -> dict[str, str]:
        """{feed_name: category} for tagging articles at query/export time."""
        return {f.name: f.category for f in self._known_feeds()}

    def feed_subcategory_map(self) -> dict[str, str]:
        """{feed_name: subcategory} — "" for feeds that don't declare one."""
        return {f.name: f.subcategory for f in self._known_feeds()}

    @field_validator("watch_topics")
    @classmethod
    def topics_not_empty(cls, v: list[str]) -> list[str]:
        if not v:
            raise ValueError("watch_topics: at least one topic must be configured")
        return v


def _interpolate_env(text: str) -> str:
    """Expand ${VAR:-default} and ${VAR} placeholders from environment variables.

    Matches Docker Compose variable-substitution syntax so the same profile YAML
    works both locally (falls back to the default) and inside a container (env var
    overrides the default without touching the file).
    """
    def _replace(m: re.Match[str]) -> str:
        var, _, default = m.group(1).partition(":-")
        return os.environ.get(var.strip(), default)
    return re.sub(r"\$\{([^}]+)\}", _replace, text)


def load_profile(path: str | Path) -> ProfileConfig:
    """Load and validate a profile YAML. Raises FileNotFoundError or ValueError on bad config."""
    p = Path(path)
    if not p.exists():
        raise FileNotFoundError(f"Config not found: {p.absolute()}")
    with p.open(encoding="utf-8-sig") as f:
        data = yaml.safe_load(_interpolate_env(f.read()))
    # Which library someone uses says where they live, so it stays out of the
    # public repo: configs/library.local.yaml is read beside the profiles folder.
    local = p.resolve().parent.parent / "library.local.yaml"
    if local.exists() and isinstance(data, dict):
        with local.open(encoding="utf-8-sig") as f:
            extra = yaml.safe_load(f) or {}
        data["libraries"] = {**(data.get("libraries") or {}), **(extra.get("libraries") or {})}
    try:
        return ProfileConfig.model_validate(data)
    except Exception as exc:
        raise ValueError(f"Invalid config at {p}:\n{exc}") from exc
