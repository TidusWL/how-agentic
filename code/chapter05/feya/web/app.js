'use strict';
const $ = id => document.getElementById(id);
const labels = {history:'完整历史',memory:'整理后的记忆',readback:'记忆＋原文回查'};
const statusLabels = {running:'处理中',completed:'已完成',failed:'未完成',partial:'部分完成',active:'正在使用',historical:'补录的旧版本',superseded:'已被新版本接替',withdrawn:'已停用',pending:'待确认',accepted:'已保存',rejected:'未保存'};
const statusText = value => statusLabels[value] || value;
const kinds = {preference:'偏好',fact:'事实与约定',pending:'尚待确认',note:'记录与原因'};
const S={token:sessionStorage.getItem('feya_access')||'',data:null,session:null,page:'chat',lastRun:null,busy:false};
let toastTimer;

let characterTimer;
function character(mood,line,state){
  clearTimeout(characterTimer);
  $('companion').dataset.mood=mood;
  $('characterLine').textContent=line;
  $('characterState').textContent=state||{idle:'在这里陪你',listening:'听你说',thinking:'正在处理',happy:'嗨！',saved:'记忆已保存',pending:'等你确认',error:'一起看看发生了什么'}[mood];
}
function characterRest(){
  const pending=S.data?.proposals.length||0;
  if(pending)character('pending',`有 ${pending} 条记忆候选，等你来看看。`);
  else character('idle','我在这里。我们接着聊。');
}
function updateDrawer(){
  const count=S.data?.memories.length||0, pending=S.data?.proposals.length||0;
  $('drawerCount').textContent=pending?`${count} 条已保存 · ${pending} 条待确认`:(count?`${count} 条正在使用的记忆`:(S.data?.temporal_events?.length?`${S.data.temporal_events.length} 条时间安排`:'还没有保存的记忆'));
}
function characterResult(r){
  if(r.memory_error){character('error','回复已完成，但记忆整理出了问题，可以查看原因。');return;}
  const proposals=r.memory_update?.proposals||[];
  if(proposals.some(p=>p.status==='pending'))character('pending','整理出了一些新记忆，要一起看看吗？');
  else if(proposals.some(p=>p.status==='accepted'))character('saved','这次整理的记忆已经保存。');
  else if(r.memory_update?.rejected?.length)character('error','有些内容暂未保存，可以查看原因。');
  else character('happy','回复准备好了，我们接着聊。');
}

function requestId(){return Array.from(crypto.getRandomValues(new Uint8Array(16)),x=>x.toString(16).padStart(2,'0')).join('');}
function el(tag,cls,text){const n=document.createElement(tag);if(cls)n.className=cls;if(text!==undefined)n.textContent=text;return n;}
function button(text,cls,action){const n=el('button',cls,text);n.type='button';n.addEventListener('click',action);return n;}
function toast(text){$('toast').textContent=text;$('toast').classList.remove('hidden');clearTimeout(toastTimer);toastTimer=setTimeout(()=>$('toast').classList.add('hidden'),5500);}
function errorText(value){return typeof value==='string'?value:(value?.message||JSON.stringify(value));}
async function api(path,method='GET',body){const r=await fetch('/api/'+path,{method,headers:{'Authorization':'Bearer '+S.token,...(body?{'Content-Type':'application/json'}:{})},body:body?JSON.stringify(body):undefined});let d;try{d=await r.json();}catch{throw new Error('服务响应无法读取。');}if(!r.ok){if(r.status===401){$('gate').classList.remove('hidden');$('shell').classList.add('hidden');}throw new Error(errorText(d.detail||d));}return d;}
function busy(on,message='正在处理…'){S.busy=on;if(typeof syncVoiceButton==='function')syncVoiceButton();if(on)character('thinking','正在处理这次请求，等我一下。');else if($('companion').dataset.mood==='thinking')characterRest();['send','compareButton','testApi'].forEach(id=>$(id).disabled=on);$('chatStatus').textContent=on?message:'记忆可查看、可纠正。模型回复仍需要你的判断。';}
function scopeName(scope){return scope==='global'?'日常 · 通用偏好':scope;}
function dateText(value){return new Date(value).toLocaleString('zh-CN',{month:'short',day:'numeric',hour:'2-digit',minute:'2-digit'});}
function page(name){if(name!=='chat'&&typeof cancelVoice==='function')cancelVoice();S.page=name;['chat','memory','compare','settings'].forEach(x=>$(x+'Page').classList.toggle('hidden',x!==name));document.querySelectorAll('[data-page]').forEach(b=>b.classList.toggle('active',b.dataset.page===name));$('pageTitle').textContent={chat:'嗨，我在。',memory:'记忆抽屉',compare:'观察室',settings:'设置'}[name];if(name==='settings')fillSettings();if(name==='compare')$('compareScope').textContent='当前范围：'+scopeName(S.session?.scope||'global');}
async function refresh(){S.data=await api('state');renderSessions();renderMemory();renderTemporal();renderRuns();updateDrawer();$('pendingBadge').textContent=S.data.proposals.length;$('pendingBadge').classList.toggle('hidden',!S.data.proposals.length);$('connection').textContent=S.data.settings.key_configured?'● '+S.data.settings.model:'○ 配置模型后开始聊天';$('connection').classList.toggle('ready',S.data.settings.key_configured);}
async function unlock(){try{await refresh();sessionStorage.setItem('feya_access',S.token);$('gate').classList.add('hidden');$('shell').classList.remove('hidden');if(S.data.sessions.length){const saved=sessionStorage.getItem('feya_session');await selectSession(S.data.sessions.find(s=>s.id===saved)?.id||S.data.sessions[0].id);}else{const s=await api('sessions','POST',{title:'和 Feya 的第一段对话',scope:'global'});await refresh();await selectSession(s.id);}if(!S.data.settings.key_configured)page('settings');}catch(e){$('gateError').textContent=e.message;}}
function renderSessions(){const root=$('sessions');root.replaceChildren();S.data.sessions.forEach(s=>{const b=button(s.title,'session-button'+(S.session?.id===s.id?' selected':''),()=>selectSession(s.id).catch(e=>toast(e.message)));b.append(el('small','',scopeName(s.scope)));root.append(b);});}
async function selectSession(id){if(typeof cancelVoice==='function')cancelVoice();const r=await api('sessions/'+id);S.session=r.session;sessionStorage.setItem('feya_session',id);$('currentScope').textContent=scopeName(r.session.scope);$('sessionTitle').textContent=r.session.title;renderMessages(r.messages);renderSessions();page('chat');}
function renderMessages(messages){$('chatPage').classList.toggle('has-messages',messages.length>0);S.lastAssistant=[...messages].reverse().find(m=>m.role==='assistant')?.text||'';if($('readReply'))$('readReply').disabled=!S.lastAssistant||!('speechSynthesis' in window);const root=$('messages');root.replaceChildren();$('emptyChat').classList.toggle('hidden',messages.length>0);root.classList.toggle('hidden',messages.length===0);messages.forEach(m=>{const div=el('div','message '+m.role);if(m.role==='assistant'){const label=el('div','message-label');label.append(el('span','robot-avatar','··'),document.createTextNode('FEYA'));div.append(label);}div.append(el('div','',m.text));root.append(div);});root.scrollTop=root.scrollHeight;}
function fillSettings(){const c=S.data.settings;$('baseUrl').value=c.base_url;$('modelId').value=c.model;$('apiKey').value='';$('apiKey').placeholder=c.key_configured?'已配置 · 留空保持当前密钥':'填写你的 API 密钥';$('thinkingDisabled').checked=c.thinking_disabled;$('autoSave').checked=c.auto_save;$('writerMode').value=c.writer_mode||'api';}
async function saveSettings(clear=false){const data={base_url:$('baseUrl').value.trim(),model:$('modelId').value.trim(),api_key:$('apiKey').value.trim(),clear_key:clear,thinking_disabled:$('thinkingDisabled').checked,auto_save:$('autoSave').checked,writer_mode:$('writerMode').value};await api('settings','POST',data);$('apiKey').value='';await refresh();fillSettings();$('settingsStatus').textContent=clear?'已清除本次使用的 API 密钥。':'配置已保存。密钥不会写入聊天和导出文件。';}
function detail(title,content){$('detailTitle').textContent=title;$('detailContent').replaceChildren(content);$('detailDialog').showModal();}
async function showSource(id,scope){try{const s=await api('source/'+id+'?scope='+encodeURIComponent(scope));const root=el('div');root.append(el('p','muted-line',dateText(s.event_time)+' · '+scopeName(s.scope)),el('p','detail-text',s.text),el('p','small','原始记录 '+s.id));detail('原话来源',root);}catch(e){toast(e.message);}}
function impactNote(impact){if(impact.temporal_managed)return el('div','impact warning','影响预览：这项安排已按日期与来源管理，请到“有时间范围的安排”中确认生效日期；直接点“保留”会被拒绝，已有记录不会改动。');if(impact.is_revision){const t=impact.target;return el('div','impact revision','影响预览：这次只修订「'+t.title+'」（当前：'+t.value+'），旧版本保留为'+(impact.old_status==='historical'?'补录的旧版本':'已被新版本接替')+'；同范围其余 '+impact.unaffected_count+' 项记忆不受影响。');}return el('div','impact new','影响预览：新增一项记忆，现有 '+impact.unaffected_count+' 项记忆不受影响。');}
function card(row,proposal=false){const d=proposal?row.data:row;const n=el('article',proposal?'proposal-card':'memory-card');const meta=el('div','meta');meta.append(el('span','kind '+d.kind,kinds[d.kind]||d.kind),el('span','',scopeName(d.scope)));n.append(meta,el('h3','',d.title),el('p','',d.value));if(proposal){n.append(el('div','quote',d.quote));if(row.impact)n.append(impactNote(row.impact));}const actions=el('div','card-actions');if(proposal){actions.append(button('保留','secondary',()=>decision(row.id,true)),button('不保存','quiet',()=>decision(row.id,false)));}else{actions.append(button('纠正','quiet',()=>editMemory(d)),button('停用','quiet',async()=>{if(!confirm('停用这条记忆？历史对话仍会保留，完整历史模式仍可读取原话。'))return;try{await api('memories/'+d.id,'DELETE');await refresh();toast('已停用；历史对话与旧版本仍保留。');}catch(e){toast(e.message);}}));}if(d.source_id)actions.append(button('查看原话 ↗','quiet',()=>showSource(d.source_id,d.scope)));else if(!proposal)actions.append(el('span','small','你手动维护的记录'));n.append(actions);return n;}
async function decision(id,accept){try{const result=await api('proposals/'+id,'POST',{accept});await refresh();character(accept?'saved':'idle',accept?(result.memory?.previous_id?(result.memory.status==='historical'?'旧信息已存为历史版本，当前约定保持不变。':'修订已保存，旧版本仍可在记忆抽屉查看。'):'记忆收好了，你随时可以回来纠正。'):'这一条不保存，其他记忆保持原样。');toast(accept?'已保存，可在记忆抽屉查看。':'本条候选未保存。');}catch(e){toast(e.message);}}
function editMemory(row){const root=el('form');const label=el('label','','更新内容');const text=el('textarea');text.value=row.value;text.rows=4;text.maxLength=800;label.append(text);const kind=el('select');Object.entries(kinds).forEach(([value,name])=>{const option=el('option','',name);option.value=value;kind.append(option);});kind.value=row.kind;root.append(kind);root.append(label,el('p','small','本次修改作为你手动确认的新版本保存，旧版本仍可查看。'));const submit=el('button','primary','保存纠正');root.append(submit);root.addEventListener('submit',async e=>{e.preventDefault();try{await api('memories/'+row.id,'PATCH',{value:text.value,kind:kind.value});$('detailDialog').close();await refresh();}catch(err){toast(err.message);}});detail('纠正记忆 · '+row.title,root);}
function renderMemory(){const p=$('proposalArea');p.replaceChildren();if(S.data.proposals.length){const box=el('div','proposal-box');box.append(el('h3','',S.data.proposals.length+' 条新记忆，等你确认'));const grid=el('div','proposal-grid');S.data.proposals.forEach(r=>grid.append(card(r,true)));box.append(grid);p.append(box);}const list=$('memoryList');list.replaceChildren();if(!S.data.memories.length)list.append(el('div','empty-note',S.data.temporal_events?.length?'时间安排已保存在下方，查询时按日期选择适用版本。':'还没有正在使用的记忆。开始聊天，确认有用的记录，它们会出现在这里。'));S.data.memories.forEach(r=>list.append(card(r)));}
function renderRuns(){const root=$('runsList');root.replaceChildren();S.data.runs.forEach(r=>{const n=el('div','run-row');n.append(el('span','kind',{chat:'对话',comparison:'比较',connection:'连接',temporal:'时间查询',writer_comparison:'整理模型比较'}[r.kind]||r.kind),el('span','',dateText(r.created)),el('span','muted',statusText(r.status)),button('查看过程 ↗','quiet',()=>inspect(r.id)));root.append(n);});}
function traceSection(title){const n=el('section','trace-section');n.append(el('h3','',title));return n;}
async function inspect(id){try{const r=await api('runs/'+id);S.lastRun=id;const root=$('inspectorContent');root.replaceChildren();root.append(el('p','small',dateText(r.created)+' · '+statusText(r.status)));const stats=traceSection('本次调用');stats.append(el('p','',`${r.usage.calls} 次调用 · ${r.usage.total_tokens.toLocaleString()} token`));if(r.usage.missing_usage)stats.append(el('p','small','部分调用未返回用量，合计不完整。'));root.append(stats);const answers=r.data.answers||[r.data.answer].filter(Boolean);answers.forEach(a=>{const section=traceSection(labels[a.mode]||'回答');if(a.error)section.append(el('p','',a.error));(a.memories||[]).forEach(m=>{const n=el('div','trace-item',m.title+'：'+m.value);n.append(el('small','',scopeName(m.scope)+' · '+(kinds[m.kind]||m.kind)));if(m.source_id)n.append(button('来源 ↗','quiet trace-link',()=>showSource(m.source_id,r.data.snapshot.scope)));section.append(n);});if(!(a.memories||[]).length)section.append(el('p','small',a.mode==='history'?'本组读取完整可用历史。':'本轮未取到长期记忆。'));(a.reads||[]).forEach(s=>section.append(el('div','trace-item','回查原话：'+s.text)));root.append(section);});if(r.data.memory_update){const sec=traceSection('这次整理的记忆');for(const p of r.data.memory_update.proposals)sec.append(el('div','trace-item',(p.status==='accepted'?'已保存':'待确认')+' · '+p.data.title+'：'+p.data.value));for(const p of r.data.memory_update.rejected)sec.append(el('div','trace-item','未写入 · '+p.reason));if(!r.data.memory_update.proposals.length&&!r.data.memory_update.rejected.length)sec.append(el('p','small','本轮没有新增候选。'));root.append(sec);}if(r.data.memory_error)root.append(el('p','quote',r.data.memory_error));if(r.data.error)root.append(el('p','quote',r.data.error));const exact=el('details');exact.append(el('summary','','查看模型输入与返回内容'));exact.append(el('pre','',JSON.stringify(r.calls,null,2)));root.append(exact);$('inspector').classList.remove('hidden');}catch(e){toast(e.message);}}
async function sendChat(e){e.preventDefault();if(S.busy||!S.session)return;const text=$('chatInput').value.trim();if(!text)return;busy(true,'Feya 正在处理这条消息…');try{const r=await api('chat','POST',{session_id:S.session.id,text,mode:$('mode').value,remember:$('remember').checked,event_date:$('eventDate').value||null,temporal_key:$('temporalKey').value.trim()||null,effective_at:$('effectiveAt').value||null,known_at:$('knownAt').value||null,request_id:requestId()});$('chatInput').value='';$('eventDate').value='';await refresh();await selectSession(S.session.id);S.lastRun=r.run_id;characterResult(r);if(r.memory_error)toast('回复已完成；'+r.memory_error);else if(r.memory_update?.proposals.length)toast('本轮整理了 '+r.memory_update.proposals.length+' 条记忆，打开“记忆抽屉”查看。');if(!$('inspector').classList.contains('hidden'))await inspect(r.run_id);}catch(err){character('error','这次处理没完成，先看看错误提示。');toast(err.message);try{await refresh();await selectSession(S.session.id);}catch{}}finally{busy(false);}}
async function compare(e){e.preventDefault();if(S.busy||!S.session)return;busy(true,'正在用相同材料比较三种回答方式…');$('comparison').replaceChildren(el('p','muted','正在生成三个回答，过程中不会写入新记忆。'));try{const r=await api('compare','POST',{session_id:S.session.id,text:$('compareInput').value,remember:false,request_id:requestId()});await refresh();const full=await api('runs/'+r.run_id);const root=$('comparison');root.replaceChildren();r.answers.forEach(a=>{const n=el('article','comparison-card');n.append(el('h3','',labels[a.mode]),el('p','',a.text||a.error));const calls=full.calls.filter(c=>c.label==='answer:'+a.mode);const tokens=calls.reduce((s,c)=>s+(c.response.usage?.total_tokens||0),0);n.append(el('div','usage',`${calls.length} 次调用 · ${tokens.toLocaleString()} token · ${(a.reads||[]).length} 次原文读取`));root.append(n);});root.append(button('查看使用的记忆与处理过程 ↗','quiet',()=>inspect(r.run_id)));S.lastRun=r.run_id;}catch(err){$('comparison').replaceChildren(el('p','quote',err.message));}finally{busy(false);}}
document.querySelectorAll('[data-page]').forEach(b=>b.addEventListener('click',()=>page(b.dataset.page)));
$('unlockForm').addEventListener('submit',e=>{e.preventDefault();S.token=$('access').value.trim();unlock();});
$('newSession').addEventListener('click',()=>{$('newScope').value=S.session?.scope==='global'?'':S.session?.scope||'';$('newDialog').showModal();});
$('cancelNew').addEventListener('click',()=>$('newDialog').close());
$('newForm').addEventListener('submit',async e=>{e.preventDefault();try{const s=await api('sessions','POST',{title:$('newTitle').value,scope:$('newScope').value.trim()||'global'});$('newDialog').close();await refresh();await selectSession(s.id);}catch(err){toast(err.message);}});
$('chatForm').addEventListener('submit',sendChat);$('chatInput').addEventListener('keydown',e=>{if(e.key==='Enter'&&!e.shiftKey&&!e.isComposing){e.preventDefault();$('chatForm').requestSubmit();}});
document.querySelectorAll('.suggestions button').forEach(b=>b.addEventListener('click',()=>{$('chatInput').value=b.textContent;$('chatInput').focus();}));
$('settingsForm').addEventListener('submit',async e=>{e.preventDefault();try{await saveSettings();}catch(err){toast(err.message);}});
$('testApi').addEventListener('click',async()=>{busy(true);try{await saveSettings();const r=await api('test','POST');$('settingsStatus').textContent='连接成功 · '+r.usage.total_tokens+' token';await refresh();}catch(err){$('settingsStatus').textContent=err.message;}finally{busy(false);}});
$('clearKey').addEventListener('click',()=>saveSettings(true).catch(e=>toast(e.message)));
$('compareForm').addEventListener('submit',compare);
$('inspectToggle').addEventListener('click',()=>{if(S.lastRun)inspect(S.lastRun);else $('inspector').classList.toggle('hidden');});$('closeInspector').addEventListener('click',()=>$('inspector').classList.add('hidden'));
$('closeDetail').addEventListener('click',()=>$('detailDialog').close());
$('showVersions').addEventListener('click',async()=>{try{const r=await api('memories');const root=el('div');r.memories.forEach(m=>{const n=el('div','trace-item',m.title+'：'+m.value);n.append(el('small','',scopeName(m.scope)+' · '+statusText(m.status)+' · 原话发生时间 '+dateText(m.event_time)));root.append(n);});if(!r.memories.length)root.append(el('p','muted','暂无记录。'));detail('记忆的变化',root);}catch(e){toast(e.message);}});
$('export').addEventListener('click',async()=>{try{const d=await api('export');const url=URL.createObjectURL(new Blob([JSON.stringify(d,null,2)],{type:'application/json'}));const a=el('a');a.href=url;a.download='feya-export.json';a.click();setTimeout(()=>URL.revokeObjectURL(url),1000);toast('已导出对话、记忆与运行记录，不含 API 密钥。');}catch(e){toast(e.message);}});
const incoming=new URLSearchParams(location.hash.slice(1)).get('access');if(incoming){S.token=incoming;history.replaceState(null,'',location.pathname);}if(S.token)unlock();

$('switchSession').addEventListener('click',()=>{const root=el('div');S.data.sessions.forEach(s=>{root.append(button(s.title+' · '+scopeName(s.scope),'session-button',async()=>{try{await selectSession(s.id);$('detailDialog').close();}catch(e){toast(e.message);}}));});detail('切换对话',root);});

$('greetRobot').addEventListener('click',()=>{
  if(S.busy){$('characterLine').textContent='我还在处理这次请求，完成后就回来。';return;}
  character('happy','嗨，我在。今天想聊点什么？');
  characterTimer=setTimeout(characterRest,4500);
});
$('openMemoryDrawer').addEventListener('click',()=>page('memory'));
$('chatInput').addEventListener('focus',()=>{if(!S.busy)character('listening','嗯，我在。慢慢说就好。');});
$('chatInput').addEventListener('input',()=>{if(!S.busy&&$('companion').dataset.mood!=='listening')character('listening','嗯，我在。慢慢说就好。');});
$('chatInput').addEventListener('blur',()=>{if(!S.busy&&$('companion').dataset.mood==='listening')characterRest();});
function setMotion(paused){$('companion').classList.toggle('motion-paused',paused);$('motionToggle').setAttribute('aria-pressed',String(paused));$('motionToggle').textContent=paused?'恢复动作':'暂停动作';}
try{setMotion(localStorage.getItem('feya_motion_paused')==='true');}catch{}
$('motionToggle').addEventListener('click',()=>{const paused=!$('companion').classList.contains('motion-paused');setMotion(paused);try{localStorage.setItem('feya_motion_paused',String(paused));}catch{}});


// Speech is started only by a user gesture. Recognition callbacks never silently
// send partial text; a final result and an explicit send action are both required.
const Recognition=window.SpeechRecognition||window.webkitSpeechRecognition;
const voiceAvailable=!!Recognition&&window.isSecureContext;
const V={phase:'idle',rec:null,draft:'',finalText:'',preview:'',sendRequested:false,cancelled:false,failed:false,session:null,timer:null,stopTimer:null};
let readingReply=false;
function syncVoiceButton(){
  const labels={idle:'点一下，说点什么',starting:'正在打开麦克风…',listening:'说完了，点击发送',stopping:'正在完成识别…',review:'发送这段话',error:'重新说一次'};
  $('voicePanel').dataset.state=V.phase;
  $('voiceButton').disabled=!voiceAvailable||S.busy||V.phase==='starting'||V.phase==='stopping';
  $('voiceLabel').textContent=!voiceAvailable?'语音暂不可用':S.busy?'Feya 正在回复…':labels[V.phase];
  $('voiceButton').setAttribute('aria-label',$('voiceLabel').textContent);
  $('voiceCancel').classList.toggle('hidden',!V.rec&&!V.draft);
  $('voiceEdit').classList.toggle('hidden',!V.draft||!!V.rec);
  $('voiceTranscript').classList.toggle('hidden',!V.draft);
  $('voiceWords').textContent=V.draft;
}
function voiceStatus(text){$('voiceStatus').textContent=text;}
function setTextMode(on){
  if(on)cancelVoice();
  $('chatForm').classList.toggle('hidden',!on);
  $('toggleKeyboard').textContent=on?'回到语音':'键盘输入';
  $('toggleKeyboard').setAttribute('aria-expanded',String(on));
  $('voicePanel').classList.toggle('text-mode',on);
  if(on)$('chatInput').focus();
}
function stopReading(){if('speechSynthesis' in window)window.speechSynthesis.cancel();readingReply=false;$('readReply').textContent='朗读回复';}
function cancelVoice(){
  if(typeof V==='undefined')return;
  const rec=V.rec;V.rec=null;V.cancelled=true;V.sendRequested=false;
  clearTimeout(V.timer);clearTimeout(V.stopTimer);
  if(rec){try{rec.abort();}catch{}}
  V.phase='idle';V.draft='';V.preview='';V.finalText='';
  syncVoiceButton();
  if(voiceAvailable)voiceStatus('再次点击，结束并发送');
  stopReading();
}
function sendVoice(){
  if(S.busy||!V.draft.trim())return;
  if(V.session!==S.session?.id){cancelVoice();voiceStatus('会话已切换，请重新开始。');return;}
  if(V.draft.length>6000){voiceStatus('这段话太长，请改文字后再发送。');return;}
  $('chatInput').value=V.draft.trim();V.phase='idle';V.draft='';syncVoiceButton();
  $('chatForm').requestSubmit();
}
function startVoice(){
  if(!voiceAvailable||S.busy)return;
  if($('chatInput').value.trim()){setTextMode(true);voiceStatus('还有未发送的文字，先发送或清空它。');return;}
  stopReading();
  const rec=new Recognition();
  Object.assign(V,{phase:'starting',rec,draft:'',preview:'',finalText:'',sendRequested:false,cancelled:false,failed:false,session:S.session?.id});
  rec.lang='zh-CN';rec.continuous=true;rec.interimResults=true;rec.maxAlternatives=1;
  syncVoiceButton();voiceStatus('首次使用时，请允许浏览器使用麦克风。');
  rec.onstart=()=>{
    if(V.rec!==rec)return;
    clearTimeout(V.timer);V.phase='listening';syncVoiceButton();voiceStatus('我在听。说完后再次点击发送，也可以取消。');
    character('listening','嗯，我在听。');
    V.timer=setTimeout(()=>{if(V.rec===rec){V.sendRequested=false;finishVoice(false);voiceStatus('已到 60 秒，识别完成后可检查再发送。');}},60000);
  };
  rec.onresult=e=>{
    if(V.rec!==rec||V.cancelled)return;
    let finalText='',preview='';
    for(let i=0;i<e.results.length;i++){
      const text=e.results[i][0]?.transcript||'';
      if(e.results[i].isFinal)finalText+=text;else preview+=text;
    }
    V.finalText=finalText;V.preview=preview;V.draft=finalText+preview;syncVoiceButton();
  };
  rec.onerror=e=>{
    if(V.rec!==rec)return;
    V.failed=true;V.sendRequested=false;V.phase='error';
    const errors={'not-allowed':'麦克风权限未开启，请在浏览器的网站设置中允许。','service-not-allowed':'浏览器的语音服务不可用，可以先用键盘输入。','network':'语音服务连接失败，可以重试或改用键盘。','no-speech':'没有听清，点一下再说一次。','audio-capture':'没有找到可用的麦克风，请检查设备。','aborted':'语音输入已取消。'};
    voiceStatus(errors[e.error]||'这次语音识别没完成，可以重试或改用键盘。');
    character('error','这次语音输入没完成，请查看提示。');syncVoiceButton();
    clearTimeout(V.timer);clearTimeout(V.stopTimer);V.rec=null;syncVoiceButton();
    try{rec.abort();}catch{}
  };
  rec.onend=()=>{
    if(V.rec!==rec)return;
    clearTimeout(V.timer);clearTimeout(V.stopTimer);V.rec=null;
    if(V.cancelled||V.failed){syncVoiceButton();return;}
    const final=V.finalText.trim(),draft=(V.finalText+V.preview).trim(),hasInterim=!!V.preview.trim();V.draft=draft;
    if(!V.draft){V.phase='idle';voiceStatus('没有识别到文字，再试一次吧。');characterRest();syncVoiceButton();return;}
    V.phase='review';syncVoiceButton();character('idle','听到了。你可以发送，也可以改一下文字。');
    if(V.sendRequested&&final&&!hasInterim){sendVoice();return;}
    voiceStatus(final&&!hasInterim?'识别已结束，点击发送；也可以先改文字。':'识别尚未确认，请检查文字后再发送。');
  };
  try{
    rec.start();
    V.timer=setTimeout(()=>{if(V.rec===rec&&V.phase==='starting'){cancelVoice();V.phase='error';syncVoiceButton();voiceStatus('麦克风没有启动，请检查浏览器权限后重试。');}},15000);
  }catch{V.rec=null;V.phase='error';syncVoiceButton();voiceStatus('当前浏览器无法启动语音，请改用键盘输入。');}
}
function finishVoice(send){
  if(!V.rec)return;
  V.sendRequested=send;V.phase='stopping';syncVoiceButton();voiceStatus('正在完成识别…');clearTimeout(V.timer);
  const rec=V.rec;
  V.stopTimer=setTimeout(()=>{
    if(V.rec!==rec)return;
    V.rec=null;V.sendRequested=false;try{rec.abort();}catch{}
    V.phase=V.draft?'review':'error';syncVoiceButton();voiceStatus('识别未正常结束，请检查文字或重试；尚未发送。');
  },6000);
  try{rec.stop();}catch{clearTimeout(V.stopTimer);V.rec=null;V.sendRequested=false;V.phase='error';syncVoiceButton();voiceStatus('结束识别失败，尚未发送。');}
}
$('voiceButton').addEventListener('click',()=>{if(V.phase==='listening')finishVoice(true);else if(V.phase==='review')sendVoice();else if(!V.rec)startVoice();});
$('voiceCancel').addEventListener('click',()=>{cancelVoice();voiceStatus('已取消，没有发送。');characterRest();});
$('voiceEdit').addEventListener('click',()=>{const draft=V.draft;setTextMode(true);$('chatInput').value=draft;});
$('toggleKeyboard').addEventListener('click',()=>setTextMode($('chatForm').classList.contains('hidden')));
$('newSession').addEventListener('click',cancelVoice);$('switchSession').addEventListener('click',cancelVoice);
$('readReply').addEventListener('click',()=>{
  if(readingReply){stopReading();return;}
  if(!S.lastAssistant||!('speechSynthesis' in window))return;
  cancelVoice();const utterance=new SpeechSynthesisUtterance(S.lastAssistant);utterance.lang='zh-CN';
  const voice=window.speechSynthesis.getVoices().find(v=>v.lang.toLowerCase().startsWith('zh'));if(voice)utterance.voice=voice;
  readingReply=true;$('readReply').textContent='停止朗读';
  utterance.onend=()=>{readingReply=false;$('readReply').textContent='朗读回复';};
  utterance.onerror=()=>{readingReply=false;$('readReply').textContent='朗读回复';toast('设备朗读没有完成，请查看文字回复。');};
  window.speechSynthesis.speak(utterance);
});
document.addEventListener('visibilitychange',()=>{if(document.hidden)cancelVoice();});
window.addEventListener('pagehide',cancelVoice);
syncVoiceButton();
if(!voiceAvailable){voiceStatus(!window.isSecureContext?'语音需要 HTTPS 或本机地址。当前可以使用键盘。':'当前浏览器不提供语音识别，可以使用键盘输入。');setTextMode(true);}

function renderTemporal(){
 const rows=S.data.temporal_events||[],root=$('temporalList');root.replaceChildren();

 rows.forEach(r=>{const n=el('article','trace-item');n.append(el('strong','',r.key+' · '+scopeName(r.scope)),el('p','',r.operation==='release'?'撤销专属要求，恢复一般偏好':r.value),el('small','','生效 '+r.valid_from+' · 收到 '+r.received_on),el('p','quote',r.quote));root.append(n);});
}

$('temporalForm').addEventListener('submit',async e=>{
 e.preventDefault();if(S.busy)return;
 const source=$('timeSource').value;busy(true,'正在保存时间安排…');
 try{await api('temporal','POST',{id:requestId(),key:$('timeKey').value.trim(),scope:$('timeScope').value.trim(),valid_from:$('timeStart').value,received_on:$('timeReceived').value,operation:$('timeOperation').value,value:$('timeValue').value,source_text:source,quote:source});await refresh();toast('已保存。换一个会话，查询对应日期的安排。');}catch(err){toast(err.message);}finally{busy(false);}
});

function writerStartingPoint(){
  const example=$('writerSource').value!=='current', demo=S.data.writer_example;
  const memories=example?demo.initial:(S.data.memories||[]).filter(m=>m.scope==='global'||m.scope===S.session?.scope);
  $('writerInitial').textContent=memories.length?memories.map(m=>m.title+'：'+m.value).join('；'):'当前范围还没有保存的记忆。';
  if(example)$('writerText').value=$('writerSource').value==='example_pending'?demo.pending_text:demo.text;
}
$('writerPanel').addEventListener('toggle',()=>{if($('writerPanel').open&&S.data)writerStartingPoint();});
$('writerSource').addEventListener('change',writerStartingPoint);
$('writerForm').addEventListener('submit',async e=>{
  e.preventDefault();if(S.busy)return;
  busy(true,'正在比较两个记忆整理模型…');$('writerCompareButton').disabled=true;
  $('writerComparison').replaceChildren();$('writerStatus').textContent='正在实际调用训练前后的模型…';
  try{
    const r=await api('writer-compare','POST',{session_id:S.session?.id||null,use_example:$('writerSource').value!=='current',text:$('writerText').value,question:$('writerQuestion').value,request_id:requestId()});
    for(const b of r.branches){
      const card=el('article','comparison-card');card.append(el('h3','',b.mode==='base'?'训练前':'训练后'));
      if(b.error)card.append(el('p','quote',b.error));
      else{
        const changed=b.update.proposals.map(p=>p.data.key);
        if(!changed.length)card.append(el('p','muted','没有新增候选。'));
        (b.after||[]).forEach(m=>{const row=el('div','trace-item',m.title+'：'+m.value);row.append(el('small','',kinds[m.kind]+(changed.includes(m.key)?' · 本轮更新':' · 保持不变')));card.append(row);});
        if(b.update.rejected.length)card.append(el('p','quote',b.update.rejected.length+' 条候选未通过来源或格式检查。'));
        if(b.answer){card.append(el('h4','','下一次回答'),el('p','',b.answer));}
      }
      $('writerComparison').append(card);
    }
    S.lastRun=r.run_id;$('writerStatus').textContent=`完成 · ${r.usage.local_calls} 次本地整理 · ${r.usage.external_calls} 次聊天 API 调用。记忆抽屉未改变。`;await refresh();
  }catch(err){$('writerStatus').textContent=err.message;}
  finally{busy(false);$('writerCompareButton').disabled=false;}
});
