"""Streaming DSP tests. Only the optional integration test needs model weights."""

import unittest
from types import SimpleNamespace
from unittest.mock import patch

import numpy as np

from vins_audio.audio.pipeline import Isolation
from vins_audio.config.paths import MODEL_DIR as ROOT
from vins_audio.models.denoising import DELAY, MODEL, VOICE_DELAY, Baseline, NoiseStage


class IdentitySession:
    def __init__(self):
        self.prev = [np.zeros((1, 1, 161, 2), "f") for _ in range(4)]

    def run(self, names, inputs):
        self.prev.append(inputs["spec"])
        return self.prev.pop(0), inputs["state_in"]


class NoiseTest(unittest.TestCase):
    def test_voice_grid_holds_all_remainders_without_losing_samples(self):
        rng = np.random.default_rng(42)
        sizes = [128] * 5 + [384, 768, 0] + list(128 * rng.integers(1, 10, 64))
        sizes += [128] * 10
        x = rng.standard_normal(sum(sizes)).astype("f") * 0.03
        x[-1280:] = 0
        self.assertEqual(VOICE_DELAY, 928)
        net = Baseline.__new__(Baseline)
        net.delay = VOICE_DELAY
        net.session = IdentitySession()
        net.initial = np.empty(0)
        net.reset()
        output = []
        for i, block in enumerate(np.split(x, np.cumsum(sizes[:-1]))):
            part = net.process(block, (0, 100, 50, 75)[i % 4])
            self.assertEqual(part.shape, block.shape)
            output.append(part)
        expected = np.pad(x, (VOICE_DELAY, 0))[: len(x)]
        np.testing.assert_allclose(np.concatenate(output), expected, atol=1e-6)
        with self.assertRaises(ValueError):
            net.process(x[:127], 50)

    def test_alignment_and_slider_share_one_timeline(self):
        # Produce zero wet samples, so each ramp can be verified independently.
        net = Baseline.__new__(Baseline)
        net.initial = np.empty(0)
        net.delay = VOICE_DELAY
        net.frame = lambda _: np.zeros(160, "f")
        net.reset()
        source = np.linspace(-0.4, 0.4, 128 + 384 * 8, dtype="f")
        dry = np.pad(source, (VOICE_DELAY, 0))
        previous = 0.5
        pos = 0
        for i, percent in enumerate((50, 50, 50, 100, 25, 0, 75, 50, 50)):
            end = pos + (128 if not i else 384)
            ramp = np.linspace(previous, percent / 100, end - pos, dtype="f")
            y = net.process(source[pos:end], percent)
            np.testing.assert_allclose(y, dry[pos:end] * (1 - ramp), atol=1e-7)
            previous = percent / 100
            pos = end

    def test_offline_trim_matches_the_selected_stage(self):
        pipeline = Isolation(None, None, 48000, 44100)
        self.assertEqual(pipeline.latency_ms, 1)
        pipeline.noise = NoiseStage(ROOT, SimpleNamespace(value=50))
        self.assertEqual(pipeline.latency_ms, 59)

    def test_alignment_and_chunking(self):
        for strength in [0, 75, 100]:
            net = Baseline.__new__(Baseline)
            net.session = IdentitySession()
            net.initial = np.empty(0)
            net.reset()
            x = np.random.default_rng(42).standard_normal(16000).astype("f") * 0.03
            sizes = [128, 384, 384, 384, 1, 768, 39] * 6
            chunks = np.split(x, np.cumsum(sizes))
            output = [net.process(part, strength) for part in chunks]
            self.assertEqual([len(a) for a in output], [len(a) for a in chunks])
            expected = np.pad(x, (DELAY, 0))[: len(x)]
            np.testing.assert_allclose(np.concatenate(output), expected, atol=1e-6)

    def test_slider_uses_ramp(self):
        net = Baseline.__new__(Baseline)
        net.mix = None
        x = np.ones(384, "f")
        y = np.zeros_like(x)
        np.testing.assert_allclose(net.blend(x, y, 75), 0.25)
        ramp = net.blend(x, y, 100)
        self.assertAlmostEqual(ramp[0], 0.25)
        self.assertEqual(ramp[-1], 0.0)
        self.assertTrue(np.all(np.diff(ramp) <= 0.0))

    def test_no_model_in_off_mode(self):
        strength = SimpleNamespace(value=0)
        stage = NoiseStage(ROOT, strength)
        with patch("vins_audio.models.denoising.Baseline") as model:
            self.assertIsNone(stage.start())
            model.assert_not_called()
            strength.value = 80
            self.assertIs(stage.start(), stage)
            x = np.ones(160, "f")
            model.return_value.process.side_effect = RuntimeError("failed")
            self.assertIs(stage.process(x), x)
            self.assertTrue(stage.error)
            model.side_effect = ValueError("bad file")
            self.assertIsNone(stage.start())
            self.assertEqual(stage.error, "bad file")

    @unittest.skipUnless((ROOT / MODEL).is_file(), "DPDFNet weights are optional")
    def test_real_model_reset(self):
        net = Baseline(ROOT / MODEL)
        t = np.arange(6000) / 16000
        x = (0.15 * np.sin(2 * np.pi * 245 * t)).astype("f")
        y = net.process(x, 100)
        self.assertTrue(np.all(np.isfinite(y)))
        net.reset()
        z = np.concatenate([net.process(a, 100) for a in np.array_split(x, 11)])
        np.testing.assert_allclose(y, z, atol=1e-5)

    @unittest.skipUnless((ROOT / MODEL).is_file(), "DPDFNet weights are optional")
    def test_voice_stage_matches_arbitrary_chunk_decoder_after_alignment(self):
        reference = Baseline(ROOT / MODEL)
        strength = SimpleNamespace(value=50)
        stage = NoiseStage(ROOT, strength)
        rng = np.random.default_rng(81)
        for first, block in ((128, 384), (384, 768)):
            for percent in (50, 75, 100):
                strength.value = percent
                self.assertIs(stage.start(), stage)
                self.assertEqual(stage.latency_ms, 58.0)
                reference.reset()
                frames = [rng.normal(0, 0.03, n).astype("f") for n in [first] + [block] * 8]
                frames.extend([np.zeros(block, "f")] * 4)
                expected = np.concatenate([reference.process(x, percent) for x in frames])
                actual = np.concatenate([stage.process(x) for x in frames])
                self.assertFalse(stage.error)
                self.assertEqual(len(expected), len(actual))
                np.testing.assert_array_equal(actual[:-32], expected[32:])
