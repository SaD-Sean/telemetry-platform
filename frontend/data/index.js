const endpoints = [
  ["/api/devices", "设备目录", "设备、通道、单位和可用故障类型。"],
  ["/api/agent", "仿真状态", "当前运行进度和最新检测结果。"],
  ["/api/runs", "实验轮次", "包含联调任务和独立设备会话，按创建时间倒序。"],
  ["/api/trials", "最近 50 轮联调", "包括检测算法和执行状态。"],
  ["/api/evaluations", "评估记录", "已提交的评估及其状态。"],
  ["/api/telemetry", "遥测样本", "不含故障标签。可增加 sensor 参数筛选设备。", true],
  ["/api/ground-truth", "故障真值", "逐帧标签，按 session_id 和 seq 与遥测对齐。", true],
  ["/api/scores", "异常分数", "仅含检测器上报的分数。ready 为 false 时分数无效。", true],
  ["/api/alerts", "告警区间", "已提交评估的最终预测区间，以秒为单位。", true],
  ["/api/metrics", "评估指标", "每份报告的 ESA 指标，以及检测端上报的运行指标。", true],
  ["/api/configurations", "运行配置", "启动时的设备配置、检测算法和登记版本。", true],
];

export async function mount({domElement: el, projectId, evaluationId, read, signal}) {
  el.innerHTML = `
    <section class="card">
      <h2>实验数据接口</h2>
      <p class="plot-hint">当前实验只读查询 · JSON</p>
      <div class="actions">
        <select aria-label="数据类型"></select>
        <select aria-label="实验轮次" hidden></select>
        <button hidden>更早轮次</button><button class="primary">查询</button><button hidden>下一页</button>
      </div>
      <p style="overflow-wrap:anywhere;margin-top:.8rem"></p>
      <pre style="overflow:auto;max-height:55vh" aria-live="polite"></pre>
    </section>`;
  const [select, run] = el.querySelectorAll("select");
  const [more, query, next] = el.querySelectorAll("button");
  const output = el.querySelector("pre");
  const hint = el.querySelector(".plot-hint");
  const address = el.querySelector("p:last-of-type");
  const choices = endpoints.slice();
  if (evaluationId && /^[\w-]+$/.test(evaluationId)) {
    choices.push(["/api/evaluations/" + evaluationId, "选中记录", "当前选中的评估。"]);
  }
  for (const [path, label] of choices) select.add(new Option(label, path));
  let offset = 0, hasMore = false, cursor = "";
  const path = () => select.value + (run.hidden ? "" : "?run_id=" + encodeURIComponent(run.value));
  const show = url => { address.textContent = "GET " + (projectId ? "/projects/" + projectId : "") + url; };
  function reset() {
    const [, , description, scoped] = choices[select.selectedIndex];
    run.hidden = !scoped;
    more.hidden = !scoped || !hasMore;
    next.hidden = true;
    hint.textContent = description;
    query.disabled = !!scoped && !run.value;
    output.textContent = query.disabled ? "暂无可选轮次" : "";
    show(path());
  }
  async function loadRuns() {
    more.disabled = true;
    try {
      const page = await read("/api/runs?offset=" + offset);
      if (signal.aborted) return;
      for (const item of page.records) {
        const label = new Date(item.created_s * 1000).toLocaleString() + " · " + item.run_id.slice(0, 8);
        run.add(new Option(label, item.run_id));
        if (evaluationId && item.evaluation_id === evaluationId) run.value = item.run_id;
      }
      if (offset && page.records.length) run.selectedIndex = offset;
      offset = page.next_offset;
      hasMore = page.has_more;
      reset();
    } catch (error) {
      if (!signal.aborted) output.textContent = error.message;
    } finally {
      more.disabled = false;
    }
  }
  async function fetchPage(suffix) {
    const url = path() + suffix;
    show(url);
    for (const control of [select, run, query, more, next]) control.disabled = true;
    try {
      const data = await read(url);
      if (signal.aborted) return;
      output.textContent = JSON.stringify(data, null, 2);
      output.scrollTop = 0;
      next.hidden = !data.has_more || (data.next_cursor == null && data.next_offset == null);
      cursor = data.next_cursor != null ? "&after=" + data.next_cursor : "?offset=" + data.next_offset;
    } catch (error) {
      if (!signal.aborted) output.textContent = error.message;
    } finally {
      for (const control of [select, run, query, more, next]) control.disabled = false;
    }
  }
  select.onchange = run.onchange = reset;
  query.onclick = () => fetchPage("");
  next.onclick = () => fetchPage(cursor);
  more.onclick = loadRuns;
  reset();
  await loadRuns();
}

export async function unmount({domElement}) {
  domElement.replaceChildren();
}
