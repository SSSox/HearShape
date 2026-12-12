"""Shared base classes for tests that call the app's routes in process, without a running server."""

import asyncio
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest import mock

TESTS = Path(__file__).resolve().parent
sys.path[:0] = [str(TESTS), str(TESTS.parent)]

from app import HOST, PORT, app as fastapi_app
from session_store import _record_history
from visual_settings import normalize_config


async def asgi_request_full(method: str, path: str, *, body: bytes = b"", headers: dict | None = None):
    """One request straight into the ASGI app: (status, headers, body)."""
    raw_headers = [(k.lower().encode("latin-1"), v.encode("latin-1")) for k, v in (headers or {}).items()]
    p, _, qs = path.partition("?")
    scope = {
        "type": "http",
        "asgi": {"version": "3.0"},
        "http_version": "1.1",
        "method": method,
        "scheme": "http",
        "path": p,
        "raw_path": p.encode("utf-8"),
        "query_string": qs.encode("utf-8"),
        "headers": raw_headers,
        "client": ("127.0.0.1", 55100),
        "server": (HOST, PORT),
    }
    sent_body = False

    async def receive():
        nonlocal sent_body
        if not sent_body:
            sent_body = True
            return {"type": "http.request", "body": body, "more_body": False}
        return {"type": "http.disconnect"}

    status_code = 500
    resp_headers: list[tuple[str, str]] = []
    chunks: list[bytes] = []

    async def send(msg):
        nonlocal status_code
        if msg["type"] == "http.response.start":
            status_code = msg["status"]
            resp_headers.extend((k.decode("latin-1").lower(), v.decode("latin-1")) for k, v in msg.get("headers", []))
        elif msg["type"] == "http.response.body":
            chunks.append(msg.get("body", b""))

    await fastapi_app(scope, receive, send)
    return status_code, resp_headers, b"".join(chunks)


async def asgi_request(method: str, path: str, *, body: bytes = b"", headers: dict | None = None):
    status_code, _, body_bytes = await asgi_request_full(method, path, body=body, headers=headers)
    return status_code, body_bytes


def same_origin_headers() -> dict[str, str]:
    """What the app's own page sends, so the request passes the same-origin check."""
    return {"Host": f"{HOST}:{PORT}", "Origin": f"http://{HOST}:{PORT}", "Content-Type": "application/json"}


def fill_missing_state(st) -> None:
    """The app state is normally filled at startup; the tests skip startup, so give it the defaults."""
    defaults = {
        "history": list, "clients": set, "visual_clients": set, "current": lambda: None,
        "status": lambda: "waiting", "visual_config_lock": asyncio.Lock,
        "visual_config": lambda: normalize_config({}),
        "privacy_mode": lambda: False, "offline_mode": lambda: False, "persist_history": lambda: False,
    }
    for name, make in defaults.items():
        if not hasattr(st, name):
            setattr(st, name, make())
    if not hasattr(st, "visual_state"):
        from visual_state import VisualStateEngine
        st.visual_state = VisualStateEngine(st.visual_config["visual"])


class AppRouteCase(unittest.IsolatedAsyncioTestCase):
    """Calls routes on the shared app state. Use AppStateCase when the test changes that state."""

    def setUp(self):
        fill_missing_state(fastapi_app.state)

    async def _asgi_request_full(self, method: str, path: str, *, body: bytes = b"", headers: dict | None = None):
        return await asgi_request_full(method, path, body=body, headers=headers)

    async def _asgi_request(self, method: str, path: str, *, body: bytes = b"", headers: dict | None = None):
        return await asgi_request(method, path, body=body, headers=headers)

    def _same_origin_headers(self) -> dict[str, str]:
        return same_origin_headers()


class AppStateCase(AppRouteCase):
    """A copy of the app state that is thrown away after the test; every file a route may write is in self.tmp."""

    def setUp(self):
        state_copy = mock.patch.dict(fastapi_app.state._state)
        state_copy.start()
        self.addCleanup(state_copy.stop)
        super().setUp()
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = Path(tmp.name)
        st = fastapi_app.state
        st.history = []
        st._archive_excluded_ids = set()
        st._archive_retained = []
        st.history_archive_path = self.tmp / "history_archive.json"
        st.app_prefs_path = self.tmp / "app_prefs.json"
        st.history_prefs_path = self.tmp / "history_prefs.json"
        st.collections_path = self.tmp / "collections.json"
        st.collections = {"Избранное": []}
        st.visual_config_path = self.tmp / "visualizer.json"
        st.privacy_forced_by_env = False
        st.offline_forced_by_env = False
        st.recognizer = None

    async def _post(self, path: str, payload: dict) -> dict:
        status, body = await self._asgi_request(
            "POST", path, body=json.dumps(payload).encode(), headers=self._same_origin_headers(),
        )
        self.assertEqual(status, 200, body)
        return json.loads(body)

    def _record(self, title: str) -> None:
        _record_history(fastapi_app.state, {"title": title, "artist": "A", "source": "Test"}, attach_live_scene=False)

    def _archived(self) -> list[str]:
        path = fastapi_app.state.history_archive_path
        return [row["title"] for row in json.loads(path.read_text(encoding="utf-8"))]
