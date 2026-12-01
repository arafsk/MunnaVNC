import { useCallback, useEffect, useMemo, useState } from "react";
import type { CloudDevice, Device, DevicePermission, DeviceShare } from "../types";
import { api, formatError, newId } from "../lib/api";
import { cloud } from "../lib/cloud";

const BLANK: Device = {
  id: "",
  name: "",
  host: "",
  port: 5900,
  group: null,
  status: "unknown",
  lastConnected: null,
};

/** A cloud device as a local one, so the same session code opens it. */
function asLocal(d: CloudDevice): Device {
  return {
    id: `cloud-${d.id}`,
    name: d.name,
    host: d.host,
    port: d.port,
    group: null,
    status: "unknown",
    lastConnected: null,
  };
}

export default function Devices({
  onConnect,
  onGoAccount,
}: {
  onConnect: (d: Device, password?: string, viewOnly?: boolean) => void;
  onGoAccount?: () => void;
}) {
  const [devices, setDevices] = useState<Device[]>([]);
  const [query, setQuery] = useState("");
  const [filter, setFilter] = useState<"all" | "online" | "offline">("all");
  const [layout, setLayout] = useState<"grid" | "list">("grid");
  const [editing, setEditing] = useState<Device | null>(null);
  const [authFor, setAuthFor] = useState<{ device: Device; viewOnly: boolean } | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const [loaded, setLoaded] = useState(false);

  // --- cloud (team) devices ---
  const [cloudDevices, setCloudDevices] = useState<CloudDevice[] | null>(null);
  const [signedIn, setSignedIn] = useState<boolean | null>(null);
  const [cloudEditing, setCloudEditing] = useState<CloudDevice | null>(null);
  const [creatingCloud, setCreatingCloud] = useState(false);
  const [sharing, setSharing] = useState<CloudDevice | null>(null);
  const [deleting, setDeleting] = useState<CloudDevice | null>(null);

  useEffect(() => {
    api
      .listDevices()
      .then(setDevices)
      .catch((e) => setError(formatError(e)))
      .finally(() => setLoaded(true));
  }, []);

  const refreshCloud = useCallback(async () => {
    try {
      setCloudDevices(await cloud.devices());
      setSignedIn(true);
    } catch (e) {
      const message = formatError(e);
      // "not signed in" is the normal case, not an error worth shouting about.
      if (message.toLowerCase().includes("sign in")) {
        setSignedIn(false);
        setCloudDevices([]);
      } else {
        setSignedIn(true);
        setCloudDevices([]);
        setError(message);
      }
    }
  }, []);

  useEffect(() => {
    refreshCloud();
  }, [refreshCloud]);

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

  const shownCloud = useMemo(() => {
    const q = query.trim().toLowerCase();
    return (cloudDevices ?? []).filter(
      (d) =>
        !q ||
        d.name.toLowerCase().includes(q) ||
        d.host.toLowerCase().includes(q) ||
        d.ownerEmail.toLowerCase().includes(q),
    );
  }, [cloudDevices, query]);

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

  function connect(d: Device, viewOnly = false) {
    setError(null);
    setNotice(null);
    setAuthFor({ device: d, viewOnly });
  }

  async function saveCloud(draft: { id: string; name: string; host: string; port: number }) {
    setError(null);
    try {
      if (draft.id) {
        await cloud.updateDevice(draft.id, draft.name, draft.host, draft.port);
      } else {
        await cloud.createDevice(draft.name, draft.host, draft.port);
      }
      setCloudEditing(null);
      setCreatingCloud(false);
      await refreshCloud();
    } catch (e) {
      setError(formatError(e));
    }
  }

  async function removeCloud(d: CloudDevice) {
    setError(null);
    try {
      await cloud.deleteDevice(d.id);
      setDeleting(null);
      await refreshCloud();
    } catch (e) {
      setError(formatError(e));
    }
  }

  const cloudCount = cloudDevices?.length ?? 0;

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

      {signedIn === false && (
        <div
          style={{
            marginBottom: 12,
            padding: "8px 10px",
            borderRadius: 8,
            fontSize: 12,
            border: "1px solid var(--border)",
            background: "var(--panel-2)",
            color: "var(--muted)",
            display: "flex",
            gap: 8,
            alignItems: "center",
          }}
        >
          <span>Sign in to see devices your team shares with you.</span>
          {onGoAccount && (
            <button className="btn btn-ghost" onClick={onGoAccount}>
              Open Account
            </button>
          )}
        </div>
      )}

      {signedIn && (
        <div className="panel" style={{ padding: 0, overflow: "hidden", marginBottom: 16 }}>
          <div
            style={{
              display: "flex",
              alignItems: "center",
              gap: 8,
              padding: "10px 12px",
              borderBottom: "1px solid var(--border)",
            }}
          >
            <strong style={{ fontSize: 13 }}>Team devices</strong>
            <span style={{ fontSize: 12, color: "var(--muted)" }}>
              {cloudCount} in your account
            </span>
            <button
              className="btn"
              style={{ marginLeft: "auto" }}
              onClick={() => setCreatingCloud(true)}
            >
              + Add team device
            </button>
          </div>

          {cloudCount === 0 && (
            <div style={{ padding: "12px", fontSize: 12, color: "var(--muted)" }}>
              No team devices yet. A device you add here is visible to people you share it
              with; nothing is shared until you grant access.
            </div>
          )}

          {shownCloud.map((d) => {
            const owner = d.role === "owner";
            return (
              <div className="device-row" key={d.id}>
                <div style={{ display: "flex", alignItems: "center", gap: 9, minWidth: 0 }}>
                  <span className="dot unknown" />
                  <span style={{ fontWeight: 600, overflow: "hidden", textOverflow: "ellipsis" }}>
                    {d.name}
                  </span>
                  <span className={`badge ${owner ? "online" : "unknown"}`}>
                    {owner ? "owner" : d.role === "control" ? "control" : "view only"}
                  </span>
                </div>
                <span className="device-addr mono">
                  {d.host}:{d.port}
                  {!owner ? ` · ${d.ownerEmail}` : ""}
                </span>
                <div style={{ display: "flex", gap: 6 }}>
                  <button
                    className="btn btn-primary"
                    onClick={() => connect(asLocal(d), d.role === "view")}
                  >
                    Connect
                  </button>
                  {owner && (
                    <>
                      <button className="btn btn-ghost" onClick={() => setCloudEditing(d)}>
                        Edit
                      </button>
                      <button className="btn btn-ghost" onClick={() => setSharing(d)}>
                        Share
                      </button>
                      <button
                        className="btn btn-ghost btn-danger"
                        onClick={() => setDeleting(d)}
                      >
                        Remove
                      </button>
                    </>
                  )}
                </div>
              </div>
            );
          })}
        </div>
      )}

      {loaded && devices.length === 0 && (
        <div className="empty">
          <h3>No local devices yet</h3>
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
          device={authFor.device}
          viewOnly={authFor.viewOnly}
          onCancel={() => setAuthFor(null)}
          onGo={(password) => {
            const { device, viewOnly } = authFor;
            setAuthFor(null);
            onConnect(device, password, viewOnly);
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

      {(creatingCloud || cloudEditing) && (
        <CloudDeviceDialog
          device={cloudEditing}
          onCancel={() => {
            setCreatingCloud(false);
            setCloudEditing(null);
          }}
          onSave={saveCloud}
        />
      )}

      {sharing && (
        <ShareDialog
          device={sharing}
          onClose={() => setSharing(null)}
          onChanged={refreshCloud}
        />
      )}

      {deleting && (
        <div className="overlay" onClick={() => setDeleting(null)}>
          <div className="modal" onClick={(e) => e.stopPropagation()}>
            <h3>Remove {deleting.name}?</h3>
            <p style={{ fontSize: 13, color: "var(--muted)" }}>
              It disappears from the team registry for everyone. Local device entries are
              not affected.
            </p>
            <div className="modal-foot">
              <button className="btn" onClick={() => setDeleting(null)}>
                Cancel
              </button>
              <button className="btn btn-danger" onClick={() => removeCloud(deleting)}>
                Remove device
              </button>
            </div>
          </div>
        </div>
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

function CloudDeviceDialog({
  device,
  onCancel,
  onSave,
}: {
  device: CloudDevice | null;
  onCancel: () => void;
  onSave: (d: { id: string; name: string; host: string; port: number }) => void;
}) {
  const [draft, setDraft] = useState({
    id: device?.id ?? "",
    name: device?.name ?? "",
    host: device?.host ?? "",
    port: device?.port ?? 5900,
  });

  return (
    <div className="overlay" onClick={onCancel}>
      <div className="modal" onClick={(e) => e.stopPropagation()}>
        <h3>{device ? "Edit team device" : "Add team device"}</h3>
        <p style={{ marginTop: 0, fontSize: 12, color: "var(--muted)" }}>
          Only people you share it with can see this device. Sharing requires a common team.
        </p>

        <div className="field">
          <label>Display name</label>
          <input
            className="input"
            autoFocus
            value={draft.name}
            placeholder="Studio Mac"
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

        <div className="modal-foot">
          <button className="btn" onClick={onCancel}>
            Cancel
          </button>
          <button
            className="btn btn-primary"
            onClick={() => onSave(draft)}
            disabled={!draft.name.trim() || !draft.host.trim()}
          >
            {device ? "Save changes" : "Add device"}
          </button>
        </div>
      </div>
    </div>
  );
}

function ShareDialog({
  device,
  onClose,
  onChanged,
}: {
  device: CloudDevice;
  onClose: () => void;
  onChanged: () => Promise<void> | void;
}) {
  const [shares, setShares] = useState<DeviceShare[] | null>(null);
  const [email, setEmail] = useState("");
  const [permission, setPermission] = useState<DevicePermission>("view");
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  const load = useCallback(async () => {
    try {
      setShares(await cloud.shares(device.id));
    } catch (e) {
      setError(formatError(e));
    }
  }, [device.id]);

  useEffect(() => {
    load();
  }, [load]);

  async function grant() {
    setError(null);
    setBusy(true);
    try {
      await cloud.shareDevice(device.id, email.trim(), permission);
      setEmail("");
      await load();
      await onChanged();
    } catch (e) {
      setError(formatError(e));
    } finally {
      setBusy(false);
    }
  }

  async function change(share: DeviceShare, next: DevicePermission) {
    setError(null);
    try {
      await cloud.updateShare(device.id, share.userId, next);
      await load();
      await onChanged();
    } catch (e) {
      setError(formatError(e));
    }
  }

  async function revoke(share: DeviceShare) {
    setError(null);
    try {
      await cloud.revokeShare(device.id, share.userId);
      await load();
      await onChanged();
    } catch (e) {
      setError(formatError(e));
    }
  }

  return (
    <div className="overlay" onClick={onClose}>
      <div className="modal" onClick={(e) => e.stopPropagation()}>
        <h3>Share {device.name}</h3>
        <p style={{ marginTop: 0, fontSize: 12, color: "var(--muted)" }}>
          Access ends immediately when you revoke it or when someone leaves the team.
        </p>

        {error && <div className="error" style={{ marginBottom: 12 }}>{error}</div>}

        <div className="row">
          <div className="field" style={{ flex: 2 }}>
            <label>Teammate email</label>
            <input
              className="input"
              autoFocus
              value={email}
              placeholder="teammate@example.com"
              onChange={(e) => setEmail(e.target.value)}
            />
          </div>
          <div className="field">
            <label>Permission</label>
            <select
              className="input"
              value={permission}
              onChange={(e) => setPermission(e.target.value as DevicePermission)}
            >
              <option value="view">View only</option>
              <option value="control">Control</option>
            </select>
          </div>
        </div>
        <button
          className="btn btn-primary"
          disabled={busy || !email.trim()}
          onClick={grant}
        >
          {busy ? "Sharing…" : "Share"}
        </button>

        <div style={{ marginTop: 16 }}>
          <strong style={{ fontSize: 13 }}>People with access</strong>
          {shares === null && (
            <p style={{ fontSize: 12, color: "var(--muted)" }}>Loading…</p>
          )}
          {shares?.length === 0 && (
            <p style={{ fontSize: 12, color: "var(--muted)" }}>
              Only you. Nobody else can see this device.
            </p>
          )}
          {shares?.map((s) => (
            <div
              key={s.userId}
              className="device-row"
              style={{ borderBottom: "1px solid var(--border)" }}
            >
              <span style={{ minWidth: 0, overflow: "hidden", textOverflow: "ellipsis" }}>
                {s.email}
              </span>
              <select
                className="input"
                style={{ width: 130 }}
                value={s.permission}
                onChange={(e) => change(s, e.target.value as DevicePermission)}
              >
                <option value="view">View only</option>
                <option value="control">Control</option>
              </select>
              <button className="btn btn-ghost btn-danger" onClick={() => revoke(s)}>
                Revoke
              </button>
            </div>
          ))}
        </div>

        <div className="modal-foot">
          <button className="btn" onClick={onClose}>
            Done
          </button>
        </div>
      </div>
    </div>
  );
}

function ConnectDialog({
  device,
  viewOnly,
  onCancel,
  onGo,
}: {
  device: Device;
  viewOnly: boolean;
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
        {viewOnly && (
          <p style={{ fontSize: 12, color: "var(--muted)" }}>
            This device is shared with you as view only, so keyboard and mouse stay
            disabled.
          </p>
        )}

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
