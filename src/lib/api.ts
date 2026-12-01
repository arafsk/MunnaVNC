import { invoke } from "@tauri-apps/api/core";
import type { AppInfo, Device, Settings } from "../types";

/** Thin typed wrapper over the Rust command surface. */
export const api = {
  appInfo: () => invoke<AppInfo>("app_info"),

  listDevices: () => invoke<Device[]>("list_devices"),

  upsertDevice: (device: Device) =>
    invoke<Device[]>("upsert_device", { device }),

  deleteDevice: (id: string) => invoke<Device[]>("delete_device", { id }),

  probeDevice: (id: string) => invoke<Device>("probe_device", { id }),

  getSettings: () => invoke<Settings>("get_settings"),

  saveSettings: (settings: Settings) =>
    invoke<Settings>("save_settings", { settings }),

  connectDevice: (id: string) => invoke<string>("connect_device", { id }),

  autoconnectTarget: () => invoke<string | null>("autoconnect_target"),

  debugLog: (message: string) => invoke<void>("debug_log", { message }),
};

export function newId(): string {
  return crypto.randomUUID();
}

export function formatError(e: unknown): string {
  if (typeof e === "string") return e;
  if (e instanceof Error) return e.message;
  return JSON.stringify(e);
}
