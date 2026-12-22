import hashlib
import importlib.util
import json
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest

from apollo_self_upgrade import SelfUpgradeStore, UpgradeError, checked_rel

class UpgradeTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.repo=Path(self.tmp.name)
        self.base=self.repo/"apollo_ui";self.base.mkdir()
        self.source=self.base/"apollo_demo.py"
        self.source.write_bytes(b"VALUE = 1\n")
        self.store=SelfUpgradeStore(self.base)

    def stage(self, content="VALUE = 2\n", path="apollo_demo.py"):
        return self.store.stage("A change","A synthetic improvement", [{"path":path,"content":content}])

    def test_candidate_review_and_export_no_live_write(self):
        staged=self.stage();r=self.store.review(staged["folder"])
        self.assertTrue(r["ok"])
        self.assertEqual(r["fingerprint"],staged["fingerprint"])
        self.assertIn("+VALUE = 2",r["patch"])
        with self.assertRaises(UpgradeError):
            self.store.export_reviewed(staged["folder"],"wrong")
        exported=self.store.export_reviewed(staged["folder"],r["fingerprint"])
        self.assertFalse(exported["installed"])
        self.assertEqual(exported["runtime_tests"],"not run")
        self.assertEqual(hashlib.sha256(Path(exported["patch"]).read_bytes()).hexdigest(),exported["patch_sha256"])
        self.assertEqual(self.source.read_bytes(),b"VALUE = 1\n")

    def test_candidate_tamper_and_base_drift(self):
        staged=self.stage()
        (Path(staged["folder"])/"candidate"/"apollo_demo.py").write_bytes(b"VALUE = 3\n")
        self.assertFalse(self.store.review(staged["folder"])["ok"])
        with self.assertRaises(UpgradeError):
            self.store.export_reviewed(staged["folder"],staged["fingerprint"])
        second=self.stage();self.source.write_bytes(b"VALUE = 4\n")
        self.assertFalse(self.store.review(second["folder"])["ok"])

    def test_syntax_and_extra_file_block(self):
        invalid=self.stage("def invalid(:\n")
        self.assertFalse(self.store.review(invalid["folder"])["ok"])
        staged=self.stage()
        (Path(staged["folder"])/"candidate"/"extra.py").write_text("X=1")
        self.assertFalse(self.store.review(staged["folder"])["ok"])

    def test_protected_paths_and_duplicates(self):
        for p in ("../main.py","C:/main.py","storage/private.py","config.json",
                  "apollo_update.py","apollo_self_upgrade.py","modules/architect_bridge/module.py",
                  "modules/CON/module.py","modules/foo/../module.py","modules/foo/module.py:stream"):
            with self.subTest(path=p),self.assertRaises(UpgradeError):
                self.stage(path=p)
        with self.assertRaises(UpgradeError):
            self.store.stage("Title","Summary",[{"path":"apollo_demo.py","content":"X=1"},{"path":"apollo_demo.py","content":"X=2"}])

    def test_symlink_rejected_if_supported(self):
        try:
            (self.base/"apollo_symlink.py").symlink_to(self.source)
        except OSError:
            self.skipTest("Symlinks unavailable")
        with self.assertRaises(UpgradeError):
            self.stage(path="apollo_symlink.py")

    @unittest.skipUnless(shutil.which("git"),"Git not installed")
    def test_git_candidate_isolated_index_and_exact_bytes(self):
        def git(*args):
            return subprocess.check_output(["git","-C",str(self.repo),*args],stderr=subprocess.STDOUT)
        git("init","-q");git("config","user.name","Apollo Test");git("config","user.email","apollo@example.invalid")
        git("config","core.autocrlf","false")
        git("add","apollo_ui/apollo_demo.py");git("commit","-qm","Baseline")
        head=git("rev-parse","HEAD")
        private=self.base/"storage";private.mkdir();(private/"private.db").write_text("private")
        (self.repo/"unrelated.txt").write_text("unrelated");git("add","unrelated.txt")
        index=git("write-tree")
        staged=self.store.stage("Candidate","Review exact bytes",[
            {"path":"apollo_demo.py","content":"VALUE = 2"},
            {"path":"apollo_new.py","content":"NEW = 1\n"},
        ])
        result=self.store.prepare_git_candidate(staged["folder"],staged["fingerprint"])
        self.assertEqual(git("rev-parse","HEAD"),head)
        self.assertEqual(git("write-tree"),index)
        self.assertEqual(git("show",result["branch"]+":apollo_ui/apollo_demo.py"),b"VALUE = 2")
        self.assertEqual(git("show",result["branch"]+":apollo_ui/apollo_new.py"),b"NEW = 1\n")
        self.assertEqual(self.source.read_bytes(),b"VALUE = 1\n")
        self.assertFalse((self.base/"apollo_new.py").exists())
        self.assertFalse(result["published"])
        self.assertEqual(git("diff-tree","--no-commit-id","--name-only","-r",result["commit"]).decode().splitlines(),
                         ["apollo_ui/apollo_demo.py","apollo_ui/apollo_new.py"])

    def test_model_tool_cannot_export_or_branch(self):
        module_file=Path(__file__).resolve().parents[1]/"modules"/"self_improvement_lab"/"module.py"
        spec=importlib.util.spec_from_file_location("self_upgrade_module_test",module_file)
        mod=importlib.util.module_from_spec(spec);spec.loader.exec_module(mod)
        instance=mod.Module({"base_dir":self.base})
        for tool in ("export_reviewed","prepare_git_candidate"):
            self.assertNotIn(tool,[x["name"] for x in instance.tools()])
            with self.assertRaises(KeyError):
                instance.run(tool,{})

if __name__ == "__main__":
    unittest.main()
