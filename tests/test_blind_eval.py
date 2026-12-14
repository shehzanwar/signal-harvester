"""Blind answer key: pool builder, split, loader, labelling session. Tiny fake stories only."""

import json
import sqlite3

import pytest

from harvester import blind_eval as be
from harvester.blind_label import Session, build_order


def _cand(i, feed="F0", day=1, tier="T3", cluster=None, title=None):
    return {
        "id": f"id{i:03d}", "feed_name": feed, "url": f"http://x/{i}",
        "published_at": f"2026-12-{day:02d}T10:00:00+00:00",
        "title": title or f"alpha{i} beta{i} gamma{i} delta{i}", "text": "body " * 30,
        "cluster_id": cluster, "prod_tier": tier, "feed_text": "",
    }


def test_strip_html_and_opening():
    assert be.strip_html("<p>Hi &amp; <b>bye</b></p>\n x") == "Hi & bye x"
    assert be.opening("a b c", 2) == "a b …"
    assert be.opening("a b", 2) == "a b"


def test_story_text_never_uses_model_fields():
    # Only the extracted text or the feed description are inputs.
    assert be.story_text(None, "<p>feed desc</p>") == "feed desc"
    assert be.story_text("x" * 250, "short") == "x" * 250


def test_keyword_rule():
    assert "war_attack" in be.keyword_groups("Missile strike hits city", "")
    assert "court" in be.keyword_groups("Supreme Court rules on case", "")
    assert be.keyword_groups("Ten lunch ideas", "tasty") == []


def test_build_pool_rules():
    cands = [_cand(i, feed=f"F{i % 12}", day=1 + i % 7, tier="T1" if i % 5 == 0 else "T3") for i in range(120)]
    cands.append(_cand(900, cluster="c", title="Same event headline words here"))
    cands.append(_cand(901, cluster="c", title="Different wording entirely nothing shared"))
    cands.append(_cand(902, title="Same event headline words here"))  # near-duplicate title
    stories, private = be.build_pool(
        cands, seed=3, n_flagged=30, n_random=20, t1_quota=10, excluded_ids={"id001"})
    ids = [s["id"] for s in stories]
    assert len(ids) == len(set(ids)) == 50
    assert "id001" not in ids
    assert not ({"id900", "id901"} <= set(ids))  # one per cluster
    assert not ({"id900", "id902"} <= set(ids))  # same headline
    assert max(sum(s["feed_name"] == f for s in stories) for f in {s["feed_name"] for s in stories}) <= 5
    # nothing tier-like leaks into what the page may show
    assert all(set(s) == set(be.STORY_KEYS) for s in stories)
    assert sum(p["prod_tier"] == "T1" for p in private) >= 10
    # deterministic for a seed
    again, _ = be.build_pool(cands, seed=3, n_flagged=30, n_random=20, t1_quota=10, excluded_ids={"id001"})
    assert [s["id"] for s in again] == ids


def test_read_candidates_uses_feed_text_not_model_summary(tmp_path):
    db = tmp_path / "c.db"
    con = sqlite3.connect(db)
    con.executescript(
        "CREATE TABLE articles(id,feed_name,url,published_at,title,extracted_text,summary,cluster_id);"
        "CREATE TABLE enrichments(article_id,tier,summary);")
    con.execute("INSERT INTO articles VALUES('a','F','u','2026-12-02T00:00:00+00:00','T',NULL,"
                "'<p>feed description that is long enough to keep around here, yes</p>',NULL)")
    con.execute("INSERT INTO enrichments VALUES('a','T2','MODEL SUMMARY')")
    con.commit()
    con.close()
    rows = be.read_candidates(db, "2026-12-01", "2026-12-10")
    assert rows[0]["text"].startswith("feed description")
    assert "MODEL SUMMARY" not in json.dumps(rows)


def test_order_repeats_spread_and_seeded():
    ids = [f"s{i}" for i in range(150)]
    o = build_order(ids, seed=5)
    assert len(o) == 160 and o == build_order(ids, seed=5)
    firsts = {}
    gaps = []
    for pos, x in enumerate(o):
        if x["repeat"]:
            gaps.append(pos - firsts[x["id"]])
        else:
            firsts[x["id"]] = pos
    assert len(gaps) == 10 and min(gaps) >= 20
    assert {x["id"] for x in o} == set(ids)


def test_labels_drift_and_back_fix():
    order = [{"id": "a", "repeat": False}, {"id": "b", "repeat": False}, {"id": "a", "repeat": True}]
    recs = [{"pos": 0, "label": "T1"}, {"pos": 1, "label": "T3"}, {"pos": 1, "label": "T2"},
            {"pos": 2, "label": "T2"}]
    assert be.final_labels(order, recs) == {"a": "T1", "b": "T2"}  # latest click at a position wins
    d = be.drift(order, recs)
    assert d["repeats"] == 1 and d["agree"] == 0
    assert d["disagreements"] == [{"id": "a", "first": "T1", "second": "T2"}]


def _labelled():
    stories = [_cand(i) for i in range(40)]
    labels = {s["id"]: ("T1" if i < 9 else "T2" if i < 18 else "T3" if i < 30 else "NOISE" if i < 37 else "NOT_ARTICLE")
              for i, s in enumerate(stories)}
    return stories, labels


def test_split_stratified_seeded_disjoint():
    stories, labels = _labelled()
    t, f = be.split_stories(stories, labels, seed=11)
    assert {s["id"] for s in t}.isdisjoint({s["id"] for s in f})
    assert len(t) + len(f) == 40
    for lab in be.LABELS:
        nt = sum(s["label"] == lab for s in t)
        nf = sum(s["label"] == lab for s in f)
        assert abs(nt - nf) <= 1, lab
    assert any(s["label"] == "NOT_ARTICLE" for s in t) and any(s["label"] == "NOT_ARTICLE" for s in f)
    assert (t, f) == be.split_stories(stories, labels, seed=11)
    assert (t, f) != be.split_stories(stories, labels, seed=12)


def _make_dir(tmp_path):
    stories, labels = _labelled()
    be.write_jsonl(tmp_path / "pool.jsonl", [{k: s[k] for k in be.STORY_KEYS} for s in stories])
    order = [{"id": s["id"], "repeat": False} for s in stories]
    (tmp_path / "order.json").write_text(json.dumps(order))
    (tmp_path / "labels.jsonl").write_text(
        "".join(json.dumps({"pos": i, "story_id": s["id"], "label": labels[s["id"]], "ts": "t"}) + "\n"
                for i, s in enumerate(stories)))
    return stories


def test_write_split_manifest_and_loader_gate(tmp_path, monkeypatch):
    _make_dir(tmp_path)
    m = be.write_split(tmp_path, seed=11)
    assert m["split_seed"] == 11 and m["counts"]["total"] == 40
    assert set(m["sha256"]) >= {"tuning.jsonl", "final.jsonl"}
    assert m["sha256"]["tuning.jsonl"] == be.sha256_file(tmp_path / "tuning.jsonl")
    assert abs(len(be.load_tuning(tmp_path)) - 20) <= 1
    monkeypatch.delenv(be.FINAL_ENV, raising=False)
    with pytest.raises(PermissionError):
        be.load_final(tmp_path)
    monkeypatch.setenv(be.FINAL_ENV, "1")
    assert abs(len(be.load_final(tmp_path)) - 20) <= 1
    (tmp_path / "tuning.jsonl").write_text("{}\n")  # edited after the split
    with pytest.raises(ValueError):
        be.load_tuning(tmp_path)


def test_split_refuses_unlabelled(tmp_path):
    _make_dir(tmp_path)
    lines = (tmp_path / "labels.jsonl").read_text().splitlines()
    (tmp_path / "labels.jsonl").write_text("\n".join(lines[:-3]) + "\n")
    with pytest.raises(ValueError):
        be.write_split(tmp_path, seed=1)


def test_session_saves_every_click_and_resumes(tmp_path):
    _make_dir(tmp_path)
    (tmp_path / "tiers.json").write_text(json.dumps({"T1": "a", "T2": "b", "T3": "c", "NOISE": "d"}))
    (tmp_path / "pool_manifest.json").write_text(json.dumps({"seed": 1}))
    (tmp_path / "labels.jsonl").unlink()
    s = Session(tmp_path)
    first = s.story(None)
    assert first["pos"] == 0 and set(first) >= {"source", "date", "title", "opening"}
    assert not any(k in first for k in ("tier", "summary", "score", "model"))
    s.label(0, "T2")
    assert len((tmp_path / "labels.jsonl").read_text().splitlines()) == 1
    assert Session(tmp_path).first_open() == 1  # resume
    with pytest.raises(ValueError):
        s.label(1, "bogus")


def test_default_dir_resolution(tmp_path, monkeypatch):
    monkeypatch.delenv("BLIND_DIR", raising=False)
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(be, "main_checkout", lambda: tmp_path / "main")
    with pytest.raises(FileNotFoundError, match="--dir"):
        be.default_dir()
    (tmp_path / "main" / be.REL_DIR).mkdir(parents=True)
    assert be.default_dir() == tmp_path / "main" / be.REL_DIR  # worktree -> main checkout
    (tmp_path / be.REL_DIR).mkdir(parents=True)
    assert be.default_dir() == be.REL_DIR  # a local one wins
    monkeypatch.setenv("BLIND_DIR", str(tmp_path / "x"))
    assert be.default_dir() == tmp_path / "x"
