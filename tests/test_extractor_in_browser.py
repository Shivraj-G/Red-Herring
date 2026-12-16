"""The extractor's layout rules, checked in real Chromium (jsdom has no layout engine).

Skipped if Chromium or the extractor bundle is missing:
    python -m playwright install chromium
    (cd extension && npm run build:extractor)
"""
from pathlib import Path

import pytest

EXTRACTOR = Path(__file__).resolve().parents[1] / "extension" / "dist" / "extractor.js"

PAGE = """<body style="margin:0">
  <p>Plain visible text</p>
  <div style="display:flex"><span>Advanced reports</span><span>Growth+</span></div>
  <p>Rated <span style="position:absolute;width:1px;height:1px;overflow:hidden;clip:rect(0,0,0,0)">4.8 stars out of five</span><span>★ 4.8 rating</span></p>
  <a href="#main" style="position:absolute;left:-9999px">Skip to main content</a>
  <p style="width:0;height:0;overflow:hidden">Zero size box</p>
  <p style="display:none">Hidden by display</p>
  <div style="display:contents"><p>Inside display contents</p></div>
  <div style="width:0;height:0"><p style="position:absolute;top:300px">Child of a zero-size wrapper</p></div>
  <button>Add to cart</button>
</body>"""


@pytest.fixture(scope="module")
def extract():
    if not EXTRACTOR.exists():
        pytest.skip("extension/dist/extractor.js not built")
    sync_api = pytest.importorskip("playwright.sync_api")
    try:
        pw = sync_api.sync_playwright().start()
        browser = pw.chromium.launch()
    except Exception as err:  # noqa: BLE001
        pytest.skip(f"Chromium not available: {err}")
    page = browser.new_page(viewport={"width": 1366, "height": 768})
    page.set_content(PAGE)
    page.evaluate(f"(function(){{{EXTRACTOR.read_text(encoding='utf-8')}\n}})()")
    yield lambda **opts: page.evaluate(
        "(o) => window.__RedHerring.extractSegments(document, o)", opts
    )
    browser.close()
    pw.stop()


def texts(result):
    return [s["text"] for s in result["segments"]]


def test_flex_children_are_separate_segments_not_glued(extract):
    t = texts(extract())
    assert "Advanced reports" in t and "Growth+" in t
    assert not any("reportsGrowth" in x for x in t)


def test_screen_reader_only_text_is_not_extracted(extract):
    t = texts(extract())
    assert "Rated ★ 4.8 rating" in t
    assert not any("4.8 stars out of five" in x for x in t)


def test_off_screen_skip_links_are_not_extracted(extract):
    assert "Skip to main content" not in texts(extract())


def test_zero_size_and_display_none_are_not_extracted(extract):
    t = texts(extract())
    assert "Zero size box" not in t and "Hidden by display" not in t


def test_display_contents_and_normal_text_are_kept(extract):
    t = texts(extract())
    assert {"Plain visible text", "Inside display contents", "Add to cart"} <= set(t)


def test_children_of_a_zero_size_wrapper_are_still_found(extract):
    assert "Child of a zero-size wrapper" in texts(extract())


def test_layout_hidden_count_is_reported(extract):
    assert extract()["stats"]["layoutHidden"] >= 3  # sr-only, skip link, zero size


def test_layout_off_keeps_the_layout_hidden_text(extract):
    t = texts(extract(useLayout=False))
    assert "Skip to main content" in t and "Zero size box" in t
