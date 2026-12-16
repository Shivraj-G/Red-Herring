
import pytest

from pipeline.crawl.assign_reserved import (
    CSV_PATH,
    SEEN_PATH,
    extend_reserved,
    read_rows,
    read_seen,
)


def grown(n_new=60):
    rows = read_rows()
    cats = ["shopping", "saas", "travel", "food", "ticketing"]
    for i in range(n_new):
        rows.append({"domain": f"new{i}.com", "category": cats[i % 5],
                     "country": "IN" if i % 2 else "GLOBAL", "reserved_for_test": "false"})
    return rows


def test_existing_reserved_stay_reserved_when_the_list_grows():
    rows = grown()
    before = {r["domain"] for r in rows if r["reserved_for_test"] == "true"}
    after = extend_reserved(rows, seen=set(), total=60)
    assert before <= after
    assert len(after) >= 55


def test_seen_domains_are_never_newly_reserved():
    rows = grown()
    seen = {r["domain"] for r in rows if r["reserved_for_test"] == "false"}
    seen -= {f"new{i}.com" for i in range(30)}  # leave some candidates unseen
    after = extend_reserved(rows, seen=seen, total=60)
    assert not (after & seen)


def test_a_seen_domain_that_is_already_reserved_is_an_error():
    rows = grown()
    reserved = next(r["domain"] for r in rows if r["reserved_for_test"] == "true")
    with pytest.raises(ValueError, match="already seen"):
        extend_reserved(rows, seen={reserved}, total=60)


def test_extending_is_deterministic():
    rows = grown()
    assert extend_reserved(rows, set(), 60) == extend_reserved(list(reversed(rows)), set(), 60)


def test_the_real_seen_list_does_not_overlap_the_real_reserved_set():
    seen = read_seen()
    assert len(seen) >= 20 and SEEN_PATH.exists()
    reserved = {r["domain"] for r in read_rows() if r["reserved_for_test"] == "true"}
    assert not (reserved & seen)
    assert CSV_PATH.exists()
