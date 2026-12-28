"""The FPS check: counts how often a game reaches its frame rate, and decides whether to change preset.

One sample is about two seconds of play, taken every five. Kept per game and per situation (battery,
charger, TV), because each has its own power and resolution.
"""
from __future__ import annotations

from typing import Any, Optional

from .devices import WEIGHTS

SOON = 60  # samples: about five minutes. Enough when it's clear.
ENOUGH = 180  # about fifteen minutes. Decides the rest.
HELD = 0.93  # of the target counts as reaching it: 56 of 60, 28 of 30
CLEARLY_NOT, NOT_ENOUGH, CLEARLY = 0.6, 0.8, 0.95
ROOM = 0.5  # graphics chip at most half busy at 30: worth trying 60


def new(preset: str, weight: str, target: int) -> dict[str, Any]:
    return {"preset": preset, "weight": weight, "target": target, "n": 0, "held": 0, "fps": 0.0, "load": 0.0, "loads": 0,
            "done": False}


def add(c: dict[str, Any], fps: float, load: Optional[float]) -> None:
    c["n"] += 1
    c["held"] += fps >= HELD * c["target"]
    c["fps"] += fps
    if load is not None:
        c["load"] += load
        c["loads"] += 1


def share(c: dict[str, Any]) -> float:
    return c["held"] / c["n"] if c["n"] else 0.0


def missed(c: dict[str, Any]) -> str:
    if share(c) < 0.05:
        return f"almost never reached {c['target']} FPS"
    return f"reached {c['target']} FPS only {share(c):.0%} of the time"


def decide(c: dict[str, Any], tried_60: bool) -> str:
    """"" (keep measuring), "ok", "down" (to 30), "up" (try 60) or "lighter" (30, with less to draw)."""
    if c["n"] < SOON:
        return ""
    held = share(c)
    failing = held < CLEARLY_NOT or (c["n"] >= ENOUGH and held < NOT_ENOUGH)
    if c["preset"] == "60":
        return "down" if failing else "ok" if c["n"] >= ENOUGH else ""
    if failing:
        return "lighter" if c["weight"] != WEIGHTS[-1] else "ok"
    if held >= CLEARLY and not tried_60 and c["loads"] * 2 >= c["n"] and c["load"] / c["loads"] <= ROOM:
        return "up"
    return "ok" if c["n"] >= ENOUGH else ""


def lighter(weight: str) -> str:
    return WEIGHTS[min(WEIGHTS.index(weight) + 1, len(WEIGHTS) - 1)]


def text(c: dict[str, Any]) -> str:
    """For the panel."""
    if not c["n"]:
        return ""
    minutes = max(1, round(c["n"] / 12))
    return (f"Measured: {c['fps'] / c['n']:.0f} FPS on average, reached {c['target']} for {share(c):.0%} of {minutes} min"
            + ("." if c["done"] else ", still checking."))
