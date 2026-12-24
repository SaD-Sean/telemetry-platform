import { time } from "../datasets/common.js";

export const colors = {
  anomaly: "#bf3850",
  rare_event: "#c9801a",
  normal: "#16836e",
  communication_gap: "#7e879f",
};
export function plot(canvas, series, spans, channel, range, zoom, threshold = null) {
  const start = BigInt(range.start_ns),
    end = BigInt(range.end_ns) - 1n;
  const extent = Number(end - start) || 1;
  const discrete =
    threshold === null && ["categorical", "bitmask", "boolean", "discrete"].includes(channel.semantic_type);
  const pts = series.points;
  const legend = canvas.nextElementSibling;
  let from = null;
  const xOffset = 88,
    right = 16;
  let width = 0;
  function paint() {
    width = canvas.clientWidth - xOffset - right;
    if (width <= 0) return;
    const scale = devicePixelRatio || 1;
    canvas.width = canvas.clientWidth * scale;
    canvas.height = 215 * scale;
    const g = canvas.getContext("2d");
    g.scale(scale, scale);
    g.font = "12px system-ui";
    const x = (t) => xOffset + (width * Number(BigInt(t) - start)) / extent;
    const values = pts.filter((p) => p[1] != null).map((p) => Number(p[1]));
    if (threshold != null) values.push(threshold);
    if (!values.length) {
      g.fillStyle = "#4d6275";
      g.fillText("该范围内没有有效数据", xOffset, 90);
      return;
    }
    const lo = Math.min(...values),
      hi = Math.max(...values);
    const y = (v) => (hi === lo ? 90 : 166 - (Number(v - lo) / (hi - lo)) * 150);
    for (const s of spans) {
      g.fillStyle = colors[s.category] + "29";
      const left = Math.max(xOffset, x(s.start_time)),
        last = Math.min(xOffset + width, x(s.end_time));
      g.fillRect(left, 8, Math.max(2, last - left), 168);
    }
    g.fillStyle = "#526780";
    g.strokeStyle = "#e0e7ef";
    for (let i = 0; i <= 4; i++) {
      const p = 16 + i * 37.5;
      g.beginPath();
      g.moveTo(xOffset, p);
      g.lineTo(xOffset + width, p);
      g.stroke();
      if (hi !== lo || i === 2)
        g.fillText(Number((hi - (i * (hi - lo)) / 4).toPrecision(5)).toString(), 1, p + 4, 80);
    }
    g.fillText(time(start), xOffset, 200, width / 2 - 4);
    g.textAlign = "right";
    g.fillText(time(end), width + xOffset, 200, width / 2 - 4);
    if (threshold != null) {
      g.strokeStyle = "#c9801a";
      g.setLineDash([5, 4]);
      g.beginPath();
      g.moveTo(xOffset, y(threshold));
      g.lineTo(xOffset + width, y(threshold));
      g.stroke();
      g.setLineDash([]);
      g.fillStyle = "#087765";
      for (const [t, , alarm] of pts) if (alarm) g.fillRect(x(t), 174, Math.max(2, width / pts.length), 6);
    }
    g.strokeStyle = "#3e55a6";
    g.lineWidth = 1.6;
    g.beginPath();
    let last = null;
    for (const [t, v] of pts) {
      if (v == null) {
        last = null;
        continue;
      }
      if (last == null) {
        g.moveTo(x(t), y(v));
        g.lineTo(x(t) + 1, y(v));
      } else if (discrete) g.lineTo(x(t), y(last));
      g.lineTo(x(t), y(v));
      last = v;
    }
    g.stroke();
  }
  const observer = new ResizeObserver(paint);
  observer.observe(canvas);
  const fraction = (e) => Math.min(1, Math.max(0, (e.offsetX - xOffset) / width));
  const at = (f) => start + BigInt(Math.round(extent * f));
  canvas.onpointermove = (e) => {
    if (!pts.length) return;
    const t = at(fraction(e));
    const best = pts.reduce((p, q) =>
      Math.abs(Number(BigInt(q[0]) - t)) < Math.abs(Number(BigInt(p[0]) - t)) ? q : p,
    );
    const text = channel.attributes?.enum_map?.[best[1]];
    legend.textContent =
      time(best[0]) + " UTC · " + (best[1] ?? "缺测") + (text ? " · " + text : "") + (best[2] ? " · 告警" : "");
  };
  canvas.onwheel = (e) => {
    e.preventDefault();
    zoom(fraction(e), e.deltaY > 0 ? 2 : 0.5);
  };
  canvas.onpointerdown = (e) => {
    from = e.clientX;
    canvas.setPointerCapture(e.pointerId);
  };
  canvas.onpointerup = (e) => {
    if (from !== null && Math.abs(e.clientX - from) > 4) zoom(0.5, 1, (from - e.clientX) / width);
    from = null;
  };
  return () => observer.disconnect();
}
