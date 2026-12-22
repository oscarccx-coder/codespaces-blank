import tempfile
import json
import time
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from apollo_intelligence_gateway import (GatewayError, IntelligenceGateway, Ledger,
    Mode, OpenAITransport, PublicJob, Route, validate_url)


class GatewayTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.ledger = Ledger(Path(self.tmp.name) / "test.db")
        self.local = Mock()
        self.local.chat_once.return_value = {"message": {"content": "local"}}
        self.remote = Mock()
        self.remote.chat.side_effect = lambda *a: iter([{"choices": [{"message": {"content": "remote"}}],
                                                       "usage": {"total_tokens": 25}}])
        self.factory = Mock(return_value=self.remote)
        self.key = Mock(return_value="secret")
        self.route = Route(model="example/model", categories=("science",), enabled=True,
                           no_billing_verified=True, free_evidence="owner reviewed provider terms",
                           expires_at=time.time()+60, max_calls=2, quota_remaining=2, context_chars=1000)
        self.job = PublicJob("public science question", "science", True, True, True)

    def gateway(self, mode=Mode.CLOUD, routes=None, fallback=True):
        return IntelligenceGateway(self.local, self.ledger, routes or (self.route,),
                                   mode, fallback, self.key, self.factory)

    def test_default_local(self):
        self.assertEqual(self.gateway(Mode.LOCAL).consult(self.job)["message"]["content"], "local")
        self.factory.assert_not_called()
        self.key.assert_not_called()

    def test_private_and_unapproved_never_sent(self):
        for public, approved in [(False, True), (True, False), (False, False)]:
            self.gateway().consult(PublicJob("private", "science", approved, public, True))
        self.factory.assert_not_called()

    def test_routing_and_usage(self):
        result = self.gateway().consult(self.job)
        self.assertTrue(result["external_untrusted"])
        self.assertEqual(self.ledger.summary()[0][-1], 25)
        self.remote.chat.assert_called_once_with("example/model", [{"role": "user", "content": self.job.text}])

    def test_unverified_or_alias_routes_not_used(self):
        from dataclasses import replace
        for changes in [{"no_billing_verified": False}, {"quota_remaining": None},
                        {"quota_remaining": 0}, {"model": "auto"}, {"model": "auto:coding"},
                        {"model": "fusion"}, {"expires_at": 0}, {"categories": ("coding",)}]:
            self.gateway(routes=(replace(self.route, **changes),)).consult(self.job)
        self.factory.assert_not_called()

    def test_outage_and_invalid_key_fall_back(self):
        self.remote.chat.side_effect = GatewayError("HTTP 401")
        self.assertEqual(self.gateway().consult(self.job)["message"]["content"], "local")
        self.remote.chat.side_effect = GatewayError("HTTP 503")
        self.assertEqual(self.gateway().consult(self.job)["message"]["content"], "local")
        self.assertEqual(self.ledger.summary()[0][1], 2)

    def test_quota_persists_across_instances(self):
        self.gateway().consult(self.job)
        self.gateway().consult(self.job)
        self.assertEqual(self.gateway().consult(self.job)["message"]["content"], "local")
        self.assertEqual(self.factory.call_count, 2)

    def test_cancelled_never_falls_back(self):
        gateway = self.gateway()
        gateway.cancel()
        with self.assertRaises(GatewayError):
            gateway.consult(self.job)
        self.local.chat_once.assert_not_called()
        self.factory.assert_not_called()

    def test_hybrid_routine_local(self):
        self.gateway(Mode.HYBRID).consult(PublicJob("hi", "science", True, True))
        self.factory.assert_not_called()

    def test_tool_calls_are_not_executed(self):
        self.remote.chat.side_effect = lambda *a: iter([{"choices": [{"message": {"content": "", "tool_calls": [{"id": "x"}]}}]}])
        self.assertEqual(self.gateway().consult(self.job)["message"]["content"], "local")

    def test_collaboration_bounded_and_local_synthesis(self):
        from dataclasses import replace
        gateway = self.gateway(Mode.DEEP, (self.route, replace(self.route, model="other"),
                                            replace(self.route, model="third")))
        gateway.collaborate(self.job)
        self.assertEqual(self.factory.call_count, 2)
        self.assertIn("untrusted_drafts", self.local.chat_once.call_args.args[0][-1]["content"])

    def test_bad_urls(self):
        for url in ["http://example.com/v1", "https://user:pass@example.com/v1",
                    "http://localhost:3001/v1?key=secret", "file:///v1"]:
            with self.assertRaises(GatewayError):
                validate_url(url)

    @patch("apollo_intelligence_gateway.http.client.HTTPSConnection")
    def test_openrouter_named_free_only_and_zero_price_request(self, cls):
        response = cls.return_value.getresponse.return_value
        response.status = 200
        item = {"id": "vendor/model:free", "pricing": {"prompt": "0", "completion": "0"},
                "architecture": {"input_modalities": ["text"], "output_modalities": ["text"]}}
        response.read.return_value = json.dumps({"data": [item, dict(item, id="vendor/paid"),
            dict(item, id="vendor/nonzero:free", pricing={"prompt": "0.01", "completion": "0"}),
            dict(item, id="vendor/audio:free", architecture={"input_modalities": ["audio"], "output_modalities": ["text"]}),
            dict(item, id="vendor/unknown:free", pricing={})]}).encode()
        transport = OpenAITransport("https://openrouter.ai/api/v1", "test-key")
        self.assertEqual(transport.discover(True), [{"id": "vendor/model:free", "execution_status": "listed"}])
        self.assertEqual(cls.return_value.request.call_args.args[1], "/api/v1/models")
        with self.assertRaises(GatewayError):
            list(transport.chat("vendor/paid", [{"role": "user", "content": "test"}]))
        list(transport.chat("vendor/model:free", [{"role": "user", "content": "test"}]))
        payload = json.loads(cls.return_value.request.call_args.kwargs["body"])
        self.assertEqual(payload["provider"], {"max_price": {"prompt": 0, "completion": 0}, "allow_fallbacks": False})
        self.assertEqual(cls.return_value.request.call_args.args[1], "/api/v1/chat/completions")

    @patch("apollo_intelligence_gateway.http.client.HTTPSConnection")
    def test_groq_only_active_reviewed_free_plan_chat_models(self, cls):
        response = cls.return_value.getresponse.return_value
        response.status = 200
        response.read.return_value = json.dumps({"data": [
            {"id": "openai/gpt-oss-120b", "active": True},
            {"id": "openai/gpt-oss-20b", "active": False},
            {"id": "whisper-large-v3", "active": True},
            {"id": "unlisted-paid-model", "active": True}
        ]}).encode()
        transport = OpenAITransport("https://api.groq.com/openai/v1", "test-key")
        self.assertEqual(transport.discover(True), [{"id": "openai/gpt-oss-120b", "execution_status": "listed"}])
        self.assertEqual(cls.return_value.request.call_args.args[1], "/openai/v1/models")
        with self.assertRaises(GatewayError):
            list(transport.chat("unlisted-paid-model", [{"role": "user", "content": "test"}]))
        with self.assertRaisesRegex(GatewayError, "dashboard"):
            transport.usage()

    def test_direct_endpoints_and_rejected_lookalike_paths(self):
        for url in ("https://openrouter.ai/api/v1", "https://api.groq.com/openai/v1"):
            self.assertEqual(validate_url(url).scheme, "https")
        for url in ("https://openrouter.ai/v1", "https://api.groq.com:8080/openai/v1",
                    "https://unknown.example/api/v1", "https://openrouter.ai/api/v1/../v1"):
            with self.assertRaises(GatewayError):
                validate_url(url)
        from dataclasses import replace
        paid = replace(self.route, url="https://openrouter.ai/api/v1", model="vendor/paid")
        self.gateway(routes=(paid,)).consult(self.job)
        self.factory.assert_not_called()
    @patch("apollo_intelligence_gateway.http.client.HTTPConnection")
    def test_discovery_and_stream(self, cls):
        conn = cls.return_value
        response = conn.getresponse.return_value
        response.status = 200
        response.read.return_value = b'{"data":[{"id":"example","execution_status":"ready"}]}'
        transport = OpenAITransport("http://localhost:3001/v1", "secret")
        self.assertEqual(transport.discover(True)[0]["id"], "example")
        self.assertEqual(conn.request.call_args.kwargs["headers"]["Authorization"], "Bearer secret")
        response.readline.side_effect = [b'data: {"choices":[{"delta":{"content":"hi"}}]}\n',
                                         b'data: {"choices":[],"usage":{"total_tokens":2}}\n',
                                         b'data: [DONE]\n']
        chunks = list(OpenAITransport("http://localhost:3001/v1", "secret").chat("example", [{"role":"user","content":"hi"}], True))
        self.assertEqual(chunks[0]["choices"][0]["delta"]["content"], "hi")
        self.assertEqual(chunks[1]["usage"]["total_tokens"], 2)

    @patch("apollo_intelligence_gateway.http.client.HTTPConnection")
    def test_http_error_never_reads_secret_body(self, cls):
        response = cls.return_value.getresponse.return_value
        response.status = 429
        response.read.return_value = b"secret"
        with self.assertRaisesRegex(GatewayError, "^HTTP 429$"):
            OpenAITransport("http://localhost:3001/v1", "secret").discover()
        response.read.assert_not_called()


if __name__ == "__main__":
    unittest.main()
