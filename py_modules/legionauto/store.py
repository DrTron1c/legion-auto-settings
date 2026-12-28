# From Loadout (https://github.com/cyruzin/loadout), Copyright (c) 2026 Cyro Dubeux, BSD-3-Clause.
# See THIRD_PARTY_NOTICES.md. Changes for this plugin are marked "LAS:".
"""Atomic file writes and the JSON settings/state files built on them."""
from __future__ import annotations

import json
import os
import stat
from pathlib import Path
from typing import Any


def atomic_write(path: Path, data: bytes) -> None:
    """Temp file in the same folder + os.replace; keeps the existing file's permissions."""
    tmp = path.parent / f".{path.name}.{os.urandom(6).hex()}.tmp"
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(data)
            f.flush()
            os.fsync(f.fileno())
        try:
            os.chmod(tmp, stat.S_IMODE(os.stat(path).st_mode))
        except FileNotFoundError:
            pass
        os.replace(tmp, path)
    except BaseException:
        os.unlink(tmp)
        raise


class JsonStore:
    def __init__(self, path: Path, default: dict[str, Any]):
        self.path = path
        self.default = default
        self.written: Any = None  # LAS: the last bytes saved or read, so an unchanged file isn't written again

    def _fresh(self) -> dict[str, Any]:
        return json.loads(json.dumps(self.default))

    def load(self) -> dict[str, Any]:
        try:
            raw = self.path.read_bytes()
            data = json.loads(raw)
            self.written = raw
        except FileNotFoundError:
            return self._fresh()
        except ValueError:
            # Keep the corrupt file for inspection instead of silently losing backups.
            os.replace(self.path, self.path.with_suffix(".corrupt.json"))
            return self._fresh()
        if not isinstance(data, dict):
            return self._fresh()
        return {**self._fresh(), **data}

    def save(self, data: dict[str, Any]) -> None:
        raw = json.dumps(data, indent=2, sort_keys=True).encode("utf-8")
        if raw == self.written and self.path.exists():
            return
        self.path.parent.mkdir(parents=True, exist_ok=True)
        atomic_write(self.path, raw)
        self.written = raw
