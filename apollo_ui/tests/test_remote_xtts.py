import io
import json
import tempfile
import threading
import unittest
from unittest.mock import patch
import wave
from http.server import ThreadingHTTPServer
from pathlib import Path
import http.client
from apollo_remote_xtts import RemoteXTTSClient, checked_request
from server.remote_xtts import VoiceService, handler_factory, token_file

class TestRemoteXTTS(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup)
        self.root=Path(self.tmp.name)
        model=self.root/"model";model.mkdir()
        for name in ("config.json","model.pth","vocab.json"):(model/name).write_bytes(b"fake")
        reference=self.root/"reference.wav";reference.write_bytes(b"owner-approved-placeholder")
        calls=[]
        class FakeEngine:
            def synthesize(_, request):
                calls.append(dict(request))
                with wave.open(request["output_path"],"wb") as f:
                    f.setnchannels(1);f.setsampwidth(2);f.setframerate(24000);f.writeframes(b"\x00\x00"*500)
        self.calls=calls
        self.service=VoiceService(FakeEngine(),model,reference,"cuda")
        self.token=token_file(self.root/"token")
        self.server=ThreadingHTTPServer(("127.0.0.1",0),handler_factory(self.service,self.token))
        self.thread=threading.Thread(target=self.server.serve_forever,daemon=True);self.thread.start()
        self.addCleanup(self.server.server_close);self.addCleanup(self.server.shutdown)
        self.client=RemoteXTTSClient(self.token,port=self.server.server_port)

    def test_remote_wav_uses_only_fixed_reference(self):
        output=self.root/"result.wav"
        result=self.client.synthesize("Hello Apollo",output,tuning={"speed":1.1,"volume_db":3})
        self.assertTrue(result["saved"])
        self.assertEqual(result["backend"],"xtts_private_server")
        self.assertTrue(output.is_file())
        self.assertTrue(Path(self.calls[0]["reference"]).samefile(self.root/"reference.wav"))
        self.assertEqual(self.calls[0]["device"],"cuda")
        self.assertNotIn("volume_db",self.calls[0]["tuning"])
        self.assertFalse(Path(self.calls[0]["output_path"]).exists())

    def test_auth_and_path_rejection(self):
        conn=http.client.HTTPConnection("127.0.0.1",self.server.server_port)
        conn.request("GET","/health");res=conn.getresponse();self.assertEqual(res.status,401);res.read();conn.close()
        conn=http.client.HTTPConnection("127.0.0.1",self.server.server_port)
        conn.request("POST","/synthesize",json.dumps({"text":"hi","reference":"/etc/passwd"}),
                     {"Authorization":"Bearer "+self.token,"Content-Type":"application/json"})
        res=conn.getresponse();self.assertEqual(res.status,400);res.read();conn.close()
        self.assertFalse(self.calls)
        with self.assertRaises(ValueError):checked_request({"text":"x","tuning":{"speed":999}})

    def test_desktop_voice_profile_uses_remote_without_reading_local_reference(self):
        from modules.voice_imprint_trainer.module import Module
        module=Module({"base_dir":self.root})
        module._remote_xtts=self.client
        module._remote_xtts_profile="approved"
        module._remote_xtts_session="test-session"
        with patch.object(module,"_load_profile",return_value={"name":"Approved voice"}), \
             patch.object(module,"_resolve_tuning",return_value={}), \
             patch.object(module,"_settings",return_value={"backend":"disabled","language":"en"}), \
             patch.object(module,"_reference_wav",side_effect=AssertionError("No local reference should be read")), \
             patch.object(module,"_postprocess_voice_wav",return_value={"applied":[]}):
            result=module._synthesize("Hello Apollo","approved")
            self.assertEqual(result["backend"],"xtts_private_server")
            self.assertEqual(result["remote_session"],"test-session")
            with self.assertRaisesRegex(RuntimeError,"disabled"):
                module._synthesize("Different profile","other")
        module.close()

    def test_long_text_is_split(self):
        result=self.client.synthesize("word "*500,self.root/"long.wav")
        self.assertGreater(result["chunks"],1)
        self.assertEqual(result["chunks"],len(self.calls))
        self.assertTrue(all(len(c["text"])<=1200 for c in self.calls))

if __name__=="__main__":unittest.main()
