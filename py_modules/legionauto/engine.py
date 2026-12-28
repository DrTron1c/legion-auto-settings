"""Edits game config files key by key, and puts them back.

Planning (what changes, what can be restored) follows Loadout's files.py (BSD-3-Clause, see
THIRD_PARTY_NOTICES.md). The difference: this plugin runs unattended, so it is stricter about what
it recognises. A key that isn't in the file, or whose current value isn't the same kind of value,
is skipped, and a file where most keys are missing isn't touched at all.
"""
from __future__ import annotations

import os
import re
from pathlib import Path
from typing import Any, NamedTuple, Optional

from . import inicfg, jsoncfg, lsxcfg, xmlcfg
from .store import atomic_write

MAX_SIZE = 2 * 1024 * 1024
HANDLERS = {"ini": inicfg, "json": jsoncfg, "lsx": lsxcfg, "xml": xmlcfg}
_NUMBER = re.compile(r"^-?[0-9]{1,20}(\.[0-9]{1,20})?$")
_WORD = re.compile(r"^(k[A-Z][A-Za-z]*_)?")

State = dict[str, dict[str, Any]]  # path -> {"format": str, "keys": {key: {"old", "new"}}}


class Spec(NamedTuple):
    path: Path
    format: str
    values: dict[str, Optional[str]]
    add: bool = False  # may add a key the game leaves out while it's at its default


class Plan(NamedTuple):
    status: str  # "change", "same", "missing" (no config file yet), "unrecognised"
    writes: tuple[tuple[str, str, dict[str, Optional[str]]], ...] = ()
    state: State = {}
    changed: int = 0
    skipped: int = 0
    detail: str = ""


def same(a: Optional[str], b: Optional[str]) -> bool:
    if a == b:
        return True
    if a is None or b is None:
        return False
    return bool(_NUMBER.match(a) and _NUMBER.match(b)) and float(a) == float(b)


def kind(value: str) -> str:
    """A rough type, so a number never replaces a word (or the other way round)."""
    if _NUMBER.match(value):
        return "number"
    if value.lower() in ("true", "false"):
        return "bool"
    return "word:" + (_WORD.match(value).group(1) or "")


def read(path: Path) -> bytes:
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW)
    with os.fdopen(fd, "rb") as f:
        raw = f.read(MAX_SIZE + 1)
    if len(raw) > MAX_SIZE:
        raise OSError(f"{path.name} is too large")
    return raw


def inside(path: Path, ctx: dict[str, str]) -> bool:
    """In the game's own Proton prefix or install folder, or in ~/.local/share outside Steam."""
    p = path.resolve()
    if any(p.is_relative_to(Path(ctx[k]).resolve()) for k in ("prefix", "install_dir") if k in ctx):
        return True
    if "xdg_data" not in ctx:
        return False
    xdg = Path(ctx["xdg_data"]).resolve()
    return p.is_relative_to(xdg) and not p.is_relative_to(xdg / "Steam")


def _current(fmt: str, raw: bytes, key: str) -> tuple[bool, Optional[str]]:
    """(found, value). INI and LSX report a left-out key as None."""
    try:
        value = HANDLERS[fmt].read_values(raw, [key])[key]
    except ValueError:
        return False, None
    return value is not None, value


def changes(ctx: dict[str, str], previous: State) -> dict[str, dict[str, Optional[str]]]:
    """What the player set differently since this plugin wrote its values: {path: {key: value}}."""
    out: dict[str, dict[str, Optional[str]]] = {}
    for path, old in previous.items():
        if not inside(Path(path), ctx):
            continue
        try:
            raw = read(Path(path))
        except OSError:
            continue
        for key, v in old["keys"].items():
            found, current = _current(old["format"], raw, key)
            if found and not same(current, v["new"]):
                out.setdefault(path, {})[key] = current
    return out


def plan(specs: list[Spec], ctx: dict[str, str], previous: State, switching: bool = False) -> Plan:
    """Never writes. `previous` is what this plugin wrote before: those keys go back to their
    original value unless the new preset sets them again. `switching`: from one preset to another,
    with the player's changes to the first one kept elsewhere (changes()), so the originals stay
    the originals."""
    writes, state = [], {}
    changed = skipped = wanted = 0
    present = [s for s in specs if inside(s.path, ctx) and s.path.is_file()]
    if specs and not present:
        return Plan("missing")
    todo: dict[str, tuple[str, dict[str, Optional[str]], bool]] = {
        str(s.path.resolve()): (s.format, dict(s.values), s.add) for s in present}
    for path, old in previous.items():
        if path not in todo and inside(Path(path), ctx):
            todo[path] = (old["format"], {}, True)

    for path, (fmt, want, add) in todo.items():
        try:
            raw = read(Path(path))
        except FileNotFoundError:
            continue
        except OSError as e:
            return Plan("unrecognised", detail=str(e))
        prev = previous.get(path, {}).get("keys", {})
        target: dict[str, Optional[str]] = {}
        kept: dict[str, dict[str, Optional[str]]] = {}
        misses = 0
        for key in sorted(set(want) | set(prev)):
            found, current = _current(fmt, raw, key)
            base = current
            if key in prev and (same(current, prev[key]["new"]) or (switching and key in want)):
                base = prev[key]["old"]  # still what we wrote, so the original is the one to keep
            if key not in want:
                if key in prev and not same(current, base):
                    target[key] = base
                    changed += 1
                continue
            wanted += 1
            value = want[key]
            if not found and not (add and fmt in ("ini", "lsx")):
                misses += 1
                continue
            if found and value is not None and not add and kind(current) != kind(value):
                misses += 1
                continue
            kept[key] = {"old": base, "new": value}
            if not same(current, value):
                target[key] = value
                changed += 1
        if want and misses * 2 > len(want):
            return Plan("unrecognised", detail=f"{Path(path).name} doesn't look like the file this game normally has")
        skipped += misses
        if target:
            try:
                HANDLERS[fmt].set_values(raw, target)  # dry run, so a bad edit is found before writing
            except ValueError as e:
                return Plan("unrecognised", detail=f"{Path(path).name}: {e}")
            writes.append((path, fmt, target))
        if kept:
            state[path] = {"format": fmt, "keys": kept}
    return Plan("change" if writes else "same", tuple(writes), state, changed, skipped)


def restore(previous: State, ctx: dict[str, str]) -> Plan:
    return plan([], ctx, previous)


def write(p: Plan) -> None:
    """All or nothing: if one file fails, the ones already written get their bytes back."""
    done: list[tuple[Path, bytes]] = []
    try:
        for path_s, fmt, values in p.writes:
            path = Path(path_s)
            if path.parent.resolve() != path.parent:
                raise PermissionError(f"{path.parent} changed since it was checked")
            raw = read(path)
            atomic_write(path, HANDLERS[fmt].set_values(raw, values))
            done.append((path, raw))
    except BaseException:
        for path, raw in reversed(done):
            atomic_write(path, raw)
        raise
