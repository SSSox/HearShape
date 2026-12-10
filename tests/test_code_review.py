"""Regression tests for the defects found in the December code review."""

import gzip
import json
import logging
import os
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

import aiohttp

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import app as app_module
from audio_ontology import map_audioset_label
from enrichment import MetadataEnricher
from local_catalog import LocalCatalog
from logging_setup import RingBufferHandler
from shazam_client import SHAZAM_RETRY_AFTER_CAP, ShazamHTTPClient, ShazamRateLimited


class LogLevelFilterTests(unittest.TestCase):
    def test_a_name_that_is_not_a_level_does_not_break_the_filter(self):
        handler = RingBufferHandler()
        handler.emit(logging.LogRecord("hearshape", logging.WARNING, __file__, 1, "careful", None, None))

        # logging.BASIC_FORMAT is a string: comparing a level number with it raised TypeError.
        self.assertEqual(len(handler.recent(level="basic_format")), 1)
        self.assertEqual(len(handler.recent(level="error")), 0)
        self.assertEqual(len(handler.recent(level="warning")), 1)


class LearnedCacheTests(unittest.TestCase):
    def test_a_cache_with_a_damaged_gzip_body_is_ignored(self):
        with tempfile.TemporaryDirectory() as tmp:
            cache = Path(tmp) / "learned_catalog.json.gz"
            body = json.dumps({"version": 1, "tracks": [{"title": f"Song {n}"} for n in range(400)]})
            packed = bytearray(gzip.compress(body.encode()))
            # The header stays valid, so gzip reports the damage as zlib.error and not as OSError.
            for index in range(len(packed) // 2, len(packed) // 2 + 24):
                packed[index] ^= 0xFF
            cache.write_bytes(bytes(packed))

            catalog = LocalCatalog(None, cache_path=cache)

            self.assertEqual(catalog.learned_count, 0)


class InstrumentLabelTests(unittest.TestCase):
    def test_instruments_are_not_taken_for_traffic_typing_or_wind(self):
        self.assertEqual(map_audioset_label("French horn").id, "music")
        self.assertEqual(map_audioset_label("Tapping (guitar technique)").id, "music")
        self.assertEqual(map_audioset_label("Wind chime").id, "notification")

    def test_the_plain_sounds_keep_their_groups(self):
        self.assertEqual(map_audioset_label("Vehicle horn, car horn, honking").id, "transport")
        self.assertEqual(map_audioset_label("Typing").id, "keyboard")
        self.assertEqual(map_audioset_label("Wind").id, "wind")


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
        self.assertLessEqual(longest, SHAZAM_RETRY_AFTER_CAP)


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


class LibraryScanTests(unittest.TestCase):
    def test_a_rescan_does_not_bring_back_a_cache_that_is_switched_off(self):
        with tempfile.TemporaryDirectory() as tmp, mock.patch.dict(os.environ, {"HEARSHAPE_CACHE": "0"}):
            state = SimpleNamespace(library_scan_seq=1, clients=None, current=None)
            app_module._scan_library(state, Path(tmp), 1)

            self.assertIsNone(state.catalog._cache_path)
            self.assertFalse(state.library_status["indexing"])

    def test_a_worker_thread_hands_the_update_to_the_event_loop(self):
        handed = []
        loop = SimpleNamespace(is_closed=lambda: False, call_soon_threadsafe=lambda fn, *args: handed.append((fn, args)))
        state = SimpleNamespace(loop=loop, clients=None, current=None)

        worker = threading.Thread(target=app_module.publish_from_thread, args=(state,))
        worker.start()
        worker.join()

        self.assertEqual(handed, [(app_module.publish, (state,))])


if __name__ == "__main__":
    unittest.main()
