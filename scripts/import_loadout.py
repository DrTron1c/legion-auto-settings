"""Developer tool: builds data/games/*.json from Loadout's tested per-game data, remapped to 30/60.

    python3 scripts/import_loadout.py <loadout checkout>

Loadout's values were tested on a ROG Xbox Ally at 15 W. The Legion Go's Z1 Extreme has more GPU
and up to 30 W, so its lighter profiles are used for 60 FPS and its heavier ones for 30 at a higher
resolution. OVERRIDES raise a few levels further; every value is one the game itself offers.
"""
import json
import sys
from pathlib import Path

SRC = Path(sys.argv[1]) / "py_modules/loadout/data/games"
OUT = Path(__file__).resolve().parent.parent / "py_modules/legionauto/data/games"

#        appid     weight    30         60             note
MAP = {
    1086940: ("heavy", "quality", "quality", "Act 3 is limited by the processor and can drop below 60."),
    1091500: ("heavy", "quality", "performance", "60 can dip in the busiest parts of the city."),
    1245620: ("heavy", "quality", "quality", "The game never runs above 60, and dips below it in open areas."),
    1627720: ("medium", "quality", "balanced", ""),
    2096610: ("heavy", "quality", "balanced", "Ray tracing and antialiasing are kept in a file this can't change: turn ray tracing off in the game."),
    292030: ("heavy", "quality", "balanced", ""),
    489830: ("medium", "quality", "balanced", ""),
    990080: ("extreme", "quality", "performance", "The upscaler and ray tracing are kept in the save: set FSR and turn ray tracing off in the game."),
}
CP = "/data[group_name=/graphics/presets]/options[name=TextureQuality]/"
sg = lambda **kw: {f"[ScalabilityGroups]sg.{k}Quality": str(v) for k, v in kw.items()}
OVERRIDES = {
    # Lower numbers are higher levels here: 1 is High textures, Medium models and shadows.
    (1086940, "30"): {"TextureDetail": "1", "ModelDetail": "1", "ShadowQuality": "1", "TerrainTextureDetail": "2",
                      "CloudsQuality": "2"},
    (1245620, "30"): {"SSAO": "MEDIUM", "ShadowQuality": "MEDIUM", "LightingQuality": "HIGH", "ShadeQuality": "MEDIUM",
                      "GIDataQuality": "MEDIUM", "GrassQuality": "HIGH"},
    (1091500, "60"): {CP + "value": "Medium", CP + "index": "1"},
    (1627720, "30"): sg(ViewDistance=2, PostProcess=2, Shading=2, Texture=2, Effects=2, Foliage=2, AntiAliasing=2),
    (1627720, "60"): sg(Texture=2),
}
# Files whose format has separate width and height keys.
RESOLUTION = {489830: {"w": "[Display]iSize W", "h": "[Display]iSize H"}}

for appid, (weight, p30, p60, note) in MAP.items():
    doc = json.loads((SRC / f"{appid}.json").read_text())
    profiles = doc["devices"]["rog-xbox-ally"]["profiles"]
    files = {}
    for preset, profile in (("30", p30), ("60", p60)):
        for f in profiles[profile]["files"]:
            entry = files.setdefault(f["path"], {"path": f["path"], "format": f["format"],
                                                 "add": f["format"] in ("ini", "lsx"), "presets": {}})
            entry["presets"][preset] = {**f["set"], **OVERRIDES.get((appid, preset), {})}
            if appid in RESOLUTION:
                entry["resolution"] = RESOLUTION[appid]
    out = {"appid": appid, "name": doc["name"], "weight": weight, "note": note,
           "source": "Loadout (tested on a ROG Xbox Ally), raised for the Legion Go", "files": list(files.values())}
    (OUT / f"{appid}.json").write_text(json.dumps(out, indent=1) + "\n")
    print(appid, doc["name"], {p: len(e["presets"].get(p, {})) for e in files.values() for p in ("30", "60")})
