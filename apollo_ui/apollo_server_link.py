"""Owner-operated private GPU link and synthetic inference benchmark.

No cloud API keys, provisioning, spending, prompt uploads from Apollo memory,
or configuration changes. Native Ollama listens only behind verified SSH.
"""
import argparse
import http.client
import json
import re
import shutil
import statistics
import subprocess
import time

REMOTE_PORT = 11434
TUNNEL_PORT = 11435
MAX_RESPONSE = 512 * 1024
MODEL_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9._:/@+-]{0,159}\Z")
HOST_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9.-]{0,252}\Z")
USER_RE = re.compile(r"[A-Za-z_][A-Za-z0-9_.-]{0,63}\Z")
PROBLEMS = (
    ("Return only the integer: 18 * 7 + 4.", "130"),
    ("Return only the integer: sum(range(1, 11)) in Python.", "55"),
    ("Return only the integer: how many seconds are in 3 minutes?", "180"),
)


def port_number(value):
    if isinstance(value, bool) or not isinstance(value, int) or not 1 <= value <= 65535:
        raise ValueError("Port must be 1..65535.")
    return value


def tunnel_args(host, user, ssh_port=22, local_port=TUNNEL_PORT, binary="ssh", voice=False):
    if not isinstance(host, str) or not HOST_RE.fullmatch(host):
        raise ValueError("Use the verified server IPv4 address or DNS name.")
    if not isinstance(user, str) or not USER_RE.fullmatch(user):
        raise ValueError("Enter the server's SSH username.")
    port_number(ssh_port)
    port_number(local_port)
    if local_port == REMOTE_PORT:
        raise ValueError("Keep local Ollama on 11434; use a different tunnel port.")
    args = [binary, "-N", "-T", "-o", "ExitOnForwardFailure=yes",
            "-o", "StrictHostKeyChecking=yes", "-o", "ServerAliveInterval=15",
            "-o", "ServerAliveCountMax=3", "-o", "ForwardAgent=no",
            "-o", "BatchMode=yes", "-o", "ControlMaster=no",
            "-o", "GatewayPorts=no",
            "-L", f"127.0.0.1:{local_port}:127.0.0.1:{REMOTE_PORT}",
            "-p", str(ssh_port)]
    if voice:
        if local_port == 18767:
            raise ValueError("Use a different local inference port when forwarding voice.")
        args += ["-L", "127.0.0.1:18767:127.0.0.1:8767"]
    return args + [f"{user}@{host}"]


def _json_request(port, path, payload=None, timeout=20):
    # No environment HTTP proxy or user-provided network destination. The
    # owner starts the SSH tunnel separately and verifies its host key.
    connection = http.client.HTTPConnection("127.0.0.1", port_number(port), timeout=timeout)
    try:
        encoded = None if payload is None else json.dumps(payload).encode()
        connection.request("GET" if encoded is None else "POST", path, body=encoded,
                           headers={"Content-Type": "application/json"})
        response = connection.getresponse()
        if response.status != 200:
            raise RuntimeError(f"Ollama returned HTTP {response.status}.")
        data = response.read(MAX_RESPONSE + 1)
        if len(data) > MAX_RESPONSE:
            raise RuntimeError("Oversized Ollama response refused.")
        result = json.loads(data)
        if not isinstance(result, dict):
            raise ValueError("Unexpected Ollama response.")
        return result
    finally:
        connection.close()


def models(port):
    result = _json_request(port, "/api/tags", timeout=5)
    return sorted({name for row in result.get("models", []) if isinstance(row, dict)
                   for name in [row.get("name") or row.get("model")]
                   if isinstance(name, str) and MODEL_RE.fullmatch(name)})


def benchmark(port, model, repeats=1, *, request=None, allow_managed_cloud=False):
    if not isinstance(model, str) or not MODEL_RE.fullmatch(model):
        raise ValueError("Select an explicit installed model.")
    if (model.lower().endswith(":cloud") or model.lower().endswith("-cloud")) and not allow_managed_cloud:
        raise ValueError("Cloud models are not permitted for this benchmark.")
    if isinstance(repeats, bool) or not isinstance(repeats, int) or not 1 <= repeats <= 3:
        raise ValueError("Benchmark repeats must be 1..3.")
    port_number(port)
    request = request or _json_request
    listing = request(port, "/api/tags", timeout=5)
    available = {row.get("name") or row.get("model") for row in listing.get("models", [])
                 if isinstance(row, dict)}
    if model not in available:
        raise ValueError("Model is not installed on this endpoint; no fallback or automatic pull.")
    samples = []
    for _ in range(repeats):
        for prompt, expected in PROBLEMS:
            payload = {"model": model, "messages": [{"role": "user", "content": prompt}],
                       "stream": False, "keep_alive": "1m",
                       "options": {"temperature": 0, "num_ctx": 2048, "num_predict": 96}}
            started = time.monotonic()
            result = request(port, "/api/chat", payload, timeout=90)
            elapsed = time.monotonic() - started
            message = result.get("message") or {}
            answer = str(message.get("content") or "").strip()
            count = result.get("eval_count")
            duration = result.get("eval_duration")
            speed = (count * 1_000_000_000 / duration if type(count) is int and count > 0
                     and type(duration) is int and duration > 0 else None)
            samples.append({"elapsed_seconds": round(elapsed, 3),
                            "tokens_per_second": round(speed, 2) if speed is not None else None,
                            "exact_match": answer == expected})
    speeds = [s["tokens_per_second"] for s in samples if s["tokens_per_second"] is not None]
    return {"endpoint": f"http://127.0.0.1:{port}", "model": model,
            "synthetic_only": True, "samples": samples,
            "median_tokens_per_second": round(statistics.median(speeds), 2) if speeds else None,
            "median_wall_seconds": round(statistics.median(s["elapsed_seconds"] for s in samples), 3),
            "exact_matches": sum(s["exact_match"] for s in samples), "total": len(samples)}


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="action", required=True)
    connect = commands.add_parser("connect", help="Keep a verified SSH tunnel open in this terminal")
    connect.add_argument("--host", required=True)
    connect.add_argument("--user", required=True)
    connect.add_argument("--ssh-port", type=int, default=22)
    connect.add_argument("--local-port", type=int, default=TUNNEL_PORT)
    connect.add_argument("--voice", action="store_true", help="Also forward private XTTS")
    for name in ("probe", "benchmark"):
        command = commands.add_parser(name)
        command.add_argument("--port", type=int, default=TUNNEL_PORT)
        if name == "benchmark":
            command.add_argument("--model", required=True)
            command.add_argument("--repeats", type=int, default=1)
            command.add_argument("--approve-managed-cloud-benchmark", action="store_true", help="Allow fixed synthetic prompts to a hosted model; usage may incur charges")
    args = parser.parse_args(argv)
    try:
        if args.action == "connect":
            binary = shutil.which("ssh")
            if not binary:
                raise RuntimeError("Install OpenSSH client and verify the server host key first.")
            command = tunnel_args(args.host, args.user, args.ssh_port, args.local_port, binary, args.voice)
            print(f"Starting private tunnel at 127.0.0.1:{args.local_port}. Ctrl+C disconnects.")
            print("This does not change Apollo's configured model or stop a billable GPU.")
            return subprocess.call(command)
        result = ({"models": models(args.port)} if args.action == "probe"
                  else benchmark(args.port, args.model, args.repeats, allow_managed_cloud=args.approve_managed_cloud_benchmark))
        print(json.dumps(result, indent=2))
        return 0
    except (OSError, RuntimeError, ValueError) as exc:
        parser.exit(2, f"Server link: {exc}\n")
    except KeyboardInterrupt:
        return 130


if __name__ == "__main__":
    raise SystemExit(main())
