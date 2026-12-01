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

export type View = "home" | "devices" | "recordings" | "settings" | "account";

export interface CloudUser {
  id: string;
  email: string;
}

export interface CloudConfig {
  baseUrl: string;
}

export interface SessionOutcome {
  user: CloudUser;
  /** Set when the session is live but could not be saved to the keychain. */
  warning?: string;
}

export interface LoginOutcome {
  mfaRequired: boolean;
  mfaToken?: string;
  user?: CloudUser;
  /** Set when the session is live but could not be saved to the keychain. */
  warning?: string;
}
