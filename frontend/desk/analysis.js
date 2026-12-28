import {
  paint,
  bindRow,
  check,
  $,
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
  heading2,
  meta,
  badge,
  note,
  kv,
  items,
  tbox,
  val,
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
  pager,
} from "./ui.js";
import {
  request,
  offline,
  num,
  unique,
  rangeBody,
  readRange,
  runRange,
  time,
  span,
  intersects,
  same,
  scaleRange,
  channelRange,
  summary,
  status,
} from "./data.js";
import { rangeFields } from "./operations.js";
import { model, slice } from "./model.js";
import { canvas, overviewPlot, waves } from "./plots.js";

function toggle(list, item, add = !list.includes(item)) {
  const i = list.indexOf(item);
  if (i < 0 && add) list.push(item);
  if (i >= 0 && !add) list.splice(i, 1);
}
function summaryBox(run, review, round, locate) {
  const t = summary(review),
    truncated = Object.values(review.channels).some((c) => c.truncated);
  const cells = [
    ["通道事件命中", t.physical ? t.hit + " / " + t.physical : "—", "green", "hit"],
    ["通道漏报", t.valid ? t.miss : "—", "purple", "alert"],
    ["独立误报", t.normal ? num(t.fp) : "—", "blue", "bell"],
    ["正确告警", t.valid || t.normal ? num(t.correct) : "—", "green", "check"],
    ["异常点覆盖率", t.coverage, "teal", "chart"],
  ];
  const explain = () =>
    modal(
      "评估依据",
      items(
        kv("通道事件命中", "同一通道事件与告警共享有效采样点") +
          kv("通道漏报", "该通道在异常事件内有有效判定，但无告警") +
          kv("正确告警", "一段告警只要匹配异常就计一次正确告警") +
          kv("独立误报", "未匹配异常且包含已知正常判定点的告警") +
          ["precision", "recall", "f1"]
            .map((key) =>
              kv(
                key.toUpperCase(),
                review.metrics[key] == null ? "—" : (review.metrics[key] * 100).toFixed(1) + "%",
              ),
            )
            .join("") +
          kv("异常点覆盖率", num(t.covered) + " / " + num(t.valid) + " 个可评价异常采样点"),
      ) + note("仅统计本轮有效判定范围。未检测、无有效判定和无法判定的区间均不计为漏报。"),
      cancel("关闭"),
    );
  return box(
    between(
      row(
        "<b>第 " +
          round(run) +
          " 轮</b>" +
          badge(esc(run.config_version || run.detector), "blue") +
          "<small>整轮评价 · " +
          run.channels.length +
          " 个通道 · " +
          span(runRange(run)) +
          " UTC</small>",
      ),
      row(link("标准评估 · v1", explain, "settings") + locate),
      "an-summary",
    ) +
      '<div class="an-stats">' +
      cells
        .map(
          ([k, n, c, i]) =>
            `<div style="--tint:var(--${c})"><span><i>${icon(i)}</i>${k}</span><b>${n}</b></div>`,
        )
        .join("") +
      "</div>" +
      (review.labels_complete == null ? note("缺少标注，保留原始告警，无法评价。", "orange") : "") +
      (truncated
        ? note("部分通道的区间明细已达上限，总览和清单仅展示已返回的区间。整轮指标使用完整统计。", "orange")
        : ""),
  );
}
const hint = "拖动平移　·　Shift + 拖动框选　·　Shift + 滚轮缩放";
function zoomButtons(range, extent, change, label) {
  return (
    '<div class="an-zoom">' +
    ib("minus", "缩小" + label, () => change(scaleRange(range, extent, 2)), same(range, extent)) +
    ib("plus", "放大" + label, () => change(scaleRange(range, extent, 0.5)), range[1] - range[0] <= 1n) +
    "</div>"
  );
}
const titleOf = (e) => e.id + (e.title ? " · " + e.title : "");
function eventView(e, extent) {
  const width = e.range[1] - e.range[0];
  const pad = width / 3n > 1000000000n ? width / 3n : 1000000000n;
  const a = e.range[0] - pad,
    z = e.range[1] + pad;
  return [a < extent[0] ? extent[0] : a, z > extent[1] ? extent[1] : z];
}
const rowsPerPage = 7;
export function workbench({ top, p, data, run, review, round, alive, memory }) {
  const m = model(data, run, review),
    extent = m.extent,
    metadata = new Map(data.channels.map((c) => [c.channel_id, c]));
  const v = (memory.view ??= {
    range: extent,
    focus: [],
    selected: [],
    pinned: [],
    filters: [],
    fold: {},
    tab: "event",
    sizes: 3,
    query: { event: "", channel: "" },
    page: 0,
    scores: true,
    correct: true,
    columns: ["数据类型", "采样频率", "异常事件", "检测状态", "漏报", "误报", "正确告警", "覆盖率"],
  });
  if (v.current !== run?.id) {
    v.filters = [];
    v.spot = v.expanded = v.event = v.solo = null;
    v.page = 0;
    v.current = run?.id;
    v.selected = [];
    v.zoom = null;
    v.related = null;
  }
  const bandCount = run ? 5 : 3;
  if (v.event) {
    const selected = m.records.find((e) => e.id === v.event.id && e.k === v.event.k);
    v.event = selected || null;
    if (!selected) v.eventNames = [];
  }
  let local,
    localKey,
    busy,
    failed,
    controller,
    shown = [];
  const cache = new Map();
  function redraw() {
    if (!alive()) return;
    controller?.abort();
    controller = new AbortController();
    const s = slice(m, v);
    const key = v.range.join("/");
    if (
      run &&
      v.tab === "channel" &&
      !v.fold.list &&
      !same(v.range, extent) &&
      !same(v.range, runRange(run)) &&
      s.tested.length
    ) {
      const scopeKey = key + "|" + s.tested.join("/");
      if (localKey !== scopeKey) {
        localKey = scopeKey;
        failed = false;
        local = null;
        busy = true;
        request(offline(p) + "/runs/" + run.id + "/window", rangeBody(v.range, s.tested))
          .then((result) => {
            if (localKey === scopeKey) {
              local = result;
              busy = false;
              if (!$("#orb-overlay").children.length) redraw();
              else refreshAfterDialog();
            }
          })
          .catch((e) => {
            if (localKey === scopeKey) {
              busy = false;
              failed = e.message;
              redraw();
            }
          });
      }
    } else {
      local = review;
      localKey = null;
      busy = false;
      failed = false;
    }
    paint(() => top() + overview(s) + catalog(s) + wavePanel(), redraw);
    if ($("#overview-chart")) overviewPlot($("#overview-chart"), m, v, bandCount, changeRange, locate);
    if ($("#wave-body")) drawWaves(controller.signal);
  }
  const fold = (key, label) =>
    ib(v.fold[key] ? "down" : "up", (v.fold[key] ? "展开" : "收起") + label, () => {
      v.fold[key] = !v.fold[key];
      redraw();
    });
  const clearSpot = () => {
    v.spot = null;
    v.page = 0;
    v.related = null;
  };
  function changeRange(r) {
    v.range = r;
    clearSpot();
    redraw();
  }
  function changeFilter(k) {
    toggle(v.filters, k);
    clearSpot();
    redraw();
  }
  function focus(ns) {
    v.focus = ns.slice();
    clearSpot();
    redraw();
  }
  function locate(h) {
    v.spot = h.names.size ? h : null;
    v.page = 0;
    v.related = null;
    if (v.spot) {
      v.tab = "event";
      v.query.event = "";
      v.fold.list = false;
      v.filters = [];
    }
    redraw();
    if (!h.names.size) notify("此处没有对应记录");
  }
  function editRange() {
    modal(
      "选择浏览范围",
      rangeFields(v.range) + note("数据集范围　" + span(extent) + " UTC"),
      cancel() + pri("应用", () => changeRange(readRange(val("start"), val("end"), extent))),
    );
  }
  function overview(s) {
    const locate =
      run &&
      (!same(v.range, runRange(run)) ||
        s.scope.length !== run.channels.length ||
        s.tested.length !== s.scope.length)
        ? sec(
            "定位本轮检测范围",
            () => {
              v.focus = run.channels.length === m.names.length ? [] : run.channels.slice();
              changeRange(runRange(run));
            },
            "pin",
          )
        : "";
    const summary = run ? summaryBox(run, review, round, locate) : "";
    const label = span(v.range) + " UTC";
    if (v.fold.overview)
      return (
        summary +
        box(
          between(
            row("<h2>全局总览</h2><small>" + label + "</small>"),
            fold("overview", "全局总览"),
            "ol-titlebar",
          ),
        )
      );
    const title = heading2(
      "全局总览",
      zoomButtons(v.range, extent, changeRange, "总览") +
        sec("全时段", () => changeRange(extent), "expand", same(v.range, extent)) +
        fold("overview", "全局总览"),
    );
    const scope = between(
      row(
        sec(label, editRange, "time") +
          (v.focus.length
            ? b("聚焦 " + s.scope.length + " 个通道" + icon("close"), () => focus([]), "on", "bars")
            : badge("全部 " + s.scope.length + " 个通道", "sub", "bars")),
      ),
      "<small>" +
        (run
          ? "范围内已检测 " +
            s.tested.length +
            " / " +
            s.scope.length +
            " 个通道" +
            (v.range[0] < runRange(run)[0] || v.range[1] > runRange(run)[1] ? " · 灰色底纹为检测范围外" : "")
          : num(data.dataset.rows) + " 个采样点") +
        "</small>",
      "an-strip",
    );
    const labels = s.bands
      .slice(0, bandCount)
      .map((list, k) => {
        const count = new Set(list.map((t) => (k < 3 ? t.e : t.n + "|" + t.e.id))).size,
          on = v.filters.includes(k);
        return (
          "<div>" +
          b(
            type[k] + "<b>" + count + "</b>",
            () => changeFilter(k),
            "bandkey",
            sign[k],
            type[k],
            !on && !count,
          ).replace("<button", `<button aria-pressed="${on}" style="--accent:var(--${co[k]})"`) +
          "</div>"
        );
      })
      .join("");
    return (
      summary +
      box(
        title +
          scope +
          `<div class="an-plot"><div class="an-axis">${labels}<small>时间 UTC</small></div><div id="overview-chart" class="desk-canvas">${canvas()}</div></div>` +
          '<div class="ol-foot">颜色越深，涉及通道越多　·　点名称筛选　·　单击色带定位清单　·　' +
          hint +
          "</div>",
        "an-overview",
      )
    );
  }
  function refreshAfterDialog() {
    if (!alive()) return;
    if ($("#orb-overlay").children.length) setTimeout(refreshAfterDialog, 400);
    else redraw();
  }
  function selectEvent(e) {
    v.expanded = v.solo = null;
    v.wavePage = 0;
    v.fold.wave = false;
    if (v.event === e) {
      v.event = null;
      v.eventNames = [];
      v.zoom = null;
    } else {
      v.event = e;
      v.eventNames = e.names.slice();
      v.zoom = eventView(e, extent);
    }
    redraw();
  }
  function selectChannel(n) {
    v.expanded = v.expanded === n ? null : n;
    v.zoom = null;
    v.follow = true;
    v.solo = null;
    v.fold.wave = false;
    v.wavePage = 0;
    redraw();
  }
  function pick(n, yes) {
    const arr = v.tab === "event" ? v.eventNames : v.selected;
    toggle(arr, n, yes);
    if (!yes) {
      toggle(v.pinned, n, false);
      if (v.expanded === n) v.expanded = null;
    }
    v.solo = null;
    v.wavePage = 0;
    v.fold.wave = false;
    redraw();
  }
  function linked(e) {
    v.related = { name: v.expanded, page: v.page };
    v.tab = "event";
    v.page = 0;
    v.query.event = "";
    v.spot = null;
    selectEvent(e);
  }
  function switchTab(k) {
    if (k === v.tab && !v.related) return;
    const back = k === "channel" && v.related;
    v.tab = k;
    v.page = back ? back.page : 0;
    v.expanded = back ? back.name : null;
    v.event = v.spot = v.related = v.solo = v.zoom = null;
    v.wavePage = 0;
    redraw();
  }
  function eventStatus(e, n) {
    if (e.k === 4 || e.k === 6) return tag(e.k);
    const r = channelRange(run, n);
    if (!r || !e.parts.some((s) => s.n === n && intersects(s.r, r))) return badge("未检测");
    if (e.k !== 0) return badge("不计评价");
    const k = status(e.results.get(n));
    return k == null ? badge("不可评价") : tag(k);
  }
  function details(e) {
    const all = e.names,
      selected = v.eventNames;
    const choose = (names) => {
      v.eventNames = names.slice();
      v.pinned = v.pinned.filter((n) => !all.includes(n) || names.includes(n));
      v.solo = null;
      v.wavePage = 0;
      v.fold.wave = false;
      redraw();
    };
    const shortcuts =
      run && all.length > 4 ? unique(all.map((n) => status(e.results.get(n))).filter((k) => k != null)) : [];
    return (
      between(
        row(
          check("全部通道", selected.length === all.length, (yes) => choose(yes ? all : [])) +
            "<small>已选 " +
            selected.length +
            " / " +
            all.length +
            "</small>",
        ),
        row(
          shortcuts.length > 1
            ? shortcuts
                .map((k) => sec(type[k], () => choose(all.filter((n) => status(e.results.get(n)) === k))))
                .join("")
            : "",
        ),
        "an-summary",
      ) +
      '<div class="desk-scroll">' +
      tbl(
        ["涉及通道", "区间 UTC", ...(run ? ["评估结果"] : [])],
        all.map((n) => [
          check(n, selected.includes(n), (yes) => pick(n, yes)),
          e.parts
            .filter((s) => s.n === n && s.k === e.k)
            .map((s) => span(s.r))
            .join("<br>"),
          ...(run ? [eventStatus(e, n)] : []),
        ]),
      ) +
      "</div>"
    );
  }
  function listTable(headers, entries) {
    return (
      `<div class="ol-tbl an-table"><table><thead><tr>${headers.map((t) => "<th>" + t + "</th>").join("")}</tr></thead><tbody>` +
      (entries
        .map(
          ([fn, cols, detail]) =>
            `<tr tabindex="0" data-row="${bindRow(fn)}" class="${detail ? "ol-lit" : ""}" aria-expanded="${!!detail}">${cols.map((x) => "<td>" + x + "</td>").join("")}</tr>${detail ? '<tr><td class="desk-detail" colspan="' + headers.length + '">' + detail + "</td></tr>" : ""}`,
        )
        .join("") ||
        '<tr><td class="desk-empty" colspan="' + headers.length + '">当前范围没有匹配记录</td></tr>') +
      "</tbody></table></div>"
    );
  }
  function timeline(events) {
    return listTable(
      ["时间区间 · UTC", "数据标注", "事件 / 类型", "涉及通道", ...(run ? ["本轮检测", "评估结果"] : [])],
      events.map((e) => {
        const groups = new Map();
        if (run)
          for (const n of e.names) {
            const html = eventStatus(e, n);
            groups.set(html, (groups.get(html) || 0) + 1);
          }
        const tested = e.names.filter((n) => {
          const r = channelRange(run, n);
          return r && e.parts.some((t) => t.n === n && intersects(r, t.r));
        });
        return [
          () => selectEvent(e),
          [
            span(e.range),
            e.k === 4 ? badge("正常区间") : e.k === 6 ? badge("不计评价") : tag(e.k),
            esc(titleOf(e)),
            e.names.length + " 个",
            ...(run
              ? [
                  tested.length + " / " + e.names.length,
                  row(
                    [...groups]
                      .map(([html, count]) => html.replace("</span>", " " + count + "</span>"))
                      .join(""),
                  ),
                ]
              : []),
          ],
          v.event === e ? details(e) : "",
        ];
      }),
    );
  }
  function channelDetails(n, s) {
    const entries = s.map.get(n) || [];
    const c = metadata.get(n);
    return (
      '<div class="ol-pad">' +
      row(
        "<b>" +
          esc(n) +
          "</b>" +
          esc([c.description, c.subsystem, c.unit].filter(Boolean).join(" · ")) +
          "　" +
          num(c.rows) +
          " 个采样点",
      ) +
      '</div><div class="desk-scroll">' +
      tbl(
        ["关联事件", "时间区间 UTC", "类型", ...(run ? ["整轮结果"] : [])],
        entries.map((e) => [
          link(esc(titleOf(e)), () => linked(e), "toEvent"),
          span(e.range),
          tag(e.k),
          ...(run ? [eventStatus(e, n)] : []),
        ]),
        "",
        "当前范围没有关联事件",
      ) +
      "</div>"
    );
  }
  const columns = [
    "数据类型",
    "采样频率",
    "异常事件",
    "稀有事件",
    "通信中断",
    ...(run ? ["检测状态", "漏报", "误报", "正确告警", "覆盖率"] : []),
  ];
  function configure() {
    const next = v.columns.slice();
    modal(
      "通道清单列设置",
      row(columns.map((k) => check(k, next.includes(k), (on) => toggle(next, k, on))).join("")),
      cancel() +
        pri("应用", () => {
          v.columns = next;
          redraw();
        }),
    );
  }
  function channels(names, s) {
    const visible = columns.filter((k) => v.columns.includes(k));
    const pickAll = (yes) => {
      for (const n of names) {
        toggle(v.selected, n, yes);
        if (!yes) {
          toggle(v.pinned, n, false);
          if (v.expanded === n) v.expanded = null;
        }
      }
      v.wavePage = 0;
      v.solo = null;
      v.fold.wave = false;
      redraw();
    };
    return listTable(
      [
        check("本页", !!names.length && names.every((n) => v.selected.includes(n)), pickAll),
        "通道",
        ...visible,
      ],
      names.map((n) => {
        const c = metadata.get(n),
          list = s.map.get(n) || [],
          ch = s.tested.includes(n) ? local?.channels[n] : null;
        const t = ch ? summary({ channels: { [n]: ch } }) : null;
        const tested = s.tested.includes(n);
        const result = tested
          ? failed
            ? "不可用"
            : busy
              ? "统计中"
              : ch?.valid_count
                ? "已判定"
                : "无有效判定"
          : "未检测";
        const values = {
          数据类型: esc(c.data_type),
          采样频率: c.sample_rate_hz
            ? c.sample_rate_hz + " Hz"
            : c.sampling_type === "irregular"
              ? "不规则"
              : "—",
          检测状态: badge(result, ch?.valid_count ? "green" : "sub"),
          漏报: t?.valid ? badge(t.miss, "purple") : "—",
          误报: t?.normal ? badge(t.fp, "blue") : "—",
          正确告警: t?.normal || t?.valid ? badge(t.correct, "green") : "—",
          覆盖率: t?.coverage || "—",
        };
        for (let k = 0; k < 3; k++) values[type[k]] = list.filter((e) => e.k === k).length;
        return [
          () => selectChannel(n),
          [
            check("", v.selected.includes(n), (yes) => pick(n, yes)).replace(
              'aria-label=""',
              'aria-label="勾选 ' + esc(n) + '"',
            ),
            tbox(esc(n), esc(c.name || c.subsystem)),
            ...visible.map((x) => values[x]),
          ],
          v.expanded === n ? channelDetails(n, s) : "",
        ];
      }),
    );
  }
  function catalog(s) {
    const ch = v.tab === "channel",
      q = v.query[v.tab].toLowerCase();
    let list = ch
      ? s.channels.filter((n) =>
          [n, metadata.get(n).name, metadata.get(n).subsystem].join(" ").toLowerCase().includes(q),
        )
      : s.rows.filter((e) => [titleOf(e), type[e.k], ...e.names].join(" ").toLowerCase().includes(q));
    if (!ch && v.desc) list.reverse();
    if (v.related && !ch) list = v.event ? [v.event] : [];
    const count = list.length;
    v.page = cap(v.page, 0, Math.max(0, Math.ceil(count / rowsPerPage) - 1));
    list = list.slice(v.page * rowsPerPage, (v.page + 1) * rowsPerPage);
    const top = tabs(
      [
        ["event", "时间清单", "time"],
        ["channel", "通道清单", "bars"],
      ],
      v.tab,
      switchTab,
      "sub",
    );
    const actions =
      search(v.query[v.tab], ch ? "搜索通道、名称" : "搜索事件、类型或通道", (q) => {
        v.query[v.tab] = q;
        v.page = 0;
      }) +
      (ch
        ? sec("列设置", configure, "settings")
        : sec(
            v.desc ? "时间降序" : "时间升序",
            () => {
              v.desc = !v.desc;
              v.page = 0;
              redraw();
            },
            "sort",
          )) +
      sec(
        "筛选",
        () => {
          const filters = v.filters.slice();
          modal(
            "筛选清单",
            note("同组多选匹配任一类型，跨组需同时匹配。") +
              [[0, 1, 2], ...(run ? [[3, 4, 5]] : [])]
                .map((group) =>
                  row(
                    group
                      .map((k) => check(type[k], filters.includes(k), (on) => toggle(filters, k, on)))
                      .join(""),
                  ),
                )
                .join(""),
            cancel() +
              pri("应用", () => {
                v.filters = filters;
                clearSpot();
                redraw();
              }),
          );
        },
        "filter",
      );
    const strip = between(
      top,
      row(
        (v.fold.list ? "" : v.related ? link("返回通道清单", () => switchTab("channel"), "back") : actions) +
          fold("list", "数据清单"),
      ),
      "ol-toplist",
    );
    const chips =
      v.filters.map((k) => b(tag(k) + icon("close"), () => changeFilter(k), "remove")).join("") +
      (v.spot
        ? b(
            "临时定位 · " + type[v.spot.k] + " " + time(v.spot.t) + icon("close"),
            () => {
              clearSpot();
              redraw();
            },
            "remove",
          )
        : "");
    const extra =
      ch && v.selected.length
        ? row(
            badge("已勾选 " + v.selected.length + " 个通道", "blue") +
              sec("聚焦所选通道", () => focus(v.selected), "focus") +
              link("取消勾选", () => {
                v.selected = [];
                v.solo = null;
                v.expanded = null;
                redraw();
              }),
          )
        : "";
    const caption = between(
      row(
        chips +
          (chips
            ? link("清除筛选", () => {
                v.filters = [];
                clearSpot();
                redraw();
              })
            : "") +
          "<small>" +
          (ch && run ? "按当前浏览范围评价 · " : "") +
          "共 " +
          count +
          " 条记录</small>",
      ),
      extra,
      "an-strip",
    );
    return box(
      '<div id="catalog">' +
        strip +
        (v.fold.list
          ? ""
          : caption +
            (failed ? note(esc(failed), "red") : "") +
            (ch ? channels(list, s) : timeline(list)) +
            pager(count, v.page, rowsPerPage, (i) => {
              v.page = i;
              redraw();
            })) +
        "</div>",
    );
  }

  function wavePanel() {
    const pinned = v.pinned;
    const dynamic =
      v.tab === "event"
        ? v.eventNames && v.event
          ? v.eventNames
          : []
        : unique([v.expanded, ...v.selected].filter(Boolean));
    const all = unique([...pinned, ...dynamic]);
    if (!all.includes(v.solo)) v.solo = null;
    const title = row(
      "<h2>波形详情</h2>" +
        (v.event ? "<b class='wave-event'>" + esc(v.event.id) + "</b>" : "") +
        badge(all.length + " 个通道", "blue"),
    );
    const head = between(
      title,
      row(
        (v.solo
          ? link("恢复多通道", () => {
              v.solo = null;
              redraw();
            })
          : "") + fold("wave", "波形详情"),
      ),
      "ol-titlebar",
    );
    if (v.fold.wave || !all.length)
      return box(
        head +
          (v.fold.wave ? "" : '<div class="desk-empty">展开一条事件或勾选通道，即可查看对应波形。</div>'),
      );
    const other = all.filter((n) => !pinned.includes(n));
    const pageSize = Math.max(1, v.sizes - pinned.length);
    const pages = Math.max(1, Math.ceil(other.length / pageSize));
    v.wavePage = cap(v.wavePage || 0, 0, pages - 1);
    shown = v.solo
      ? [v.solo]
      : [...pinned, ...other.slice(v.wavePage * pageSize, (v.wavePage + 1) * pageSize)];
    if (!v.zoom || (v.follow !== false && !v.event)) v.zoom = v.range;
    const zoom = (r) => {
      v.zoom = r;
      v.follow = false;
      redraw();
    };
    const toggleOption = (k) => (on) => {
      v[k] = on;
      redraw();
    };
    const tools = between(
      row(
        badge(span(v.zoom) + " UTC", "blue", "time") +
          (v.zoom[0] < v.range[0] || v.zoom[1] > v.range[1] ? badge("超出总览范围", "orange") : "") +
          (run
            ? check("显示评分", v.scores, toggleOption("scores")) +
              check("正确告警区间", v.correct, toggleOption("correct"))
            : ""),
      ),
      row(
        zoomButtons(v.zoom, extent, zoom, "波形") +
          sec(
            "复位",
            () => {
              v.zoom = v.event ? eventView(v.event, extent) : v.range;
              v.follow = !v.event;
              redraw();
            },
            "restore",
          ),
      ),
      "an-strip",
    );
    const cards = shown
      .map((n) => {
        const fixed = pinned.includes(n),
          c = metadata.get(n);
        const pin = () => {
          if (!fixed && pinned.length >= 4) return notify("最多同时固定 4 个通道");
          toggle(pinned, n);
          v.wavePage = 0;
          redraw();
        };
        const controls =
          b("", pin, fixed ? "on" : "icon", "tack", fixed ? "取消固定 " + n : "固定 " + n) +
          ib(v.solo ? "restore" : "focus", v.solo ? "恢复多通道" : "单独查看 " + n, () => {
            v.solo = v.solo ? null : n;
            redraw();
          }) +
          ib("close", "移除 " + n, () => {
            toggle(pinned, n, false);
            if (v.tab === "event" && !v.event) {
              redraw();
              return;
            }
            pick(n, false);
          });
        return `<div class="desk-wave ${fixed ? "fixed" : ""}"><div class="desk-wave-label"><strong>${esc(n)}</strong><small>${esc([c.name === n ? "" : c.name, c.unit, c.sample_rate_hz ? c.sample_rate_hz + " Hz" : ""].filter(Boolean).join(" · "))}</small>${fixed ? badge("已固定", "orange", "tack") : ""}${run && (!run.channels.includes(n) || !intersects(channelRange(run, n), v.zoom)) ? badge("视窗内未检测") : ""}${row(controls)}</div><div class="desk-canvas">${canvas()}</div></div>`;
      })
      .join("");
    const page = (i) => {
      v.wavePage = i;
      redraw();
    };
    const pagesUI =
      v.solo || all.length < 2
        ? ""
        : row(
            "每页" +
              seg(
                [1, 2, 3, 4, 5].filter((i) => i >= pinned.length + (other.length ? 1 : 0)).map((i) => [i, i]),
                Math.max(v.sizes, pinned.length + (other.length ? 1 : 0)),
                (k) => {
                  v.sizes = k;
                  page(0);
                },
              ) +
              ib("left", "上一组", () => page(v.wavePage - 1), v.wavePage === 0) +
              (v.wavePage + 1) +
              " / " +
              pages +
              ib("right", "下一组", () => page(v.wavePage + 1), v.wavePage === pages - 1),
          );
    return box(
      '<div id="inspect">' +
        head +
        tools +
        '<div id="wave-body">' +
        cards +
        "</div>" +
        between("<span>" + hint + "</span>", pagesUI, "ol-foot") +
        "</div>",
      "lab-inspect",
    );
  }
  function drawWaves(signal) {
    const range = v.zoom.slice();
    const entries = shown.map((n, i) => ({
      n,
      el: document.querySelectorAll("#wave-body .desk-canvas")[i],
      discrete: ["discrete", "boolean", "categorical", "bitmask"].includes(metadata.get(n).semantic_type),
    }));
    const change = (r) => {
      v.zoom = r;
      v.follow = false;
      redraw();
    };
    waves(entries, m, v, change);
    const convert = (rows) => rows.map(([t, value]) => [BigInt(t), value]);
    const queue = [...entries];
    async function next() {
      while (queue.length && !signal.aborted && alive()) {
        const e = queue.shift(),
          n = e.n;
        const scored = run?.channels.includes(n);
        const url = p
          ? offline(p) + "/wave" + (scored ? "?run_id=" + run.id : "")
          : "/api/datasets/" + data.dataset.id + "/wave";
        const key = url + "|" + n + "|" + range.join("/");
        try {
          let result = cache.get(key);
          if (!result) {
            result = await request(url, rangeBody(range, [n]), "POST", { signal });
            if (signal.aborted || !alive()) return;
            if (cache.size >= 24) cache.delete(cache.keys().next().value);
            cache.set(key, result);
          }
          e.points = convert(result.points);
          e.scores = result.scores ? convert(result.scores.points) : null;
          e.cut = result.threshold;
        } catch (error) {
          if (signal.aborted || !alive()) return;
          e.error = error.message;
        }
        e.draw(range);
      }
    }
    next();
    next();
  }
  redraw();
  let width = window.innerWidth,
    resize;
  const observer = () => {
    if (!alive()) {
      window.removeEventListener("resize", observer);
      return;
    }
    if (window.innerWidth !== width) {
      width = window.innerWidth;
      clearTimeout(resize);
      resize = setTimeout(redraw, 130);
    }
  };
  window.addEventListener("resize", observer);
  window.addEventListener(
    "hashchange",
    () => {
      controller?.abort();
      window.removeEventListener("resize", observer);
    },
    { once: true },
  );
}
