const esc = value => String(value ?? "").replaceAll("&","&amp;").replaceAll("<","&lt;").replaceAll(">","&gt;").replaceAll('"',"&quot;");
const source={initial:"初始配置",manual:"人工导入",external:"外部导入"};
const metric=x=>Number.isFinite(x)?x.toFixed(3):"—";

export async function mount({domElement:el,projectId,signal,navigate}) {
  const base="/api/projects/"+encodeURIComponent(projectId||"legacy")+"/configs";
  async function request(path="",method="GET",body) {
    const res=await fetch(base+path,{method,signal,cache:"no-store",headers:{"Content-Type":"application/json"},body:JSON.stringify(body)});
    const data=await res.json();
    if(!res.ok)throw Error(typeof data.detail==="string"?data.detail:"请检查版本号和配置文件");
    return data;
  }
  el.innerHTML=`<style>
    .scroll{overflow:auto} table{width:100%;border-collapse:collapse;text-align:left;font-size:.88rem}
    td,th{padding:.7rem;border-bottom:1px solid var(--line);white-space:nowrap}
    th{background:var(--panel);color:var(--muted)} label{display:grid;gap:.3rem}
    .grid{display:grid;grid-template-columns:repeat(auto-fit,minmax(170px,1fr));gap:.7rem}
    input{min-width:0;max-width:100%} small{display:block;color:var(--muted);overflow-wrap:anywhere}
    pre{max-height:45vh;overflow:auto;white-space:pre-wrap;overflow-wrap:anywhere;background:var(--panel);padding:1rem}
    button{margin:.15rem} .notice:empty{display:none}
  </style><section class="card stack"><div id="content"></div><p role="status" class="notice"></p><div id="detail"></div></section>`;
  const $=s=>el.querySelector(s);
  function message(text,error=false){$(".notice").textContent=text;$(".notice").classList.toggle("error",error);}
  let attempted=false;
  async function render(){
    const {system,versions,active}=await request();
    $("#detail").replaceChildren();
    if(!system){
      $("#content").innerHTML='<h2>配置版本</h2><p>当前实验使用本地验证或旧版检测方式。如需管理配置，请在<a href="/">实验控制台</a>编辑实验，选择检测设备和算法。</p>';
      return;
    }
    const selected=versions.find(v=>v.id===active);
    const rows=versions.map(v=>{
      const r=v.report,m=r?.metrics??{};
      return `<tr data-id="${v.id}"><td>${esc(v.version)}<small>${esc(source[v.source])} · ${esc(v.format)}</small></td>
      <td>${v.id===active?'<span class="badge online">下轮使用</span>':v.selected?"历史版本":"候选版本"}</td>
      <td>${esc(v.note||"—")}<small>${new Date(v.created*1000).toLocaleString()}</small></td>
      <td>${r?'<button data-op="report">'+new Date(r.created*1000).toLocaleString()+'</button>':"未评估"}</td>
      <td>${metric(m.p_event??m.precision)}</td><td>${metric(m.recall)}</td><td>${metric(m.f0_5)}</td>
      <td><button data-op="view">查看</button>${versions.length>1?'<button data-op="diff">对比</button>':""}
      ${v.id===active?"":'<button data-op="use">'+(v.selected?"回滚":"启用")+'</button>'}</td></tr>`;
    }).join("");
    $("#content").innerHTML=`<div class="stack"><div class="card-head"><h2>配置版本</h2>${system.can_read?'<button id="read-device">从设备读取</button>':""}<button class="primary" id="import">导入配置</button></div>
      <div>${esc(system.device)} · ${esc(system.name)} ${esc(system.version)} · ${selected?"下轮使用 "+esc(selected.version):"请先导入初始配置"}</div>
      <p>版本仅在本实验的当前设备和算法下生效。首版自动启用，切换版本不影响运行中的任务。</p>
      <form class="stack" hidden><div class="grid"><label>配置版本<input name="version" type="text" placeholder="V1.0" required maxlength="64"></label>
      <label>来源<select name="source"><option value="initial">初始配置</option><option value="manual" ${selected?"selected":""}>人工导入</option><option value="external">外部导入</option></select></label>
      <label>版本说明<input name="note" type="text" maxlength="240"></label>
      <label>配置文件<input type="file" name="file" accept=".json,.yaml,.yml,.toml" required></label></div>
      <small>UTF-8 的 JSON、YAML 或 TOML 文件，最大 256 KiB。检测端负责校验内容，请勿包含密钥。</small>
      <div><button class="primary">保存版本</button></div></form>
      ${rows?'<div class="scroll"><table><thead><tr><th>版本</th><th>状态</th><th>说明 / 导入时间</th><th>最近评估</th><th>Precision</th><th>Recall</th><th>F0.5</th><th>操作</th></tr></thead><tbody>'+rows+'</tbody></table></div>':""}</div>`;
    const read=$("#read-device");
    if(read) read.onclick=async()=>{
      read.disabled=true;
      message("正在读取设备配置…");
      try{
        const result=await request("/device?system_id="+encodeURIComponent(system.id),"POST");
        await render();
        message(result.created?(versions.length?"已保存 "+result.version+"，当前版本保持不变。":"已从设备读取并启用 "+result.version+"，可以开始仿真。"):"设备配置已存档为 "+result.version+"。");
      }catch(e){message(e.message,true);}finally{read.disabled=false;}
    };
    $("#import").onclick=()=>{$("form").hidden=!$("form").hidden;};
    $("form").onsubmit=async e=>{
      e.preventDefault();
      const form=e.currentTarget;
      const {file,version,source,note}=Object.fromEntries(new FormData(form));
      form.querySelector("button").disabled=true;
      try{
        if(!file.size||file.size>262144)throw Error("文件不能为空或超过 256 KiB");
        const format=file.name.split(".").pop().toLowerCase();
        const content=new TextDecoder("utf-8",{fatal:true,ignoreBOM:true}).decode(await file.arrayBuffer());
        await request("","POST",{system_id:system.id,version,source,note,content,format:format==="yml"?"yaml":format});
        await render();message(selected?"已导入，请按需启用。":"已启用首版配置，可以开始仿真。");
      }catch(e){message(e.message,true);}finally{form.querySelector("button").disabled=false;}
    };
    for(const b of el.querySelectorAll("[data-op]"))b.onclick=async()=>{
      const v=versions.find(v=>v.id===b.closest("tr").dataset.id);
      const op=b.dataset.op, path="/"+v.id;
      message("");
      try {
        if(op==="report")return navigate("evaluator",v.report.evaluation_id);
        if(op==="use"){
          if(!confirm("确定让本实验下一轮使用 "+v.version+"？"))return;
          await request(path+"/active","PUT");await render();return;
        }
        const detail=$("#detail");
        if(op==="view"){
          const data=await request(path);
          detail.innerHTML='<div class="card-head"><h3>'+esc(v.version)+'</h3><button>下载原文件</button></div><small>SHA-256 '+esc(data.sha256)+'</small><pre></pre>';
          detail.querySelector("pre").textContent=data.content;
          detail.querySelector("button").onclick=()=>{
            const a=document.createElement("a");a.download=v.version+"."+v.format;
            a.href=URL.createObjectURL(new Blob([data.content]));a.click();setTimeout(()=>URL.revokeObjectURL(a.href),1000);
          };
        }else{
          detail.innerHTML='<h3>对比目标 '+esc(v.version)+'</h3><label>对照版本<select></select></label><pre></pre>';
          const picker=detail.querySelector("select");
          for(const o of versions.filter(o=>o.id!==v.id))picker.add(new Option(o.version,o.id,false,o.id===active));
          picker.onchange=async()=>{
            const key=picker.value;
            try{const result=await request(path+"?compare="+key);
              if(key===picker.value)detail.querySelector("pre").textContent=result.diff.join("\n")||"文本行相同";
            }catch(e){message(e.message,true);}
          };
          await picker.onchange();
        }
        detail.scrollIntoView({block:"nearest"});
      }catch(e){message(e.message,true);}
    };
    if(read&&!versions.length&&!attempted){attempted=true;await read.onclick();}
  }
  try{await render();}catch(e){message(e.message,true);}
}
export async function unmount({domElement}){domElement.replaceChildren();}
