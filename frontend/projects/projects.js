"use strict";

const $ = (id) => document.getElementById(id);
const dialog = $("project-editor"), form = $("project-form");
let devices=[], editing = null;

async function api(path = "", method = "GET", body) {
  const response = await fetch(`/api/projects${path}`, {method, cache: "no-store", ...(body && {
    body: JSON.stringify(body), headers: {"Content-Type": "application/json"},
  })});
  if (!response.ok) {
    const data = await response.json().catch(() => ({}));
    throw new Error(typeof data.detail === "string" ? data.detail : `操作失败 (${response.status})`);
  }
  return response.status === 204 ? null : response.json();
}

function action(label, handler, style = "") {
  const button = document.createElement("button");
  button.type = "button";
  button.className = style;
  button.textContent = label;
  button.onclick = handler;
  return button;
}

function selectedDevice() {
  return devices.find(d=>"device:"+d.key===$("project-detector").value);
}

function syncEditor() {
  const device=selectedDevice();
  const offline=$("project-mode").value==="offline";
  $("device-hint").textContent=offline ? (device ? "选择支持离线检测的设备，创建后可自动初始化配置并批量检测。" : "本地验证使用 startup-mad/v1，按原始时间顺序批量运行。") : "创建后在实验内导入配置版本。设备获得授权后才可启动检测。";
  const picker=$("deployment");
  $("system-row").hidden=picker.disabled=!device;
  const choices=device?.algorithms??[];
  picker.replaceChildren(...choices.map(a=>new Option(a.name+" · "+a.algorithm+" · "+a.version,a.id)));
  if(choices.some(a=>a.id===editing?.detector.system_id))picker.value=editing.detector.system_id;
  $("remote-hint").hidden = (offline && !device) || (device ? !!choices.length : devices.some(d=>d.algorithms.length));
  form.querySelector('[type="submit"]').disabled=!!device&&!choices.length;
}

function edit(project=null) {
  editing=project;
  $("editor-title").textContent=project?"编辑实验":"新建实验";
  $("project-name").value=project?.name??"";
  const old=project?.detector;
  const mode=$("project-detector");
  mode.replaceChildren(...devices.map(d=>new Option(d.name+(d.configured?"":" · 待授权"),"device:"+d.key)));
  mode.add(new Option("本地验证检测器","local"));
  const chosen=old?devices.find(d=>d.algorithms.some(a=>a.id===old.system_id)):devices.find(d=>d.algorithms.length);
  if(old&&old.adapter!=="local"&&!chosen) {
    mode.add(new Option("保留原实验配置","legacy"));
    mode.value="legacy";
  }else mode.value=chosen?"device:"+chosen.key:"local";
  $("project-error").hidden=true;
  $("project-mode").value=project?.mode || "online";
  $("project-mode").disabled=!!project;
  loadVersions();
  dialog.showModal();
}

async function loadVersions() {
  syncEditor();
  const offline=$("project-mode").value==="offline", picker=$("dataset-version");
  $("dataset-row").hidden=$("dataset-hint").hidden=!offline;
  picker.disabled=!offline || !!editing;
  picker.required=offline;
  picker.replaceChildren(new Option("正在读取…",""));
  if (!offline) return;
  if (editing) {
    picker.replaceChildren(new Option(editing.dataset.name+" · "+editing.dataset.version, editing.dataset.id));
    return;
  }
  try {
    const response=await fetch("/api/datasets",{cache:"no-store"});
    if(!response.ok) throw Error();
    const {datasets}=await response.json();
    if(!editing) picker.replaceChildren(new Option(datasets.length?"请选择数据集版本":"请先导入数据集",""),
      ...datasets.map(d=>new Option(d.name+" · "+d.version+" · "+d.channel_count+" 通道",d.id)));
  } catch { picker.replaceChildren(new Option("读取失败，请重新选择模式","")); }
}
$("project-mode").onchange=loadVersions;

function notice(text, error = false) {
  $("projects-status").textContent = text;
  $("projects-status").classList.toggle("error", error);
}

async function load() {
  const [data, registry] = await Promise.all([api(), fetch("/api/detection-systems", {cache:"no-store"})]);
  if(!registry.ok) throw Error("读取检测系统失败");
  ({devices}=await registry.json());
  $("new-project").disabled = false;
  $("project-list").replaceChildren(...data.projects.map((project) => {
    const card = document.createElement("article"), title = document.createElement("h2"), info = document.createElement("p");
    const link = document.createElement("a"), group = document.createElement("div"), details = document.createElement("p");
    card.className = "card project-card";
    group.className = "actions";
    title.textContent = project.name;
    const state = {completed: "已完成", failed: "运行失败", interrupted: "运行中断", cancelled: "已取消", scoring: "评估处理中"};
    const d=devices.find(d=>d.algorithms.some(a=>a.id===project.detector.system_id));
    const a=d?.algorithms.find(a=>a.id===project.detector.system_id);
    const titleText=a?[d.name,a.name,a.version].join(" · "):project.detector.algorithm;
    info.textContent = `${titleText} · ${project.active ? "运行中" : state[project.last_phase] ?? "未运行"}`;
    details.textContent = project.last_evaluation_s ?
      `最近评估：${new Date(project.last_evaluation_s * 1000).toLocaleString()}` : "暂无评估";
    if(project.dataset) {
      details.textContent="离线 · "+project.dataset.name+" · "+project.dataset.version;
    }
    link.href = `/projects/${project.id}/`;
    if(!project.dataset&&a&&!project.detector.config_id) link.href+="?tab=configs";
    link.textContent = "打开实验";
    link.className = "project-open";
    group.append(link, action("编辑", () => edit(project)));
    if (project.deletable) group.append(action("删除", async () => {
      if (!confirm(`删除「${project.name}」及其遥测、录制、检测和评估数据？此操作无法撤销。`)) return;
      try { await api(`/${project.id}`, "DELETE"); await load(); }
      catch (e) { notice(e.message, true); }
    }, "danger"));
    card.append(title, info, details, group);
    return card;
  }));
  notice("");
}

$("new-project").onclick = () => edit();
$("cancel-editor").onclick = () => dialog.close();

$("project-detector").onchange=syncEditor;
form.onsubmit = async (event) => {
  event.preventDefault();
  const button = form.querySelector('[type="submit"]');
  if (button.disabled) return;
  button.disabled = true;
  const adapter = $("project-detector").value;
  const algo=selectedDevice()?.algorithms.find(a=>a.id===$("deployment").value);
  const detector = adapter==="legacy"?editing.detector:algo?
    {adapter:"system",algorithm:algo.algorithm,system_id:algo.id}:
    {adapter,algorithm:"startup-mad"};
  try {
    const offline=$("project-mode").value==="offline";
    const binding=offline&&!editing ? {mode:"offline",dataset_version_id:$("dataset-version").value} : {};
    const saved = await api(editing ? `/${editing.id}` : "", editing ? "PUT" : "POST",
      {name: $("project-name").value.trim(), detector, ...binding});
    if (!editing) { location.assign("/projects/"+saved.id+"/"+(algo&&!offline?"?tab=configs":"")); return; }
    dialog.close();
    await load();
  } catch (e) {
    $("project-error").textContent = e.message;
    $("project-error").hidden = false;
  } finally { button.disabled = false; }
};

load().catch((e) => notice(e.message, true));

window.addEventListener("pageshow", event => {
  if (event.persisted) load().catch(e => notice(e.message, true));
});
