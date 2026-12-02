import { invoke } from "@tauri-apps/api/core";
import type {
  CloudConfig,
  CloudDevice,
  CloudUser,
  DevicePermission,
  DeviceShare,
  LoginOutcome,
  RelaySession,
  SessionOutcome,
  Team,
  TeamDetail,
  TeamMember,
} from "../types";

/** Typed wrappers over the account commands. */
export const cloud = {
  config: () => invoke<CloudConfig>("cloud_config"),

  setBaseUrl: (baseUrl: string) =>
    invoke<CloudConfig>("cloud_set_base_url", { baseUrl }),

  /** Point the app at a relay. The URL is configuration, like the backend. */
  setRelayUrl: (relayUrl: string) =>
    invoke<CloudConfig>("cloud_set_relay_url", { relayUrl }),

  login: (email: string, password: string) =>
    invoke<LoginOutcome>("auth_login", { email, password }),

  mfaLogin: (mfaToken: string, code: string) =>
    invoke<SessionOutcome>("auth_mfa_login", { mfaToken, code }),

  me: () => invoke<CloudUser | null>("auth_me"),

  refresh: () => invoke<SessionOutcome>("auth_refresh"),

  logout: () => invoke<void>("auth_logout"),

  // --- cloud device registry (owned + shared) ---

  /**
   * The devices in the registry, or `null` when nobody is signed in.
   *
   * `null` is the signed-out signal; a failure is an exception, so the UI can
   * keep the last good list instead of showing an empty registry.
   */
  listDevices: () => invoke<CloudDevice[] | null>("cloud_devices"),

  createDevice: (name: string, host: string, port: number) =>
    invoke<CloudDevice>("cloud_device_create", { name, host, port }),

  updateDevice: (id: string, name: string, host: string, port: number) =>
    invoke<CloudDevice>("cloud_device_update", { id, name, host, port }),

  deleteDevice: (id: string) => invoke<void>("cloud_device_delete", { id }),

  /** Grant access. `orgId` picks the team the grant is bound to. */
  shareDevice: (
    id: string,
    email: string,
    permission: DevicePermission,
    orgId?: string,
  ) => invoke<void>("cloud_device_share", { id, email, permission, orgId }),

  deviceShares: (id: string) => invoke<DeviceShare[]>("cloud_device_shares", { id }),

  updateShare: (id: string, userId: string, permission: DevicePermission) =>
    invoke<void>("cloud_device_update_share", { id, userId, permission }),

  revokeShare: (id: string, userId: string) =>
    invoke<void>("cloud_device_revoke_share", { id, userId }),

  // --- relay pairing ---

  /**
   * The device half of a relay session: this machine offering itself.
   *
   * The owner only. The backend rotates the channel every time, so a channel
   * is good for one session.
   */
  relayOffer: (id: string) => invoke<RelaySession>("cloud_relay_offer", { id }),

  /**
   * The viewer half of a relay session.
   *
   * Only somebody with a live grant gets one: the grant is the permission.
   */
  relayTicket: (id: string) => invoke<RelaySession>("cloud_relay_ticket", { id }),

  // --- teams ---

  listTeams: () => invoke<Team[]>("cloud_teams"),

  createTeam: (name: string) => invoke<Team>("cloud_team_create", { name }),

  teamDetail: (id: string) => invoke<TeamDetail>("cloud_team_detail", { id }),

  addTeamMember: (id: string, email: string, role?: string) =>
    invoke<TeamMember>("cloud_team_add_member", { id, email, role }),

  removeTeamMember: (id: string, userId: string) =>
    invoke<void>("cloud_team_remove_member", { id, userId }),
};
