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


    def test_draggable_ratios_and_splitter_positions(self):
        base = form.compute_layout(1220, 850)
        wider_left = form.compute_layout(1220, 850, left_ratio=0.40)
        wider_right = form.compute_layout(1220, 850, right_ratio=0.50)
        self.assertGreater(wider_left["left_w"], base["left_w"])
        self.assertGreater(wider_right["right_w"], base["right_w"])
        self.assertAlmostEqual(
            wider_left["split_left_x"], wider_left["left"][2] + 7)
        self.assertAlmostEqual(
            wider_right["split_right_x"], wider_right["form"][0] - 7)
        # Ratios are clamped so the center strip never collapses.
        lr, rr = form.adjust_panel_ratio(1220, "left", 0.95, 0.255, 0.365)
        layout = form.compute_layout(1220, 850, lr, rr)
        self.assertGreaterEqual(layout["form"][0] - layout["left"][2], 100)
        lr, rr = form.adjust_panel_ratio(1220, "right", 0.95, 0.255, 0.365)
        layout = form.compute_layout(1220, 850, lr, rr)
        self.assertGreaterEqual(layout["form"][0] - layout["left"][2], 100)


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
        try:
            self.root = tk.Tk()
        except tk.TclError as exc:
            # Headless CI (e.g. Linux without DISPLAY) cannot create windows.
            raise unittest.SkipTest("Tk display unavailable: %s" % exc)
        self.tmp = tempfile.TemporaryDirectory()
        self.prev_home = os.environ.get("RSH_HOME")
        os.environ["RSH_HOME"] = self.tmp.name
        self.prev_tray = gui.tray
        gui.tray = types.SimpleNamespace(TrayIcon=_FakeTray)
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

    def test_splitter_drag_persists_panel_ratios(self):
        from agent_ssh import util

        class _Event:
            pass

        before = self.app._layout["left_w"]
        ev = _Event()
        ev.x = int(self.app._layout["split_left_x"] * self.app._scale)
        ev.y = 400
        self.app._on_canvas_press(ev)
        ev.x = int((self.app._layout["split_left_x"] + 60) * self.app._scale)
        self.app._on_canvas_drag(ev)
        self.app._on_canvas_release(ev)

        self.assertGreater(self.app._layout["left_w"], before)
        saved = util.read_json(util.app_path("ui.json"), {})
        self.assertGreater(saved["panel_left_ratio"], form.DEFAULT_LEFT_RATIO)

    def test_left_drag_then_right_drag_and_lost_release_recovery(self):
        class _Event:
            state = 0

        def ev(x, y, state=0):
            e = _Event()
            e.x = int(x)
            e.y = int(y)
            e.state = state
            return e

        # Drag the left divider, release, then drag the right one.
        left_x = self.app._layout["split_left_x"] * self.app._scale
        self.app._on_canvas_press(ev(left_x, 400))
        self.app._on_canvas_drag(ev(left_x + 50, 400))
        self.app._on_canvas_release(ev(left_x + 50, 400))
        self.assertIsNone(self.app._drag_split)
        right_x = self.app._layout["split_right_x"] * self.app._scale
        self.app._on_canvas_press(ev(right_x, 400))
        self.assertEqual(self.app._drag_split, "right")
        before = self.app._layout["right_w"]
        self.app._on_canvas_drag(ev(right_x - 60, 400))
        self.app._on_canvas_release(ev(right_x - 60, 400))
        self.assertGreater(self.app._layout["right_w"], before)

        # Lost <ButtonRelease-1>: a plain motion without Button1 settles it.
        left_x = self.app._layout["split_left_x"] * self.app._scale
        self.app._on_canvas_press(ev(left_x, 400))
        self.assertEqual(self.app._drag_split, "left")
        self.app._on_canvas_motion(ev(left_x, 400, state=0))
        self.assertIsNone(self.app._drag_split)

    def test_background_caches_avoid_repeated_composition(self):
        if not gui._PIL_OK:
            self.skipTest("Pillow not installed (background compositing disabled)")
        calls = {"full": 0, "fast": 0}
        orig_full = self.app._compose_background
        orig_fast = self.app._background_photo_fast

        def full(w, h):
            calls["full"] += 1
            return orig_full(w, h)

        def fast(w, h):
            calls["fast"] += 1
            return orig_fast(w, h)

        self.app._compose_background = full
        self.app._background_photo_fast = fast
        self.app._bg_final = None
        self.app._bg_base_photo = None
        self.app._bg_base_photo_key = None
        self.app._apply_canvas_size(1220, 850, fast=False)
        self.app._apply_canvas_size(1220, 850, fast=False)
        self.assertEqual(calls["full"], 1)
        # Drag frames reuse the cached wallpaper base instead of recomposing.
        self.app._apply_canvas_size(1220, 850, fast=True)
        self.app._apply_canvas_size(1220, 850, fast=True)
        self.assertEqual(calls["fast"], 1)
        self.assertEqual(calls["full"], 1)


if __name__ == "__main__":
    unittest.main()
