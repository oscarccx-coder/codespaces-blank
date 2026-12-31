"""Splash and owner audio regressions; no live AI or hardware audio required."""
import ast
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path
import tempfile
from types import ModuleType
import unittest
from unittest.mock import Mock, patch
import wave

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from PySide6.QtCore import Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QWidget, QPushButton
from apollo_splash import ApolloSplash, saved_theme
from apollo_startup_audio import (
    available_custom_sound, custom_sound_path, install_custom_sound,
    reset_custom_sound, validate_sound,
)
from apollo_startup import StartupSound
from apollo_theme import Theme
from apollo_theme_ui import AppearancePage
import apollo_startup
import apollo_theme_ui

ROOT = Path(__file__).resolve().parents[1]


def make_wav(path, channels=1, width=2, rate=22050, frames=1000):
    with wave.open(str(path), "wb") as handle:
        handle.setnchannels(channels)
        handle.setsampwidth(width)
        handle.setframerate(rate)
        handle.writeframes(bytes(frames * channels * width))


class CustomAudioTests(unittest.TestCase):
    def test_install_validate_reset_and_invalid_replacement(self):
        with tempfile.TemporaryDirectory() as temp:
            base = Path(temp)
            source = base / "owner sound.WAV"
            make_wav(source)
            self.assertIsNone(available_custom_sound(base))
            target = install_custom_sound(source, base)
            self.assertEqual(target, custom_sound_path(base))
            self.assertEqual(source.read_bytes(), target.read_bytes())
            self.assertEqual(available_custom_sound(base), target)
            self.assertEqual(install_custom_sound(target, base), target)
            invalid = base / "incorrect.wav"
            invalid.write_bytes(b"not valid WAV")
            with self.assertRaises(ValueError):
                install_custom_sound(invalid, base)
            self.assertEqual(target.read_bytes(), source.read_bytes())
            target.write_bytes(b"damaged")
            self.assertIsNone(available_custom_sound(base))
            reset_custom_sound(base)
            self.assertFalse(target.exists())
            self.assertTrue(source.exists())
            reset_custom_sound(base)

    def test_unsupported_channels_and_truncated_audio(self):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "test.wav"
            make_wav(path, channels=3)
            with self.assertRaises(ValueError):
                validate_sound(path)
            make_wav(path)
            path.write_bytes(path.read_bytes()[:-5])
            with self.assertRaises(ValueError):
                validate_sound(path)

    def test_storage_is_local_and_ignored(self):
        self.assertEqual(custom_sound_path(ROOT), ROOT / "storage/media/startup/startup.wav")
        self.assertIn("apollo_ui/storage/", (ROOT.parent / ".gitignore").read_text(encoding="utf-8"))


class SplashTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def test_saved_theme_corrupt_state_falls_back_and_screen_hands_off(self):
        with tempfile.TemporaryDirectory() as temp:
            base = Path(temp)
            path = base / "storage/state/ui_state.json"
            path.parent.mkdir(parents=True)
            path.write_text("invalid")
            self.assertEqual(saved_theme(base), Theme())
            path.write_text('{"appearance":{"accent":"#4ca9ff"}}')
            self.assertEqual(saved_theme(base).accent, "#4ca9ff")
            splash = ApolloSplash(base)
            splash.show()
            splash.stage("Preparing Apollo workspace…")
            self.assertTrue(splash.isVisible())
            self.assertGreater(splash.size().width(), 100)
            self.assertLessEqual(splash.size().width(), 600)
            self.assertFalse(splash.grab().isNull())
            QTest.mouseClick(splash, Qt.LeftButton)
            self.assertTrue(splash.isVisible())
            host = QWidget()
            host.show()
            self.app.processEvents()
            splash.finish(host)
            self.assertFalse(splash.isVisible())
            self.assertTrue(host.isVisible())
            host.close()

    def test_custom_audio_is_selected_without_regenerating_original(self):
        from unittest.mock import MagicMock
        with tempfile.TemporaryDirectory() as temp:
            base = Path(temp)
            path = custom_sound_path(base)
            path.parent.mkdir(parents=True)
            make_wav(path)
            owner = QWidget()
            effect = MagicMock()
            sound_type = MagicMock(return_value=effect)
            # QtMultimedia is optional on headless Linux. Inject the imported
            # module, not a hardware-dependent PySide attribute.
            multimedia = ModuleType("PySide6.QtMultimedia")
            multimedia.QSoundEffect = sound_type
            with patch.object(apollo_startup, "available_custom_sound", return_value=path), \
                    patch.object(apollo_startup, "startup_chime") as original, \
                    patch.dict(sys.modules, {"PySide6.QtMultimedia": multimedia}):
                sound = StartupSound(owner, __import__("time").monotonic())
                original.assert_not_called()
                self.assertTrue(Path(effect.setSource.call_args.args[0].toLocalFile()).samefile(path))
                sound.stop()
                effect.stop.assert_called_once()
            owner.close()

    def test_appearance_import_button_and_status(self):
        with tempfile.TemporaryDirectory() as temp:
            base = Path(temp)
            source = base / "custom.wav"
            make_wav(source)
            with patch.object(apollo_theme_ui, "available_custom_sound",
                              side_effect=lambda: available_custom_sound(base)), \
                    patch.object(apollo_theme_ui, "custom_sound_path",
                                 side_effect=lambda: custom_sound_path(base)), \
                    patch.object(apollo_theme_ui, "install_custom_sound",
                                 side_effect=lambda filename: install_custom_sound(filename, base)), \
                    patch.object(apollo_theme_ui.QFileDialog, "getOpenFileName", return_value=(str(source), "")):
                page = AppearancePage(Theme(), Mock(), startup_state=(True, True), startup_change=Mock())
                self.assertIn("original", page.sound_source.text())
                next(b for b in page.findChildren(QPushButton) if b.text().startswith("Import custom")).click()
                self.assertEqual(page.sound_source.text(), "Sound source: custom startup.wav")
                page.close()


class WiringTests(unittest.TestCase):
    def test_real_launcher_bootstraps_before_loading_a_stub_workspace(self):
        # A fresh process is important: Qt permits only one QApplication.
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            for name in ("launch_apollo.pyw", "apollo_splash.py", "apollo_theme.py",
                         "apollo_core_render.py", "apollo_startup_audio.py"):
                shutil.copy2(ROOT / name, root / name)
            (root / "main.py").write_text(
                "from PySide6.QtWidgets import QApplication, QWidget\n"
                "from pathlib import Path\n"
                "def main(*, app, splash):\n"
                "    assert app is QApplication.instance()\n"
                "    assert splash.isVisible()\n"
                "    assert Path('storage/media/startup').is_dir()\n"
                "    host = QWidget(); host.show(); app.processEvents()\n"
                "    splash.finish(host)\n"
                "    assert not splash.isVisible() and host.isVisible()\n"
                "    host.close()\n"
                "    Path('handoff.ok').write_text('handoff finished')\n"
                "    print('handoff finished')\n",
                encoding="utf-8")
            result = subprocess.run([sys.executable, "-E", str(root / "launch_apollo.pyw")],
                                    cwd=temp, capture_output=True, text=True, timeout=20,
                                    env={**os.environ, "QT_QPA_PLATFORM": "offscreen"})
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            self.assertIn("handoff finished", result.stdout)
            self.assertTrue((root / "storage/logs/apollo_launch.log").is_file())
            if os.name == "nt":
                pythonw = Path(sys.executable).with_name("pythonw.exe")
                self.assertTrue(pythonw.is_file())
                # A marker proves the windowless interpreter reached the handoff,
                # independent of whether the CI runner supplied inherited streams.
                (root / "handoff.ok").unlink()
                result = subprocess.run([str(pythonw), "-E", str(root / "launch_apollo.pyw")],
                                        cwd=temp, timeout=20,
                                        env={**os.environ, "QT_QPA_PLATFORM": "offscreen"})
                self.assertEqual(result.returncode, 0)
                self.assertEqual((root / "handoff.ok").read_text(encoding="utf-8"), "handoff finished")

    def test_no_cmd_in_normal_shortcut_or_vbs(self):
        shortcut = (ROOT / "Setup/create_shortcuts.ps1").read_text(encoding="utf-8")
        self.assertIn(".venv\\Scripts\\pythonw.exe", shortcut)
        self.assertIn("Target=$pythonw", shortcut)
        self.assertIn("launch_apollo.pyw", shortcut)
        self.assertNotIn('Target="02_START_APOLLO.bat"', shortcut)
        vbs = (ROOT / "Apollo.vbs").read_text(encoding="utf-8")
        self.assertIn(".venv\\Scripts\\pythonw.exe", vbs)
        self.assertNotIn("cmd.exe", vbs.lower())
        self.assertIn("launch_apollo.pyw", vbs)

    @unittest.skipUnless(os.name == "nt", "Native Windows shortcut integration")
    def test_windows_shortcut_metadata_in_disposable_directory(self):
        with tempfile.TemporaryDirectory() as temp:
            base = Path(temp) / "Apollo install with spaces"
            setup = base / "Setup"
            setup.mkdir(parents=True)
            desktop = Path(temp) / "Desktop"
            desktop.mkdir()
            pythonw = base / ".venv/Scripts/pythonw.exe"
            pythonw.parent.mkdir(parents=True)
            pythonw.touch()
            launcher = base / "launch_apollo.pyw"
            launcher.touch()
            script = setup / "create_shortcuts.ps1"
            shutil.copy2(ROOT / "Setup/create_shortcuts.ps1", script)
            result = subprocess.run(["powershell.exe", "-NoProfile", "-ExecutionPolicy", "Bypass",
                    "-File", str(script), "-DesktopPath", str(desktop)],
                    capture_output=True, text=True, timeout=20)
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            inspect = Path(temp) / "inspect.ps1"
            inspect.write_text(
                'param([string]$Link)\n'
                '$shell = New-Object -ComObject WScript.Shell\n'
                '$shortcut = $shell.CreateShortcut($Link)\n'
                '@{target=$shortcut.TargetPath; args=$shortcut.Arguments; working=$shortcut.WorkingDirectory} | ConvertTo-Json -Compress\n',
                encoding="utf-8")
            result = subprocess.run(["powershell.exe", "-NoProfile", "-ExecutionPolicy", "Bypass",
                    "-File", str(inspect), "-Link", str(desktop / "Apollo.lnk")],
                    capture_output=True, text=True, timeout=20)
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            metadata = json.loads(result.stdout)
            # The shell can expand 8.3 path aliases to long names.
            self.assertTrue(Path(metadata["target"]).samefile(pythonw))
            self.assertTrue(metadata["args"].startswith('-E "'))
            self.assertTrue(metadata["args"].endswith('"'))
            self.assertTrue(Path(metadata["args"][4:-1]).samefile(launcher))
            self.assertTrue(Path(metadata["working"]).samefile(base))

    def test_main_is_imported_only_after_splash_and_handoff_precedes_intro(self):
        launcher = (ROOT / "launch_apollo.pyw").read_text(encoding="utf-8")
        self.assertLess(launcher.index("splash.show()"), launcher.index("import main"))
        self.assertIn("main.main(app=app, splash=splash)", launcher)
        tree = ast.parse((ROOT / "main.py").read_text(encoding="utf-8"))
        main = next(n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name == "main")
        code = ast.unparse(main)
        self.assertLess(code.index("splash.finish(win)"), code.index("intro.begin()"))
        self.assertLess(code.index("win._prepare_startup_intro()"), code.index("win.show()"))


if __name__ == "__main__":
    unittest.main()
