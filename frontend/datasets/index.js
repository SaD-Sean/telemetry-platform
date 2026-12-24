import { api, categories, esc, fields, label, size, table, time } from "./common.js";
const $ = (id) => document.getElementById(id);
let datasets = [];
function render() {
  const query = $("query").value.trim().toLowerCase();
  const list = datasets.filter((d) => (d.name + " " + d.version).toLowerCase().includes(query));
  $("list").innerHTML = datasets.length
    ? table(
        ["名称", "版本", "通道", "时间范围（UTC）", "异常事件", "标注", "大小", "操作"],
        list.map((d) => [
          esc(d.name),
          esc(d.version),
          d.channel_count,
          time(d.start_time).slice(0, 10) + " 至 " + time(d.end_time).slice(0, 10),
          d.labels_complete === undefined ? "—" : d.categories.anomaly || 0,
          label(d),
          size(d.size),
          '<button data-info="' +
            d.id +
            '">详情</button><button class="danger" data-delete="' +
            d.id +
            '" ' +
            (d.references ? 'disabled title="已有实验引用"' : "") +
            ">删除</button>",
        ]),
      )
    : "<p>暂无数据集。导入并通过校验后，即可在新建离线实验时选择。</p>";
}
async function refresh() {
  try {
    datasets = (await api("/api/datasets")).datasets;
    render();
  } catch (e) {
    $("status").textContent = e.message;
  }
}
$("query").oninput = render;
$("list").onclick = async (e) => {
  const { info, delete: key } = e.target.dataset;
  const d = datasets.find((x) => x.id === (info || key));
  if (!d) return;
  if (info) {
    $("details").innerHTML =
      '<div class="card-head"><h2>数据集详情</h2><button>关闭</button></div>' +
      fields([
        ["名称", d.name],
        ["版本", d.version],
        ["描述", d.description || "—"],
        ["开始（UTC）", time(d.start_time)],
        ["结束（UTC）", time(d.end_time)],
        ["通道 / 采样点", d.channel_count + " / " + d.rows.toLocaleString()],
        ["标注完整性", label(d)],
        ["事件 / 区间", d.event_count + " / " + d.span_count],
        ...Object.entries(d.categories).map(([k, n]) => [categories[k], n]),
        ["数据大小", size(d.size)],
        ["引用实验", d.references],
        ["导入时间", new Date(d.imported * 1000).toLocaleString()],
        ["校验状态", "已通过"],
      ]);
    $("details").querySelector("button").onclick = () => $("details").close();
    $("details").showModal();
  } else if (confirm("删除平台中的「" + d.name + " · " + d.version + "」副本？此操作无法撤销。")) {
    try {
      await api("/api/datasets/" + key, { method: "DELETE" });
      $("status").textContent = "已删除";
      await refresh();
    } catch (e) {
      $("status").textContent = e.message;
    }
  }
};
$("add").onclick = () => {
  $("message").textContent = "";
  $("upload").showModal();
  $("method").onchange();
};
$("cancel").onclick = () => $("upload").close();
$("upload").oncancel = (e) => {
  if ($("cancel").disabled) e.preventDefault();
};
$("method").onchange = async () => {
  const local = $("method").value === "zip";
  $("file-row").hidden = $("file").disabled = !local;
  $("dir-row").hidden = $("dir").disabled = local;
  $("help").hidden = !local;
  $("message").textContent = "";
  if (!local) {
    $("dir").replaceChildren(new Option("正在读取…", ""));
    try {
      const { directories } = await api("/api/datasets/inbox");
      $("dir").replaceChildren(
        new Option(directories.length ? "请选择目录" : "暂存区为空", ""),
        ...directories.map((n) => new Option(n, n)),
      );
      $("message").textContent = "仅读取管理员指定的数据集暂存区，导入不会修改源文件。";
    } catch (e) {
      $("message").textContent = e.message;
    }
  }
};
$("upload").querySelector("form").onsubmit = async (e) => {
  e.preventDefault();
  const local = $("method").value === "zip";
  const controls = [$("cancel"), $("import"), $("method"), local ? $("file") : $("dir")];
  controls.forEach((c) => (c.disabled = true));
  $("message").classList.remove("error");
  $("message").textContent = "正在传输并校验通道、波形和标注，请保持窗口打开…";
  try {
    const result = await api(
      "/api/datasets" + (local ? "" : "?directory=" + encodeURIComponent($("dir").value)),
      {
        method: "POST",
        headers: { "X-Dataset-Action": "import" },
        body: local ? $("file").files[0] : null,
      },
    );
    $("upload").close();
    $("query").value = "";
    $("file").value = "";
    $("status").textContent = result.name + " · " + result.version + " 已通过校验，可用于离线实验。";
    await refresh();
  } catch (e) {
    $("message").textContent = e.message;
    $("message").classList.add("error");
  } finally {
    controls.forEach((c) => (c.disabled = false));
  }
};
refresh();
