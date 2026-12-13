// Text helpers shared by the crawler and the browser extension.
// textKey() must give exactly the same answer as make_text_key() in
// pipeline/schemas.py. tests/fixtures/text_key_cases.json is checked by both.

/** Clean up a piece of page text: NFKC, collapse whitespace, trim. */
export function normalizeText(s: string): string {
  return s.normalize("NFKC").replace(/\s+/g, " ").trim();
}

/** Dedupe form of a text: lowercase, every digit -> 0, punctuation -> space. */
export function textKey(s: string): string {
  return s
    .toLowerCase()
    .replace(/\p{Nd}/gu, "0") // any decimal digit, in any script
    .replace(/[^\p{L}\p{N}]+/gu, " ") // runs of non-letters/non-digits -> one space
    .trim();
}
