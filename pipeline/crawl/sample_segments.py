"""Read crawled segments by eye (the doc's "read 100 random segments" step).

    python -m pipeline.crawl.sample_segments                 # 100 random segments + a summary
    python -m pipeline.crawl.sample_segments --per-domain 8  # up to 8 from EACH domain
    python -m pipeline.crawl.sample_segments --n 40 --seed 7
    python -m pipeline.crawl.sample_segments --match "hurry|only \\d+ left|ends|last chance"

--match keeps only segments whose text matches the regex (case-insensitive). It is the
"lexical" stream from the PRD: a cheap way to find the rare segments worth labeling.

Each line:  domain  page_kind  tag  flags | text      (B = in a button/link, M = in a modal)
Only run this on domains you are allowed to look at: never on the reserved test domains.
"""
import argparse
import json
import random
import re
import statistics
import sys
from collections import Counter, defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
DEFAULT_PATH = ROOT / "data" / "interim" / "segments.jsonl"


def load(path: Path) -> list[dict]:
    return [
        json.loads(line)
        for line in path.read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]


def sample(records: list[dict], n: int, seed: int = 0, per_domain: int | None = None) -> list[dict]:
    rng = random.Random(seed)
    if per_domain is None:
        return rng.sample(records, min(n, len(records)))
    by_domain: dict[str, list[dict]] = defaultdict(list)
    for r in records:
        by_domain[r["domain"]].append(r)
    picked: list[dict] = []
    for domain in sorted(by_domain):
        group = by_domain[domain]
        picked.extend(rng.sample(group, min(per_domain, len(group))))
    return picked


def summarize(records: list[dict]) -> dict:
    lengths = [len(r["text"]) for r in records]
    return {
        "segments": len(records),
        "domains": dict(Counter(r["domain"] for r in records).most_common()),
        "page_kinds": dict(Counter(r["page_kind"] for r in records)),
        "tags": dict(Counter(r["context"]["tag"] for r in records).most_common(8)),
        "in_button_or_link": sum(r["context"]["in_button_or_link"] for r in records),
        "in_modal": sum(r["context"]["in_modal"] for r in records),
        "median_length": statistics.median(lengths) if lengths else 0,
    }


def format_line(r: dict, width: int = 110) -> str:
    ctx = r["context"]
    flags = ("B" if ctx["in_button_or_link"] else "-") + ("M" if ctx["in_modal"] else "-")
    text = r["text"] if len(r["text"]) <= width else r["text"][: width - 1] + "…"
    return f"{r['domain']:<20} {r['page_kind']:<8} {ctx['tag']:<7} {flags} | {text}"


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawTextHelpFormatter)
    ap.add_argument("--path", type=Path, default=DEFAULT_PATH)
    ap.add_argument("--n", type=int, default=100)
    ap.add_argument("--per-domain", type=int)
    ap.add_argument("--seed", type=int, default=0)
    ap.add_argument("--match", help="only segments whose text matches this regex")
    args = ap.parse_args(argv)

    if not args.path.exists():
        print(f"{args.path} not found. Run the crawler first.", file=sys.stderr)
        return 2
    records = load(args.path)
    if not records:
        print("No segments in the file.", file=sys.stderr)
        return 2

    if args.match:
        try:
            pattern = re.compile(args.match, re.IGNORECASE)
        except re.error as err:
            print(f"Bad --match regex: {err}", file=sys.stderr)
            return 2
        total = len(records)
        records = [r for r in records if pattern.search(r["text"])]
        print(f"{len(records)} of {total} segments match {args.match!r}")
        if not records:
            return 0

    summary = summarize(records)
    print(f"{summary['segments']} segments from {len(summary['domains'])} domains")
    print("per domain:", ", ".join(f"{d} {n}" for d, n in summary["domains"].items()))
    print("page kinds:", summary["page_kinds"], "| tags:", summary["tags"])
    print(f"in button/link: {summary['in_button_or_link']}, in modal: {summary['in_modal']}, "
          f"median length: {summary['median_length']} chars\n")
    for r in sample(records, args.n, args.seed, args.per_domain):
        print(format_line(r))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
