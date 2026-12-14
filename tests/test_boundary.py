"""Contrast pairs (tests/boundary): synthetic article pairs where one fact flips the tier.

The structure test always runs. The model run needs a llama-server and the owner's GPU OK:
    pytest tests/test_boundary.py -v -m slow
"""
from __future__ import annotations

import json
import time
from pathlib import Path

import pytest

BOUNDARY_DIR = Path(__file__).parent / "boundary"
PROFILE = "configs/profiles/daily-briefing.yaml"
_TIERS = {"T1", "T2", "T3", "NOISE"}


def _files():
    return sorted(BOUNDARY_DIR.glob("*.json"))


def _load(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


def test_pairs_are_synthetic_labelled_and_flip_the_tier():
    files = _files()
    assert len(files) == 40
    pairs: dict[str, list[dict]] = {}
    for f in files:
        d = _load(f)
        assert d["synthetic"] is True, f.name
        assert "SYNTHETIC" in d["notice"], f.name
        assert d["url"].startswith("https://synthetic.invalid/"), f.name
        assert d["expected"]["tier"] in _TIERS, f.name
        assert d["title"] and d["extracted_text"], f.name
        pairs.setdefault(d["pair"], []).append(d)
    assert len(pairs) == 20
    for pid, members in pairs.items():
        assert len(members) == 2, pid
        assert members[0]["expected"]["tier"] != members[1]["expected"]["tier"], f"{pid}: the pair does not flip"
        assert members[0]["flips"] == members[1]["flips"], pid
    ids = [_load(f)["id"] for f in files]
    assert len(set(ids)) == len(ids)


def test_thin_pair_bodies_are_under_the_warning_length():
    for f in _files():
        d = _load(f)
        if d["pair"].endswith("thin_small_quake_vs_deadly_quake"):
            assert len(d["extracted_text"]) < 120


@pytest.fixture(scope="session")
def cfg():
    from harvester.config import load_profile
    return load_profile(PROFILE)


@pytest.fixture(scope="session")
def enrich_client(cfg):
    from harvester.enrich.client import EnrichmentClient
    return EnrichmentClient(cfg)


@pytest.mark.slow
@pytest.mark.parametrize("path", _files(), ids=lambda p: p.stem)
def test_boundary_pair_member(path: Path, enrich_client, cfg) -> None:
    data = _load(path)
    expected = data.pop("expected")
    for extra in ("synthetic", "pair", "rule", "flips", "notice"):
        data.pop(extra, None)
    result = enrich_client.enrich(data, cfg)
    time.sleep(2)
    got = result.get("model_tier") or result["tier"]
    assert got == expected["tier"], (
        f"expected={expected['tier']!r} got={got!r}\ntitle: {data['title'][:80]}\n"
        f"rationale: {result.get('tier_rationale', '')}"
    )
