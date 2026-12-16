"""Stage D: remove repeated text before anything is sampled, labeled or split.

    python -m pipeline.dedupe

Reads  data/interim/segments.jsonl   (what the crawler wrote; never modified)
Writes data/interim/deduped.jsonl    (same records, repeats removed, dup_count summed)

Two rules, applied in order:

1. Within a domain, text that repeats (across pages, or as a template such as
   "Only 3 left" / "Only 12 left" / "ends in 13 : 47 : 15") keeps one copy.
2. Across domains, the same template keeps one copy, so a sentence cannot sit in
   a training domain and a test domain at once. If a reserved test domain has
   the template, the reserved copy stays and the others are dropped, so
   the test set is never thinned to make room for training data.

The "template key" is text_key with every run of 0s collapsed to one 0
(text_key already turned every digit into 0), so numbers of any length match.
Output is deterministic: same input, same output.
"""
import csv
import hashlib
import json
import re
import sys
from collections import Counter, defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SEGMENTS = ROOT / "data" / "interim" / "segments.jsonl"
OUT = ROOT / "data" / "interim" / "deduped.jsonl"
URLS = ROOT / "pipeline" / "crawl" / "urls.csv"


def template_key(text_key: str) -> str:
    return re.sub(r"0+", "0", text_key)


def _pick(records: list[dict], key: str) -> dict:
    """A fair, repeatable choice among copies: no domain is favoured by its name."""
    return min(records, key=lambda r: hashlib.sha1(f"{key}|{r['domain']}".encode()).hexdigest())


def dedupe(records: list[dict], reserved: set[str]) -> tuple[list[dict], dict]:
    stats: dict = {"in": len(records), "domains_in": len({r["domain"] for r in records})}

    # 1. within each domain: first copy wins, dup_count adds up
    first: dict[tuple[str, str], dict] = {}
    for rec in records:
        k = (rec["domain"], template_key(rec["text_key"]))
        if k in first:
            first[k]["dup_count"] += rec["dup_count"]
        else:
            first[k] = {**rec}
    within = list(first.values())
    stats["after_within_domain"] = len(within)

    # 2. across domains
    by_key: dict[str, list[dict]] = defaultdict(list)
    for rec in within:
        by_key[template_key(rec["text_key"])].append(rec)
    kept: list[dict] = []
    dropped_for_reserved = 0
    for key, group in by_key.items():
        res = [r for r in group if r["domain"] in reserved]
        if res:
            kept.extend(res)  # one per reserved domain; train-side copies are dropped
            dropped_for_reserved += len(group) - len(res)
            continue
        winner = _pick(group, key)
        winner["dup_count"] = sum(r["dup_count"] for r in group)
        kept.append(winner)
    kept.sort(key=lambda r: (r["domain"], r["segment_id"]))
    stats["after_cross_domain"] = len(kept)
    stats["dropped_to_protect_reserved"] = dropped_for_reserved
    stats["domains_out"] = len({r["domain"] for r in kept})
    return kept, stats


def load_reserved(path: Path = URLS) -> set[str]:
    with open(path, newline="", encoding="utf-8") as f:
        return {r["domain"] for r in csv.DictReader(f) if r["reserved_for_test"] == "true"}


def top_templates(records: list[dict], reserved: set[str], n: int = 10) -> list[tuple[str, int]]:
    """The most repeated texts, counted only from non-reserved domains
    (never show text from the reserved test domains)."""
    counts: Counter = Counter()
    example: dict[str, str] = {}
    for r in records:
        if r["domain"] in reserved:
            continue
        k = template_key(r["text_key"])
        counts[k] += 1
        example.setdefault(k, r["text"])
    return [(example[k], c) for k, c in counts.most_common(n)]


def main() -> int:
    if not SEGMENTS.exists():
        print(f"No segments at {SEGMENTS}. Run the crawler first.", file=sys.stderr)
        return 1
    records = [
        json.loads(line)
        for line in SEGMENTS.read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]
    reserved = load_reserved()
    kept, stats = dedupe(records, reserved)
    OUT.parent.mkdir(parents=True, exist_ok=True)
    with open(OUT, "w", encoding="utf-8") as f:
        f.writelines(json.dumps(r, ensure_ascii=False) + "\n" for r in kept)
    print(f"{stats['in']} segments in, {stats['after_within_domain']} after within-domain dedupe, "
          f"{stats['after_cross_domain']} after cross-domain dedupe")
    print(f"domains: {stats['domains_in']} in, {stats['domains_out']} out; "
          f"{stats['dropped_to_protect_reserved']} non-reserved copies dropped "
          "because a reserved domain has the same text")
    print("most repeated texts (non-reserved domains only):")
    for text, count in top_templates(records, reserved):
        print(f"  {count:>5}  {text[:70]}")
    print(f"wrote {OUT}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
