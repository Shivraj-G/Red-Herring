import { beforeEach, describe, expect, it } from "vitest";
import { extractSegments } from "./extract";

// jsdom has no layout engine, so every element reports "zero size".
// Tests therefore run with useLayout: false (CSS checks only).
// The zero-size check is verified in a real browser by the crawler tests.
const OPTS = { useLayout: false };

function texts(html: string): string[] {
  document.body.innerHTML = html;
  return extractSegments(document, OPTS).segments.map((s) => s.text);
}

beforeEach(() => {
  document.body.innerHTML = "";
});

interface Fixture {
  name: string;
  html: string;
  expected: string[];
}

const FIXTURES: Fixture[] = [
  {
    name: "plain paragraphs",
    html: "<p>Hurry! Offer ends soon</p><p>Free delivery today</p>",
    expected: ["Hurry! Offer ends soon", "Free delivery today"],
  },
  {
    name: "skips script, style, noscript, template, svg",
    html: `<p>Visible text</p>
      <script>var secret = "do not read this";</script>
      <style>.x { color: red }</style>
      <noscript>Enable JavaScript please</noscript>
      <template><p>Template text</p></template>
      <svg><text>Svg label text</text></svg>`,
    expected: ["Visible text"],
  },
  {
    name: "skips display:none",
    html: '<p>Shown here</p><p style="display:none">Hidden by css</p>',
    expected: ["Shown here"],
  },
  {
    name: "skips a whole hidden subtree",
    html: '<div style="display:none"><p>Deep hidden text</p><div><span>Also hidden</span></div></div><p>Still here</p>',
    expected: ["Still here"],
  },
  {
    name: "skips the hidden attribute",
    html: "<p hidden>Hidden by attribute</p><p>Visible one</p>",
    expected: ["Visible one"],
  },
  {
    name: "skips visibility:hidden",
    html: '<p style="visibility:hidden">Invisible text</p><p>Visible two</p>',
    expected: ["Visible two"],
  },
  {
    name: "no parent/child duplicates (leaf-most blocks)",
    html: "<div><div><p>Only 3 left in stock</p></div></div>",
    expected: ["Only 3 left in stock"],
  },
  {
    name: "parent keeps its own text, child keeps its own",
    html: "<div>Limited offer <p>Ends tonight</p></div>",
    expected: ["Limited offer", "Ends tonight"],
  },
  {
    name: "inline elements merge into one sentence",
    html: "<p>Only <b>3</b> items <span>left</span> in stock</p>",
    expected: ["Only 3 items left in stock"],
  },
  {
    name: "br becomes a space",
    html: "<p>Free shipping<br>on all orders</p>",
    expected: ["Free shipping on all orders"],
  },
  {
    name: "normalises whitespace and unicode",
    html: "<p>  Buy   now \n\t today  </p><p>ﬁnal １２</p>",
    expected: ["Buy now today", "final 12"],
  },
  {
    name: "keeps emoji and non-latin text",
    html: "<p>Sale 🔥 ends tonight</p><p>अभी खरीदें</p>",
    expected: ["Sale 🔥 ends tonight", "अभी खरीदें"],
  },
  {
    name: "drops text shorter than 3 characters",
    html: "<p>OK</p><p>Hi</p><p>Buy</p>",
    expected: ["Buy"],
  },
  {
    name: "keeps exactly 300 characters, drops 301",
    html: `<p>${"a".repeat(300)}</p><p>${"b".repeat(301)}</p>`,
    expected: ["a".repeat(300)],
  },
  {
    name: "deduplicates identical text on one page",
    html: "<p>Add to cart</p><div><p>Add to cart</p></div><p>Buy now</p>",
    expected: ["Add to cart", "Buy now"],
  },
  {
    name: "ignores comments",
    html: "<p>Real text<!-- secret comment --></p>",
    expected: ["Real text"],
  },
  {
    name: "does not read input, textarea or select values",
    html: `<input value="typed password" type="text">
      <textarea>private draft</textarea>
      <select><option>Option text</option></select>
      <p>Label text</p>`,
    expected: ["Label text"],
  },
  {
    name: "buttons and links are their own segments",
    html: '<div><button>Add to cart</button><a href="#">No thanks, I like paying full price</a></div>',
    expected: ["Add to cart", "No thanks, I like paying full price"],
  },
  {
    name: "list and table text",
    html: "<ul><li>Free returns</li><li>Cash on delivery</li></ul><table><tr><td>Total price</td><td>Rs 499</td></tr></table>",
    expected: ["Free returns", "Cash on delivery", "Total price", "Rs 499"],
  },
  {
    name: "empty page",
    html: "",
    expected: [],
  },
];

describe("extractSegments: fixture pages", () => {
  for (const f of FIXTURES) {
    it(f.name, () => {
      expect(texts(f.html)).toEqual(f.expected);
    });
  }
});

describe("extractSegments: context", () => {
  it("records tag, role, button/link and modal flags", () => {
    document.body.innerHTML = `
      <div role="dialog"><button role="button">Subscribe now</button></div>
      <p>Plain text here</p>`;
    const { segments } = extractSegments(document, OPTS);
    const btn = segments.find((s) => s.text === "Subscribe now");
    const plain = segments.find((s) => s.text === "Plain text here");
    expect(btn?.ctx).toMatchObject({
      tag: "button",
      role: "button",
      inModal: true,
      inButtonOrLink: true,
    });
    expect(plain?.ctx).toMatchObject({ tag: "p", inModal: false, inButtonOrLink: false });
    expect(plain?.ctx.role).toBeUndefined();
  });

  it("detects a native <dialog>", () => {
    document.body.innerHTML = "<dialog open><p>Wait! Don't leave yet</p></dialog>";
    const { segments } = extractSegments(document, OPTS);
    expect(segments[0]?.ctx.inModal).toBe(true);
  });

  it("detects text inside a link nested in a span", () => {
    document.body.innerHTML = '<a href="#"><div>Cancel subscription</div></a>';
    const { segments } = extractSegments(document, OPTS);
    expect(segments[0]?.ctx.inButtonOrLink).toBe(true);
  });

  it("records preceding sibling text, cut to 80 characters", () => {
    document.body.innerHTML = `<div><p>Add to cart</p><p>Only 2 left</p></div>
      <div><p>${"z".repeat(200)}</p><p>Second one</p></div>`;
    const { segments } = extractSegments(document, OPTS);
    expect(segments.find((s) => s.text === "Only 2 left")?.ctx.prevText).toBe("Add to cart");
    expect(segments.find((s) => s.text === "Second one")?.ctx.prevText).toBe("z".repeat(80));
    expect(segments.find((s) => s.text === "Add to cart")?.ctx.prevText).toBeUndefined();
  });

  it("ignores a preceding <script> as prevText", () => {
    document.body.innerHTML = "<div><script>var x = 1;</script><p>After a script</p></div>";
    const { segments } = extractSegments(document, OPTS);
    expect(segments[0]?.ctx.prevText).toBeUndefined();
  });
});

describe("extractSegments: paths and ids", () => {
  it("gives the same path for the same page, different paths for different elements", () => {
    const html = "<div><p>First paragraph</p><p>Second paragraph</p></div>";
    document.body.innerHTML = html;
    const a = extractSegments(document, OPTS).segments;
    document.body.innerHTML = html;
    const b = extractSegments(document, OPTS).segments;
    expect(a.map((s) => s.path)).toEqual(b.map((s) => s.path));
    expect(new Set(a.map((s) => s.path)).size).toBe(2);
    expect(a[0]?.path).toBe("html:1/body:1/div:1/p:1");
    expect(a[1]?.path).toBe("html:1/body:1/div:1/p:2");
    expect(a.map((s) => s.id)).toEqual(a.map((s) => s.path));
  });
});

describe("extractSegments: shadow DOM and iframes", () => {
  it("reads open shadow roots", () => {
    document.body.innerHTML = '<div id="host"></div><p>Outside text</p>';
    const host = document.getElementById("host") as HTMLElement;
    const root = host.attachShadow({ mode: "open" });
    root.innerHTML = "<p>Inside shadow text</p>";
    const t = extractSegments(document, OPTS).segments.map((s) => s.text);
    expect(t).toContain("Inside shadow text");
    expect(t).toContain("Outside text");
  });

  it("does not crash on closed shadow roots and cannot read them", () => {
    document.body.innerHTML = '<div id="host"></div><p>Outside text</p>';
    const host = document.getElementById("host") as HTMLElement;
    host.attachShadow({ mode: "closed" }).innerHTML = "<p>Closed shadow text</p>";
    expect(extractSegments(document, OPTS).segments.map((s) => s.text)).toEqual(["Outside text"]);
  });

  it("counts iframes it skips and reads none of their content", () => {
    document.body.innerHTML = '<iframe src="about:blank"></iframe><iframe></iframe><p>Main frame text</p>';
    const { segments, stats } = extractSegments(document, OPTS);
    expect(segments.map((s) => s.text)).toEqual(["Main frame text"]);
    expect(stats.skippedIframes).toBe(2);
  });

  it("can start from a shadow root", () => {
    document.body.innerHTML = '<div id="host"></div>';
    const root = (document.getElementById("host") as HTMLElement).attachShadow({ mode: "open" });
    root.innerHTML = "<p>Only this one</p>";
    expect(extractSegments(root, OPTS).segments.map((s) => s.text)).toEqual(["Only this one"]);
  });
});

describe("extractSegments: stats", () => {
  it("counts what it dropped and why", () => {
    document.body.innerHTML = `<p>OK</p><p>${"x".repeat(301)}</p><p>Buy now</p><p>Buy now</p>`;
    const { stats } = extractSegments(document, OPTS);
    expect(stats).toMatchObject({ tooShort: 1, tooLong: 1, duplicates: 1, skippedIframes: 0 });
  });
});

describe("extractSegments: layout check", () => {
  it("with useLayout on, jsdom (which has no layout) reports nothing visible", () => {
    // This documents the limitation: layout only means something in a real browser.
    document.body.innerHTML = "<p>Some visible text</p>";
    expect(extractSegments(document).segments).toEqual([]);
  });
});

describe("extractSegments: inline-ness comes from CSS, not the tag name", () => {
  it("a span that CSS makes a block is its own segment (no glued words)", () => {
    // Real case: <div class="flex"><span>Advanced reports</span><span>Growth+</span></div>
    expect(
      texts(
        '<div><span style="display:block">Advanced reports</span><span style="display:block">Growth+</span></div>',
      ),
    ).toEqual(["Advanced reports", "Growth+"]);
  });

  it("a span that stays inline still merges into its sentence", () => {
    expect(texts("<p>Only <span>3</span> left</p>")).toEqual(["Only 3 left"]);
  });

  it("inline-block spans stay inline", () => {
    expect(texts('<p>Save <span style="display:inline-block">25%</span> today</p>')).toEqual([
      "Save 25% today",
    ]);
  });

  it("a block span inside a sentence leaves the sentence without its text", () => {
    expect(texts('<p>Delivery <span style="display:block">Free shipping</span> in 2 days</p>')).toEqual([
      "Delivery in 2 days",
      "Free shipping",
    ]);
  });
});

describe("extractSegments: stats include layout-hidden count", () => {
  it("starts at zero when layout is off", () => {
    document.body.innerHTML = "<p>Some text here</p>";
    expect(extractSegments(document, OPTS).stats.layoutHidden).toBe(0);
  });
});

describe("extractSegments: a misbehaving element never costs the whole page", () => {
  it("skips an element whose properties throw, counts it, and keeps the rest", () => {
    document.body.innerHTML = "<p>Good text before</p><p id='bad'>Bad element text</p><p>Good text after</p>";
    const bad = document.getElementById("bad")!;
    Object.defineProperty(bad, "localName", {
      get() {
        throw new TypeError("page broke this element");
      },
    });
    const { segments, stats } = extractSegments(document, OPTS);
    expect(segments.map((s) => s.text)).toEqual(["Good text before", "Good text after"]);
    expect(stats.errors).toBe(1);
  });
});
