import { esc, time, label, fields, table } from "../datasets/common.js";
import { names, colors, offset, clamp, overlap, overview, waveform, gestures } from "./chart.js";
import { num, intervals, datasetStats, runStats } from "./summary.js";

const problems = ["miss", "false", "partial"];
const categories = ["anomaly", "rare_event", "communication_gap", "normal"];
const btn = (action, text, cls = "", attr = "") =>
  `<button type="button" data-action="${action}" class="${cls}" ${attr}>${text}</button>`;
const option = (v, t, on) => `<option value="${esc(v)}" ${on ? "selected" : ""}>${esc(t)}</option>`;
const dot = (k, text = names[k], dim = false) =>
  `<span class="key ${dim ? "dim" : ""}" style="--tone:${colors[k]}"><i></i>${text}</span>`;
const pct = (e) => (e.valid ? ((100 * e.covered) / e.valid).toFixed(1) + "%" : "—");
const utc = (e) => time(e.a) + " – " + time(e.b);
const distinct = (a) => [...new Set(a)];

export async function workbench(
  host,
  {
    data,
    run,
    history,
    range,
    pins,
    request,
    signal,
    analyze,
    openTask,
    openRun,
    parse,
    reviewCache,
    onDetail,
  },
) {
  const d = data.dataset;
  const $ = (sel) => host.querySelector(sel),
    all = (sel) => [...host.querySelectorAll(sel)];
  const domain = run
    ? [BigInt(run.start_ns), BigInt(run.end_ns) - 1n]
    : [BigInt(d.start_time), BigInt(d.end_time)];
  let review = null;
  if (run) {
    host.innerHTML = '<section class="card">正在按通道核对完整评分和事件标注…</section>';
    try {
      review = reviewCache.get(run.id) || (await request("/runs/" + run.id + "/review", undefined, signal));
      if (signal.aborted) return;
      reviewCache.clear();
      reviewCache.set(run.id, review);
    } catch (err) {
      if (signal.aborted) return;
      host.innerHTML = `<section class="card">无法读取本轮诊断 · ${esc(err.message)} ${btn("retry", "重试")}</section>`;
      $("button").onclick = () => openRun(run.id);
      return;
    }
  }
  const channels = data.channels.filter((c) => !run || run.channels.includes(c.channel_id));
  const ids = channels.map((c) => c.channel_id),
    meta = new Map(channels.map((c) => [c.channel_id, c]));
  const { labels, results, issues, annotations } = intervals(data, run, review);
  const relevant = labels.filter((e) => overlap(e, ...domain));
  const cats = categories.filter((k) => relevant.some((e) => e.kind === k));
  const dataById = new Map(ids.map((id) => [id, []]));
  for (const e of [...relevant, ...results]) dataById.get(e.id)?.push(e);
  const summaries = Object.values(review?.channels || {});
  const skipped = summaries.flatMap((c) => c.events).filter((e) => !e.valid).length;
  const unknown = summaries.reduce((n, c) => n + c.counts.unknown, 0);
  const cut = summaries.some((c) => c.truncated);
  const modes = run ? ["issues", "events", "raw"] : ["events", "raw"];
  let mode = modes[0],
    filter = "all",
    tab = run ? "issues" : "events",
    marked = null,
    detail = analyze,
    manual = pins || [],
    page = 0,
    group = 0,
    count = 3;
  let scope = "",
    query = "",
    extent = false,
    previous = [],
    prefs = {},
    skyHit = false,
    waveHit = true;
  const lines = { value: true, score: true, threshold: true };
  const cache = new Map();
  let drawing, observer, resize, zoomTimer, zoomRange;

  const clips = (e) => extent || (e.spans || [e]).some((s) => overlap(s, ...range));
  const matches = (e) =>
    (!scope || meta.get(e.id)?.subsystem === scope) &&
    (!query ||
      [e.id, meta.get(e.id)?.name, e.event, annotations.get(e.event)?.fault_type].some((x) =>
        x?.toLowerCase().includes(query.toLowerCase()),
      ));
  const active = () => mode === "issues";
  const allowed = (k) => filter === "all" || filter === k;
  const hits = () => issues.filter((e) => allowed(e.kind) && (tab !== "issues" || matches(e)));
  const inRange = (e) => (e.spans || [e]).some((s) => overlap(s, ...range));
  const local = () => hits().filter(inRange);
  function levels(sky) {
    const out = {};
    if (mode === "raw") return out;
    for (const k of cats)
      out[k] = prefs[k] ?? (!active() || filter === "all" || (filter !== "false" && k === "anomaly") ? 2 : 1);
    if (active()) {
      for (const k of problems) if (allowed(k)) out[k] = 2;
      if (sky ? skyHit : waveHit) out.hit = 2;
      if (filter === "all" && unknown) out.unknown = 2;
    }
    return out;
  }
  function candidates() {
    if (manual.length) return manual;
    const first = active() ? distinct(local().map((e) => e.id)) : [];
    if (active() && (filter !== "all" || (tab === "issues" && (scope || query)))) return first;
    const display = levels(false);
    return distinct([
      ...first,
      ...relevant.filter((e) => inRange(e) && display[e.kind]).map((e) => e.id),
      ...ids,
    ]);
  }
  const selected = () => candidates().slice(group * count, (group + 1) * count);
  const choose = (e) => {
    marked = e;
    const i = candidates().indexOf(e?.id);
    group = i < 0 ? 0 : Math.floor(i / count);
  };
  function fit(a, b) {
    const [l, h] = domain,
      w = clamp(b - a, 0n, h - l),
      left = clamp(a, l, h - w);
    return [left, left + w];
  }
  function change(next, remember = true) {
    if (remember) {
      previous.push({ range, manual, marked, group, page, detail });
      if (previous.length > 30) previous.shift();
    }
    range = fit(...next);
    page = group = 0;
    marked = null;
    render();
  }
  function zoom(factor, t = (range[0] + range[1]) / 2n, base = range) {
    const w = base[1] - base[0] || 1n;
    const width = clamp(offset(w, factor), 1n, domain[1] - domain[0]);
    const a = t - offset(width, Number(t - base[0]) / Number(w));
    return fit(a, a + width);
  }
  function locate(e, inspect = false) {
    previous.push({ range, manual, marked, group, page, detail });
    const pad = (e.b - e.a) / 6n || clamp((domain[1] - domain[0]) / 1000n, 1n, 60000000000n);
    range = fit(e.a - pad, e.b + pad);
    manual = e.spans ? [] : distinct([e.id, ...relevant.filter((r) => r.event === e.event).map((r) => r.id)]);
    choose(e);
    detail = inspect;
    page = Math.max(0, Math.floor(records().indexOf(e) / 8));
    render();
    scrollWaves();
  }
  function scrollWaves() {
    $(".wavebox")?.scrollIntoView({ block: "nearest" });
  }
  function controls() {
    const [a, b] = range,
      short = (t) => time(t).replace(/\.\d+$/, "");
    const caption =
      short(a) === short(b)
        ? time(a) + " – " + time(b)
        : short(a) +
          " – " +
          (short(a).slice(0, 10) === short(b).slice(0, 10) ? short(b).slice(11) : short(b));
    return `<div class="times">${btn("left", "‹", "", 'aria-label="向前平移"')}${btn("time", caption, "period")}${btn("right", "›", "", 'aria-label="向后平移"')}${btn("out", "−", "", 'aria-label="缩小"')}${btn("in", "+", "", 'aria-label="放大"')}${btn("full", "全时段")}</div>`;
  }
  function settings(source) {
    if (mode === "raw" || (!active() && !cats.length)) return "";
    const l = levels(source === "sky"),
      on = source === "sky" ? skyHit : waveHit;
    return `<details class="display"><summary>显示设置</summary><div class="pref">
   ${active() ? `<label>${dot("hit")}<input type="checkbox" data-hit="${source}" ${on ? "checked" : ""}></label>` : ""}
   ${cats.length ? `<div class="row">两图同步标注 ${btn("reset", "恢复自动关联", "link")}</div>` : ""}
   ${cats.map((k) => `<label>${dot(k)}<select data-level="${k}">${["隐藏", "弱化", "显示"].map((v, i) => option(i, v, l[k] === i)).join("")}</select></label>`).join("")}
  </div></details>`;
  }
  function header() {
    const opts = history.map(([id, title]) => option(id, title, id === (run?.id || ""))).join("");
    const counts = issues.filter((e) => inRange(e) && (tab !== "issues" || matches(e)));
    return `<div class="row"><div class="tools"><strong>${esc(d.name)} · ${esc(d.version)}</strong><span class="badge">${label(d)}</span>
   <select id="run" aria-label="工作区">${opts}</select></div><div class="tools">${run ? btn("report", "评估摘要") : ""}${btn("task", "新建检测", "primary")}</div></div>
   ${run ? runStats(run, review) + `<details class="dataset-summary"><summary>数据集概况 · ${d.channel_count} 个通道 · ${num(d.rows)} 个采样点</summary>${datasetStats(data)}</details>` : datasetStats(data)}
   ${cut ? `<p class="notice">区间明细每通道每类仅显示前 ${num(review.interval_limit)} 段。顶部本轮统计为全量，图表和列表仅统计已加载的区间，请缩短检测范围复核。</p>` : ""}
   <div class="card row filterrow"><div class="tools"><select id="mode" aria-label="查看模式">${modes.map((k) => option(k, { issues: "问题排查", events: "数据标注", raw: "原始波形" }[k], k === mode)).join("")}</select>
   ${active() ? `<small>选区内</small>${["all", ...problems].map((k) => btn("filter-" + k, (k === "all" ? "全部问题" : dot(k)) + " <b>" + num(counts.filter((e) => k === "all" || e.kind === k).length) + "</b>", k === filter ? "active" : "", 'aria-pressed="' + (k === filter) + '"')).join("")}` : ""}</div>
   <small>${active() ? (Object.keys(prefs).length ? "标注已手动调整" : filter === "false" ? "弱化标注，保留事件边界" : filter !== "all" ? "突出异常标注" : "按通道统计 · 点击问题定位波形") : run ? "已隐藏检测结果" : "选择通道或时间范围后可新建检测"}</small></div>
   ${active() && (unknown || skipped || d.labels_complete !== true) ? `<small>有效评分不足的通道事件 ${skipped} 个 · 待核实告警 ${num(unknown)} 段。未确认正常的告警不计入误报。</small>` : ""}`;
  }
  function graph(cls) {
    return `<div class="plot ${cls}"><canvas></canvas><div class="window" hidden></div><span class="hair" hidden></span><output hidden></output></div>`;
  }
  function sky() {
    const l = levels(true);
    const keys = Object.keys(l).filter((k) => l[k]);
    const legend = (list, title) =>
      list.length
        ? `<span class="caption">${title}</span>${list.map((k) => dot(k, names[k], l[k] === 1)).join("")}`
        : "";
    return `<section class="card sky"><div class="row"><div class="tools"><h2>全局总览</h2>${controls()}</div>
    <div class="tools">${legend(
      keys.filter((k) => categories.includes(k)),
      "数据标注",
    )}${legend(
      keys.filter((k) => !categories.includes(k)),
      "检测结果",
    )}${settings("sky")}</div></div>
    <div class="mirror"><div class="axis" title="每个时间格内各类分别统计涉及的通道数。同一通道可能出现在多个类别中。"><span id="upper"></span><small>${mode === "raw" ? "时间" : "分类通道数"}</small><span id="lower"></span></div>${graph("fullplot")}</div></section>`;
  }
  function waves() {
    const list = candidates(),
      show = selected(),
      pages = Math.ceil(list.length / count);
    const curve = (key, title) =>
      btn(
        "line-" + key,
        `<i style="border-color:${colors[key]}"></i>${title}`,
        "curve " + key + (lines[key] ? "" : " off"),
        'aria-pressed="' + lines[key] + '"',
      );
    return `<section class="card wavebox"><div class="row"><div class="tools"><h2>通道波形</h2>${controls()}</div>
   <div class="tools">${previous.length ? btn("back", "返回选区") : ""}${manual.length ? btn("auto", "自动选择") : ""}
   <select aria-label="每组通道数" id="count">${[1, 2, 3, 4, 6, 8].map((n) => option(n, "每组 " + n + " 通道", count === n)).join("")}</select>
   ${btn("pick", "＋ 选通道")}${show.length ? btn("detail", detail ? "收起详情" : active() ? "问题分析" : "通道信息", "primary") : ""}</div></div>
   <div class="row linebar"><div class="tools">${curve("value", "遥测值")}${active() ? curve("score", "异常评分") + curve("threshold", "阈值") : ""}</div>${settings("wave")}</div>
   ${show.map((id) => `<div class="trace ${marked?.id === id ? "selected" : ""}"><div>${btn("channel-" + id, esc(id), "link")}<small>${esc(meta.get(id).subsystem || meta.get(id).unit || "—")}</small><small class="status">读取中…</small></div>${graph("lineplot")}</div>`).join("") || `<div class="empty">当前范围内没有匹配通道。${hits().length ? btn("next", "定位下一处", "link") : ""}${btn("filter-all", "查看全部问题", "link")}</div>`}
   <div class="row footnote"><div class="tools">${active() && hits().length ? btn("prev", "上一条", "link") + btn("next", "下一条", "link") : ""}<small>拖动平移 · Shift 拖动框选 · Shift 滚轮缩放 · UTC</small></div><div class="tools">
   ${pages > 1 ? btn("before", "‹", "", 'aria-label="上一组"') + (group + 1) + " / " + pages + btn("after", "›", "", 'aria-label="下一组"') : ""}${btn("use", "用选区检测", "link")}</div></div></section>`;
  }
  function records() {
    if (tab === "channels") return ids.map((id) => ({ id })).filter(matches);
    return (tab === "issues" ? hits() : relevant.filter(matches)).filter(clips);
  }
  function listing() {
    const list = records();
    page = clamp(page, 0, Math.max(0, Math.ceil(list.length / 8) - 1));
    const slice = list.slice(page * 8, page * 8 + 8);
    const buttons = (active() ? ["issues", "events", "channels"] : ["events", "channels"])
      .map((k) =>
        btn(
          "tab-" + k,
          { issues: "问题清单", events: "事件标注", channels: "遥测通道" }[k],
          k === tab ? "active" : "",
        ),
      )
      .join("");
    const rows = slice.map((e, i) => {
      const c = meta.get(e.id);
      if (tab === "channels")
        return [
          esc(e.id),
          esc(c.name || "—"),
          esc(c.subsystem || "—"),
          esc(c.semantic_type),
          num(c.rows),
          btn("loc-" + i, "看波形", "link"),
        ];
      return [
        dot(e.kind),
        esc(e.id),
        esc(e.event || "—"),
        esc(annotations.get(e.event)?.fault_type || "—"),
        utc(e),
        pct(e),
        btn("loc-" + i, "定位", "link") + btn("inspect-" + i, "分析", "link"),
      ];
    });
    return `<section class="card list"><div class="row"><div class="tools">${buttons}</div>
  <div class="tools">${tab === "channels" ? "" : `<select id="extent" aria-label="清单范围">${option(0, "当前选区", !extent)}${option(1, "全部时段", extent)}</select>`}
   <select id="system" aria-label="所属子系统">${option("", "全部子系统", !scope)}${distinct(
     channels.map((c) => c.subsystem).filter(Boolean),
   )
     .map((s) => option(s, s, s === scope))
     .join("")}</select>
   <input type="search" id="q" placeholder="搜索通道或事件编号" value="${esc(query)}"></div></div>
   ${table(tab === "channels" ? ["通道", "名称", "子系统", "语义", "采样点", "操作"] : ["类别", "通道", "事件", "故障类型", "完整区间（UTC）", "覆盖率", "操作"], rows)}
   <div class="row"><small>${tab === "events" ? "按通道关联区间展开，同一事件可涉及多个通道" : "共 " + num(list.length) + " 条"}</small><div class="tools">${btn("pageBack", "上一页", "", page ? "" : "disabled")}${page + 1} / ${Math.max(1, Math.ceil(list.length / 8))}${btn("pageNext", "下一页", "", (page + 1) * 8 >= list.length ? "disabled" : "")}</div></div></section>`;
  }
  function analysis() {
    if (!detail || !marked) return "";
    const e = marked,
      c = meta.get(e.id),
      t = run?.thresholds[e.id]?.threshold;
    const why = {
      miss: "异常区间内存在有效评分，但没有采样点处于告警状态。",
      partial: "告警仅覆盖部分异常采样点。青色区域标出需要复核的未覆盖区间。",
      false: "该段告警落在正常样本上，未与异常、稀有事件或通信中断重叠。",
    };
    return `<aside class="card analysis"><div class="row"><h2>${esc(e.id)}</h2>${btn("detail", "关闭", "link")}</div>
   ${e.kind ? dot(e.kind) : ""}
   ${fields([
     ["子系统", c.subsystem || "—"],
     ["单位", c.unit],
     ["采样率", c.sample_rate_hz ? c.sample_rate_hz + " Hz" : "非固定或未知"],
     ...(active()
       ? [
           ["检测器", run.detector],
           ["阈值", t],
           ["配置", run.config_version || "本地"],
         ]
       : []),
     ...(e.kind
       ? [
           ["事件", e.event || "—"],
           ["开始", time(e.a)],
           ["结束", time(e.b)],
         ]
       : []),
     ...(e.valid
       ? [
           ["告警 / 有效点", e.covered + " / " + e.valid],
           ["覆盖率", pct(e)],
         ]
       : []),
   ])}
   <p>${esc(why[e.kind] || annotations.get(e.event)?.description || c.description || "")}</p>
   ${e.spans?.length > 1 ? `<details><summary>${e.spans.length} 个关联区间</summary>${e.spans.map((s) => `<p>${utc(s)}</p>`).join("")}</details>` : ""}
   <small>依据原始数据与标注展示。未调用大模型或更改检测配置。</small></aside>`;
  }
  function render() {
    if (signal.aborted) return;
    stopDraw();
    if (run) onDetail(detail);
    const visible = selected();
    if (!visible.includes(marked?.id) || !marked)
      marked = active() ? local().find((e) => visible.includes(e.id)) : null;
    if (!marked && visible.length) marked = { id: visible[0] };
    if (active() && manual.length === 0 && tab === "issues" && marked && !marked.kind)
      marked = local().find((e) => e.id === marked.id) || marked;
    host.innerHTML =
      header() +
      sky() +
      `<div class="panes ${detail && visible.length ? "open" : ""}"><div>${waves()}${listing()}</div>${analysis()}</div>`;
    const shown = records().slice(page * 8, page * 8 + 8);
    all(".list tbody tr").forEach((tr, i) => {
      const r = shown[i];
      tr.classList.toggle("selected", tab === "channels" ? r.id === marked?.id : r === marked);
      tr.onclick = (e) => {
        if (!e.target.closest("button")) tr.querySelector("button").click();
      };
    });
    wireGraphs(visible);
  }
  function stopDraw() {
    clearTimeout(zoomTimer);
    zoomRange = null;
    drawing?.abort();
    observer?.disconnect();
    cancelAnimationFrame(resize);
  }
  function box(node, a, b, base) {
    const w = node.querySelector(".window"),
      duration = Number(base[1] - base[0]) || 1;
    const x = (t) => clamp(Number(t - base[0]) / duration, 0, 1);
    w.hidden = false;
    w.style.left = 100 * x(a) + "%";
    w.style.width = 100 * (x(b) - x(a)) + "%";
  }
  function preview(r) {
    const full = $(".fullplot");
    if (!full) return;
    box(full, ...(r || range), domain);
    for (const el of all(".lineplot"))
      if (r) box(el, ...r, range);
      else el.querySelector(".window").hidden = true;
    all(".period").forEach((el) => {
      el.dataset.caption ||= el.textContent;
      el.textContent = r ? time(r[0]).split(".")[0] + " – " + time(r[1]).split(".")[0] : el.dataset.caption;
    });
  }
  function wireGraphs(show) {
    drawing = new AbortController();
    const abort = drawing.signal;
    const skyLevels = levels(true),
      waveLevels = levels(false);
    const entries = [...relevant, ...results.filter((r) => tab !== "issues" || matches(r))];
    const bind = (canvas, full, getText, id) => {
      const parent = canvas.parentNode,
        out = parent.querySelector("output"),
        hair = parent.querySelector(".hair");
      gestures(canvas, {
        overview: full,
        domain,
        range,
        preview,
        hover: (f) => {
          out.hidden = hair.hidden = f === null;
          if (f !== null) {
            hair.style.left = 100 * f + "%";
            out.textContent = getText(f);
          }
        },
        change: (next, wheel) => {
          if (!wheel) return change(next);
          zoomRange = zoom(wheel.factor, wheel.anchor, zoomRange || range);
          preview(zoomRange);
          clearTimeout(zoomTimer);
          zoomTimer = setTimeout(() => change(zoomRange), 160);
        },
        pick: (t) => {
          if (full) {
            const w =
              range[1] - range[0] === domain[1] - domain[0]
                ? (domain[1] - domain[0]) / 8n
                : range[1] - range[0];
            return change([t - w / 2n, t + w / 2n]);
          }
          inspectChannel(id, t);
        },
      });
    };
    const plots = new Map(),
      canvases = all(".lineplot canvas");
    function paint() {
      if (abort.aborted) return;
      const canvas = $(".fullplot canvas");
      const sky = overview(canvas, entries, domain, skyLevels, active());
      $("#upper").textContent = mode === "raw" ? "" : sky.up;
      $("#lower").textContent = sky.down ?? "";
      bind(canvas, true, sky.tooltip);
      preview(null);
      for (const [i, raw] of plots) {
        const id = show[i],
          el = canvases[i];
        const hover = waveform(el, raw, meta.get(id), dataById.get(id), range, waveLevels, lines);
        bind(el, false, hover, id);
      }
    }
    observer = new ResizeObserver(() => {
      cancelAnimationFrame(resize);
      resize = requestAnimationFrame(paint);
    });
    observer.observe($(".fullplot"));
    observer.observe($(".wavebox"));
    paint();
    const queue = show.map((id, i) => [id, i]);
    async function read() {
      while (queue.length && !abort.aborted) {
        const [id, i] = queue.shift(),
          status = all(".trace .status")[i];
        const key = [id, ...range, active()].join("|");
        try {
          let raw = cache.get(key);
          if (!raw) {
            raw = await request(
              "/wave" + (active() ? "?run_id=" + encodeURIComponent(run.id) : ""),
              { channels: [id], start_ns: String(range[0]), end_ns: String(range[1] + 1n) },
              abort,
            );
            if (abort.aborted) return;
            if (cache.size >= 18) cache.delete(cache.keys().next().value);
            cache.set(key, raw);
          }
          plots.set(i, raw);
          status.textContent = num(raw.rows) + " 点" + (raw.reduced ? " · 抽稀" : "");
          cancelAnimationFrame(resize);
          resize = requestAnimationFrame(paint);
        } catch (err) {
          if (!abort.aborted) status.textContent = err.message;
        }
      }
    }
    read();
    read();
  }
  function inspectChannel(id, t) {
    const rows = active() ? local().filter((e) => e.id === id) : [];
    const distance = (e) =>
      t == null ? 0 : Math.min(...e.spans.map((s) => Number(t < s.a ? s.a - t : t > s.b ? t - s.b : 0n)));
    marked = rows.sort((a, b) => distance(a) - distance(b))[0] ||
      relevant.find((e) => e.id === id && (t == null ? inRange(e) : overlap(e, t, t))) || { id };
    if (marked.spans) tab = "issues";
    detail = true;
    page = Math.max(0, Math.floor(records().indexOf(marked) / 8));
    render();
  }
  function popup(title, html, apply) {
    const dlg = document.createElement("dialog");
    dlg.innerHTML = `<form><div class="row"><h2>${title}</h2><button type="button" data-close>关闭</button></div>${html}<p role="alert"></p>${apply ? '<button class="primary">确定</button>' : ""}</form>`;
    host.append(dlg);
    dlg.onclose = () => dlg.remove();
    dlg.querySelector("[data-close]").onclick = () => dlg.close();
    dlg.querySelector("form").onsubmit = (e) => {
      e.preventDefault();
      try {
        apply?.(dlg);
        dlg.close();
      } catch (err) {
        dlg.querySelector("[role=alert]").textContent = err.message;
      }
    };
    dlg.showModal();
    return dlg;
  }
  function pickChannels() {
    const chosen = new Set(manual.length ? manual : selected());
    const dlg = popup(
      "选择波形通道",
      `<input type="search" placeholder="搜索通道或子系统"><div class="tools"><button type="button" id="all">全选匹配项</button><button type="button" id="none">清空</button><small></small></div><div class="choices">${channels.map((c) => `<label><input type="checkbox" value="${esc(c.channel_id)}" ${chosen.has(c.channel_id) ? "checked" : ""}>${esc(c.channel_id)} · ${esc(c.subsystem)}</label>`).join("")}</div>`,
      (d) => {
        const picks = [...d.querySelectorAll("input:checked")].map((i) => i.value);
        if (!picks.length) throw Error("请至少选择一个通道");
        manual = picks;
        marked = null;
        group = 0;
        render();
      },
    );
    const update = () =>
      (dlg.querySelector("small").textContent =
        "已选 " + dlg.querySelectorAll("input:checked").length + " 个");
    dlg.oninput = update;
    update();
    dlg.querySelector("[type=search]").oninput = (e) =>
      dlg
        .querySelectorAll("label")
        .forEach(
          (l) => (l.hidden = !l.textContent.toLowerCase().includes(e.target.value.trim().toLowerCase())),
        );
    dlg.querySelector("#all").onclick = () => {
      dlg.querySelectorAll("label:not([hidden]) input").forEach((i) => (i.checked = true));
      update();
    };
    dlg.querySelector("#none").onclick = () => {
      dlg.querySelectorAll("input:checked").forEach((i) => (i.checked = false));
      update();
    };
  }
  function resetSelection() {
    marked = null;
    group = page = 0;
    manual = [];
    detail = false;
    previous = [];
  }
  function setMode(m, k = "all") {
    mode = m;
    filter = k;
    tab = m === "raw" ? "channels" : m;
    prefs = {};
    query = scope = "";
    extent = false;
    resetSelection();
    render();
  }
  function report() {
    const rows = summaries.flatMap((c) => c.events).filter((e) => e.valid);
    const count = (test) => rows.filter(test).length;
    popup(
      "本轮评估摘要",
      fields([
        ["算法", run.detector],
        ["检测范围（UTC）", time(domain[0]) + " – " + time(domain[1])],
        ["完整覆盖", count((e) => e.covered === e.valid)],
        ["覆盖不足", count((e) => e.covered > 0 && e.covered < e.valid)],
        ["漏报", count((e) => !e.covered)],
        ["正常期误报段", summaries.reduce((n, c) => n + c.counts.false, 0)],
        ["待核实告警段", unknown],
        ["无有效评分的通道事件", skipped],
      ]) +
        "<p>按事件编号和通道合并标注，仅统计本轮范围内有效评分点。异常点全部覆盖为完整覆盖，部分告警为覆盖不足，均未告警为漏报。误报按正常期连续告警段统计。稀有事件、通信中断以及部分标注中未确认正常的时段不判误报。</p>",
    );
  }
  function action(e) {
    const button = e.target.closest("button[data-action]");
    if (!button) return;
    const name = button.dataset.action,
      [k, ...rest] = name.split("-"),
      v = rest.join("-");
    if (k === "filter") return setMode("issues", v);
    if (k === "task") return openTask(manual.length ? manual : run?.channels || ids, range);
    if (k === "use")
      return openTask(
        manual.length ? manual : active() && filter !== "all" ? candidates() : selected(),
        range,
      );
    if (k === "pick") return pickChannels();
    if (k === "channel") return inspectChannel(v);
    if (k === "report") return report();
    if (k === "time")
      return popup(
        "输入选区时间（UTC）",
        `<label>开始<input type="text" value="${time(range[0])}"></label><label>结束（含）<input type="text" value="${time(range[1])}"></label>`,
        (dlg) => {
          const [a, b] = [...dlg.querySelectorAll("input")].map((i) => parse(i.value));
          if (a < domain[0] || b > domain[1] || a > b) throw Error("时间超出范围或顺序有误");
          change([a, b]);
        },
      );
    if (k === "back" && previous.length) {
      ({ range, manual, marked, group, page, detail } = previous.pop());
      return render();
    }
    if (k === "full") return change(domain);
    if (k === "in" || k === "out") return change(zoom(k === "in" ? 0.5 : 2));
    if (k === "left" || k === "right") {
      const d = ((range[1] - range[0] + 1n) / 2n) * (k === "left" ? -1n : 1n);
      return change(range.map((t) => t + d));
    }
    if (k === "auto") resetSelection();
    if (k === "reset") prefs = {};
    if (k === "detail") detail = !detail;
    if (k === "line") lines[v] = !lines[v];
    if (k === "tab") {
      tab = v;
      page = 0;
      query = scope = "";
      extent = false;
    }
    if (k === "pageBack" || k === "pageNext") page += k === "pageBack" ? -1 : 1;
    if (k === "before" || k === "after") {
      group = clamp(
        group + (k === "before" ? -1 : 1),
        0,
        Math.max(0, Math.ceil(candidates().length / count) - 1),
      );
      marked = null;
    }
    if (k === "prev" || k === "next") {
      const list = hits(),
        i = list.indexOf(marked);
      const next =
        k === "prev"
          ? (i < 0 ? list.findLast((e) => e.b < range[0]) : list[i - 1]) || list.at(-1)
          : (i < 0 ? list.find((e) => e.a > range[1]) : list[i + 1]) || list[0];
      if (next) {
        tab = "issues";
        return locate(next, true);
      }
    }
    if (k === "loc" || k === "inspect") {
      const row = records()[page * 8 + Number(v)];
      if (tab !== "channels") return locate(row, k === "inspect");
      manual = [row.id];
      group = 0;
      marked = row;
      render();
      return scrollWaves();
    }
    render();
  }
  host.onclick = action;
  host.onchange = (e) => {
    const el = e.target,
      v = el.value;
    if (el.closest("dialog")) return;
    if (el.id === "mode") return setMode(v);
    if (el.id === "run") return openRun(v);
    if (el.id === "count") {
      count = +v;
      choose(marked);
    }
    if (el.id === "system") {
      scope = v;
      resetSelection();
    }
    if (el.id === "extent") {
      extent = v === "1";
      page = 0;
    }
    if (el.dataset.level) prefs[el.dataset.level] = +v;
    if (el.dataset.hit === "sky") skyHit = el.checked;
    if (el.dataset.hit === "wave") waveHit = el.checked;
    const panel = el.closest(".display") ? (el.closest(".sky") ? ".sky" : ".wavebox") : null;
    render();
    if (panel) $(panel + " .display").open = true;
  };
  host.oninput = (e) => {
    if (e.target.id !== "q" || e.isComposing) return;
    query = e.target.value;
    const pos = e.target.selectionStart;
    resetSelection();
    render();
    $("#q").focus({ preventScroll: true });
    $("#q").setSelectionRange(pos, pos);
  };
  host.addEventListener(
    "click",
    (e) =>
      all(".display[open]").forEach((p) => {
        if (!p.contains(e.target)) p.open = false;
      }),
    { capture: true, signal },
  );
  host.addEventListener(
    "keydown",
    (e) => {
      if (e.key === "Escape") all(".display[open]").forEach((p) => (p.open = false));
    },
    { signal },
  );
  signal.addEventListener(
    "abort",
    () => {
      stopDraw();
      cache.clear();
      host.onclick = host.oninput = host.onchange = null;
    },
    { once: true },
  );
  render();
  return (inspect) => {
    if (!active()) {
      mode = "issues";
      tab = "issues";
      filter = "all";
      resetSelection();
    }
    detail = inspect;
    render();
  };
}
