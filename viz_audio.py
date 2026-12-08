"""Low-latency visualization features from the existing WASAPI PCM stream."""

from collections import deque
import math

import numpy as np

from native_dsp import is_viz_native_enabled, viz_frame_fft_native
from viz_structure import BeatTracker, MusicalStructure, PhraseRecurrence, bound


SPECTRUM_BINS = 48
SIGNALS = (
    "sub", "bass", "low_mids", "mid", "high", "rms", "kick", "onset", "beat",
    "transient", "flux", "centroid", "width", "ambience", "chroma", "tonality",
    "dynamic", "complexity", "rhythm", "percussive", "tempo", "beatPhase", "build", "peak", "release", "reprise",
    "snareBand", "hatBand", "bassline", "melody", "harmony", "pan", "echo", "echoDelay",
    "glitch", "downbeat",
)


def silence_frame():
    return dict.fromkeys(SIGNALS, 0.0) | {
        "bins": [0.0] * SPECTRUM_BINS, "wave": [0.0] * SPECTRUM_BINS, "silent": True,
    }


class VisualAudioAnalyzer:
    """Overlapping short FFTs and measured accents. Ambience estimates a sustained tail."""

    def __init__(self, rate, channels):
        self.channels = channels
        self.size = 4096 if rate <= 52000 else 8192
        self.samples = np.zeros((self.size, channels), dtype=np.float32)
        self.window = np.hanning(self.size).astype(np.float32)
        freq = np.fft.rfftfreq(self.size, 1 / rate)
        self.freq = freq
        edges = np.geomspace(25, min(16000, rate * 0.48), SPECTRUM_BINS + 1)
        self.centers = np.sqrt(edges[:-1] * edges[1:])
        self.bins = np.clip(np.searchsorted(freq, edges, side="left"), 1, len(freq) - 1)
        self.bin_end = min(len(freq), self.bins[-1] + 1)
        self.bands = [
            (freq >= lo) & (freq < hi)
            for lo, hi in ((20, 60), (60, 180), (180, 420), (420, 2500), (2500, 16000))
        ]
        self.pitch_mask = (freq >= 65) & (freq < 3500)
        self.notes = np.rint(69 + 12 * np.log2(freq[self.pitch_mask] / 440)).astype(int) % 12
        self.note_hues = np.cos(np.arange(12) * math.tau / 12)
        self.previous = np.zeros(SPECTRUM_BINS)
        self.mid_bin = (self.centers >= 180) & (self.centers < 2800)
        self.air_bin = self.centers >= 5500
        self.has_mid = self.mid_bin.any()
        self.has_air = self.air_bin.any()
        self.accent_history = deque(maxlen=42)
        self.previous_pitch = np.zeros(12)
        self.low_body = 0.0
        self.snare_band = 0.0
        self.hat_band = 0.0
        self.loudness = deque(maxlen=100)
        self.beats = BeatTracker()
        self.structure = MusicalStructure()
        self.phrases = PhraseRecurrence()
        self.tilt = np.clip((self.centers / 150) ** 0.30, 0.78, 3.2)
        self.repeated = np.diff(self.bins) <= 0
        # Precomputed contiguous views for the native Rust FFT kernel (zero per-frame allocs).
        self._native_bins_u32 = np.ascontiguousarray(self.bins, dtype=np.uint32)
        self._native_repeated_u8 = np.ascontiguousarray(self.repeated, dtype=np.uint8)
        self._native_centers_f32 = np.ascontiguousarray(self.centers, dtype=np.float32)
        self._native_freq_f32 = np.ascontiguousarray(self.freq, dtype=np.float32)
        self._native_band_edges_f32 = np.ascontiguousarray(
            (20.0, 60.0, 180.0, 420.0, 2500.0, 16000.0), dtype=np.float32
        )
        pitch_notes_i8 = np.full(len(freq), -1, dtype=np.int8)
        pitch_notes_i8[self.pitch_mask] = self.notes.astype(np.int8)
        self._native_pitch_notes_i8 = np.ascontiguousarray(pitch_notes_i8)
        self._native_note_hues_f32 = np.ascontiguousarray(self.note_hues, dtype=np.float32)
        self.clock = 0.0
        self.last_accent = -10.0
        self.flux_average = 0.0
        self.flux_deviation = 0.0
        self.previous_low = 0.0
        self.tail = 0.0
        self.pulse = np.zeros(3)
        self.gain_db = -26.0
        self.dynamic = 0.0
        self.next_stats = 0.0
        self.quiet = 1.0
        self.refractory = False
        self.micro_attacks = deque(maxlen=24)
        self.last_micro = -10.0
        self.prev_micro_high = False
        self.glitch_level = 0.0
        self.downbeat_pulse = 0.0
        self.rate = rate

    def read(self, raw, timestamp=None):
        if timestamp is None:
            timestamp = self.clock + len(raw) / (2 * self.channels * self.rate)
        elapsed = timestamp - self.clock
        dt = max(0.001, min(elapsed, 0.5))
        if self.clock > 0 and elapsed > 3:
            self.structure = MusicalStructure()
            self.phrases = PhraseRecurrence()
            self.accent_history.clear()
            self.micro_attacks.clear()
            self.glitch_level = 0.0
            self.downbeat_pulse = 0.0
            self.prev_micro_high = False
        self.clock = timestamp
        values = np.frombuffer(raw, dtype="<i2")
        count = min(len(values) // self.channels, self.size)
        if count == 0:
            return silence_frame()
        incoming = values[-count * self.channels:].reshape(count, self.channels)
        if dt > 0.23 and timestamp - self.beats.last_pulse > 2:
            self.beats = BeatTracker()
            self.pulse.fill(0)
            self.refractory = False
        if dt > 0.23:
            self.samples.fill(0)
            self.previous.fill(0)
            self.previous_low = 0.0
            self.quiet = 1.0
        if count < self.size:
            self.samples[:-count] = self.samples[count:]
        self.samples[-count:] = incoming / 32768.0
        fresh = self.samples[-count:]
        channel_power = np.mean(fresh ** 2, axis=0)
        rms = float(np.sqrt(channel_power.mean()))
        db = 20 * math.log10(max(1e-7, rms))
        was_quiet = self.quiet
        threshold = -61 if was_quiet < 0.13 else -56
        if db < threshold:
            self.quiet += dt
        else:
            self.quiet = 0.0
        if self.quiet >= 0.13:
            self.previous.fill(0)
            self.previous_low = 0.0
            self.refractory = False
            self.prev_micro_high = False
            self.glitch_level = 0.0
            self.downbeat_pulse = 0.0
            if was_quiet <= 2 < self.quiet:
                self.beats = BeatTracker()
                self.structure = MusicalStructure()
                self.phrases = PhraseRecurrence()
                self.micro_attacks.clear()
            else:
                self.structure.read(timestamp, None)
            return silence_frame()

        self.loudness.append(db)
        if timestamp >= self.next_stats:
            typical, loud = np.percentile(self.loudness, [25, 88])
            self.dynamic = float(np.clip((loud - typical) / 24, 0, 1))
            self.next_stats = timestamp + 0.25
        else:
            loud = self.gain_db
        self.gain_db += (float(loud) - self.gain_db) * (0.16 if loud > self.gain_db else 0.07)
        compensation = float(np.clip(-22 - self.gain_db, -19, 24))
        energy = float(np.clip((db + compensation + 51) / 42, 0, 1))
        native_spec = (
            viz_frame_fft_native(
                self.samples,
                self.window,
                self._native_bins_u32,
                self._native_repeated_u8,
                self._native_centers_f32,
                self._native_freq_f32,
                self._native_band_edges_f32,
                self._native_pitch_notes_i8,
                self._native_note_hues_f32,
            )
            if is_viz_native_enabled()
            else None
        )
        if native_spec is not None:
            peak, bands, pitch, low, centroid, chroma, tonality, complexity = native_spec
            mag = None
        else:
            mag = np.sqrt(np.mean(np.abs(np.fft.rfft(
                self.samples * self.window[:, None], axis=0,
            )) ** 2, axis=1)) / (self.size * 0.25)
            mag[0] = 0
            peak = np.maximum.reduceat(mag[:self.bin_end], self.bins[:-1])
            peak[self.repeated] = np.interp(self.centers[self.repeated], self.freq, mag)
            low = float(np.linalg.norm(mag[self.bands[0] | self.bands[1]]))
        logarithm = np.log1p(70 * peak)
        positive = np.maximum(0, logarithm - self.previous)
        flux = float(np.mean(positive))
        mid_flux = float(positive[self.mid_bin].mean()) if self.has_mid else 0.0
        air_flux = float(positive[self.air_bin].mean()) if self.has_air else 0.0
        low_rise = max(0.0, math.log1p(low * 32) - self.previous_low)
        adaptive_threshold = max(0.012, self.flux_average + 2.1 * self.flux_deviation)
        novelty = flux > adaptive_threshold or low_rise > 0.18
        onset = 0.0
        kick = 0.0
        beat = 0.0
        if novelty and not self.refractory and timestamp - self.last_accent > 0.095:
            onset = float(np.clip(0.28 + flux * 6 + low_rise * 0.8, 0, 1))
            self.last_accent = timestamp
            kick = float(np.clip(low_rise * 2.7, 0, 1))
            if kick > 0.22 or onset > 0.52:
                beat = self.beats.observe(timestamp, max(kick, onset * 0.8))
        self.refractory = novelty
        error = flux - self.flux_average
        self.flux_average += error * 0.06
        self.flux_deviation += (abs(error) - self.flux_deviation) * 0.05
        self.previous = logarithm
        self.previous_low = math.log1p(low * 32)
        self.snare_band = max(bound((mid_flux - .026) * 6.5) * (1 - .6 * kick), self.snare_band * math.exp(-dt / .095))
        self.hat_band = max(bound((air_flux - .025) * 7.0), self.hat_band * math.exp(-dt / .060))
        self.low_body += (bound(math.log1p(low * 42) / 2.7) - self.low_body) * (1 - math.exp(-dt / .24))
        # Micro-attack burst detection for glitch/stutter: requires >= 3 sharp rapid micro-attacks within 0.38s
        # so an isolated click only triggers a regular accent and never falsely fires glitch tear.
        micro_score = air_flux * 1.15 + mid_flux * 0.55 + flux * 0.65
        micro_threshold = max(0.055, self.flux_average * 2.15 + 0.032)
        micro_now = micro_score > micro_threshold and low_rise < 0.24
        if micro_now and not self.prev_micro_high and (timestamp - self.last_micro) >= 0.040:
            self.micro_attacks.append(timestamp)
            self.last_micro = timestamp
        self.prev_micro_high = micro_now
        while self.micro_attacks and (timestamp - self.micro_attacks[0]) > 0.38:
            self.micro_attacks.popleft()
        if len(self.micro_attacks) >= 3:
            burst = bound(0.45 + (len(self.micro_attacks) - 3) * 0.22)
            self.glitch_level = max(burst, self.glitch_level * math.exp(-dt / 0.14))
        else:
            self.glitch_level *= math.exp(-dt / 0.075)
            if len(self.micro_attacks) <= 1 and self.glitch_level < 0.03:
                self.glitch_level = 0.0
        echo, echo_delay = 0.0, 0.0
        if onset > .30:
            for lag_at, earlier, band in reversed(self.accent_history):
                lag = timestamp - lag_at
                if lag > .72:
                    break
                if .09 < lag and earlier > onset * 1.25 and abs(band - mid_flux / max(.02, mid_flux + air_flux)) < .24:
                    echo = bound((earlier - onset) * 1.3)
                    echo_delay = lag
                    break
            self.accent_history.append((timestamp, onset, mid_flux / max(.02, mid_flux + air_flux)))
        # Separate short kick decay (0.068s) from sustained low_body bassline (0.24s)
        decays = np.array([math.exp(-dt / 0.095), math.exp(-dt / 0.068), math.exp(-dt / 0.110)])
        self.pulse = np.maximum([onset, kick, beat], self.pulse * decays)
        tempo, rhythm, phase = self.beats.read(timestamp)
        if beat > 0.45 and (phase <= 0.18 or phase >= 0.84 or kick >= 0.52):
            self.downbeat_pulse = max(self.downbeat_pulse, bound(max(beat, kick)))
        else:
            self.downbeat_pulse *= math.exp(-dt / 0.11)

        if mag is not None:
            total = float(mag.sum()) + 1e-9
            centroid = float(np.clip(math.log1p(float(mag @ self.freq) / total / 180) / 3.5, 0, 1))
            pitch = np.bincount(self.notes, weights=mag[self.pitch_mask] ** 2, minlength=12)
            weight = float(pitch.sum()) + 1e-9
            # Circular chroma projection avoids flashing when two neighboring pitch classes trade dominance.
            chroma = float(pitch @ self.note_hues / weight * 0.5 + 0.5)
            tonality = float(np.clip((pitch.max() / weight - 0.12) * 1.4, 0, 1))
            probability = peak / (float(peak.sum()) + 1e-9)
            complexity = float(-np.sum(probability * np.log(probability + 1e-9)) / math.log(SPECTRUM_BINS))
            bands = np.array([np.linalg.norm(mag[mask]) for mask in self.bands])
        else:
            weight = float(pitch.sum()) + 1e-9
        normalized_pitch = pitch / weight
        melody = bound(float(np.linalg.norm(normalized_pitch - self.previous_pitch)) * tonality * 2.0)
        self.previous_pitch += (normalized_pitch - self.previous_pitch) * (1 - math.exp(-dt / .32))
        harmony = bound((1 - float(normalized_pitch.max())) * 1.2) * tonality
        width = 0.0
        pan = 0.0
        if self.channels >= 2:
            side = fresh[:, 0] - fresh[:, 1]
            width = float(np.clip(np.mean(side ** 2) / (2 * channel_power[:2].sum() + 1e-10), 0, 1))
            width = math.sqrt(width)
            left, right = np.sqrt(channel_power[:2])
            pan = float((right-left) / max(1e-6, right+left))
        past = self.samples[:self.size // 2]
        past_rms = float(np.sqrt(np.mean(past ** 2)))
        sustain = min(rms, past_rms) / max(rms, past_rms, 1e-7)
        self.tail += (sustain * (1 - min(1.0, flux * 12)) - self.tail) * 0.06
        loudness = 20 * np.log10(np.maximum(1e-7, peak * self.tilt)) + compensation
        bins = np.clip((loudness + 66) / 60, 0, 1)
        band_levels = np.clip((20 * np.log10(np.maximum(1e-7, bands)) + compensation + 62) / 57, 0, 1)
        waveform = fresh[:, int(channel_power.argmax())]
        sample_indices = np.linspace(0, count - 1, SPECTRUM_BINS).astype(int)
        wave = np.clip(waveform[sample_indices] / max(rms * 3, 0.015), -1, 1)
        build, climax, release = self.structure.read(timestamp, db, centroid * .45 + complexity * .55, rhythm)
        reprise = self.phrases.read(timestamp, (
            bound((db + 46) / 37), centroid, complexity, chroma * tonality,
            float(band_levels[1]), float(band_levels[3]),
        ))
        result = dict(zip(SIGNALS[:5], band_levels))
        result.update(
            rms=energy, onset=self.pulse[0], kick=self.pulse[1], beat=self.pulse[2],
            transient=max(onset, min(1.0, low_rise * 2 + flux * 5)),
            flux=min(1.0, flux * 5), centroid=centroid, width=width,
            ambience=self.tail, chroma=chroma, tonality=tonality, dynamic=self.dynamic,
            complexity=complexity, rhythm=rhythm, percussive=min(1.0, self.flux_average * 17),
            snareBand=self.snare_band, hatBand=self.hat_band, bassline=self.low_body, melody=melody,
            harmony=harmony, pan=pan, echo=echo, echoDelay=echo_delay,
            glitch=self.glitch_level, downbeat=self.downbeat_pulse,
            tempo=tempo, beatPhase=phase, build=build, peak=climax, release=release, reprise=reprise,
        )
        return {key: round(float(value), 4) for key, value in result.items()} | {
            "bins": bins.round(3).tolist(), "wave": wave.round(3).tolist(), "silent": False,
        }
