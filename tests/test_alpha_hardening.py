"""Regression tests for v0.1.0 hardening, security, UX, and stability fixes."""

from __future__ import annotations

import asyncio
import csv
import io
import json
import os
from pathlib import Path
import re
import sys
import tempfile
import threading
import unittest
from unittest import mock
from unittest.mock import patch
import wave

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import numpy as np

from app import HOST, PORT, app as fastapi_app
from local_catalog import AudioDurationLimitError, LocalCatalog, decode_audio_file_with_meta
import model_manager
from recognition import Recognition
from session_store import (
    RollingAudioBuffer,
    UI_SESSION_COOKIE,
    _delete_history_archive,
    _has_history_archive,
    _persist_history_archive,
    _record_history,
    _snapshot_payload,
    issue_ui_session,
    load_app_prefs,
)
from visual_settings import normalize_config, public_overlay


def _tone_pcm(freq_hz: float, duration_sec: float, rate: int = 16000) -> bytes:
    n = int(round(duration_sec * rate))
    t = np.arange(n, dtype=np.float32) / float(rate)
    sig = (0.45 * np.sin(2.0 * np.pi * freq_hz * t) * 32767.0).astype("<i2")
    return sig.tobytes()


class AlphaHardeningTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        st = fastapi_app.state
        if not hasattr(st, "history"):
            st.history = []
        if not hasattr(st, "clients"):
            st.clients = set()
        if not hasattr(st, "visual_clients"):
            st.visual_clients = set()
        if not hasattr(st, "current"):
            st.current = None
        if not hasattr(st, "status"):
            st.status = "waiting"
        if not hasattr(st, "visual_config_lock"):
            st.visual_config_lock = asyncio.Lock()
        if not hasattr(st, "visual_config"):
            st.visual_config = normalize_config({})
        if not hasattr(st, "visual_state"):
            from visual_state import VisualStateEngine
            st.visual_state = VisualStateEngine(st.visual_config["visual"])
        if not hasattr(st, "privacy_mode"):
            st.privacy_mode = False
        if not hasattr(st, "offline_mode"):
            st.offline_mode = False
        if not hasattr(st, "persist_history"):
            st.persist_history = False

    async def _asgi_request_full(self, method: str, path: str, *, body: bytes = b"", headers: dict | None = None):
        raw_headers = [
            (k.lower().encode("latin-1"), v.encode("latin-1"))
            for k, v in (headers or {}).items()
        ]
        if "?" in path:
            p, qs = path.split("?", 1)
        else:
            p, qs = path, ""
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
                resp_headers.extend(
                    (k.decode("latin-1").lower(), v.decode("latin-1"))
                    for k, v in msg.get("headers", [])
                )
            elif msg["type"] == "http.response.body":
                chunks.append(msg.get("body", b""))

        await fastapi_app(scope, receive, send)
        return status_code, resp_headers, b"".join(chunks)

    async def _asgi_request(self, method: str, path: str, *, body: bytes = b"", headers: dict | None = None):
        status_code, _, body_bytes = await self._asgi_request_full(method, path, body=body, headers=headers)
        return status_code, body_bytes

    def _same_origin_headers(self) -> dict[str, str]:
        return {
            "Host": f"{HOST}:{PORT}",
            "Origin": f"http://{HOST}:{PORT}",
            "Content-Type": "application/json",
        }

    async def test_atomic_obs_theme_upsert_delete_and_conflict_resolution(self):
        with tempfile.TemporaryDirectory() as td:
            fastapi_app.state.visual_config_path = Path(td) / "visualizer.json"
            fastapi_app.state.visual_config = normalize_config({})
            hdr = self._same_origin_headers()

            # Tab 1 creates ThemeA, Tab 2 creates ThemeB independently -> BOTH must survive
            st1, b1 = await self._asgi_request(
                "POST", "/api/visual",
                body=json.dumps({"theme_upsert": {"name": "ThemeA", "value": {"x": 15}}}).encode(),
                headers=hdr,
            )
            self.assertEqual(st1, 200)
            c1 = json.loads(b1)
            self.assertIn("ThemeA", c1["themes"])
            self.assertEqual(c1["themeVersions"]["ThemeA"], 1)

            st2, b2 = await self._asgi_request(
                "POST", "/api/visual",
                body=json.dumps({"theme_upsert": {"name": "ThemeB", "value": {"x": 40}}}).encode(),
                headers=hdr,
            )
            self.assertEqual(st2, 200)
            c2 = json.loads(b2)
            self.assertIn("ThemeA", c2["themes"])
            self.assertIn("ThemeB", c2["themes"])
            self.assertNotIn("ThemeA", c2["deletedThemes"])

            # Tab 1 updates ThemeA (v1 -> v2)
            st3, b3 = await self._asgi_request(
                "POST", "/api/visual",
                body=json.dumps({"theme_upsert": {"name": "ThemeA", "value": {"x": 22}, "expected_version": 1}}).encode(),
                headers=hdr,
            )
            self.assertEqual(st3, 200)
            self.assertEqual(json.loads(b3)["themeVersions"]["ThemeA"], 2)

            # Tab 2 tries to update ThemeA with stale expected_version=1 -> HTTP 409 Conflict!
            st4, b4 = await self._asgi_request(
                "POST", "/api/visual",
                body=json.dumps({"theme_upsert": {"name": "ThemeA", "value": {"x": 77}, "expected_version": 1}}).encode(),
                headers=hdr,
            )
            self.assertEqual(st4, 409)
            err4 = json.loads(b4)
            self.assertTrue(err4["conflict"])
            self.assertEqual(err4["current_version"], 2)
            self.assertEqual(err4["server_theme"]["x"], 22)

            # Force overwrite resolves conflict cleanly (v2 -> v3)
            st5, b5 = await self._asgi_request(
                "POST", "/api/visual",
                body=json.dumps({"theme_upsert": {"name": "ThemeA", "value": {"x": 77}, "force": True}}).encode(),
                headers=hdr,
            )
            self.assertEqual(st5, 200)
            self.assertEqual(json.loads(b5)["themeVersions"]["ThemeA"], 3)

            # Atomic delete removes ThemeB without touching ThemeA
            st6, b6 = await self._asgi_request(
                "POST", "/api/visual",
                body=json.dumps({"theme_delete": {"name": "ThemeB"}}).encode(),
                headers=hdr,
            )
            self.assertEqual(st6, 200)
            c6 = json.loads(b6)
            self.assertIn("ThemeA", c6["themes"])
            self.assertNotIn("ThemeB", c6["themes"])
            self.assertIn("ThemeB", c6["deletedThemes"])

    async def test_pinned_melody_snapshot_and_session_preview_token(self):
        rb = RollingAudioBuffer(max_seconds=32.0)
        rb.append_pcm(_tone_pcm(220.0, 8.0, rate=16000), 16000, 1)
        fastapi_app.state.ring_buffer = rb
        fastapi_app.state.catalog = LocalCatalog(None, threading.Event(), cache_path=None)
        fastapi_app.state.recognizer = Recognition(None, None, fastapi_app.state.catalog)

        # Obtain a real authorized UI session from GET / (HttpOnly cookie + meta token)
        st_idx, idx_hdrs, idx_body = await self._asgi_request_full("GET", "/", headers={"Host": f"{HOST}:{PORT}"})
        self.assertEqual(st_idx, 200)
        set_cookies = [v for k, v in idx_hdrs if k == "set-cookie" and UI_SESSION_COOKIE in v]
        self.assertTrue(set_cookies)
        m_sid = re.search(rf"{UI_SESSION_COOKIE}=([^;]+)", set_cookies[0])
        m_tok = re.search(r'<meta name="hearshape-ui-token" content="([^"]+)">', idx_body.decode("utf-8"))
        self.assertIsNotNone(m_sid)
        self.assertIsNotNone(m_tok)
        ui_sid = m_sid.group(1)
        ui_tok = m_tok.group(1)
        ui_hdrs = {
            "Host": f"{HOST}:{PORT}",
            "Cookie": f"{UI_SESSION_COOKIE}={ui_sid}",
            "X-HearShape-Token": ui_tok,
        }

        # Unauthenticated waveform MUST fail with HTTP 403
        st_unauth_wf, _ = await self._asgi_request("GET", "/api/melody/waveform?refresh=1", headers={"Host": f"{HOST}:{PORT}"})
        self.assertEqual(st_unauth_wf, 403)

        st_wf, raw_wf = await self._asgi_request("GET", "/api/melody/waveform?refresh=1", headers=ui_hdrs)
        self.assertEqual(st_wf, 200)
        wf = json.loads(raw_wf)
        snap_id = wf["snapshot_id"]
        self.assertTrue(snap_id)
        self.assertNotIn("preview_token", wf)
        self.assertTrue(wf.get("captured_at"))
        self.assertFalse(wf.get("is_stale"))

        # Query-string token without cookie+header MUST fail with HTTP 403
        st_qs_tok, _ = await self._asgi_request(
            "GET", f"/api/melody/preview.wav?snapshot_id={snap_id}&token={ui_tok}&start=1&end=4",
            headers={"Host": f"{HOST}:{PORT}"},
        )
        self.assertEqual(st_qs_tok, 403)

        # Different UI session cannot read Session 1's pinned snapshot -> HTTP 404
        sid2, tok2 = issue_ui_session(fastapi_app.state)
        st_other, _ = await self._asgi_request(
            "GET", f"/api/melody/preview.wav?snapshot_id={snap_id}&start=1&end=4",
            headers={"Host": f"{HOST}:{PORT}", "Cookie": f"{UI_SESSION_COOKIE}={sid2}", "X-HearShape-Token": tok2},
        )
        self.assertEqual(st_other, 404)

        # Unknown snapshot -> HTTP 404
        st_missing, _ = await self._asgi_request(
            "GET", "/api/melody/preview.wav?snapshot_id=nonexistent&start=1&end=4",
            headers=ui_hdrs,
        )
        self.assertEqual(st_missing, 404)

        # Capture preview WAV before rolling buffer mutates
        st_wav1, wav1 = await self._asgi_request(
            "GET", f"/api/melody/preview.wav?snapshot_id={snap_id}&start=1&end=4",
            headers=ui_hdrs,
        )
        self.assertEqual(st_wav1, 200)
        self.assertTrue(wav1.startswith(b"RIFF"))

        # Overwrite the ENTIRE rolling buffer with completely different audio (880 Hz for 32s)
        rb.append_pcm(_tone_pcm(880.0, 32.0, rate=16000), 16000, 1)

        # Existing snapshot reports is_stale=True when checked, yet STILL returns byte-identical audio!
        st_wf_stale, raw_wf_stale = await self._asgi_request(
            "GET", f"/api/melody/waveform?snapshot_id={snap_id}",
            headers=ui_hdrs,
        )
        self.assertEqual(st_wf_stale, 200)
        self.assertTrue(json.loads(raw_wf_stale)["is_stale"])

        st_wav2, wav2 = await self._asgi_request(
            "GET", f"/api/melody/preview.wav?snapshot_id={snap_id}&start=1&end=4",
            headers=ui_hdrs,
        )
        self.assertEqual(st_wav2, 200)
        self.assertEqual(wav1, wav2)

    async def test_streaming_upload_413_duration_400_concurrency_429_and_server_cancel(self):
        hdr_bin = {
            "Host": f"{HOST}:{PORT}",
            "Origin": f"http://{HOST}:{PORT}",
            "Content-Type": "application/octet-stream",
            "X-Filename": "huge.wav",
            "Content-Length": str(25 * 1024 * 1024),
        }
        fastapi_app.state.catalog = LocalCatalog(None, threading.Event(), cache_path=None)
        fastapi_app.state.recognizer = Recognition(None, None, fastapi_app.state.catalog)

        # 1. Oversized upload rejected early with HTTP 413
        st_big, _ = await self._asgi_request("POST", "/api/recognize-file", body=b"0123", headers=hdr_bin)
        self.assertEqual(st_big, 413)
        st_big2, _ = await self._asgi_request("POST", "/api/recognize-melody", body=b"0123", headers=hdr_bin)
        self.assertEqual(st_big2, 413)

        # 2. Real 601-second WAV is NOT silently truncated at 600s -> explicit HTTP 400!
        wav_buf = io.BytesIO()
        with wave.open(wav_buf, "wb") as wf:
            wf.setnchannels(1)
            wf.setsampwidth(2)
            wf.setframerate(8000)
            wf.writeframes(b"\x00\x00" * (8000 * 601))
        wav_601_bytes = wav_buf.getvalue()
        with self.assertRaises(AudioDurationLimitError):
            decode_audio_file_with_meta(wav_601_bytes, "overlimit.wav", max_seconds=600.0)
        hdr_wav = {
            "Host": f"{HOST}:{PORT}",
            "Origin": f"http://{HOST}:{PORT}",
            "Content-Type": "application/octet-stream",
            "X-Filename": "overlimit.wav",
        }
        st_long, b_long = await self._asgi_request("POST", "/api/recognize-file", body=wav_601_bytes, headers=hdr_wav)
        self.assertEqual(st_long, 400)
        long_data = json.loads(b_long)
        self.assertEqual(long_data.get("duration_status"), "exceeds_limit")
        self.assertIn("10 минут", long_data.get("message", ""))

        # 3. Concurrency cap (> 2 simultaneous searches -> HTTP 429 BEFORE decoding!)
        rb = RollingAudioBuffer(max_seconds=32.0)
        rb.append_pcm(_tone_pcm(330.0, 6.0, rate=16000), 16000, 1)
        fastapi_app.state.ring_buffer = rb
        fastapi_app.state._active_search_count = 2
        try:
            with patch("melody_routes.decode_audio_file_with_meta") as mock_decode:
                st_429, _ = await self._asgi_request(
                    "POST", "/api/recognize-melody",
                    body=b"RIFF12345678",
                    headers=hdr_wav,
                )
                self.assertEqual(st_429, 429)
                mock_decode.assert_not_called()
        finally:
            fastapi_app.state._active_search_count = 0

        # 4. Server-side cancellation stops search and NEVER writes late result to history
        fastapi_app.state.history.clear()
        fastapi_app.state.last_lookup = None
        started = asyncio.Event()

        async def _slow_melody(*args, **kwargs):
            started.set()
            await asyncio.sleep(5.0)
            return {
                "match_kind": "recording",
                "best": {"title": "Should Not Be Written", "artist": "Ghost", "source": "Test"},
                "candidates": [],
                "stages": [],
                "tip": "",
            }

        with patch("melody_routes.recognize_hybrid_melody", side_effect=_slow_melody):
            search_task = asyncio.create_task(self._asgi_request(
                "POST", "/api/recognize-melody",
                body=json.dumps({"start_sec": 0, "end_sec": 5, "search_id": "cancel-me-1", "mode": "local_only"}).encode(),
                headers=self._same_origin_headers(),
            ))
            await asyncio.wait_for(started.wait(), timeout=2.0)
            st_can, raw_can = await self._asgi_request(
                "POST", "/api/recognize-melody/cancel",
                body=json.dumps({"search_id": "cancel-me-1"}).encode(),
                headers=self._same_origin_headers(),
            )
            self.assertEqual(st_can, 200)
            self.assertTrue(json.loads(raw_can)["cancelled"])
            st_res, raw_res = await asyncio.wait_for(search_task, timeout=2.0)
            self.assertEqual(st_res, 200)
            self.assertTrue(json.loads(raw_res).get("cancelled"))
            self.assertEqual(len(fastapi_app.state.history), 0)
            self.assertIsNone(fastapi_app.state.last_lookup)

    async def test_widget_center_snap_and_independent_fps(self):
        with tempfile.TemporaryDirectory() as td:
            fastapi_app.state.visual_config_path = Path(td) / "visualizer.json"
            fastapi_app.state.visual_config = normalize_config({"widget": {"pinned": True, "clickThrough": True}})

            class FakeDesktopManager:
                def __init__(self):
                    self.calls: list[tuple] = []

                def command(self, ticket, cmd, payload=None):
                    self.calls.append((cmd, dict(payload or {})))
                    return True

            fake_mgr = FakeDesktopManager()
            prev_mgr = getattr(fastapi_app.state, "desktop_windows", None)
            fastapi_app.state.desktop_windows = fake_mgr
            try:
                hdr = self._same_origin_headers()
                st_c, raw_c = await self._asgi_request(
                    "POST", "/api/visual/window",
                    body=json.dumps({"command": "center"}).encode(),
                    headers=hdr,
                )
                self.assertEqual(st_c, 200)
                res_c = json.loads(raw_c)
                self.assertTrue(res_c["ok"])
                self.assertFalse(res_c["widget"]["clickThrough"])
                self.assertEqual(fake_mgr.calls[-1][0], "center")

                st_s, raw_s = await self._asgi_request(
                    "POST", "/api/visual/window",
                    body=json.dumps({"command": "snap", "snap": False}).encode(),
                    headers=hdr,
                )
                self.assertEqual(st_s, 200)
                self.assertFalse(json.loads(raw_s)["widget"]["snap"])
                self.assertEqual(fake_mgr.calls[-1][0], "snap")
            finally:
                fastapi_app.state.desktop_windows = prev_mgr

        # Widget independent FPS cap: 0 inherits Sphere FPS, explicit 30 caps widget to 30
        cfg_inherit = normalize_config({"visual": {"fps": 120}, "widget": {"fps": 0}})
        self.assertEqual(public_overlay(cfg_inherit, None, True, True, mode="desktop")["theme"]["fps"], 120)
        cfg_cap = normalize_config({"visual": {"fps": 120}, "widget": {"fps": 30}})
        pub_cap = public_overlay(cfg_cap, None, True, True, mode="desktop")
        self.assertEqual(pub_cap["theme"]["fps"], 30)
        self.assertEqual(pub_cap["widget"]["fps"], 30)

    async def test_honest_archive_delete_and_no_resurrection(self):
        with tempfile.TemporaryDirectory() as td:
            arch = Path(td) / "history_archive.json"
            fastapi_app.state.history_archive_path = arch
            fastapi_app.state.history.clear()
            fastapi_app.state.persist_history = True
            if hasattr(fastapi_app.state, "_archive_excluded_ids"):
                fastapi_app.state._archive_excluded_ids.clear()

            # Deleting absent archive reports archive_deleted=False honestly
            st0, b0 = await self._asgi_request(
                "POST", "/api/history/clear",
                body=json.dumps({"scope": "archive"}).encode(),
                headers=self._same_origin_headers(),
            )
            self.assertEqual(st0, 200)
            d0 = json.loads(b0)
            self.assertFalse(d0["archive_deleted"])
            self.assertFalse(d0["has_saved_archive"])

            # Record Track 1 -> persisted to disk
            _record_history(fastapi_app.state, {"title": "Old Song", "artist": "Artist 1", "source": "Test"}, attach_live_scene=False)
            self.assertTrue(_has_history_archive(fastapi_app.state))
            self.assertTrue(arch.exists())

            # Delete archive ONLY (session still keeps Old Song)
            st1, b1 = await self._asgi_request(
                "POST", "/api/history/clear",
                body=json.dumps({"scope": "archive"}).encode(),
                headers=self._same_origin_headers(),
            )
            self.assertEqual(st1, 200)
            d1 = json.loads(b1)
            self.assertTrue(d1["archive_deleted"])
            self.assertFalse(d1["has_saved_archive"])
            self.assertFalse(arch.exists())
            self.assertEqual(len(fastapi_app.state.history), 1)

            # Record Track 2 -> new archive MUST contain ONLY Track 2, NEVER resurrect Old Song!
            _record_history(fastapi_app.state, {"title": "Fresh Song", "artist": "Artist 2", "source": "Test"}, attach_live_scene=False)
            self.assertTrue(arch.exists())
            saved_rows = json.loads(arch.read_text(encoding="utf-8"))
            self.assertEqual([r["title"] for r in saved_rows], ["Fresh Song"])

            fastapi_app.state.persist_history = False
            fastapi_app.state.history.clear()

    def test_yamnet_sha256_integrity_and_offline_block(self):
        with tempfile.TemporaryDirectory() as td:
            mdir = Path(td)
            # Tampered files must fail has_valid_yamnet() even if sizes exceed minimums
            (mdir / model_manager.YAMNET_ONNX_NAME).write_bytes(b"X" * 1_100_000)
            (mdir / model_manager.YAMNET_CLASS_MAP_NAME).write_bytes(b"Y" * 3_000)
            self.assertFalse(model_manager.has_valid_yamnet(mdir))

            # Offline flag strictly blocks scheduling and download
            self.assertFalse(model_manager.schedule_yamnet_download(mdir, offline=True))
            self.assertFalse(model_manager.download_yamnet_model(mdir, offline=True))

    def test_public_alpha_ui_and_governance_contracts(self):
        root = ROOT
        for rel in (
            "LICENSE",
            "THIRD_PARTY_NOTICES.md",
            "SECURITY.md",
            "PRIVACY.md",
            "CONTRIBUTING.md",
            ".env.example",
            ".gitattributes",
            ".github/workflows/ci.yml",
            ".github/workflows/pages.yml",
            ".github/ISSUE_TEMPLATE/bug_report.md",
            ".github/ISSUE_TEMPLATE/feature_request.md",
        ):
            p = root / rel
            self.assertTrue(p.is_file() and p.stat().st_size > 40, f"Missing or empty alpha file: {rel}")

        idx = (root / "static" / "index.html").read_text(encoding="utf-8")
        self.assertIn('id="orbQuickBar"', idx)
        self.assertIn('id="orbTriggerBadge"', idx)
        self.assertIn('id="melodyStartHandle"', idx)
        self.assertIn('id="melodyEndHandle"', idx)
        self.assertIn('id="melodySelectAllBtn"', idx)
        self.assertNotIn('id="melodyRunBufferRangeBtn"', idx)

        vc = (root / "static" / "visual-controls.js").read_text(encoding="utf-8")
        self.assertIn("Экран паузы", vc)
        self.assertIn("Лимит FPS", vc)
        self.assertIn("Лимит FPS виджета", vc)
        self.assertIn("studio-narrow-bar", vc)
        self.assertIn("theme_upsert", vc)
        self.assertIn("theme-conflict-bar", vc)

        ext_bg = (root / "browser_extension" / "background.js").read_text(encoding="utf-8")
        self.assertIn("sanitizeTabUrl", ext_bg)

        self.assertIn('id="melodySnapStatus"', idx)
        self.assertIn('id="audioSourceCard"', idx)
        self.assertIn('id="audioSignalFill"', idx)
        self.assertIn('id="audioDiagHint"', idx)
        self.assertIn('id="collectionsCard"', idx)
        self.assertIn("Узнать, что играет", idx)
        self.assertIn("Открыть визуализатор", idx)
        self.assertIn("Настроить вывод", idx)
        self.assertIn("studio-pinned-head", vc)
        pages = (root / "docs" / "index.html").read_text(encoding="utf-8")
        self.assertIn("Download for Windows", pages)
        self.assertIn('id="install"', pages)
        self.assertIn('id="trailer"', pages)
        pages_ru = (root / "docs" / "index.ru.html").read_text(encoding="utf-8")
        self.assertIn("Скачать для Windows", pages_ru)
        self.assertIn("Установка", pages_ru)
        self.assertNotIn("mzstatic.com", pages_ru)
        self.assertNotIn("mzstatic.com", pages)
        self.assertNotIn("just double-click and go", pages)
        # Private/internal working checklists & provenance logs must stay out of the public tree
        self.assertFalse((root / "docs" / "PROVENANCE_AUDIT.md").exists())
        self.assertFalse((root / "docs" / "PRE_RELEASE_CHECKLIST.md").exists())
        self.assertFalse((root / "PROJECT_STATUS.md").exists())
        self.assertTrue((root / "build_release_zip.ps1").is_file())

    async def test_env_overrides_saved_online_profile_and_offline_blocks_external_covers(self):
        with tempfile.TemporaryDirectory() as td:
            cdir = Path(td)
            # Save an explicit online profile to disk
            (cdir / "app_prefs.json").write_text(
                json.dumps({"privacy_mode": False, "offline_mode": False, "persist_history": False}),
                encoding="utf-8",
            )
            with patch.dict(os.environ, {"HEARSHAPE_OFFLINE": "1", "HEARSHAPE_PRIVACY": "1"}):
                prefs = load_app_prefs(cdir)
                self.assertTrue(prefs["offline_mode"])
                self.assertTrue(prefs["privacy_mode"])
                self.assertTrue(prefs["offline_forced_by_env"])
                self.assertTrue(prefs["privacy_forced_by_env"])

            # POST /api/config must not disable env-forced modes
            fastapi_app.state.offline_mode = True
            fastapi_app.state.privacy_mode = True
            fastapi_app.state.offline_forced_by_env = True
            fastapi_app.state.privacy_forced_by_env = True
            try:
                st_cfg, raw_cfg = await self._asgi_request(
                    "POST", "/api/config",
                    body=json.dumps({"offline_mode": False, "privacy_mode": False}).encode(),
                    headers=self._same_origin_headers(),
                )
                self.assertEqual(st_cfg, 200)
                cfg_data = json.loads(raw_cfg)
                self.assertTrue(cfg_data["offline_mode"])
                self.assertTrue(cfg_data["privacy_mode"])
                self.assertTrue(cfg_data["offline_forced_by_env"])
                self.assertTrue(cfg_data["privacy_forced_by_env"])

                # Offline mode MUST strip external cover URLs from UI snapshot, OBS overlay, AND tighten CSP img-src!
                sample_track = {
                    "title": "Test Track",
                    "artist": "Test Artist",
                    "source": "Local",
                    "kind": "music",
                    "catalog_verified": True,
                    "cover": "https://is1-ssl.mzstatic.com/image/thumb/test/400x400bb.jpg",
                }
                fastapi_app.state.current = sample_track
                fastapi_app.state.history = [sample_track]
                snap = _snapshot_payload(fastapi_app.state)
                self.assertEqual(snap["current"]["cover"], "")
                self.assertEqual(snap["history"][0]["cover"], "")

                pub_off = public_overlay(
                    normalize_config({"overlay": {"enabled": True, "showCover": True}}),
                    sample_track, False, True, offline_mode=True,
                )
                self.assertEqual(pub_off["track"]["cover"], "")

                st_p, hdrs_p, _ = await self._asgi_request_full("GET", "/", headers={"Host": f"{HOST}:{PORT}"})
                self.assertEqual(st_p, 200)
                csp_p = dict(hdrs_p).get("content-security-policy", "")
                self.assertIn("img-src 'self' data: blob:;", csp_p)
                self.assertNotIn("mzstatic.com", csp_p)

                st_o, hdrs_o, _ = await self._asgi_request_full("GET", "/overlay", headers={"Host": f"{HOST}:{PORT}"})
                self.assertEqual(st_o, 200)
                csp_o = dict(hdrs_o).get("content-security-policy", "")
                self.assertIn("img-src 'self' data: blob:;", csp_o)
                self.assertNotIn("mzstatic.com", csp_o)
            finally:
                fastapi_app.state.offline_mode = False
                fastapi_app.state.privacy_mode = False
                fastapi_app.state.offline_forced_by_env = False
                fastapi_app.state.privacy_forced_by_env = False
                fastapi_app.state.current = None
                fastapi_app.state.history = []

    async def test_csv_export_neutralizes_spreadsheet_formulas_and_keeps_unicode(self):
        fastapi_app.state.privacy_mode = False
        fastapi_app.state.offline_mode = False
        fastapi_app.state.history = [
            {
                "time": "12:00:00",
                "artist": "=CMD|' /C calc'!A0",
                "title": " +SUM(A1:A2)",
                "album": "-1+1",
                "source": "@HYPERLINK(\"http://x\")",
                "lookup_label": "\tПоток",
                "origin": {"app": "Firefox", "domain": "example.com"},
            },
            {
                "time": "12:01:00",
                "artist": "YOASOBI / Кино",
                "title": "アイドル · Группа крови · 사랑 · 中文",
                "album": "The Book",
                "source": "Shazam",
                "lookup_label": "Поток",
                "origin": {"app": "Firefox", "domain": "youtube.com"},
            },
        ]
        try:
            st, raw = await self._asgi_request("GET", "/api/history/export.csv", headers={"Host": f"{HOST}:{PORT}"})
            self.assertEqual(st, 200)
            self.assertTrue(raw.startswith(b"\xef\xbb\xbf"))
            text = raw.decode("utf-8-sig")
            rows = list(csv.reader(io.StringIO(text)))
            self.assertEqual(len(rows), 3)
            # Every formula-like cell MUST be prefixed with a single quote
            self.assertTrue(rows[1][1].startswith("'="))
            self.assertTrue(rows[1][2].startswith("' +"))
            self.assertTrue(rows[1][3].startswith("'-"))
            self.assertTrue(rows[1][4].startswith("'@"))
            self.assertTrue(rows[1][5].startswith("'\t"))
            # Russian, Japanese, Korean, and Chinese characters MUST remain intact and unquoted
            self.assertEqual(rows[2][1], "YOASOBI / Кино")
            self.assertEqual(rows[2][2], "アイドル · Группа крови · 사랑 · 中文")
        finally:
            fastapi_app.state.history = []

    async def test_local_collections_crud_dedup_and_safe_csv_export(self):
        with tempfile.TemporaryDirectory() as td:
            fastapi_app.state.collections_path = Path(td) / "collections.json"
            fastapi_app.state.collections = {"Избранное": []}
            hdr = self._same_origin_headers()

            # Create a custom collection
            st_c, raw_c = await self._asgi_request(
                "POST", "/api/collections",
                body=json.dumps({"action": "create", "name": "Ночные треки"}).encode(),
                headers=hdr,
            )
            self.assertEqual(st_c, 200)
            self.assertIn("Ночные треки", json.loads(raw_c)["collections"])

            # Add tracks (including formula-like artist to test CSV safety) and verify deduplication
            t1 = {"title": "Midnight City", "artist": "M83", "album": "Hurry Up", "source": "Shazam", "time": "22:00:00"}
            t2 = {"title": "アイドル", "artist": "=CMD|' /C calc'!A0", "album": "Single", "source": "Local", "time": "22:01:00"}
            await self._asgi_request("POST", "/api/collections", body=json.dumps({"action": "add_track", "name": "Ночные треки", "track": t1}).encode(), headers=hdr)
            await self._asgi_request("POST", "/api/collections", body=json.dumps({"action": "add_track", "name": "Ночные треки", "track": t1}).encode(), headers=hdr)
            st_add, raw_add = await self._asgi_request("POST", "/api/collections", body=json.dumps({"action": "add_track", "name": "Ночные треки", "track": t2}).encode(), headers=hdr)
            self.assertEqual(st_add, 200)
            items = json.loads(raw_add)["collections"]["Ночные треки"]
            self.assertEqual(len(items), 2)

            # Export collection as formula-safe UTF-8 BOM CSV
            st_csv, raw_csv = await self._asgi_request(
                "GET", "/api/collections/export.csv?name=%D0%9D%D0%BE%D1%87%D0%BD%D1%8B%D0%B5%20%D1%82%D1%80%D0%B5%D0%BA%D0%B8",
                headers={"Host": f"{HOST}:{PORT}"},
            )
            self.assertEqual(st_csv, 200)
            self.assertTrue(raw_csv.startswith(b"\xef\xbb\xbf"))
            rows = list(csv.reader(io.StringIO(raw_csv.decode("utf-8-sig"))))
            self.assertEqual(len(rows), 3)
            self.assertTrue(rows[1][2].startswith("'="))
            self.assertEqual(rows[1][3], "アイドル")

            # Remove track and delete collection cleanly
            st_rm, raw_rm = await self._asgi_request(
                "POST", "/api/collections",
                body=json.dumps({"action": "remove_track", "name": "Ночные треки", "index": 0}).encode(),
                headers=hdr,
            )
            self.assertEqual(st_rm, 200)
            self.assertEqual(len(json.loads(raw_rm)["collections"]["Ночные треки"]), 1)

            st_del, raw_del = await self._asgi_request(
                "POST", "/api/collections",
                body=json.dumps({"action": "delete_collection", "name": "Ночные треки"}).encode(),
                headers=hdr,
            )
            self.assertEqual(st_del, 200)
            self.assertNotIn("Ночные треки", json.loads(raw_del)["collections"])

    def test_orb_quick_bar_layout_stability_no_button_shift(self):
        """Orb trigger badge must use a fixed-height non-shifting row so changing triggers never jumps sliders/buttons."""
        css = (ROOT / "static" / "app.css").read_text(encoding="utf-8")
        self.assertIn("flex-direction: column", css)
        self.assertIn("min-width: 210px", css)
        self.assertIn("height: 24px", css)
        self.assertIn("grid-template-columns: repeat(3, minmax(0, 1fr))", css)

    def test_first_run_defaults_no_silent_yamnet_download(self):
        """Fresh profile opens wizard (setup_completed=False) and NEVER silently downloads YAMNet without opt-in."""
        import model_manager
        from session_store import load_app_prefs

        with tempfile.TemporaryDirectory() as tmp:
            prefs = load_app_prefs(Path(tmp))
            self.assertFalse(prefs["setup_completed"])
            self.assertEqual(prefs["ui_mode"], "standard")
            self.assertEqual(prefs["app_lang"], "ru")
            self.assertFalse(prefs["allow_model_downloads"])
            with mock.patch.dict(os.environ, {}, clear=False):
                os.environ.pop("HEARSHAPE_AUTO_DOWNLOAD_MODELS", None)
                self.assertFalse(model_manager.schedule_yamnet_download(Path(tmp), offline=False))

    async def test_pro_to_standard_to_pro_preserves_layers_obs_and_viewer_lang(self):
        """Switching Pro -> Standard -> Pro changes visibility only and preserves every Pro coordinate, layer, and OBS viewerLang."""
        from app import app as fastapi_app
        from session_store import HOST, PORT, load_app_prefs
        from visual_settings import normalize_config, public_overlay

        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            fastapi_app.state.app_prefs_path = tmp_path / "app_prefs.json"
            fastapi_app.state.history_prefs_path = tmp_path / "history_prefs.json"
            fastapi_app.state.visual_config_path = tmp_path / "visualizer.json"
            fastapi_app.state.visual_config = normalize_config({})
            fastapi_app.state.visual_config_lock = asyncio.Lock()
            fastapi_app.state.clients = set()
            hdr = self._same_origin_headers()

            # 1. Enter Pro mode, configure particle layer + OBS coordinates + separate viewerLang
            st1, raw1 = await self._asgi_request(
                "POST", "/api/config",
                body=json.dumps({"ui_mode": "pro", "app_lang": "en", "setup_completed": True}).encode(),
                headers=hdr,
            )
            self.assertEqual(st1, 200)
            self.assertEqual(json.loads(raw1)["ui_mode"], "pro")
            st_v, _ = await self._asgi_request(
                "POST", "/api/visual",
                body=json.dumps({
                    "visual": {"effectLayers": {"sparks": {"maxParticles": 275, "speed": 2.1}}},
                    "overlay_patch": {"viewerLang": "ja", "placements": {"track": {"x": 18.5, "y": -12.0}}},
                }).encode(),
                headers=hdr,
            )
            self.assertEqual(st_v, 200)

            # 2. Switch to Standard, then back to Pro -> all Pro settings must remain untouched
            await self._asgi_request("POST", "/api/config", body=json.dumps({"ui_mode": "standard"}).encode(), headers=hdr)
            await self._asgi_request("POST", "/api/config", body=json.dumps({"ui_mode": "pro"}).encode(), headers=hdr)

            cfg = fastapi_app.state.visual_config
            self.assertEqual(cfg["visual"]["effectLayers"]["sparks"]["maxParticles"], 275)
            self.assertAlmostEqual(cfg["overlay"]["placements"]["track"]["x"], 18.5)
            self.assertEqual(cfg["overlay"]["viewerLang"], "ja")

            pub = public_overlay(cfg, None, True, True, app_lang="en")
            self.assertEqual(pub["appLang"], "en")
            self.assertEqual(pub["viewerLang"], "ja")

            reloaded = load_app_prefs(tmp_path)
            self.assertTrue(reloaded["setup_completed"])
            self.assertEqual(reloaded["app_lang"], "en")
            self.assertEqual(reloaded["ui_mode"], "pro")

    async def test_granular_online_covers_and_sanitized_diagnostic_report(self):
        """Disabling online_covers strips external artwork even when online; diagnostic report scrubs keys & personal URLs."""
        from app import app as fastapi_app
        from session_store import HOST, PORT, _snapshot_payload
        from visual_settings import normalize_config, public_overlay

        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            fastapi_app.state.app_prefs_path = tmp_path / "app_prefs.json"
            fastapi_app.state.offline_mode = False
            fastapi_app.state.privacy_mode = False
            fastapi_app.state.online_covers = False
            fastapi_app.state.online_lyrics = False
            fastapi_app.state.online_previews = False
            fastapi_app.state.current = {
                "title": "Test Track", "artist": "Artist", "kind": "music", "catalog_verified": True,
                "cover": "https://is1-ssl.mzstatic.com/image/thumb/cover.jpg",
            }
            fastapi_app.state.history = [dict(fastapi_app.state.current)]
            fastapi_app.state.status = "Listening"
            fastapi_app.state.visual_config = normalize_config({"overlay": {"showCover": True, "enabled": True}})

            snap = _snapshot_payload(fastapi_app.state)
            self.assertEqual(snap["current"]["cover"], "")
            self.assertEqual(snap["history"][0]["cover"], "")
            pub = public_overlay(fastapi_app.state.visual_config, fastapi_app.state.current, True, True, offline_mode=False, online_covers=False)
            self.assertEqual(pub["track"]["cover"], "")

            st_rep, raw_rep = await self._asgi_request("GET", "/api/debug/report", headers={"Host": f"{HOST}:{PORT}"})
            self.assertEqual(st_rep, 200)
            rep = json.loads(raw_rep)
            self.assertEqual(rep["schema"], "hearshape-diagnostic-report/v1")
            self.assertIn("audio", rep)
            self.assertIn("native_dsp", rep)
            raw_text = raw_rep.decode("utf-8")
            self.assertNotIn("mzstatic.com", raw_text)

    async def test_audio_diagnostics_voicemeeter_and_collections_versions_and_bundle_transfer(self):
        """Audio diagnostics detect Voicemeeter; collections support rename, bulk add & multi-version tracks; theme bundles preview & guard overwrite."""
        import capture
        from app import app as fastapi_app
        from session_store import HOST, PORT
        from visual_settings import normalize_config

        with mock.patch.object(capture, "_CACHED_DEVICES", [
            {"id": "default", "name": "Default System Audio (Loopback)", "kind": "loopback", "is_default": True},
            {"id": "3", "name": "Speakers (USB Audio)", "kind": "loopback", "is_default": True},
            {"id": "7", "name": "VoiceMeeter Input (VB-Audio VoiceMeeter VAIO)", "kind": "loopback", "is_default": False},
            {"id": "9", "name": "Microphone (USB)", "kind": "microphone", "is_default": False},
        ]):
            st_d, raw_d = await self._asgi_request("GET", "/api/devices/diagnose", headers={"Host": f"{HOST}:{PORT}"})
            self.assertEqual(st_d, 200)
            diag = json.loads(raw_d)
            self.assertTrue(diag["voicemeeter_detected"])
            self.assertEqual(diag["loopback_count"], 2)
            self.assertEqual(diag["microphone_count"], 1)

        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            fastapi_app.state.collections_path = tmp_path / "collections.json"
            fastapi_app.state.collections = {"Избранное": []}
            hdr = self._same_origin_headers()

            # Bulk add 2 distinct versions of the same composition + 1 exact duplicate
            tracks = [
                {"title": "Unravel", "artist": "TK", "version": "", "source": "Shazam"},
                {"title": "Unravel", "artist": "TK", "version": "Vocal Cover", "source": "Melody"},
                {"title": "Unravel", "artist": "TK", "version": "Vocal Cover", "source": "Melody"},
            ]
            st_b, raw_b = await self._asgi_request(
                "POST", "/api/collections",
                body=json.dumps({"action": "add_tracks", "name": "Избранное", "tracks": tracks}).encode(),
                headers=hdr,
            )
            self.assertEqual(st_b, 200)
            items = json.loads(raw_b)["collections"]["Избранное"]
            self.assertEqual(len(items), 2, "Distinct versions must coexist while exact duplicate is skipped")

            # Rename collection
            st_rn, raw_rn = await self._asgi_request(
                "POST", "/api/collections",
                body=json.dumps({"action": "rename", "name": "Избранное", "new_name": "Аниме каверы"}).encode(),
                headers=hdr,
            )
            self.assertEqual(st_rn, 200)
            cols_rn = json.loads(raw_rn)["collections"]
            self.assertIn("Аниме каверы", cols_rn)
            self.assertEqual(len(cols_rn["Аниме каверы"]), 2)

            # Theme & materials bundle export + preview + conflict guard + copy + overwrite into clean profile
            fastapi_app.state.visual_config_path = tmp_path / "visualizer.json"
            fastapi_app.state.visual_config_lock = asyncio.Lock()
            fastapi_app.state.visual_config = normalize_config({
                "visual": {"style": "aurora", "effectLayers": {"sparks": {"maxParticles": 222}}},
                "overlay": {"enabled": True, "musicOnly": True, "musicDevice": "7", "mode": "ncs", "placements": {"orb": {"x": 14.0, "y": -9.0}}},
                "themes": {"StreamMain": {"mode": "ncs", "placements": {"orb": {"x": 14.0, "y": -9.0}}}},
            })
            st_exp, raw_exp = await self._asgi_request(
                "GET", "/api/visual/export-bundle?theme=StreamMain&parts=theme,visual,effects",
                headers={"Host": f"{HOST}:{PORT}"},
            )
            self.assertEqual(st_exp, 200)
            bundle = json.loads(raw_exp)
            self.assertEqual(bundle["schema"], "hearshape-theme-bundle/v1")
            self.assertNotIn("musicDevice", bundle["theme"])
            self.assertNotIn("musicOnly", bundle["theme"])

            # Pre-import preview detects existing theme without modifying anything
            st_pre, raw_pre = await self._asgi_request(
                "POST", "/api/visual/import-bundle",
                body=json.dumps({"bundle": bundle, "preview_only": True}).encode(),
                headers=hdr,
            )
            self.assertEqual(st_pre, 200)
            self.assertTrue(json.loads(raw_pre)["preview"]["exists"])

            # Importing without explicit overwrite/copy returns 409 Conflict
            st_conf, _ = await self._asgi_request(
                "POST", "/api/visual/import-bundle",
                body=json.dumps({"bundle": bundle}).encode(),
                headers=hdr,
            )
            self.assertEqual(st_conf, 409)

            # Save as copy keeps original and creates a copy
            st_copy, raw_copy = await self._asgi_request(
                "POST", "/api/visual/import-bundle",
                body=json.dumps({"bundle": bundle, "mode": "copy"}).encode(),
                headers=hdr,
            )
            self.assertEqual(st_copy, 200)
            copy_name = json.loads(raw_copy)["imported_name"]
            self.assertNotEqual(copy_name, "StreamMain")
            self.assertIn("StreamMain", fastapi_app.state.visual_config["themes"])
            self.assertIn(copy_name, fastapi_app.state.visual_config["themes"])

            # Import into a completely clean profile reproduces exact coordinates & particle layer values
            fastapi_app.state.visual_config = normalize_config({})
            st_imp, raw_imp = await self._asgi_request(
                "POST", "/api/visual/import-bundle",
                body=json.dumps({"bundle": bundle, "mode": "overwrite"}).encode(),
                headers=hdr,
            )
            self.assertEqual(st_imp, 200)
            restored = fastapi_app.state.visual_config
            self.assertEqual(restored["visual"]["style"], "aurora")
            self.assertEqual(restored["visual"]["effectLayers"]["sparks"]["maxParticles"], 222)
            self.assertAlmostEqual(restored["overlay"]["placements"]["orb"]["x"], 14.0)

    async def test_wizard_partial_update_preserves_custom_palette_sparks_and_widget_width(self):
        """P0 regression: re-running wizard (Start Immediately or full flow) must never wipe custom visual/widget settings."""
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            fastapi_app.state.visual_config_path = tmp_path / "visualizer.json"
            fastapi_app.state.visual_config_lock = asyncio.Lock()
            fastapi_app.state.visual_config = normalize_config({})
            hdr = self._same_origin_headers()

            # 1. Configure custom palette=rock, sparks.size=2.35, widget.width=340
            st1, _ = await self._asgi_request(
                "POST", "/api/visual",
                body=json.dumps({
                    "visual": {"palette": "rock", "effectLayers": {"sparks": {"size": 2.35}}},
                    "widget": {"width": 340},
                }).encode(),
                headers=hdr,
            )
            self.assertEqual(st1, 200)
            cfg1 = fastapi_app.state.visual_config
            self.assertEqual(cfg1["visual"]["palette"], "rock")
            self.assertAlmostEqual(cfg1["visual"]["effectLayers"]["sparks"]["size"], 2.35)
            self.assertEqual(cfg1["widget"]["width"], 340)

            # 2. Simulate wizard "Start Immediately" patch (visual_patch + widget_patch)
            st2, _ = await self._asgi_request(
                "POST", "/api/visual",
                body=json.dumps({
                    "visual_patch": {"profile": "auto", "fps": 60},
                    "widget_patch": {"fps": 30},
                }).encode(),
                headers=hdr,
            )
            self.assertEqual(st2, 200)
            cfg2 = fastapi_app.state.visual_config
            self.assertEqual(cfg2["visual"]["palette"], "rock")
            self.assertAlmostEqual(cfg2["visual"]["effectLayers"]["sparks"]["size"], 2.35)
            self.assertEqual(cfg2["widget"]["width"], 340)
            self.assertEqual(cfg2["visual"]["profile"], "auto")
            self.assertEqual(cfg2["visual"]["fps"], 60)
            self.assertEqual(cfg2["widget"]["fps"], 30)

            # 3. Even a non-empty partial `visual` / `widget` body preserves unrelated fields
            st3, _ = await self._asgi_request(
                "POST", "/api/visual",
                body=json.dumps({
                    "visual": {"profile": "eco", "fps": 30},
                    "widget": {"fps": 24},
                }).encode(),
                headers=hdr,
            )
            self.assertEqual(st3, 200)
            cfg3 = fastapi_app.state.visual_config
            self.assertEqual(cfg3["visual"]["palette"], "rock")
            self.assertAlmostEqual(cfg3["visual"]["effectLayers"]["sparks"]["size"], 2.35)
            self.assertEqual(cfg3["widget"]["width"], 340)
            self.assertEqual(cfg3["visual"]["profile"], "eco")

            # 4. Explicit empty `{}` still resets visual to defaults
            st4, _ = await self._asgi_request(
                "POST", "/api/visual",
                body=json.dumps({"visual": {}}).encode(),
                headers=hdr,
            )
            self.assertEqual(st4, 200)
            self.assertEqual(fastapi_app.state.visual_config["visual"]["palette"], "auto")

    async def test_clean_profile_starts_offline_and_persists_audio_device(self):
        """P1 regression: clean profile defaults to local-only until wizard finishes, and selected audio device persists across restarts."""
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            fresh = load_app_prefs(tmp_path)
            self.assertFalse(fresh["setup_completed"])
            self.assertTrue(fresh["offline_mode"])
            self.assertEqual(fresh["device"], "default")

            # Save selected device 28 + finish setup in online mode
            fastapi_app.state.app_prefs_path = tmp_path / "app_prefs.json"
            fastapi_app.state.history_prefs_path = tmp_path / "history_prefs.json"
            fastapi_app.state.device = "default"
            fastapi_app.state.offline_mode = True
            fastapi_app.state.setup_completed = False
            fastapi_app.state.offline_forced_by_env = False
            fastapi_app.state.privacy_forced_by_env = False
            fastapi_app.state.clients = set()
            hdr = self._same_origin_headers()

            st_cfg, raw_cfg = await self._asgi_request(
                "POST", "/api/config",
                body=json.dumps({
                    "device": "28",
                    "offline_mode": False,
                    "setup_completed": True,
                    "app_lang": "ja",
                }).encode(),
                headers=hdr,
            )
            self.assertEqual(st_cfg, 200)
            data = json.loads(raw_cfg)
            self.assertEqual(data["device"], "28")
            self.assertFalse(data["offline_mode"])
            self.assertTrue(data["setup_completed"])

            reloaded = load_app_prefs(tmp_path)
            self.assertEqual(reloaded["device"], "28")
            self.assertFalse(reloaded["offline_mode"])
            self.assertTrue(reloaded["setup_completed"])
            self.assertEqual(reloaded["app_lang"], "ja")

    def test_five_language_key_parity_and_docs_links_valid(self):
        """P1 & Docs regression: all 5 i18n locales share identical keys and every link in docs/index.html resolves cleanly via docs/ or canonical root files published by pages.yml."""
        import subprocess
        root = ROOT
        # Verify 5-language dictionary parity in static/i18n.js using Node
        node_check = (
            "const i18n = require('./static/i18n.js');"
            "const base = Object.keys(i18n.DICT.ru).sort();"
            "for (const loc of i18n.LOCALES) {"
            "  const keys = Object.keys(i18n.DICT[loc] || {}).sort();"
            "  const missing = base.filter(k => !keys.includes(k));"
            "  if (missing.length) { console.error(loc, 'missing:', missing.join(',')); process.exit(1); }"
            "}"
            "console.log('OK', i18n.LOCALES.length, base.length);"
        )
        proc = subprocess.run(["node", "-e", node_check], cwd=str(root), capture_output=True, text=True, check=False)
        self.assertEqual(proc.returncode, 0, f"i18n key parity failed: {proc.stderr or proc.stdout}")

        # Verify every local href in docs/index.html avoids '../' and resolves either inside docs/
        # or via canonical root files staged by .github/workflows/pages.yml (single source of truth).
        docs_dir = root / "docs"
        pages = (docs_dir / "index.html").read_text(encoding="utf-8")
        pages_wf = (root / ".github" / "workflows" / "pages.yml").read_text(encoding="utf-8")
        canonical_map = {
            "README.md": root / "README.md",
            "PRIVACY.md": root / "PRIVACY.md",
            "SECURITY.md": root / "SECURITY.md",
            "THIRD_PARTY_NOTICES.md": root / "THIRD_PARTY_NOTICES.md",
            "LICENSE.txt": root / "LICENSE",
        }
        hrefs = re.findall(r'href="([^"]+)"', pages)
        for href in hrefs:
            if href.startswith(("#", "http://", "https://", "mailto:")):
                continue
            self.assertFalse(href.startswith(".."), f"docs/index.html contains parent-escape link: {href}")
            clean = href.lstrip("./")
            if clean in canonical_map:
                self.assertTrue(canonical_map[clean].is_file(), f"Missing canonical root doc for {href}")
                self.assertIn(clean, pages_wf, f"pages.yml must stage canonical file {clean}")
                self.assertFalse((docs_dir / clean).exists(), f"Duplicate untracked copy should not exist in docs/: {clean}")
            else:
                target = (docs_dir / href).resolve()
                self.assertTrue(target.is_file(), f"docs/index.html link does not exist in /docs: {href} -> {target}")

    async def test_import_bundle_save_copy_does_not_mutate_active_overlay_or_visual(self):
        """UI/UX Audit regression: 'Save as copy' MUST NOT overwrite active OBS layout, active Sphere palette/style, or existing theme."""
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            fastapi_app.state.visual_config_path = tmp_path / "visualizer.json"
            fastapi_app.state.visual_config_lock = asyncio.Lock()
            fastapi_app.state.visual_config = normalize_config({
                "visual": {"style": "obsidian", "palette": "rock", "effectLayers": {"sparks": {"size": 1.1}}},
                "overlay": {"mode": "horizontal", "placements": {"orb": {"x": 2.0, "y": 3.0}}},
                "themes": {"StreamMain": {"mode": "horizontal", "placements": {"orb": {"x": 2.0, "y": 3.0}}}},
            })
            hdr = self._same_origin_headers()
            bundle = {
                "schema": "hearshape-theme-bundle/v1",
                "name": "StreamMain",
                "parts": ["effects", "theme", "visual"],
                "theme": {"mode": "ncs", "placements": {"orb": {"x": 25.0, "y": -15.0}}},
                "visual": {"style": "aurora", "palette": "dream"},
                "effectLayers": {"sparks": {"size": 2.4}},
            }

            # 1. Save as copy (default apply_now=False) -> saves named copy + preset ONLY
            st_copy, raw_copy = await self._asgi_request(
                "POST", "/api/visual/import-bundle",
                body=json.dumps({"bundle": bundle, "mode": "copy"}).encode(),
                headers=hdr,
            )
            self.assertEqual(st_copy, 200)
            res_copy = json.loads(raw_copy)
            self.assertTrue(res_copy["saved_copy_only"])
            self.assertFalse(res_copy["applied_to_active"])
            copy_name = res_copy["imported_name"]
            self.assertNotEqual(copy_name, "StreamMain")

            cfg_after_copy = fastapi_app.state.visual_config
            # Active Sphere palette/style/layers and active OBS layout MUST remain untouched!
            self.assertEqual(cfg_after_copy["visual"]["palette"], "rock")
            self.assertEqual(cfg_after_copy["visual"]["style"], "obsidian")
            self.assertAlmostEqual(cfg_after_copy["visual"]["effectLayers"]["sparks"]["size"], 1.1)
            self.assertEqual(cfg_after_copy["overlay"]["mode"], "horizontal")
            self.assertAlmostEqual(cfg_after_copy["overlay"]["placements"]["orb"]["x"], 2.0)
            # Original theme untouched, copy saved in themes & visual preset saved in presets
            self.assertEqual(cfg_after_copy["themes"]["StreamMain"]["mode"], "horizontal")
            self.assertEqual(cfg_after_copy["themes"][copy_name]["mode"], "ncs")
            self.assertIn(copy_name, cfg_after_copy["presets"])
            self.assertEqual(cfg_after_copy["presets"][copy_name]["palette"], "dream")

            # 2. Explicit apply_now=True DOES apply to active visual & overlay
            st_apply, raw_apply = await self._asgi_request(
                "POST", "/api/visual/import-bundle",
                body=json.dumps({"bundle": bundle, "mode": "copy", "apply_now": True, "target_name": "FreshTheme"}).encode(),
                headers=hdr,
            )
            self.assertEqual(st_apply, 200)
            self.assertTrue(json.loads(raw_apply)["applied_to_active"])
            cfg_applied = fastapi_app.state.visual_config
            self.assertEqual(cfg_applied["visual"]["palette"], "dream")
            self.assertEqual(cfg_applied["visual"]["style"], "aurora")
            self.assertAlmostEqual(cfg_applied["visual"]["effectLayers"]["sparks"]["size"], 2.4)
            self.assertEqual(cfg_applied["overlay"]["mode"], "ncs")

    async def test_concurrent_import_bundle_save_copy_preserves_all_copies_without_data_loss(self):
        """G04/G05 P0 regression: two simultaneous copy imports with the same name MUST allocate distinct names under lock and preserve both copies without touching active visual/overlay."""
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            fastapi_app.state.visual_config_path = tmp_path / "visualizer.json"
            fastapi_app.state.visual_config_lock = asyncio.Lock()
            fastapi_app.state.visual_config = normalize_config({
                "visual": {"style": "obsidian", "palette": "rock", "effectLayers": {"sparks": {"size": 1.25}}},
                "overlay": {"mode": "horizontal", "placements": {"orb": {"x": 5.0, "y": -4.0}}},
                "themes": {"StreamMain": {"mode": "horizontal", "placements": {"orb": {"x": 5.0, "y": -4.0}}}},
            })
            hdr = self._same_origin_headers()
            bundle_a = {
                "schema": "hearshape-theme-bundle/v1",
                "name": "StreamMain",
                "parts": ["theme", "visual"],
                "theme": {"mode": "ncs", "placements": {"orb": {"x": 11.0, "y": 1.0}}},
                "visual": {"style": "aurora", "palette": "dream"},
            }
            bundle_b = {
                "schema": "hearshape-theme-bundle/v1",
                "name": "StreamMain",
                "parts": ["theme", "visual"],
                "theme": {"mode": "portrait", "placements": {"orb": {"x": 22.0, "y": 2.0}}},
                "visual": {"style": "plasma", "palette": "synth"},
            }

            # Fire two simultaneous copy imports with identical target name ("StreamMain")
            (st_a, raw_a), (st_b, raw_b) = await asyncio.gather(
                self._asgi_request(
                    "POST", "/api/visual/import-bundle",
                    body=json.dumps({"bundle": bundle_a, "mode": "copy", "target_name": "StreamMain"}).encode(),
                    headers=hdr,
                ),
                self._asgi_request(
                    "POST", "/api/visual/import-bundle",
                    body=json.dumps({"bundle": bundle_b, "mode": "copy", "target_name": "StreamMain"}).encode(),
                    headers=hdr,
                ),
            )
            self.assertEqual(st_a, 200)
            self.assertEqual(st_b, 200)
            res_a = json.loads(raw_a)
            res_b = json.loads(raw_b)
            name_a = res_a["imported_name"]
            name_b = res_b["imported_name"]
            self.assertNotEqual(name_a, "StreamMain")
            self.assertNotEqual(name_b, "StreamMain")
            self.assertNotEqual(name_a, name_b, "Concurrent copy imports MUST receive distinct names")

            cfg = fastapi_app.state.visual_config
            # Original theme + BOTH distinct copies MUST all exist in themes & presets!
            self.assertIn("StreamMain", cfg["themes"])
            self.assertIn(name_a, cfg["themes"])
            self.assertIn(name_b, cfg["themes"])
            self.assertEqual(cfg["themes"][name_a]["mode"], "ncs")
            self.assertEqual(cfg["themes"][name_b]["mode"], "portrait")
            self.assertIn(name_a, cfg["presets"])
            self.assertIn(name_b, cfg["presets"])
            self.assertEqual(cfg["presets"][name_a]["palette"], "dream")
            self.assertEqual(cfg["presets"][name_b]["palette"], "synth")
            # Active layout and Sphere visual settings MUST remain completely untouched!
            self.assertEqual(cfg["overlay"]["mode"], "horizontal")
            self.assertAlmostEqual(cfg["overlay"]["placements"]["orb"]["x"], 5.0)
            self.assertEqual(cfg["visual"]["style"], "obsidian")
            self.assertEqual(cfg["visual"]["palette"], "rock")
            self.assertAlmostEqual(cfg["visual"]["effectLayers"]["sparks"]["size"], 1.25)

            # Re-read from disk to confirm persistence survived cleanly
            persisted = json.loads((tmp_path / "visualizer.json").read_text(encoding="utf-8"))
            self.assertIn(name_a, persisted["themes"])
            self.assertIn(name_b, persisted["themes"])

    def test_ui_audit_contracts_acrcloud_archive_confirm_and_wallpaper_reserve(self):
        """Verify UI/UX audit contracts: no unverified ACRCloud quota claim, contextual file button, archive confirmation, wallpaper height reserve."""
        root = ROOT / "static"
        app_js = (root / "app.js").read_text(encoding="utf-8")
        self.assertNotIn("100 беспл./день", app_js)
        self.assertIn("melody.select_all_file", app_js)
        self.assertIn("confirmDeleteArchiveBtn", app_js)
        idx_html = (root / "index.html").read_text(encoding="utf-8")
        self.assertIn('id="archiveDangerMenu"', idx_html)
        self.assertIn('id="archiveConfirmBox"', idx_html)
        self.assertIn("Обновить список устройств", idx_html)
        self.assertIn('data-i18n-title="badge.privacy_title"', idx_html)
        self.assertNotIn("речь не отправляется в облако", idx_html)
        self.assertIn("scene.empty_title", app_js)
        self.assertIn("scene.empty_desc", app_js)
        ov_css = (root / "overlay.css").read_text(encoding="utf-8")
        self.assertIn("--wallpaper-caption-reserve", ov_css)

    async def test_local_only_blocks_external_covers_and_csp_even_when_online_options_enabled(self):
        """Verify Local-Only (and unfinished first-run setup) strictly strips external covers and tightens CSP even if online_covers/lyrics/previews are True."""
        orig_off = getattr(fastapi_app.state, "offline_mode", False)
        orig_setup = getattr(fastapi_app.state, "setup_completed", True)
        orig_cov = getattr(fastapi_app.state, "online_covers", True)
        orig_lyr = getattr(fastapi_app.state, "online_lyrics", True)
        orig_prev = getattr(fastapi_app.state, "online_previews", True)
        try:
            # Case A: offline_mode=True with previously enabled online options
            fastapi_app.state.offline_mode = True
            fastapi_app.state.setup_completed = True
            fastapi_app.state.online_covers = True
            fastapi_app.state.online_lyrics = True
            fastapi_app.state.online_previews = True

            st1, hdrs1, _ = await self._asgi_request_full("GET", "/", headers={"Host": f"{HOST}:{PORT}"})
            self.assertEqual(st1, 200)
            csp1 = dict(hdrs1).get("content-security-policy", "")
            self.assertIn("img-src 'self' data: blob:;", csp1)
            self.assertNotIn("mzstatic.com", csp1)

            cfg = normalize_config({"overlay": {"enabled": True, "showCover": True}})
            entry = {
                "title": "Song",
                "artist": "Artist",
                "kind": "music",
                "source": "Shazam",
                "catalog_verified": True,
                "cover": "https://is1-ssl.mzstatic.com/image/cover.jpg",
            }
            pub_online = public_overlay(cfg, entry, False, True, None, offline_mode=False, online_covers=True)
            self.assertIsNotNone(pub_online["track"])
            self.assertEqual(pub_online["track"].get("cover"), "https://is1-ssl.mzstatic.com/image/cover.jpg")
            pub_offline = public_overlay(cfg, entry, False, True, None, offline_mode=True, online_covers=True)
            self.assertIsNotNone(pub_offline["track"])
            self.assertFalse(pub_offline["track"].get("cover"))

            # Case B: fresh unfinished setup (setup_completed=False) even if offline_mode=False
            fastapi_app.state.offline_mode = False
            fastapi_app.state.setup_completed = False
            st2, hdrs2, _ = await self._asgi_request_full("GET", "/", headers={"Host": f"{HOST}:{PORT}"})
            self.assertEqual(st2, 200)
            csp2 = dict(hdrs2).get("content-security-policy", "")
            self.assertIn("img-src 'self' data: blob:;", csp2)
            self.assertNotIn("mzstatic.com", csp2)
        finally:
            fastapi_app.state.offline_mode = orig_off
            fastapi_app.state.setup_completed = orig_setup
            fastapi_app.state.online_covers = orig_cov
            fastapi_app.state.online_lyrics = orig_lyr
            fastapi_app.state.online_previews = orig_prev

    async def test_selective_settings_export_and_import_preview_and_apply(self):
        """Selective /api/settings/export & /api/settings/import inspect and apply ONLY requested sections without leaking secrets."""
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            fastapi_app.state.visual_path = tmp_path / "visualizer.json"
            fastapi_app.state.app_prefs_path = tmp_path / "app_prefs.json"
            fastapi_app.state.collections_path = tmp_path / "collections.json"
            fastapi_app.state.visual_config = normalize_config({
                "visual": {"style": "obsidian", "palette": "rock"},
                "widget": {"background": "custom", "bgColor": "#123456", "bgOpacity": 0.82, "opacity": 0.75},
                "themes": {"ExportTheme": {"mode": "now", "textScale": 1.4}},
            })
            fastapi_app.state.app_lang = "ru"
            fastapi_app.state.ui_mode = "pro"
            fastapi_app.state.clients = set()
            fastapi_app.state.overlay_clients = set()
            fastapi_app.state.viz_clients = set()
            hdr = self._same_origin_headers()

            # Export only widget + themes
            st_exp, raw_exp = await self._asgi_request("GET", "/api/settings/export?parts=widget,themes", headers=hdr)
            self.assertEqual(st_exp, 200)
            bundle = json.loads(raw_exp)
            self.assertEqual(bundle["schema"], "hearshape-settings-bundle/v1")
            self.assertEqual(sorted(bundle["parts"]), ["themes", "widget"])
            self.assertIn("widget", bundle["sections"])
            self.assertIn("themes", bundle["sections"])
            self.assertNotIn("visual", bundle["sections"])
            self.assertAlmostEqual(bundle["sections"]["widget"]["opacity"], 0.75, places=2)

            # Mutate local state, then preview import
            fastapi_app.state.visual_config = normalize_config({
                "visual": {"style": "aurora"},
                "widget": {"background": "transparent", "opacity": 1.0},
                "themes": {"LocalOnly": {"mode": "orb"}},
            })
            st_prev, raw_prev = await self._asgi_request(
                "POST", "/api/settings/import",
                body=json.dumps({"data": bundle, "preview_only": True}).encode(),
                headers=hdr,
            )
            self.assertEqual(st_prev, 200)
            prev = json.loads(raw_prev)
            self.assertEqual(sorted(prev["available_parts"]), ["themes", "widget"])
            self.assertEqual(prev["counts"]["themes"], 1)

            # Apply ONLY widget (do NOT import themes!)
            st_imp, raw_imp = await self._asgi_request(
                "POST", "/api/settings/import",
                body=json.dumps({"data": bundle, "parts": ["widget"]}).encode(),
                headers=hdr,
            )
            self.assertEqual(st_imp, 200)
            imp = json.loads(raw_imp)
            self.assertEqual(imp["applied_parts"], ["widget"])
            cfg_after = fastapi_app.state.visual_config
            self.assertEqual(cfg_after["widget"]["background"], "custom")
            self.assertEqual(cfg_after["widget"]["bgColor"], "#123456")
            self.assertAlmostEqual(cfg_after["widget"]["opacity"], 0.75, places=2)
            # Themes & visual were NOT overwritten!
            self.assertIn("LocalOnly", cfg_after["themes"])
            self.assertNotIn("ExportTheme", cfg_after["themes"])
            self.assertEqual(cfg_after["visual"]["style"], "aurora")

            # Full self-exported backup (ALL 8 sections including collections!) restores cleanly
            fastapi_app.state.visual_config_path = tmp_path / "visualizer.json"
            fastapi_app.state.collections = {
                "Favorites": [{"title": "KILLA", "artist": "YOASOBI", "version": "Original"}],
            }
            fastapi_app.state.visual_config = normalize_config({
                "visual": {"style": "obsidian", "palette": "rock", "impulseStrength": 1.6},
                "overlay": {"mode": "horizontal", "showLyrics": True, "viewerLang": "ja"},
                "widget": {"variant": "track", "width": 440, "height": 200, "opacity": 0.85},
                "themes": {"MainOBS": {"mode": "now", "textScale": 1.3}},
                "presets": {"MySphere": {"style": "obsidian"}},
            })
            st_full, raw_full = await self._asgi_request("GET", "/api/settings/export", headers=hdr)
            self.assertEqual(st_full, 200)
            full_bundle = json.loads(raw_full)
            self.assertEqual(len(full_bundle["parts"]), 8)
            self.assertIn("Favorites", full_bundle["sections"]["collections"])

            # Wipe current state, then restore self-exported backup -> HTTP 200 + all 8 sections restored!
            fastapi_app.state.visual_config = normalize_config({"visual": {"style": "liquid"}})
            fastapi_app.state.collections = {"Избранное": []}
            st_rest, raw_rest = await self._asgi_request(
                "POST", "/api/settings/import",
                body=json.dumps({"bundle": full_bundle}).encode(),
                headers=hdr,
            )
            self.assertEqual(st_rest, 200, f"Full backup restore failed: {raw_rest}")
            rest = json.loads(raw_rest)
            self.assertEqual(len(rest["applied_parts"]), 8)
            self.assertEqual(fastapi_app.state.visual_config["visual"]["style"], "obsidian")
            self.assertIn("Favorites", fastapi_app.state.collections)
            self.assertEqual(fastapi_app.state.collections["Favorites"][0]["title"], "KILLA")

            # Atomic rollback check: invalid collections payload alongside valid visual change MUST reject with 400 and NOT mutate visual!
            bad_bundle = json.loads(json.dumps(full_bundle))
            bad_bundle["sections"]["visual"]["style"] = "plasma"
            bad_bundle["sections"]["collections"] = {"Broken": "not-a-list"}
            st_bad, _ = await self._asgi_request(
                "POST", "/api/settings/import",
                body=json.dumps({"bundle": bad_bundle, "parts": ["visual", "collections"]}).encode(),
                headers=hdr,
            )
            self.assertEqual(st_bad, 400)
            self.assertEqual(fastapi_app.state.visual_config["visual"]["style"], "obsidian")

    async def test_widget_opacity_and_bg_opacity_auto_lift_and_cover_helpers(self):
        """Widget opacity clamps cleanly, set_widget_style auto-lifts 0.0 bgOpacity, and cover/instrumental helpers cover expanded tags & tempos."""
        from melody_matcher import TEMPO_SCALES
        from online_melody import _NOISE_TITLE_WORDS

        self.assertIn(0.64, TEMPO_SCALES)
        self.assertIn(1.44, TEMPO_SCALES)
        self.assertIsNotNone(_NOISE_TITLE_WORDS.search("Song Orchestral Version"))
        self.assertIsNotNone(_NOISE_TITLE_WORDS.search("Track lo-fi кавер"))

        cfg = normalize_config({"widget": {"background": "transparent", "bgOpacity": 0.0, "opacity": 0.05}})
        self.assertAlmostEqual(cfg["widget"]["opacity"], 0.15, places=2)

        with tempfile.TemporaryDirectory() as tmp:
            fastapi_app.state.visual_path = Path(tmp) / "visualizer.json"
            fastapi_app.state.visual_config = normalize_config({"widget": {"background": "transparent", "bgOpacity": 0.0, "opacity": 1.0}})
            fastapi_app.state.overlay_clients = set()
            fastapi_app.state.viz_clients = set()
            hdr = self._same_origin_headers()

            st, raw = await self._asgi_request(
                "POST", "/api/visual/window",
                body=json.dumps({
                    "command": "set_widget_style",
                    "background": "glass",
                    "opacity": 0.8,
                }).encode(),
                headers=hdr,
            )
            self.assertEqual(st, 200)
            res = json.loads(raw)
            self.assertEqual(res["widget"]["background"], "glass")
            self.assertGreaterEqual(res["widget"]["bgOpacity"], 0.7)
            self.assertAlmostEqual(res["widget"]["opacity"], 0.8, places=2)


if __name__ == "__main__":
    unittest.main()
