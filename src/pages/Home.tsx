import type { AppInfo } from "../types";

export default function Home({
  onGoDevices,
  info,
}: {
  onGoDevices: () => void;
  info: AppInfo | null;
}) {
  return (
    <>
      <div className="stats">
        <div className="stat">
          <div className="k">Application</div>
          <div className="v" style={{ fontSize: 16, fontWeight: 600 }}>
            {info?.name ?? "MunnaVNC"}
          </div>
        </div>
        <div className="stat">
          <div className="k">Version</div>
          <div className="v">{info?.version ?? "—"}</div>
        </div>
        <div className="stat">
          <div className="k">Platform</div>
          <div className="v" style={{ fontSize: 18 }}>
            {info ? `${info.platform} · ${info.arch}` : "—"}
          </div>
        </div>
      </div>

      <div className="settings-grid">
        <section className="panel">
          <h2>Remote access</h2>
          <p style={{ marginTop: 0, color: "var(--muted)", fontSize: 13 }}>
            Connect to a device by address, or add one to your device list so it is
            one click away. Reachability is probed over TCP — status shown here is
            measured, never assumed.
          </p>
          <button className="btn btn-primary" onClick={onGoDevices}>
            Open device list
          </button>
        </section>

        <section className="panel">
          <h2>Session engine</h2>
          <p style={{ marginTop: 0, color: "var(--muted)", fontSize: 13 }}>
            {info?.engine ?? "Starting…"}
          </p>
          <p style={{ color: "var(--muted)", fontSize: 12, margin: 0 }}>
            Screen, keyboard and clipboard streaming arrive with the RFB engine in
            milestone M1. This build is the M0 shell: navigation, device storage and
            connection probing are live.
          </p>
        </section>
      </div>
    </>
  );
}
