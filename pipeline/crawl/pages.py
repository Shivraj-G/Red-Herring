"""Choosing which pages to visit on a site, and what kind of page each is."""
import re
from urllib.parse import urldefrag, urlsplit

import tldextract

_tld = tldextract.TLDExtract(suffix_list_urls=())  # bundled list, no network

SKIP_EXTENSIONS = (
    ".pdf", ".jpg", ".jpeg", ".png", ".gif", ".webp", ".svg", ".zip", ".mp4",
    ".mp3", ".css", ".js", ".xml", ".json", ".apk", ".exe", ".doc", ".docx", ".xls", ".xlsx",
)

# Pages we never visit: logins, accounts, checkout (we never submit anything).
EXCLUDE = re.compile(
    r"/(log-?in|sign-?in|sign-?up|register|account|my-?account|logout|auth|oauth|"
    r"wishlist|orders?|checkout|payment|privacy|terms|legal|careers|jobs|press|"
    r"investors?|contact|help|support|faq|about|blog)(/|$|\.)",
    re.IGNORECASE,
)
PRODUCT = re.compile(r"/(dp|p|pd|product|products|item|items|buy)/", re.IGNORECASE)
LISTING = re.compile(
    r"/(category|categories|collections?|shop|c|s|search|browse|deals|offers|sale|"
    r"flights|hotels|events|movies|restaurants|menu|pricing|plans|tickets)(/|$)",
    re.IGNORECASE,
)
CART = re.compile(r"/(cart|basket|bag)(/|$)", re.IGNORECASE)
CHECKOUT = re.compile(r"/checkout(/|$)", re.IGNORECASE)


def registrable(host: str) -> str:
    ext = _tld(host)
    name = getattr(ext, "top_domain_under_public_suffix", None) or ext.registered_domain
    return (name or host).lower()


def site_of(url: str) -> str:
    return registrable(urlsplit(url).hostname or "")


def classify_page_kind(url: str, is_home: bool = False) -> str:
    """Best guess of the PageKind enum value from the URL alone."""
    path = urlsplit(url).path or "/"
    if is_home or path == "/":
        return "landing"
    if CHECKOUT.search(path):
        return "checkout"
    if CART.search(path):
        return "cart"
    if PRODUCT.search(path):
        return "product"
    if LISTING.search(path):
        return "listing"
    return "other"


_SCORES = ((PRODUCT, 3), (LISTING, 2), (CART, 1))


def pick_links(links: list[str], start_url: str, n: int) -> list[str]:
    """Choose up to n same-site links that look like product, listing or cart pages."""
    if n <= 0:
        return []
    home_site = site_of(start_url)
    scored: list[tuple[int, int, str]] = []
    seen_paths: set[str] = set()
    for index, raw in enumerate(links):
        if not isinstance(raw, str):  # defensive: never let one odd link fail a page
            continue
        url, _ = urldefrag(raw.strip())
        parts = urlsplit(url)
        path = parts.path or "/"
        if parts.scheme not in ("http", "https") or path == "/":
            continue
        if site_of(url) != home_site or path.lower().endswith(SKIP_EXTENSIONS):
            continue
        if EXCLUDE.search(path) or path in seen_paths:
            continue
        score = next((s for pattern, s in _SCORES if pattern.search(path)), 0)
        if score == 0:
            continue
        seen_paths.add(path)
        scored.append((-score, index, url))
    scored.sort()
    return [url for _, _, url in scored[:n]]
