"""Streaming gain for isolated speech and manual virtual microphone volume."""

import math

import numpy as np


class AutoLevel:
    """Track strong syllables, without buffering or normalizing each syllable."""

    TARGET_DB = -20.0
    MAX_BOOST_DB = 24.0
    CEILING = 0.89

    def __init__(self, rate):
        self.rate = rate
        self.envelope = None
        self.activity = 0.0
        self.gain = 1.0

    @property
    def gain_db(self):
        return 20 * math.log10(self.gain)

    def process(self, audio, enabled=True):
        if not len(audio):
            return audio
        if not enabled and self.gain == 1.0:
            self.envelope = None
            self.activity = 0.0
            return audio
        duration = len(audio) / self.rate
        if enabled:
            rms = math.sqrt(float(np.dot(audio, audio)) / len(audio))
            level = 20 * math.log10(max(1e-8, rms))
            # Fade out positive gain on the noise floor. Never learn a higher
            # gain from a pause. Let quiet word endings decay naturally.
            activity = min(1.0, max(0.0, (level + 64.0) / 12.0))
            tau = 0.009 if activity > self.activity else 0.060
            self.activity += (activity - self.activity) * -math.expm1(-duration / tau)
            if level >= -56.0:
                if self.envelope is None:
                    self.envelope = level
                else:
                    self.envelope = max(level, self.envelope - 9.0 * duration)
            target = (
                0.0
                if self.envelope is None
                else min(self.MAX_BOOST_DB, self.TARGET_DB - self.envelope)
            )
            if target > 0.0:
                target *= self.activity
            # Drop gain immediately for loud sounds. Recover gradually between words.
            requested = 10.0 ** (target / 20.0)
            if requested > self.gain:
                requested = min(requested, self.gain * 10.0 ** (110.0 * duration / 20.0))
        else:
            self.envelope = None
            self.activity = 0.0
            requested = 1.0

        # Ramp over existing samples so switching or changing gain does not pop.
        # Apply the limiter to the transition too, then return to exact bypass.
        out = audio * requested
        if requested != self.gain:
            n = min(len(audio), max(1, round(self.rate * 0.006)))
            out[:n] = audio[:n] * np.linspace(self.gain, requested, n, dtype=np.float32)
            self.gain = requested
        return _limit(out, 0.65, self.CEILING)


def _limit(out, knee, ceiling):
    """Compress peaks on a private output buffer, leaving lower levels linear."""
    if np.max(np.abs(out)) > knee:
        mask = np.abs(out) > knee
        width = ceiling - knee
        magnitude = knee + width * np.tanh((np.abs(out[mask]) - knee) / width)
        out[mask] = np.copysign(magnitude, out[mask])
    return out


class OutputVolume:
    """Apply the user's gain after speech processing and in direct mode."""

    def __init__(self, rate, percent):
        self.ramp = max(1, round(rate * 0.006))
        self.current = self.target = self.factor(percent)
        self.remaining = 0

    @staticmethod
    def factor(percent):
        return min(200, max(0, percent)) / 100.0

    def process(self, audio, percent):
        target = self.factor(percent)
        if target != self.target:
            self.target = target
            self.remaining = self.ramp
        if not len(audio):
            return audio
        if not self.remaining and target == 1.0:
            return audio
        boosted = max(self.current, target) > 1.0
        out = audio * target
        if self.remaining:
            n = min(len(audio), self.remaining)
            end = self.current + (target - self.current) * n / self.remaining
            out[:n] = audio[:n] * np.linspace(self.current, end, n, endpoint=False, dtype="f")
            self.remaining -= n
            self.current = end if self.remaining else target
        # The automatic level already limits to .89. Keep that range intact.
        return _limit(out, AutoLevel.CEILING, 0.98) if boosted else out
