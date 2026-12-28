import {
  $,
  box,
  panel,
  heading2,
  field,
  sel,
  row,
  tbl,
  esc,
  badge,
  sec,
  pri,
  modal,
  cancel,
  note,
  val,
  notify,
  items,
  kv,
} from "./ui.js";
import { request, stamp } from "./data.js";

export async function optimization({ runs, base, round, config, start, viewFor, load, run }) {
  const supported = runs.filter(
    (r) => r.feedback_profile === "monitor-smed-v1" && r.evaluation_state === "completed",
  );
  if (!supported.length)
    return () =>
      panel(note("智能优化仅适用于已完成正式评估的 Monitor 离线轮次。其他算法可以在配置管理中人工调参。"));
  const history = await request(base + "/feedback");
  const active = supported.includes(run) ? run : supported[0];
  const url = (r, n, goal) =>
    base + "/runs/" + r.id + "/optimization?" + new URLSearchParams({ channel: n, goal });
  const totals = (m) => "漏报 " + m.miss + " · 误报 " + m.false;
  function detail(entry) {
    const x = entry.payload,
      r = supported.find((r) => r.id === entry.run);
    modal(
      "优化分析 · " + entry.channel,
      items(
        kv("基线", totals(x.baseline)) +
          kv("候选回放", totals(x.replay)) +
          kv("证据轮次", x.evidence_runs.length) +
          kv("建议", esc(x.decision)),
      ) +
        tbl(
          ["分析分工", "结论"],
          x.steps.map((s) => [
            esc(s.role),
            esc(s.summary) +
              (s.rule
                ? "<br>阈值 " +
                  esc(s.rule.threshold) +
                  " · 连续 " +
                  esc(s.rule.consecutive) +
                  " 点 · " +
                  totals(s.replay)
                : ""),
          ]),
        ) +
        note("历史评分回放只用于初筛。另存后仍需确认目标设备、通道和时间再开始复验。"),
      cancel("关闭") +
        (x.candidate && r
          ? pri("另存候选并准备复验", async () => {
              const v = await request(config, {
                parent: r.config_id,
                system_id: r.system_id,
                feedback_id: entry.id,
                note: "智能优化 · " + entry.channel,
              });
              start({ ...viewFor(r), focus: [entry.channel] }, r.system_id, v.id, r.id);
            })
          : ""),
      true,
    );
  }
  function manual(r, n) {
    modal(
      "手动启动智能优化",
      note("仅将匿名统计发送给 DeepSeek。自动诊断不调用模型，候选配置不会自动下发。") +
        field(
          "基线轮次",
          sel(
            "baseline",
            supported.map((x) => [x.id, "第 " + round(x) + " 轮 · " + x.device + " · " + x.config_version]),
            r.id,
            () => channels(),
          ),
        ) +
        '<div id="opt-channels"></div>' +
        field(
          "优化目标",
          sel("goal", [
            ["balanced", "兼顾漏报和误报"],
            ["miss", "优先减少漏报"],
            ["false", "优先减少误报"],
          ]),
        ) +
        '<div id="opt-state"></div>',
      cancel("关闭") +
        pri("开始分析", async (el) => {
          const target = supported.find((x) => x.id === val("baseline")),
            goal = val("goal");
          const selected = Array.from(document.querySelectorAll('[name="opt"]:checked')).map((e) => e.value);
          if (!selected.length) throw Error("请选择一个或多个通道");
          const state = $("#opt-state");
          for (const name of selected) {
            if (!state.isConnected) return;
            state.textContent = "正在分析 " + name;
            const path = url(target, name, goal);
            let job = await request(path, {}, "POST", {
              headers: { "Content-Type": "application/json", "X-Feedback-Action": "deepseek" },
            });
            while (job.status === "running" && state.isConnected) {
              await new Promise((resolve) => setTimeout(resolve, 1800));
              job = await request(path);
            }
            if (job.status === "error") throw Error(name + " · " + job.message);
            if (job.status === "idle") throw Error("任务已中断，请检查历史记录");
          }
          if (state.isConnected) {
            notify("分析完成");
            load();
          }
        }),
    );
    function channels() {
      const target = supported.find((x) => x.id === val("baseline"));
      $("#opt-channels").innerHTML = field(
        "逐通道分析",
        '<div class="desk-checklist">' +
          target.channels
            .map(
              (c) =>
                `<label class="ol-pick"><input name="opt" type="checkbox" value="${esc(c)}" ${c === n ? "checked" : ""}>${esc(c)}</label>`,
            )
            .join("") +
          "</div>",
      );
    }
    channels();
  }
  return () => {
    const diag = history.items.filter(
      (h) => h.payload.kind === "diagnosis" && supported.some((r) => r.id === h.run),
    );
    const suggestions = history.items.filter((h) => h.payload.kind === "optimization");
    return (
      box(
        heading2(
          "优化建议",
          sec("刷新", load, "refresh") + pri("手动优化", () => manual(active, active.channels[0]), "bolt"),
        ) +
          tbl(
            ["基线轮次", "通道", "正式评价", "证据", "操作"],
            diag.map((h) => {
              const x = h.payload,
                r = supported.find((r) => r.id === h.run);
              return [
                "第 " + round(r) + " 轮 · " + esc(r.device) + " · " + esc(r.config_version),
                esc(h.channel),
                totals(x.metrics),
                x.needs.length ? esc(x.needs.join(" · ")) : badge("可回放", "green"),
                sec("设置目标", () => manual(r, h.channel)),
              ];
            }),
            "",
            "等待反馈服务自动诊断，可稍后刷新。",
          ),
      ) +
      box(
        heading2("历史分析与回放") +
          tbl(
            ["时间", "通道", "基线", "候选回放", "结论", "操作"],
            suggestions.map((h) => [
              stamp(h.created),
              esc(h.channel),
              totals(h.payload.baseline),
              totals(h.payload.replay),
              esc(h.payload.decision),
              sec("查看分析", () => detail(h)),
            ]),
            "",
            "暂无手动分析记录",
          ),
      )
    );
  };
}
