import csv
from collections import Counter

import pytest
import tldextract
from pydantic import TypeAdapter

from pipeline.crawl.assign_reserved import (
    CSV_PATH,
    N_RESERVED,
    choose_reserved,
    quotas,
    read_rows,
)
from pipeline.schemas import Country, SiteCategory

_tld = tldextract.TLDExtract(suffix_list_urls=())  # bundled list, no network


@pytest.fixture(scope="module")
def rows():
    return read_rows()


def test_header_is_exact():
    with open(CSV_PATH, newline="") as f:
        assert next(csv.reader(f)) == ["domain", "category", "country", "reserved_for_test"]


def test_exactly_200_rows(rows):
    assert len(rows) == 200


def test_no_duplicate_domains(rows):
    domains = [r["domain"] for r in rows]
    assert len(domains) == len(set(domains))


def test_domains_are_bare_registrable_domains(rows):
    for r in rows:
        d = r["domain"]
        assert d == d.lower() and "/" not in d and ":" not in d, d
        assert _tld(d).top_domain_under_public_suffix == d, f"{d} is not a registrable domain"


def test_categories_are_valid(rows):
    valid = {c.value for c in SiteCategory}
    assert {r["category"] for r in rows} <= valid


def test_countries_are_valid(rows):
    adapter = TypeAdapter(Country)
    for r in rows:
        adapter.validate_python(r["country"])


def test_reserved_flag_is_true_or_false(rows):
    assert {r["reserved_for_test"] for r in rows} <= {"true", "false"}


def test_exactly_40_reserved(rows):
    assert sum(r["reserved_for_test"] == "true" for r in rows) == N_RESERVED


def test_every_category_has_reserved_domains(rows):
    categories = {r["category"] for r in rows}
    reserved = {r["category"] for r in rows if r["reserved_for_test"] == "true"}
    assert categories == reserved


def test_both_india_and_global_sites_are_reserved(rows):
    reserved = {r["country"] for r in rows if r["reserved_for_test"] == "true"}
    assert "IN" in reserved
    assert reserved - {"IN"}


def test_mix_of_indian_and_global_sites(rows):
    countries = Counter(r["country"] for r in rows)
    assert countries["IN"] >= 40
    assert sum(v for k, v in countries.items() if k != "IN") >= 40


def test_reserved_flags_match_the_seeded_selection(rows):
    """The flags in the file must be exactly what the script produces, so
    nobody can hand-edit which domains are reserved."""
    expected = choose_reserved(rows)
    actual = {r["domain"] for r in rows if r["reserved_for_test"] == "true"}
    assert actual == expected


def test_selection_is_deterministic(rows):
    assert choose_reserved(rows) == choose_reserved(list(reversed(rows)))


def test_selection_changes_with_seed(rows):
    assert choose_reserved(rows, seed=1) != choose_reserved(rows, seed=2)


def test_quotas_sum_and_cap():
    q = quotas({"a": 80, "b": 40, "c": 30, "d": 25, "e": 25}, 40)
    assert sum(q.values()) == 40
    assert all(0 < v <= c for v, c in zip(q.values(), [80, 40, 30, 25, 25]))
