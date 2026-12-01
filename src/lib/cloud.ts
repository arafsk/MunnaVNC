import { invoke } from "@tauri-apps/api/core";
import type { CloudConfig, CloudUser, LoginOutcome, SessionOutcome } from "../types";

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
};
