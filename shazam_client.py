"""Resilient round-robin multi-host and proxy-rotating HTTP client for Shazam lookups."""

from __future__ import annotations

import asyncio
from collections import deque
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
import math
import os
import re
import time

import aiohttp
from shazamio.interfaces.client import HTTPClientInterface

from logging_setup import get_logger

log = get_logger("recognition")


SHAZAM_WINDOW_SEC = 40.0            # Sliding window for proactive 429 prevention
SHAZAM_MAX_IN_WINDOW = 5            # Shared by both hosts: the limit looks per IP (429 after 6 reqs / 37 s)
SHAZAM_RATE_LIMIT_BASE = 60.0       # Initial cooldown after a 429 (after 30 s the next request was refused again)
SHAZAM_RETRY_AFTER_CAP = 900.0      # A longer Retry-After from the server is not believed: nothing but a restart would lift it
SHAZAM_HOSTS = ("amp.shazam.com", "cdn.shazam.com")
SHAZAM_COUNTRIES = ("GB", "US", "DE", "NL", "CA", "AU", "FR", "JP")


class ShazamRateLimited(Exception):
    def __init__(self, retry_after, host: str = ""):
        self.retry_after = retry_after
        self.host = host
        super().__init__(f"Shazam HTTP 429 ({host or 'unknown'}, retry_after={retry_after})")


class ShazamBudgetSpent(ShazamRateLimited):
    """The local request window is full; nothing was sent."""


def retry_after_seconds(value):
    if not value:
        return None
    value = value.strip()
    try:
        if value.isascii() and value.isdecimal():
            seconds = float(value)
            return seconds if math.isfinite(seconds) else None
        deadline = parsedate_to_datetime(value)
        if deadline.tzinfo is None:
            deadline = deadline.replace(tzinfo=timezone.utc)
        return max(0.0, (deadline - datetime.now(timezone.utc)).total_seconds())
    except (ValueError, TypeError, OverflowError):
        return None


def _parse_proxy_list(raw: str) -> list[str]:
    proxies = []
    for item in (raw or "").split(","):
        item = item.strip()
        if item and (item.startswith("http://") or item.startswith("https://")):
            proxies.append(item)
    return proxies


class ShazamHTTPClient(HTTPClientInterface):
    """Stateless round-robin multi-host (amp/cdn) & proxy-rotating HTTP client with sliding-window governor."""

    def __init__(self, session: aiohttp.ClientSession, proxies: list[str] | None = None):
        self.session = session
        self.timing = os.getenv("HEARSHAPE_TIMING") == "1"
        self.proxies = proxies if proxies is not None else _parse_proxy_list(os.getenv("HEARSHAPE_SHAZAM_PROXIES", ""))
        self._host_pause_until: dict[str, float] = {}
        self._host_last_used: dict[str, float] = {}
        self._sent: deque[float] = deque()
        self._host_429_count: dict[str, int] = {}
        self._rr_idx = 0
        self._country_idx = 0
        self._proxy_idx = 0

    def set_proxies(self, raw_proxies: str) -> None:
        self.proxies = _parse_proxy_list(raw_proxies)
        self._proxy_idx = 0

    def _prune_window(self, now: float) -> deque[float]:
        cutoff = now - SHAZAM_WINDOW_SEC
        while self._sent and self._sent[0] < cutoff:
            self._sent.popleft()
        return self._sent

    def available_tokens(self) -> int:
        now = time.monotonic()
        if all(now < self._host_pause_until.get(h, 0.0) for h in SHAZAM_HOSTS):
            return 0
        if self.proxies:
            return SHAZAM_MAX_IN_WINDOW
        return max(0, SHAZAM_MAX_IN_WINDOW - len(self._prune_window(now)))

    def max_tokens(self) -> int:
        return SHAZAM_MAX_IN_WINDOW

    def _candidate_urls(self, url: str) -> list[tuple[str, str]]:
        """Return [(host, url)] in round-robin order preferring hosts with spare sliding-window budget."""
        if "://amp.shazam.com/" not in url and "://cdn.shazam.com/" not in url:
            return [("", url)]
        now = time.monotonic()
        n = len(SHAZAM_HOSTS)
        rotated = [SHAZAM_HOSTS[(self._rr_idx + i) % n] for i in range(n)]
        self._rr_idx = (self._rr_idx + 1) % n
        healthy = [h for h in rotated if now >= self._host_pause_until.get(h, 0.0)]
        healthy.sort(key=lambda h: self._host_last_used.get(h, 0.0))

        country = SHAZAM_COUNTRIES[self._country_idx % len(SHAZAM_COUNTRIES)]
        self._country_idx += 1
        candidates = []
        for host in healthy:
            rewritten = re.sub(r"://(?:amp|cdn)\.shazam\.com/", f"://{host}/", url, count=1)
            rewritten = re.sub(r"(/discovery/v5/[^/]+/)[A-Z]{2}(/)", rf"\g<1>{country}\g<2>", rewritten, count=1)
            candidates.append((host, rewritten))
        return candidates

    def min_host_retry_in(self) -> float:
        now = time.monotonic()
        remaining = [self._host_pause_until.get(h, 0.0) - now for h in SHAZAM_HOSTS]
        return max(0.0, min(remaining)) if remaining else 0.0

    def _next_proxy(self, explicit_proxy=None):
        if explicit_proxy:
            return explicit_proxy
        if not self.proxies:
            return None
        proxy = self.proxies[self._proxy_idx % len(self.proxies)]
        self._proxy_idx += 1
        return proxy

    async def request(self, method, url, **kwargs):
        candidates = self._candidate_urls(url)
        if not candidates:
            wait = max(1.0, self.min_host_retry_in())
            raise ShazamRateLimited(wait, host="all")

        explicit_proxy = kwargs.pop("proxy", None)
        direct = not self.proxies and not explicit_proxy
        last_rate_limit: ShazamRateLimited | None = None

        for host, target_url in candidates:
            if host and direct:
                now = time.monotonic()
                sent = self._prune_window(now)
                if len(sent) >= SHAZAM_MAX_IN_WINDOW:
                    wait_slot = max(0.0, sent[0] + SHAZAM_WINDOW_SEC - now)
                    if wait_slot > 3.5:
                        raise ShazamBudgetSpent(wait_slot, host="all")
                    await asyncio.sleep(wait_slot)
            res_or_err = await self._send_shazam_once(method, host, target_url, explicit_proxy, kwargs)
            if not isinstance(res_or_err, ShazamRateLimited):
                return res_or_err
            last_rate_limit = res_or_err
            if host and direct:
                # Same IP, same limit: the other host would only collect a second 429.
                until = self._host_pause_until.get(host, 0.0)
                for other in SHAZAM_HOSTS:
                    self._host_pause_until[other] = max(until, self._host_pause_until.get(other, 0.0))
                break

        wait = max(1.0, self.min_host_retry_in() or float(getattr(last_rate_limit, "retry_after", 0) or 5.0))
        raise ShazamRateLimited(wait, host="all")

    async def _send_shazam_once(self, method, host: str, target_url: str, explicit_proxy, kwargs: dict):
        started = time.monotonic()
        if host:
            self._host_last_used[host] = started
            self._prune_window(started).append(started)
        status = "no response"
        proxy = self._next_proxy(explicit_proxy)
        req_kwargs = dict(kwargs)
        if proxy:
            req_kwargs["proxy"] = proxy
        headers = dict(req_kwargs.get("headers") or {})
        headers.setdefault("Cache-Control", "no-cache")
        req_kwargs["headers"] = headers
        try:
            async with self.session.request(
                method, target_url, allow_redirects=False, **req_kwargs
            ) as response:
                status = response.status
                if status == 429:
                    ra = retry_after_seconds(response.headers.get("Retry-After"))
                    count = self._host_429_count.get(host, 0) + 1
                    self._host_429_count[host] = count
                    host_wait = max(min(ra or 0.0, SHAZAM_RETRY_AFTER_CAP), min(300.0, SHAZAM_RATE_LIMIT_BASE * (2 ** min(count - 1, 3))))
                    self._host_pause_until[host] = time.monotonic() + host_wait
                    log.debug(
                        "Shazam host %s returned HTTP 429 (retry_after=%s, host_wait=%.0fs)",
                        host or "default", ra, host_wait,
                    )
                    return ShazamRateLimited(ra or host_wait, host=host)
                response.raise_for_status()
                data = await response.json()
                if host:
                    self._host_429_count[host] = 0
                    self._host_pause_until.pop(host, None)
                return data
        finally:
            elapsed = (time.monotonic() - started) * 1000.0
            log.debug("Shazam HTTP %s [%s]: %.1f ms", status, host or "direct", elapsed)
            if self.timing:
                print(f"  Shazam HTTP {status} ({host or 'direct'}): {elapsed:.1f} ms")

    async def request_text(self, url, *, content_type, **kwargs):
        async with self.session.get(url, allow_redirects=False, **kwargs) as response:
            response.raise_for_status()
            if response.content_type != content_type:
                raise ValueError("Unexpected Shazam content type")
            return await response.text()
