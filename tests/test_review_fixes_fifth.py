"""Defects found by the fifth full review."""

import asyncio
import json
import os
from pathlib import Path
import sys
import tempfile
import threading
from types import SimpleNamespace
import unittest
from unittest import mock

TESTS = Path(__file__).resolve().parent
sys.path[:0] = [str(TESTS), str(TESTS.parent)]

import numpy as np

import session_store
from session_store import mutate_collections


class CollectionEditTests(unittest.TestCase):
    def test_rejected_add_leaves_no_empty_collection(self):
        for action, extra in (("add_track", {"track": {"title": "  "}}), ("add_tracks", {"tracks": []})):
            state = SimpleNamespace(collections={"Избранное": []}, collections_path=None)
            with self.assertRaises(ValueError):
                mutate_collections(state, action, name="New", **extra)
            self.assertEqual(list(state.collections), ["Избранное"], action)

    def test_unsaved_edit_is_not_kept_or_reported_as_done(self):
        with tempfile.TemporaryDirectory() as folder:
            state = SimpleNamespace(collections={"Избранное": []}, collections_path=Path(folder) / "collections.json")
            with mock.patch.object(session_store.os, "replace", side_effect=OSError("disk full")):
                with self.assertRaises(OSError):
                    mutate_collections(state, "create", name="New")
            self.assertEqual(list(state.collections), ["Избранное"])


class PreferenceSaveTests(unittest.TestCase):
    def test_failed_write_is_reported(self):
        with tempfile.TemporaryDirectory() as folder:
            state = SimpleNamespace(app_prefs_path=Path(folder) / "app_prefs.json", history_prefs_path=None, offline_mode=True)
            self.assertTrue(session_store._save_app_prefs(state))
            with mock.patch.object(session_store.os, "replace", side_effect=OSError("read-only")):
                self.assertFalse(session_store._save_app_prefs(state))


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


class SettingsImportTests(unittest.IsolatedAsyncioTestCase):
    async def test_import_applies_nothing_when_visual_settings_cannot_be_written(self):
        import app as app_module
        from test_alpha_hardening import AlphaHardeningTests
        from visual_settings import normalize_config
        client = AlphaHardeningTests("test_selective_settings_export_and_import_preview_and_apply")
        state = app_module.app.state
        with tempfile.TemporaryDirectory() as folder:
            state.visual_path = state.visual_config_path = Path(folder) / "visualizer.json"
            state.app_prefs_path = Path(folder) / "app_prefs.json"
            state.collections_path = Path(folder) / "collections.json"
            state.visual_config = before = normalize_config({"widget": {"opacity": 1.0}})
            state.collections = {"Избранное": []}
            state.visual_config_lock = asyncio.Lock()
            state.clients, state.overlay_clients, state.viz_clients = set(), set(), set()
            bundle = {
                "schema": "hearshape-settings-bundle/v1", "parts": ["widget", "collections"],
                "sections": {"widget": {"opacity": 0.5}, "collections": {"Imported": [{"title": "Song", "artist": "Band"}]}},
            }
            with mock.patch.object(app_module, "write_config", side_effect=OSError("disk full")):
                status, _ = await client._asgi_request(
                    "POST", "/api/settings/import", body=json.dumps({"data": bundle}).encode(),
                    headers=client._same_origin_headers(),
                )
            self.assertEqual(status, 500)
            self.assertEqual(list(state.collections), ["Избранное"])
            self.assertFalse(state.collections_path.exists())
            self.assertIs(state.visual_config, before)

    async def test_import_puts_visual_settings_back_when_collections_cannot_be_written(self):
        import app as app_module
        from test_alpha_hardening import AlphaHardeningTests
        from visual_settings import normalize_config
        client = AlphaHardeningTests("test_selective_settings_export_and_import_preview_and_apply")
        state = app_module.app.state
        with tempfile.TemporaryDirectory() as folder:
            state.visual_path = state.visual_config_path = Path(folder) / "visualizer.json"
            state.app_prefs_path = Path(folder) / "app_prefs.json"
            state.collections_path = Path(folder) / "collections.json"
            state.visual_config = before = normalize_config({"widget": {"opacity": 1.0}})
            state.collections = {"Избранное": []}
            state.visual_config_lock = asyncio.Lock()
            state.clients, state.overlay_clients, state.viz_clients = set(), set(), set()
            bundle = {
                "schema": "hearshape-settings-bundle/v1", "parts": ["widget", "collections"],
                "sections": {"widget": {"opacity": 0.5}, "collections": {"Imported": [{"title": "Song", "artist": "Band"}]}},
            }
            with mock.patch.object(app_module, "save_collections", side_effect=OSError("disk full")):
                status, _ = await client._asgi_request(
                    "POST", "/api/settings/import", body=json.dumps({"data": bundle}).encode(),
                    headers=client._same_origin_headers(),
                )
            self.assertEqual(status, 500)
            self.assertEqual(json.loads(state.visual_path.read_text(encoding="utf-8"))["widget"]["opacity"], 1.0)
            self.assertIs(state.visual_config, before)
            self.assertEqual(list(state.collections), ["Избранное"])


class CompanionTabTests(unittest.TestCase):
    def test_report_from_one_browser_is_not_given_to_another(self):
        from audio_origin import AudioOriginWatcher, parse_origin_record
        watcher = AudioOriginWatcher(threading.Event(), enabled=False, get_device_name=lambda: "Speakers")
        chrome = parse_origin_record("chrome.exe", "Song A - YouTube", "", device="Speakers", peak=0.4)
        firefox = parse_origin_record("firefox.exe", "Podcast - Mozilla Firefox", "", device="Speakers", peak=0.4)
        watcher._all_sessions = [chrome, firefox]
        watcher.update_browser_tab({"browser": "chrome", "url": "https://www.youtube.com/watch?v=a", "title": "Song A - YouTube", "audible": True})
        merged = {item.process: item for item in watcher._merge_companion_into_sessions([chrome, firefox], "Speakers")}
        self.assertTrue(merged["chrome"].via_companion)
        self.assertFalse(merged["firefox"].via_companion)
        self.assertNotEqual(merged["firefox"].url, "https://www.youtube.com/watch?v=a")


class LearningAtExitTests(unittest.IsolatedAsyncioTestCase):
    async def test_learning_in_progress_is_waited_for(self):
        from local_catalog import LocalCatalog
        from recognition import Recognition
        with mock.patch.dict(os.environ, {}, clear=True):
            rec = Recognition(None, mock.Mock(), LocalCatalog(None, threading.Event(), cache_path=None))
        release, learned = threading.Event(), []

        def learn(track, clip, rate):
            release.wait(2.0)
            learned.append(track["title"])
            return True

        rec.local = SimpleNamespace(learn=learn)
        rec._schedule_learn({"title": "Song", "artist": "Band"}, np.zeros(16000 * 5, dtype=np.float32), 16000)
        threading.Timer(0.2, release.set).start()
        await rec.drain_learning()
        self.assertEqual(learned, ["Song"])
        rec.close()


class ModelDownloadCancelTests(unittest.TestCase):
    def test_cancel_before_the_download_thread_starts_is_kept(self):
        import model_manager
        started = []

        class LateThread:
            def __init__(self, target, **_):
                self.target = target

            def start(self):
                started.append(self.target)

        with mock.patch.dict(os.environ, {"HEARSHAPE_OFFLINE": "0"}), \
                mock.patch.object(model_manager, "has_valid_yamnet", return_value=False), \
                mock.patch.object(model_manager, "detect_onnx_python", return_value="inprocess"), \
                mock.patch.object(model_manager.threading, "Thread", LateThread), \
                mock.patch.object(model_manager, "_download_yamnet_files", return_value=True) as download:
            self.assertTrue(model_manager.schedule_yamnet_download(None, allow_auto=True))
            model_manager.cancel_yamnet_download()
            started[0]()
            download.assert_not_called()
        model_manager._DOWNLOAD_CANCEL.clear()


class StretchLengthTests(unittest.TestCase):
    def test_python_and_rust_agree_on_a_half_sample(self):
        import audio_rescue
        import native_dsp
        tone = (np.sin(np.arange(160006) * 2 * np.pi * 440 / 16000) * 8000).astype(np.float32)
        was = native_dsp.native_enabled() if hasattr(native_dsp, "native_enabled") else True
        try:
            native_dsp.set_native_enabled(False)
            plain = audio_rescue._phase_vocoder_stretch(tone, 16000, 0.75)
            self.assertEqual(len(plain), 120005)  # 120004.5 rounds up
            native_dsp.set_native_enabled(True)
            if native_dsp.phase_vocoder_stretch_16k_native(tone, 0.75) is not None:
                self.assertEqual(len(audio_rescue._phase_vocoder_stretch(tone, 16000, 0.75)), len(plain))
        finally:
            native_dsp.set_native_enabled(was)


class BufferLabelTests(unittest.TestCase):
    def test_label_names_the_audio_that_was_there(self):
        from melody_routes import buffer_lookup_label
        ring = session_store.RollingAudioBuffer()
        ring.append_pcm(bytes(2 * 2 * 16000 * 3), 16000, 2)  # three seconds, stereo
        raw, rate, channels = ring.get_recent(15.0)
        self.assertEqual(buffer_lookup_label(raw, rate, channels), "Из буфера (последние 3с)")


class GpuSetupTests(unittest.IsolatedAsyncioTestCase):
    async def test_failed_card_check_is_logged(self):
        import app as app_module

        def broken():
            raise RuntimeError("driver crashed")

        state = SimpleNamespace(recognizer=SimpleNamespace(whisper_device="auto", apply_whisper_device=broken))
        with mock.patch.object(app_module, "gpu_pack_status", return_value={"downloading": False}), \
                mock.patch.object(app_module, "publish"), \
                self.assertLogs(app_module.log, "WARNING") as logs:
            await app_module._finish_gpu_setup(state)
        self.assertIn("driver crashed", logs.output[0])


class DeviceSwitchTests(unittest.TestCase):
    def test_audio_from_the_previous_device_is_dropped(self):
        ring = session_store.RollingAudioBuffer()
        ring.append_pcm(bytes(2 * 16000 * 5), 16000, 1)
        state = SimpleNamespace(ring_buffer=ring, latest_window=("window",))
        session_store.drop_captured_audio(state)
        self.assertIsNone(state.latest_window)
        self.assertIsNone(ring.get_recent(15.0))
        ring.append_pcm(bytes(2 * 16000 * 3), 16000, 1)  # the new device, same format
        self.assertEqual(ring.available_seconds(), 3.0)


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


class CompanionRequestTests(unittest.TestCase):
    def test_tab_report_without_an_origin_is_refused(self):
        host = f"{session_store.HOST}:{session_store.PORT}"

        def request(**headers):
            return SimpleNamespace(headers=SimpleNamespace(getlist=lambda name: [headers[name]] if name in headers else []))

        self.assertFalse(session_store.is_extension_or_same_origin(request(host=host)))
        self.assertTrue(session_store.is_extension_or_same_origin(request(host=host, origin=f"http://{host}")))
        self.assertTrue(session_store.is_extension_or_same_origin(
            request(host=host, origin=f"chrome-extension://{session_store.COMPANION_CHROME_ID}")))


class CompanionHelloTests(unittest.IsolatedAsyncioTestCase):
    async def test_server_names_itself_to_the_extension(self):
        from test_alpha_hardening import AlphaHardeningTests
        client = AlphaHardeningTests("test_selective_settings_export_and_import_preview_and_apply")
        host = f"{session_store.HOST}:{session_store.PORT}"
        status, raw = await client._asgi_request("GET", "/api/companion/hello", headers={"host": host})
        self.assertEqual((status, json.loads(raw)), (200, {"app": "HearShape"}))


if __name__ == "__main__":
    unittest.main()
