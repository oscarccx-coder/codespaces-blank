"""Native Qt startup tests without a model, microphone or hardware audio."""
import ast
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import Mock
import os
import time
import unittest
import wave

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from PySide6.QtCore import Qt
from PySide6.QtGui import QImage, QPainter, QShortcut, QKeySequence
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QWidget, QVBoxLayout, QPushButton
from apollo_startup import DURATION, StartupOverlay, startup_preferences, intro_enabled, startup_chime, paint_intro, core_destination, orbit_glyph, handoff_pose, live_handoff, REVEAL_START, CHIME_DURATION, FrameBuffers
from apollo_theme import Theme
from apollo_core_activity import CoreActivity
from apollo_home_core import ApolloCoreCanvas
from apollo_theme_ui import AppearancePage


def frame(t, theme):
    result = QImage(960, 600, QImage.Format_ARGB32_Premultiplied)
    result.fill(Qt.transparent)
    p = QPainter(result)
    paint_intro(p, 960, 600, t, theme)
    p.end()
    return result


def window_method(name, **scope):
    path = Path(__file__).resolve().parents[1] / "main.py"
    cls = next(n for n in ast.parse(path.read_text(encoding="utf-8")).body
               if isinstance(n, ast.ClassDef) and n.name == "ApolloWindow")
    method = next(n for n in cls.body if isinstance(n, ast.FunctionDef) and n.name == name)
    exec(compile(ast.Module(body=[method], type_ignores=[]), str(path), "exec"), scope)
    return scope[name]


class StartupTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def test_defaults_reduced_motion_and_manual_preview(self):
        self.assertEqual(startup_preferences({}), (True, True))
        self.assertEqual(startup_preferences(dict(startup_animation=False, startup_sound=False)), (False, False))
        self.assertFalse(intro_enabled({"core_reduced_motion": True}))
        self.assertFalse(intro_enabled({"startup_animation": False}))
        self.assertTrue(intro_enabled({"startup_animation": False}, replay=True))
        self.assertFalse(intro_enabled({"core_reduced_motion": True}, replay=True))
        self.assertTrue(intro_enabled(None))

    def test_timeline_and_all_colour_roles(self):
        early, orbit, front, final = [frame(t, Theme()) for t in (.3, 1.7, 2.8, DURATION)]
        self.assertNotEqual(early, orbit)
        self.assertNotEqual(orbit, front)
        self.assertEqual(final.pixelColor(480, 300).alpha(), 0)
        self.assertNotEqual(front, frame(2.8, Theme(accent="#4ca9ff")))
        self.assertNotEqual(orbit, frame(1.7, Theme(text="#b082ff")))
        self.assertNotEqual(orbit, frame(1.7, Theme(glow="#ffbd55")))
        self.assertNotEqual(front, frame(2.8, Theme(wave="#ff5577")))

    def test_wordmark_rolls_forward_and_fades_before_workspace_reveal(self):
        for index in range(6):
            a, opacity = orbit_glyph(index, 2.05)
            b, end_opacity = orbit_glyph(index, REVEAL_START)
            self.assertGreater(b,a)
            self.assertGreater(opacity,.95)
            self.assertEqual(end_opacity,0.)
        self.assertLess(orbit_glyph(5,2.5)[1], orbit_glyph(0,2.5)[1])

    def test_geometry_and_live_motion_match_before_reveal(self):
        host = QWidget(); self.addCleanup(host.close)
        host.resize(1200,800)
        canvas = ApolloCoreCanvas(host)
        canvas.setMinimumSize(0,0)
        canvas.setGeometry(32,60,900,500)
        canvas.show_side_labels = False
        canvas.expanded = True
        host.show()
        canvas.timer.stop()
        canvas.activity = CoreActivity("speaking","Speaking","Voice",.6,True)
        canvas._phase = 2.13
        canvas._ring_angle = 351.
        canvas._elapsed = 10.
        canvas._level = .6
        overlay = StartupOverlay(host,target=lambda:canvas)
        dest = live_handoff(canvas,overlay)
        for t in (REVEAL_START,REVEAL_START+.3,DURATION):
            pose,motion,glide = handoff_pose(host.width(),host.height(),t,dest)
            self.assertEqual(pose,dest.geometry)
            self.assertEqual(motion,dest.motion)
            self.assertEqual(glide,1.)
        # The fully aligned intro art must render exactly the same native core
        # as the live canvas; the remaining fade is purely a single UI layer.
        dpr = canvas.devicePixelRatioF()
        frame = QImage(round(1200*dpr),round(800*dpr),QImage.Format_ARGB32_Premultiplied)
        frame.setDevicePixelRatio(dpr)
        frame.fill(Qt.transparent)
        painter = QPainter(frame)
        buffers = FrameBuffers()
        paint_intro(painter,1200,800,REVEAL_START,Theme(),dest,buffers)
        painter.end()
        actual = canvas.grab().toImage().convertToFormat(QImage.Format_RGBA8888)
        aligned = buffers.art.toImage().copy(round(32*dpr),round(60*dpr),
                    actual.width(),actual.height()).convertToFormat(QImage.Format_RGBA8888)
        self.assertEqual(actual.size(),aligned.size())
        # Qt composites a transparent pixmap and an opaque widget with
        # slightly different rounding. Allow at most a few 8-bit levels.
        differences = [abs(a-b) for a,b in zip(bytes(actual.bits()),bytes(aligned.bits()))]
        self.assertLessEqual(max(differences), 3)
        self.assertLess(sum(differences)/len(differences), .02)
        overlay.finish(notify=False)

    def test_actual_overlay_skip_resize_finish_and_no_fullscreen_shortcut(self):
        host = QWidget()
        self.addCleanup(host.close)
        host.resize(900, 600)
        layout = QVBoxLayout(host)
        button = QPushButton("Existing workspace")
        layout.addWidget(button)
        host.show()
        button.setFocus()
        shortcut = QShortcut(QKeySequence("Escape"), host)
        unexpected = Mock()
        shortcut.activated.connect(unexpected)
        intro = StartupOverlay(host, Theme(), sound=False)
        complete = Mock()
        intro.finished.connect(complete)
        intro.begin()
        intro.begin()
        self.assertTrue(intro.timer.isActive())
        host.resize(1000, 650)
        self.app.processEvents()
        self.assertEqual(intro.geometry(), host.rect())
        self.assertTrue(intro.isVisible())
        QTest.keyClick(intro, Qt.Key_Escape)
        self.assertTrue(intro.done)
        self.assertFalse(intro.timer.isActive())
        self.assertFalse(intro.isVisible())
        complete.assert_called_once()
        unexpected.assert_not_called()

    def test_timed_finish_and_silent_shutdown(self):
        host = QWidget()
        self.addCleanup(host.close)
        host.show()
        overlay = StartupOverlay(host)
        complete = Mock()
        overlay.finished.connect(complete)
        overlay.begin()
        overlay.started = time.monotonic()-DURATION-.2
        overlay.tick()
        complete.assert_called_once()
        overlay.finish()
        complete.assert_called_once()
        closed = StartupOverlay(host)
        callback = Mock()
        closed.finished.connect(callback)
        closed.begin()
        closed.finish(notify=False)
        callback.assert_not_called()
        self.assertFalse(closed.timer.isActive())

    def test_live_canvas_handoff_matches_wallpaper(self):
        host = QWidget(); self.addCleanup(host.close)
        host.resize(1200, 800)
        canvas = ApolloCoreCanvas(host)
        canvas.wallpaper = True
        canvas.setGeometry(20, 30, 1000, 700)
        host.show()
        overlay = StartupOverlay(host, target=lambda: canvas)
        x, y, radius = core_destination(canvas, overlay)
        self.assertAlmostEqual(x, 630.)
        self.assertAlmostEqual(y, 374.)
        self.assertAlmostEqual(radius, 238.)
        overlay.finish(notify=False)

    def test_original_wav_is_bounded_and_starts_and_ends_quietly(self):
        import array
        import sys
        with TemporaryDirectory() as folder:
            path = Path(folder)/"effect.wav"
            startup_chime(path)
            with wave.open(str(path), "rb") as handle:
                self.assertEqual(handle.getnchannels(), 1)
                self.assertEqual(handle.getsampwidth(), 2)
                self.assertAlmostEqual(handle.getnframes()/handle.getframerate(), CHIME_DURATION, places=3)
                samples = array.array("h", handle.readframes(handle.getnframes()))
            if sys.byteorder != "little":
                samples.byteswap()
            self.assertEqual(samples[0], 0)
            self.assertLess(abs(samples[-1]), 20)
            self.assertGreater(max(abs(x) for x in samples), 1000)
            self.assertLess(max(abs(x) for x in samples), 16000)

    def test_appearance_controls_and_silent_preference(self):
        change, preview = Mock(), Mock()
        page = AppearancePage(Theme(), Mock(), startup_state=(True, False),
                              startup_change=change, startup_preview=preview)
        self.addCleanup(page.close)
        self.assertTrue(page.startup_animation.isChecked())
        self.assertFalse(page.startup_sound.isChecked())
        page.startup_sound.click()
        change.assert_called_once_with("startup_sound", True)
        next(b for b in page.findChildren(QPushButton) if b.text() == "Preview startup animation").click()
        preview.assert_called_once()

    def test_main_uses_current_theme_and_obeys_mute_and_reduced_motion(self):
        parent = QWidget()
        self.addCleanup(parent.close)
        theme = Theme(accent="#4ca9ff")
        owner = SimpleNamespace(_startup_overlay=None, _closing=False, ui_state={}, speech_muted=True,
                                speech_task=None, stt_task=None, chat_wake=SimpleNamespace(enabled=False),
                                chat_busy=False, centralWidget=lambda: parent,
                                theme_controller=SimpleNamespace(theme=theme), _startup_target=lambda: None)
        method = window_method("_prepare_startup_intro", intro_enabled=intro_enabled,
                               startup_preferences=startup_preferences, StartupOverlay=StartupOverlay)
        overlay = method(owner)
        self.assertEqual(overlay.theme, theme)
        self.assertFalse(overlay.sound_enabled)
        self.assertIs(method(owner), overlay)
        overlay.finish()
        self.assertIsNone(owner._startup_overlay)
        owner.ui_state["core_reduced_motion"] = True
        self.assertIsNone(method(owner, replay=True))


if __name__ == "__main__":
    unittest.main()
