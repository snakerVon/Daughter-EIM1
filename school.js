'use strict';
const $=id=>document.getElementById(id);
const choices={return:'退回修改',reject:'不采纳',ready:'预审通过'};
const time=row=>new Date(row.time).toLocaleString('zh-CN',{hour12:false});
function add(parent,tag,text='',cls=''){
  const node=document.createElement(tag);node.textContent=text;node.className=cls;parent.append(node);return node;
}
function page(name){
  for(const sec of document.querySelectorAll('section'))sec.hidden=sec.id!==name;
  for(const b of document.querySelectorAll('[data-page]'))b.setAttribute('aria-pressed',String(b.dataset.page===name));
  $('notice').textContent='';
}
for(const b of document.querySelectorAll('[data-page],[data-link]'))b.onclick=()=>{const name=b.dataset.page||b.dataset.link;history.replaceState(null,'','#'+name);page(name)};
function route(){const name=location.hash.slice(1);if(['review','study','profile','safe'].includes(name))page(name)}
window.addEventListener('hashchange',route);route();
async function api(path,data){
  const result=await fetch('/'+path,data?{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(data)}:{});
  const obj=await result.json();if(!result.ok)throw Error(obj.error||'操作未完成。');return obj;
}
let busy=false;
async function save(path,data,done){
  if(busy)return;
  busy=true;
  try{
    const result=await api(path,data);done?.();await load(`已归档 #${result.id}。未执行训练。`);
  }catch(e){$('notice').textContent=e.message+' 请刷新核对后再操作。'}
  finally{busy=false}
}
let awaiting=null,watch,revision=0;
async function showApproval(row,button){
  if(busy||awaiting)return;
  button.disabled=true;busy=true;
  const pair={ref:row.id,hash:row.fingerprint};
  try{
    const {ticket}=await api('prepare',pair);
    const p=row.contents,c=p.binding.config;
    $('which').textContent=`方案 #${row.id} · 原版 Step 400`;
    $('lesson').textContent=p.title;
    $('summary').textContent=`教材 ${p.binding.characters} 字符 · 输出层微调 ${c.steps} 步 · 学习率 ${c.lr} · 每步 ${c.batch} 块上限 · 种子 ${c.seed} · 预算 ${c.seconds} 秒`;
    $('full').textContent=[p.text,p.risks,p.cost,p.rollback,'方案 SHA-256：'+row.fingerprint].join('\n\n');
    $('approval').querySelector('details').open=false;
    $('personal').checked=false;$('acceptStart').disabled=true;
    awaiting={...pair,ticket};$('approval').showModal();
  }catch(e){awaiting=null;await load(e.message)}
  finally{busy=false;button.disabled=false}
}
$('personal').onchange=()=>{$('acceptStart').disabled=!$('personal').checked};
function dismiss(){
  const item=awaiting;awaiting=null;$('approval').close();
  if(item)api('cancel',item).catch(()=>{});
  $('notice').textContent='已取消，未启动训练。';
}
$('approval').oncancel=e=>{e.preventDefault();dismiss()};
$('cancelStart').onclick=dismiss;
$('acceptStart').onclick=async()=>{
  if(!awaiting||!$('personal').checked||busy)return;
  const item=awaiting;awaiting=null;busy=true;$('acceptStart').disabled=true;
  $('approval').close();$('notice').textContent='正在复核方案，请勿重复提交…';
  try{await api('start',{...item,approved:true});await load(`方案 #${item.ref} 已启动，结果将在下方更新。`)}
  catch(e){await load(e.message+' 请核对下方实际记录。')}
  finally{busy=false}
};
async function stop(row){
  if(busy||!confirm(`停止方案 #${row.id}？停止后需重新申请。`))return;
  busy=true;
  try{await api('stop',{ref:row.id,hash:row.fingerprint});await load('停止请求已发送。')}
  catch(e){await load(e.message)}finally{busy=false}
}
function planCard(row,review,fields,run,engine,ok,web,active){
  const p=row.contents,card=add($('plans'),'article');
  add(card,'small',`方案 #${row.id} · ${time(row)}`);
  add(card,'h2',p.title);if(!run)add(card,'strong',review?choices[review.contents.decision]:'待预审');
  add(card,'p',p.goal,'raw');add(card,'code','方案 SHA-256：'+row.fingerprint);
  const details=add(card,'details');add(details,'summary','查看教材全文、参数与风险');
  for(const [key,label] of Object.entries(fields)){
    if(key==='title'||key==='goal')continue;
    add(details,'h3',label);add(details,'pre',p[key]);
  }
  add(details,'code',`起点 Step 400\n原版：${p.base}\n权重：${p.weights}`);
  if(p.binding)add(details,'pre',JSON.stringify(p.binding,null,2));
  if(review){
    add(card,'p',time(review)+' · '+(review.contents.reason||'未附意见'),'raw');
    if(run){
      const done=run.status==='candidate';
      if(active?.ref===row.id){
        const box=add(card,'div','','runBox');
        add(box,'strong',active.stopping?'正在停止…':'训练中 · 请保持教室服务开启');
        const halt=add(box,'button','停止训练','danger');halt.disabled=active.stopping;halt.onclick=()=>stop(row);
      }else add(card,'strong',done?'已另存候选版 · 尚未采用':run.status==='stopped'?'已停止 · 不可重试':'已启动或意外中断 · 不可重试');
      add(card,'p',new Date(run.started).toLocaleString('zh-CN'));
      if(done){
        const r=run.result;
        add(card,'code',`private\\school\\runs\\${row.id}\\candidate.html\nSHA-256：${r.candidate_sha256}`);
        add(card,'p',`教材平均损失：${r.before_nll.toFixed(5)} → ${r.after_nll.toFixed(5)}（不是理解能力评分）`);
        const examples=add(card,'details');add(examples,'summary','查看候选版固定试读');
        for(const ex of r.examples)add(examples,'pre',ex.input+' → '+ex.output);
      }else if(run.result.reason)add(card,'p',run.result.reason);
    }else if(!ok||p.binding?.engine!==engine.id){
      add(card,'p','方案已失效或基线异常。请重新核对并送审。');
    }else if(review.contents.decision==='ready'){
      if(web){
        const box=add(card,'div','','runBox');
        add(box,'span',active?'请等待当前训练结束':'仅本人操作 · 下一步核对方案');
        const start=add(box,'button','开始训练','primary');start.disabled=!!active;start.onclick=()=>showApproval(row,start);
      }else add(card,'p','请关闭旧版服务，双击「小玉的小教室」重新打开。');
    }
  }else{
    const comment=add(details,'textarea');comment.placeholder='预审意见（可选）';comment.setAttribute('aria-label','预审意见');
    const actions=add(details,'div','','actions');
    for(const [decision,label] of Object.entries(choices)){
      const b=add(actions,'button',label);
      b.onclick=()=>{
        if(confirm(`对方案 #${row.id} 记录「${label}」？意见将保留，不能改写。本操作不会启动训练。`))
          save('review',{ref:row.id,hash:row.fingerprint,decision,reason:comment.value});
      };
    }
  }
  const revise=add(card,'button','复制到新方案');revise.onclick=()=>{
    const form=$('plan');if([...form.querySelectorAll('textarea,input')].some(n=>n.value!==n.defaultValue)&&!confirm('替换当前未送审的草稿吗？'))return;
    for(const k in fields)form.elements.namedItem(k).value=p[k];
    $('draft').open=true;$('draft').scrollIntoView();
  };
}
async function load(message=''){
  const serial=++revision;clearTimeout(watch);
  try{
    const s=await api('state');
    if(serial!==revision)return;
    s.fields=Object.fromEntries(['title','goal','source','text','params','cost','risks','eval','rollback'].map(k=>[k,s.fields[k]]));
    const ok=s.original&&s.backup&&s.engine.current;
    $('engine').textContent=s.engine.version+(s.webControl?' · 教室内确认':' · 旧版服务');
    $('engineHash').textContent='引擎 SHA-256：'+s.engine.id;
    $('totals').textContent=`启动 ${s.runs.length} 次 · 候选 ${s.runs.filter(x=>x.status==='candidate').length} 份`;
    $('integrity').textContent=`原版：${s.original?'一致':'异常'}　只读备份：${s.backup?'指纹一致':'异常'}　固定样本：一致`;
    $('hashes').replaceChildren();
    add($('hashes'),'code',`SHA-256 · 原版网页\n${s.baseline.sampler}\nFP32 权重\n${s.baseline.weights}`);
    $('samples').replaceChildren();
    for(const ex of s.baseline.examples){
      const box=add($('samples'),'article');add(box,'h3',ex.input.slice(1));add(box,'p',ex.output,'raw poem');
    }
    $('notes').replaceChildren();$('plans').replaceChildren();
    const reviews=new Map(s.rows.filter(r=>r.kind==='review').map(r=>[r.ref,r]));
    for(const row of s.rows){
      if(row.kind==='note'){
        const item=add($('notes'),'div','','entry');add(item,'small',`观察 #${row.id}　${time(row)}`);add(item,'p',row.contents.text,'raw');
      }else if(row.kind==='plan')planCard(row,reviews.get(row.id),s.fields,s.runs.find(x=>x.plan===row.id),s.engine,ok,s.webControl,s.active);
    }
    if(!$('plans').children.length)add($('plans'),'p','还没有送审方案。当前没有任何训练批准。');
    if(!$('fields').children.length){
      for(const [key,title] of Object.entries(s.fields)){
        const label=add($('fields'),'label',title),input=add(label,key==='title'?'input':'textarea');
        input.name=key;input.required=true;if(key==='text')input.rows=7;if(key==='title')input.maxLength=100;
        if(key==='params')input.defaultValue=JSON.stringify(s.engine.default);
      }
    }
    $('plan').querySelector('button').disabled=!ok;
    $('notice').textContent=ok?message:'引擎已变更或基线异常，已暂停送审。请重启并核对。';
    if(s.active)watch=setTimeout(()=>poll(s.active),900);
  }catch(e){$('notice').textContent=e.message+' 暂时无法确认最新记录，请检查服务并刷新。'}
}
async function poll(active){
  const serial=revision;
  try{
    const s=await api('state');if(serial!==revision)return;
    if(s.active?.ref!==active.ref||s.active.stopping!==active.stopping){
      const run=s.runs.find(x=>x.plan===active.ref);
      return load(run?.status==='candidate'?'训练结束，候选版已另存。':run?.status==='stopped'?'训练已停止，请查看原因。':'运行状态已更新。');
    }
    watch=setTimeout(()=>poll(active),900);
  }catch{if(serial===revision)$('notice').textContent='连接中断，请刷新核对结果，不要重复启动。'}
}
for(const [id,path] of [['diary','note'],['plan','plan']]){
  const form=$(id);form.onsubmit=e=>{
    e.preventDefault();if(id==='plan'&&!confirm('将教材及方案存入本机档案并送审？不会执行训练。'))return;
    const data=Object.fromEntries(new FormData(form));
    save(path,data,()=>{form.reset();if(id==='plan')$('draft').open=false});
  };
}
$('refresh').onclick=$('verify').onclick=()=>load('已从本机重新读取并校验。');
window.addEventListener('beforeunload',e=>{if([...document.querySelectorAll('textarea,input')].some(n=>n.value!==n.defaultValue)){e.preventDefault();e.returnValue=''}});
load();
