import pytest

from pipeline.crawl.pages import classify_page_kind, pick_links, registrable, site_of

START = "https://www.example-shop.in/"


@pytest.mark.parametrize(
    "url, is_home, expected",
    [
        ("https://x.com/", False, "landing"),
        ("https://x.com/anything", True, "landing"),
        ("https://x.com/dp/B0123", False, "product"),
        ("https://x.com/products/red-shirt", False, "product"),
        ("https://x.com/collections/summer", False, "listing"),
        ("https://x.com/pricing", False, "listing"),
        ("https://x.com/cart", False, "cart"),
        ("https://x.com/checkout", False, "checkout"),
        ("https://x.com/some/random/page", False, "other"),
    ],
)
def test_classify_page_kind(url, is_home, expected):
    assert classify_page_kind(url, is_home) == expected


def test_site_of_ignores_subdomains_and_ports():
    assert site_of("https://www.example-shop.in:8443/x") == "example-shop.in"
    assert site_of("https://shop.example-shop.co.in/") == "example-shop.co.in"


def test_registrable_falls_back_for_ip_addresses():
    assert registrable("127.0.0.1") == "127.0.0.1"


def test_picks_product_pages_before_listings_before_cart():
    links = [
        START + "cart",
        START + "collections/summer",
        START + "products/shirt",
    ]
    assert pick_links(links, START, 3) == [
        START + "products/shirt",
        START + "collections/summer",
        START + "cart",
    ]


def test_respects_the_limit():
    links = [START + f"products/{i}" for i in range(10)]
    assert len(pick_links(links, START, 2)) == 2
    assert pick_links(links, START, 0) == []


def test_ignores_other_sites():
    links = ["https://other.com/products/x", "https://evil.example.org/p/1", START + "p/1"]
    assert pick_links(links, START, 5) == [START + "p/1"]


def test_accepts_subdomains_of_the_same_site():
    assert pick_links(["https://m.example-shop.in/p/9"], START, 1) == ["https://m.example-shop.in/p/9"]


@pytest.mark.parametrize(
    "path", ["login", "account/orders", "checkout", "privacy", "help/faq", "blog/post", "wishlist"]
)
def test_never_picks_login_account_checkout_or_info_pages(path):
    assert pick_links([START + path, START + "products/x"], START, 5) == [START + "products/x"]


def test_skips_files_and_non_web_links():
    links = [
        START + "products/catalog.pdf",
        START + "products/photo.jpg",
        "mailto:hi@example-shop.in",
        "javascript:void(0)",
        "tel:+911234567890",
    ]
    assert pick_links(links, START, 5) == []


def test_removes_fragments_and_duplicate_paths():
    links = [START + "products/a#reviews", START + "products/a?ref=1", START + "products/a"]
    assert pick_links(links, START, 5) == [START + "products/a"]


def test_skips_the_homepage_itself():
    assert pick_links([START, "https://www.example-shop.in"], START, 5) == []


def test_ignores_pages_with_no_product_listing_or_cart_pattern():
    assert pick_links([START + "random/page"], START, 5) == []


def test_pick_links_ignores_values_that_are_not_strings():
    # An SVG <a> has an href object, not a string; it came through as {} and crashed a crawl.
    links = [{}, None, "https://shop.com/products/shirt", 42]
    assert pick_links(links, "https://shop.com/", 3) == ["https://shop.com/products/shirt"]
