"""Which Legion Go this is, and what each model can hold at 30 and 60 FPS."""
from __future__ import annotations

from pathlib import Path
from typing import Any, Optional

WEIGHTS = ("light", "medium", "heavy", "extreme")
PRESETS = ("30", "60")
SITUATIONS = ("battery", "charger", "tv")

# product_name is the machine type Lenovo writes into the BIOS.
MODELS: dict[str, dict[str, Any]] = {
    "go": {"name": "Legion Go", "types": ("83E1",), "panel": (2560, 1600), "tdp": (5, 30), "tdp_ac": 30},
    "go-s": {"name": "Legion Go S", "types": ("83L3", "83N6", "83Q2", "83Q3"), "panel": (1920, 1200), "tdp": (5, 33), "tdp_ac": 40},
    "go-2": {"name": "Legion Go 2", "types": ("83N0", "83N1"), "panel": (1920, 1200), "tdp": (8, 35), "tdp_ac": 35},
}

# (resolution, watts). None leaves the game's resolution alone: light games already run at the
# screen's own resolution, which is the sharpest. 1280x800 is exactly half of the Legion Go's
# 2560x1600, so it scales up cleanly. Watts are caps with headroom, not targets.
# Estimates: community reports for the same model replace them where there are any.
STRONG = {
    "light": {"30": (None, 9), "60": (None, 13)},
    "medium": {"30": ("1920x1200", 15), "60": ("1920x1200", 25)},
    "heavy": {"30": ("1920x1200", 24), "60": ("1280x800", 30)},
    "extreme": {"30": ("1280x800", 28), "60": ("1280x800", 33)},
}
# Z1 (not Extreme) and Z2 Go: less GPU for the same watts.
WEAK = {
    "light": {"30": (None, 11), "60": (None, 16)},
    "medium": {"30": ("1920x1200", 20), "60": ("1280x800", 28)},
    "heavy": {"30": ("1280x800", 26), "60": ("1280x800", 33)},
    "extreme": {"30": ("1280x800", 33), "60": ("1280x800", 33)},
}
# Lines of picture on a TV or monitor. 1280x800 looks soft on a big screen, so this stays higher than
# on the built-in one, with full power to pay for it. None: Steam's own default for that screen.
STRONG_TV = {"light": {"30": None, "60": None}, "medium": {"30": 1080, "60": 1080},
             "heavy": {"30": 1080, "60": 900}, "extreme": {"30": 900, "60": 720}}
WEAK_TV = {"light": {"30": None, "60": None}, "medium": {"30": 1080, "60": 900},
           "heavy": {"30": 900, "60": 720}, "extreme": {"30": 720, "60": 720}}
TV_SIZES = {"16:9": {1080: "1920x1080", 900: "1600x900", 720: "1280x720"},
            "16:10": {1080: "1920x1200", 900: "1600x1000", 720: "1280x800"}}


def read_facts(root: Path = Path("/")) -> dict[str, str]:
    """Model strings only. Serial numbers are never read."""
    def read(rel: str) -> str:
        try:
            return (root / rel).read_text(encoding="utf-8", errors="replace")
        except OSError:
            return ""

    cpu = next((ln.split(":", 1)[1].strip() for ln in read("proc/cpuinfo").splitlines()
                if ln.startswith("model name") and ":" in ln), "")
    return {"product_name": read("sys/class/dmi/id/product_name").strip(), "cpu": cpu}


def detect(facts: dict[str, str]) -> Optional[dict[str, Any]]:
    """The model with its chip, or None on anything that isn't a Legion Go."""
    for key, m in MODELS.items():
        if facts.get("product_name", "").upper() in m["types"]:
            cpu = facts.get("cpu", "")
            weak = "Z2 Go" in cpu or ("Z1" in cpu and "Extreme" not in cpu)
            chip = next((c for c in ("Z2 Extreme", "Z1 Extreme", "Z2 Go", "Z2", "Z1") if c in cpu), "")
            return {"id": key, "name": m["name"], "chip": chip, "weak": weak, "panel": m["panel"], "tdp": m["tdp"],
                    "tdp_ac": m["tdp_ac"]}
    return None


def targets(device: dict[str, Any], weight: str, preset: str, situation: str = "battery",
            tv: Optional[tuple[int, int]] = None) -> dict[str, Any]:
    res, tdp = (WEAK if device["weak"] else STRONG)[weight][preset]
    lo, hi = device["tdp"]
    if situation != "battery":  # no battery to save: light games get some headroom, the rest all there is
        hi = device["tdp_ac"]
        tdp = tdp + 6 if weight == "light" else hi
    if situation == "tv":
        res = tv_resolution((WEAK_TV if device["weak"] else STRONG_TV)[weight][preset], tv)
    return {"fps": int(preset), "tdp": max(lo, min(hi, tdp)), "resolution": res}


def tv_resolution(lines: Optional[int], tv: Optional[tuple[int, int]]) -> Optional[str]:
    """In the screen's own shape, and never more than it can show."""
    if lines is None:
        return None
    w, h = tv or (0, 0)
    sizes = TV_SIZES["16:10" if h and abs(w / h - 1.6) < 0.03 else "16:9"]
    fits = [s for n, s in sizes.items() if n <= lines and (not h or int(s.split("x")[1]) <= h)]
    return fits[0] if fits else None


def recommended_preset(device: dict[str, Any], weight: str) -> str:
    """60 where the chip has room for it, else a steady 30."""
    smooth = ("light",) if device["weak"] else ("light", "medium")
    return "60" if weight in smooth else "30"
