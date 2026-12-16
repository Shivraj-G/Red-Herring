import json

from pipeline.crawl.records import RawSegment, make_segment_id, page_hash
from pipeline.dedupe import dedupe, template_key, top_templates
from pipeline.schemas import make_text_key


def rec(domain, text, page="/", dup=1):
    tk = make_text_key(text)
    ph = page_hash(page)
    return {
        "segment_id": make_segment_id(domain, ph, tk), "text": text, "text_key": tk,
        "domain": domain, "site_category": "shopping", "country": "IN", "page_kind": "listing",
        "page_hash": ph, "context": {"tag": "p", "in_modal": False, "in_button_or_link": False},
        "source": "crawl", "dup_count": dup, "crawl_ts": "2026-12-16T10:00:00Z",
    }


def texts(records):
    return sorted((r["domain"], r["text"]) for r in records)


def test_template_key_collapses_digit_runs():
    assert template_key(make_text_key("Only 3 left")) == template_key(make_text_key("Only 12 left"))
    assert template_key(make_text_key("Only 3 left")) != template_key(make_text_key("Only left"))
    assert template_key(make_text_key("ends in 13 : 47 : 15")) == template_key(
        make_text_key("ends in 02 : 38 : 51"))


def test_same_text_on_several_pages_of_one_domain_keeps_one_with_summed_count():
    out, stats = dedupe([rec("a.com", "Free shipping today", "/x"),
                         rec("a.com", "Free shipping today", "/y"),
                         rec("a.com", "Free shipping today", "/z", dup=3)], reserved=set())
    assert len(out) == 1 and out[0]["dup_count"] == 5
    assert stats["after_within_domain"] == 1


def test_numeric_variants_within_a_domain_collapse_to_the_first():
    out, _ = dedupe([rec("a.com", "Only 3 left"), rec("a.com", "Only 12 left"),
                     rec("a.com", "Only left")], reserved=set())
    assert texts(out) == [("a.com", "Only 3 left"), ("a.com", "Only left")]


def test_same_text_on_two_train_domains_keeps_one_copy_and_adds_counts():
    out, _ = dedupe([rec("a.com", "Hurry, offer ends soon"), rec("b.com", "Hurry, offer ends soon", dup=2)],
                    reserved=set())
    assert len(out) == 1 and out[0]["dup_count"] == 3


def test_cross_domain_choice_is_repeatable_and_order_independent():
    data = [rec(d, "Hurry, offer ends soon") for d in ("a.com", "b.com", "c.com", "d.com")]
    one, _ = dedupe(data, set())
    two, _ = dedupe(list(reversed(data)), set())
    assert one[0]["domain"] == two[0]["domain"]


def test_reserved_copy_stays_and_train_copies_are_dropped():
    data = [rec("train.com", "Hurry, offer ends soon"), rec("test.com", "Hurry, offer ends soon"),
            rec("train.com", "Plain train only text")]
    out, stats = dedupe(data, reserved={"test.com"})
    assert texts(out) == [("test.com", "Hurry, offer ends soon"), ("train.com", "Plain train only text")]
    assert stats["dropped_to_protect_reserved"] == 1


def test_reserved_domains_are_never_thinned_by_each_other():
    data = [rec("t1.com", "Same words here"), rec("t2.com", "Same words here")]
    out, _ = dedupe(data, reserved={"t1.com", "t2.com"})
    assert len(out) == 2


def test_input_is_not_modified():
    data = [rec("a.com", "Free shipping today", "/x"), rec("a.com", "Free shipping today", "/y")]
    snapshot = json.dumps(data, sort_keys=True)
    dedupe(data, set())
    assert json.dumps(data, sort_keys=True) == snapshot


def test_output_records_are_still_valid_raw_segments():
    out, _ = dedupe([rec("a.com", "Free shipping today"), rec("b.com", "Other words entirely")], set())
    for r in out:
        RawSegment.model_validate(r)


def test_top_templates_never_shows_reserved_text():
    data = [rec("a.com", "Common words here"), rec("b.com", "Common words here"),
            rec("test.com", "SECRET reserved words")]
    shown = top_templates(data, reserved={"test.com"})
    assert [t for t, _ in shown] == ["Common words here"]
    assert all("SECRET" not in t for t, _ in shown)
