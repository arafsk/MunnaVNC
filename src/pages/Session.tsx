import { useCallback, useEffect, useRef, useState } from "react";
import { listen } from "@tauri-apps/api/event";
import type { Device } from "../types";
import { sessionIdFor, vnc, type VncStatus } from "../lib/vnc";
import { buttonMask, keysymFor } from "../lib/keysym";

type Scaling = "fit" | "actual";

export default function Session({
  device,
  password,
  viewOnly = false,
  relayDeviceId,
  onClose,
}: {
  device: Device;
  password?: string;
  /** Shared as "view" in the cloud registry: never send input to the host. */
  viewOnly?: boolean;
  /** The cloud device to reach through the relay, when not connecting direct. */
  relayDeviceId?: string;
  onClose: () => void;
}) {
  const id = sessionIdFor(device);
  const canvasRef = useRef<HTMLCanvasElement | null>(null);
  const stageRef = useRef<HTMLDivElement | null>(null);
  const dirtyRef = useRef(true);
  const lastVersionRef = useRef(-1);
  const buttonsRef = useRef(0);
  const rafRef = useRef(0);
  const loggedRef = useRef(false);

  const [status, setStatus] = useState<VncStatus | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [ended, setEnded] = useState(false);
  const [scaling, setScaling] = useState<Scaling>("fit");
  const [note, setNote] = useState<string | null>(null);
  const [chatOpen, setChatOpen] = useState(false);
  const [messages, setMessages] = useState<Array<{ mine: boolean; text: string; ts: number }>>([]);
  const [draft, setDraft] = useState("");
  const [chatError, setChatError] = useState<string | null>(null);
  const [recording, setRecording] = useState(false);
  const [recordError, setRecordError] = useState<string | null>(null);

  // --- connection ---
  useEffect(() => {
    let cancelled = false;
    const opening = relayDeviceId
      ? vnc.connectRelay(id, relayDeviceId, password)
      : vnc.connect(id, device.host, device.port, password);
    opening
      .then((s) => {
        if (cancelled) return;
        setStatus(s);
        setNote(
          `Connected to ${s.serverName || device.host} — ${s.width}×${s.height}`,
        );
        vnc.log(`CONNECTED ${s.serverName} ${s.width}x${s.height}`).catch(() => {});
      })
      .catch((e) => {
        if (cancelled) return;
        setError(String(e));
        vnc.log(`CONNECT_ERROR ${String(e)}`).catch(() => {});
      });
    return () => {
      cancelled = true;
      vnc.disconnect(id).catch(() => {});
    };
  }, [id, device.host, device.port, password, relayDeviceId]);

  // --- server-pushed events ---
  useEffect(() => {
    const unlisteners: Array<() => void> = [];
    listen<[string, number, number]>("vnc://frame-changed", (e) => {
      if (e.payload[0] === id) dirtyRef.current = true;
    }).then((u) => unlisteners.push(u));
    listen<[string, string]>("vnc://disconnected", (e) => {
      if (e.payload[0] === id) {
        setEnded(true);
        setNote(`Session ended: ${e.payload[1]}`);
      }
    }).then((u) => unlisteners.push(u));
    listen<[string, string]>("vnc://clipboard", (e) => {
      if (e.payload[0] === id) navigator.clipboard?.writeText(e.payload[1]).catch(() => {});
    }).then((u) => unlisteners.push(u));
    return () => unlisteners.forEach((u) => u());
  }, [id]);

  // --- frame pump ---
  const pump = useCallback(async () => {
    if (dirtyRef.current) {
      dirtyRef.current = false;
      try {
        const st = await vnc.status(id);
        setStatus(st);
        if (st.version !== lastVersionRef.current && st.width > 1) {
          lastVersionRef.current = st.version;
          const rgba = await vnc.frame(id);
          const canvas = canvasRef.current;
          if (canvas) {
            if (canvas.width !== st.width || canvas.height !== st.height) {
              canvas.width = st.width;
              canvas.height = st.height;
            }
            const ctx = canvas.getContext("2d");
            if (ctx && rgba.length >= st.width * st.height * 4) {
              const image = ctx.createImageData(st.width, st.height);
              image.data.set(rgba.subarray(0, st.width * st.height * 4));
              ctx.putImageData(image, 0, 0);
              if (!loggedRef.current) {
                loggedRef.current = true;
                let sum = 0;
                for (let i = 0; i < rgba.length; i += 997) sum = (sum + rgba[i]) % 1000000;
                vnc
                  .log(`FRAME ${st.width}x${st.height} bytes=${rgba.length} checksum=${sum}`)
                  .catch(() => {});
              }
            }
          }
        }
      } catch (e) {
        setError(String(e));
      }
    }
    rafRef.current = requestAnimationFrame(pump);
  }, [id]);

  useEffect(() => {
    rafRef.current = requestAnimationFrame(pump);
    return () => cancelAnimationFrame(rafRef.current);
  }, [pump]);

  // --- input ---
  const toRemote = (e: React.MouseEvent): { x: number; y: number } | null => {
    const canvas = canvasRef.current;
    if (!canvas || !status) return null;
    const r = canvas.getBoundingClientRect();
    if (r.width === 0 || r.height === 0) return null;
    const x = Math.floor(((e.clientX - r.left) / r.width) * status.width);
    const y = Math.floor(((e.clientY - r.top) / r.height) * status.height);
    return {
      x: Math.max(0, Math.min(status.width - 1, x)),
      y: Math.max(0, Math.min(status.height - 1, y)),
    };
  };

  const sendPointer = (e: React.MouseEvent, buttons: number) => {
    if (viewOnly) return;
    const pos = toRemote(e);
    if (!pos) return;
    vnc.input(id, { kind: "pointer", x: pos.x, y: pos.y, buttons }).catch(() => {});
  };

  const onMouseDown = (e: React.MouseEvent) => {
    buttonsRef.current |= buttonMask(e.button);
    sendPointer(e, buttonsRef.current);
    canvasRef.current?.focus();
  };

  const onMouseUp = (e: React.MouseEvent) => {
    buttonsRef.current &= ~buttonMask(e.button);
    sendPointer(e, buttonsRef.current);
  };

  const onWheel = (e: React.WheelEvent) => {
    if (viewOnly) return;
    // RFB scroll is buttons 4 (up) / 5 (down)
    const btn = e.deltaY < 0 ? 4 : 5;
    const pos = toRemote(e as unknown as React.MouseEvent);
    if (!pos) return;
    vnc
      .input(id, { kind: "pointer", x: pos.x, y: pos.y, buttons: buttonsRef.current | buttonMask(btn) })
      .then(() =>
        vnc.input(id, { kind: "pointer", x: pos.x, y: pos.y, buttons: buttonsRef.current }),
      )
      .catch(() => {});
  };

  const onKey = (e: React.KeyboardEvent, down: boolean) => {
    if (viewOnly) return;
    const key = keysymFor(e.nativeEvent);
    if (key === null) return;
    e.preventDefault();
    vnc.input(id, { kind: "key", key, down }).catch(() => {});
  };

  const toggleFullscreen = async () => {
    if (document.fullscreenElement) await document.exitFullscreen();
    else await stageRef.current?.requestFullscreen();
  };

  const sendChat = async () => {
    const text = draft.trim();
    if (!text) return;
    setChatError(null);
    try {
      await vnc.chatSend(id, text);
      setMessages((m) => [...m, { mine: true, text, ts: Date.now() }]);
      setDraft("");
    } catch (e) {
      setChatError(String(e));
    }
  };

  const sendFile = async () => {
    // Writing a file onto the host is control, not view.
    if (viewOnly) return;
    setChatError(null);
    try {
      const { open } = await import("@tauri-apps/plugin-dialog");
      const picked = await open({ multiple: false, directory: false });
      if (!picked || Array.isArray(picked)) return;
      const result = await vnc.fileSendPath(id, picked);
      setMessages((m) => [...m, { mine: true, text: result, ts: Date.now() }]);
    } catch (e) {
      setChatError(String(e));
    }
  };

  const toggleRecording = async () => {
    setRecordError(null);
    try {
      if (recording) {
        const path = await vnc.recordStop(id);
        setRecording(false);
        setNote(`Recording saved: ${path}`);
      } else {
        await vnc.recordStart(id);
        setRecording(true);
      }
    } catch (e) {
      setRecordError(String(e));
    }
  };

  return (
    <div className="session">
      <div className="session-bar">
        <span className={`dot ${ended ? "offline" : status?.connected ? "online" : "unknown"}`} />
        <strong>{device.name}</strong>
        <span className="device-addr mono">
          {device.host}:{device.port}
        </span>
        {status && (
          <span className="badge">
            {status.width}×{status.height}
          </span>
        )}
        {status?.serverName && <span className="badge">{status.serverName}</span>}
        {viewOnly && <span className="badge unknown">view only</span>}

        <div style={{ marginLeft: "auto", display: "flex", gap: 8, alignItems: "center" }}>
          <div className="segmented">
            {(["fit", "actual"] as const).map((s) => (
              <button key={s} className={scaling === s ? "on" : ""} onClick={() => setScaling(s)}>
                {s === "fit" ? "Fit" : "1:1"}
              </button>
            ))}
          </div>
          <button className="btn" onClick={() => setChatOpen(!chatOpen)}>
            {chatOpen ? "Hide chat" : "Chat"}
          </button>
          {!viewOnly && (
            <button className="btn" onClick={sendFile}>
              Send file
            </button>
          )}
          <button
            className={`btn${recording ? " btn-danger" : ""}`}
            onClick={toggleRecording}
            title={recording ? "Stop recording" : "Record this session"}
          >
            {recording ? "Stop" : "Record"}
          </button>
          <button className="btn" onClick={toggleFullscreen}>
            Fullscreen
          </button>
          <button className="btn btn-danger" onClick={onClose}>
            Disconnect
          </button>
        </div>
      </div>

      {error && <div className="error" style={{ margin: 12 }}>{error}</div>}
      {recordError && <div className="error" style={{ margin: 12 }}>{recordError}</div>}
      {note && !error && (
        <div style={{ padding: "6px 12px", color: "var(--muted)", fontSize: 12 }}>{note}</div>
      )}

      <div className="session-body">
        <div
          ref={stageRef}
          className={`session-stage ${scaling}`}
          onMouseMove={(e) => sendPointer(e, buttonsRef.current)}
          onMouseDown={onMouseDown}
          onMouseUp={onMouseUp}
          onWheel={onWheel}
          onContextMenu={(e) => e.preventDefault()}
        >
          <canvas
            ref={canvasRef}
            className="session-canvas"
            tabIndex={0}
            onKeyDown={(e) => onKey(e, true)}
            onKeyUp={(e) => onKey(e, false)}
          />
        </div>

        {chatOpen && (
          <aside className="chat-panel">
            <div className="chat-head">Session chat</div>
            <div className="chat-list">
              {messages.length === 0 && (
                <p className="chat-empty">
                  No messages yet. Chat and file transfer use MunnaVNC's own control
                  channel, so they need a MunnaVNC peer — not a plain VNC server.
                </p>
              )}
              {messages.map((m, i) => (
                <div key={i} className={`chat-msg${m.mine ? " mine" : ""}`}>
                  {m.text}
                </div>
              ))}
            </div>
            {chatError && (
              <div className="error" style={{ margin: 8 }}>
                {chatError}
              </div>
            )}
            <div className="chat-input">
              <input
                className="input"
                placeholder="Message…"
                value={draft}
                onChange={(e) => setDraft(e.target.value)}
                onKeyDown={(e) => {
                  if (e.key === "Enter") sendChat();
                }}
              />
              <button className="btn btn-primary" onClick={sendChat}>
                Send
              </button>
            </div>
          </aside>
        )}
      </div>
    </div>
  );
}
