import { describe, expect, it } from "vitest";
import cases from "../../../tests/fixtures/text_key_cases.json";
import { normalizeText, textKey } from "./text";

// These cases are shared with the Python tests (tests/test_text_key_parity.py).
// Both languages must produce exactly the same key for every text.
describe("textKey matches the Python reference", () => {
  for (const c of cases) {
    it(JSON.stringify(c.text), () => {
      expect(textKey(c.text)).toBe(c.key);
    });
  }
});

describe("normalizeText", () => {
  it("collapses runs of whitespace into one space", () => {
    expect(normalizeText("a   b\t\tc\n\nd")).toBe("a b c d");
  });

  it("trims both ends", () => {
    expect(normalizeText("   hello  ")).toBe("hello");
  });

  it("applies Unicode NFKC (ligatures and full-width digits)", () => {
    expect(normalizeText("ﬁnal １２")).toBe("final 12");
  });

  it("treats a non-breaking space as whitespace", () => {
    expect(normalizeText("a b")).toBe("a b");
  });

  it("keeps punctuation and case (that is textKey's job)", () => {
    expect(normalizeText("Hurry! Offer ends")).toBe("Hurry! Offer ends");
  });

  it("returns an empty string for blank input", () => {
    expect(normalizeText("  \n ")).toBe("");
  });
});
