"""Test guarded updates against real disposable Git histories, not user's files."""
import os
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch

from apollo_git_source_update import run_update, protected, redact_git_diagnostic
from apollo_git_offline_update import verified_outcome, schedule_offline_update
from apollo_update import updater_python


def git(root, *args):
    return subprocess.check_output(["git", "-C", str(root), *args],
                                   stderr=subprocess.STDOUT, text=True).strip()


class OutcomeTests(unittest.TestCase):
    def test_false_success_never_notified(self):
        a, b = "a" * 40, "b" * 40
        lines = ["[HEAD] " + a, "[TARGET] " + b, "[UPDATED] yes",
                 "[INSTALLED HEAD] " + b, "[BACKUP VERIFIED] private",
                 "[RESTORE CHECK] preserved"]
        self.assertEqual(verified_outcome(0, True, lines, b), ("updated", b))
        for code, normal, output, head in [(0, True, [], b), (0, True, lines[:-1], b),
                                            (0, True, lines, a), (1, True, lines, b),
                                            (0, False, lines, b)]:
            self.assertIsNone(verified_outcome(code, normal, output, head)[1])
        self.assertEqual(verified_outcome(0, True, ["[HEAD] " + a, "[TARGET] " + a,
                         "[UP-TO-DATE] already"], a), ("current", None))

    def test_pythonw_uses_console_interpreter(self):
        with tempfile.TemporaryDirectory() as temp:
            base = Path(temp)
            python = base / "python.exe"
            python.touch()
            with patch("apollo_update.sys.executable", str(base / "pythonw.exe")):
                self.assertEqual(updater_python(base), str(python))
                python.unlink()
                with self.assertRaises(RuntimeError):
                    updater_python(base)

    @unittest.skipIf(os.name == "nt", "Linux virtualenv interpreter symlink")
    def test_venv_symlink_retains_virtualenv_path(self):
        with tempfile.TemporaryDirectory() as temp:
            base = Path(temp)
            python = base / ".venv" / "bin" / "python"
            python.parent.mkdir(parents=True)
            python.symlink_to(Path(os.sys.executable))
            self.assertEqual(updater_python(base), str(python))

    def test_private_legacy_state_and_redaction(self):
        for path in ("apollo_ui/ui_state.json", "apollo_ui/modules_state.json",
                     "apollo_ui/APOLLO_CAPABILITIES.json", "apollo_ui/storage/db.db"):
            self.assertTrue(protected(path))
        self.assertFalse(protected("apollo_ui/main.py"))
        self.assertNotIn("example-secret", redact_git_diagnostic("https://example-secret@github.com/repo"))
        self.assertNotIn("ghp_abcd", redact_git_diagnostic("failed ghp_abcd"))

    def test_missing_offline_helper_refuses_handoff(self):
        with tempfile.TemporaryDirectory() as temp:
            with self.assertRaises(FileNotFoundError):
                schedule_offline_update(Path(temp), Path(temp))


class RealGitTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.origin = self.root / "origin"
        self.origin.mkdir()
        git(self.origin, "init", "-b", "main")
        git(self.origin, "config", "user.email", "test@example.invalid")
        git(self.origin, "config", "user.name", "Apollo tests")
        (self.origin / "apollo_ui" / "storage").mkdir(parents=True)
        (self.origin / "apollo_ui" / "main.py").write_text("version = 1\n")
        (self.origin / "apollo_ui" / "storage" / "memory.db").write_bytes(b"placeholder")
        git(self.origin, "add", ".")
        git(self.origin, "commit", "-m", "initial")
        self.checkout = self.root / "checkout"
        git(self.root, "clone", str(self.origin), str(self.checkout))
        self.local_data = self.checkout / "apollo_ui" / "storage" / "memory.db"
        self.local_data.write_bytes(b"private memories fixture")
        self.before = git(self.checkout, "rev-parse", "HEAD")
        (self.origin / "apollo_ui" / "main.py").write_text("version = 2\n")
        git(self.origin, "commit", "-am", "new source")
        self.backups = self.root / "backups"

    def update(self, **kwargs):
        lines = []
        code = run_update(self.checkout, backup_parent=self.backups,
                          emit=lines.append, repair_recovery=True, **kwargs)
        return code, lines

    def test_fetch_then_update_preserves_private_and_verifies_head(self):
        code, lines = self.update(check_remote=True)
        self.assertEqual(code, 0, lines)
        self.assertEqual(git(self.checkout, "rev-parse", "HEAD"), self.before)
        code, lines = self.update()
        self.assertEqual(code, 0, lines)
        after = git(self.checkout, "rev-parse", "HEAD")
        self.assertEqual(verified_outcome(code, True, lines, after), ("updated", after))
        self.assertEqual(self.local_data.read_bytes(), b"private memories fixture")
        snapshots = list(self.backups.glob("*/files/apollo_ui/storage/memory.db"))
        self.assertEqual(len(snapshots), 1)
        self.assertEqual(snapshots[0].read_bytes(), self.local_data.read_bytes())
        code, lines = self.update()
        self.assertEqual(verified_outcome(code, True, lines, after), ("current", None))

    def test_untracked_api_file_preserved_and_ignored_after_update(self):
        local_api = self.checkout / "apollo_ui" / "api.txt"
        fixture = b"test-only local configuration (not a credential)"
        local_api.write_bytes(fixture)
        # Simulate the actual release introducing the ignore rule.
        (self.origin / ".gitignore").write_text("/apollo_ui/api.txt\n")
        git(self.origin, "add", ".gitignore")
        git(self.origin, "commit", "-m", "Ignore local API configuration")
        code, lines = self.update()
        self.assertEqual(code, 0, lines)
        self.assertEqual(local_api.read_bytes(), fixture)
        self.assertEqual(git(self.checkout, "check-ignore", "apollo_ui/api.txt"), "apollo_ui/api.txt")
        copies = list(self.backups.glob("*/files/apollo_ui/api.txt"))
        self.assertEqual(len(copies), 1)
        self.assertEqual(copies[0].read_bytes(), fixture)

    def test_incoming_api_configuration_is_refused(self):
        local_api = self.checkout / "apollo_ui" / "api.txt"
        local_api.write_bytes(b"local fixture")
        (self.origin / "apollo_ui" / "api.txt").write_bytes(b"remote fixture")
        git(self.origin, "add", "apollo_ui/api.txt")
        git(self.origin, "commit", "-m", "unsafe API configuration")
        code, lines = self.update()
        self.assertEqual(code, 3, lines)
        self.assertEqual(local_api.read_bytes(), b"local fixture")
        self.assertEqual(git(self.checkout, "rev-parse", "HEAD"), self.before)
        self.assertFalse(any(self.backups.glob("*")))

    def test_dirty_code_and_incoming_private_changes_are_blocked(self):
        local_code = self.checkout / "apollo_ui" / "main.py"
        local_code.write_text("local edit\n")
        code, lines = self.update()
        self.assertEqual(code, 2, lines)
        self.assertEqual(local_code.read_text(), "local edit\n")
        local_code.write_text("version = 1\n")
        (self.origin / "apollo_ui" / "storage" / "memory.db").write_bytes(b"remote data")
        git(self.origin, "commit", "-am", "unsafe private edit")
        code, lines = self.update()
        self.assertEqual(code, 3, lines)
        self.assertEqual(git(self.checkout, "rev-parse", "HEAD"), self.before)
        self.assertEqual(self.local_data.read_bytes(), b"private memories fixture")


if __name__ == "__main__":
    unittest.main()
