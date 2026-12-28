"""Turns the names and values in settings files into something readable, for the list of changes."""
from __future__ import annotations

import re
from typing import Optional

_PLAIN = {"Size W": "Width", "Size H": "Height", "Resolution Size X": "Width", "Resolution Size Y": "Height",
          "Last User Confirmed Resolution Size X": "Confirmed width", "Last User Confirmed Resolution Size Y": "Confirmed height",
          "Dir Shadow Distance": "Sun Shadow Distance", "Dir Shadow Splits": "Sun Shadow Splits", "Taa": "Antialiasing (TAA)"}
_LEVELS = {"0": "Low", "1": "Medium", "2": "High", "3": "Epic", "4": "Cinematic"}


def name(key: str) -> str:
    """"[ScalabilityGroups]sg.ShadowQuality" and "/data[...]/options[name=ShadowQuality]/value": "Shadow Quality"."""
    if m := re.search(r"\[name=([^\]]+)\]/\w+$", key):
        key = m.group(1)
    key = re.sub(r"^\[[^\]]*\]", "", key)
    key = re.sub(r"^(sg\.|r_|sys_spec_)", "", key)
    key = re.sub(r"^[bifus](?=[A-Z])", "", key)  # Bethesda's and Unreal's letter for the kind of value
    key = re.sub(r"[_.\-]+", " ", key)
    key = re.sub(r"(?<=[a-z0-9])(?=[A-Z])|(?<=[A-Z])(?=[A-Z][a-z])", " ", key)
    key = re.sub(r"\s+", " ", key).strip()
    key = key[:1].upper() + key[1:]
    return _PLAIN.get(key, key)


def value(key: str, v: Optional[str]) -> str:
    if v is None:
        return "Default"
    if "[ScalabilityGroups]" in key:
        return _LEVELS.get(v, v)
    v = re.sub(r"^k[A-Z][A-Za-z]*_", "", v)
    if re.fullmatch(r"-?\d+\.\d+", v):
        v = f"{float(v):g}"
    if v.lower() in ("true", "false"):
        return "On" if v.lower() == "true" else "Off"
    if v == "DISABLE":
        return "Off"
    return v.capitalize() if v.isupper() and len(v) > 3 and v.isalpha() else v
