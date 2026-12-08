"""Rhythm and section tracking for the visual spectrum stream."""

from collections import deque
import math


def bound(value):
    return max(0.0, min(1.0, value))


def follow(value, target, dt, seconds):
    return value + (target - value) * -math.expm1(-dt / seconds)


class BeatTracker:
    """Score pairs of observed accents, then track phase around the inferred period."""

    def __init__(self):
        self.accents = deque(maxlen=12)
        self.period = 0.0
        self.anchor = None
        self.confidence = 0.0
        self.last_pulse = -10.0

    def observe(self, time, strength):
        if self.accents and time - self.accents[-1][0] > 2.2:
            self.__init__()
        self.accents.append((time, strength))
        cutoff = max(.31, max(peak for _, peak in self.accents) * .66)
        recent = tuple((stamp, peak) for stamp, peak in self.accents if peak >= cutoff)
        if len(recent) >= 3:
            intervals = [b[0] - a[0] for a, b in zip(recent, recent[1:])]
            candidates = {round(interval / steps, 2) for interval in intervals for steps in (1, 2)
                          if 0.28 <= interval / steps <= 1.10}
            if candidates:
                def score(period):
                    value = 0.0
                    for i, gap in enumerate(intervals):
                        steps = max(1, round(gap / period))
                        alignment = bound(1 - abs(gap / period - steps) / 0.24)
                        value += alignment * (0.9 + 0.1 * recent[i + 1][1]) / math.sqrt(steps)
                    return value / len(intervals)

                period = max(sorted(candidates), key=lambda p: score(p) + (0.05 if self.period and abs(p - self.period) < 0.045 else 0))
                confidence = score(period)
                if confidence >= 0.53:
                    if not self.period or abs(period - self.period) > 0.16:
                        self.period, self.anchor = period, time
                    else:
                        self.period = self.period * 0.80 + period * 0.20
                    self.confidence = confidence
                else:
                    self.confidence *= 0.78
        interval = time - self.last_pulse
        if interval < 0.24:
            return 0.0
        if self.period and self.confidence > 0.68:
            beats = (time - self.anchor) / self.period
            error = beats - round(beats)
            if abs(error) > 0.27:
                return 0.0
            self.anchor += error * self.period * 0.26
        self.last_pulse = time
        return strength

    def read(self, time):
        if not self.period or not self.accents:
            return 0.0, 0.0, 0.0
        age = time - self.accents[-1][0]
        confidence = self.confidence * bound((2.0 - age) / 1.45)
        tempo = bound((60 / self.period - 55) / 135) * confidence
        return tempo, confidence, ((time - self.anchor) / self.period) % 1


class MusicalStructure:
    """Continuous estimates of build, impact, and release relative to recent music."""

    def __init__(self):
        self.fast = self.slow = self.previous = None
        self.fast_texture = self.slow_texture = 0.0
        self.last_sample = None
        self.build = self.peak = self.release = 0.0

    def read(self, time, db, texture=0.0, accents=0.0):
        dt = min(0.25, max(0.0, time - self.last_sample)) if self.last_sample is not None else 1 / 30
        self.last_sample = time
        if db is None:
            self.build = follow(self.build, 0.0, dt, 0.42)
            self.peak = follow(self.peak, 0.0, dt, 0.55)
            self.release = follow(self.release, 1.0, dt, 0.54)
            if self.release > .95:
                self.fast = self.slow = self.previous = None
            return self.build, self.peak, self.release
        if self.fast is None:
            self.fast = self.slow = self.previous = db
            self.fast_texture = self.slow_texture = texture
        self.fast = follow(self.fast, db, dt, 0.72)
        self.previous = follow(self.previous, self.fast, dt, 2.4)
        self.slow = follow(self.slow, db, dt, 12.0)
        self.fast_texture = follow(self.fast_texture, texture, dt, 1.15)
        self.slow_texture = follow(self.slow_texture, texture, dt, 9.0)
        contrast = self.fast - self.slow
        slope = self.fast - self.previous
        change = abs(self.fast_texture - self.slow_texture)
        lift = bound((slope - 0.9) / 5 + change * 0.45)
        impact = bound((contrast - 1.8) / 7 + accents * 0.32 + change * 0.26)
        drop = bound((-slope - 1.0) / 6 + max(0.0, -contrast - 2.5) / 12)
        self.build = follow(self.build, lift, dt, .8)
        self.peak = follow(self.peak, impact, dt, 1.1)
        self.release = follow(self.release, drop, dt, .75)
        return self.build, self.peak, self.release


class PhraseRecurrence:
    """Compare coarse acoustic phrases against earlier non-overlapping passages."""

    def __init__(self):
        self.history = deque(maxlen=160)
        self.total = []
        self.count = 0
        self.next_sample = None
        self.level = 0.0

    def read(self, timestamp, features):
        if self.next_sample is None:
            self.next_sample = timestamp + .5
            self.total = [0.0] * len(features)
        for i, feature in enumerate(features):
            self.total[i] += feature
        self.count += 1
        if timestamp < self.next_sample:
            return self.level
        self.next_sample += .5
        if timestamp > self.next_sample:
            self.next_sample = timestamp + .5

        self.history.append(tuple(feature / self.count for feature in self.total))
        self.total = [0.0] * len(features)
        self.count = 0
        match = self.match()
        self.level = follow(self.level, match, .5, .28 if match > self.level else 2.6)
        return self.level

    def match(self):
        length = 8
        previous = tuple(self.history)
        tail = previous[-length:]
        if len(previous) < 24:
            return 0.0
        motion = sum(abs(a-b) for x, y in zip(tail, tail[1:]) for a, b in zip(x, y))
        if motion < len(tail[0]) * .29:
            return 0.0
        best = 1.0
        # Exclude the preceding eight seconds so a single stationary passage cannot match itself.
        for start in range(len(previous) - 23):
            segment = previous[start:start + length]
            distance = sum(abs(a-b) for x, y in zip(tail, segment) for a, b in zip(x, y))
            best = min(best, distance / (length * len(tail[0])))
        return bound(1.15 - best * 11.0)
