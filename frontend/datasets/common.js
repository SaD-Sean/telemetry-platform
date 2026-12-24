export const categories = {
  anomaly: "真实异常",
  rare_event: "稀有事件",
  communication_gap: "通信中断",
  normal: "确认正常",
};
export const esc = (x) =>
  String(x ?? "").replace(
    /[&<>"']/g,
    (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" })[c],
  );
export const size = (n) => (n < 1048576 ? (n / 1024).toFixed(1) + " KiB" : (n / 1048576).toFixed(1) + " MiB");
export const label = (d) =>
  d.labels_complete === undefined ? "无标注" : d.labels_complete ? "完整标注" : "部分标注";
export function time(ns) {
  const n = BigInt(ns),
    sub = ((n % 1000000000n) + 1000000000n) % 1000000000n;
  return (
    new Date(Number((n - sub) / 1000000n)).toISOString().slice(0, 19).replace("T", " ") +
    (sub ? "." + String(sub).padStart(9, "0").replace(/0+$/, "") : "")
  );
}
export function table(headers, rows) {
  if (!rows.length) return "<p>暂无符合条件的记录</p>";
  return (
    '<div class="scroll"><table><thead><tr>' +
    headers.map((h) => "<th>" + h + "</th>").join("") +
    "</tr></thead><tbody>" +
    rows.map((row) => "<tr>" + row.map((cell) => "<td>" + cell + "</td>").join("") + "</tr>").join("") +
    "</tbody></table></div>"
  );
}
export function fields(pairs) {
  return (
    "<dl>" +
    pairs.map(([key, val]) => "<dt>" + esc(key) + "</dt><dd>" + esc(val ?? "—") + "</dd>").join("") +
    "</dl>"
  );
}
export async function api(path, options = {}) {
  const response = await fetch(path, { cache: "no-store", ...options });
  if (response.status === 413) throw Error("文件超过上传限制，请改用服务器目录导入");
  const data = await response.json().catch(() => ({}));
  if (!response.ok)
    throw Error(typeof data.detail === "string" ? data.detail : "请求失败 (" + response.status + ")");
  return data;
}
