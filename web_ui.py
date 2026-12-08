"""Loader and CSP composer for the HearShape web interface assets."""

from __future__ import annotations

import base64
import hashlib
from pathlib import Path

VISUAL_ASSETS: frozenset[str] = frozenset({
    "hearshape-icon.png",
    "i18n.js",
    "i18n-phrases.js",
    "wizard.js",
    "visual-presets.js",
    "visual-audio.js",
    "visual-morphology.js",
    "visual-color.js",
    "visual-motion.js",
    "orb-shaders.js",
    "materials/optics.js",
    "materials/fields.js",
    "materials/organic.js",
    "orb-gl.js",
    "orb-canvas.js",
    "orb-fallback.js",
    "visualizer.js",
    "visual-effect-lab.js",
    "visual-controls.js",
    "visual-director.js",
    "orb-lighting.js",
    "orb-particles.js",
    "orb-milkdrop.js",
    "overlay-layout.js",
    "overlay-titles.js",
    "overlay.js",
    "overlay.css",
})


def load_web_ui(static_dir: Path, *, host: str, port: int) -> tuple[str, str, str, dict[str, str]]:
    """Compose the single-document HTML UI from static/index.html, static/app.css, and static/app.js.

    Returns `(html_page, inline_script, script_hash, browser_headers)`.
    """
    template = (static_dir / "index.html").read_text(encoding="utf-8")
    css = (static_dir / "app.css").read_text(encoding="utf-8").rstrip("\r\n")
    js = (static_dir / "app.js").read_text(encoding="utf-8").rstrip("\r\n")

    html_page = template.replace("/*__APP_CSS__*/", css, 1).replace("/*__APP_JS__*/", js, 1)
    script = html_page.split("<script>", 1)[1].split("</script>", 1)[0]
    script_hash = base64.b64encode(hashlib.sha256(script.encode()).digest()).decode()
    headers = {
        "Content-Security-Policy": (
            f"default-src 'none'; script-src 'self' 'sha256-{script_hash}'; "
            "style-src 'self' 'unsafe-inline'; "
            "img-src 'self' https://*.mzstatic.com https://images.shazam.com https://*.dzcdn.net https://coverartarchive.org; "
            "media-src 'self' blob:; "
            f"connect-src 'self' ws://localhost:{port} ws://{host}:{port}; "
            "base-uri 'none'; frame-src 'self'; frame-ancestors 'none'; form-action 'none'"
        ),
        "Cache-Control": "no-store",
        "Referrer-Policy": "no-referrer",
        "X-Content-Type-Options": "nosniff",
    }
    return html_page, script, script_hash, headers


def csp_headers_for_mode(
    base_headers: dict[str, str],
    *,
    offline_mode: bool = False,
    allow_self_frame: bool = False,
) -> dict[str, str]:
    """Return response headers with strict local-only img-src when offline_mode is enabled."""
    csp = base_headers["Content-Security-Policy"]
    if offline_mode:
        csp = csp.replace(
            "img-src 'self' https://*.mzstatic.com https://images.shazam.com https://*.dzcdn.net https://coverartarchive.org;",
            "img-src 'self' data: blob:;",
        )
    if allow_self_frame:
        csp = csp.replace("frame-ancestors 'none'", "frame-ancestors 'self'")
    return base_headers | {"Content-Security-Policy": csp}
