"""Ties it together: which games there are, what each should get, what was done and how to undo it.

Graphics files are written here. The frame limit, power limit and resolution belong to Steam, so
the panel applies those (src/steam.ts) from the `job` returned here and reports back with record().
"""
from __future__ import annotations

import json
import re
import time
from pathlib import Path
from typing import Any, Optional

from . import check, devices, engine, fromsoft, recommend, steam, unreal
from .reports import Reports, Unavailable
from .sensors import Sensors
from . import words
from .store import JsonStore

DATA_VERSION = 1  # raise when bundled values change, so games are set up again
PARTS = ("graphics", "fps", "tdp", "resolution")
# "on" lists the games the player set up. Everything else runs as normal, unless "auto" is switched on.
DEFAULT_SETTINGS = {"auto": False, "on": None, "preset": "recommended", "charger": "same", "tv": "same", "games": {}, "reports": True,
                    "check": True, "notify": True, "updates": True, "balance": {},
                    "use": {p: True for p in PARTS}}
# Plugins that keep writing their own power limit.
POWER_PLUGINS = {"simpledeckytdp": "SimpleDeckyTDP", "powercontrol": "PowerControl", "powertools": "PowerTools",
                 "legotdp": "LeGoTDP", "ltdp": "LeGoTDP", "legiongo2companion": "Legion Go 2 Companion",
                 "legiongotoolbox": "Legion Go Toolbox", "legodeckytoolbox": "LeGo Decky Toolbox",
                 "legotoolbox": "LeGo Toolbox"}
NOTES = {
    "done": "Graphics set.",
    "missing": "Start it once and close it. Its graphics are set after that.",
    "running": "Graphics are set when you close the game.",
    "none": "This game's own graphics can't be set automatically. The rest is.",
    "unrecognised": "Graphics left alone: the settings file isn't in the form expected.",
    "off": "",
}


class Tuner:
    def __init__(self, home: Path, settings: JsonStore, state: JsonStore, reports: Reports,
                 device: Optional[dict[str, Any]], plugins: Optional[Path] = None, proc: Path = Path("/proc"),
                 sensors: Optional[Sensors] = None):
        self.home, self.settings, self.state, self.reports = home, settings, state, reports
        self.device, self.plugins, self.proc = device, plugins, proc
        self.sensors = sensors or Sensors()
        self._opt_in()
        self._installed: tuple[float, dict[int, dict[str, Any]]] = (-1e9, {})
        self._conflict: tuple[float, str] = (-1e9, "")
        self.playing: Optional[dict[str, Any]] = None  # the game being checked, and what it started with
        self.games, self.weights = recommend.load_games(), recommend.load_weights()

    def _opt_in(self) -> None:
        """Up to version 0.3 automatic setup was on from the start. Switch it off once, and keep only the
        games that were given a preset by hand. What else it set up shows as `leftover` in the panel."""
        settings = self.settings.load()
        if settings["on"] is None:
            settings["games"] = {a: c for a, c in settings["games"].items() if c != "off"}
            settings["on"] = sorted(map(int, settings["games"]))
            settings["auto"] = False
            self.settings.save(settings)

    @staticmethod
    def active(settings: dict[str, Any], appid: int) -> bool:
        """Whether this game is the plugin's business at all."""
        return (settings["auto"] or appid in settings["on"]) and settings["games"].get(str(appid)) != "off"

    # What's installed

    def game(self, appid: int) -> Optional[dict[str, Any]]:
        """One installed game. Reading every library takes a while, so the list is kept for a minute."""
        at, games = self._installed
        if time.monotonic() - at > 60 or appid not in games:
            games = self.installed()
        return games.get(appid)

    def installed(self) -> dict[int, dict[str, Any]]:
        root = steam.find_steam_root(self.home)
        out: dict[int, dict[str, Any]] = {}
        for lib in steam.library_paths(root) if root else []:
            for mf in sorted((lib / "steamapps").glob("appmanifest_*.acf")):
                try:
                    app = steam._root_block(mf)
                    appid, name = int(app["appid"]), app["name"]
                    paths = steam._paths(lib, appid, app["installdir"])
                    size = int(app.get("SizeOnDisk") or 0)
                except (OSError, ValueError, KeyError, TypeError):
                    continue
                if isinstance(name, str) and name and paths and not name.startswith(steam.TOOL_PREFIXES):
                    out[appid] = {"appid": appid, "name": name, "size": size,
                                  "ctx": {**paths, "xdg_data": str(self.home / ".local/share")}}
        self._installed = (time.monotonic(), out)
        return out

    def is_running(self, appid: int) -> bool:
        """Steam starts every game through `reaper SteamLaunch AppId=<id> -- ...`."""
        want = f"AppId={appid}".encode()
        for cmd in self.proc.glob("[0-9]*/cmdline"):
            try:
                if want in cmd.read_bytes().split(b"\0"):
                    return True
            except OSError:
                continue
        return False

    def power_conflict(self) -> str:
        at, name = self._conflict
        if time.monotonic() - at > 10:
            name = self._find_conflict()
            self._conflict = (time.monotonic(), name)
        return name

    def _find_conflict(self) -> str:
        for f in sorted(self.plugins.glob("*/plugin.json")) if self.plugins else []:
            try:
                name = json.loads(f.read_text(encoding="utf-8"))["name"]
            except (OSError, ValueError, KeyError, TypeError):
                continue
            if hit := POWER_PLUGINS.get(re.sub(r"[^a-z0-9]", "", str(name).casefold())):
                return hit
        return ""

    # What a game should get

    @staticmethod
    def choice(settings: dict[str, Any], appid: int, situation: str) -> str:
        """A game's own preset counts everywhere. Otherwise a TV follows the charger preset, and that the main one."""
        if own := settings["games"].get(str(appid)):
            return own
        rules = {"battery": (), "charger": ("charger",), "tv": ("tv", "charger")}[situation]
        return next((settings[r] for r in rules if settings[r] != "same"), settings["preset"])

    def _recommendation(self, game: dict[str, Any], choice: str, entry: dict[str, Any], online: bool,
                        settings: dict[str, Any], now: dict[str, Any], fresh: bool = False) -> dict[str, Any]:
        """Kept once made, so a game's settings don't shift around as new reports come in."""
        checked = entry.get("found", {}).get(now["id"])
        balance = settings["balance"].get(str(game["appid"]), 0)
        why_new = {"for": choice, "data": DATA_VERSION, "tv": list(now["tv"]) if now["tv"] else None, "found": checked,
                   "balance": balance}
        old = entry.get("recs", {}).get(now["id"])
        if old and all(old.get(k, 0 if k == "balance" else None) == v for k, v in why_new.items()) and not fresh and not (
                old["provisional"] and online and settings["reports"]):
            return old
        appid, found, provisional = game["appid"], [], False
        if settings["reports"]:
            try:
                found = self.reports.get(appid, self.device) if online else self.reports.cached(appid, self.device)
                provisional = found is None
            except Unavailable:
                provisional = True
        weight, how = recommend.weigh(appid, game["size"], Path(game["ctx"]["install_dir"]), self.games, self.weights)
        rec = recommend.decide(choice, self.device, weight, how, found or [], now["id"], now["tv"], checked, balance)
        return {**rec, **why_new, "provisional": provisional}

    def _specs(self, game: dict[str, Any], rec: dict[str, Any], use: dict[str, bool]) -> tuple[list[engine.Spec], bool]:
        """(files to edit, whether this game is a kind that can be edited at all)."""
        res = rec["resolution"] if use["resolution"] else None
        doc = self.games.get(game["appid"])
        if not doc and game["appid"] in fromsoft.GAMES:
            return fromsoft.specs(fromsoft.find(game["ctx"]), rec["weight"], rec["preset"]), True
        if not doc:
            files = unreal.find(game["ctx"])
            specs = unreal.specs(files, rec["weight"], rec["preset"], res)
            is_unreal = unreal.engine_version(Path(game["ctx"]["install_dir"])) is not None
            return specs, bool(specs) or (is_unreal and not files)
        which = self._set(doc, rec)
        specs = []
        for f in doc["files"]:
            path = f["path"]
            for token in ("prefix", "install_dir", "xdg_data"):
                path = path.replace("{" + token + "}", game["ctx"][token])
            values = dict(f["presets"][which])
            if res and "resolution" in f:
                values[f["resolution"]["w"]], values[f["resolution"]["h"]] = res.split("x")
            specs.append(engine.Spec(Path(path), f["format"], values, f["add"]))
        return specs, True

    @staticmethod
    def _set(doc: dict[str, Any], rec: dict[str, Any]) -> str:
        """Games in data/games have two sets of graphics. When the FPS check or the player wants less than
        usual for this preset it's the lighter one, when the player wants more it's the other."""
        shift = devices.WEIGHTS.index(rec["weight"]) - devices.WEIGHTS.index(doc["weight"]) or -rec.get("balance", 0)
        return "60" if shift > 0 else "30" if shift < 0 else rec["preset"]

    def _balance_note(self, game: dict[str, Any], choice: str, entry: dict[str, Any], rec: dict[str, Any],
                      settings: dict[str, Any], now: dict[str, Any]) -> str:
        """Says so when moving Balance made no difference, instead of leaving the player to wonder."""
        balance = rec.get("balance", 0)
        if not balance:
            return ""
        plain = self._recommendation(game, choice, {"found": entry.get("found", {})}, False, {**settings, "balance": {}}, now)
        doc = self.games.get(game["appid"])

        def drawn(r: dict[str, Any]) -> tuple[Any, ...]:
            return (self._set(doc, r) if doc else r["weight"]), r["resolution"], r["tdp"]
        return "" if drawn(rec) != drawn(plain) else f"This game is already as {'sharp' if balance > 0 else 'smooth'} as it gets here."

    # Doing it

    def tune(self, appid: int, running: bool = False, online: bool = True, fresh: bool = False) -> dict[str, Any]:
        """Sets a game's graphics if it's closed, and says what's left for the panel to do."""
        game = self.game(appid)
        if self.device is None or game is None:
            return {"appid": appid, "job": None, "changed": 0}
        settings, state, now = self.settings.load(), self.state.load(), self.sensors.situation()
        entry = state["games"].setdefault(str(appid), {})
        choice, use = self.choice(settings, appid, now["id"]), settings["use"]
        if not self.active(settings, appid):
            job = self._undo_job(entry) if entry.get("undone") else None
            return {**self.view(game, settings, entry, now), "job": job, "changed": 0, "now": now["id"]}
        entry.pop("undone", None)
        if fresh:  # start over: what was measured and what the player changed no longer count
            for k in ("check", "found", "tried", "tweaks", "perf_tweaks"):
                entry.pop(k, None)

        rec = self._recommendation(game, choice, entry, online, settings, now, fresh)
        entry.setdefault("recs", {})[now["id"]] = rec
        changed = 0
        if use["graphics"]:
            changed = self._graphics(game, entry, rec, use, running or self.is_running(appid), fresh)
        self.state.save(state)
        return {**self.view(game, settings, entry, now), "job": self._job(entry, rec, use, fresh), "changed": changed, "now": now["id"]}

    @staticmethod
    def _sig(rec: dict[str, Any], use: dict[str, bool]) -> str:
        own = f":{rec['balance']}" if rec.get("balance") else ""
        return f"{DATA_VERSION}:{rec['weight']}:{rec['preset']}:{rec['resolution'] if use['resolution'] else None}{own}"

    def _graphics(self, game: dict[str, Any], entry: dict[str, Any], rec: dict[str, Any], use: dict[str, bool],
                  running: bool, fresh: bool) -> int:
        sig = self._sig(rec, use)
        g = entry.setdefault("graphics", {"files": {}})
        if g.get("sig") == sig and not fresh:
            g["status"] = "done"
            return 0  # done before: anything changed in the game's own menu since then stays
        specs, editable = self._specs(game, rec, use)
        if not editable:
            g.update(status="none", detail="")
            return 0
        if running:
            g.update(status="running", detail="")
            return 0
        tweaks = entry.setdefault("tweaks", {})
        if g.get("sig") and not fresh:  # the player's own changes belong to the preset they were made in
            if mine := engine.changes(game["ctx"], g["files"]):
                tweaks[g["sig"]] = mine
            else:
                tweaks.pop(g["sig"], None)
        for spec in specs:
            for key, value in tweaks.get(sig, {}).get(str(spec.path.resolve()), {}).items():
                if key in spec.values:
                    spec.values[key] = value
        p = engine.plan(specs, game["ctx"], g["files"], switching=bool(g.get("sig")) and not fresh) if specs else engine.Plan("missing")
        if p.status in ("missing", "unrecognised"):
            g.update(status=p.status, detail=p.detail)
            return 0
        engine.write(p)
        g.update(status="done", detail="", sig=sig, files=p.state, count=sum(len(f["keys"]) for f in p.state.values()))
        return p.changed

    def _job(self, entry: dict[str, Any], rec: dict[str, Any], use: dict[str, bool], fresh: bool) -> Optional[dict[str, Any]]:
        job: dict[str, Any] = {}
        tdp = rec["tdp"] if use["tdp"] and not self.power_conflict() else None
        fps = rec["fps"] if use["fps"] else None
        if fps or tdp:
            sig = f"{fps}:{tdp}"
            if fresh or entry.get("perf", {}).get("sig") != sig:
                job["perf"] = {"sig": sig, "fps": fps, "tdp": tdp, "values": entry.get("perf_tweaks", {}).get(sig)}
        if use["resolution"]:
            was = entry.get("resolution")
            value = rec["resolution"] or (was and was["old"]["value"])  # nothing recommended: back to the original
            if value and (fresh or not was or was["sig"] != value):
                job["resolution"] = {"sig": value, "value": value}
        return job or None

    @staticmethod
    def _undo_job(entry: dict[str, Any]) -> Optional[dict[str, Any]]:
        undo = {p: entry[p]["old"] for p in ("perf", "resolution") if entry.get(p, {}).get("old") is not None}
        return {"undo": undo} if undo else None

    def record(self, appid: int, part: str, sig: str, old: Any, note: str = "", wrote: Optional[dict[str, Any]] = None,
               before: Optional[dict[str, Any]] = None) -> dict[str, Any]:
        """The panel applied (or, with an empty sig, restored) Steam's part of the settings. `wrote` is
        what it set, `before` what it found."""
        if part not in ("perf", "resolution"):
            raise ValueError("unknown part")
        state = self.state.load()
        entry = state["games"].setdefault(str(appid), {})
        was = entry.get(part, {})
        if sig:
            mine = was.get("wrote") or {}
            if part == "perf" and before and was.get("sig") != sig and any(before.get(k) != v for k, v in mine.items()):
                # The player moved a slider while the last preset was on: use that again next time it's on.
                entry.setdefault("perf_tweaks", {})[was["sig"]] = {k: before[k] for k in mine if k in before}
            entry[part] = {"sig": sig, "old": old if was.get("old") is None else was["old"],  # the very first is the original
                           "note": str(note)[:200], "wrote": wrote}
        else:
            entry.pop(part, None)
        self.state.save(state)
        game = self.game(appid)
        return self.view(game, self.settings.load(), entry, self.sensors.situation()) if game else {"appid": appid}

    def situation(self) -> str:
        return self.sensors.situation()["id"]

    # The FPS check

    def begin(self, appid: int) -> None:
        """A game started and Steam's part is applied. Only a game running entirely on what was
        recommended says something about the recommendation."""
        self.playing = None
        entry, settings = self.state.load()["games"].get(str(appid), {}), self.settings.load()
        now = self.sensors.situation()
        rec = entry.get("recs", {}).get(now["id"])
        if not rec or (settings["use"]["graphics"] and entry.get("graphics", {}).get("status") in ("missing", "running")):
            return  # its graphics are still to come
        self.playing = {"appid": appid, "as": self._sig(rec, settings["use"])}

    def wants_check(self, appid: int) -> bool:
        """False once there's an answer, so a decided game isn't measured forever."""
        settings, now = self.settings.load(), self.sensors.situation()
        entry = self.state.load()["games"].get(str(appid), {})
        rec = entry.get("recs", {}).get(now["id"])
        if not (settings["check"] and rec and self.active(settings, appid) and self.playing == {"appid": appid, "as": self._sig(rec, settings["use"])}):
            return False
        c = entry.get("check", {}).get(now["id"], {})
        return not (c.get("done") and (c["preset"], c["weight"]) == (rec["preset"], rec["weight"]))

    def sample(self, appid: int, limit: Optional[int], fps: float, load: Optional[float]) -> str:
        """Counts one measurement. Returns what to tell the player, usually nothing."""
        if not self.wants_check(appid):
            return ""
        state, settings, sit = self.state.load(), self.settings.load(), self.sensors.situation()["id"]
        entry = state["games"][str(appid)]
        rec = entry["recs"][sit]
        wrote = (entry.get("perf", {}).get("wrote") or {}).get("gamescope_app_target_framerate")
        target = wrote or rec["fps"]
        if limit is not None and settings["use"]["fps"] and limit != target:
            return ""  # the player chose another frame limit
        checks = entry.setdefault("check", {})
        c = checks.get(sit)
        if not c or (c["preset"], c["weight"], c["target"]) != (rec["preset"], rec["weight"], target):
            c = checks[sit] = check.new(rec["preset"], rec["weight"], target)
        check.add(c, fps, load)
        tried = entry.setdefault("tried", {})
        told = ""
        if verdict := check.decide(c, tried_60=tried.get(sit, False)):
            c["done"] = True
            missed = check.missed(c)
            if rec["for"] == "recommended" and verdict != "ok":
                found = entry.setdefault("found", {})
                keep = (found.get(sit) or {}).get("weight")
                if verdict == "up":
                    tried[sit] = True
                    found[sit] = {"preset": "60", "weight": keep, "why": "It ran with room to spare at 30 FPS on yours, so it's trying 60."}
                    told = "Room to spare at 30 FPS. It tries 60 from the next start."
                elif verdict == "down":
                    tried[sit] = True
                    found[sit] = {"preset": "30", "weight": keep, "why": f"It {missed} on yours."}
                    told = f"It {missed}, so it runs at a steadier 30 from the next start."
                else:
                    found[sit] = {"preset": "30", "weight": check.lighter(c["weight"]),
                                  "why": f"It {missed} on yours, so there's less to draw now."}
                    told = f"It {missed}, so it gets lighter settings from the next start."
            elif verdict == "down":
                told = f"It {missed}. The 30 FPS preset would be steadier, or set Balance to Smoother."
            elif verdict == "lighter" or (check.share(c) < check.NOT_ENOUGH):
                told = f"It {missed}, " + ("and this is as light as it gets." if c["weight"] == devices.WEIGHTS[-1]
                                           else "so set Balance to Smoother for this game.")
        self.state.save(state)
        return told

    def undo(self, appid: int, running: bool = False, leave: bool = True) -> dict[str, Any]:
        """Puts a game back as it was. `leave`: and don't touch it again while automatic setup is on."""
        game = self.game(appid)
        settings, state, now = self.settings.load(), self.state.load(), self.sensors.situation()
        entry = state["games"].setdefault(str(appid), {})
        files = entry.get("graphics", {}).get("files")
        if game and files:
            if running or self.is_running(appid):
                return {**self.view(game, settings, entry, now), "job": None, "blocked": "Close the game first, then try again."}
            p = engine.restore(files, game["ctx"])
            if p.status == "unrecognised":
                return {**self.view(game, settings, entry, now), "job": None, "blocked": p.detail}
            engine.write(p)
        entry.pop("graphics", None)
        for k in ("rec", "recs", "check", "found", "tried", "tweaks", "perf_tweaks"):
            entry.pop(k, None)
        entry["undone"] = True  # Steam's part can only go back while the game runs
        settings["on"] = [a for a in settings["on"] if a != appid]
        if leave and settings["auto"]:
            settings["games"][str(appid)] = "off"  # or automatic setup would do it all again
        self.settings.save(settings)
        self.state.save(state)
        return {**(self.view(game, settings, entry, now) if game else {"appid": appid}), "job": self._undo_job(entry), "blocked": ""}

    # Settings and what the panel shows

    def set_choice(self, appid: int, choice: str) -> None:
        if choice not in (*recommend.CHOICES, "off", ""):
            raise ValueError("unknown preset")
        settings = self.settings.load()
        settings["games"].pop(str(appid), None)
        if choice:
            settings["games"][str(appid)] = choice
        self.settings.save(settings)

    def turn_on(self, appids: Optional[list[int]] = None) -> None:
        """The button: from now on the plugin looks after these games, or all that are installed."""
        settings = self.settings.load()
        chosen = appids if appids is not None else [a for a in self.installed() if settings["games"].get(str(a)) != "off"]
        for appid in appids or []:
            if settings["games"].get(str(appid)) == "off":
                del settings["games"][str(appid)]
        settings["on"] = sorted({*settings["on"], *chosen})
        self.settings.save(settings)

    def leftover(self, settings: dict[str, Any], state: dict[str, Any]) -> list[int]:
        """Games an earlier version set up without being asked, that haven't been put back or kept yet."""
        return [int(a) for a, e in state["games"].items() if not e.get("undone") and not self.active(settings, int(a))
                and (e.get("perf") or e.get("resolution") or e.get("graphics", {}).get("files"))]

    def keep_leftover(self) -> None:
        self.turn_on(self.leftover(self.settings.load(), self.state.load()))

    def set_balance(self, appid: int, balance: int) -> None:
        """What was measured with the old balance says nothing about the new one."""
        if balance not in (-1, 0, 1):
            raise ValueError("unknown balance")
        settings, state = self.settings.load(), self.state.load()
        settings["balance"].pop(str(appid), None)
        if balance:
            settings["balance"][str(appid)] = balance
        for k in ("check", "found", "tried"):
            state["games"].get(str(appid), {}).pop(k, None)
        self.state.save(state)
        self.settings.save(settings)

    def change(self, patch: dict[str, Any]) -> dict[str, Any]:
        settings = self.settings.load()
        if patch.get("auto") is False and settings["auto"]:  # what it set up so far stays set up
            settings["on"] = sorted(a for a in {*settings["on"], *map(int, self.state.load()["games"])}
                                    if self.active(settings, a) and self.state.load()["games"].get(str(a), {}).get("recs"))
            settings["games"] = {a: c for a, c in settings["games"].items() if c != "off"}  # nothing left to be kept out of
        for key, value in patch.items():
            if key in ("auto", "reports", "check", "notify", "updates") and isinstance(value, bool):
                settings[key] = value
            elif key == "preset" and value in recommend.CHOICES:
                settings[key] = value
            elif key in ("charger", "tv") and value in ("same", *recommend.CHOICES):
                settings[key] = value
            elif key in PARTS and isinstance(value, bool):
                settings["use"][key] = value
            else:
                raise ValueError(f"unknown setting {key}")
        self.settings.save(settings)
        return settings

    def view(self, game: dict[str, Any], settings: dict[str, Any], entry: dict[str, Any], now: dict[str, Any]) -> dict[str, Any]:
        appid, use = game["appid"], settings["use"]
        choice = self.choice(settings, appid, now["id"])
        out = {"appid": appid, "name": game["name"], "own": settings["games"].get(str(appid), ""), "choice": choice,
               "balance": settings["balance"].get(str(appid), 0),
               "active": self.active(settings, appid), "undo_pending": bool(entry.get("undone") and entry.get("perf"))}
        if choice == "off" or self.device is None:
            return {**out, "rec": None, "graphics": "off", "graphics_note": "", "note": "", "perf": False, "measured": "",
                    "undoable": bool(entry.get("perf") or entry.get("resolution") or entry.get("graphics", {}).get("files"))}
        rec = self._recommendation(game, choice, entry, False, settings, now)
        c = entry.get("check", {}).get(now["id"])
        g = entry.get("graphics", {})
        status = g.get("status", "") if use["graphics"] else "off"
        note = NOTES.get(status, "")
        if status == "done":
            note = f"Graphics set ({g.get('count', 0)} settings)."
        return {**out, "rec": {k: rec[k] for k in ("preset", "fps", "tdp", "resolution", "why", "report")},
                "graphics": status, "graphics_note": note,
                "balance_note": self._balance_note(game, choice, entry, rec, settings, now), "note": self.games.get(appid, {}).get("note", ""),
                "measured": check.text(c) if c and settings["check"] and (c["preset"], c["weight"]) == (rec["preset"], rec["weight"]) else "",
                "perf": bool(entry.get("perf")), "undoable": bool(entry.get("perf") or entry.get("resolution") or g.get("files"))}

    def todo(self) -> list[int]:
        """The games a sweep has something to do for, so that starting Steam doesn't mean going through
        a whole library that's already set up."""
        if self.device is None:
            return []
        settings, state, now = self.settings.load(), self.state.load(), self.sensors.situation()
        use, out = settings["use"], []
        for appid, game in self.installed().items():
            entry = state["games"].get(str(appid), {})
            choice = self.choice(settings, appid, now["id"])
            if not self.active(settings, appid):
                continue
            stored = entry.get("recs", {}).get(now["id"])
            rec = self._recommendation(game, choice, entry, False, settings, now)
            g = entry.get("graphics", {})
            if (rec is not stored or (rec["provisional"] and settings["reports"])
                    or (use["graphics"] and g.get("sig") != self._sig(rec, use) and g.get("status") != "none")
                    or "resolution" in (self._job(entry, rec, use, False) or {})):
                out.append(appid)
        return out

    def details(self, appid: int) -> list[dict[str, str]]:
        """Everything that's different from before the plugin, in words: [{"what", "old", "new"}]."""
        entry = self.state.load()["games"].get(str(appid), {})
        out = []
        if r := entry.get("resolution"):
            out.append({"what": "Game resolution", "old": r["old"]["value"], "new": r["sig"]})
        for f in entry.get("graphics", {}).get("files", {}).values():
            for key, v in f["keys"].items():
                if not engine.same(v["old"], v["new"]) and not key.endswith("/index"):
                    out.append({"what": words.name(key), "old": words.value(key, v["old"]), "new": words.value(key, v["new"])})
        return out

    def overview(self) -> dict[str, Any]:
        settings, state, now = self.settings.load(), self.state.load(), self.sensors.situation()
        games = sorted(self.installed().values(), key=lambda g: g["name"].casefold())
        return {"device": self.device and {k: self.device[k] for k in ("id", "name", "chip")}, "settings": settings,
                "power_conflict": self.power_conflict(), "now": now["id"], "leftover": len(self.leftover(settings, state)),
                "games": [self.view(g, settings, state["games"].get(str(g["appid"]), {}), now) for g in games]}
