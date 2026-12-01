import { useCallback, useEffect, useRef, useState } from "react";
import { vnc, type RecordingMeta } from "../lib/vnc";

export default function Recordings() {
  const [list, setList] = useState<string[]>([]);
  const [error, setError] = useState<string | null>(null);
  const [playing, setPlaying] = useState<string | null>(null);

  const refresh = useCallback(() => {
    vnc
      .recordings()
      .then(setList)
      .catch((e) => setError(String(e)));
  }, []);

  useEffect(() => {
    refresh();
  }, [refresh]);

  const nameOf = (path: string) => path.split("/").pop() ?? path;

  return (
    <div className="recordings">
      <div className="recordings-head">
        <h2 style={{ margin: 0 }}>Recordings</h2>
        <button className="btn" onClick={refresh}>
          Refresh
        </button>
      </div>

      {error && <div className="error" style={{ marginTop: 12 }}>{error}</div>}

      {list.length === 0 && !error && (
        <p className="muted">
          No recordings yet. Record a session from the session bar to create one.
        </p>
      )}

      {list.length > 0 && (
        <ul className="recordings-list">
          {list.map((path) => (
            <li key={path}>
              <span className="mono">{nameOf(path)}</span>
              <button className="btn" onClick={() => setPlaying(path)}>
                Play
              </button>
            </li>
          ))}
        </ul>
      )}

      {playing && <Player path={playing} onClose={() => setPlaying(null)} />}
    </div>
  );
}

function Player({ path, onClose }: { path: string; onClose: () => void }) {
  const canvasRef = useRef<HTMLCanvasElement | null>(null);
  const [meta, setMeta] = useState<RecordingMeta | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [idx, setIdx] = useState(0);
  const [playing, setPlaying] = useState(false);

  useEffect(() => {
    setError(null);
    setMeta(null);
    setIdx(0);
    setPlaying(false);
    vnc
      .recordingLoad(path)
      .then(setMeta)
      .catch((e) => setError(String(e)));
    return () => {
      vnc.recordingUnload(path).catch(() => {});
    };
  }, [path]);

  // Draw the current frame.
  useEffect(() => {
    if (!meta) return;
    let cancelled = false;
    vnc
      .recordingFrame(path, idx)
      .then((rgba) => {
        if (cancelled) return;
        const canvas = canvasRef.current;
        if (!canvas) return;
        if (canvas.width !== meta.width || canvas.height !== meta.height) {
          canvas.width = meta.width;
          canvas.height = meta.height;
        }
        const ctx = canvas.getContext("2d");
        if (ctx && rgba.length >= meta.width * meta.height * 4) {
          const image = ctx.createImageData(meta.width, meta.height);
          image.data.set(rgba.subarray(0, meta.width * meta.height * 4));
          ctx.putImageData(image, 0, 0);
        }
      })
      .catch((e) => setError(String(e)));
    return () => {
      cancelled = true;
    };
  }, [path, idx, meta]);

  // Advance the frame clock.
  useEffect(() => {
    if (!meta || !playing) return;
    if (idx >= meta.frameCount - 1) {
      setPlaying(false);
      return;
    }
    const delay = Math.max(16, meta.deltasMs[idx] ?? 100);
    const t = window.setTimeout(() => setIdx((i) => i + 1), delay);
    return () => window.clearTimeout(t);
  }, [meta, playing, idx]);

  const last = meta ? meta.frameCount - 1 : 0;

  return (
    <div className="player">
      <div className="player-bar">
        <button
          className="btn"
          onClick={() => setPlaying(!playing)}
          disabled={!meta || idx >= last}
        >
          {playing ? "Pause" : "Play"}
        </button>
        <input
          className="player-scrub"
          type="range"
          min={0}
          max={Math.max(last, 0)}
          value={idx}
          onChange={(e) => {
            setPlaying(false);
            setIdx(Number(e.target.value));
          }}
        />
        <span className="mono" style={{ fontSize: 12 }}>
          {idx + 1}/{meta?.frameCount ?? 0}
        </span>
        <button className="btn btn-danger" onClick={onClose}>
          Close
        </button>
      </div>
      <canvas ref={canvasRef} className="player-canvas" />
      {error && <div className="error" style={{ marginTop: 8 }}>{error}</div>}
    </div>
  );
}
