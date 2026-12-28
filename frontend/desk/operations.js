import {
  $,
  close,
  notify,
  $$,
  esc,
  pri,
  sec,
  link,
  ib,
  row,
  between,
  box,
  panel,
  heading2,
  badge,
  note,
  kv,
  items,
  field,
  fields,
  tbox,
  txt,
  val,
  sel,
  tbl,
  modal,
  cancel,
} from "./ui.js";
import {
  request,
  phases,
  offline,
  num,
  full,
  rangeBody,
  readRange,
  runRange,
  span,
  time,
  stamp,
} from "./data.js";
export function rangeFields([a, z]) {
  return fields(
    field("开始时间 UTC", txt("start", time(a))) + field("结束时间 UTC（含）", txt("end", time(z - 1n))),
  );
}
export function operations({ p, devices, run, runs, data, round, show, load, alive }) {
  const all = data.channels.map((c) => c.channel_id),
    extent = full(data.dataset);
  const base = offline(p),
    config = base + "/versions";
  const targets = devices.flatMap((d) =>
    d.algorithms.map((a) => [a.id, d.name + " · " + a.name + " " + a.version]),
  );
  const sid = run?.system_id || p.detector.system_id || targets[0]?.[0];
  const label = (id) => targets.find((t) => t[0] === id)?.[1] || "历史部署";
  const list = (id) => request(config + "?system_id=" + encodeURIComponent(id));
  const lookup = (id) => request(config + "/" + id);
  const selectedNames = () => $$('[name="channel"]:checked').map((el) => el.value);
  function start(view, system = sid || "local", selected = null, source = null) {
    const scope = view?.range || extent,
      channels = view?.focus?.length ? view.focus : system === run?.system_id ? run.channels : all;
    const sourceLabels = {
      default: "设备默认",
      feedback: "智能优化",
      migration: "迁移",
      manual: "人工",
      initial: "历史校准",
      external: "导入",
    };
    async function choose(id) {
      const slot = $("#choice");
      slot.innerHTML = id === "local" ? note("本地验证使用 startup-mad，前 20 点校准。") : "正在读取配置…";
      update();
      if (id === "local") return;
      const { versions } = await list(id);
      if (!slot.isConnected || val("deployment") !== id) return;
      slot.innerHTML =
        field(
          "本轮配置",
          sel(
            "version",
            [
              ["default", "获取所选通道的设备默认配置"],
              ...versions.map((v) => [
                v.id,
                v.version + " · " + (v.note || sourceLabels[v.source] || v.source),
              ]),
            ],
            selected || (id === run?.system_id ? run.config_id : "default"),
          ),
        ) + note("默认配置由设备提供，不使用故障标注。检测后可在配置管理中修改参数。");
    }
    const form =
      field(
        "检测设备 / 算法",
        sel("deployment", [...targets, ["local", "本地验证 · startup-mad"]], system, choose),
      ) +
      '<div id="choice"></div>' +
      between(
        "<b>检测范围</b>",
        row(
          link("当前浏览范围", () => setScope(scope, channels)) +
            link("完整数据集", () => setScope(extent, all)),
        ),
      ) +
      rangeFields(scope) +
      between(
        '<strong id="checked"></strong>',
        row(link("全部", () => select(all)) + link("清空", () => select([]))),
      ) +
      '<input id="find-channel" type="search" placeholder="搜索通道">' +
      '<div class="desk-checklist">' +
      all
        .map(
          (n) =>
            `<label class="ol-pick"><input type="checkbox" name="channel" value="${esc(n)}" ${channels.includes(n) ? "checked" : ""}>${esc(n)}</label>`,
        )
        .join("") +
      '</div><div id="estimate"></div>';
    function update() {
      $("#checked").textContent =
        "已选 " + $$('[name="channel"]:checked').length + " / " + all.length + " 个通道";
      $("#estimate").textContent = "";
    }
    function select(ns) {
      for (const el of $$('[name="channel"]')) el.checked = ns.includes(el.value);
      update();
    }
    function setScope([a, z], ns) {
      $("#orb-start").value = time(a);
      $("#orb-end").value = time(z - 1n);
      select(ns);
    }
    function payload() {
      const names = $$('[name="channel"]:checked').map((el) => el.value);
      if (!names.length) throw Error("请至少选择一个检测通道");
      const body = rangeBody(readRange(val("start"), val("end"), extent), names);
      body.system_id = val("deployment");
      if (body.system_id !== "local") {
        if (!val("version")) throw Error("请等配置加载完成");
        if (val("version") !== "default") body.config_id = val("version");
      }
      if (source) body.source_run = source;
      return body;
    }
    async function estimate() {
      const el = $("#estimate"),
        body = payload();
      el.textContent = "统计中…";
      try {
        const result = await request(base + "/estimate", body);
        if (el.isConnected && JSON.stringify(payload()) === JSON.stringify(body))
          el.textContent =
            num(result.rows) +
            " 个采样点 · " +
            result.anomalies +
            " 个相交异常 · " +
            Object.values(result.counts).filter((n) => n === 0).length +
            " 个空通道";
      } catch (e) {
        el.textContent = "";
        throw e;
      }
    }
    modal(
      source ? "新建复验" : "新建检测",
      form,
      cancel() +
        sec("估算数据量", estimate, "bars") +
        pri(
          "开始检测",
          async () => {
            const body = payload();
            if (body.system_id !== "local" && !body.config_id) {
              const version = await request(config, { system_id: body.system_id, channels: body.channels });
              if (!alive() || !$("#choice") || JSON.stringify(payload()) !== JSON.stringify(body)) return;
              body.config_id = version.id;
            }
            await request(base + "/runs", body);
            if (alive()) show(p, "records");
          },
          "flask",
          p.active,
        ),
      true,
    );
    choose(val("deployment")).catch((e) => notify(e.message));
    $("#find-channel").oninput = (e) => {
      for (const el of $$('[name="channel"]'))
        el.parentNode.hidden = !el.value.toLowerCase().includes(e.target.value.toLowerCase());
    };
    $(".ol-form").onchange = update;
  }
  const jsonBox = (value) =>
    '<pre style="max-height:320px;overflow:auto;white-space:pre-wrap">' +
    esc(JSON.stringify(value, null, 2)) +
    "</pre>";
  async function edit(v) {
    const item = v,
      doc = JSON.parse(item.content),
      params = item.parameters;
    function assign(obj, path, x) {
      const keys = path
        .slice(1)
        .split("/")
        .map((k) => k.replaceAll("~1", "/").replaceAll("~0", "~"));
      const last = keys.pop();
      for (const k of keys) {
        if (!Object.hasOwn(obj, k)) throw Error("配置路径失效");
        obj = obj[k];
      }
      if (!Object.hasOwn(obj, last)) throw Error("配置路径失效");
      if (x !== undefined) obj[last] = x;
      return obj[last];
    }
    const save = async () => {
      params.forEach((a, i) => {
        let x = val("arg" + i);
        if (String(assign(doc, a.path)) === x) return;
        if (["integer", "number"].includes(a.type)) {
          if (
            !x ||
            !Number.isFinite(+x) ||
            (a.type === "integer" && !Number.isInteger(+x)) ||
            +x < a.min ||
            +x > a.max
          )
            throw Error(a.name + " 超出允许范围");
          x = Number(x);
        } else if (a.type === "boolean") x = x === "true";
        assign(doc, a.path, x);
      });
      await request(config, {
        parent: v.id,
        system_id: v.system_id,
        note: val("note"),
        content: JSON.stringify(doc),
      });
      load();
    };
    modal(
      item.version + " · " + label(item.system_id),
      (params.length
        ? fields(
            params
              .map((a, i) => {
                const x = assign(doc, a.path);
                return field(
                  esc(a.name || a.path),
                  a.enum || a.type === "boolean"
                    ? sel("arg" + i, a.enum || ["true", "false"], x)
                    : txt(
                        "arg" + i,
                        x,
                        "",
                        ["number", "integer"].includes(a.type) ? 'type="number" step="any"' : "",
                      ),
                );
              })
              .join(""),
          ) + field("改动说明", txt("note"))
        : note("此版本没有提供可调参数。")) +
        (item.parent ? note("来源版本 · " + esc(v.parentName || item.parent)) : "") +
        "<details><summary>配置原文与摘要</summary>" +
        jsonBox(doc) +
        esc(item.sha256) +
        "</details>",
      cancel() + (params.length ? pri("校验并另存为新版本", save) : ""),
      true,
    );
  }
  const viewFor = (r) => (r ? { range: runRange(r), focus: r.channels } : null);
  async function versions() {
    const groups = await Promise.all(
      targets.map(async ([id, title]) => ({ id, title, ...(await list(id)) })),
    );
    const names = new Map(groups.flatMap((g) => g.versions.map((v) => [v.id, g.title + " " + v.version])));
    function migrate(v) {
      modal(
        "迁移配置",
        field(
          "目标设备与算法",
          sel(
            "destination",
            targets.filter((t) => t[0] !== v.system_id),
          ),
        ) + note("经目标设备校验后另存，验证结论不随配置迁移。"),
        cancel() +
          pri("校验并保存", async () => {
            await request(config, {
              parent: v.id,
              system_id: val("destination"),
              note: "迁移自 " + names.get(v.id),
            });
            load();
          }),
      );
    }
    function create(id, upload) {
      modal(
        upload ? "导入配置" : "获取默认配置",
        upload
          ? '<input type="file" accept=".json" id="upload">'
          : '<div class="desk-checklist">' +
              all
                .map(
                  (n) =>
                    `<label class="ol-pick"><input type="checkbox" name="channel" value="${esc(n)}" checked>${esc(n)}</label>`,
                )
                .join("") +
              "</div>",
        cancel() +
          pri("校验并保存", async () => {
            const body = { system_id: id };
            if (upload) {
              const file = $("#upload").files[0];
              if (!file || file.size > 262144) throw Error("请选择 256 KiB 以内的 JSON 文件");
              body.content = await file.text();
            } else {
              body.channels = selectedNames();
              if (!body.channels.length) throw Error("请选择通道");
            }
            await request(config, body);
            load();
          }),
      );
    }
    return () =>
      groups
        .map((g) =>
          box(
            heading2(
              esc(g.title),
              sec("获取默认配置", () => create(g.id, false)) + sec("导入配置", () => create(g.id, true)),
            ) +
              tbl(
                ["版本", "来源", "说明", "操作"],
                g.versions.map((v) => {
                  const last = runs.find((r) => r.state === "completed" && r.config_id === v.id);
                  return [
                    badge(esc(v.version), "blue") +
                      (g.recommended === v.id ? badge("推荐", "green", "star") : ""),
                    esc(
                      {
                        default: "设备默认",
                        feedback: "智能优化",
                        migration: "迁移",
                        manual: "人工",
                        initial: "历史校准",
                        external: "导入",
                      }[v.source] || v.source,
                    ),
                    tbox(esc(v.note || "—"), stamp(v.created)),
                    row(
                      link("查看与调参", async () => {
                        const info = await lookup(v.id);
                        return edit({ ...info, parentName: names.get(info.parent) });
                      }) +
                        (groups.length > 1 ? link("迁移", () => migrate({ ...v, system_id: g.id })) : "") +
                        (last
                          ? link("设为推荐", async () => {
                              await request(config + "/" + v.id + "/recommend", {});
                              load();
                            })
                          : "") +
                        sec("新建检测", () => start(viewFor(last), g.id, v.id, last?.id)),
                    ),
                  ];
                }),
                "",
                "可获取设备默认配置，或导入已有 JSON。",
              ),
          ),
        )
        .join("") || panel("请先在检测管理登记设备和算法。");
  }
  function compare(current) {
    const others = runs.filter((r) => r.state === "completed" && r.id !== current.id);
    modal(
      "轮次对比",
      field(
        "对照基线",
        sel(
          "baseline",
          others.map((r) => [r.id, "第 " + round(r) + " 轮 · " + r.detector]),
          current.source_run,
        ),
      ) + note("仅统计两轮共同有效的通道和采样点，两轮原始评价保留。"),
      cancel() +
        pri("查看对比", async () => {
          const prior = others.find((r) => r.id === val("baseline"));
          const { results } = await request(base + "/runs/" + prior.id + "/compare/" + current.id);
          const rows = results.map((r, i) => {
            const x = [prior, current][i],
              m = r.metrics;
            return [
              "第 " + round(x) + " 轮",
              esc([x.device, x.detector, x.config_version].filter(Boolean).join(" · ")),
              m.hit,
              m.miss,
              m.false,
              num(r.excluded),
            ];
          });
          const channels = Object.keys(results[0].channels).map((n) => {
            const [a, b] = results.map((r) => r.channels[n]);
            const changed = Object.keys(a.events)
              .filter((k) => a.events[k] !== b.events[k])
              .map(
                (k) =>
                  esc(k) +
                  " " +
                  (a.events[k] === "hit" ? "命中" : "漏报") +
                  " → " +
                  (b.events[k] === "hit" ? "命中" : "漏报"),
              );
            const newFP = b.false.filter(
              (s) => !a.false.some((t) => BigInt(s[0]) <= BigInt(t[1]) && BigInt(s[1]) >= BigInt(t[0])),
            );
            return [
              esc(n),
              num(a.samples),
              a.metrics.miss + " → " + b.metrics.miss,
              a.metrics.false + " → " + b.metrics.false,
              [...changed, ...newFP.slice(0, 10).map((s) => "新增误报 " + time(s[0]))].join("<br>") || "—",
            ];
          });
          let diff = "";
          if (prior.config_id && current.config_id) {
            const pair = await Promise.all([prior, current].map((x) => lookup(x.config_id)));
            diff =
              "<details><summary>基线与复验配置</summary>" +
              pair.map((v) => jsonBox(JSON.parse(v.content))).join("") +
              "</details>";
          }
          modal(
            "共同有效范围对比",
            tbl(["轮次", "部署", "命中", "漏报", "误报", "未纳入对比的有效点"], rows) +
              tbl(["通道", "共同点数", "漏报", "误报", "变化明细"], channels) +
              diff +
              note("仅代表共同有效范围。不同设备或算法的差异不能直接归因于调参。"),
            cancel("关闭"),
            true,
          );
        }),
    );
  }
  const cancelJob = (r) =>
    sec("取消任务", () =>
      modal(
        "取消任务",
        "确认停止当前任务？",
        cancel("继续运行") +
          pri("停止", async () => {
            await request(base + "/runs/" + r.id + "/cancel", {});
            load();
          }),
      ),
    );
  function records() {
    return box(
      heading2(
        "检测轮次",
        link("配置管理", () => show(p, "versions"), "settings"),
      ) +
        tbl(
          ["轮次 / 时间", "算法 / 配置", "范围 UTC", "状态", "操作"],
          runs.map((r) => [
            tbox("第 " + round(r) + " 轮", stamp(r.created)),
            tbox(
              esc([r.device_name || r.device, r.detector].filter(Boolean).join(" · ")),
              esc(r.config_version || "本地校准"),
            ),
            tbox(r.channels.length + " 个通道", span(runRange(r))),
            badge(
              esc(phases[r.state] || r.state),
              r.state === "completed" ? "green" : r.state === "running" ? "blue" : "orange",
            ) +
              (r.evaluation_state
                ? "<br>" +
                  esc({ failed: "评估失败", running: "评估中", completed: "已评估" }[r.evaluation_state])
                : "") +
              (r.state === "running"
                ? "<br>" + esc(r.stage || "处理中") + " " + num(r.processed) + " / " + num(r.total)
                : ""),
            row(
              link("详情", () =>
                modal(
                  "第 " + round(r) + " 轮",
                  items(
                    kv("检测时间 UTC", span(runRange(r))) +
                      kv("通道", esc(r.channels.join("、"))) +
                      kv("处理采样点", num(r.processed)) +
                      kv("输入数据量（字节）", num(r.input_bytes)) +
                      kv("前置点数", num(Object.values(r.preheat || {}).reduce((x, y) => x + y, 0))) +
                      kv("初始化 / 计算（毫秒）", num(r.init_ms) + " / " + num(r.compute_ms)) +
                      kv("吞吐量（点/秒）", num(r.samples_per_second)) +
                      kv("实时倍率", num(r.realtime_factor)) +
                      (r.resources?.peak_memory_bytes != null
                        ? kv("峰值内存（字节）", num(r.resources.peak_memory_bytes))
                        : "") +
                      (r.resources?.cpu_percent != null ? kv("CPU（%）", num(r.resources.cpu_percent)) : "") +
                      (r.resources?.power_w != null ? kv("功耗（W）", num(r.resources.power_w)) : "") +
                      kv("配置摘要", esc(r.config_sha256 || "—")) +
                      kv("评价", esc(r.evaluation_error || r.evaluator?.id || "历史记录")) +
                      kv("运行耗时", r.elapsed == null ? "—" : Number(r.elapsed).toFixed(2) + " 秒"),
                  ) + (r.error ? note(esc(r.error), "red") : ""),
                  cancel("关闭"),
                ),
              ) +
                (r.state === "completed" && runs.filter((x) => x.state === "completed").length > 1
                  ? link("对比", () => compare(r))
                  : "") +
                (r.state === "completed"
                  ? link("复验", () => start(viewFor(r), r.system_id || "local", r.config_id, r.id))
                  : "") +
                (r.state === "completed"
                  ? sec("查看结果", () => show(p, "analysis", r.id), "chart")
                  : r.state === "running"
                    ? cancelJob(r)
                    : ""),
            ),
          ]),
          "",
          "还没有检测任务。",
        ),
    );
  }
  async function optimize() {
    const { optimization } = await import("./optimization.js");
    return optimization({ runs, base, round, config, start, viewFor, load, run });
  }
  return { start, versions, records, optimize };
}
