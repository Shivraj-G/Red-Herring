"""Mark the domains reserved for the test sets.

Run before looking at any content from these sites:

    python -m pipeline.crawl.assign_reserved

Safe to re-run after growing urls.csv: domains already marked reserved stay
reserved, new ones are added to reach the target, and any domain listed in
seen_domains.txt (crawled or looked at during piloting) can never be reserved.

Selection is seeded and stratified by category, so it is reproducible and
every category is represented in the test sets. It ignores whatever flag the
CSV currently holds, so re-running always gives the same answer.
"""
import csv
import random
from collections import defaultdict
from pathlib import Path

CSV_PATH = Path(__file__).with_name("urls.csv")
SEED = 20261129
N_RESERVED = 80
SEEN_PATH = Path(__file__).with_name("seen_domains.txt")
FIELDS = ["domain", "category", "country", "reserved_for_test"]


def read_rows(path: Path = CSV_PATH) -> list[dict]:
    with open(path, newline="") as f:
        return list(csv.DictReader(f))


def quotas(counts: dict[str, int], total: int) -> dict[str, int]:
    """Split `total` across categories in proportion to their size
    (largest-remainder rounding), never giving a category more than it has."""
    n = sum(counts.values())
    exact = {c: total * k / n for c, k in counts.items()}
    out = {c: int(v) for c, v in exact.items()}
    leftover = total - sum(out.values())
    for c in sorted(exact, key=lambda c: (exact[c] - out[c], c), reverse=True)[:leftover]:
        out[c] += 1
    return out


def choose_reserved(rows: list[dict], seed: int = SEED, total: int = N_RESERVED) -> set[str]:
    by_cat = defaultdict(list)
    for r in rows:
        by_cat[r["category"]].append(r["domain"])
    rng = random.Random(seed)
    chosen: set[str] = set()
    q = quotas({c: len(v) for c, v in by_cat.items()}, total)
    for cat in sorted(by_cat):
        chosen.update(rng.sample(sorted(by_cat[cat]), q[cat]))
    return chosen


def read_seen(path: Path = SEEN_PATH) -> set[str]:
    if not path.exists():
        return set()
    lines = (ln.split("#")[0].strip().lower() for ln in path.read_text().splitlines())
    return {ln for ln in lines if ln}


def extend_reserved(
    rows: list[dict], seen: set[str], total: int, seed: int = SEED
) -> set[str]:
    """Keep every currently reserved domain, then top each category up to its
    quota from domains nobody has looked at. Raises if a reserved domain was seen."""
    kept = {r["domain"] for r in rows if r["reserved_for_test"] == "true"}
    contaminated = kept & seen
    if contaminated:
        raise ValueError(f"reserved domains were already seen: {sorted(contaminated)}")
    by_cat = defaultdict(list)
    for r in rows:
        by_cat[r["category"]].append(r["domain"])
    q = quotas({c: len(v) for c, v in by_cat.items()}, total)
    rng = random.Random(seed)
    chosen = set(kept)
    for cat in sorted(by_cat):
        have = len(kept & set(by_cat[cat]))
        pool = sorted(d for d in by_cat[cat] if d not in kept and d not in seen)
        need = min(max(0, q[cat] - have), len(pool))
        chosen.update(rng.sample(pool, need))
    return chosen


def main() -> None:
    rows = read_rows()
    seen = read_seen()
    if any(r["reserved_for_test"] == "true" for r in rows):
        reserved = extend_reserved(rows, seen, max(N_RESERVED, sum(
            r["reserved_for_test"] == "true" for r in rows)))
    else:
        reserved = choose_reserved([r for r in rows if r["domain"] not in seen])
    with open(CSV_PATH, "w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=FIELDS)
        w.writeheader()
        for r in rows:
            r["reserved_for_test"] = "true" if r["domain"] in reserved else "false"
            w.writerow(r)
    print(f"reserved {len(reserved)} of {len(rows)} domains (seed {SEED})")


if __name__ == "__main__":
    main()
