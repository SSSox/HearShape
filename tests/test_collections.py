"""Collections of tracks: editing, importing, and keeping the file safe when it cannot be read or written."""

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
from app_case import AppStateCase
from session_store import CollectionsUnreadable, load_collections, mutate_collections
import session_store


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


class CollectionImportTests(AppStateCase):
    async def test_collection_import_keeps_changes_made_while_it_runs(self):
        st = fastapi_app.state
        real_write = app_module.write_config

        def write_while_another_tab_edits(path, config):
            mutate_collections(st, "create", name="Other tab")
            real_write(path, config)

        bundle = {
            "schema": "hearshape-settings-bundle/v1",
            "sections": {"visual": {"style": "obsidian"}, "collections": {"Imported": [{"title": "T", "artist": "A"}]}},
        }
        with mock.patch.object(app_module, "write_config", write_while_another_tab_edits):
            await self._post("/api/settings/import", {"bundle": bundle})
        self.assertLessEqual({"Избранное", "Other tab", "Imported"}, set(st.collections))

    async def test_collection_import_keeps_more_than_200_tracks(self):
        rows = [{"title": f"T{i}", "artist": "A"} for i in range(300)]
        bundle = {"schema": "hearshape-settings-bundle/v1", "sections": {"collections": {"Big": rows}}}
        await self._post("/api/settings/import", {"bundle": bundle})
        self.assertEqual(len(fastapi_app.state.collections["Big"]), 300)


class CollectionFileTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = Path(tmp.name)

    def test_collections_saved_with_a_bom_are_kept(self):
        path = self.tmp / "collections.json"
        path.write_text(json.dumps({"Mine": [{"title": "T", "artist": "A"}]}), "utf-8-sig")
        self.assertEqual([row["title"] for row in load_collections(path)["Mine"]], ["T"])

    def test_unreadable_collections_are_never_overwritten(self):
        path = self.tmp / "collections.json"
        original = json.dumps({"Mine": [{"title": "T", "artist": "A"}]})
        path.write_text(original, "utf-8")
        state = SimpleNamespace(collections=None, collections_path=path)
        with mock.patch.object(Path, "read_text", side_effect=PermissionError("locked")):
            with self.assertRaises(CollectionsUnreadable):
                mutate_collections(state, "create", name="New")
        self.assertEqual(path.read_text("utf-8"), original)
        mutate_collections(state, "create", name="New")
        self.assertEqual(set(load_collections(path)), {"Mine", "New"})

    def test_a_damaged_collections_file_is_set_aside_not_lost(self):
        path = self.tmp / "collections.json"
        path.write_text("{broken", "utf-8")
        load_collections(path)
        self.assertEqual([p.read_text("utf-8") for p in self.tmp.glob("collections.corrupt-*.json")], ["{broken"])


if __name__ == "__main__":
    unittest.main()
