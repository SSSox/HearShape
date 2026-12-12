"""The local library and the cache of learned tracks: scanning, saving, reading files."""

import asyncio
import gzip
import json
import os
from pathlib import Path
import sys
import tempfile
import threading
import time
from types import SimpleNamespace
from unittest import mock
import unittest

TESTS = Path(__file__).resolve().parent
sys.path[:0] = [str(TESTS), str(TESTS.parent)]

from app import app as fastapi_app, process_windows
import app as app_module
from app_case import AppStateCase
from local_catalog import LocalCatalog
import local_catalog
from recognition import Recognition
from track_models import song


class LibraryScanRouteTests(AppStateCase):
    async def test_the_newest_library_scan_wins(self):
        release = {"A": threading.Event(), "B": threading.Event()}

        class SlowCatalog:
            def __init__(self, folder, stop, cache_path=None):
                self.name = folder.name
                self.library_count = 1
                release[self.name].wait(5)

            def save_cache(self):
                pass

            def attach_cache(self, path):
                pass

        for name in release:
            (self.tmp / name).mkdir()
        fastapi_app.state.catalog = None
        before = set(threading.enumerate())
        with mock.patch.object(app_module, "LocalCatalog", SlowCatalog):
            await self._post("/api/library/index", {"path": str(self.tmp / "A")})
            first = [t for t in threading.enumerate() if t not in before and t.name == "hearshape-library-scan"]
            await self._post("/api/library/index", {"path": str(self.tmp / "B")})
            both = [t for t in threading.enumerate() if t not in before and t.name == "hearshape-library-scan"]
            release["B"].set()
            next(t for t in both if t not in first).join(5)
            release["A"].set()
            first[0].join(5)
        self.assertEqual(fastapi_app.state.catalog.name, "B")
        self.assertEqual(Path(fastapi_app.state.library_status["path"]).name, "B")

    async def test_tracks_learned_while_indexing_survive(self):
        steps = []

        class Old:
            def save_cache(self):
                steps.append("old saved")

        class New:
            library_count = 1

            def __init__(self, folder, stop, cache_path=None):
                self.loaded_after = None
                steps.append("indexed")

            def attach_cache(self, path):
                self.loaded_after = list(steps)

        fastapi_app.state.catalog = Old()
        (self.tmp / "music").mkdir()
        before = set(threading.enumerate())
        with mock.patch.object(app_module, "LocalCatalog", New):
            await self._post("/api/library/index", {"path": str(self.tmp / "music")})
            for thread in set(threading.enumerate()) - before:
                thread.join(5)
        # The old cache is written after indexing and before the new catalog reads it.
        self.assertEqual(fastapi_app.state.catalog.loaded_after, ["indexed", "old saved"])

    async def _run_recognition(self, state):
        with mock.patch.object(app_module, "process_windows", mock.AsyncMock()), \
                mock.patch.object(app_module, "Recognition", mock.MagicMock()), \
                mock.patch.object(app_module, "publish"):
            await app_module.recognize_windows(state, threading.Event(), asyncio.Queue(), None)

    async def test_a_restart_does_not_index_the_library_again(self):
        catalog = mock.Mock(library_count=3)
        with mock.patch.object(app_module, "LocalCatalog", side_effect=AssertionError("indexed again")):
            await self._run_recognition(SimpleNamespace(catalog=catalog))
        catalog.save_cache.assert_called_once()

    async def test_startup_does_not_freeze_while_a_rescan_saves_the_cache(self):
        held = threading.Event()

        def rescan():
            with app_module._library_swap_lock:
                held.set()
                time.sleep(0.5)

        ticks = []

        async def ticker():
            while True:
                ticks.append(1)
                await asyncio.sleep(0.02)

        thread = threading.Thread(target=rescan)
        thread.start()
        held.wait(2)
        task = asyncio.create_task(ticker())
        with mock.patch.object(app_module, "LocalCatalog", mock.Mock(return_value=mock.Mock(library_count=0))):
            await self._run_recognition(SimpleNamespace(catalog=None))
        task.cancel()
        thread.join(2)
        self.assertGreater(len(ticks), 8)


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


class FingerprintCacheTests(unittest.TestCase):
    def test_failed_save_stays_pending(self):
        import local_catalog
        with tempfile.TemporaryDirectory() as folder:
            catalog = local_catalog.LocalCatalog(None, threading.Event(), cache_path=Path(folder) / "cache.json.gz")
            catalog._dirty = True
            with mock.patch.object(local_catalog.gzip, "open", side_effect=OSError("disk full")):
                catalog.save_cache()
            self.assertTrue(catalog._dirty)
            catalog.save_cache()
            self.assertFalse(catalog._dirty)
            self.assertTrue((Path(folder) / "cache.json.gz").is_file())


class FfmpegInputTests(unittest.TestCase):
    def test_ffmpeg_may_open_only_the_given_input(self):
        import local_catalog
        calls = []

        def run(args, **_):
            calls.append(args)
            return SimpleNamespace(returncode=1, stdout=b"")

        with mock.patch.object(local_catalog.shutil, "which", return_value="ffmpeg"), \
                mock.patch.object(local_catalog.subprocess, "run", run), \
                tempfile.TemporaryDirectory() as folder:
            track = Path(folder) / "song.opus"
            track.write_bytes(b"#EXTM3U\nfile:///C:/secret.txt\n")
            local_catalog._decode_extra_audio(track)
            try:
                local_catalog.decode_audio_file_with_meta(track.read_bytes(), "song.opus")
            except Exception:
                pass
        self.assertEqual(len(calls), 2)
        for args, allowed in zip(calls, ("file", "pipe")):
            at = args.index("-protocol_whitelist")
            self.assertEqual(args[at + 1], allowed)
            self.assertLess(at, args.index("-i"))


if __name__ == "__main__":
    unittest.main()
