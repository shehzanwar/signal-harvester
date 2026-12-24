"""The personal file, configs/my-settings.yaml, and the topic packs it picks.

It holds the title, the packs, extra feeds, follows, mutes and the morning briefing,
and nothing else. Everything a run also needs comes from here and from
configs/level-rules.yaml. Profiles (configs/profiles/) are loaded as before.
"""
from __future__ import annotations

import os
import re
from pathlib import Path
from typing import Any, Literal
from urllib.parse import urlsplit

import yaml
from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator

from harvester import config
from harvester.config import Personal, ProfileConfig
from harvester.follows import normalise

_REPOSITORY = Path(__file__).resolve().parent.parent
PACKS_DIR = _REPOSITORY / "configs" / "packs"
LEVEL_RULES = _REPOSITORY / "configs" / "level-rules.yaml"

# Both as typed from the project folder, like every other path here.
MY_SETTINGS = "configs/my-settings.yaml"
DEFAULT_PROFILE = "configs/profiles/daily-briefing.yaml"

# Names the output folder and database: output/my-news/my-news.db.
PROFILE_NAME = "my-news"
_PER_FEED = 15

Section = Literal[
    "world", "politics", "technology", "finance", "sports", "entertainment", "games"
]


class SettingsError(ValueError):
    """A mistake in the personal file or a pack, worded for the person who made it."""


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


class PackFeed(_Strict):
    name: str = Field(min_length=1)
    url: str = Field(pattern=r"^https?://")


class Pack(_Strict):
    name: str
    about: str
    section: Section
    subsection: str = ""
    tags: list[str] = Field(min_length=1)
    feeds: list[PackFeed] = Field(min_length=1)


class ExtraFeed(_Strict):
    url: str = Field(pattern=r"^https?://")
    name: str = ""
    section: Section = "world"


class MyFollow(_Strict):
    name: str
    kind: Literal["team", "competition", "person", "other"] = "other"
    also: list[str] = Field(default_factory=list)


class Mutes(_Strict):
    topics: list[str] = Field(default_factory=list)
    sources: list[str] = Field(default_factory=list)


class Briefing(_Strict):
    enabled: bool = False
    folder: str = ""


class MySettings(_Strict):
    title: str = Field(default="My News", min_length=1)
    packs: list[str] = Field(default_factory=list)
    extra_feeds: list[ExtraFeed] = Field(default_factory=list)
    follows: list[MyFollow] = Field(default_factory=list)
    mutes: Mutes = Field(default_factory=Mutes)
    morning_briefing: Briefing = Field(default_factory=Briefing)

    @field_validator("packs", "extra_feeds", "follows", mode="before")
    @classmethod
    def empty_list(cls, v: Any) -> Any:
        # "follows:" with every line under it commented out reads as nothing.
        return [] if v is None else v

    @field_validator("extra_feeds", mode="before")
    @classmethod
    def bare_addresses(cls, v: Any) -> Any:
        return [{"url": f} if isinstance(f, str) else f for f in v] if isinstance(v, list) else v

    @field_validator("follows", mode="before")
    @classmethod
    def bare_names(cls, v: Any) -> Any:
        return [{"name": f} if isinstance(f, str) else f for f in v] if isinstance(v, list) else v


def default_path() -> str:
    """What a command uses when no --profile is given."""
    return MY_SETTINGS if Path(MY_SETTINGS).is_file() else DEFAULT_PROFILE


def load_config(path: str | Path) -> ProfileConfig:
    """A profile, or a personal file (it has "packs" or "extra_feeds" and no "feeds")."""
    p = Path(path)
    if p.is_file():
        try:
            data = yaml.safe_load(p.read_text(encoding="utf-8-sig"))
        except yaml.YAMLError as exc:
            if p.name != Path(MY_SETTINGS).name:
                return config.load_profile(p)
            raise SettingsError(_yaml_problem(p, exc)) from exc
        mine = p.name == Path(MY_SETTINGS).name or (
            isinstance(data, dict) and "feeds" not in data
            and ("packs" in data or "extra_feeds" in data)
        )
        if mine:
            return build(data or {}, p.name)
    return config.load_profile(p)


def available_packs(folder: Path | None = None) -> list[str]:
    return sorted(f.stem for f in (folder or PACKS_DIR).glob("*.yaml"))


def load_pack(key: str, folder: Path | None = None) -> Pack:
    folder = folder or PACKS_DIR
    names = available_packs(folder)
    if key not in names:
        raise SettingsError(
            f'There is no topic pack called "{key}". The packs are: {", ".join(names)}.'
        )
    path = folder / f"{key}.yaml"
    try:
        return Pack.model_validate(yaml.safe_load(path.read_text(encoding="utf-8-sig")))
    except yaml.YAMLError as exc:
        raise SettingsError(_yaml_problem(path, exc)) from exc
    except ValidationError as exc:
        raise SettingsError(_field_problem(path.name, exc, Pack)) from exc


def build(data: Any, filename: str = "my-settings.yaml") -> ProfileConfig:
    if not isinstance(data, dict):
        raise SettingsError(f"{filename} should be a list of settings, like the example file.")
    try:
        mine = MySettings.model_validate(data)
    except ValidationError as exc:
        raise SettingsError(_field_problem(filename, exc, MySettings)) from exc

    feeds: list[dict[str, str]] = []
    feed_packs: dict[str, str] = {}
    niches: dict[str, dict[str, Any]] = {}
    topics = ["breaking news"]
    urls: set[str] = set()
    taken: set[str] = set()

    def add(name: str, url: str, section: str, subsection: str, pack: str) -> None:
        # The same feed in two packs is read once, as part of the first.
        if _same_address(url) in urls:
            return
        if name.casefold() in taken:
            raise SettingsError(f'Two feeds are called "{name}". Give one of them another name.')
        urls.add(_same_address(url))
        taken.add(name.casefold())
        feeds.append({"name": name, "url": url, "category": section, "subcategory": subsection})
        feed_packs[name] = pack

    for key in dict.fromkeys(mine.packs):
        pack = load_pack(key)
        niches[key] = {"label": pack.name, "tags": pack.tags}
        topics.append(pack.name)
        for f in pack.feeds:
            add(f.name, f.url, pack.section, pack.subsection, key)
    for extra in mine.extra_feeds:
        name = extra.name or urlsplit(extra.url).netloc.removeprefix("www.")
        add(name, extra.url, extra.section, "", "extra")
    if not feeds:
        raise SettingsError(
            f"{filename}: choose at least one pack or add a feed. "
            f"The packs are: {', '.join(available_packs())}."
        )

    known = {name.casefold(): name for name in feed_names(feeds)}
    unknown = [s for s in mine.mutes.sources if s.casefold() not in known]
    if unknown:
        raise SettingsError(
            f'{filename}: no feed is called "{unknown[0]}". The feeds are: '
            f"{', '.join(feed_names(feeds))}."
        )

    rules = yaml.safe_load(LEVEL_RULES.read_text(encoding="utf-8-sig"))
    briefing = mine.morning_briefing
    cfg = ProfileConfig.model_validate({
        "profile": PROFILE_NAME,
        "dashboard_title": mine.title,
        "max_articles_per_feed": _PER_FEED,
        "feeds": feeds,
        "watch_topics": topics,
        "sentiment_target": rules["sentiment_target"],
        "tiers": rules["tiers"],
        "niches": niches,
        "follows": _follows(mine.follows, filename),
        "llm": {
            "model": "harvester-enrich",
            "base_url": os.environ.get("LLM_BASE_URL") or "http://127.0.0.1:11435/v1",
            "max_article_tokens": 1500,
        },
        "output": {"root": f"output/{PROFILE_NAME}", "formats": ["markdown"]},
        # Its own folder, so it never shares what was "already shown" with a profile.
        "agent_briefing": {"enabled": briefing.enabled,
                           "local": f"output/{PROFILE_NAME}/briefing"},
    })
    cfg._personal = Personal(
        muted_topics=[n for t in mine.mutes.topics if (n := normalise(t))],
        muted_sources=[known[s.casefold()] for s in mine.mutes.sources],
        briefing_folder=briefing.folder.strip(),
        feed_packs=feed_packs,
    )
    return cfg


def feed_names(feeds: list[dict[str, str]]) -> list[str]:
    return [f["name"] for f in feeds]


def _follows(follows: list[MyFollow], filename: str) -> list[dict[str, Any]]:
    out: dict[str, dict[str, Any]] = {}
    for f in follows:
        plain = normalise(f.name)
        slug = re.sub(r"[^a-z0-9]+", "-", plain).strip("-")
        if not slug:
            raise SettingsError(f'{filename}: the follow "{f.name}" needs letters or numbers.')
        if slug in out:
            raise SettingsError(f'{filename}: "{f.name}" is followed twice.')
        out[slug] = {
            "id": slug, "label": f.name.strip(), "kind": f.kind,
            "names": [f.name, *(a for a in f.also if normalise(a))],
        }
    return list(out.values())


def _same_address(url: str) -> str:
    parts = urlsplit(url.strip())
    return f"{parts.netloc.casefold()}{parts.path.rstrip('/')}?{parts.query}"


def _yaml_problem(path: Path, exc: yaml.YAMLError) -> str:
    mark = getattr(exc, "problem_mark", None)
    where = f" near line {mark.line + 1}" if mark else ""
    return (
        f"{path.name} can't be read{where}. Check the spaces at the start of the line, and that "
        "a Windows folder is in single quotes."
    )


def _field_problem(filename: str, exc: ValidationError, model: type[BaseModel]) -> str:
    error = exc.errors()[0]
    where = " > ".join(str(p) for p in error["loc"]) or "the file"
    if error["type"] == "extra_forbidden":
        sections: dict[str, type[BaseModel]] = {
            "extra_feeds": ExtraFeed, "follows": MyFollow, "mutes": Mutes,
            "morning_briefing": Briefing, "feeds": PackFeed,
        }
        inner = sections.get(str(error["loc"][0]), model) if len(error["loc"]) > 1 else model
        return (
            f'{filename}: "{error["loc"][-1]}" is not a setting. The choices there are: '
            f"{', '.join(inner.model_fields)}."
        )
    return f"{filename}: check {where}: {error['msg'].lower()}."
