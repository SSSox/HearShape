import asyncio
from types import SimpleNamespace
import unittest

from app import HOST, PORT, app, publish_library_status, update_config


def state(indexing):
    return SimpleNamespace(library_status={"indexing": indexing, "indexed": 0, "path": "music", "error": ""})


class LibraryStatusTests(unittest.TestCase):
    def test_startup_catalog_is_not_reported_as_empty(self):
        current = state(indexing=False)
        publish_library_status(current, SimpleNamespace(library_count=3))
        self.assertEqual(current.library_status["indexed"], 3)
        self.assertEqual(current.library_status["path"], "music")

    def test_running_rescan_keeps_its_own_status(self):
        current = state(indexing=True)
        publish_library_status(current, SimpleNamespace(library_count=3))
        self.assertEqual(current.library_status["indexed"], 0)

    def test_settings_reply_keeps_the_library_count(self):
        """The page redraws the library line from this reply: without the status it showed 0 tracks."""
        headers = SimpleNamespace(getlist=lambda name: [f"{HOST}:{PORT}"] if name == "host" else [f"http://{HOST}:{PORT}"])

        async def empty():
            return {}

        previous = getattr(app.state, "library_status", None)
        app.state.library_status = {"indexing": False, "indexed": 3, "path": "music", "error": ""}
        try:
            reply = asyncio.run(update_config(SimpleNamespace(headers=headers, json=empty)))
        finally:
            app.state.library_status = previous
        self.assertEqual(reply["library_status"]["indexed"], 3)


if __name__ == "__main__":
    unittest.main()
