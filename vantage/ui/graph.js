/* Smooth line and bar graphs on canvas 2D. Drawn only when asked (no animation loop); device pixel
   ratio capped at 1.5 to keep memory low. */
"use strict";

const Graph = (() => {
  const kept = new Map();  // the theme's variables as read; restyle() forgets them
  const css = (name) => {
    if (!kept.has(name)) kept.set(name, getComputedStyle(document.documentElement).getPropertyValue(name).trim());
    return kept.get(name);
  };
  const EMPTY_MS = 10000;  // an empty graph that stays the same is drawn again this often, not every second
  const drawn = (canvas) => { if (canvas.dataset.drawn !== "1") canvas.dataset.drawn = "1"; };
  let style = 0;
  function restyle() { kept.clear(); style += 1; }  // after a change of theme, or when its font arrives
  const COLORS = { accent: "--c1", c2: "--c2", c3: "--c3" };
  const font = (px) => `${px}px ${css("--font-plain")}`;

  function setup(canvas) {
    const rect = canvas.getBoundingClientRect();
    const dpr = Math.min(window.devicePixelRatio || 1, 1.5);
    const w = Math.max(1, Math.round(rect.width * dpr)), h = Math.max(1, Math.round(rect.height * dpr));
    if (canvas.width !== w || canvas.height !== h) { canvas.width = w; canvas.height = h; }
    const ctx = canvas.getContext("2d");
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
    ctx.clearRect(0, 0, rect.width, rect.height);
    return { ctx, w: rect.width, h: rect.height };
  }

  /* Monotone cubic through the points (Fritsch-Carlson): smooth, never overshoots the data. */
  function smoothPath(ctx, pts) {
    const n = pts.length;
    if (n < 2) return;
    const dx = [], m = [], t = [];
    for (let i = 0; i < n - 1; i++) {
      dx[i] = pts[i + 1][0] - pts[i][0];
      m[i] = (pts[i + 1][1] - pts[i][1]) / dx[i];
    }
    t[0] = m[0]; t[n - 1] = m[n - 2];
    for (let i = 1; i < n - 1; i++) t[i] = m[i - 1] * m[i] <= 0 ? 0 : (m[i - 1] + m[i]) / 2;
    for (let i = 0; i < n - 1; i++) {
      if (m[i] === 0) { t[i] = 0; t[i + 1] = 0; continue; }
      const a = t[i] / m[i], b = t[i + 1] / m[i], s = a * a + b * b;
      if (s > 9) { const k = 3 / Math.sqrt(s); t[i] = k * a * m[i]; t[i + 1] = k * b * m[i]; }
    }
    ctx.moveTo(pts[0][0], pts[0][1]);
    for (let i = 0; i < n - 1; i++) {
      const d = dx[i] / 3;
      ctx.bezierCurveTo(pts[i][0] + d, pts[i][1] + t[i] * d, pts[i + 1][0] - d, pts[i + 1][1] - t[i + 1] * d,
        pts[i + 1][0], pts[i + 1][1]);
    }
  }

  /* series: [{values, color: "accent"|"c2"|"c3", fill: bool}]; opts: {min, max, grid, labels, thin,
     xs: [0..1 for each value] (live graphs: position by time), unit: text after the axis numbers}.
     A null value is a gap: the line stops and starts again after it. */
  function lines(canvas, series, opts = {}) {
    const { ctx, w, h } = setup(canvas);
    canvas.empty_ = null;
    const grid = opts.grid !== false;
    const padL = grid ? 30 : 0, padB = grid ? 18 : 2, padT = 6, padR = 2;
    const all = series.flatMap((s) => s.values).filter((v) => v !== null && v !== undefined && isFinite(v));
    let min = opts.min ?? (all.length ? Math.min(...all) : 0), max = opts.max ?? (all.length ? Math.max(...all) : 1);
    if (opts.fit && all.length) { min = Math.min(min, Math.min(...all)); max = Math.max(max, Math.max(...all)); }
    const span = max - min || 1;
    const x = (i, n) => padL + (opts.xs ? opts.xs[i] : i / Math.max(1, n - 1)) * (w - padL - padR);
    const y = (v) => padT + (1 - (v - min) / span) * (h - padT - padB);
    if (grid) {
      ctx.font = font(11);
      ctx.fillStyle = css("--mute");
      ctx.strokeStyle = css("--grid");
      ctx.lineWidth = 1;
      for (let k = 0; k <= 4; k++) {
        const v = min + (span * k) / 4, yy = Math.round(y(v)) + 0.5;
        ctx.beginPath(); ctx.setLineDash([3, 4]); ctx.moveTo(padL, yy); ctx.lineTo(w - padR, yy); ctx.stroke();
        ctx.fillText(opts.axis ? opts.axis(v) : String(Math.round(v)), 0, yy + 4);
      }
      ctx.setLineDash([]);
      if (opts.labels) {
        const last = opts.labels.length - 1;
        opts.labels.forEach((text, k) => {  // the ends line up with the graph's edges instead of hanging over
          ctx.textAlign = k === 0 ? "left" : k === last ? "right" : "center";
          ctx.fillText(text, padL + (k / last) * (w - padL - padR), h - 3);
        });
        ctx.textAlign = "left";
      }
    }
    for (const s of series) {
      const color = css(COLORS[s.color || "accent"]);
      const runs = [];
      let run = [];
      s.values.forEach((v, i) => {
        if (v === null || v === undefined || !isFinite(v)) { if (run.length) runs.push(run); run = []; return; }
        run.push([x(i, s.values.length), y(Math.min(max, Math.max(min, v)))]);
      });
      if (run.length) runs.push(run);
      for (const pts of runs) {
        if (pts.length === 1) {
          ctx.beginPath(); ctx.arc(pts[0][0], pts[0][1], 2, 0, Math.PI * 2); ctx.fillStyle = color; ctx.fill();
          continue;
        }
        if (s.fill !== false) {
          const g = ctx.createLinearGradient(0, padT, 0, h - padB);
          g.addColorStop(0, hexA(color, Number(css("--fill-op"))));
          g.addColorStop(1, hexA(color, 0));
          ctx.beginPath(); smoothPath(ctx, pts);
          ctx.lineTo(pts[pts.length - 1][0], h - padB); ctx.lineTo(pts[0][0], h - padB); ctx.closePath();
          ctx.fillStyle = g; ctx.fill();
        }
        ctx.beginPath(); smoothPath(ctx, pts);
        ctx.strokeStyle = color; ctx.lineWidth = Number(css("--line-w")) * (opts.thin ? 8 / 11 : 1);
        ctx.shadowColor = hexA(color, 0.7); ctx.shadowBlur = 10 * Number(css("--neon"));
        ctx.setLineDash(s.dash ? [6, 4] : []);
        ctx.stroke();
        ctx.setLineDash([]);
        ctx.shadowBlur = 0;
      }
    }
    drawn(canvas);
  }

  /* No data (yet): a dashed baseline and, if given, a short text. */
  function empty(canvas, text) {
    const rect = canvas.getBoundingClientRect(), same = [text, rect.width, rect.height, window.devicePixelRatio, style].join("|");
    if (canvas.empty_ && canvas.empty_.same === same && Math.abs(Date.now() - canvas.empty_.at) < EMPTY_MS) return;
    canvas.empty_ = { same, at: Date.now() };
    const { ctx, w, h } = setup(canvas);
    ctx.strokeStyle = css("--grid"); ctx.lineWidth = 1; ctx.setLineDash([3, 4]);
    ctx.beginPath(); ctx.moveTo(0, Math.round(h - 2) + 0.5); ctx.lineTo(w, Math.round(h - 2) + 0.5); ctx.stroke();
    ctx.setLineDash([]);
    if (text) {
      ctx.font = font(12); ctx.fillStyle = css("--mute"); ctx.textAlign = "center";
      ctx.fillText(text, w / 2, h / 2 + 4); ctx.textAlign = "left";
    }
    drawn(canvas);
  }

  /* opts: {top: the smallest top of the scale, value: (v) => text above a bar ("" for none)}. */
  function bars(canvas, values, labels, opts = {}) {
    const { ctx, w, h } = setup(canvas);
    canvas.empty_ = null;
    const padB = 18, padT = opts.value ? 18 : 8, max = Math.max(...values, opts.top ?? 1), n = values.length;
    const slot = w / n, bw = Math.min(28, slot * 0.6);
    const r = Math.min(5, parseFloat(css("--radius-sm")) / 2);
    const color = css("--accent"), hi = css("--c1");
    ctx.font = font(11); ctx.textAlign = "center"; ctx.fillStyle = css("--mute");
    values.forEach((v, i) => {
      const bh = (v / max) * (h - padB - padT), x0 = i * slot + (slot - bw) / 2, y0 = h - padB - bh;
      if (bh > 0) {
        const g = ctx.createLinearGradient(0, y0, 0, h - padB);
        g.addColorStop(0, hi); g.addColorStop(1, color);
        ctx.fillStyle = g;
        ctx.beginPath();
        if (ctx.roundRect) ctx.roundRect(x0, y0, bw, Math.max(bh, 2), [r, r, Math.min(2, r), Math.min(2, r)]); else ctx.rect(x0, y0, bw, Math.max(bh, 2));
        ctx.fill();
      }
      ctx.fillStyle = css("--mute");
      if (labels && labels[i]) ctx.fillText(labels[i], x0 + bw / 2, h - 4);
      const text = opts.value ? opts.value(v) : "";
      if (text) { ctx.fillStyle = css("--dim"); ctx.fillText(text, x0 + bw / 2, y0 - 5); }
    });
    drawn(canvas);
  }

  function hexA(color, a) {
    const m = /^#([0-9a-f]{6})$/i.exec(color);
    if (!m) return color;
    const n = parseInt(m[1], 16);
    return `rgba(${n >> 16}, ${(n >> 8) & 255}, ${n & 255}, ${a})`;
  }

  /* Repeatable made-up numbers for the previews (no live data yet). */
  function sample(seed, n, base, swing, noise) {
    let s = seed * 9973 + 7;
    const rnd = () => ((s = (s * 16807) % 2147483647) / 2147483647);
    const out = [];
    for (let i = 0; i < n; i++) {
      out.push(base + swing * Math.sin(i / (n / 5) + seed) + swing * 0.4 * Math.sin(i / 2.3 + seed * 2) + (rnd() - 0.5) * noise);
    }
    return out;
  }

  return { lines, bars, empty, sample, restyle };
})();
