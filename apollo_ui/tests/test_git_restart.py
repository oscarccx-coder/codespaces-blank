"""No live app launch: exercise restart ordering and the failure paths."""
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch

from apollo_git_restart import restart, schedule_restart, NOTICE_ENV


class RestartTests(unittest.TestCase):
    def test_wait_for_old_process_and_pin_installed_commit(self):
        commit = "a" * 40
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp).resolve()
            with patch("apollo_updater.wait_for_pid", return_value=True) as wait, \
                 patch("apollo_git_restart.subprocess.check_output", return_value=commit+"\n"), \
                 patch("apollo_git_restart.subprocess.Popen", return_value=Mock(pid=12)) as launch:
                restart(base, 345, commit)
            wait.assert_called_once_with(345, timeout=120)
            self.assertEqual(launch.call_args.kwargs["env"][NOTICE_ENV], commit)
            self.assertEqual(Path(launch.call_args.args[0][-1]), base / "launch_apollo.pyw")

    def test_still_running_or_head_mismatch_never_launches(self):
        commit = "a" * 40
        with patch("apollo_updater.wait_for_pid", return_value=False), \
             patch("apollo_git_restart.subprocess.Popen") as launch:
            with self.assertRaises(RuntimeError):
                restart(Path.cwd(), 345, commit)
            launch.assert_not_called()
        with patch("apollo_updater.wait_for_pid", return_value=True), \
             patch("apollo_git_restart.subprocess.check_output", return_value="b"*40), \
             patch("apollo_git_restart.subprocess.Popen") as launch:
            with self.assertRaises(RuntimeError):
                restart(Path.cwd(), 345, commit)
            launch.assert_not_called()

    def test_launches_detached_helper_with_verified_commit(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp).resolve()
            for name in ("apollo_git_restart.py", "launch_apollo.pyw"):
                (base/name).touch()
            with patch("apollo_git_restart.subprocess.Popen") as launch:
                schedule_restart(base, "a"*40)
                args = launch.call_args.args[0]
                self.assertIn("--wait-pid", args)
                self.assertEqual(args[-1], "a"*40)


if __name__ == "__main__":
    unittest.main()
