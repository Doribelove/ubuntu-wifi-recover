import os
import time
import tkinter as tk
import unittest
from dataclasses import replace
from unittest.mock import patch

from wifi_recover.config import Config
from wifi_recover.gui import App, State

from .test_policy import AP, DOWN, ONLINE


def demo_state(view=ONLINE):
    return State(("wlp2s0",), view, "rtl8822ce", True, Config("wlp2s0", "rtl8822ce", True))


@unittest.skipUnless(os.environ.get("DISPLAY") or os.name == "nt", "Needs a desktop or xvfb-run")
class GuiTests(unittest.TestCase):
    def setUp(self):
        self.root = tk.Tk()
        self.root.withdraw()
        self.operations = []

        def fake(iface, operation, uuid):
            self.operations.append((iface, operation, uuid))
            view = replace(DOWN, phase="paused") if operation == "disconnect" else ONLINE
            return demo_state(view), ""

        self.app = App(self.root, backend=fake)
        self.addCleanup(self.app.close)
        self.flush()

    def flush(self):
        deadline = time.monotonic() + 4
        while self.app.busy and time.monotonic() < deadline:
            self.root.update()
            time.sleep(0.01)
        self.assertFalse(self.app.busy)
        self.assertIsNotNone(self.app.state)

    def test_gui_buttons(self):
        self.assertEqual(self.app.profile.get(), AP.name)
        self.assertEqual(self.app.device.get(), "wlp2s0")
        self.app.buttons["reconnect"].invoke()
        self.flush()
        self.assertEqual(self.operations[-1], ("wlp2s0", "reconnect", AP.uuid))
        with patch("wifi_recover.gui.messagebox.askyesno", return_value=False):
            self.app.buttons["disconnect"].invoke()
            self.assertEqual(len(self.operations), 2)
        with patch("wifi_recover.gui.messagebox.askyesno", return_value=True):
            self.app.buttons["disconnect"].invoke()
            self.flush()
        self.assertEqual(self.operations[-1], ("wlp2s0", "disconnect", ""))
        self.assertEqual(self.app.buttons["disconnect"].cget("state"), "disabled")
        self.app.buttons["connect"].invoke()
        self.flush()
        self.assertEqual(self.operations[-1], ("wlp2s0", "connect", AP.uuid))
        self.app.switch.invoke()
        self.flush()
        self.assertEqual(self.operations[-1][1], "disable")

    def test_status_and_size(self):
        self.root.update_idletasks()
        self.assertIn("已连接", self.app.indicator.cget("text"))
        self.assertIn("运行中", self.app.service_title.cget("text"))
        self.assertLess(self.root.winfo_reqwidth(), 950)
        self.assertLess(self.root.winfo_reqheight(), 800)
