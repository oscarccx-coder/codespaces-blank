import os
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from PySide6.QtCore import QMimeData, QUrl
from PySide6.QtWidgets import QApplication, QStackedWidget, QWidget
from PySide6.QtTest import QTest
from apollo_file_explorer import ExplorerTabs, files_from_mime
from apollo_file_explorer_fs import LocalFiles, path_name, windows_drive_letters
from apollo_desktop_windows import DesktopWindowManager


class ExplorerTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.temp = TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name).resolve()
        self.base = self.root / "apollo"
        self.workspace = self.base / "workspace"
        self.workspace.mkdir(parents=True)
        self.other = self.root / "other"
        self.other.mkdir()
        (self.workspace / "notes.txt").write_text("test")
        self.files = LocalFiles(self.base)

    def test_windows_drive_bitmask_not_hardcoded(self):
        self.assertEqual(windows_drive_letters(sum(1 << bit for bit in (2,3,4,5,25))),
                         ["C", "D", "E", "F", "Z"])
        self.assertEqual(windows_drive_letters(0), [])

    def test_copy_move_rename_and_no_overwrite(self):
        source = self.workspace / "notes.txt"
        copied = self.files.transfer([source], self.other)
        self.assertTrue(source.exists())
        self.assertEqual(Path(copied[0]).read_text(), "test")
        with self.assertRaises(FileExistsError):
            self.files.transfer([source], self.other, move=True)
        self.assertTrue(source.exists())
        self.files.rename(self.other / "notes.txt", "copy.txt")
        self.files.transfer([source], self.other, move=True)
        self.assertFalse(source.exists())
        self.assertEqual((self.other / "notes.txt").read_text(), "test")
        self.files.new_folder(self.other, "New Folder")
        self.assertTrue((self.other / "New Folder").is_dir())

    def test_protected_and_recursive_paths(self):
        core = self.base / "main.py"
        core.write_text("protected")
        for p in (core, self.base, self.root, self.workspace):
            with self.assertRaises(PermissionError):
                self.files.transfer([p], self.other, move=True)
        with self.assertRaises(PermissionError):
            self.files.new_folder(self.base, "unsafe")
        folder = self.other / "folder"
        folder.mkdir()
        with self.assertRaises(ValueError):
            self.files.transfer([folder], folder)
        for name in ("../bad", "CON", "bad:name", "bad."):
            with self.assertRaises(ValueError):
                path_name(name)

    def test_directory_copy_and_links_no_escape(self):
        source = self.workspace / "folder"
        source.mkdir()
        (source / "file.txt").write_text("payload")
        self.files.transfer([source], self.other)
        self.assertEqual((self.other / "folder" / "file.txt").read_text(), "payload")
        linked = self.workspace / "link"
        try:
            linked.symlink_to(self.other, target_is_directory=True)
        except OSError:
            self.skipTest("Link creation not supported")
        with self.assertRaises(PermissionError):
            self.files.transfer([linked], self.other)

    def test_actual_tabs_drives_and_independent_windows(self):
        calls = []
        with patch("apollo_file_explorer.drive_roots", return_value=[self.workspace, self.other]):
            first = ExplorerTabs(self.base, open_window=lambda path: calls.append(path))
            second = ExplorerTabs(self.base, initial_path=self.other)
        stack = QStackedWidget()
        desktop = QWidget()
        stack.addWidget(desktop)
        stack.addWidget(first)
        stack.addWidget(second)
        stack.resize(1440, 900)
        stack.show()
        self.addCleanup(stack.close)
        manager = DesktopWindowManager(desktop, stack)
        w1 = manager.open("module::file_manager", first, "Files")
        w2 = manager.open("file_window_1", second, "Files 2")
        w1.set_mode("left")
        w2.set_mode("right")
        page = first.currentWidget()
        self.assertEqual(page.drives.topLevelItemCount(), 2)
        self.assertTrue(page.navigate(self.workspace))
        QTest.qWait(100)
        self.assertEqual(page.model.rowCount(page.view.rootIndex()), 1)
        self.assertEqual(page.model.fileName(page.model.index(0, 0, page.view.rootIndex())), "notes.txt")
        page.new_window()
        self.assertEqual(calls, [self.workspace])
        page.go_history(-1)
        self.assertIsNone(page.current)
        page.go_history(1)
        self.assertEqual(page.current, self.workspace)
        third = first.add_browser(self.other)
        self.assertEqual(first.count(), 2)
        self.assertEqual(third.current, self.other)
        self.assertEqual(page.current, self.workspace)
        self.assertEqual(second.currentWidget().current, self.other)
        mime = QMimeData()
        mime.setUrls([QUrl.fromLocalFile(str(self.workspace / "notes.txt")), QUrl("https://example.com")])
        self.assertEqual(files_from_mime(mime), [self.workspace / "notes.txt"])
        page.confirm = lambda _: True
        page.transfer(files_from_mime(mime), self.other)
        for _ in range(100):
            QTest.qWait(10)
            if not page.busy:
                break
        self.assertFalse(page.busy)
        self.assertEqual((self.other / "notes.txt").read_text(), "test")
        self.assertTrue((self.workspace / "notes.txt").exists())
        self.assertTrue(w1.isVisible() and w2.isVisible())
        first.close_tab(1)
        self.assertEqual(first.count(), 1)
        manager.close("file_window_1")
        self.assertTrue(w1.isVisible())


if __name__ == "__main__":
    unittest.main()
