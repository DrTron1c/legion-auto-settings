// Sets Steam's own per-game settings: frame limit, power limit (TDP) and game resolution.
// These are the same controls as Quick Access > Performance and a game's Properties, so the
// results show up there and can be changed there. Steam doesn't document them, so every value is
// read back after it's written, and anything Steam doesn't offer is left alone.

export interface PerfJob {
  sig: string;
  fps: number | null;
  tdp: number | null;
  values?: Values | null; // what the player had set under this preset before, used as it is
}
type Values = Record<string, number | boolean>;
export interface PerfOld {
  profile: boolean; // was "Use per-game profile" on before
  values: Values;
}
export interface PerfResult {
  status: "ok" | "gone" | "unsupported" | "failed";
  old: PerfOld;
  wrote: Values;
  before: Values | null; // what the game's own profile held, null if it had none
  note: string;
}
export interface Limits {
  is_tdp_limit_available?: boolean;
  tdp_limit_min?: number;
  tdp_limit_max?: number;
  is_app_refresh_rate_supported?: boolean;
  active_display_info?: { supported_frame_rates?: number[]; is_external?: boolean };
}

// Field numbers in Steam's client settings message.
const FIELDS = {
  gamescope_app_target_framerate: 21002,
  gamescope_disable_framelimit: 21004,
  steamos_tdp_limit_enabled: 22001,
  steamos_tdp_limit: 22002,
} as const;
type Field = keyof typeof FIELDS;

function varint(n: number): number[] {
  const out: number[] = [];
  while (n >= 128) {
    out.push((n % 128) | 128);
    n = Math.floor(n / 128);
  }
  out.push(n);
  return out;
}

export function encode(field: Field, value: number | boolean): string {
  return btoa(String.fromCharCode(...varint(FIELDS[field] * 8), ...varint(Number(value))));
}

/** The closest frame limit the screen offers. Steam lists 30 and 60 on every Legion Go we know of. */
export function nearestRate(fps: number, rates: number[] | undefined): number {
  if (!rates?.length || rates.includes(fps)) return fps;
  return [...rates].sort((a, b) => Math.abs(a - fps) - Math.abs(b - fps) || b - a)[0];
}

type Host = any; // Steam's window: SystemPerfStore, settingsStore, SteamClient
const sleep = (ms: number) => new Promise((r) => setTimeout(r, ms));

async function until(test: () => boolean, ms: number, step = 100): Promise<boolean> {
  for (let t = 0; t < ms; t += step) {
    if (test()) return true;
    await sleep(step);
  }
  return test();
}

const settings = (host: Host): Record<string, any> => host.settingsStore?.clientSettings ?? {};

/** True while `appid` is the game Steam's performance menu is acting on. */
const isCurrent = (host: Host, appid: number) => String(host.SystemPerfStore?.nCurrentGameID) === String(appid);
const hasProfile = (host: Host, appid: number) =>
  isCurrent(host, appid) && String(host.SystemPerfStore?.nActiveProfileGameID) === String(appid);

async function put(host: Host, appid: number, field: Field, value: number | boolean): Promise<boolean> {
  // Steam applies these to whichever profile is active, so check again before every single write:
  // if the game just closed, this would land in the profile shared by all games.
  if (!hasProfile(host, appid)) return false;
  if (settings(host)[field] === value) return true;
  await host.SteamClient.Settings.SetSetting(encode(field, value));
  return until(() => settings(host)[field] === value, 3000);
}

export async function applyPerf(appid: number, job: PerfJob, limits: Limits, host: Host = window): Promise<PerfResult> {
  const old: PerfOld = { profile: true, values: {} };
  const wrote: Values = {};
  let before: Values | null = null;
  const result = (status: PerfResult["status"], note = ""): PerfResult => ({ status, old, wrote, before, note });
  const store = host.SystemPerfStore;
  if (!store || typeof store.SetGameSpecificProfileEnabled !== "function" || !host.SteamClient?.Settings?.SetSetting)
    return result("unsupported", "This version of Steam has no per-game performance profile.");
  if (!(await until(() => isCurrent(host, appid), 30000, 250))) return result("gone");

  const notes: string[] = [];
  const writes: [Field, number | boolean][] = [];
  const now = settings(host);
  if (job.values) {
    for (const [field, value] of Object.entries(job.values)) if (field in FIELDS) writes.push([field as Field, value]);
  } else if (job.fps) {
    if (now.gamescope_enable_app_target_framerate === false || limits.is_app_refresh_rate_supported === false)
      notes.push("Steam offers no frame limit here.");
    else {
      const fps = nearestRate(job.fps, limits.active_display_info?.supported_frame_rates);
      if (fps !== job.fps) notes.push(`Frame limit set to ${fps}, the closest this screen offers.`);
      writes.push(["gamescope_disable_framelimit", false], ["gamescope_app_target_framerate", fps]);
    }
  }
  if (job.tdp && !job.values) {
    if (limits.is_tdp_limit_available === false) notes.push("Steam offers no power limit here.");
    else {
      const lo = limits.tdp_limit_min || job.tdp;
      const hi = limits.tdp_limit_max || job.tdp;
      const watts = Math.max(lo, Math.min(hi, job.tdp));
      writes.push(["steamos_tdp_limit", watts], ["steamos_tdp_limit_enabled", true]);
    }
  }
  if (!writes.length) return result("unsupported", notes.join(" "));

  old.profile = hasProfile(host, appid);
  if (!old.profile) {
    await store.SetGameSpecificProfileEnabled(true);
    if (!(await until(() => hasProfile(host, appid), 5000)))
      return result(isCurrent(host, appid) ? "failed" : "gone", "Steam didn't switch on the per-game profile.");
    await sleep(400); // the new profile's values arrive just after the switch
  }
  const found = settings(host);
  for (const [field] of writes)
    if (typeof found[field] === "number" || typeof found[field] === "boolean") old.values[field] = found[field];
  if (old.profile) {
    before = {};
    for (const field in FIELDS) if (found[field] !== undefined) before[field] = found[field];
  }
  for (const [field, value] of writes) {
    if (!(await put(host, appid, field, value)))
      return result(isCurrent(host, appid) ? "failed" : "gone", "Steam didn't take the new value.");
    wrote[field] = value;
  }
  await sleep(1000);
  const kept = writes.every(([f, v]) => settings(host)[f] === v);
  return kept ? result("ok", notes.join(" ")) : result("failed", "Something else changed the values back.");
}

/** The frame limit in force for this game, 0 for none, null when it can't be read. */
export function currentLimit(appid: number, host: Host = window): number | null {
  const s = settings(host);
  if (!hasProfile(host, appid) || typeof s.gamescope_app_target_framerate !== "number") return null;
  return s.gamescope_disable_framelimit ? 0 : s.gamescope_app_target_framerate;
}

export async function restorePerf(appid: number, old: PerfOld, host: Host = window): Promise<boolean> {
  if (!(await until(() => isCurrent(host, appid), 30000, 250))) return false;
  if (!hasProfile(host, appid)) return true; // switched off by hand since: nothing of ours is active
  const order = Object.entries(old.values) as [Field, number | boolean][];
  for (const [field, value] of order) if (field in FIELDS && !(await put(host, appid, field, value))) return false;
  if (old.profile) return true;
  await host.SystemPerfStore.SetGameSpecificProfileEnabled(false);
  return until(() => !hasProfile(host, appid), 5000);
}
