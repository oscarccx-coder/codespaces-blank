import os
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from apollo_theme import Theme, PRESETS, tint


class ThemeTests(unittest.TestCase):
    def test_original_untouched(self):
        source = "QWidget { color:#d9f5ef; background:#07191a; } QFrame { background:rgba(46, 219, 194, 32); }"
        self.assertEqual(Theme().stylesheet(source), source)

    def test_validation_and_persistence(self):
        theme = Theme.from_state({"accent": "#AABBCC", "text": "invalid", "wave": "#ffaa21"})
        self.assertEqual(theme, Theme("#aabbcc", None, None, "#ffaa21"))
        self.assertEqual(Theme.from_state(theme.to_state()), theme)
        self.assertEqual(Theme.from_state("corrupt"), Theme())

    def test_roles_and_preservation(self):
        theme = Theme("#4ca9ff", "#ff5577", "#ffbd55", "#b082ff")
        stylesheet = "QWidget {background:#07191a; color:#d9f5ef; border:1px solid #135a53;}"
        expected = ("QWidget {background:" + theme.color("#07191a") + "; color:" +
                    theme.color("#d9f5ef", "text") + "; border:1px solid " + theme.color("#135a53") + ";}")
        self.assertEqual(theme.stylesheet(stylesheet), expected)
        self.assertEqual(theme.color("#ff6969"), "#ff6969")
        self.assertEqual(theme.color("#4cff9b"), "#4cff9b")
        self.assertEqual(theme.color("#ffffff"), "#ffffff")
        self.assertNotEqual(theme.color("#65ff9c", "wave"), theme.color("#65ff9c", "glow"))

    def test_alpha_and_html_content(self):
        theme = Theme("#b082ff")
        source = '<div style="color:#d9f5ef; background:rgba(46, 219, 194, 32)">#d9f5ef <a href="https://example.test/#d9f5ef">URL</a></div>'
        result = theme.html(source)
        self.assertIn("32)", result)
        self.assertIn('>#d9f5ef <a href="https://example.test/#d9f5ef">', result)
        self.assertNotIn('style="color:#d9f5ef', result)
        literal = 'Here is style="color:#d9f5ef" as plain text.'
        self.assertEqual(theme.html(literal), literal)

    def test_all_presets_keep_luminance_order(self):
        for value in PRESETS.values():
            theme = Theme(value)
            def brightness(color):
                rgb = [int(color[i:i+2], 16) for i in (1,3,5)]
                return sum(rgb)
            self.assertGreater(brightness(theme.color("#d9f5ef", "text")), brightness(theme.color("#07191a")))


try:
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtWidgets import QApplication, QWidget, QLabel
    from PySide6.QtTest import QTest
    from apollo_theme_ui import ThemeController, AppearancePage
    from apollo_home_core import ApolloCoreCanvas
    QT_AVAILABLE = True
except ImportError:
    QT_AVAILABLE = False


@unittest.skipUnless(QT_AVAILABLE, "PySide6 not installed")
class QtThemeTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def test_widget_restyle_reset_and_canvas(self):
        window = QWidget()
        controller = ThemeController(window, Theme())
        label = QLabel("Status", window)
        source = "color:#d9f5ef; background:#07191a;"
        label.setStyleSheet(source)
        canvas = ApolloCoreCanvas(window)
        canvas.resize(300, 280)
        window.show()
        self.app.processEvents()
        blue = Theme("#4ca9ff")
        controller.refresh(blue)
        self.assertEqual(label.styleSheet(), blue.stylesheet(source))
        self.assertEqual(canvas._theme, blue)
        self.assertFalse(canvas.grab().isNull())
        # Local styles generated later must be themed and stay reversible.
        new_style = "color:#8be6d4;"
        label.setStyleSheet(new_style)
        # Restyling happens on a queued Qt polish event. Pump the actual event
        # loop rather than assuming one processEvents call drains every timer.
        for _ in range(20):
            if label.styleSheet() == blue.stylesheet(new_style):
                break
            QTest.qWait(25)
        self.assertEqual(label.styleSheet(), blue.stylesheet(new_style))
        controller.refresh(Theme("#b082ff"))
        controller.refresh(Theme())
        self.assertEqual(label.styleSheet(), new_style)
        self.assertEqual(canvas._theme, Theme())
        window.close()
        controller._app.removeEventFilter(controller)

    def test_appearance_presets_and_reset(self):
        applied = []
        page = AppearancePage(Theme(), applied.append)
        page.presets.setCurrentIndex(1)
        self.assertEqual(applied[-1], Theme("#4ca9ff"))
        page._change("wave", "#ffbd55")
        self.assertEqual(applied[-1].wave, "#ffbd55")
        page._set_theme(Theme())
        self.assertEqual(applied[-1], Theme())


if __name__ == "__main__":
    unittest.main()
