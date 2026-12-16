"""The local server: request size limits and the log buffer."""

import logging
from pathlib import Path
import sys
import unittest

TESTS = Path(__file__).resolve().parent
sys.path[:0] = [str(TESTS), str(TESTS.parent)]

import app as app_module
from app_case import AppRouteCase, HOST, PORT
from logging_setup import RingBufferHandler


class RequestBodyLimitTests(unittest.IsolatedAsyncioTestCase):
    async def _status(self, method, headers):
        sent = []

        async def inner(scope, receive, send):
            await send({"type": "http.response.start", "status": 204, "headers": []})
            await send({"type": "http.response.body", "body": b""})

        async def receive():
            return {"type": "http.request", "body": b"", "more_body": False}

        async def send(message):
            sent.append(message)

        limit = app_module.BodyLimitMiddleware(inner, max_bytes=1000)
        await limit({"type": "http", "method": method, "headers": headers}, receive, send)
        return sent[0]["status"]

    async def test_an_oversized_or_unsized_body_is_refused_before_it_is_read(self):
        self.assertEqual(await self._status("POST", [(b"content-length", b"1000")]), 204)
        self.assertEqual(await self._status("POST", []), 204)
        self.assertEqual(await self._status("POST", [(b"content-length", b"1001")]), 413)
        self.assertEqual(await self._status("POST", [(b"content-length", b"-5")]), 413)
        self.assertEqual(await self._status("POST", [(b"transfer-encoding", b"chunked")]), 411)
        self.assertEqual(await self._status("GET", [(b"content-length", b"99999")]), 204)

    def test_the_limit_leaves_room_for_the_largest_audio_upload(self):
        limits = [m for m in app_module.app.user_middleware if m.cls is app_module.BodyLimitMiddleware]
        self.assertEqual(len(limits), 1)
        self.assertGreater(limits[0].kwargs["max_bytes"], app_module.MAX_UPLOAD_BYTES)


class LogLevelFilterTests(unittest.TestCase):
    def test_a_name_that_is_not_a_level_does_not_break_the_filter(self):
        handler = RingBufferHandler()
        handler.emit(logging.LogRecord("hearshape", logging.WARNING, __file__, 1, "careful", None, None))

        # logging.BASIC_FORMAT is a string: comparing a level number with it raised TypeError.
        self.assertEqual(len(handler.recent(level="basic_format")), 1)
        self.assertEqual(len(handler.recent(level="error")), 0)
        self.assertEqual(len(handler.recent(level="warning")), 1)



class ResponseHeaderTests(AppRouteCase):
    async def test_the_page_is_refused_on_another_port(self):
        status, _ = await self._asgi_request("GET", "/", headers={"Host": f"{HOST}:9999"})
        self.assertEqual(status, 403)
        status, _ = await self._asgi_request("GET", "/", headers={"Host": f"{HOST}:{PORT}"})
        self.assertEqual(status, 200)

    async def test_api_answers_are_not_sniffed_cached_or_embedded_elsewhere(self):
        status, raw, _ = await self._asgi_request_full("GET", "/api/models", headers={"Host": f"{HOST}:{PORT}"})
        headers = dict(raw)
        self.assertEqual(status, 200)
        self.assertEqual(headers.get("x-content-type-options"), "nosniff")
        self.assertEqual(headers.get("cache-control"), "no-store")
        self.assertEqual(headers.get("cross-origin-resource-policy"), "same-origin")
        _, hello_raw, _ = await self._asgi_request_full("GET", "/api/companion/hello", headers={"Host": f"{HOST}:{PORT}"})
        hello = dict(hello_raw)
        self.assertNotIn("cross-origin-resource-policy", hello)


if __name__ == "__main__":
    unittest.main()
