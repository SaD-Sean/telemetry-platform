import { full, status, intersects, unique, channelRange } from "./data.js";

// One physical event can span many channels, each with a different time interval.
// Keep that association when slicing and use the actual scored intervals for issues.
export function model(data, run, review) {
  const names = data.channels.map((c) => c.channel_id);
  const records = [],
    bands = Array.from({ length: 7 }, () => []);
  const ev = new Map(),
    byChannel = new Map(names.map((n) => [n, []]));
  const add = (k, n, r, e) => {
    const s = { k, n, r, e };
    bands[k].push(s);
    e.parts.push(s);
    byChannel.get(n)?.push(s);
  };
  for (const raw of data.events) {
    const k = ["anomaly", "rare_event", "communication_gap"].indexOf(raw.category);
    if (k < 0) continue;
    const e = {
      id: raw.event_id,
      k,
      title: raw.fault_type || raw.description || "",
      parts: [],
      results: new Map(),
    };
    for (const s of raw.spans) for (const n of s.channel_id ? [s.channel_id] : names) add(k, n, full(s), e);
    ev.set(e.id, e);
    records.push(e);
  }
  for (const [n, c] of Object.entries(review?.channels || {})) {
    for (const result of c.events) {
      const e = ev.get(result.event_id);
      if (!e) continue;
      e.results.set(n, result);
      const k = status(result);
      if (k == null) continue;
      for (const [a, z] of result.spans) {
        const r = [BigInt(a), BigInt(z) + 1n];
        for (const [kind, key] of [[k, k === 3 ? "uncovered" : "hit"]]) {
          const arr = c.intervals[key];
          let lo = 0,
            hi = arr.length;
          while (lo < hi) {
            const mid = (lo + hi) >> 1;
            if (BigInt(arr[mid][1]) < r[0]) lo = mid + 1;
            else hi = mid;
          }
          for (let i = lo; i < arr.length && BigInt(arr[i][0]) < r[1]; i++) {
            const l = BigInt(arr[i][0]),
              u = BigInt(arr[i][1]) + 1n;
            add(kind, n, [l < r[0] ? r[0] : l, u > r[1] ? r[1] : u], e);
          }
        }
      }
    }
    (c.intervals.unverified || []).forEach(([a, z], i) => {
      const e = { id: n + " · A-" + (i + 1), k: 6, title: "未评价告警", parts: [], results: new Map() };
      add(6, n, [BigInt(a), BigInt(z) + 1n], e);
      records.push(e);
    });
    c.intervals.false.forEach(([a, z], i) => {
      const e = { id: n + " · FP-" + (i + 1), k: 4, title: "独立误报", parts: [], results: new Map() };
      add(4, n, [BigInt(a), BigInt(z) + 1n], e);
      records.push(e);
    });
  }
  for (const e of records) {
    e.range = e.parts.reduce(([l, r], { r: [a, z] }) => [a < l ? a : l, z > r ? z : r], e.parts[0].r);
    e.names = unique(e.parts.map((s) => s.n));
  }
  records.sort((a, b) => (a.range[0] < b.range[0] ? -1 : a.range[0] > b.range[0] ? 1 : 0));
  return { records, names, bands, byChannel, run, extent: full(data.dataset) };
}
export function matches(parts, filters) {
  const labels = filters.filter((k) => k < 3),
    issues = filters.filter((k) => k >= 3);
  return (
    (!labels.length || parts.some((s) => labels.includes(s.k))) &&
    (!issues.length || parts.some((s) => issues.includes(s.k)))
  );
}
export function slice(m, v) {
  const scope = v.focus.length ? v.focus : m.names;
  const allowed = new Set(scope);
  const rows = [],
    channels = new Set();
  const bands = m.bands.map((list) => list.filter((s) => allowed.has(s.n) && intersects(s.r, v.range)));
  const map = new Map();
  for (const e of m.records) {
    if (!intersects(e.range, v.range)) continue;
    const parts = e.parts.filter((s) => allowed.has(s.n) && intersects(s.r, v.range));
    if (!parts.length) continue;
    const names = unique(parts.map((s) => s.n));
    for (const n of names) {
      if (!map.has(n)) map.set(n, []);
      map.get(n).push(e);
    }
    if (!matches(parts, v.filters)) continue;
    if (v.spot && !parts.some((s) => s.k === v.spot.k && intersects(s.r, v.spot.range))) continue;
    rows.push(e);
    for (const n of names)
      if (
        matches(
          parts.filter((s) => s.n === n),
          v.filters,
        )
      )
        channels.add(n);
  }
  const tested = scope.filter((n) => {
    const q = channelRange(m.run, n);
    return q && intersects(q, v.range);
  });
  return {
    scope,
    rows,
    bands,
    map,
    tested,
    channels: scope.filter((n) => !v.filters.length || channels.has(n)),
  };
}
