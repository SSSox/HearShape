"""Validated, persistent visualizer settings and the OBS metadata allowlist."""

import json
import math
from pathlib import Path
import re
import tempfile
import time
from urllib.parse import urlsplit, urlunsplit

from enrichment import has_catalog_metadata, is_safe_cover_url
from visual_lyrics import normalize_lyrics, text, track_matches


STYLES = (
    "auto", "liquid", "iridescence", "plasma", "nebula", "aurora", "hyperwave", "stardust",
    "prism", "metal", "fractal", "singularity", "sakura", "ocean", "pulse", "particles",
    "obsidian", "mosaic", "vortex", "bio",
)
PALETTES = ("auto", "custom", "dream", "lofi", "electronic", "synth", "ambient", "rock")
RINGS = ("disabled", "bars", "wave", "spectrum", "layers", "outline", "particles")
PROFILES = ("auto", "eco", "balanced", "high", "ultra", "cinematic", "streamer")
OVERLAY_PROFILES = ("inherit", *PROFILES)
APP_LOCALES = ("ru", "en", "ko", "ja", "zh-Hans")
VIEWER_LANGS = ("inherit", *APP_LOCALES)
EFFECTS = (
    "particles", "sparks", "trails", "dust", "waves", "orbit", "glow", "bloom", "scene",
    "impulses", "snareRings", "echoRings", "hatShimmer", "glitchContour", "vocalRibbons", "instrumentWaves",
)
DEFAULT_ON_EFFECTS = frozenset({
    "glow", "bloom", "scene", "impulses", "snareRings", "echoRings", "hatShimmer",
    "glitchContour", "vocalRibbons", "instrumentWaves",
})
MODES = (
    "orb", "now", "minimal", "ncs", "horizontal", "vertical", "compact", "fullscreen", "text",
    "album", "background", "desktop", "floating", "wallpaper", "brb", "starting", "portrait", "ultrawide", "lyrics",
)
VJ_MODES = ("genre", "mood", "energy", "journey", "cinematic", "beat", "shuffle", "favorites", "hybrid", "manual")
ENGINES = ("native", "milkdrop", "hybrid")
MILKDROP_PRESETS = (
    "auto", "cosmic_warp", "acid_kaleidoscope", "hyper_tunnel", "liquid_mandala",
    "neon_geiss", "solar_flare", "fractal_feedback", "aurora_drift",
)
PARTICLES = (
    "auto", "off", "stardust", "fireflies", "sparks", "orbit", "rain", "snow", "petals", "bokeh",
    "comets", "dust", "burst", "trails", "gravity", "magnetic", "vortex", "morph",
)
LAYOUT_ITEMS = ("orb", "track", "brand", "message", "lyrics")
ANCHORS = ("free", "top-left", "top", "top-right", "left", "center", "right", "bottom-left", "bottom", "bottom-right")
FONTS = ("system", "serif", "mono", "editorial", "display", "geometric", "condensed")
TEXT_ALIGNS = ("auto", "left", "center", "right")
TEXT_VALIGNS = ("start", "center", "end")
TEXT_WRAPS = ("nowrap", "wrap", "marquee")
TEXT_TRANSFORMS = ("none", "uppercase", "capitalize")
TRACK_LAYOUTS = ("row", "row-reverse", "column", "column-reverse")
FONT_WEIGHTS = (400, 500, 600, 700, 800)
PARTICLE_OVERLOAD_MODES = ("auto", "trim", "static", "off")
EFFECT_LAYER_IDS = ("sparks", "dust", "waves", "trails", "orbit", "burst")
LAYER_SHAPES = ("dot", "spark", "ring", "diamond", "streak")
LAYER_DIRECTIONS = ("outward", "orbit", "up", "inward", "radial")
LAYER_COLOR_MODES = ("palette", "accent", "custom")
LAYER_MUSIC_SOURCES = ("auto", "kick", "bass", "snare", "hat", "guitar", "synth", "drop")
COLOR = re.compile(r"#[0-9a-fA-F]{6}\Z")
PRIVATE_TEXT = re.compile(r"\b(?:[a-z][a-z0-9+.-]*://|www\.)|\b[a-z]:[\\/]|\\\\|(?:^|\s)/(?:[^\s/]+/)+|\b(?:token|api[_ -]?key|password)\s*[:=]", re.I)


def choice(value, options, default):
    return value if value in options else default


def number(value, low, high, default):
    if type(value) not in (float, int) or (isinstance(value, float) and not math.isfinite(value)):
        return default
    return max(low, min(high, value))


def boolean(value, default):
    return value if isinstance(value, bool) else default


def color(value, default):
    return value if isinstance(value, str) and COLOR.fullmatch(value) else default


def mapping(value):
    return value if isinstance(value, dict) else {}


VISUAL_SLIDERS = {
    "sensitivity": (0, 2, 1), "low": (0, 2, 1), "mid": (0, 2, 1), "high": (0, 2, 1),
    "hit": (0, 2, 1), "energy": (0, 2, 1), "ambience": (0, 2, 1),
    "deform": (0, 2, 1), "speed": (0, 2, 1), "size": (0.35, 2.2, 1),
    "glow": (0, 2, 1), "opacity": (0, 1, 1), "density": (0, 2, 1), "flash": (0, 1, .45),
    "mix": (0, .75, .33), "brightness": (0, 1.45, 1), "shapeVariation": (0, 1.65, 1.26), "colorVariation": (0, 1.65, 1.22),
    "colorAccentStrength": (0, 1.5, .85), "colorAccentInterval": (.25, 4.0, .85),
    "impulseStrength": (0, 2, 1), "impulseReach": (0.4, 1.8, 1), "impulseSpeed": (0.4, 2, 1),
}


EFFECT_LAYER_DEFAULTS = {
    "sparks": {
        "enabled": True, "size": 1.0, "shape": "spark", "brightness": 1.15, "opacity": 0.92,
        "colorMode": "accent", "color": "#ff9868", "glow": 1.1, "trailLength": 1.0,
        "speed": 1.25, "direction": "outward", "rotation": 0.25, "attraction": 0.0, "spread": 1.0, "lifetime": 0.85,
        "source": "snare", "threshold": 0.24, "gain": 1.1, "decay": 1.0,
        "sizeJitter": 0.35, "speedJitter": 0.35, "dirJitter": 0.4, "spawnChance": 0.85,
        "maxParticles": 120, "priority": 3, "degradeOrder": 2,
    },
    "dust": {
        "enabled": True, "size": 0.9, "shape": "dot", "brightness": 0.85, "opacity": 0.72,
        "colorMode": "palette", "color": "#94b8ff", "glow": 0.7, "trailLength": 0.3,
        "speed": 0.75, "direction": "orbit", "rotation": 0.4, "attraction": 0.25, "spread": 1.1, "lifetime": 1.6,
        "source": "auto", "threshold": 0.12, "gain": 0.9, "decay": 0.7,
        "sizeJitter": 0.45, "speedJitter": 0.3, "dirJitter": 0.5, "spawnChance": 0.75,
        "maxParticles": 160, "priority": 2, "degradeOrder": 1,
    },
    "waves": {
        "enabled": True, "size": 1.0, "shape": "ring", "brightness": 1.05, "opacity": 0.88,
        "colorMode": "palette", "color": "#7698ff", "glow": 1.0, "trailLength": 0.6,
        "speed": 1.0, "direction": "radial", "rotation": 0.0, "attraction": 0.0, "spread": 1.0, "lifetime": 1.0,
        "source": "kick", "threshold": 0.22, "gain": 1.0, "decay": 1.0,
        "sizeJitter": 0.15, "speedJitter": 0.12, "dirJitter": 0.1, "spawnChance": 1.0,
        "maxParticles": 48, "priority": 4, "degradeOrder": 4,
    },
    "trails": {
        "enabled": True, "size": 1.0, "shape": "streak", "brightness": 1.0, "opacity": 0.82,
        "colorMode": "accent", "color": "#ba64fc", "glow": 1.2, "trailLength": 1.35,
        "speed": 1.05, "direction": "orbit", "rotation": 0.6, "attraction": 0.35, "spread": 0.85, "lifetime": 1.25,
        "source": "bass", "threshold": 0.18, "gain": 1.0, "decay": 0.9,
        "sizeJitter": 0.25, "speedJitter": 0.25, "dirJitter": 0.25, "spawnChance": 0.8,
        "maxParticles": 96, "priority": 3, "degradeOrder": 3,
    },
    "orbit": {
        "enabled": True, "size": 1.0, "shape": "dot", "brightness": 1.0, "opacity": 0.8,
        "colorMode": "palette", "color": "#64d8ff", "glow": 1.0, "trailLength": 0.7,
        "speed": 1.0, "direction": "orbit", "rotation": 0.8, "attraction": 0.45, "spread": 1.0, "lifetime": 1.5,
        "source": "synth", "threshold": 0.16, "gain": 1.0, "decay": 0.85,
        "sizeJitter": 0.3, "speedJitter": 0.25, "dirJitter": 0.2, "spawnChance": 0.85,
        "maxParticles": 130, "priority": 3, "degradeOrder": 2,
    },
    "burst": {
        "enabled": True, "size": 1.15, "shape": "diamond", "brightness": 1.2, "opacity": 0.9,
        "colorMode": "accent", "color": "#ff6ec7", "glow": 1.3, "trailLength": 0.9,
        "speed": 1.3, "direction": "outward", "rotation": 0.15, "attraction": -0.2, "spread": 1.15, "lifetime": 0.9,
        "source": "drop", "threshold": 0.30, "gain": 1.25, "decay": 1.1,
        "sizeJitter": 0.4, "speedJitter": 0.4, "dirJitter": 0.45, "spawnChance": 0.9,
        "maxParticles": 110, "priority": 5, "degradeOrder": 3,
    },
}


def _normalize_effect_layers(raw_layers):
    layers = mapping(raw_layers)
    out = {}
    for lid in EFFECT_LAYER_IDS:
        d = EFFECT_LAYER_DEFAULTS[lid]
        r = mapping(layers.get(lid))
        out[lid] = {
            "enabled": boolean(r.get("enabled"), d["enabled"]),
            "size": number(r.get("size"), 0.3, 2.5, d["size"]),
            "shape": choice(r.get("shape"), LAYER_SHAPES, d["shape"]),
            "brightness": number(r.get("brightness"), 0.0, 2.0, d["brightness"]),
            "opacity": number(r.get("opacity"), 0.0, 1.0, d["opacity"]),
            "colorMode": choice(r.get("colorMode"), LAYER_COLOR_MODES, d["colorMode"]),
            "color": color(r.get("color"), d["color"]),
            "glow": number(r.get("glow"), 0.0, 2.0, d["glow"]),
            "trailLength": number(r.get("trailLength"), 0.0, 2.0, d["trailLength"]),
            "speed": number(r.get("speed"), 0.1, 3.0, d["speed"]),
            "direction": choice(r.get("direction"), LAYER_DIRECTIONS, d["direction"]),
            "rotation": number(r.get("rotation"), -2.0, 2.0, d["rotation"]),
            "attraction": number(r.get("attraction"), -1.0, 1.0, d["attraction"]),
            "spread": number(r.get("spread"), 0.0, 2.0, d["spread"]),
            "lifetime": number(r.get("lifetime"), 0.2, 3.0, d["lifetime"]),
            "source": choice(r.get("source"), LAYER_MUSIC_SOURCES, d["source"]),
            "threshold": number(r.get("threshold"), 0.0, 0.95, d["threshold"]),
            "gain": number(r.get("gain"), 0.0, 2.5, d["gain"]),
            "decay": number(r.get("decay"), 0.1, 2.5, d["decay"]),
            "sizeJitter": number(r.get("sizeJitter"), 0.0, 1.0, d["sizeJitter"]),
            "speedJitter": number(r.get("speedJitter"), 0.0, 1.0, d["speedJitter"]),
            "dirJitter": number(r.get("dirJitter"), 0.0, 1.0, d["dirJitter"]),
            "spawnChance": number(r.get("spawnChance"), 0.1, 1.0, d["spawnChance"]),
            "maxParticles": int(number(r.get("maxParticles"), 10, 400, d["maxParticles"])),
            "priority": int(number(r.get("priority"), 1, 5, d["priority"])),
            "degradeOrder": int(number(r.get("degradeOrder"), 1, 5, d["degradeOrder"])),
        }
    return out


def visual_settings(value):
    raw = mapping(value)
    effects = mapping(raw.get("effects"))
    favorites = raw.get("favorites", [])
    favorites = [item for item in STYLES[1:] if item in favorites] if isinstance(favorites, list) else []
    return {
        "style": choice(raw.get("style"), STYLES, "auto"),
        "engine": choice(raw.get("engine"), ENGINES, "native"),
        "milkdropPreset": choice(raw.get("milkdropPreset"), MILKDROP_PRESETS, "auto"),
        "vj": choice(raw.get("vj"), VJ_MODES, "mood"),
        "particle": choice(raw.get("particle"), PARTICLES, "auto"),
        "favorites": favorites,
        "grain": boolean(raw.get("grain"), True),
        "calm": boolean(raw.get("calm"), False),
        "noFlash": boolean(raw.get("noFlash"), False),
        "mixStyle": choice(raw.get("mixStyle"), ("auto", "none", *STYLES[1:]), "auto"),
        "motion": choice(raw.get("motion"), ("system", "reduced", "full"), "system"),
        "fps": int(number(raw.get("fps"), 15, 120, 120)),
        "renderScale": round(float(number(raw.get("renderScale"), 0.5, 1.5, 1.0)), 2),
        "dprCap": round(float(number(raw.get("dprCap"), 1.0, 2.5, 2.0)), 2),
        "particleMaxTotal": int(number(raw.get("particleMaxTotal"), 60, 1200, 480)),
        "particleOverloadMode": choice(raw.get("particleOverloadMode"), PARTICLE_OVERLOAD_MODES, "auto"),
        "particleOverloadFps": int(number(raw.get("particleOverloadFps"), 15, 60, 24)),
        "disablePanelPreview": boolean(raw.get("disablePanelPreview"), False),
        "palette": choice(raw.get("palette"), PALETTES, "auto"),
        "c1": color(raw.get("c1"), "#7698ff"),
        "c2": color(raw.get("c2"), "#ba64fc"),
        "c3": color(raw.get("c3"), "#ff9868"),
        "ring": choice(raw.get("ring"), RINGS, "disabled"),
        "profile": choice(raw.get("profile"), PROFILES, "auto"),
        "randomSeed": int(number(raw.get("randomSeed"), 1, 999999, 42137)),
        "effectLayers": _normalize_effect_layers(raw.get("effectLayers")),
        "effects": {effect: boolean(effects.get(effect), effect in DEFAULT_ON_EFFECTS) for effect in EFFECTS},
    } | {
        key: number(raw.get(key), *limits) for key, limits in VISUAL_SLIDERS.items()
    }


def _normalize_item_boxes(raw_boxes):
    boxes = mapping(raw_boxes)
    out = {}
    for name in LAYOUT_ITEMS:
        box = mapping(boxes.get(name))
        w = number(box.get("w"), 0, 100, 0)
        h = number(box.get("h"), 0, 100, 0)
        out[name] = {
            "w": 0 if w < 6 else round(float(w), 1),
            "h": 0 if h < 4 else round(float(h), 1),
        }
    return out


def _normalize_text_style_overrides(raw_ts):
    raw = mapping(raw_ts)
    out = {}
    if "textScale" in raw:
        out["textScale"] = number(raw.get("textScale"), 0.4, 4.0, 1.0)
    if "titleScale" in raw:
        out["titleScale"] = number(raw.get("titleScale"), 0.4, 4.0, 1.0)
    if "artistScale" in raw:
        out["artistScale"] = number(raw.get("artistScale"), 0.4, 4.0, 1.0)
    if "lineHeight" in raw:
        out["lineHeight"] = number(raw.get("lineHeight"), 0.85, 2.2, 1.24)
    if "letterSpacing" in raw:
        out["letterSpacing"] = number(raw.get("letterSpacing"), -0.12, 0.35, -0.025)
    if "gap" in raw:
        out["gap"] = number(raw.get("gap"), 0, 7, 1.15)
    if "textPadding" in raw:
        out["textPadding"] = int(number(raw.get("textPadding"), 0, 32, 0))
    if "font" in raw:
        out["font"] = choice(raw.get("font"), FONTS, "system")
    if "fontWeight" in raw:
        fw = raw.get("fontWeight")
        out["fontWeight"] = int(fw) if isinstance(fw, (int, float)) and fw in FONT_WEIGHTS else 700
    if "textAlign" in raw:
        out["textAlign"] = choice(raw.get("textAlign"), TEXT_ALIGNS, "auto")
    if "textValign" in raw:
        out["textValign"] = choice(raw.get("textValign"), TEXT_VALIGNS, "center")
    if "textWrap" in raw:
        tw = choice(raw.get("textWrap"), TEXT_WRAPS, "nowrap")
        out["textWrap"] = tw
        out["marquee"] = tw == "marquee"
    elif "marquee" in raw:
        mq = boolean(raw.get("marquee"), False)
        out["marquee"] = mq
        out["textWrap"] = "marquee" if mq else "nowrap"
    if "textMaxLines" in raw:
        out["textMaxLines"] = int(number(raw.get("textMaxLines"), 0, 6, 0))
    if "textTransform" in raw:
        out["textTransform"] = choice(raw.get("textTransform"), TEXT_TRANSFORMS, "none")
    if "trackLayout" in raw:
        out["trackLayout"] = choice(raw.get("trackLayout"), TRACK_LAYOUTS, "row")
    if "text" in raw:
        out["text"] = color(raw.get("text"), "#f9f7ff")
    if "accent" in raw:
        out["accent"] = color(raw.get("accent"), "#beb3ee")
    if "textShadow" in raw:
        out["textShadow"] = boolean(raw.get("textShadow"), True)
    if "gradientText" in raw:
        out["gradientText"] = boolean(raw.get("gradientText"), False)
    if "showCover" in raw:
        out["showCover"] = boolean(raw.get("showCover"), False)
    if "showArtist" in raw:
        out["showArtist"] = boolean(raw.get("showArtist"), True)
    if "hideDetails" in raw:
        out["hideDetails"] = boolean(raw.get("hideDetails"), False)
    return out


def overlay_settings(value):
    raw = mapping(value)
    placements = mapping(raw.get("placements"))
    style_val = choice(raw.get("style"), ("inherit", *STYLES), "inherit")
    palette_val = choice(raw.get("palette"), ("inherit", *PALETTES), "inherit")
    inferred_appearance = "custom" if (style_val != "inherit" or palette_val != "inherit") else "sync"
    appearance = choice(raw.get("appearanceMode"), ("sync", "custom"), inferred_appearance)
    marquee_val = boolean(raw.get("marquee"), False)
    raw_wrap = raw.get("textWrap")
    if raw_wrap in TEXT_WRAPS:
        text_wrap = raw_wrap
        marquee_val = text_wrap == "marquee"
    else:
        text_wrap = "marquee" if marquee_val else "nowrap"
    raw_fw = raw.get("fontWeight")
    font_weight = int(raw_fw) if isinstance(raw_fw, (int, float)) and raw_fw in FONT_WEIGHTS else 700
    result = {
        "appearanceMode": appearance,
        "anchor": choice(raw.get("anchor"), ANCHORS, "free"),
        "freeDragged": boolean(raw.get("freeDragged"), False),
        "safe": number(raw.get("safe"), 0, 18, 4),
        "gap": number(raw.get("gap"), 0, 7, 1.15),
        "letterSpacing": number(raw.get("letterSpacing"), -.12, .35, -.025),
        "textScale": number(raw.get("textScale"), .4, 4.0, 1),
        "titleScale": number(raw.get("titleScale"), .4, 4.0, 1),
        "artistScale": number(raw.get("artistScale"), .4, 4.0, 1),
        "lineHeight": number(raw.get("lineHeight"), .85, 2.2, 1.24),
        "fontWeight": font_weight,
        "textAlign": choice(raw.get("textAlign"), TEXT_ALIGNS, "auto"),
        "textValign": choice(raw.get("textValign"), TEXT_VALIGNS, "center"),
        "textWrap": text_wrap,
        "textMaxLines": int(number(raw.get("textMaxLines"), 0, 6, 0)),
        "textTransform": choice(raw.get("textTransform"), TEXT_TRANSFORMS, "none"),
        "trackLayout": choice(raw.get("trackLayout"), TRACK_LAYOUTS, "row"),
        "textPadding": int(number(raw.get("textPadding"), 0, 32, 0)),
        "textAnimation": choice(raw.get("textAnimation"), ("fade", "rise", "letters", "none"), "rise"),
        "gradientText": boolean(raw.get("gradientText"), False),
        "adaptiveContrast": boolean(raw.get("adaptiveContrast"), True),
        "textShadow": boolean(raw.get("textShadow"), True),
        "marquee": marquee_val,
        "hideDetails": boolean(raw.get("hideDetails"), False),
        "showGenre": boolean(raw.get("showGenre"), False),
        "showEffects": boolean(raw.get("showEffects"), False),
        "showLogo": boolean(raw.get("showLogo"), False),
        "showLyrics": boolean(raw.get("showLyrics"), True),
        "editorGrid": boolean(raw.get("editorGrid"), True),
        "editorGridSize": int(number(raw.get("editorGridSize"), 2, 25, 5)),
        "editorGuides": boolean(raw.get("editorGuides"), True),
        "editorSafeGuide": boolean(raw.get("editorSafeGuide"), True),
        "editorSnap": boolean(raw.get("editorSnap"), True),
        "editorLabels": boolean(raw.get("editorLabels"), True),
        "branding": text(raw.get("branding"), 60) or "HearShape",
        "message": text(raw.get("message"), 120),
        "viewerLang": choice(raw.get("viewerLang"), VIEWER_LANGS, "inherit"),
        "lyricsOffset": number(raw.get("lyricsOffset"), -120, 120, 0),
        "placements": {name: {
            "x": number(mapping(placements.get(name)).get("x"), -100, 100, 0),
            "y": number(mapping(placements.get(name)).get("y"), -100, 100, 0),
        } for name in LAYOUT_ITEMS},
        "itemScales": {name: number(mapping(raw.get("itemScales")).get(name), 0.2, 5.0, 1.0) for name in LAYOUT_ITEMS},
        "itemBoxes": _normalize_item_boxes(raw.get("itemBoxes")),
        "lockedItems": [name for name in LAYOUT_ITEMS if isinstance(raw.get("lockedItems"), list) and name in raw["lockedItems"]],
        "allowMelodyInObs": boolean(raw.get("allowMelodyInObs"), False),
        "enabled": boolean(raw.get("enabled"), False),
        "mode": choice(raw.get("mode"), MODES, "now"),
        "style": style_val,
        "palette": palette_val,
        "c1": color(raw.get("c1"), "#77aaff"),
        "c2": color(raw.get("c2"), "#b067ff"),
        "c3": color(raw.get("c3"), "#ff9a68"),
        "text": color(raw.get("text"), "#f9f7ff"),
        "accent": color(raw.get("accent"), "#beb3ee"),
        "font": choice(raw.get("font"), FONTS, "system"),
        "profile": choice(raw.get("profile"), OVERLAY_PROFILES, "inherit"),
        "fps": int(number(raw.get("fps"), 15, 120, 60)),
        "renderScale": round(float(number(raw.get("renderScale"), 0.5, 1.5, 1.0)), 2),
        "width": int(number(raw.get("width"), 240, 3840, 1920)),
        "height": int(number(raw.get("height"), 160, 2160, 1080)),
        "size": number(raw.get("size"), 0.25, 4.0, 1),
        "opacity": number(raw.get("opacity"), 0, 1, 1),
        "x": number(raw.get("x"), 0, 100, 4),
        "y": number(raw.get("y"), 0, 100, 95),
        "autoHide": boolean(raw.get("autoHide"), True),
        "hideDelay": number(raw.get("hideDelay"), 0, 120, 5),
        "showCover": boolean(raw.get("showCover"), False),
        "showOrb": boolean(raw.get("showOrb"), True),
        "showTitle": boolean(raw.get("showTitle"), True),
        "showArtist": boolean(raw.get("showArtist"), True),
        "showVersion": boolean(raw.get("showVersion"), True),
        "showNcsParticles": boolean(raw.get("showNcsParticles"), True),
        "musicOnly": boolean(raw.get("musicOnly"), False),
        "musicDevice": raw["musicDevice"][:24] if isinstance(raw.get("musicDevice"), str) and raw["musicDevice"].isascii() and raw["musicDevice"].isdigit() else "",
        "musicDeviceName": raw["musicDeviceName"][:240] if isinstance(raw.get("musicDeviceName"), str) else "",
    }
    return result


def widget_settings(value):
    raw = mapping(value)
    variant = choice(raw.get("variant"), ("orb", "track"), "orb")
    pinned = boolean(raw.get("pinned"), False)
    compact = boolean(raw.get("compact"), False)
    default_w, default_h = ((180, 180) if compact else (260, 260)) if variant == "orb" else ((320, 156) if compact else (420, 200))
    raw_x = raw.get("x")
    raw_y = raw.get("y")
    x = int(number(raw_x, -16384, 16384, 0)) if type(raw_x) is int or (type(raw_x) is float and math.isfinite(raw_x)) else None
    y = int(number(raw_y, -16384, 16384, 0)) if type(raw_y) is int or (type(raw_y) is float and math.isfinite(raw_y)) else None
    mon = raw.get("monitor")
    monitor = (
        [int(number(v, -16384, 16384, 0)) for v in mon]
        if isinstance(mon, list) and len(mon) == 4 and all(type(v) in (int, float) and math.isfinite(v) for v in mon)
        and mon[2] > mon[0] and mon[3] > mon[1]
        else None
    )
    w_placements = mapping(raw.get("placements"))
    raw_w_fps = raw.get("fps")
    w_fps = 0 if raw_w_fps in (None, "", 0, "0", "inherit") else int(number(raw_w_fps, 15, 120, 60))
    return {
        "variant": variant,
        "background": choice(raw.get("background"), ("transparent", "glass", "custom"), "transparent"),
        "bgColor": color(raw.get("bgColor"), "#0b0e1a"),
        "bgOpacity": number(raw.get("bgOpacity"), 0.0, 1.0, 0.72),
        "opacity": number(raw.get("opacity"), 0.15, 1.0, 1.0),
        "showBorder": boolean(raw.get("showBorder"), False),
        "trackCardBg": boolean(raw.get("trackCardBg"), False),
        "fps": w_fps,
        "profile": choice(raw.get("profile"), OVERLAY_PROFILES, "inherit"),
        "renderScale": round(float(number(raw.get("renderScale"), 0.5, 1.5, 1.0)), 2),
        "placements": {name: {
            "x": number(mapping(w_placements.get(name)).get("x"), -100, 100, 0),
            "y": number(mapping(w_placements.get(name)).get("y"), -100, 100, 0),
        } for name in LAYOUT_ITEMS},
        "itemScales": {name: number(mapping(raw.get("itemScales")).get(name), 0.2, 5.0, 1.0) for name in LAYOUT_ITEMS},
        "itemBoxes": _normalize_item_boxes(raw.get("itemBoxes")),
        "lockedItems": [name for name in LAYOUT_ITEMS if isinstance(raw.get("lockedItems"), list) and name in raw["lockedItems"]],
        "textStyle": _normalize_text_style_overrides(raw.get("textStyle")),
        "pinned": pinned,
        "clickThrough": boolean(raw.get("clickThrough"), False) and pinned,
        "compact": compact,
        "snap": boolean(raw.get("snap"), True),
        "x": x,
        "y": y,
        "width": int(number(raw.get("width"), 140, 1280, default_w)),
        "height": int(number(raw.get("height"), 140, 1280, default_h)),
        "monitor": monitor,
    }


def _normalize_theme_map(raw_map):
    return {
        name: overlay_settings(mapping(theme) | {
            "enabled": False, "musicOnly": False, "musicDevice": "", "musicDeviceName": "",
        })
        for name, theme in list(mapping(raw_map).items())[:24]
        if isinstance(name, str) and name.strip() and len(name) <= 48
    }


def normalize_config(value):
    raw = mapping(value)
    presets = {}
    for name, preset in list(mapping(raw.get("presets")).items())[:24]:
        if isinstance(name, str) and name.strip() and len(name) <= 48:
            presets[name] = visual_settings(preset)
    themes = _normalize_theme_map(raw.get("themes"))
    raw_versions = mapping(raw.get("themeVersions"))
    theme_versions = {
        name: int(number(raw_versions.get(name), 1, 1_000_000_000, 1))
        for name in themes
    }
    deleted_themes = {
        name: theme
        for name, theme in _normalize_theme_map(raw.get("deletedThemes")).items()
        if name not in themes
    }
    return {
        "configVersion": int(number(raw.get("configVersion"), 1, 1_000_000_000, 1)),
        "visual": visual_settings(raw.get("visual")),
        "overlay": overlay_settings(raw.get("overlay")),
        "widget": widget_settings(raw.get("widget")),
        "presets": presets,
        "lyrics": normalize_lyrics(raw.get("lyrics")),
        "themes": themes,
        "themeVersions": theme_versions,
        "deletedThemes": deleted_themes,
    }


_unread: set[Path] = set()


def _keep_aside(path: Path) -> None:
    path.replace(path.with_name(f"{path.stem}.kept-{time.time_ns()}.json"))


def read_config(path: Path):
    try:
        return normalize_config(json.loads(path.read_text(encoding="utf-8-sig")))
    except FileNotFoundError:
        pass
    except OSError:
        _unread.add(path)
    except (ValueError, TypeError):
        try:
            _keep_aside(path)
        except OSError:
            _unread.add(path)
    return normalize_config({})


def write_config(path: Path, config: dict):
    path.parent.mkdir(parents=True, exist_ok=True)
    if path in _unread:
        # Never overwrite settings that were not read: keep them under another name first.
        if path.exists():
            _keep_aside(path)
        _unread.discard(path)
    temporary = None
    try:
        with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=path.parent, delete=False) as handle:
            temporary = Path(handle.name)
            json.dump(config, handle, ensure_ascii=False, indent=2)
        temporary.replace(path)
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)


def _public_text(value):
    if isinstance(value, str) and not PRIVATE_TEXT.search(value):
        return " ".join(value.split())[:180]
    return ""


def public_track(entry, show_cover):
    if not entry or entry.get("kind", "music") != "music":
        return None
    if not has_catalog_metadata(entry):
        return None
    title = _public_text(entry.get("title"))
    if not title:
        return None
    cover = ""
    if show_cover:
        try:
            url = entry.get("cover", "")
            if is_safe_cover_url(url):
                parts = urlsplit(url)
                cover = urlunsplit((parts.scheme, parts.netloc, parts.path, "", ""))
        except ValueError:
            pass
    version = re.search(r"\s+(?:\(([^()]*)\)|\[([^\[\]]*)\])$", title)
    verified_version = ""
    if version:
        suffix = version[1] or version[2] or ""
        if re.search(r"\b(?:remix|remaster(?:ed)?|version|edit|recording|mix|live|acoustic|instrumental)\b", suffix, re.I):
            title, verified_version = title[:version.start()], suffix
    return {
        "title": title, "version": verified_version, "artist": _public_text(entry.get("artist")),
        "cover": cover, "genre": _public_text(entry.get("genre")),
    }


def source_status(overlay, source, *, available_devices=None):
    """Return (allowed, reason_code) explaining why an OBS live overlay is active or muted."""
    if not overlay.get("musicOnly"):
        return True, ""
    dev_id = overlay.get("musicDevice") or ""
    dev_name = overlay.get("musicDeviceName") or ""
    if not (dev_id and dev_name):
        return False, "device_not_selected"
    if source == (dev_id, dev_name, True):
        return True, ""
    if available_devices is not None:
        ids = {str(dev.get("id")) for dev in available_devices if dev.get("kind") == "loopback"}
        if str(dev_id) not in ids:
            return False, "device_unavailable"
    return False, "other_device"


def source_allowed(overlay, source):
    return source_status(overlay, source)[0]


def public_overlay(
    config,
    entry,
    preview,
    allowed,
    mode=None,
    live_reason="",
    theme_name=None,
    offline_mode=False,
    app_lang="ru",
    online_covers=True,
    doubted=False,
):
    overlay = config["overlay"]
    widget_cfg = config.get("widget") or widget_settings({})
    is_widget = mode in {"desktop", "floating"}
    bound_theme_name = ""
    requested_theme = theme_name.strip() if isinstance(theme_name, str) else ""
    theme_status = "default"
    effective_overlay = overlay
    if not is_widget and requested_theme:
        saved_themes = config.get("themes") or {}
        deleted_themes = config.get("deletedThemes") or {}
        if requested_theme in saved_themes and isinstance(saved_themes[requested_theme], dict):
            bound_theme_name = requested_theme
            theme_status = "published"
            effective_overlay = {
                **saved_themes[requested_theme],
                "enabled": overlay["enabled"],
                "musicOnly": overlay["musicOnly"],
                "musicDevice": overlay["musicDevice"],
                "musicDeviceName": overlay["musicDeviceName"],
            }
        elif requested_theme in deleted_themes and isinstance(deleted_themes[requested_theme], dict):
            # Preserve last published layout cleanly when a referenced theme is deleted (never silently jump to X=0)
            bound_theme_name = requested_theme
            theme_status = "deleted"
            effective_overlay = {
                **deleted_themes[requested_theme],
                "enabled": overlay["enabled"],
                "musicOnly": overlay["musicOnly"],
                "musicDevice": overlay["musicDevice"],
                "musicDeviceName": overlay["musicDeviceName"],
            }
        else:
            theme_status = "missing"
    enabled = overlay["enabled"] or preview
    effective_allowed = True if is_widget else (False if (theme_status == "missing" and not preview) else bool(allowed))
    theme = {key: val for key, val in effective_overlay.items() if key not in {"enabled", "musicOnly", "musicDevice", "musicDeviceName"}}
    if theme.get("appearanceMode") == "sync":
        theme["style"] = "inherit"
        theme["palette"] = "inherit"
    if mode in MODES:
        theme["mode"] = mode
    visual_cfg = config["visual"]
    if theme.get("profile") == "inherit":
        theme["profile"] = visual_cfg["profile"]
    if is_widget or mode in {"fullscreen", "wallpaper"}:
        # Widget can override its own quality profile, resolution scale & FPS (inherit/0 = Sphere defaults).
        w_prof = widget_cfg.get("profile", "inherit")
        theme["profile"] = visual_cfg["profile"] if (not is_widget or w_prof == "inherit") else w_prof
        w_fps = int(widget_cfg.get("fps") or 0)
        theme["fps"] = w_fps if (is_widget and w_fps >= 15) else visual_cfg["fps"]
        if is_widget:
            theme["renderScale"] = float(widget_cfg.get("renderScale", 1.0))
    if mode == "wallpaper":
        # Dedicated wallpaper surface stays cleanly centered and ignores OBS Browser Source drag offsets.
        theme["anchor"] = "center"
        theme["freeDragged"] = False
        theme["x"] = 50
        theme["y"] = 50
        theme["placements"] = {name: {"x": 0, "y": 0} for name in LAYOUT_ITEMS}
        theme["itemScales"] = {name: 1.0 for name in LAYOUT_ITEMS}
        theme["itemBoxes"] = {name: {"w": 0, "h": 0} for name in LAYOUT_ITEMS}
    if is_widget:
        # Widget uses its own clean compact layout independent of OBS overlay x/y/anchor/placements!
        variant = widget_cfg.get("variant", "orb")
        theme["mode"] = "desktop"
        theme["style"] = "inherit"
        theme["palette"] = "inherit"
        theme["anchor"] = "center"
        theme["freeDragged"] = False
        theme["x"] = 50
        theme["y"] = 50
        theme["safe"] = 0
        theme["size"] = 1
        theme["opacity"] = 1
        theme["showOrb"] = True
        theme["showTitle"] = variant == "track"
        theme["showArtist"] = variant == "track"
        theme["showCover"] = False
        theme["showLogo"] = False
        theme["showLyrics"] = False
        theme["placements"] = widget_cfg.get("placements") or {name: {"x": 0, "y": 0} for name in LAYOUT_ITEMS}
        theme["itemScales"] = widget_cfg.get("itemScales") or {name: 1.0 for name in LAYOUT_ITEMS}
        theme["itemBoxes"] = widget_cfg.get("itemBoxes") or {name: {"w": 0, "h": 0} for name in LAYOUT_ITEMS}
        theme["lockedItems"] = widget_cfg.get("lockedItems") or []
        w_text_style = mapping(widget_cfg.get("textStyle"))
        if w_text_style:
            theme.update(w_text_style)
            if variant != "track":
                theme["showTitle"] = False
                theme["showArtist"] = False
                theme["showCover"] = False
    effective_entry = entry
    if (
        not preview
        and not is_widget
        and isinstance(entry, dict)
        and entry.get("match_kind") == "composition_unknown_version"
        and not effective_overlay.get("allowMelodyInObs", False)
    ):
        effective_entry = None
    effective_show_cover = (
        (not offline_mode)
        and bool(online_covers)
        and bool(theme["showCover"] or (not is_widget and theme["mode"] == "album"))
    )
    track = public_track(effective_entry, effective_show_cover) if enabled and effective_allowed else None
    if track and isinstance(effective_entry, dict) and effective_entry.get("match_kind"):
        track["matchKind"] = str(effective_entry["match_kind"])
    if track and doubted:
        track["doubt"] = True
    if track and theme["showEffects"] and effective_entry:
        # Only application-generated effect names are public.
        safe = {"nightcore", "slowed", "reverb", "lo-fi", "distortion", "bass boost", "8d", "sped up"}
        values = effective_entry.get("modifications", [])
        if isinstance(values, list):
            track["effects"] = [item for item in values if isinstance(item, str) and item.casefold() in safe][:6]
    resolved_live_reason = ""
    if not is_widget:
        if theme_status == "missing" and not preview:
            resolved_live_reason = "theme_missing"
        elif live_reason:
            resolved_live_reason = live_reason
        elif not enabled:
            resolved_live_reason = "disabled"
        elif not effective_allowed:
            resolved_live_reason = "other_device"
        elif theme_status == "deleted":
            resolved_live_reason = "theme_deleted"
    resolved_viewer_lang = (
        theme.get("viewerLang")
        if theme.get("viewerLang") in APP_LOCALES
        else (app_lang if app_lang in APP_LOCALES else "ru")
    )
    result = {
        "enabled": enabled,
        "configVersion": int(config.get("configVersion", 1)),
        "visual": config["visual"],
        "theme": theme,
        "viewerLang": resolved_viewer_lang,
        "appLang": app_lang if app_lang in APP_LOCALES else "ru",
        "themeName": bound_theme_name,
        "requestedTheme": requested_theme,
        "themeStatus": theme_status,
        "track": track,
        "live": enabled and effective_allowed,
        "liveReason": resolved_live_reason,
    }
    if is_widget:
        result["widget"] = {
            "variant": widget_cfg.get("variant", "orb"),
            "background": widget_cfg.get("background", "transparent"),
            "bgColor": widget_cfg.get("bgColor", "#0b0e1a"),
            "bgOpacity": float(widget_cfg.get("bgOpacity", 0.72)),
            "opacity": float(widget_cfg.get("opacity", 1.0)),
            "showBorder": bool(widget_cfg.get("showBorder", False)),
            "trackCardBg": bool(widget_cfg.get("trackCardBg", False)),
            "placements": widget_cfg.get("placements") or {name: {"x": 0, "y": 0} for name in LAYOUT_ITEMS},
            "itemScales": widget_cfg.get("itemScales") or {name: 1.0 for name in LAYOUT_ITEMS},
            "itemBoxes": widget_cfg.get("itemBoxes") or {name: {"w": 0, "h": 0} for name in LAYOUT_ITEMS},
            "lockedItems": widget_cfg.get("lockedItems") or [],
            "textStyle": mapping(widget_cfg.get("textStyle")),
            "pinned": bool(widget_cfg.get("pinned", False)),
            "clickThrough": bool(widget_cfg.get("clickThrough", False)),
            "compact": bool(widget_cfg.get("compact", False)),
            "fps": int(widget_cfg.get("fps") or 0),
            "profile": widget_cfg.get("profile", "inherit"),
            "renderScale": float(widget_cfg.get("renderScale", 1.0)),
        }

    lyrics = config.get("lyrics", {})
    if theme["mode"] == "lyrics" and theme["showLyrics"] and track and track_matches(effective_entry, lyrics):
        result["lyrics"] = lyrics["lines"]
    return result
