"""Owner-approved restart handoff for Git source updates.

The detached helper waits for the previous Apollo PID to exit before relaunching
the app. It cannot merge code, download files or bypass the GUI's close veto.
"""
from pathlib import Path
import argparse
import os
import re
import subprocess
import sys

from apollo_update import updater_python

NOTICE_ENV = "APOLLO_GIT_RESTART_COMMIT"
COMMIT = re.compile(r"[0-9a-f]{40,64}\Z")


def local_head(base):
    """Read the actual checked-out commit without fetching or changing files."""
    try:
        return subprocess.check_output(["git", "-C", str(base), "rev-parse", "HEAD"],
            text=True, timeout=3, stderr=subprocess.DEVNULL,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0)).strip()
    except (OSError, subprocess.SubprocessError):
        return None


def schedule_restart(base, commit):
    base = Path(base).resolve()
    if not COMMIT.fullmatch(str(commit)):
        raise ValueError("Missing verified installed Git commit.")
    script = base / "apollo_git_restart.py"
    if not script.is_file() or not (base / "launch_apollo.pyw").is_file():
        raise FileNotFoundError("Apollo restart helper or application launcher is missing.")
    args = [updater_python(base), "-u", str(script), "--wait-pid", str(os.getpid()),
            "--commit", commit]
    logs = base / "storage" / "updates" / "logs"
    logs.mkdir(parents=True, exist_ok=True)
    with (logs / "git-restart.log").open("a", encoding="utf-8") as log:
        return subprocess.Popen(args, cwd=str(base), stdin=subprocess.DEVNULL,
            stdout=log, stderr=subprocess.STDOUT,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            start_new_session=os.name != "nt")


def restart(base, pid, commit):
    from apollo_updater import wait_for_pid
    base = Path(base).resolve()
    if not COMMIT.fullmatch(str(commit)):
        raise ValueError("Missing verified installed Git commit.")
    if not wait_for_pid(pid, timeout=120):
        raise RuntimeError("Previous Apollo process is still running; no second instance was started.")
    # Ensure the installed commit is still the one the owner just approved.
    head = subprocess.check_output(["git", "-C", str(base), "rev-parse", "HEAD"],
                                   text=True, timeout=15).strip()
    if head != commit:
        raise RuntimeError("Git HEAD changed again; start Apollo manually after reviewing the checkout.")
    python = Path(updater_python(base))
    if os.name == "nt" and python.with_name("pythonw.exe").is_file():
        python = python.with_name("pythonw.exe")
    env = os.environ.copy()
    env[NOTICE_ENV] = commit
    env.pop("PYTHONHOME", None)
    env.pop("PYTHONPATH", None)
    return subprocess.Popen([str(python), str(base / "launch_apollo.pyw")],
                            cwd=str(base), env=env, stdin=subprocess.DEVNULL,
                            creationflags=getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0),
                            start_new_session=os.name != "nt")


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--wait-pid", required=True, type=int)
    parser.add_argument("--commit", required=True)
    args = parser.parse_args()
    try:
        process = restart(Path(__file__).resolve().parent, args.wait_pid, args.commit)
        print(f"Restart launched (PID {process.pid}).", flush=True)
        return 0
    except Exception as exc:
        message = "Apollo updated, but automatic restart failed. Start Apollo manually.\n" + str(exc)
        print(message, flush=True)
        if os.name == "nt":
            import ctypes
            ctypes.windll.user32.MessageBoxW(None, message, "Apollo update", 0x10)
        return 1


if __name__ == "__main__":
    sys.exit(main())
