"""Crawler politeness: honest user-agent, per-domain rate limit, robots.txt."""
import asyncio
import os
import time
import urllib.error
import urllib.request
from collections import defaultdict
from collections.abc import Awaitable, Callable
from urllib.parse import urlsplit
from urllib.robotparser import RobotFileParser

BOT_TOKEN = "RedHerringResearchBot"
CONTACT_ENV = "REDHERRING_CONTACT"


def build_user_agent(contact: str | None = None) -> str:
    """An honest user-agent that tells site owners who to contact.

    The contact comes from the REDHERRING_CONTACT environment variable, so a
    private email address never has to be committed to the repository.
    """
    contact = (contact or os.environ.get(CONTACT_ENV, "")).strip()
    if not contact or not ("@" in contact or contact.startswith("http")):
        raise RuntimeError(
            f"Set {CONTACT_ENV} to an email address or URL before crawling, "
            "e.g. export REDHERRING_CONTACT=you@example.com"
        )
    return f"{BOT_TOKEN}/0.1 (research crawler; contact: {contact})"


class RateLimiter:
    """Allow one request per `interval` seconds for each key (a domain)."""

    def __init__(
        self,
        interval: float = 3.0,
        clock: Callable[[], float] = time.monotonic,
        sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
    ):
        self.interval = interval
        self._clock = clock
        self._sleep = sleep
        self._last: dict[str, float] = {}
        self._locks: dict[str, asyncio.Lock] = defaultdict(asyncio.Lock)

    async def wait(self, key: str, interval: float | None = None) -> None:
        gap = self.interval if interval is None else max(self.interval, interval)
        async with self._locks[key]:
            last = self._last.get(key)
            if last is not None:
                delay = last + gap - self._clock()
                if delay > 0:
                    await self._sleep(delay)
            self._last[key] = self._clock()


def _origin(url: str) -> str:
    parts = urlsplit(url)
    return f"{parts.scheme}://{parts.netloc}"


def fetch_robots(origin: str, user_agent: str, timeout: float = 10.0) -> tuple[int | None, str]:
    """Return (http_status, body). Status is None if the site was unreachable."""
    req = urllib.request.Request(origin + "/robots.txt", headers={"User-Agent": user_agent})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return resp.status, resp.read(512_000).decode("utf-8", errors="replace")
    except urllib.error.HTTPError as err:
        return err.code, ""
    except (urllib.error.URLError, TimeoutError, OSError):
        return None, ""


class RobotsChecker:
    """Checks robots.txt before every fetch. Rules (RFC 9309, conservatively):

    - 200: obey the file.
    - 404 and most other 4xx: no robots file, everything allowed.
    - 401/403: access denied, treat as everything disallowed.
    - 5xx or unreachable: treat as everything disallowed (skip the site).
    """

    def __init__(self, user_agent: str, fetch=fetch_robots):
        self.user_agent = user_agent
        self._fetch = fetch
        self._rules: dict[str, RobotFileParser | bool] = {}
        self._status: dict[str, int | None] = {}
        self._locks: dict[str, asyncio.Lock] = defaultdict(asyncio.Lock)

    def is_cached(self, url: str) -> bool:
        return _origin(url) in self._rules

    async def _load(self, origin: str) -> RobotFileParser | bool:
        status, body = await asyncio.to_thread(self._fetch, origin, self.user_agent)
        self._status[origin] = status
        if status is None or status >= 500 or status in (401, 403):
            return False
        if status == 200:
            parser = RobotFileParser()
            parser.parse(body.splitlines())
            return parser
        return True

    async def _rules_for(self, url: str) -> RobotFileParser | bool:
        origin = _origin(url)
        async with self._locks[origin]:
            if origin not in self._rules:
                self._rules[origin] = await self._load(origin)
            return self._rules[origin]

    async def can_fetch(self, url: str) -> bool:
        rules = await self._rules_for(url)
        if isinstance(rules, bool):
            return rules
        return rules.can_fetch(self.user_agent, url)

    async def block_reason(self, url: str) -> str:
        """Why can_fetch(url) is False: robots_disallow, robots_http_403,
        robots_unreachable, ... Call only after can_fetch."""
        await self._rules_for(url)
        status = self._status.get(_origin(url))
        if status is None:
            return "robots_unreachable"
        if status == 200:
            return "robots_disallow"
        return f"robots_http_{status}"

    async def crawl_delay(self, url: str) -> float | None:
        rules = await self._rules_for(url)
        if isinstance(rules, bool):
            return None
        delay = rules.crawl_delay(self.user_agent)
        return float(delay) if delay is not None else None
