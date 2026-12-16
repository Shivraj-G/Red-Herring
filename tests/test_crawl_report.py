from pipeline.crawl.crawl_report import build_report, latest_per_domain, reason_of

URLS = [
    {"domain": "a.com", "category": "shopping", "country": "IN", "reserved_for_test": "false"},
    {"domain": "b.com", "category": "saas", "country": "US", "reserved_for_test": "false"},
    {"domain": "c.com", "category": "saas", "country": "US", "reserved_for_test": "false"},
    {"domain": "d.com", "category": "travel", "country": "GB", "reserved_for_test": "true"},
    {"domain": "e.com", "category": "food", "country": "IN", "reserved_for_test": "true"},
]


def seg(domain, kind="listing"):
    return {"domain": domain, "page_kind": kind}


def test_latest_record_per_domain_wins():
    log = [{"domain": "a.com", "status": "failed"}, {"domain": "a.com", "status": "ok"}]
    assert latest_per_domain(log)["a.com"]["status"] == "ok"


def test_reason_prefers_the_logged_reason_then_the_page_error():
    assert reason_of({"reason": "http_403"}) == "http_403"
    assert reason_of({"pages": [{"error": "net::ERR_NAME_NOT_RESOLVED"}]}).startswith("net::")
    assert reason_of({"pages": []}) == "(not recorded)"


def test_report_counts_statuses_reasons_and_yield():
    log = [
        {"domain": "a.com", "status": "ok", "pages": []},
        {"domain": "b.com", "status": "blocked", "reason": "http_403", "pages": []},
        {"domain": "c.com", "status": "robots_blocked", "reason": "robots_disallow", "pages": []},
    ]
    segs = [seg("a.com")] * 60
    text = build_report(log, segs, URLS)
    assert "Crawled 3 of 5 domains: blocked 1, ok 1, robots_blocked 1" in text
    assert "blocked (1): http_403 x1" in text
    assert "robots_blocked (1): robots_disallow x1" in text
    assert "Not yet crawled: 2 (2 of them reserved)" in text
    assert "shopping" in text and "1/1" in text
    assert "Non-reserved: 1/3 usable (33%)" in text
    assert "BELOW" in text  # 1 + about 1 is far under 150


def test_ok_domain_with_no_segments_is_not_counted_as_usable():
    log = [{"domain": "a.com", "status": "ok", "pages": []}]
    text = build_report(log, [], URLS)
    assert "Non-reserved: 0/1 usable (0%)" in text


def test_thin_domains_and_concentration_are_reported():
    log = [{"domain": "a.com", "status": "ok", "pages": []},
           {"domain": "b.com", "status": "ok", "pages": []}]
    segs = [seg("a.com")] * 100 + [seg("b.com")] * 5
    text = build_report(log, segs, URLS)
    assert "thin domains (< 50 segments): 1: b.com" in text
    assert "a.com 100" in text


def test_report_never_prints_segment_text():
    log = [{"domain": "a.com", "status": "ok", "pages": []}]
    segs = [{"domain": "a.com", "page_kind": "product", "text": "SECRET WORDS"}]
    assert "SECRET" not in build_report(log, segs, URLS)
