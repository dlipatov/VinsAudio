"""Exercise the actual switch without opening audio devices."""

import tkinter as tk
import unittest
from types import SimpleNamespace

from vins_audio.ui.widgets import ModeSwitch


class ModeSwitchTest(unittest.TestCase):
    def setUp(self):
        self.root = tk.Tk()
        self.root.withdraw()
        self.addCleanup(self.root.destroy)
        self.value = tk.BooleanVar(self.root)
        self.changes = []
        self.switch = ModeSwitch(self.root, self.value, lambda: self.changed())

    def changed(self):
        self.changes.append(self.value.get())
        self.switch.sync(animate=True)

    def gesture(self, start, end):
        self.switch.begin(SimpleNamespace(x=start))
        self.switch.drag(SimpleNamespace(x=end))
        self.switch.release(SimpleNamespace(x=end))

    def test_exactly_one_change_per_transition(self):
        self.switch.choose(False)
        self.gesture(8, 8)
        self.switch.choose(True)
        self.gesture(50, 5)
        self.assertEqual(self.changes, [True, False])

    def test_drag_both_directions(self):
        self.gesture(4, 80)
        self.assertTrue(self.value.get())
        self.switch.draw(1.0)
        self.gesture(80, 4)
        self.assertFalse(self.value.get())

    def test_disabled_during_drag(self):
        self.switch.begin(SimpleNamespace(x=10))
        self.switch.set_enabled(False)
        self.switch.release(SimpleNamespace(x=60))
        self.switch.choose(True)
        self.gesture(5, 5)
        self.assertFalse(self.changes)
        self.switch.set_enabled(True)
        self.switch.choose(True)
        self.assertEqual(self.changes, [True])

    def test_stop_reset_does_not_send_an_extra_command(self):
        self.switch.choose(True)
        self.value.set(False)
        self.switch.sync()
        self.assertEqual(self.switch.position, 0)
        self.assertEqual(self.changes, [True])
