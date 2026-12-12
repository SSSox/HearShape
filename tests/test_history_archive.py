"""The saved history archive: clearing, deleting, damaged files, and telling the user when it is not saved."""

import json
from pathlib import Path
import sys
import time
from unittest import mock
import unittest

TESTS = Path(__file__).resolve().parent
sys.path[:0] = [str(TESTS), str(TESTS.parent)]

from app import app as fastapi_app
from app_case import AppStateCase
from session_store import (
    _delete_history_archive,
    _persist_history_archive,
    _snapshot_payload,
    read_history_archive,
    set_persist_history,
)


class HistoryArchiveTests(AppStateCase):
    async def test_clearing_the_session_keeps_the_saved_archive(self):
        fastapi_app.state.persist_history = True
        self._record("Old Song")
        await self._post("/api/history/clear", {"scope": "session"})
        self.assertEqual(fastapi_app.state.history, [])
        self.assertEqual(self._archived(), ["Old Song"])
        self._record("New Song")
        self.assertEqual(self._archived(), ["New Song", "Old Song"])
        await self._post("/api/history/clear", {"scope": "session"})
        self._record("Third Song")
        self.assertEqual(self._archived(), ["Third Song", "New Song", "Old Song"])

    async def test_deleting_the_archive_after_a_session_clear_really_deletes_it(self):
        fastapi_app.state.persist_history = True
        self._record("Old Song")
        await self._post("/api/history/clear", {"scope": "session"})
        _delete_history_archive(fastapi_app.state)
        self._record("New Song")
        self.assertEqual(self._archived(), ["New Song"])
        await self._post("/api/history/clear", {"scope": "all"})
        self.assertFalse(fastapi_app.state.history_archive_path.exists())

    async def test_enabling_history_later_keeps_the_old_archive_without_doubles(self):
        st = fastapi_app.state
        st.history_archive_path.write_text(json.dumps([{"title": "Last Week", "artist": "A", "time": "10:00:00"}]), "utf-8")
        st.persist_history = False
        self._record("Today")
        await self._post("/api/config", {"persist_history": True})
        self.assertEqual(self._archived(), ["Today", "Last Week"])
        await self._post("/api/config", {"persist_history": False})
        await self._post("/api/config", {"persist_history": True})
        self.assertEqual(self._archived(), ["Today", "Last Week"])

    def test_corrupt_archive_is_set_aside_and_deleted_with_the_archive(self):
        path = fastapi_app.state.history_archive_path
        path.write_text('[{"title": "Half', "utf-8")
        self.assertEqual(read_history_archive(path), [])
        backups = list(self.tmp.glob("history_archive.corrupt-*.json"))
        self.assertEqual(len(backups), 1)
        self.assertIn("Half", backups[0].read_text("utf-8"))
        _delete_history_archive(fastapi_app.state)
        self.assertEqual(list(self.tmp.glob("history_archive.corrupt-*.json")), [])

    def test_an_unreadable_archive_is_never_overwritten(self):
        st = fastapi_app.state
        old = [{"title": "Last Week", "artist": "A", "time": "10:00:00"}]
        st.history_archive_path.write_text(json.dumps(old), "utf-8")
        st.persist_history = False
        real = Path.read_text

        def locked(path, *args, **kwargs):
            if path == st.history_archive_path:
                raise PermissionError("locked")
            return real(path, *args, **kwargs)

        with mock.patch.object(Path, "read_text", locked):
            set_persist_history(st, True)
            self._record("Today")
            _persist_history_archive(st)
        self.assertEqual(self._archived(), ["Last Week"])
        _persist_history_archive(st)
        self.assertEqual(self._archived(), ["Today", "Last Week"])

    def test_an_archive_with_a_bom_is_read_not_set_aside(self):
        path = fastapi_app.state.history_archive_path
        path.write_text(json.dumps([{"title": "T"}]), "utf-8-sig")
        self.assertEqual(read_history_archive(path), [{"title": "T"}])

    def test_the_user_is_told_that_history_is_not_being_saved(self):
        st = fastapi_app.state
        st.history_archive_path.mkdir()  # there, but cannot be read
        st.persist_history = False
        set_persist_history(st, True)
        self.assertTrue(_snapshot_payload(st)["history_unsaved"])
        st.history_archive_path.rmdir()
        _persist_history_archive(st)
        self.assertFalse(_snapshot_payload(st)["history_unsaved"])


if __name__ == "__main__":
    unittest.main()
