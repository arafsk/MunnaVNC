import { invoke } from "@tauri-apps/api/core";
import type {
  CloudConfig,
  CloudDevice,
  CloudUser,
  DevicePermission,
  DeviceShare,
  LoginOutcome,
  SessionOutcome,
} from "../types";

/** Typed wrappers over the account commands. */
export const cloud = {
  config: () => invoke<CloudConfig>("cloud_config"),

  setBaseUrl: (baseUrl: string) =>
    invoke<CloudConfig>("cloud_set_base_url", { baseUrl }),

  login: (email: string, password: string) =>
    invoke<LoginOutcome>("auth_login", { email, password }),

  mfaLogin: (mfaToken: string, code: string) =>
    invoke<SessionOutcome>("auth_mfa_login", { mfaToken, code }),

  me: () => invoke<CloudUser | null>("auth_me"),

  refresh: () => invoke<SessionOutcome>("auth_refresh"),

  logout: () => invoke<void>("auth_logout"),

  // --- cloud device registry (owned + shared) ---

  devices: () => invoke<CloudDevice[]>("cloud_devices"),

  createDevice: (name: string, host: string, port: number) =>
    invoke<CloudDevice>("cloud_device_create", { name, host, port }),

  updateDevice: (id: string, name: string, host: string, port: number) =>
    invoke<CloudDevice>("cloud_device_update", { id, name, host, port }),

  deleteDevice: (id: string) => invoke<void>("cloud_device_delete", { id }),

  shareDevice: (id: string, email: string, permission: DevicePermission) =>
    invoke<void>("cloud_device_share", { id, email, permission }),

  shares: (id: string) => invoke<DeviceShare[]>("cloud_device_shares", { id }),

  updateShare: (id: string, userId: string, permission: DevicePermission) =>
    invoke<void>("cloud_device_update_share", { id, userId, permission }),

  revokeShare: (id: string, userId: string) =>
    invoke<void>("cloud_device_revoke_share", { id, userId }),
};
