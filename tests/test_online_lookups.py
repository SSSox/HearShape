"""Online services: Shazam rate limits, cover lookups, and the media-session check."""

from pathlib import Path
import sys
import time
from types import SimpleNamespace
import unittest

TESTS = Path(__file__).resolve().parent
sys.path[:0] = [str(TESTS), str(TESTS.parent)]

import aiohttp

from enrichment import MetadataEnricher
from recognition import Recognition
import recognition
from shazam_client import SHAZAM_RETRY_AFTER_CAP, ShazamHTTPClient, ShazamRateLimited


class _Response:
    def __init__(self, status, headers=None):
        self.status = status
        self.headers = headers or {}

    async def __aenter__(self):
        return self

    async def __aexit__(self, *args):
        return False


class ShazamRetryAfterTests(unittest.IsolatedAsyncioTestCase):
    async def test_a_day_long_retry_after_is_capped(self):
        class Session:
            def request(self, method, url, **kwargs):
                return _Response(429, {"Retry-After": "86400"})

        client = ShazamHTTPClient(Session())
        with self.assertRaises(ShazamRateLimited):
            await client.request("POST", "https://amp.shazam.com/discovery/v5/en-US/GB/iphone/-/tag/1/2")

        longest = max(client._host_pause_until.values()) - time.monotonic()
        # A clock that has not ticked since the pause was set leaves float rounding above the cap.
        self.assertLessEqual(longest, SHAZAM_RETRY_AFTER_CAP + 1e-6)


class EnricherCacheTests(unittest.IsolatedAsyncioTestCase):
    async def test_a_failed_lookup_is_not_remembered_as_no_match(self):
        calls = []

        class Session:
            def get(self, url, **kwargs):
                calls.append(url)
                if "itunes" in url:
                    return _Response(429)
                raise aiohttp.ClientConnectionError("offline")

        enricher = MetadataEnricher(Session())
        self.assertIsNone(await enricher.enrich("Song", "Artist"))
        self.assertEqual(len(calls), 2)

        # Both catalogs recover: the same track must be asked again, not answered from the cache.
        enricher._cooldown.clear()
        self.assertIsNone(await enricher.enrich("Song", "Artist"))
        self.assertEqual(len(calls), 4)


class SmtcVerificationCacheTests(unittest.IsolatedAsyncioTestCase):
    async def test_a_track_is_checked_again_after_the_catalogs_were_on_pause(self):
        from recognition import Recognition

        info = SimpleNamespace(
            status="Playing", is_clean_track=True, identity=("a", "b", "c"), needs_verification=True,
            title="Song", artist="Band", album="", duration=0, position=0, app_label="Player",
        )
        paused = [True]
        calls = []

        async def enrich(title, artist, verify_only=False):
            calls.append(title)
            return None

        rec = Recognition.__new__(Recognition)
        rec.mode, rec.offline = "auto", False
        rec.media_watcher = SimpleNamespace(current_media=lambda: info)
        rec.enricher = SimpleNamespace(enrich=enrich, catalogs_paused=lambda: paused[0])
        rec._last_smtc_verified = {}
        lookup = rec._try_smtc

        await lookup()
        await lookup()
        self.assertEqual(len(calls), 2, "a paused catalog is not an answer")
        paused[0] = False
        await lookup()
        await lookup()
        self.assertEqual(len(calls), 3, "a real 'not found' is remembered")


if __name__ == "__main__":
    unittest.main()
