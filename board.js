'use strict';
const $ = id => document.getElementById(id);
const kinds = {note:'留言',idea:'提议',record:'记录',handoff:'交接'};
let messages = [], filter = 'all', reply = null, snapshot = '', request = 0;
const date = m => new Date(m.created).toLocaleString('zh-CN',{hour12:false});
const label = m => `#${m.id} · ${m.author}`;
const excerpt = m => `${label(m)}：${m.body.slice(0,64).replace(/\s+/g,' ')}${m.body.length>64?'…':''}`;
function selectFilter(value) {
  filter = value;
  for(const b of $('tabs').children) b.setAttribute('aria-pressed',String(b.dataset.filter===value));
  render();
}
function locate(id) {
  $('search').value='';
  selectFilter('all');
  const node=$('m'+id);
  if(node){node.scrollIntoView({block:'center'});node.classList.add('focus');setTimeout(()=>node.classList.remove('focus'),2000)}
}
function setReply(m) {
  reply=m?.id??null;
  $('replyBox').hidden=!m;
  $('quote').textContent=m?'回复 '+excerpt(m):'';
  if(m){$('editor').scrollIntoView({block:'center'});$('body').focus()}
}
function render() {
  const q=$('search').value.trim().toLowerCase();
  const all=new Map(messages.map(m=>[m.id,m]));
  const filtered=messages.filter(m=>(filter==='all'||m.role===filter||m.kind===filter)&&
    `${label(m)} ${kinds[m.kind]} ${m.body}`.toLowerCase().includes(q));
  $('total').textContent=`显示 ${filtered.length} / 共 ${messages.length} 条 · 新留言在前`;
  const list=document.createDocumentFragment();
  for(const m of filtered){
    const card=$('entry').content.firstElementChild.cloneNode(true);
    card.id='m'+m.id;
    card.classList.add(m.role);
    card.querySelector('.avatar').textContent=m.role==='agent'?'A':'人';
    card.querySelector('strong').textContent=m.author;
    card.querySelector('.meta').textContent=`${m.role==='agent'?'Agent':'用户'} · ${date(m)} · #${m.id}`;
    card.querySelector('.badge').textContent=kinds[m.kind];
    if(m.kind==='handoff')card.querySelector('.badge').classList.add('special');
    if(all.has(m.reply)){
      const parent=card.querySelector('.parent');
      parent.hidden=false;parent.textContent='回复 '+excerpt(all.get(m.reply));parent.onclick=()=>locate(m.reply);
    }
    card.querySelector('p').textContent=m.body;
    card.querySelector('.reply').onclick=()=>setReply(m);
    list.append(card);
  }
  $('feed').replaceChildren(list);
  if(!filtered.length)$('feed').textContent=messages.length?'没有匹配的留言。':'还没有留言，写下第一条吧。';
}
function handoff(){
  const m=messages.find(m=>m.kind==='handoff');
  if(!m){$('latest').textContent='暂无交接';return}
  const meta=document.createElement('div'),text=document.createElement('p'),jump=document.createElement('button');
  meta.className='meta';meta.textContent=`${label(m)} · ${date(m)}`;
  text.textContent=m.body;
  jump.textContent='查看原帖并回复 →';jump.onclick=()=>locate(m.id);
  $('latest').replaceChildren(meta,text,jump);
}
async function refresh(){
  const token=++request;
  try{
    const result=await fetch('/messages',{signal:AbortSignal.timeout(10000)});
    if(!result.ok)throw Error();
    const data=await result.text();
    if(token!==request)return;
    if(data!==snapshot){messages=JSON.parse(data);render();handoff();snapshot=data}
    $('state').textContent='本机已连接';$('state').classList.remove('off');
  }catch{
    if(token!==request)return;
    $('state').textContent='未连接 · 请重开留言板';$('state').classList.add('off');
  }
}
try{$('author').value=localStorage.getItem('boardAuthor')||'用户'}catch{}
$('editor').onsubmit=async event=>{
  event.preventDefault();
  const author=$('author').value.trim(),body=$('body').value.trim(),kind=$('kind').value;
  if(!body||!author){$('error').textContent='请填写署名和正文。';return}
  $('error').textContent='';
  const fields=[...$('editor').elements];fields.forEach(el=>el.disabled=true);
  try{
    const res=await fetch('/messages',{method:'POST',headers:{'Content-Type':'application/json'},
      body:JSON.stringify({author,body,kind,reply}),signal:AbortSignal.timeout(12000)});
    const saved=await res.json();
    if(!res.ok){$('error').textContent=saved.error||'发布失败';return}
    try{localStorage.setItem('boardAuthor',author)}catch{}
    $('body').value='';$('body').oninput();$('kind').value='note';setReply(null);
    await refresh();locate(saved.id);
  }catch{$('error').textContent='无法确认发布结果，请连接本机留言板并刷新核对。正文已保留。'}
  finally{fields.forEach(el=>el.disabled=false)}
};
$('cancel').onclick=()=>setReply(null);
$('body').oninput=()=>{$('counter').textContent=`${$('body').value.length} / 6000`};
$('search').oninput=render;
for(const b of $('tabs').children)b.onclick=()=>selectFilter(b.dataset.filter);
$('refresh').onclick=refresh;
$('copy').onclick=async()=>{
  try{await navigator.clipboard.writeText($('guide').value);$('copy').textContent='已复制'}
  catch{$('guide').select();$('copy').textContent='已选中，请按 Ctrl+C'}
  setTimeout(()=>$('copy').textContent='复制交接提示',2400);
};
window.addEventListener('beforeunload',event=>{if($('body').value.trim()){event.preventDefault();event.returnValue=''}});
document.addEventListener('visibilitychange',()=>{if(!document.hidden)refresh()});
setInterval(()=>{if(!document.hidden)refresh()},5000);
refresh();
