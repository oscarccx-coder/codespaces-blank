"""Owner-only desktop shortcut placement. No module or sidebar settings change."""
import json
import os
import re
from pathlib import Path
from tempfile import NamedTemporaryFile

MAX_COLUMNS = 48
MAX_ROWS = 80
_KEY = re.compile(r"^(?:[A-Za-z][A-Za-z0-9_-]{0,79}|module::[A-Za-z0-9_-]{1,80})$")
DEFAULT_POSITIONS = {
    "Hub": (0, 0), "Chat": (0, 1), "Coding": (0, 2), "Gateway": (1, 2),
    "module::file_manager": (1, 0), "module::mission_control": (1, 1),
    "Settings": (2, 0), "Modules": (2, 1), "Speak": (3, 0),
}


def valid_cell(value):
    return (isinstance(value, (list, tuple)) and len(value) == 2
            and all(type(v) is int for v in value)
            and 0 <= value[0] < MAX_COLUMNS and 0 <= value[1] < MAX_ROWS)


class DesktopLayoutStore:
    """Save grid coordinates by stable app key; keep absent apps for later reload."""
    def __init__(self, path=None):
        self.path = Path(path) if path is not None else None
        self._positions = dict(DEFAULT_POSITIONS)
        if self.path is not None and self.path.exists():
            try:
                data = json.loads(self.path.read_text(encoding="utf-8"))
                raw = data["positions"]
                if not isinstance(raw, dict):
                    raise ValueError("Invalid desktop layout")
                clean = {}
                used = set()
                for key, cell in raw.items():
                    if _KEY.fullmatch(key) and valid_cell(cell) and tuple(cell) not in used:
                        clean[key] = tuple(cell)
                        used.add(tuple(cell))
                self._positions = clean
            except (OSError, ValueError, TypeError, KeyError):
                # Leave a damaged file untouched until the owner edits the layout.
                self._positions = dict(DEFAULT_POSITIONS)

    def positions(self):
        return dict(self._positions)

    def _commit(self, next_positions):
        if self.path is not None:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            temp = None
            try:
                with NamedTemporaryFile(mode="w", encoding="utf-8", dir=self.path.parent,
                                        prefix=".desktop-", suffix=".tmp", delete=False) as handle:
                    temp = Path(handle.name)
                    json.dump({"version": 1, "positions": next_positions}, handle, indent=2)
                    handle.write("\n")
                    handle.flush()
                    os.fsync(handle.fileno())
                os.replace(temp, self.path)
            finally:
                if temp is not None and temp.exists():
                    temp.unlink()
        self._positions = dict(next_positions)

    def add(self, key, columns=6):
        if not _KEY.fullmatch(key):
            raise ValueError("Invalid app key")
        if key in self._positions:
            return
        columns = max(1, min(MAX_COLUMNS, int(columns)))
        used = set(self._positions.values())
        for row in range(MAX_ROWS):
            for col in range(columns):
                if (col, row) not in used:
                    self._commit(dict(self._positions, **{key: (col, row)}))
                    return
        raise ValueError("Desktop is full; remove a shortcut or enlarge the board.")

    def remove(self, key):
        if key in self._positions:
            positions = self.positions()
            positions.pop(key)
            self._commit(positions)

    def move(self, key, cell):
        if key not in self._positions or not valid_cell(cell):
            return False
        cell = tuple(cell)
        previous = self._positions[key]
        if previous == cell:
            return False
        updated = self.positions()
        other = next((k for k, value in updated.items() if value == cell), None)
        if other is not None:
            updated[other] = previous
        updated[key] = cell
        self._commit(updated)
        return True

    def reset(self):
        self._commit(dict(DEFAULT_POSITIONS))
