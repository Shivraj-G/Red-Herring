import json
from pathlib import Path

import pytest

from pipeline.schemas import make_text_key

CASES = json.loads(
    (Path(__file__).parent / "fixtures" / "text_key_cases.json").read_text(encoding="utf-8")
)


@pytest.mark.parametrize("case", CASES, ids=lambda c: repr(c["text"])[:40])
def test_make_text_key_matches_shared_fixture(case):
    assert make_text_key(case["text"]) == case["key"]


def test_fixture_contains_the_prd_example():
    assert {"text": "Hurry! Offer ends in 02:14:59", "key": "hurry offer ends in 00 00 00"} in CASES
