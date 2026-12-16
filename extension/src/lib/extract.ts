// extractSegments: walk a page and collect the visible text a shopper reads.
// The crawler (Playwright) and the browser extension both call THIS code, so
// training text and production text come from one implementation.

import { normalizeText } from "./text";

export interface SegmentContext {
  tag: string;
  role?: string;
  inModal: boolean;
  inButtonOrLink: boolean;
  prevText?: string;
}

export interface ExtractedSegment {
  id: string; // same as path: stable for an unchanged page
  text: string;
  ctx: SegmentContext;
  path: string;
}

export interface ExtractStats {
  skippedIframes: number;
  layoutHidden: number; // text dropped because it has no visible box (needs layout)
  errors: number; // elements skipped because the page's own DOM misbehaved (e.g. clobbering)
  tooShort: number;
  tooLong: number;
  duplicates: number;
}

export interface ExtractResult {
  segments: ExtractedSegment[];
  stats: ExtractStats;
}

export interface ExtractOptions {
  /** Also treat elements with no layout box (zero size) as hidden.
   *  Needs a real browser; jsdom has no layout, so tests turn this off. */
  useLayout?: boolean;
  minLength?: number;
  maxLength?: number;
}

// Elements whose content is never page text a shopper reads.
const SKIP_TAGS = new Set([
  "script", "style", "noscript", "template", "svg", "math", "canvas",
  "head", "title", "meta", "link", "object", "embed", "audio", "video",
  "input", "textarea", "select", "option", "datalist",
]);

// Inline elements are merged into their parent's sentence
// ("Only <b>3</b> left" is one segment). Everything else is its own block.
const INLINE_TAGS = new Set([
  "span", "b", "strong", "i", "em", "small", "mark", "u", "s", "del", "ins",
  "sub", "sup", "abbr", "code", "kbd", "samp", "var", "time", "cite", "q",
  "dfn", "bdi", "bdo", "label", "font", "big", "tt",
]);

const MODAL_SELECTOR = "dialog, [role=dialog], [role=alertdialog], [aria-modal=true]";
const BUTTON_OR_LINK_SELECTOR = "a, button, [role=button], [role=link]";
const PREV_TEXT_MAX = 80;

const ELEMENT_NODE = 1;
const TEXT_NODE = 3;

/** Hidden by CSS or the hidden attribute. Hides the whole subtree. */
function isCssHidden(el: Element): boolean {
  if (el.hasAttribute("hidden")) return true;
  const style = window.getComputedStyle(el);
  if (!style) return false;
  return (
    style.display === "none" || style.visibility === "hidden" || style.visibility === "collapse"
  );
}

/** Has no box a shopper could see. Needs a real browser (jsdom has no layout).
 *  Only the element's own box counts: a zero-size wrapper can have visible children. */
function isLayoutHidden(el: Element): boolean {
  if (window.getComputedStyle(el).display === "contents") return false;
  const rects = Array.from(el.getClientRects());
  if (rects.length === 0) return true;
  // Screen-reader-only text is a 1px by 1px box ("visually hidden" CSS pattern).
  if (rects.every((r) => r.width <= 1 && r.height <= 1)) return true;
  // Entirely left of or above the page: off-screen skip links and the like.
  const sx = window.scrollX ?? 0;
  const sy = window.scrollY ?? 0;
  return rects.every((r) => r.right + sx <= 0 || r.bottom + sy <= 0);
}

/** Inline means: a phrasing tag AND the page's CSS really lays it out inline.
 *  Flex and grid children are blockified, so <span> items in a flex row are NOT inline. */
function isInline(el: Element): boolean {
  if (!INLINE_TAGS.has(el.localName)) return false;
  const display = window.getComputedStyle(el).display;
  return !display || display.startsWith("inline") || display === "contents";
}

/** Text that belongs to this element itself: its own text nodes plus its
 *  inline children. Block children are excluded (they become their own segments). */
function ownText(el: Element, useLayout: boolean): string {
  let out = "";
  for (const node of Array.from(el.childNodes)) {
    if (node.nodeType === TEXT_NODE) {
      out += node.textContent ?? "";
    } else if (node.nodeType === ELEMENT_NODE) {
      try {
        const child = node as Element;
        const tag = child.localName;
        if (SKIP_TAGS.has(tag) || isCssHidden(child)) continue;
        if (tag === "br") out += " ";
        else if (isInline(child)) {
          if (useLayout && isLayoutHidden(child)) continue;
          out += ownText(child, useLayout);
        }
      } catch {
        // a broken child contributes nothing; the parent's own text still counts
      }
    }
  }
  return out;
}

/** A stable path like "html:1/body:1/div:2/p:1". Crosses open shadow roots with "#shadow". */
function elementPath(el: Element): string {
  const parts: string[] = [];
  let node: Element | null = el;
  while (node) {
    let index = 1;
    for (let sib = node.previousElementSibling; sib; sib = sib.previousElementSibling) {
      try {
        if (sib.localName === node.localName) index++;
      } catch {
        // a broken sibling just isn't counted
      }
    }
    parts.unshift(`${node.localName}:${index}`);
    if (node.parentElement) {
      node = node.parentElement;
    } else {
      const root = node.getRootNode();
      if (root instanceof ShadowRoot) {
        parts.unshift("#shadow");
        node = root.host;
      } else {
        node = null;
      }
    }
  }
  return parts.join("/");
}

function previousText(el: Element, useLayout: boolean): string | undefined {
  try {
    const prev = el.previousElementSibling;
    if (!prev || SKIP_TAGS.has(prev.localName) || isCssHidden(prev)) return undefined;
    if (useLayout && isLayoutHidden(prev)) return undefined;
    const text = normalizeText(prev.textContent ?? "");
    return text === "" ? undefined : text.slice(0, PREV_TEXT_MAX);
  } catch {
    return undefined; // context is optional; a broken neighbour must not cost this segment
  }
}

export function extractSegments(
  root: Document | ShadowRoot,
  options: ExtractOptions = {},
): ExtractResult {
  const useLayout = options.useLayout ?? true;
  const minLength = options.minLength ?? 3;
  const maxLength = options.maxLength ?? 300;

  const segments: ExtractedSegment[] = [];
  const seen = new Set<string>();
  const stats: ExtractStats = {
    skippedIframes: 0, layoutHidden: 0, errors: 0, tooShort: 0, tooLong: 0, duplicates: 0,
  };

  function consider(el: Element, text: string): void {
    // Compare lengths in characters (code points), so an emoji counts as one.
    const length = Array.from(text).length;
    if (length < minLength) {
      stats.tooShort++;
      return;
    }
    if (length > maxLength) {
      stats.tooLong++;
      return;
    }
    if (seen.has(text)) {
      stats.duplicates++;
      return;
    }
    seen.add(text);
    const path = elementPath(el);
    const ctx: SegmentContext = {
      tag: el.localName,
      inModal: el.closest(MODAL_SELECTOR) !== null,
      inButtonOrLink: el.closest(BUTTON_OR_LINK_SELECTOR) !== null,
    };
    const role = el.getAttribute("role");
    if (role) ctx.role = role;
    const prevText = previousText(el, useLayout);
    if (prevText !== undefined) ctx.prevText = prevText;
    segments.push({ id: path, text, ctx, path });
  }

  function walk(el: Element): void {
    // One odd element must never cost us the whole page. Pages can break DOM
    // properties on purpose or by accident (named inputs inside a <form> replace
    // form.children, form.ownerDocument and so on), so each element is guarded.
    let kids: Element[] = [];
    try {
      const tag = el.localName;
      if (SKIP_TAGS.has(tag)) return;
      if (tag === "iframe" || tag === "frame") {
        stats.skippedIframes++; // v1 reads the main frame and open shadow roots only
        return;
      }
      if (isCssHidden(el)) return; // hides the whole subtree

      if (!isInline(el)) {
        const text = normalizeText(ownText(el, useLayout));
        if (text !== "") {
          if (useLayout && isLayoutHidden(el)) stats.layoutHidden++;
          else consider(el, text);
        }
      }
      kids = Array.from(el.children);
      if (el.shadowRoot) kids = kids.concat(Array.from(el.shadowRoot.children));
    } catch {
      stats.errors++;
      return;
    }
    for (const child of kids) walk(child);
  }

  if (root instanceof Document) {
    if (root.body) walk(root.body);
  } else {
    for (const child of Array.from(root.children)) walk(child);
  }
  return { segments, stats };
}
