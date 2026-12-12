"""Saving settings and importing a settings bundle."""

import asyncio
import json
from pathlib import Path
import sys
import tempfile
from types import SimpleNamespace
from unittest import mock
import unittest

TESTS = Path(__file__).resolve().parent
sys.path[:0] = [str(TESTS), str(TESTS.parent)]

from app import app as fastapi_app
import app as app_module
from app_case import AppStateCase, asgi_request, same_origin_headers
import session_store
import visual_settings


class PreferenceSaveTests(unittest.TestCase):
    def test_failed_write_is_reported(self):
        with tempfile.TemporaryDirectory() as folder:
            state = SimpleNamespace(app_prefs_path=Path(folder) / "app_prefs.json", history_prefs_path=None, offline_mode=True)
            self.assertTrue(session_store._save_app_prefs(state))
            with mock.patch.object(session_store.os, "replace", side_effect=OSError("read-only")):
                self.assertFalse(session_store._save_app_prefs(state))


class ImportRollbackTests(unittest.IsolatedAsyncioTestCase):
    async def test_import_applies_nothing_when_visual_settings_cannot_be_written(self):
        import app as app_module
        from visual_settings import normalize_config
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
                status, _ = await asgi_request(
                    "POST", "/api/settings/import", body=json.dumps({"data": bundle}).encode(),
                    headers=same_origin_headers(),
                )
            self.assertEqual(status, 500)
            self.assertEqual(list(state.collections), ["Избранное"])
            self.assertFalse(state.collections_path.exists())
            self.assertIs(state.visual_config, before)

    async def test_import_puts_visual_settings_back_when_collections_cannot_be_written(self):
        import app as app_module
        from visual_settings import normalize_config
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
                status, _ = await asgi_request(
                    "POST", "/api/settings/import", body=json.dumps({"data": bundle}).encode(),
                    headers=same_origin_headers(),
                )
            self.assertEqual(status, 500)
            self.assertEqual(json.loads(state.visual_path.read_text(encoding="utf-8"))["widget"]["opacity"], 1.0)
            self.assertIs(state.visual_config, before)
            self.assertEqual(list(state.collections), ["Избранное"])


class ImportTests(AppStateCase):
    async def test_bundles_exported_before_the_rename_are_accepted(self):
        bundle = {"schema": "songsnap-settings-bundle/v1", "sections": {"app_prefs": {"app_lang": "en"}}}
        await self._post("/api/settings/import", {"bundle": bundle, "preview_only": True})
        theme = {"schema": "songsnap-theme-bundle/v1", "name": "Old", "theme": {"x": 12}}
        await self._post("/api/settings/import", {"bundle": theme, "preview_only": True})
        reply = await self._post("/api/visual/import-bundle", {"bundle": theme})
        self.assertTrue(reply["ok"])

    async def test_a_25th_theme_is_refused_instead_of_dropped(self):
        st = fastapi_app.state
        themes = {f"T{i}": {"x": 1} for i in range(25)}
        bundle = {"schema": "hearshape-settings-bundle/v1", "sections": {"themes": themes}}
        before = dict(st.visual_config.get("themes") or {})
        reply = await self._asgi_request("POST", "/api/settings/import", headers=self._same_origin_headers(),
                                         body=json.dumps({"bundle": bundle}).encode())
        self.assertEqual(reply[0], 400)
        self.assertEqual(dict(st.visual_config.get("themes") or {}), before)

    async def test_import_that_no_longer_fits_changes_nothing(self):
        st = fastapi_app.state
        st.visual_config_lock = asyncio.Lock()
        before = json.dumps(st.visual_config, sort_keys=True)
        bundle = {"schema": "hearshape-settings-bundle/v1",
                  "sections": {"visual": {"style": "obsidian"}, "collections": {"Imported": [{"title": "T", "artist": "A"}]}}}
        await st.visual_config_lock.acquire()
        request = asyncio.create_task(self._asgi_request(
            "POST", "/api/settings/import", headers=self._same_origin_headers() | {"content-type": "application/json"},
            body=json.dumps({"bundle": bundle}).encode()))
        await asyncio.sleep(0.1)
        st.collections = {f"C{i}": [] for i in range(24)}  # another tab filled the limit meanwhile
        st.visual_config_lock.release()
        reply = await request
        self.assertEqual(reply[0], 400)
        self.assertEqual(json.dumps(st.visual_config, sort_keys=True), before)
        self.assertNotIn("Imported", st.collections)


class VisualSettingsFileTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = Path(tmp.name)

    def test_unread_visual_settings_are_kept_before_the_first_save(self):
        path = self.tmp / "visualizer.json"
        path.write_text("original", "utf-8")
        with mock.patch.object(Path, "read_text", side_effect=PermissionError("locked")):
            config = visual_settings.read_config(path)
        visual_settings.write_config(path, config)
        self.assertEqual([p.read_text("utf-8") for p in self.tmp.glob("visualizer.kept-*.json")], ["original"])


if __name__ == "__main__":
    unittest.main()
