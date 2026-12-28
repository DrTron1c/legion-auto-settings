"""Decky adapter: runs the tuner in a worker thread and exposes it to the panel."""
import asyncio
import os
import sys
from pathlib import Path

sys.path.insert(0, os.path.join(os.path.dirname(os.path.realpath(__file__)), "py_modules"))

import decky  # noqa: E402
from legionauto import __version__, devices  # noqa: E402
from legionauto.reports import Reports  # noqa: E402
from legionauto.store import JsonStore  # noqa: E402
from legionauto.tuner import DEFAULT_SETTINGS, Tuner  # noqa: E402
from legionauto.updates import UpdateError, Updates  # noqa: E402


def _appid(value):
    if type(value) is not int or not 0 < value < 2 ** 31:
        raise ValueError("invalid app id")
    return value


class Plugin:
    async def _main(self):
        data = Path(decky.DECKY_PLUGIN_RUNTIME_DIR)
        self.lock = asyncio.Lock()
        self.updates = Updates(JsonStore(data / "updates.json", {}), data / "update", data / "versions", __version__)
        asyncio.get_running_loop().run_in_executor(None, self._keep_copy)
        self.tuner = Tuner(
            Path(decky.DECKY_USER_HOME),
            JsonStore(Path(decky.DECKY_PLUGIN_SETTINGS_DIR) / "settings.json", DEFAULT_SETTINGS),
            JsonStore(data / "state.json", {"games": {}}),
            Reports(JsonStore(data / "reports.json", {"games": {}})),
            devices.detect(devices.read_facts()),
            Path(decky.DECKY_HOME) / "plugins",
        )
        decky.logger.info(f"Legion Auto Settings {__version__} on {self.tuner.device}")

    def _keep_copy(self):
        try:
            self.updates.keep(Path(__file__).resolve().parent)
        except (OSError, UpdateError) as e:
            decky.logger.warning(f"no copy of this version kept: {e}")

    async def _unload(self):
        pass

    async def _run(self, fn, *args):
        """One at a time, off the event loop: these read files and may wait for the network."""
        for _ in range(50):  # the panel can call before _main has finished
            if hasattr(self, "tuner"):
                break
            await asyncio.sleep(0.1)
        async with self.lock:
            return await asyncio.get_running_loop().run_in_executor(None, lambda: getattr(self.tuner, fn)(*args))

    async def overview(self):
        return {**await self._run("overview"), "version": __version__}

    async def tune(self, appid, running=False, online=True, fresh=False):
        out = await self._run("tune", _appid(appid), bool(running), bool(online), bool(fresh))
        if out.get("changed"):
            decky.logger.info(f"{appid}: {out['changed']} graphics settings changed for {out['rec']['preset']} FPS")
        return out

    async def record(self, appid, part, sig, old=None, note="", wrote=None, before=None):
        decky.logger.info(f"{appid}: {part} {sig or 'restored'} {note}")
        return await self._run("record", _appid(appid), part, str(sig), old, note, wrote, before)

    async def begin(self, appid):
        await self._run("begin", _appid(appid))

    async def tick(self, appid, measure=False, limit=None):
        """Called every few seconds while a game runs. Measuring takes two of them, so it doesn't hold
        the lock: launching or changing something never waits for it."""
        appid, told, fps = _appid(appid), "", None
        if measure and await self._run("wants_check", appid):
            fps, load = await asyncio.get_running_loop().run_in_executor(None, self.tuner.sensors.measure, appid)
            if fps:
                told = await self._run("sample", appid, limit if type(limit) is int else None, fps, load)
        if told:
            decky.logger.info(f"{appid}: {told}")
        return {"now": await self._run("situation"), "told": told, "fps": fps}

    async def undo(self, appid, running=False, leave=True):
        decky.logger.info(f"{appid}: undo")
        return await self._run("undo", _appid(appid), bool(running), bool(leave))

    async def set_choice(self, appid, choice):
        await self._run("set_choice", _appid(appid), choice)

    async def set_balance(self, appid, balance):
        await self._run("set_balance", _appid(appid), balance)

    async def turn_on(self, appids=None):
        await self._run("turn_on", None if appids is None else [_appid(a) for a in appids])

    async def keep_leftover(self):
        await self._run("keep_leftover")

    async def todo(self):
        return await self._run("todo")

    async def details(self, appid):
        return await self._run("details", _appid(appid))

    async def peek(self, appid):
        """The frame rate this second, for the open panel."""
        fps, load = await asyncio.get_running_loop().run_in_executor(None, self.tuner.sensors.measure, _appid(appid), 1.0)
        return {"fps": fps, "load": load}

    async def check_update(self, force=False):
        return await asyncio.get_running_loop().run_in_executor(None, self.updates.check, bool(force))

    async def update_info(self):
        """What is known already, without asking GitHub."""
        return await asyncio.get_running_loop().run_in_executor(None, self.updates.info)

    async def prepare_update(self, back=False):
        """{"path", "sha256", "version"} of the newer or the earlier version, or {"error"}."""
        try:
            prepare = self.updates.prepare_previous if back else self.updates.prepare
            out = await asyncio.get_running_loop().run_in_executor(None, prepare)
            decky.logger.info(f"version {out['version']} ready for Decky")
            return out
        except UpdateError as e:
            decky.logger.warning(f"update: {e}")
            return {"error": str(e)}

    async def update_offered(self):
        self.updates.offered()

    async def change(self, patch):
        return await self._run("change", patch)
