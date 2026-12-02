import { useEffect, useState } from "react";
import { invoke } from "@tauri-apps/api/core";
import type { CloudDevice } from "../types";
import { cloud } from "../lib/cloud";

export interface ServerStatus {
  running: boolean;
  port: number;
  clients: number;
  lastError: string | null;
  /** How the machine is reachable: `tcp` or `relay`. */
  mode: string;
  /** The relay channel currently on offer, when sharing over the relay. */
  relayChannel: string | null;
}

const svc = {
  start: (port: number, password: string | null, viewOnly: boolean, testPattern: boolean) =>
    invoke<ServerStatus>("server_start", { port, password, viewOnly, testPattern }),
  /** Share this machine through the relay, as the given account device. */
  startRelay: (
    deviceId: string,
    password: string | null,
    viewOnly: boolean,
    testPattern: boolean,
  ) =>
    invoke<ServerStatus>("server_start_relay", {
      deviceId,
      password,
      viewOnly,
      testPattern,
    }),
  stop: () => invoke<ServerStatus>("server_stop"),
  status: () => invoke<ServerStatus>("server_status"),
};

export default function ServerPanel() {
  const [port, setPort] = useState(5900);
  const [password, setPassword] = useState("");
  const [viewOnly, setViewOnly] = useState(false);
  const [testPattern, setTestPattern] = useState(false);
  const [status, setStatus] = useState<ServerStatus | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [chat, setChat] = useState<Array<{ from: string; text: string; ts: number }>>([]);
  const [downloads, setDownloads] = useState<string[]>([]);

  // --- sharing through the relay ---
  /** The devices this account owns; one of them is "this machine". */
  const [owned, setOwned] = useState<CloudDevice[]>([]);
  const [shareAs, setShareAs] = useState("");
  const [signedIn, setSignedIn] = useState<boolean | null>(null);

  useEffect(() => {
    svc.status().then(setStatus).catch(() => {});
    const id = setInterval(() => {
      svc.status().then(setStatus).catch(() => {});
      invoke<typeof chat>("chat_history").then(setChat).catch(() => {});
      invoke<string[]>("server_downloads").then(setDownloads).catch(() => {});
    }, 2000);
    return () => clearInterval(id);
  }, []);

  useEffect(() => {
    cloud
      .listDevices()
      .then((list) => {
        if (!list) {
          setSignedIn(false);
          setOwned([]);
          return;
        }
        setSignedIn(true);
        const mine = list.filter((d) => d.role === "owner");
        setOwned(mine);
        setShareAs((cur) => cur || (mine[0]?.id ?? ""));
      })
      .catch(() => {
        // A failed fetch never empties the list; the error shows in the panel.
      });
  }, []);

  async function start() {
    setBusy(true);
    setError(null);
    try {
      setStatus(await svc.start(port, password || null, viewOnly, testPattern));
    } catch (e) {
      setError(String(e));
    } finally {
      setBusy(false);
    }
  }

  async function startRelay() {
    setBusy(true);
    setError(null);
    try {
      setStatus(await svc.startRelay(shareAs, password || null, viewOnly, testPattern));
    } catch (e) {
      setError(String(e));
    } finally {
      setBusy(false);
    }
  }

  async function stop() {
    setBusy(true);
    setError(null);
    try {
      setStatus(await svc.stop());
    } catch (e) {
      setError(String(e));
    } finally {
      setBusy(false);
    }
  }

  const running = status?.running ?? false;
  const overRelay = status?.mode === "relay";

  return (
    <section className="panel">
      <h2>Serve this machine</h2>

      <div className="settings-row">
        <div>
          <div className="label">Port</div>
          <div className="hint">Binds 127.0.0.1 only — not exposed to the LAN</div>
        </div>
        <input
          className="input"
          style={{ width: 100 }}
          type="number"
          value={port}
          disabled={running}
          onChange={(e) => setPort(Number(e.target.value) || 5900)}
        />
      </div>

      <div className="settings-row">
        <div>
          <div className="label">VNC password</div>
          <div className="hint">Empty means no authentication</div>
        </div>
        <input
          className="input"
          style={{ width: 160 }}
          type="password"
          value={password}
          disabled={running}
          placeholder="optional"
          onChange={(e) => setPassword(e.target.value)}
        />
      </div>

      <div className="settings-row">
        <div>
          <div className="label">View only</div>
          <div className="hint">Accept connections but never inject input</div>
        </div>
        <input
          type="checkbox"
          checked={viewOnly}
          disabled={running}
          onChange={(e) => setViewOnly(e.target.checked)}
        />
      </div>

      <div className="settings-row">
        <div>
          <div className="label">Test pattern instead of the screen</div>
          <div className="hint">
            Useful when macOS screen-recording permission is denied
          </div>
        </div>
        <input
          type="checkbox"
          checked={testPattern}
          disabled={running}
          onChange={(e) => setTestPattern(e.target.checked)}
        />
      </div>

      {error && <div className="error" style={{ marginTop: 8 }}>{error}</div>}

      {status && (
        <p style={{ fontSize: 12, color: "var(--muted)", marginBottom: 8 }}>
          {running
            ? overRelay
              ? `Shared through the relay${status.relayChannel ? ` · channel ${status.relayChannel.slice(0, 8)}…` : ""} · ${status.clients} client(s)`
              : `Listening on port ${status.port} · ${status.clients} client(s)`
            : "Not listening"}
          {status.lastError ? ` · last error: ${status.lastError}` : ""}
        </p>
      )}

      {chat.length > 0 && (
        <div style={{ marginBottom: 10 }}>
          <div className="hint" style={{ marginBottom: 4 }}>
            Received chat
          </div>
          <div className="chat-list" style={{ maxHeight: 120, padding: 0 }}>
            {chat.map((m, i) => (
              <div key={i} className="chat-msg">
                <strong style={{ fontSize: 11, color: "var(--muted)" }}>{m.from}</strong>{" "}
                {m.text}
              </div>
            ))}
          </div>
        </div>
      )}

      {downloads.length > 0 && (
        <div style={{ marginBottom: 10 }}>
          <div className="hint" style={{ marginBottom: 4 }}>
            Received files
          </div>
          <ul className="mono" style={{ margin: 0, paddingLeft: 16, fontSize: 11 }}>
            {downloads.map((d) => (
              <li key={d}>{d}</li>
            ))}
          </ul>
        </div>
      )}

      <div style={{ display: "flex", gap: 8 }}>
        {running ? (
          <button className="btn btn-danger" disabled={busy} onClick={stop}>
            Stop server
          </button>
        ) : (
          <button className="btn btn-primary" disabled={busy} onClick={start}>
            Start server
          </button>
        )}
      </div>

      <div
        style={{
          marginTop: 18,
          paddingTop: 14,
          borderTop: "1px solid var(--line)",
        }}
      >
        <h2 style={{ marginTop: 0 }}>Share this machine</h2>
        <p style={{ marginTop: 0, color: "var(--muted)", fontSize: 13 }}>
          Reachability is not the point here: the machine dials out to the relay and
          so does the viewer, so neither side needs an open port. Your teammate picks
          this machine from their device list.
        </p>

        {signedIn === false && (
          <p style={{ fontSize: 12, color: "var(--muted)" }}>
            Sign in on the Account page to share this machine.
          </p>
        )}

        {signedIn && owned.length === 0 && (
          <p style={{ fontSize: 12, color: "var(--muted)" }}>
            You have no devices in your account yet. Add one on the Devices page —
            it is the name your teammate sees.
          </p>
        )}

        {owned.length > 0 && (
          <>
            <div className="settings-row">
              <div>
                <div className="label">This machine is</div>
                <div className="hint">The account device your teammates connect to</div>
              </div>
              <select
                className="input"
                style={{ width: 200 }}
                value={shareAs}
                disabled={running}
                onChange={(e) => setShareAs(e.target.value)}
              >
                {owned.map((d) => (
                  <option key={d.id} value={d.id}>
                    {d.name}
                  </option>
                ))}
              </select>
            </div>

            <div style={{ display: "flex", gap: 8, alignItems: "center" }}>
              <button
                className="btn btn-primary"
                disabled={busy || running || !shareAs}
                onClick={startRelay}
              >
                {overRelay ? "Shared through the relay" : "Share through the relay"}
              </button>
              {running && (
                <span style={{ fontSize: 12, color: "var(--muted)" }}>
                  Stop the server first.
                </span>
              )}
            </div>
          </>
        )}
      </div>
    </section>
  );
}
