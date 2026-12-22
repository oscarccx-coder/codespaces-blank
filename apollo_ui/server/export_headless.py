"""Prepare a clean, minimal headless Apollo Linux bundle, without private data."""
import argparse
import hashlib
import json
from pathlib import Path
import shutil

# Explicit minimal dependencies of apollo_pi.py, not a recursive repository copy.
FILES = ("apollo_pi.py", "apollo_config.py", "apollo_storage.py", "memory.py",
         "ollama_client.py", "apollo_model_memory.py")
DEFAULT_CONFIG = {"name": "Apollo", "ollama_url": "http://127.0.0.1:11434",
                  "model": "qwen2.5-coder:7b", "temperature": 0.65,
                  "num_ctx": 4096, "database": "apollo_memory.db", "version": "headless"}
MAX_SOURCE = 512 * 1024


VOICE_FILES = ("apollo_remote_xtts.py", "server/remote_xtts.py",
               "modules/voice_imprint_trainer/xtts_worker.py", "requirements_xtts.txt")


def export_headless(source, destination, *, voice=False):
    source = Path(source).resolve()
    raw_dest = Path(destination).absolute()
    if raw_dest.exists() or raw_dest.is_symlink():
        raise FileExistsError("Choose a new empty destination; existing data is never overwritten.")
    destination = raw_dest.resolve()
    # Keep the deploy bundle outside the active repository and private storage.
    if destination.is_relative_to(source) or source.is_relative_to(destination):
        raise ValueError("Choose a new destination outside Apollo's source directory.")
    collected = {}
    for name in FILES + (VOICE_FILES if voice else ()):
        path = source / name
        if any(parent.is_symlink() for parent in (path, *path.parents) if parent != source and parent.is_relative_to(source)) or path.is_symlink() or not path.is_file() or path.stat().st_size > MAX_SOURCE:
            raise ValueError("Missing, oversized or symlinked reviewed source: " + name)
        data = path.read_bytes()
        if len(data) > MAX_SOURCE:
            raise ValueError("Reviewed source exceeded size limit: " + name)
        collected[name] = data
    # Do not reuse config.json: it may contain a workstation-specific username or URL.
    collected["config.json"] = (json.dumps(DEFAULT_CONFIG, indent=2) + "\n").encode()
    destination.mkdir(mode=0o700, parents=False)
    try:
        for name, data in collected.items():
            target = destination / name
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(data)
        manifest = {"format": 1, "files": {name: hashlib.sha256(data).hexdigest()
                    for name, data in sorted(collected.items())},
                    "private_state_included": False}
        (destination / "SOURCE_MANIFEST.json").write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
        return manifest
    except Exception:
        # The command owns this newly created directory only.
        shutil.rmtree(destination)
        raise


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("destination", type=Path)
    parser.add_argument("--source", type=Path, default=Path(__file__).resolve().parents[1])
    parser.add_argument("--voice", action="store_true", help="Include reviewed XTTS server source only, not model or recordings")
    args = parser.parse_args(argv)
    try:
        manifest = export_headless(args.source, args.destination, voice=args.voice)
    except (OSError, ValueError) as exc:
        parser.exit(2, f"Export refused: {exc}\n")
    print(json.dumps(manifest, indent=2))


if __name__ == "__main__":
    main()
