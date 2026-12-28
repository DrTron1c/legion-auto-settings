// Reads from and hooks into the Steam client. Undocumented, so everything here can fail quietly.
import * as DFL from "@decky/ui";
import type { Limits } from "./perf";

export interface ResolutionOld {
  value: string;
  internal: boolean | null; // "Set resolution for internal display", null when Steam doesn't have it
}

const w = window as any;
const services = new Map<string, any>();

function find(name: string): any {
  const test = (v: any) => v?.GetStateHandler?.name === name && typeof v.GetState === "function";
  // Since late 2026 Steam keeps these services private to its main file. Newer Decky versions can look in there.
  if (typeof DFL.findVar === "function") return DFL.findVar(test);
  return DFL.findModuleChild((m: any) => {
    if (!m || typeof m !== "object") return undefined;
    for (const key in m) {
      try {
        if (test(m[key])) return m[key];
      } catch {
        // some exports throw when read
      }
    }
    return undefined;
  });
}

async function state(name: string): Promise<object> {
  try {
    if (!services.has(name)) {
      const found = find(name);
      if (!found) return {};
      services.set(name, found);
    }
    const reply = await Promise.race([
      services.get(name).GetState({}),
      new Promise<null>((r) => setTimeout(() => r(null), 2000)),
    ]);
    return reply?.BSuccess() ? (reply.Body().toObject().state ?? {}) : {};
  } catch {
    services.delete(name);
    return {};
  }
}

/** What the screen and the power controls allow right now. Empty when Steam won't say: the
 * recommendations are already within what the device can do, so they're used as they are. */
export async function limits(): Promise<Limits> {
  const [display, manager] = await Promise.all([state("Gamescope.GetState#1"), state("SteamOSManager.GetState#1")]);
  return { ...display, ...manager };
}

function details(appid: number): Promise<any> {
  return new Promise((resolve, reject) => {
    const timer = setTimeout(() => reject(new Error("Steam didn't return the game's details")), 5000);
    const reg = w.SteamClient.Apps.RegisterForAppDetails(appid, (d: any) => {
      clearTimeout(timer);
      setTimeout(() => reg.unregister());
      resolve(d);
    });
  });
}

/** Game Properties > Game resolution. Applies from the next launch. */
export async function setResolution(appid: number, value: string, internal: boolean | null = true): Promise<ResolutionOld> {
  const d = await details(appid);
  const has = typeof d.bOverrideInternalResolution === "boolean";
  const old = { value: d.strResolutionOverride || "Default", internal: has ? d.bOverrideInternalResolution : null };
  if (old.value !== value) w.SteamClient.Apps.SetAppResolutionOverride(appid, value);
  // Without this, Steam uses the resolution on external screens only. There's no "set", only a toggle.
  if (has && internal !== null && d.bOverrideInternalResolution !== internal)
    w.SteamClient.Apps.ToggleOverrideResolutionForInternalDisplay?.(appid);
  return old;
}

export function runningApp(): number {
  try {
    return Number(DFL.Router.MainRunningApp?.appid) || 0;
  } catch {
    return 0;
  }
}

export function lastPlayed(appid: number): number {
  try {
    return w.appStore?.GetAppOverviewByAppID(appid)?.rt_last_time_played ?? 0;
  } catch {
    return 0;
  }
}

/** Steam's id for a store game. Non-Steam shortcuts have much larger ones and aren't handled. */
export const isStoreApp = (id: number) => Number.isInteger(id) && id > 0 && id < 2 ** 31 && id !== 769;

export function watch(onLaunch: (id: number) => void, onStart: (id: number) => void, onEnd: (id: number) => void) {
  const regs: { unregister(): void }[] = [];
  const add = (make: () => any) => {
    try {
      const reg = make();
      if (reg?.unregister) regs.push(reg);
    } catch (e) {
      console.error("[Legion Auto Settings]", e);
    }
  };
  add(() =>
    w.SteamClient.Apps.RegisterForGameActionStart((_: number, gameid: string) => {
      const id = Number(gameid);
      if (isStoreApp(id)) onLaunch(id);
    }),
  );
  add(() =>
    w.SteamClient.GameSessions.RegisterForAppLifetimeNotifications((n: any) => {
      const id = Number(n.unAppID);
      if (isStoreApp(id)) (n.bRunning ? onStart : onEnd)(id);
    }),
  );
  return () => regs.forEach((r) => r.unregister());
}
