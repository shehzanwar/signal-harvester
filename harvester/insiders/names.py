"""Names and titles as a reader would write them.

The SEC gives a person surname first, often in capitals. A person's name is turned round
only where the order is clear; anything doubtful keeps the SEC's order. A firm's name is
never reordered. Capitals are changed only in text that has no small letters, so a
spelling someone chose ("McDonald", "KNOT Offshore") is left alone.
"""
from __future__ import annotations

import re

_SUFFIXES = {"jr": "Jr.", "sr": "Sr.", "ii": "II", "iii": "III", "iv": "IV", "v": "V",
             "md": "MD", "phd": "PhD"}
# Words that belong to the surname after them: "Van Der Berg John".
_PARTICLES = {"van", "von", "de", "del", "della", "der", "den", "di", "da", "du", "la",
              "le", "st", "st.", "mac", "ter", "bin", "al", "dos", "das"}
# Kept in capitals. A word with no vowel (CRH, LLC, CFO) is kept that way too.
_CAPITALS = {"AG", "SA", "SE", "AB", "USA", "US", "UK", "AI", "REIT", "ETF", "IT", "HR",
             "II", "III", "IV", "LP", "LLP", "PLC", "CEO", "CIO", "COO", "CAO", "CLO",
             "CCO", "CMO", "CPO", "CTO", "EVP", "AVP", "IBM", "HCA", "AT&T", "N.V.",
             "S.A.", "L.P.", "L.L.C."}
_WORDS = {"INC": "Inc", "CO": "Co", "CORP": "Corp", "LTD": "Ltd", "MFG": "Mfg",
          "INTL": "Intl", "HLDGS": "Hldgs", "BD": "Bd", "SR": "Sr", "JR": "Jr", "MGMT": "Mgmt"}
_SMALL = {"of", "and", "the", "for", "de", "&"}
_STATE_TAG = re.compile(r"\s*/[A-Z]{2,3}/?$")  # EDGAR's "/KY/" after a company's name
# First names, to tell "Troim Tor Olav" (one surname) from "Sousa Mauad Bruno" (two) when a
# name of three words or more has no initial. One not listed here keeps the SEC's order.
_GIVEN = frozenset("""
adam alan alex alexander andrei andrew ann anne anthony barbara benjamin bernard brandon
brian bruce carl carlos catherine charles christian christine christopher daniel david
deborah dennis donald donna douglas edward elizabeth emily emma enrico eric erik evan
frank frederik gary george gerald gregory hans harold harvey heather helen henry jack
jacob james jane jason jeffrey jennifer jeremy jessica john jonathan jordan jose joseph
joshua juan julie justin karen katherine kathleen keith kelly kenneth kevin kimberly
kyle larry laura lauren lawrence linda lisa lourenco luis magnus margaret maria mark
martha martin mary matthew megan melissa michael michelle nancy nathan neil nicholas
nicole norman olav pablo pamela patricia patrick paul peter philip rachel raymond
rebecca richard robert roger ronald ryan samuel sandra sanjeev sarah scott sean sergey
sharon stephanie stephen steve steven susan teresa thomas timothy todd tor victoria
vincent walter william
""".split())


def _word(word: str, first: bool) -> str:
    bare = word.strip(",.;()").upper()
    if word.strip(",;()").upper() in _CAPITALS or bare in _CAPITALS:
        return word.upper()
    if any(c.isdigit() for c in word):  # "XV-3", "10X"
        return word
    if bare in _WORDS:
        return word.upper().replace(bare, _WORDS[bare])
    if bare.lower() in _SMALL and not first:
        return word.lower()
    if bare.isalpha() and len(bare) > 1 and not set(bare) & set("AEIOUY"):
        return word.upper()
    # Each part of "SMITH-JONES" and "O'BRIEN" starts with a capital; "Macy's" doesn't gain one.
    out = re.sub(r"[^\W\d_]+",
                 lambda m: m[0].lower() if m.start() and word[m.start() - 1] == "'" and len(m[0]) < 3
                 else m[0].capitalize(), word)
    return re.sub(r"\bMc([a-z])", lambda m: "Mc" + m[1].upper(), out)


def capitals(text: str, ticker: str = "") -> str:
    """Tidy a company name or a title written all in capitals (or all small).

    A short word that is the company's own ticker ("APA") is an abbreviation and stays.
    """
    text = _STATE_TAG.sub("", text)
    if text != text.upper() and text != text.lower():
        return text
    return " ".join(w if len(ticker) <= 3 and w == ticker else _word(w, i == 0)
                    for i, w in enumerate(text.split()))


def _name_word(word: str) -> str:
    if len(word.rstrip(".")) == 1:
        return word.rstrip(".").upper() + "."
    if word != word.upper() and word != word.lower():
        return word
    lower = word.lower()
    out = re.sub(r"[^\W\d_]+", lambda m: m[0].capitalize(), lower)
    return re.sub(r"\bMc([a-z])", lambda m: "Mc" + m[1].upper(), out)


def person(name: str, *, sure: bool = True) -> str:
    """"DUNLAP MICHAEL S" as "Michael S. Dunlap".

    `sure` is False where the filer may be a firm we didn't recognise (only a large
    holder, or a related filer): then the name is turned round only when it ends in a
    middle initial.
    """
    words = name.replace(",", " ").split()
    suffixes: list[str] = []
    while len(words) > 1 and words[-1].rstrip(".").lower() in _SUFFIXES:
        suffixes.insert(0, _SUFFIXES[words.pop().rstrip(".").lower()])
    initial = [len(w.rstrip(".")) == 1 for w in words]
    start = 0
    while start < len(words) - 1 and words[start].lower() in _PARTICLES:
        start += 1
    family, given = words[: start + 1], words[start + 1:]
    clear = (
        bool(given) and len(given) <= 3
        and not any(c.isdigit() or c in "&()/" for c in name)
        # A lone first letter, or an initial in the middle of three, reads either way.
        and not initial[0]
        and not (len(given) >= 2 and initial[start + 1] and not initial[-1])
        and (len(given) == 1 or initial[-1] or given[0].lower() in _GIVEN)
        and (sure or (initial[-1] and len(words) == 3))
    )
    ordered = given + family if clear else words
    return " ".join([_name_word(w) for w in ordered] + suffixes)
