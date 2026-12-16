"""The record the crawler writes: an unlabeled version of the section 12.1 segment."""
import hashlib
from datetime import datetime
from typing import Any, Literal
from urllib.parse import urlsplit

from pydantic import Field, ValidationError, model_validator

from pipeline.schemas import (
    Country,
    Domain,
    PageKind,
    SegmentContext,
    SiteCategory,
    Strict,
    make_text_key,
)


def page_hash(url: str) -> str:
    path = urlsplit(url).path or "/"
    return hashlib.sha1(path.encode("utf-8")).hexdigest()[:12]


def make_segment_id(domain: str, page_hash_: str, text_key: str) -> str:
    raw = f"{domain}\x1f{page_hash_}\x1f{text_key}"
    return "seg_" + hashlib.sha256(raw.encode("utf-8")).hexdigest()[:12]


class RawSegment(Strict):
    segment_id: str = Field(pattern=r"^seg_[0-9a-f]{12}$")
    text: str = Field(min_length=3, max_length=300)
    text_key: str
    domain: Domain
    site_category: SiteCategory
    country: Country
    page_kind: PageKind
    page_hash: str = Field(pattern=r"^[0-9a-f]{12}$")
    context: SegmentContext
    source: Literal["crawl"] = "crawl"
    dup_count: int = Field(ge=1)
    crawl_ts: datetime

    @model_validator(mode="after")
    def _key_matches(self):
        if self.text_key != make_text_key(self.text):
            raise ValueError("text_key does not match text")
        return self


def _clean(s: str | None) -> str | None:
    """Drop lone surrogates (JS can cut a string in the middle of an emoji)."""
    return None if s is None else s.encode("utf-8", "ignore").decode("utf-8")


def to_raw_segments(
    extracted: list[dict[str, Any]],
    *,
    domain: str,
    site_category: str,
    country: str,
    page_kind: str,
    final_url: str,
    crawl_ts: datetime,
) -> tuple[list[RawSegment], dict[str, int]]:
    """Turn extractor output into records. Texts whose text_key is identical on the
    same page ("Only 3 left", "Only 4 left") become one record with dup_count > 1."""
    ph = page_hash(final_url)
    records: dict[str, RawSegment] = {}
    stats = {"empty_key": 0, "invalid": 0}
    for seg in extracted:
        text = seg["text"]
        key = make_text_key(text)
        if not key:
            stats["empty_key"] += 1
            continue
        sid = make_segment_id(domain, ph, key)
        if sid in records:
            records[sid] = records[sid].model_copy(update={"dup_count": records[sid].dup_count + 1})
            continue
        ctx = seg.get("ctx") or {}
        try:
            records[sid] = RawSegment(
                segment_id=sid,
                text=text,
                text_key=key,
                domain=domain,
                site_category=site_category,
                country=country,
                page_kind=page_kind,
                page_hash=ph,
                context=SegmentContext(
                    tag=ctx.get("tag", ""),
                    role=ctx.get("role"),
                    in_modal=bool(ctx.get("inModal")),
                    in_button_or_link=bool(ctx.get("inButtonOrLink")),
                    prev_text=_clean(ctx.get("prevText")),
                ),
                dup_count=1,
                crawl_ts=crawl_ts,
            )
        except ValidationError:
            stats["invalid"] += 1
    return list(records.values()), stats
