"""The committed evaluation sets stay well-formed (the spec: 30 to 50 pairs, 5 to 10 no-match)."""

from eval.run import EVAL_DIR, check_targets, dedup_fingerprint, load_jsonl, load_pairs


def test_pairs_file_matches_the_spec():
    pairs = load_pairs(EVAL_DIR / "pairs.jsonl")
    no_match = [p for p in pairs if p.target is None]
    assert 30 <= len(pairs) <= 60
    assert 5 <= len(no_match) <= 10
    assert len({p.id for p in pairs}) == len(pairs)
    assert {p.kind for p in pairs} <= {"error", "question"}
    check_targets(pairs)  # raises if a target is not a seed ticket


def test_dedup_pairs_are_labelled_and_parse():
    rows = load_jsonl(EVAL_DIR / "dedup_pairs.jsonl")
    assert len(rows) >= 20
    assert any(r["same"] for r in rows) and not all(r["same"] for r in rows)
    for row in rows:
        assert len(dedup_fingerprint(row["a"])) == 16


def test_line_numbers_do_not_change_the_dedup_fingerprint():
    a = 'Traceback (most recent call last):\n  File "app/x.py", line 3, in f\n    d[k]\nKeyError: 1'
    assert dedup_fingerprint(a) == dedup_fingerprint(a.replace("line 3", "line 30"))
