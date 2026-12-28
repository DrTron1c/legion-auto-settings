"""FromSoftware games: Sekiro, DARK SOULS III, ARMORED CORE VI, ELDEN RING NIGHTREIGN.

They share one kind of settings file, GraphicsConfig.xml, with the same names and the same words for
levels. ELDEN RING has its own tested entry in data/games.
"""
from __future__ import annotations

from pathlib import Path
from typing import Any, Optional

from . import engine

GAMES = (814380, 374320, 1888160, 2622380)
_TOP = {"TextureQuality": "MAX", "SSAO": "HIGH", "DepthOfField": "HIGH", "ShadowQuality": "HIGH", "LightingQuality": "HIGH",
        "EffectsQuality": "HIGH", "VolumetricEffectQuality": "HIGH", "ReflectionQuality": "HIGH", "WaterSurfaceQuality": "HIGH",
        "ShadeQuality": "HIGH", "GIDataQuality": "HIGH", "GrassQuality": "HIGH"}
_HIGH = {**_TOP, "TextureQuality": "HIGH", "SSAO": "MEDIUM", "DepthOfField": "MEDIUM", "ShadowQuality": "MEDIUM",
         "VolumetricEffectQuality": "MEDIUM"}
_MEDIUM = {**_HIGH, "DepthOfField": "LOW", "LightingQuality": "MEDIUM", "EffectsQuality": "MEDIUM", "ReflectionQuality": "LOW",
           "ShadeQuality": "MEDIUM", "GIDataQuality": "MEDIUM", "GrassQuality": "MEDIUM"}
_LOW = {**_MEDIUM, "TextureQuality": "MEDIUM", "SSAO": "DISABLE", "DepthOfField": "DISABLE", "ShadowQuality": "LOW",
        "VolumetricEffectQuality": "LOW", "WaterSurfaceQuality": "LOW", "ShadeQuality": "LOW", "GIDataQuality": "LOW"}
LEVELS = {"light": {"30": _TOP, "60": _TOP}, "medium": {"30": _HIGH, "60": _MEDIUM}, "heavy": {"30": _MEDIUM, "60": _LOW},
          "extreme": {"30": _LOW, "60": _LOW}}
ALWAYS = {"Auto-detectBestRenderingSettings": "OFF", "QualitySetting": "CUSTOM", "RaytracingQuality": "DISABLE"}


def find(ctx: dict[str, str]) -> list[Path]:
    """Some keep it in a folder named after the Steam account."""
    base = Path(ctx["prefix"]) / "drive_c/users/steamuser/AppData/Roaming"
    hits = [p for pattern in ("*/GraphicsConfig.xml", "*/*/GraphicsConfig.xml") for p in base.glob(pattern)]
    return sorted((p for p in hits if p.is_file() and not p.is_symlink()), key=lambda p: p.stat().st_mtime, reverse=True)[:3]


def specs(files: list[Path], weight: str, preset: str) -> list[engine.Spec]:
    """Only the names a game's file really has: each game leaves some out."""
    out = []
    for path in files:
        try:
            raw = engine.read(path)
        except OSError:
            continue
        values: dict[str, Optional[str]] = {}
        for key, value in {**ALWAYS, **LEVELS[weight][preset]}.items():
            found, _ = engine._current("xml", raw, key)
            if found:
                values[key] = value
        if len(values) >= 6:
            out.append(engine.Spec(path, "xml", values))
    return out
