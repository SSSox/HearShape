"""FastAPI router for visualizer static assets, OBS overlay, desktop widget, lyrics, and visual settings."""

from __future__ import annotations

import asyncio
import json
from pathlib import Path

from fastapi import APIRouter, Request
from fastapi.responses import FileResponse, JSONResponse, Response

from capture import list_audio_devices
from legacy_names import current_schema
from logging_setup import get_logger
from session_store import _visual_source_key, effective_offline, is_local_host, is_same_origin
from visual_lyrics import parse_lrc
from visual_settings import normalize_config, write_config
from web_ui import VISUAL_ASSETS, csp_headers_for_mode

log = get_logger("app")


def build_visual_router(static_dir: Path, browser_headers: dict[str, str]) -> APIRouter:
    """Create the visualizer, widget, lyrics, and OBS overlay API router."""
    router = APIRouter()

    @router.get("/static/{name:path}")
    async def get_visual_asset(request: Request, name: str):
        if not is_local_host(request):
            return JSONResponse({"message": "Forbidden"}, status_code=403)
        if name not in VISUAL_ASSETS or not (static_dir / name).is_file():
            return JSONResponse({"message": "Asset not found"}, status_code=404)
        media_type = {".css": "text/css", ".png": "image/png"}.get(Path(name).suffix, "application/javascript")
        content = await asyncio.to_thread((static_dir / name).read_bytes)
        return Response(content, media_type=media_type, headers={
            "Cache-Control": "no-store", "X-Content-Type-Options": "nosniff",
        })

    @router.get("/overlay")
    async def get_overlay(request: Request):
        if not is_local_host(request):
            return JSONResponse({"message": "Forbidden"}, status_code=403)
        offline = effective_offline(request.app.state) or not bool(getattr(request.app.state, "online_covers", True))
        headers = csp_headers_for_mode(browser_headers, offline_mode=offline, allow_self_frame=True)
        return FileResponse(static_dir / "overlay.html", media_type="text/html", headers=headers)

    @router.get("/api/visual/window")
    async def get_visual_window_status(request: Request):
        if not is_local_host(request):
            return JSONResponse({"message": "Forbidden"}, status_code=403)
        state = request.app.state
        manager = getattr(state, "desktop_windows", None)
        widget_cfg = (getattr(state, "visual_config", None) or {}).get("widget") or {}
        if manager is None:
            return {"open": False, "widget": widget_cfg}
        status = await asyncio.to_thread(manager.status)
        return status | {"widget": widget_cfg}

    @router.post("/api/visual/window")
    async def visual_window(request: Request):
        if not is_same_origin(request):
            return JSONResponse({"message": "Forbidden"}, status_code=403)
        data = await request.body()
        if len(data) > 1024:
            return JSONResponse({"message": "Invalid window request"}, status_code=400)
        try:
            payload = json.loads(data)
        except (ValueError, UnicodeError):
            return JSONResponse({"message": "Invalid window request"}, status_code=400)
        if not isinstance(payload, dict):
            return JSONResponse({"message": "Invalid window request"}, status_code=400)
        state = request.app.state
        manager = state.desktop_windows
        cmd = payload.get("command")
        allowed_cmds = (
            "move", "resize_edge", "set_size", "close", "pin", "unpin", "toggle_pin",
            "click_through", "interactive", "variant", "background", "toggle_border",
            "toggle_track_card", "set_widget_style", "compact", "reset_position", "center", "snap",
        )
        try:
            if cmd in allowed_cmds:
                ticket = payload.get("ticket") if isinstance(payload.get("ticket"), str) else None
                if cmd == "resize_edge":
                    ok = await asyncio.to_thread(manager.command, ticket, "resize_edge", {"edge": payload.get("edge")})
                    return JSONResponse({"ok": ok}, status_code=200 if ok else 404)
                if cmd in (
                    "pin", "unpin", "toggle_pin", "click_through", "interactive",
                    "variant", "background", "toggle_border", "toggle_track_card",
                    "set_widget_style", "compact", "set_size", "reset_position", "center", "snap",
                ):
                    async with state.visual_config_lock:
                        wcfg = dict(state.visual_config.get("widget") or {})
                        if cmd == "pin":
                            wcfg["pinned"] = True
                        elif cmd == "unpin":
                            wcfg["pinned"] = False
                            wcfg["clickThrough"] = False
                        elif cmd == "toggle_pin":
                            wcfg["pinned"] = not bool(wcfg.get("pinned"))
                            if not wcfg["pinned"]:
                                wcfg["clickThrough"] = False
                        elif cmd == "click_through":
                            wcfg["pinned"] = True
                            wcfg["clickThrough"] = True
                        elif cmd == "interactive":
                            wcfg["clickThrough"] = False
                        elif cmd == "variant":
                            nxt = payload.get("variant")
                            wcfg["variant"] = nxt if nxt in ("orb", "track") else ("track" if wcfg.get("variant") == "orb" else "orb")
                        elif cmd == "background":
                            order = ("transparent", "glass", "custom")
                            nxt = payload.get("background")
                            if nxt in order:
                                wcfg["background"] = nxt
                            else:
                                cur = wcfg.get("background", "transparent")
                                wcfg["background"] = order[(order.index(cur) + 1) % len(order)] if cur in order else "glass"
                            # If user enables glass/custom background while bgOpacity was stuck at 0, lift it so it shows immediately!
                            if wcfg["background"] in ("glass", "custom") and float(wcfg.get("bgOpacity", 0.72) or 0.0) < 0.12:
                                wcfg["bgOpacity"] = 0.72
                        elif cmd == "toggle_border":
                            wcfg["showBorder"] = bool(payload["showBorder"]) if "showBorder" in payload else (not bool(wcfg.get("showBorder", False)))
                        elif cmd == "toggle_track_card":
                            wcfg["trackCardBg"] = bool(payload["trackCardBg"]) if "trackCardBg" in payload else (not bool(wcfg.get("trackCardBg", False)))
                            if wcfg["trackCardBg"] and float(wcfg.get("bgOpacity", 0.72) or 0.0) < 0.12:
                                wcfg["bgOpacity"] = 0.72
                        elif cmd == "set_widget_style":
                            for sk in ("background", "bgColor", "bgOpacity", "opacity", "showBorder", "trackCardBg", "variant"):
                                if sk in payload:
                                    wcfg[sk] = payload[sk]
                            if (wcfg.get("background") in ("glass", "custom") or wcfg.get("trackCardBg")) and "bgOpacity" not in payload and float(wcfg.get("bgOpacity", 0.72) or 0.0) < 0.12:
                                wcfg["bgOpacity"] = 0.72
                        elif cmd == "compact":
                            wcfg["compact"] = bool(payload["compact"]) if "compact" in payload else (not bool(wcfg.get("compact")))
                        elif cmd == "set_size":
                            if isinstance(payload.get("width"), (int, float)):
                                wcfg["width"] = max(140, min(1280, int(payload["width"])))
                            if isinstance(payload.get("height"), (int, float)):
                                wcfg["height"] = max(140, min(1280, int(payload["height"])))
                        elif cmd == "reset_position":
                            wcfg["x"] = None
                            wcfg["y"] = None
                            wcfg["width"] = None
                            wcfg["height"] = None
                            wcfg["monitor"] = None
                        elif cmd == "center":
                            wcfg["clickThrough"] = False
                            wcfg["x"] = None
                            wcfg["y"] = None
                        elif cmd == "snap":
                            if "snap" in payload:
                                wcfg["snap"] = bool(payload["snap"])
                        config = normalize_config(state.visual_config | {"widget": wcfg})
                        try:
                            await asyncio.to_thread(write_config, state.visual_config_path, config)
                        except OSError:
                            pass
                        state.visual_config = config
                    if cmd == "set_size":
                        ok = await asyncio.to_thread(
                            manager.command, ticket, "resize",
                            dict(state.visual_config["widget"], custom_size=True),
                        )
                    elif cmd == "toggle_border":
                        ok = await asyncio.to_thread(manager.command, ticket, "border", state.visual_config["widget"])
                    elif cmd in ("background", "toggle_track_card", "set_widget_style"):
                        ok = True
                    elif cmd in ("variant", "compact"):
                        ok = await asyncio.to_thread(manager.command, ticket, "resize", state.visual_config["widget"])
                    else:
                        ok = await asyncio.to_thread(manager.command, ticket, cmd, state.visual_config["widget"])
                    return JSONResponse({"ok": ok, "widget": state.visual_config["widget"]}, status_code=200)
                ok = await asyncio.to_thread(manager.command, ticket, cmd)
                return JSONResponse({"ok": ok}, status_code=200 if ok else 404)
            mode = payload.get("mode")
            if mode not in ("desktop", "floating", "fullscreen"):
                return JSONResponse({"message": "Unknown presentation mode"}, status_code=400)
            wcfg = dict((state.visual_config or {}).get("widget") or {})
            if mode == "floating":
                wcfg["pinned"] = True
            elif mode == "desktop" and "pinned" in payload:
                wcfg["pinned"] = bool(payload["pinned"])
            result = await asyncio.to_thread(manager.open, mode, wcfg)
            if mode in ("desktop", "floating"):
                async with state.visual_config_lock:
                    updated_w = dict(state.visual_config.get("widget") or {})
                    updated_w["pinned"] = bool(result.get("pinned", wcfg.get("pinned")))
                    updated_w["clickThrough"] = bool(result.get("clickThrough", False))
                    geom = result.get("geometry")
                    if isinstance(geom, dict):
                        for gk in ("x", "y", "width", "height", "monitor"):
                            if gk in geom:
                                updated_w[gk] = geom[gk]
                    config = normalize_config(state.visual_config | {"widget": updated_w})
                    try:
                        await asyncio.to_thread(write_config, state.visual_config_path, config)
                    except OSError:
                        pass
                    state.visual_config = config
                result["widget"] = state.visual_config["widget"]
            return result
        except (RuntimeError, OSError) as error:
            log.info("Presentation window could not open: %s", type(error).__name__)
            return JSONResponse(
                {"message": str(error) if isinstance(error, RuntimeError) else "Не удалось открыть окно"},
                status_code=503,
            )

    @router.post("/api/visual/lyrics")
    async def import_visual_lyrics(request: Request):
        if not is_same_origin(request):
            return JSONResponse({"message": "Forbidden"}, status_code=403)
        data = bytearray()
        async for part in request.stream():
            data.extend(part)
            if len(data) > 64000:
                return JSONResponse({"message": "LRC is too large"}, status_code=413)
        try:
            payload = json.loads(data)
        except (ValueError, UnicodeError):
            payload = None
        if not isinstance(payload, dict):
            return JSONResponse({"message": "Invalid LRC request"}, status_code=400)
        state = request.app.state
        entry = state.current or {}
        lyrics = {} if payload.get("clear") else parse_lrc(
            payload.get("source"), payload.get("title"), payload.get("artist"), fallback=entry,
        )
        if not lyrics and not payload.get("clear"):
            return JSONResponse({"message": "LRC needs timed lines, a title, and an artist"}, status_code=400)
        async with state.visual_config_lock:
            config = state.visual_config | {"lyrics": lyrics}
            try:
                await asyncio.to_thread(write_config, state.visual_config_path, config)
            except OSError:
                return JSONResponse({"message": "Could not save LRC"}, status_code=500)
            state.visual_config = config
        return {"lyrics": lyrics}

    @router.get("/api/visual")
    async def get_visual_config(request: Request):
        if not is_local_host(request):
            return JSONResponse({"message": "Forbidden"}, status_code=403)
        state = request.app.state
        payload = dict(state.visual_config)
        vengine = getattr(state, "visual_state", None)
        if vengine is not None:
            payload["visual_state"] = vengine.snapshot(_visual_source_key(state))
        return JSONResponse(payload, headers={"Cache-Control": "no-store"})

    @router.post("/api/visual")
    async def save_visual_config(request: Request):
        if not is_same_origin(request):
            return JSONResponse({"message": "Forbidden"}, status_code=403)
        raw = bytearray()
        async for chunk in request.stream():
            if len(raw) + len(chunk) > 65536:
                return JSONResponse({"message": "Settings payload too large"}, status_code=413)
            raw.extend(chunk)
        try:
            incoming = json.loads(raw)
        except (ValueError, UnicodeError):
            return JSONResponse({"message": "Invalid JSON"}, status_code=400)
        if not isinstance(incoming, dict):
            return JSONResponse({"message": "Expected JSON object"}, status_code=400)
        state = request.app.state
        async with state.visual_config_lock:
            merged_incoming = dict(incoming)

            def _merge_visual(base_v: dict, patch_v: dict) -> dict:
                out = dict(base_v)
                for k, val in patch_v.items():
                    if k == "effects" and isinstance(val, dict) and isinstance(out.get("effects"), dict):
                        out["effects"] = dict(out["effects"]) | val
                    elif k == "effectLayers" and isinstance(val, dict) and isinstance(out.get("effectLayers"), dict):
                        merged_layers = dict(out["effectLayers"])
                        for lid, lval in val.items():
                            if isinstance(lval, dict) and isinstance(merged_layers.get(lid), dict):
                                merged_layers[lid] = dict(merged_layers[lid]) | lval
                            else:
                                merged_layers[lid] = lval
                        out["effectLayers"] = merged_layers
                    else:
                        out[k] = val
                return out

            def _merge_widget(base_w: dict, patch_w: dict) -> dict:
                out = dict(base_w)
                for k, val in patch_w.items():
                    if k in ("placements", "itemScales", "itemBoxes", "textStyle") and isinstance(val, dict) and isinstance(out.get(k), dict):
                        out[k] = (dict(out[k]) | val) if val else {}
                    else:
                        out[k] = val
                return out

            if isinstance(merged_incoming.get("visual_patch"), dict):
                base_v = dict(state.visual_config.get("visual") or {})
                patch_v = merged_incoming.pop("visual_patch")
                merged_incoming["visual"] = _merge_visual(base_v, patch_v)
            elif isinstance(merged_incoming.get("visual"), dict) and merged_incoming["visual"]:
                # Non-empty visual payload merges into existing visual config so partial updates
                # never erase unrelated customizations; explicit empty `{}` still resets to defaults.
                base_v = dict(state.visual_config.get("visual") or {})
                merged_incoming["visual"] = _merge_visual(base_v, merged_incoming["visual"])

            if isinstance(merged_incoming.get("overlay_patch"), dict):
                base_ov = dict(state.visual_config.get("overlay") or {})
                patch_ov = merged_incoming.pop("overlay_patch")
                for nested in ("placements", "itemScales", "itemBoxes"):
                    if isinstance(patch_ov.get(nested), dict) and isinstance(base_ov.get(nested), dict):
                        patch_ov[nested] = dict(base_ov[nested]) | patch_ov[nested]
                merged_incoming["overlay"] = base_ov | patch_ov
            if isinstance(merged_incoming.get("widget_patch"), dict):
                base_w = dict(state.visual_config.get("widget") or {})
                patch_w = merged_incoming.pop("widget_patch")
                merged_incoming["widget"] = _merge_widget(base_w, patch_w)
            elif isinstance(merged_incoming.get("widget"), dict) and merged_incoming["widget"]:
                # Non-empty widget payload merges into existing widget config; explicit `{}` resets.
                base_w = dict(state.visual_config.get("widget") or {})
                merged_incoming["widget"] = _merge_widget(base_w, merged_incoming["widget"])
            prev_themes = dict(state.visual_config.get("themes") or {})
            prev_versions = dict(state.visual_config.get("themeVersions") or {})
            prev_deleted = dict(state.visual_config.get("deletedThemes") or {})

            # Atomic single-theme upsert/delete with optimistic version check (prevents cross-tab theme clobbering)
            theme_upsert = merged_incoming.pop("theme_upsert", None)
            theme_delete = merged_incoming.pop("theme_delete", None)
            if isinstance(theme_upsert, dict):
                tname = str(theme_upsert.get("name") or "").strip()[:48]
                tval = theme_upsert.get("value")
                if not tname or not isinstance(tval, dict):
                    return JSONResponse({"message": "Invalid theme_upsert payload"}, status_code=400)
                if tname not in prev_themes and len(prev_themes) >= 24:
                    return JSONResponse({"message": "Можно сохранить не более 24 тем"}, status_code=400)
                expected_ver = theme_upsert.get("expected_version")
                force = bool(theme_upsert.get("force", False))
                current_ver = int(prev_versions.get(tname, 1 if tname in prev_themes else 0))
                if not force and expected_ver is not None:
                    try:
                        exp_int = int(expected_ver)
                    except (TypeError, ValueError):
                        return JSONResponse({"message": "Invalid expected_version"}, status_code=400)
                    if exp_int != current_ver:
                        return JSONResponse(
                            {
                                "conflict": True,
                                "message": f"Тема «{tname}» была изменена в другой вкладке",
                                "name": tname,
                                "expected_version": exp_int,
                                "current_version": current_ver,
                                "server_theme": prev_themes.get(tname),
                                "config": dict(state.visual_config),
                            },
                            status_code=409,
                            headers={"Cache-Control": "no-store"},
                        )
                next_themes = dict(prev_themes)
                next_themes[tname] = tval
                next_versions = dict(prev_versions)
                next_versions[tname] = current_ver + 1
                next_deleted = dict(prev_deleted)
                next_deleted.pop(tname, None)
                merged_incoming["themes"] = next_themes
                merged_incoming["themeVersions"] = next_versions
                merged_incoming["deletedThemes"] = next_deleted
            elif isinstance(theme_delete, dict):
                tname = str(theme_delete.get("name") or "").strip()[:48]
                if not tname:
                    return JSONResponse({"message": "Invalid theme_delete payload"}, status_code=400)
                next_themes = dict(prev_themes)
                next_versions = dict(prev_versions)
                next_deleted = dict(prev_deleted)
                if tname in next_themes:
                    removed_val = next_themes.pop(tname)
                    if isinstance(removed_val, dict):
                        next_deleted[tname] = removed_val
                    next_versions.pop(tname, None)
                merged_incoming["themes"] = next_themes
                merged_incoming["themeVersions"] = next_versions
                merged_incoming["deletedThemes"] = next_deleted
            elif "themes" in merged_incoming and isinstance(merged_incoming["themes"], dict):
                # Legacy full-map update: bump version for any modified/added theme
                next_versions = dict(prev_versions)
                for tname, tval in merged_incoming["themes"].items():
                    if tname not in prev_themes or prev_themes.get(tname) != tval:
                        next_versions[tname] = int(prev_versions.get(tname, 0)) + 1
                merged_incoming["themeVersions"] = next_versions

            merged_incoming["configVersion"] = int((state.visual_config or {}).get("configVersion", 1)) + 1
            config = normalize_config(state.visual_config | merged_incoming)
            if "themes" in merged_incoming and not isinstance(theme_upsert, dict) and not isinstance(theme_delete, dict):
                new_themes = config.get("themes") or {}
                updated_deleted = dict(prev_deleted)
                for tname, tval in prev_themes.items():
                    if tname not in new_themes and isinstance(tval, dict):
                        updated_deleted[tname] = tval
                for tname in new_themes:
                    updated_deleted.pop(tname, None)
                if len(updated_deleted) > 24:
                    for drop_key in list(updated_deleted.keys())[:-24]:
                        updated_deleted.pop(drop_key, None)
                config = normalize_config(config | {"deletedThemes": updated_deleted})
            elif len(config.get("deletedThemes") or {}) > 24:
                updated_deleted = dict(config["deletedThemes"])
                for drop_key in list(updated_deleted.keys())[:-24]:
                    updated_deleted.pop(drop_key, None)
                config = normalize_config(config | {"deletedThemes": updated_deleted})
            overlay = config["overlay"]
            device = overlay["musicDevice"]
            previous = state.visual_config["overlay"]
            if device != previous["musicDevice"]:
                match = next((item for item in list_audio_devices()
                              if item["id"] == device and item["kind"] == "loopback"
                              and not item["is_default"]), None)
                overlay["musicDevice"] = match["id"] if match else ""
                overlay["musicDeviceName"] = match["name"] if match else ""
            else:
                overlay["musicDeviceName"] = previous["musicDeviceName"]
            try:
                await asyncio.to_thread(write_config, state.visual_config_path, config)
            except OSError:
                log.exception("Could not persist visual settings")
                return JSONResponse({"message": "Could not save settings"}, status_code=500)
            prev_widget = state.visual_config.get("widget") or {}
            state.visual_config = config
        vengine = getattr(state, "visual_state", None)
        if vengine is not None:
            vengine.set_config(config["visual"])
        manager = getattr(state, "desktop_windows", None)
        if manager is not None and ("widget" in incoming or "widget_patch" in incoming):
            wcfg = config["widget"]
            if wcfg.get("pinned") != prev_widget.get("pinned"):
                await asyncio.to_thread(manager.command, None, "pin" if wcfg["pinned"] else "unpin", wcfg)
            if wcfg.get("clickThrough") != prev_widget.get("clickThrough"):
                await asyncio.to_thread(manager.command, None, "click_through" if wcfg["clickThrough"] else "interactive", wcfg)
            if wcfg.get("showBorder") != prev_widget.get("showBorder"):
                await asyncio.to_thread(manager.command, None, "border", wcfg)
            if wcfg.get("snap") != prev_widget.get("snap"):
                await asyncio.to_thread(manager.command, None, "snap", wcfg)
            if wcfg.get("variant") != prev_widget.get("variant") or wcfg.get("compact") != prev_widget.get("compact"):
                await asyncio.to_thread(manager.command, None, "resize", wcfg)
            elif (
                (wcfg.get("width") != prev_widget.get("width") or wcfg.get("height") != prev_widget.get("height"))
                and wcfg.get("width") and wcfg.get("height")
            ):
                await asyncio.to_thread(manager.command, None, "resize", dict(wcfg, custom_size=True))
        response_payload = dict(config)
        if vengine is not None:
            response_payload["visual_state"] = vengine.snapshot(_visual_source_key(state))
        return JSONResponse(response_payload, headers={"Cache-Control": "no-store"})

    @router.get("/api/visual/export-bundle")
    async def export_visual_bundle(request: Request, theme: str = "", parts: str = "theme,visual,effects"):
        if not is_local_host(request):
            return JSONResponse({"message": "Forbidden"}, status_code=403)
        state = request.app.state
        cfg = state.visual_config
        wanted = {p.strip().lower() for p in str(parts or "").split(",") if p.strip()}
        if not wanted:
            wanted = {"theme", "visual", "effects"}
        tname = str(theme or "").strip()[:48]
        saved_themes = cfg.get("themes") or {}
        if tname and tname in saved_themes and isinstance(saved_themes[tname], dict):
            raw_theme = dict(saved_themes[tname])
            bundle_name = tname
        else:
            raw_theme = dict(cfg.get("overlay") or {})
            bundle_name = tname or "HearShape Theme"
        for private_key in ("enabled", "musicOnly", "musicDevice", "musicDeviceName"):
            raw_theme.pop(private_key, None)

        vis_full = dict(cfg.get("visual") or {})
        eff_layers = dict(vis_full.get("effectLayers") or {})
        vis_style = {k: v for k, v in vis_full.items() if k != "effectLayers"}

        bundle: dict = {
            "schema": "hearshape-theme-bundle/v1",
            "name": bundle_name,
            "parts": sorted(wanted & {"theme", "visual", "effects"}),
        }
        if "theme" in wanted:
            bundle["theme"] = raw_theme
        if "visual" in wanted:
            bundle["visual"] = vis_style
        if "effects" in wanted:
            bundle["effectLayers"] = eff_layers
        body = json.dumps(bundle, ensure_ascii=False, indent=2).encode("utf-8")
        safe_fn = "".join(ch if ch.isalnum() or ch in ("-", "_") else "-" for ch in bundle_name).strip("-") or "hearshape-theme"
        return Response(
            content=body,
            media_type="application/json; charset=utf-8",
            headers={
                "Content-Disposition": f'attachment; filename="{safe_fn}.hearshape-theme.json"',
                "Cache-Control": "no-store",
            },
        )

    @router.post("/api/visual/import-bundle")
    async def import_visual_bundle(request: Request):
        if not is_same_origin(request):
            return JSONResponse({"message": "Forbidden"}, status_code=403)
        raw_body = await request.body()
        if len(raw_body) > 512 * 1024:
            return JSONResponse({"message": "Bundle too large"}, status_code=413)
        try:
            payload = json.loads(raw_body)
        except (ValueError, UnicodeError):
            return JSONResponse({"message": "Invalid JSON"}, status_code=400)
        if not isinstance(payload, dict) or not isinstance(payload.get("bundle"), dict):
            return JSONResponse({"message": "Expected {\"bundle\": {...}}"}, status_code=400)
        bundle = payload["bundle"]
        if current_schema(bundle.get("schema")) not in ("hearshape-theme-bundle/v1", None):
            return JSONResponse({"message": "Unsupported bundle schema"}, status_code=400)
        has_theme = isinstance(bundle.get("theme"), dict)
        has_visual = isinstance(bundle.get("visual"), dict)
        has_effects = isinstance(bundle.get("effectLayers"), dict)
        if not (has_theme or has_visual or has_effects):
            return JSONResponse({"message": "Bundle has no theme, visual style, or effect layers"}, status_code=400)

        requested_parts = payload.get("parts")
        if isinstance(requested_parts, list) and requested_parts:
            use_parts = {str(p).strip().lower() for p in requested_parts}
        else:
            use_parts = {
                p for p, ok in (("theme", has_theme), ("visual", has_visual), ("effects", has_effects)) if ok
            }
        raw_name = str(payload.get("target_name") or bundle.get("name") or "Imported Theme").strip()[:48] or "Imported Theme"
        state = request.app.state
        parts_list = sorted(p for p in use_parts if (p == "theme" and has_theme) or (p == "visual" and has_visual) or (p == "effects" and has_effects))

        def _make_preview(themes_map: dict) -> dict:
            return {
                "name": raw_name,
                "parts": parts_list,
                "exists": has_theme and ("theme" in use_parts) and (raw_name in themes_map),
                "has_theme": has_theme,
                "has_visual": has_visual,
                "has_effects": has_effects,
                "layer_count": len(bundle.get("effectLayers") or {}) if has_effects else 0,
                "overlay_mode": str((bundle.get("theme") or {}).get("mode") or "") if has_theme else "",
                "visual_style": str((bundle.get("visual") or {}).get("style") or "") if has_visual else "",
                "visual_palette": str((bundle.get("visual") or {}).get("palette") or "") if has_visual else "",
            }

        if bool(payload.get("preview_only")):
            saved_themes = (state.visual_config or {}).get("themes") or {}
            return JSONResponse({"ok": True, "preview": _make_preview(saved_themes)}, headers={"Cache-Control": "no-store"})

        mode = str(payload.get("mode") or "").strip().lower()
        # Saving as a copy MUST NOT mutate active OBS layout or global Sphere style/layers unless apply_now=True is explicitly requested.
        if "apply_now" in payload:
            apply_now = bool(payload["apply_now"])
        elif mode == "copy":
            apply_now = False
        else:
            apply_now = True
        apply_to_overlay = bool(payload.get("apply_to_overlay", apply_now))

        # Acquire lock BEFORE checking existing names or computing copy suffixes so concurrent imports
        # from parallel tabs/requests never collide on the same copy name and overwrite each other.
        async with state.visual_config_lock:
            cur = state.visual_config
            next_visual = dict(cur.get("visual") or {})
            next_presets = dict(cur.get("presets") or {})
            next_overlay = dict(cur.get("overlay") or {})
            next_themes = dict(cur.get("themes") or {})
            next_versions = dict(cur.get("themeVersions") or {})
            next_deleted = dict(cur.get("deletedThemes") or {})

            preview_info = _make_preview(next_themes)
            if preview_info["exists"] and mode not in ("overwrite", "copy"):
                return JSONResponse(
                    {
                        "ok": False,
                        "conflict": True,
                        "existing_name": raw_name,
                        "preview": preview_info,
                        "message": f"Тема «{raw_name}» уже существует. Выберите сохранение копией или подтвердите замену.",
                    },
                    status_code=409,
                )

            final_name = raw_name
            if mode == "copy":
                existing_names = set(next_themes.keys()) | set(next_presets.keys())
                if final_name in existing_names:
                    base = final_name[:38].strip()
                    candidate = f"{base} (копия)"
                    idx = 2
                    while candidate in existing_names and idx < 99:
                        candidate = f"{base[:34]} ({idx})"
                        idx += 1
                    final_name = candidate

            wants_vis = (has_visual and "visual" in use_parts) or (has_effects and "effects" in use_parts)
            if apply_now:
                if has_visual and "visual" in use_parts:
                    incoming_vis = {k: v for k, v in bundle["visual"].items() if k != "effectLayers"}
                    next_visual.update(incoming_vis)
                if has_effects and "effects" in use_parts:
                    next_visual["effectLayers"] = dict(bundle["effectLayers"])
            elif wants_vis:
                # Save imported Sphere style / effect layers as a separate named preset without changing active Sphere!
                preset_copy = dict(cur.get("visual") or {})
                if has_visual and "visual" in use_parts:
                    preset_copy.update({k: v for k, v in bundle["visual"].items() if k != "effectLayers"})
                if has_effects and "effects" in use_parts:
                    preset_copy["effectLayers"] = dict(bundle["effectLayers"])
                next_presets[final_name] = preset_copy

            if has_theme and "theme" in use_parts:
                clean_theme = {
                    k: v for k, v in bundle["theme"].items()
                    if k not in ("enabled", "musicOnly", "musicDevice", "musicDeviceName")
                }
                next_themes[final_name] = clean_theme
                next_versions[final_name] = int(next_versions.get(final_name, 0)) + 1
                next_deleted.pop(final_name, None)
                if apply_now and apply_to_overlay:
                    next_overlay.update(clean_theme)
            for count, word in ((len(next_themes), "Тем"), (len(next_presets), "Пресетов")):
                if count > 24:
                    return JSONResponse({"message": f"{word} получится больше 24 — удалите лишние и повторите импорт"}, status_code=400)
            config = normalize_config(
                cur
                | {
                    "configVersion": int(cur.get("configVersion", 1)) + 1,
                    "visual": next_visual,
                    "overlay": next_overlay,
                    "presets": next_presets,
                    "themes": next_themes,
                    "themeVersions": next_versions,
                    "deletedThemes": next_deleted,
                }
            )
            try:
                await asyncio.to_thread(write_config, state.visual_config_path, config)
            except OSError:
                log.exception("Could not persist the imported settings")
                return JSONResponse({"message": "Could not save settings"}, status_code=500)
            state.visual_config = config
        vengine = getattr(state, "visual_state", None)
        if vengine is not None and apply_now:
            vengine.set_config(config["visual"])
        return JSONResponse(
            {
                "ok": True,
                "imported_name": final_name,
                "applied_parts": preview_info["parts"],
                "applied_to_active": apply_now,
                "saved_copy_only": not apply_now,
                "config": config,
            },
            headers={"Cache-Control": "no-store"},
        )

    return router
