"""Differential A/B parity and edge-case tests comparing Safe Rust kernels against Python references."""

from __future__ import annotations

import os
from pathlib import Path
import sys
from types import SimpleNamespace
import unittest
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import numpy as np

import audio_rescue
import local_catalog
import melody_matcher
import native_dsp
from viz_audio import VisualAudioAnalyzer


def _synth_melody_signal(notes_hz: list[float], dur_per_note: float, rate: int) -> np.ndarray:
    chunks = []
    for idx, f0 in enumerate(notes_hz):
        n = int(rate * dur_per_note)
        t = np.arange(n, dtype=np.float32) / rate
        env = np.minimum(1.0, t / 0.02) * np.exp(-1.5 * t)
        sig = (
            0.55 * np.sin(2.0 * np.pi * f0 * t)
            + 0.25 * np.sin(2.0 * np.pi * (2.0 * f0) * t)
            + 0.12 * np.sin(2.0 * np.pi * (3.0 * f0) * t)
        ) * env
        # Add percussive click on alternating notes to exercise HPSS
        if idx % 2 == 0 and n > 64:
            sig[:48] += 0.35 * np.sin(2.0 * np.pi * 1800.0 * t[:48])
        chunks.append((sig * 9000.0).astype(np.float32))
    return np.concatenate(chunks)


class RustParityTests(unittest.TestCase):
    def setUp(self):
        native_dsp.set_native_enabled(True)
        native_dsp.set_viz_native_enabled(None)

    def tearDown(self):
        native_dsp.set_native_enabled(True)
        native_dsp.set_viz_native_enabled(None)

    def test_stale_or_incomplete_dll_falls_back_cleanly_without_attribute_error(self):
        def fake_dll(version, exports):
            # Plain functions, like ctypes symbols, accept argtypes/restype.
            symbols = {name: (lambda *args: 0) for name in exports}
            symbols["hearshape_abi_version"] = lambda: version
            return SimpleNamespace(**symbols)

        cases = (
            ("complete", fake_dll(native_dsp.ABI_VERSION, native_dsp._REQUIRED_EXPORTS), True),
            ("stale: symbols missing", fake_dll(native_dsp.ABI_VERSION, ()), False),
            ("wrong ABI", fake_dll(999, native_dsp._REQUIRED_EXPORTS), False),
        )
        for name, fake, expected in cases:
            native_dsp.reset_native_loader()
            try:
                with mock.patch.object(native_dsp, "_candidate_dll_paths", return_value=[Path(__file__)]), \
                     mock.patch.object(native_dsp.ctypes, "CDLL", return_value=fake) as loader:
                    self.assertIs(native_dsp.is_native_available(), expected, name)
                    loader.assert_called_once()
                    if not expected:
                        # Downstream Python fallback still works with no AttributeError.
                        sig = np.zeros(4096, dtype=np.float32)
                        self.assertEqual(list(local_catalog.fingerprints(sig, 8000)), [])
            finally:
                native_dsp.reset_native_loader()

    def test_melody_scores_match_when_a_scaled_length_lands_on_a_half(self):
        if not native_dsp.is_native_available():
            self.skipTest("native DLL not built")
        rng = np.random.default_rng(5)
        for frames in (25, 50, 75):  # 25 * 0.94, 50 * 1.35 ... are halves
            ref = rng.random((90, 12), dtype=np.float32)
            ref /= np.linalg.norm(ref, axis=1, keepdims=True)
            query = ref[10:10 + frames].copy()
            query[3] = np.nan
            native = native_dsp.score_chroma_pair_native(query, ref, melody_matcher.TEMPO_SCALES)
            python = melody_matcher._score_chroma_pair_py(query, ref)
            for key in ("score", "aligned_sim", "contrast"):
                self.assertAlmostEqual(native[key], python[key], delta=2e-3, msg=(frames, key))
            self.assertEqual((native["transposition"], native["tempo_ratio"]),
                             (python["transposition"], python["tempo_ratio"]))
        self.assertTrue(native_dsp.is_native_available())

    def test_native_library_loads_and_reversibility_flags_work(self):
        self.assertTrue(native_dsp.is_native_available(), "hearshape_native.dll must be built and loadable")
        self.assertIsNotNone(native_dsp.native_library_path())

        native_dsp.set_native_enabled(False)
        self.assertFalse(native_dsp.is_native_available())
        native_dsp.set_native_enabled(True)
        self.assertTrue(native_dsp.is_native_available())

        with mock.patch.dict(os.environ, {"HEARSHAPE_DISABLE_RUST": "1"}):
            self.assertFalse(native_dsp.is_native_available())
        with mock.patch.dict(os.environ, {"FAST_ANYTHING_DISABLE": "1"}):
            self.assertFalse(native_dsp.is_native_available())
        self.assertTrue(native_dsp.is_native_available())

    def test_score_chroma_pair_ab_parity_across_transposition_and_tempo(self):
        notes = [261.63, 329.63, 392.00, 493.88, 440.00, 349.23, 293.66, 392.00,
                 261.63, 493.88, 392.00, 329.63, 293.66, 349.23, 329.63, 261.63]
        ref_sig = _synth_melody_signal(notes, 0.35, 8000)
        ref_chroma = melody_matcher.extract_chroma_sequence(ref_sig, 8000)

        # Transposed +3 semitones and 1.12x faster
        transposed = [f * (2.0 ** (3.0 / 12.0)) for f in notes[2:14]]
        q_sig = _synth_melody_signal(transposed, 0.35 / 1.12, 8000)
        q_chroma = melody_matcher.extract_chroma_sequence(q_sig, 8000)

        native_dsp.set_native_enabled(True)
        res_rust = melody_matcher.score_chroma_pair(q_chroma, ref_chroma)
        native_dsp.set_native_enabled(False)
        res_py = melody_matcher.score_chroma_pair(q_chroma, ref_chroma)

        self.assertEqual(res_rust["transposition"], res_py["transposition"])
        self.assertAlmostEqual(res_rust["tempo_ratio"], res_py["tempo_ratio"], places=2)
        self.assertAlmostEqual(res_rust["score"], res_py["score"], delta=0.002)
        self.assertAlmostEqual(res_rust["aligned_sim"], res_py["aligned_sim"], delta=0.002)
        self.assertAlmostEqual(res_rust["contrast"], res_py["contrast"], delta=0.002)
        self.assertGreater(res_rust["score"], 0.72)

    def test_extract_chroma_hpss_ab_parity(self):
        notes = [220.0, 277.18, 329.63, 440.0, 392.0, 329.63, 293.66, 220.0]
        sig = _synth_melody_signal(notes, 0.4, 16000)

        native_dsp.set_native_enabled(True)
        c_rust = melody_matcher.extract_chroma_sequence(sig, 16000)
        native_dsp.set_native_enabled(False)
        c_py = melody_matcher.extract_chroma_sequence(sig, 16000)

        self.assertEqual(c_rust.shape, c_py.shape)
        max_diff = float(np.max(np.abs(c_rust - c_py)))
        self.assertLess(max_diff, 1e-4, f"HPSS chroma drift too high: {max_diff}")

    def test_fingerprints_ab_parity_across_sample_rates(self):
        notes = [330.0, 440.0, 554.37, 659.25, 587.33, 493.88, 392.0, 440.0]
        for rate in (8000, 16000, 44100):
            sig = _synth_melody_signal(notes, 0.3, rate)
            native_dsp.set_native_enabled(True)
            fp_rust = set(local_catalog.fingerprints(sig, rate))
            native_dsp.set_native_enabled(False)
            fp_py = set(local_catalog.fingerprints(sig, rate))
            self.assertGreater(len(fp_py), 50)
            overlap = len(fp_rust & fp_py) / max(1, len(fp_py))
            self.assertGreater(overlap, 0.98, f"rate={rate} fingerprint overlap {overlap:.4f}")

    def test_audio_rescue_ab_parity(self):
        notes = [261.63, 329.63, 392.0, 523.25, 440.0, 349.23]
        sig = _synth_melody_signal(notes, 0.35, 16000)
        rng = np.random.default_rng(7)
        sig = sig + rng.normal(0.0, 200.0, size=len(sig)).astype(np.float32)

        def _cosine(a: np.ndarray, b: np.ndarray) -> float:
            n = min(len(a), len(b))
            a, b = a[:n].astype(np.float64), b[:n].astype(np.float64)
            return float(np.dot(a, b) / (np.linalg.norm(a) * np.linalg.norm(b) + 1e-12))

        for name, fn in (
            ("isolate_music_harmonics", lambda s: audio_rescue.isolate_music_harmonics(s, 16000, 11, 9)),
            ("dereverb_audio", lambda s: audio_rescue.dereverb_audio(s, 16000, 0.55, 0.78, 3)),
            ("phase_vocoder_stretch", lambda s: audio_rescue._phase_vocoder_stretch(s, 16000, 1.12)),
        ):
            native_dsp.set_native_enabled(True)
            out_rust = fn(sig)
            native_dsp.set_native_enabled(False)
            out_py = fn(sig)
            self.assertEqual(len(out_rust), len(out_py), f"{name} length mismatch")
            sim = _cosine(out_rust, out_py)
            self.assertGreater(sim, 0.998, f"{name} cosine similarity {sim:.6f}")

    def test_viz_audio_analyzer_ab_parity(self):
        rate = 48000
        hop = 1600  # 30 Hz frames
        t_all = np.arange(hop * 35, dtype=np.float32) / rate
        left = (
            0.35 * np.sin(2.0 * np.pi * 65.0 * t_all)
            + 0.25 * np.sin(2.0 * np.pi * 440.0 * t_all)
            + 0.12 * np.sin(2.0 * np.pi * 3200.0 * t_all)
        )
        right = (
            0.30 * np.sin(2.0 * np.pi * 65.0 * t_all + 0.2)
            + 0.22 * np.sin(2.0 * np.pi * 554.37 * t_all)
            + 0.10 * np.sin(2.0 * np.pi * 4200.0 * t_all)
        )
        stereo = np.stack([left, right], axis=1)
        pcm = np.clip(stereo * 32767.0, -32768, 32767).astype("<i2")

        az_rust = VisualAudioAnalyzer(rate, 2)
        az_py = VisualAudioAnalyzer(rate, 2)
        for i in range(35):
            raw = pcm[i * hop:(i + 1) * hop].tobytes()
            ts = (i + 1) * (hop / rate)
            native_dsp.set_native_enabled(True)
            native_dsp.set_viz_native_enabled(True)
            f_rust = az_rust.read(raw, timestamp=ts)
            native_dsp.set_native_enabled(False)
            native_dsp.set_viz_native_enabled(False)
            f_py = az_py.read(raw, timestamp=ts)

            self.assertEqual(f_rust["silent"], f_py["silent"])
            for key in ("sub", "bass", "low_mids", "mid", "high", "centroid", "chroma", "tonality", "complexity"):
                self.assertAlmostEqual(
                    f_rust[key], f_py[key], delta=0.005,
                    msg=f"frame {i} signal {key}: rust={f_rust[key]} py={f_py[key]}",
                )
            max_bin_diff = max(abs(a - b) for a, b in zip(f_rust["bins"], f_py["bins"]))
            self.assertLess(max_bin_diff, 0.005, f"frame {i} bins diff {max_bin_diff}")

    def test_waveform_peaks_ab_parity_and_edge_cases(self):
        rng = np.random.default_rng(13)
        sig = (rng.normal(0.0, 5000.0, size=12345)).astype(np.float32)
        peaks_rust = native_dsp.waveform_peaks_native(sig, 80)
        self.assertIsNotNone(peaks_rust)
        self.assertEqual(len(peaks_rust), 80)
        chunks = np.array_split(np.abs(sig), 80)
        raw = np.array([float(c.max()) if len(c) else 0.0 for c in chunks], dtype=np.float32)
        vmax = float(raw.max()) or 1.0
        peaks_py = [round(float(v / vmax), 3) for v in raw]
        max_diff = max(abs(a - b) for a, b in zip(peaks_rust, peaks_py))
        self.assertLessEqual(max_diff, 0.002)

    def test_nan_inf_empty_edge_cases_never_crash_or_poison(self):
        empty = np.zeros(0, dtype=np.float32)
        self.assertEqual(list(local_catalog.fingerprints(empty, 8000)), [])
        self.assertEqual(native_dsp.waveform_peaks_native(empty, 32), [])

        dirty = np.zeros(4096, dtype=np.float32)
        dirty[10] = np.nan
        dirty[20] = np.inf
        dirty[30] = -np.inf
        out_h = audio_rescue.isolate_music_harmonics(dirty, 16000)
        out_d = audio_rescue.dereverb_audio(dirty, 16000)
        out_p = audio_rescue._phase_vocoder_stretch(dirty, 16000, 1.1)
        self.assertTrue(np.all(np.isfinite(out_h)))
        self.assertTrue(np.all(np.isfinite(out_d)))
        self.assertTrue(np.all(np.isfinite(out_p)))

        dirty_chroma = np.ones((24, 12), dtype=np.float32) / np.sqrt(12.0)
        dirty_chroma[2, 3] = np.nan
        dirty_chroma[5, 1] = np.inf
        scored = melody_matcher.score_chroma_pair(dirty_chroma, dirty_chroma)
        self.assertTrue(np.isfinite(scored["score"]))


if __name__ == "__main__":
    unittest.main()
