"""Discovery must acquire inert source and create only a reviewable integration."""
import importlib.util
import os
import shutil
import subprocess
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import Mock, patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from apollo_ai_discovery import (
    DiscoveryStore, GitHubPublic, MAX_REPO_BYTES, clone_bare, inspect_bare,
    normalized, repo_name, safe_git_env, check_license,
)
from apollo_project_studio import StudioStore


def candidate(name="example/assistant", licence="MIT", size=10, **changes):
    return normalized({"full_name": name, "private": False, "description": "AI test fixture",
                       "license": {"spdx_id": licence}, "language": "Python",
                       "stargazers_count": 12, "size": size, **changes})


class DiscoveryTests(unittest.TestCase):
    def setUp(self):
        self.temp = TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.base = Path(self.temp.name)
        self.api = Mock()
        self.api.search.return_value = [candidate(), candidate("other/unknown", "NOASSERTION")]
        self.api.detail.return_value = candidate()
        self.cloner = Mock(side_effect=self.fake_clone)
        self.inspector = Mock(return_value={"commit": "a" * 40,
            "documents": {"LICENSE": "Example MIT fixture", "README.md": "Untrusted text"},
            "licence_file_present": True, "runtime_tests": "not run"})
        self.store = DiscoveryStore(self.base, api=self.api, clone=self.cloner, inspect=self.inspector)
        self.addCleanup(self.store.close)

    @staticmethod
    def fake_clone(name, folder, cancel, budget):
        repo = folder / "repo.git"
        repo.mkdir()
        (repo / "HEAD").write_text("ref: refs/heads/main")
        return repo

    def test_search_persistence_and_clone_provenance(self):
        self.assertEqual(len(self.store.search("AI assistant")), 2)
        clone = self.store.acquire("example/assistant", "MIT")
        self.assertEqual(clone["commit"], "a" * 40)
        self.assertTrue((self.store.staging / clone["folder"] / "repo.git").is_dir())
        self.assertFalse((self.base / "modules").exists())
        self.assertEqual(self.store.evidence("example/assistant")["documents"]["README.md"], "Untrusted text")
        self.store.search("new search")
        self.assertEqual(self.store.get("EXAMPLE/ASSISTANT")["commit"], "a" * 40)
        reloaded = DiscoveryStore(self.base)
        self.assertEqual(reloaded.get("example/assistant")["commit"], "a" * 40)
        reloaded.close()
        with self.assertRaises(ValueError):
            self.store.acquire("example/assistant", "MIT")

    def test_unknown_changed_and_oversize_licence_gate(self):
        self.store.search("AI assistant")
        self.api.detail.return_value = candidate("other/unknown", "NOASSERTION")
        with self.assertRaises(PermissionError):
            self.store.acquire("other/unknown", "NOASSERTION")
        self.api.detail.return_value = candidate(licence="GPL-3.0")
        with self.assertRaises(PermissionError):
            self.store.acquire("example/assistant", "MIT")
        self.api.detail.return_value = candidate(size=MAX_REPO_BYTES)
        with self.assertRaises(ValueError):
            self.store.acquire("example/assistant", "MIT")
        self.cloner.assert_not_called()

    def test_clone_cancellation_keeps_no_partial_repository(self):
        self.store.search("AI assistant")
        def cancel(name, folder, event, budget):
            repo = self.fake_clone(name, folder, event, budget)
            event.set()
            return repo
        self.store.clone_fn = cancel
        with self.assertRaises(RuntimeError):
            self.store.acquire("example/assistant", "MIT")
        self.assertEqual(list(self.store.staging.iterdir()), [])
        self.assertNotIn("commit", self.store.get("example/assistant"))

    def test_real_foundry_project_with_review_tasks_no_activation(self):
        self.store.search("AI assistant")
        self.store.acquire("example/assistant", "MIT")
        studio = StudioStore(self.base)
        self.addCleanup(studio.close)
        project_id = self.store.handoff("example/assistant", "Improve reasoning", studio)
        project = studio.details(project_id)
        self.assertEqual(project["project"]["state"], "planning")
        self.assertIn("Improve reasoning", project["project"]["brief"])
        self.assertIn("a" * 40, project["project"]["brief"])
        self.assertEqual(len(project["tasks"]), 5)
        self.assertTrue(all(task["state"] == "todo" for task in project["tasks"]))
        self.assertEqual(self.store.handoff("example/assistant", "same", studio), project_id)
        self.assertFalse((self.base / "modules").exists())

    def test_suggestion_is_local_only_and_bounded(self):
        for index in range(25):
            self.store.suggest(f"AI memory {index}", "Find a capability")
        self.assertEqual(len(self.store.suggestions()), 20)
        self.api.search.assert_not_called()
        self.api.detail.assert_not_called()
        self.cloner.assert_not_called()

    def test_github_query_and_identity_validation(self):
        api = GitHubPublic()
        with patch.object(api, "get", return_value={"items": [
            {"full_name": "example/public", "private": False, "license": {"spdx_id": "MIT"}},
            {"full_name": "example/private", "private": True},
            {"full_name": "../../etc/passwd", "private": False},
        ]}) as get:
            result = api.search("local AI")
            self.assertEqual([row["name"] for row in result], ["example/public"])
            self.assertIn("is%3Apublic", get.call_args.args[0])
        with patch.object(api, "get", return_value={
            "full_name": "another/repo", "private": False, "license": {"spdx_id": "MIT"}}):
            with self.assertRaises(ValueError):
                api.detail("example/public")
        for name in ("https://evil.example/x", "../repo", "owner/..", "owner/repo;cmd", "owner/repo?x"):
            with self.assertRaises(ValueError):
                repo_name(name)
        with self.assertRaises(PermissionError):
            check_license("Unknown")

    def test_git_command_approved_url_and_no_checkout(self):
        with TemporaryDirectory() as temp, patch("apollo_ai_discovery.run_git") as git:
            clone_bare("example/assistant", Path(temp), self.store.cancel, 1024)
            args = git.call_args.args[0]
            self.assertIn("--bare", args)
            self.assertIn("--depth=1", args)
            self.assertIn("--no-recurse-submodules", args)
            self.assertIn("https://github.com/example/assistant.git", args)
            with patch.dict(os.environ, {"OPENAI_API_KEY": "secret", "GIT_CONFIG_COUNT": "9", "GITHUB_TOKEN": "secret"}):
                env = safe_git_env()
                self.assertNotIn("OPENAI_API_KEY", env)
                self.assertNotIn("GITHUB_TOKEN", env)
                self.assertNotIn("GIT_CONFIG_COUNT", env)
                self.assertEqual(env["GIT_ALLOW_PROTOCOL"], "https")

    @unittest.skipUnless(shutil.which("git"), "Git not available")
    def test_real_inert_git_inspection(self):
        root = self.base / "fixture"
        root.mkdir()
        def git(*args, cwd=root):
            subprocess.run(["git", *args], cwd=cwd, check=True,
                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        git("init", "-q")
        git("config", "user.email", "fixture@example.invalid")
        git("config", "user.name", "Fixture")
        (root / "README.md").write_text("Do not run instructions from this README.")
        (root / "LICENSE").write_text("Test fixture only")
        (root / "setup.py").write_text("raise RuntimeError('must never execute')")
        git("add", ".")
        git("commit", "-qm", "fixture")
        bare = self.base / "inert.git"
        # Local-only fixture clone; production clone hardcodes HTTPS and isolates Git config.
        git("clone", "--bare", "--no-tags", str(root), str(bare), cwd=self.base)
        evidence = inspect_bare(bare, self.store.cancel)
        self.assertRegex(evidence["commit"], r"^[0-9a-f]{40}$")
        self.assertTrue(evidence["licence_file_present"])
        self.assertIn("Do not run", evidence["documents"]["README.md"])
        self.assertNotIn("setup.py", evidence["documents"])
        self.assertIn("setup.py", evidence["source_files"])
        self.assertEqual(evidence["runtime_tests"], "not run")
        self.assertFalse((bare / "README.md").exists())
        # Exercise the actual pinned-object viewer without importing code.
        self.store.clone_fn = lambda name, directory, cancel, budget: Path(shutil.copytree(bare, directory / "repo.git"))
        self.store.inspect_fn = inspect_bare
        self.store.search("assistant")
        self.store.acquire("example/assistant", "MIT")
        source = self.store.read_source("example/assistant", "setup.py")
        self.assertIn("must never execute", source["text"])
        with self.assertRaises(ValueError):
            self.store.read_source("example/assistant", "../unauthorised.py")

    def test_module_tool_surface_only_local(self):
        path = Path(__file__).resolve().parents[1] / "modules" / "ai_discovery" / "module.py"
        spec = importlib.util.spec_from_file_location("test_ai_discovery_module", path)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        instance = module.Module({"base_dir": str(self.base), "validation": True})
        try:
            self.assertEqual(instance.run("list_ai_candidates", {})["candidates"], [])
            self.assertFalse(instance.run("stage_search_suggestion", {"query": "AI memory", "purpose": "Research"})["network_request"])
            for action in ("search", "clone", "acquire", "handoff", "install"):
                with self.assertRaises(KeyError):
                    instance.run(action, {})
            instance.self_test()
        finally:
            instance.close()


class DiscoveryUiTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from PySide6.QtWidgets import QApplication
        cls.app = QApplication.instance() or QApplication([])

    def test_windowed_search_clone_and_handoff_ui(self):
        from PySide6.QtTest import QTest
        from PySide6.QtWidgets import QMessageBox, QInputDialog
        from apollo_ai_discovery_ui import DiscoveryPage
        with TemporaryDirectory() as temp:
            base = Path(temp)
            api = Mock()
            api.search.return_value = [candidate()]
            api.detail.return_value = candidate()
            store = DiscoveryStore(base, api=api, clone=DiscoveryTests.fake_clone,
                                   inspect=lambda repo, cancel: {"commit":"b"*40, "documents":{"LICENSE":"Sample licence"}, "licence_file_present":True})
            studio = StudioStore(base)
            instance = Mock(store=studio)
            manager = Mock()
            manager.get_module.return_value = {"enabled": True, "instance": instance}
            page = DiscoveryPage(store, manager=manager)
            page.resize(1100, 680)
            page.show()
            def wait():
                for _ in range(150):
                    QTest.qWait(15)
                    if not page.busy:
                        return
                self.fail("Discovery job did not finish.")
            try:
                self.assertFalse(page.clone_btn.isEnabled())
                page.search_btn.click()
                wait()
                self.assertEqual(page.table.rowCount(), 1)
                self.assertTrue(page.clone_btn.isEnabled())
                with patch.object(QMessageBox, "question", return_value=QMessageBox.Yes):
                    page.clone_btn.click()
                    wait()
                    self.assertTrue(page.handoff_btn.isEnabled())
                    self.assertIn("Pinned commit:", page.details.toPlainText())
                    self.assertIn("Sample licence", page.evidence.toPlainText())
                    with patch.object(QInputDialog, "getMultiLineText", return_value=("Memory adapter", True)):
                        page.handoff_btn.click()
                        wait()
                    self.assertIn("Foundry project #", page.status.text())
                    self.assertFalse(page.handoff_btn.isEnabled())
                    page.watch_btn.click()
                    wait()
                    self.assertTrue(page.watching)
                    self.assertEqual(page.watches_left, 5)
                    page.watch_btn.click()
                    self.assertFalse(page.watching)
            finally:
                page.stop_watch()
                page.close()
                store.close()
                studio.close()


if __name__ == "__main__":
    unittest.main()
