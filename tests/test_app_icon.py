import asyncio
from pathlib import Path
import unittest

from fastapi import FastAPI, Request

import session_store
from visual_routes import build_visual_router
from web_ui import csp_headers_for_mode, load_web_ui

STATIC = Path(__file__).resolve().parents[1] / "static"


class AppIconTests(unittest.TestCase):
    def test_icon_is_served_as_png(self):
        router = build_visual_router(STATIC, {})
        endpoint = next(route.endpoint for route in router.routes if route.path == "/static/{name:path}")
        request = Request({"type": "http", "method": "GET", "path": "/static/hearshape-icon.png", "query_string": b"",
                           "headers": [(b"host", f"127.0.0.1:{session_store.PORT}".encode())], "client": ("127.0.0.1", 50000),
                           "server": ("127.0.0.1", session_store.PORT), "scheme": "http", "app": FastAPI()})
        response = asyncio.run(endpoint(request, "hearshape-icon.png"))
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.media_type, "image/png")
        self.assertEqual(response.body[1:4], b"PNG")

    def test_page_links_icon_and_policy_allows_it(self):
        page, _, _, headers = load_web_ui(STATIC, host="127.0.0.1", port=8765)
        self.assertIn('rel="icon" type="image/png" href="/static/hearshape-icon.png"', page)
        for offline in (False, True):
            policy = csp_headers_for_mode(headers, offline_mode=offline)["Content-Security-Policy"]
            self.assertIn("img-src 'self'", policy)


if __name__ == "__main__":
    unittest.main()
