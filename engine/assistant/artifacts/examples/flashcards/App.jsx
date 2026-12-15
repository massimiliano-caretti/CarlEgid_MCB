import { useState } from "react";

const CARDS = [
  { q: "Capital of Portugal", a: "Lisbon" },
  { q: "Capital of Canada", a: "Ottawa" },
  { q: "Capital of Kenya", a: "Nairobi" },
  { q: "Capital of Australia", a: "Canberra" },
  { q: "Capital of Norway", a: "Oslo" },
  { q: "Capital of Chile", a: "Santiago" },
];

export default function App() {
  const [index, setIndex] = useState(0);
  const [shown, setShown] = useState(false);
  const [known, setKnown] = useState(0);
  const finished = index >= CARDS.length;

  const next = (right) => { if (right) setKnown((k) => k + 1); setShown(false); setIndex((i) => i + 1); };
  const restart = () => { setIndex(0); setKnown(0); setShown(false); };

  const page = { minHeight: "100vh", display: "grid", placeItems: "center", background: "var(--bg)",
    fontFamily: "system-ui, sans-serif", color: "var(--ink)", padding: 16 };
  const card = { width: "min(420px, 90vw)", minHeight: 220, borderRadius: 18, background: "var(--surface)", border: "1px solid var(--border)", boxShadow: "0 12px 30px rgba(0,0,0,.12)",
    display: "flex", flexDirection: "column", alignItems: "center", justifyContent: "center", padding: 28, textAlign: "center", cursor: "pointer" };
  const button = (bg, fg) => ({ border: 0, borderRadius: 10, padding: "10px 18px", font: "600 15px system-ui", background: bg, color: fg, cursor: "pointer" });

  if (finished) {
    return (
      <div style={page}>
        <div style={card}>
          <h2 style={{ margin: 0 }}>Well done</h2>
          <p style={{ color: "var(--muted)" }}>You knew {known} of {CARDS.length} capitals.</p>
          <button style={button("#c2643f", "#fff")} onClick={restart}>Study again</button>
        </div>
      </div>
    );
  }
  const current = CARDS[index];
  return (
    <div style={page}>
      <div>
        <div style={{ height: 6, borderRadius: 6, background: "var(--border)", marginBottom: 18, overflow: "hidden" }}>
          <div style={{ width: `${(index / CARDS.length) * 100}%`, height: "100%", background: "#c2643f", transition: "width .3s" }} />
        </div>
        <div style={card} onClick={() => setShown(true)}>
          <small style={{ color: "var(--muted)", letterSpacing: ".08em", textTransform: "uppercase" }}>Card {index + 1} of {CARDS.length}</small>
          <h2 style={{ margin: "14px 0" }}>{current.q}</h2>
          {shown ? <p style={{ fontSize: 26, margin: 0, color: "#c2643f", fontWeight: 600 }}>{current.a}</p>
            : <p style={{ color: "var(--muted)", margin: 0 }}>Tap to reveal the answer</p>}
        </div>
        {shown && (
          <div style={{ display: "flex", gap: 10, justifyContent: "center", marginTop: 18 }}>
            <button style={button("var(--grid)", "var(--ink)")} onClick={() => next(false)}>Still learning</button>
            <button style={button("#4f8a6b", "#fff")} onClick={() => next(true)}>I knew it</button>
          </div>
        )}
      </div>
    </div>
  );
}
