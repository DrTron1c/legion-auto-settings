// Runs in the background for as long as Steam is open: sets games up on their own.
import { callable, toaster } from "@decky/api";
import { applyPerf, currentLimit, restorePerf, type PerfJob, type PerfOld } from "./perf";
import { limits, runningApp, setResolution, watch, type ResolutionOld } from "./steam";

export type Preset = "recommended" | "30" | "60";
export type Choice = Preset | "off";
export type Situation = "battery" | "charger" | "tv";
export type Part = "graphics" | "fps" | "tdp" | "resolution";
export interface GameView {
  appid: number;
  name: string;
  own: Choice | "";
  active: boolean; // set up by the plugin: by hand, or because automatic setup is on
  balance: number; // -1 smoother, 0, 1 sharper
  choice: Choice;
  rec: { preset: string; fps: number; tdp: number; resolution: string | null; why: string; report: string } | null;
  graphics: string;
  graphics_note: string;
  note: string;
  measured: string;
  balance_note?: string;
  perf: boolean;
  undoable: boolean;
  undo_pending: boolean;
}
interface Job {
  perf?: PerfJob;
  resolution?: { sig: string; value: string };
  undo?: { perf?: PerfOld; resolution?: ResolutionOld };
}
type Tuned = GameView & { job: Job | null; changed: number; now?: Situation; blocked?: string };
export interface Settings {
  auto: boolean; // off until the player turns it on
  on: number[];
  preset: Preset;
  charger: Preset | "same";
  tv: Preset | "same";
  reports: boolean;
  check: boolean;
  notify: boolean;
  updates: boolean;
  games: Record<string, Choice>;
  use: Record<Part, boolean>;
}
export interface Overview {
  version: string;
  device: { id: string; name: string; chip: string } | null;
  settings: Settings;
  power_conflict: string;
  now: Situation;
  leftover: number; // set up by version 0.3 or older without being asked
  games: GameView[];
}

export interface Change {
  what: string;
  old: string;
  new: string;
}

const api = {
  overview: callable<[], Overview>("overview"),
  tune: callable<[appid: number, running: boolean, online: boolean, fresh: boolean], Tuned>("tune"),
  record: callable<
    [appid: number, part: string, sig: string, old: unknown, note: string, wrote: object | null, before: object | null],
    GameView
  >("record"),
  begin: callable<[appid: number], void>("begin"),
  tick: callable<[appid: number, measure: boolean, limit: number | null], { now: Situation; told: string }>("tick"),
  todo: callable<[], number[]>("todo"),
  turnOn: callable<[appids: number[] | null], void>("turn_on"),
  keepLeftover: callable<[], void>("keep_leftover"),
  peek: callable<[appid: number], { fps: number | null; load: number | null }>("peek"),
  details: callable<[appid: number], Change[]>("details"),
  setBalance: callable<[appid: number, balance: number], void>("set_balance"),
  undo: callable<[appid: number, running: boolean, leave: boolean], Tuned>("undo"),
  setChoice: callable<[appid: number, choice: string], void>("set_choice"),
  change: callable<[patch: object], Settings>("change"),
};

export interface Status {
  data: Overview | null;
  busy: string; // what's happening, "" when idle
  message: string; // last thing worth telling the user
}

let status: Status = { data: null, busy: "", message: "" };
const listeners = new Set<(s: Status) => void>();
const set = (patch: Partial<Status>) => {
  status = { ...status, ...patch };
  listeners.forEach((l) => l(status));
};
export const getStatus = () => status;
export function subscribe(l: (s: Status) => void) {
  listeners.add(l);
  return () => void listeners.delete(l);
}

const log = (...a: unknown[]) => console.log("[Legion Auto Settings]", ...a);
export const toast = (title: string, body: string) => {
  if (status.data?.settings.notify !== false) toaster.toast({ title, body, duration: 5000 });
};
export const peek = (appid: number) => api.peek(appid);
export const details = (appid: number) => api.details(appid);

export function summary(g: GameView): string {
  if (!g.rec) return "Left alone";
  const use = status.data?.settings.use;
  const parts = [
    use?.fps === false ? "" : `${g.rec.fps} FPS`,
    use?.tdp === false || status.data?.power_conflict ? "" : `${g.rec.tdp} W`,
    use?.resolution === false ? "" : (g.rec.resolution ?? ""),
  ];
  return parts.filter(Boolean).join(" · ") || g.graphics_note;
}

export async function refresh() {
  set({ data: await api.overview() });
}

// Steam's lifetime events arrive before its "main running app" changes, so keep our own list too.
const started = new Set<number>();
const live = (appid: number) => started.has(appid) || runningApp() === appid;

/** Does Steam's part of a job. Returns true when something was changed. */
async function carryOut(appid: number, job: Job | null): Promise<boolean> {
  if (!job) return false;
  let did = false;
  if (job.undo) {
    if (job.undo.resolution) {
      await setResolution(appid, job.undo.resolution.value, job.undo.resolution.internal);
      await api.record(appid, "resolution", "", null, "", null, null);
      did = true;
    }
    if (job.undo.perf && live(appid) && (await restorePerf(appid, job.undo.perf))) {
      await api.record(appid, "perf", "", null, "", null, null);
      did = true;
    }
    return did;
  }
  if (job.resolution) {
    try {
      const old = await setResolution(appid, job.resolution.value);
      await api.record(appid, "resolution", job.resolution.sig, old, "", null, null);
      did = true;
    } catch (e) {
      log("resolution", appid, e); // tried again next time
    }
  }
  if (job.perf && live(appid)) {
    const r = await applyPerf(appid, job.perf, await limits());
    log("perf", appid, r.status, r.note);
    if (r.status === "ok" || r.status === "unsupported") {
      await api.record(appid, "perf", job.perf.sig, r.old, r.note, r.wrote, r.before);
      did = did || r.status === "ok";
    } else if (Object.keys(r.old.values).length) {
      // Half done: remember the originals now, and finish the next time the game starts.
      await api.record(appid, "perf", "partial", r.old, r.note, null, null);
    }
    if (r.note) set({ message: r.note });
  }
  return did;
}

// One thing at a time, so two events for the same game can't cross. A game being launched goes
// first: it can't wait behind the rest of the library.
const waiting: (() => Promise<void>)[] = [];
let working = false;
function enqueue<T>(work: () => Promise<T>, urgent = false): Promise<T | undefined> {
  return new Promise((resolve) => {
    const task = async () => {
      try {
        resolve(await work());
      } catch (e: any) {
        log(e);
        set({ message: "Something went wrong, so nothing was changed. The reason is in Decky's log." });
        resolve(undefined);
      }
    };
    if (urgent) waiting.unshift(task);
    else waiting.push(task);
    if (!working) void drain();
  });
}
async function drain() {
  working = true;
  for (let task = waiting.shift(); task; task = waiting.shift()) await task();
  working = false;
}

const enabled = () => !!status.data?.device && !!status.data?.settings.auto;
/** Everything else is left completely alone. */
const handled = (appid: number) => {
  const g = status.data?.games.find((x) => x.appid === appid);
  return enabled() || (!!status.data?.device && !!g && (g.active || g.undo_pending));
};

async function tune(appid: number, online: boolean, fresh = false) {
  const out = await api.tune(appid, live(appid), online, fresh);
  const did = await carryOut(appid, out.job);
  return { out, did: did || out.changed > 0 };
}

let sweeping = false;
let again = false;
/** Sets up every installed game. Quick for games that are already done. */
export async function sweep(quiet = false) {
  if (sweeping) {
    again = true; // something changed midway, so go round once more
    return;
  }
  sweeping = true;
  again = false;
  let count = 0;
  try {
    await enqueue(refresh);
    const auto = enabled();
    if (!status.data?.device) return;
    const names = new Map(status.data.games.map((g) => [g.appid, g]));
    const todo = ((await enqueue(() => api.todo())) ?? []).flatMap((id) => names.get(id) ?? []);
    for (const [i, g] of todo.entries()) {
      if (auto && !enabled()) break; // switched off while this was running
      set({ busy: `Setting up ${i + 1} of ${todo.length}: ${g.name}` });
      if ((await enqueue(() => tune(g.appid, true)))?.did) count++;
    }
    await enqueue(refresh);
    if (!quiet) count = todo.length; // light games only get FPS and power, which wait for their next start
    const text = count
      ? `${count} ${count === 1 ? "game" : "games"} set up. See or undo it in the plugin.`
      : "Everything is already set up.";
    if (count || !quiet) set({ message: text });
    if (count || !quiet) toast("Legion Auto Settings", text);
  } finally {
    sweeping = false;
    set({ busy: "" });
  }
  if (again) await sweep(quiet);
}

/** The button for the whole library. New games installed later still run as normal. */
export async function setUpAll() {
  await enqueue(() => api.turnOn(null));
  await sweep();
}

/** The button for one game. */
export function turnOn(appid: number) {
  return enqueue(async () => {
    set({ busy: "Setting up…", message: "" });
    await api.turnOn([appid]);
    const { out } = await tune(appid, true);
    await refresh();
    if (!status.message)
      set({ message: live(appid) ? "FPS and power are set. The rest follows the next time you start it." : "Done. It's ready for the next start." });
    log("set up", out.name);
  }).finally(() => set({ busy: "" }));
}

export function keepLeftover() {
  return enqueue(async () => {
    await api.keepLeftover();
    await refresh();
  });
}

/** From the panel: this game, now. `fresh` works everything out again, also over the player's own changes. */
export function setUp(appid: number, fresh = true) {
  return enqueue(async () => {
    set({ busy: "Setting up…", message: "" });
    const { out } = await tune(appid, true, fresh);
    await refresh();
    if (out.rec && !status.message) set({ message: out.graphics_note });
  }).finally(() => set({ busy: "" }));
}

export function choose(appid: number, choice: Choice | "") {
  if (choice === "off") return undo(appid);
  return enqueue(async () => {
    await api.setChoice(appid, choice);
    set({ message: "" });
    await tune(appid, true);
    await refresh();
  });
}

export function balance(appid: number, value: number) {
  return enqueue(async () => {
    await api.setBalance(appid, value);
    set({ message: "" });
    await tune(appid, true);
    await refresh();
  });
}

export function undo(appid: number) {
  return enqueue(async () => {
    const out = await api.undo(appid, live(appid), true);
    if (out.blocked) return set({ message: out.blocked });
    await carryOut(appid, out.job);
    await refresh();
    const later = out.job?.undo?.perf && !live(appid);
    set({ message: later ? "Runs as normal again. FPS and power go back the next time you start it." : "Runs as normal again." });
  });
}

/** `leftover`: only what an earlier version set up without being asked. */
export function undoAll(leftover = false) {
  return enqueue(async () => {
    if (!leftover) await api.change({ auto: false });
    await refresh();
    const todo = status.data?.games.filter((g) => g.undoable && !(leftover && (g.active || g.undo_pending))) ?? [];
    let blocked = 0;
    for (const [i, g] of todo.entries()) {
      set({ busy: `Putting back ${i + 1} of ${todo.length}: ${g.name}` });
      const out = await api.undo(g.appid, live(g.appid), false);
      if (out.blocked) blocked++;
      else await carryOut(g.appid, out.job);
    }
    await refresh();
    set({
      message: blocked
        ? `${blocked} not put back: close the game and try again.`
        : "Back to normal. FPS and power go back the next time you start each game.",
    });
  }).finally(() => set({ busy: "" }));
}

export function change(
  patch: Partial<Record<"auto" | "reports" | "check" | "notify" | "updates" | Part, boolean>> &
    Partial<Record<"charger" | "tv", Preset | "same">> & { preset?: Preset },
) {
  return enqueue(async () => {
    await api.change(patch);
    await refresh();
    const [[key, value]] = Object.entries(patch);
    // Goes through the games that are set up, if any.
    if (!["reports", "check", "notify", "updates"].includes(key) && value !== false) void sweep(true);
  });
}

const NOW: Record<Situation, string> = { battery: "On battery", charger: "Charging", tv: "On a TV" };
const EVERY = 5000;
const SETTLE = 90000; // loading and shader building say nothing about how a game runs
let following = 0;

/** While a game runs: notices the charger and the TV, and lets the backend measure the frame rate. */
async function follow(appid: number, stopped: () => boolean, startedAs?: Situation) {
  const me = ++following; // one at a time: a newer game takes over
  const since = Date.now();
  let used = startedAs; // what it was set up for, not what's true by now: a charger can go in while it loads
  let seen: Situation | undefined;
  while (true) {
    await new Promise((r) => setTimeout(r, EVERY));
    if (stopped() || me !== following || !live(appid)) return;
    if (!handled(appid)) continue;
    try {
      const { now, told } = await api.tick(appid, Date.now() - since > SETTLE, currentLimit(appid));
      if (told) toast(status.data?.games.find((g) => g.appid === appid)?.name ?? "Legion Auto Settings", told);
      // Twice in a row, because screens and chargers flicker while they connect.
      if (now !== used && now === seen) {
        used = now;
        await enqueue(async () => {
          const { out, did } = await tune(appid, false);
          if (did && out.rec) {
            const later = out.graphics === "running" ? ". Graphics follow at the next start" : "";
            toast(`${out.name}: ${NOW[now]}`, `${summary(out)}${later}`);
          }
          await refresh();
        }, true);
      } else if (told) await enqueue(refresh);
      seen = now;
    } catch (e) {
      log("follow", e);
    }
  }
}

export function start(): () => void {
  let stopped = false;
  const unwatch = watch(
    // Launch pressed: last chance to set graphics and resolution before the game reads them. No network here.
    (id) => void enqueue(async () => handled(id) && (await tune(id, false)), true),
    (id) => {
      started.add(id);
      void enqueue(async () => {
        if (!handled(id)) await refresh(); // installed or changed since the last look
        if (!handled(id)) return undefined;
        const { out, did } = await tune(id, false);
        if (did) toast(out.name, out.active ? `Set to ${summary(out)}` : "Back to its original settings.");
        if (out.active) await api.begin(id);
        await refresh();
        return out.now;
      }, true).then((now) => !stopped && handled(id) && void follow(id, () => stopped, now));
    },
    // The first run creates the settings file, so this is when a new game's graphics get set.
    (id) => {
      started.delete(id);
      setTimeout(() => {
        if (stopped || !handled(id) || started.has(id)) return;
        void enqueue(async () => {
          const { out } = await tune(id, true);
          if (out.changed) toast(out.name, out.graphics_note);
          await refresh();
        });
      }, 5000);
    },
  );
  void enqueue(refresh);
  const first = setTimeout(() => enabled() && void sweep(true), 15000);
  return () => {
    stopped = true;
    clearTimeout(first);
    unwatch();
  };
}
