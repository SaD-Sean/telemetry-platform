import { esc } from "../datasets/common.js";
import { colors, names, clamp } from "./chart.js";
const icons = {
  channels: "M1 12h5l3-9 5 18 3-9h6",
  samples: "M4 20V9m5 11V4m5 16v-7m5 7V7",
  rare_event: "M12 2 22 12 12 22 2 12Z M12 8v5m0 3v.1",
  communication_gap: "M2 2l20 20M8 5a17 17 0 0 1 14 3M2 8l2-1m2 5 2-1m5 3 3 2M12 20h.1",
  anomaly: "M2 12h5l3-9 4 18 3-9h5",
  score: "M2 13h4l4 6L20 5",
  issues: "M12 3 2 21h20Z M12 10v4m0 3v.1",
};
export const num = (n) => (n == null ? "—" : n.toLocaleString("zh-CN"));
function spark(events, kind, d) {
  const bins = new Array(24).fill(0);
  for (const ev of events)
    if (ev.category === kind) {
      const start = ev.spans.reduce(
        (t, s) => (BigInt(s.start_time) < t ? BigInt(s.start_time) : t),
        BigInt(d.end_time),
      );
      bins[
        clamp(
          Math.floor(
            (24 * Number(start - BigInt(d.start_time))) /
              (Number(BigInt(d.end_time) - BigInt(d.start_time)) || 1),
          ),
          0,
          23,
        )
      ]++;
    }
  const max = Math.max(1, ...bins);
  return `<svg class="mini" viewBox="0 0 96 36" aria-hidden="true">${bins
    .map((n, i) => {
      const h = 1 + (33 * n) / max;
      return `<rect x="${i * 4}" y="${36 - h}" width="2.7" height="${h}" rx="1.3"/>`;
    })
    .join("")}</svg>`;
}
function card(key, title, n, sub = "", extra = "") {
  return `<div class="stat" style="--tone:${colors[key] || { samples: "#138875", issues: "#834fd3" }[key] || "#365dd5"}">
 <span><svg viewBox="0 0 24 24" aria-hidden="true"><path d="${icons[key]}"/></svg>${title}</span><div><strong>${num(n)}</strong>${sub ? `<small>${esc(sub)}</small>` : ""}${extra}</div></div>`;
}
export function datasetStats({ dataset: d, events, channels }) {
  const systems = new Set(channels.map((c) => c.subsystem).filter(Boolean));
  return `<div class="stats">${card("channels", "遥测通道", channels.length, systems.size ? systems.size + " 个子系统" : "")}
 ${card("samples", "采样点数", d.rows)}
 ${["anomaly", "rare_event", "communication_gap"].map((k) => card(k, k === "anomaly" ? "异常事件" : names[k], d.labels_complete == null ? null : d.categories[k] || 0, "", d.categories[k] ? spark(events, k, d) : "")).join("")}</div>`;
}
export function runStats(run, review) {
  const all = Object.values(review.channels);
  const sum = (f) => all.reduce((n, v) => n + f(v), 0);
  const faults = all.flatMap((c) => c.events).filter((e) => e.valid);
  const problems = faults.filter((e) => e.valid !== e.covered).length + sum((c) => c.counts.false);
  return `<div class="stats">${card("channels", "检测通道", run.channels.length)}${card("samples", "处理采样点", run.processed)}${card(
    "score",
    "有效评分",
    sum((c) => c.scored),
  )}${card("anomaly", "可评估通道事件", faults.length)}${card("issues", "本轮问题", problems)}</div>`;
}
export function intervals(data, run, review) {
  const ids = new Set(run?.channels || data.channels.map((c) => c.channel_id));
  const labels = [],
    results = [],
    issues = [],
    annotations = new Map();
  const entry = (kind, id, a, b, event = "") => ({ kind, id, a: BigInt(a), b: BigInt(b), event });
  for (const ev of data.events) {
    annotations.set(ev.event_id, ev);
    for (const span of ev.spans) {
      const targets = span.channel_id === null ? ids : [span.channel_id];
      for (const id of targets)
        if (ids.has(id)) labels.push(entry(ev.category, id, span.start_time, span.end_time, ev.event_id));
    }
  }
  for (const [id, channel] of Object.entries(review?.channels || {})) {
    for (const [kind, spans] of Object.entries(channel.intervals)) {
      if (kind === "uncovered") continue;
      for (const [a, b] of spans) {
        const r = entry(kind, id, a, b);
        results.push(r);
        if (kind === "false") issues.push({ ...r, spans: [r] });
      }
    }
    for (const ev of channel.events) {
      if (!ev.valid || ev.valid === ev.covered) continue;
      const kind = ev.covered ? "partial" : "miss";
      const spans = ev.spans.map(([a, b]) => entry(kind, id, a, b, ev.event_id));
      const issue = { ...spans[0], b: spans.at(-1).b, covered: ev.covered, valid: ev.valid, spans };
      issues.push(issue);
      for (const s of spans) {
        for (const [l, r] of channel.intervals.uncovered) {
          if (BigInt(l) > s.b) break;
          if (BigInt(r) < s.a) continue;
          results.push({ ...s, a: BigInt(l) > s.a ? BigInt(l) : s.a, b: BigInt(r) < s.b ? BigInt(r) : s.b });
        }
      }
    }
  }
  const order = (x, y) => Number(x.a - y.a) || x.id.localeCompare(y.id);
  labels.sort(order);
  issues.sort(order);
  return { labels, results, issues, annotations };
}
