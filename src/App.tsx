import { useEffect, useRef, useState } from "react";
import type { AppInfo, Device, View } from "./types";
import { api } from "./lib/api";
import Home from "./pages/Home";
import Devices from "./pages/Devices";
import SettingsPage from "./pages/Settings";
import Session from "./pages/Session";
import Recordings from "./pages/Recordings";
import Account from "./pages/Account";

const NAV = [
  { id: "home", label: "Home", ico: "◎" },
  { id: "devices", label: "Devices", ico: "▤" },
  { id: "recordings", label: "Recordings", ico: "●" },
  { id: "account", label: "Account", ico: "◉" },
  { id: "settings", label: "Settings", ico: "⚙" },
] as const;

export default function App() {
  const [view, setView] = useState<View>("home");
  const [active, setActive] = useState<{
    device: Device;
    password?: string;
    viewOnly?: boolean;
    /** The cloud device to reach through the relay, when not connecting direct. */
    relayDeviceId?: string;
  } | null>(null);
  const [collapsed, setCollapsed] = useState(false);
  const [info, setInfo] = useState<AppInfo | null>(null);
  const [theme, setTheme] = useState<"dark" | "light">(
    () => (localStorage.getItem("rvnc.theme") as "dark" | "light") || "dark",
  );

  useEffect(() => {
    document.documentElement.dataset.theme = theme;
    localStorage.setItem("rvnc.theme", theme);
  }, [theme]);

  useEffect(() => {
    api.appInfo().then(setInfo).catch(() => setInfo(null));
    api
      .autoconnectTarget()
      .then((target) => {
        if (!target) return;
        const [host, rawPort] = target.split(":");
        const port = Number(rawPort) || 5900;
        setActive({
          device: {
            id: `auto-${host}-${port}`,
            name: `Auto ${host}:${port}`,
            host,
            port,
            group: null,
            status: "unknown",
            lastConnected: null,
          },
          password: import.meta.env.VITE_AUTOCONNECT_PASSWORD || undefined,
        });
      })
      .catch(() => {});
  }, []);

  // Dev hook: start the inbound listener headlessly so the whole path
  // (command -> capture -> RFB -> client) can be verified without a click.
  const serveHookRan = useRef(false);
  useEffect(() => {
    if (serveHookRan.current) return;
    serveHookRan.current = true;
    import("@tauri-apps/api/core")
      .then(({ invoke }) =>
        invoke<number | null>("autoserve_target").then(async (p) => {
          if (!p) return;
          try {
            const s = await invoke<{ port: number; running: boolean }>("server_start", {
              port: p,
              password: null,
              viewOnly: true,
              testPattern: false,
            });
            await invoke("debug_log", {
              message: `SERVER_STARTED port=${s.port} running=${s.running}`,
            });
          } catch (e) {
            await invoke("debug_log", { message: `SERVER_ERROR ${String(e)}` });
          }
        }),
      )
      .catch(() => {});
  }, []);

  const title =
    view === "home"
      ? "Home"
      : view === "devices"
        ? "Devices"
        : view === "recordings"
          ? "Recordings"
          : view === "account"
            ? "Account"
            : "Settings";

  return (
    <div className={collapsed ? "app collapsed" : "app"}>
      <aside className="sidebar">
        <div className="brand">
          <span className="brand-mark">M</span>
          {!collapsed && <span>MunnaVNC</span>}
        </div>

        {NAV.map((item) => (
          <button
            key={item.id}
            className={`nav-item${view === item.id ? " active" : ""}`}
            onClick={() => setView(item.id)}
            title={item.label}
          >
            <span className="ico">{item.ico}</span>
            {!collapsed && <span>{item.label}</span>}
          </button>
        ))}

        <div className="nav-spacer" />

        <div className="sidebar-foot">
          <button
            className="nav-item"
            onClick={() => setTheme(theme === "dark" ? "light" : "dark")}
            title="Toggle theme"
          >
            <span className="ico">{theme === "dark" ? "☾" : "☀"}</span>
            {!collapsed && <span>{theme === "dark" ? "Dark" : "Light"} mode</span>}
          </button>
          <button
            className="nav-item"
            onClick={() => setCollapsed(!collapsed)}
            title="Collapse sidebar"
          >
            <span className="ico">{collapsed ? "»" : "«"}</span>
            {!collapsed && <span>Collapse</span>}
          </button>
        </div>
      </aside>

      <div className="main">
        {active ? (
          <Session
            device={active.device}
            password={active.password}
            viewOnly={active.viewOnly}
            relayDeviceId={active.relayDeviceId}
            onClose={() => setActive(null)}
          />
        ) : (
          <>
            <header className="topbar">
              <h1>{title}</h1>
              {info && (
                <span className="sub">
                  v{info.version} · {info.platform}/{info.arch}
                </span>
              )}
              <div className="topbar-actions">
                {view !== "devices" && (
                  <button className="btn btn-primary" onClick={() => setView("devices")}>
                    Connect to a device
                  </button>
                )}
              </div>
            </header>

            <div className="content">
              {view === "home" && <Home onGoDevices={() => setView("devices")} info={info} />}
              {view === "devices" && (
                <Devices
                  onConnect={(d, password, viewOnly, relayDeviceId) =>
                    setActive({ device: d, password, viewOnly, relayDeviceId })
                  }
                  onGoAccount={() => setView("account")}
                />
              )}
              {view === "recordings" && <Recordings />}
              {view === "account" && <Account />}
              {view === "settings" && <SettingsPage />}
            </div>
          </>
        )}
      </div>
    </div>
  );
}
