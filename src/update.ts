// Keeps the plugin up to date. The backend finds, downloads and checks a new version; Decky installs
// it. Decky asks before it replaces any plugin, and that question is left to the player.
import { callable } from "@decky/api";
import { useEffect, useState } from "react";
import { getStatus, toast } from "./auto";
import { runningApp } from "./steam";

const NAME = "Legion Auto Settings"; // as in plugin.json: Decky finds the version to replace by it
const UPDATE = 2; // Decky's InstallType
const DOWNGRADE = 3;

interface Info {
  current: string;
  latest: string;
  newer: boolean;
  soon: boolean; // published, but GitHub is still adding the file
  offered: boolean;
  previous: string;
  error: string;
}
const api = {
  check: callable<[force: boolean], Info>("check_update"),
  info: callable<[], Info>("update_info"),
  prepare: callable<[back: boolean], { path?: string; sha256?: string; version?: string; error?: string }>("prepare_update"),
  offered: callable<[], void>("update_offered"),
};

export interface UpdateStatus {
  info: Info | null;
  busy: "" | "checking" | "downloading" | "back";
  checked: string; // what the button found
  installing: string; // how the update itself is going
  back: string; // how going back is going
}
let status: UpdateStatus = { info: null, busy: "", checked: "", installing: "", back: "" };
const listeners = new Set<(s: UpdateStatus) => void>();
const set = (patch: Partial<UpdateStatus>) => {
  status = { ...status, ...patch };
  listeners.forEach((l) => l(status));
};
export function useUpdate(): UpdateStatus {
  const [s, setS] = useState(status);
  useEffect(() => {
    listeners.add(setS);
    setS(status);
    return () => void listeners.delete(setS);
  }, []);
  return s;
}

export async function loadUpdateInfo(): Promise<void> {
  try {
    const info = await api.info();
    if (!status.busy) set({ info });
  } catch (e) {
    console.warn("[Legion Auto Settings]", e); // the backend is still starting
  }
}

/** The button asks GitHub every time, the timer at most every few hours. */
export async function checkForUpdate(force = true): Promise<Info | null> {
  if (status.busy) return status.info;
  set({ busy: "checking", checked: "" });
  try {
    const info = await api.check(force);
    const found = info.newer
      ? `Version ${info.latest} is ready. The button is at the top.`
      : info.soon
        ? `Version ${info.latest} is almost ready. Check again in a few minutes.`
        : "You have the newest version.";
    set({ info, checked: force ? info.error || found : "" });
    return info;
  } catch {
    if (force) set({ checked: "The check didn't work. Try again later." });
    return null;
  } finally {
    set({ busy: "" });
  }
}

/** Hands Decky the newer version, or with `back` the one before this. */
export async function installUpdate({ back = false, byItself = false } = {}): Promise<void> {
  if (status.busy) return;
  const say = (text: string) => set(back ? { back: text } : { installing: text });
  set({ busy: back ? "back" : "downloading" });
  say("");
  try {
    const file = await api.prepare(back);
    if (file.error || !file.path) return say(file.error ?? "The download didn't work. Try again later.");
    if (byItself && runningApp()) return; // a game started meanwhile, so next time
    if (byItself) toast(NAME, `Version ${file.version} is ready.`);
    // The same call Decky's own store makes. A local file, because it's the one that was checked.
    await (window as any).DeckyBackend.call("utilities/install_plugin", `file://${file.path}`, NAME, file.version, file.sha256, back ? DOWNGRADE : UPDATE);
    await api.offered();
    say("Confirm in Decky's window. Your settings are kept.");
  } catch (e) {
    console.error("[Legion Auto Settings]", e);
    say("Decky didn't take it. Download the ZIP from GitHub and install it by hand.");
  } finally {
    set({ busy: "" });
  }
}

/** By itself: looks for a new version, and brings up Decky's question once, never during a game. */
export async function autoUpdate(): Promise<void> {
  if (!getStatus().data?.settings.updates) return;
  const info = await checkForUpdate(false);
  if (!info?.newer || info.offered || runningApp()) return;
  await installUpdate({ byItself: true });
}

const SOON = 60_000; // let Steam settle and the network come up
const OFTEN = 30 * 60_000; // the backend only asks GitHub every six hours; this also catches the end of a game

export function startUpdates(): () => void {
  const known = setTimeout(() => void loadUpdateInfo(), 3000);
  const first = setTimeout(() => void autoUpdate(), SOON);
  const again = setInterval(() => void autoUpdate(), OFTEN);
  return () => {
    clearTimeout(known);
    clearTimeout(first);
    clearInterval(again);
  };
}
