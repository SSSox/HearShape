import asyncio
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import numpy as np
from starlette.datastructures import Headers

from audio_classifier import ClassificationFrame, SoundDetection, instrument_confidence
from scene_graph import AudioSceneGraph
from viz_structure import BeatTracker, MusicalStructure, PhraseRecurrence

from app import PORT, app, websocket_viz_endpoint
from visual_settings import MODES, normalize_config, public_overlay, public_track, read_config, write_config
from visual_lyrics import clock_position, parse_lrc
from viz_audio import VisualAudioAnalyzer, silence_frame


RATE = 48000
CHUNK = 1600
TIME = np.arange(CHUNK) / RATE


def pcm(frequency=0, gain=.25, phase=0, stereo=False):
    mono = gain * np.sin(2 * np.pi * frequency * TIME + phase)
    samples = np.column_stack((mono, -mono)) if stereo else mono
    return (samples * 32767).astype("<i2").tobytes()


class AudioVisualizationTests(unittest.TestCase):
    def test_separate_bands_waveform_and_antiphase_stereo(self):
        analyzer = VisualAudioAnalyzer(RATE, 2)
        for i in range(10):
            frame = analyzer.read(pcm(42, phase=i * CHUNK * 42 / RATE * 2 * np.pi, stereo=True))
        self.assertGreater(frame["sub"], frame["mid"] + .3)
        self.assertGreater(frame["width"], .98)
        self.assertGreater(max(frame["wave"]), .2)
        for frequency, key in ((250, "low_mids"), (900, "mid"), (6200, "high")):
            analyzer = VisualAudioAnalyzer(RATE, 1)
            for i in range(10):
                frame = analyzer.read(pcm(frequency, phase=i * CHUNK * frequency / RATE * 2 * np.pi))
            self.assertGreater(frame[key], frame["sub"] + .25)
        self.assertGreater(frame["centroid"], .75)
        self.assertEqual(len(frame["bins"]), 48)

    def test_multichannel_capture_keeps_center_and_surround_audio(self):
        analyzer = VisualAudioAnalyzer(RATE, 6)
        for i in range(10):
            phase = i * CHUNK * 250 / RATE * 2 * np.pi
            surround = np.zeros((CHUNK, 6), dtype="<i2")
            surround[:, 2] = 20000 * np.sin(2 * np.pi * 250 * TIME + phase)
            frame = analyzer.read(surround.tobytes())
        self.assertFalse(frame["silent"])
        self.assertGreater(frame["low_mids"], .55)
        self.assertEqual(frame["width"], 0)

    def test_onsets_follow_measured_kicks_and_stop_when_signal_stops(self):
        analyzer = VisualAudioAnalyzer(RATE, 1)
        count = 0
        previous = 0
        for i in range(91):
            raw = pcm(78) if i % 15 in (0, 1, 2) else pcm()
            frame = analyzer.read(raw)
            if frame["beat"] > .4 >= previous:
                count += 1
            previous = frame["beat"]
        self.assertGreaterEqual(count, 5)
        self.assertLessEqual(count, 8)
        self.assertGreater(frame["rhythm"], .75)
        self.assertGreater(frame["tempo"], .2)
        for _ in range(10):
            frame = analyzer.read(pcm())
        self.assertEqual(frame, silence_frame())

    def test_steady_tone_loudness_compensation_and_no_synthetic_beat(self):
        stable = []
        for gain in (.025, .7):
            analyzer = VisualAudioAnalyzer(RATE, 1)
            for i in range(160):
                frame = analyzer.read(pcm(120, gain=gain, phase=i * CHUNK * 120 / RATE * 2 * np.pi))
            stable.append(frame["rms"])
            self.assertLess(frame["beat"], .01)
        self.assertAlmostEqual(*stable, delta=.22)


class MusicalStructureTests(unittest.TestCase):
    def test_beats_prefer_strong_accents_and_decay_without_inventing_hits(self):
        tracker = BeatTracker()
        for beat in range(8):
            tracker.observe(beat * .50, .91)
            tracker.observe(beat * .50 + .19, .30)
        self.assertAlmostEqual(tracker.period, .50, delta=.035)
        tempo, confidence, phase = tracker.read(3.75)
        self.assertGreater(tempo, .35)
        self.assertGreater(confidence, .80)
        self.assertAlmostEqual(phase, .50, delta=.12)
        self.assertEqual(tracker.read(7.1)[1], 0)
        self.assertLessEqual(tracker.last_pulse, 3.69)

    def test_lift_climax_and_release_are_relative_to_recent_audio(self):
        structure = MusicalStructure()
        history = [
            structure.read(i / 30, -33 if i < 150 else -33 + (i - 150) * .19 if i < 220 else -19,
                           .32 if i < 170 else .63, 0 if i < 170 else .72)
            for i in range(370)
        ]
        self.assertLess(max(build for build, _, _ in history[:145]), .06)
        self.assertGreater(max(build for build, _, _ in history[150:240]), .58)
        self.assertGreater(max(peak for _, peak, _ in history[220:]), .72)
        for i in range(370, 435):
            _, _, release = structure.read(i / 30, None)
        self.assertGreater(release, .92)

    def test_recurrence_requires_a_varying_acoustic_phrase(self):
        tracker = PhraseRecurrence()
        phrase = [
            (.12, .70, .37), (.84, .31, .70), (.65, .15, .24), (.46, .52, .83),
            (.21, .84, .70), (.72, .51, .52), (.56, .31, .83), (.41, .69, .28),
        ]
        levels = []
        for i, block in enumerate(phrase + [(.22,.27,.31)] * 16 + phrase * 2):
            for j in range(15):
                level = tracker.read(i * .5 + j / 30, block)
            levels.append(level)
        self.assertLess(max(levels[:24]), .03)
        self.assertGreater(max(levels[-11:]), .68)

    def test_visual_cues_reuse_only_fresh_unmuted_scene_detections(self):
        graph = AudioSceneGraph()
        groups = [
            SoundDetection("singing", "Voice", "Singing", "music", "music", .94, "test"),
            SoundDetection("rain", "Weather", "Rain", "nature", "rain", .87, "test"),
            SoundDetection("speech", "Sensitive label", "Speech", "human", "voice", .95, "test"),
        ]
        frame = ClassificationFrame(groups, "test backend", 0.1, 1200., [.3]*16, {})
        for i in range(4):
            graph.observe_audio(frame, now=20.+i*.5)
        cues = graph.visual_cues(22.)
        self.assertEqual(set(cues), {"vocal", "air", "water", "grit"})
        self.assertGreater(cues["vocal"], .6)
        self.assertGreater(cues["water"], .6)
        graph.memory.mute_group("rain", True)
        self.assertEqual(graph.visual_cues(22.)["water"], 0.)
        self.assertEqual(graph.visual_cues(55.)["vocal"], 0.)

    def test_persisted_legacy_style_and_new_motion_controls(self):
        legacy = normalize_config({"visual": {"style": "pulse"}})["visual"]
        self.assertEqual(legacy["style"], "pulse")
        self.assertEqual(legacy["motion"], "system")
        self.assertEqual(legacy["mixStyle"], "auto")
        advanced = normalize_config({
            "visual": {"style": "prism", "mixStyle": "bio", "mix": 3, "motion": "reduced", "fps": 1},
            "overlay": {"style": "stardust"},
        })
        self.assertEqual(advanced["visual"]["mixStyle"], "bio")
        self.assertEqual(advanced["visual"]["mix"], .75)
        self.assertEqual(advanced["visual"]["fps"], 15)
        self.assertEqual(advanced["overlay"]["style"], "stardust")


class OverlaySettingsTests(unittest.TestCase):
    def test_atomic_round_trip_and_safe_defaults(self):
        config = normalize_config({
            "visual": {"style": "aurora", "size": 90, "opacity": float("nan")},
            "overlay": {"enabled": True, "fps": 7, "width": 0, "hideDelay": 10},
            "presets": {"Quiet": {"style": "nebula", "effects": {"bloom": False}}},
            "themes": {"Broadcast": {"mode": "minimal", "musicDevice": "2"}},
        })
        with TemporaryDirectory() as directory:
            path = Path(directory) / "visualizer.json"
            write_config(path, config)
            self.assertEqual(read_config(path), config)
            self.assertEqual(list(path.parent.iterdir()), [path])
        self.assertEqual(config["visual"]["size"], 2.2)
        self.assertEqual(config["visual"]["opacity"], 1)
        self.assertEqual(config["overlay"]["fps"], 15)
        self.assertEqual(config["themes"]["Broadcast"]["musicDevice"], "")
        self.assertFalse(config["presets"]["Quiet"]["effects"]["bloom"])

    def test_only_public_catalog_metadata_and_safe_artwork(self):
        payload = {
            "title": "Track (Acoustic Version)", "artist": "Artist", "source": "Shazam",
            "cover": "https://images.shazam.com/cover.jpg?token=private",
            "origin": {"url": "https://private.example", "title": "Private window"},
            "api_key": "secret", "path": "C:\\private\\music",
        }
        self.assertEqual(public_track(payload, True), {
            "title": "Track", "artist": "Artist", "version": "Acoustic Version",
            "cover": "https://images.shazam.com/cover.jpg", "genre": "",
        })
        self.assertEqual(public_track(payload | {"title": "Track [Acoustic]"}, False)["version"], "Acoustic")
        self.assertIsNone(public_track(payload | {"source": "Media (Browser)"}, True))
        self.assertIsNone(public_track(payload | {"title": "https://private.example"}, True))
        self.assertIsNone(public_track(payload | {"title": "C:\\private\\music"}, True))
        self.assertIsNotNone(public_track(payload | {"source": "Local cache", "catalog_verified": True}, False))


class PresentationTests(unittest.TestCase):
    def test_modes_typography_and_anchors_roundtrip(self):
        for mode in MODES:
            config = normalize_config({"overlay": {"mode": mode, "anchor": "top-left", "font": "editorial",
                "safe": 24, "opacity": .47, "placements": {"orb": {"y": -28, "x": 111}}}})
            result = config["overlay"]
            self.assertEqual(result["mode"], mode)
            self.assertEqual(result["safe"], 18)
            self.assertEqual(result["placements"]["orb"], {"x": 100, "y": -28})
            self.assertEqual(result, normalize_config(config)["overlay"])
        self.assertGreaterEqual(len(MODES), 16)

    def test_confidence_gate_does_not_turn_generic_sound_into_an_instrument(self):
        result = instrument_confidence([("Music", .98), ("Snare drum", .29), ("Piano", .77),
                                         ("Keyboard (musical)", .92), ("Electric guitar", .64)])
        self.assertGreater(result["piano"], .75)
        self.assertGreater(result["guitar"], .50)
        self.assertEqual(result["hat"], 0)
        self.assertEqual(result["snare"], 0)

    def test_lrc_only_accompanies_matching_catalog_track(self):
        lyrics = parse_lrc("[ti:Song]\n[ar:Artist]\n[offset:250]\n[00:01.10][00:03.2]First line")
        self.assertEqual(lyrics["lines"], [[1.35, "First line"], [3.45, "First line"]])
        entry = {"title": "Song", "artist": "Artist", "source": "Shazam", "offset": 4.0}
        config = normalize_config({"overlay": {"enabled": True, "mode": "lyrics"}, "lyrics": lyrics})
        self.assertEqual(public_overlay(config, entry, False, True)["lyrics"], lyrics["lines"])
        self.assertNotIn("lyrics", public_overlay(config, entry | {"artist": "Someone else"}, False, True))
        self.assertNotIn("lyrics", public_overlay(config, entry, False, True, "vertical"))
        self.assertEqual(clock_position(SimpleNamespace(_visual_clock_anchor=6), entry, now=8),
                         {"at": 6.0, "playing": True})
        self.assertIsNone(clock_position(SimpleNamespace(), entry | {"offset": None}))

    def test_presentation_settings_preserve_vj_preferences(self):
        config = normalize_config({
            "visual": {
                "vj": "favorites", "favorites": ["plasma", "fake", "prism"],
                "particle": "magnetic", "calm": True, "noFlash": True,
                "engine": "hybrid", "milkdropPreset": "solar_flare", "profile": "cinematic",
            },
            "overlay": {"font": "geometric"},
        })
        self.assertEqual(config["visual"]["favorites"], ["plasma", "prism"])
        self.assertEqual(config["visual"]["particle"], "magnetic")
        self.assertTrue(config["visual"]["calm"])
        self.assertTrue(config["visual"]["noFlash"])
        self.assertEqual(config["visual"]["engine"], "hybrid")
        self.assertEqual(config["visual"]["milkdropPreset"], "solar_flare")
        self.assertEqual(config["overlay"]["font"], "geometric")


class OverlaySocketTests(unittest.IsolatedAsyncioTestCase):
    async def test_shared_audio_is_filtered_by_source_and_reconfigures_live(self):
        local = f"127.0.0.1:{PORT}"
        outbound = asyncio.Queue()
        disconnected = asyncio.Event()

        async def receive():
            await disconnected.wait()
            return {"type": "websocket.disconnect"}

        async def accepted():
            pass

        ws = SimpleNamespace(
            headers=Headers({"host": local, "origin": f"http://{local}"}),
            query_params={"overlay": "1"}, accept=accepted, receive=receive, send_json=outbound.put,
        )
        config = normalize_config({
            "overlay": {"enabled": True, "musicOnly": True, "musicDevice": "7", "musicDeviceName": "Music out"},
        })
        isolated = ("7", "Music out", True)
        other = ("8", "Mix", False)
        state = SimpleNamespace(
            visual_config=config, visual_source=other, visual_prior_track=None,
            current={"title": "New track", "source": "Shazam", "origin": {"title": "Private Window"}},
            playback_state="playing", viz_clients=set(),
        )
        with patch.object(app, "state", state):
            task = asyncio.create_task(websocket_viz_endpoint(ws))
            try:
                first = (await asyncio.wait_for(outbound.get(), 1))["overlay"]
                self.assertIsNone(first["track"])
                self.assertFalse(first["live"])
                self.assertNotIn("musicDeviceName", first["theme"])
                queue = next(iter(state.viz_clients))
                state.visual_source = isolated
                await queue.put((silence_frame(), other))
                second = await asyncio.wait_for(outbound.get(), 1)
                self.assertTrue(second["overlay"]["live"])
                self.assertEqual(second["overlay"]["track"]["title"], "New track")
                self.assertNotIn("audio", second)
                await queue.put((silence_frame(), isolated))
                self.assertTrue((await asyncio.wait_for(outbound.get(), 1))["audio"]["silent"])
                state.visual_config = normalize_config({})
                third = (await asyncio.wait_for(outbound.get(), 1))["overlay"]
                self.assertFalse(third["enabled"])
                self.assertIsNone(third["track"])
            finally:
                disconnected.set()
                await asyncio.wait_for(task, 1)
        self.assertEqual(state.viz_clients, set())

    async def test_ws_viz_delivers_initial_visual_state_before_first_frame(self):
        from visual_state import VisualStateEngine

        local = f"127.0.0.1:{PORT}"
        outbound = asyncio.Queue()
        disconnected = asyncio.Event()

        async def receive():
            await disconnected.wait()
            return {"type": "websocket.disconnect"}

        async def accepted():
            pass

        ws = SimpleNamespace(
            headers=Headers({"host": local, "origin": f"http://{local}"}),
            query_params={}, accept=accepted, receive=receive, send_json=outbound.put,
        )
        config = normalize_config({"visual": {"style": "aurora"}})
        engine = VisualStateEngine(config["visual"])
        engine.observe_audio("default", {"silent": False, "rms": 0.72, "beat": 0.8, "kick": 0.7, "peak": 0.65}, now=10.0)
        state = SimpleNamespace(
            visual_config=config, visual_source=("default", "Mix", True), visual_prior_track=None,
            visual_state=engine, current=None, playback_state="playing", viz_clients=set(),
        )
        with patch.object(app, "state", state):
            task = asyncio.create_task(websocket_viz_endpoint(ws))
            try:
                first = await asyncio.wait_for(outbound.get(), 1)
                self.assertIn("visual_state", first)
                self.assertEqual(first["visual_state"]["activeStyle"], "aurora")
                self.assertTrue(first["visual_state"]["phaseAccum"] > 0)
            finally:
                disconnected.set()
                await asyncio.wait_for(task, 1)

    async def test_ws_viz_theme_query_param_binds_saved_theme(self):
        local = f"127.0.0.1:{PORT}"
        outbound = asyncio.Queue()
        disconnected = asyncio.Event()

        async def receive():
            await disconnected.wait()
            return {"type": "websocket.disconnect"}

        async def accepted():
            pass

        ws = SimpleNamespace(
            headers=Headers({"host": local, "origin": f"http://{local}"}),
            query_params={"overlay": "1", "theme": "Игра"}, accept=accepted, receive=receive, send_json=outbound.put,
        )
        config = normalize_config({
            "overlay": {"enabled": True, "mode": "now", "style": "aurora", "appearanceMode": "custom"},
            "themes": {"Игра": {"mode": "compact", "style": "plasma", "appearanceMode": "custom", "anchor": "top-right"}},
        })
        state = SimpleNamespace(
            visual_config=config, visual_source=("default", "Mix", True), visual_prior_track=None,
            current=None, playback_state="playing", viz_clients=set(),
        )
        with patch.object(app, "state", state):
            task = asyncio.create_task(websocket_viz_endpoint(ws))
            try:
                first = (await asyncio.wait_for(outbound.get(), 1))["overlay"]
                self.assertEqual(first["themeName"], "Игра")
                self.assertEqual(first["theme"]["mode"], "compact")
                self.assertEqual(first["theme"]["style"], "plasma")
                self.assertEqual(first["theme"]["anchor"], "top-right")
                self.assertTrue(first["enabled"])
            finally:
                disconnected.set()
                await asyncio.wait_for(task, 1)


class WidgetAndUnifiedStateTests(unittest.TestCase):
    def test_widget_geometry_snapping_monitor_restore_and_disconnect_recovery(self):
        from desktop_window import clamp_window_rect, widget_target_size

        mon_primary = (0, 0, 1920, 1040)
        mon_right = (1920, 0, 3840, 1040)
        monitors = [mon_primary, mon_right]
        self.assertEqual(widget_target_size("orb", compact=False), (260, 260))
        self.assertEqual(widget_target_size("orb", compact=True), (180, 180))
        self.assertEqual(widget_target_size("track", compact=False), (420, 200))
        self.assertEqual(widget_target_size("track", compact=True), (320, 156))

        # Near bottom-right corner on secondary monitor snaps cleanly to corner with 12px margin
        x, y, w, h, mon = clamp_window_rect(3565, 768, 260, 260, monitors, saved_monitor=mon_right, snap=True)
        self.assertEqual(mon, list(mon_right))
        self.assertEqual((w, h), (260, 260))
        self.assertEqual((x, y), (3840 - 260 - 12, 1040 - 260 - 12))

        # When secondary monitor is disconnected, geometry recovers onto the primary monitor's visible work area
        x2, y2, w2, h2, mon2 = clamp_window_rect(x, y, 260, 260, [mon_primary], saved_monitor=mon_right, snap=True)
        self.assertEqual(mon2, list(mon_primary))
        self.assertGreaterEqual(x2, 0)
        self.assertLessEqual(x2 + w2, 1920)
        self.assertGreaterEqual(y2, 0)
        self.assertLessEqual(y2 + h2, 1040)

    def test_widget_settings_are_decoupled_from_obs_overlay_and_support_sync_mode(self):
        config = normalize_config({
            "overlay": {
                "enabled": True, "appearanceMode": "sync", "anchor": "top-left",
                "x": 20, "y": 25, "style": "obsidian", "palette": "ember",
            },
            "widget": {
                "variant": "orb", "pinned": True, "clickThrough": True,
                "compact": True, "x": 1600, "y": 700, "monitor": [0, 0, 1920, 1040],
            },
        })
        self.assertEqual(config["overlay"]["appearanceMode"], "sync")
        self.assertEqual(config["widget"]["variant"], "orb")
        self.assertTrue(config["widget"]["pinned"])
        self.assertTrue(config["widget"]["clickThrough"])

        obs_payload = public_overlay(config, None, False, True)
        widget_payload = public_overlay(config, None, False, True, mode="floating")
        self.assertEqual(obs_payload["theme"]["anchor"], "top-left")
        self.assertEqual(obs_payload["theme"]["x"], 20)
        # In sync mode, OBS inherits Main Sphere style and palette cleanly
        self.assertEqual(obs_payload["theme"]["style"], "inherit")
        self.assertEqual(obs_payload["theme"]["palette"], "inherit")
        # Widget surface uses its own clean centered compact theme, never inheriting OBS layout coordinates
        self.assertEqual(widget_payload["theme"]["anchor"], "center")
        self.assertEqual(widget_payload["theme"]["x"], 50)
        self.assertEqual(widget_payload["theme"]["y"], 50)
        self.assertEqual(widget_payload["theme"]["mode"], "desktop")
        self.assertFalse(widget_payload["theme"]["showTitle"])
        self.assertFalse(widget_payload["theme"]["showArtist"])
        self.assertEqual(widget_payload["widget"]["variant"], "orb")
        self.assertTrue(widget_payload["widget"]["clickThrough"])

    def test_visual_state_engine_shares_single_source_state_and_handles_drop_and_confidence_gate(self):
        from visual_state import VisualStateEngine

        engine = VisualStateEngine({"style": "aurora", "mixStyle": "auto", "colorVariation": 1.2})
        t = 10.0
        # Build up
        for _ in range(12):
            engine.observe_audio("src1", {
                "silent": False, "rms": 0.45, "build": 0.72, "peak": 0.48, "kick": 0.25, "beat": 0.30, "onset": 0.25,
                "scene": {"guitar": 0.18, "piano": 0.15},
            }, now=t)
            t += 0.05
        snap_before = engine.snapshot("src1", now=t)
        self.assertEqual(snap_before["activeStyle"], "aurora")
        # Weak instrument confidence (< 0.25) must not take lead
        self.assertNotIn(snap_before["leadEffect"], ("guitar", "piano"))

        # Drop!
        t += 0.05
        drop_snap = engine.observe_audio("src1", {
            "silent": False, "rms": 0.88, "build": 0.20, "peak": 0.90, "kick": 0.92, "beat": 0.88, "onset": 0.85,
            "beatPhase": 0.04, "chroma": 0.62,
        }, now=t)
        self.assertEqual(drop_snap["paletteStep"], 1)
        self.assertEqual(drop_snap["fastAccentKind"], "drop")
        self.assertEqual(drop_snap["leadEffect"], "drop")

        # Second window connecting mid-song gets exact same style, hue phase, and palette step
        second_window_snap = engine.snapshot("src1", now=t)
        self.assertEqual(second_window_snap["activeStyle"], drop_snap["activeStyle"])
        self.assertEqual(second_window_snap["phaseAccum"], drop_snap["phaseAccum"])
        self.assertEqual(second_window_snap["hue"], drop_snap["hue"])
        self.assertEqual(second_window_snap["paletteStep"], drop_snap["paletteStep"])

    def test_glitch_burst_requires_multiple_micro_attacks_while_single_click_stays_zero(self):
        rate = 48000
        hop = 1440  # 30ms
        analyzer = VisualAudioAnalyzer(rate, 2)
        rng = np.random.default_rng(42)

        def make_chunk(click=False, base_amp=0.04):
            t = np.arange(hop, dtype=np.float32) / rate
            sig = base_amp * np.sin(2 * np.pi * 220 * t)
            if click:
                noise = rng.standard_normal(hop).astype(np.float32)
                env = np.exp(-np.arange(hop, dtype=np.float32) / 90.0)
                sig = sig + 0.85 * noise * env
            stereo = np.stack([sig, sig], axis=1)
            return np.clip(stereo * 32767.0, -32768, 32767).astype("<i2").tobytes()

        # Warm up steady tone
        ts = 0.0
        for _ in range(10):
            ts += 0.03
            analyzer.read(make_chunk(False), timestamp=ts)

        # Single isolated click -> glitch must stay 0.0
        ts += 0.03
        single = analyzer.read(make_chunk(True), timestamp=ts)
        self.assertEqual(single["glitch"], 0.0)

        # Cool down past 0.45s
        for _ in range(18):
            ts += 0.03
            analyzer.read(make_chunk(False), timestamp=ts)

        # Rapid stutter burst: 4 distinct micro-attacks spaced 60ms apart inside 0.30s
        peak_glitch = 0.0
        for idx in range(8):
            ts += 0.03
            frame = analyzer.read(make_chunk(click=(idx % 2 == 0)), timestamp=ts)
            peak_glitch = max(peak_glitch, frame["glitch"])
        self.assertGreaterEqual(peak_glitch, 0.40)

    def test_impulse_settings_round_trip_and_widget_resize_support(self):
        from desktop_window import RESIZE_EDGE_HT
        from widget_host import RESIZE_HT_CODES

        # All 8 resize edges map cleanly to valid Win32 HT* resize codes
        self.assertEqual(set(RESIZE_EDGE_HT.keys()), {"n", "s", "e", "w", "nw", "ne", "sw", "se"})
        self.assertEqual(set(RESIZE_EDGE_HT.values()), set(RESIZE_HT_CODES))

        # Impulse toggles & sliders + stretched widget dimensions normalize and clamp safely
        config = normalize_config({
            "visual": {
                "impulseStrength": 1.65,
                "impulseReach": 1.4,
                "impulseSpeed": 0.7,
                "effects": {
                    "impulses": False,
                    "waves": True,
                    "snareRings": False,
                    "echoRings": False,
                    "hatShimmer": False,
                    "glitchContour": False,
                    "vocalRibbons": False,
                    "instrumentWaves": False,
                },
            },
            "widget": {
                "width": 640, "height": 520, "background": "custom", "bgColor": "#101828", "bgOpacity": 0.65,
                "showBorder": False, "trackCardBg": False,
                "placements": {"orb": {"x": 10, "y": -5}, "track": {"x": -4, "y": 8}},
            },
            "overlay": {
                "editorGrid": False, "editorGridSize": 10, "editorGuides": True,
                "editorSafeGuide": False, "editorSnap": True, "editorLabels": False,
            },
        })
        v = config["visual"]
        self.assertEqual(v["impulseStrength"], 1.65)
        self.assertEqual(v["impulseReach"], 1.4)
        self.assertEqual(v["impulseSpeed"], 0.7)
        for key in ("impulses", "snareRings", "echoRings", "hatShimmer", "glitchContour", "vocalRibbons", "instrumentWaves"):
            self.assertFalse(v["effects"][key], f"expected {key} to persist as False")
        self.assertEqual(config["widget"]["width"], 640)
        self.assertEqual(config["widget"]["height"], 520)
        self.assertEqual(config["widget"]["background"], "custom")
        self.assertEqual(config["widget"]["bgColor"], "#101828")
        self.assertEqual(config["widget"]["bgOpacity"], 0.65)
        self.assertFalse(config["widget"]["showBorder"])
        self.assertFalse(config["widget"]["trackCardBg"])
        self.assertEqual(config["widget"]["placements"]["orb"], {"x": 10, "y": -5})
        self.assertFalse(config["overlay"]["editorGrid"])
        self.assertEqual(config["overlay"]["editorGridSize"], 10)
        self.assertFalse(config["overlay"]["editorSafeGuide"])
        self.assertFalse(config["overlay"]["editorLabels"])
        pub_float = public_overlay(config, None, False, True, mode="floating")
        w_pub = pub_float["widget"]
        self.assertEqual(w_pub["background"], "custom")
        self.assertEqual(w_pub["bgColor"], "#101828")
        self.assertEqual(w_pub["bgOpacity"], 0.65)
        self.assertFalse(w_pub["showBorder"])
        self.assertFalse(w_pub["trackCardBg"])
        self.assertEqual(pub_float["theme"]["placements"]["orb"], {"x": 10, "y": -5})
        self.assertEqual(pub_float["theme"]["editorGridSize"], 10)

        clamped = normalize_config({"widget": {"width": 50, "height": 9999}, "visual": {"impulseReach": 99}})
        self.assertEqual(clamped["widget"]["width"], 140)
        self.assertEqual(clamped["widget"]["height"], 1280)
        self.assertEqual(clamped["visual"]["impulseReach"], 1.8)

    def test_close_all_and_parent_pid_watchdog(self):
        from desktop_window import DesktopWindows
        from widget_host import WAIT_OBJECT_0, WAIT_TIMEOUT, is_parent_process_exited

        # Parent-PID watchdog helper distinguishes alive vs exited server process
        alive_k32 = SimpleNamespace(WaitForSingleObject=lambda _h, _t: WAIT_TIMEOUT)
        dead_k32 = SimpleNamespace(WaitForSingleObject=lambda _h, _t: WAIT_OBJECT_0)
        self.assertFalse(is_parent_process_exited(123, alive_k32))
        self.assertTrue(is_parent_process_exited(123, dead_k32))

        # close_all sends WM_CLOSE to tracked windows, terminates hung subprocesses, and clears state
        posted = []
        terminated = []

        class FakeProc:
            def __init__(self, hung=False):
                self.hung = hung

            def poll(self):
                return None

            def wait(self, timeout=0):
                if self.hung:
                    raise TimeoutError("still running")
                return 0

            def terminate(self):
                terminated.append(True)

        fake_api = SimpleNamespace(
            IsWindow=lambda hwnd: True,
            PostMessageW=lambda hwnd, msg, wp, lp: posted.append((hwnd, msg)) or 1,
        )
        mgr = DesktopWindows(Path("."), "127.0.0.1", 8000)
        mgr.widget_ticket = "t1"
        mgr.windows = {
            "t1": {"hwnd": 1001, "proc": FakeProc(hung=True), "host": "webview2"},
            "t2": {"hwnd": 1002, "proc": None, "host": "edge"},
        }
        with patch.object(DesktopWindows, "win32", staticmethod(lambda: fake_api)):
            closed = mgr.close_all(timeout=0.05)
        self.assertEqual(closed, 2)
        self.assertEqual(posted, [(1001, 0x0010), (1002, 0x0010)])
        self.assertEqual(terminated, [True])
        self.assertEqual(mgr.windows, {})
        self.assertIsNone(mgr.widget_ticket)

    def test_item_scales_normalization_clamping_and_widget_vs_overlay_isolation(self):
        config = normalize_config({
            "overlay": {
                "placements": {"orb": {"x": 12, "y": -8}},
                "itemScales": {"orb": 1.45, "track": 0.1, "lyrics": 9.9, "unknown": 1.8},
            },
            "widget": {
                "placements": {"orb": {"x": -4, "y": 6}},
                "itemScales": {"orb": 0.75, "track": 1.25},
            },
        })
        self.assertEqual(config["overlay"]["placements"]["orb"], {"x": 12, "y": -8})
        self.assertEqual(config["overlay"]["itemScales"]["orb"], 1.45)
        self.assertEqual(config["overlay"]["itemScales"]["track"], 0.2)
        self.assertEqual(config["overlay"]["itemScales"]["lyrics"], 5.0)
        self.assertNotIn("unknown", config["overlay"]["itemScales"])
        self.assertEqual(config["widget"]["itemScales"]["orb"], 0.75)
        self.assertEqual(config["widget"]["itemScales"]["track"], 1.25)

        pub_obs = public_overlay(config, None, False, True, mode="overlay")
        pub_widget = public_overlay(config, None, False, True, mode="floating")
        self.assertEqual(pub_obs["theme"]["itemScales"]["orb"], 1.45)
        self.assertEqual(pub_widget["theme"]["itemScales"]["orb"], 0.75)
        self.assertEqual(pub_widget["theme"]["itemScales"]["track"], 1.25)

    def test_source_status_reasons_and_widget_exempt_from_obs_music_only(self):
        from visual_settings import source_status

        devs = [
            {"id": "1", "name": "Speakers", "kind": "loopback"},
            {"id": "2", "name": "Headphones", "kind": "loopback"},
        ]
        self.assertEqual(
            source_status({"musicOnly": True, "musicDevice": "", "musicDeviceName": ""}, ("1", "Speakers", True)),
            (False, "device_not_selected"),
        )
        self.assertEqual(
            source_status(
                {"musicOnly": True, "musicDevice": "99", "musicDeviceName": "Old DAC"},
                ("1", "Speakers", True),
                available_devices=devs,
            ),
            (False, "device_unavailable"),
        )
        self.assertEqual(
            source_status(
                {"musicOnly": True, "musicDevice": "2", "musicDeviceName": "Headphones"},
                ("1", "Speakers", True),
                available_devices=devs,
            ),
            (False, "other_device"),
        )
        self.assertEqual(
            source_status(
                {"musicOnly": True, "musicDevice": "1", "musicDeviceName": "Speakers"},
                ("1", "Speakers", True),
                available_devices=devs,
            ),
            (True, ""),
        )

        cfg = normalize_config({"overlay": {"enabled": True, "musicOnly": True, "musicDevice": ""}})
        pub_obs = public_overlay(cfg, None, False, False, mode="overlay", live_reason="device_not_selected")
        self.assertFalse(pub_obs["live"])
        self.assertEqual(pub_obs["liveReason"], "device_not_selected")
        # Widget surfaces are never blocked by OBS musicOnly filter
        pub_widget = public_overlay(cfg, None, False, False, mode="floating", live_reason="device_not_selected")
        self.assertTrue(pub_widget["live"])
        self.assertEqual(pub_widget["liveReason"], "")

    def test_item_boxes_and_text_layout_settings_for_overlay_and_widget(self):
        cfg = normalize_config({
            "overlay": {
                "itemBoxes": {"track": {"w": 48.5, "h": 22}, "lyrics": {"w": 3, "h": 150}},
                "titleScale": 1.35,
                "artistScale": 0.85,
                "lineHeight": 1.5,
                "fontWeight": 800,
                "textAlign": "right",
                "textValign": "end",
                "textWrap": "marquee",
                "textMaxLines": 2,
                "textTransform": "uppercase",
                "trackLayout": "column",
                "textPadding": 12,
            },
            "widget": {
                "variant": "track",
                "itemBoxes": {"track": {"w": 64, "h": 30}},
                "textStyle": {
                    "textScale": 1.25,
                    "titleScale": 1.15,
                    "textAlign": "center",
                    "textWrap": "wrap",
                    "fontWeight": 600,
                    "trackLayout": "row-reverse",
                    "showCover": True,
                },
            },
        })
        ov = cfg["overlay"]
        self.assertEqual(ov["itemBoxes"]["track"], {"w": 48.5, "h": 22.0})
        self.assertEqual(ov["itemBoxes"]["lyrics"], {"w": 0, "h": 100.0})
        self.assertEqual(ov["titleScale"], 1.35)
        self.assertEqual(ov["artistScale"], 0.85)
        self.assertEqual(ov["lineHeight"], 1.5)
        self.assertEqual(ov["fontWeight"], 800)
        self.assertEqual(ov["textAlign"], "right")
        self.assertEqual(ov["textValign"], "end")
        self.assertEqual(ov["textWrap"], "marquee")
        self.assertTrue(ov["marquee"])
        self.assertEqual(ov["textMaxLines"], 2)
        self.assertEqual(ov["textTransform"], "uppercase")
        self.assertEqual(ov["trackLayout"], "column")
        self.assertEqual(ov["textPadding"], 12)

        # Widget keeps its own independent box & textStyle overrides without affecting OBS
        pub_obs = public_overlay(cfg, None, False, True, mode="overlay")
        pub_w = public_overlay(cfg, None, False, True, mode="floating")
        self.assertEqual(pub_obs["theme"]["itemBoxes"]["track"], {"w": 48.5, "h": 22.0})
        self.assertEqual(pub_obs["theme"]["textAlign"], "right")
        self.assertEqual(pub_w["theme"]["itemBoxes"]["track"], {"w": 64.0, "h": 30.0})
        self.assertEqual(pub_w["theme"]["textScale"], 1.25)
        self.assertEqual(pub_w["theme"]["textAlign"], "center")
        self.assertEqual(pub_w["theme"]["textWrap"], "wrap")
        self.assertEqual(pub_w["theme"]["trackLayout"], "row-reverse")
        self.assertTrue(pub_w["theme"]["showCover"])

    def test_appearance_sync_preserves_custom_style_and_album_cover_is_ephemeral(self):
        # 1. Switching Custom -> Sync -> Custom preserves saved Aurora style & Synth palette
        cfg_sync = normalize_config({
            "overlay": {
                "enabled": True,
                "appearanceMode": "sync",
                "style": "aurora",
                "palette": "synth",
                "mode": "album",
                "showCover": False,
                "textWrap": "wrap",
                "marquee": True,
            },
        })
        self.assertEqual(cfg_sync["overlay"]["style"], "aurora")
        self.assertEqual(cfg_sync["overlay"]["palette"], "synth")
        self.assertEqual(cfg_sync["overlay"]["textWrap"], "wrap")
        self.assertFalse(cfg_sync["overlay"]["marquee"])
        self.assertFalse(cfg_sync["overlay"]["showCover"])

        sample_entry = {
            "kind": "music",
            "title": "Midnight City",
            "artist": "M83",
            "source": "Shazam",
            "cover": "https://is1-ssl.mzstatic.com/image/thumb/Music/cover.jpg",
        }
        pub_sync = public_overlay(cfg_sync, sample_entry, True, True)
        self.assertEqual(pub_sync["theme"]["style"], "inherit")
        self.assertEqual(pub_sync["theme"]["palette"], "inherit")
        # Album mode shows cover ephemerally without mutating showCover
        self.assertEqual(pub_sync["track"]["cover"], sample_entry["cover"])

        # Returning to custom mode restores Aurora & Synth; returning to 'now' hides cover again
        cfg_custom = normalize_config({"overlay": cfg_sync["overlay"] | {"appearanceMode": "custom", "mode": "now"}})
        pub_custom = public_overlay(cfg_custom, sample_entry, True, True)
        self.assertEqual(pub_custom["theme"]["style"], "aurora")
        self.assertEqual(pub_custom["theme"]["palette"], "synth")
        self.assertEqual(pub_custom["track"]["cover"], "")
        self.assertFalse(cfg_custom["overlay"]["showCover"])

        # Legacy marquee-only input without textWrap still maps cleanly to textWrap="marquee"
        cfg_legacy_mq = normalize_config({"overlay": {"marquee": True}})
        self.assertEqual(cfg_legacy_mq["overlay"]["textWrap"], "marquee")
        self.assertTrue(cfg_legacy_mq["overlay"]["marquee"])

    def test_effect_layers_random_seed_locked_items_and_visual_state_sync(self):
        from visual_state import VisualStateEngine

        cfg = normalize_config({
            "visual": {
                "randomSeed": 424242,
                "effectLayers": {
                    "sparks": {
                        "enabled": True, "shape": "diamond", "size": 1.6, "colorMode": "custom", "color": "#ff5588",
                        "direction": "orbit", "speed": 1.8, "spread": 1.4, "source": "kick", "threshold": 0.35,
                        "gain": 1.5, "decay": 0.8, "maxParticles": 9999, "spawnChance": 0.9, "priority": 1,
                    },
                    "waves": {"enabled": False, "source": "bass", "opacity": 0.65},
                },
            },
            "overlay": {"lockedItems": ["orb", "track", "bogus"]},
            "widget": {"lockedItems": ["track", "invalid"]},
        })
        v = cfg["visual"]
        self.assertEqual(v["randomSeed"], 424242)
        sparks = v["effectLayers"]["sparks"]
        self.assertEqual(sparks["shape"], "diamond")
        self.assertEqual(sparks["colorMode"], "custom")
        self.assertEqual(sparks["color"], "#ff5588")
        self.assertEqual(sparks["direction"], "orbit")
        self.assertEqual(sparks["source"], "kick")
        self.assertEqual(sparks["maxParticles"], 400)
        self.assertFalse(v["effectLayers"]["waves"]["enabled"])
        self.assertEqual(v["effectLayers"]["waves"]["source"], "bass")
        self.assertEqual(set(v["effectLayers"].keys()), {"sparks", "dust", "waves", "trails", "orbit", "burst"})
        self.assertEqual(cfg["overlay"]["lockedItems"], ["orb", "track"])
        self.assertEqual(cfg["widget"]["lockedItems"], ["track"])

        # Shared randomSeed propagates across VisualStateEngine snapshots
        engine = VisualStateEngine(v)
        snap1 = engine.snapshot("default", now=1.0)
        self.assertEqual(snap1["randomSeed"], 424242)
        engine.set_config({**v, "randomSeed": 919191}, now=2.0)
        snap2 = engine.snapshot("default", now=2.0)
        self.assertEqual(snap2["randomSeed"], 919191)

        # Clamping out-of-range seed
        clamped = normalize_config({"visual": {"randomSeed": -99}})
        self.assertGreaterEqual(clamped["visual"]["randomSeed"], 1)

    def test_per_theme_obs_binding_and_melody_obs_gate(self):
        cfg = normalize_config({
            "overlay": {"enabled": True, "mode": "now", "style": "aurora", "appearanceMode": "custom", "allowMelodyInObs": False},
            "themes": {
                "Игра": {"mode": "compact", "style": "plasma", "appearanceMode": "custom", "anchor": "top-right", "allowMelodyInObs": False},
                "Свободный": {"mode": "minimal", "style": "nebula", "appearanceMode": "custom", "allowMelodyInObs": True},
            },
        })
        melody_entry = {
            "title": "Moonlight", "artist": "Composer", "source": "Local cache",
            "catalog_verified": True, "match_kind": "composition_unknown_version",
        }
        recording_entry = {
            "title": "Moonlight", "artist": "Composer", "source": "Shazam", "match_kind": "recording",
        }

        # Bound theme overrides layout/style while respecting live OBS enabled flag
        pub_game = public_overlay(cfg, recording_entry, False, True, theme_name="Игра")
        self.assertEqual(pub_game["themeName"], "Игра")
        self.assertEqual(pub_game["theme"]["mode"], "compact")
        self.assertEqual(pub_game["theme"]["style"], "plasma")
        self.assertEqual(pub_game["theme"]["anchor"], "top-right")
        self.assertEqual(pub_game["track"]["title"], "Moonlight")

        # Unknown theme name falls back to live overlay cleanly
        pub_missing = public_overlay(cfg, recording_entry, False, True, theme_name="Несуществующая")
        self.assertEqual(pub_missing["themeName"], "")
        self.assertEqual(pub_missing["theme"]["mode"], "now")

        # composition_unknown_version is hidden in live OBS by default, shown in preview or when allowMelodyInObs=True
        pub_gated = public_overlay(cfg, melody_entry, False, True, theme_name="Игра")
        self.assertIsNone(pub_gated["track"])
        pub_preview = public_overlay(cfg, melody_entry, True, True, theme_name="Игра")
        self.assertEqual(pub_preview["track"]["title"], "Moonlight")
        self.assertEqual(pub_preview["track"]["matchKind"], "composition_unknown_version")
        pub_allowed = public_overlay(cfg, melody_entry, False, True, theme_name="Свободный")
        self.assertEqual(pub_allowed["track"]["title"], "Moonlight")
        self.assertEqual(pub_allowed["track"]["matchKind"], "composition_unknown_version")

    def test_quality_profile_propagates_to_widget_fullscreen_wallpaper_and_synced_obs(self):
        # Default overlay profile inherits from Sphere visual profile
        cfg_default = normalize_config({"visual": {"profile": "ultra", "fps": 120}, "overlay": {"enabled": True}})
        self.assertEqual(cfg_default["overlay"]["profile"], "inherit")
        pub_obs_sync = public_overlay(cfg_default, None, False, True)
        self.assertEqual(pub_obs_sync["theme"]["profile"], "ultra")

        # Even if OBS explicitly uses 'eco', desktop widget / floating / fullscreen / wallpaper MUST use Sphere profile & FPS
        cfg_split = normalize_config({
            "visual": {"profile": "cinematic", "fps": 120},
            "overlay": {"enabled": True, "profile": "eco", "fps": 30},
        })
        pub_obs_custom = public_overlay(cfg_split, None, False, True)
        self.assertEqual(pub_obs_custom["theme"]["profile"], "eco")
        self.assertEqual(pub_obs_custom["theme"]["fps"], 30)

        for surface_mode in ("desktop", "floating", "fullscreen", "wallpaper"):
            pub_surface = public_overlay(cfg_split, None, True, True, mode=surface_mode)
            self.assertEqual(pub_surface["theme"]["profile"], "cinematic", f"mode={surface_mode}")
            self.assertEqual(pub_surface["theme"]["fps"], 120, f"mode={surface_mode}")
            self.assertEqual(pub_surface["visual"]["profile"], "cinematic", f"mode={surface_mode}")

    def test_split_performance_controls_and_expanded_scale_limits(self):
        cfg = normalize_config({
            "visual": {
                "size": 2.0,
                "renderScale": 0.75,
                "dprCap": 1.5,
                "particleMaxTotal": 280,
                "particleOverloadMode": "trim",
                "particleOverloadFps": 35,
                "disablePanelPreview": True,
            },
            "overlay": {
                "enabled": True,
                "size": 3.5,
                "renderScale": 0.8,
                "textScale": 3.6,
                "titleScale": 3.8,
                "artistScale": 3.2,
                "itemScales": {"orb": 4.5, "track": 0.25},
            },
            "widget": {
                "profile": "eco",
                "fps": 30,
                "renderScale": 0.65,
                "itemScales": {"orb": 4.2, "track": 0.2},
                "textStyle": {"textScale": 3.5, "titleScale": 3.9, "artistScale": 0.45, "textAlign": "center"},
            },
        })
        self.assertEqual(cfg["visual"]["size"], 2.0)
        self.assertEqual(cfg["visual"]["renderScale"], 0.75)
        self.assertEqual(cfg["visual"]["dprCap"], 1.5)
        self.assertEqual(cfg["visual"]["particleMaxTotal"], 280)
        self.assertEqual(cfg["visual"]["particleOverloadMode"], "trim")
        self.assertEqual(cfg["visual"]["particleOverloadFps"], 35)
        self.assertTrue(cfg["visual"]["disablePanelPreview"])

        self.assertEqual(cfg["overlay"]["size"], 3.5)
        self.assertEqual(cfg["overlay"]["renderScale"], 0.8)
        self.assertEqual(cfg["overlay"]["textScale"], 3.6)
        self.assertEqual(cfg["overlay"]["titleScale"], 3.8)
        self.assertEqual(cfg["overlay"]["artistScale"], 3.2)
        self.assertEqual(cfg["overlay"]["itemScales"]["orb"], 4.5)
        self.assertEqual(cfg["overlay"]["itemScales"]["track"], 0.25)

        self.assertEqual(cfg["widget"]["profile"], "eco")
        self.assertEqual(cfg["widget"]["fps"], 30)
        self.assertEqual(cfg["widget"]["renderScale"], 0.65)
        self.assertEqual(cfg["widget"]["itemScales"]["orb"], 4.2)
        self.assertEqual(cfg["widget"]["itemScales"]["track"], 0.2)
        self.assertEqual(cfg["widget"]["textStyle"]["textScale"], 3.5)

        pub_widget = public_overlay(cfg, None, True, True, mode="desktop")
        self.assertEqual(pub_widget["theme"]["profile"], "eco")
        self.assertEqual(pub_widget["theme"]["fps"], 30)
        self.assertEqual(pub_widget["theme"]["renderScale"], 0.65)
        pub_obs = public_overlay(cfg, None, True, True, mode="overlay")
        self.assertEqual(pub_obs["theme"]["renderScale"], 0.8)
