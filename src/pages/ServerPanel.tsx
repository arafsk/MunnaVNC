import { useEffect, useState } from "react";
import { invoke } from "@tauri-apps/api/core";

export interface ServerStatus {
  running: boolean;
  port: number;
  clients: number;
  lastError: string | null;
}

const svc = {
  start: (port: number, password: string | null, viewOnly: boolean, testPattern: boolean) =>
    invoke<ServerStatus>("server_start", { port, password, viewOnly, testPattern }),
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

  useEffect(() => {
    svc.status().then(setStatus).catch(() => {});
    const id = setInterval(() => {
      svc.status().then(setStatus).catch(() => {});
      invoke<typeof chat>("chat_history").then(setChat).catch(() => {});
      invoke<string[]>("server_downloads").then(setDownloads).catch(() => {});
    }, 2000);
    return () => clearInterval(id);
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
            ? `Listening on port ${status.port} · ${status.clients} client(s)`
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
    </section>
  );
}
