"""Match-test scoring helpers (harvester/match_test.py). Synthetic pairs only."""
from __future__ import annotations

import json

import pytest

from harvester import match_test as mt


def test_confusion_counts_precision_recall():
    truth = {"a": True, "b": True, "c": False, "d": False}
    pred = {"a": True, "b": False, "c": True, "d": False}
    c = mt.confusion(pred, truth)
    assert (c["tp"], c["fp"], c["fn"], c["tn"]) == (1, 1, 1, 1)
    assert c["precision"] == 0.5 and c["recall"] == 0.5


def test_nothing_merged_has_full_precision_and_zero_recall():
    c = mt.confusion({"a": False}, {"a": True})
    assert c["precision"] == 1.0 and c["recall"] == 0.0


def test_best_threshold_prefers_the_lowest_one_that_keeps_precision():
    scores = {"p1": 0.9, "p2": 0.8, "p3": 0.7, "n1": 0.6, "p4": 0.5, "n2": 0.4}
    truth = {"p1": True, "p2": True, "p3": True, "p4": True, "n1": False, "n2": False}
    t, met = mt.best_threshold(scores, truth, min_precision=0.95)
    assert met and t == 0.7  # 0.5 would add a false merge (n1) first
    t2, met2 = mt.best_threshold(scores, truth, min_precision=0.7)
    assert met2 and t2 == 0.5


def test_best_threshold_reports_when_the_target_cannot_be_met():
    scores = {"n1": 0.9, "p1": 0.8}
    truth = {"n1": False, "p1": True}
    t, met = mt.best_threshold(scores, truth, min_precision=0.95)
    assert not met and t == 0.8  # best precision available among thresholds that merge something


def test_names_and_numbers_ignore_sentence_start_years_and_months():
    got = mt.names_and_numbers("Prices rose 3.5% in March 2026 says Reuters; Apple shares fell 120 points.")
    assert {"3.5", "120", "reuters", "apple"} <= got
    assert "march" not in got and "2026" not in got and "prices" not in got


def test_shares_name_or_number():
    assert mt.shares_name_or_number("Rates held, said Powell at 4.25 percent.", "Powell holds at 4.25")
    assert not mt.shares_name_or_number("A quiet day in the garden.", "Another story about weather today.")


def test_wire_copy_detects_the_same_text_and_not_a_rewrite():
    base = " ".join(f"word{i}" for i in range(60))
    assert mt.is_wire_copy(base, base + " extra tail words")
    assert not mt.is_wire_copy(base, " ".join(f"other{i}" for i in range(60)))


def test_wire_clusters_count_groups_and_extra_outlets():
    wire = " ".join(f"w{i}" for i in range(50))
    clusters = {
        "c1": [{"feed_name": "A", "text": wire}, {"feed_name": "B", "text": wire},
               {"feed_name": "C", "text": wire}],
        "c2": [{"feed_name": "A", "text": wire}, {"feed_name": "B", "text": "entirely different " * 30}],
        "c3": [{"feed_name": "A", "text": wire}, {"feed_name": "A", "text": wire}],  # one outlet twice
    }
    r = mt.wire_clusters(clusters)
    assert r["groups_with_wire_copies"] == 1 and r["extra_outlets_counted"] == 2


def test_grouping_decision_rule():
    a = {"precision": 0.90, "recall": 0.50}
    assert mt.grouping_decision(a, {"precision": 0.91, "recall": 0.55})   # beats both
    assert mt.grouping_decision(a, {"precision": 0.90, "recall": 0.60})   # +10 recall, equal precision
    assert not mt.grouping_decision(a, {"precision": 0.85, "recall": 0.90})  # more recall, worse precision
    assert not mt.grouping_decision(a, {"precision": 0.95, "recall": 0.50})  # precision alone is not enough


def _pool():
    pool, labels = {}, {}
    feeds = [f"F{i}" for i in range(12)]
    cases = list(mt.CASES)
    for n in range(240):
        pid = f"p{n:03d}"
        pool[pid] = {"feed_a": feeds[n % 12], "feed_b": feeds[(n * 5 + 1) % 12], "a_merged": n % 2 == 0}
        labels[pid] = {"pair_id": pid, "label": "same event" if n % 3 == 0 else "unrelated",
                       "case": cases[n % 9] if n % 2 == 0 else "none"}
    return pool, labels


def test_selection_covers_every_case_and_caps_each_feed():
    pool, labels = _pool()
    ids = mt.selected_pairs(pool, labels, n=100, seed=1)
    assert len(ids) == len(set(ids)) and len(ids) <= 100
    from collections import Counter
    cases = Counter(labels[i]["case"] for i in ids)
    assert all(cases[c] >= mt.MIN_PER_CASE for c in mt.CASES)
    feed_n = Counter()
    for i in ids:
        feed_n.update({pool[i]["feed_a"], pool[i]["feed_b"]})
    assert max(feed_n.values()) <= 10  # 10% of 100
    assert ids == mt.selected_pairs(pool, labels, n=100, seed=1)  # seeded


def test_read_labels_rejects_unknown_label_or_case(tmp_path):
    f = tmp_path / "labels.jsonl"
    f.write_text(json.dumps({"pair_id": "p1", "label": "maybe", "case": "none"}) + "\n")
    with pytest.raises(ValueError):
        mt.read_labels(f)
    f.write_text(json.dumps({"pair_id": "p1", "label": "same event", "case": "bogus"}) + "\n")
    with pytest.raises(ValueError):
        mt.read_labels(f)


def test_cv_threshold_scores_runs_on_separable_data():
    scores = {f"p{i}": 0.9 - i * 0.001 for i in range(30)} | {f"n{i}": 0.2 + i * 0.001 for i in range(30)}
    truth = {k: k.startswith("p") for k in scores}
    c = mt.cv_threshold_scores(scores, truth)
    assert c["precision"] >= 0.95 and c["recall"] == 1.0


def test_review_cli_saves_answers_resumes_and_reports(tmp_path):
    pairs = [{"pair_id": f"p{i}", "a": {"title": f"Title A{i}", "opening": "x"},
              "b": {"title": f"Title B{i}", "opening": "y"}} for i in range(3)]
    (tmp_path / "pool.jsonl").write_text("\n".join(json.dumps(p) for p in pairs))
    (tmp_path / "selected.json").write_text(json.dumps(["p0", "p1", "p2"]))
    (tmp_path / "labels.jsonl").write_text("\n".join(
        json.dumps({"pair_id": f"p{i}", "label": "same event", "case": "none"}) for i in range(3)))
    shown: list[str] = []
    answers = iter(["1", "q"])
    mt.review_cli(tmp_path, n=3, input_fn=lambda _: next(answers), print_fn=lambda *a: shown.append(" ".join(map(str, a))))
    assert len(mt.read_jsonl(tmp_path / "review.jsonl")) == 1
    assert not any("Claude said" in s and "unrelated" in s for s in shown)
    answers = iter(["1", "2"])
    mt.review_cli(tmp_path, n=3, input_fn=lambda _: next(answers), print_fn=lambda *a: shown.append(" ".join(map(str, a))))
    assert len(mt.read_jsonl(tmp_path / "review.jsonl")) == 3
    assert "agreements" in shown[-1]
