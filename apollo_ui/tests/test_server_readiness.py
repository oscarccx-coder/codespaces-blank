import json
from pathlib import Path
import shutil
import tempfile
import unittest
from unittest.mock import patch

from apollo_server_link import benchmark, tunnel_args, PROBLEMS
from server.export_headless import export_headless, FILES


class ServerLinkTests(unittest.TestCase):
    def test_tunnel_is_private_requires_host_verification(self):
        args = tunnel_args("gpu.example.test", "apollo", 2222)
        self.assertIn("StrictHostKeyChecking=yes", args)
        self.assertIn("BatchMode=yes", args)
        self.assertIn("ForwardAgent=no", args)
        self.assertIn("127.0.0.1:11435:127.0.0.1:11434", args)
        self.assertIn("127.0.0.1:18767:127.0.0.1:8767", tunnel_args("host","apollo",voice=True))
        for host in ("-oProxyCommand=bad", "bad host", "root@host", "https://host"):
            with self.subTest(host=host), self.assertRaises(ValueError):
                tunnel_args(host,"apollo")
        with self.assertRaises(ValueError):
            tunnel_args("host","-bad")
        with self.assertRaises(ValueError):
            tunnel_args("host","apollo",local_port=11434)

    def test_benchmark_only_synthetic_and_explicit_model(self):
        prompts = {}
        def fake(port, path, payload=None, timeout=None):
            self.assertEqual(port, 11435)
            if path == "/api/tags":
                return {"models":[{"name":"test:7b"}]}
            self.assertEqual(path, "/api/chat")
            self.assertEqual(payload["model"], "test:7b")
            self.assertFalse(payload["stream"])
            self.assertLessEqual(payload["options"]["num_predict"],96)
            question = payload["messages"][0]["content"]
            prompts[question] = prompts.get(question,0)+1
            return {"message":{"content":dict(PROBLEMS)[question]}, "eval_count":16, "eval_duration":2_000_000_000}
        result=benchmark(11435,"test:7b",2,request=fake)
        self.assertEqual(result["median_tokens_per_second"],8)
        self.assertEqual(result["exact_matches"],6)
        self.assertEqual(set(prompts.values()),{2})
        with self.assertRaises(ValueError):
            benchmark(11435,"not-installed",request=fake)
        with self.assertRaises(ValueError):
            benchmark(11435,"test:cloud",request=fake)
        with self.assertRaises(ValueError):
            benchmark(11435,"test:7b",4,request=fake)


class ExportTests(unittest.TestCase):
    def test_exports_only_curated_code_and_sanitised_config(self):
        with tempfile.TemporaryDirectory() as directory:
            root=Path(directory)
            source=root/"source";source.mkdir()
            for name in FILES:
                (source/name).write_text("# reviewed\n",encoding="utf-8")
            (source/"storage").mkdir()
            (source/"storage"/"private.json").write_text("PRIVATE")
            (source/"config.json").write_text('{"private":"SECRET"}')
            (source/".env").write_text("secret=TEST")
            dest=root/"bundle"
            result=export_headless(source,dest)
            self.assertFalse(result["private_state_included"])
            self.assertEqual(set(p.name for p in dest.iterdir()),set(FILES)|{"config.json","SOURCE_MANIFEST.json"})
            self.assertNotIn("SECRET",(dest/"config.json").read_text())
            with self.assertRaises(FileExistsError):
                export_headless(source,dest)
            with self.assertRaises(ValueError):
                export_headless(source,source/"bad")

    def test_actual_minimal_bundle_self_test(self):
        import subprocess,sys
        source=Path(__file__).resolve().parents[1]
        with tempfile.TemporaryDirectory() as tmp:
            dest=Path(tmp)/"headless"
            export_headless(source,dest)
            run=subprocess.run([sys.executable,str(dest/"apollo_pi.py"),"--self-test"],cwd=dest,
                               capture_output=True,text=True,timeout=20)
            self.assertEqual(run.returncode,0,run.stderr)
            self.assertTrue(json.loads(run.stdout)["ok"])
            self.assertTrue((dest/"storage"/"state"/"pi_api_token").is_file())
            voice_dest=Path(tmp)/"voice"
            exported=export_headless(source,voice_dest,voice=True)
            self.assertIn("modules/voice_imprint_trainer/xtts_worker.py",exported["files"])
            self.assertFalse((voice_dest/"storage").exists())


if __name__ == "__main__":
    unittest.main()
