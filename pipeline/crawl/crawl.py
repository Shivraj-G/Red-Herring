"""Polite, resumable crawler.

    export REDHERRING_CONTACT=you@example.com        # never committed
    (cd extension && npm run build:extractor)
    python -m pipeline.crawl.crawl --limit 20 --exclude-reserved    # pilot run
    python -m pipeline.crawl.crawl                                  # everything

Rules: obey robots.txt, one request per 3 s per domain, no logins, no form
submissions, no clicking, no retries against a block (403/429/...). A domain is
the unit of work: its segments and its log line are written together, so a
stopped crawl can be resumed and nothing is double-counted.
"""
import argparse
import asyncio
import csv
import json
import os
import random
import sys
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

from playwright.async_api import Error as PlaywrightError
from playwright.async_api import TimeoutError as PlaywrightTimeout
from playwright.async_api import async_playwright

from pipeline.crawl.pages import classify_page_kind, pick_links
from pipeline.crawl.politeness import RateLimiter, RobotsChecker, build_user_agent
from pipeline.crawl.records import RawSegment, page_hash, to_raw_segments

ROOT = Path(__file__).resolve().parents[2]
BLOCK_CODES = {401, 403, 429, 451}  # a site saying "go away": never retry, never evade
DONE_STATUSES = {"ok", "robots_blocked", "blocked"}  # resumed runs skip these


@dataclass
class CrawlConfig:
    user_agent: str
    csv_path: Path = ROOT / "pipeline" / "crawl" / "urls.csv"
    raw_dir: Path = ROOT / "data" / "raw"
    interim_dir: Path = ROOT / "data" / "interim"
    extractor_js: Path = ROOT / "extension" / "dist" / "extractor.js"
    pages_per_domain: int = 2
    concurrency: int = 2  # keeps memory low on an 8 GB laptop
    interval: float = 3.0  # seconds between requests to one domain
    goto_timeout_ms: int = 30_000
    idle_timeout_ms: int = 15_000
    page_timeout_s: float = 90.0
    retry_failed: bool = False
    start_url: Callable[[str], str] = field(default=lambda domain: f"https://{domain}/")

    @property
    def segments_path(self) -> Path:
        return self.interim_dir / "segments.jsonl"

    @property
    def log_path(self) -> Path:
        return self.interim_dir / "crawl_log.jsonl"


# ---------- choosing and resuming ----------


def load_rows(path: Path) -> list[dict[str, str]]:
    with open(path, newline="", encoding="utf-8") as f:
        return list(csv.DictReader(f))


def select_rows(
    rows: list[dict[str, str]],
    limit: int | None = None,
    exclude_reserved: bool = False,
    only_reserved: bool = False,
    seed: int = 0,
) -> list[dict[str, str]]:
    if exclude_reserved and only_reserved:
        raise ValueError("choose either exclude_reserved or only_reserved, not both")
    if exclude_reserved:
        rows = [r for r in rows if r["reserved_for_test"] != "true"]
    if only_reserved:
        rows = [r for r in rows if r["reserved_for_test"] == "true"]
    if limit is not None and limit < len(rows):
        rows = random.Random(seed).sample(rows, limit)
    return rows


def load_logged(log_path: Path) -> dict[str, str]:
    """domain -> status of its most recent log record."""
    logged: dict[str, str] = {}
    if log_path.exists():
        for line in log_path.read_text(encoding="utf-8").splitlines():
            if line.strip():
                rec = json.loads(line)
                logged[rec["domain"]] = rec["status"]
    return logged


def drop_unlogged(segments_path: Path, logged_domains: set[str]) -> int:
    """Remove segments of domains with no log record (a crash between the two writes,
    or a domain being retried). Returns how many lines were dropped."""
    if not segments_path.exists():
        return 0
    kept, dropped = [], 0
    for line in segments_path.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        if json.loads(line)["domain"] in logged_domains:
            kept.append(line)
        else:
            dropped += 1
    if dropped:
        segments_path.write_text("".join(k + "\n" for k in kept), encoding="utf-8")
    return dropped


def domains_to_crawl(
    rows: list[dict[str, str]], logged: dict[str, str], retry_failed: bool
) -> list[dict[str, str]]:
    todo = []
    for row in rows:
        status = logged.get(row["domain"])
        if status is None or (status not in DONE_STATUSES and retry_failed):
            todo.append(row)
    return todo


# ---------- one page ----------


@dataclass
class PageResult:
    url: str
    status: str  # ok | blocked | robots_blocked | failed | timeout
    final_url: str | None = None
    http_status: int | None = None
    extracted: list[dict[str, Any]] = field(default_factory=list)
    links: list[str] = field(default_factory=list)
    html: str = ""
    stats: dict[str, int] = field(default_factory=dict)
    error: str | None = None

    def summary(self, kept: int = 0) -> dict[str, Any]:
        return {
            "url": self.url,
            "final_url": self.final_url,
            "status": self.status,
            "http_status": self.http_status,
            "extracted": len(self.extracted),
            "kept": kept,
            "stats": self.stats,
            "error": self.error,
        }


_SCROLL_JS = """async ([maxSteps, pauseMs]) => {
  for (let i = 0; i < maxSteps; i++) {
    window.scrollBy(0, window.innerHeight);
    await new Promise((r) => setTimeout(r, pauseMs));
    if (window.scrollY + window.innerHeight >= document.documentElement.scrollHeight - 2) break;
  }
  window.scrollTo(0, 0);
}"""


async def _route(route) -> None:
    # Images, video and fonts are not text: skipping them saves bandwidth and memory.
    if route.request.resource_type in {"image", "media", "font"}:
        await route.abort()
    else:
        await route.continue_()


async def _load_page(context, url: str, cfg: CrawlConfig, extractor_source: str) -> PageResult:
    page = await context.new_page()
    page.on("dialog", lambda d: asyncio.ensure_future(d.dismiss()))
    try:
        resp = await page.goto(url, wait_until="load", timeout=cfg.goto_timeout_ms)
        code = resp.status if resp else None
        if code is not None and code >= 400:
            status = "blocked" if code in BLOCK_CODES else "failed"
            return PageResult(url, status, page.url, code, error=f"http {code}")
        try:
            await page.wait_for_load_state("networkidle", timeout=cfg.idle_timeout_ms)
        except PlaywrightTimeout:
            pass  # busy pages (ads, polling) never go idle: the cap is expected
        await page.evaluate(_SCROLL_JS, [12, 250])  # trigger lazy-loaded content
        await page.evaluate(f"(function(){{{extractor_source}\n}})()")
        result = await page.evaluate("() => window.__RedHerring.extractSegments(document)")
        links = await page.evaluate(
            """() => Array.from(document.querySelectorAll('a[href]')).map((a) => {
                try { return new URL(a.getAttribute('href'), document.baseURI).href; }
                catch (e) { return null; }
            }).filter((u) => typeof u === 'string')"""
        )
        return PageResult(
            url, "ok", page.url, code, result["segments"], links,
            await page.content(), result["stats"],
        )
    except PlaywrightTimeout:
        return PageResult(url, "timeout", error="navigation timeout")
    except PlaywrightError as err:
        return PageResult(url, "failed", error=str(err).splitlines()[0][:200])
    finally:
        await page.close()


# ---------- one domain ----------


@dataclass
class DomainResult:
    status: str
    pages: list[dict[str, Any]]
    segments: list[RawSegment]
    reason: str | None = None  # why a domain was robots_blocked / blocked / failed


def _save_raw(cfg: CrawlConfig, domain: str, result: PageResult, ts: datetime) -> None:
    cfg.raw_dir.mkdir(parents=True, exist_ok=True)
    stem = f"{domain}__{page_hash(result.final_url or result.url)}"
    (cfg.raw_dir / f"{stem}.html").write_text(result.html, encoding="utf-8")
    meta = {"url": result.url, "final_url": result.final_url, "ts": ts.isoformat()}
    (cfg.raw_dir / f"{stem}.meta.json").write_text(json.dumps(meta), encoding="utf-8")


async def crawl_domain(
    browser, row: dict[str, str], cfg: CrawlConfig, limiter: RateLimiter,
    robots: RobotsChecker, extractor_source: str,
) -> DomainResult:
    domain = row["domain"]
    start = cfg.start_url(domain)
    pages: list[dict[str, Any]] = []
    segments: list[RawSegment] = []

    async def polite_wait(url: str) -> None:
        delay = await robots.crawl_delay(url)
        await limiter.wait(urlsplit(url).netloc, delay)

    if not robots.is_cached(start):
        await limiter.wait(urlsplit(start).netloc)
    if not await robots.can_fetch(start):
        reason = await robots.block_reason(start)
        return DomainResult(
            "robots_blocked", [{"url": start, "status": "robots_blocked"}], [], reason
        )

    context = await browser.new_context(
        user_agent=cfg.user_agent, viewport={"width": 1366, "height": 768},
        accept_downloads=False,
    )
    await context.route("**/*", _route)
    try:
        queue = [(start, True)]
        domain_status = "failed"
        reason: str | None = None
        while queue:
            url, is_home = queue.pop(0)
            if not is_home and not await robots.can_fetch(url):
                pages.append({"url": url, "status": "robots_blocked"})
                continue
            await polite_wait(url)
            try:
                result = await asyncio.wait_for(
                    _load_page(context, url, cfg, extractor_source), cfg.page_timeout_s
                )
            except TimeoutError:
                result = PageResult(url, "timeout", error="page took too long")
            ts = datetime.now(UTC)
            kept: list[RawSegment] = []
            if result.status == "ok":
                final = result.final_url or url
                kept, extra = to_raw_segments(
                    result.extracted, domain=domain, site_category=row["category"],
                    country=row["country"], page_kind=classify_page_kind(final, is_home),
                    final_url=final, crawl_ts=ts,
                )
                result.stats.update(extra)
                segments.extend(kept)
                _save_raw(cfg, domain, result, ts)
                domain_status = "ok"
                if is_home:
                    for link in pick_links(result.links, final, cfg.pages_per_domain - 1):
                        queue.append((link, False))
            pages.append(result.summary(len(kept)))
            if is_home and result.status == "blocked":
                domain_status = "blocked"  # the site said no: stop, do not retry or evade
                reason = f"http_{result.http_status}"
                break
            if is_home and result.status != "ok":
                reason = result.error or result.status
    finally:
        await context.close()
    return DomainResult(domain_status, pages, segments, None if domain_status == "ok" else reason)


# ---------- the whole run ----------


def _append_domain(cfg: CrawlConfig, domain: str, result: DomainResult) -> None:
    """Segments first, then the log line. The log line is what marks a domain as done."""
    cfg.interim_dir.mkdir(parents=True, exist_ok=True)
    if result.segments:
        with open(cfg.segments_path, "a", encoding="utf-8") as f:
            f.writelines(seg.model_dump_json() + "\n" for seg in result.segments)
            f.flush()
            os.fsync(f.fileno())
    record = {
        "domain": domain, "status": result.status,
        "ts": datetime.now(UTC).isoformat(), "pages": result.pages,
    }
    if result.reason:
        record["reason"] = result.reason
    with open(cfg.log_path, "a", encoding="utf-8") as f:
        f.write(json.dumps(record) + "\n")
        f.flush()
        os.fsync(f.fileno())


async def run(cfg: CrawlConfig, rows: list[dict[str, str]]) -> dict[str, int]:
    if not cfg.extractor_js.exists():
        raise FileNotFoundError(
            f"{cfg.extractor_js} not found. Build it: (cd extension && npm run build:extractor)"
        )
    extractor_source = cfg.extractor_js.read_text(encoding="utf-8")
    cfg.interim_dir.mkdir(parents=True, exist_ok=True)

    logged = load_logged(cfg.log_path)
    dropped = drop_unlogged(cfg.segments_path, set(logged) - _retrying(logged, cfg))
    if dropped:
        print(f"dropped {dropped} segments from unfinished domains")
    todo = domains_to_crawl(rows, logged, cfg.retry_failed)
    print(f"{len(todo)} to crawl, {len(rows) - len(todo)} already done")

    limiter = RateLimiter(cfg.interval)
    robots = RobotsChecker(cfg.user_agent)
    sem = asyncio.Semaphore(cfg.concurrency)
    write_lock = asyncio.Lock()
    counts: dict[str, int] = {}
    done = 0

    async with async_playwright() as pw:
        browser = await pw.chromium.launch()

        async def worker(row: dict[str, str]) -> None:
            nonlocal done
            async with sem:
                try:
                    result = await crawl_domain(
                        browser, row, cfg, limiter, robots, extractor_source
                    )
                except Exception as err:  # noqa: BLE001  one bad site must not stop the crawl
                    result = DomainResult("failed", [{"status": "failed", "error": repr(err)[:200]}], [])
                async with write_lock:
                    _append_domain(cfg, row["domain"], result)
                    done += 1
                    counts[result.status] = counts.get(result.status, 0) + 1
                    print(f"[{done}/{len(todo)}] {row['domain']} {result.status}"
                          f"{' (' + result.reason + ')' if result.reason else ''} "
                          f"pages={len(result.pages)} segments={len(result.segments)}")

        try:
            await asyncio.gather(*(worker(r) for r in todo))
        finally:
            await browser.close()
    return counts


def _retrying(logged: dict[str, str], cfg: CrawlConfig) -> set[str]:
    """Domains whose old results will be redone (so their old segments are dropped)."""
    if not cfg.retry_failed:
        return set()
    return {d for d, s in logged.items() if s not in DONE_STATUSES}


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawTextHelpFormatter)
    ap.add_argument("--limit", type=int, help="crawl a random sample of this many domains")
    ap.add_argument("--exclude-reserved", action="store_true",
                    help="skip the reserved test domains (use for the pilot run)")
    ap.add_argument("--only-reserved", action="store_true")
    ap.add_argument("--pages-per-domain", type=int, default=2)
    ap.add_argument("--retry-failed", action="store_true",
                    help="retry domains that failed or timed out (never retries blocked ones)")
    ap.add_argument("--seed", type=int, default=0)
    args = ap.parse_args(argv)

    try:
        cfg = CrawlConfig(
            user_agent=build_user_agent(),
            pages_per_domain=args.pages_per_domain,
            retry_failed=args.retry_failed,
        )
    except RuntimeError as err:
        print(err, file=sys.stderr)
        return 2
    rows = select_rows(
        load_rows(cfg.csv_path), args.limit, args.exclude_reserved, args.only_reserved, args.seed
    )
    counts = asyncio.run(run(cfg, rows))
    print("finished:", counts)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
