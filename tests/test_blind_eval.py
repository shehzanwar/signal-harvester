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


def _claude_rows(n=40):
    labs = ["T1", "T2", "T3", "NOISE", "NOT_ARTICLE"]
    rows = [{"item": i, "id": f"id{i:03d}", "repeat": False, "label": labs[i % 5], "reason": f"why {i}", "ts": "t"}
            for i in range(n)]
    rows += [{"item": n + k, "id": f"id{k:03d}", "repeat": True, "label": rows[k]["label"] if k % 2 else "T3",
              "reason": "", "ts": "t"} for k in range(4)]
    return rows


def test_claude_self_agreement_and_review_set():
    rows = _claude_rows()
    sa = be.claude_self_agreement(rows)
    assert sa["repeats"] == 4 and sa["agree"] == 2 + (rows[0]["label"] == "T3") + (rows[2]["label"] == "T3")
    key = be.claude_key(rows)
    assert len(key) == 40
    rs = be.make_review_set(key, seed=9)
    crit = {i for i, v in key.items() if v["label"] in ("T1", "T2")}
    assert set(rs["critical_notable"]) == crit and len(rs["random"]) == 20
    assert set(rs["ids"]) == crit | set(rs["random"]) and not crit & set(rs["random"])
    assert rs == be.make_review_set(key, seed=9)


def _review_dir(tmp_path):
    stories = _make_dir(tmp_path)
    (tmp_path / "labels.jsonl").unlink()
    (tmp_path / "tiers.json").write_text(json.dumps({"T1": "a", "T2": "b", "T3": "c", "NOISE": "d"}))
    rows = _claude_rows()
    be.write_jsonl(tmp_path / "claude_labels.jsonl", rows)
    rs = be.make_review_set(be.claude_key(rows), seed=2)
    (tmp_path / "review_set.json").write_text(json.dumps(rs))
    return stories, rows, rs


def test_review_session_blind_then_disagreements(tmp_path):
    from harvester.blind_label import ReviewSession

    _, rows, rs = _review_dir(tmp_path)
    claude = be.claude_key(rows)
    s = ReviewSession(tmp_path)
    n = len(rs["ids"])
    first = s.story(None)
    assert first["total"] == n and "claude" not in first and "mine" not in first
    # agree on all but two
    wrong = set(rs["ids"][:2])
    for pos, sid in enumerate(rs["ids"]):
        s.label(pos, "NOISE" if sid in wrong and claude[sid]["label"] != "NOISE" else claude[sid]["label"])
    items = s.items()
    disagreements = [i for i, ph in items if ph == "final"]
    assert 0 < len(disagreements) <= 2
    nxt = s.story(None)
    assert nxt["pos"] == n and nxt["claude"]["reason"].startswith("why") and nxt["mine"]
    for k, sid in enumerate(disagreements):
        s.label(n + k, "T3")
    assert s.story(None)["finished"]
    key = be.key_labels(tmp_path)
    assert all(key[i] == {"label": "T3", "source": "owner"} for i in disagreements)
    unreviewed = [i for i in claude if i not in rs["ids"]]
    assert unreviewed and all(key[i]["source"] == "claude" and key[i]["label"] == claude[i]["label"] for i in unreviewed)
    ag = be.agreement(claude, be.read_review(tmp_path / "review_labels.jsonl"), rs["random"])
    assert ag["reviewed"] == 20 and 0 <= ag["agree"] <= 20
    with pytest.raises(ValueError):
        s.label(n + len(disagreements), "T1")  # beyond the list


def test_split_records_label_source(tmp_path):
    _, rows, rs = _review_dir(tmp_path)
    be.write_jsonl(tmp_path / "review_labels.jsonl", [
        {"ts": "t", "pos": 0, "story_id": rs["ids"][0], "phase": "blind", "label": "T3"},
        {"ts": "t", "pos": 1, "story_id": rs["ids"][0], "phase": "final", "label": "NOISE"}])
    m = be.write_split(tmp_path, seed=4)
    assert m["counts"]["label_source"]["owner"] == 1 and m["counts"]["label_source"]["claude"] == 39
    rows_out = be.load_tuning(tmp_path)
    assert {r["label_source"] for r in rows_out} <= {"owner", "claude"}
    assert "claude_labels.jsonl" in m["sha256"]


def test_merge_claude_labels(tmp_path):
    (tmp_path / "claude_batches").mkdir()
    (tmp_path / "claude_items.json").write_text(json.dumps([
        {"item": 0, "story_id": "a", "repeat": False}, {"item": 1, "story_id": "a", "repeat": True}]))
    (tmp_path / "claude_batches" / "out_01.jsonl").write_text(
        '{"item": 0, "label": "T2", "reason": "r"}\n{"item": 1, "label": "T3", "reason": "r"}\n')
    rows = be.merge_claude_labels(tmp_path)
    assert [r["repeat"] for r in rows] == [False, True]
    (tmp_path / "claude_batches" / "out_01.jsonl").write_text('{"item": 0, "label": "XX"}\n')
    with pytest.raises(ValueError):
        be.merge_claude_labels(tmp_path)


def _topup_dir(tmp_path, n=30):
    ids = [f"t{i:03d}" for i in range(n)]
    be.write_jsonl(tmp_path / "pool.jsonl", [
        {"id": i, "feed_name": "F", "url": f"u{i}", "published_at": "2026-12-01T00:00:00+00:00",
         "title": f"head {i}", "text": "body " * 20, "pool_source": "topup"} for i in ids]
        + [{"id": "old", "feed_name": "F", "url": "uo", "published_at": "2026-12-01T00:00:00+00:00",
            "title": "old", "text": "body " * 20}])
    (tmp_path / "tiers.json").write_text(json.dumps({"T1": "a", "T2": "b", "T3": "c", "NOISE": "d"}))
    return ids


def test_topup_batches_two_orders_and_merge(tmp_path):
    ids = _topup_dir(tmp_path)
    assert be.make_topup_batches(tmp_path, "a", 1) == 2 and be.make_topup_batches(tmp_path, "b", 2) == 2
    ia = [m["story_id"] for m in json.loads((tmp_path / "claude_items_a.json").read_text())]
    ib = [m["story_id"] for m in json.loads((tmp_path / "claude_items_b.json").read_text())]
    assert sorted(ia) == sorted(ib) == sorted(ids) and ia != ib  # old story left out, orders differ
    batch = (tmp_path / "claude_batches_a" / "batch_01.jsonl").read_text()
    assert "story_id" not in batch and "pool_source" not in batch
    for tag in "ab":  # label everything T3, except a few
        items = json.loads((tmp_path / f"claude_items_{tag}.json").read_text())
        out = tmp_path / f"out_{tag}"
        out.mkdir()
        be.write_jsonl(out / "out_01.jsonl", [
            {"item": m["item"], "label": "T2" if m["story_id"] == "t000" or (tag == "a" and m["story_id"] == "t001") else "T3",
             "reason": "r"} for m in items])
        be.merge_labeller(tmp_path, tag, out)
    ab = be.ab_key(tmp_path)
    assert ab["t000"]["label"] == "T2" and ab["t001"]["label"] is None and ab["t005"]["label"] == "T3"
    st = be.ab_stats(ab)
    assert st["n"] == 30 and st["agree"] == 29
    rs = be.make_topup_review_set(ab, seed=3)
    assert set(rs["ids"]) == {"t000", "t001"} and rs["ab_disagree"] == ["t001"]


def test_topup_review_and_key(tmp_path):
    from harvester.blind_label import ReviewSession

    ids = _topup_dir(tmp_path, 10)
    for tag in "ab":
        be.write_jsonl(tmp_path / f"claude_labels_{tag}.jsonl", [
            {"item": n, "id": i, "label": ("T2" if i == "t000" else "T1" if i == "t001" and tag == "b" else "T3"),
             "reason": f"{tag} reason", "ts": "t"} for n, i in enumerate(ids)])
    be.write_jsonl(tmp_path / "claude_labels.jsonl", [
        {"item": 0, "id": "old", "repeat": False, "label": "T3", "reason": "r", "ts": "t"}])
    rs = be.make_topup_review_set(be.ab_key(tmp_path), seed=1)
    (tmp_path / "review_set_topup.json").write_text(json.dumps(rs))
    s = ReviewSession(tmp_path, "topup")
    assert s.story(None)["total"] == 2 and "claude" not in s.story(None)
    # unresolved A/B split blocks the key until the owner decides
    assert "t001" not in be.key_labels(tmp_path)
    for pos, sid in enumerate(rs["ids"]):
        s.label(pos, "T2" if sid == "t000" else "T3")  # agrees with A=B on t000, differs from B on t001? A=T3,B=T1
    nxt = s.story(None)
    assert nxt["pos"] == 2 and "A: " in nxt["claude"]["label"] and "B: " in nxt["claude"]["label"]
    s.label(2, "T1")
    key = be.key_labels(tmp_path)
    assert key["t001"] == {"label": "T1", "source": "owner"}
    assert key["t000"]["source"] == "owner" and key["t005"] == {"label": "T3", "source": "claude_ab"}
    assert key["old"] == {"label": "T3", "source": "claude"}


def _ab_dir(tmp_path):
    ids = _topup_dir(tmp_path, 40)
    la = {i: "T1" if n < 8 else "T2" if n < 20 else "T3" for n, i in enumerate(ids)}
    lb = dict(la)
    lb["t002"], lb["t030"] = "T2", "T2"  # A/B differ on a Critical and on a T3
    for tag, lab in (("a", la), ("b", lb)):
        be.write_jsonl(tmp_path / f"claude_labels_{tag}.jsonl", [
            {"item": n, "id": i, "label": lab[i], "reason": f"{tag}-r", "ts": "t"} for n, i in enumerate(ids)])
    be.write_jsonl(tmp_path / "claude_labels.jsonl", [
        {"item": 0, "id": "old", "repeat": False, "label": "T3", "reason": "r", "ts": "t"}])
    return ids


def test_adjudication_key_and_spotcheck(tmp_path):
    from harvester.blind_label import ReviewSession

    _ab_dir(tmp_path)
    assert be.make_adj_batches(tmp_path, seed=1) == 1
    row = json.loads((tmp_path / "claude_batches_adj" / "batch_01.jsonl").read_text().splitlines()[0])
    assert set(row) == {"item", "source", "date", "title", "opening", "candidate_1", "candidate_2"}
    items = json.loads((tmp_path / "claude_items_adj.json").read_text())
    assert sorted(m["story_id"] for m in items) == ["t002", "t030"]
    assert "t002" not in be.key_labels(tmp_path)  # undecided until adjudicated
    out = tmp_path / "o"
    out.mkdir()
    be.write_jsonl(out / "out_01.jsonl", [{"item": m["item"], "label": "T1" if m["story_id"] == "t002" else "T3", "reason": "rule"} for m in items])
    be.merge_adj(tmp_path, out)
    key = be.key_labels(tmp_path)
    assert key["t002"] == {"label": "T1", "source": "claude_adj"} and key["t030"]["label"] == "T3"
    assert key["t005"] == {"label": "T1", "source": "claude_ab"} and key["old"]["source"] == "claude"
    sc = be.make_spotcheck_set(tmp_path, seed=5, n=15)
    assert len(sc["ids"]) == 15 and sc == be.make_spotcheck_set(tmp_path, seed=5, n=15)
    tk = be.topup_key(tmp_path)
    assert all(tk[i]["label"] in ("T1", "T2") for i in sc["ids"])
    assert sum(tk[i]["label"] == "T1" for i in sc["ids"]) >= 5
    (tmp_path / "review_set_spotcheck.json").write_text(json.dumps(sc))
    s = ReviewSession(tmp_path, "spotcheck")
    assert "claude" not in s.story(None)
    for pos, sid in enumerate(sc["ids"]):
        s.label(pos, "T3" if pos == 0 else tk[sid]["label"])
    nxt = s.story(None)
    assert nxt["pos"] == 15 and nxt["claude"]["reason"]  # the one disagreement comes back with the key's reason
    s.label(15, "T2")
    key = be.key_labels(tmp_path)
    assert key[sc["ids"][0]] == {"label": "T2", "source": "owner"}


_PROFILE = "tiers:\n  T1: >\n    crit text\n  T2: >\n    note text\n  T3: >\n    bg text\n"
_TEMPLATE = "intro\n- NOISE: promo,\n  listicles.\n\nRules:\n1. x\n"


def test_tiers_from_texts_file_and_ref(tmp_path):
    t = be.tiers_from_texts(_PROFILE, _TEMPLATE)
    assert t == {"T1": "crit text", "T2": "note text", "T3": "bg text", "NOISE": "promo, listicles."}
    (tmp_path / "p.yaml").write_text(_PROFILE)
    (tmp_path / "t.md").write_text(_TEMPLATE)
    assert be.load_tiers(profile=tmp_path / "p.yaml", template=tmp_path / "t.md") == t
    (tmp_path / "t.json").write_text(json.dumps(t))
    assert be.load_tiers(json_file=tmp_path / "t.json") == t
    (tmp_path / "bad.json").write_text(json.dumps({"T1": "x"}))
    with pytest.raises(ValueError):
        be.load_tiers(json_file=tmp_path / "bad.json")
    with pytest.raises(ValueError):
        be.tiers_from_texts(_PROFILE, "no noise paragraph")


def test_tiers_from_git_ref(tmp_path):
    import subprocess

    def git(*a):
        subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@t", *a], cwd=tmp_path, check=True, capture_output=True)

    git("init", "-q")
    (tmp_path / "configs" / "profiles").mkdir(parents=True)
    (tmp_path / "prompts").mkdir()
    (tmp_path / "configs/profiles/daily-briefing.yaml").write_text(_PROFILE)
    (tmp_path / "prompts/enrichment.md").write_text(_TEMPLATE)
    git("add", "-A")
    git("commit", "-qm", "v1")
    git("tag", "v1")
    (tmp_path / "prompts/enrichment.md").write_text(_TEMPLATE.replace("promo", "ads"))  # working tree moved on
    t = be.git_show("v1", "prompts/enrichment.md", cwd=tmp_path)
    assert "promo" in t
    assert be.tiers_from_texts(be.git_show("v1", "configs/profiles/daily-briefing.yaml", cwd=tmp_path), t)["NOISE"].startswith("promo")


def test_session_uses_named_tiers_file(tmp_path):
    from harvester.blind_label import Session

    _make_dir(tmp_path)
    (tmp_path / "labels.jsonl").unlink()
    (tmp_path / "pool_manifest.json").write_text(json.dumps({"seed": 1}))
    (tmp_path / "tiers.json").write_text(json.dumps({"T1": "old", "T2": "", "T3": "", "NOISE": ""}))
    (tmp_path / "tiers_v17.json").write_text(json.dumps({"T1": "new", "T2": "", "T3": "", "NOISE": ""}))
    assert Session(tmp_path).tiers["T1"] == "old"
    assert Session(tmp_path, "tiers_v17.json").tiers["T1"] == "new"


_TEMPLATE_V17 = ("- NOISE (losing it costs nothing): promo,\n  listicles.\n\nRules:\n"
                 "1. judge alone.\n   second line.\n2. meanings.\n3. summary.\n13. check numbers.\n14. no default T3.\n")


def test_tiers_with_rules_and_noise_heading(tmp_path):
    t = be.tiers_from_texts(_PROFILE, _TEMPLATE_V17, with_rules=True)
    assert t["NOISE"] == "promo, listicles."
    assert t["RULES"].splitlines() == ["1. judge alone. second line.", "2. meanings.", "13. check numbers.", "14. no default T3."]
    assert "RULES" not in be.tiers_from_texts(_PROFILE, _TEMPLATE_V17)
    with pytest.raises(ValueError):
        be.tiers_from_texts(_PROFILE, "- NOISE: x\n\nRules:\n1. a\n", with_rules=True)  # rules missing


def test_all_stories_batches_key_and_matrix(tmp_path):
    ids = _topup_dir(tmp_path, 6)  # 6 top-up + 1 old
    assert be.make_topup_batches(tmp_path, "a", 1, all_stories=True) == 1
    items = json.loads((tmp_path / "claude_items_a.json").read_text())
    assert len(items) == 7 and "old" in {m["story_id"] for m in items}
    for tag in "ab":
        be.write_jsonl(tmp_path / f"claude_labels_{tag}.jsonl", [
            {"item": n, "id": i, "label": "T2" if i == "old" else "T3", "reason": "r", "ts": "t"}
            for n, i in enumerate(ids + ["old"])])
    key = be.key_labels(tmp_path)  # no claude_labels.jsonl needed once A/B cover everything
    assert key["old"] == {"label": "T2", "source": "claude_ab"} and len(key) == 7
    m = be.key_matrix({"old": {"label": "T3"}, "x": {"label": "T1"}}, key)
    assert m == {"T3": {"T2": 1}}


def test_manifest_records_tier_text_commit(tmp_path):
    _make_dir(tmp_path)
    (tmp_path / "tiers_v17.json").write_text(json.dumps({"T1": "a", "T2": "b", "T3": "c", "NOISE": "d"}))
    (tmp_path / "tiers_v17.meta.json").write_text(json.dumps({"commit": "abc123"}))
    m = be.write_split(tmp_path, seed=1)
    assert m["tier_text"]["tiers_v17.json"]["commit"] == "abc123"
    assert m["tier_text"]["tiers_v17.json"]["sha256"] == be.sha256_file(tmp_path / "tiers_v17.json")


def test_second_server_on_same_port_is_refused():
    from harvester.blind_label import OneServer, _bind

    srv = OneServer(("127.0.0.1", 0), lambda *a: None)
    try:
        port = srv.server_address[1]
        with pytest.raises(SystemExit, match="already in use"):
            _bind("127.0.0.1", port, lambda *a: None)
    finally:
        srv.server_close()


def test_review_cli_flow(tmp_path):
    from harvester.blind_label import review_cli

    ids = _topup_dir(tmp_path, 4)
    for tag in "ab":
        be.write_jsonl(tmp_path / f"claude_labels_{tag}.jsonl", [
            {"item": n, "id": i, "label": "T2", "reason": "why", "ts": "t"} for n, i in enumerate(ids + ["old"])])
    be.write_jsonl(tmp_path / "claude_labels.jsonl", [{"item": 0, "id": "old", "repeat": False, "label": "T3", "reason": "r", "ts": "t"}])
    (tmp_path / "review_set_spotcheck.json").write_text(json.dumps({"ids": ids[:3]}))
    answers = iter(["x", "2", "3", "b", "1", "q"])  # junk ignored; back and redo; quit
    out = []
    review_cli(tmp_path, "spotcheck", input_fn=lambda _p: next(answers), print_fn=out.append)
    rv = be.read_review(tmp_path / "review_labels_spotcheck.jsonl")
    assert rv[ids[0]]["blind"] == "T2" and rv[ids[1]]["blind"] == "T1"  # redone after Back
    text = "\n".join(map(str, out))
    assert "Saved. Run the same command" in text and "claude" not in text.lower().split("second look")[0]
    answers = iter(["2", "3"])  # resume: only story 3 left, then the second-look round for differing answers
    review_cli(tmp_path, "spotcheck", input_fn=lambda _p: next(answers), print_fn=out.append)
    assert "SECOND LOOK" in "\n".join(map(str, out))
