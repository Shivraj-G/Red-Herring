import json

import pytest

from pipeline.crawl.assign_reserved import CSV_PATH
from pipeline.crawl.crawl import (
    domains_to_crawl,
    drop_unlogged,
    load_logged,
    load_rows,
    select_rows,
)


def rows(n_reserved=2, n_open=6):
    out = [{"domain": f"r{i}.com", "category": "shopping", "country": "IN", "reserved_for_test": "true"}
           for i in range(n_reserved)]
    out += [{"domain": f"o{i}.com", "category": "travel", "country": "US", "reserved_for_test": "false"}
            for i in range(n_open)]
    return out


# ---------- selecting domains ----------


def test_exclude_reserved_removes_test_domains():
    assert all(r["reserved_for_test"] == "false" for r in select_rows(rows(), exclude_reserved=True))


def test_only_reserved_keeps_just_test_domains():
    assert {r["domain"] for r in select_rows(rows(), only_reserved=True)} == {"r0.com", "r1.com"}


def test_cannot_ask_for_both():
    with pytest.raises(ValueError):
        select_rows(rows(), exclude_reserved=True, only_reserved=True)


def test_limit_is_a_seeded_random_sample():
    a = select_rows(rows(), limit=3, seed=1)
    assert len(a) == 3 and a == select_rows(rows(), limit=3, seed=1)
    assert a != select_rows(rows(), limit=3, seed=2)


def test_pilot_sample_never_touches_reserved_domains_in_the_real_csv():
    sample = select_rows(load_rows(CSV_PATH), limit=20, exclude_reserved=True)
    assert len(sample) == 20
    assert all(r["reserved_for_test"] == "false" for r in sample)


# ---------- the log ----------


def write_log(path, records):
    path.write_text("".join(json.dumps(r) + "\n" for r in records), encoding="utf-8")


def test_load_logged_uses_the_latest_status_per_domain(tmp_path):
    log = tmp_path / "log.jsonl"
    write_log(log, [{"domain": "a.com", "status": "failed"}, {"domain": "a.com", "status": "ok"},
                    {"domain": "b.com", "status": "blocked"}])
    assert load_logged(log) == {"a.com": "ok", "b.com": "blocked"}


def test_load_logged_with_no_file_is_empty(tmp_path):
    assert load_logged(tmp_path / "missing.jsonl") == {}


def test_resume_skips_finished_domains():
    logged = {"o0.com": "ok", "o1.com": "robots_blocked", "o2.com": "blocked"}
    todo = domains_to_crawl(rows(), logged, retry_failed=False)
    assert {r["domain"] for r in todo} == {"r0.com", "r1.com", "o3.com", "o4.com", "o5.com"}


def test_failed_domains_are_skipped_unless_retrying():
    logged = {"o0.com": "failed"}
    assert "o0.com" not in {r["domain"] for r in domains_to_crawl(rows(), logged, retry_failed=False)}
    assert "o0.com" in {r["domain"] for r in domains_to_crawl(rows(), logged, retry_failed=True)}


def test_blocked_domains_are_never_retried_even_with_retry_failed():
    logged = {"o0.com": "blocked", "o1.com": "robots_blocked"}
    todo = {r["domain"] for r in domains_to_crawl(rows(), logged, retry_failed=True)}
    assert "o0.com" not in todo and "o1.com" not in todo


# ---------- repairing after a crash ----------


def test_drop_unlogged_removes_segments_from_unfinished_domains(tmp_path):
    seg = tmp_path / "segments.jsonl"
    lines = [{"domain": "a.com", "text": "one"}, {"domain": "b.com", "text": "two"},
             {"domain": "a.com", "text": "three"}]
    seg.write_text("".join(json.dumps(x) + "\n" for x in lines), encoding="utf-8")
    assert drop_unlogged(seg, {"a.com"}) == 1
    kept = [json.loads(line) for line in seg.read_text().splitlines()]
    assert [k["text"] for k in kept] == ["one", "three"]


def test_drop_unlogged_leaves_a_clean_file_untouched(tmp_path):
    seg = tmp_path / "segments.jsonl"
    seg.write_text(json.dumps({"domain": "a.com"}) + "\n", encoding="utf-8")
    before = seg.read_text()
    assert drop_unlogged(seg, {"a.com"}) == 0
    assert seg.read_text() == before


def test_drop_unlogged_with_no_file_does_nothing(tmp_path):
    assert drop_unlogged(tmp_path / "nope.jsonl", set()) == 0
