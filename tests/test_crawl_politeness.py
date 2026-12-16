import asyncio

import pytest

from pipeline.crawl.politeness import (
    BOT_TOKEN,
    CONTACT_ENV,
    RateLimiter,
    RobotsChecker,
    build_user_agent,
)

UA = build_user_agent("tester@example.com")


# ---------- user agent ----------


def test_user_agent_contains_bot_name_and_contact():
    assert UA.startswith(BOT_TOKEN)
    assert "tester@example.com" in UA


def test_user_agent_reads_contact_from_environment(monkeypatch):
    monkeypatch.setenv(CONTACT_ENV, "me@example.org")
    assert "me@example.org" in build_user_agent()


@pytest.mark.parametrize("bad", ["", "   ", "not-a-contact"])
def test_user_agent_refuses_to_run_without_a_contact(monkeypatch, bad):
    monkeypatch.delenv(CONTACT_ENV, raising=False)
    with pytest.raises(RuntimeError):
        build_user_agent(bad)


def test_user_agent_refuses_when_env_missing(monkeypatch):
    monkeypatch.delenv(CONTACT_ENV, raising=False)
    with pytest.raises(RuntimeError):
        build_user_agent()


# ---------- rate limiter (fake clock, no real waiting) ----------


class FakeTime:
    def __init__(self):
        self.now = 100.0
        self.sleeps = []

    def clock(self):
        return self.now

    async def sleep(self, seconds):
        self.sleeps.append(seconds)
        self.now += seconds


def make_limiter(interval=3.0):
    t = FakeTime()
    return t, RateLimiter(interval, clock=t.clock, sleep=t.sleep)


def test_first_request_does_not_wait():
    t, lim = make_limiter()
    asyncio.run(lim.wait("a.com"))
    assert t.sleeps == []


def test_second_request_to_same_domain_waits_the_full_interval():
    t, lim = make_limiter()

    async def go():
        await lim.wait("a.com")
        await lim.wait("a.com")

    asyncio.run(go())
    assert t.sleeps == [pytest.approx(3.0)]


def test_wait_only_covers_the_time_not_already_elapsed():
    t, lim = make_limiter()

    async def go():
        await lim.wait("a.com")
        t.now += 2.0  # two seconds pass doing other things
        await lim.wait("a.com")

    asyncio.run(go())
    assert t.sleeps == [pytest.approx(1.0)]


def test_no_wait_when_enough_time_has_passed():
    t, lim = make_limiter()

    async def go():
        await lim.wait("a.com")
        t.now += 10
        await lim.wait("a.com")

    asyncio.run(go())
    assert t.sleeps == []


def test_domains_are_limited_independently():
    t, lim = make_limiter()

    async def go():
        await lim.wait("a.com")
        await lim.wait("b.com")

    asyncio.run(go())
    assert t.sleeps == []


def test_robots_crawl_delay_can_only_make_the_wait_longer():
    t, lim = make_limiter(3.0)

    async def go():
        await lim.wait("a.com", interval=10)
        await lim.wait("a.com", interval=10)
        await lim.wait("a.com", interval=1)  # shorter than our own 3s: ignored

    asyncio.run(go())
    assert t.sleeps == [pytest.approx(10.0), pytest.approx(3.0)]


# ---------- robots.txt ----------


def check(site, path):
    robots = RobotsChecker(UA)
    return asyncio.run(robots.can_fetch(site.base + path))


def test_allows_everything_when_there_is_no_robots_file(site):
    assert check(site, "/anything") is True  # 404 on /robots.txt


def test_obeys_disallow_rules(site):
    site.routes["/robots.txt"] = (200, "User-agent: *\nDisallow: /private\n", "text/plain")
    assert check(site, "/shop") is True
    assert check(site, "/private/page") is False


def test_obeys_rules_aimed_at_our_bot_by_name(site):
    site.routes["/robots.txt"] = (
        200, f"User-agent: {BOT_TOKEN}\nDisallow: /\n\nUser-agent: *\nAllow: /\n", "text/plain",
    )
    assert check(site, "/shop") is False


def test_disallow_everything_blocks_everything(site):
    site.routes["/robots.txt"] = (200, "User-agent: *\nDisallow: /\n", "text/plain")
    assert check(site, "/") is False


@pytest.mark.parametrize("status", [401, 403, 500, 503])
def test_access_denied_or_server_error_on_robots_means_do_not_crawl(site, status):
    site.routes["/robots.txt"] = (status, "")
    assert check(site, "/shop") is False


def test_unreachable_site_means_do_not_crawl():
    robots = RobotsChecker(UA, fetch=lambda origin, ua: (None, ""))
    assert asyncio.run(robots.can_fetch("http://nowhere.invalid/x")) is False


def test_robots_txt_is_fetched_once_per_site(site):
    site.routes["/robots.txt"] = (200, "User-agent: *\nDisallow: /private\n", "text/plain")
    robots = RobotsChecker(UA)

    async def go():
        for path in ("/a", "/b", "/private/c"):
            await robots.can_fetch(site.base + path)

    asyncio.run(go())
    assert site.counts["/robots.txt"] == 1
    assert robots.is_cached(site.base + "/a")


def test_robots_request_identifies_the_bot(site):
    check(site, "/x")
    robots_requests = [ua for _, p, ua in site.requests if p == "/robots.txt"]
    assert robots_requests and "tester@example.com" in robots_requests[0]


def test_reads_crawl_delay(site):
    site.routes["/robots.txt"] = (200, "User-agent: *\nCrawl-delay: 7\n", "text/plain")
    robots = RobotsChecker(UA)
    assert asyncio.run(robots.crawl_delay(site.base + "/x")) == 7.0
