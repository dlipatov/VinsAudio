"""Streaming DSP tests. Only the optional integration test needs model weights."""

import unittest
from types import SimpleNamespace
from unittest.mock import patch

import numpy as np

from vins_audio.config.paths import MODEL_DIR as ROOT
from vins_audio.models.denoising import DELAY, MODEL, Baseline, NoiseStage


class IdentitySession:
    def __init__(self):
        self.prev = [np.zeros((1, 1, 161, 2), "f") for _ in range(4)]

    def run(self, names, inputs):
        self.prev.append(inputs["spec"])
        return self.prev.pop(0), inputs["state_in"]


class NoiseTest(unittest.TestCase):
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
