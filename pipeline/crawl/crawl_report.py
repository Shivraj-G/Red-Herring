"""Summarise a crawl: what worked, what was refused and why, and whether we have enough data.

    python -m pipeline.crawl.crawl_report

Reads data/interim/crawl_log.jsonl, data/interim/segments.jsonl and urls.csv.
It prints counts only, never page text, so it is safe to run on the reserved domains too.
"""
import csv
import json
import sys
from collections import Counter, defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
LOG = ROOT / "data" / "interim" / "crawl_log.jsonl"
SEGMENTS = ROOT / "data" / "interim" / "segments.jsonl"
URLS = Path(__file__).with_name("urls.csv")
TARGET_DOMAINS = 150  # PRD: at least this many domains with usable segments
THIN = 50  # fewer segments than this and a domain is barely worth having


def read_jsonl(path: Path) -> list[dict]:
    if not path.exists():
        return []
    lines = path.read_text(encoding="utf-8").splitlines()
    return [json.loads(ln) for ln in lines if ln.strip()]


def latest_per_domain(log: list[dict]) -> dict[str, dict]:
    out: dict[str, dict] = {}
    for rec in log:  # later lines win (a retried domain replaces its old record)
        out[rec["domain"]] = rec
    return out


def reason_of(rec: dict) -> str:
    if rec.get("reason"):
        return rec["reason"]
    for page in rec.get("pages", []):  # older logs: fall back to the page error
        if page.get("error"):
            return str(page["error"])[:60]
    return "(not recorded)"


def build_report(log: list[dict], segments: list[dict], urls: list[dict]) -> str:
    latest = latest_per_domain(log)
    meta = {u["domain"]: u for u in urls}
    reserved = {d for d, u in meta.items() if u["reserved_for_test"] == "true"}
    seg_counts = Counter(s["domain"] for s in segments)
    out: list[str] = []

    def say(line: str = "") -> None:
        out.append(line)

    status = Counter(r["status"] for r in latest.values())
    say(f"Crawled {len(latest)} of {len(urls)} domains: " + ", ".join(
        f"{k} {v}" for k, v in sorted(status.items())))
    pending = [d for d in meta if d not in latest]
    say(f"Not yet crawled: {len(pending)} "
        f"({len([d for d in pending if d in reserved])} of them reserved)")

    say()
    say("Refused or failed (never retried if blocked):")
    for st in ("blocked", "robots_blocked", "failed", "timeout"):
        group = sorted(d for d, r in latest.items() if r["status"] == st)
        if not group:
            continue
        reasons = Counter(reason_of(latest[d]) for d in group)
        say(f"  {st} ({len(group)}): " + ", ".join(f"{k} x{v}" for k, v in reasons.most_common()))
        say("    " + ", ".join(group))

    ok = {d for d, r in latest.items() if r["status"] == "ok" and seg_counts[d] > 0}
    say()
    say("Yield by category (domains with segments / domains crawled):")
    cats = sorted({u["category"] for u in urls})
    for cat in cats:
        crawled = [d for d in latest if meta.get(d, {}).get("category") == cat]
        good = [d for d in crawled if d in ok]
        segs = sum(seg_counts[d] for d in good)
        say(f"  {cat:<10} {len(good):>3}/{len(crawled):<3}  segments {segs}")

    nonres = [d for d in latest if d not in reserved]
    res = [d for d in latest if d in reserved]
    ok_non = len([d for d in nonres if d in ok])
    rate = ok_non / len(nonres) if nonres else 0.0
    say()
    say(f"Non-reserved: {ok_non}/{len(nonres)} usable ({rate:.0%})")
    if res:
        say(f"Reserved:     {len([d for d in res if d in ok])}/{len(res)} usable")
    else:
        projected = round(rate * len(reserved))
        say(f"Reserved not crawled yet; at {rate:.0%} about {projected} of {len(reserved)} will be usable")
        total = ok_non + projected
        verdict = "meets" if total >= TARGET_DOMAINS else "is BELOW"
        say(f"Projected usable domains: {total} ({verdict} the target of {TARGET_DOMAINS})")

    say()
    total = sum(seg_counts.values())
    say(f"Segments: {total} from {len(ok)} domains")
    if total:
        top = seg_counts.most_common(5)
        say("  top 5 domains: " + ", ".join(f"{d} {n}" for d, n in top)
            + f"  ({sum(n for _, n in top) / total:.0%} of all segments)")
        thin = sorted(d for d in ok if seg_counts[d] < THIN)
        say(f"  thin domains (< {THIN} segments): {len(thin)}"
            + (": " + ", ".join(thin) if thin else ""))
        kinds = Counter(s["page_kind"] for s in segments)
        say("  by page kind: " + ", ".join(f"{k} {v}" for k, v in kinds.most_common()))
        by_country: dict[str, int] = defaultdict(int)
        for d in ok:
            by_country[meta.get(d, {}).get("country", "?")] += 1
        say("  usable domains by country: " + ", ".join(
            f"{k} {v}" for k, v in sorted(by_country.items(), key=lambda kv: -kv[1])))
    return "\n".join(out)


def main() -> int:
    if not LOG.exists():
        print(f"No crawl log at {LOG}", file=sys.stderr)
        return 1
    with open(URLS, newline="", encoding="utf-8") as f:
        urls = list(csv.DictReader(f))
    print(build_report(read_jsonl(LOG), read_jsonl(SEGMENTS), urls))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
