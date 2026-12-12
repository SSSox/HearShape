"""Searching by melody from the buffer: who may search, what the result is called, how searches are tracked."""

import asyncio
import json
from pathlib import Path
import sys
import unittest

TESTS = Path(__file__).resolve().parent
sys.path[:0] = [str(TESTS), str(TESTS.parent)]

import numpy as np

from app import app as fastapi_app
from app_case import AppStateCase
from recognition import Recognition
from session_store import get_melody_snapshot_store
import session_store


class BufferSearchAccessTests(AppStateCase):
    async def test_a_buffer_snapshot_cannot_be_searched_without_a_ui_session(self):
        store = get_melody_snapshot_store(fastapi_app.state)
        snap = store.create(samples=np.zeros(16000 * 5), rate=16000, peaks=[], duration_sec=5.0, owner_sid="owner")
        reply = await self._asgi_request("POST", "/api/recognize-melody", headers=self._same_origin_headers() | {"content-type": "application/json"},
                                         body=json.dumps({"snapshot_id": snap["id"], "mode": "local_only"}).encode())
        self.assertEqual(reply[0], 403)


class ConcurrentSearchTests(unittest.IsolatedAsyncioTestCase):
    async def test_concurrent_searches_do_not_share_the_block_reason(self):
        rec = Recognition(None, None, None)
        first_set = asyncio.Event()

        async def blocked():
            rec.last_file_block_reason = "privacy_speech_skip"
            first_set.set()
            await asyncio.sleep(0)
            return rec.last_file_block_reason

        async def clean():
            await first_set.wait()
            rec.last_file_block_reason = ""
            return rec.last_file_block_reason

        self.assertEqual(await asyncio.gather(blocked(), clean()), ["privacy_speech_skip", ""])


class BufferLabelTests(unittest.TestCase):
    def test_label_names_the_audio_that_was_there(self):
        from melody_routes import buffer_lookup_label
        ring = session_store.RollingAudioBuffer()
        ring.append_pcm(bytes(2 * 2 * 16000 * 3), 16000, 2)  # three seconds, stereo
        raw, rate, channels = ring.get_recent(15.0)
        self.assertEqual(buffer_lookup_label(raw, rate, channels), "Из буфера (последние 3с)")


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


if __name__ == "__main__":
    unittest.main()
