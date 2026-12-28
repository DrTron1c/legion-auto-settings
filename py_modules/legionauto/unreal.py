"""Unreal Engine 4 and 5 games: one method for all of them.

Most Unreal games keep their graphics levels in Saved/Config/<platform>/GameUserSettings.ini under
[ScalabilityGroups], with the same names and the same scale in every game:
0 Low, 1 Medium, 2 High, 3 Epic.
"""
from __future__ import annotations

import re
from pathlib import Path
from typing import Any, Optional

from . import engine

GROUPS = ("ViewDistance", "AntiAliasing", "Shadow", "GlobalIllumination", "Reflection", "PostProcess",
          "Texture", "Effects", "Foliage", "Shading")
# Same order as GROUPS.
LEVELS = {
    "light": {"30": (3, 3, 3, 3, 3, 3, 3, 3, 3, 3), "60": (3, 3, 2, 2, 2, 2, 3, 2, 3, 3)},
    "medium": {"30": (2, 2, 2, 2, 2, 2, 2, 2, 2, 2), "60": (2, 2, 1, 1, 1, 1, 2, 1, 1, 1)},
    "heavy": {"30": (1, 2, 1, 1, 1, 1, 2, 1, 1, 1), "60": (1, 1, 0, 0, 0, 0, 1, 0, 0, 0)},
    "extreme": {"30": (1, 1, 0, 0, 0, 1, 1, 0, 0, 1), "60": (0, 1, 0, 0, 0, 0, 1, 0, 0, 0)},
}
_SECTION = re.compile(r"^\[(.+)\]\s*$")
_KEY = re.compile(r"^([A-Za-z0-9_.]+)\s*=\s*(.*?)\s*$")
MAX_FILES = 3


def find(ctx: dict[str, str]) -> list[Path]:
    """GameUserSettings.ini files in the game's prefix and install folder, newest first."""
    hits: set[Path] = set()
    if "prefix" in ctx:
        user = Path(ctx["prefix"]) / "drive_c/users/steamuser"
        for base in ("AppData/Local/*", "AppData/Local/*/*", "Documents/My Games/*", "Saved Games/*"):
            hits.update(user.glob(f"{base}/Saved/Config/*/GameUserSettings.ini"))
    if "install_dir" in ctx:
        for base in ("*", "*/*"):
            hits.update(Path(ctx["install_dir"]).glob(f"{base}/Saved/Config/*/GameUserSettings.ini"))
    files = [p for p in hits if p.is_file() and not p.is_symlink()]
    return sorted(files, key=lambda p: p.stat().st_mtime, reverse=True)[:MAX_FILES]


def engine_version(install_dir: Path) -> Optional[int]:
    """5, 4 or None. Looks at folder and file names only."""
    if not (install_dir / "Engine").is_dir():
        return None
    if not any(install_dir.glob("*/Content/Paks")) and not any(install_dir.glob("*/Binaries/Win64")):
        return None
    # Unreal 5 games carry their own copy of DirectX's newer D3D12Core.dll; Unreal 4 ones don't.
    for pattern in ("*/Binaries/Win64/D3D12/D3D12Core.dll", "*/Binaries/Win64/D3D12/*/D3D12Core.dll"):
        if any(install_dir.glob(pattern)):
            return 5
    return 4


def _keys(text: str) -> dict[str, dict[str, str]]:
    out: dict[str, dict[str, str]] = {}
    section = ""
    for line in text.splitlines():
        if m := _SECTION.match(line.strip()):
            section = m.group(1)
        elif m := _KEY.match(line.strip()):
            out.setdefault(section, {})[m.group(1)] = m.group(2)
    return out


def specs(files: list[Path], weight: str, preset: str, resolution: Optional[str]) -> list[engine.Spec]:
    from .textfile import decode
    out = []
    for path in files:
        try:
            sections = _keys(decode(engine.read(path), "INI")[0])
        except (OSError, ValueError):
            continue
        values: dict[str, Optional[str]] = {}
        groups = sections.get("ScalabilityGroups", {})
        for group, level in zip(GROUPS, LEVELS[weight][preset]):
            name = f"sg.{group}Quality"
            if re.fullmatch(r"[0-9]", groups.get(name, "")):
                values[f"[ScalabilityGroups]{name}"] = str(level)
        if len(values) < 3:  # not a game that uses Unreal's own levels
            continue
        for section, keys in sections.items():
            values.update(_section(section, keys, preset, resolution))
        out.append(engine.Spec(path, "ini", values))
    return out


def _section(section: str, keys: dict[str, str], preset: str, resolution: Optional[str]) -> dict[str, Any]:
    if "ResolutionSizeX" not in keys or not section.startswith("/Script/"):
        return {}
    out: dict[str, Any] = {}
    if resolution:
        w, h = resolution.split("x")
        for name, v in (("ResolutionSizeX", w), ("ResolutionSizeY", h),
                        ("LastUserConfirmedResolutionSizeX", w), ("LastUserConfirmedResolutionSizeY", h)):
            if re.fullmatch(r"[1-9][0-9]{2,4}", keys.get(name, "")):
                out[f"[{section}]{name}"] = v
    # SteamOS does the limiting. A lower limit inside the game would win over it, so lift only that.
    try:
        limit = float(keys.get("FrameRateLimit", "0"))
    except ValueError:
        limit = 0.0
    if 0 < limit < int(preset):
        out[f"[{section}]FrameRateLimit"] = f"{int(preset)}.000000"
    return out
