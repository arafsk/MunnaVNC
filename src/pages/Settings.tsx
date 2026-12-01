import { useEffect, useState } from "react";
import type { Settings } from "../types";
import { api, formatError } from "../lib/api";
import ServerPanel from "./ServerPanel";

export default function SettingsPage() {
  const [settings, setSettings] = useState<Settings | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [saved, setSaved] = useState(false);

  useEffect(() => {
    api
      .getSettings()
      .then(setSettings)
      .catch((e) => setError(formatError(e)));
  }, []);

  async function update(next: Settings) {
    setSettings(next);
    setSaved(false);
    try {
      await api.saveSettings(next);
      setSaved(true);
      setTimeout(() => setSaved(false), 1500);
    } catch (e) {
      setError(formatError(e));
    }
  }

  if (!settings) {
    return <div className="panel">{error ?? "Loading settings…"}</div>;
  }

  const { outbound, inbound } = settings;

  return (
    <>
      {error && <div className="error" style={{ marginBottom: 12 }}>{error}</div>}

      <div className="settings-grid">
        <section className="panel">
          <h2>Outbound connection</h2>

          <div className="settings-row">
            <div>
              <div className="label">Scaling</div>
              <div className="hint">How the remote framebuffer fits the window</div>
            </div>
            <select
              className="select"
              value={outbound.scaling}
              onChange={(e) =>
                update({
                  ...settings,
                  outbound: { ...outbound, scaling: e.target.value as never },
                })
              }
            >
              <option value="fit">Fit to window</option>
              <option value="actual">Actual size (1:1)</option>
              <option value="stretch">Stretch</option>
            </select>
          </div>

          <div className="settings-row">
            <div>
              <div className="label">Colour level</div>
              <div className="hint">Lower levels reduce bandwidth</div>
            </div>
            <select
              className="select"
              value={outbound.colourLevel}
              onChange={(e) =>
                update({
                  ...settings,
                  outbound: { ...outbound, colourLevel: e.target.value as never },
                })
              }
            >
              <option value="full">Full colour</option>
              <option value="medium">Medium (256 colours)</option>
              <option value="low">Low (64 colours)</option>
            </select>
          </div>

          <div className="settings-row">
            <div>
              <div className="label">View only</div>
              <div className="hint">Watch without sending keyboard or mouse input</div>
            </div>
            <Switch
              checked={outbound.viewOnly}
              onChange={(v) => update({ ...settings, outbound: { ...outbound, viewOnly: v } })}
            />
          </div>

          <div className="settings-row">
            <div>
              <div className="label">Share clipboard</div>
              <div className="hint">Synchronise text between local and remote</div>
            </div>
            <Switch
              checked={outbound.shareClipboard}
              onChange={(v) =>
                update({ ...settings, outbound: { ...outbound, shareClipboard: v } })
              }
            />
          </div>
        </section>

        <section className="panel">
          <h2>Inbound connection</h2>

          <div className="settings-row">
            <div>
              <div className="label">Allow incoming connections</div>
              <div className="hint">Serve this machine as a VNC server</div>
            </div>
            <Switch
              checked={inbound.enabled}
              onChange={(v) => update({ ...settings, inbound: { ...inbound, enabled: v } })}
            />
          </div>

          <div className="settings-row">
            <div>
              <div className="label">Server mode</div>
              <div className="hint">Service remotes the console; user remotes a session</div>
            </div>
            <select
              className="select"
              value={inbound.mode}
              onChange={(e) =>
                update({ ...settings, inbound: { ...inbound, mode: e.target.value as never } })
              }
            >
              <option value="service">Service</option>
              <option value="user">User</option>
              <option value="virtual">Virtual</option>
            </select>
          </div>

          <div className="settings-row">
            <div>
              <div className="label">Permit view-only clients</div>
              <div className="hint">Let guests watch without control</div>
            </div>
            <Switch
              checked={inbound.allowViewOnly}
              onChange={(v) =>
                update({ ...settings, inbound: { ...inbound, allowViewOnly: v } })
              }
            />
          </div>

          <div className="settings-row">
            <div>
              <div className="label">Require approval</div>
              <div className="hint">Ask the person at this machine before each session</div>
            </div>
            <Switch
              checked={inbound.requireApproval}
              onChange={(v) =>
                update({ ...settings, inbound: { ...inbound, requireApproval: v } })
              }
            />
          </div>

          <p style={{ color: "var(--muted)", fontSize: 12, marginBottom: 0 }}>
            These settings persist to disk. The listener below binds to 127.0.0.1 only.
          </p>
        </section>

        <ServerPanel />
      </div>

      <p style={{ color: "var(--muted)", fontSize: 12, marginTop: 14 }}>
        {saved ? "Saved" : "Changes save automatically."}
      </p>
    </>
  );
}

function Switch({
  checked,
  onChange,
}: {
  checked: boolean;
  onChange: (v: boolean) => void;
}) {
  return (
    <label className="switch">
      <input type="checkbox" checked={checked} onChange={(e) => onChange(e.target.checked)} />
      <span className="track" />
    </label>
  );
}
