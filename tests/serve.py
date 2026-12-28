"""The real main.py on a pretend home folder, driven over stdin/stdout by plugin.test.mjs."""
import asyncio
import json
import logging
import sys
import tempfile
import types
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path[:0] = [str(ROOT), str(ROOT / "py_modules"), str(ROOT / "tests")]
import fake  # noqa: E402

home = Path(tempfile.mkdtemp())
fake.build(home)
(home / "homebrew/plugins").mkdir(parents=True)
sys.modules["decky"] = types.SimpleNamespace(
    DECKY_USER_HOME=str(home), DECKY_HOME=str(home / "homebrew"), DECKY_PLUGIN_RUNTIME_DIR=str(home / "data"),
    DECKY_PLUGIN_SETTINGS_DIR=str(home / "settings"), logger=logging.getLogger("las"))
from legionauto import devices, reports  # noqa: E402

devices.read_facts = lambda: {"product_name": sys.argv[1], "cpu": "AMD Ryzen Z1 Extreme"}
reports.download = None
reports.Reports.__init__.__defaults__ = (lambda appid: {"reports": []}, *reports.Reports.__init__.__defaults__[1:-1], lambda s: None)
import main  # noqa: E402


class Pretend:
    """What the test says the device is doing."""
    now, fps, load = {"id": "battery", "tv": None}, None, None

    def situation(self):
        return self.now

    def measure(self, appid):
        return self.fps, self.load


async def run():
    plugin = main.Plugin()
    await plugin._main()
    pretend = plugin.tuner.sensors = Pretend()
    if "auto" in sys.argv:
        plugin.tuner.change({"auto": True})
    if "unasked" in sys.argv:  # what version 0.3 left behind
        plugin.tuner.change({"auto": True})
        plugin.tuner.tune(1174180)
        plugin.tuner.record(1174180, "resolution", "1920x1200", {"value": "Default", "internal": False})
        old = plugin.tuner.settings.load()
        plugin.tuner.settings.save({**old, "on": None})
        plugin.tuner._opt_in()
    loop = asyncio.get_running_loop()

    async def handle(m):
        try:
            if m["method"] == "state":
                result = plugin.tuner.state.load()["games"].get(str(m["args"][0]), {})
            elif m["method"] == "pretend":
                pretend.now, pretend.fps, pretend.load = m["args"]
                result = None
            else:
                result = await getattr(plugin, m["method"])(*m["args"])
            out = {"id": m["id"], "result": result}
        except Exception as e:
            out = {"id": m["id"], "error": repr(e)}
        print(json.dumps(out), flush=True)

    while line := await loop.run_in_executor(None, sys.stdin.readline):
        asyncio.ensure_future(handle(json.loads(line)))


asyncio.run(run())
