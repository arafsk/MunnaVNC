import { invoke } from "@tauri-apps/api/core";
import type { Device } from "../types";

export interface VncStatus {
  connected: boolean;
  width: number;
  height: number;
  version: number;
  serverName: string;
}

export interface InputEvent {
  kind: "pointer" | "key" | "text";
  x?: number;
  y?: number;
  buttons?: number;
  key?: number;
  down?: boolean;
  text?: string;
}

export interface RecordingMeta {
  width: number;
  height: number;
  frameCount: number;
  deltasMs: number[];
}

export const vnc = {
  connect: (id: string, host: string, port: number, password?: string) =>
    invoke<VncStatus>("vnc_connect", { id, host, port, password: password ?? null }),

  /**
   * Connect through the relay.
   *
   * Both ends dial out, so neither the viewer nor the machine being shared
   * needs an open port. The pairing ticket is fetched in Rust, so the
   * account token never reaches the webview.
   */
  connectRelay: (id: string, deviceId: string, password?: string) =>
    invoke<VncStatus>("vnc_connect_relay", {
      id,
      deviceId,
      password: password ?? null,
    }),

  status: (id: string) => invoke<VncStatus>("vnc_status", { id }),

  /** Raw RGBA8 bytes for the current framebuffer. */
  frame: async (id: string): Promise<Uint8ClampedArray> => {
    const buf = (await invoke("vnc_frame", { id })) as ArrayBuffer | number[];
    if (buf instanceof ArrayBuffer) return new Uint8ClampedArray(buf);
    return new Uint8ClampedArray(Uint8Array.from(buf as number[]).buffer);
  },

  input: (id: string, event: InputEvent) => invoke<void>("vnc_input", { id, event }),

  disconnect: (id: string) => invoke<void>("vnc_disconnect", { id }),

  /** Dev hook: diagnostics from a headless run. */
  log: (message: string) => invoke<void>("debug_log", { message }),

  chatSend: (id: string, text: string) => invoke<void>("chat_send", { id, text }),

  fileSendPath: (id: string, path: string) =>
    invoke<string>("file_send_path", { id, path }),

  recordStart: (id: string) => invoke<string>("record_start", { id }),

  recordStop: (id: string) => invoke<string>("record_stop", { id }),

  recordings: () => invoke<string[]>("recording_list"),

  recordingLoad: (path: string) =>
    invoke<RecordingMeta>("recording_load", { path }),

  recordingFrame: async (path: string, index: number): Promise<Uint8ClampedArray> => {
    const buf = (await invoke("recording_frame", { path, index })) as
      | ArrayBuffer
      | number[];
    if (buf instanceof ArrayBuffer) return new Uint8ClampedArray(buf);
    return new Uint8ClampedArray(Uint8Array.from(buf as number[]).buffer);
  },

  recordingUnload: (path: string) => invoke<void>("recording_unload", { path }),
};

export function sessionIdFor(device: Device): string {
  return `session-${device.id}`;
}
