// Runs the built plugin (dist/index.js) against a pretend Steam client and the real Python backend.
//   pnpm run build && node --test tests/
import assert from "node:assert/strict";
import { spawn } from "node:child_process";
import { readFileSync } from "node:fs";
import { createInterface } from "node:readline";
import { test } from "node:test";
import { fileURLToPath } from "node:url";
import vm from "node:vm";

const root = fileURLToPath(new URL("..", import.meta.url));
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
const until = async (f, what, ms = 8000) => {
  for (let t = 0; t < ms; t += 20) {
    if (await f()) return;
    await sleep(20);
  }
  assert.fail(`timed out: ${what}`);
};

function backend(product, ...how) {
  const p = spawn("python3", [root + "tests/serve.py", product, ...how], { stdio: ["pipe", "pipe", "inherit"] });
  p.stdin.on("error", () => {}); // calls still on their way when a test ends
  const pending = new Map();
  let id = 0;
  createInterface({ input: p.stdout }).on("line", (l) => {
    const m = JSON.parse(l);
    const [ok, bad] = pending.get(m.id);
    pending.delete(m.id);
    m.error ? bad(new Error(m.error)) : ok(m.result);
  });
  const call = (method, ...args) =>
    new Promise((ok, bad) => {
      pending.set(++id, [ok, bad]);
      p.stdin.write(JSON.stringify({ id, method, args }) + "\n");
    });
  return { call, stop: () => p.kill() };
}

// Steam's side: per-game profiles, with settings going to whichever profile is active.
function steam({ external = false, rates = [10, 24, 30, 36, 48, 60, 72, 90, 144], drop = "", maxTdp = 30 } = {}) {
  const names = { 21002: "gamescope_app_target_framerate", 21004: "gamescope_disable_framelimit", 22001: "steamos_tdp_limit_enabled", 22002: "steamos_tdp_limit" };
  const base = { gamescope_app_target_framerate: 144, gamescope_disable_framelimit: true, steamos_tdp_limit_enabled: false, steamos_tdp_limit: 15 };
  const profiles = { 0: { ...base } };
  const on = new Set();
  const apps = {};
  const cb = { launch: [], life: [] };
  let current = "769";
  const active = () => (on.has(current) ? current : "0");
  const app = (id) => (apps[id] ??= { strResolutionOverride: "", bOverrideInternalResolution: false });
  const reg = (list) => (f) => (list.push(f), { unregister: () => list.splice(list.indexOf(f), 1) });
  const bools = new Set(["gamescope_disable_framelimit", "steamos_tdp_limit_enabled"]);
  const SteamClient = {
    Settings: {
      async SetSetting(b64) {
        const bytes = [...Buffer.from(b64, "base64")];
        const read = () => {
          let n = 0, shift = 1;
          for (;;) {
            const b = bytes.shift();
            n += (b & 127) * shift;
            shift *= 128;
            if (b < 128) return n;
          }
        };
        const tag = read();
        assert.equal(tag % 8, 0);
        const name = names[tag / 8];
        assert.ok(name, `unknown field ${tag / 8}`);
        const v = read();
        const target = active();
        if (name !== drop) setTimeout(() => (profiles[target][name] = bools.has(name) ? !!v : v), 30);
      },
    },
    Apps: {
      SetAppResolutionOverride: (id, v) => (app(id).strResolutionOverride = v),
      ToggleOverrideResolutionForInternalDisplay: (id) => (app(id).bOverrideInternalResolution = !app(id).bOverrideInternalResolution),
      RegisterForAppDetails: (id, f) => (setTimeout(() => f({ unAppID: id, ...app(id) }), 5), { unregister() {} }),
      RegisterForGameActionStart: reg(cb.launch),
    },
    GameSessions: { RegisterForAppLifetimeNotifications: reg(cb.life) },
  };
  const SystemPerfStore = {
    get nCurrentGameID() { return current; },
    get nActiveProfileGameID() { return active(); },
    SetGameSpecificProfileEnabled(v) {
      const id = current;
      setTimeout(() => {
        if (v) (profiles[id] ??= { ...profiles[0] }), on.add(id);
        else on.delete(id);
      }, 30);
    },
  };
  const settingsStore = { get clientSettings() { return { gamescope_enable_app_target_framerate: true, ...profiles[active()] }; } };
  const svc = (name, state) => ({ GetStateHandler: { name }, GetState: async () => ({ BSuccess: () => true, Body: () => ({ toObject: () => ({ state }) }) }) });
  const modules = [
    { a: svc("Gamescope.GetState#1", { is_app_refresh_rate_supported: true, active_display_info: { is_external: external, supported_frame_rates: rates } }) },
    { b: svc("SteamOSManager.GetState#1", { is_tdp_limit_available: true, tdp_limit_min: 5, tdp_limit_max: maxTdp }) },
  ];
  const Router = { get MainRunningApp() { return current === "769" ? null : { appid: Number(current) }; } };
  return {
    host: { SteamClient, SystemPerfStore, settingsStore }, modules, Router, profiles, on, app, base,
    async launch(id) {
      cb.launch.forEach((f) => f(1, String(id), "LaunchApp", 100));
      await sleep(60);
      cb.life.forEach((f) => f({ unAppID: id, nInstanceID: 1, bRunning: true }));
      await sleep(60);
      current = String(id);
    },
    quit(id) {
      current = "769";
      cb.life.forEach((f) => f({ unAppID: id, nInstanceID: 1, bRunning: false }));
    },
  };
}

async function boot(opts = {}) {
  const py = backend(opts.product ?? "83E1", opts.start ?? "auto");
  const s = steam(opts);
  const toasts = [];
  // Just enough React to draw the panel once and press things in it.
  const React = { createElement: (type, props, ...c) => ({ type, props: { ...props, children: props?.children ?? c } }), Fragment: "f",
    createContext: () => ({}), useState: (v) => [v, () => {}], useEffect() {}, useMemo: (f) => f() };
  const jsx = (type, props) => ({ type, props });
  const modals = [];
  const decky = []; // what Decky was asked to install
  const window = {
    ...s.host,
    DeckyBackend: { call: async (...a) => { if (opts.refuses) throw new Error("no such route"); decky.push(a); } },
    SP_REACT: React,
    SP_JSX: { jsx, jsxs: jsx, Fragment: "f" },
    DFL: {
      ...(opts.loader === "old"
        ? { findModuleChild: (f) => { for (const m of s.modules) { const r = f(m); if (r) return r; } } }
        : opts.loader === "blind" ? { findVar: () => undefined }
        : { findVar: (f) => { for (const m of s.modules) for (const k in m) if (f(m[k])) return m[k]; } }),
      Router: s.Router, staticClasses: { Title: "t" }, showModal: (el) => modals.push(el),
      ...Object.fromEntries(["ButtonItem", "ConfirmModal", "DialogButton", "DropdownItem", "Field", "PanelSection", "PanelSectionRow", "SliderField", "TextField", "ToggleField"].map((n) => [n, n])),
    },
    __DECKY_SECRET_INTERNALS_DO_NOT_USE_OR_YOU_WILL_BE_FIRED_deckyLoaderAPIInit: {
      connect: () => ({
        call: py.call, callable: (n) => (...a) => py.call(n, ...a),
        toaster: { toast: (t) => toasts.push(`${t.title}: ${t.body}`) }, useQuickAccessVisible: () => true, _version: 2,
      }),
    },
  };
  // Fifteen seconds is the wait before the first sweep, five the one after a game closes.
  const fast = (f, ms, ...a) => setTimeout(f, ms >= 5000 ? ms / 25 : ms, ...a);
  const T0 = Date.now();
  // While a game runs, five seconds pass in twenty milliseconds of the test, so the clock has to agree.
  const FastDate = { now: () => T0 + (Date.now() - T0) * 100 };
  const ctx = vm.createContext({ Date: FastDate, ...window, window, console: { log() {}, error: console.error, warn() {} }, setTimeout: fast, clearTimeout, clearInterval,
    setInterval: (f, ms, ...a) => setInterval(f, ms >= 1e6 ? ms / 6000 : ms, ...a), btoa, Map, Set, Promise });
  const code = readFileSync(root + "dist/index.js", "utf8").replace(/export\s*\{\s*(\w+) as default\s*\};?/, "globalThis.__plugin = $1;")
    .replace(/export default (\w+);?/, "globalThis.__plugin = $1;").replace(/^\/\/# sourceMappingURL.*$/m, "");
  vm.runInContext(code, ctx);
  const plugin = ctx.__plugin();
  const draw = (el, out = []) => {
    if (Array.isArray(el)) el.forEach((e) => draw(e, out));
    else if (el && typeof el === "object") {
      if (typeof el.type === "function") draw(el.type(el.props), out);
      else {
        out.push(el);
        draw(el.props?.children, out);
      }
    }
    return out;
  };
  const words = (el) => draw(el).flatMap((e) => [e.props?.title, e.props?.label, e.props?.description, e.props?.children]).filter((x) => typeof x === "string").join("\n");
  const find = (el, text) => draw(el).find((e) => [e.props?.children, e.props?.label].includes(text)) ?? assert.fail(`no "${text}" in:\n${words(el)}`);
  return { ...s, py, toasts, plugin, modals, decky, screen: () => words(plugin.content), at: (text) => find(plugin.content, text).props,
    press: (text) => find(plugin.content, text).props.onClick(), stop() { plugin.onDismount(); py.stop(); } };
}
const list = async (r) => Object.fromEntries((await r.py.call("overview")).games.map((g) => [g.appid, g]));

test("sets the whole library up on its own, then each game's FPS and power when it starts", async () => {
  const r = await boot({ external: true }); // SteamOS reports the first Legion Go's own screen as external
  try {
    await until(() => r.toasts.length, "first sweep");
    assert.match(r.toasts[0], /games set up/);
    const g = await list(r);
    assert.equal(g[1245620].graphics, "done");
    assert.equal(r.app(1245620).strResolutionOverride, "1920x1200");
    assert.equal(r.app(1245620).bOverrideInternalResolution, true);
    assert.equal(r.app(413150).strResolutionOverride, ""); // light games keep theirs
    assert.equal(g[1245620].perf, false);

    await r.launch(1245620);
    await until(async () => (await list(r))[1245620].perf, "FPS and power");
    assert.ok(r.on.has("1245620"));
    assert.deepEqual(r.profiles[1245620], { gamescope_app_target_framerate: 30, gamescope_disable_framelimit: false, steamos_tdp_limit_enabled: true, steamos_tdp_limit: 24 });
    assert.deepEqual(r.profiles[0], r.base); // the profile shared by all games is untouched
    await until(() => r.toasts.length === 2, "toast");
    assert.equal(r.toasts[1], "ELDEN RING: Set to 30 FPS · 24 W · 1920x1200");

    // The player turns the power up. It has to stay that way.
    r.profiles[1245620].steamos_tdp_limit = 28;
    r.quit(1245620);
    await sleep(500);
    await r.launch(1245620);
    await sleep(800);
    assert.equal(r.profiles[1245620].steamos_tdp_limit, 28);
    assert.equal(r.toasts.length, 2);
  } finally {
    r.stop();
  }
});

test("a game launched before the first sweep is ready by the time it runs", async () => {
  const r = await boot();
  try {
    await until(async () => (await list(r))[1174180], "backend");
    await r.launch(1174180);
    await until(async () => (await list(r))[1174180].perf, "perf");
    const g = (await list(r))[1174180];
    assert.equal(g.graphics, "done");
    assert.equal(r.app(1174180).strResolutionOverride, "1920x1200");
  } finally {
    r.stop();
  }
});

test("undo puts Steam's settings back", async () => {
  const r = await boot();
  try {
    await until(() => r.toasts.length, "first sweep");
    await r.launch(1245620);
    await until(async () => (await list(r))[1245620].perf, "perf");
    r.quit(1245620);
    await sleep(400);
    const out = await r.py.call("undo", 1245620, false, true);
    assert.equal(out.job.undo.perf.profile, false);
    await r.launch(1245620);
    await until(async () => !(await list(r))[1245620].undoable, "undone");
    assert.equal(r.on.has("1245620"), false);
    assert.equal(r.app(1245620).strResolutionOverride, "Default");
    assert.equal(r.app(1245620).bOverrideInternalResolution, false);
  } finally {
    r.stop();
  }
});

test("a setting Steam won't take is retried, with the first original kept", async () => {
  const r = await boot({ drop: "steamos_tdp_limit" });
  try {
    await until(() => r.toasts.length, "first sweep");
    await r.launch(1245620);
    await until(async () => (await r.py.call("state", 1245620)).perf, "partial record", 12000);
    const { perf } = await r.py.call("state", 1245620);
    assert.equal(perf.sig, "partial");
    assert.equal(perf.old.values.gamescope_app_target_framerate, 144);
  } finally {
    r.stop();
  }
});

test("does nothing on other devices", async () => {
  const r = await boot({ product: "Jupiter" });
  try {
    await sleep(1200);
    await r.launch(1245620);
    await sleep(500);
    assert.deepEqual(r.toasts, []);
    assert.equal(r.on.size, 0);
    assert.equal(r.app(1245620).strResolutionOverride, "");
  } finally {
    r.stop();
  }
});

test("a screen without 60 gets the closest rate, and power stays in Steam's range", async () => {
  const r = await boot({ rates: [40, 50, 72, 144], maxTdp: 20 });
  try {
    await until(() => r.toasts.length, "first sweep");
    await r.launch(271590);
    await until(async () => (await list(r))[271590].perf, "perf");
    assert.equal(r.profiles[271590].gamescope_app_target_framerate, 50);
    assert.equal(r.profiles[271590].steamos_tdp_limit, 20);
  } finally {
    r.stop();
  }
});

test("switches FPS and power when the charger or a TV comes and goes, and keeps the player's slider", async () => {
  const r = await boot();
  const id = 1245620;
  const at = (now, tv = null) => r.py.call("pretend", { id: now, tv }, null, null);
  const p = () => r.profiles[id];
  try {
    await r.py.call("change", { charger: "60", tv: "30" });
    await until(() => r.toasts.length, "first sweep");
    await r.launch(id);
    await until(async () => (await list(r))[id].perf, "perf");
    assert.deepEqual([p().gamescope_app_target_framerate, p().steamos_tdp_limit], [30, 24]);
    p().steamos_tdp_limit = 21; // the player moves the power slider

    await at("charger");
    await until(() => p().gamescope_app_target_framerate === 60 && p().steamos_tdp_limit === 30, "charger");
    await until(() => r.toasts.some((t) => t === "ELDEN RING: Charging: 60 FPS · 30 W · 1280x800. Graphics follow at the next start"), "toast");
    await at("battery");
    await until(() => p().gamescope_app_target_framerate === 30, "battery");
    await until(() => p().steamos_tdp_limit === 21, "the player's own power");
    await at("tv", [3840, 2160]);
    await until(() => p().steamos_tdp_limit === 30, "tv");
    assert.equal(p().gamescope_app_target_framerate, 30);
    await until(() => r.app(id).strResolutionOverride === "1920x1080", "TV resolution");
    assert.deepEqual(r.profiles[0], r.base);

    r.quit(id);
    await at("battery");
    await sleep(600);
    await r.launch(id); // back in the hand: launching sorts it out before the game reads anything
    await until(() => r.app(id).strResolutionOverride === "1920x1200", "handheld resolution");
    await until(() => p().steamos_tdp_limit === 21, "battery power again");
  } finally {
    r.stop();
  }
});

test("notices a charger that goes in while the game is still loading", async () => {
  const r = await boot();
  const id = 1245620;
  try {
    await r.py.call("change", { charger: "60" });
    await until(() => r.toasts.length, "first sweep");
    const loading = r.launch(id);
    await until(async () => (await r.py.call("state", id)).perf || r.on.has(String(id)), "loading");
    await r.py.call("pretend", { id: "charger", tv: null }, null, null);
    await loading;
    await until(() => r.profiles[id]?.gamescope_app_target_framerate === 60, "charger");
  } finally {
    r.stop();
  }
});

test("measures while playing, and changes a game that can't hold 60 at the next start", async () => {
  const r = await boot();
  const id = 377160;
  try {
    await until(() => r.toasts.length, "first sweep");
    await r.launch(id);
    await until(async () => (await list(r))[id].perf, "perf");
    assert.equal(r.profiles[id].gamescope_app_target_framerate, 60);
    await r.py.call("pretend", { id: "battery", tv: null }, 45, 0.95);
    await until(async () => (await r.py.call("state", id)).check?.battery?.n > 3, "samples", 20000);
    // Speed the remaining minutes up.
    for (let i = 0; i < 60; i++) await r.py.call("tick", id, true, 60);
    await until(async () => (await list(r))[id].rec.preset === "30", "decision");
    assert.equal(r.profiles[id].gamescope_app_target_framerate, 60); // not in the middle of playing
    assert.match((await list(r))[id].rec.why, /almost never reached 60 FPS on yours/);
    r.quit(id);
    await until(async () => (await list(r))[id].graphics === "done", "graphics for 30");
    await r.launch(id);
    await until(() => r.profiles[id].gamescope_app_target_framerate === 30, "30 at the next start");
  } finally {
    r.stop();
  }
});

test("a new install changes nothing until the button is pressed, and then only that game", async () => {
  const r = await boot({ start: "fresh" });
  const id = 1245620;
  const quiet = () => {
    assert.deepEqual(r.toasts, []);
    assert.equal(r.on.size, 0);
    assert.deepEqual(r.profiles, { 0: r.base });
    assert.ok(Object.values(Object.fromEntries([id, 377160].map((a) => [a, r.app(a).strResolutionOverride]))).every((v) => v === ""));
  };
  try {
    await sleep(1500);
    for (const game of [id, 377160]) {
      await r.launch(game);
      await sleep(400);
      if (game === id) assert.match(r.screen(), /Playing now[^]*Runs as normal[^]*Suggested: 30 FPS · 24 W · 1920x1200/);
      r.quit(game);
      await sleep(400);
    }
    quiet();
    r.at("Automatic setup"); // there, and off
    assert.equal(r.at("Automatic setup").checked, false);
    await r.launch(id);
    r.at("Balance").onChange(-1); // trying things out isn't pressing the button
    await until(() => /Suggested: 30 FPS · 28 W · 1280x800/.test(r.screen()), "new suggestion");
    quiet();
    r.at("Balance").onChange(0);
    await until(() => /Suggested: 30 FPS · 24 W · 1920x1200/.test(r.screen()), "back");

    r.press("Adjust my settings");
    await until(() => r.profiles[id]?.steamos_tdp_limit === 24 && r.app(id).strResolutionOverride === "1920x1200", "the game set up");
    await until(() => /On battery: 30 FPS/.test(r.screen()) && /when you close the game/.test(r.screen()), "panel");
    r.quit(id);
    await until(async () => (await list(r))[id].graphics === "done", "graphics once closed");
    await r.launch(377160);
    await sleep(500);
    assert.deepEqual([...r.on], [String(id)]);
    assert.match(r.screen(), /Fallout 4[^]*Runs as normal/);
  } finally {
    r.stop();
  }
});

test("the buttons for all games, and back to normal", async () => {
  const r = await boot({ start: "fresh" });
  try {
    await until(() => /Every game runs as normal/.test(r.screen()), "panel");
    r.press("Set up all games");
    assert.equal(r.modals.length, 1); // asks first
    assert.equal((await r.py.call("todo")).length, 0);
    r.modals[0].props.onOK();
    await until(() => r.toasts.length, "all set up", 15000);
    assert.match(r.toasts[0], /13 games set up/);
    assert.equal(r.app(1245620).strResolutionOverride, "1920x1200");
    r.modals.length = 0;
    await r.py.call("undo", 1245620, false, true);
    assert.equal((await list(r))[1245620].active, false);
    assert.equal((await list(r))[1174180].active, true);
  } finally {
    r.stop();
  }
});

test("after updating, asks what to do with games the old version set up", async () => {
  const r = await boot({ start: "unasked" });
  try {
    await until(() => /1 game was set up automatically by an earlier version/.test(r.screen()), "the question");
    await sleep(1000);
    assert.deepEqual(r.toasts, []);
    assert.equal((await list(r))[1174180].undoable, true);
    r.app(1174180).strResolutionOverride = "1920x1200";
    r.press("Put them back to normal");
    await until(() => r.app(1174180).strResolutionOverride === "Default" && !/earlier version/.test(r.screen()), "back to normal");
    assert.equal((await list(r))[1174180].undoable, false);
  } finally {
    r.stop();
  }
});

test("starting Steam again goes straight past a library that's set up", async () => {
  const r = await boot();
  try {
    await until(() => r.toasts.length, "first sweep");
    const left = await r.py.call("todo");
    const g = await list(r);
    assert.ok(left.every((id) => g[id].graphics === "missing"), String(left));
  } finally {
    r.stop();
  }
});

test("Balance and notifications", async () => {
  const r = await boot();
  const id = 900002;
  try {
    await r.py.call("change", { notify: false });
    await until(async () => (await r.py.call("todo")).length < 4, "quiet first sweep", 15000);
    assert.deepEqual(r.toasts, []);
    await r.py.call("set_balance", id, -1);
    await r.launch(id);
    await until(() => r.profiles[id]?.steamos_tdp_limit === 30, "power for Smoother");
    assert.equal(r.profiles[id].gamescope_app_target_framerate, 60);
    assert.equal(r.app(id).strResolutionOverride, "1280x800");
  } finally {
    r.stop();
  }
});

for (const loader of ["old", "blind"])
  test(`works with ${loader === "old" ? "an older Decky" : "a Steam that hides its limits"}`, async () => {
    const r = await boot({ loader, maxTdp: loader === "old" ? 20 : 30 });
    try {
      await until(() => r.toasts.length, "first sweep");
      await r.launch(271590);
      await until(async () => (await list(r))[271590].perf, "perf");
      assert.equal(r.profiles[271590].gamescope_app_target_framerate, 60);
      assert.equal(r.profiles[271590].steamos_tdp_limit, loader === "old" ? 20 : 25);
    } finally {
      r.stop();
    }
  });

test("a new version is handed to Decky once, by itself, and never during a game", async () => {
  const r = await boot({ start: "fresh" });
  try {
    await until(async () => (await list(r))[1174180], "backend");
    await r.py.call("release", "9.0.0", null);
    await r.launch(1174180);
    await sleep(3500); // the first look, a minute after Steam starts
    assert.equal(r.decky.length, 0);
    assert.match(r.screen(), /Update to 9\.0\.0/); // but the button is there
    r.quit(1174180);
    await until(() => r.decky.length, "Decky asked");
    const [route, file, name, version, sum, type] = r.decky[0];
    assert.deepEqual([route, name, version, type], ["utilities/install_plugin", "Legion Auto Settings", "9.0.0", 2]);
    assert.ok(readFileSync(new URL(file)).length > 100 && /^[0-9a-f]{64}$/.test(sum));
    assert.deepEqual(r.toasts, ["Legion Auto Settings: Version 9.0.0 is ready."]);
    await sleep(1200);
    assert.equal(r.decky.length, 1); // Decky's question isn't repeated
    r.press("Update to 9.0.0"); // unless asked for
    await until(() => r.decky.length === 2, "asked again");
    await until(() => /Confirm in Decky's window/.test(r.screen()), "note");
  } finally {
    r.stop();
  }
});

test("Check for updates, with automatic updates off", async () => {
  const r = await boot({ start: "fresh" });
  const shows = (what) => until(() => what.test(r.screen()), String(what));
  try {
    await until(async () => (await list(r))[1174180], "backend");
    await shows(/Check for updates/);
    await r.py.call("change", { updates: false });
    r.press("Check for updates");
    await shows(/You have the newest version/);
    await r.py.call("release", "9.0.0", "0".repeat(64)); // the file won't match this
    r.press("Check for updates");
    await shows(/Version 9\.0\.0 is ready/);
    r.press("Update to 9.0.0");
    await shows(/damaged/);
    assert.equal(r.decky.length, 0);
  } finally {
    r.stop();
  }
});

test("goes back to the version before, and says when there is none", async () => {
  const r = await boot({ start: "fresh" });
  const shows = (what) => until(() => what.test(r.screen()), String(what));
  try {
    await until(async () => (await list(r))[1174180], "backend");
    await shows(/Works once you've updated/);
    assert.equal(r.at("Go back to the previous version").disabled, true);
    await r.py.call("had", "0.4.9");
    r.press("Check for updates");
    await shows(/Go back to version 0\.4\.9/);
    r.press("Go back to version 0.4.9");
    await until(() => r.decky.length, "Decky asked");
    const [, file, , version, sum, type] = r.decky[0];
    assert.deepEqual([version, type], ["0.4.9", 3]);
    assert.ok(readFileSync(new URL(file)).length > 100 && /^[0-9a-f]{64}$/.test(sum));
  } finally {
    r.stop();
  }
});

test("says so when Decky won't take an update", async () => {
  const r = await boot({ start: "fresh", refuses: true });
  const shows = (what) => until(() => what.test(r.screen()), String(what));
  try {
    await until(async () => (await list(r))[1174180], "backend");
    await shows(/Check for updates/);
    await r.py.call("release", "9.0.0", null);
    r.press("Check for updates");
    await shows(/Update to 9\.0\.0/);
    r.press("Update to 9.0.0");
    await shows(/install it by hand/);
  } finally {
    r.stop();
  }
});
