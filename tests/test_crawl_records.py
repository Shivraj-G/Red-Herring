from datetime import UTC, datetime

from pipeline.crawl.records import (
    RawSegment,
    make_segment_id,
    page_hash,
    to_raw_segments,
)
from pipeline.schemas import make_text_key

TS = datetime(2026, 12, 14, 10, 0, tzinfo=UTC)
KW = {
    "domain": "example-shop.in",
    "site_category": "shopping",
    "country": "IN",
    "page_kind": "product",
    "final_url": "https://example-shop.in/products/shirt",
    "crawl_ts": TS,
}


def seg(text, **ctx):
    base = {"tag": "p", "inModal": False, "inButtonOrLink": False}
    return {"id": "x", "path": "x", "text": text, "ctx": {**base, **ctx}}


def test_segment_id_is_stable_and_well_formed():
    a = make_segment_id("a.com", "0123456789ab", "only 0 left")
    assert a == make_segment_id("a.com", "0123456789ab", "only 0 left")
    assert a.startswith("seg_") and len(a) == 16


def test_segment_id_changes_with_domain_page_or_text():
    base = make_segment_id("a.com", "0123456789ab", "only 0 left")
    assert base != make_segment_id("b.com", "0123456789ab", "only 0 left")
    assert base != make_segment_id("a.com", "ba9876543210", "only 0 left")
    assert base != make_segment_id("a.com", "0123456789ab", "only 0 right")


def test_page_hash_ignores_query_and_fragment_but_not_path():
    assert page_hash("https://a.com/p/1?x=1#top") == page_hash("https://a.com/p/1")
    assert page_hash("https://a.com/p/1") != page_hash("https://a.com/p/2")
    assert page_hash("https://a.com") == page_hash("https://a.com/")


def test_maps_extractor_output_to_records():
    extracted = [seg("Hurry! Offer ends in 02:14:59", role="alert", inModal=True, prevText="Add to cart")]
    records, stats = to_raw_segments(extracted, **KW)
    assert len(records) == 1 and stats == {"empty_key": 0, "invalid": 0}
    r = records[0]
    assert r.text_key == "hurry offer ends in 00 00 00" == make_text_key(r.text)
    assert r.context.in_modal is True and r.context.role == "alert"
    assert r.context.prev_text == "Add to cart"
    assert r.source == "crawl" and r.dup_count == 1 and r.crawl_ts == TS
    assert r.page_hash == page_hash(KW["final_url"])


def test_record_round_trips_through_json():
    records, _ = to_raw_segments([seg("Only 3 left in stock")], **KW)
    r = records[0]
    assert RawSegment.model_validate_json(r.model_dump_json()) == r


def test_same_text_key_on_one_page_becomes_one_record_with_a_count():
    extracted = [seg("Only 3 left"), seg("Only 4 left"), seg("Only 7 left"), seg("Free delivery")]
    records, _ = to_raw_segments(extracted, **KW)
    by_text = {r.text: r for r in records}
    assert len(records) == 2
    assert by_text["Only 3 left"].dup_count == 3
    assert by_text["Free delivery"].dup_count == 1


def test_digit_count_changes_the_key_so_stage_d_needs_its_own_template_key():
    """text_key maps EACH digit to 0, so "Only 3 left" -> "only 0 left" but
    "Only 12 left" -> "only 00 left". They are different keys. The PRD's stage D says
    these become one template, which needs a coarser key (collapse runs of 0).
    Recorded here so the gap is not forgotten when the dedupe stage is built."""
    records, _ = to_raw_segments([seg("Only 3 left"), seg("Only 12 left")], **KW)
    assert len(records) == 2


def test_text_with_nothing_but_punctuation_is_dropped():
    records, stats = to_raw_segments([seg("!!! ---"), seg("Real text")], **KW)
    assert [r.text for r in records] == ["Real text"]
    assert stats["empty_key"] == 1


def test_a_bad_segment_is_skipped_not_fatal():
    records, stats = to_raw_segments([seg("x" * 400), seg("Good one")], **KW)
    assert [r.text for r in records] == ["Good one"]
    assert stats["invalid"] == 1


def test_optional_context_fields_may_be_missing():
    records, _ = to_raw_segments([{"text": "No context at all", "ctx": {"tag": "p"}}], **KW)
    assert records[0].context.role is None and records[0].context.prev_text is None


def test_lone_surrogates_from_javascript_are_cleaned():
    records, _ = to_raw_segments([seg("Sale ends today", prevText="Hot \ud83d")], **KW)
    assert records[0].context.prev_text == "Hot "
    records[0].model_dump_json().encode("utf-8")  # must not raise
