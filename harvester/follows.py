"""Which follows a story names, and how relevant it is (0 to 3).

The same rule is written a second time in frontend/src/lib/follows.ts, so the
phone and the PC agree. Both are tested against tests/fixtures/follow_cases.json:
change them together.

Matching reads the title, the summary and the tags, never the model's entity list.
"""
from __future__ import annotations

import re
import unicodedata
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from typing import Any

# The places a follow can be named, best first.
PLACES = ("title", "summary", "tag")

# Names shorter than this, typed by tapping Follow, only match a tag: "AI" or "UK"
# in running text says too little.
_SHORT = 3

_POSSESSIVE = re.compile(r"['’]s(?![^\W_])")
_SEPARATORS = re.compile(r"[\W_]+")


def normalise(text: str) -> str:
    """Lowercase words only: no accents, no 's, and punctuation and _ become spaces."""
    plain = "".join(
        c for c in unicodedata.normalize("NFKD", text)
        if not unicodedata.category(c).startswith("M")
    )
    return _SEPARATORS.sub(" ", _POSSESSIVE.sub("", plain.lower())).strip()


def _spaced(phrases: Iterable[str]) -> tuple[str, ...]:
    """Each phrase with a space at both ends, so only whole words can match."""
    return tuple(f" {n} " for p in phrases if (n := normalise(p)))


@dataclass(frozen=True)
class Follow:
    id: str
    label: str
    kind: str = "other"
    names: tuple[str, ...] = ()
    guarded: tuple[str, ...] = ()
    needs: tuple[str, ...] = ()
    ignore: tuple[str, ...] = ()
    # Set for tapped names too short to look for in running text.
    tags_only: bool = False
    # The owner's own settings (a "follow_settings" tap): other names to match, and
    # the sections the follow is limited to. Empty `only` means every section.
    also: tuple[str, ...] = ()
    only: tuple[str, ...] = ()

    def as_dict(self) -> dict[str, Any]:
        out: dict[str, Any] = {"id": self.id, "label": self.label, "kind": self.kind,
                               "names": list(self.names)}
        for key, value in (("guarded", self.guarded), ("needs", self.needs), ("not", self.ignore),
                           ("also", self.also), ("only", self.only)):
            if value:
                out[key] = list(value)
        if self.tags_only:
            out["tags_only"] = True
        return out


def tapped_follow(value: str) -> Follow | None:
    """A follow made from a tapped name or tag that no existing follow covers."""
    name = normalise(value)
    if not name:
        return None
    return Follow(
        id=name.replace(" ", "-"), label=value.replace("_", " ").strip(), names=(name,),
        tags_only=len(name) < _SHORT,
    )


def covers(follow: Follow, value: str, *, with_also: bool = True) -> bool:
    """Is `value` (a tapped name) another way of writing this follow?

    `with_also=False` leaves out the owner's own extra names, to tell a follow's
    own name from one it was given.
    """
    name = normalise(value)
    known = (follow.label, follow.id, *follow.names, *follow.guarded,
             *(follow.also if with_also else ()))
    return bool(name) and any(normalise(k) == name for k in known)


class Matcher:
    """A set of follows, ready to be matched against many stories."""

    def __init__(self, follows: Sequence[Follow]) -> None:
        self._follows = [
            (f, _spaced(f.names), _spaced(f.also), _spaced(f.guarded), _spaced(f.needs),
             _spaced(f.ignore))
            for f in follows
        ]

    def match(
        self, title: str, summary: str, tags: Sequence[str], category: str | None = None
    ) -> dict[str, str]:
        """{follow id: where it was named}, for every follow the story names.

        `category` is the story's section. A follow limited to some sections is
        skipped for a story in another one; None applies no limit.
        """
        fields = (
            f" {normalise(title)} ",
            f" {normalise(summary)} ",
            # The bar keeps a name from running over from one tag into the next.
            " " + " | ".join(normalise(t) for t in tags) + " ",
        )
        found: dict[str, str] = {}
        for follow, names, also, guarded, needs, ignore in self._follows:
            if follow.only and category is not None and category not in follow.only:
                continue
            texts = fields
            if ignore:
                texts = tuple(_cut(text, ignore) for text in fields)  # type: ignore[assignment]
            if guarded and any(n in text for text in texts for n in needs):
                names = names + guarded
            for place, text in zip(PLACES, texts, strict=True):
                # A short tapped name only matches a tag; the other names match anywhere.
                wanted = also if follow.tags_only and place != "tag" else names + also
                if any(n in text for n in wanted):
                    found[follow.id] = place
                    break
        return found


def _cut(text: str, phrases: tuple[str, ...]) -> str:
    for phrase in phrases:
        while phrase in text:
            text = text.replace(phrase, " | ")
    return text


_BEATEN = ("loss to the", "loss to", "defeat to", "defeat by", "beaten by")


def passing(follow: Follow, place: str, title: str, summary: str) -> bool:
    """A name that is not what the story is about: a record being passed, or the side lost to.

    Only the new home page reads this. It does not change the match or the score.
    """
    heading, body = f" {normalise(title)} ", f" {normalise(summary)} "
    names = _spaced((*follow.names, *follow.also))
    if follow.kind == "person" and place == "title":
        record = " record " in heading or " records " in heading
        return record and not any(body.startswith(n) for n in names)
    if place == "summary":
        return any(f" {words}{name}" in body for words in _BEATEN for name in names)
    return False


def agreeing_interests(
    tags: Sequence[str], flagged: Sequence[str], interest_tags: Mapping[str, Sequence[str]]
) -> list[str]:
    """The flagged interests that one of the story's tags agrees with."""
    return [key for key in flagged if interest_agrees(tags, [key], interest_tags)]


def interest_agrees(
    tags: Sequence[str], flagged: Sequence[str], interest_tags: Mapping[str, Sequence[str]]
) -> bool:
    """The model flagged an interest and one of the story's tags is in that interest's list."""
    have = {normalise(t) for t in tags}
    return any(
        have & {normalise(t) for t in interest_tags.get(key, ())} for key in flagged
    )


def relevance(found: Mapping[str, str], agrees: bool) -> int:
    """3: a follow in the title. 2: in the summary or a tag. 1: an interest agrees. Else 0."""
    if "title" in found.values():
        return 3
    if found:
        return 2
    return 1 if agrees else 0
