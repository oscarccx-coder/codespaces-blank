"""Private SSH-tunneled XTTS client; no reference audio or credentials in requests other than auth."""
import http.client
import io
import json
import os
import re
import tempfile
import threading
import wave
from pathlib import Path

LOCAL_PORT = 18767
SERVER_PORT = 8767
TOKEN_RE = re.compile(r"[a-f0-9]{64}\Z")
MAX_TEXT = 1200
MAX_TOTAL_TEXT = 12000
MAX_WAV = 24 * 1024 * 1024
LANGUAGES = frozenset("en es fr de it pt pl tr ru nl cs ar zh-cn ja hu ko hi".split())
TUNING_LIMITS = {"speed": (.65, 1.4), "temperature": (.1, 1.0), "top_k": (1, 100),
                 "top_p": (.1, 1.0), "length_penalty": (-2.0, 3.0),
                 "repetition_penalty": (1.0, 10.0)}


def checked_request(payload):
    if not isinstance(payload, dict) or set(payload) - {"text", "language", "tuning"}:
        raise ValueError("Only text, language and supported tuning are allowed.")
    text = payload.get("text")
    lang = payload.get("language", "en")
    tuning = payload.get("tuning", {})
    if not isinstance(text, str) or not text.strip() or len(text) > MAX_TEXT:
        raise ValueError("Invalid speech text length.")
    if not isinstance(lang, str) or lang not in LANGUAGES:
        raise ValueError("Unsupported language.")
    if not isinstance(tuning, dict) or set(tuning) - set(TUNING_LIMITS):
        raise ValueError("Unsupported XTTS tuning.")
    normal = {}
    for key, val in tuning.items():
        low, high = TUNING_LIMITS[key]
        if type(val) not in (int, float) or not low <= val <= high:
            raise ValueError("XTTS tuning outside allowed range.")
        normal[key] = int(val) if key == "top_k" else float(val)
    return {"text": text.strip(), "language": lang, "tuning": normal}


def wav_frames(data):
    if len(data) > MAX_WAV:
        raise ValueError("Remote WAV exceeds size limit.")
    try:
        with wave.open(io.BytesIO(data), "rb") as audio:
            if (audio.getnchannels(), audio.getsampwidth(), audio.getframerate(),
                audio.getcomptype()) != (1, 2, 24000, "NONE"):
                raise ValueError("Expected 24 kHz mono PCM16 WAV.")
            frames = audio.readframes(audio.getnframes())
            if not frames or len(frames) != audio.getnframes() * 2:
                raise ValueError("Incomplete remote WAV.")
            return frames
    except (EOFError, wave.Error) as exc:
        raise ValueError("Invalid remote WAV.") from exc


class RemoteXTTSClient:
    def __init__(self, token, *, port=LOCAL_PORT):
        if not isinstance(token, str) or not TOKEN_RE.fullmatch(token):
            raise ValueError("Enter the 64-character token generated on your private XTTS server.")
        if type(port) is not int or not 1 <= port <= 65535:
            raise ValueError("Invalid loopback port.")
        self._token = token
        self._port = port
        self._cancel = threading.Event()
        self._lock = threading.Lock()

    @property
    def cancelled(self):
        return self._cancel.is_set()

    def cancel(self):
        # The server may finish its current generation. A cancelled local job
        # won't write or play its returned audio.
        self._cancel.set()

    def _request(self, path, payload=None):
        connection = http.client.HTTPConnection("127.0.0.1", self._port, timeout=120)
        try:
            body = json.dumps(payload).encode() if payload is not None else None
            connection.request("POST" if body is not None else "GET", path, body,
                               {"Authorization": "Bearer " + self._token,
                                "Content-Type": "application/json"})
            response = connection.getresponse()
            if response.status != 200:
                raise RuntimeError(f"Remote XTTS returned HTTP {response.status}.")
            data = response.read(MAX_WAV + 1)
            if len(data) > MAX_WAV:
                raise RuntimeError("Remote speech response exceeds size limit.")
            return data
        finally:
            connection.close()

    def synthesize(self, text, target, language="en", tuning=None):
        if not isinstance(text,str) or not text.strip() or len(text) > MAX_TOTAL_TEXT:
            raise ValueError("Remote voice text is empty or exceeds limit.")
        # Fixed limits, split long replies rather than send an unlimited job.
        chunks = []
        remaining = text.strip()
        while remaining:
            cut = min(len(remaining), MAX_TEXT)
            if cut < len(remaining):
                split = remaining.rfind(" ", 0, cut)
                if split > MAX_TEXT // 2:
                    cut = split
            chunks.append(remaining[:cut].strip())
            remaining = remaining[cut:].strip()
        remote_tuning = {k:v for k,v in (tuning or {}).items() if k in TUNING_LIMITS}
        if not self._lock.acquire(blocking=False):
            raise RuntimeError("Remote voice is already generating.")
        try:
            self._cancel.clear()
            combined = bytearray()
            for chunk in chunks:
                if self._cancel.is_set():
                    raise RuntimeError("Remote voice cancelled.")
                payload = checked_request({"text": chunk, "language": language, "tuning": remote_tuning})
                combined.extend(wav_frames(self._request("/synthesize", payload)))
                if len(combined) > MAX_WAV or self._cancel.is_set():
                    raise RuntimeError("Remote voice cancelled or audio exceeds size limit.")
            target = Path(target)
            target.parent.mkdir(parents=True, exist_ok=True)
            fd, temp = tempfile.mkstemp(prefix=".remote-xtts-", suffix=".wav", dir=target.parent)
            os.close(fd)
            try:
                with wave.open(temp, "wb") as audio:
                    audio.setnchannels(1);audio.setsampwidth(2);audio.setframerate(24000)
                    audio.writeframes(combined)
                if self._cancel.is_set():
                    raise RuntimeError("Remote voice cancelled.")
                os.replace(temp, target)
            finally:
                if os.path.exists(temp):
                    os.unlink(temp)
        finally:
            self._lock.release()
        return {"file": str(target), "backend": "xtts_private_server", "device": "remote",
                "duration_seconds": round(len(combined) / 48000, 3),
                "chunks": len(chunks), "saved": True}
