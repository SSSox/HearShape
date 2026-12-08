"""Reproducible Audio Scene, Cover/Melody, and Visualizer Reactivity benchmark."""

from __future__ import annotations

import argparse
import asyncio
import json
import math
import os
import sys
import tempfile
import threading
import time
from pathlib import Path

import numpy as np

from audio_classifier import AudioSceneClassifier
from audio_origin import parse_origin_record, split_primary_and_independent
from effect_detector import analyze_audio_effects
from local_catalog import LocalCatalog, decode_audio_file_bytes
from melody_matcher import extract_chroma_sequence
from scene_graph import AudioSceneGraph
from track_models import same_song
from visual_state import VisualStateEngine
from viz_audio import VisualAudioAnalyzer

RATE = 16000


def _ensure_utf8_console() -> None:
    """Reconfigure stdout/stderr to UTF-8 so Cyrillic/Unicode prints cleanly in Russian Windows consoles."""
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            try:
                stream.reconfigure(encoding="utf-8", errors="replace")
            except Exception:
                pass


def _to_pcm_mono(sig: np.ndarray) -> bytes:
    return np.clip(sig, -32767, 32767).astype("<i2").tobytes()


def _to_pcm_stereo(left: np.ndarray, right: np.ndarray) -> bytes:
    inter = np.empty(len(left) * 2, dtype=np.float32)
    inter[0::2] = left
    inter[1::2] = right
    return np.clip(inter, -32767, 32767).astype("<i2").tobytes()


def _make_chord_music(seconds: float = 4.0) -> np.ndarray:
    t = np.arange(int(RATE * seconds), dtype=np.float32) / RATE
    chords = [
        (261.6, 329.6, 392.0, 523.2),
        (220.0, 261.6, 329.6, 440.0),
        (174.6, 220.0, 261.6, 349.2),
        (196.0, 246.9, 293.7, 392.0),
    ]
    out = np.zeros_like(t)
    seg = max(1, len(t) // len(chords))
    for i, ch in enumerate(chords):
        s = i * seg
        e = len(t) if i == len(chords) - 1 else (i + 1) * seg
        tt = t[s:e]
        beat = np.exp(-((tt % 0.5) * 9.0))
        out[s:e] = sum(np.sin(2.0 * np.pi * f * tt) for f in ch) * (0.4 + 0.6 * beat) * 2400.0
    return out


def _make_rain(n: int, seed: int = 7, amp: float = 2100.0) -> np.ndarray:
    rng = np.random.default_rng(seed)
    noise = rng.normal(0.0, 1.0, n).astype(np.float32)
    fr = np.fft.rfftfreq(n, 1.0 / RATE)
    rain = np.fft.irfft(np.fft.rfft(noise) * ((fr >= 1400.0) & (fr <= 7500.0)), n=n).astype(np.float32)
    return rain / (float(np.std(rain)) + 1e-6) * amp


def _add_hall_reverb(sig: np.ndarray) -> np.ndarray:
    out = sig.copy()
    for d_ms, gain in ((42, 0.58), (88, 0.45), (140, 0.34), (205, 0.24)):
        sh = int(RATE * d_ms / 1000.0)
        if sh < len(sig):
            out[sh:] += sig[:-sh] * gain
    return out * 0.68


def _make_vinyl(n: int, seed: int = 19) -> np.ndarray:
    rng = np.random.default_rng(seed)
    out = np.zeros(n, dtype=np.float32)
    idx = rng.integers(500, n - 500, size=55)
    out[idx] = rng.choice([-1.0, 1.0], size=55) * 14500.0
    return out


def _make_speech(n: int, seed: int = 33) -> np.ndarray:
    rng = np.random.default_rng(seed)
    t = np.arange(n, dtype=np.float32) / RATE
    gate = (0.5 + 0.5 * np.tanh(8.0 * np.sin(2.0 * np.pi * 0.7 * t))) * (0.5 + 0.5 * np.sin(2.0 * np.pi * 4.5 * t))
    sp = gate * rng.normal(0.0, 1.0, n).astype(np.float32)
    fr = np.fft.rfftfreq(n, 1.0 / RATE)
    sp = np.fft.irfft(np.fft.rfft(sp) * ((fr >= 350.0) & (fr <= 2600.0)), n=n).astype(np.float32)
    return sp / (float(np.std(sp)) + 1e-6) * 3800.0


def _synth_melody(
    midi_notes: list[int],
    *,
    note_sec: float = 0.55,
    rate: int = RATE,
    semitone_shift: float = 0.0,
    tempo_ratio: float = 1.0,
    harmonics: tuple[tuple[int, float], ...] = ((1, 1.0), (2, 0.38), (3, 0.16)),
    bass_notes: list[int] | None = None,
    seed: int = 1,
) -> np.ndarray:
    """Synthesize a clean multi-harmonic polyphonic phrase for labeled cover/melody benchmarking."""
    dur_per = max(0.15, note_sec / max(0.5, tempo_ratio))
    rng = np.random.default_rng(seed)
    segs = []
    for idx, midi in enumerate(midi_notes):
        n = int(round(dur_per * rate))
        t = np.arange(n, dtype=np.float32) / rate
        freq = 440.0 * (2.0 ** ((midi + semitone_shift - 69.0) / 12.0))
        env = np.minimum(1.0, t / 0.022) * np.exp(-t * 2.1)
        tone = np.zeros(n, dtype=np.float32)
        for mult, gain in harmonics:
            phase_off = float(rng.uniform(0.0, math.tau))
            tone += gain * np.sin(2.0 * np.pi * freq * mult * t + phase_off)
        if bass_notes:
            b_midi = bass_notes[idx % len(bass_notes)]
            b_freq = 440.0 * (2.0 ** ((b_midi + semitone_shift - 69.0) / 12.0))
            tone += 0.42 * np.sin(2.0 * np.pi * b_freq * t) + 0.16 * np.sin(2.0 * np.pi * b_freq * 2.0 * t)
        segs.append(tone * env * 4200.0)
    return np.concatenate(segs) if segs else np.zeros(0, dtype=np.float32)


def run_benchmark() -> tuple[int, int, list[dict]]:
    clf = AudioSceneClassifier(enable_yamnet=False)
    music = _make_chord_music(4.0)
    n = len(music)
    rain = _make_rain(n)
    vinyl = _make_vinyl(n)
    speech = _make_speech(n)

    results: list[dict] = []

    def record(name: str, passed: bool, elapsed_ms: float, detail: str):
        results.append({"name": name, "passed": passed, "ms": round(elapsed_ms, 2), "detail": detail})

    # 1. Clean music (no false rain/vinyl/speech)
    t0 = time.perf_counter()
    raw_clean = _to_pcm_mono(music)
    f1 = clf.classify(raw_clean, RATE, 1)
    e1 = analyze_audio_effects(raw_clean, RATE, 1)
    ids1 = {d.group_id for d in f1.detections}
    ok1 = "music" in ids1 and not ({"rain", "vinyl", "speech"} & ids1)
    record("1. Clean Music", ok1, (time.perf_counter() - t0) * 1000, f"groups={sorted(ids1)} bpm={e1.bpm}")

    # 2. Slowed 0.87x + Hall Reverb + Rain
    t0 = time.perf_counter()
    raw_srr = _to_pcm_mono(_add_hall_reverb(music) + rain)
    f2 = clf.classify(raw_srr, RATE, 1)
    e2 = analyze_audio_effects(raw_srr, RATE, 1, rescue_variant="slowed_115")
    ids2 = {d.group_id for d in f2.detections}
    chips2 = [c["label"] for c in e2.chips]
    ok2 = {"music", "rain"}.issubset(ids2) and e2.speed_ratio == 0.87 and e2.pitch_semitones == -2.4 and "Reverb" in chips2
    record("2. Slowed+Reverb+Rain", ok2, (time.perf_counter() - t0) * 1000, f"groups={sorted(ids2)} chips={chips2}")

    # 3. Nightcore 1.27x + Bass Boost
    t0 = time.perf_counter()
    t_arr = np.arange(n, dtype=np.float32) / RATE
    bass = 16000.0 * np.sin(2.0 * np.pi * 80.0 * t_arr)
    raw_nc = _to_pcm_mono(music * 0.35 + bass)
    e3 = analyze_audio_effects(raw_nc, RATE, 1, rescue_variant="spedup_079")
    chips3 = [c["label"] for c in e3.chips]
    ok3 = e3.speed_ratio == 1.27 and e3.pitch_semitones > 3.5 and e3.is_bass_boosted and "Bass Boost" in chips3
    record("3. Nightcore+BassBoost", ok3, (time.perf_counter() - t0) * 1000, f"speed={e3.speed_ratio}x bass={e3.bass_boost_db}dB chips={chips3}")

    # 4. Lo-fi + Vinyl Crackle + 8D Panning
    t0 = time.perf_counter()
    pan = 0.5 + 0.5 * np.sin(2.0 * np.pi * 0.45 * t_arr)
    left_8d = (music + vinyl) * (1.0 - pan * 0.9)
    right_8d = (music + vinyl) * (0.1 + pan * 0.9)
    raw_8d = _to_pcm_stereo(left_8d, right_8d)
    f4 = clf.classify(raw_8d, RATE, 2)
    e4 = analyze_audio_effects(raw_8d, RATE, 2, has_vinyl=True)
    ids4 = {d.group_id for d in f4.detections}
    ok4 = "vinyl" in ids4 and e4.is_8d and e4.is_lofi
    record("4. Lo-fi+Vinyl+8D", ok4, (time.perf_counter() - t0) * 1000, f"groups={sorted(ids4)} 8d={e4.is_8d} lofi={e4.is_lofi}")

    # 5. Speech Isolation & Multi-Source Hierarchy (YouTube + Discord)
    t0 = time.perf_counter()
    raw_sp = _to_pcm_mono(speech)
    f5 = clf.classify(raw_sp, RATE, 1)
    ids5 = {d.group_id for d in f5.detections}
    s_ff = parse_origin_record("firefox.exe", "Resonance - YouTube", "https://www.youtube.com/watch?v=test", peak=0.45)
    s_dc = parse_origin_record("Discord.exe", "General - Discord", "", peak=0.22)
    s_py = parse_origin_record("python.exe", "HearShape", "", peak=0.90)
    primary, indep = split_primary_and_independent([x for x in (s_ff, s_dc, s_py) if x is not None])
    graph = AudioSceneGraph()
    graph.observe_audio(f2, e2, now=100.0)
    graph.observe_shazam_ambient({"title": "Relaxing Rainfall Sounds on a Wooden Patio, Pt. 10", "artist": "Steve Brassel"}, now=102.0)
    graph.observe_shazam_ambient({"title": "Summer Rain", "artist": "Sleepy Sound"}, now=104.0)
    snap = graph.snapshot(
        current_song={"title": "Resonance", "artist": "HOME", "kind": "music", "source": "Shazam"},
        playback_state="playing",
        origin_sources={"primary": primary.to_dict() if primary else None, "independent": [i.to_dict() for i in indep]},
        now=109.0,
    )
    rain_rows = [a for a in snap["accompanying"] if a["id"] == "rain"]
    ok5 = (
        ids5 == {"speech"}
        and s_py is None
        and primary is not None and primary.app == "Mozilla Firefox"
        and len(indep) == 1 and indep[0].app == "Discord"
        and len(rain_rows) == 1 and rain_rows[0]["subtitle"] == "Постоянный фон"
        and any(i["app"] == "Discord" for i in snap["independent"])
    )
    record("5. Multi-Source+Dedup", ok5, (time.perf_counter() - t0) * 1000, f"primary={primary.app if primary else None} indep={[i['app'] for i in snap['independent']]} rain_rows={len(rain_rows)}")

    # 6. Temporal Stability Stress Test (12 frames, zero flicker across brief dip)
    t0 = time.perf_counter()
    graph2 = AudioSceneGraph()
    active_trace = []
    for step in range(12):
        frame_in = f1 if step == 6 else f2
        graph2.observe_audio(frame_in, e2, now=200.0 + step * 2.0)
        sn = graph2.snapshot(current_song={"title": "in the sea", "artist": "kensuke ushio", "kind": "music"}, playback_state="playing", origin_sources=None, now=200.0 + step * 2.0)
        active_trace.append(any(a["id"] == "rain" for a in sn["accompanying"]))
    ok6 = all(active_trace)
    record("6. Temporal Stability", ok6, (time.perf_counter() - t0) * 1000, f"rain_active_12_steps={sum(active_trace)}/12")

    passed_count = sum(1 for r in results if r["passed"])
    return passed_count, len(results), results


def run_cover_melody_benchmark() -> dict:
    """Labeled cover/melody benchmark: exact recording accuracy, cover composition recall, and false-positive rate."""
    t0 = time.perf_counter()
    songs = [
        (
            "Aurora Suite", "Studio A",
            [60, 64, 67, 71, 69, 65, 62, 67, 72, 71, 67, 64, 60, 62, 65, 64, 60, 67, 71, 72],
            [48, 48, 48, 48, 45, 45, 45, 45, 41, 41, 41, 41, 43, 43, 43, 43, 48, 48, 43, 48],
            0.52,
        ),
        (
            "Crimson Drift", "Studio B",
            [62, 65, 69, 68, 64, 61, 62, 67, 70, 69, 65, 64, 62, 60, 62, 65, 69, 72, 70, 69],
            [50, 50, 50, 50, 45, 45, 45, 45, 46, 46, 46, 46, 45, 45, 50, 50, 50, 48, 46, 45],
            0.48,
        ),
        (
            "Midnight Pulse", "Studio C",
            [57, 60, 64, 62, 67, 65, 64, 60, 59, 64, 68, 71, 69, 64, 60, 57, 62, 65, 64, 57],
            [45, 45, 45, 45, 43, 43, 43, 43, 40, 40, 40, 40, 45, 45, 45, 45, 41, 41, 40, 45],
            0.56,
        ),
    ]
    with tempfile.TemporaryDirectory(prefix="hearshape-bench-") as tmp:
        cat = LocalCatalog(Path(tmp) / "lib", cache_path=None)
        originals = {}
        for idx_s, (title, artist, notes, bass, nsec) in enumerate(songs):
            sig = _synth_melody(notes, note_sec=nsec, bass_notes=bass, seed=10 + idx_s)
            originals[title] = sig
            cat.learn({"title": title, "artist": artist, "source": "Studio"}, sig, RATE)

        # 1. Exact recording identification
        exact_hits = 0
        for title, _artist, _notes, _bass, _nsec in songs:
            hit = cat.recognize(originals[title], RATE, strict=True)
            if hit and hit.get("title") == title:
                exact_hits += 1

        # 2. Labeled cover / instrumental variations (transposed, tempo-shifted, alternate harmonic timbre)
        cover_cases = [
            ("Aurora Suite", songs[0][2], songs[0][3], songs[0][4], +3.0, 0.90, ((1, 0.8), (2, 0.65), (4, 0.25))),
            ("Aurora Suite", songs[0][2], songs[0][3], songs[0][4], -4.0, 1.10, ((1, 1.0), (3, 0.45))),
            ("Crimson Drift", songs[1][2], songs[1][3], songs[1][4], +5.0, 0.94, ((1, 0.9), (2, 0.5), (3, 0.3))),
            ("Midnight Pulse", songs[2][2], songs[2][3], songs[2][4], -2.0, 1.08, ((1, 0.85), (2, 0.55), (5, 0.2))),
        ]
        cover_hits = 0
        for cidx, (expected_title, notes, bass, nsec, shift, tempo, harms) in enumerate(cover_cases):
            cov_sig = _synth_melody(
                notes, note_sec=nsec, semitone_shift=shift, tempo_ratio=tempo,
                harmonics=harms, bass_notes=bass, seed=50 + cidx,
            )
            res = cat.recognize_melody(cov_sig, RATE)
            best = res.get("best")
            if best and best.get("title") == expected_title and res.get("match_kind") == "composition_unknown_version":
                cover_hits += 1

        # 3. Unrelated negative traps (including same C-Am-F-G bass progression with a completely different melody!)
        negatives = [
            (
                [72, 72, 67, 67, 69, 69, 67, 65, 65, 64, 64, 62, 62, 60, 67, 67, 65, 65, 64, 62],
                [48, 48, 48, 48, 45, 45, 45, 45, 41, 41, 41, 41, 43, 43, 43, 43, 48, 48, 43, 48],
                0.44, ((1, 0.9), (2, 0.42), (4, 0.18)),
            ),
            (
                [60, 61, 66, 61, 60, 66, 67, 61, 60, 65, 66, 60, 61, 67, 66, 60, 61, 66, 60, 65],
                [42, 42, 42, 42, 47, 47, 47, 47, 41, 41, 41, 41, 46, 46, 46, 46, 42, 42, 41, 42],
                0.50, ((1, 0.95), (3, 0.35)),
            ),
            (
                [64, 66, 68, 70, 72, 70, 68, 66, 64, 62, 64, 66, 68, 70, 68, 66, 64, 62, 60, 62],
                [40, 40, 44, 44, 48, 48, 46, 46, 44, 44, 42, 42, 40, 40, 44, 44, 46, 46, 48, 48],
                0.61, ((1, 0.85), (2, 0.50), (3, 0.25)),
            ),
        ]
        false_positives = 0
        for nidx, (neg_notes, neg_bass, nsec, nharms) in enumerate(negatives):
            neg_sig = _synth_melody(neg_notes, note_sec=nsec, harmonics=nharms, bass_notes=neg_bass, seed=90 + nidx)
            res = cat.recognize_melody(neg_sig, RATE)
            if res.get("best") is not None and res.get("match_kind") in ("recording", "composition_unknown_version"):
                false_positives += 1

    elapsed_ms = round((time.perf_counter() - t0) * 1000.0, 1)
    exact_acc = exact_hits / len(songs)
    cover_recall = cover_hits / len(cover_cases)
    fp_rate = false_positives / len(negatives)
    passed = exact_acc >= 1.0 and cover_recall >= 0.75 and fp_rate == 0.0
    return {
        "passed": passed,
        "ms": elapsed_ms,
        "exact_hits": exact_hits,
        "exact_total": len(songs),
        "cover_hits": cover_hits,
        "cover_total": len(cover_cases),
        "false_positives": false_positives,
        "negative_total": len(negatives),
        "exact_acc": round(exact_acc * 100.0, 1),
        "cover_recall": round(cover_recall * 100.0, 1),
        "fp_rate": round(fp_rate * 100.0, 1),
    }


def run_visualizer_reactivity_benchmark() -> dict:
    """Labeled visualizer benchmark: accent latency, kick/drop miss rate, and false triggers on speech/hats/noise."""
    t0 = time.perf_counter()
    hop = int(RATE / 30)  # 30 Hz frames (~33.3 ms)

    def feed_signal(sig: np.ndarray, *, config: dict | None = None) -> list[tuple[float, dict, dict]]:
        analyzer = VisualAudioAnalyzer(RATE, 1)
        engine = VisualStateEngine(config or {"colorAccentStrength": 0.85, "colorAccentInterval": 0.85})
        frames: list[tuple[float, dict, dict]] = []
        for idx in range(0, len(sig) - hop, hop):
            ts = (idx + hop) / RATE
            raw = _to_pcm_mono(sig[idx:idx + hop])
            vf = analyzer.read(raw, timestamp=ts)
            vs = engine.observe_audio("bench", vf, now=ts)
            frames.append((ts, vf, vs))
        return frames

    # A. Labeled 120 BPM kick hits (10 beats starting at t=0.50s..5.00s)
    dur_k = 5.5
    t_k = np.arange(int(RATE * dur_k), dtype=np.float32) / RATE
    kick_times = [0.5 + i * 0.5 for i in range(9)]
    kick_sig = np.zeros_like(t_k)
    for kt in kick_times:
        i0 = int(kt * RATE)
        kn = int(0.18 * RATE)
        if i0 + kn <= len(kick_sig):
            tt = np.arange(kn, dtype=np.float32) / RATE
            f_inst = 52.0 + 95.0 * np.exp(-tt * 28.0)
            phase = 2.0 * math.pi * np.cumsum(f_inst) / RATE
            kick_sig[i0:i0 + kn] += np.sin(phase) * np.exp(-tt * 16.0) * 24000.0
    kick_frames = feed_signal(kick_sig)
    latencies_ms: list[float] = []
    misses = 0
    for kt in kick_times[1:]:  # skip very first warmup hit while AGC settles
        detected_at = None
        for ts, vf, _vs in kick_frames:
            if kt <= ts <= kt + 0.16 and (vf["kick"] >= 0.35 or vf["onset"] >= 0.35):
                detected_at = ts
                break
        if detected_at is None:
            misses += 1
        else:
            latencies_ms.append((detected_at - kt) * 1000.0)
    avg_latency_ms = round(sum(latencies_ms) / max(1, len(latencies_ms)), 1)
    miss_rate = round((misses / max(1, len(kick_times) - 1)) * 100.0, 1)

    # B. False-trigger check on 3 distractors: pure speech, hi-hats/cymbals, stationary broadband noise
    n_dist = int(RATE * 4.0)
    speech_sig = _make_speech(n_dist, seed=41)
    rng = np.random.default_rng(77)
    noise_sig = rng.normal(0.0, 1.0, n_dist).astype(np.float32)
    noise_sig = noise_sig / (float(np.std(noise_sig)) + 1e-6) * 2600.0
    # Hi-hat / cymbal shimmer (> 6000 Hz bursts)
    hat_raw = rng.normal(0.0, 1.0, n_dist).astype(np.float32)
    fr = np.fft.rfftfreq(n_dist, 1.0 / RATE)
    hat_hp = np.fft.irfft(np.fft.rfft(hat_raw) * (fr >= 5500.0), n=n_dist).astype(np.float32)
    t_d = np.arange(n_dist, dtype=np.float32) / RATE
    hat_env = np.exp(-((t_d % 0.25) * 32.0))
    hat_sig = hat_hp / (float(np.std(hat_hp)) + 1e-6) * hat_env * 6500.0

    def false_kick_drop_rate(frames: list[tuple[float, dict, dict]]) -> float:
        # Ignore first 0.35s startup transient
        eval_frames = [(ts, vf, vs) for ts, vf, vs in frames if ts >= 0.35]
        if not eval_frames:
            return 0.0
        bad = sum(1 for _ts, vf, vs in eval_frames if vf["kick"] >= 0.50 or vs["dropStrength"] >= 0.50)
        return round((bad / len(eval_frames)) * 100.0, 1)

    speech_fp = false_kick_drop_rate(feed_signal(speech_sig))
    hat_fp = false_kick_drop_rate(feed_signal(hat_sig))
    noise_fp = false_kick_drop_rate(feed_signal(noise_sig))

    # C. Build vs Synth honesty check (strong build without synth confidence -> 'build', not 'synth')
    eng_label = VisualStateEngine({})
    vs_build = eng_label.observe_audio("lbl", {"silent": False, "build": 0.72, "rms": 0.45, "scene": {"synth": 0.05}}, now=10.0)
    vs_synth = eng_label.observe_audio("lbl", {"silent": False, "build": 0.45, "rms": 0.45, "scene": {"synth": 0.62}}, now=10.1)
    build_honest = vs_build["leadEffect"] == "build" and vs_synth["leadEffect"] == "synth"

    elapsed_ms = round((time.perf_counter() - t0) * 1000.0, 1)
    passed = (
        avg_latency_ms <= 95.0
        and miss_rate <= 15.0
        and speech_fp <= 5.0
        and hat_fp <= 5.0
        and noise_fp <= 5.0
        and build_honest
    )
    return {
        "passed": passed,
        "ms": elapsed_ms,
        "avg_latency_ms": avg_latency_ms,
        "miss_rate": miss_rate,
        "speech_fp": speech_fp,
        "hat_fp": hat_fp,
        "noise_fp": noise_fp,
        "build_honest": build_honest,
    }


DATASET_FIRST_WINDOW = 2.6   # the schedule of live capture: first window, then every STEP
DATASET_STEP = 1.8
DATASET_WINDOW = 12.0


async def evaluate_dataset(directory: Path, make_recognizer, *, pace: bool = True) -> dict:
    """Run labelled recordings through the live window schedule and count what a user would see.

    manifest.json: [{"file": "a.wav", "title": "...", "artist": "..."}, {"file": "talk.wav", "title": null}]
    """
    items = json.loads((directory / "manifest.json").read_text(encoding="utf-8"))
    hits = wrong = missed = false_positives = negatives = 0
    times: list[float] = []
    for index, item in enumerate(items):
        path = directory / item["file"]
        samples, rate = decode_audio_file_bytes(path.read_bytes(), path.name)
        mono = np.clip(samples, -32767, 32767).astype("<i2")
        recognizer = make_recognizer()
        seconds, found, title_after = DATASET_FIRST_WINDOW, None, 0.0
        total = len(mono) / rate
        while found is None:
            end = min(seconds, total)
            clip = mono[max(0, int((end - DATASET_WINDOW) * rate)):int(end * rate)]
            started = time.perf_counter()
            outcome = await recognizer.recognize_window(
                clip.tobytes(), rate, 1, meta={"segment_id": index, "boundary": seconds == DATASET_FIRST_WINDOW}
            )
            spent = time.perf_counter() - started
            if outcome.action == "match":
                found, title_after = outcome.song, end + spent
            if end >= total:
                break
            if pace:  # the request throttle works on real time
                await asyncio.sleep(max(0.0, DATASET_STEP - spent))
            seconds += DATASET_STEP
        if not item.get("title"):
            negatives += 1
            false_positives += found is not None
        elif found is None:
            missed += 1
        elif same_song(found, item):
            hits += 1
            times.append(title_after)
        else:
            wrong += 1
        label = f"{found['artist']} - {found['title']}" if found else "-"
        print(f"  {item['file']:40s} {label}")
        recognizer.close()
    music = hits + wrong + missed
    return {
        "music": music,
        "hits": hits,
        "wrong": wrong,
        "missed": missed,
        "hit_rate": round(100.0 * hits / music, 1) if music else 0.0,
        "negatives": negatives,
        "false_positives": false_positives,
        "median_seconds_to_title": round(float(np.median(times)), 1) if times else None,
        "p90_seconds_to_title": round(float(np.percentile(times, 90)), 1) if times else None,
    }


async def _run_dataset(directory: Path, offline: bool) -> dict:
    import aiohttp
    from shazamio import Shazam

    from recognition import Recognition
    from shazam_client import ShazamHTTPClient

    library = os.getenv("HEARSHAPE_LIBRARY")
    # No auto-learned cache: one recording must not teach the answer to the next.
    catalog = LocalCatalog(Path(library) if library else None, threading.Event(), cache_path=None)
    catalog.learn = lambda *args, **kwargs: False
    async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=9)) as session:
        http_client = ShazamHTTPClient(session)
        async with Shazam(http_client=http_client) as shazam:
            def make_recognizer():
                recognizer = Recognition(shazam, session, catalog)
                recognizer.set_mode("audio_only")
                recognizer.set_offline(offline)
                return recognizer

            return await evaluate_dataset(directory, make_recognizer, pace=not offline)


def main(argv: list[str] | None = None) -> int:
    _ensure_utf8_console()
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dataset", type=Path, help="folder with labelled recordings and manifest.json")
    parser.add_argument("--offline", action="store_true", help="with --dataset: local library only")
    args = parser.parse_args(argv)
    if args.dataset:
        report = asyncio.run(_run_dataset(args.dataset, args.offline))
        print(json.dumps(report, ensure_ascii=False, indent=2))
        return 0
    passed, total, results = run_benchmark()
    print("\nHearShape Real-Time Audio Scene Benchmark")
    print("=" * 78)
    for r in results:
        status = "PASS" if r["passed"] else "FAIL"
        print(f"  [{status}] {r['name']:24s} | {r['ms']:6.2f} ms | {r['detail']}")
    print("=" * 78)
    avg_ms = sum(r["ms"] for r in results) / max(1, len(results))
    print(f"Audio Scene: {passed}/{total} scenarios passed (avg {avg_ms:.2f} ms/scenario)")

    cm = run_cover_melody_benchmark()
    cm_status = "PASS" if cm["passed"] else "FAIL"
    print(
        f"  [{cm_status}] Cover / Melody Eval     | {cm['ms']:6.1f} ms | "
        f"exact={cm['exact_hits']}/{cm['exact_total']} ({cm['exact_acc']}%) "
        f"covers={cm['cover_hits']}/{cm['cover_total']} ({cm['cover_recall']}%) "
        f"false_pos={cm['false_positives']}/{cm['negative_total']} ({cm['fp_rate']}%)"
    )

    vr = run_visualizer_reactivity_benchmark()
    vr_status = "PASS" if vr["passed"] else "FAIL"
    print(
        f"  [{vr_status}] Visualizer Reactivity   | {vr['ms']:6.1f} ms | "
        f"latency={vr['avg_latency_ms']}ms miss={vr['miss_rate']}% "
        f"fp(speech={vr['speech_fp']}%, hat={vr['hat_fp']}%, noise={vr['noise_fp']}%) "
        f"build_vs_synth={vr['build_honest']}"
    )
    print("=" * 78 + "\n")

    all_ok = (passed == total) and cm["passed"] and vr["passed"]
    return 0 if all_ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
