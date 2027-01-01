/**
 * The Entity's living form drawn on a 2D canvas (F063): the same light as entity_form3d.js, fewer particles, for a
 * browser without WebGL (or a lost WebGL context). Loaded only when needed by entity_avatar.js.
 *
 *   createForm2d(canvas)   {draw(look, colors, color, time, level), resize(width, height, ratio), dispose()}, or null
 *                          without a 2D context (entity_avatar.js then leaves the CSS form, entity_avatar.css)
 */

const POINTS = 140;

function field(x, y, z, t) {
  return Math.sin(x * 3.1 + t * 0.9 + Math.sin(y * 2.3 - t * 0.7))
    * Math.sin(y * 2.7 - t * 0.6 + Math.sin(z * 3.3 + t * 0.5))
    * Math.sin(z * 2.9 + t * 0.8 + Math.sin(x * 1.9 - t * 0.4));
}

const rgba = (rgb, alpha) => `rgba(${rgb.map((c) => Math.round(c * 255)).join(", ")}, ${Math.max(0, Math.min(1, alpha))})`;

export function createForm2d(canvas) {
  const ctx = canvas.getContext("2d");
  if (!ctx) return null;
  const golden = Math.PI * (3 - Math.sqrt(5));
  const points = Array.from({ length: POINTS }, (_, index) => {
    const y = 1 - (index / (POINTS - 1)) * 2;
    const radius = Math.sqrt(1 - y * y);
    return { x: Math.cos(golden * index) * radius, y, z: Math.sin(golden * index) * radius, seed: Math.random() };
  });
  let size = { width: 1, height: 1, ratio: 1 };
  let angle = 0;
  let lastTime = 0;
  let fieldTime = 0;

  return {
    kind: "2d",
    resize(width, height, ratio) {
      size = { width, height, ratio };
      canvas.width = Math.max(1, Math.round(width * ratio));
      canvas.height = Math.max(1, Math.round(height * ratio));
    },
    draw(look, colors, color, time, level) {
      const dt = Math.max(0, Math.min(0.1, time - lastTime));
      lastTime = time;
      angle += look.spin * dt;
      fieldTime += dt * look.speed;
      const { width, height, ratio } = size;
      const scale = (Math.min(width, height) / 2) * ratio * 0.62;
      const cx = (width * ratio) / 2;
      const cy = (height * ratio) / 2;
      const voice = level * look.voice;
      const breath = look.breathe * Math.sin(time * Math.PI * 2 * look.breatheHz);
      ctx.setTransform(1, 0, 0, 1, 0, 0);
      ctx.clearRect(0, 0, canvas.width, canvas.height);
      ctx.globalCompositeOperation = colors.light ? "source-over" : "lighter";
      const core = ctx.createRadialGradient(cx, cy, 0, cx, cy, scale * (1.15 + breath * 2 + voice * 0.3));
      core.addColorStop(0, rgba(color, (0.42 + 0.35 * voice) * look.glow));
      core.addColorStop(1, rgba(color, 0));
      ctx.fillStyle = core;
      ctx.fillRect(0, 0, canvas.width, canvas.height);
      const cos = Math.cos(angle);
      const sin = Math.sin(angle);
      const dot = Math.max(0.8, scale / 30);
      for (const p of points) {
        const twist = look.swirl * (p.y * 1.7);
        const tx = Math.cos(twist) * p.x + Math.sin(twist) * p.z;
        const tz = -Math.sin(twist) * p.x + Math.cos(twist) * p.z;
        const n = field(tx * 1.3, p.y * 1.3, tz * 1.3, fieldTime);
        const ripple = 0.5 + 0.5 * Math.sin(fieldTime * 2.4 - p.y * 5 + p.seed * 3);
        const r = 0.82 + breath + look.energy * n + voice * (0.14 + 0.2 * n) - look.inward * (0.1 + 0.06 * ripple);
        const x = (cos * tx + sin * tz) * r;
        const z = (-sin * tx + cos * tz) * r;
        const front = 0.35 + 0.65 * (0.5 + 0.5 * z);
        ctx.fillStyle = rgba(color, look.glow * front * (colors.light ? 0.75 : 0.9));
        ctx.beginPath();
        ctx.arc(cx + x * scale, cy - p.y * r * scale, dot * (0.6 + 0.4 * p.seed) * (1 + 0.4 * voice), 0, Math.PI * 2);
        ctx.fill();
      }
    },
    dispose() {},
  };
}
