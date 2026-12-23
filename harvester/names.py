"""One spelling for each name the model lists in a story, for counting (rising.py, history.py).

The model writes the same person several ways: "Trump", "President Trump",
"Donald Trump", "donald trump". Here they become one: titles are removed, the
profile's `joined_names` are applied, and a lone surname joins a full name when
exactly one full name in the same stretch of days ends in it.
"""
from __future__ import annotations

import re
from collections import Counter
from collections.abc import Iterable, Mapping, Sequence

from harvester.follows import normalise

# Only titles that leave a person's name behind. "King" and "Prince" stay: "King
# Charles" without its first word is not a name.
_TITLE = re.compile(
    r"^(?:(?i:former|ex|us|u\.s\.|uk|israeli|british|french|russian|chinese|indian)[\s-]+)*"
    r"(?i:vice[\s-]president|president(?:-elect)?|prime minister|secretary[\s-]general|"
    r"secretary of (?:state|defen[cs]e)|(?:treasury|commerce|defen[cs]e|health|interior|energy) secretary|"
    r"(?:house )?speaker|senate majority leader|senator|sen\.|representative|rep\.|governor|gov\.|"
    r"chancellor|mayor|sir|dr\.?)"
    # What follows must look like a name, so "President's Cup" is left alone.
    r"\s+(?=[A-ZÀ-Þ])"
)

# A lone word never joins a longer name that has one of these in it: "Madrid" is
# not Real Madrid and "Africa" is not South Africa.
_NOT_A_PERSON = frozenset("""
    new north south east west northern southern eastern western central greater real saudi
    united sri saint san los the of and for in on at city county council court department
    ministry police party committee commission federation association agency bank league
    cup world championship house office administration government union states america
    kingdom republic island university college institute school group news times journal
    club camp fc inc corp company network studios games
""".split())
# Places that are also surnames, or the last word of a name ("Ali France",
# "Michael B. Jordan"): on its own the word means the place.
_PLACES = frozenset("""
    africa america argentina asia australia austin austria belgium berlin boston brazil
    britain canada carolina chicago china cuba dallas denver egypt england europe florida
    france gaza georgia germany ghana houston india indiana iran iraq ireland israel italy
    japan jordan kenya korea lebanon london lyon madrid mexico miami milan moscow nepal
    paris poland portugal qatar russia scotland serbia spain sudan sweden sydney syria
    texas tokyo turkey ukraine venezuela virginia wales washington yemen
""".split())


def clean(raw: str) -> str:
    """The name as written, without underscores, stray spaces or a title."""
    name = " ".join(raw.replace("_", " ").split()).strip(" .,;:")
    # U.S. keeps its last dot.
    if re.search(r"(?:\b\w\.){2,}\s*$", raw):
        name += "."
    return _TITLE.sub("", name)


def _could_be_a_person(name: str, key: str) -> bool:
    words = key.split()
    return (2 <= len(words) <= 4 and not set(words) & _NOT_A_PERSON and "," not in name
            and not any(c.isdigit() for c in name))


class Tidier:
    """Built from every mention in a stretch of days, then asked about one at a time.

    `mentions` holds a name once for each story that lists it: the commonest
    spelling is the one shown.
    """

    def __init__(
        self, mentions: Iterable[str], joined: Mapping[str, Sequence[str]] | None = None
    ) -> None:
        self._joined: dict[str, str] = {}
        self._spellings: dict[str, set[str]] = {}
        labels: dict[str, str] = {}
        for label, others in (joined or {}).items():
            key = normalise(label)
            labels[key] = label
            for name in (label, *others):
                self._joined[normalise(name)] = key
                self._spellings.setdefault(key, set()).add(normalise(name))

        spellings: dict[str, Counter[str]] = {}
        lone: set[str] = set()
        for raw in mentions:
            name = clean(raw)
            key = normalise(name)
            if not key:
                continue
            key = self._joined.get(key, key)
            spellings.setdefault(key, Counter())[name] += 1
            if " " not in key and len(key) >= 3 and name[:1].isupper() and "'" not in name and "’" not in name:
                lone.add(key)

        self._shown = {
            # Capitals first ("andy burnham" loses), then the commonest, then the
            # alphabet, so the same stories always give the same spelling.
            key: min(seen, key=lambda n: (not any(c.isupper() for c in n), -seen[n], n))
            for key, seen in spellings.items()
        }
        self._shown.update(labels)

        by_last: dict[str, list[str]] = {}
        for key in spellings:
            if _could_be_a_person(self._shown[key], key):
                by_last.setdefault(key.rsplit(" ", 1)[1], []).append(key)
        self._surnames = {}
        for word in lone - labels.keys() - _PLACES:
            full = by_last.get(word, ())
            # Only one person that week, and written in full at least as often as
            # not: a common word that happens to end a rare name stays its own.
            if len(full) == 1 and sum(spellings[full[0]].values()) >= sum(spellings[word].values()):
                self._surnames[word] = full[0]

    def key(self, raw: str) -> str:
        """What two ways of writing a name share. Empty for no name."""
        key = normalise(clean(raw))
        key = self._joined.get(key, key)
        return self._surnames.get(key, key)

    def shown(self, key: str) -> str:
        return self._shown.get(key, key)

    def in_headline(self, key: str, headline: str) -> bool:
        """Does the headline say the name, one of its other spellings, or its last
        word alone ("Lutnick", "Chargers") when that word can't mean something else?"""
        said = {key, *self._spellings.get(key, ())}
        words = key.split()
        if len(words) > 1 and len(words[-1]) > 3 and words[-1] not in _NOT_A_PERSON | _PLACES:
            said.add(words[-1])
        text = f" {normalise(headline)} "
        return any(f" {n} " in text for n in said)

    def keys(self, raw_names: Iterable[str]) -> set[str]:
        """The names one story lists, each once."""
        return {k for raw in raw_names if len(k := self.key(raw)) > 1 and not k.isdigit()}
