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
  /** The relay that pairs the two ends of a session. */
  relayUrl: string;
}

export type DevicePermission = "view" | "control";

/** A device in the account backend's registry, owned or shared. */
export interface CloudDevice {
  id: string;
  name: string;
  host: string;
  port: number;
  ownerId: string;
  ownerEmail: string;
  /** `owner`, or the permission granted to the signed-in user. */
  role: string;
}

/**
 * Whether a session opened on this device must not send input.
 *
 * Fails closed: only an explicit `control` or `owner` grant allows input, so
 * an unknown role from the backend cannot be amplified into control.
 */
export function isViewOnlyRole(role: string): boolean {
  return role !== "control" && role !== "owner";
}

export interface DeviceShare {
  userId: string;
  email: string;
  permission: DevicePermission;
  /** The team the grant was made through. */
  orgId: string;
  /** The team's name, when the backend can still resolve it. */
  orgName?: string | null;
  /** Whether the grant still grants access. */
  active: boolean;
}

/** A team (organization) the signed-in user belongs to. */
export interface Team {
  id: string;
  name: string;
  /** The signed-in user's role: `owner`, `admin` or `member`. */
  role: string;
  createdAt: number;
}

export interface TeamMember {
  userId: string;
  email: string;
  role: string;
}

/** A team with its member list. */
export interface TeamDetail {
  id: string;
  name: string;
  role: string;
  members: TeamMember[];
}

export interface SessionOutcome {
  user: CloudUser;
  /** Set when the session is live but could not be saved to the keychain. */
  warning?: string;
}

/**
 * One half of a relay channel.
 *
 * The backend mints these and the relay verifies them; the app never sees
 * them in the normal flow, because the ticket is fetched in Rust.
 */
export interface RelayHalf {
  /** The channel both sides of the session meet on. */
  channel: string;
  /** The signed ticket that opens one half of the channel. */
  ticket: string;
  /** Which half this ticket opens: `device` or `viewer`. */
  side: string;
  /** Unix seconds after which the ticket is dead. */
  expiresAt: number;
}

/**
 * A relay session: the session's own half, and the control half beside it.
 *
 * Chat and file transfer are a separate stream from the screen, so they get
 * their own channel.
 */
export interface RelaySession {
  /** The channel the session itself meets on. */
  channel: string;
  /** The signed ticket that opens this half of the channel. */
  ticket: string;
  /** Which half this ticket opens: `device` or `viewer`. */
  side: string;
  /** Unix seconds after which the ticket is dead. */
  expiresAt: number;
  /** The control half of the same session, when the backend mints one. */
  control?: RelayHalf | null;
}

export interface LoginOutcome {
  mfaRequired: boolean;
  mfaToken?: string;
  user?: CloudUser;
  /** Set when the session is live but could not be saved to the keychain. */
  warning?: string;
}
