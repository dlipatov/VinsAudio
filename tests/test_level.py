import tempfile
import tkinter as tk
import unittest
from types import SimpleNamespace
from unittest.mock import patch

import numpy as np

from vins_audio import RELEASE
from vins_audio.audio.playback import Output
from vins_audio.processing.gain import AutoLevel, OutputVolume
from vins_audio.profiles.storage import Profiles
from vins_audio.ui import window as window_module
from vins_audio.ui.widgets import ModeSwitch


class LevelTests(unittest.TestCase):
    def setUp(self):
        self.rate = 48000
        self.sine = np.sin(np.arange(1152) * 2 * np.pi * 250 / self.rate).astype("f")
        self.level = AutoLevel(self.rate)

    def settle(self, amplitude):
        for _ in range(50):
            y = self.level.process(self.sine * amplitude)
        return y

    def test_quiet_and_loud_speech(self):
        for amplitude in (0.012, 0.85):
            y = self.settle(amplitude)
            self.assertAlmostEqual(float(np.sqrt(np.mean(y * y))), 0.1, places=3)

    def test_pauses_and_gain_limit(self):
        self.settle(0.006)
        self.assertAlmostEqual(self.level.gain_db, 24.0, places=2)
        y = self.settle(0.0001)
        self.assertLess(float(np.max(np.abs(y))), 0.000101)
        self.assertFalse(self.settle(0).any())

    def test_transient_and_no_delay(self):
        self.settle(0.01)
        sudden = np.zeros(1058, dtype="f")
        sudden[[0, 3, 900]] = [1.0, -1.0, 1.0]
        y = self.level.process(sudden)
        self.assertEqual(y.shape, sudden.shape)
        np.testing.assert_array_equal(np.flatnonzero(y), np.flatnonzero(sudden))
        self.assertLessEqual(float(np.max(abs(y))), 0.891)
        self.assertTrue(np.all(np.isfinite(y)))

    def test_switch_off(self):
        self.settle(0.01)
        src = self.sine * 0.01
        ramp = self.level.process(src, False)
        np.testing.assert_array_equal(ramp[300:], src[300:])
        self.assertIs(self.level.process(src, False), src)
        self.assertEqual(self.level.gain_db, 0)
        self.assertGreater(self.level.process(src).max(), src.max())

    def test_manual_volume(self):
        src = self.sine * 0.1
        self.assertIs(OutputVolume(self.rate, 100).process(src, 100), src)
        for percent in (0, 50, 150, 200):
            out = OutputVolume(self.rate, percent).process(src, percent)
            np.testing.assert_allclose(out, src * (percent / 100), atol=1e-7)
        loud = OutputVolume(self.rate, 200).process(self.sine, 200)
        self.assertLess(float(np.max(abs(loud))), 0.981)
        self.assertGreater(float(np.max(loud)), 0.95)

    def test_volume_ramp_across_short_blocks(self):
        v = OutputVolume(self.rate, 100)
        x = np.full(120, 0.25, dtype="f")
        out = np.concatenate([v.process(x, 0) for _ in range(3)])
        np.testing.assert_allclose(out[:288], np.linspace(0.25, 0, 288, endpoint=False), atol=1e-6)
        self.assertFalse(out[288:].any())
        self.assertEqual(len(out), 360)
        self.assertEqual(v.process(x, 100)[0], 0.0)

    def test_automatic_and_manual_levels_are_exclusive(self):

        auto = SimpleNamespace(value=True)
        manual = SimpleNamespace(value=0)
        output = Output(SimpleNamespace(value=0), auto, volume=manual)
        self.assertEqual(output.level_settings(), (True, 100))
        manual.value = 145
        self.assertEqual(output.level_settings(), (True, 100))
        auto.value = False
        self.assertEqual(output.level_settings(), (False, 145))
        auto.value = True
        self.assertEqual(output.level_settings(), (True, 100))

    def test_profile_and_live_switch(self):
        # Exercise the actual window with only a temporary settings file.

        with tempfile.TemporaryDirectory() as temp:
            config = Profiles(temp)
            config.select("USB", "Steam", "", noise=False)
            original = dict(config.load(), volume="80")
            win = tk.Tk()
            win.withdraw()
            self.addCleanup(win.destroy)

            def children(parent):
                for child in parent.winfo_children():
                    yield child
                    yield from children(child)

            def check():
                self.assertEqual(win.title(), f"VINS Audio {RELEASE}")
                texts = [
                    w.cget("text") for w in children(win) if isinstance(w, (tk.Label, tk.ttk.Label))
                ]
                self.assertIn("VINS", texts)
                self.assertIn("VINS Engine", texts)
                self.assertTrue(any("VINS Microphone" in s for s in texts))
                direct, level, noise = [w for w in children(win) if isinstance(w, ModeSwitch)]
                self.assertTrue(level.value.get())
                volume, slider = [w for w in children(win) if isinstance(w, tk.ttk.Scale)]
                self.assertEqual(volume.get(), 80)
                (reset,) = [
                    w
                    for w in children(win)
                    if isinstance(w, tk.ttk.Button) and w.cget("text") == "Сброс"
                ]
                self.assertTrue(slider.instate(["disabled"]))
                self.assertTrue(volume.instate(["disabled"]))
                self.assertTrue(reset.instate(["disabled"]))
                level.choose(False)
                self.assertTrue(volume.instate(["!disabled"]))
                self.assertTrue(reset.instate(["!disabled"]))
                self.assertEqual(config.load(), dict(original, auto_level="off"))
                direct.choose(True)
                self.assertFalse(level.enabled)
                self.assertFalse(noise.enabled)
                self.assertTrue(volume.instate(["!disabled"]))
                volume.set(0)
                reset.invoke()
                self.assertEqual(volume.get(), 80)
                direct.choose(False)
                level.choose(True)
                self.assertEqual(config.load(), dict(original, auto_level="on"))
                self.assertTrue(volume.instate(["disabled"]))
                level.choose(False)
                volume.set(145)
                level.choose(True)
                reset.invoke()
                self.assertEqual(volume.get(), 145)
                self.assertTrue(volume.instate(["disabled"]))
                noise.choose(True)
                self.assertTrue(slider.instate(["!disabled"]))
                slider.set(58)
                self.assertEqual(config.load()["noise"], "on")
                direct.choose(True)
                self.assertTrue(slider.instate(["disabled"]))
                direct.choose(False)
                noise.choose(False)
                level.choose(False)
                self.assertEqual(volume.get(), 145)
                self.assertEqual(config.load()["intensity"], "58")
                self.assertEqual(config.load()["volume"], "145")
                self.assertEqual(config.load()["noise"], "off")

            catalog = SimpleNamespace(mics={"USB": 0}, routes={"Steam": 1})
            window = window_module.window
            with (
                patch.dict(window.__globals__, profiles=config, devices=lambda: catalog),
                patch.object(tk, "Tk", return_value=win),
                patch.object(win, "mainloop", check),
                patch.object(win, "deiconify"),
                patch.object(win, "state"),
            ):
                window(False, SimpleNamespace(requested=lambda: False), lambda _: None)
