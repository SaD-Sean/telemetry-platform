import {
  paint,
  bindNavigation,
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
  modal,
  close,
  cancel,
  notify,
  err,
  pop,
  relative,
  nameCell,
  pager,
} from "./ui.js";
import { request, phases, offline, configs, num, unique, full, span } from "./data.js";
import { workbench } from "./analysis.js";
import { operations } from "./operations.js";

let projects = [],
  datasets = [],
  devices = [],
  stats = {},
  current,
  last,
  sequence = 0,
  page = 0,
  query = "",
  mode = "all",
  order = "visit",
  filters = {},
  timer;
const visits = () => {
  try {
    return JSON.parse(localStorage.getItem("desk-visits") || "{}");
  } catch {
    return {};
  }
};
const datasetTitle = (d) => (d ? d.name + " · " + d.version : "在线仿真");
const device = (p) => devices.find((d) => d.algorithms.some((a) => a.id === p.detector.system_id));
const algo = (p) => device(p)?.algorithms.find((a) => a.id === p.detector.system_id);
const dName = (p) =>
  p.dataset
    ? p.latest_deployment?.device_name ||
      p.latest_deployment?.device ||
      (p.last_phase ? "本地验证" : "待选择")
    : device(p)?.name || (p.detector.adapter === "local" ? "本地验证" : "历史设备");
const aName = (p) =>
  p.dataset
    ? p.latest_deployment?.algorithm_name || p.latest_deployment?.detector || "待选择"
    : algo(p)?.name || p.detector.algorithm;
const phase = (p) => (p.active ? "运行中" : phases[p.last_phase] || "尚未检测");
const go = (path = "home") => {
  close();
  if (location.hash.slice(1) === path) load();
  else location.hash = path;
};
const show = (project, tab = "analysis", rid = "") => go(tab + "/" + project.id + (rid ? "/" + rid : ""));
function remember(p) {
  try {
    localStorage.setItem("desk-visits", JSON.stringify({ ...visits(), [p.id]: Date.now() }));
  } catch {}
}
function open(p) {
  if (!p.dataset) remember(p);
  if (p.mode === "offline") show(p);
  else
    location.assign(
      "/projects/" +
        p.id +
        "/" +
        (p.detector.adapter === "system" && !p.detector.config_id ? "?tab=configs" : ""),
    );
}
function chooseLab() {
  modal(
    "选择实验",
    projects
      .map((p) =>
        between(
          nameCell(p.name, datasetTitle(p.dataset), () => open(p), null, null),
          badge(p.dataset ? (stats[p.id]?.rounds || 0) + " 轮" : "在线", "blue"),
          "desk-choice",
        ),
      )
      .join("") || "请先新建实验",
    cancel() + pri("新建实验", () => editor(), "plus"),
  );
}
const navigation = bindNavigation({
  switchTab: (work, k) => (work ? show(current, k) : go(k)),
  toWork: () => (last ? show(last) : chooseLab()),
  jump: go,
  tasks: taskCenter,
  moreOptions: (el) =>
    pop(
      el,
      b("选择实验", chooseLab, "", "flask") + b("返回原版平台", () => location.assign("/"), "", "back"),
    ),
});
async function taskCenter() {
  const list = projects.filter((p) => p.dataset);
  const data = await Promise.all(list.map((p) => request(offline(p) + "/runs")));
  const jobs = data
    .flatMap((d, i) => [...d.runs, d.initialization].filter(Boolean).map((r) => ({ p: list[i], r })))
    .sort((a, b) => b.r.created - a.r.created);
  modal(
    "任务中心",
    tbl(
      ["离线实验", "任务", "状态", "操作"],
      jobs.map(({ p, r }) => [
        esc(p.name),
        r.detector ? esc(r.detector) : "配置初始化",
        esc(phases[r.state] || r.state),
        link("查看", () => show(p, "records")),
      ]),
    ),
    sec("刷新", taskCenter, "restore") + cancel("关闭"),
    true,
  );
}
function detectorField(p) {
  const list = [
    ["local", "本地验证 · startup-mad"],
    ...devices.flatMap((d) =>
      d.algorithms.map((a) => [
        a.id,
        d.name + " · " + a.name + " " + a.version + (!d.configured ? " · 待授权" : ""),
      ]),
    ),
  ];
  if (p && !algo(p) && p.detector.adapter !== "local") list.push(["keep", "保留原检测设备"]);
  return field(
    "检测设备 / 算法",
    sel("target", list, p ? algo(p)?.id || (p.detector.adapter === "local" ? "local" : "keep") : "local"),
  );
}
function editor(p = null, ds = null, online = false) {
  const isOnline = p ? !p.dataset : online;
  const bind = p
    ? items(kv("模式", isOnline ? "在线实验" : "离线实验") + kv("数据来源", esc(datasetTitle(p.dataset))))
    : field(
        "实验模式",
        sel(
          "mode",
          [
            ["offline", "离线实验"],
            ["online", "在线实验"],
          ],
          online ? "online" : "offline",
          (x) => {
            $("#ds-field").hidden = x === "online";
            $("#online-target").hidden = x !== "online";
            $("#offline-method").hidden = x === "online";
          },
        ),
      ) +
      `<div id="ds-field" ${online ? "hidden" : ""}>${field("数据集版本 · 创建后固定", sel("version", [["", "选择数据集版本"], ...datasets.map((d) => [d.id, datasetTitle(d)])], ds?.id))}</div>`;
  modal(
    p ? "实验设置" : "新建实验",
    field("实验名称", txt("name", p?.name, "填写实验名称", 'maxlength="80"')) +
      bind +
      `<div id="online-target" ${isOnline ? "" : "hidden"}>${detectorField(p)}</div>
       <div id="offline-method" ${isOnline ? "hidden" : ""}>${field("评估方案 · 创建后固定", sel("method", [["standard", "标准评估 v1 · 通道事件"]]))}
       ${note("每轮新建检测时选择设备、算法和配置。")}</div>`,
    cancel() +
      pri(p ? "保存" : "创建实验", async () => {
        const name = val("name"),
          target = (p ? isOnline : val("mode") === "online") ? val("target") : "keep";
        if (!name) throw Error("请输入实验名称");
        const data = { name };
        if (target === "local") data.detector = { adapter: "local", algorithm: "startup-mad" };
        else if (target !== "keep") {
          const a = devices.flatMap((d) => d.algorithms).find((a) => a.id === target);
          data.detector = { adapter: "system", system_id: a.id, algorithm: a.algorithm };
        }
        if (!p) {
          data.mode = val("mode");
          if (data.mode === "offline") {
            data.evaluator = "standard";
            data.dataset_version_id = val("version");
            if (!data.dataset_version_id) throw Error("请选择数据集版本");
          }
        }
        const saved = await request("/api/projects" + (p ? "/" + p.id : ""), data, p ? "PUT" : "POST");
        close();
        if (p) load();
        else open(saved);
      }),
  );
}
function screenFor(build) {
  paint(build, () => screenFor(build));
}
function home() {
  const viewed = visits();
  const reset = () => {
    page = 0;
    screenFor(home);
  };
  const filter = () =>
    modal(
      "筛选实验",
      fields(
        [
          ["dev", "检测设备", projects.map(dName)],
          ["alg", "算法", projects.map(aName)],
          ["ds", "数据集", projects.map((p) => datasetTitle(p.dataset))],
          ["state", "当前动态", projects.map(phase)],
        ]
          .map(([k, t, all]) => field(t, sel(k, [["", "全部"], ...unique(all)], filters[k])))
          .join(""),
      ),
      sec("清空筛选", () => {
        filters = {};
        reset();
      }) +
        pri("应用筛选", () => {
          filters = Object.fromEntries(["dev", "alg", "ds", "state"].map((k) => [k, val(k)]));
          reset();
        }),
    );
  const data = projects.filter(
    (p) =>
      (mode === "all" || mode === (p.dataset ? "offline" : "online")) &&
      [p.name, datasetTitle(p.dataset)].some((x) => x.toLowerCase().includes(query.toLowerCase())) &&
      Object.entries({ dev: dName(p), alg: aName(p), ds: datasetTitle(p.dataset), state: phase(p) }).every(
        ([k, t]) => !filters[k] || filters[k] === t,
      ),
  );
  const date = (p) => (order === "visit" ? viewed[p.id] : stats[p.id]?.created * 1000);
  data.sort((a, b) => (date(b) || 0) - (date(a) || 0));
  const opts =
    search(query, "搜索实验名称、数据集", (s) => {
      query = s;
      page = 0;
    }) +
    sec("筛选" + (Object.values(filters).some(Boolean) ? " · 已选" : ""), filter, "filter") +
    sel(
      "order",
      [
        ["visit", "最近访问"],
        ["created", "创建时间"],
      ],
      order,
      (x) => {
        order = x;
        reset();
      },
    );
  const top = between(
    tabs(
      [
        ["all", "全部实验 " + projects.length],
        ["offline", "离线实验"],
        ["online", "在线实验"],
      ],
      mode,
      (x) => {
        mode = x;
        reset();
      },
      "homeTabs",
    ),
    row(opts),
    "ol-toplist",
  );
  page = cap(page, 0, Math.max(0, Math.ceil(data.length / 8) - 1));
  const body = tbl(
    [
      "实验名称 / 数据集",
      "设备 / 算法",
      "检测轮次",
      "当前动态",
      "~" + (order === "visit" ? "最近访问" : "创建时间"),
      "",
    ],
    data.slice(page * 8, page * 8 + 8).map((p) => [
      nameCell(p.name, datasetTitle(p.dataset), () => open(p), null, null),
      tbox(esc(dName(p)), esc(aName(p))),
      p.dataset ? (stats[p.id]?.rounds ?? 0) + " 轮" : "—",
      badge(
        phase(p),
        p.active ? "blue" : p.last_phase === "completed" ? "green" : p.last_phase ? "orange" : "sub",
        "dot",
      ),
      date(p) ? relative(date(p)) : "—",
      ib("more", "管理 " + p.name, (el) =>
        pop(
          el,
          b("编辑实验", () => editor(p), "", "edit") +
            (p.deletable
              ? b(
                  "删除实验",
                  () =>
                    modal(
                      "删除实验",
                      note("将永久删除「" + esc(p.name) + "」及全部轮次和结果。此操作无法撤销。", "red"),
                      cancel() +
                        pri("确认删除", async () => {
                          await request("/api/projects/" + p.id, undefined, "DELETE");
                          if (last?.id === p.id) last = null;
                          load();
                        }),
                    ),
                  "warn",
                  "close",
                )
              : ""),
        ),
      ),
    ]),
    "ol-home",
    "暂无匹配的实验",
  );
  return (
    heading("实验控制台", "", ib("refresh", "刷新实验", load) + pri("新建实验", () => editor(), "plus")) +
    box(
      top +
        body +
        pager(data.length, page, 8, (i) => {
          page = i;
          screenFor(home);
        }),
    )
  );
}
async function ingest() {
  const inbox = await request("/api/datasets/inbox").catch(() => ({ directories: [] }));
  modal(
    "导入数据集",
    field("ZIP 文件 · 最大 4 GiB", '<input id="file" type="file" accept=".zip">') +
      field("或选择服务器暂存目录", sel("dir", [["", "未选择"], ...inbox.directories])) +
      note("平台校验元数据、通道和事件标注后保存为独立版本。"),
    cancel() +
      pri("导入", async (el) => {
        const f = $("#file").files[0],
          dir = val("dir");
        if (!!f === !!dir) throw Error("请选择一种导入方式");
        el.textContent = "正在校验…";
        try {
          await request(
            "/api/datasets" + (dir ? "?directory=" + encodeURIComponent(dir) : ""),
            undefined,
            "POST",
            { body: f, headers: { "X-Dataset-Action": "import" } },
          );
          load();
        } finally {
          el.textContent = "导入";
        }
      }),
  );
}
const label = (d) =>
  d.labels_complete === undefined ? "无标注" : d.labels_complete ? "完整标注" : "部分标注";
function sets() {
  return (
    heading("数据集管理", "", pri("导入数据集", ingest, "plus")) +
    box(
      tbl(
        ["数据集 / 版本", "通道", "采样点", "标注", "引用实验", "操作"],
        datasets.map((d) => [
          nameCell(d.name, d.version + " · " + span(full(d)), () => go("browse/" + d.id), "blue", "db"),
          d.channel_count,
          num(d.rows),
          badge(label(d), d.labels_complete ? "green" : "sub"),
          d.references,
          row(
            sec("探索数据", () => go("browse/" + d.id), "chart") +
              sec("新建实验", () => editor(null, d), "plus") +
              (!d.references
                ? ib("close", "删除数据集", () =>
                    modal(
                      "删除数据集",
                      note("永久删除 " + esc(datasetTitle(d)) + "？", "red"),
                      cancel() +
                        pri("确认删除", async () => {
                          await request("/api/datasets/" + d.id, undefined, "DELETE");
                          load();
                        }),
                    ),
                  )
                : ""),
          ),
        ]),
        "",
        "尚未导入数据集",
      ),
    )
  );
}
function register(device) {
  const keys = device
    ? [
        ["name", "算法名称"],
        ["algorithm", "算法标识"],
        ["version", "算法版本"],
      ]
    : [
        ["name", "设备名称"],
        ["endpoint", "设备标识"],
        ["url", "WebSocket 地址（含端口和路径）"],
      ];
  modal(
    device ? "注册算法 · " + device.name : "注册检测设备",
    keys.map(([id, t]) => field(t, txt(id))).join("") +
      note(device ? "算法归属于当前设备。配置在实验内管理。" : "注册后仍需服务端授权该地址。"),
    cancel() +
      pri("注册", async () => {
        await request(
          "/api/detector-devices" + (device ? "/" + encodeURIComponent(device.key) + "/algorithms" : ""),
          Object.fromEntries(keys.map(([id]) => [id, val(id)])),
        );
        load();
      }),
  );
}
async function checkOffline(a) {
  const c = await request("/api/detection-systems/" + a.id + "/offline-capabilities", {});
  modal(
    "离线能力 · " + esc(a.name),
    items(
      kv("离线批量", c.batch ? "支持" : "未声明完整能力") +
        kv("默认配置", c.defaults ? "支持" : "未声明") +
        kv("通道上限", num(c.max_channels)) +
        kv("单批采样点上限", num(c.max_batch)) +
        kv("数据类型", esc(c.data_types.join("、"))) +
        kv("设备计时", c.timing ? "支持" : "未声明"),
    ),
    cancel("关闭"),
  );
}
function registry() {
  return (
    heading(
      "检测管理",
      "",
      pri("注册检测设备", () => register(), "plus"),
    ) +
    (devices
      .map((d) =>
        box(
          between(
            row(
              tile("blue", "cpu") +
                "<h2>" +
                esc(d.name) +
                "</h2>" +
                badge(d.configured ? "已授权" : "待授权", d.configured ? "green" : "sub", "dot"),
            ),
            sec("注册算法", () => register(d), "plus"),
            "ol-titlebar",
          ) +
            tbl(
              ["检测算法", "标识", "版本", "离线能力", "操作"],
              d.algorithms.map((a) => [
                esc(a.name),
                esc(a.algorithm),
                esc(a.version),
                d.configured ? sec("核实能力", () => checkOffline(a)) : badge("待授权"),
                link("查看详情", () =>
                  modal(
                    "算法详情",
                    items(
                      kv("设备", esc(d.name)) +
                        kv("地址", esc(d.url)) +
                        kv("算法", esc(a.name)) +
                        kv("版本", esc(a.version)) +
                        kv("算法标识", esc(a.algorithm)),
                    ),
                    cancel("关闭"),
                  ),
                ),
              ]),
              "desk-dev",
              "尚未注册算法",
            ),
        ),
      )
      .join("") || panel("请先注册检测设备。"))
  );
}
function api() {
  return (
    heading(
      "接口中心",
      "",
      sec("交互式文档", () => window.open("/docs", "_blank", "noopener"), "link"),
    ) +
    box(
      tbl(
        ["资源", "方法", "路径"],
        [
          ["实验清单", "/api/projects"],
          ["数据集", "/api/datasets"],
          ["检测设备及算法", "/api/detection-systems"],
          ["数据探索", "/api/datasets/{key}/explore"],
          ["配置版本", "/api/projects/{pid}/configs"],
          ["检测轮次", "/projects/{pid}/api/offline/runs"],
          ["波形切片", "/projects/{pid}/api/offline/wave", "POST"],
          ["轮次评价", "/projects/{pid}/api/offline/runs/{rid}/review"],
        ].map(([t, url, m]) => [t, badge(m || "GET", "blue"), "<code>" + url + "</code>"]),
      ),
    )
  );
}

const saved = new Map();
async function load() {
  const token = ++sequence;
  clearTimeout(timer);
  close();
  const [area, id, rid] = location.hash.slice(1).split("/");
  const work = ["analysis", "versions", "records", "optimize"].includes(area);
  current = null;
  paint(() => panel("正在读取实验数据…"));
  try {
    const [ps, ds, dev, totals] = await Promise.all(
      ["/api/projects", "/api/datasets", "/api/detection-systems", "/api/desk/summary"].map((p) =>
        request(p),
      ),
    );
    if (token !== sequence) return;
    projects = ps.projects;
    datasets = ds.datasets;
    devices = dev.devices;
    stats = totals;
    if (last) last = projects.find((p) => p.id === last.id);
    navigation(
      area || "home",
      work,
      projects.some((p) => p.active),
    );
    if (!work && area !== "browse") {
      screenFor(["sets", "devices", "api"].includes(area) ? { sets, devices: registry, api }[area] : home);
      return;
    }
    const p = work ? projects.find((p) => p.id === id && p.dataset) : null;
    if ((work && !p) || (!work && !datasets.some((d) => d.id === id))) throw Error("找不到实验或数据集");
    current = p;
    if (p) {
      last = p;
      remember(p);
    }
    const [data, history] = await Promise.all(
      p
        ? [request(offline(p)), request(offline(p) + "/runs")]
        : [request("/api/datasets/" + id + "/explore"), { runs: [] }, { versions: [] }],
    );
    if (token !== sequence) return;
    const { runs, initialization: init } = history;
    const alive = () => token === sequence;
    const key = (work ? "p" : "d") + id;
    const memory = saved.get(key) || {};
    saved.set(key, memory);
    const completed = runs.filter((x) => x.state === "completed");
    const run =
      rid === "raw" || (!rid && memory.raw && memory.latest === completed[0]?.id)
        ? null
        : completed.find((r) => r.id === (rid || memory.rid)) || completed[0];
    const round = (r) => runs.length - runs.indexOf(r);
    const op = p && operations({ p, devices, run, runs, data, round, show, load, alive });
    const place = run
      ? [run.device_name || run.device || "历史设备", run.algorithm_name || run.detector, run.config_version]
          .filter(Boolean)
          .join(" · ")
      : "标准评估 v1";
    const head = (buttons = "") =>
      heading(
        p ? b(esc(p.name) + icon("down"), chooseLab, "desk-title") : esc(datasetTitle(data.dataset)),
        badge(p ? "离线实验" : "独立探索", "blue") +
          (p
            ? meta("db", esc(datasetTitle(p.dataset))) + meta("chip", esc(place))
            : meta("bars", data.channels.length + " 个通道")) +
          (p ? link("实验设置", () => editor(p), "settings") : ""),
        buttons,
      );
    const active = [init, ...runs].find((r) => r?.state === "running");
    if (["records", "versions", "optimize"].includes(area)) {
      const render =
        area === "records" ? op.records : await (area === "versions" ? op.versions() : op.optimize());
      if (!alive()) return;
      screenFor(
        () =>
          head(
            sec("刷新", load, "refresh") + pri("新建检测", () => op.start(memory.view), "flask", !!active),
          ) + render(),
      );
      if (active)
        timer = setTimeout(() => {
          if (alive() && !$("#orb-overlay").children.length) load();
          else if (alive()) timer = setTimeout(loadIfFree, 1800);
        }, 2500);
      function loadIfFree() {
        if (alive()) {
          if (!$("#orb-overlay").children.length) load();
          else timer = setTimeout(loadIfFree, 1800);
        }
      }
      return;
    }
    const top = () => {
      if (!p)
        return head(
          sec("返回数据集管理", () => go("sets"), "back") +
            pri("新建实验", () => editor(null, data.dataset), "plus"),
        );
      const picker = completed.length
        ? sel(
            "round",
            [
              ["raw", "仅原始数据"],
              ...completed.map((r) => [r.id, "第 " + round(r) + " 轮 · " + (r.config_version || r.detector)]),
            ],
            run?.id || "raw",
            (x) => show(p, "analysis", x),
          )
        : "";
      return head(
        picker +
          (active
            ? pri("查看任务", () => show(p, "records"), "task")
            : pri("新建检测", () => op.start(memory.view), "flask")),
      );
    };
    if (run?.evaluation_state === "failed") {
      paint(
        () =>
          top() +
          panel(
            note(esc(run.evaluation_error), "red") +
              sec("单独重试评估", async () => {
                await request(offline(p) + "/runs/" + run.id + "/evaluate", {});
                load();
              }),
          ),
      );
      return;
    }
    if (run) paint(() => head() + panel("正在读取正式评估…"));
    const review = run ? await request(offline(p) + "/runs/" + run.id + "/review") : null;
    if (!alive()) return;
    memory.raw = !run;
    memory.rid = run?.id;
    memory.latest = completed[0]?.id;
    workbench({ top, p, data, run, review, round, alive, memory });
  } catch (error) {
    if (token === sequence)
      paint(() =>
        panel(
          note(esc(error.message), "red") +
            row(sec("返回实验控制台", () => go(), "back") + pri("重新加载", load, "restore")),
        ),
      );
  }
}
window.addEventListener("hashchange", () => {
  window.scrollTo(0, 0);
  load();
});
window.addEventListener("pageshow", (e) => {
  if (e.persisted) load();
});
load();
