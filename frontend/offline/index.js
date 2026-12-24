import { api, categories, esc, fields, label, size, table, time } from "../datasets/common.js";
import { plot, colors } from "./chart.js";

const title = { task: "实验任务", channels: "通道信息", wave: "波形浏览", events: "事件标注" };
const phases = {
  running: "运行中",
  completed: "已完成",
  failed: "失败",
  interrupted: "中断",
  cancelled: "已取消",
};
const numeric = (s) => Number(s).toLocaleString();
const btn = (action, text, value = "", css = "") =>
  '<button data-do="' +
  action +
  '" data-value="' +
  esc(value) +
  '" class="' +
  css +
  '">' +
  text +
  "</button>";
const options = (list, key) =>
  list
    .map(
      ([k, v]) =>
        '<option value="' + esc(k) + '" ' + (k === key ? "selected" : "") + ">" + esc(v) + "</option>",
    )
    .join("");
function parse(text) {
  const match = /^(\d{4}-\d\d-\d\d)[ T](\d\d:\d\d:\d\d)(?:\.(\d{1,9}))?$/.exec(text.trim());
  if (!match) throw Error("请输入 UTC 时间，例如 2000-01-01 00:00:16.353");
  const ms = Date.parse(match[1] + "T" + match[2] + "Z");
  if (!Number.isFinite(ms) || new Date(ms).toISOString().slice(0, 10) !== match[1]) throw Error("日期无效");
  return BigInt(ms) * 1000000n + BigInt((match[3] || "").padEnd(9, "0"));
}

export async function mount({ domElement: root, projectId, signal, navigate }) {
  const prefix = "/projects/" + projectId + "/api/offline";
  const request = (suffix = "", body, abort = signal) =>
    api(prefix + suffix, {
      signal: abort,
      ...(body
        ? {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify(body),
          }
        : {}),
    });
  const $ = (id) => root.querySelector("#" + id);
  root.innerHTML =
    '<link rel="stylesheet" href="/static/datasets/style.css"><link rel="stylesheet" href="/static/offline/style.css">' +
    '<nav class="tabs"></nav><p id="error" class="notice error" role="alert"></p><div class="stack" id="view">正在读取数据集…</div>';
  const fail = (e) => {
    if (!signal.aborted && e.name !== "AbortError") $("error").textContent = e.message;
  };
  const configUrl = "/api/projects/" + projectId + "/configs";
  let data,
    config,
    runs,
    init,
    selectedConfig,
    pending = false,
    sampleLimit = 10000;
  try {
    [data, config, { runs, initialization: init }] = await Promise.all([
      request(),
      api(configUrl, { signal }),
      request("/runs"),
    ]);
  } catch (e) {
    fail(e);
    $("view").textContent = "无法加载离线实验";
    return;
  }
  const { dataset: d, channels, events } = data;
  const ids = channels.map((c) => c.channel_id);
  const min = BigInt(d.start_time),
    max = BigInt(d.end_time);
  const local = data.adapter === "local";
  selectedConfig = config.active || "";
  const version = (r) => (r.config_version ? r.detector + " · " + r.config_version : r.detector);
  const payload = () => (selectedConfig ? { ...range(), config_id: selectedConfig } : range());
  const tabs = root.querySelector("nav");
  const orderedEvents = events
    .flatMap((e, idx) => e.spans.map((s, i) => ({ ...s, key: idx + "." + i })))
    .sort((a, b) => Number(BigInt(a.start_time) - BigInt(b.start_time)));
  let focus = null;
  function adjacent(direction) {
    const spans = orderedEvents.filter((s) => !s.channel_id || selected.includes(s.channel_id));
    if (!spans.length) throw Error("所选通道没有标注");
    const pivot = focus ?? (lo + hi) / 2n;
    const next =
      direction > 0
        ? spans.find((s) => BigInt(s.start_time) > pivot) || spans[0]
        : spans.findLast((s) => BigInt(s.start_time) < pivot) || spans.at(-1);
    const current = selected,
      result = chosen;
    locate(next.key, "wave", true);
    selected = current;
    chosen = result;
    show("wave");
  }
  tabs.innerHTML = Object.entries(title)
    .map(([k, v]) => btn("tab", v, k))
    .join("");
  let tab = "task",
    selected = config.system
      ? channels
          .filter(
            (c) =>
              ["unknown", "continuous", "discrete"].includes(c.semantic_type) && c.data_type !== "boolean",
          )
          .map((c) => c.channel_id)
          .slice(0, 25)
      : ids.slice(0, 1),
    lo = min,
    hi = max,
    chosen = "",
    filter = "",
    category = "",
    fault = "";
  let timer,
    delay,
    draw,
    plots = [],
    generation = 0;
  const stop = () => {
    generation++;
    clearTimeout(timer);
    clearTimeout(delay);
    draw?.abort();
    plots.forEach((f) => f());
    plots = [];
  };
  signal.addEventListener("abort", stop, { once: true });
  const range = () => ({ channels: selected, start_ns: String(lo), end_ns: String(hi + 1n) });
  const readTime = () => {
    const a = parse($("from").value),
      b = parse($("to").value);
    if (a < min || b > max || a > b) throw Error("时间超出数据集范围，或开始时间晚于结束时间");
    lo = a;
    hi = b;
  };
  const controls = () =>
    '<section class="card stack"><div class="card-head"><h2>通道与时间范围</h2><div class="actions">' +
    btn("all", "全选通道") +
    btn("none", "清空选择") +
    btn("full", "全部时间") +
    '</div></div><div class="choices">' +
    ids
      .map(
        (id, i) =>
          '<label><input type="checkbox" value="' +
          id +
          '" ' +
          (selected.includes(id) ? "checked" : "") +
          ">" +
          esc(channels[i].name || id) +
          "</label>",
      )
      .join("") +
    '</div><div class="fields"><label>开始时间（UTC）<input id="from" type="text" value="' +
    time(lo) +
    '"></label>' +
    '<label>结束时间（UTC，含）<input id="to" type="text" value="' +
    time(hi) +
    '"></label></div>' +
    "<p>数据范围 " +
    time(min) +
    " 至 " +
    time(max) +
    " UTC</p></section>";
  const relevant = (e, id) => e.spans.some((s) => !id || !s.channel_id || s.channel_id === id);
  const runName = (r) => "第 " + (runs.length - runs.indexOf(r)) + " 轮";
  const busy = () => (init?.state === "running" ? init : runs.find((r) => r.state === "running"));
  function buttons() {
    if (!$("start")) return;
    const disabled = pending || !!busy() || !selected.length;
    $("start").disabled = disabled || (!local && !selectedConfig);
    if ($("initialize")) $("initialize").disabled = disabled;
    if ($("version")) $("version").disabled = pending || !!busy();
  }
  function versions() {
    if (!$("version")) return;
    $("version").innerHTML = options(
      [
        ["", "请选择配置"],
        ...config.versions.map((v) => [v.id, v.version + (config.active === v.id ? " · 当前启用" : "")]),
      ],
      selectedConfig,
    );
  }
  function status() {
    if ($("initialize")) $("initialize").textContent = config.versions.length ? "重新初始化" : "自动初始化";
    if (!$("initStatus")) return;
    if (!init) {
      $("initStatus").innerHTML = "";
      return;
    }
    const reports = Object.entries(init.reports || {});
    const states = {
      ready: "已校准",
      degenerate: "评分分布退化",
      insufficient_scores: "有效评分不足",
      no_data: "无样本",
      unsupported: "不支持",
      invalid_calibration: "校准数据异常",
    };
    const warnings = {
      missing_samples: "含缺失",
      short_calibration: "样本不足设定值",
      unknown_semantics: "语义未知",
      unstable_score_median: "分布变化较大",
    };
    const detail = reports.length
      ? "<details " +
        (init.outcome !== "ready" ? "open" : "") +
        "><summary>查看通道校准结果 · " +
        reports.filter(([, r]) => r.status === "ready").length +
        " / " +
        reports.length +
        " 个通道可用</summary>" +
        table(
          ["通道", "状态", "有效评分", "阈值", "校准结束（UTC）", "提示"],
          reports.map(([name, r]) => [
            esc(name),
            esc(states[r.status] || r.status),
            numeric(r.scores || 0),
            r.threshold != null ? Number(r.threshold.toPrecision(6)) : "—",
            r.end_ns ? time(r.end_ns) : "—",
            esc((r.warnings || []).map((w) => warnings[w] || w).join("、") || "—"),
          ]),
        ) +
        "</details>"
      : "";
    $("initStatus").innerHTML =
      "<p>最近初始化 · " +
      esc(init.config_version) +
      " · " +
      (init.outcome === "partial" && init.state === "completed" ? "部分完成" : phases[init.state]) +
      (init.error ? " · " + esc(init.error) : "") +
      (init.config_id && init.config_id !== selectedConfig ? " · 已存档，可在本轮配置中选择" : "") +
      "</p>" +
      detail;
  }
  function span(r) {
    if (!r.starts || !r.ends) return BigInt(r.end_ns) - BigInt(r.start_ns) - 1n;
    const first = Object.values(r.starts)
      .map(BigInt)
      .reduce((a, b) => (a < b ? a : b));
    const last = Object.values(r.ends)
      .map(BigInt)
      .reduce((a, b) => (a > b ? a : b));
    return last - first;
  }
  function history() {
    const active = busy();
    $("progress").innerHTML = active
      ? active.total
        ? '<progress max="' +
          active.total +
          '" value="' +
          active.processed +
          '"></progress> ' +
          numeric(active.processed) +
          " / " +
          numeric(active.total) +
          " 点"
        : "正在统计可用采样点…"
      : "";
    if (active && !local) {
      $("progress").innerHTML =
        "<p>" +
        esc(active.stage || "准备中") +
        (active.channel ? " · " + esc(active.channel) : "") +
        "</p>" +
        (active.total ? $("progress").innerHTML : "") +
        (active.elapsed && active.processed
          ? " · " + numeric(Math.round(active.processed / active.elapsed)) + " 点/s"
          : "") +
        (active === init ? btn("cancel", "取消初始化", active.id) : "");
    }
    buttons();
    $("history").innerHTML = table(
      ["轮次", "通道", "所选范围（UTC）", "处理点数", "耗时 / 速度", "告警段", "状态", "操作"],
      runs.map((r) => [
        runName(r) + "<br>" + esc(version(r)),
        r.config_id && r.state === "completed"
          ? "<details><summary>" +
            r.channels.length +
            " 个通道</summary>" +
            table(
              ["通道", "实际检测范围（UTC）", "有效评分 / 采样点", "缺失", "告警段"],
              r.channels.map((name) => {
                const c = r.thresholds[name];
                return [
                  esc(name),
                  time(r.starts[name]) + "<br>" + (r.ends?.[name] ? time(r.ends[name]) : "—"),
                  numeric(c.scored) + " / " + numeric(c.samples),
                  numeric(c.missing),
                  numeric(c.alarms),
                ];
              }),
            ) +
            "</details>"
          : esc(r.channels.join("、")),
        time(r.start_ns) + "<br>" + time(BigInt(r.end_ns) - 1n),
        numeric(r.processed || 0) + (r.scored != null ? "<br>有效评分 " + numeric(r.scored) : ""),
        r.elapsed
          ? r.elapsed.toFixed(2) +
            " s / " +
            numeric(Math.round(r.processed / r.elapsed)) +
            " 点/s" +
            (r.state === "completed"
              ? "<br>时间跨度 / 耗时 " + numeric(Math.round(Number(span(r)) / 1e9 / r.elapsed)) + "×"
              : "")
          : "—",
        r.alerts ?? "—",
        phases[r.state],
        r.state === "completed"
          ? btn("review", "查看结果", r.id)
          : r.state === "running"
            ? btn("cancel", "取消", r.id)
            : esc(r.error),
      ]),
    );

    if (active) timer = setTimeout(refresh, 800);
  }
  async function refresh() {
    if (tab !== "task") return;
    clearTimeout(timer);
    const g = generation;
    try {
      const res = await request("/runs");
      if (g === generation) {
        const next = res.initialization;
        if (next?.config_id && !config.versions.some((v) => v.id === next.config_id)) {
          config = await api(configUrl, { signal });
          if (g !== generation) return;
          if (!selectedConfig) $("estimate").textContent = "";
          selectedConfig ||= config.active || "";
          versions();
          status();
        }
        if (init?.state !== next?.state || init?.id !== next?.id) {
          init = next;
          status();
        } else init = next;
        runs = res.runs;
        history();
      }
    } catch (e) {
      fail(e);
      if (g === generation && busy()) timer = setTimeout(refresh, 2000);
    }
  }
  function task() {
    const system = config.system;
    return (
      '<section class="card stack"><div class="card-head"><h2>' +
      esc(d.name) +
      " · " +
      esc(d.version) +
      '</h2><span class="badge">' +
      label(d) +
      "</span></div>" +
      "<p>" +
      esc(d.description) +
      "</p><p>" +
      d.channel_count +
      " 个通道 · " +
      numeric(d.rows) +
      " 个采样点 · " +
      d.event_count +
      " 个事件 · " +
      size(d.size) +
      "</p>" +
      (local
        ? "<p>本地验证检测器 · startup-mad/v1 · 每通道前 20 个采样点用于校准，按原始时序批量计算。</p>"
        : system
          ? "<p>" + esc(system.device) + " · " + esc(system.name) + " · " + esc(system.version) + "</p>"
          : "<p>请在实验控制台选择已注册的检测设备和算法。</p>") +
      "</section>" +
      (system
        ? '<section class="card stack"><div class="card-head"><h2>检测配置</h2>' +
          btn("config", "配置版本") +
          '</div><div class="actions"><label>本轮配置 <select id="version"></select></label><label>每通道校准点数 <input id="limit" type="number" min="1" max="100000" step="1" value="' +
          sampleLimit +
          '"></label><button id="initialize" data-do="initialize">' +
          (config.versions.length ? "重新初始化" : "自动初始化") +
          '</button></div><p>按下方所选通道和时间范围，从起点取有效样本。每次初始化保存新版本，首版自动启用。检测时各通道自动跳过校准结束点及之前的数据。</p><div id="initStatus"></div></section>'
        : "") +
      controls() +
      '<section class="card stack"><div class="card-head"><div class="actions">' +
      btn("estimate", "预估数据量") +
      btn("preview", "预览波形") +
      '</div><button id="start" class="primary" data-do="start">开始检测</button></div><p id="estimate"></p></section>' +
      '<section class="card stack"><h2>离线检测轮次</h2><div id="progress" aria-live="polite"></div><div id="history"></div></section>'
    );
  }
  function channelPage() {
    return '<section class="card stack"><div class="card-head"><h2>遥测通道</h2><input type="search" id="search" placeholder="搜索通道、子系统、分组或类型"></div><div id="channels"></div><div id="detail"></div></section>';
  }
  function channelList() {
    const term = $("search").value.toLowerCase().trim();
    $("channels").innerHTML = table(
      ["通道", "子系统 / 组", "存储 / 语义", "采样", "采样点", "异常事件", "操作"],
      channels
        .filter((c) => JSON.stringify(c).toLowerCase().includes(term))
        .map((c) => {
          const id = c.channel_id;
          return [
            esc(c.name || id),
            esc(c.subsystem || "—") + " / " + esc(c.group || "—"),
            esc(c.data_type) + " / " + esc(c.semantic_type),
            { irregular: "不规则", periodic: "周期", event_driven: "事件触发", unknown: "未知" }[
              c.sampling_type
            ],
            numeric(c.rows),
            events.filter((e) => e.category === "anomaly" && relevant(e, id)).length,
            btn("info", "详情", id) + btn("one", "波形", id) + btn("related", "事件", id),
          ];
        }),
    );
  }
  function eventPage() {
    const types = [...new Set(events.map((e) => e.fault_type).filter(Boolean))].sort();
    return (
      '<section class="card stack"><div class="card-head"><h2>事件与影响区间</h2><span class="badge">' +
      label(d) +
      "</span></div>" +
      '<div class="actions"><select id="channel" aria-label="关联通道">' +
      options([["", "全部通道"], ...ids.map((v) => [v, v])], filter) +
      "</select>" +
      '<select id="category" aria-label="事件类别">' +
      options([["", "全部类别"], ...Object.entries(categories)], category) +
      "</select>" +
      '<select id="fault" aria-label="故障类型">' +
      options([["", "全部故障类型"], ...types.map((v) => [v, v])], fault) +
      "</select></div>" +
      '<p id="summary"></p><div id="events"></div></section>'
    );
  }
  function eventList() {
    const list = events.filter(
      (e) =>
        relevant(e, filter) && (!category || category === e.category) && (!fault || fault === e.fault_type),
    );
    $("summary").textContent =
      list.length +
      " 个事件 · " +
      list.reduce((n, e) => n + e.spans.length, 0) +
      " 条关联区间 · 按事件编号去重";
    $("events").innerHTML = table(
      ["事件编号", "类别", "故障类型", "关联通道", "区间详情（UTC）", "操作"],
      list.map((e) => {
        const key = events.indexOf(e),
          names = [...new Set(e.spans.map((s) => s.channel_id))];
        return [
          esc(e.event_id),
          categories[e.category],
          esc(e.fault_type || "—"),
          names.includes(null) ? "全部" : names.length,
          "<details><summary>" +
            e.spans.length +
            " 段 · " +
            time(e.spans.reduce((min, s) => (BigInt(s.start_time) < min ? BigInt(s.start_time) : min), max)) +
            "</summary><p>" +
            esc(e.description) +
            "</p>" +
            e.spans
              .map(
                (s, i) =>
                  "<div>" +
                  esc(s.channel_id || "全局") +
                  " · " +
                  time(s.start_time) +
                  " 至 " +
                  time(s.end_time) +
                  " " +
                  btn("span", "定位", key + "." + i) +
                  "</div>",
              )
              .join("") +
            "</details>",
          btn("locate", "关联波形", key) + btn("prepare", "用于实验", key),
        ];
      }),
    );
  }
  function locate(key, target, defer = false) {
    const [idx, i] = key.split(".");
    const spans = i === undefined ? events[idx].spans : [events[idx].spans[i]];
    const names = new Set(spans.map((s) => s.channel_id));
    selected = names.has(null) ? ids.slice() : ids.filter((id) => names.has(id));
    let a = max,
      b = min;
    for (const s of spans) {
      if (BigInt(s.start_time) < a) a = BigInt(s.start_time);
      if (BigInt(s.end_time) > b) b = BigInt(s.end_time);
    }
    const pad = (b - a) / 4n + 900000000000n;
    lo = a - pad < min ? min : a - pad;
    hi = b + pad > max ? max : b + pad;
    focus = a;
    if (!defer) {
      chosen = "";
      show(target);
    }
  }
  function wavePage() {
    return (
      controls() +
      '<section class="card stack"><div class="card-head"><div class="actions"><select aria-label="历史轮次" id="replay">' +
      options(
        [
          ["", "仅原始波形"],
          ...runs.filter((r) => r.state === "completed").map((r) => [r.id, runName(r) + " · " + version(r)]),
        ],
        chosen,
      ) +
      "</select>" +
      btn("query", "查询", "", "primary") +
      btn("prev", "上一标注") +
      btn("next", "下一标注") +
      btn("zoom", "放大", "0.5") +
      btn("zoom", "缩小", "2") +
      "</div>" +
      btn("use", "用于实验", "", "subtle") +
      '</div><div class="legend">' +
      Object.entries(colors)
        .map(([k, v]) => '<span style="--color:' + v + '">' + categories[k] + "</span>")
        .join("") +
      '</div><p>滚轮缩放，拖动平移。长序列按采样顺序保留各段首尾与极值，悬停查看附近显示点。</p></section><div class="stack" id="plots"></div>'
    );
  }
  function zoom(factor, ratio, pan = 0) {
    focus = null;
    const length = Number(hi - lo),
      span = BigInt(Math.round(Math.min(Number(max - min), Math.max(1, length * ratio))));
    let start = lo + BigInt(Math.round((length - Number(span)) * factor + length * pan));
    if (start + span > max) start = max - span;
    lo = start < min ? min : start;
    hi = lo + span > max ? max : lo + span;
    $("from").value = time(lo);
    $("to").value = time(hi);
    clearTimeout(delay);
    delay = setTimeout(query, 200);
  }
  async function query() {
    draw?.abort();
    draw = new AbortController();
    const abort = draw.signal;
    plots.forEach((f) => f());
    plots = [];
    $("plots").replaceChildren();
    if (!selected.length) {
      $("plots").textContent = "请选择通道";
      return;
    }
    const r = range();
    for (const id of selected) {
      if (abort.aborted) return;
      const card = document.createElement("section");
      card.className = "card stack";
      card.textContent = id + " · 正在读取波形…";
      $("plots").append(card);
      const run = runs.find((x) => x.id === chosen);
      const result = run?.channels.includes(id);
      try {
        const raw = await request(
          "/wave" + (result ? "?run_id=" + chosen : ""),
          { ...r, channels: [id] },
          abort,
        );
        if (abort.aborted) return;
        const channel = channels.find((c) => c.channel_id === id);
        const spans = events.flatMap((e) =>
          e.spans
            .filter(
              (s) =>
                (!s.channel_id || s.channel_id === id) &&
                BigInt(s.start_time) <= hi &&
                BigInt(s.end_time) >= lo,
            )
            .map((s) => ({ ...s, category: e.category })),
        );
        card.innerHTML =
          '<div class="card-head"><h2>' +
          esc(id) +
          " · " +
          esc(channel.unit || "遥测值") +
          "</h2><p>" +
          numeric(raw.rows) +
          (raw.reduced ? " 点 · 极值预览" : " 点 · 原始采样") +
          "</p></div><canvas></canvas><p>UTC</p>" +
          (result
            ? "<h2>异常评分 · 阈值 " +
              Number(raw.threshold.toPrecision(5)) +
              (run.starts?.[id] ? " · 检测起点 " + time(run.starts[id]) + " UTC" : "") +
              "</h2><canvas></canvas><p>绿色标记为显示点中的告警</p>"
            : run
              ? "<p>该轮未检测此通道</p>"
              : "");
        const [wave, score] = card.querySelectorAll("canvas");
        plots.push(plot(wave, raw, spans, channel, r, zoom));
        if (result) plots.push(plot(score, raw.scores, spans, channel, r, zoom, raw.threshold));
      } catch (e) {
        if (!abort.aborted) card.textContent = e.message;
      }
    }
  }
  function show(key) {
    stop();
    tab = key;
    $("error").textContent = "";
    for (const b of tabs.children) b.toggleAttribute("aria-current", b.dataset.value === tab);
    $("view").innerHTML = { task, channels: channelPage, events: eventPage, wave: wavePage }[tab]();
    if (tab === "task") {
      versions();
      status();
      if ($("version"))
        $("version").onchange = () => {
          selectedConfig = $("version").value;
          $("estimate").textContent = "";
          buttons();
          status();
        };
      if ($("limit"))
        $("limit").onchange = () => {
          sampleLimit = Number($("limit").value) || 10000;
        };
      history();
      refresh();
    }
    if (tab === "channels") {
      $("search").oninput = channelList;
      channelList();
    }
    if (tab === "events") {
      for (const id of ["channel", "category", "fault"])
        $(id).onchange = () => {
          filter = $("channel").value;
          category = $("category").value;
          fault = $("fault").value;
          eventList();
        };
      eventList();
    }
    if (tab === "wave") {
      $("replay").onchange = () => {
        chosen = $("replay").value;
        query();
      };
      query();
    }
    if ($("from")) {
      $("view").oninput = (e) => {
        if (e.target.type === "checkbox")
          selected = [...root.querySelectorAll(".choices input:checked")].map((el) => el.value);
        if ($("estimate")) $("estimate").textContent = "";
        buttons();
      };
    }
  }
  root.onclick = async (e) => {
    const button = e.target.closest("button[data-do]");
    if (!button) return;
    const { do: action, value } = button.dataset;
    $("error").textContent = "";
    try {
      if (action === "tab") {
        if ($("from") && ["task", "wave"].includes(value)) readTime();
        show(value);
        return;
      }
      if (action === "config") {
        navigate("configs");
        return;
      }
      if (action === "all") {
        readTime();
        selected = ids.slice();
        show(tab);
        return;
      }
      if (action === "none") {
        readTime();
        selected = [];
        show(tab);
        return;
      }
      if (action === "full") {
        focus = null;
        lo = min;
        hi = max;
        show(tab);
        return;
      }
      if (action === "one") {
        selected = [value];
        chosen = "";
        show("wave");
        return;
      }
      if (action === "related") {
        filter = value;
        category = fault = "";
        show("events");
        return;
      }
      if (action === "info") {
        const c = channels.find((c) => c.channel_id === value);
        $("detail").innerHTML = fields([
          ["通道编号", value],
          ["检测算法", local ? "本地验证 · startup-mad/v1" : config.system?.name || "未配置"],
          ["通道名称", c.name],
          ["说明", c.description],
          ["单位", c.unit],
          ["采样率", c.sample_rate_hz ? c.sample_rate_hz + " Hz" : "—"],
          ["时间（UTC）", time(c.start_time) + " 至 " + time(c.end_time)],
          ["缺失记录", c.missing],
          ["最小 / 最大", c.minimum + " / " + c.maximum],
          ...(c.transitions != null
            ? [
                ["有效点状态切换次数", c.transitions],
                ["状态分布", c.distribution ? JSON.stringify(c.distribution) : "超过 128 种状态"],
              ]
            : [["均值 / 标准差", c.mean + " / " + c.std]]),
          ["扩展属性", JSON.stringify(c.attributes)],
          ["本轮选择", selected.includes(value) ? "已选" : "未选"],
        ]);
        $("detail").scrollIntoView({ block: "nearest" });
        return;
      }
      if (["locate", "prepare", "span"].includes(action)) {
        locate(value, action === "prepare" ? "task" : "wave");
        return;
      }
      if (action === "review") {
        const r = runs.find((r) => r.id === value);
        chosen = value;
        selected = r.channels.slice();
        lo = BigInt(r.start_ns);
        hi = BigInt(r.end_ns) - 1n;
        show("wave");
        return;
      }
      if (action === "cancel") {
        await request("/runs/" + value + "/cancel", {});
        return;
      }
      readTime();
      if (!selected.length) throw Error("请至少选择一个通道");
      if (action === "preview") {
        chosen = "";
        show("wave");
      }
      if (action === "use") show("task");
      if (action === "query") {
        focus = null;
        query();
      }
      if (action === "next" || action === "prev") adjacent(action === "next" ? 1 : -1);
      if (action === "zoom") zoom(0.5, Number(value));
      if (action === "estimate") {
        const node = $("estimate"),
          body = payload();
        node.textContent = "正在统计范围…";
        const estimate = await request("/estimate", body);
        if (JSON.stringify(body) === JSON.stringify(payload()))
          node.textContent =
            numeric(estimate.rows) +
            " 个采样点 · 约 " +
            size(estimate.size) +
            " · " +
            (d.labels_complete === undefined ? "无标注" : estimate.anomalies + " 个相交异常事件");
      }
      if (action === "start" || action === "initialize") {
        if (pending || busy()) return;
        if (action === "initialize" && (!$("limit").value || !$("limit").reportValidity()))
          throw Error("请输入 1 至 100000 的整数");
        const body =
          action === "initialize"
            ? { ...range(), system_id: config.system.id, sample_limit: Number($("limit").value) }
            : payload();
        pending = true;
        buttons();
        try {
          await request(action === "initialize" ? "/initialize" : "/runs", body);
          if (!signal.aborted) await refresh();
        } finally {
          pending = false;
          if (!signal.aborted) buttons();
        }
      }
    } catch (err) {
      fail(err);
    }
  };
  show(tab);
}
export async function unmount({ domElement }) {
  domElement.onclick = null;
  domElement.replaceChildren();
}
