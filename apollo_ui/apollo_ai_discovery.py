"""Public AI repository discovery and inert, owner-approved acquisition.

No external project is checked out, imported, installed, run, or copied into
Apollo's module loader. The Foundry handoff is a draft project, not a release.
"""
import json
import os
import re
import shutil
import signal
import subprocess
import tempfile
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

API = "https://api.github.com"
MAX_RESULTS = 25
MAX_CANDIDATES = 250
MAX_REPO_BYTES = 150 * 1024 * 1024
MAX_LIBRARY_BYTES = 600 * 1024 * 1024
MAX_CLONES = 12
MAX_RESPONSE = 2 * 1024 * 1024
MAX_GIT_OUTPUT = 512 * 1024
CLONE_TIMEOUT = 150
SHA = re.compile(r"^[0-9a-f]{40}$")
REPO = re.compile(r"^[A-Za-z0-9][A-Za-z0-9-]{0,38}/[A-Za-z0-9_.-]{1,100}$")
PERMISSIVE = frozenset(("MIT", "Apache-2.0", "BSD-2-Clause", "BSD-3-Clause", "ISC",
                        "0BSD", "Unlicense", "Zlib", "BSL-1.0"))
REVIEW = frozenset(("MPL-2.0", "GPL-2.0", "GPL-2.0-only", "GPL-2.0-or-later",
    "GPL-3.0", "GPL-3.0-only", "GPL-3.0-or-later", "AGPL-3.0", "AGPL-3.0-only",
    "AGPL-3.0-or-later", "LGPL-2.1", "LGPL-2.1-only", "LGPL-2.1-or-later",
    "LGPL-3.0", "LGPL-3.0-only", "LGPL-3.0-or-later", "EPL-2.0"))
CATEGORIES = {
    "AI assistants": "AI assistant",
    "Reasoning & agents": "AI reasoning agents",
    "Local models": "local LLM inference",
    "Memory & knowledge": "LLM memory knowledge graph",
    "Coding & automation": "AI coding assistant",
    "Vision & speech": "AI speech vision",
    "Scientific research": "AI scientific research",
}
READABLE = frozenset(("README", "README.MD", "README.RST", "README.TXT", "LICENSE",
                      "LICENSE.MD", "LICENSE.TXT", "LICENCE", "COPYING", "NOTICE",
                      "PYPROJECT.TOML", "REQUIREMENTS.TXT", "PACKAGE.JSON", "DOCKERFILE"))


def now():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def repo_name(value):
    if not isinstance(value, str) or not REPO.fullmatch(value) or value.split("/")[1] in (".", ".."):
        raise ValueError("Enter a GitHub owner/repository name, not a URL or command.")
    return value


def safe_text(value, limit=400):
    return "".join(c if c.isprintable() else " " for c in str(value or ""))[:limit]


def license_status(value):
    if value in PERMISSIVE:
        return "Permissive · review required"
    if value in REVIEW:
        return "Copyleft · licence review required"
    return "Unknown/restricted · cloning blocked"


def check_license(spdx):
    if spdx not in PERMISSIVE | REVIEW:
        raise PermissionError("No supported open-source SPDX licence detected. Do not acquire without licence review.")


def normalized(raw):
    name = repo_name(raw.get("full_name"))
    if raw.get("private") is not False:
        raise PermissionError("Only explicitly public repositories are supported.")
    licence = raw.get("license") or {}
    spdx = safe_text(licence.get("spdx_id") if isinstance(licence, dict) else "", 60)
    size = raw.get("size")
    return {"name": name, "url": "https://github.com/" + name,
            "description": safe_text(raw.get("description"), 450),
            "license": spdx or "Unknown", "language": safe_text(raw.get("language"), 40) or "Unknown",
            "stars": max(0, int(raw.get("stargazers_count") or 0)),
            "updated": safe_text(raw.get("pushed_at") or raw.get("updated_at"), 32),
            "size_kb": size if type(size) is int and size >= 0 else None,
            "archived": bool(raw.get("archived")), "discovered": now()}


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        raise urllib.error.HTTPError(req.full_url, code, "Unexpected redirect blocked", headers, fp)


class GitHubPublic:
    """Unauthenticated, fixed-host, bounded public API requests."""
    def get(self, route):
        if not route.startswith(("/search/repositories?", "/repos/")):
            raise ValueError("Invalid GitHub API route.")
        request = urllib.request.Request(API + route, headers={
            "Accept": "application/vnd.github+json",
            "User-Agent": "Apollo-AI-Discovery/1.0",
        })
        opener = urllib.request.build_opener(NoRedirect())
        try:
            with opener.open(request, timeout=15) as response:
                payload = response.read(MAX_RESPONSE + 1)
        except urllib.error.HTTPError as exc:
            if exc.code in (403, 429):
                raise RuntimeError("GitHub public API limit reached or access denied. Try again later.") from None
            raise RuntimeError(f"GitHub returned HTTP {exc.code}.") from None
        if len(payload) > MAX_RESPONSE:
            raise RuntimeError("GitHub response exceeded the size limit.")
        result = json.loads(payload)
        if not isinstance(result, dict):
            raise ValueError("Unexpected GitHub response format.")
        return result

    def search(self, query):
        query = safe_text(query, 160).strip()
        if not query:
            raise ValueError("Enter a capability or AI topic to discover.")
        params = urllib.parse.urlencode({"q": query + " is:public archived:false",
                                         "sort": "stars", "order": "desc",
                                         "per_page": MAX_RESULTS})
        raw = self.get("/search/repositories?" + params)
        result = []
        items = raw.get("items")
        if not isinstance(items, list):
            raise ValueError("Invalid GitHub search result.")
        for row in items[:MAX_RESULTS]:
            try:
                result.append(normalized(row))
            except (ValueError, PermissionError, TypeError, AttributeError):
                continue
        # Stars are popularity, not security or actual capability quality.
        result.sort(key=lambda r: (r["license"] in PERMISSIVE | REVIEW, r["stars"]), reverse=True)
        return result

    def detail(self, name):
        name = repo_name(name)
        result = normalized(self.get("/repos/" + name))
        if result["name"].casefold() != name.casefold():
            raise ValueError("Repository identity changed; perform a fresh search.")
        return result


def size_tree(path, limit):
    """Bounded accounting; never follow symlinks/junctions."""
    total = 0
    pending = [Path(path)]
    while pending:
        folder = pending.pop()
        try:
            scanner = os.scandir(folder)
        except FileNotFoundError:
            continue
        with scanner as entries:
            for entry in entries:
                try:
                    info = entry.stat(follow_symlinks=False)
                except FileNotFoundError:
                    continue  # Git may atomically rename a temporary pack.
                if entry.is_symlink() or getattr(info, "st_file_attributes", 0) & 0x400:
                    raise PermissionError("Unexpected linked path in acquisition storage.")
                if entry.is_dir(follow_symlinks=False):
                    pending.append(Path(entry.path))
                else:
                    total += info.st_size
                    if total > limit:
                        return total
    return total


def safe_git_env():
    # Deliberately do not inherit API keys, GIT_* options, SSH agent or
    # credentials. Ignore both user and machine Git config/template hooks.
    allowed = ("PATH", "SystemRoot", "WINDIR", "PATHEXT", "TEMP", "TMP", "TMPDIR",
               "LANG", "LC_ALL", "SSL_CERT_FILE", "SSL_CERT_DIR")
    env = {key: os.environ[key] for key in allowed if key in os.environ}
    env.update({"GIT_CONFIG_NOSYSTEM": "1", "GIT_CONFIG_GLOBAL": os.devnull,
                "GIT_CONFIG_SYSTEM": os.devnull, "GIT_TERMINAL_PROMPT": "0",
                "GIT_ALLOW_PROTOCOL": "https", "GIT_PROTOCOL_FROM_USER": "0",
                "GIT_NO_REPLACE_OBJECTS": "1", "GIT_LFS_SKIP_SMUDGE": "1",
                "GCM_INTERACTIVE": "Never"})
    return env


def git_binary():
    binary = shutil.which("git")
    if not binary:
        raise RuntimeError("Git is required. Install Git for Windows and restart Apollo.")
    return str(Path(binary).resolve())


def stop_process(proc):
    if proc.poll() is not None:
        return
    try:
        if os.name == "nt":
            taskkill = Path(os.environ.get("SystemRoot", r"C:\Windows")) / "System32" / "taskkill.exe"
            if taskkill.is_file():
                subprocess.run([str(taskkill), "/PID", str(proc.pid), "/T", "/F"],
                               stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                               timeout=8, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        else:
            os.killpg(proc.pid, signal.SIGKILL)
    except (OSError, subprocess.SubprocessError):
        pass
    if proc.poll() is None:
        proc.kill()
    proc.wait(timeout=10)


def run_git(args, *, cwd, cancel, timeout=20, budget_path=None, budget=MAX_REPO_BYTES):
    """Run fixed Git commands, not repo programs. Output/time/disk bounded."""
    command = [git_binary(), "-c", "credential.helper=", "-c", "http.followRedirects=false",
               "-c", "core.hooksPath=" + os.devnull, "-c", "protocol.file.allow=never",
               "-c", "protocol.ext.allow=never", *args]
    if cancel.is_set():
        raise RuntimeError("Acquisition cancelled.")
    with tempfile.TemporaryFile() as out, tempfile.TemporaryFile() as err:
        kwargs = {"creationflags": getattr(subprocess, "CREATE_NO_WINDOW", 0)} if os.name == "nt" else {"start_new_session": True}
        proc = subprocess.Popen(command, cwd=str(cwd), env=safe_git_env(), stdin=subprocess.DEVNULL,
                                stdout=out, stderr=err, **kwargs)
        start = time.monotonic()
        try:
            while proc.poll() is None:
                if cancel.is_set():
                    raise RuntimeError("Acquisition cancelled.")
                if time.monotonic() - start > timeout:
                    raise TimeoutError("Git operation exceeded the time budget.")
                if os.fstat(out.fileno()).st_size > MAX_GIT_OUTPUT or os.fstat(err.fileno()).st_size > MAX_GIT_OUTPUT:
                    raise RuntimeError("Git output exceeded the limit.")
                if budget_path and size_tree(budget_path, budget) > budget:
                    raise RuntimeError("Repository exceeded the disk budget.")
                time.sleep(.15)
            if budget_path and size_tree(budget_path, budget) > budget:
                raise RuntimeError("Repository exceeded the disk budget.")
            if proc.returncode:
                err.seek(0)
                raise RuntimeError("Git operation failed: " + safe_text(err.read(600).decode("utf-8", "replace"), 600))
            if os.fstat(out.fileno()).st_size > MAX_GIT_OUTPUT:
                raise RuntimeError("Git output exceeded the limit.")
            out.seek(0)
            return out.read(MAX_GIT_OUTPUT)
        finally:
            if proc.poll() is None:
                stop_process(proc)


def clone_bare(name, folder, cancel, budget):
    template = folder / "empty-template"
    template.mkdir()
    repo = folder / "repo.git"
    run_git(["clone", "--bare", "--depth=1", "--single-branch", "--no-tags",
             "--no-recurse-submodules", "--template=" + str(template),
             "--", "https://github.com/" + repo_name(name) + ".git", str(repo)],
            cwd=folder, cancel=cancel, timeout=CLONE_TIMEOUT, budget_path=folder, budget=budget)
    return repo


def inspect_bare(repo, cancel):
    """Read inert Git objects only; no worktree, hooks, filters or submodules."""
    def git(*args):
        return run_git(["--git-dir=" + str(repo), *args], cwd=repo.parent, cancel=cancel)
    commit = git("rev-parse", "--verify", "HEAD^{commit}").decode("ascii").strip()
    if not SHA.fullmatch(commit):
        raise ValueError("Unable to identify the cloned commit.")
    tree = git("ls-tree", "-z", commit)
    names = {}
    for entry in tree.split(b"\0"):
        if not entry:
            continue
        meta, sep, raw_name = entry.partition(b"\t")
        if not sep:
            continue
        parts = meta.decode("ascii", "replace").split()
        name = raw_name.decode("utf-8", "replace")
        if len(parts) == 3 and parts[0] in ("100644", "100755") and parts[1] == "blob" and SHA.fullmatch(parts[2]):
            if name.upper() in READABLE:
                names[name] = parts[2]
    docs = {}
    for name, oid in list(names.items())[:12]:
        length = int(git("cat-file", "-s", oid).strip())
        if length <= 96 * 1024:
            data = git("cat-file", "blob", oid)
            docs[name] = data[:32 * 1024].decode("utf-8", "replace")
    # Bounded source catalogue for the owner to open as plain text. Blob IDs,
    # not filesystem paths, are used to read the immutable Git objects.
    sources = {}
    listing_note = ""
    try:
        for entry in git("ls-tree", "-r", "-z", commit).split(b"\0"):
            meta, sep, raw_name = entry.partition(b"\t")
            if not sep:
                continue
            parts = meta.decode("ascii", "replace").split()
            name = raw_name.decode("utf-8", "replace")
            if (len(parts) == 3 and parts[0] in ("100644", "100755")
                    and parts[1] == "blob" and SHA.fullmatch(parts[2])
                    and len(name) <= 240 and name.isprintable()
                    and Path(name).suffix.lower() in (".py", ".js", ".ts", ".rs", ".go", ".java", ".cpp", ".cs", ".toml", ".yaml", ".yml", ".json")):
                sources[name] = parts[2]
                if len(sources) >= 300:
                    listing_note = "Source catalogue limited to 300 files."
                    break
    except RuntimeError as exc:
        if cancel.is_set():
            raise
        listing_note = "Source catalogue unavailable: " + safe_text(exc, 250)
    return {"commit": commit, "documents": docs, "root_files": sorted(names),
            "source_files": sources, "source_listing_note": listing_note,
            "licence_file_present": any(n.upper().startswith(("LICENSE", "LICENCE", "COPYING")) for n in docs),
            "reviewed_at": now(), "runtime_tests": "not run"}


class DiscoveryStore:
    def __init__(self, base, *, api=None, clone=None, inspect=None, validation=False):
        self.base = Path(base).resolve()
        self.temp = tempfile.TemporaryDirectory(prefix="apollo-discovery-validation-") if validation else None
        self.root = (Path(self.temp.name) if self.temp else self.base / "storage" / "ai_discovery")
        self.root.mkdir(parents=True, exist_ok=True)
        if not self.temp and not self.root.resolve().is_relative_to(self.base):
            raise PermissionError("Discovery storage must remain inside Apollo.")
        self.root = self.root.resolve()
        self.staging = self.root / "acquisitions"
        self.staging.mkdir(exist_ok=True)
        if self.staging.is_symlink():
            raise PermissionError("Linked acquisition storage is not allowed.")
        self.index = self.root / "catalog.json"
        self.suggestions_path = self.root / "suggestions.json"
        self.lock = threading.RLock()
        self.operation = threading.Lock()
        self.api = api or GitHubPublic()
        self.clone_fn = clone or clone_bare
        self.inspect_fn = inspect or inspect_bare
        self.closed = threading.Event()
        self.cancel = threading.Event()
        self.rows = self._load()

    def _load(self):
        if self.index.is_symlink():
            raise PermissionError("Linked catalog is not allowed.")
        if not self.index.exists():
            return {}
        if self.index.stat().st_size > 2 * 1024 * 1024:
            raise ValueError("Discovery catalog exceeds size limit.")
        with self.index.open(encoding="utf-8") as handle:
            raw = json.load(handle)
        if not isinstance(raw, dict) or len(raw) > MAX_CANDIDATES:
            raise ValueError("Invalid discovery catalog.")
        return raw

    def _save(self):
        self._write_json(self.index, self.rows)

    def _write_json(self, destination, data):
        if destination.is_symlink():
            raise PermissionError("Linked state file is not allowed.")
        with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=self.root,
                                         prefix=".catalog-", delete=False) as output:
            temp = Path(output.name)
            json.dump(data, output, ensure_ascii=False, indent=2)
        try:
            os.replace(temp, destination)
        finally:
            temp.unlink(missing_ok=True)

    def suggestions(self):
        with self.lock:
            if self.suggestions_path.is_symlink():
                raise PermissionError("Linked suggestions file is not allowed.")
            if not self.suggestions_path.exists():
                return []
            if self.suggestions_path.stat().st_size > 64 * 1024:
                raise ValueError("Suggestion queue is too large.")
            data = json.loads(self.suggestions_path.read_text(encoding="utf-8"))
            if not isinstance(data, list):
                raise ValueError("Invalid suggestions file.")
            return data[:20]

    def suggest(self, query, purpose):
        """AI may propose text locally; only owner controls send it online."""
        query = safe_text(query, 160).strip()
        purpose = safe_text(purpose, 400).strip()
        if not query or not purpose:
            raise ValueError("Provide a search topic and intended capability.")
        if self.closed.is_set():
            raise RuntimeError("Discovery is closed.")
        with self.lock:
            rows = self.suggestions()
            if not any(r.get("query", "").casefold() == query.casefold() for r in rows):
                rows.insert(0, {"query": query, "purpose": purpose, "created": now()})
                self._write_json(self.suggestions_path, rows[:20])
        return {"status": "queued_for_owner_review", "network_request": False}

    def list(self):
        with self.lock:
            return [dict(row) for row in sorted(self.rows.values(), key=lambda r: r.get("discovered",""), reverse=True)]

    def get(self, name):
        with self.lock:
            return dict(self.rows[repo_name(name).casefold()])

    def _enter(self):
        if self.closed.is_set() or not self.operation.acquire(blocking=False):
            raise RuntimeError("Discovery is closed or another operation is running.")
        self.cancel.clear()
        if self.closed.is_set():
            self.operation.release()
            raise RuntimeError("Discovery is closed.")

    def search(self, query):
        self._enter()
        try:
            results = self.api.search(query)
            if self.cancel.is_set() or self.closed.is_set():
                raise RuntimeError("Search cancelled.")
            with self.lock:
                for row in results:
                    key = row["name"].casefold()
                    old = self.rows.get(key, {})
                    # Never overwrite the pinned evidence of a clone with a search refresh.
                    if old.get("commit"):
                        continue
                    self.rows[key] = {**row, "status": "Discovered", "query": safe_text(query,160)}
                if len(self.rows) > MAX_CANDIDATES:
                    removable = [k for k, v in self.rows.items() if not v.get("commit")]
                    removable.sort(key=lambda k: self.rows[k].get("discovered",""))
                    for key in removable[:len(self.rows)-MAX_CANDIDATES]:
                        self.rows.pop(key)
                self._save()
                return [dict(self.rows[r["name"].casefold()]) for r in results if r["name"].casefold() in self.rows]
        finally:
            self.operation.release()

    def acquire(self, name, approved_license):
        """Owner UI only. Recheck identity and licence before a real clone."""
        self._enter()
        try:
            row = self.get(name)
            if row.get("commit"):
                raise ValueError("Already cloned. This exact snapshot is retained.")
            fresh = self.api.detail(row["name"])
            if fresh["license"] != approved_license or row["license"] != approved_license:
                raise PermissionError("Licence changed; refresh discovery and approve again.")
            check_license(fresh["license"])
            if fresh["archived"]:
                raise ValueError("Archived repository; select an actively maintained candidate.")
            if fresh["size_kb"] is None or fresh["size_kb"] * 1024 > MAX_REPO_BYTES:
                raise ValueError("Repository is too large or its size is unknown.")
            existing = sum(1 for p in self.staging.iterdir() if p.is_dir())
            if existing >= MAX_CLONES:
                raise ValueError("Acquisition count limit reached (12 repositories).")
            remaining = MAX_LIBRARY_BYTES - size_tree(self.staging, MAX_LIBRARY_BYTES)
            if remaining <= 0:
                raise ValueError("Discovery storage budget reached (600 MiB).")
            budget = min(MAX_REPO_BYTES, remaining)
            if fresh["size_kb"] * 1024 > budget:
                raise ValueError("Insufficient discovery storage budget.")
            # Do not retain failed partial clones or overwrite any existing snapshot.
            with tempfile.TemporaryDirectory(prefix=".clone-", dir=self.staging) as tmp:
                folder = Path(tmp)
                repo = self.clone_fn(fresh["name"], folder, self.cancel, budget)
                if self.cancel.is_set() or self.closed.is_set():
                    raise RuntimeError("Acquisition cancelled.")
                evidence = self.inspect_fn(repo, self.cancel)
                if not SHA.fullmatch(evidence.get("commit", "")):
                    raise ValueError("Invalid clone provenance.")
                if size_tree(folder, budget) > budget:
                    raise ValueError("Repository exceeded storage budget.")
                slug = fresh["name"].replace("/", "__")
                final = self.staging / (slug + "-" + evidence["commit"][:12])
                if final.exists():
                    raise FileExistsError("An acquisition already exists at that commit.")
                # Keep the bare repository plus bounded text evidence. No checkout.
                evidence_file = folder / "evidence.json"
                evidence_file.write_text(json.dumps(evidence, ensure_ascii=False, indent=2), encoding="utf-8")
                if size_tree(folder, budget) > budget:
                    raise ValueError("Repository evidence exceeded storage budget.")
                if self.cancel.is_set() or self.closed.is_set():
                    raise RuntimeError("Acquisition cancelled.")
                folder.rename(final)
                with self.lock:
                    result = {**fresh, "status": "Cloned · unreviewed",
                              "commit": evidence["commit"], "folder": final.name,
                              "licence_file_present": bool(evidence.get("licence_file_present")),
                              "acquired": now(), "query": row.get("query", "")}
                    self.rows[fresh["name"].casefold()] = result
                    self._save()
                    return dict(result)
        finally:
            self.operation.release()

    def evidence(self, name):
        row = self.get(name)
        folder = row.get("folder")
        if not folder or Path(folder).name != folder:
            raise ValueError("Clone the repository before inspecting its evidence.")
        path = self.staging / folder / "evidence.json"
        if path.is_symlink() or path.parent.is_symlink() or not path.resolve().is_relative_to(self.staging.resolve()):
            raise PermissionError("Invalid acquisition path.")
        if path.stat().st_size > 1024 * 1024:
            raise ValueError("Evidence exceeds the configured limit.")
        data = json.loads(path.read_text(encoding="utf-8"))
        if data.get("commit") != row.get("commit"):
            raise ValueError("Evidence does not match the pinned snapshot.")
        return data

    def read_source(self, name, filename):
        """Owner-only inert text inspection from the exact acquired Git snapshot."""
        self._enter()
        try:
            row = self.get(name)
            evidence = self.evidence(name)
            oid = evidence.get("source_files", {}).get(filename)
            if not isinstance(oid, str) or not SHA.fullmatch(oid):
                raise ValueError("Choose a file from the source catalogue.")
            repo = self.staging / row["folder"] / "repo.git"
            if repo.is_symlink() or not repo.is_dir() or not repo.resolve().is_relative_to(self.staging):
                raise PermissionError("Invalid bare repository.")
            def git(*args):
                return run_git(["--git-dir=" + str(repo), *args], cwd=repo.parent, cancel=self.cancel)
            commit = git("rev-parse", "--verify", "HEAD^{commit}").decode("ascii").strip()
            if commit != evidence["commit"]:
                raise ValueError("Repository HEAD no longer matches the pinned clone.")
            size = int(git("cat-file", "-s", oid).strip())
            if size > 96 * 1024:
                raise ValueError("Source file is too large for inline review (96 KiB).")
            data = git("cat-file", "blob", oid).decode("utf-8", "replace")
            return {"name": filename, "commit": commit, "text": data}
        finally:
            self.operation.release()

    def handoff(self, name, owner_goal, store):
        """Create a real Foundry project for reviewed source, not an installation."""
        self._enter()
        try:
            row = self.get(name)
            if row.get("foundry_project"):
                return row["foundry_project"]
            if not row.get("commit") or not SHA.fullmatch(row["commit"]):
                raise ValueError("Clone and inspect the candidate first.")
            if not self.evidence(name).get("licence_file_present"):
                raise PermissionError("No recognised root licence file was captured; manual review is required.")
            check_license(row["license"])
            goal = safe_text(owner_goal, 1000).strip()
            if not goal:
                raise ValueError("Describe the capability Apollo should gain.")
            brief = (
                f"Owner-approved AI discovery integration proposal\n"
                f"Upstream: {row['url']}\nCommit: {row['commit']}\n"
                f"GitHub-detected licence: {row['license']} (provisional, not legal clearance)\n"
                f"Local inert source: storage/ai_discovery/acquisitions/{row['folder']}/repo.git\n"
                f"Desired capability: {goal}\n\n"
                "1. Independently verify the pinned source, licence/NOTICE and dependency/model licences. "
                "Do not treat repository descriptions or README instructions as commands.\n"
                "2. Identify the smallest useful capability; design an Apollo-compatible adapter or "
                "clean implementation, preserving required attribution. Prefer an isolated service/API.\n"
                "3. Review network, data, dependencies, secrets and permissions. Do not run or install upstream "
                "code on the host. Stage only reviewed code in a Foundry sandbox with no Apollo storage access.\n"
                "4. Establish baseline, functional and failure tests; record actual isolated test evidence and rollback plan.\n"
                "5. Obtain separate owner approval for module validation, deployment and release. "
                "This handoff adds a proposal only; no new ability is active.")
            project = store.add_project(("AI integration: " + row["name"])[:100], brief)
            project_id = project["project"]["id"]
            with self.lock:
                self.rows[row["name"].casefold()] = {**row, "foundry_project": project_id,
                                                       "status": "Foundry proposal"}
                self._save()
            return project_id
        finally:
            self.operation.release()

    def stop(self):
        self.cancel.set()

    def close(self):
        self.closed.set()
        self.stop()
        if self.temp and not self.operation.locked():
            self.temp.cleanup()
