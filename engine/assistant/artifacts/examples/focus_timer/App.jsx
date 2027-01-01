import { useEffect, useRef, useState } from "react";

const MODES = {
  focus: { label: "Focus", minutes: 25, tint: "#ad5432" },
  short: { label: "Short break", minutes: 5, tint: "#3f7659" },
  long: { label: "Long break", minutes: 15, tint: "#4a6fa5" },
};

function twoDigits(n) {
  return String(n).padStart(2, "0");
}

export default function App() {
  const [mode, setMode] = useState("focus");
  const [left, setLeft] = useState(MODES.focus.minutes * 60);
  const [running, setRunning] = useState(false);
  const [rounds, setRounds] = useState(0);
  const timer = useRef(null);

  useEffect(() => {
    if (!running) return undefined;
    timer.current = setInterval(() => setLeft((s) => Math.max(0, s - 1)), 1000);
    return () => clearInterval(timer.current);
  }, [running]);

  useEffect(() => {
    if (left > 0 || !running) return;
    setRunning(false);
    if (mode === "focus") setRounds((r) => r + 1);
  }, [left, running, mode]);

  const pick = (next) => { setMode(next); setRunning(false); setLeft(MODES[next].minutes * 60); };
  const total = MODES[mode].minutes * 60;
  const done = 1 - left / total;
  const tint = MODES[mode].tint;
  const r = 92;
  const ring = 2 * Math.PI * r;

  return (
    <div style={{ minHeight: "100vh", display: "grid", placeItems: "center", background: "var(--bg)", fontFamily: "system-ui, sans-serif", color: "var(--ink)" }}>
      <div style={{ textAlign: "center" }}>
        <div style={{ display: "inline-flex", gap: 6, padding: 4, borderRadius: 999, background: "var(--grid)" }}>
          {Object.entries(MODES).map(([key, m]) => (
            <button key={key} onClick={() => pick(key)}
              style={{ border: 0, borderRadius: 999, padding: "8px 16px", cursor: "pointer", font: "inherit",
                background: key === mode ? m.tint : "transparent", color: key === mode ? "#fff" : "var(--muted)",
                fontWeight: key === mode ? 600 : 400, boxShadow: key === mode ? "0 1px 3px rgba(0,0,0,.12)" : "none",
                transition: "background .2s, color .2s" }}
              aria-pressed={key === mode}>{m.label}</button>
          ))}
        </div>
        <svg width="240" height="240" viewBox="0 0 240 240" style={{ display: "block", margin: "28px auto 8px" }}>
          <circle cx="120" cy="120" r={r} fill="none" style={{ stroke: "var(--border)" }} strokeWidth="12" />
          <circle cx="120" cy="120" r={r} fill="none" stroke={tint} strokeWidth="12" strokeLinecap="round"
            strokeDasharray={ring} strokeDashoffset={ring * (1 - done)} transform="rotate(-90 120 120)" />
          <text x="120" y="132" textAnchor="middle" fontSize="44" fontWeight="600" style={{ fill: "var(--ink)" }}>
            {twoDigits(Math.floor(left / 60))}:{twoDigits(left % 60)}
          </text>
        </svg>
        <div style={{ display: "flex", gap: 10, justifyContent: "center" }}>
          <button onClick={() => setRunning((v) => !v)}
            style={{ border: 0, borderRadius: 12, padding: "12px 28px", font: "600 16px system-ui", color: "#fff", background: tint, cursor: "pointer" }}>
            {running ? "Pause" : "Start"}
          </button>
          <button onClick={() => pick(mode)}
            style={{ border: "1px solid var(--border)", color: "inherit", borderRadius: 12, padding: "12px 20px", font: "inherit", background: "transparent", cursor: "pointer" }}>
            Reset
          </button>
        </div>
        <p style={{ color: "var(--muted)", marginTop: 18 }}>Focus rounds finished today: <strong>{rounds}</strong></p>
      </div>
    </div>
  );
}
