"""The browser extension's link to the app: who may post a tab, and how the extension finds the app."""

import json
from pathlib import Path
import sys
import threading
from types import SimpleNamespace
import unittest

TESTS = Path(__file__).resolve().parent
sys.path[:0] = [str(TESTS), str(TESTS.parent)]

from app_case import asgi_request
from audio_origin import AudioOriginWatcher
import audio_origin
import session_store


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
        host = f"{session_store.HOST}:{session_store.PORT}"
        status, raw = await asgi_request("GET", "/api/companion/hello", headers={"host": host})
        self.assertEqual((status, json.loads(raw)), (200, {"app": "HearShape"}))


if __name__ == "__main__":
    unittest.main()
