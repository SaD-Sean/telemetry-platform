export async function request(path, body, method = body === undefined ? "GET" : "POST", options = {}) {
  const res = await fetch(path, {
    method,
    cache: "no-store",
    ...(body === undefined
      ? {}
      : { headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) }),
    ...options,
  });
  if (res.status === 204) return null;
  const data = await res.json().catch(() => null);
  if (!res.ok || !data) {
    const d = data?.detail;
    throw new Error(
      typeof d === "string"
        ? d
        : Array.isArray(d)
          ? d.map((x) => x.loc.slice(1).join(".") + " · " + x.msg).join("；")
          : "请求失败 (" + res.status + ")",
    );
  }
  return data;
}
export const phases = {
  completed: "已完成",
  failed: "运行失败",
  running: "运行中",
  interrupted: "中断",
  cancelled: "已取消",
  scoring: "评估中",
};
export const offline = (p) => "/projects/" + p.id + "/api/offline";
export const configs = (p) => "/api/projects/" + p.id + "/configs";
export const num = (x) => (x == null ? "—" : Number(x).toLocaleString("zh-CN"));
export const unique = (xs) => [...new Set(xs)];
export const intersects = ([a, z], [l, r]) => a < r && z > l;
export const same = (a, b) => a[0] === b[0] && a[1] === b[1];
export const full = (d) => [BigInt(d.start_time), BigInt(d.end_time) + 1n];
export const runRange = (r) => [BigInt(r.start_ns), BigInt(r.end_ns)];
export const rangeBody = ([a, z], channels) => ({ start_ns: String(a), end_ns: String(z), channels });
export const stamp = (s) => new Date(s * 1000).toLocaleString("zh-CN", { hour12: false });
// Keep nanosecond boundaries exact, including the exclusive right edge.
export function time(n) {
  n = BigInt(n);
  const sub = ((n % 1000000000n) + 1000000000n) % 1000000000n;
  const base = new Date(Number((n - sub) / 1000000n)).toISOString().slice(0, 19).replace("T", " ");
  return base + (sub ? "." + String(sub).padStart(9, "0").replace(/0+$/, "") : "");
}
export function parse(s) {
  const m = s.trim().match(/^(\d{4}-\d\d-\d\d)[ T](\d\d:\d\d)(?::(\d\d)(?:\.(\d{1,9}))?)?Z?$/);
  if (!m) throw Error("请按 UTC 日期和时间填写，可精确到纳秒");
  const iso = m[1] + "T" + m[2] + ":" + (m[3] || "00");
  const ms = Date.parse(iso + "Z");
  if (!Number.isFinite(ms) || new Date(ms).toISOString().slice(0, 19) !== iso) throw Error("日期或时间无效");
  return BigInt(ms) * 1000000n + BigInt((m[4] || "").padEnd(9, "0"));
}
export function readRange(start, end, extent) {
  const a = parse(start),
    z = parse(end) + 1n;
  if (a >= z || a < extent[0] || z > extent[1]) throw Error("请在数据集内选择有效的起止时间");
  return [a, z];
}
export function span([a, z]) {
  const l = time(a),
    r = time(z - 1n);
  if (l === r) return l;
  if (l.slice(0, 10) === r.slice(0, 10)) return l + " – " + r.slice(11);
  return l + " – " + r;
}
export function scaleRange([a, z], extent, f, ratio = 0.5) {
  const span = z - a;
  let w = BigInt(Math.max(1, Math.round(Number(span) * f)));
  if (w >= extent[1] - extent[0]) return extent.slice();
  let left = a + BigInt(Math.round(Number(span - w) * ratio));
  if (left < extent[0]) left = extent[0];
  if (left + w > extent[1]) left = extent[1] - w;
  return [left, left + w];
}
export function channelRange(run, n) {
  if (!run?.channels.includes(n)) return null;
  const [l, r] = runRange(run);
  return [BigInt(run.starts?.[n] ?? l), run.ends?.[n] ? BigInt(run.ends[n]) + 1n : r];
}
export function summary(review) {
  const physical = new Set(),
    hit = new Set();
  let miss = 0,
    partial = 0,
    fp = 0,
    valid = 0,
    covered = 0,
    scored = 0,
    normal = 0;
  for (const ch of Object.values(review.channels)) {
    fp += ch.counts.false;
    scored += ch.scored;
    normal += ch.normal_scored || 0;
    for (const e of ch.events) {
      if (!e.valid) continue;
      physical.add(e.event_id);
      if (!e.covered) miss++;
      else {
        hit.add(e.event_id);
        if (e.covered < e.valid) partial++;
      }
      covered += e.covered;
      valid += e.valid;
    }
  }
  return {
    hit: hit.size,
    physical: physical.size,
    miss,
    partial,
    fp,
    valid,
    covered,
    scored,
    normal,
    coverage: valid ? ((100 * covered) / valid).toFixed(1) + "%" : "—",
  };
}
export function status(e) {
  return !e?.valid ? null : !e.covered ? 3 : e.covered < e.valid ? 5 : 6;
}
