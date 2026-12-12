"""First-run setup: what the wizard reads, and that nothing goes online before setup is confirmed."""

from pathlib import Path
import re
import sys
from unittest import mock
import unittest

TESTS = Path(__file__).resolve().parent
sys.path[:0] = [str(TESTS), str(TESTS.parent)]

from app import app as fastapi_app
from app_case import AppStateCase
from session_store import _snapshot_payload
from track_models import song


def cover(title="Aurora Sky", **extra) -> dict:
    return {**song(title, "Singer", "Кавер / Мелодия (Deezer)"), "match_kind": "composition_unknown_version", **extra}


class BeforeSetupTests(AppStateCase):
    def test_snapshot_has_every_field_the_setup_wizard_reads(self):
        source = (TESTS.parent / "static" / "wizard.js").read_text(encoding="utf-8")
        body = source[source.index("syncFromState(snap"):source.index("getAudioSignalState()")]
        fields = set(re.findall(r"\bsnap\??\.(\w+)", body))
        fastapi_app.state.privacy_mode = True
        snapshot = _snapshot_payload(fastapi_app.state)
        self.assertLessEqual(fields - {"active_device"}, set(snapshot))
        self.assertIs(snapshot["privacy_mode"], True)

    async def test_import_cannot_go_online_before_first_run_setup(self):
        st = fastapi_app.state
        st.setup_completed = False
        st.offline_mode = True
        st.offline_forced_by_env = False
        st.recognizer = mock.MagicMock()
        bundle = {"schema": "hearshape-settings-bundle/v1", "sections": {"app_prefs": {"offline_mode": False}}}
        await self._post("/api/settings/import", {"bundle": bundle})
        self.assertTrue(st.offline_mode)
        self.assertNotIn(mock.call(False), st.recognizer.set_offline.call_args_list)

        st.setup_completed = True
        await self._post("/api/settings/import", {"bundle": bundle})
        self.assertFalse(st.offline_mode)
        st.recognizer.set_offline.assert_called_with(False)

    async def test_wizard_save_order_stays_local_until_setup_is_confirmed(self):
        st = fastapi_app.state
        st.setup_completed = False
        st.offline_mode = True
        await self._post("/api/config", {"offline_mode": False})
        reply = await self._post("/api/providers/test", {"provider": "audd"})
        self.assertEqual(reply["status"], "offline")
        await self._post("/api/config", {"setup_completed": True})
        self.assertFalse(st.offline_mode)
        reply = await self._post("/api/providers/test", {"provider": "audd"})
        self.assertNotEqual(reply["status"], "offline")

    def test_remote_covers_are_hidden_until_setup_is_confirmed(self):
        st = fastapi_app.state
        st.setup_completed, st.offline_mode = False, False
        st.current = {"title": "T", "artist": "A", "cover": "https://is1-ssl.mzstatic.com/a.jpg"}
        payload = _snapshot_payload(st)
        self.assertFalse(payload["current"].get("cover"))
        self.assertFalse(payload["offline_mode"])  # the stored choice is still published


if __name__ == "__main__":
    unittest.main()
