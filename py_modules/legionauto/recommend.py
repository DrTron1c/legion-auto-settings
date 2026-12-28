"""Decides what a game should run at: how demanding it is, 30 or 60, watts and resolution."""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Optional

from . import devices, unreal

DATA = Path(__file__).parent / "data"
CHOICES = ("recommended", "30", "60")
GB = 1024 ** 3


def load_games(directory: Path = DATA / "games") -> dict[int, dict[str, Any]]:
    docs = (json.loads(f.read_text(encoding="utf-8")) for f in sorted(directory.glob("*.json")))
    return {d["appid"]: d for d in docs}


def load_weights(path: Path = DATA / "weights.json") -> dict[int, str]:
    doc = json.loads(path.read_text(encoding="utf-8"))
    return {int(a): w for w in devices.WEIGHTS for a in doc[w]}


def weigh(appid: int, size: int, install_dir: Optional[Path], games: dict[int, dict[str, Any]],
          weights: dict[int, str]) -> tuple[str, str]:
    """(weight, how it was decided)."""
    if appid in games:
        return games[appid]["weight"], "list"
    if appid in weights:
        return weights[appid], "list"
    version = unreal.engine_version(install_dir) if install_dir and install_dir.is_dir() else None
    if version == 5:
        return ("extreme" if size > 40 * GB else "heavy" if size > 8 * GB else "medium"), "guess"
    if size > 60 * GB:
        return "heavy", "guess"
    if size > 12 * GB:
        return "medium", "guess"
    return "light", "guess"


WEIGHT_TEXT = {"light": "a light game", "medium": "a mid-weight game", "heavy": "a demanding game",
               "extreme": "a very demanding game"}


def decide(choice: str, device: dict[str, Any], weight: str, how: str, reports: list[dict[str, Any]],
           situation: str = "battery", tv: Optional[tuple[int, int]] = None,
           checked: Optional[dict[str, Any]] = None, balance: int = 0) -> dict[str, Any]:
    """{preset, fps, tdp, resolution, why, report}. `choice` is one of CHOICES, `checked` what the
    FPS check found out: {"preset", "weight", "why"}. `balance` is the player's own wish for the game:
    -1 smoother, 1 sharper."""
    best = reports[0] if reports else None
    checked = checked or {}
    why = f"{'Looks like' if how == 'guess' else 'It is'} {WEIGHT_TEXT[weight]} for a {device['name']}."
    if choice in devices.PRESETS:
        preset = choice
        why = f"You picked {preset} FPS."
    elif checked.get("preset"):
        preset, why = checked["preset"], checked["why"]
    elif best:
        preset = "60" if best["fps"] >= 55 else "30"
        why = f"A {device['name']} owner reports about {best['fps']} FPS."
    else:
        preset = devices.recommended_preset(device, weight)
    base = devices.targets(device, weight, preset, situation, tv)
    weight = devices.WEIGHTS[max(0, min(len(devices.WEIGHTS) - 1, devices.WEIGHTS.index(weight) - balance))]
    if checked.get("weight") and preset == "30":
        weight = checked["weight"]
    out = {"preset": preset, **devices.targets(device, weight, preset, situation, tv), "weight": weight, "why": why,
           "report": ""}
    out["tdp"] = max(out["tdp"], base["tdp"])  # a sharper picture never gets less power
    if balance > 0:  # higher graphics are enough of a step without the screen's full resolution on top
        out["resolution"] = out["resolution"] or base["resolution"]
    # Use a report's watts and resolution only for the frame rate it was made at, on the built-in
    # screen, and not once this device has shown that it needs less to draw.
    match = next((r for r in reports if (r["fps"] >= 55) == (preset == "60") and (r["tdp"] or r["resolution"])), None)
    if match and situation != "tv" and not checked.get("weight") and not balance:
        if situation == "battery":
            out["tdp"] = match["tdp"] or out["tdp"]
        out["resolution"] = match["resolution"] or out["resolution"]
        out["report"] = match["url"]
        tdp = match["tdp"] and situation == "battery"
        out["why"] += " Power and resolution come from a Legion Go report." if tdp and match["resolution"] else \
            " Power comes from a Legion Go report." if tdp else \
            " Resolution comes from a Legion Go report." if match["resolution"] else ""
    return out
