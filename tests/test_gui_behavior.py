"""Offline tests for the launcher layout and close-to-tray behavior."""

from __future__ import annotations

import os
import queue
import tempfile
import types
import unittest

from agent_ssh import form

try:
    import tkinter as tk
    from agent_ssh import gui

    _TK_OK = True
except Exception:  # pragma: no cover - CI without Tk
    _TK_OK = False


class ComputeLayoutTests(unittest.TestCase):
    def test_side_panels_grow_with_window_width(self):
        narrow = form.compute_layout(900, 820)
        base = form.compute_layout(1220, 850)
        wide = form.compute_layout(1800, 850)

        def widths(layout):
            return (layout["left"][2] - layout["left"][0],
                    layout["form"][2] - layout["form"][0])

        self.assertLess(widths(narrow)[0], widths(base)[0])
        self.assertLess(widths(narrow)[1], widths(base)[1])
        self.assertGreater(widths(wide)[0], widths(base)[0])
        self.assertGreater(widths(wide)[1], widths(base)[1])

    def test_center_wallpaper_strip_and_vertical_stack(self):
        for w in (900, 1080, 1220, 1600, 2400):
            layout = form.compute_layout(w, 850)
            self.assertGreaterEqual(layout["form"][0] - layout["left"][2], 100)
            self.assertLess(layout["left"][2], layout["form"][0])
            self.assertGreater(layout["log"][1], layout["left"][3])
            self.assertEqual(layout["left"][0], layout["margin"])
            self.assertEqual(layout["form"][2], w - layout["margin"])


class _FakeTray:
    def __init__(self, icon_path, tooltip=""):
        self.events = queue.Queue()
        self.started = False
        self.stopped = False

    def start(self):
        self.started = True
        return True

    def stop(self):
        self.stopped = True


@unittest.skipUnless(_TK_OK, "Tkinter not available")
class CloseBehaviorTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.prev_home = os.environ.get("RSH_HOME")
        os.environ["RSH_HOME"] = self.tmp.name
        self.prev_tray = gui.tray
        gui.tray = types.SimpleNamespace(TrayIcon=_FakeTray)
        self.root = tk.Tk()
        self.app = gui.LauncherApp(self.root)
        self.app._apply_canvas_size(1220, 850)

    def tearDown(self):
        try:
            self.app.quit_app()
        except Exception:
            pass
        try:
            self.root.destroy()
        except Exception:
            pass
        gui.tray = self.prev_tray
        if self.prev_home is None:
            os.environ.pop("RSH_HOME", None)
        else:
            os.environ["RSH_HOME"] = self.prev_home
        self.tmp.cleanup()

    def test_first_close_asks_remembers_and_tray_events(self):
        self.assertEqual(self.app._read_close_behavior(), "ask")
        self.app._ask_close_behavior = lambda: None  # cancel
        self.app.on_request_close()
        self.assertFalse(self.app.closing)
        self.assertIsNone(self.app._tray)

        self.app._ask_close_behavior = lambda: gui.CLOSE_TRAY
        self.app.on_request_close()
        self.assertFalse(self.app.closing)
        self.assertIsNotNone(self.app._tray)
        self.assertTrue(self.app._tray.started)
        self.assertEqual(self.app._read_close_behavior(), "tray")

        # Second close must not ask again.
        self.app._ask_close_behavior = lambda: self.fail("should not ask again")
        self.app.on_request_close()
        self.assertFalse(self.app.closing)

        self.app._tray.events.put("show")
        self.app._drain_tray_events()
        self.assertFalse(self.app.closing)

        tray_obj = self.app._tray
        tray_obj.events.put("quit")
        self.app._drain_tray_events()
        self.assertTrue(self.app.closing)
        self.assertTrue(tray_obj.stopped)
        self.assertIsNone(self.app._tray)

    def test_settings_can_change_close_behavior(self):
        self.app._set_close_behavior(gui.CLOSE_QUIT)
        self.assertEqual(self.app._read_close_behavior(), "quit")
        self.app._ask_close_behavior = lambda: self.fail("should not ask")
        self.app.on_request_close()
        self.assertTrue(self.app.closing)
        self.app._set_close_behavior(gui.CLOSE_ASK)
        self.assertEqual(self.app._read_close_behavior(), "ask")


if __name__ == "__main__":
    unittest.main()
