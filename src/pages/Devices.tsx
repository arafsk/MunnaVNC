import { useEffect, useMemo, useState } from "react";
import type { Device } from "../types";
import { api, formatError, newId } from "../lib/api";

const BLANK: Device = {
  id: "",
  name: "",
  host: "",
  port: 5900,
  group: null,
  status: "unknown",
  lastConnected: null,
};

export default function Devices({
  onConnect,
}: {
  onConnect: (d: Device, password?: string) => void;
}) {
  const [devices, setDevices] = useState<Device[]>([]);
  const [query, setQuery] = useState("");
  const [filter, setFilter] = useState<"all" | "online" | "offline">("all");
  const [layout, setLayout] = useState<"grid" | "list">("grid");
  const [editing, setEditing] = useState<Device | null>(null);
  const [authFor, setAuthFor] = useState<Device | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const [loaded, setLoaded] = useState(false);

  useEffect(() => {
    api
      .listDevices()
      .then(setDevices)
      .catch((e) => setError(formatError(e)))
      .finally(() => setLoaded(true));
  }, []);

  const shown = useMemo(() => {
    const q = query.trim().toLowerCase();
    return devices.filter((d) => {
      const matchQ =
        !q ||
        d.name.toLowerCase().includes(q) ||
        d.host.toLowerCase().includes(q) ||
        (d.group ?? "").toLowerCase().includes(q);
      const matchF = filter === "all" || d.status === filter;
      return matchQ && matchF;
    });
  }, [devices, query, filter]);

  const counts = useMemo(
    () => ({
      total: devices.length,
      online: devices.filter((d) => d.status === "online").length,
      offline: devices.filter((d) => d.status === "offline").length,
    }),
    [devices],
  );

  async function save(d: Device) {
    setError(null);
    try {
      const next = await api.upsertDevice({
        ...d,
        id: d.id || newId(),
        name: d.name.trim(),
        host: d.host.trim(),
      });
      setDevices(next);
      setEditing(null);
    } catch (e) {
      setError(formatError(e));
    }
  }

  async function remove(id: string) {
    setError(null);
    try {
      setDevices(await api.deleteDevice(id));
    } catch (e) {
      setError(formatError(e));
    }
  }

  async function probe(d: Device) {
    setBusy(d.id);
    setNotice(null);
    setError(null);
    try {
      const updated = await api.probeDevice(d.id);
      setDevices((cur) => cur.map((x) => (x.id === updated.id ? updated : x)));
      setNotice(
        `${updated.name}: ${updated.host}:${updated.port} is ${updated.status.toUpperCase()} (TCP probe)`,
      );
    } catch (e) {
      setError(formatError(e));
    } finally {
      setBusy(null);
    }
  }

  function connect(d: Device) {
    setError(null);
    setNotice(null);
    setAuthFor(d);
  }

  return (
    <>
      <div className="toolbar">
        <input
          className="input grow"
          placeholder="Search by name, host or group…"
          value={query}
          onChange={(e) => setQuery(e.target.value)}
        />
        <div className="segmented">
          {(["all", "online", "offline"] as const).map((f) => (
            <button
              key={f}
              className={filter === f ? "on" : ""}
              onClick={() => setFilter(f)}
            >
              {f === "all" ? `All ${counts.total}` : `${f} ${counts[f]}`}
            </button>
          ))}
        </div>
        <div className="segmented">
          <button className={layout === "grid" ? "on" : ""} onClick={() => setLayout("grid")}>
            Grid
          </button>
          <button className={layout === "list" ? "on" : ""} onClick={() => setLayout("list")}>
            List
          </button>
        </div>
        <button className="btn btn-primary" onClick={() => setEditing({ ...BLANK, id: newId() })}>
          + Add device
        </button>
      </div>

      {error && <div className="error" style={{ marginBottom: 12 }}>{error}</div>}
      {notice && (
        <div
          style={{
            marginBottom: 12,
            padding: "8px 10px",
            borderRadius: 8,
            fontSize: 12,
            border: "1px solid var(--border)",
            background: "var(--panel-2)",
            color: "var(--muted)",
          }}
        >
          {notice}
        </div>
      )}

      {loaded && devices.length === 0 && (
        <div className="empty">
          <h3>No devices yet</h3>
          <p>Add a machine by hostname or IP to start connecting.</p>
          <button className="btn btn-primary" onClick={() => setEditing({ ...BLANK, id: newId() })}>
            Add your first device
          </button>
        </div>
      )}

      {layout === "grid" && shown.length > 0 && (
        <div className="device-grid">
          {shown.map((d) => (
            <div className="device-card" key={d.id}>
              <div className="device-head">
                <span className={`dot ${d.status}`} />
                <span className="device-name">{d.name}</span>
                <span className={`badge ${d.status}`} style={{ marginLeft: "auto" }}>
                  {d.status}
                </span>
              </div>
              <div className="device-addr">
                {d.host}:{d.port}
                {d.group ? ` · ${d.group}` : ""}
              </div>
              <div className="device-actions">
                <button className="btn btn-primary" onClick={() => connect(d)}>
                  Connect
                </button>
                <button className="btn" disabled={busy === d.id} onClick={() => probe(d)}>
                  {busy === d.id ? "Probing…" : "Probe"}
                </button>
                <button className="btn btn-ghost" onClick={() => setEditing(d)}>
                  Edit
                </button>
                <button className="btn btn-ghost btn-danger" onClick={() => remove(d.id)}>
                  Remove
                </button>
              </div>
            </div>
          ))}
        </div>
      )}

      {layout === "list" && shown.length > 0 && (
        <div className="panel" style={{ padding: 0, overflow: "hidden" }}>
          {shown.map((d) => (
            <div className="device-row" key={d.id}>
              <div style={{ display: "flex", alignItems: "center", gap: 9, minWidth: 0 }}>
                <span className={`dot ${d.status}`} />
                <span style={{ fontWeight: 600, overflow: "hidden", textOverflow: "ellipsis" }}>
                  {d.name}
                </span>
              </div>
              <span className="device-addr mono">
                {d.host}:{d.port}
              </span>
              <span className={`badge ${d.status}`}>{d.status}</span>
              <div style={{ display: "flex", gap: 6 }}>
                <button className="btn btn-primary" onClick={() => connect(d)}>
                  Connect
                </button>
                <button className="btn" disabled={busy === d.id} onClick={() => probe(d)}>
                  {busy === d.id ? "…" : "Probe"}
                </button>
                <button className="btn btn-ghost" onClick={() => setEditing(d)}>
                  Edit
                </button>
                <button className="btn btn-ghost btn-danger" onClick={() => remove(d.id)}>
                  Remove
                </button>
              </div>
            </div>
          ))}
        </div>
      )}

      {shown.length === 0 && devices.length > 0 && (
        <div className="empty">
          <h3>No matches</h3>
          <p>Nothing matches “{query}” with the {filter} filter.</p>
        </div>
      )}

      {authFor && (
        <ConnectDialog
          device={authFor}
          onCancel={() => setAuthFor(null)}
          onGo={(password) => {
            const d = authFor;
            setAuthFor(null);
            onConnect(d, password);
          }}
        />
      )}

      {editing && (
        <DeviceDialog
          device={editing}
          onCancel={() => setEditing(null)}
          onSave={save}
        />
      )}
    </>
  );
}

function DeviceDialog({
  device,
  onCancel,
  onSave,
}: {
  device: Device;
  onCancel: () => void;
  onSave: (d: Device) => void;
}) {
  const [draft, setDraft] = useState<Device>(device);
  const isNew = !device.name;

  return (
    <div className="overlay" onClick={onCancel}>
      <div className="modal" onClick={(e) => e.stopPropagation()}>
        <h3>{isNew ? "Add device" : "Edit device"}</h3>

        <div className="field">
          <label>Display name</label>
          <input
            className="input"
            autoFocus
            value={draft.name}
            placeholder="Office Mac mini"
            onChange={(e) => setDraft({ ...draft, name: e.target.value })}
          />
        </div>

        <div className="row">
          <div className="field">
            <label>Host or IP</label>
            <input
              className="input"
              value={draft.host}
              placeholder="192.168.1.20"
              onChange={(e) => setDraft({ ...draft, host: e.target.value })}
            />
          </div>
          <div className="field">
            <label>Port</label>
            <input
              className="input"
              type="number"
              value={draft.port}
              onChange={(e) =>
                setDraft({ ...draft, port: Number(e.target.value) || 5900 })
              }
            />
          </div>
        </div>

        <div className="field">
          <label>Group (optional)</label>
          <input
            className="input"
            value={draft.group ?? ""}
            placeholder="Lab"
            onChange={(e) => setDraft({ ...draft, group: e.target.value || null })}
          />
        </div>

        <div className="modal-foot">
          <button className="btn" onClick={onCancel}>
            Cancel
          </button>
          <button
            className="btn btn-primary"
            onClick={() => onSave(draft)}
            disabled={!draft.name.trim() || !draft.host.trim()}
          >
            {isNew ? "Add device" : "Save changes"}
          </button>
        </div>
      </div>
    </div>
  );
}

function ConnectDialog({
  device,
  onCancel,
  onGo,
}: {
  device: Device;
  onCancel: () => void;
  onGo: (password?: string) => void;
}) {
  const [password, setPassword] = useState("");
  const [show, setShow] = useState(false);

  return (
    <div className="overlay" onClick={onCancel}>
      <div className="modal" onClick={(e) => e.stopPropagation()}>
        <h3>Connect to {device.name}</h3>
        <p className="device-addr" style={{ margin: 0 }}>
          {device.host}:{device.port}
        </p>

        <div className="field">
          <label>Password (leave empty if the server has none)</label>
          <div style={{ display: "flex", gap: 8 }}>
            <input
              className="input"
              style={{ flex: 1 }}
              autoFocus
              type={show ? "text" : "password"}
              value={password}
              placeholder="VNC password"
              onChange={(e) => setPassword(e.target.value)}
              onKeyDown={(e) => {
                if (e.key === "Enter") onGo(password || undefined);
              }}
            />
            <button className="btn" onClick={() => setShow(!show)} type="button">
              {show ? "Hide" : "Show"}
            </button>
          </div>
          <span style={{ fontSize: 11, color: "var(--muted)" }}>
            VNC authentication uses the first 8 characters. The password is kept in
            memory for this session only.
          </span>
        </div>

        <div className="modal-foot">
          <button className="btn" onClick={onCancel}>
            Cancel
          </button>
          <button className="btn btn-primary" onClick={() => onGo(password || undefined)}>
            Connect
          </button>
        </div>
      </div>
    </div>
  );
}
