"""Bounded self-upgrade candidates; never execute, install, publish or merge them.

Model-callable staging is deliberately separate from the owner UI export. The
export is a review artifact, not permission to run arbitrary code. Use normal
Foundry isolation, independent CI and the verified release/updater afterwards.
"""
from __future__ import annotations

import ast
from datetime import datetime, timezone
import difflib
import hashlib
import json
import os
import shutil
import subprocess
import tempfile
from pathlib import Path, PurePosixPath, PureWindowsPath
import re
import uuid

MAX_FILES = 25
MAX_FILE = 512 * 1024
MAX_TOTAL = 2 * 1024 * 1024
MAX_MANIFEST = 128 * 1024
ID_RE = re.compile(r"^[a-f0-9]{32}$")
PART_RE = re.compile(r"^[A-Za-z0-9_][A-Za-z0-9_.-]{0,100}$")
PROTECTED_MODULES = {"self_improvement_lab", "architect_bridge", "update_manager",
                     "permission_manager", "security_manager", "system_tools", "workflow_intelligence"}
PROTECTED_PREFIXES = ("apollo_self_upgrade", "apollo_upgrade_pretest", "apollo_upgrade_workflow", "apollo_workflows", "apollo_workflow_chat", "apollo_architect", "apollo_update",
                      "apollo_git", "apollo_release", "apollo_storage", "apollo_backup",
                      "apollo_runtime", "apollo_capabilit", "apollo_device", "apollo_fleet",
                      "apollo_intelligence_gateway", "apollo_server", "apollo_foundry",
                      "apollo_config", "apollo_setup", "apollo_pi", "apollo_cluster",
                      "apollo_health", "apollo_initiative_scheduler")
WINDOWS_DEVICES = {"CON", "PRN", "AUX", "NUL", *(f"COM{i}" for i in range(1, 10)),
                   *(f"LPT{i}" for i in range(1, 10))}


class UpgradeError(ValueError):
    pass


def sha(data):
    return hashlib.sha256(data).hexdigest()


def _json(data):
    return json.dumps(data, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")


def _now():
    return datetime.now(timezone.utc).isoformat()


def checked_rel(value):
    """A narrow allowlist for source candidates, relative to apollo_ui.

    Safety/permission/update/credential code, configuration, CI and all private
    storage are out of scope for autonomous staging. Such edits need a separate
    human-directed developer branch.
    """
    if not isinstance(value, str) or len(value) > 240 or "\\" in value or ":" in value:
        raise UpgradeError("Expected a relative forward-slash source path.")
    p = PurePosixPath(value)
    w = PureWindowsPath(value)
    parts = value.split("/")
    if p.is_absolute() or w.drive or w.root or any(not PART_RE.fullmatch(x)
            or x.endswith(".") or x.split(".")[0].upper() in WINDOWS_DEVICES for x in parts):
        raise UpgradeError("Unsafe source path.")
    if p.suffix != ".py":
        raise UpgradeError("Only Python source is supported in this release workflow.")
    if len(parts) == 1:
        name = parts[0].lower()
        if name != "main.py" and not name.startswith("apollo_"):
            raise UpgradeError("Source is not in the autonomous candidate allowlist.")
        if name.startswith(PROTECTED_PREFIXES):
            raise UpgradeError("Protected core requires a separate human-directed change.")
    elif len(parts) == 3 and parts[0] == "modules" and parts[2] == "module.py":
        if parts[1].lower() in PROTECTED_MODULES:
            raise UpgradeError("Protected module requires a separate human-directed change.")
    elif len(parts) == 2 and parts[0] == "tests" and parts[1].startswith("test_"):
        pass
    else:
        raise UpgradeError("Source is not in the autonomous candidate allowlist.")
    return p


def _safe_path(root, rel):
    path = root
    if root.is_symlink():
        raise UpgradeError("Symlinked workspace is forbidden.")
    for part in rel.parts:
        path = path / part
        if path.is_symlink():
            raise UpgradeError("Symlinked source or candidate is forbidden.")
    return path


def _read(path, limit=MAX_FILE):
    if not path.is_file() or path.is_symlink():
        raise UpgradeError("Missing or symlinked source/candidate: " + path.name)
    with path.open("rb") as handle:
        data = handle.read(limit + 1)
    if len(data) > limit:
        raise UpgradeError("Source or candidate exceeds byte budget.")
    return data


def _text(data):
    try:
        return data.decode("utf-8")
    except UnicodeDecodeError:
        raise UpgradeError("Only UTF-8 Python files can be staged.") from None


def _diff(rel, original, proposed):
    old = [] if original is None else _text(original).splitlines(keepends=True)
    new = _text(proposed).splitlines(keepends=True)
    # Git's patch format requires an explicit marker for files without final newline.
    # Paths are ASCII, validated and bounded above.
    a = "/dev/null" if original is None else "a/apollo_ui/" + rel
    b = "b/apollo_ui/" + rel
    result = [f"diff --git a/apollo_ui/{rel} b/apollo_ui/{rel}\n"]
    if original is None:
        result.append("new file mode 100644\n")
    for line in difflib.unified_diff(old, new, fromfile=a, tofile=b):
        if not line.endswith("\n"):
            line += "\n\\ No newline at end of file\n"
        result.append(line)
    return "".join(result)


class SelfUpgradeStore:
    def __init__(self, base_dir):
        self.base = Path(base_dir).resolve()
        self.root = _safe_path(self.base, PurePosixPath("workspace/self_improvement"))
        self.root.mkdir(parents=True, exist_ok=True)

    def _folder(self, folder):
        # Accept the returned full folder for backward-compatible model tool calls,
        # but never treat an arbitrary path as authority.
        path = Path(folder)
        if path.is_absolute():
            if path.parent != self.root:
                raise UpgradeError("Proposal is outside the self-improvement workspace.")
            ident = path.name
        else:
            ident = str(path)
        if not ID_RE.fullmatch(ident):
            raise UpgradeError("Legacy/text proposals are read-only; restage their changes for review.")
        return _safe_path(self.root, PurePosixPath(ident))

    def original(self, rel):
        path = _safe_path(self.base, checked_rel(rel))
        return _read(path) if path.exists() else None

    def stage(self, title, summary, changes):
        if not isinstance(title, str) or not title.strip() or len(title) > 160:
            raise UpgradeError("Provide a title of 1–160 characters.")
        if not isinstance(summary, str) or not summary.strip() or len(summary) > 6000:
            raise UpgradeError("Provide a summary of 1–6,000 characters.")
        if not isinstance(changes, list) or not 1 <= len(changes) <= MAX_FILES:
            raise UpgradeError(f"Stage 1–{MAX_FILES} Python files.")
        prepared = []
        used = set()
        size = 0
        for change in changes:
            if not isinstance(change, dict):
                raise UpgradeError("Expected path and content for each change.")
            rel = checked_rel(change.get("path")).as_posix()
            if rel.casefold() in used:
                raise UpgradeError("Duplicate or case-colliding path.")
            used.add(rel.casefold())
            content = change.get("content")
            if not isinstance(content, str):
                raise UpgradeError("Candidate content must be text.")
            data = content.encode("utf-8")
            size += len(data)
            if not data or len(data) > MAX_FILE or size > MAX_TOTAL:
                raise UpgradeError("Candidate is empty or exceeds the file/total byte budget.")
            original = self.original(rel)
            if data == original:
                raise UpgradeError("Unchanged file is not an upgrade candidate: " + rel)
            if original is not None:
                _text(original)
            prepared.append((rel, original, data))
        ident = uuid.uuid4().hex
        folder = self.root / ident
        folder.mkdir()
        candidate = folder / "candidate"
        candidate.mkdir()
        entries = []
        for rel, original, data in sorted(prepared):
            target = candidate / Path(rel)
            target.parent.mkdir(parents=True, exist_ok=True)
            with target.open("xb") as handle:
                handle.write(data)
            entries.append({"path": rel, "original_sha256": None if original is None else sha(original),
                            "candidate_sha256": sha(data)})
        manifest = {"schema": 2, "id": ident, "title": title, "summary": summary,
                    "created_at": _now(), "status": "staged", "changes": entries}
        (folder / "proposal.json").write_bytes(_json(manifest))
        return {"created": True, "folder": str(folder), "id": ident, "file_count": len(entries),
                "status": "staged", "fingerprint": sha(_json(manifest)),
                "applied": False}

    def review(self, folder):
        folder = self._folder(folder)
        manifest = json.loads(_read(folder / "proposal.json", MAX_MANIFEST))
        if not isinstance(manifest, dict) or manifest.get("schema") != 2 or manifest.get("id") != folder.name:
            raise UpgradeError("Invalid proposal manifest.")
        entries = manifest.get("changes")
        if not isinstance(entries, list) or not 1 <= len(entries) <= MAX_FILES:
            raise UpgradeError("Invalid proposal file count.")
        candidate = _safe_path(folder, PurePosixPath("candidate"))
        if not candidate.is_dir():
            raise UpgradeError("Candidate directory missing.")
        expected = set()
        used = set()
        hashes = {}
        originals = {}
        errors = []
        patches = []
        total = 0
        for item in entries:
            if not isinstance(item, dict):
                raise UpgradeError("Invalid manifest entry.")
            relpath = checked_rel(item.get("path"))
            rel = relpath.as_posix()
            if rel.casefold() in used:
                raise UpgradeError("Duplicate manifest path.")
            used.add(rel.casefold())
            expected.add(rel)
            data = _read(_safe_path(candidate, relpath))
            original = self.original(rel)
            total += len(data) + (len(original) if original is not None else 0)
            if total > MAX_TOTAL * 2:
                raise UpgradeError("Review source exceeds byte budget.")
            if sha(data) != item.get("candidate_sha256"):
                errors.append({"file": rel, "error": "Candidate changed after staging."})
            if (None if original is None else sha(original)) != item.get("original_sha256"):
                errors.append({"file": rel, "error": "Live source changed; restage against current code."})
            if data == original:
                errors.append({"file": rel, "error": "No code change."})
            try:
                ast.parse(_text(data), filename=rel)
            except (SyntaxError, UpgradeError) as exc:
                errors.append({"file": rel, "error": str(exc)[:500]})
            hashes[rel] = sha(data)
            originals[rel] = None if original is None else sha(original)
            patches.append(_diff(rel, original, data))
        observed = set()
        for index, path in enumerate(candidate.rglob("*")):
            if index >= 4 * MAX_FILES:
                raise UpgradeError("Unexpected candidate directory expansion.")
            if path.is_symlink():
                raise UpgradeError("Symlink discovered in candidate.")
            if path.is_file():
                observed.add(path.relative_to(candidate).as_posix())
        if expected != observed:
            errors.append({"file": "candidate", "error": "Missing or unlisted files."})
        return {"ok": not errors, "errors": errors, "hashes": hashes,
                "originals": originals, "fingerprint": sha(_json(manifest)), "id": folder.name,
                "title": str(manifest.get("title"))[:160], "patch": "".join(patches),
                "execution": "not run", "applied": False}

    def export_reviewed(self, folder, expected_fingerprint):
        """Called by the owner UI only, after displaying the exact diff.

        The patch is still untrusted; success means export, not runtime test,
        GitHub publication, merge, or permission to modify the active app.
        """
        folder = self._folder(folder)
        review = self.review(folder)
        if not review["ok"] or review["fingerprint"] != expected_fingerprint:
            raise UpgradeError("Candidate changed, failed static checks or does not match review.")
        encoded = review["patch"].encode("utf-8")
        # Unique filenames; do not overwrite anything or treat approval as an
        # executable capability. The patch digest binds the actual export.
        export_id = uuid.uuid4().hex
        patch = folder / f"reviewed-{export_id}.patch"
        receipt = folder / f"reviewed-{export_id}.json"
        with patch.open("xb") as handle:
            handle.write(encoded)
        record = {"proposal_id": review["id"], "fingerprint": expected_fingerprint,
                  "patch_sha256": sha(encoded), "reviewed_at": _now(),
                  "static_checks": "pass", "runtime_tests": "not run",
                  "installed": False, "published": False,
                  "next": "Independent branch review, isolated tests, owner-approved merge, normal updater."}
        with receipt.open("xb") as handle:
            handle.write(_json(record))
        return {"patch": str(patch), "receipt": str(receipt), **record}

    def prepare_git_candidate(self, folder, expected_fingerprint):
        """Build an isolated local commit on a new branch, never check it out.

        An explicit owner action is required; this is not exposed via model tools.
        The temporary Git index is seeded from HEAD, not the live index or
        workspace. No source/private-state files are copied into a worktree.
        No network operation is performed.
        """
        folder = self._folder(folder)
        review = self.review(folder)
        if not review["ok"] or review["fingerprint"] != expected_fingerprint:
            raise UpgradeError("Candidate changed or failed static checks.")
        binary = shutil.which("git")
        if binary is None:
            raise UpgradeError("Git is not installed.")
        if self.base.name != "apollo_ui":
            raise UpgradeError("Use Apollo's canonical Git checkout (apollo_ui).")
        repo = self.base.parent
        clean_env = {key: value for key, value in os.environ.items() if not key.startswith("GIT_")}
        clean_env["GIT_TERMINAL_PROMPT"] = "0"
        with tempfile.TemporaryDirectory(prefix="apollo-candidate-") as tmp:
            hooks = Path(tmp) / "empty-hooks"
            hooks.mkdir()
            env = dict(clean_env)
            env["GIT_INDEX_FILE"] = str(Path(tmp) / "index")
            def git(*args, input_data=None, check=True):
                try:
                    result = subprocess.run(
                        [binary, "-C", str(repo), "-c", f"core.hooksPath={hooks}",
                         *args], env=env, input=input_data, stdout=subprocess.PIPE,
                        stderr=subprocess.PIPE, timeout=25, check=False)
                except (OSError, subprocess.TimeoutExpired) as exc:
                    raise UpgradeError("Local Git operation did not complete.") from exc
                if check and result.returncode:
                    # Do not echo arbitrary Git output into the model context.
                    raise UpgradeError(f"Git {args[0]} failed; check Git setup, source and author identity.")
                return result
            root = git("rev-parse", "--show-toplevel").stdout.decode().strip()
            if Path(root).resolve() != repo.resolve():
                raise UpgradeError("Expected Apollo checkout root.")
            head = git("rev-parse", "--verify", "HEAD").stdout.decode().strip()
            for rel, original in review["originals"].items():
                tracked = "apollo_ui/" + rel
                entry = git("ls-tree", head, "--", tracked).stdout
                if not entry:
                    if original is not None:
                        raise UpgradeError("Uncommitted source differs from HEAD; restage after updating.")
                    continue
                if not entry.startswith((b"100644 blob ", b"100755 blob ")):
                    raise UpgradeError("Candidate target is not a regular tracked file.")
                data = git("show", f"{head}:{tracked}").stdout
                if original != sha(data):
                    raise UpgradeError("Live source bytes differ from HEAD; update/restage (including line endings).")
            git("read-tree", head)
            payload = review["patch"].encode("utf-8")
            git("apply", "--cached", "--check", "--whitespace=nowarn", "-", input_data=payload)
            git("apply", "--cached", "--whitespace=nowarn", "-", input_data=payload)
            for rel, candidate in review["hashes"].items():
                if sha(git("show", ":apollo_ui/" + rel).stdout) != candidate:
                    raise UpgradeError("Staged Git bytes do not match the reviewed candidate.")
            tree = git("write-tree").stdout.decode().strip()
            commit = git("commit-tree", tree, "-p", head, "--no-gpg-sign",
                         "-m", "Apollo reviewed self-upgrade candidate " + review["id"]).stdout.decode().strip()
            if git("rev-parse", "--verify", "HEAD").stdout.decode().strip() != head:
                raise UpgradeError("HEAD changed during review; try again from the new base.")
            branch = "apollo-candidate/" + review["id"] + "-" + uuid.uuid4().hex[:8]
            git("update-ref", "refs/heads/" + branch, commit, "0" * len(commit))
        result = {"branch": branch, "commit": commit, "base_commit": head,
                  "fingerprint": expected_fingerprint, "runtime_tests": "not run",
                  "installed": False, "published": False, "created_at": _now()}
        receipt = folder / ("candidate-" + branch.rsplit("-", 1)[-1] + ".json")
        with receipt.open("xb") as handle:
            handle.write(_json(result))
        return result

