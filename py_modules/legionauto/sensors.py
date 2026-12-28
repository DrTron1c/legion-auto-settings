"""What's going on right now: charger, screen, a game's real frame rate and how busy the graphics chip is.

Reads only. The frame rate comes from gamescope, which draws everything in Gaming Mode: it answers a
request about a game with the time its next frame took. Steam uses the same private interface
(gamescope_control, version 6, in SteamOS since 3.8), so a SteamOS update could change it. Nothing
here raises: what can't be read is None.
"""
from __future__ import annotations

import os
import re
import socket
import stat
import struct
import time
from pathlib import Path
from typing import Any, Optional

INTERNAL = ("eDP", "DSI", "LVDS")
# The first Legion Go's panel says this about itself; its size is portrait on every model but the S.
BUILT_IN_MODELS = ("Go Display",)
BUILT_IN_MODES = ("1600x2560", "1200x1920")


def _text(path: Path) -> str:
    try:
        return path.read_text(encoding="utf-8", errors="replace").strip()
    except OSError:
        return ""


def plugged(sys: Path = Path("/sys")) -> Optional[bool]:
    seen, battery = False, ""
    for d in sorted((sys / "class/power_supply").glob("*")):
        if _text(d / "scope") == "Device":  # a controller's battery
            continue
        if _text(d / "type") == "Battery":
            battery = _text(d / "status")
        elif (online := _text(d / "online")):
            seen = True
            if online != "0":
                return True
    if seen or not battery:
        return False if seen else None
    return battery != "Discharging"


def _connectors(sys: Path) -> dict[str, dict[str, Any]]:
    out = {}
    for d in sorted((sys / "class/drm").glob("card*-*")):
        out[d.name.split("-", 1)[1]] = {"connected": _text(d / "status") == "connected",
                                        "enabled": _text(d / "enabled") == "enabled",
                                        "mode": _text(d / "modes").split("\n")[0]}
    return out


def _built_in(name: str, model: str, mode: str) -> bool:
    return name.startswith(INTERNAL) or model in BUILT_IN_MODELS or mode in BUILT_IN_MODES


def tv(info: Optional[dict[str, str]], sys: Path = Path("/sys")) -> Optional[tuple[int, int]]:
    """The size of the TV or monitor in use, (0, 0) if it doesn't say, or None on the built-in screen.
    `info` is what gamescope says it's drawing on; without it, the kernel's list decides."""
    connectors = _connectors(sys)
    if info:
        mode = connectors.get(info["name"], {}).get("mode", "")
        if _built_in(info["name"], info["model"], mode):
            return None
    else:
        lit = [(n, c) for n, c in connectors.items() if c["connected"] and c["enabled"]]
        outside = [c for n, c in lit if not _built_in(n, "", c["mode"])]
        if not outside:
            return None
        mode = outside[0]["mode"]
    m = re.match(r"([1-9][0-9]{2,4})x([1-9][0-9]{2,4})", mode)
    return (int(m.group(1)), int(m.group(2))) if m else (0, 0)


def gpu_load(sys: Path = Path("/sys")) -> Optional[float]:
    """0 to 1 of what the chip can do at full speed. The driver's own percentage is of the current
    speed, which drops when there's little to do, so it's scaled by how fast the chip is running."""
    for dev in sorted((sys / "class/drm").glob("card[0-9]/device")):
        try:
            busy = int(_text(dev / "gpu_busy_percent"))
            steps = [int(x) for x in re.findall(r"(\d+)Mhz", _text(dev / "pp_dpm_sclk"), re.I)]
            speeds = [int(_text(f)) / 1e6 for f in dev.glob("hwmon/hwmon*/freq1_input")]
            return min(1.0, busy / 100 * min(1.0, speeds[0] / max(steps)))
        except (ValueError, IndexError, ZeroDivisionError):
            continue
    return None


class GamescopeError(Exception):
    pass


_DISPLAY, _REGISTRY, _SYNC, _CONTROL, _SYNC2 = 1, 2, 3, 4, 5  # object ids: 1 is fixed, the rest count up


def _string(text: str) -> bytes:
    raw = text.encode() + b"\0"
    return struct.pack("<I", len(raw)) + raw.ljust((len(raw) + 3) & ~3, b"\0")


def _read_string(data: bytes, at: int) -> tuple[str, int]:
    (n,) = struct.unpack_from("<I", data, at)
    return data[at + 4:at + 4 + max(0, n - 1)].decode("utf-8", "replace"), at + 4 + ((n + 3) & ~3)


class Gamescope:
    """The few messages of the Wayland protocol this needs, without a Wayland library."""

    def __init__(self, path: str, timeout: float = 1.0):
        self.buf, self.version, self.display = b"", 0, None
        self.sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        try:
            self.sock.settimeout(timeout)
            self.sock.connect(path)
            self._open(timeout)
        except (OSError, struct.error) as e:
            self.sock.close()
            raise GamescopeError(str(e)) from None
        except GamescopeError:
            self.sock.close()
            raise

    def __enter__(self) -> "Gamescope":
        return self

    def __exit__(self, *_: Any) -> None:
        self.sock.close()

    def _send(self, obj: int, opcode: int, payload: bytes = b"") -> None:
        self.sock.sendall(struct.pack("<IHH", obj, opcode, 8 + len(payload)) + payload)

    def _events(self, until: float) -> list[tuple[int, int, bytes]]:
        left = until - time.monotonic()
        if left <= 0:
            return []
        self.sock.settimeout(left)
        try:
            data = self.sock.recv(65536)
        except socket.timeout:
            return []
        if not data:
            raise GamescopeError("connection closed")
        self.buf += data
        out = []
        while len(self.buf) >= 8:
            obj, opcode, size = struct.unpack_from("<IHH", self.buf)
            if size < 8:
                raise GamescopeError("malformed message")
            if len(self.buf) < size:
                break
            if obj == _DISPLAY and opcode == 0:
                raise GamescopeError("protocol error")
            out.append((obj, opcode, self.buf[8:size]))
            self.buf = self.buf[size:]
        return out

    def _open(self, timeout: float) -> None:
        until = time.monotonic() + timeout
        self._send(_DISPLAY, 1, struct.pack("<I", _REGISTRY))  # get_registry
        self._send(_DISPLAY, 0, struct.pack("<I", _SYNC))  # sync: answered once everything is listed
        found = None
        while True:
            events = self._events(until)
            if not events:
                raise GamescopeError("no answer")
            for obj, opcode, data in events:
                if obj == _REGISTRY and opcode == 0:
                    interface, at = _read_string(data, 4)
                    if interface == "gamescope_control":
                        found = struct.unpack_from("<I", data)[0], struct.unpack_from("<I", data, at)[0]
                elif obj == _SYNC:
                    if found is None:
                        raise GamescopeError("no control interface")
                    self.version = min(found[1], 6)
                    self._send(_REGISTRY, 0, struct.pack("<I", found[0]) + _string("gamescope_control")
                               + struct.pack("<II", self.version, _CONTROL))
                    self._send(_DISPLAY, 0, struct.pack("<I", _SYNC2))
                elif obj == _CONTROL and opcode == 1:  # active_display_info, sent right after binding
                    name, at = _read_string(data, 0)
                    make, at = _read_string(data, at)
                    self.display = {"name": name, "make": make, "model": _read_string(data, at)[0]}
                elif obj == _SYNC2:
                    return

    def fps(self, appid: int, seconds: float) -> Optional[float]:
        """Average over the frames shown in the next `seconds`. None while the game shows nothing new."""
        if self.version < 6:
            return None
        until = time.monotonic() + seconds
        ask = struct.pack("<I", appid)
        self._send(_CONTROL, 6, ask)
        times: list[int] = []
        while time.monotonic() < until:
            for obj, opcode, data in self._events(until):
                if obj == _CONTROL and opcode == 3:
                    app, lo, hi = struct.unpack_from("<III", data)
                    ns = hi << 32 | lo
                    if app == appid and 0 < ns < 2_000_000_000:
                        times.append(ns)
                    self._send(_CONTROL, 6, ask)  # one answer per question
        return len(times) * 1e9 / sum(times) if len(times) >= 5 else None


def sockets(run: Path = Path("/run/user")) -> list[str]:
    """gamescope's sockets, newest first. gamescope-0-ei and gamescope-0.lock are something else."""
    found = []
    for p in run.glob("*/gamescope-*"):
        try:
            if re.fullmatch(r"gamescope-\d+", p.name) and stat.S_ISSOCK(p.stat().st_mode):
                found.append((p.stat().st_mtime, str(p)))
        except OSError:
            continue
    return [p for _, p in sorted(found, reverse=True)]


class Sensors:
    def __init__(self, sys: Path = Path("/sys"), run: Path = Path("/run/user"), now: Any = time.monotonic):
        self.sys, self.run, self.now = sys, run, now
        self._last: tuple[float, dict[str, Any]] = (-1e9, {})

    def _gamescope(self) -> Optional[Gamescope]:
        for path in sockets(self.run):
            try:
                return Gamescope(path)
            except GamescopeError:
                continue
        return None

    def situation(self) -> dict[str, Any]:
        """{"id": "battery" | "charger" | "tv", "tv": (w, h) or None}"""
        if self.now() - self._last[0] < 2:
            return self._last[1]
        info = None
        if g := self._gamescope():
            with g:
                info = g.display
        size = tv(info, self.sys)
        out = {"id": "tv" if size else "charger" if plugged(self.sys) else "battery", "tv": size}
        self._last = (self.now(), out)
        return out

    def measure(self, appid: int, seconds: float = 2.0) -> tuple[Optional[float], Optional[float]]:
        """(frames per second, graphics load), each None if it can't be read. Takes `seconds`."""
        g = self._gamescope()
        if g is None:
            return None, None
        with g:
            try:
                fps = g.fps(appid, seconds)
            except (GamescopeError, OSError, struct.error):
                fps = None
        return fps, gpu_load(self.sys) if fps else None
