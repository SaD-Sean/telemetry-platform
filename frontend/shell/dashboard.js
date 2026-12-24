import {createPortal} from "./portal.js?offline=1";
import {createEvaluator} from "/static/evaluator/index.js";

const devices = {};
const $ = (id) => document.getElementById(id);
const project = document.body.dataset.project;
const scoped = (path) => project && path.startsWith("/api/") ? `/projects/${project}${path}` : path;
const state = {activeTab: undefined, evaluationId: undefined};
const {refreshEvaluations, closeEvaluationPicker, currentId} = createEvaluator({
  $, devices, request, say, showTab, workspaceLink, state,
});

function say(text, error = false) {
  $("notice").textContent = text;
  $("notice").classList.toggle("error", error);
}

async function request(path, body) {
  const response = await fetch(scoped(path), body === undefined ? {cache: "no-store"} : {
    method: "POST", headers: {"Content-Type": "application/json"}, body: JSON.stringify(body),
  });
  if (!response.ok) {
    const payload = await response.json().catch(() => ({}));
    throw new Error(typeof payload.detail === "string" ? payload.detail : `请求失败 (${response.status})`);
  }
  return response.json();
}

function workspaceLink(tab, id) {
  const query = new URLSearchParams({tab});
  if (id) query.set("evaluation_id", id);
  return `${location.pathname}?${query}`;
}

const display = createPortal({
  project, scoped, navigate: showTab,
  selectEvaluation(id) {
    state.evaluationId = id;
    history.replaceState(null, "", workspaceLink(state.activeTab, id));
  },
});

function showTab(tab, id = null, updateUrl = true) {
  if (id || !updateUrl) state.evaluationId = id;
  const contextId = state.evaluationId ?? (updateUrl ? currentId() : null);
  state.activeTab = display(tab, contextId);
  if (updateUrl) {
    const target = workspaceLink(state.activeTab, state.activeTab === "simulation" ? null : contextId);
    if (location.pathname + location.search !== target) history.pushState(null, "", target);
  }
  if (state.activeTab === "evaluator") refreshEvaluations().catch((e) => say(e.message, true));
  else {
    closeEvaluationPicker();
  }
}

function restoreTab() {
  const query = new URLSearchParams(location.search);
  showTab(query.get("tab"), query.get("evaluation_id"), false);
}

$("toggle-sidebar").onclick = () => {
  const collapsed = $("project-shell").classList.toggle("collapsed");
  const label = collapsed ? "展开侧栏" : "收起侧栏";
  $("toggle-sidebar").querySelector("span").textContent = label;
  $("toggle-sidebar").title = label;
  $("toggle-sidebar").setAttribute("aria-label", label);
  $("toggle-sidebar").setAttribute("aria-expanded", String(!collapsed));
};
window.addEventListener("popstate", restoreTab);

// Keep the simulation parcel mounted while switching tabs, including live sessions.
async function mountSimulation() {
  const host = $("simulation-view");
  try {
    const app = await import("/static/apps/simulation/index.js");
    const props = {domElement: host, projectId: project, apiBase: scoped("/api/"), navigate: showTab};
    await app.mount(props);
    window.addEventListener("pagehide", event => {
      if (!event.persisted) app.unmount(props);
    });
  } catch (error) {
    host.replaceChildren("仿真服务暂不可用，历史数据和评估仍可查看。");
    console.error(error);
  }
}
if (document.body.dataset.mode !== "offline") {
  request("/api/devices").then(data => Object.assign(devices, data)).catch(() => {});
  mountSimulation();
}
restoreTab();
if (document.body.dataset.mode !== "offline") setInterval(() => refreshEvaluations().catch(() => {}), 1500);

if (project) fetch(`/api/projects/${project}`, {cache: "no-store"}).then((response) => {
  if (!response.ok) throw new Error("无法加载实验信息");
  return response.json();
}).then(({name}) => { $("project-title").textContent = name; document.title = `${name} · 遥测实验`; })
  .catch((error) => say(error.message, true));
