const root = document.getElementById("orbit-lab"),
  $ = (s) => root.querySelector(s),
  $$ = (s) => Array.from(root.querySelectorAll(s)),
  screen = $("#orb-screen"),
  overlay = $("#orb-overlay");
const icons = {
  refresh: "M20 10A8 8 0 1 0 19 16 M20 4v6h-6",
  focus:
    "M8 3H5a2 2 0 0 0-2 2v3m13-5h3a2 2 0 0 1 2 2v3M3 16v3a2 2 0 0 0 2 2h3m13-5v3a2 2 0 0 1-2 2h-3M16 12a4 4 0 1 1-8 0 4 4 0 1 1 8 0",

  off: "M3 3l18 18M9 5q8-2 13 7l-3 4M6 6l-4 6q6 10 15 6M10 10a3 3 0 0 0 4 4",
  toEvent: "M6 18 18 6M7 6h11v11",
  restore: "M9 3v6H3m12-6v6h6M9 21v-6H3m12 6v-6h6",
  grip: "M8 5h.2M16 5h.2M8 12h.2M16 12h.2M8 19h.2M16 19h.2",
  tack: "M8 3h8m-7 0v7l-4 4h14l-4-4V3m-3 11v7",
  up: "m6 15 6-6 6 6",
  list: "M4 5h1m4 0h11M4 12h1m4 0h11M4 19h1m4 0h11",
  hit: "M21 12a9 9 0 1 1-9-9 9 9 0 0 1 9 9M8 12l3 3 5-6",
  eye: "M2 12s3.5-7 10-7 10 7 10 7-3.5 7-10 7S2 12 2 12M15 12a3 3 0 1 1-6 0 3 3 0 1 1 6 0",
  wave: "M2 12h5l3-9 4 18 3-9h5",
  box: "M3 6h18v4H3zM5 10v10h14V10M10 14h4",
  plus: "M4 12h16M12 4v16",
  minus: "M5 12h14",
  db: "M4 6a8 3.5 0 1 0 16 0a8 3.5 0 1 0-16 0M4 6v12c0 4.6 16 4.6 16 0V6M4 12c0 4.6 16 4.6 16 0",
  chip: "M5 5h14v14H5zM9 9h6v6H9zM9 2v3m6-3v3M9 19v3m6-3v3M2 9h3m-3 6h3M19 9h3m-3 6h3",
  time: "M3 12a9 9 0 1 0 18 0a9 9 0 1 0-18 0M12 7v5l3 2",
  more: "M4 12h.1M12 12h.1M20 12h.1",
  find: "M17 10a7 7 0 1 0-14 0a7 7 0 1 0 14 0M15 15l6 6",
  filter: "M3 5h18M6 12h12M9 19h6",
  sort: "M4 5h11M4 10h8M4 15h5M18 5v15m-4-4 4 4 4-4",
  grid: "M3 3h7v7H3zM14 3h7v7h-7zM3 14h7v7H3zM14 14h7v7h-7z",
  layer: "m3 7 9-4 9 4-9 4zM3 12l9 4 9-4M3 17l9 4 9-4",
  task: "M8 5H5v16h14V5h-3M9 3h6v4H9zM8 11h8m-8 5h5",
  chart: "M3 3v18h18M7 15l4-6 4 3 6-8",
  check: "m5 12 5 5L20 6",
  right: "m9 6 6 6-6 6",
  left: "m15 6-6 6 6 6",
  down: "m6 9 6 6 6-6",
  go: "M4 12h16m-6-6 6 6-6 6",
  back: "M20 12H4m6-6-6 6 6 6",
  close: "m6 6 12 12M6 18 18 6",
  star: "m12 2 3 6 7 1-5 5 1.2 7-6.2-3.3L5.8 21 7 14 2 9l7-1z",
  edit: "M12 20H4v-8M4 8V5h9m6-2 3 3-11 11-4 1 1-4z",
  bell: "M5 10a7 7 0 0 1 14 0v5l2 3H3l2-3zM10 21h4",
  bars: "M4 18v-8m5 11V3m6 16V6m5 10v-5",
  alert: "M3 12a9 9 0 1 0 18 0a9 9 0 1 0-18 0M12 8v5m0 3v.2",
  info: "M3 12a9 9 0 1 0 18 0a9 9 0 1 0-18 0M12 16v-5m0-3v-.2",
  orbit: "M3 12a9 9 0 1 0 18 0a9 9 0 1 0-18 0M3 12h18M12 3q-8 9 0 18 8-9 0-18",
  flag: "m12 2 10 10-10 10L2 12zM12 8v5m0 3v.2",
  cut: "M2 2l20 20M4 9q1-1 4-2m4-1q6 0 10 4m-15 3 3-2m5 0 3 2m-8 4 2-1m0 5h.1",
  pie: "M10 3a9 9 0 1 0 11 11H10zM14 2v8h8a9 9 0 0 0-8-8z",
  bolt: "M14 2 4 14h7l-1 8 10-12h-7z",
  cpu: "M3 4h18v6H3zM3 14h18v6H3zM7 7h1m-1 10h1",
  folder: "M3 5h7l2 3h9v12H3z",
  snap: "M3 7h5l2-3h4l2 3h5v13H3zM8 13a4 4 0 1 0 8 0a4 4 0 1 0-8 0",
  settings: "M3 6h5m4 0h9M3 12h11m4 0h3M3 18h5m4 0h9M8 4h4v4H8zM14 10h4v4h-4zM8 16h4v4H8z",
  link: "m10 14 4-4m-3-3 2-2a4.5 4.5 0 1 1 6 6l-2 2m-4 4-2 2a4.5 4.5 0 1 1-6-6l2-2",
  agent: "M4 8h16v12H4zM12 8V4m-1-1h2M8 12v2m8-2v2M2 12v4m20-4v4M10 17h4",
  file: "M5 3h9l5 5v13H5zM14 3v5h5M8 12h8m-8 4h6",
  export: "M12 3v12m-5-5 5 5 5-5M4 16v5h16v-5",
  pin: "M4 10a8 8 0 1 1 16 0q0 5-8 12-8-7-8-12M9 10a3 3 0 1 0 6 0a3 3 0 0 0-6 0",
  expand: "M9 4H4v5M15 4h5v5M4 15v5h5m6 0h5v-5",
  flask: "M9 3h6m-5 0v7L4 20h16l-6-10V3M8 14h8",
};
const icon = (k) =>
  k
    ? `<svg class="ol-svg" aria-hidden="true" viewBox="0 0 24 24" fill="${k === "star" ? "currentColor" : "none"}" stroke="currentColor" stroke-width="${k === "more" ? 3.6 : 1.8}" stroke-linecap="round" stroke-linejoin="round"><path d="${icons[k]}"/></svg>`
    : "";
const esc = (x) =>
    String(x ?? "")
      .replaceAll("&", "&amp;")
      .replaceAll("<", "&lt;")
      .replaceAll(">", "&gt;")
      .replaceAll('"', "&quot;"),
  cap = (n, a, b) => Math.min(b, Math.max(a, n)),
  tone = (k) => `var(--${k})`;
let acts = [],
  pending = null,
  formBack = null,
  menuState = null,
  toastTimer;
const action = (fn) => {
  acts.push(fn);
  return acts.length - 1;
};
function b(txt, fn, cl = "", ic = "", label = "", dis = false) {
  return `<button type="button" class="cursor-interaction ${cl
    .split(" ")
    .filter(Boolean)
    .map((x) => "ol-" + x)
    .join(
      " ",
    )}" data-act="${action(fn)}" ${label ? 'aria-label="' + esc(label) + '"' : ""} ${dis ? "disabled" : ""}>${icon(ic)}${txt}</button>`;
}
const pri = (s, f, i, dis) => b(s, f, "cta", i, "", dis),
  sec = (s, f, i, dis) => b(s, f, "sec", i, "", dis),
  link = (s, f, i) => b(s, f, "link", i),
  ib = (i, t, f, dis) => b("", f, "icon", i, t, dis),
  row = (s, cl = "") => `<div class="ol-row ${cl}">${s}</div>`,
  between = (a, z, cl = "") => `<div class="ol-between ${cl}">${a}${z}</div>`,
  box = (s, cl = "") => `<section class="ol-box ${cl}">${s}</section>`,
  panel = (s) => box(s, "ol-pad"),
  heading = (title, sub, opts = "") =>
    `<div class="ol-heading"><div><h1>${title}</h1>${sub ? `<div class="ol-meta">${sub}</div>` : ""}</div>${row(opts)}</div>`,
  heading2 = (t, s = "") => between(`<h2>${t}</h2>`, row(s), "ol-titlebar"),
  meta = (k, s) => `<span>${icon(k)}${s}</span>`,
  badge = (s, k = "sub", i = "") =>
    `<span class="ol-badge" style="--tone:${tone(k)}">${i === "dot" ? '<i class="ol-dot"></i>' : icon(i)}${s}</span>`,
  tile = (k, i) => `<span class="ol-tile" style="--tone:${tone(k)}">${icon(i)}</span>`,
  note = (s, k = "blue") =>
    `<div class="ol-info" style="color:${tone(k)};background:color-mix(in srgb,${tone(k)} 8%,var(--paper))">${icon("info")}<div>${s}</div></div>`,
  kv = (k, v) => `<div class="ol-kv"><span>${k}</span><strong>${v}</strong></div>`,
  items = (s) => `<div class="ol-items">${s}</div>`,
  field = (s, val) => `<label class="ol-field">${s}${val}</label>`,
  fields = (s) => `<div class="ol-fields">${s}</div>`,
  tbox = (t, sub) => `<strong>${t}</strong><small>${sub}</small>`,
  star = (v) => (v ? `<span class="ol-star">${icon("star")}</span> V${v}` : '<span class="ol-help">—</span>'),
  txt = (id, v = "", placeholder = "", attrs = "") =>
    `<input id="orb-${id}" value="${esc(v)}" placeholder="${esc(placeholder)}" ${attrs}>`,
  val = (id) => $("#orb-" + id)?.value?.trim() || "",
  sel = (id, opts, v, f) =>
    `<select id="orb-${id}" ${f ? `data-change="${action((e) => f(e.value))}"` : ""}>${opts
      .map((o) => {
        let [x, y] = Array.isArray(o) ? o : [o, o];
        return `<option value="${esc(x)}" ${String(x) === String(v) ? "selected" : ""}>${esc(y)}</option>`;
      })
      .join("")}</select>`,
  choice = (t, sub, on, f) =>
    b(`<span>${t}<small>${sub}</small></span>`, f, "choice" + (on ? " on" : ""), on ? "check" : ""),
  search = (v, s, f) =>
    `<label class="ol-find">${icon("find")}<input type="search" aria-label="${s}" placeholder="${s}" data-search="${action(f)}" value="${esc(v)}"></label>`;
function tbl(h, rs, cl = "", empty = "没有匹配的记录") {
  return `<div class="ol-tbl ${cl}"><table><thead><tr>${h.map((t) => `<th ${t.startsWith("~") ? 'class="ol-hide"' : ""}>${t.replace(/^~/, "")}</th>`).join("")}</tr></thead><tbody>${rs.map((r) => `<tr>${r.map((v, i) => `<td ${h[i].startsWith("~") ? 'class="ol-hide"' : ""}>${v}</td>`).join("")}</tr>`).join("") || `<tr><td colspan="${h.length}" style="text-align:center;padding:38px 12px;color:var(--sub)">${empty}</td></tr>`}</tbody></table></div>`;
}
const tabs = (list, k, f, cl = "tabs") =>
    `<div class="ol-navi ol-${cl}">${list.map(([v, s, i]) => b(s, () => f(v), k === v ? "current" : "", i)).join("")}</div>`,
  seg = (list, k, f) =>
    `<div class="ol-seg">${list.map(([v, s]) => b(s, () => f(v), k === v ? "on" : "")).join("")}</div>`;
const type = ["异常事件", "稀有事件", "通信中断", "漏报", "误报", "覆盖不足", "正确告警"],
  co = ["red", "orange", "mut", "purple", "blue", "teal", "green"],
  sign = ["wave", "flag", "cut", "alert", "bell", "pie", "check"],
  tag = (k) => badge(type[k], co[k], sign[k]);
const ts = Date.now,
  nav = document.getElementById("tn-fold");
function notify(t) {
  let node = $("#orb-alert");
  clearTimeout(toastTimer);
  node.textContent = t;
  toastTimer = setTimeout(() => (node.textContent = ""), 2800);
}
function relative(t) {
  let m = Math.max(0, Math.floor((ts() - t) / 60000));
  return m < 1
    ? "刚刚"
    : m < 60
      ? m + " 分钟前"
      : m < 1440
        ? Math.floor(m / 60) + " 小时前"
        : Math.floor(m / 1440) + " 天前";
}
function modal(title, body, buttons = "", wide = false, back = null) {
  formBack = back;
  pending = title;
  menuState = null;
  root.style.minHeight = "";
  overlay.innerHTML = `<div class="ol-shade"><section class="ol-dialog ${wide ? "ol-wide" : ""}" role="dialog" aria-modal="true" aria-label="${esc(title)}">${between(`<h2>${esc(title)}</h2>`, ib("close", "关闭", dismiss), "ol-titlebar")}<div class="ol-form">${body}<div role="alert" id="orb-err" class="ol-error" hidden></div></div>${buttons ? `<div class="ol-foot ol-row" style="justify-content:flex-end">${buttons}</div>` : ""}</section></div>`;
  $("#orb-screen").inert = true;
  nav.inert = true;
  document.body.classList.add("busy");
  fit();
}
function fit() {
  let msg = $("#orb-err");
  if (msg && !msg.hidden) msg.scrollIntoView({ block: "nearest" });
}
function err(t) {
  let el = $("#orb-err");
  if (!el) return notify(t);
  el.hidden = false;
  el.textContent = t;
  fit();
}
function close() {
  menuState?.setAttribute("aria-expanded", "false");
  nav.inert = false;
  document.body.classList.remove("busy");
  pending = null;
  formBack = null;
  menuState = null;
  overlay.innerHTML = "";
  screen.inert = false;
  root.style.minHeight = "";
}
function dismiss() {
  let f = formBack;
  close();
  if (f) f();
}
function cancel(t = "取消") {
  return sec(t, dismiss);
}
function pop(anchor, content) {
  let r = root.getBoundingClientRect(),
    a = anchor.getBoundingClientRect();
  close();
  menuState = anchor;
  anchor.setAttribute("aria-expanded", "true");
  overlay.innerHTML = `<section class="ol-menu">${content}</section>`;
  let m = $(".ol-menu");
  m.style.left =
    cap(
      a.left - r.left < r.width / 2 ? a.left - r.left : a.right - r.left - m.offsetWidth,
      6,
      r.width - m.offsetWidth - 6,
    ) + "px";
  m.style.top =
    (a.bottom - r.top + m.offsetHeight + 10 > r.height && a.top - r.top > m.offsetHeight
      ? a.top - r.top - m.offsetHeight - 4
      : a.bottom - r.top + 4) + "px";
}
function nameCell(title, subtitle, fn, k = "blue", ic = "wave") {
  return b((ic ? tile(k, ic) : "") + `<span>${esc(title)}<small>${esc(subtitle)}</small></span>`, fn, "name");
}
function pager(total, page, size, fn) {
  let max = Math.max(1, Math.ceil(total / size));
  return between(
    `<span>共 ${total} 条记录</span>`,
    row(
      ib("left", "上一页", () => fn(page - 1), !page) +
        `<span>${page + 1} / ${max}</span>` +
        ib("right", "下一页", () => fn(page + 1), page + 1 >= max),
    ),
    "ol-foot",
  );
}
const sections = [
  [
    ["home", "实验控制台"],
    ["sets", "数据集管理"],
    ["devices", "检测管理"],
    ["api", "接口中心"],
    ["", "智能体管理"],
    ["", "评估管理"],
  ],
  [
    ["analysis", "实验分析"],
    ["", "智能优化"],
    ["versions", "配置管理"],
    ["records", "实验记录"],
  ],
];
function bindNavigation({ switchTab, toWork, jump, tasks, moreOptions }) {
  let isLab = false,
    s = { area: "home" },
    labTab = () => s.area;
  const groups = Array.from(nav.querySelectorAll(".tn-set"), (el, i) => {
    const primary = el.querySelector(".tn-primary"),
      slot = el.querySelector(".tn-slot"),
      more = el.querySelector(".tn-more"),
      bar = el.querySelector(".tn-bar");
    const choices = sections[i].map(([k, title]) => {
      let t = document.createElement("button");
      t.type = "button";
      t.textContent = title;
      t.disabled = !k;
      if (!k) t.title = "暂未开放";
      t.onclick = () => switchTab(i, k);
      bar.before(t);
      return t;
    });
    primary.onclick = () => {
      if (isLab === !!i) {
        close();
        return;
      }
      if (i) {
        toWork();
      } else jump(s.platform || "home");
    };
    more.onclick = () =>
      pop(
        more,
        sections[i]
          .map(([k, l]) =>
            b(
              l + (k ? "" : " · 预留"),
              () => switchTab(i, k),
              "",
              k === labTab() || k === s.area ? "check" : "",
              "",
              !k,
            ),
          )
          .join(""),
      );
    return { el, primary, slot, choices, more, bar, inner: el.querySelector(".tn-inner") };
  });
  function syncNav() {
    groups.forEach(({ el, slot, primary, choices, more, bar, inner }, i) => {
      let open = isLab === !!i,
        label = i ? labTab() : s.area === "browse" ? "sets" : s.area,
        k = Math.max(
          0,
          sections[i].findIndex((o) => o[0] === label),
        );
      el.toggleAttribute("data-open", open);
      primary.setAttribute("aria-expanded", String(open));
      slot.inert = !open;
      choices.forEach((b, j) =>
        j === k ? b.setAttribute("aria-current", "page") : b.removeAttribute("aria-current"),
      );
      more.querySelector("span").textContent = choices[k].textContent;
      el.style.setProperty("--tn-width", inner.offsetWidth + "px");
      let n = choices[k],
        w = parseFloat(getComputedStyle(n).fontSize) * n.textContent.length;
      bar.style.width = w + "px";
      bar.style.transform = "translateX(" + (n.offsetLeft + (n.offsetWidth - w) / 2) + "px)";
    });
    nav.querySelector(".tn-task").toggleAttribute("data-busy", !!s.busy);
    requestAnimationFrame(() => nav.setAttribute("data-ready", ""));
  }
  nav.querySelector(".tn-brand").onclick = () => jump("home");
  nav.querySelector(".tn-task").onclick = () => tasks();
  nav.querySelector(".tn-profile").onclick = (e) => moreOptions(e.currentTarget);
  new ResizeObserver(syncNav).observe(nav);
  return (area, work, busy) => {
    isLab = work;
    s.area = area;
    if (!work) s.platform = area === "browse" ? "sets" : area;
    s.busy = busy;
    syncNav();
  };
}

let refresh = () => {},
  rows = [];
function paint(build, redraw) {
  close();
  acts = [];
  rows = [];
  refresh = redraw;
  screen.innerHTML = '<main class="ol-content">' + build() + "</main>";
  for (const el of $$("button[aria-label]")) if (!el.title) el.title = el.getAttribute("aria-label");
}
function bindRow(fn) {
  rows.push(fn);
  return rows.length - 1;
}
async function dispatch(fn, el) {
  if (!fn || el.hasAttribute("aria-busy")) return;
  try {
    const pending = fn(el);
    if (pending?.then) {
      el.setAttribute("aria-busy", "true");
      await pending;
    }
  } catch (error) {
    err(error.message);
  } finally {
    el.removeAttribute("aria-busy");
  }
}
root.addEventListener("click", (e) => {
  const el = e.target.closest("button[data-act]");
  if (el && !el.disabled) {
    dispatch(acts[el.dataset.act], el);
    return;
  }
  if (e.target.closest("input,select,label,button,a,textarea")) return;
  const tr = e.target.closest("[data-row]");
  if (tr) dispatch(rows[tr.dataset.row], tr);
});
root.addEventListener("change", (e) => {
  const el = e.target;
  if (el.hasAttribute("data-change")) dispatch(acts[el.dataset.change], el);
});
root.addEventListener("input", (e) => {
  const el = e.target;
  if (!el.hasAttribute("data-search") || e.isComposing) return;
  const i = $$("[data-search]").indexOf(el),
    pos = el.selectionStart;
  acts[el.dataset.search](el.value);
  refresh();
  const next = $$("[data-search]")[i];
  next?.focus({ preventScroll: true });
  next?.setSelectionRange(pos, pos);
});
document.addEventListener("keydown", (e) => {
  if (e.key === "Escape" && (pending || menuState)) dismiss();
  if (e.key === "Enter" && e.target.matches("[data-row]")) e.target.click();
});
document.addEventListener("pointerdown", (e) => {
  if (menuState && !overlay.contains(e.target) && !menuState.contains(e.target)) close();
});
const check = (title, on, fn, disabled = false) =>
  `<label class="ol-pick"><input type="checkbox" aria-label="${esc(title)}" ${on ? "checked" : ""} ${disabled ? "disabled" : ""} data-change="${action((e) => fn(e.checked))}">${esc(title)}</label>`;
export {
  paint,
  bindRow,
  check,
  bindNavigation,
  $,
  $$,
  icon,
  esc,
  cap,
  b,
  pri,
  sec,
  link,
  ib,
  row,
  between,
  box,
  panel,
  heading,
  heading2,
  meta,
  badge,
  tile,
  note,
  kv,
  items,
  field,
  fields,
  tbox,
  txt,
  val,
  sel,
  search,
  tbl,
  tabs,
  seg,
  type,
  co,
  sign,
  tag,
  modal,
  close,
  cancel,
  notify,
  err,
  pop,
  relative,
  nameCell,
  pager,
};
