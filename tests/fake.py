"""A pretend SteamOS home folder with games whose settings files look like the real ones."""
import io
import json
import shutil
import zipfile
from pathlib import Path

DATA = Path(__file__).parent / "data"
GB = 1024 ** 3
USER = "drive_c/users/steamuser"

UE = """[ScalabilityGroups]
sg.ResolutionQuality=100.000000
sg.ViewDistanceQuality=3
sg.AntiAliasingQuality=3
sg.ShadowQuality=3
sg.PostProcessQuality=3
sg.TextureQuality=3
sg.EffectsQuality=3
sg.FoliageQuality=3
sg.ShadingQuality=3

[/Script/Demo.DemoGameUserSettings]
bUseVSync=True
bUseDynamicResolution=False
ResolutionSizeX=2560
ResolutionSizeY=1600
LastUserConfirmedResolutionSizeX=2560
LastUserConfirmedResolutionSizeY=1600
WindowPosX=-1
FullscreenMode=1
FrameRateLimit={limit}
AudioQualityLevel=0

[/Script/Engine.GameUserSettings]
bUseDesiredScreenHeight=False
""".replace("\n", "\r\n")

ELDEN = """<?xml version="1.0" encoding="utf-16"?>
<config>
  <ScreenMode>FULLSCREEN</ScreenMode>
  <Resolution-FullScreenWidth>2560</Resolution-FullScreenWidth>
  <Auto-detectBestRenderingSettings>ON</Auto-detectBestRenderingSettings>
  <QualitySetting>MAX</QualitySetting>
""" + "".join(f"  <{k}>{v}</{k}>\n" for k, v in {
    "TextureQuality": "MAX", "Antialiasing": "HIGH", "SSAO": "MAX", "DepthOfField": "MAX", "MotionBlur": "HIGH",
    "ShadowQuality": "MAX", "LightingQuality": "MAX", "EffectsQuality": "MAX", "ReflectionQuality": "MAX",
    "WaterSurfaceQuality": "HIGH", "ShadeQuality": "HIGH", "VolumetricEffectQuality": "MAX",
    "RaytracingQuality": "DISABLE", "GIDataQuality": "HIGH", "GrassQuality": "MAX"}.items()) + "</config>"

# The list a player posted, with its own set of names.
SEKIRO = """<?xml version="1.0" encoding="utf-16"?>
<config>
  <ScreenMode>FULLSCREEN</ScreenMode>
  <Auto-detectBestRenderingSettings>ON</Auto-detectBestRenderingSettings>
""" + "".join(f"  <{k}>{v}</{k}>\n" for k, v in {
    "QualitySetting": "CUSTOM", "TextureQuality": "MAX", "Antialiasing": "ON", "SSAO": "MAX", "DepthOfField": "MAX",
    "MotionBlur": "DISABLE", "ShadowQuality": "HIGH", "LightingQuality": "HIGH", "EffectsQuality": "MEDIUM",
    "ReflectionQuality": "HIGH", "WaterSurfaceQuality": "HIGH", "ShadeQuality": "HIGH", "LodQuality": "HIGH",
    "VolumetricEffectQuality": "MAX"}.items()) + "</config>"

_L = "kSettingLevel_"
RDR2 = """<?xml version="1.0" encoding="UTF-8"?>

<rage__fwuiSystemSettingsCollection>
  <version value="37" />
  <configSource>kSettingsConfig_Auto</configSource>
  <graphics>
""" + "".join(f"    <{k}>{_L}{v}</{k}>\n" for k, v in {
    "tessellation": "Ultra", "shadowQuality": "High", "farShadowQuality": "Ultra", "reflectionQuality": "High",
    "mirrorQuality": "Ultra", "ssao": "High", "textureQuality": "Ultra", "particleQuality": "Ultra",
    "waterQuality": "Custom", "volumetricsQuality": "High", "lightingQuality": "Medium",
    "ambientLightingQuality": "Ultra"}.items()) + f"""    <anisotropicFiltering value="4" />
    <taa>{_L}High</taa>
    <fxaaEnabled value="false" />
    <msaa value="0" />
    <graphicsQualityPreset value="0.500000" />
  </graphics>
  <advancedGraphics>
    <API>kSettingAPI_Vulkan</API>
    <locked value="false" />
    <particleLightingQuality>{_L}Medium</particleLightingQuality>
  </advancedGraphics>
  <video><screenWidth value="2560" /><screenHeight value="1600" /></video>
  <videoCardDescription>AMD Custom GPU 0405</videoCardDescription>
</rage__fwuiSystemSettingsCollection>
"""
GTAV = """<?xml version="1.0" encoding="UTF-8"?>
<Settings>
  <version value="27" />
  <configSource>SMC_AUTO</configSource>
  <graphics>
""" + "".join(f'    <{k} value="{v}" />\n' for k, v in {
    "Tessellation": 3, "LodScale": "1.000000", "PedLodBias": "0.200000", "ShadowQuality": 3, "ReflectionQuality": 3,
    "ReflectionMSAA": 0, "SSAO": 2, "AnisotropicFiltering": 16, "MSAA": 4, "MSAAFragments": 0, "MSAAQuality": 0,
    "SamplingMode": 0, "TextureQuality": 1, "ParticleQuality": 2, "WaterQuality": 2, "GrassQuality": 3,
    "ShaderQuality": 2, "Shadow_SoftShadows": 5, "PostFX": 3}.items()) + """  </graphics>
  <video><ScreenWidth value="2560" /></video>
  <VideoCardDescription>AMD Custom GPU 0405</VideoCardDescription>
</Settings>
"""
FO4 = """[Display]
flocalShadowMapHalveEveryXUnit=750.0000
fDirShadowDistance=20000.0000
fShadowDistance=20000.0000
uiOrthoShadowFilter=3
iShadowMapResolution=4096
iVolumetricLightingQuality=3
bVolumetricLightingEnable=1
bSAOEnable=1
iDirShadowSplits=3
sAntiAliasing=TAA
iMaxAnisotropy=16
iSize H=1600
iSize W=2560
sD3DDevice="AMD Custom GPU 0405"

[LOD]
fLODFadeOutMultObjects=30.0000
"""

GAMES = {
    # appid: (name, folder, size, settings file in the prefix or None, contents, Unreal?)
    1245620: ("ELDEN RING", "ELDEN RING", 50 * GB, "AppData/Roaming/EldenRing/GraphicsConfig.xml", ELDEN.encode("utf-16"), 0),
    1174180: ("Red Dead Redemption 2", "Red Dead Redemption 2", 120 * GB,
              "Documents/Rockstar Games/Red Dead Redemption 2/Settings/system.xml", RDR2.encode(), 0),
    271590: ("Grand Theft Auto V Legacy", "Grand Theft Auto V", 100 * GB, "Documents/Rockstar Games/GTA V/settings.xml", GTAV.encode(), 0),
    377160: ("Fallout 4", "Fallout 4", 35 * GB, "Documents/My Games/Fallout4/Fallout4Prefs.ini", FO4.replace("\n", "\r\n").encode(), 0),
    292030: ("The Witcher 3: Wild Hunt", "The Witcher 3", 60 * GB, "Documents/The Witcher 3/dx12user.settings",
             (DATA / "witcher3_dx12user_medium.settings").read_bytes(), 0),
    489830: ("Skyrim Special Edition", "Skyrim Special Edition", 14 * GB,
             "Documents/My Games/Skyrim Special Edition/SkyrimPrefs.ini", (DATA / "skyrimse_skyrimprefs_ultra.ini").read_bytes(), 0),
    814380: ("Sekiro: Shadows Die Twice", "Sekiro", 15 * GB, "AppData/Roaming/Sekiro/GraphicsConfig.xml", SEKIRO.encode("utf-16"), 0),
    2622380: ("ELDEN RING NIGHTREIGN", "ELDEN RING NIGHTREIGN", 30 * GB, None, b"", 0),
    900001: ("Unreal Five Demo", "UE5Demo", 60 * GB, "AppData/Local/Demo/Saved/Config/Windows/GameUserSettings.ini",
             UE.replace("{limit}", "0.000000").encode(), 5),
    900002: ("Unreal Four Demo", "UE4Demo", 20 * GB, "AppData/Local/Demo/Saved/Config/WindowsNoEditor/GameUserSettings.ini",
             UE.replace("{limit}", "30.000000").encode("utf-16"), 4),
    900003: ("Never Started", "NeverStarted", 20 * GB, None, b"", 4),
    413150: ("Stardew Valley", "Stardew Valley", GB, None, b"", 0),
    900004: ("Unity Something", "UnitySomething", 3 * GB, None, b"", 0),
}


def build(home: Path) -> dict[int, Path]:
    """Returns each game's settings file (where there is one)."""
    lib = home / ".local/share/Steam/steamapps"
    lib.mkdir(parents=True)
    (lib / "libraryfolders.vdf").write_text('"libraryfolders"\n{\n\t"0"\n\t{\n\t\t"path"\t\t"%s"\n\t}\n}\n' % lib.parent)
    (lib / "appmanifest_1493710.acf").write_text(
        '"AppState"\n{\n\t"appid"\t\t"1493710"\n\t"name"\t\t"Proton Experimental"\n\t"installdir"\t\t"Proton - Experimental"\n}\n')
    files = {}
    for appid, (name, folder, size, rel, raw, unreal) in GAMES.items():
        (lib / f"appmanifest_{appid}.acf").write_text(
            f'"AppState"\n{{\n\t"appid"\t\t"{appid}"\n\t"name"\t\t"{name}"\n\t"installdir"\t\t"{folder}"\n\t"SizeOnDisk"\t\t"{size}"\n}}\n')
        inst = lib / "common" / folder
        inst.mkdir(parents=True)
        if unreal:
            (inst / "Engine/Binaries").mkdir(parents=True)
            (inst / "Demo/Content/Paks").mkdir(parents=True)
            (inst / "Demo/Binaries/Win64").mkdir(parents=True)
        if unreal == 5:
            (inst / "Demo/Binaries/Win64/D3D12").mkdir()
            (inst / "Demo/Binaries/Win64/D3D12/D3D12Core.dll").write_bytes(b"MZ")
        if rel:
            f = lib / f"compatdata/{appid}/pfx" / USER / rel
            f.parent.mkdir(parents=True)
            f.write_bytes(raw)
            files[appid] = f
    return files


def reports(*items) -> dict:
    return {"reports": [{"html_url": f"https://github.com/DeckSettings/game-reports-steamos/issues/{i}",
                         "updated_at": "2026-10-01T00:00:00Z", "reactions": {"reactions_thumbs_up": 1}, "data": d}
                        for i, d in enumerate(items, 1)]}


def clean(path: Path) -> None:
    shutil.rmtree(path, ignore_errors=True)


def real_reports() -> dict:
    return json.loads((DATA / "deckverified_1091500.json").read_text())


def update_zip(version, name="Legion Auto Settings", flags=(), folder="legion-auto-settings", extra=(), leave_out=()):
    """A release of this plugin, as small as it can be."""
    files = {"plugin.json": json.dumps({"name": name, "flags": list(flags)}), "package.json": json.dumps({"version": version}),
             "main.py": "x", "dist/index.js": "x", "py_modules/legionauto/tuner.py": "x"}
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        for n, text in files.items():
            if n not in leave_out:
                z.writestr(zipfile.ZipInfo(f"{folder}/{n}"), text)
        for n, mode in extra:
            info = zipfile.ZipInfo(n)
            info.external_attr = mode << 16
            z.writestr(info, "x")
    return buf.getvalue()
