'use strict';
const $=s=>document.querySelector(s);
const esc=v=>String(v??'').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
const safeUrl=v=>{try{const u=new URL(v);return ['https:','http:'].includes(u.protocol)?esc(u.href):'#'}catch{return '#'}};
const sourceNames={arxiv:'arXiv',hf:'Hugging Face',scholar:'Google Scholar'};
const names={today:'每日推荐',all:'全部论文',saved:'稍后阅读',deep:'精读清单',history:'每日归档',search:'论文检索',stats:'研究统计',ideas:'研究 Idea',arxiv:'arXiv',hf:'Hugging Face',scholar:'Google Scholar',library:'Zotero 文献库',settings:'设置与同步'};
const focusLabels={llm:'大语言模型',multimodal:'多模态理解',vla:'具身智能 · VLA',world_model:'具身智能 · 世界模型',image:'图像生成与编辑',video:'视频生成与鉴伪',vision:'视觉感知',medical:'医学影像'};
const focusDomains=settings=>settings.focus_domains??['multimodal','vla','world_model'];
const stepNames={papers:'抓取与推荐论文',ideas:'生成与审阅 Idea',export:'导出 Markdown'};
const stepStates={pending:'待运行',running:'进行中',done:'已完成',warning:'有提醒',failed:'失败',skipped:'已跳过'};
const runStates={idle:'尚未运行',running:'运行中',completed:'已完成',completed_with_warnings:'完成，有提醒',error:'失败',interrupted:'已中断'};
const state={view:'today',day:'',papers:[],history:{days:[],runs:[]},status:null,query:'',sort:'score',filter:'all',hideRead:false,limit:30,startingWorkflow:false,startingIdeas:false,expandedReasons:new Set(),ideaRecord:null,ideaJob:{running:false},dayWorkflow:null,exportResult:null,search:{q:'',start:'',end:'',ran:false,truncated:false},cleanup:{before:'',plan:null,running:false}};
const dayViews=new Set(['today','all','ideas','arxiv','hf','scholar']),crossDayViews=new Set(['saved','deep','search']);
const activity={mode:'year',year:null,month:'',days:365,metric:'tokens',selected:'',report:null,error:''};
const selectedPapers=new Map();
const batchLimit=500;
function importTask(kind){
 return {kind,papers:new Map(),mode:'prepare',connection:null,job:null,reading:null,detecting:null,starting:false,sending:false,reviewed:false,readError:'',submitError:'',reviewIds:new Set(),timer:null};
}
const zotero=importTask('zotero'),reminders=importTask('reminders');
zotero.targetId='';
let activeImport=zotero,markingDeep=false;
const activityMetrics={
 tokens:{label:'模型用量',unit:'tokens',basis:'按每日流程实际启动的日期，汇总流程中已记录的 token 用量。'},
 papers:{label:'抓取论文',unit:'篇',basis:'按归档日期统计当天抓取并归档的论文。'},
 read:{label:'阅读论文',unit:'篇',basis:'按标记已读的操作日期统计。'},
 bookmarks:{label:'收藏论文',unit:'篇',basis:'按加入稍后阅读的操作日期统计。'},
 ideas:{label:'研究 Idea',unit:'个',basis:'按论文归档日期统计该日保存的研究 Idea。'},
 runs:{label:'运行流程',unit:'次',basis:'按实际开始执行的日期统计每日流程。'}
};
function statsPath(today){
 if(activity.mode==='rolling')return '/stats?days='+activity.days;
 if(activity.mode==='year')return '/stats?year='+(activity.year||Number(today.slice(0,4)));
 const [year,month]=(activity.month||today.slice(0,7)).split('-').map(Number);
 return '/stats?year='+year+'&month='+month;
}
let viewRevision=0, startRevision=0, loadingView=false, polling=false, lastWorkflowMarkup='';
async function api(path,options={}){
 const init={...options};if(init.body&&!(init.body instanceof FormData)){init.headers={'Content-Type':'application/json',...init.headers};init.body=JSON.stringify(init.body)}
 const r=await fetch('/api'+path,init);const data=await r.json();if(!r.ok)throw new Error(typeof data.detail==='string'?data.detail:JSON.stringify(data.detail||data));return data;
}
function toast(message){$('#toast').textContent=message;$('#toast').classList.add('visible');clearTimeout(toast.timer);toast.timer=setTimeout(()=>$('#toast').classList.remove('visible'),5000)}
function dateLabel(day){return new Date(day+'T12:00:00').toLocaleDateString('zh-CN',{year:'numeric',month:'long',day:'numeric',weekday:'long'})}
function setNav(){document.querySelectorAll('[data-view]').forEach(x=>x.classList.toggle('active',x.dataset.view===state.view));$('#breadcrumb-title').textContent=names[state.view];$('#nav-count').textContent=state.history.days.find(d=>d.day===state.day)?.count||0;$('#sidebar-library').textContent=state.status.profile.count+' 篇文献 · '+(state.status.profile.mode==='import'?'文件导入':'只读同步')}
function heading(title,sub,withDate=true){return `<div class="page-heading"><div><p class="eyebrow">YOUR DAILY RESEARCH BRIEF</p><h1>${esc(title)}</h1><p>${sub}</p></div>${withDate?`<div class="heading-tools"><label class="date-select">◷ <input id="day-input" type="date" aria-label="记录日期" value="${state.day}" max="${state.status.today}"></label><div class="page-commands"><button class="button small" data-export-md ${state.view==='ideas'&&!state.ideaRecord?'disabled':''}>${state.view==='ideas'?'导出 Idea .md':'导出当日 .md'}</button>${state.view!=='ideas'?'<button class="button small" data-go="ideas">提炼 Idea</button>':''}</div></div>`:''}</div>`}
function jobBanner(){return state.status.job.running&&!state.status.workflow?.running?`<div class="job-banner" id="paper-job"><span class="spinner"></span><span>${esc(state.status.job.message)}</span></div>`:''}
const number=value=>Number(value??0).toLocaleString('zh-CN');
function usageLine(usage){
 if(!usage)return '未记录用量';
 if(!usage.request_count)return '0 次请求 · 0 tokens';
 const counts=usage.reported_calls?`${usage.unreported_calls?'已知用量：':''}输入 ${number(usage.input_tokens)} · 输出 ${number(usage.output_tokens)} · 共 ${number(usage.total_tokens)} tokens`:'token 数未知';
 const missing=usage.unreported_calls?` · ${number(usage.unreported_calls)} 次未返回用量`:'';
 const estimates=usage.estimated_calls?` · 含 ${number(usage.estimated_calls)} 次估算`:'';
 return `${number(usage.request_count)} 次请求 · ${counts}${missing}${estimates}`;
}
function renderUsage(usage){
 const rows=Object.entries(usage?.stages||{}).filter(([,stage])=>stage?.request_count);
 const details=rows.map(([id,stage])=>`<div><strong>${esc(stepNames[id]||id)}</strong><span>${usageLine(stage)}</span></div>`).join('');
 const parts=[];
 if(usage?.cached_input_tokens)parts.push('缓存输入 '+number(usage.cached_input_tokens));
 if(usage?.reasoning_tokens)parts.push('推理输出 '+number(usage.reasoning_tokens));
 const label=`<strong>模型用量</strong> <span>${usageLine(usage)}</span>`;
 return details||parts.length?`<details class="workflow-usage"><summary>${label}</summary><div class="usage-rows">${details}${parts.length?`<div>已计入用量：${parts.join(' · ')} tokens</div>`:''}</div></details>`:`<div class="workflow-usage">${label}</div>`;
}
function workflowExport(kind,result){
 if(!result)return '';
 const title=kind==='ideas'?'Idea Markdown':'论文 Markdown';
 let url;
 try{url=new URL(result.download_url,location.origin)}catch{}
 const link=result.download_url&&url?.origin===location.origin?`<a href="${esc(url.href)}" download>下载${title}</a>`:esc(result.filename||title);
 return `<div>${link}${result.path?`<small>${esc(result.path)}</small>`:''}</div>`;
}
function selectedWorkflow(){
 const latest=state.status?.workflow;
 return latest?.day===state.day?latest:state.dayWorkflow;
}
function renderWorkflow(){
 const current=state.status?.workflow;
 const run=current?.running?current:selectedWorkflow();
 const compact=state.view==='ideas';
 $('#workflow-panel').hidden=compact;
 $('#idea-workflow').hidden=!compact;
 if(compact){
  $('#workflow-wrap').hidden=!run?.running;
  if(run?.running){
   const step=run.steps?.find(s=>s.status==='running');
   const message=[run.day,stepNames[step?.id]].filter(Boolean).join(' · ');
   const stage=$('#idea-workflow-stage');
   if(stage.textContent!==message)stage.textContent=message;
  }
  return;
 }
 if(!run){$('#workflow-wrap').hidden=true;return}
 const status=run.status||'idle';
 const steps=Object.entries(stepNames).map(([id,name])=>{
  const step=run.steps?.find(item=>item.id===id)||{};
  const label=stepStates[step.status]||stepStates.pending;
  const detail=step.message&&step.message!==run.message?`<small>${esc(step.message)}</small>`:'';
  return `<li data-status="${esc(step.status||'pending')}"><div><strong>${esc(step.label||name)}</strong><span>${label}</span></div>${detail}</li>`;
 }).join('');
 const files=['papers','ideas'].map(kind=>workflowExport(kind,run.exports?.[kind])).join('');
 const sourceErrors=Object.entries(run.source_errors||{}).map(([source,reason])=>`${source} · ${reason}`);
 const alerts=[...new Set([run.error,...sourceErrors,...(run.warnings||[]).filter(warning=>!sourceErrors.length||!warning.includes('来源未成功'))].filter(Boolean))];
 const counts=run.run_id&&['completed','completed_with_warnings'].includes(status)?`<span>${number(run.paper_count)} 篇论文 · ${number(run.idea_count)} 个 Idea</span>`:'';
 const markup=`<div class="workflow-title"><h2>每日流程</h2><span class="workflow-state" data-status="${esc(status)}">${runStates[status]||esc(status)}</span><span class="workflow-date">${esc(run.day||state.day)}</span>${counts}</div>
  ${status!=='idle'&&run.message&&!alerts.includes(run.message)?`<p class="workflow-message" role="status">${esc(run.message)}</p>`:''}
  <ol class="workflow-steps">${steps}</ol>
  ${alerts.length?`<ul class="workflow-alerts">${alerts.map(text=>`<li>${esc(text)}</li>`).join('')}</ul>`:''}
  ${files?`<div class="workflow-files">${files}</div>`:''}
  ${status!=='idle'?renderUsage(run.usage):''}`;
 if(markup!==lastWorkflowMarkup){
  const panel=$('#workflow-panel');
  const open=panel.querySelector('details')?.open;
  const focused=panel.querySelector('summary')===document.activeElement;
  panel.innerHTML=markup;
  if(open&&panel.querySelector('details'))panel.querySelector('details').open=true;
  if(focused)panel.querySelector('summary')?.focus({preventScroll:true});
  lastWorkflowMarkup=markup;
 }
 $('#workflow-wrap').hidden=false;
}
function updateControls(){
 const workflow=state.status?.workflow;
 const workflowBusy=Boolean(workflow?.running||state.startingWorkflow);
 const busy=workflowBusy||state.startingIdeas||state.status?.job.running||state.ideaJob?.running;
 document.querySelectorAll('[data-workflow]').forEach(button=>{button.disabled=Boolean(!state.status||loadingView||busy)});
 const repair=$('#workflow-repair');
 const resume=selectedWorkflow()?.repair_stage;
 repair.disabled=Boolean(!resume||loadingView||busy);
 repair.title=resume?`从「${stepNames[resume]}」继续`:'当前日期没有待修复的流程';
 const header=$('#workflow-button');
 header.textContent=workflow?.running?'每日流程运行中':state.startingWorkflow?'正在启动…':state.day&&state.day!==state.status?.today?'一键运行 '+state.day+' 流程':'一键运行今日流程';
 const generate=$('#generate-ideas');
 if(generate){
  generate.disabled=Boolean(generate.dataset.pending||busy);
  generate.textContent=workflowBusy?'每日流程运行中':state.ideaJob?.running?'正在提炼…':generate.dataset.label;
 }
 for(const button of document.querySelectorAll('[data-export-md], #refresh-library, [data-import], #save-collections, #all-collections, #settings-form button[type=submit]')){
  button.disabled=Boolean(workflowBusy||button.dataset.pending||(button.hasAttribute('data-export-md')&&state.view==='ideas'&&!state.ideaRecord));
 }
}
function readHash(){
 const [view,query='']=location.hash.slice(1).split('?');
 const params=new URLSearchParams(query),day=params.get('day')||'';
 return {view:names[view]?view:'today',day:/^\d{4}-\d{2}-\d{2}$/.test(day)?day:'',q:params.get('q')||'',start:params.get('start')||'',end:params.get('end')||''};
}
function hashFor(){
 const params=new URLSearchParams();
 if(dayViews.has(state.view)&&state.day&&state.day!==state.status?.today)params.set('day',state.day);
 if(state.view==='search')for(const key of ['start','end','q'])if(state.search[key])params.set(key,state.search[key]);
 const query=params.toString();
 return '#'+state.view+(query?'?'+query:'');
}
function searchQuery(){
 const params=new URLSearchParams();
 for(const key of ['q','start','end'])if(state.search[key])params.set(key,state.search[key]);
 return params.toString();
}
async function load({preserveEdits=false}={}){
 const revision=++viewRevision;
 const view=state.view;
 loadingView=true;updateControls();
 try{
  const status=await api('/status');
  if(revision!==viewRevision)return;
  const day=state.day||status.today;
  const [history,papers,ideas,dayWorkflow,stats]=await Promise.all([
   api('/history'),view==='stats'?null:view==='search'?(searchQuery()?api('/archive/search?'+searchQuery()):null):api('/papers?'+(view==='saved'?'saved=true':view==='deep'?'deep_read=true':'day='+day)),
   view==='ideas'?api('/ideas?day='+day):null,
   status.workflow?.day===day?status.workflow:api('/workflow?day='+day),
   view==='stats'?api(statsPath(status.today)).then(report=>({report}),err=>({error:err.message})):null
  ]);
  if(revision!==viewRevision)return;
  state.status=status;state.day=day;state.history=history;state.papers=papers?.papers||[];state.dayWorkflow=dayWorkflow;
  if(view==='search')Object.assign(state.search,{ran:Boolean(papers),truncated:Boolean(papers?.truncated)});
  if(location.hash!==hashFor())window.history.replaceState(null,'',hashFor());
  if(stats){activity.report=stats.report;activity.error=stats.error||''}
  if(ideas){state.ideaRecord=ideas.record;state.ideaJob=ideas.job}
  setNav();renderWorkflow();
  if(!(preserveEdits&&document.querySelector('[data-unsaved]')))render();
 }finally{
  if(revision===viewRevision){loadingView=false;updateControls()}
 }
}
async function navigate(view){state.view=names[view]?view:'today';state.query='';state.filter='all';state.limit=30;location.hash=hashFor();await load();window.scrollTo({top:0,behavior:'instant'})}
function high(p){return p.score>=state.status.settings.min_score&&!p.evidence.in_library&&!p.evidence.excluded?.length}
function filtered(){
 let rows=state.papers.filter(p=>!state.hideRead||!p.read);
 if(state.view==='today')rows=rows.filter(high);
 if(sourceNames[state.view])rows=rows.filter(p=>p.sources.includes(state.view));
 if(state.filter!=='all')rows=rows.filter(p=>p.sources.includes(state.filter));
 if(state.query){const q=state.query.toLowerCase();rows=rows.filter(p=>(p.title+' '+p.abstract+' '+(p.authors||[]).join(' ')+' '+(p.tags||[]).join(' ')).toLowerCase().includes(q))}
 rows.sort(state.sort==='date'?(a,b)=>(b.published||'').localeCompare(a.published||''):state.sort==='votes'?(a,b)=>(b.votes||0)-(a.votes||0):state.sort==='ai'?(a,b)=>(b.analysis?.relevance_score??-1)-(a.analysis?.relevance_score??-1)||b.score-a.score:(a,b)=>b.score-a.score);
 return state.view==='today'?rows.slice(0,state.status.settings.top_k):rows;
}
function sourceBadges(p){return p.sources.map(s=>`<span class="badge ${esc(s)}">${sourceNames[s]||esc(s)}</span>`).join('')}
function fieldBadges(p){return (p.evidence.domains||[{label:'待分类',basis:'下次同步时标注领域'}]).map(d=>`<span class="field-badge" title="${esc('自动领域标签 · '+d.basis)}">${esc(d.label)}</span>`).join('')}
function card(p){
 const m=p.evidence.matches?.[0];const reason=p.analysis?.relevance_reason;
 return `<article class="paper-card ${p.read?'read-card':''}"><div class="paper-top"><label class="paper-pick" title="选择论文"><input type="checkbox" data-zotero-paper="${esc(p.id)}" aria-label="选择论文：${esc(p.title)}" ${selectedPapers.has(p.id)?'checked':''}></label>${sourceBadges(p)}${p.evidence.in_library?'<span class="badge subtle">已在库中</span>':''}${p.days?`<button class="badge subtle archive-day" data-day="${esc(p.days[0])}" title="查看这一天的全部论文">归档 ${esc(p.days[0])}${p.days.length>1?` 等 ${p.days.length} 天`:''}</button>`:''}${p.analysis?`<span class="badge">AI 评价 ${p.analysis.relevance_score}</span>`:''}<span class="score" title="相关分是排序指标，不代表相关概率">✧ 相关分 <strong>${p.score.toFixed(1)}</strong></span></div>
 <div class="paper-fields"><span>领域</span>${fieldBadges(p)}</div><h3 class="paper-title"><button data-detail="${esc(p.id)}">${esc(p.title)}</button></h3><div class="authors">${esc((p.authors||[]).slice(0,5).join(', '))}${p.authors?.length>5?' et al.':''} ${p.published?' · '+esc(p.published):''}</div>
 <p class="paper-summary">${esc(p.analysis?.summary_zh||p.abstract||'暂无摘要，可打开原文查看。')}</p>
 ${reason||m?`<div class="match-hint ${reason?'ai-relevance':''} ${state.expandedReasons.has(p.id)?'expanded':''}"><div class="relevance-text" id="relevance-${esc(encodeURIComponent(p.id))}">${reason?'AI 相关性解读：'+esc(reason):`与你收藏的 <span>「${esc(m.title)}」</span> 相近`}</div>${reason?`<button class="relevance-toggle" data-relevance="${esc(p.id)}" aria-controls="relevance-${esc(encodeURIComponent(p.id))}" aria-expanded="${state.expandedReasons.has(p.id)}">${state.expandedReasons.has(p.id)?'收起解读':'展开完整解读'}</button>`:''}</div>`:''}
 <div class="paper-footer"><a href="${safeUrl(p.url)}" target="_blank" rel="noreferrer">原文</a>${p.pdf?`<a href="${safeUrl(p.pdf)}" target="_blank" rel="noreferrer">PDF</a>`:''}${p.code?`<a href="${safeUrl(p.code)}" target="_blank" rel="noreferrer">Code</a>`:''}${p.votes?`<span>♡ ${p.votes}</span>`:''}<span class="spacer"></span><button class="icon-button ${p.deep_read?'active':''}" data-action="deep_read" data-id="${esc(p.id)}" aria-pressed="${Boolean(p.deep_read)}" aria-label="${p.deep_read?'从精读清单移除':'标为精读'}：${esc(p.title)}">${p.deep_read?'▣ 已标精读':'▢ 标为精读'}</button><button class="icon-button ${p.read?'active':''}" data-action="read" data-id="${esc(p.id)}">${p.read?'✓ 已读':'○ 标为已读'}</button><button class="icon-button ${p.saved?'active':''}" data-action="saved" data-id="${esc(p.id)}">${p.saved?'★ 已收藏':'☆ 稍后阅读'}</button></div></article>`;
}
function latestRun(){return state.history.runs.find(r=>r.day===state.day)}
function sideRail(){
 const profile=state.status.profile;const run=['deep','search'].includes(state.view)?null:latestRun();const topics=profile.collections.filter(c=>!c.parent).slice(0,7);
 return `<aside class="right-rail"><section class="side-panel"><h3>你的研究画像</h3><div class="profile-mark"><div class="connection-mark">Z</div><div><strong>Zotero Library</strong><small>${profile.selected_count} 篇文献参与推荐</small></div></div><div class="topic-tags">${topics.map(c=>`<span>${esc(c.name)}</span>`).join('')||'<span>导入文献后建立画像</span>'}</div><p><strong>优先研究方向</strong><br>${esc(focusDomains(state.status.settings).map(id=>focusLabels[id]).filter(Boolean).join('、')||'未选择')}</p><button class="side-link" data-go="library">管理文献库</button></section>
 <section class="side-panel"><h3>${state.view==='saved'?'收藏来源':state.view==='deep'?'精读论文来源':state.view==='search'?'检索结果来源':'本日数据来源'}</h3>${Object.entries(sourceNames).map(([s,n])=>{const r=run?.report.sources?.[s];const count=state.papers.filter(p=>p.sources.includes(s)).length;return `<div class="source-row"><span>${n}</span><strong>${count} <small>篇</small></strong></div>${r?.status==='error'?'<p style="color:#b56c47">'+esc(r.message||r.errors?.join('; '))+'</p>':''}`}).join('')}<div class="status-note">${state.view==='deep'?'跨日期精读记录':state.view==='search'?'按归档日期检索':run?`最近同步 ${new Date(run.started).toLocaleTimeString('zh-CN',{hour:'2-digit',minute:'2-digit'})}`:'本日尚未同步'}<br>相同论文合并展示，保留各来源链接。</div></section>
 <section class="quote-panel"><p class="eyebrow">A LITTLE LESS NOISE</p><h3>让好论文，<br>找到正在思考的你。</h3><p>相关分用于排序；点开论文，可查看它与你的文献库有什么联系。</p></section></aside>`;
}
function renderFeed(){
 const rows=filtered();const profile=state.status.profile;const run=['deep','search'].includes(state.view)?null:latestRun();const recommended=state.papers.filter(high).length;
 const titles={today:'今天，读点什么？',all:'你的每日论文清单',saved:'留给下一次深入阅读',deep:'精读清单',arxiv:'追踪研究的最新进展',hf:'社区正在关注的论文',scholar:'从 Scholar 延伸你的视野',search:'在归档里找论文'};
 const subtitle=state.view==='saved'?'收藏跨日期保留，按自己的节奏继续阅读。':state.view==='deep'?'跨日期查看标为精读的论文。':state.view==='search'?'按归档日期和关键词查找已保存的每日论文。':`${dateLabel(state.day)} · 基于 ${profile.selected_count} 篇 Zotero 文献发现相关研究`;
 $('#main').innerHTML=heading(titles[state.view],esc(subtitle),!crossDayViews.has(state.view))+(state.view==='search'?searchPanel():exportNotice())+jobBanner()+
 `<div class="stats"><div class="stat"><div class="stat-label">${state.view==='saved'?'收藏总数':state.view==='deep'?'精读论文':state.view==='search'?'检索结果':'本日收录'}</div><strong>${state.papers.length}<small>篇论文</small></strong><span class="stat-icon">▤</span></div><div class="stat"><div class="stat-label">达到推荐阈值</div><strong>${recommended}<small>篇候选</small></strong><span class="stat-icon">✧</span></div><div class="stat"><div class="stat-label">已读论文</div><strong>${state.papers.filter(p=>p.read).length}<small>篇已读</small></strong><span class="stat-icon">✓</span></div><div class="stat"><div class="stat-label">研究文献库</div><strong>${profile.selected_count}<small>篇参考文献</small></strong><span class="stat-icon">▥</span></div></div>`+
 (state.view==='scholar'?`<div class="notice info">导入 Google Scholar 提醒邮件（.eml / HTML）或 BibTeX，论文会进入当日记录并参与 Zotero 相关性排序。<div class="form-actions"><button class="button small" data-import="scholar">导入 Scholar 记录</button><a class="button small" href="https://scholar.google.com/scholar?scisbd=1&q=${encodeURIComponent(state.status.settings.keywords.join(' ')||'large language model')}" target="_blank" rel="noreferrer">打开 Scholar 检索</a><a href="https://scholar.google.com/scholar_alerts" target="_blank" rel="noreferrer">管理邮件提醒</a></div></div>`:'')+
 (run?.report.warnings?.length?`<div class="notice">${esc(run.report.warnings.join('；'))}</div>`:'')+
 (run?.report.sources?.arxiv?.truncated?`<div class="notice">arXiv 窗口内有 ${run.report.sources.arxiv.available} 篇论文，本次按配置读取最新 ${run.report.sources.arxiv.count} 篇。可在设置中提高抓取上限或缩小分类范围。</div>`:'')+
 `<div class="content-grid"><section><div class="feed-toolbar"><h2>${names[state.view]} <small id="result-count">${rows.length}</small></h2><div class="toolbar-controls">${state.view==='search'?'':`<label class="search-box">⌕ <input id="search" placeholder="搜索论文、作者…" aria-label="搜索论文" value="${esc(state.query)}"></label>`}<select id="sort" class="select" aria-label="排序方式"><option value="score">按相关性</option><option value="date">按发布日期</option><option value="votes">按 HF 热度</option><option value="ai">按 AI 相关性</option></select></div></div><div class="filter-row"><button class="chip ${state.filter==='all'?'active':''}" data-filter="all">全部来源</button>${Object.entries(sourceNames).map(([s,n])=>`<button class="chip ${state.filter===s?'active':''}" data-filter="${s}">${n}</button>`).join('')}<label><input type="checkbox" id="hide-read" ${state.hideRead?'checked':''}>隐藏已读</label></div><div class="zotero-toolbar" role="group" aria-label="批量选择论文"><div class="zotero-selection"><label><input type="checkbox" id="zotero-all"><span id="zotero-all-label">全选当前显示的论文</span></label><span id="zotero-selection-count" role="status"></span></div><div class="zotero-tools"><button class="button small ghost" id="zotero-clear" disabled>清空选择</button><button class="button small" id="mark-deep" disabled>标为精读</button><button class="button small" id="zotero-open" aria-haspopup="dialog" disabled>导入 Zotero</button><button class="button small" id="reminders-open" aria-haspopup="dialog" aria-describedby="reminders-destination" disabled>加入 Paper 待读</button></div><div class="paper-import-notes"><span id="reminders-destination">提醒事项 · 项目 / Paper · 仅论文标题</span><button class="icon-button" id="zotero-recent" hidden>Zotero 记录</button><button class="icon-button" id="reminders-recent" hidden>提醒记录</button></div></div><div id="paper-list"></div></section>${sideRail()}</div>`;
 $('#sort').value=state.sort;renderCards();
}
function emptyState(){
 if(state.view==='search')return `<div class="empty"><h3>${state.search.ran?'没有找到匹配的论文':'选择日期或输入关键词'}</h3><p>${state.search.ran?'试试放宽日期范围、减少关键词，或切换来源筛选。':'在已保存的每日归档中检索；只填一个日期即查看当天的论文。'}</p></div>`;
 const latest=!state.papers.length&&dayViews.has(state.view)&&state.history.days.find(d=>d.count&&d.day!==state.day);
 const archived=latest?`<p>每日记录都保存在本机。最近一次有论文的归档是 ${esc(latest.day)}（${number(latest.count)} 篇）。</p><button class="button" data-day="${esc(latest.day)}">查看 ${esc(latest.day)}</button> `:'';
 return `<div class="empty"><h3>${state.papers.length?'当前筛选下没有论文':state.view==='deep'?'还没有标为精读的论文':state.view==='saved'?'把值得读的论文留在这里':'这一天的阅读清单还未生成'}</h3><p>${state.view==='deep'?(state.papers.length?'试试调整筛选条件或清空搜索。':'在论文卡片上点击「标为精读」，或勾选多篇论文批量标记。'):state.view==='saved'?'在论文卡片上点击「稍后阅读」，即可将它收藏到这里。':state.papers.length?'试试全部论文、调整推荐阈值或清空搜索。':'运行每日流程，生成这一天的论文推荐与研究 Idea。'}</p>${archived}${state.view==='today'&&state.papers.length?'<button class="button" data-go="all">查看全部论文</button>':['saved','deep'].includes(state.view)?'':`<button class="button primary" data-workflow ${state.startingWorkflow||state.status.workflow?.running||state.ideaJob?.running||state.status.job.running?'disabled':''}>运行所选日期流程</button>`}</div>`;
}
function renderCards(){
 const rows=filtered();$('#result-count').textContent=rows.length;
 $('#paper-list').innerHTML=rows.length?rows.slice(0,state.limit).map(card).join('')+(rows.length>state.limit?'<button class="button load-more" id="load-more">加载更多论文</button>':''):emptyState();
 updatePaperSelection();
}
function updatePaperSelection(){
 if(!$('#zotero-all'))return;
 const boxes=document.querySelectorAll('[data-zotero-paper]');
 let visibleSelected=0;
 for(const box of boxes){
  box.checked=selectedPapers.has(box.dataset.zoteroPaper);
  if(box.checked)visibleSelected++;
 }
 const count=selectedPapers.size,outside=count-visibleSelected;
 const all=$('#zotero-all');
 all.checked=boxes.length>0&&boxes.length===visibleSelected;
 all.indeterminate=visibleSelected>0&&visibleSelected<boxes.length;
 all.disabled=!boxes.length;
 $('#zotero-all-label').textContent=`全选当前显示的 ${boxes.length} 篇`;
 const limitNote=count>batchLimit?` · 每批最多 ${batchLimit} 篇，请减少选择`:'';
 $('#zotero-selection-count').textContent=`已选 ${count} 篇`+(outside?`（${outside} 篇在当前列表外）`:'')+limitNote;
 $('#zotero-clear').disabled=!count;
 const invalid=!count||count>batchLimit;
 $('#mark-deep').disabled=invalid||markingDeep;
 for(const task of [zotero,reminders]){
  $('#'+task.kind+'-open').disabled=invalid||task.starting||task.sending||Boolean(task.job?.running);
  const recent=$('#'+task.kind+'-recent');
  recent.hidden=!task.job?.id&&!task.readError;
  recent.disabled=task.starting||task.sending;
  const name=task===reminders?'提醒':'Zotero';
  recent.textContent=name+(task.job?.running?'进度':'记录');
 }
}
function selectPaper(box,checked){
 const id=box.dataset.zoteroPaper;
 if(checked)selectedPapers.set(id,box.closest('.paper-card').querySelector('.paper-title').textContent);
 else selectedPapers.delete(id);
}
function writeImportJob(task,job){
 const previous=task.job;
 task.job=job;
 if(job.running)task.mode='record';
 if(job.id&&!job.running&&previous&&(previous.running||previous.id!==job.id)){
  const saved=(job.results||[]).filter(row=>row.status==='imported'||row.status==='existing');
  if(task===zotero)for(const row of saved)selectedPapers.delete(row.id);
  if(saved.length)load({preserveEdits:true}).catch(err=>toast('论文列表刷新失败。'+err.message));
 }
 updatePaperSelection();
}
function readImportJob(task){
 if(task.reading)return task.reading;
 clearTimeout(task.timer);
 task.reading=api('/'+task.kind+'/import').then(job=>{
  task.readError='';
  writeImportJob(task,job);
 }).catch(err=>{task.readError='无法读取任务进度。'+err.message}).finally(()=>{
  task.reading=null;
  updatePaperSelection();renderImportDialog(task);
  if(task.job?.running)task.timer=setTimeout(()=>readImportJob(task),1800);
 });
 renderImportDialog(task);
 return task.reading;
}
async function detectImportTarget(task){
 if(task.detecting)return task.detecting;
 if(task.sending)return;
 task.connection=null;task.submitError='';task.reviewed=false;
 task.detecting=api('/'+task.kind+'/status').then(connection=>{
  task.connection=connection;
  if(task===zotero&&!selectedZoteroTarget())task.targetId=connection.target?.id||'';
 }).catch(err=>{
  task.connection={message:'连接失败。'+err.message};
 }).finally(()=>{task.detecting=null;renderImportDialog(task)});
 renderImportDialog(task);
 return task.detecting;
}
function needsReview(task){
 return [...task.reviewIds].some(id=>task.papers.has(id))||Boolean(task.job?.results?.some(row=>row.status==='uncertain'&&task.papers.has(row.id)));
}
function unfinishedPapers(task){
 return (task.job?.results||[]).filter(row=>row.status!=='imported'&&row.status!=='existing');
}
function selectedZoteroTarget(){
 return zotero.connection?.targets?.find(target=>target.id===zotero.targetId);
}
function targetReady(task){
 const connection=task.connection;
 return task===reminders?connection?.available&&connection.installed:connection?.connected&&selectedZoteroTarget();
}
function canSubmitImport(task){
 return Boolean(task.mode==='prepare'&&task.papers.size&&task.papers.size<=batchLimit&&targetReady(task)&&
  !task.detecting&&!task.sending&&!task.reading&&!task.readError&&task.job&&!task.job.running&&
  (!needsReview(task)||task.reviewed));
}
function renderImportDialog(task){
 if(activeImport!==task||!$('#zotero-dialog').open)return;
 const reminder=task===reminders, verb=reminder?'加入':'导入';
 const prepare=task.mode==='prepare',job=task.job;
 $('#zotero-title').textContent=reminder?(prepare?'加入 Paper 待读':'Paper 提醒记录'):(prepare?'导入 Zotero':'Zotero 导入记录');
 $('#zotero-prepare').hidden=!prepare;
 $('#zotero-record').hidden=prepare;
 $('#zotero-confirm').hidden=!prepare;
 $('#zotero-read-error').hidden=!task.readError;
 $('#zotero-read-error span').textContent=task.readError;
 $('#zotero-reload').disabled=Boolean(task.reading);
 $('#zotero-retry').hidden=true;
 if(prepare){
  const connection=task.connection;
  const ready=targetReady(task);
  const collection=$('#zotero-collection');
  collection.hidden=reminder||!connection?.targets?.length;
  if(!collection.hidden){
   const options=connection.targets.map(target=>`<option value="${esc(target.id)}">${esc(target.name)}</option>`).join('');
   if(collection.innerHTML!==options)collection.innerHTML=options;
   collection.value=task.targetId;
   collection.disabled=Boolean(task.detecting||task.sending);
  }
  $('#zotero-target-note').textContent=reminder?'在「项目」列表的「Paper」父提醒下添加子任务。':'选择当前 Zotero 文献库中的集合。要导入到其他文献库，请在 Zotero 中切换文献库后刷新。';
  if(reminder&&connection?.available&&!connection.installed)$('#zotero-target-note').textContent='请按 README 安装「'+(connection.shortcut||'Daily Research - Add Paper')+'」快捷指令，再重新检测。';
  $('#zotero-meta-note').textContent=reminder?'每条子任务只保存完整论文标题，加入后会标为精读。':
   selectedZoteroTarget()?.files_editable===false?'这个文献库允许保存论文条目，但没有附件写入权限。':'保存论文信息，并尝试下载 PDF 附件。下载结果会逐篇显示。';
  $('#zotero-review-label').textContent='我已在'+(reminder?'提醒事项':' Zotero ')+'核对，允许重试未确认项';
  $('#zotero-reviewed').checked=task.reviewed;
  $('#zotero-target').hidden=!collection.hidden;
  $('#zotero-target').textContent=task.detecting?(reminder?'正在检测快捷指令…':'正在读取 Zotero 集合…'):
   ready&&reminder?(connection.target||'项目 / Paper'):(connection?.message||'请重新检测保存位置。');
  $('#zotero-detect').textContent=reminder?'重新检测':'刷新集合';
  $('#zotero-detect').disabled=Boolean(task.detecting||task.sending);
  $('#zotero-selected-heading').textContent=`待${verb}论文（${task.papers.size} 篇）`;
  $('#zotero-titles').innerHTML=Array.from(task.papers.values(),title=>`<li>${esc(title)}</li>`).join('');
  $('#zotero-review').hidden=!needsReview(task);
  $('#zotero-reviewed').disabled=task.sending;
  const error=task.submitError||(task.papers.size>batchLimit?`每批最多 ${batchLimit} 篇，请关闭窗口并减少选择。`:'');
  $('#zotero-submit-error').textContent=error;
  $('#zotero-submit-error').hidden=!error;
  const confirm=$('#zotero-confirm');
  confirm.disabled=task.starting||!canSubmitImport(task);
  confirm.textContent=task.sending?'正在提交…':`确认${verb} ${task.papers.size} 篇`;
  return;
 }
 const hasJob=Boolean(job?.id);
 $('#zotero-job-target').textContent=job?.target?.name?'保存位置 · '+job.target.name:'';
 const states={running:'正在'+verb,completed:verb+'完成',partial:'部分项目未完成',interrupted:'任务已中断'};
 $('#zotero-progress').textContent=hasJob?`${states[job.status]||job.status} · ${number(job.processed)} / ${number(job.total)} 篇`:
  task.reading?'正在读取记录…':task.readError?'':'暂无记录';
 const bar=$('#zotero-progress-bar');
 bar.hidden=!job?.running;
 if(job?.running){bar.max=job.total||1;bar.value=job.processed||0}
 const labels={imported:'已'+verb,existing:'已存在',failed:'失败',uncertain:'未确认'};
 $('#zotero-counts').textContent=hasJob?Object.entries(labels).map(([key,label])=>label+' '+number(job.counts?.[key])).join(' · '):'';
 if(!reminder&&job?.results?.some(row=>row.pdf_status)){
  const withPDF=job.results.filter(row=>row.pdf_status==='attached').length;
  $('#zotero-counts').textContent+=` · PDF 已保存 ${number(withPDF)}`;
 }
 $('#zotero-job-message').textContent=[...new Set([job?.message,job?.error].filter(Boolean))].join(' ');
 const rowLabels={...labels,pending:'待处理',importing:verb+'中'};
 $('#zotero-results').innerHTML=(job?.results||[]).map(row=>{
  const pdf=row.pdf_status==='pending'?'正在获取 PDF…':row.pdf_message;
  const source=safeUrl(row.source_url);
  const openSource=pdf&&row.pdf_status!=='attached'&&row.pdf_status!=='pending'&&source!=='#'
   ?` <a href="${source}" target="_blank" rel="noreferrer">打开原文</a>`:'';
  return `<li><span class="zotero-row-state" data-status="${esc(row.status)}">${rowLabels[row.status]||esc(row.status)}</span><div>${esc(row.title||row.id)}${row.message?`<small>${esc(row.message)}</small>`:''}${pdf?`<small>${esc(pdf)}${openSource}</small>`:''}</div></li>`;
 }).join('');
 if(hasJob&&!job.running&&unfinishedPapers(task).length){
  const retry=$('#zotero-retry');
  retry.hidden=false;retry.disabled=Boolean(task.reading||task.readError);
  retry.textContent=`选择未完成的 ${unfinishedPapers(task).length} 篇`;
 }
}
async function openImportDialog(task,mode,papers=selectedPapers){
 activeImport=task;
 task.mode=task.job?.running?'record':mode;
 if(task.mode==='prepare'&&!task.sending){task.papers=new Map(papers);task.reviewed=false}
 const dialog=$('#zotero-dialog');
 if(!dialog.open)dialog.showModal();
 renderImportDialog(task);
 const target=task.mode==='prepare'&&!task.sending?detectImportTarget(task):null;
 await Promise.all([target,readImportJob(task)]);
}
async function submitImport(task){
 if(!canSubmitImport(task))return;
 const previousId=task.job?.id;
 const body={paper_ids:[...task.papers.keys()],retry_uncertain:needsReview(task)&&task.reviewed};
 if(task===zotero)body.target_id=task.targetId;
 task.sending=true;task.submitError='';
 renderImportDialog(task);updatePaperSelection();
 try{
  const job=await api('/'+task.kind+'/import',{method:'POST',body});
  task.mode='record';
  for(const id of body.paper_ids)task.reviewIds.delete(id);
  writeImportJob(task,job);
  if(activeImport===task&&$('#zotero-dialog').open)$('#zotero-title').focus({preventScroll:true});
  if(job.running)await readImportJob(task);
 }catch(err){
  task.connection=null;
  task.submitError=err.message+' 请重新检测保存位置后再确认。';
  if(/未确认|不确定|uncertain/i.test(err.message))for(const id of body.paper_ids)task.reviewIds.add(id);
  await readImportJob(task);
  if(task.job?.id&&task.job.id!==previousId)task.mode='record';
 }finally{
  task.sending=false;renderImportDialog(task);updatePaperSelection();
 }
}
function renderLibrary(){const p=state.status.profile;
 $('#main').innerHTML=heading('你的研究，从这里开始','本机文献只读同步。标题、摘要、标签与收藏时间共同形成推荐画像。',false)+jobBanner()+
 `<section class="panel"><h2>Zotero Library</h2><p>已连接 ${p.count} 篇文献，${p.abstract_count} 篇含摘要。当前选用 ${p.selected_count} 篇参与排序。</p><div class="form-actions"><button class="button primary" id="refresh-library">↻ 重新读取本机文献库</button><button class="button" data-import="library">导入 JSON / BibTeX</button><button class="button" data-go="settings">连接设置</button></div><p>最近读取：${p.synced_at?esc(new Date(p.synced_at).toLocaleString('zh-CN')):'尚未同步'}</p></section>
 <section class="panel"><h2>研究集合</h2><p>勾选集合后保存。全部取消表示使用全库，选择父集合时包含子集合。</p><div class="collection-grid">${p.collections.map(c=>`<label class="collection"><input type="checkbox" name="collection" value="${c.id}" ${state.status.settings.collection_ids.includes(c.id)?'checked':''}><div>${esc(c.name)}<small>${esc(c.path)}</small></div><span>${c.count}</span></label>`).join('')||'<p>文件导入模式使用整份文献文件。</p>'}</div><div class="form-actions"><button class="button primary" id="save-collections">保存推荐范围</button><button class="button" id="all-collections">使用全库</button></div></section>
 <section class="panel"><h2>最近收藏</h2>${p.recent.map(x=>`<div class="recent-item">${esc(x.title)}<small>${esc(x.added||'文件导入')}</small></div>`).join('')}</section>`;
}
const fileSize=bytes=>bytes>=1048576?(bytes/1048576).toFixed(1)+' MB':Math.max(1,Math.round((bytes||0)/1024))+' KB';
function searchPanel(){
 const days=state.history.days.map(d=>d.day),first=days[days.length-1]||'',last=days[0]||'',s=state.search;
 const range=`min="${esc(first)}" max="${esc(state.status.today)}"`;
 return `<form id="archive-search" class="panel archive-search"><div class="archive-fields"><label class="field">开始日期<input type="date" name="start" value="${esc(s.start)}" ${range}></label><label class="field">结束日期<input type="date" name="end" value="${esc(s.end)}" ${range}></label><label class="field grow">关键词<input name="q" value="${esc(s.q)}" placeholder="标题、摘要、作者或 arXiv ID，可留空"></label><button class="button primary" type="submit">检索</button></div><small class="field-note">${days.length?`已归档 ${days.length} 天（${esc(first)} 至 ${esc(last)}）。只填一个日期即查看当天；日期都留空则在全部归档中按关键词检索。`:'还没有每日归档。'}</small></form>`+
  (s.truncated?`<div class="notice">结果较多，仅显示最近的 ${number(state.papers.length)} 篇。请缩小日期范围或增加关键词。</div>`:'');
}
function cleanupSummary(){
 const {before,plan,running}=state.cleanup;
 if(running)return '正在清理…';
 if(!before)return '选择日期后，这里会先列出将被删除的内容。';
 if(!plan||plan.before!==before)return '正在统计…';
 if(!plan.days.length)return before+' 之前没有记录。';
 const parts=[[plan.daily,'条每日论文记录'],[plan.papers,'篇只出现在这些日期的论文'],[plan.runs,'次同步记录'],[plan.records,'条流程与 Idea 记录'],[plan.exports,'个 Markdown 导出文件']]
  .filter(([count])=>count).map(([count,label])=>number(count)+' '+label);
 return `将删除 ${plan.days.length} 天（${plan.days[0]} 至 ${plan.days[plan.days.length-1]}）的记录：${parts.join('、')}。`+(plan.kept?`另有 ${number(plan.kept)} 篇已收藏或标为精读的论文会保留在对应清单中。`:'');
}
function updateCleanup(){
 if(!$('#cleanup-plan'))return;
 const {before,plan,running}=state.cleanup;
 $('#cleanup-plan').textContent=cleanupSummary();
 $('#cleanup-submit').disabled=Boolean(running||!plan||plan.before!==before||!plan.days.length);
}
function storagePanel(){
 const s=state.status.settings,db=state.history.storage;
 return `<section class="panel"><h2>本地存储与清理</h2><p>每天的论文、排序依据、同步记录、Idea 与导出都保存在本机 SQLite 数据库 <code>${esc(db?.path||'data/papers.sqlite')}</code>（${fileSize(db?.bytes)}），刷新页面或重启服务后仍可按日期回看。</p>
 <form id="cleanup-form" class="archive-fields"><label class="field">删除这一天之前的全部记录<input type="date" name="before" required value="${esc(state.cleanup.before)}" max="${esc(state.status.today)}"></label><button class="button" id="cleanup-submit" type="submit" disabled>清理记录</button></form><p class="cleanup-plan" id="cleanup-plan" role="status"></p>
 <form id="retention-form" class="archive-fields"><label class="field">自动清理：只保留最近几天<input type="number" name="retention_days" min="0" max="3650" step="1" required value="${Number(s.retention_days||0)}"></label><button class="button" type="submit">保存</button></form><small class="field-note">${s.retention_days?`已开启：保留含今天在内的最近 ${s.retention_days} 天，服务运行时每天自动删除更早的记录。`:'填 0 表示不自动清理。'}收藏和精读论文始终保留。</small></section>`;
}
function renderHistory(){
 const days=new Map(state.history.days.map(x=>[x.day,x.count]));state.history.runs.forEach(r=>{if(!days.has(r.day))days.set(r.day,0)});
 $('#main').innerHTML=heading('研究的轨迹，每天都在','按日期回看推荐结果，阅读状态与收藏会持续保留。',false)+storagePanel()+`<section class="panel"><h2>每日记录</h2>${[...days].sort((a,b)=>b[0].localeCompare(a[0])).map(([day,count])=>{const r=state.history.runs.find(x=>x.day===day);return `<div class="history-row"><div><strong>${esc(day)}</strong><p>${r?esc(({ok:'同步完成',partial:'部分完成',error:'同步失败',running:'同步中',interrupted:'上次同步被中断'})[r.status]||r.status):'手动导入记录'}</p></div><span class="history-count">${count} 篇论文</span><button class="button small" data-day="${day}">查看当日记录</button></div>${r?`<details><summary>来源与同步详情</summary><pre>${esc(JSON.stringify(r.report,null,2))}</pre></details>`:''}`}).join('')||'<div class="empty">首次同步后，这里会出现每日记录。</div>'}</section>`;
}
function renderSettings(){const s=state.status.settings;
 $('#main').innerHTML=heading('让工作台更懂你的研究','配置研究方向、文献库、论文来源和每日流程的运行时间。',false)+`<form id="settings-form">
 <section class="panel"><h2>研究方向</h2><p>选中的方向优先参与论文排序和 Idea 提炼。全部取消可关闭方向加分。</p>
 <fieldset class="focus-options"><legend>优先研究方向</legend>${Object.entries(focusLabels).map(([id,label])=>`<label class="checkbox-line"><input type="checkbox" name="focus_domains" value="${id}" ${focusDomains(s).includes(id)?'checked':''}>${label}</label>`).join('')}</fieldset>
 <label class="field focus-notes">Idea 研究偏好（可选）<textarea name="focus_notes" maxlength="2000" rows="3" placeholder="例如：优先考虑可在单卡上验证的视觉语言动作模型实验。">${esc(s.focus_notes)}</textarea><small>用于生成与评审 Idea，最多 2000 字。</small></label></section>
 <section class="panel"><h2>文献库与网络</h2><div class="form-grid"><label class="field full">Zotero 数据库路径<input name="zotero_path" value="${esc(s.zotero_path)}"><small>仅读取元数据。使用独立快照，不修改 Zotero 原库和 PDF。</small></label><label class="field">文献来源<select class="select" name="library_mode"><option value="local">本机 Zotero 数据库</option><option value="import">导入的 JSON / BibTeX</option></select></label><label class="field">网络代理<input name="proxy" value="${esc(s.proxy)}"><small>system：使用 macOS 系统代理；留空：使用环境代理或直连。</small></label></div></section>
 <section class="panel"><h2>论文来源</h2><div class="form-grid"><div class="field full"><span>自动同步来源</span><div class="form-actions" style="margin:0">${Object.entries(sourceNames).map(([key,n])=>`<label class="checkbox-line"><input type="checkbox" name="source" value="${key}" ${s.sources.includes(key)?'checked':''}>${n}</label>`).join('')}</div><small>Scholar 同步读取 data/scholar-inbox 中的提醒邮件及导出文件；没有官方 daily feed。</small></div><label class="field full">arXiv 分类<input name="categories" value="${esc(s.categories.join(', '))}"><small>逗号分隔。例如 cs.AI、cs.CV、cs.LG、cs.CL、cs.RO。</small></label><label class="field">arXiv 回溯天数<input name="lookback_days" type="number" min="1" max="14" value="${s.lookback_days}"></label><label class="field">arXiv 每次抓取上限<input name="arxiv_limit" type="number" min="10" max="5000" value="${s.arxiv_limit}"></label></div></section>
 <section class="panel"><h2>推荐偏好</h2><div class="form-grid"><label class="field">排序方式<select name="ranking" class="select"><option value="tfidf">本地 TF-IDF · 词汇相关性</option><option value="semantic">本地语义模型 · 需额外安装</option></select><small>结合最近收藏权重与最相近的参考论文。相关分不是概率。</small></label><label class="field">本地语义模型<input name="semantic_model" value="${esc(s.semantic_model)}"><small>首次使用需下载模型；安装命令见 README。</small></label><label class="field">推荐最低分<input name="min_score" type="number" min="0" max="100" step="0.1" value="${s.min_score}"></label><label class="field">每日推荐最多篇数<input name="top_k" type="number" min="1" max="500" value="${s.top_k}"></label><label class="field">重点关键词<input name="keywords" value="${esc(s.keywords.join(', '))}" placeholder="如 multimodal, reasoning"><small>命中关键词加分，仍以文献库匹配为主。</small></label><label class="field">排除关键词<input name="excluded_keywords" value="${esc(s.excluded_keywords.join(', '))}"></label></div></section>
 <section class="panel"><h2>OpenAI 兼容接口</h2><p>用模型解读候选论文，并给出中文摘要和研究相关性说明。关闭时仍可抓取、排序与阅读。</p><div class="form-grid"><label class="checkbox-line"><input type="checkbox" name="llm_enabled" ${s.llm_enabled?'checked':''}>对每日推荐启用 AI 解读</label><label class="field">每天最多解读篇数<input name="llm_limit" type="number" min="1" max="50" value="${s.llm_limit||5}"></label><label class="field full">Base URL<input name="llm_base_url" value="${esc(s.llm_base_url||'http://127.0.0.1:8003/v1')}"></label><label class="field">Model<input name="llm_model" value="${esc(s.llm_model||'gpt-6.2-sol-high')}"></label><label class="field">Reasoning effort<select name="llm_reasoning_effort" class="select"><option value="high">high</option><option value="medium">medium</option><option value="low">low</option><option value="">不传入</option></select></label><label class="field full">API key<input id="llm-api-key" type="password" autocomplete="new-password" placeholder="留空保留现有密钥"><small>密钥保存在本机 data/secrets.json，不会通过 API 返回。环境变量 DAILY_PAPER_API_KEY 优先。</small></label></div><div class="form-actions"><button type="button" id="test-llm" class="button">测试已保存的接口</button><small id="llm-test-result"></small></div></section>
 <section class="panel"><h2>每日自动流程</h2><div class="form-grid"><label class="checkbox-line"><input type="checkbox" name="auto_sync" ${s.auto_sync?'checked':''}>自动运行每日完整流程</label><label class="field">运行时间（小时）<input name="sync_hour" type="number" min="0" max="23" value="${s.sync_hour}"></label><label class="field">时区<input name="timezone" value="${esc(s.timezone)}"></label><div class="field"><small>按所选时区每天运行一次。启动时若已过运行时间，会补跑当天。电脑休眠或服务关闭期间不会运行。</small></div></div></section><div class="form-actions"><button type="submit" class="button primary">保存设置</button><button type="button" class="button" data-workflow>按已保存设置运行流程</button></div></form>`;
 for(const key of ['library_mode','ranking','llm_reasoning_effort'])if($(`[name="${key}"]`))$(`[name="${key}"]`).value=s[key]??'';
}
function render(){const views={library:renderLibrary,history:()=>{renderHistory();updateCleanup()},settings:renderSettings,ideas:renderIdeas,stats:renderStats};(views[state.view]||renderFeed)();updateControls()}
function detail(id){const p=state.papers.find(p=>p.id===id);if(!p)return;
 const match=(p.evidence.matched_focus||[]).map(id=>focusLabels[id]).filter(Boolean);
 const focus=match.length?`<p class="status-note">命中优先方向：${esc(match.join('、'))} · 基础分 ${Number(p.evidence.base_score).toFixed(1)} · 方向加分 ${Number(p.evidence.focus_boost).toFixed(1)}</p>`:'';
 $('#paper-detail').innerHTML=`<button class="dialog-close" aria-label="关闭详情" id="close-dialog">×</button><div class="paper-top">${sourceBadges(p)}</div><div class="paper-fields"><span>领域</span>${fieldBadges(p)}</div><h2 class="detail-title">${esc(p.title)}</h2><p class="authors" style="white-space:normal">${esc((p.authors||[]).join(', '))} · ${esc(p.published||'日期未知')}</p><div class="detail-actions"><a class="button primary" href="${safeUrl(p.url)}" target="_blank" rel="noreferrer">打开原文</a>${p.pdf?`<a class="button" href="${safeUrl(p.pdf)}" target="_blank" rel="noreferrer">阅读 PDF</a>`:''}${Object.entries(p.links||{}).map(([s,u])=>`<a class="button" href="${safeUrl(u)}" target="_blank" rel="noreferrer">${sourceNames[s]||esc(s)}</a>`).join('')}</div>
 ${p.analysis?`<section class="detail-section"><h3>AI 中文解读</h3><p class="detail-abstract">${esc(p.analysis.summary_zh)}</p><p class="detail-abstract">${esc(p.analysis.relevance_reason)}</p><p class="status-note">由 ${esc(p.analysis.model)} 基于摘要生成 · AI 评价 ${esc(p.analysis.relevance_score)}/100 · ${esc(p.analysis.caveat||'请结合原文判断。')}</p></section>`:''}
 <section class="detail-section"><h3>论文摘要</h3><p class="detail-abstract">${esc(p.abstract||'暂无摘要')}</p></section><section class="detail-section"><h3>为什么与你相关 · ${p.score.toFixed(1)} 分</h3><p class="status-note">${p.evidence.method==='semantic'?'语义与词汇混合匹配':'TF-IDF 词汇匹配'} · 参考 ${p.evidence.corpus_size||0} 篇文献 · 相关分是排序指标，不是概率。</p>${focus}${(p.evidence.matches||[]).map(m=>`<div class="detail-match">${m.url?`<a href="${safeUrl(m.url)}" target="_blank" rel="noreferrer">${esc(m.title)}</a>`:esc(m.title)}<span>与这篇 Zotero 文献的相似度指标 ${m.similarity.toFixed(1)}</span></div>`).join('')}<div class="topic-tags">${(p.evidence.terms||[]).map(t=>`<span>${esc(t)}</span>`).join('')}</div></section>`;
 $('#paper-dialog').showModal();
}
async function startWorkflow(repair=false){
 if(loadingView||state.startingWorkflow||state.startingIdeas||state.status.workflow?.running||state.ideaJob?.running||state.status.job.running)return;
 if(repair&&!selectedWorkflow()?.repair_stage)return;
 state.startingWorkflow=true;
 startRevision++;
 updateControls();
 try{
  const result=await api('/workflow',{method:'POST',body:{day:state.day,repair}});
  state.status.workflow=result.workflow;
  if(result.workflow.day===state.day)state.dayWorkflow=result.workflow;
  renderWorkflow();
  toast(result.reused?'已连接到正在运行的每日流程':repair?'流程修复已启动':'每日流程已启动');
  if(!result.workflow.running)await load({preserveEdits:true});
 }catch(error){toast(error.message)}
 finally{state.startingWorkflow=false;updateControls()}
}
async function submitSearch(e){
 e.preventDefault();
 const data=new FormData(e.target);
 let start=String(data.get('start')||''),end=String(data.get('end')||'');
 if(!start||!end)start=end=start||end;
 if(start>end)[start,end]=[end,start];
 const q=String(data.get('q')||'').trim();
 if(!q&&!start){toast('请选择日期或输入关键词');return}
 Object.assign(state.search,{q,start,end});state.limit=30;state.filter='all';
 window.history.pushState(null,'',hashFor());
 try{await load()}catch(err){toast(err.message)}
}
async function runCleanup(e){
 e.preventDefault();
 const plan=state.cleanup.plan;
 if(!plan?.days.length||plan.before!==state.cleanup.before)return;
 if(!confirm(`删除 ${plan.before} 之前 ${plan.days.length} 天的全部记录？此操作无法撤销。`))return;
 state.cleanup.running=true;updateCleanup();
 try{
  const result=await api('/archive/cleanup',{method:'POST',body:{before:plan.before}});
  state.cleanup.before='';state.cleanup.plan=null;
  toast(`已清理 ${result.days.length} 天的记录，本地数据库现为 ${fileSize(result.storage.bytes)}`);
  await load();
 }catch(err){toast(err.message)}
 finally{state.cleanup.running=false;updateCleanup()}
}
async function saveRetention(e){
 e.preventDefault();
 const days=Number(new FormData(e.target).get('retention_days'));
 if(days&&!confirm(`开启后会自动删除最近 ${days} 天以前的每日记录（收藏和精读论文保留）。继续？`))return;
 try{
  await api('/settings',{method:'PUT',body:{...state.status.settings,retention_days:days}});
  await load();toast(days?`已开启自动清理，保留最近 ${days} 天`:'已关闭自动清理');
 }catch(err){toast(err.message)}
}
async function saveSettings(e){e.preventDefault();const form=e.target;const data=new FormData(form);const s={...state.status.settings};
 for(const k of ['zotero_path','library_mode','ranking','semantic_model','timezone','proxy','llm_base_url','llm_model','llm_reasoning_effort'])s[k]=data.get(k);
 for(const k of ['categories','keywords','excluded_keywords'])s[k]=String(data.get(k)).split(/[,，\n]/).map(x=>x.trim()).filter(Boolean);
 for(const k of ['min_score','top_k','lookback_days','arxiv_limit','sync_hour','llm_limit'])s[k]=Number(data.get(k));
 s.focus_domains=data.getAll('focus_domains');s.focus_notes=String(data.get('focus_notes')||'').trim();
 s.auto_sync=data.has('auto_sync');s.llm_enabled=data.has('llm_enabled');s.sources=data.getAll('source');
 try{await api('/settings',{method:'PUT',body:s});const key=$('#llm-api-key').value;if(key)await api('/llm/key',{method:'PUT',body:{api_key:key}});state.status.settings=s;toast('设置已保存；下一次同步会应用推荐参数');await load()}catch(e){toast(e.message)}
}
document.addEventListener('click',async e=>{
 const t=e.target.closest('button,a');if(!t)return;
 try{
 if(t.dataset.exportMd!==undefined)await exportMarkdown(t);
 if(t.dataset.generateIdeas!==undefined)await generateIdeas(t);
 if(t.dataset.view)await navigate(t.dataset.view);
 if(t.dataset.go)await navigate(t.dataset.go);
 if(t.id==='zotero-clear'){selectedPapers.clear();updatePaperSelection()}
 if(t.id==='mark-deep'&&!markingDeep){
  markingDeep=true;updatePaperSelection();
  try{
   const result=await api('/paper-state/batch',{method:'PATCH',body:{paper_ids:[...selectedPapers.keys()],deep_read:true}});
   await load({preserveEdits:true});toast('已标记 '+number(result.updated)+' 篇精读论文');
  }finally{markingDeep=false;updatePaperSelection()}
 }
 if(t.id==='zotero-open'||t.id==='zotero-recent')await openImportDialog(zotero,t.id==='zotero-open'?'prepare':'record');
 if(t.id==='reminders-recent')await openImportDialog(reminders,'record');
 if(t.id==='reminders-open'&&!reminders.starting&&!reminders.sending){
  reminders.starting=true;updatePaperSelection();
  try{
   await openImportDialog(reminders,'prepare');
   if(canSubmitImport(reminders))await submitImport(reminders);
  }finally{reminders.starting=false;renderImportDialog(reminders);updatePaperSelection()}
 }
 if(t.id==='zotero-detect')await detectImportTarget(activeImport);
 if(t.id==='zotero-reload')await readImportJob(activeImport);
 if(t.id==='zotero-confirm')await submitImport(activeImport);
 if(t.id==='zotero-retry'){
  const retry=new Map(unfinishedPapers(activeImport).map(row=>[row.id,row.title||row.id]));
  for(const [id,title] of retry)selectedPapers.set(id,title);
  updatePaperSelection();$('#zotero-title').focus();await openImportDialog(activeImport,'prepare',retry);
 }
 if(t.dataset.statsMetric){
  activity.metric=t.dataset.statsMetric;
  renderStats();
  $('[data-stats-metric="'+activity.metric+'"]').focus({preventScroll:true});
 }
 if(t.dataset.statsDate)selectActivityDay(t);
 if(t.id==='retry-stats')await load();
 if(t.dataset.day){state.day=t.dataset.day;await navigate('all')}
 if(t.hasAttribute('data-workflow'))await startWorkflow();
 if(t.hasAttribute('data-workflow-repair'))await startWorkflow(true);
 if(t.dataset.import)$('#'+t.dataset.import+'-file').click();
 if(t.dataset.relevance){
  const id=t.dataset.relevance;const expanded=!state.expandedReasons.has(id);
  if(expanded)state.expandedReasons.add(id);else state.expandedReasons.delete(id);
  t.closest('.match-hint').classList.toggle('expanded',expanded);
  t.setAttribute('aria-expanded',String(expanded));t.textContent=expanded?'收起解读':'展开完整解读';
 }
 if(t.dataset.detail)detail(t.dataset.detail);
 if(t.id==='close-dialog')$('#paper-dialog').close();
 if(t.dataset.filter){state.filter=t.dataset.filter;state.limit=30;render()}
 if(t.id==='load-more'){state.limit+=30;renderCards()}
 if(t.dataset.action){
  const id=t.dataset.id,key=t.dataset.action,paper=state.papers.find(row=>row.id===id);
  if(!paper||t.disabled)return;
  const value=!paper[key];t.disabled=true;
  await api('/paper-state?id='+encodeURIComponent(id),{method:'PATCH',body:{[key]:value}});
  const current=state.papers.find(row=>row.id===id);
  if(current&&$('#paper-list')){
   current[key]=value;
   if((state.view==='saved'&&!current.saved)||(state.view==='deep'&&!current.deep_read))state.papers=state.papers.filter(row=>row.id!==id);
   render();
  }
 }
 if(t.id==='refresh-library'){t.dataset.pending='true';t.disabled=true;toast('正在读取本机 Zotero…');try{await api('/library/sync',{method:'POST'});await load();toast('文献库已更新')}finally{delete t.dataset.pending;updateControls()}}
 if(t.id==='save-collections'||t.id==='all-collections'){const s={...state.status.settings,collection_ids:t.id==='all-collections'?[]:[...document.querySelectorAll('[name=collection]:checked')].map(x=>Number(x.value))};await api('/settings',{method:'PUT',body:s});await load();toast('推荐范围已保存，下次同步应用')}
 if(t.id==='test-llm'){t.disabled=true;$('#llm-test-result').textContent='测试中…';const result=await api('/llm/test',{method:'POST'});$('#llm-test-result').textContent=result.message;t.disabled=false}
 }catch(err){toast(err.message);t.disabled=false}
});
document.addEventListener('input',e=>{const edited=e.target.closest('#settings-form, .collection-grid');if(edited)edited.dataset.unsaved='true';if(e.target.id==='search'){state.query=e.target.value;state.limit=30;renderCards()}});
document.addEventListener('change',async e=>{
 const t=e.target;
 try{
 if(t.id==='day-input'&&t.value){state.day=t.value;state.exportResult=null;await load()}
 if(t.form?.id==='cleanup-form'&&t.name==='before'){
  const before=t.value;state.cleanup.before=before;state.cleanup.plan=null;updateCleanup();
  if(before){
   try{const plan=await api('/archive/cleanup?before='+before);if(state.cleanup.before===before){state.cleanup.plan=plan;updateCleanup()}}
   catch(err){state.cleanup.before='';updateCleanup();throw err}
  }
 }
 if(t.id==='sort'){state.sort=t.value;renderCards()}
 if(t.hasAttribute('data-zotero-paper')){selectPaper(t,t.checked);updatePaperSelection()}
 if(t.id==='zotero-all'){
  for(const box of document.querySelectorAll('[data-zotero-paper]'))selectPaper(box,t.checked);
  updatePaperSelection();
 }
 if(t.id==='zotero-collection'){zotero.targetId=t.value;renderImportDialog(zotero)}
 if(t.id==='zotero-reviewed'){activeImport.reviewed=t.checked;$('#zotero-confirm').disabled=!canSubmitImport(activeImport)}
 if(['stats-mode','stats-range','stats-year','stats-month'].includes(t.id)){
  if(!t.reportValidity())return;
  if(t.id==='stats-mode')activity.mode=t.value;
  if(t.id==='stats-range')activity.days=Number(t.value);
  if(t.id==='stats-year')activity.year=Number(t.value);
  if(t.id==='stats-month')activity.month=t.value;
  await load();
  if(document.activeElement===document.body)document.getElementById(t.id)?.focus({preventScroll:true});
 }
 if(t.id==='hide-read'){state.hideRead=t.checked;renderCards()}
 if(['library-file','scholar-file'].includes(t.id)&&t.files[0]){const kind=t.id.split('-')[0];const body=new FormData();body.append('file',t.files[0]);const result=await api('/'+kind+'/import'+(kind==='scholar'?'?day='+state.day:''),{method:'POST',body});toast(`已导入 ${result.count} 篇文献`);t.value='';await load()}
 }catch(err){toast(err.message);t.value=''}
});
document.addEventListener('submit',e=>{
 const handlers={'settings-form':saveSettings,'archive-search':submitSearch,'cleanup-form':runCleanup,'retention-form':saveRetention};
 handlers[e.target.id]?.(e);
});
$('#paper-dialog').addEventListener('click',e=>{if(e.target===$('#paper-dialog'))$('#paper-dialog').close()});
$('#zotero-dialog').addEventListener('close',()=>{
 if(document.activeElement===document.body)($('#'+activeImport.kind+'-recent:not([hidden]):enabled')||$('#'+activeImport.kind+'-open:enabled')||$('#zotero-all:enabled'))?.focus({preventScroll:true});
});
function applyHash(){
 const next=readHash();
 if(dayViews.has(next.view))state.day=next.day;
 if(next.view==='search')Object.assign(state.search,{q:next.q,start:next.start,end:next.end});
 return next.view;
}
window.addEventListener('hashchange',()=>{if(location.hash!==hashFor())navigate(applyHash()).catch(e=>toast(e.message))});
state.view=applyHash();
readImportJob(zotero);readImportJob(reminders);
load().catch(e=>{$('#main').innerHTML=`<div class="empty"><h3>暂时无法连接服务</h3><p>${esc(e.message)}</p><button class="button" onclick="location.reload()">重试</button></div>`});
async function pollStatus(){
 if(polling||loadingView||state.startingWorkflow||state.startingIdeas||!state.status)return;
 polling=true;
 const revision=viewRevision;
 const start=startRevision;
 try{
  const before=state.status;
  const wasThinking=state.ideaJob?.running;
  const [status,ideaStatus]=await Promise.all([api('/status'),wasThinking||state.view==='ideas'?api('/ideas/status'):null]);
  if(revision!==viewRevision||start!==startRevision)return;
  state.status=status;
  if(ideaStatus)state.ideaJob=ideaStatus.job||ideaStatus;
  const run=status.workflow;
  if(run?.day===state.day)state.dayWorkflow=run;
  renderWorkflow();updateControls();$('#workflow-poll-error').hidden=true;
  const finished=run?.run_id&&!run.running&&(before.workflow?.running||before.workflow?.run_id!==run.run_id);
  const standalone=!before.workflow?.running&&!run?.running&&!finished;
  const papersFinished=standalone&&before.job.running&&!status.job.running;
  const ideasFinished=standalone&&wasThinking&&!state.ideaJob?.running;
  if(finished||papersFinished||ideasFinished){
   await load({preserveEdits:true});
   toast(finished?`${run.day} 每日流程${runStates[run.status]||''}`:papersFinished?status.job.message:state.ideaJob.error||'Idea 已生成并保存为 Markdown');
  }else{
   const paperMessage=$('#paper-job span:last-child');
   if(paperMessage)paperMessage.textContent=status.job.message;
   const ideaMessage=$('#idea-progress-message');
   if(ideaMessage)ideaMessage.textContent=state.ideaJob.message;
  }
 }catch{$('#workflow-poll-error').hidden=false}
 finally{polling=false}
}
setInterval(pollStatus,2500);
function exportNotice(){
 const kind=state.view==='ideas'?'ideas':'papers';
 const explicit=state.exportResult;
 const result=explicit?.day===state.day&&explicit.kind===kind?explicit:null;
 if(!result)return '';
 return `<div class="export-notice" role="status"><strong>已保存 ${result.count} ${result.kind==='ideas'?'个 Idea':'篇论文'} · ${esc(result.filename)}</strong>${kind==='papers'?`<code>${esc(result.path)}</code>`:''}<a href="${esc(result.download_url)}" download>下载副本</a></div>`;
}
async function exportMarkdown(button){
 const kind=state.view==='ideas'?'ideas':'papers';
 button.dataset.pending='true';button.disabled=true;button.textContent='正在导出…';
 try{
  const result=await api('/export/markdown?day='+state.day+'&kind='+kind,{method:'POST'});
  state.exportResult={...result,day:state.day,kind};render();toast('Markdown 已保存到项目 data/exports/');
 }catch(e){toast(e.message);button.textContent=kind==='ideas'?'导出 Idea .md':'导出当日 .md'}
 finally{delete button.dataset.pending;updateControls()}
}
function ideaProgress(){
 const job=state.ideaJob||{};
 if(state.status.workflow?.running)return '';
 if(job.running&&job.day===state.day)return `<div class="job-banner"><span class="spinner"></span><span id="idea-progress-message">${esc(job.message||'正在提炼研究想法…')}</span></div>`;
 if(job.error&&job.day===state.day)return `<div class="notice">${esc(job.error)}<br>已完成的阶段会保留，可点击「继续提炼」重试。</div>`;
 return '';
}
function renderIdeaCard(idea,record,index){
 const sources=new Map((record.papers||[]).map(p=>[p.id,p]));
 const exp=idea.experiment||{};
 const lines=items=>(items||[]).map(x=>`<li>${esc(x)}</li>`).join('');
 return `<article class="idea-card"><div class="paper-top"><span class="field-badge">${esc(idea.domain)}</span><span class="badge subtle">待验证的研究想法</span><span class="score" title="由模型评估的研究优先级，不代表成功概率">优先级 <strong>${esc(idea.priority)}/5</strong></span></div><h2>${esc(idea.title)}</h2>
 <div class="idea-block"><h3>研究问题</h3><p>${esc(idea.question)}</p></div><div class="idea-block"><h3>核心假设</h3><p>${esc(idea.hypothesis)}</p></div><div class="idea-block"><h3>方法设想</h3><p>${esc(idea.method)}</p></div>
 <div class="idea-block"><h3>论文如何启发这个想法</h3>${(idea.source_evidence||[]).map(e=>{const p=sources.get(e.paper_id);return `<div class="idea-source"><a href="${safeUrl(p?.url||'')}" target="_blank" rel="noreferrer">[${esc(e.paper_id)}] ${esc(p?.title||'来源未找到')}</a><small>${p?.read_level==='metadata'?'题录级依据':'摘要级依据'}</small><p>${esc(e.observation)}</p></div>`}).join('')}</div>
 <details class="idea-experiment" ${index===0?'open':''}><summary>最小验证实验与风险</summary><div class="idea-experiment-grid"><div><h3>实验设置</h3><p>${esc(exp.setup)}</p></div><div><h3>简单基线与公平比较</h3><ul>${lines(exp.baselines)}</ul></div><div><h3>评价指标</h3><ul>${lines(exp.metrics)}</ul></div><div><h3>支持假设的条件</h3><p>${esc(exp.success_criterion)}</p></div><div><h3>推翻假设的条件</h3><p>${esc(exp.refutation_criterion||'需在预实验中补充证伪条件。')}</p></div><div><h3>资源计划</h3><p>${esc(exp.resource_plan)}</p></div></div><div class="idea-block"><h3>主要风险</h3><ul>${lines(idea.risks)}</ul></div></details>
 <div class="idea-block"><h3>还需要查新的问题</h3><p>${esc(idea.novelty_check)}</p></div>${idea.review_notes?.length?`<div class="idea-review"><strong>审阅记录</strong><ul>${lines(idea.review_notes)}</ul></div>`:''}</article>`;
}
function renderIdeas(){
 const record=state.ideaRecord;const job=state.ideaJob||{};const busy=job.running;
 const action=job.error&&job.day===state.day?'继续提炼':record?'重新提炼':'提炼当日 Idea';
 $('#main').innerHTML=heading('从论文到研究想法','从当天推荐中寻找方法联系，形成有来源、有验证路径的研究假设。')+exportNotice()+jobBanner()+ideaProgress()+
 `<section class="panel idea-intro"><div><h2>${record?'当天的研究线索':'让今天的阅读形成下一步问题'}</h2><p>${record?esc(record.overview):'模型会先阅读当天推荐论文的摘要，再生成想法并单独审阅，检查证据、简单基线和证伪条件。'}</p><div class="topic-tags"><span>论文来源</span><span>研究假设</span><span>最小实验</span><span>独立审阅</span></div></div><button class="button primary" id="generate-ideas" data-generate-ideas data-label="${action}" ${busy?'disabled':''}>${busy?'正在提炼…':action}</button></section>`+
 (record?`<p class="idea-meta">${esc(record.day)} · ${record.papers?.length||0} 篇来源 · ${record.review_summary?.length?'已审阅':'已保存'}${record.export?.download_url?` · <a href="/api/export/markdown?day=${encodeURIComponent(state.day)}&amp;kind=ideas" download>下载 Idea Markdown</a>`:''}</p>${(record.ideas||[]).map((idea,i)=>renderIdeaCard(idea,record,i)).join('')}${record.review_summary?.length?`<section class="panel"><h2>整体审阅</h2><ul class="idea-summary">${record.review_summary.map(x=>`<li>${esc(x)}</li>`).join('')}</ul></section>`:''}<p class="status-note">这些是基于当前论文摘要形成的研究提案；实验尚未运行，创新性仍需外部文献查新。已生成结果保存在本机，Markdown 文件名为 ${esc(state.day)}_ideas.md。</p>`:
 `<div class="empty"><h3>${busy?'正在从论文中寻找研究机会':'这一天还没有生成 Idea'}</h3><p>${busy?'任务已在后台运行，完成后页面会自动更新。':'点击「提炼当日 Idea」开始。'}生成成功后自动保存到<br><code>data/exports/${esc(state.day)}_ideas.md</code></p></div>`);
}
async function generateIdeas(button){
 if(state.status.workflow?.running||state.startingWorkflow||state.startingIdeas||state.ideaJob?.running)return;
 const day=state.day;
 state.startingIdeas=true;startRevision++;
 button.dataset.pending='true';updateControls();
 try{
  const force=!!state.ideaRecord&&!(state.ideaJob?.error&&state.ideaJob.day===state.day);
  const result=await api('/ideas',{method:'POST',body:{day:state.day,force}});
  state.ideaJob=result.job||{running:result.started,day:state.day,message:'正在读取推荐论文'};
  if(state.day===day&&state.view==='ideas'){if(result.record)state.ideaRecord=result.record;render()}
 toast(result.cached?'已读取保存的 Idea':'已开始提炼，阶段完成后会自动保存');
 }catch(e){toast(e.message)}
 finally{state.startingIdeas=false;delete button.dataset.pending;updateControls()}
}

function incompleteUsage(record){return Boolean(record.unreported_calls||record.unmetered_runs)}
function activityValue(day,key){
 if(key==='tokens'&&incompleteUsage(day))return day.tokens?`已记录 ${number(day.tokens)} tokens（部分用量未知）`:'用量未知';
 return `${number(day[key])} ${activityMetrics[key].unit}`;
}
function activityDayDetails(day){
 const entries=Object.entries(activityMetrics).map(([key,metric])=>`<div><dt>${metric.label}</dt><dd>${activityValue(day,key)}</dd></div>`).join('');
 const archived=day.papers||state.history.days.some(row=>row.day===day.date);
 const coverage=[];
 if(day.unreported_calls)coverage.push(`${number(day.unreported_calls)} 次请求未返回用量`);
 if(day.unmetered_runs)coverage.push(`${number(day.unmetered_runs)} 次流程缺少用量记录`);
 if(day.estimated_calls)coverage.push(`${number(day.estimated_calls)} 次请求使用估算值`);
 return `<div class="day-detail-heading"><h3>${esc(dateLabel(day.date))}</h3>${archived?`<button class="button small" data-day="${esc(day.date)}">查看当日论文</button>`:''}</div><dl class="day-metrics">${entries}</dl>${coverage.length?`<p class="stats-caption">${coverage.join(' · ')}</p>`:''}`;
}
function activityCalendar(report){
 const days=report.days,key=activity.metric;
 const monthly=report.range.mode==='month';
 const first=new Date(days[0].date+'T00:00:00Z');
 const offset=(first.getUTCDay()+6)%7;
 const weeks=Math.ceil((days.length+offset)/7);
 // Use ranks of distinct positive values so a single expensive run cannot hide quieter days.
 const positive=[...new Set(days.map(d=>d[key]).filter(v=>v>0))].sort((a,b)=>a-b);
 const levels=new Map(positive.map((v,i)=>[v,Math.ceil(4*(i+1)/positive.length)]));
 const weekdays=['一','二','三','四','五','六','日'].map((label,i)=>{
  const place=monthly?`grid-row:1;grid-column:${i+1}`:`grid-row:${i+2};grid-column:1`;
  return `<span class="calendar-weekday" style="${place}">${monthly||i%2===0?label:''}</span>`;
 }).join('');
 let lastMonthColumn=-3;
 const months=[],cells=[];
 for(const [i,day] of days.entries()){
  const pos=offset+i,week=Math.floor(pos/7),weekday=pos%7;
  const column=monthly?weekday+1:week+2;
  const row=monthly?week+2:weekday+2;
  if(!monthly&&(i===0||day.date.endsWith('-01'))&&column-lastMonthColumn>=3&&(i===0||column<=weeks)){
   months.push(`<span class="calendar-month" style="grid-column:${column};grid-row:1">${Number(day.date.slice(5,7))}月</span>`);
   lastMonthColumn=column;
  }
  const unknown=key==='tokens'&&incompleteUsage(day)&&!day.tokens;
  const level=unknown?'unknown':(levels.get(day[key])||0);
  const selected=activity.selected===day.date;
  const label=`${day.date} · ${activityMetrics[key].label} · ${activityValue(day,key)}`;
  cells.push(`<button type="button" class="calendar-cell" data-stats-date="${esc(day.date)}" data-level="${level}" style="grid-column:${column};grid-row:${row}" aria-pressed="${selected}" tabindex="${selected?'0':'-1'}" title="${esc(label)}" aria-label="${esc(label)}">${monthly?Number(day.date.slice(8)):''}</button>`);
 }
 return `<div class="calendar-scroll" id="calendar-scroll" data-range="${esc(report.range.start)}"><div class="calendar-grid${monthly?' month-calendar':''}" role="group" aria-label="${activityMetrics[key].label}日历，方向键移动，回车查看当日明细" style="--weeks:${weeks}">${weekdays}${months.join('')}${cells.join('')}</div></div>`;
}
function statsRangeControls(today){
 const modes={year:'按年',month:'按月',rolling:'最近天数'};
 const modeSelect=`<label class="stats-range">统计时段 <select class="select" id="stats-mode">${Object.entries(modes).map(([key,label])=>`<option value="${key}" ${key===activity.mode?'selected':''}>${label}</option>`).join('')}</select></label>`;
 let period;
 if(activity.mode==='year'){
  const year=Number(today.slice(0,4));
  period=`<label class="stats-range">年份 <input class="stats-period" type="number" id="stats-year" min="1" max="${year}" required value="${activity.year||year}"></label>`;
 }else if(activity.mode==='month'){
  const current=today.slice(0,7);
  period=`<label class="stats-range">月份 <input class="stats-period" type="month" id="stats-month" min="0001-01" max="${esc(current)}" required value="${esc(activity.month||current)}"></label>`;
 }else{
  period=`<label class="stats-range">范围 <select class="select" id="stats-range">${[90,180,365].map(d=>`<option value="${d}" ${d===activity.days?'selected':''}>最近 ${d} 天</option>`).join('')}</select></label>`;
 }
 return `<div class="stats-range-controls">${modeSelect}${period}</div>`;
}
function statsSummary(rows){return `<dl class="stats-summary">${rows.map(([label,value,unit])=>`<div><dt>${label}</dt><dd>${number(value)}<small>${unit}</small></dd></div>`).join('')}</dl>`}
function renderStats(){
 const report=activity.report;
 const rangeSelect=statsRangeControls(state.status.today);
 const title=`<div class="page-heading stats-heading"><div><h1>研究统计</h1><p>回顾每天的论文发现、阅读记录与模型用量。</p></div>${rangeSelect}</div>`;
 if(activity.error||!report?.days?.length){
  $('#main').innerHTML=title+`<div class="empty"><h3>暂时无法读取统计</h3><p>${esc(activity.error||'所选时段缺少日历数据。')}</p><button class="button" id="retry-stats">重新加载</button></div>`;
  return;
 }
 const {range,period,totals,domains,notes}=report;
 const oldScroll=$('#calendar-scroll');
 const scrollLeft=oldScroll?.dataset.range===range.start?oldScroll.scrollLeft:null;
 const oldFocus=document.activeElement?.dataset.statsDate;
 const notesOpen=$('#stats-notes')?.open;
 const selected=report.days.find(d=>d.date===activity.selected)||report.days.at(-1);
 activity.selected=selected.date;
 const metric=activityMetrics[activity.metric];
 const controls=Object.entries(activityMetrics).map(([key,item])=>`<button type="button" class="chip${activity.metric===key?' active':''}" data-stats-metric="${key}" aria-pressed="${activity.metric===key}">${item.label}</button>`).join('');
 const legend=[0,1,2,3,4].map(level=>`<i data-level="${level}"></i>`).join('');
 const unknownLegend=activity.metric==='tokens'&&report.days.some(d=>incompleteUsage(d)&&!d.tokens)?'<i data-level="unknown"></i> 未知':'';
 const bars=domains.filter(d=>d.count>0).map(d=>`<li><span>${esc(d.label)}</span><span class="domain-track" aria-hidden="true"><i style="width:${Math.min(100,100*d.count/Math.max(1,totals.papers))}%"></i></span><strong>${number(d.count)} 篇</strong></li>`).join('');
 const missing=[];
 if(period.unreported_calls)missing.push(`${number(period.unreported_calls)} 次请求未返回用量`);
 if(period.unmetered_runs)missing.push(`${number(period.unmetered_runs)} 次流程缺少用量记录`);
 if(period.estimated_calls)missing.push(`${number(period.estimated_calls)} 次估算`);
 $('#main').innerHTML=title+`<section class="panel activity-panel"><div class="activity-heading"><h2>每日活动</h2><span>${esc(range.start)} 至 ${esc(range.end)}</span></div>
  <div class="activity-choices" role="group" aria-label="日历指标">${controls}</div><p class="stats-caption">${metric.basis}</p>
  ${activityCalendar(report)}<div class="calendar-footer"><span id="calendar-preview">${esc(selected.date)} · ${metric.label} · ${activityValue(selected,activity.metric)}</span><div class="calendar-legend" aria-label="颜色由浅到深表示当天数值由低到高">少 ${legend} 多 ${unknownLegend}</div></div>
  <section id="activity-day" class="day-detail" aria-label="所选日期明细">${activityDayDetails(selected)}</section></section>
  <div class="stats-panels"><section class="panel"><h2>时段概览</h2>${statsSummary([['活跃天数',period.active_days,'天'],[range.end===state.status.today?'当前连续活跃':'期末连续活跃',period.current_streak,'天'],['运行流程',period.runs,'次'],['已记录用量',period.tokens,'tokens']])}<p class="stats-caption">${number(period.requests)} 次模型请求 · 输入 ${number(period.input_tokens)} / 输出 ${number(period.output_tokens)} tokens${missing.length?' · '+missing.join(' · '):''}</p></section>
  <section class="panel"><h2>全部归档</h2>${statsSummary([['累计抓取（去重）',totals.papers,'篇'],['当前已读',totals.read,'篇'],['稍后阅读',totals.saved,'篇'],['研究 Idea',totals.ideas,'个']])}<p class="stats-caption">Zotero 文献库现有 ${number(totals.library)} 篇文献。</p></section></div>
  <section class="panel"><h2>论文领域分布</h2><p class="stats-caption">按全部去重归档论文计算，一篇论文可计入多个领域。</p>${bars?`<ul class="domain-bars">${bars}</ul>`:'<p>暂无领域记录。</p>'}</section>
  ${notes.length?`<details id="stats-notes" class="stats-notes" ${notesOpen?'open':''}><summary>统计口径与历史记录</summary><ul>${notes.map(note=>`<li>${esc(note)}</li>`).join('')}</ul></details>`:''}`;
 const scroll=$('#calendar-scroll');
 scroll.scrollLeft=scrollLeft??scroll.scrollWidth;
 if(oldFocus)scroll.querySelector(`[data-stats-date="${CSS.escape(oldFocus)}"]`)?.focus({preventScroll:true});
}
function selectActivityDay(button){
 const day=activity.report.days.find(d=>d.date===button.dataset.statsDate);
 if(!day)return;
 const previous=$('.calendar-cell[aria-pressed="true"]');
 if(previous)previous.setAttribute('aria-pressed','false');
 button.setAttribute('aria-pressed','true');activity.selected=day.date;
 $('#activity-day').innerHTML=activityDayDetails(day);
}
function previewActivityDay(e){
 const button=e.target.closest('[data-stats-date]');
 if(!button)return;
 $('#calendar-preview').textContent=button.getAttribute('aria-label');
 if(e.type==='focusin'){
  const old=$('.calendar-cell[tabindex="0"]');if(old)old.tabIndex=-1;
  button.tabIndex=0;
 }
}
document.addEventListener('pointerover',previewActivityDay);
document.addEventListener('focusin',previewActivityDay);
document.addEventListener('keydown',e=>{
 const button=e.target.closest('[data-stats-date]');
 if(!button||e.altKey||e.ctrlKey||e.metaKey)return;
 const days=activity.report.days,last=days.length-1;
 const i=days.findIndex(d=>d.date===button.dataset.statsDate);
 const monthly=activity.report.range.mode==='month';
 const across=monthly?1:7,down=monthly?7:1;
 const next={ArrowLeft:i-across,ArrowRight:i+across,ArrowUp:i-down,ArrowDown:i+down,Home:0,End:last}[e.key];
 if(next===undefined)return;
 e.preventDefault();
 const date=days[Math.max(0,Math.min(next,last))].date;
 $(`[data-stats-date="${CSS.escape(date)}"]`).focus();
});
