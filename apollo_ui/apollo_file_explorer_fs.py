"""Owner-operated local filesystem helpers; never registered as AI tools."""
import errno
import os
import shutil
import stat
import string
from pathlib import Path
from threading import Lock

TRANSFER_LOCK = Lock()


def windows_drive_letters(mask):
    return [letter for bit, letter in enumerate(string.ascii_uppercase) if mask & (1 << bit)]


def drive_roots():
    """Return real attached drive letters, including disconnected network mappings."""
    if os.name == "nt":
        import ctypes
        mask = ctypes.windll.kernel32.GetLogicalDrives()
        return [Path(f"{letter}:\\") for letter in windows_drive_letters(mask)]
    # On other platforms show the actual root and user-mounted volumes.
    from PySide6.QtCore import QStorageInfo
    roots = [Path("/")]
    for volume in QStorageInfo.mountedVolumes():
        path = Path(volume.rootPath())
        if volume.isReady() and path.parts[1:2] in (("media",), ("mnt",), ("Volumes",), ("run",)):
            if path not in roots:
                roots.append(path)
    return roots


def drive_kind(root):
    if os.name == "nt":
        import ctypes
        return {2: "Removable drive", 3: "Local disk", 4: "Network drive",
                5: "Optical drive", 6: "RAM disk"}.get(
                    ctypes.windll.kernel32.GetDriveTypeW(str(root)), "Drive")
    return "Mounted volume"


def is_link(path):
    info = path.lstat()
    return path.is_symlink() or bool(getattr(info, "st_file_attributes", 0)
                                    & getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0))


def inside(path, root):
    return path == root or root in path.parents


def path_name(name):
    if not name or name in (".", "..") or any(c in name for c in '/\\:*?"<>|\0'):
        raise ValueError("Enter a single valid file or folder name.")
    if name[-1] in " ." or name.split(".")[0].upper() in (
        "CON", "PRN", "AUX", "NUL", *[f"COM{i}" for i in range(1,10)],
        *[f"LPT{i}" for i in range(1,10)]):
        raise ValueError("This name is reserved or invalid on Windows.")
    return name


class LocalFiles:
    def __init__(self, base):
        self.base = Path(base).resolve()
        self.allowed = (self.base / "workspace", self.base / "pending_modules")
        protected = [self.base.parent / ".git"]
        if os.name == "nt":
            for root in drive_roots():
                protected.extend(root / name for name in (
                    "Windows", "Program Files", "Program Files (x86)", "ProgramData",
                    "System Volume Information", "$Recycle.Bin", "Recovery",
                    "pagefile.sys", "hiberfil.sys", "swapfile.sys", "bootmgr"))
            for key in ("SystemRoot", "ProgramFiles", "ProgramFiles(x86)", "ProgramData"):
                if os.environ.get(key):
                    protected.append(Path(os.environ[key]))
        else:
            protected.extend(Path("/" + name) for name in
                             ("etc", "usr", "bin", "sbin", "sys", "proc", "dev", "boot", "lib", "lib64"))
        self.protected = tuple(p.absolute() for p in protected)

    def guard(self, path, *, changing_item=False):
        path = Path(path).absolute()
        if path.exists() and is_link(path):
            raise PermissionError("Linked folders/files cannot be changed or transferred here.")
        real = path.resolve()
        if real != path:
            raise PermissionError("Operations through linked paths are not supported.")
        if any(inside(real, p) for p in self.protected):
            raise PermissionError("System and Git locations are read-only in Apollo.")
        if inside(real, self.base) and not any(inside(real, p) for p in self.allowed):
            raise PermissionError("Apollo's application and private data are protected. Use workspace or the workspace tools.")
        if changing_item and (real == Path(real.anchor) or inside(self.base, real)
                              or any(inside(p, real) for p in self.protected)
                              or real in self.allowed):
            raise PermissionError("Drive roots, protected folders and their parents cannot be moved or removed.")
        return real

    def destination(self, folder, name):
        folder = self.guard(folder)
        if not folder.is_dir():
            raise NotADirectoryError(str(folder))
        target = self.guard(folder / path_name(name), changing_item=True)
        if os.path.lexists(target):
            raise FileExistsError(f"Already exists: {target}")
        return target

    def new_folder(self, folder, name):
        self.destination(folder, name).mkdir()

    def rename(self, path, name):
        path = self.guard(path, changing_item=True)
        target = self.destination(path.parent, name)
        if os.name == "nt":
            path.rename(target)  # Windows refuses an existing target.
        else:
            self.transfer([path], path.parent, move=True, rename_to=name)

    def _preflight(self, source):
        self.guard(source, changing_item=True)
        if is_link(source):
            raise PermissionError(f"Linked item: {source}")
        if source.is_dir():
            for child in source.iterdir():
                self._preflight(child)
        elif not source.is_file():
            raise ValueError(f"Not a regular file: {source}")

    def _snapshot(self, source):
        info = source.lstat()
        if is_link(source):
            raise PermissionError(f"Linked item: {source}")
        details = [(str(source), info.st_size, info.st_mtime_ns, info.st_ino)]
        if source.is_dir():
            for child in sorted(source.iterdir()):
                details.extend(self._snapshot(child))
        return details

    def _copy(self, source, target):
        # Exclusive creation prevents silent overwrites even when another app
        # writes to the same path after the preflight.
        if is_link(source):
            raise PermissionError(f"Linked item: {source}")
        if source.is_dir():
            target.mkdir()
            for child in source.iterdir():
                self._copy(child, target / child.name)
            shutil.copystat(source, target)
        elif os.name == "nt":
            # Native copy preserves Windows file streams and refuses existing names.
            import ctypes
            from ctypes import wintypes
            copy_file = ctypes.WinDLL("kernel32", use_last_error=True).CopyFileW
            copy_file.argtypes = [wintypes.LPCWSTR, wintypes.LPCWSTR, wintypes.BOOL]
            copy_file.restype = wintypes.BOOL
            if not copy_file(str(source), str(target), True):
                raise ctypes.WinError(ctypes.get_last_error())
        else:
            with source.open("rb") as src, target.open("xb") as dst:
                shutil.copyfileobj(src, dst, 1024 * 1024)
            shutil.copystat(source, target)

    def transfer(self, paths, folder, *, move=False, rename_to=None):
        folder = self.guard(folder)
        plan = []
        for raw in paths:
            source = self.guard(raw, changing_item=True)
            target = self.destination(folder, rename_to or source.name)
            if source.is_dir() and inside(target, source):
                raise ValueError("Cannot transfer a folder into itself.")
            if any(target == other_target for _, other_target in plan):
                raise FileExistsError(f"Duplicate destination: {target}")
            if any(inside(source, other) or inside(other, source) for other, _ in plan):
                raise ValueError("Select either a parent folder or its contents, not both.")
            self._preflight(source)
            plan.append((source, target))
        complete = []
        for source, target in plan:
            # Same-volume Windows moves can use an atomic, non-overwriting rename.
            if move and os.name == "nt":
                try:
                    source.rename(target)
                    complete.append(str(target))
                    continue
                except OSError as exc:
                    if exc.errno != errno.EXDEV and getattr(exc, "winerror", None) != 17:
                        raise
            snapshot = self._snapshot(source) if move else None
            try:
                self._copy(source, target)
            except Exception as exc:
                raise OSError(f"Transfer stopped: {exc}. Any partial copy is kept; originals are preserved.") from exc
            if move:
                # Only remove after every entry was successfully copied. Never
                # follow links on the removal pass; refuse if one appeared.
                self._preflight(source)
                if self._snapshot(source) != snapshot:
                    raise OSError("Source changed during transfer. Both original and copy have been retained.")
                if source.is_dir():
                    shutil.rmtree(source)
                else:
                    source.unlink()
            complete.append(str(target))
        return complete
