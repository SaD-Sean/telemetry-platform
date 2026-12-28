import {
  $,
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
  configs,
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
export function operations({ p, cfg, init, runs, data, round, show, load, alive }) {
  const all = data.channels.map((c) => c.channel_id);
  const extent = full(data.dataset);
  const base = offline(p),
    config = configs(p);
  function start(view, calibrate = false, selected) {
    const remote = !!cfg.system;
    const active = cfg.versions.find((v) => v.id === (selected || cfg.active)) || cfg.versions[0];
    const scope = view?.range || extent,
      channels = view?.focus?.length ? view.focus : all;
    const pick = !remote
      ? note("本地验证使用 startup-mad，每个通道前 20 个采样点用于校准。")
      : calibrate
        ? field("每通道校准样本上限", txt("limit", "10000", "", "type=number min=1 max=100000")) +
          note("设备按时间顺序读取样本并生成新配置。正式检测会跳过已用于校准的样本。")
        : field(
            "本轮配置",
            sel(
              "version",
              cfg.versions.map((v) => [v.id, v.version + " · " + (v.note || v.source)]),
              active?.id,
            ),
          ) +
          row(
            sec("自动初始化", () => start(view, true), "bolt") + sec("导入配置", () => importConfig(), "file"),
          );
    const form =
      items(
        kv(
          "检测设备 / 算法",
          esc(remote ? cfg.system.device + " · " + cfg.system.name : "本地验证 · startup-mad"),
        ),
      ) +
      pick +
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
      if (calibrate) {
        body.system_id = cfg.system.id;
        body.sample_limit = Number(val("limit"));
        if (!Number.isInteger(body.sample_limit) || body.sample_limit < 1 || body.sample_limit > 100000)
          throw Error("样本上限应为 1 到 100000 的整数");
      } else if (remote) {
        if (!val("version")) throw Error("请先初始化或导入配置");
        body.config_id = val("version");
      }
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
      calibrate ? "配置初始化" : "新建检测",
      form,
      cancel() +
        (calibrate ? "" : sec("估算数据量", estimate, "bars")) +
        pri(
          calibrate ? "开始初始化" : "开始检测",
          async () => {
            const body = payload();
            if (body.config_id) await request(base + "/estimate", body);
            await request(base + (calibrate ? "/initialize" : "/runs"), body);
            if (alive()) show(p, "records");
          },
          "flask",
          remote && !calibrate && !active,
        ),
      true,
    );
    update();
    $("#find-channel").oninput = (e) => {
      for (const el of $$('[name="channel"]'))
        el.parentNode.hidden = !el.value.toLowerCase().includes(e.target.value.toLowerCase());
    };
    $(".ol-form").onchange = update;
  }
  async function configDetail(v) {
    const item = await request(config + "/" + v.id);
    if (!alive()) return;
    modal(
      "配置 " + v.version,
      items(kv("格式", esc(item.format)) + kv("备注", esc(item.note))) + "<pre>" + esc(item.content) + "</pre>",
      cancel("关闭") +
        sec("另存为新版本", () => importConfig(item), "edit") +
        pri("用此版本检测", () => start(null, false, item.id), "flask"),
      true,
    );
  }
  function importConfig(item = {}) {
    modal(
      "保存配置版本",
      fields(
        field("版本名称", txt("version", "", "如 V2")) + field("配置格式", sel("format", ["json"], "json")),
      ) +
        field("从文件读取", '<input id="upload" type="file" accept=".json">') +
        field("配置内容", '<textarea rows="10" id="content">' + esc(item.content) + "</textarea>") +
        field("备注", txt("note")),
      cancel() +
        pri("保存新版本", async () => {
          const content = $("#content").value;
          const parsed = JSON.parse(content);
          if (
            !parsed?.channels ||
            !Object.keys(parsed.channels).length ||
            parsed.config_version !== val("version")
          )
            throw Error("离线配置须包含 channels，且 config_version 必须与版本名称一致。");
          await request(config, {
            version: val("version"),
            format: val("format"),
            note: val("note"),
            source: item.content ? "manual" : "external",
            content,
            system_id: cfg.system.id,
          });
          if (alive()) show(p, "versions");
        }),
      true,
    );
    $("#upload").onchange = async (e) => {
      const f = e.target.files[0];
      if (!f) return;
      const value = await f.text();
      $("#content").value = value;
      try {
        $("#orb-version").value = JSON.parse(value).config_version || "";
      } catch {}
    };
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
  function initialization() {
    if (!init) return "";
    const entries = Object.entries(init.reports || {});
    return box(
      between(
        row(
          "<b>最近初始化</b>" +
            badge(esc(init.config_version), "blue") +
            esc(phases[init.state]) +
            " · " +
            esc(init.error || (init.state === "running" ? init.stage : stamp(init.created)) || ""),
        ),
        init.state === "running" ? cancelJob(init) : "",
        "ol-titlebar",
      ) +
        (entries.length
          ? '<details class="ol-pad"><summary>校准结果 · ' +
            entries.filter(([, r]) => r.status === "ready").length +
            " / " +
            entries.length +
            " 个通道就绪</summary>" +
            tbl(
              ["通道", "状态", "说明"],
              entries.map(([n, r]) => [esc(n), esc(r.status), esc(r.warnings?.join(" · ") || "—")]),
            ) +
            "</details>"
          : ""),
    );
  }
  function versions() {
    if (!cfg.system)
      return panel(
        heading2("配置管理") +
          note("本地验证检测器在每轮开始时自动校准。要管理设备配置，请在实验设置中选择已注册的检测算法。"),
      );
    return (
      initialization() +
      box(
        heading2(
          "配置版本",
          sec("导入配置", () => importConfig(), "file") +
            pri("自动初始化", () => start(null, true), "bolt", p.active),
        ) +
          tbl(
            ["版本", "来源", "创建时间", "备注", "操作"],
            cfg.versions.map((v) => [
              badge(esc(v.version), "blue") + (v.id === cfg.active ? "　当前" : ""),
              { initial: "自动初始化", manual: "手动", external: "导入" }[v.source] || esc(v.source),
              stamp(v.created),
              esc(v.note || "—"),
              row(
                link("查看配置", () => configDetail(v)) +
                  (v.id === cfg.active
                    ? ""
                    : sec("设为默认", async () => {
                        await request(config + "/" + v.id + "/active", undefined, "PUT");
                        load();
                      })) +
                  sec("检测", () => start(null, false, v.id), "flask", p.active),
              ),
            ]),
            "",
            "还没有配置，可先使用自动初始化。",
          ),
      )
    );
  }
  function records() {
    return (
      initialization() +
      box(
        heading2(
          "检测轮次",
          link("配置管理", () => show(p, "versions"), "settings"),
        ) +
          tbl(
            ["轮次 / 时间", "算法 / 配置", "范围 UTC", "状态", "操作"],
            runs.map((r) => [
              tbox("第 " + round(r) + " 轮", stamp(r.created)),
              tbox(esc(r.detector), esc(r.config_version || "本地校准")),
              tbox(r.channels.length + " 个通道", span(runRange(r))),
              badge(
                esc(phases[r.state] || r.state),
                r.state === "completed" ? "green" : r.state === "running" ? "blue" : "orange",
              ) +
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
                        kv("运行耗时", r.elapsed == null ? "—" : Number(r.elapsed).toFixed(2) + " 秒"),
                    ) + (r.error ? note(esc(r.error), "red") : ""),
                    cancel("关闭"),
                  ),
                ) +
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
      )
    );
  }
  return { start, versions, records };
}
