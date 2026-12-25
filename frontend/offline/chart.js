import { time } from "../datasets/common.js";

export const names = {
  anomaly: "异常",
  rare_event: "稀有事件",
  communication_gap: "通信中断",
  normal: "确认正常",
  miss: "漏报",
  false: "误报",
  partial: "覆盖不足",
  hit: "正确告警区间",
  unknown: "待核实告警",
};
export const colors = {
  anomaly: "#ea4957",
  rare_event: "#efbb22",
  communication_gap: "#94a3b8",
  normal: "#9cbda6",
  miss: "#8546cf",
  false: "#286ee0",
  partial: "#0daeb6",
  hit: "#199570",
  unknown: "#b87030",
  value: "#1e5ce2",
  score: "#00675f",
  threshold: "#e7ac00",
};
export const clamp = (a, b, c) => (a < b ? b : a > c ? c : a);
export const offset = (duration, f) => BigInt(Math.round(Number(duration) * f));
export const overlap = ({ a, b }, lo, hi) => a <= hi && b >= lo;
const frac = (t, a, b) => Number(t - a) / (Number(b - a) || 1);
export function tick(t, width) {
  const value = time(t);
  if (width > 86400000000000n * 120n) return value.slice(0, 10);
  if (width > 86400000000000n) return value.slice(5, 16);
  if (width >= 600000000000n) return value.slice(11, 16);
  return value.slice(11, width >= 10000000000n ? 19 : undefined);
}
function surface(el, h) {
  const w = Math.max(1, el.clientWidth),
    d = window.devicePixelRatio || 1;
  el.width = Math.round(w * d);
  el.height = Math.round(h * d);
  el.style.height = h + "px";
  const g = el.getContext("2d");
  g.scale(d, d);
  g.font = "11px system-ui";
  g.textBaseline = "middle";
  return [g, w];
}
function axis(g, w, y, a, b) {
  const n = Math.max(1, Math.floor(w / 145));
  g.fillStyle = "#536883";
  for (let i = 0; i <= n; i++) {
    g.textAlign = i === 0 ? "left" : i === n ? "right" : "center";
    g.fillText(
      tick(clamp(a + offset(b - a, i / n), a, b), b - a),
      i === 0 ? 6 : i === n ? w - 6 : (w * i) / n,
      y,
      Math.min(133, (w / n) * 0.86),
    );
  }
  g.textAlign = "left";
}
// One channel contributes at most once per category and time bin.
export function overview(canvas, entries, domain, levels, results) {
  const [a, b] = domain,
    h = results ? 156 : 94,
    [g, w] = surface(canvas, h);
  const bins = Math.max(1, Math.floor(w / 3)),
    traces = new Map(),
    step = w / bins;
  for (const e of entries) {
    if (!overlap(e, a, b) || !levels[e.kind]) continue;
    if (!traces.has(e.kind))
      traces.set(
        e.kind,
        Array.from({ length: bins }, () => new Set()),
      );
    const line = traces.get(e.kind);
    const x = (t) => clamp(Math.floor(frac(t, a, b) * bins), 0, bins - 1);
    for (let i = x(e.a); i <= x(e.b); i++) line[i].add(e.id);
  }
  const rows = Array.from({ length: bins }, () => ({}));
  for (const [kind, line] of traces)
    line.forEach((s, i) => {
      rows[i][kind] = s.size;
    });
  function half(keys, y, dir) {
    const height = results ? 61 : 65;
    const peak = Math.max(1, ...rows.map((r) => keys.reduce((sum, k) => sum + (r[k] || 0), 0)));
    g.fillStyle = "#e5edf7";
    for (let i = 0; i <= 2; i++) g.fillRect(0, y + (dir * i * height) / 2, w, 1);
    rows.forEach((r, i) => {
      let pos = y;
      for (const k of keys)
        if (r[k]) {
          const length = (dir * height * r[k]) / peak;
          g.fillStyle = colors[k] + (levels[k] === 1 ? "38" : "");
          g.fillRect(step * i, pos, step + 0.15, length);
          pos += length;
        }
    });
    return peak;
  }
  const up = half(["anomaly", "rare_event", "communication_gap", "normal"], 67, -1);
  const down = results ? half(["miss", "false", "partial", "hit", "unknown"], 91, 1) : null;
  axis(g, w, 79, a, b);
  return {
    up,
    down,
    tooltip: (f) => {
      const i = clamp(Math.floor(f * bins), 0, bins - 1);
      return [
        tick(a + offset(b - a, i / bins), b - a),
        ...Object.entries(rows[i])
          .filter(([, v]) => v)
          .map(([k, v]) => names[k] + " " + v),
      ].join(" · ");
    },
  };
}
function closest(pts, t) {
  if (!pts.length) return null;
  let lo = 0,
    hi = pts.length - 1;
  while (lo < hi) {
    const mid = (lo + hi) >> 1;
    if (BigInt(pts[mid][0]) < t) lo = mid + 1;
    else hi = mid;
  }
  return lo && t - BigInt(pts[lo - 1][0]) <= BigInt(pts[lo][0]) - t ? pts[lo - 1] : pts[lo];
}
const fmt = (v) => (v == null ? "—" : typeof v === "number" ? String(Number(v.toPrecision(6))) : String(v));
export function waveform(canvas, data, channel, entries, range, levels, lines) {
  const [a, b] = range,
    scored = !!data.scores,
    h = scored ? 150 : 102,
    [g, w] = surface(canvas, h);
  const x = (t) => w * frac(BigInt(t), a, b);
  const split = scored ? 65 : 80;
  const tracks = entries.filter((e) => levels[e.kind] && overlap(e, a, b));
  for (const e of tracks) {
    const result = ["hit", "partial", "miss", "false", "unknown"].includes(e.kind);
    const y = result ? split : 0,
      dy = result ? h - 22 - y : split;
    const l = Math.max(0, x(e.a)),
      r = Math.min(w, x(e.b)),
      dim = levels[e.kind] === 1;
    g.fillStyle = colors[e.kind] + (dim ? "09" : result ? "32" : "20");
    g.fillRect(l, y, Math.max(2, r - l), dy);
    g.fillStyle = colors[e.kind] + (dim ? "52" : "a0");
    g.fillRect(l, y, 1, dy);
    g.fillRect(r, y, 1, dy);
    if (!dim && r - l > 37) {
      g.fillStyle =
        { rare_event: "#896700", communication_gap: "#536780", partial: "#047981" }[e.kind] || colors[e.kind];
      const label = names[e.kind] + (e.event ? " · " + e.event : "");
      g.fillText(g.measureText(label).width < r - l - 7 ? label : names[e.kind], l + 4, y + 9, r - l - 6);
    }
  }
  g.fillStyle = "#dbe4f0";
  g.fillRect(0, split, w, 1);
  function draw(key, points, top, height, discrete = false) {
    let low = Infinity,
      high = -Infinity;
    for (const [, v] of points)
      if (v != null) {
        low = Math.min(low, Number(v));
        high = Math.max(high, Number(v));
      }
    const th = key === "score" && lines.threshold ? data.threshold : null;
    if (th != null) {
      low = Math.min(low, th);
      high = Math.max(high, th);
    }
    if (!Number.isFinite(low)) return;
    const y = (v) => top + height * (high === low ? 0.5 : (high - Number(v)) / (high - low));
    if (th != null) {
      g.strokeStyle = colors.threshold;
      g.setLineDash([6, 4]);
      g.beginPath();
      g.moveTo(0, y(th));
      g.lineTo(w, y(th));
      g.stroke();
      g.setLineDash([]);
    }
    if (!lines[key]) return;
    g.strokeStyle = colors[key];
    g.lineWidth = 1.45;
    g.beginPath();
    let last = null;
    const gaps = entries.filter((e) => e.kind === "communication_gap" && overlap(e, a, b));
    for (const [t, v] of points) {
      if (v == null) {
        last = null;
        continue;
      }
      const px = x(t),
        py = y(v);
      if (!last || gaps.some((e) => e.a <= BigInt(t) && e.b >= last.t)) {
        g.moveTo(px, py);
        g.lineTo(px + 1, py);
      } else {
        if (discrete) g.lineTo(px, last.y);
        g.lineTo(px, py);
      }
      last = { t: BigInt(t), y: py };
    }
    g.stroke();
  }
  draw(
    "value",
    data.points,
    20,
    split - 27,
    ["boolean", "categorical", "discrete", "bitmask"].includes(channel.semantic_type),
  );
  if (scored) draw("score", data.scores.points, split + 19, h - split - 47);
  if (!data.rows) {
    g.fillStyle = "#58708d";
    g.fillText("此选区无采样点", 8, 34);
  }
  axis(g, w, h - 10, a, b);
  return (f) => {
    const t = a + offset(b - a, f),
      p = closest(data.points, t),
      s = scored ? closest(data.scores.points, t) : null;
    const v = p?.[1],
      display = channel.attributes?.enum_map?.[v] ?? fmt(v);
    const parts = [time(p?.[0] ?? t)];
    if (lines.value) parts.push("遥测 " + display);
    if (scored && lines.score)
      parts.push("评分 " + fmt(s?.[1]) + (s && s[0] !== p?.[0] ? "（" + time(s[0]) + "）" : ""));
    if (scored && lines.threshold) parts.push("阈值 " + fmt(data.threshold));
    return parts.join(" · ");
  };
}

export function gestures(canvas, { overview, domain, range, change, hover, pick, preview }) {
  let drag = null;
  const ratio = (e) => clamp((e.clientX - canvas.getBoundingClientRect().left) / canvas.clientWidth, 0, 1);
  const [a, b] = overview ? domain : range,
    span = b - a;
  const at = (f) => clamp(a + offset(span, f), a, b);
  function move(e) {
    const f = ratio(e);
    if (!drag) {
      hover(f);
      return;
    }
    const dx = offset(span, f - drag.x);
    if (drag.mode === "pan") {
      const l = clamp(range[0] + (overview ? dx : -dx), domain[0], domain[1] - (range[1] - range[0]));
      return [l, l + range[1] - range[0]];
    }
    if (drag.mode === "left") return [clamp(at(f), a, range[1]), range[1]];
    if (drag.mode === "right") return [range[0], clamp(at(f), range[0], b)];
    return [at(Math.min(f, drag.x)), at(Math.max(f, drag.x))];
  }
  canvas.onpointerdown = (e) => {
    if (e.button !== 0) return;
    const f = ratio(e),
      edge = 7 / canvas.clientWidth,
      l = frac(range[0], a, b),
      r = frac(range[1], a, b);
    let mode = "box";
    if (!e.shiftKey)
      mode = !overview
        ? "pan"
        : Math.abs(f - l) < edge
          ? "left"
          : Math.abs(f - r) < edge
            ? "right"
            : f > l && f < r && r - l < 0.999
              ? "pan"
              : "box";
    drag = { x: f, mode };
    canvas.setPointerCapture(e.pointerId);
    hover(null);
  };
  canvas.onpointermove = (e) => {
    const next = move(e);
    if (next) preview(next, drag.mode);
  };
  canvas.onpointerleave = () => hover(null);
  canvas.onpointercancel = () => {
    drag = null;
    preview(null);
  };
  canvas.onpointerup = (e) => {
    if (!drag) return;
    const next = move(e),
      click = Math.abs(ratio(e) - drag.x) * canvas.clientWidth < 4;
    drag = null;
    preview(null);
    if (click) pick(at(ratio(e)));
    else change(next);
  };
  canvas.onwheel = (e) => {
    if (!e.shiftKey) return;
    e.preventDefault();
    const delta = e.deltaY || e.deltaX;
    if (delta) change(null, { factor: delta > 0 ? 1.5 : 2 / 3, anchor: at(ratio(e)) });
  };
}
