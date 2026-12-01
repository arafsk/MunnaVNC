export type DeviceStatus = "online" | "offline" | "unknown";

export interface Device {
  id: string;
  name: string;
  host: string;
  port: number;
  group: string | null;
  status: DeviceStatus;
  lastConnected: string | null;
}

export interface OutboundSettings {
  scaling: "fit" | "actual" | "stretch";
  colourLevel: "full" | "medium" | "low";
  viewOnly: boolean;
  shareClipboard: boolean;
}

export interface InboundSettings {
  enabled: boolean;
  mode: "service" | "user" | "virtual";
  allowViewOnly: boolean;
  requireApproval: boolean;
}

export interface Settings {
  outbound: OutboundSettings;
  inbound: InboundSettings;
}

export interface AppInfo {
  name: string;
  version: string;
  platform: string;
  arch: string;
  engine: string;
}

export type View = "home" | "devices" | "settings" | "recordings";
