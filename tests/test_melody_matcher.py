"""Dedicated evaluation & unit tests for key/tempo-invariant cover & instrumental melody matching.

Separates studio exact-recording accuracy from transposed piano/guitar instrumental covers
and verifies false-positive rejection on unrelated songs sharing generic chord progressions.
"""

import sys
import tempfile
import unittest
from pathlib import Path
import wave

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import numpy as np

from local_catalog import LocalCatalog
from melody_matcher import extract_chroma_sequence, score_chroma_pair


RATE = 8000


def _synth_melody(
    notes_with_chords: list[tuple[int, list[int], float]],
    *,
    transpose: int = 0,
    tempo_mult: float = 1.0,
    timbre: str = "synth",
    rate: int = RATE,
) -> np.ndarray:
    """Synthesize a clean multi-harmonic musical phrase with distinct timbres (synth/piano/guitar)."""
    parts = []
    for mel_midi, chord_midis, dur in notes_with_chords:
        n = max(64, int(round(dur / tempo_mult * rate)))
        t = np.arange(n, dtype=np.float32) / rate
        buf = np.zeros(n, dtype=np.float32)

        if timbre == "piano":
            env = np.exp(-t * 3.4) * (1.0 - np.exp(-t * 140.0))
            harmonics = [(1, 1.0), (2, 0.45), (3, 0.22), (4, 0.08)]
        elif timbre == "guitar":
            env = np.exp(-t * 4.6) * (1.0 - np.exp(-t * 220.0))
            harmonics = [(1, 0.85), (2, 0.65), (3, 0.42), (4, 0.24), (5, 0.12)]
        else:
            env = np.minimum(1.0, t / 0.025) * np.minimum(1.0, np.maximum(0.0, (n / rate - t) / 0.04))
            harmonics = [(1, 1.0), (2, 0.30), (3, 0.14)]

        # Melody voice (clearer)
        f_mel = 440.0 * (2.0 ** ((mel_midi + transpose - 69) / 12.0))
        for h, amp in harmonics:
            if f_mel * h < rate * 0.45:
                buf += amp * 0.58 * np.sin(2.0 * np.pi * f_mel * h * t)

        # Accompaniment chord voices
        for cm in chord_midis:
            fc = 440.0 * (2.0 ** ((cm + transpose - 69) / 12.0))
            for h, amp in harmonics[:3]:
                if fc * h < rate * 0.45:
                    buf += amp * 0.18 * np.sin(2.0 * np.pi * fc * h * t)

        parts.append(buf * env)
    sig = np.concatenate(parts)
    peak = float(np.max(np.abs(sig))) or 1.0
    return (sig / peak * 22000.0).astype(np.float32)


def _write_wav(path: Path, samples: np.ndarray, rate: int = RATE) -> None:
    pcm = np.clip(samples, -32767, 32767).astype("<i2").tobytes()
    with wave.open(str(path), "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(rate)
        wf.writeframes(pcm)


# 3 distinct songs; Song A & Song C intentionally share a C-G-Am-F chord backbone with DIFFERENT melodies!
SONG_A = [
    (72, [48, 52, 55], 0.55), (76, [48, 52, 55], 0.55), (79, [48, 52, 55], 0.55), (74, [48, 52, 55], 0.55),
    (71, [43, 47, 50], 0.55), (74, [43, 47, 50], 0.55), (79, [43, 47, 50], 0.55), (76, [43, 47, 50], 0.55),
    (69, [45, 48, 52], 0.55), (72, [45, 48, 52], 0.55), (76, [45, 48, 52], 0.55), (81, [45, 48, 52], 0.55),
    (77, [41, 45, 48], 0.55), (74, [41, 45, 48], 0.55), (72, [41, 45, 48], 0.55), (69, [41, 45, 48], 0.55),
    (72, [48, 52, 55], 0.55), (77, [48, 52, 55], 0.55), (76, [48, 52, 55], 0.55), (72, [48, 52, 55], 0.55),
]

SONG_B = [
    (66, [42, 46, 49], 0.55), (69, [42, 46, 49], 0.55), (73, [42, 46, 49], 0.55), (78, [42, 46, 49], 0.55),
    (76, [44, 47, 51], 0.55), (71, [44, 47, 51], 0.55), (68, [44, 47, 51], 0.55), (75, [44, 47, 51], 0.55),
    (73, [49, 52, 56], 0.55), (76, [49, 52, 56], 0.55), (80, [49, 52, 56], 0.55), (78, [49, 52, 56], 0.55),
    (74, [47, 50, 54], 0.55), (71, [47, 50, 54], 0.55), (67, [47, 50, 54], 0.55), (66, [47, 50, 54], 0.55),
    (69, [42, 46, 49], 0.55), (73, [42, 46, 49], 0.55), (71, [42, 46, 49], 0.55), (66, [42, 46, 49], 0.55),
]

# Unrelated melody played over an identical generic chord backbone (C-G-Am-F)
SONG_UNRELATED_SAME_CHORDS = [
    (64, [48, 52, 55], 0.55), (62, [48, 52, 55], 0.55), (60, [48, 52, 55], 0.55), (64, [48, 52, 55], 0.55),
    (67, [43, 47, 50], 0.55), (65, [43, 47, 50], 0.55), (62, [43, 47, 50], 0.55), (67, [43, 47, 50], 0.55),
    (64, [45, 48, 52], 0.55), (60, [45, 48, 52], 0.55), (64, [45, 48, 52], 0.55), (62, [45, 48, 52], 0.55),
    (65, [41, 45, 48], 0.55), (69, [41, 45, 48], 0.55), (65, [41, 45, 48], 0.55), (60, [41, 45, 48], 0.55),
    (67, [48, 52, 55], 0.55), (64, [48, 52, 55], 0.55), (62, [48, 52, 55], 0.55), (60, [48, 52, 55], 0.55),
]


class MelodyCoverRecognitionTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.lib_dir = Path(self._tmp.name) / "library"
        self.lib_dir.mkdir(parents=True, exist_ok=True)
        self.studio_a = _synth_melody(SONG_A, transpose=0, tempo_mult=1.0, timbre="synth")
        self.studio_b = _synth_melody(SONG_B, transpose=0, tempo_mult=1.0, timbre="synth")
        _write_wav(self.lib_dir / "Artist Alpha - Aurora Sky.wav", self.studio_a)
        _write_wav(self.lib_dir / "Artist Beta - Midnight Glass.wav", self.studio_b)
        self.catalog = LocalCatalog(self.lib_dir, stop=None, cache_path=None)

    def tearDown(self):
        self._tmp.cleanup()

    def test_exact_recording_is_distinguished_from_cover(self):
        res = self.catalog.recognize_melody(self.studio_a, RATE)
        self.assertEqual(res["match_kind"], "recording")
        self.assertEqual(res["best"]["title"], "Aurora Sky")

    def test_transposed_piano_cover_matches_composition_with_unknown_version(self):
        # Piano cover transposed +4 semitones and 12% slower (0.88x tempo)
        piano_cover = _synth_melody(SONG_A, transpose=4, tempo_mult=0.88, timbre="piano")
        # Exact strict fingerprint must NOT falsely claim exact studio recording
        self.assertIsNone(self.catalog.recognize(piano_cover, RATE, strict=True))
        res = self.catalog.recognize_melody(piano_cover, RATE)
        self.assertEqual(res["match_kind"], "composition_unknown_version")
        self.assertEqual(res["best"]["title"], "Aurora Sky")
        self.assertEqual(res["best"]["artist"], "Artist Alpha")
        # Rolling query by -4 semitones aligns back to original key
        self.assertEqual(res["best"]["transposition"], -4)

    def test_guitar_cover_transposed_down_and_faster_matches_correctly(self):
        # Guitar cover transposed -3 semitones and 12% faster (1.12x tempo)
        guitar_cover = _synth_melody(SONG_B, transpose=-3, tempo_mult=1.12, timbre="guitar")
        res = self.catalog.recognize_melody(guitar_cover, RATE)
        self.assertEqual(res["match_kind"], "composition_unknown_version")
        self.assertEqual(res["best"]["title"], "Midnight Glass")
        self.assertEqual(res["best"]["transposition"], 3)

    def test_time_slice_selection_isolates_melody_after_noise_intro(self):
        rng = np.random.default_rng(7)
        noise_intro = rng.normal(0, 6000, int(RATE * 5.0)).astype(np.float32)
        cover_body = _synth_melody(SONG_A, transpose=2, tempo_mult=1.0, timbre="piano")
        combined = np.concatenate([noise_intro, cover_body])
        # Selecting the melodic section [5.0s .. 16.0s] recovers the song accurately
        res = self.catalog.recognize_melody(combined, RATE, start_sec=5.0, end_sec=16.0)
        self.assertEqual(res["match_kind"], "composition_unknown_version")
        self.assertEqual(res["best"]["title"], "Aurora Sky")

    def test_unrelated_song_with_same_chords_has_clearly_lower_score_than_true_cover(self):
        c_ref = extract_chroma_sequence(self.studio_a, RATE)
        c_cover = extract_chroma_sequence(_synth_melody(SONG_A, transpose=4, tempo_mult=0.88, timbre="piano"), RATE)
        c_other = extract_chroma_sequence(_synth_melody(SONG_UNRELATED_SAME_CHORDS, transpose=0, tempo_mult=1.0, timbre="piano"), RATE)
        s_cover = score_chroma_pair(c_cover, c_ref)
        s_other = score_chroma_pair(c_other, c_ref)
        self.assertGreater(s_cover["score"], s_other["score"] + 0.12)
        self.assertGreater(s_cover["contrast"], s_other["contrast"])

    def test_detuned_432hz_cover_matches_via_36bin_tuning_alignment(self):
        # Synthesize an acoustic guitar cover detuned by -32 cents (A4 = 432 Hz) and transposed +2 semitones!
        parts = []
        detune_mult = 432.0 / 440.0
        for mel_midi, chord_midis, dur in SONG_A:
            n = max(64, int(round(dur * RATE)))
            t = np.arange(n, dtype=np.float32) / RATE
            env = np.exp(-t * 4.2) * (1.0 - np.exp(-t * 200.0))
            buf = np.zeros(n, dtype=np.float32)
            f_mel = 440.0 * detune_mult * (2.0 ** ((mel_midi + 2 - 69) / 12.0))
            for h, amp in ((1, 0.9), (2, 0.55), (3, 0.30)):
                if f_mel * h < RATE * 0.45:
                    buf += amp * 0.6 * np.sin(2.0 * np.pi * f_mel * h * t)
            for cm in chord_midis:
                fc = 440.0 * detune_mult * (2.0 ** ((cm + 2 - 69) / 12.0))
                buf += 0.18 * np.sin(2.0 * np.pi * fc * t)
            parts.append(buf * env)
        detuned_cover = np.concatenate(parts)
        detuned_cover = (detuned_cover / max(float(np.max(np.abs(detuned_cover))), 1.0) * 22000.0).astype(np.float32)

        res = self.catalog.recognize_melody(detuned_cover, RATE)
        self.assertEqual(res["match_kind"], "composition_unknown_version")
        self.assertEqual(res["best"]["title"], "Aurora Sky")

    def test_expressive_rubato_piano_cover_matches_with_wider_dtw_band(self):
        # Alternate slightly slower/faster note durations (live piano rubato)
        rubato_notes = [
            (m, c, dur * (1.14 if idx % 6 < 3 else 0.88))
            for idx, (m, c, dur) in enumerate(SONG_A)
        ]
        rubato_cover = _synth_melody(rubato_notes, transpose=-2, tempo_mult=1.0, timbre="piano")
        res = self.catalog.recognize_melody(rubato_cover, RATE)
        self.assertEqual(res["match_kind"], "composition_unknown_version")
        self.assertEqual(res["best"]["title"], "Aurora Sky")


if __name__ == "__main__":
    unittest.main()
