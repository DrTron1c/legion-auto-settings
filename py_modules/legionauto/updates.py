"""Finds a newer release of this plugin on GitHub, downloads it and makes sure it's the real thing.

Installing is Decky's job: the panel hands it the checked file, and Decky asks before it replaces the
plugin. Decky removes the old version before it opens the new file, so a broken download would leave
nothing behind. That's why everything is checked here first.

It also keeps a copy of each version that has run, so going back works without a connection.
"""
from __future__ import annotations

import hashlib
import io
import json
import os
import re
import shutil
import ssl
import time
import urllib.error
import urllib.parse
import urllib.request
import zipfile
from pathlib import Path, PurePosixPath
from typing import Any, Optional

from .reports import CA_FILES
from .store import JsonStore, atomic_write

REPO = "DrTron1c/legion-auto-settings"
LATEST = f"https://api.github.com/repos/{REPO}/releases/latest"
DOWNLOADS = f"https://github.com/{REPO}/releases/download/"
ASSET = "legion-auto-settings.zip"
FOLDER = "legion-auto-settings"
NAME = "Legion Auto Settings"
NEEDED = ("plugin.json", "package.json", "main.py", "dist/index.js", "py_modules/legionauto/tuner.py")
FILES = ("plugin.json", "package.json", "main.py", "LICENSE", "README.md", "THIRD_PARTY_NOTICES.md", "dist/index.js", "py_modules")
CHECK_SECONDS = 6 * 3600
COPIES = 3
MAX_INFO, MAX_ZIP, MAX_UNPACKED = 1024 * 1024, 20 * 1024 * 1024, 100 * 1024 * 1024


class UpdateError(Exception):
    """With a message for the panel."""


def _allowed(url: str) -> bool:
    u = urllib.parse.urlsplit(url)
    host = u.hostname or ""
    return u.scheme == "https" and (host in ("github.com", "api.github.com") or host.endswith(".githubusercontent.com"))


class _OnlyGitHub(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req: Any, fp: Any, code: int, msg: str, headers: Any, newurl: str) -> Any:
        if not _allowed(newurl):
            raise urllib.error.URLError("redirected away from GitHub")
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def get(url: str, limit: int, timeout: float = 15.0) -> bytes:
    """Blocking: run it in a thread."""
    ca = next((f for f in CA_FILES if os.path.isfile(f)), None)
    opener = urllib.request.build_opener(
        _OnlyGitHub, urllib.request.HTTPSHandler(context=ssl.create_default_context(cafile=ca)))
    req = urllib.request.Request(url, headers={"User-Agent": "LegionAutoSettings", "Accept": "application/vnd.github+json, */*"})
    try:
        with opener.open(req, timeout=timeout) as res:
            raw = res.read(limit + 1)
    except urllib.error.HTTPError as e:
        if e.code == 404:
            raise UpdateError("There is no release on GitHub yet.") from None
        raise UpdateError("GitHub is busy. Try again later." if e.code in (403, 429) else f"GitHub answered with error {e.code}.") from None
    except (OSError, ValueError):
        raise UpdateError("Couldn't reach GitHub. Check your connection.") from None
    if len(raw) > limit:
        raise UpdateError("GitHub sent more than expected.")
    return raw


def parse(version: Any) -> Optional[tuple[int, ...]]:
    m = re.fullmatch(r"v?(\d{1,4})\.(\d{1,4})\.(\d{1,4})", str(version))
    return tuple(map(int, m.groups())) if m else None


def verify(raw: bytes, version: str) -> None:
    """The file is this plugin, in this version, whole, and wouldn't write anywhere it shouldn't."""
    bad = UpdateError("That file is damaged, so it wasn't installed.")
    try:
        with zipfile.ZipFile(io.BytesIO(raw)) as z:
            infos = z.infolist()
            if sum(i.file_size for i in infos) > MAX_UNPACKED:
                raise bad
            for i in infos:
                parts = PurePosixPath(i.filename).parts
                link = (i.external_attr >> 28) == 0xA
                if parts[0] != FOLDER or ".." in parts or "\\" in i.filename or link:  # Decky unpacks it as root
                    raise bad
            if z.testzip() is not None:
                raise bad
            names = set(z.namelist())
            if not all(f"{FOLDER}/{n}" in names for n in NEEDED):
                raise bad
            plugin, package = (json.loads(z.read(f"{FOLDER}/{n}")) for n in ("plugin.json", "package.json"))
    except (zipfile.BadZipFile, ValueError, IndexError, KeyError, RuntimeError, NotImplementedError):
        raise bad from None
    if plugin.get("name") != NAME or parse(package.get("version")) != parse(version):
        raise UpdateError("That file isn't the version it says, so it wasn't installed.")
    if plugin.get("flags"):  # "root" would give it far more access than this version was allowed
        raise UpdateError("That version asks for more access than this one. Install it by hand if you trust it.")


def pack(root: Path) -> bytes:
    """The installed plugin as the ZIP it came from. The same files always give the same bytes."""
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        for name in FILES:
            top = root / name
            for f in sorted(top.rglob("*")) if top.is_dir() else [top]:
                if f.is_file() and not f.is_symlink() and "__pycache__" not in f.parts:
                    info = zipfile.ZipInfo(f"{FOLDER}/{f.relative_to(root).as_posix()}")
                    info.external_attr = 0o644 << 16
                    z.writestr(info, f.read_bytes(), zipfile.ZIP_DEFLATED)
    return buf.getvalue()


class Updates:
    def __init__(self, cache: JsonStore, folder: Path, copies: Path, current: str, fetch: Any = get, now: Any = time.time):
        self.cache, self.folder, self.copies, self.current = cache, folder, copies, current
        self.fetch, self.now = fetch, now
        shutil.rmtree(folder, ignore_errors=True)  # what the last update left behind

    def info(self, error: str = "") -> dict[str, Any]:
        c = self.cache.load()
        latest = c.get("latest") or ""
        newer = (parse(latest) or ()) > (parse(self.current) or ())
        ready = bool(c.get("url"))
        return {"current": self.current, "latest": latest, "newer": newer and ready, "soon": newer and not ready,
                "offered": (parse(c.get("offered")) or ()) >= (parse(latest) or ()), "previous": self.previous(), "error": error}

    def _copies(self) -> list[tuple[int, ...]]:
        return sorted(v for f in self.copies.glob("*.zip") if (v := parse(f.stem)))

    def keep(self, root: Path) -> None:
        """Blocking. Puts a copy of this version away, for going back to it later."""
        raw = pack(root)
        verify(raw, self.current)
        self.copies.mkdir(parents=True, exist_ok=True)
        mine = self.copies / f"{self.current}.zip"
        if not mine.exists() or mine.read_bytes() != raw:
            atomic_write(mine, raw)
        for v in self._copies()[:-COPIES]:
            if v != parse(self.current):
                (self.copies / f"{'.'.join(map(str, v))}.zip").unlink(missing_ok=True)

    def previous(self) -> str:
        """The newest version that ran here before this one, or ""."""
        older = [v for v in self._copies() if v < (parse(self.current) or ())]
        return ".".join(map(str, older[-1])) if older else ""

    def check(self, force: bool = False) -> dict[str, Any]:
        """Blocking. Asks GitHub at most every six hours, unless `force`."""
        c = self.cache.load()
        if not force and 0 <= self.now() - c.get("at", 0) < CHECK_SECONDS:
            return self.info()
        try:
            data = json.loads(self.fetch(LATEST, MAX_INFO))
            if not isinstance(data, dict):
                raise ValueError
        except UpdateError as e:
            return self.info(str(e))
        except ValueError:
            return self.info("GitHub sent something unexpected.")
        asset = next((a for a in data.get("assets") or [] if isinstance(a, dict) and a.get("name") == ASSET), {})
        url, digest = str(asset.get("browser_download_url") or ""), str(asset.get("digest") or "")
        good = (parse(data.get("tag_name")) and not data.get("draft") and not data.get("prerelease") and url.startswith(DOWNLOADS)
                and re.fullmatch(r"sha256:[0-9a-f]{64}", digest))
        # GitHub adds the ZIP a few minutes after a release is published. Until then, keep asking.
        self.cache.save({**c, "at": self.now() if good else 0, "latest": ".".join(map(str, parse(data.get("tag_name")) or ())),
                         "url": url if good else "", "sha256": digest[7:] if good else ""})
        return self.info()

    def prepare(self) -> dict[str, str]:
        """Blocking. Downloads the newer version and returns {"path", "sha256", "version"} for Decky."""
        c = self.cache.load()
        if not self.info()["newer"]:
            raise UpdateError("There is nothing newer to install.")
        raw = self.fetch(c["url"], MAX_ZIP, 60.0)
        if hashlib.sha256(raw).hexdigest() != c["sha256"]:
            raise UpdateError("That file is damaged, so it wasn't installed.")
        verify(raw, c["latest"])
        path = self.folder / ASSET
        try:
            self.folder.mkdir(parents=True, exist_ok=True)
            path.write_bytes(raw)
        except OSError:
            raise UpdateError("Couldn't save the download. Is the drive full?") from None
        return {"path": str(path), "sha256": c["sha256"], "version": c["latest"]}

    def prepare_previous(self) -> dict[str, str]:
        """Blocking. Like prepare(), for the version before this one."""
        version = self.previous()
        if not version:
            raise UpdateError("There is no earlier version to go back to.")
        path = self.copies / f"{version}.zip"
        try:
            raw = path.read_bytes()
        except OSError:
            raise UpdateError("Couldn't read the earlier version.") from None
        verify(raw, version)
        return {"path": str(path), "sha256": hashlib.sha256(raw).hexdigest(), "version": version}

    def offered(self) -> None:
        """The player has seen Decky's question. Versions up to here aren't brought up again by
        themselves: not the one that was turned down, and not the one that was left by going back."""
        c = self.cache.load()
        seen = max(parse(c.get("latest")) or (), parse(c.get("offered")) or (), parse(self.current) or ())
        self.cache.save({**c, "offered": ".".join(map(str, seen))})
