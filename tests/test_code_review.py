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
import local_catalog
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


class MelodySearchRegistryTests(unittest.TestCase):
    def test_a_finished_search_does_not_unregister_a_newer_one_with_the_same_id(self):
        import melody_routes

        old_task, new_task = object(), object()
        active = {"same": {"task": new_task}}

        melody_routes._forget_search(active, "same", old_task)
        self.assertIn("same", active, "the newer search must stay cancellable")
        melody_routes._forget_search(active, "same", new_task)
        self.assertEqual(active, {})
        melody_routes._forget_search(active, "", None)


class ModelDownloadTests(unittest.TestCase):
    def test_cancelling_stops_the_download_instead_of_trying_the_next_mirror(self):
        import model_manager

        cancel = threading.Event()
        asked = []

        class Reply:
            status = 200

            def __enter__(self):
                return self

            def __exit__(self, *args):
                return False

            def read(self, size):
                cancel.set()
                return b"x" * 1024

        def urlopen(request, timeout=0):
            asked.append(request.full_url)
            return Reply()

        with tempfile.TemporaryDirectory() as tmp, mock.patch.object(model_manager.urllib.request, "urlopen", urlopen):
            dest = Path(tmp) / "model.onnx"
            done = model_manager._download_file(("http://one.invalid/m", "http://two.invalid/m"), dest, 1, cancel=cancel)

            self.assertFalse(done)
            self.assertEqual(asked, ["http://one.invalid/m"])
            self.assertEqual(list(Path(tmp).iterdir()), [], "no partial file is left behind")


class LearnedCacheRecordTests(unittest.TestCase):
    def test_one_malformed_record_is_skipped_whole_and_the_rest_still_load(self):
        good = {"title": "Good", "artist": "Band", "landmarks": [[1, 2, 3, 4], [1, 2, 4, 9]]}
        bad = {"title": "Bad", "artist": "Band", "landmarks": [[1, 2, 3, 4], [1, "x", 3, 5]]}
        with tempfile.TemporaryDirectory() as tmp:
            cache = Path(tmp) / "learned_catalog.json.gz"
            cache.write_bytes(gzip.compress(json.dumps({"version": local_catalog.CACHE_VERSION, "tracks": [bad, good]}).encode()))

            catalog = LocalCatalog(None, cache_path=cache)

            self.assertEqual([track["title"] for track in catalog.tracks if track.get("learned")], ["Good"])
            self.assertEqual(catalog.learned_count, 1)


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


class YamnetWorkerTimeoutTests(unittest.TestCase):
    def test_a_worker_that_stops_answering_is_dropped_instead_of_blocking(self):
        import audio_classifier
        import numpy as np

        killed = threading.Event()

        class Pipe:
            def readline(self):
                killed.wait(5)
                return ""

            def write(self, text):
                return len(text)

            def flush(self):
                pass

            def close(self):
                pass

        class Proc:
            stdin = stdout = Pipe()
            stderr = None

            def poll(self):
                return 1 if killed.is_set() else None

            def kill(self):
                killed.set()

            terminate = kill

            def wait(self, timeout=None):
                return 1

        backend = audio_classifier.YamnetOnnxBackend.__new__(audio_classifier.YamnetOnnxBackend)
        backend._lock = threading.Lock()
        backend._mode, backend._worker, backend._session = "subprocess", Proc(), None
        backend._class_names = ["Music"]
        with mock.patch.object(audio_classifier, "YAMNET_REPLY_TIMEOUT", 0.2):
            started = time.monotonic()
            result = backend.infer_top(np.zeros(16000, dtype=np.float32))

        self.assertEqual(result, [])
        self.assertLess(time.monotonic() - started, 3)
        self.assertEqual(backend._mode, "unavailable")


class RequestBodyLimitTests(unittest.IsolatedAsyncioTestCase):
    async def _status(self, method, headers):
        sent = []

        async def inner(scope, receive, send):
            await send({"type": "http.response.start", "status": 204, "headers": []})
            await send({"type": "http.response.body", "body": b""})

        async def receive():
            return {"type": "http.request", "body": b"", "more_body": False}

        async def send(message):
            sent.append(message)

        limit = app_module.BodyLimitMiddleware(inner, max_bytes=1000)
        await limit({"type": "http", "method": method, "headers": headers}, receive, send)
        return sent[0]["status"]

    async def test_an_oversized_or_unsized_body_is_refused_before_it_is_read(self):
        self.assertEqual(await self._status("POST", [(b"content-length", b"1000")]), 204)
        self.assertEqual(await self._status("POST", []), 204)
        self.assertEqual(await self._status("POST", [(b"content-length", b"1001")]), 413)
        self.assertEqual(await self._status("POST", [(b"content-length", b"-5")]), 413)
        self.assertEqual(await self._status("POST", [(b"transfer-encoding", b"chunked")]), 411)
        self.assertEqual(await self._status("GET", [(b"content-length", b"99999")]), 204)

    def test_the_limit_leaves_room_for_the_largest_audio_upload(self):
        limits = [m for m in app_module.app.user_middleware if m.cls is app_module.BodyLimitMiddleware]
        self.assertEqual(len(limits), 1)
        self.assertGreater(limits[0].kwargs["max_bytes"], app_module.MAX_UPLOAD_BYTES)
