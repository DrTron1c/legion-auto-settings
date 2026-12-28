import hashlib
import io
import json
import sys
import zipfile
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path[:0] = [str(ROOT / "py_modules"), str(ROOT / "tests")]

import fake  # noqa: E402
from legionauto import check, devices, engine, fromsoft, recommend, reports as rep, sensors, updates, words  # noqa: E402
from legionauto.store import JsonStore  # noqa: E402
from legionauto.tuner import DEFAULT_SETTINGS, Tuner  # noqa: E402

GO = devices.detect({"product_name": "83E1", "cpu": "AMD Ryzen Z1 Extreme"})
GO_S = devices.detect({"product_name": "83L3", "cpu": "AMD Ryzen Z2 Go with Radeon Graphics"})


class FakeSensors:
    def __init__(self):
        self.now = {"id": "battery", "tv": None}

    def situation(self):
        return self.now


@pytest.fixture
def rig(tmp_path):
    files = fake.build(tmp_path)
    before = {a: f.read_bytes() for a, f in files.items()}
    (tmp_path / "proc").mkdir()
    (tmp_path / "plugins").mkdir()
    net = {"reply": {"reports": []}, "calls": []}

    def fetch(appid):
        net["calls"].append(appid)
        if isinstance(net["reply"], Exception):
            raise net["reply"]
        return net["reply"]

    clock = {"t": 1e9}
    source = rep.Reports(JsonStore(tmp_path / "r.json", {"games": {}}), fetch, lambda: clock["t"], lambda s: None)
    t = Tuner(tmp_path, JsonStore(tmp_path / "set.json", DEFAULT_SETTINGS), JsonStore(tmp_path / "st.json", {"games": {}}),
              source, GO, tmp_path / "plugins", tmp_path / "proc", FakeSensors())
    t.files, t.before, t.net, t.clock, t.tmp = files, before, net, clock, tmp_path
    t.change({"auto": True})  # most tests are about what happens once a game is set up
    return t


def lines(raw: bytes) -> list[bytes]:
    return sorted(raw.splitlines())


def is_original(t, appid) -> bool:
    now, before = t.files[appid].read_bytes(), t.before[appid]
    # The Witcher 3 leaves settings out at their default. Putting one back adds it at the end of its
    # section, so there the lines are the same but not their order, which the game doesn't care about.
    return lines(now) == lines(before) if appid == 292030 else now == before


def values(t, appid, *keys):
    f = t.files[appid]
    fmt = {".xml": "xml", ".ini": "ini", ".settings": "ini"}[f.suffix]
    got = engine.HANDLERS[fmt].read_values(f.read_bytes(), list(keys))
    return [got[k] for k in keys]


def test_devices():
    assert GO["id"] == "go" and not GO["weak"] and GO["chip"] == "Z1 Extreme"
    assert GO_S["id"] == "go-s" and GO_S["weak"]
    assert devices.detect({"product_name": "Jupiter", "cpu": "AMD Custom APU 0405"}) is None
    for d in (GO, GO_S, devices.detect({"product_name": "83N0", "cpu": "AMD Ryzen Z2 Extreme"})):
        for w in devices.WEIGHTS:
            a, b = devices.targets(d, w, "30"), devices.targets(d, w, "60")
            assert d["tdp"][0] <= a["tdp"] <= b["tdp"] <= d["tdp"][1]


def test_every_bundled_value_is_writable():
    for doc in recommend.load_games().values():
        assert doc["weight"] in devices.WEIGHTS
        for f in doc["files"]:
            assert set(f["presets"]) == {"30", "60"} and f["presets"]["30"] != {}
            h = engine.HANDLERS[f["format"]]
            for preset in f["presets"].values():
                for k, v in preset.items():
                    assert h.KEY.match(k), k
                    assert v is None or h.VALUE.match(v), v


def test_presets_differ_and_60_is_never_heavier_than_30():
    for w in devices.WEIGHTS:
        from legionauto import unreal
        assert all(b <= a for a, b in zip(unreal.LEVELS[w]["30"], unreal.LEVELS[w]["60"]))


@pytest.mark.parametrize("appid", sorted(a for a, g in fake.GAMES.items() if g[3]))
@pytest.mark.parametrize("preset", ["recommended", "30", "60"])
def test_apply_then_undo_gives_the_original(rig, appid, preset):
    rig.change({"preset": preset})
    out = rig.tune(appid)
    assert out["graphics"] == "done", out
    assert out["changed"] > 0
    assert rig.files[appid].read_bytes() != rig.before[appid]
    assert out["rec"]["fps"] in (30, 60)
    if preset != "recommended":
        assert out["rec"]["fps"] == int(preset)
    assert rig.tune(appid)["changed"] == 0  # already done: nothing written twice
    undone = rig.undo(appid)
    assert undone["blocked"] == "" and undone["choice"] == "off"
    assert is_original(rig, appid)


@pytest.mark.parametrize("appid", sorted(a for a, g in fake.GAMES.items() if g[3]))
def test_switching_presets_keeps_the_first_original(rig, appid):
    for preset in ("30", "60", "30", "60"):
        rig.set_choice(appid, preset)
        assert rig.tune(appid)["graphics"] == "done"
    rig.undo(appid)
    assert is_original(rig, appid)


def test_values_land_where_expected(rig):
    rig.change({"preset": "60"})
    for a in rig.files:
        rig.tune(a)
    assert values(rig, 1245620, "ShadowQuality", "ScreenMode") == ["LOW", "BORDERLESS"]
    assert values(rig, 1174180, "shadowQuality", "textureQuality") == ["kSettingLevel_Low", "kSettingLevel_Ultra"]
    assert b"kSettingLevel_Custom</waterQuality>" in rig.files[1174180].read_bytes()
    assert values(rig, 271590, "MSAA", "GrassQuality") == ["0", "1"]
    assert values(rig, 377160, "[Display]iSize W", "[Display]iSize H", "[Display]fShadowDistance") == ["1920", "1200", "3000.0000"]
    ue = "[/Script/Demo.DemoGameUserSettings]"
    assert values(rig, 900001, "[ScalabilityGroups]sg.ShadowQuality", ue + "ResolutionSizeX", ue + "FrameRateLimit") == ["0", "1280", "0.000000"]
    # A 30 FPS limit inside the game would hold a 60 preset back.
    assert values(rig, 900002, ue + "FrameRateLimit", "[ScalabilityGroups]sg.ResolutionQuality") == ["60.000000", "100.000000"]


def test_recommended_picks(rig):
    pick = {a: rig.tune(a)["rec"]["preset"] for a in fake.GAMES}
    assert pick[1245620] == pick[1174180] == pick[900001] == "30"
    assert pick[413150] == pick[377160] == pick[900004] == pick[814380] == "60"


def test_a_game_that_was_never_started(rig):
    out = rig.tune(900003)
    assert out["graphics"] == "missing" and "Start it once" in out["graphics_note"]
    f = rig.tmp / f".local/share/Steam/steamapps/compatdata/900003/pfx/{fake.USER}/AppData/Local/Demo/Saved/Config/WindowsNoEditor/GameUserSettings.ini"
    f.parent.mkdir(parents=True)
    f.write_bytes(fake.UE.replace("{limit}", "0.000000").encode())
    assert rig.tune(900003)["graphics"] == "done"


def test_games_without_a_known_file_still_get_steam_settings(rig):
    out = rig.tune(900004)
    assert out["graphics"] == "none" and out["job"]["perf"]["fps"] == 60


def test_never_writes_while_the_game_runs(rig):
    proc = rig.tmp / "proc/4242"
    proc.mkdir()
    (proc / "cmdline").write_bytes(b"/home/deck/reaper\0SteamLaunch\0AppId=1245620\0--\0start.exe\0")
    out = rig.tune(1245620)
    assert out["graphics"] == "running" and rig.files[1245620].read_bytes() == rig.before[1245620]
    assert out["job"]["perf"]  # Steam's part can still be set
    assert rig.tune(1174180)["graphics"] == "done"  # another game isn't affected
    (proc / "cmdline").write_bytes(b"")
    assert rig.tune(1245620)["graphics"] == "done"
    (proc / "cmdline").write_bytes(b"reaper\0AppId=1245620\0")
    assert "Close the game" in rig.undo(1245620)["blocked"]


def test_changes_made_in_the_game_stay(rig):
    rig.change({"preset": "30"})
    rig.tune(1245620)
    f = rig.files[1245620]
    text = f.read_bytes().decode("utf-16").replace("<ShadowQuality>MEDIUM", "<ShadowQuality>HIGH")
    f.write_bytes(text.encode("utf-16"))
    assert rig.tune(1245620)["changed"] == 0
    assert values(rig, 1245620, "ShadowQuality") == ["HIGH"]
    rig.undo(1245620)
    assert values(rig, 1245620, "ShadowQuality", "SSAO") == ["HIGH", "MAX"]  # the player's change survives the undo


def test_unfamiliar_files_are_left_alone(rig):
    f = rig.files[1174180]
    for raw in (b"<graphics><other>1</other></graphics>", b"\xff\xfe\x00bad", b"", b"<a><b></a>"):
        f.write_bytes(raw)
        assert rig.tune(1174180, fresh=True)["graphics"] == "unrecognised"
        assert f.read_bytes() == raw
    # The right names with a different kind of value.
    f.write_bytes(fake.RDR2.replace("kSettingLevel_", "").encode())
    assert rig.tune(1174180, fresh=True)["graphics"] == "unrecognised"


def test_a_settings_file_outside_the_game_is_refused(rig):
    f = rig.files[1174180]
    secret = rig.tmp / "Documents/system.xml"
    secret.parent.mkdir()
    secret.write_bytes(fake.RDR2.encode())
    f.unlink()
    f.symlink_to(secret)
    assert rig.tune(1174180)["graphics"] in ("missing", "unrecognised")
    assert secret.read_bytes() == fake.RDR2.encode()


def test_turning_parts_off(rig):
    rig.change({"graphics": False, "tdp": False, "resolution": False})
    out = rig.tune(1245620)
    assert rig.files[1245620].read_bytes() == rig.before[1245620]
    assert out["job"] == {"perf": {"sig": "30:None", "fps": 30, "tdp": None, "values": None}}
    rig.change({"resolution": True})
    rig.change({"graphics": True})
    assert rig.tune(900001)["graphics"] == "done"


def test_steam_part_is_recorded_once_and_undone(rig):
    out = rig.tune(1245620)
    job = out["job"]
    old = {"profile": False, "values": {"steamos_tdp_limit": 15}}
    rig.record(1245620, "perf", job["perf"]["sig"], old)
    rig.record(1245620, "resolution", job["resolution"]["sig"], {"value": "Default", "internal": False})
    assert rig.tune(1245620)["job"] is None
    rig.set_choice(1245620, "60")
    job = rig.tune(1245620)["job"]
    assert job["perf"]["fps"] == 60 and job["resolution"]["value"] == "1280x800"
    rig.record(1245620, "perf", job["perf"]["sig"], {"profile": True, "values": {"steamos_tdp_limit": 24}})
    undo = rig.undo(1245620)["job"]["undo"]
    assert undo["perf"] == old and undo["resolution"]["value"] == "Default"
    rig.record(1245620, "resolution", "", None)
    assert rig.tune(1245620)["job"] == {"undo": {"perf": old}}  # still to do at the next start
    rig.record(1245620, "perf", "", None)
    assert rig.tune(1245620)["job"] is None


def test_undo_all_means_every_game_runs_as_normal(rig):
    rig.record(1245620, "perf", rig.tune(1245620)["job"]["perf"]["sig"], {"profile": False, "values": {}})
    rig.change({"auto": False})
    out = rig.undo(1245620, leave=False)
    assert out["choice"] == "recommended" and out["undo_pending"] and not out["active"]
    assert rig.files[1245620].read_bytes() == rig.before[1245620]
    assert "undo" in rig.tune(1245620)["job"] and rig.files[1245620].read_bytes() == rig.before[1245620]
    rig.change({"auto": True})
    assert rig.tune(1245620)["graphics"] == "done"


def test_other_power_tools_win(rig):
    (rig.tmp / "plugins/SimpleDeckyTDP").mkdir()
    (rig.tmp / "plugins/SimpleDeckyTDP/plugin.json").write_text('{"name": "SimpleDeckyTDP"}')
    assert rig.power_conflict() == "SimpleDeckyTDP"
    assert rig.tune(1245620)["job"]["perf"]["tdp"] is None


def report(**kw):
    return {"device": "Lenovo Legion Go", "frame_limit": 60, "tdp_limit": 22, "game_resolution": "1280x800",
            "target_framerate": "60+ FPS", "summary": "Good", "custom_launch_options": "", **kw}


def test_reports_for_this_model_decide(rig):
    rig.net["reply"] = fake.reports(report())
    out = rig.tune(1245620)["rec"]
    assert (out["preset"], out["tdp"], out["resolution"]) == ("60", 22, "1280x800")
    assert out["report"].startswith("https://github.com/DeckSettings/")
    rig.tune(1245620)
    assert rig.net["calls"] == [1245620]  # kept, not asked again
    rig.set_choice(1245620, "30")
    assert rig.tune(1245620)["rec"]["tdp"] == 24  # a 60 FPS report says nothing about 30


@pytest.mark.parametrize("bad", [
    {"device": "Steam Deck OLED"}, {"device": "Lenovo Legion Go S"}, {"device": "Lenovo Legion Go 2"},
    {"custom_launch_options": "~/lsfg %command%"}, {"summary": "60 with frame gen"}, {"frame_limit": None, "target_framerate": None},
])
def test_reports_that_dont_count(rig, bad):
    rig.net["reply"] = fake.reports(report(**bad))
    assert rig.tune(1245620)["rec"]["preset"] == "30"


def test_hostile_reports_cannot_reach_steam(rig):
    rig.net["reply"] = fake.reports(report(tdp_limit=95, game_resolution="99999x1; rm -rf /", custom_launch_options="rm -rf ~"))
    rec = rig.tune(1245620)["rec"]
    assert rec["tdp"] <= 30 and rec["resolution"] == "1280x800" and "rm -rf" not in str(rig.state.load())
    for junk in ({"reports": "x"}, {"reports": [None, 5, {"data": []}]}, {}):
        assert rep.pick(junk if junk.get("reports") != "x" else {"reports": []}, GO) == []


def test_real_reply_from_deck_verified():
    assert rep.pick(fake.real_reports(), GO) == []  # its one Legion Go report needs a frame generation mod
    z1e = devices.detect({"product_name": "83Q2", "cpu": "AMD Ryzen Z1 Extreme"})
    assert [(r["fps"], r["resolution"]) for r in rep.pick(fake.real_reports(), z1e)] == [(30, "1920x1200")]  # the LSFG one is left out


def test_offline_first_then_reports(rig):
    rig.net["reply"] = rep.Unavailable("offline")
    assert rig.tune(1245620)["rec"]["preset"] == "30"
    rig.tune(1174180)
    assert rig.net["calls"] == [1245620]  # one failure is enough for now
    rig.clock["t"] += 600
    rig.net["reply"] = fake.reports(report())
    assert rig.tune(1245620, online=False)["rec"]["preset"] == "30"
    assert rig.tune(1245620)["rec"]["preset"] == "60"
    assert values(rig, 1245620, "ShadowQuality") == ["LOW"]
    rig.undo(1245620)
    assert rig.files[1245620].read_bytes() == rig.before[1245620]


def test_not_a_legion_go(rig):
    rig.device = None
    assert rig.tune(1245620) == {"appid": 1245620, "job": None, "changed": 0}
    assert rig.overview()["device"] is None


def test_overview_lists_games_not_tools(rig):
    names = [g["name"] for g in rig.overview()["games"]]
    assert "Proton Experimental" not in names and len(names) == len(fake.GAMES) and names == sorted(names, key=str.casefold)


def test_a_failed_write_changes_nothing(rig, monkeypatch):
    def boom(*a):
        raise OSError("disk full")
    monkeypatch.setattr(engine, "atomic_write", boom)
    with pytest.raises(OSError):
        rig.tune(1245620)
    assert rig.files[1245620].read_bytes() == rig.before[1245620]
    monkeypatch.undo()
    assert rig.tune(1245620)["graphics"] == "done"


def synthetic(fmt: str, keys: dict) -> bytes:
    """A settings file holding every key a bundled game sets, each with another value of the same kind."""
    def other(v):
        return {"number": "7", "bool": "True" if v != "True" else "False"}.get(engine.kind(v), "Zzz")
    if fmt == "ini":
        sections: dict = {}
        for k, v in keys.items():
            section, name = engine.HANDLERS["ini"].KEY.match(k).groups()
            sections.setdefault(section, []).append(f"{name}={other(v)}")
        head = sections.pop("", [])
        return "\r\n".join(head + [ln for s, body in sections.items() for ln in (f"[{s}]", *body)] + [""]).encode()
    if fmt == "lsx":
        rows = "".join(f'<node id="ConfigEntry">\n<attribute id="MapKey" type="FixedString" value="{k}"/>\n'
                       f'<attribute id="Type" type="int32" value="0"/>\n<attribute id="Value" type="int32" value="{other(v)}"/>\n</node>\n'
                       for k, v in sorted(keys.items()))
        return f'<?xml version="1.0"?>\n<save><children>\n{rows}</children></save>\n'.encode()
    groups: dict = {}
    import json
    for k, v in keys.items():
        group, name, field = re_json.match(k).groups()
        value = {"number": 7, "bool": v != "true"}.get(engine.kind(v), "Zzz")
        groups.setdefault(group, {}).setdefault(name, {"name": name})[field] = value
    return json.dumps({"data": [{"group_name": g, "options": list(o.values())} for g, o in groups.items()]}, indent=4).encode()


import re  # noqa: E402

re_json = re.compile(r"/data\[group_name=([^\]]+)\]/options\[name=([^\]]+)\]/(\w+)")


@pytest.mark.parametrize("appid", [1086940, 1091500, 1627720, 2096610, 990080])
def test_the_other_bundled_games(rig, appid):
    doc = rig.games[appid]
    lib = rig.tmp / ".local/share/Steam/steamapps"
    (lib / "common/Game").mkdir()
    (lib / f"appmanifest_{appid}.acf").write_text(
        f'"AppState"\n{{\n\t"appid"\t"{appid}"\n\t"name"\t"{doc["name"]}"\n\t"installdir"\t"Game"\n\t"SizeOnDisk"\t"1"\n}}\n')
    (spec,) = doc["files"]
    path = Path(spec["path"].replace("{prefix}", str(lib / f"compatdata/{appid}/pfx")).replace("{install_dir}", str(lib / "common/Game"))
                .replace("{xdg_data}", str(rig.tmp / ".local/share")))
    path.parent.mkdir(parents=True)
    raw = synthetic(spec["format"], {k: v for k, v in {**spec["presets"]["60"], **spec["presets"]["30"]}.items() if v is not None})
    path.write_bytes(raw)
    for preset in ("30", "60"):
        rig.set_choice(appid, preset)
        out = rig.tune(appid)
        assert out["graphics"] == "done" and out["changed"] > 0, out
        got = {k: engine._current(spec["format"], path.read_bytes(), k)[1] for k in spec["presets"][preset]}
        assert all(engine.same(got[k], v) for k, v in spec["presets"][preset].items())
    rig.undo(appid)
    assert lines(path.read_bytes()) == lines(raw)


# Charger and TV

def at(rig, situation, tv=None):
    rig.sensors.now = {"id": situation, "tv": tv}


def test_presets_for_charger_and_tv(rig):
    def presets():
        out = []
        for where in devices.SITUATIONS:
            at(rig, where, (3840, 2160) if where == "tv" else None)
            out.append(rig.tune(1245620)["rec"]["preset"])
        return out
    rig.change({"preset": "30"})
    assert presets() == ["30", "30", "30"]
    rig.change({"charger": "60"})
    assert presets() == ["30", "60", "60"]
    rig.change({"tv": "30"})
    assert presets() == ["30", "60", "30"]
    rig.set_choice(1245620, "60")  # a game's own preset counts everywhere
    assert presets() == ["60", "60", "60"]
    with pytest.raises(ValueError):
        rig.change({"charger": "off"})


def test_power_and_resolution_follow_the_situation(rig):
    rig.change({"preset": "30"})
    got = {}
    for where, tv in (("battery", None), ("charger", None), ("tv", (3840, 2160)), ("tv", (1280, 720)), ("tv", (1920, 1200)), ("tv", (0, 0))):
        at(rig, where, tv)
        r = rig.tune(1245620)["rec"]
        got[where, tv] = (r["tdp"], r["resolution"])
    assert got == {("battery", None): (24, "1920x1200"), ("charger", None): (30, "1920x1200"), ("tv", (3840, 2160)): (30, "1920x1080"),
                   ("tv", (1280, 720)): (30, "1280x720"), ("tv", (1920, 1200)): (30, "1920x1200"), ("tv", (0, 0)): (30, "1920x1080")}


def test_a_light_game_goes_back_to_its_own_resolution_after_a_change(rig):
    rig.record(413150, "resolution", "1920x1080", {"value": "Default", "internal": False})
    assert rig.tune(413150)["job"]["resolution"] == {"sig": "Default", "value": "Default"}


@pytest.mark.parametrize("appid", sorted(a for a, g in fake.GAMES.items() if g[3]))
def test_each_preset_keeps_the_players_own_changes(rig, appid):
    """Battery at 30, charger at 60. A change made on battery is there again next time on battery, not on
    the charger, and undo still gives the very first values."""
    rig.change({"preset": "30", "charger": "60"})
    rig.tune(appid)
    f = rig.files[appid]
    st = rig.state.load()["games"][str(appid)]["graphics"]["files"][str(f)]
    key, was = next((k, v["new"]) for k, v in st["keys"].items() if v["new"] is not None and engine.kind(v["new"]) == "number"
                    or v["new"] in ("HIGH", "kSettingLevel_Medium"))
    mine = "LOW" if was == "HIGH" else "kSettingLevel_High" if was.startswith("k") else str(int(float(was)) + 1)
    f.write_bytes(engine.HANDLERS[st["format"]].set_values(f.read_bytes(), {key: mine}))
    after_30 = f.read_bytes()
    at(rig, "charger")
    rig.tune(appid)
    assert engine._current(st["format"], f.read_bytes(), key)[1] != mine
    at(rig, "battery")
    rig.tune(appid)
    assert lines(f.read_bytes()) == lines(after_30)
    at(rig, "charger")
    rig.tune(appid)
    rig.undo(appid)
    assert is_original(rig, appid)


def test_a_moved_power_slider_comes_back_with_its_preset(rig):
    rig.change({"charger": "60"})
    names = ("gamescope_app_target_framerate", "steamos_tdp_limit")
    first = rig.tune(1245620)["job"]["perf"]
    rig.record(1245620, "perf", first["sig"], {"profile": False, "values": {}}, "", dict(zip(names, (30, 24))), None)
    at(rig, "charger")
    second = rig.tune(1245620)["job"]["perf"]
    assert second["values"] is None
    # The player had raised the power to 28 meanwhile.
    rig.record(1245620, "perf", second["sig"], {"profile": True, "values": {}}, "", dict(zip(names, (60, 30))), dict(zip(names, (30, 28))))
    at(rig, "battery")
    third = rig.tune(1245620)["job"]["perf"]
    assert third["values"] == dict(zip(names, (30, 28)))
    assert rig.tune(1245620, fresh=True)["job"]["perf"]["values"] is None  # "Set up this game now" starts over


# The FPS check

def play(rig, appid, fps, load=0.9, samples=check.ENOUGH, limit=None):
    """A session. Returns what the player was told."""
    out = rig.tune(appid)
    if out["job"] and "perf" in out["job"]:
        rig.record(appid, "perf", out["job"]["perf"]["sig"], {"profile": False, "values": {}}, "",
                   {"gamescope_app_target_framerate": out["rec"]["fps"]}, None)
    rig.begin(appid)
    told = [rig.sample(appid, limit, fps, load) for _ in range(samples)]
    return [t for t in told if t]


def preset(rig, appid):
    rig.tune(appid)
    r = rig.state.load()["games"][str(appid)]["recs"][rig.sensors.now["id"]]
    return r["preset"], r["weight"]


def test_a_game_that_misses_60_goes_to_30_and_stays(rig):
    assert preset(rig, 377160) == ("60", "medium")
    told = play(rig, 377160, 44)
    assert told == ["It almost never reached 60 FPS, so it runs at a steadier 30 from the next start."]
    assert preset(rig, 377160) == ("30", "medium")
    assert play(rig, 377160, 30, load=0.3) == []  # room to spare, but 60 was tried already
    assert preset(rig, 377160) == ("30", "medium")
    assert not rig.wants_check(377160)


def test_a_game_with_room_tries_60_once(rig):
    assert preset(rig, 1245620) == ("30", "heavy")
    assert "tries 60" in play(rig, 1245620, 30, load=0.35)[0]
    assert preset(rig, 1245620) == ("60", "heavy")
    assert values(rig, 1245620, "ShadowQuality") == ["LOW"]
    assert "steadier 30" in play(rig, 1245620, 50)[0]
    assert preset(rig, 1245620) == ("30", "heavy")
    assert play(rig, 1245620, 30, load=0.35) == []


def test_a_game_that_misses_30_gets_less_to_draw(rig):
    assert "lighter settings" in play(rig, 1245620, 24)[0]
    assert preset(rig, 1245620) == ("30", "extreme")
    assert rig.tune(1245620)["rec"]["resolution"] == "1280x800"
    assert "as light as it gets" in play(rig, 1245620, 24)[0]  # nothing left to lower
    assert preset(rig, 1245620) == ("30", "extreme")


def test_nothing_changes_without_enough_play_or_a_clear_answer(rig):
    assert play(rig, 377160, 40, samples=check.SOON - 1) == []
    assert preset(rig, 377160) == ("60", "medium")
    assert play(rig, 1245620, 30, load=None) == []  # load unknown: never moves up
    assert preset(rig, 1245620) == ("30", "heavy")


def test_a_picked_preset_is_only_advised_on(rig):
    rig.set_choice(377160, "60")
    assert play(rig, 377160, 40) == ["It almost never reached 60 FPS. The 30 FPS preset would be steadier, or set Balance to Smoother."]
    assert preset(rig, 377160)[0] == "60"


def test_only_measures_what_was_recommended(rig):
    assert play(rig, 377160, 40, limit=40) == []  # the player set 40 in Steam
    assert play(rig, 900003, 20) == []  # never started: its graphics are still to come
    rig.change({"check": False})
    assert play(rig, 377160, 40) == []
    rig.change({"check": True})
    rig.tune(377160)
    rig.begin(377160)
    rig.change({"charger": "30"})
    at(rig, "charger")  # started on 60's graphics: running at 30 now proves nothing about either
    rig.tune(377160, running=True)
    assert not rig.wants_check(377160)


def test_battery_and_charger_are_judged_apart(rig):
    play(rig, 377160, 44)
    at(rig, "charger")
    assert preset(rig, 377160) == ("60", "medium")
    at(rig, "battery")
    assert preset(rig, 377160) == ("30", "medium")


def test_measured_line_and_starting_over(rig):
    play(rig, 377160, 58, samples=120)
    assert rig.view(rig.installed()[377160], rig.settings.load(), rig.state.load()["games"]["377160"], rig.sensors.now)["measured"] == \
        "Measured: 58 FPS on average, reached 60 for 100% of 10 min, still checking."
    play(rig, 377160, 40, samples=400)
    assert preset(rig, 377160)[0] == "30"
    assert rig.tune(377160, fresh=True)["rec"]["preset"] == "60"


def test_state_from_version_0_1_carries_over(rig):
    before = rig.tune(1245620)
    state = rig.state.load()
    entry = state["games"]["1245620"]
    entry["rec"] = {**entry.pop("recs")["battery"]}
    entry["graphics"].pop("status")
    entry["perf"] = {"sig": "30:24", "old": {"profile": False, "values": {}}, "note": ""}
    entry["resolution"] = {"sig": "1920x1200", "old": {"value": "Default", "internal": False}, "note": ""}
    rig.state.save(state)
    rig.settings.path.write_text('{"auto": true, "preset": "recommended", "games": {}, "reports": true, '
                                 '"use": {"graphics": true, "fps": true, "tdp": true, "resolution": true}}')
    rig._opt_in()
    rig.keep_leftover()
    now = rig.tune(1245620)
    assert now["changed"] == 0 and now["job"] is None and now["rec"] == before["rec"]
    rig.undo(1245620)
    assert is_original(rig, 1245620)


# Reading the device

def sysfs(root, *, ac=None, battery="Discharging", screens=(), gpu=None):
    def put(rel, text):
        f = root / rel
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_text(text + "\n")
    if ac is not None:
        put("class/power_supply/ACAD/type", "Mains")
        put("class/power_supply/ACAD/online", str(ac))
    put("class/power_supply/BAT0/type", "Battery")
    put("class/power_supply/BAT0/status", battery)
    put("class/power_supply/controller/type", "Battery")
    put("class/power_supply/controller/scope", "Device")
    put("class/power_supply/controller/status", "Charging")
    for name, status, enabled, modes in screens:
        put(f"class/drm/card0-{name}/status", status)
        put(f"class/drm/card0-{name}/enabled", enabled)
        put(f"class/drm/card0-{name}/modes", modes)
    if gpu:
        busy, mhz = gpu
        put("class/drm/card0/device/gpu_busy_percent", str(busy))
        put("class/drm/card0/device/pp_dpm_sclk", "0: 800Mhz\n1: 1100Mhz *\n2: 2700Mhz")
        put("class/drm/card0/device/hwmon/hwmon3/freq1_input", str(mhz * 1000000))
    return root


def test_charger(tmp_path):
    assert sensors.plugged(sysfs(tmp_path / "a", ac=1, battery="Not charging")) is True
    assert sensors.plugged(sysfs(tmp_path / "b", ac=0)) is False
    assert sensors.plugged(sysfs(tmp_path / "c", battery="Charging")) is True
    assert sensors.plugged(sysfs(tmp_path / "d")) is False
    assert sensors.plugged(tmp_path / "nothing") is None


BUILT_IN = ("eDP-1", "connected", "enabled", "1600x2560")


def test_tv(tmp_path):
    hdmi = ("HDMI-A-1", "connected", "enabled", "3840x2160\n1920x1080")
    off = ("eDP-1", "connected", "disabled", "1600x2560")
    assert sensors.tv(None, sysfs(tmp_path / "a", screens=[BUILT_IN, ("HDMI-A-1", "disconnected", "disabled", "")])) is None
    docked = sysfs(tmp_path / "b", screens=[off, hdmi])
    assert sensors.tv(None, docked) == (3840, 2160)
    assert sensors.tv({"name": "HDMI-A-1", "make": "SAM", "model": "TV"}, docked) == (3840, 2160)
    assert sensors.tv({"name": "eDP-1", "make": "LEN", "model": ""}, docked) is None  # plugged in but not in use
    # Its own screen, whatever Steam or the connector call it.
    assert sensors.tv({"name": "DP-1", "make": "LEN", "model": "Go Display"}, tmp_path) is None
    assert sensors.tv(None, sysfs(tmp_path / "c", screens=[("DP-1", "connected", "enabled", "1600x2560")])) is None
    assert sensors.tv({"name": "DP-2", "make": "X", "model": "Y"}, tmp_path) == (0, 0)
    assert sensors.tv(None, tmp_path / "nothing") is None


def test_graphics_load_counts_the_clock(tmp_path):
    assert sensors.gpu_load(sysfs(tmp_path / "a", gpu=(90, 2700))) == pytest.approx(0.9)
    assert sensors.gpu_load(sysfs(tmp_path / "b", gpu=(90, 900))) == pytest.approx(0.3)
    assert sensors.gpu_load(sysfs(tmp_path / "c")) is None


@pytest.fixture
def gamescope(tmp_path):
    pytest.importorskip("pywayland")
    import subprocess
    (tmp_path / "1000").mkdir()
    procs = []

    def start(*args):
        p = subprocess.Popen([sys.executable, str(ROOT / "tests/gamescope_server.py"), str(tmp_path / "1000"), *map(str, args)],
                             stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True)
        procs.append(p)
        assert p.stdout.readline().strip() == "ready"
        return sensors.Sensors(sysfs(tmp_path / "sys", ac=1, screens=[BUILT_IN, ("HDMI-A-1", "connected", "disabled", "1920x1080")],
                                     gpu=(50, 2700)), tmp_path)
    yield start
    for p in procs:
        p.kill()
        p.wait()


@pytest.mark.parametrize("fps", [30, 47, 60, 144])
def test_real_frame_rate_through_the_real_protocol(gamescope, fps):
    s = gamescope(1245620, fps)
    got, load = s.measure(1245620, 1.0)
    assert got == pytest.approx(fps, rel=0.02) and load == pytest.approx(0.5)
    assert s.measure(99, 0.3) == (None, None)  # another game, or one that's paused
    assert s.situation() == {"id": "charger", "tv": None}


def test_gamescope_on_a_tv(gamescope):
    assert gamescope(1245620, 60, "HDMI-A-1", "TV").situation() == {"id": "tv", "tv": (1920, 1080)}


def test_no_gamescope(tmp_path):
    (tmp_path / "1000").mkdir()
    (tmp_path / "1000/gamescope-0").write_text("not a socket")
    s = sensors.Sensors(tmp_path / "nothing", tmp_path)
    assert s.measure(1, 0.1) == (None, None) and s.situation() == {"id": "battery", "tv": None}
    import socket
    with socket.socket(socket.AF_UNIX) as dead:
        dead.bind(str(tmp_path / "1000/gamescope-1"))
    assert s.measure(1, 0.1) == (None, None)


def test_close_calls_say_how_close():
    c = check.new("60", "medium", 60)
    for i in range(check.ENOUGH):
        check.add(c, 60 if i % 10 < 7 else 48, None)
    assert check.decide(c, False) == "down" and check.missed(c) == "reached 60 FPS only 70% of the time"


# Version 0.3

def test_fromsoftware_games(rig):
    rig.change({"preset": "60"})
    rig.tune(814380)
    assert values(rig, 814380, "ShadowQuality", "TextureQuality", "Antialiasing", "LodQuality", "QualitySetting") == \
        ["MEDIUM", "HIGH", "ON", "HIGH", "CUSTOM"]
    assert rig.tune(2622380)["graphics"] == "missing"  # known kind, not started yet
    words_ = {"DISABLE", "LOW", "MEDIUM", "HIGH", "MAX"}
    limits = {"ReflectionQuality": {"LOW", "HIGH", "MAX"}, "WaterSurfaceQuality": {"LOW", "HIGH"}, "ShadeQuality": {"LOW", "MEDIUM", "HIGH"},
              "GrassQuality": {"MEDIUM", "HIGH", "MAX"}, "SSAO": {"DISABLE", "MEDIUM", "HIGH", "MAX"}}
    for w in devices.WEIGHTS:
        for levels in fromsoft.LEVELS[w].values():
            assert all(v in limits.get(k, words_ - ({"DISABLE"} if k != "DepthOfField" else set())) for k, v in levels.items())


def test_balance(rig):
    def got(b):
        rig.set_balance(900002, b)
        r = rig.tune(900002)["rec"]
        return r["fps"], r["tdp"], r["resolution"], *values(rig, 900002, "[ScalabilityGroups]sg.ShadowQuality", "[ScalabilityGroups]sg.TextureQuality")
    normal, smoother, sharper = got(0), got(-1), got(1)
    assert normal == (60, 25, "1920x1200", "1", "2")
    assert smoother == (60, 30, "1280x800", "0", "1")
    assert sharper == (60, 25, "1920x1200", "2", "3")  # more to draw, never with less power
    assert got(0) == normal
    rig.undo(900002)
    assert rig.files[900002].read_bytes() == rig.before[900002]
    with pytest.raises(ValueError):
        rig.set_balance(900002, 5)


def test_balance_on_a_game_with_two_sets_of_graphics(rig):
    rig.change({"preset": "30"})
    seen = {}
    for b in (-1, 0, 1):
        rig.set_balance(1245620, b)
        assert rig.tune(1245620)["rec"]["fps"] == 30
        seen[b] = values(rig, 1245620, "ShadowQuality")[0]
    assert seen == {-1: "LOW", 0: "MEDIUM", 1: "MEDIUM"}
    assert "already as sharp" in rig.tune(1245620)["balance_note"]  # 30 has the higher set already
    rig.set_balance(1245620, -1)
    assert rig.tune(1245620)["balance_note"] == ""
    rig.change({"preset": "60"})
    rig.set_balance(1245620, 1)
    rig.tune(1245620)
    assert values(rig, 1245620, "ShadowQuality") == ["MEDIUM"]


def test_the_fps_check_lowers_graphics_too(rig):
    play(rig, 1245620, 24)
    rig.tune(1245620)
    assert values(rig, 1245620, "ShadowQuality") == ["LOW"]


def test_balance_measures_again(rig):
    play(rig, 377160, 44)
    assert preset(rig, 377160) == ("30", "medium")
    rig.set_balance(377160, -1)
    assert preset(rig, 377160) == ("60", "heavy")
    rig.tune(377160)
    rig.begin(377160)
    assert rig.wants_check(377160)


def test_todo_is_empty_once_everything_is_set_up(rig):
    def finish(ids):
        for a in ids:
            job = rig.tune(a)["job"] or {}
            if "resolution" in job:
                rig.record(a, "resolution", job["resolution"]["sig"], {"value": "Default", "internal": False})
    assert set(rig.todo()) == set(fake.GAMES)
    finish(rig.todo())
    waiting = {900003, 2622380}  # until they've been started once
    assert set(rig.todo()) == waiting
    rig.change({"preset": "30"})
    assert set(rig.todo()) >= set(rig.files)
    finish(rig.todo())
    assert set(rig.todo()) == waiting
    at(rig, "tv", (1920, 1080))
    assert {1245620, 377160} <= set(rig.todo())
    at(rig, "battery")
    rig.set_choice(900003, "off")
    assert set(rig.todo()) == {2622380}


def test_setting_up_by_hand_after_putting_everything_back(rig):
    rig.tune(1245620)
    rig.change({"auto": False})
    rig.undo(1245620, leave=False)
    assert rig.todo() == []
    rig.turn_on([1245620])
    assert rig.todo() == [1245620] and rig.tune(1245620)["graphics"] == "done"


# Version 0.4: nothing without being asked

def untouched(rig):
    return all(f.read_bytes() == rig.before[a] for a, f in rig.files.items())


def test_a_new_install_leaves_every_game_alone(rig, tmp_path_factory):
    home = tmp_path_factory.mktemp("new")
    files = fake.build(home)
    t = Tuner(home, JsonStore(home / "set.json", DEFAULT_SETTINGS), JsonStore(home / "st.json", {"games": {}}), rig.reports, GO,
              None, home / "proc", FakeSensors())
    assert t.settings.load()["auto"] is False and t.todo() == []
    for a in fake.GAMES:
        for running in (False, True):
            out = t.tune(a, running=running)
            assert not out["active"] and out["job"] is None and out["changed"] == 0
        t.begin(a)
        assert not t.wants_check(a)
    # Trying out presets only changes the suggestion.
    t.change({"preset": "60", "charger": "30"})
    t.set_choice(1245620, "60")
    t.set_balance(1245620, -1)
    assert t.tune(1245620)["rec"]["fps"] == 60
    assert all(f.read_bytes() == fake.GAMES[a][4] for a, f in files.items())
    assert t.state.load()["games"] == {} and rig.net["calls"] == []  # and nothing was looked up online


def test_the_button_sets_up_one_game(rig):
    rig.change({"auto": False})
    rig.turn_on([1245620])
    assert rig.todo() == [1245620]
    out = rig.tune(1245620)
    assert out["active"] and out["graphics"] == "done" and out["job"]["perf"]
    assert all(f.read_bytes() == rig.before[a] for a, f in rig.files.items() if a != 1245620)
    out = rig.undo(1245620)
    assert not out["active"] and untouched(rig) and out["choice"] == "recommended"
    assert rig.tune(1245620)["changed"] == 0 and untouched(rig)


def test_the_button_for_all_games(rig):
    rig.change({"auto": False})
    rig.turn_on(None)
    assert set(rig.todo()) == set(fake.GAMES)
    lib = rig.tmp / ".local/share/Steam/steamapps"
    (lib / "appmanifest_4000000.acf").write_text('"AppState"\n{\n\t"appid"\t"4000000"\n\t"name"\t"New"\n\t"installdir"\t"N"\n}\n')
    assert not rig.tune(4000000)["active"]  # installed later: runs as normal


def test_switching_automatic_setup_off_keeps_what_it_did(rig):
    rig.tune(1245620)
    rig.undo(1174180)
    rig.change({"auto": False})
    assert rig.settings.load()["on"] == [1245620] and rig.tune(1245620)["active"]
    assert not rig.tune(1174180)["active"] and rig.tune(1174180)["choice"] == "recommended"


def test_coming_from_a_version_that_set_games_up_unasked(rig):
    for a in (1245620, 1174180, 377160):
        rig.tune(a)
    old = {**rig.settings.load(), "auto": True, "games": {"377160": "30", "271590": "off"}}
    del old["on"]
    rig.settings.save(old)
    rig._opt_in()
    s = rig.settings.load()
    assert s["auto"] is False and s["on"] == [377160] and s["games"] == {"377160": "30"}  # that one was chosen by hand
    now = {a: f.read_bytes() for a, f in rig.files.items()}
    o = rig.overview()
    assert o["leftover"] == 2 and rig.todo() == [377160]
    assert rig.tune(1245620)["job"] is None and now == {a: f.read_bytes() for a, f in rig.files.items()}
    rig.undo(1245620, leave=False)
    assert is_original(rig, 1245620) and rig.overview()["leftover"] == 1
    rig.keep_leftover()
    assert rig.overview()["leftover"] == 0 and rig.tune(1174180)["active"]
    rig._opt_in()
    assert rig.settings.load()["on"] == [377160, 1174180]  # only once


def test_a_big_library_is_quick(rig):
    import time
    lib = rig.tmp / ".local/share/Steam/steamapps"
    for i in range(300):
        (lib / f"appmanifest_{3000000 + i}.acf").write_text(
            f'"AppState"\n{{\n\t"appid"\t"{3000000 + i}"\n\t"name"\t"Game {i}"\n\t"installdir"\t"G{i}"\n\t"SizeOnDisk"\t"{i % 80 << 30}"\n}}\n')
    for a in rig.installed():
        job = rig.tune(a)["job"] or {}
        if "resolution" in job:
            rig.record(a, "resolution", job["resolution"]["sig"], {"value": "Default", "internal": False})
    start = time.monotonic()
    assert set(rig.todo()) == {900003, 2622380}
    assert time.monotonic() - start < 1
    assert rig.tune(3000299)["name"] == "Game 299"
    (lib / "appmanifest_4000000.acf").write_text('"AppState"\n{\n\t"appid"\t"4000000"\n\t"name"\t"New"\n\t"installdir"\t"N"\n}\n')
    assert rig.tune(4000000)["name"] == "New"  # installed a moment ago: not hidden by the kept list


def test_list_of_changes_reads_well(rig):
    rig.change({"preset": "60"})
    out = {}
    for a in (1174180, 900001, 377160, 814380):
        rig.tune(a)
        out[a] = {d["what"]: (d["old"], d["new"]) for d in rig.details(a)}
    assert out[1174180]["Shadow Quality"] == ("High", "Low")
    assert out[900001]["Shadow Quality"] == ("Epic", "Low")
    assert out[377160]["Sun Shadow Distance"] == ("20000", "3000")
    assert out[814380]["SSAO"] == ("Max", "Medium") or out[814380]["SSAO"] == ("MAX", "Medium")
    assert rig.details(413150) == []
    assert words.name("/data[group_name=/graphics/advanced]/options[name=ContactShadows]/value") == "Contact Shadows"
    assert words.name("[Display]iSize W") == "Width"
    assert words.value("x", "true") == "On" and words.value("x", None) == "Default"


# ---- updates ----

@pytest.fixture
def up(tmp_path):
    web = {"tag": "v0.6.0", "zip": fake.update_zip("0.6.0"), "asset": {}, "release": {}, "error": None, "asked": []}
    clock = {"t": 1e9}

    def fetch(url, limit, timeout=0):
        web["asked"].append(url)
        if web["error"]:
            raise web["error"]
        if url != updates.LATEST:
            return web["zip"]
        asset = {"name": updates.ASSET, "browser_download_url": updates.DOWNLOADS + "v0.6.0/" + updates.ASSET,
                 "digest": "sha256:" + hashlib.sha256(web["zip"]).hexdigest(), **web["asset"]}
        return json.dumps({"tag_name": web["tag"], "assets": [asset], **web["release"]}).encode()

    u = updates.Updates(JsonStore(tmp_path / "u.json", {}), tmp_path / "update", tmp_path / "versions", "0.5.0", fetch, lambda: clock["t"])
    u.web, u.clock = web, clock
    return u


def test_update_found_and_downloaded(up):
    info = up.check()
    assert (info["newer"], info["latest"], info["offered"], info["error"]) == (True, "0.6.0", False, "")
    out = up.prepare()
    assert Path(out["path"]).read_bytes() == up.web["zip"]
    assert out["sha256"] == hashlib.sha256(up.web["zip"]).hexdigest() and out["version"] == "0.6.0"
    up.offered()
    assert up.info()["offered"]
    # The next start clears the download, and once updated there's nothing newer.
    after = updates.Updates(up.cache, up.folder, up.copies, "0.6.0", up.fetch, up.now)
    assert not up.folder.exists() and not after.info()["newer"]
    # A later version is offered again.
    up.web.update(tag="v0.7.0", zip=fake.update_zip("0.7.0"))
    info = up.check(True)
    assert info["newer"] and not info["offered"]


@pytest.mark.parametrize("tag, newer", [("v0.5.0", False), ("v0.4.9", False), ("v0.10.0", True), ("v1.0.0", True), ("nightly", False)])
def test_which_version_is_newer(up, tag, newer):
    up.web["tag"] = tag
    assert up.check()["newer"] is newer


def test_github_is_asked_every_six_hours_or_by_the_button(up):
    up.check(), up.check()
    assert len(up.web["asked"]) == 1
    up.check(True)
    assert len(up.web["asked"]) == 2
    up.clock["t"] += 7 * 3600
    up.check()
    assert len(up.web["asked"]) == 3


def test_a_release_whose_file_is_not_there_yet(up):
    up.web["release"] = {"assets": []}
    info = up.check()
    assert not info["newer"] and info["soon"]
    with pytest.raises(updates.UpdateError):
        up.prepare()
    up.web["release"] = {}
    assert up.check()["newer"]  # asked again without waiting six hours


@pytest.mark.parametrize("asset, release", [
    ({"browser_download_url": "https://example.com/legion-auto-settings.zip"}, {}),
    ({"browser_download_url": "https://github.com/someone/else/releases/download/v0.6.0/legion-auto-settings.zip"}, {}),
    ({"digest": None}, {}), ({"digest": "md5:1"}, {}), ({"name": "other.zip"}, {}),
    ({}, {"draft": True}), ({}, {"prerelease": True}),
])
def test_only_this_repos_own_finished_releases(up, asset, release):
    up.web["asset"], up.web["release"] = asset, release
    assert not up.check()["newer"]


def test_no_connection_keeps_what_was_known(up):
    up.check()
    up.web["error"] = updates.UpdateError("Couldn't reach GitHub.")
    info = up.check(True)
    assert info["newer"] and info["error"] == "Couldn't reach GitHub."
    for junk in (b"<html>", b"[]"):
        up.web["error"], up.fetch = None, lambda *a, junk=junk: junk
        assert "unexpected" in up.check(True)["error"]


def test_a_changed_download_is_refused(up):
    up.check()
    up.web["zip"] = fake.update_zip("0.6.0", extra=[("legion-auto-settings/more.py", 0o644)])
    with pytest.raises(updates.UpdateError, match="damaged"):
        up.prepare()
    assert not up.folder.exists()


@pytest.mark.parametrize("raw, message", [
    (b"not a zip", "damaged"),
    (fake.update_zip("0.6.0")[:-40], "damaged"),
    (fake.update_zip("0.6.0", leave_out=["main.py"]), "damaged"),
    (fake.update_zip("0.6.0", folder="OtherPlugin"), "damaged"),
    (fake.update_zip("0.6.0", extra=[("legion-auto-settings/../../x", 0o644)]), "damaged"),
    (fake.update_zip("0.6.0", extra=[("/etc/x", 0o644)]), "damaged"),
    (fake.update_zip("0.6.0", extra=[("legion-auto-settings/link", 0o120777)]), "damaged"),
    (fake.update_zip("0.4.0"), "isn't the version"),
    (fake.update_zip("0.6.0", name="Something Else"), "isn't the version"),
    (fake.update_zip("0.6.0", flags=["root"]), "more access"),
])
def test_a_wrong_file_never_reaches_decky(up, raw, message):
    up.web["zip"] = raw
    up.check()
    with pytest.raises(updates.UpdateError, match=message):
        up.prepare()
    assert not up.folder.exists()


@pytest.mark.parametrize("url, ok", [
    ("https://release-assets.githubusercontent.com/x", True), ("https://github.com/x", True), ("http://github.com/x", False),
    ("https://github.com.example.org/x", False), ("https://notgithubusercontent.com/x", False), ("file:///etc/passwd", False)])
def test_downloads_stay_on_github(url, ok):
    assert updates._allowed(url) is ok


def test_the_packaged_plugin_passes_its_own_check():
    """The next version has to be installable by this one."""
    zipped = ROOT / "out" / updates.ASSET
    if not zipped.exists():
        pytest.skip("run scripts/package.sh first")
    updates.verify(zipped.read_bytes(), json.loads((ROOT / "package.json").read_text())["version"])


def installed(folder, version):
    """A plugin folder with this version in it."""
    with zipfile.ZipFile(io.BytesIO(fake.update_zip(version))) as z:
        z.extractall(folder / version)
    return folder / version / "legion-auto-settings"


def test_going_back(up, tmp_path):
    def start(version):
        u = updates.Updates(up.cache, up.folder, up.copies, version, up.fetch, up.now)
        u.keep(installed(tmp_path, version))
        return u

    first = start("0.5.0")
    assert first.info()["previous"] == ""
    with pytest.raises(updates.UpdateError):
        first.prepare_previous()
    first.check(), first.offered()

    second = start("0.6.0")
    out = second.prepare_previous()
    assert out["version"] == "0.5.0" and out["sha256"] == hashlib.sha256(Path(out["path"]).read_bytes()).hexdigest()
    updates.verify(Path(out["path"]).read_bytes(), "0.5.0")
    second.offered()

    back = start("0.5.0")
    info = back.info()
    assert info["newer"] and info["offered"] and info["previous"] == ""  # there to press, but not brought up by itself
    up.web.update(tag="v0.6.1", zip=fake.update_zip("0.6.1"))
    assert not back.check(True)["offered"]  # a later version is

    for v in ("0.6.1", "0.7.0", "0.10.0"):
        last = start(v)
    assert sorted(f.stem for f in up.copies.iterdir()) == ["0.10.0", "0.6.1", "0.7.0"]
    assert last.previous() == "0.7.0"


def test_a_damaged_copy_is_not_installed(up):
    up.copies.mkdir()
    (up.copies / "0.4.0.zip").write_bytes(b"half a file")
    assert up.previous() == "0.4.0"
    with pytest.raises(updates.UpdateError, match="damaged"):
        up.prepare_previous()


def test_the_kept_copy_is_the_packaged_plugin():
    zipped = ROOT / "out" / updates.ASSET
    if not zipped.exists():
        pytest.skip("run scripts/package.sh first")
    raw = updates.pack(ROOT)
    assert raw == updates.pack(ROOT)
    read = lambda data: {n: z.read(n) for z in [zipfile.ZipFile(io.BytesIO(data))] for n in z.namelist() if not n.endswith("/")}
    assert read(raw) == read(zipped.read_bytes())


def test_automatic_updates_can_be_switched_off(rig):
    assert rig.settings.load()["updates"] is True
    rig.change({"updates": False})
    assert rig.settings.load()["updates"] is False
