"""Private XTTS server using Apollo's existing isolated synthesis engine."""
import argparse
import hmac
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import secrets
import stat
import sys
import tempfile
import threading

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from apollo_remote_xtts import TOKEN_RE, MAX_WAV, SERVER_PORT, checked_request, wav_frames

MAX_BODY = 16384


def token_file(path):
    path = Path(path)
    if path.is_symlink():
        raise ValueError("Token file must not be a symlink.")
    if not path.exists():
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(fd, "w", encoding="ascii") as f:
            f.write(secrets.token_hex(32) + "\n")
    st = path.stat()
    if not stat.S_ISREG(st.st_mode) or st.st_size > 80 or (os.name != "nt" and st.st_mode & 0o077):
        raise ValueError("Token file must be private (0600) and regular.")
    token = path.read_text(encoding="ascii").strip()
    if not TOKEN_RE.fullmatch(token):
        raise ValueError("Invalid token file.")
    return token


class VoiceService:
    def __init__(self, engine, model_dir, reference, device="cuda"):
        self.engine = engine
        self.model_dir = Path(model_dir).resolve()
        self.reference = Path(reference).resolve()
        if any(not (self.model_dir / name).is_file() for name in ("config.json","model.pth","vocab.json")):
            raise ValueError("Reviewed XTTS model files missing.")
        if not self.reference.is_file() or self.reference.suffix.lower() != ".wav":
            raise ValueError("Configure a consented server-side WAV reference.")
        if self.reference.stat().st_size > 12 * 1024 * 1024:
            raise ValueError("Reference WAV is too large.")
        if device not in ("cuda","cpu"):
            raise ValueError("Choose explicit CUDA or CPU; no silent fallback.")
        self.device = device
        self.lock = threading.Lock()

    def synthesize(self, payload):
        request = checked_request(payload)
        if not self.lock.acquire(blocking=False):
            raise BlockingIOError("Voice engine is busy.")
        try:
            with tempfile.TemporaryDirectory(prefix="apollo-remote-xtts-") as tmp:
                out = Path(tmp) / "result.wav"
                request.update(model_dir=str(self.model_dir), reference=str(self.reference),
                               device=self.device, output_path=str(out),
                               tuning={**request["tuning"],"enable_text_splitting":True})
                self.engine.synthesize(request)
                with out.open("rb") as f:
                    data = f.read(MAX_WAV + 1)
                wav_frames(data)
                return data
        finally:
            self.lock.release()


def handler_factory(service, token):
    class Handler(BaseHTTPRequestHandler):
        server_version = "ApolloXTTS/1"
        def setup(self):
            super().setup()
            self.connection.settimeout(15)
        def log_message(self, *args):
            # No prompts, audio references, credentials or arbitrary request paths.
            pass
        def _send(self, status, data, content_type="application/json"):
            self.send_response(status)
            self.send_header("Content-Type", content_type)
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            try:
                self.wfile.write(data)
            except OSError:
                pass  # Client cancelled or disconnected; no stored WAV.
        def _json(self, status, obj):
            self._send(status, json.dumps(obj).encode())
        def _authorized(self):
            if not hmac.compare_digest(self.headers.get("Authorization","").encode("latin-1"), ("Bearer "+token).encode("ascii")):
                self._json(401, {"error":"Authentication required"})
                return False
            return True
        def do_GET(self):
            if self._authorized():
                if self.path == "/health":
                    self._json(200, {"service":"Apollo XTTS","device":service.device,
                                     "loopback_only":True,"busy":service.lock.locked()})
                else:
                    self._json(404, {"error":"Not found"})
        def do_POST(self):
            if not self._authorized():
                return
            if self.path != "/synthesize":
                self._json(404, {"error":"Not found"});return
            try:
                length = int(self.headers.get("Content-Length","0"))
                if not 0 < length <= MAX_BODY:
                    self._json(413, {"error":"Invalid body size"});return
                payload = json.loads(self.rfile.read(length))
                checked_request(payload)
            except (ValueError, OSError, UnicodeError):
                self._json(400, {"error":"Invalid synthesis request"});return
            try:
                data = service.synthesize(payload)
            except BlockingIOError:
                self._json(429, {"error":"Voice engine busy"});return
            except Exception:
                self._json(503, {"error":"Synthesis failed; inspect private server runtime"});return
            self._send(200, data, "audio/wav")
    return Handler


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--model-dir", required=True)
    parser.add_argument("--reference", required=True, help="One consented WAV already on this server")
    parser.add_argument("--token-file", required=True, help="Private token file outside source control")
    parser.add_argument("--device", choices=("cuda","cpu"), default="cuda")
    parser.add_argument("--port", type=int, default=SERVER_PORT)
    args=parser.parse_args(argv)
    if not 1 <= args.port <= 65535:
        parser.error("Invalid port")
    from modules.voice_imprint_trainer.xtts_worker import XTTSEngine
    try:
        service = VoiceService(XTTSEngine(),args.model_dir,args.reference,args.device)
        token = token_file(args.token_file)
        with ThreadingHTTPServer(("127.0.0.1",args.port),handler_factory(service,token)) as server:
            print(f"Apollo XTTS is listening on loopback port {args.port}. Use verified SSH forwarding.",flush=True)
            server.serve_forever()
    except (ValueError,OSError) as exc:
        parser.exit(2,f"XTTS setup refused: {exc}\n")
    except KeyboardInterrupt:
        return 0


if __name__=="__main__":
    main()
