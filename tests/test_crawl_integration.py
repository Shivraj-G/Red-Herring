"""End-to-end crawler tests: real Chromium against a local server.

Skipped automatically if Chromium or the extractor bundle is not available:
    python -m playwright install chromium
    (cd extension && npm run build:extractor)
"""
import asyncio
import json
from itertools import pairwise
from pathlib import Path

import pytest

from pipeline.crawl.crawl import CrawlConfig, run

EXTRACTOR = Path(__file__).resolve().parents[1] / "extension" / "dist" / "extractor.js"
INTERVAL = 0.4  # fast for tests; production uses 3.0
UA = "RedHerringResearchBot/0.1 (research crawler; contact: tester@example.com)"


@pytest.fixture(scope="module", autouse=True)
def _need_browser():
    if not EXTRACTOR.exists():
        pytest.skip("extension/dist/extractor.js not built (npm run build:extractor)")
    sync_api = pytest.importorskip("playwright.sync_api")
    try:
        with sync_api.sync_playwright() as p:
            p.chromium.launch().close()
    except Exception as err:  # noqa: BLE001
        pytest.skip(f"Chromium not available: {err}")


HOME = """<html><body>
  <h1>Welcome to the shop</h1>
  <p>Hurry! Offer ends in 02:14:59</p>
  <p style="display:none">Secret hidden banner</p>
  <script>var x = "script text must not be read";</script>
  <button>No thanks, I hate saving money</button>
  <a href="/products/shirt">Red shirt</a>
  <a href="/login">Log in</a>
  <a href="/private/area">Private</a>
  <a href="https://example.org/products/elsewhere">Other site</a>
</body></html>"""

PRODUCT = "<html><body><p>Only 2 left in stock</p><p>128 people bought this today</p></body></html>"


def make_site(site):
    site.routes.update({
        "/": (200, HOME),
        "/products/shirt": (200, PRODUCT),
        "/login": (200, "<p>login page</p>"),
        "/private/area": (200, "<p>should never be fetched</p>"),
        "/robots.txt": (200, "User-agent: *\nDisallow: /private\n", "text/plain"),
    })


def config(tmp_path, site, **kw):
    return CrawlConfig(
        user_agent=UA, csv_path=tmp_path / "urls.csv", raw_dir=tmp_path / "raw",
        interim_dir=tmp_path / "interim", extractor_js=EXTRACTOR, interval=INTERVAL,
        start_url=lambda domain: site.base + "/", goto_timeout_ms=10_000,
        idle_timeout_ms=1_000, **kw,
    )


ROW = {"domain": "localshop.test", "category": "shopping", "country": "IN", "reserved_for_test": "false"}


def lines(path):
    return [json.loads(x) for x in path.read_text(encoding="utf-8").splitlines() if x.strip()]


def test_crawls_a_site_politely_and_writes_segments(tmp_path, site):
    make_site(site)
    cfg = config(tmp_path, site)
    counts = asyncio.run(run(cfg, [ROW]))
    assert counts == {"ok": 1}

    # Only the pages it should have fetched: robots.txt, the home page, one product page.
    assert site.paths() == ["/robots.txt", "/", "/products/shirt"]
    assert all("tester@example.com" in ua for _, _, ua in site.requests)

    # Politeness: at least the interval between consecutive requests to the same site.
    times = [t for t, _, _ in site.requests]
    gaps = [b - a for a, b in pairwise(times)]
    assert all(g >= INTERVAL - 0.05 for g in gaps), gaps

    segs = lines(cfg.segments_path)
    texts = {s["text"] for s in segs}
    assert {"Hurry! Offer ends in 02:14:59", "No thanks, I hate saving money",
            "Only 2 left in stock", "128 people bought this today"} <= texts
    assert "Secret hidden banner" not in texts
    assert not any("script text" in t for t in texts)

    kinds = {s["text"]: s["page_kind"] for s in segs}
    assert kinds["Hurry! Offer ends in 02:14:59"] == "landing"
    assert kinds["Only 2 left in stock"] == "product"
    button = next(s for s in segs if s["text"].startswith("No thanks"))
    assert button["context"]["in_button_or_link"] is True
    assert {s["domain"] for s in segs} == {"localshop.test"}
    assert {s["site_category"] for s in segs} == {"shopping"}

    log = lines(cfg.log_path)
    assert len(log) == 1 and log[0]["status"] == "ok" and len(log[0]["pages"]) == 2

    # Raw snapshots are saved with their metadata.
    html_files = list(cfg.raw_dir.glob("*.html"))
    assert len(html_files) == 2
    assert all(f.with_suffix(".meta.json").exists() for f in html_files)


def test_never_fetches_pages_robots_txt_disallows(tmp_path, site):
    make_site(site)
    asyncio.run(run(config(tmp_path, site, pages_per_domain=5), [ROW]))
    assert "/private/area" not in site.paths()
    assert "/login" not in site.paths()


def test_robots_disallow_all_means_nothing_but_robots_is_fetched(tmp_path, site):
    make_site(site)
    site.routes["/robots.txt"] = (200, "User-agent: *\nDisallow: /\n", "text/plain")
    cfg = config(tmp_path, site)
    assert asyncio.run(run(cfg, [ROW])) == {"robots_blocked": 1}
    assert site.paths() == ["/robots.txt"]
    assert not cfg.segments_path.exists()


def test_a_403_is_respected_once_with_no_retry_and_no_other_pages(tmp_path, site):
    make_site(site)
    site.routes["/"] = (403, "<p>Access denied</p>")
    cfg = config(tmp_path, site)
    assert asyncio.run(run(cfg, [ROW])) == {"blocked": 1}
    assert site.counts["/"] == 1
    assert site.paths() == ["/robots.txt", "/"]
    # even with --retry-failed, a block is final
    cfg2 = config(tmp_path, site, retry_failed=True)
    asyncio.run(run(cfg2, [ROW]))
    assert site.counts["/"] == 1


def test_resume_does_not_recrawl_finished_domains(tmp_path, site):
    make_site(site)
    cfg = config(tmp_path, site)
    asyncio.run(run(cfg, [ROW]))
    requests_after_first = len(site.requests)
    n_segments = len(lines(cfg.segments_path))

    asyncio.run(run(cfg, [ROW]))
    assert len(site.requests) == requests_after_first
    assert len(lines(cfg.segments_path)) == n_segments


def test_failed_domain_is_retried_only_on_request_and_not_duplicated(tmp_path, site):
    make_site(site)
    site.routes["/"] = lambda n: (500, "boom") if n == 1 else (200, HOME)
    cfg = config(tmp_path, site)
    assert asyncio.run(run(cfg, [ROW])) == {"failed": 1}

    assert asyncio.run(run(cfg, [ROW])) == {}  # default: leave failures alone
    assert site.counts["/"] == 1

    retry = config(tmp_path, site, retry_failed=True)
    assert asyncio.run(run(retry, [ROW])) == {"ok": 1}
    segs = lines(cfg.segments_path)
    assert len(segs) == len({s["segment_id"] for s in segs})  # no duplicates after retry
    assert lines(cfg.log_path)[-1]["status"] == "ok"


def test_unfinished_domain_segments_are_cleaned_up_on_resume(tmp_path, site):
    """Simulate a crash between writing segments and writing the log line."""
    make_site(site)
    cfg = config(tmp_path, site)
    cfg.interim_dir.mkdir(parents=True)
    cfg.segments_path.write_text(json.dumps({"domain": "localshop.test", "text": "stale"}) + "\n")
    asyncio.run(run(cfg, [ROW]))
    texts = [s["text"] for s in lines(cfg.segments_path)]
    assert "stale" not in texts and "Only 2 left in stock" in texts


def test_crawl_refuses_to_start_without_the_extractor_bundle(tmp_path, site):
    cfg = config(tmp_path, site)
    cfg.extractor_js = tmp_path / "missing.js"
    with pytest.raises(FileNotFoundError, match="build:extractor"):
        asyncio.run(run(cfg, [ROW]))


def _last_log(cfg):
    return [json.loads(line) for line in cfg.log_path.read_text().splitlines()][-1]


def test_log_says_robots_disallow(tmp_path, site):
    make_site(site)
    site.routes["/robots.txt"] = (200, "User-agent: *\nDisallow: /\n", "text/plain")
    cfg = config(tmp_path, site)
    asyncio.run(run(cfg, [ROW]))
    assert _last_log(cfg)["reason"] == "robots_disallow"


def test_log_says_robots_txt_itself_was_forbidden(tmp_path, site):
    make_site(site)
    site.routes["/robots.txt"] = (403, "no", "text/plain")
    cfg = config(tmp_path, site)
    asyncio.run(run(cfg, [ROW]))
    assert _last_log(cfg)["reason"] == "robots_http_403"


def test_log_says_the_page_returned_403(tmp_path, site):
    make_site(site)
    site.routes["/"] = (403, "<p>Access denied</p>")
    cfg = config(tmp_path, site)
    asyncio.run(run(cfg, [ROW]))
    assert _last_log(cfg)["reason"] == "http_403"


def test_ok_domains_have_no_reason(tmp_path, site):
    make_site(site)
    cfg = config(tmp_path, site)
    asyncio.run(run(cfg, [ROW]))
    assert "reason" not in _last_log(cfg)


def test_svg_links_and_self_clobbering_forms_do_not_fail_the_page(tmp_path, site):
    make_site(site)
    site.routes["/"] = (200, """<html><body>
      <p>Welcome to the shop, plain text here</p>
      <svg width="20" height="20"><a href="/products/svg-link"><text y="10">icon link</text></a></svg>
      <form><input name="ownerDocument"><input name="children"><img name="localName">
        <span>Text inside a clobbered form</span></form>
      <a href="/products/shirt">Red shirt</a>
    </body></html>""")
    cfg = config(tmp_path, site)
    assert asyncio.run(run(cfg, [ROW])) == {"ok": 1}
    texts = [json.loads(ln)["text"] for ln in cfg.segments_path.read_text().splitlines()]
    assert "Welcome to the shop, plain text here" in texts
