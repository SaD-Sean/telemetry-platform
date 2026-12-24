"use strict";

const $ = id => document.getElementById(id);
const esc = value => String(value ?? "").replaceAll("&","&amp;").replaceAll("<","&lt;")
  .replaceAll(">","&gt;").replaceAll('"',"&quot;");
const input = (key,label,value="",attr='type="text" required') =>
  '<label>'+label+'<input name="'+key+'" value="'+esc(value)+'" '+attr+'></label>';
const small = text => '<small>'+esc(text)+'</small>';
const badge = (text, ok=true) => '<span class="badge '+(ok?"ok":"")+'">'+esc(text)+'</span>';
const btn = (action,text) => '<button type="button" data-act="'+action+'">'+text+'</button>';
async function api(path,method="GET",body) {
  const r=await fetch("/api/"+path,{method,cache:"no-store",headers:{"Content-Type":"application/json"},
    body:body===undefined?undefined:JSON.stringify(body)});
  if (r.status===204) return;
  const result=await r.json();
  if (!r.ok) throw Error(typeof result.detail==="string"?result.detail:
    "请检查输入项 "+(result.detail?.[0]?.loc?.slice(1).join(".")||""));
  return result;
}
function notice(text,error=false) {
  $("status").textContent=text;
  $("status").classList.toggle("error",error);
}
function table(heads,rows) {
  return "<table><thead><tr>"+heads.map(h=>"<th>"+h+"</th>").join("")+"</tr></thead><tbody>"+
    rows.map(r=>"<tr>"+r.map(x=>"<td>"+x+"</td>").join("")+"</tr>").join("")+"</tbody></table>";
}
function modal(title,html,save,wide=false) {
  $("editor").classList.toggle("wide",wide);
  $("heading").textContent=title;
  $("body").innerHTML=html;
  $("error").textContent="";
  $("save").hidden=!save;
  $("form").onsubmit=async e=>{
    e.preventDefault();
    if(!save || $("save").disabled)return;
    $("save").disabled=true;
    try {
      const msg=await save(Object.fromEntries(new FormData($("form"))));
      $("editor").close();
      await load();
      notice(msg);
    } catch(err) { $("error").textContent=err.message; }
    finally { $("save").disabled=false; }
  };
  $("editor").showModal();
}
function editDevice(d) {
  if(d) {
    modal("编辑设备",input("name","设备名称",d.name)+small(d.key+" · "+(d.url||"未配置地址")),
      async data=>{await api("detector-devices","PUT",{endpoint:d.key,name:data.name});return "设备名称已保存";});
    return;
  }
  modal("登记检测设备",'<div class="row">'+input("name","设备名称")+
    input("endpoint","设备 ID","","required maxlength=64 placeholder=device-01 type=text")+'</div>'+
    input("url","服务地址（含协议和端口）","","type=url required placeholder=ws://192.0.2.8:8101/v1/stream")+
    '<p class="help">WebSocket 使用 ws:// 或 wss://。新地址经管理员加入 DETECTOR_ALLOWED_URLS 后启用。设备 ID 和地址登记后固定。</p>',
    async data=>{
      const saved=await api("detector-devices","POST",data);
      return saved.configured?"已登记设备，请进入设备注册检测算法。":"设备已登记，地址待授权。";
    });
}
let devices = [];
async function load() {
  ({devices}=await api("detection-systems"));
  show();
}
function show() {
  const key=location.hash.slice(1);
  const device=devices.find(d=>"device/"+encodeURIComponent(d.key)===key);
  $("back").hidden=!device;
  $("title").textContent=device?device.name+" · 检测算法":"检测设备";
  $("hint").textContent=device?device.url+" · "+device.key:"请先登记设备，再进入设备管理其检测算法。";
  $("add").disabled=false;
  $("add").textContent=device?"注册检测算法":"登记设备";
  $("add").onclick=()=>device?register(device):editDevice();
  if(device){
    const rows=device.algorithms.map(a=>[esc(a.name),esc(a.algorithm),esc(a.version)]);
    $("list").innerHTML=rows.length?table(["算法名称","算法 ID","算法版本"],rows):
      '<p class="empty">这台设备尚未注册检测算法。</p>';
    return;
  }
  const rows=devices.map(d=>[
    '<a href="#device/'+encodeURIComponent(d.key)+'">'+esc(d.name)+'</a>'+small(d.key),
    esc(d.url||"未配置地址"),
    "WebSocket",badge(d.configured?"已授权":"待授权",d.configured),
    d.algorithms.length,btn("open","管理算法")+btn("edit","编辑设备")]);
  $("list").innerHTML=rows.length?table(["设备 / ID","检测地址","协议","访问状态","检测算法数","操作"],rows):
    '<p class="empty">暂无检测设备，点击「登记设备」开始。</p>';
  $("list").querySelectorAll("button").forEach(b=>b.onclick=()=>{
    const d=devices[b.closest("tr").sectionRowIndex];
    if(b.dataset.act==="edit")editDevice(d);
    else location.hash="device/"+encodeURIComponent(d.key);
  });
}
function register(device) {
  modal("注册检测算法",input("name","算法名称","","type=text placeholder=Monitor required")+
    input("algorithm","算法 ID","","type=text placeholder=monitor required")+
    input("version","算法版本","","type=text placeholder=1.0.0 required"),
    async data=>{
      await api("detector-devices/"+encodeURIComponent(device.key)+"/algorithms","POST",data);
      return "已在 "+device.name+" 登记 "+data.name;
    });
}
$("close").onclick=()=>$("editor").close();
window.onhashchange=()=>{notice("");show();};
load().catch(e=>notice(e.message,true));
