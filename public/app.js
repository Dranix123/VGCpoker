'use strict';
const $ = (s, root = document) => root.querySelector(s);
const esc = v => String(v ?? '').replace(/[&<>"']/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
const names = {standard:'Fieldlark414标准',conveyor:'Fieldlark414传送带',brawl:'Fieldlark414大乱斗',trio:'Fieldlark414三人',basic:'经典414',landlord:'经典斗地主',guandan:'经典掼蛋'};
const ranks = {3:'3',4:'4',5:'5',6:'6',7:'7',8:'8',9:'9',10:'10',11:'J',12:'Q',13:'K',14:'A',15:'2',16:'小王',17:'大王',18:'急'};
for(let n=3;n<=15;n++)ranks[n+20]=ranks[n];
const wildRanks = () => Array.from({length:13},(_,i)=>i+3);
const suits = {S:'♠',H:'♥',C:'♣',D:'♦',T:'Δ',X:'★',J:'✦',U:'↗'};
let state = {user:null,room:null}, selected = new Set(), wildcardMap = {}, hintIndex = 0, hintMoves = [], renderedKey = '', lastPhase = '', busy = false, authTab = 'login', createMode = 'landlord', modalKind = '';
let mutationSequence=0;
let responseKey='', pollTimer, toastTimer, screen='home', settingsTab='account', connectionLost=false;
let partyTable, partyPlayNumber=0, partyBurst;

function observePartyPlay(room){
  const game=room?.game, table=game?tableKey(room):null;
  $('#view .board')?.classList.toggle('party-table',!!game?.conveyor?.actors?.some(a=>a.resources?.party>0));
  const playNumber=game?.playNumber??0;
  if(table!==partyTable){
    partyTable=table;partyPlayNumber=playNumber;
    partyBurst?.remove();
    return;
  }
  if(playNumber<=partyPlayNumber)return;
  partyPlayNumber=playNumber;
  playCosmetic(game.playEffect,$('#view .board')||$('#view .result-stage'));
}
const modal = $('#modal');
function toast(message, duration=3500) { $('#toast').textContent = message; $('#toast').classList.add('show'); clearTimeout(toastTimer); toastTimer = setTimeout(() => $('#toast').classList.remove('show'), duration); }
const debugEnabled=typeof location!=='undefined'&&new URLSearchParams(location.search).has('debug');
const debugActions=[];
function updateDebugPanel(r){
  if(!debugEnabled)return;
  let panel=$('#debug-panel');
  if(!r?.game){panel?.remove();return;}
  if(!panel){
    panel=document.createElement('details');
    panel.id='debug-panel';
    panel.innerHTML='<summary>Debug · 对局诊断</summary><pre></pre>';
    document.body.append(panel);
  }
  const g=r.game;
  panel.querySelector('pre').textContent=[
    '房间 '+r.code+'  版本 '+r.revision+'  '+g.phase,
    '本座 '+r.seat+'  行动座 '+g.turn+'  身份 '+(g.conveyor?.actor??'—'),
    '上手 '+(g.last?.kind||'自由')+'  主牌 '+(ranks[g.main]||'—'),
    '优先 '+(g.priorityClock?.remaining??'—')+'  播报 '+(r.audioWaiting?r.audioEvent?.id:'空闲'),
    '选牌 '+g.hand.filter(x=>selected.has(x.id)).map(x=>ranks[x.rank]+(suits[x.suit]||'')).join(' '),
    ...debugActions
  ].join('\n');
}
async function api(path, body) {
  const audio = gameAudio.canAnnounce()?'1':'0';
  const response = await fetch('/api/' + path, body === undefined ? {cache:'no-store',headers:{'X-Poker-Audio':audio}} : {method:'POST',headers:{'Content-Type':'application/json','X-Poker-Audio':audio},body:JSON.stringify(body)});
  const data = await response.json();
  if(debugEnabled&&['action','play-preview'].includes(path)){
    debugActions.unshift(new Date().toLocaleTimeString()+' '+(body.action||'预览')+' v'+body.revision+' '+(data.error||data.reason||data.kind||'成功'));
    debugActions.length=Math.min(debugActions.length,10);
    updateDebugPanel(state.room);
  }
  if (!response.ok) throw new Error(data.error || '请求失败，请重试。');
  return data;
}
function markResponse(){
 const r=state.room,g=r?.game,response=g?.response;
 if(g?.conveyor?.skill==='stash'&&stashView)return;
 const key=response?`${r.code}/${r.matchId}/${response.key}`:'';
 if(key===responseKey)return;
 responseKey=key;
 if(!selected.size&&response?.moves.length){const move=response.moves[0];selected=new Set(move.ids);wildcardMap=move.wildcard||{};if(g.conveyor)conveyorDouble=move.double||null;}
}
async function requestMutation(path,body,isCurrent=()=>true){
 const before=state.room,phase=before?.game?.phase,choice=JSON.stringify(before?.game?.conveyor?.choice);
 const defer=path==='action'&&['keep','confirm','choice'].includes(body.action);
 let queued=false;
 try{
  for(let attempt=0;;attempt++){
   if(!isCurrent())throw Error('操作已取消。');
   try{return await api(path,body);}catch(error){
    if(!defer||error.message!=='等待本次行动播报完成。'||attempt>=40)throw error;
    if(!queued){queued=true;toast('正在播报，结束后确认本次选择。');}
    await new Promise(resolve=>setTimeout(resolve,250));if(!isCurrent())throw Error('操作已取消。');await sync();
    if(state.room?.code!==before.code||state.room?.matchId!==before.matchId||state.room?.game?.phase!==phase||body.action==='choice'&&JSON.stringify(state.room?.game?.conveyor?.choice)!==choice)throw Error('选择已更新，请重新确认。');
    body={...body,revision:state.room.revision};
   }
  }
 }finally{if(queued){clearTimeout(toastTimer);$('#toast').classList.remove('show');}}
}
async function mutation(path, body = {}) {
  if (busy&&!['leave','resign'].includes(path)) return;
  const sequence=++mutationSequence;
  busy = true;
  try { const result = await requestMutation(path,body,()=>sequence===mutationSequence);if(sequence!==mutationSequence)return; if ('room' in result) {if(['leave','resign'].includes(path)&&!result.room){screen='home';closeModal();window.scrollTo({top:0,behavior:'instant'});} state.room = result.room; markResponse(); renderedKey = ''; render();if(result.room&&['create','join','watch','match','start'].includes(path)){clearTimeout(toastTimer);$('#toast').classList.remove('show');window.scrollTo({top:0,behavior:'instant'});}} await sync(); return result; }
  catch(e) {if(sequence===mutationSequence){const error=modal.open?$('.form-error',modal):null;if(error)error.textContent=e.message;else toast(e.message);await sync();}}
  finally {if(sequence===mutationSequence)busy = false;}
}
async function sync() {
  try {
    const before=state.room;
    const next = await api('state');
    if(before!==state.room||savingFocus)return;
    connectionLost=false;updateConnection();
    const oldRoom = state.room?.code, oldMatch = state.room?.matchId;
    state = next;
    if (oldRoom !== state.room?.code || oldMatch !== state.room?.matchId) {selected.clear(); wildcardMap={};conveyorDouble=null;}
    const game=state.room?.game;
    if(oldRoom!==state.room?.code||oldMatch!==state.room?.matchId||game?.conveyor?.skill!=='stash'||!game.conveyor.zone.length||game.conveyor.choice)stashView=false;
    const available = new Set((stashView?game.conveyor.zone:game?.hand)?.map(c=>c.id) || []);
    selected = new Set([...selected].filter(id=>available.has(id)));
    markResponse();
    if(cardSweep){renderAfterSweep=true;gameAudio.observe(state.room);return;}
    render();
  } catch {connectionLost=true;updateConnection();}
}
function updateConnection(){const banner=$('#connection-notice');if(banner)banner.hidden=!connectionLost;}
async function poll() {await sync(); pollTimer = setTimeout(poll, document.hidden ? 2500 : 850);}
function showModal(kind, content) {modalKind=kind; $('#modal-content').innerHTML=content; if(!modal.open) modal.showModal();}
function closeModal() {modal.close(); modalKind='';}
function requireUser(fn) {if(!state.user) {showAuth();return;} fn();}
function card(c, interactive=false, g=null) {
  if(c.blind)return `<button class="card ${selected.has(c.id)?'selected':''}" data-card="${esc(c.id)}" aria-label="失明，未知手牌" aria-pressed="${selected.has(c.id)}" ${interactive?'':'disabled'}><span class="card-rank">?</span></button>`;
  const purple = ['T','X'].includes(c.suit);
  const red = c.suit==='H'||c.suit==='D'||c.rank===17;
  const wild = g?.mode==='guandan'?c.suit==='H'&&c.rank===g.main:g && !['landlord','basic','guandan'].includes(g.mode) && c.suit==='S' && c.rank===14;
  const urgentUses=g?.mode==='conveyor'&&((c.effective??c.rank)===18||c.urgentUses)?c.urgentUses||0:null;
  const changed=c.effective!=null&&c.effective!==c.rank;
  const effectiveLabel=(g?.mode==='conveyor'&&c.effective===g.main?'主':'')+ranks[c.effective];
  const rankMark=changed?`<span class="effective-rank">→ ${effectiveLabel}</span>`:'';
  const label = `${ranks[c.rank]}${suits[c.suit]}`+(changed?'，实际点数 '+effectiveLabel:'')+(urgentUses===null?'':`，共享额度已使用 ${urgentUses} 次${urgentUses>=3?'，下次必须轮换销毁':''}`);
  return `<${interactive?'button':'div'} data-suit="${esc(c.suit)}" class="card ${c.deepBlue?'deep-blue':purple?'violet-suit':red?'red':''} ${c.rank>=16?'joker':''} ${selected.has(c.id)&&interactive?'selected':''} ${wild?'wild':''} ${g&&g.mode!=='landlord'&&c.rank===g.main?'main-card':''}" ${interactive?`data-card="${esc(c.id)}" aria-pressed="${selected.has(c.id)}" aria-label="${esc(label)}${wild?(g.mode==='guandan'?'，逢人配':'，混子'):''}"`:''}><span class="card-rank">${ranks[c.rank]}</span><span class="card-suit">${c.rank>=16?'':suits[c.suit]}</span><span class="card-center">${c.rank>=16?(c.rank===18?'↗':'✦'):suits[c.suit]}</span>${rankMark}${urgentUses===null?'':`<span class="urgent-count" title="${esc(label)}">${urgentUses}/3</span>`}<span class="card-bottom">${ranks[c.rank]}${suits[c.suit]}</span></${interactive?'button':'div'}>`;
}
function render() {
  const u=state.user,r=state.room,g=r?.game;
  updateDebugPanel(r);
  document.body.classList.toggle('home-screen',!r&&screen==='home');
  document.body.classList.toggle('in-game',!!g);
  document.body.classList.toggle('landlord-game',r?.mode==='landlord'&&!!g);
  document.body.classList.toggle('standard-game',r?.mode==='standard'&&!!g);
  document.body.classList.toggle('live-table',g?.phase==='play');
  document.body.classList.toggle('conveyor-game',g?.mode==='conveyor');
  document.body.classList.toggle('round-over',g?.phase==='over');
  document.body.classList.toggle('tribute-phase',g?.phase==='tribute');
  document.body.classList.toggle('opening-phase',['setup','rps','draft','tribute'].includes(g?.phase));
  document.body.classList.toggle('hand-choice-phase',!!g?.conveyor?.choice&&!g.conveyor.choice.cards&&conveyorHandChoices.has(g.conveyor.choice.kind));
  const live=g?.phase==='play'&&!r.spectator;
  if(!live)lastReminder=null;
  const rotation=g?.conveyor?.rotation;
  if(rotation&&!r.spectator){
    const id=[r.matchId,rotation.number,rotation.source].join('/');
    if(lastRotation!==id)toast('急牌轮换：你拿到了'+rotation.source+'的手牌');
    lastRotation=id;
  }
  if(g?.conveyor?.skillSet?.length>1)applyBrawlFocus(r,g.conveyor);
  const roomKey=live?{...r,audioWaiting:undefined,audioEvent:undefined,game:{
    ...g,autoPassSeconds:undefined,priorityClock:g.priorityClock&&{mine:g.priorityClock.mine}
  }}:r;
  const key = JSON.stringify([u,roomKey,screen,settingsTab,state.checkin,state.anniversary,state.campaigns,state.features?.checkinExtras,state.preferences,state.features?.playtest,state.features?.skillAdmin,state.features?.conveyorSkills?.filter(s=>s.disabled),screen==='create'?state.matchCounts:null]);
  if(key===renderedKey){
    if(live){
      const clock=$('.priority-clock');
      if(clock&&clock.textContent!==priorityText(g))clock.textContent=priorityText(g);
      if($('.action-feedback'))refreshActionFeedback(r,g);
    }
    gameAudio.observe(r);
    return;
  }
  renderedKey=key;
  const handScroll=$('.hand')?.scrollLeft||0;
  const previousTable=$('#view [data-table]')?.dataset.table;
  const currentTable=r?(g?tableKey(r):'prep/'+r.code):null;
  const revealed=previousTable===currentTable?$('#view .reveal-sheet[open]')?.id:null;
  const openPanels=previousTable===currentTable
    ? new Map($$('#view [data-table-panel]').map(panel=>[panel.dataset.tablePanel,panel.open])) : new Map();
  const tableFocus=previousTable===currentTable
    ? document.activeElement?.closest('#view :is(.hand [data-card], .action-dock [data-action], [data-table-panel] > summary)') : null;
  const choiceForm=$('#cv-choice-form');
  const choiceDraft=choiceForm?{key:choiceForm.dataset.choiceKey,values:[...new FormData(choiceForm)]}:null;
  const joinInput=$('#join-code'); const joinValue=joinInput?.value; const joinFocus=document.activeElement===joinInput;
  if(!r) $('#view').innerHTML=screen==='home'?lobby():screen==='settings'?settingsScreen():screen==='events'?eventsScreen():screen==='shop'||screen==='equipment'?shopScreen(screen==='equipment'):flowScreen();
  else if(!g) $('#view').innerHTML=waiting(r);
  else $('#view').innerHTML=table(r,g);
  if(revealed)openRevealedHand(document.getElementById(revealed));
  if(joinValue!==undefined && $('#join-code')){$('#join-code').value=joinValue; if(joinFocus)$('#join-code').focus();}
  if($('#view #playtest-panel'))mountPlaytest($('#view #playtest-panel'));
  const nextChoice=$('#cv-choice-form');
  if(choiceDraft&&nextChoice?.dataset.choiceKey===choiceDraft.key){
    for(const [name,value] of choiceDraft.values){
      const options=[...nextChoice.querySelectorAll('input[type="radio"]')].filter(input=>input.name===name);
      const option=options.find(input=>input.value===value&&!input.disabled);
      if(option)option.checked=true;
      else if(!options.length){const field=nextChoice.elements.namedItem(name);if(field)field.value=value;}
    }
  }
  if($('.hand'))$('.hand').scrollLeft=handScroll;
  for(const panel of $$('#view [data-table-panel]'))if(openPanels.has(panel.dataset.tablePanel))panel.open=openPanels.get(panel.dataset.tablePanel);
  if($('.log-entries'))$('.log-entries').scrollTop=$('.log-entries').scrollHeight;
  const hand=$('.hand-area');
  if(hand&&g?.phase!=='over'&&!$('.action-feedback')){
    const message=r.audioWaiting?'正在播报，可以出牌。':r.players[r.seat]?.autoplay?'规则 AI 托管中，可随时取消':'';
    if(message)hand.insertAdjacentHTML('afterbegin',`<p class="action-status" role="status">${message}</p>`);
  }
  if(r?.mode==='conveyor')conveyorAfterRender();
  if(r?.players[r.seat]?.autoplay){
    const actions=new Set(['play','pass','hint','bid','reveal','confirm','promote','rps','tribute-pick','tribute-return']);
    $$('[data-action]').filter(b=>actions.has(b.dataset.action)).forEach(b=>b.disabled=true);
  }
  if(modalKind==='gift')for(const b of $$('[data-action="gift-player"]')){
    b.disabled=r?.matchId!==b.dataset.matchId||g?.phase!=='play'||r.spectator||r.players[r.seat]?.autoplay||g.finished.includes(r.seat)||g.finished.includes(Number(b.dataset.seat));
  }
  if($('.hand-area')&&!r.spectator)selectionUpdate();
  if(tableFocus){
    const data=tableFocus.dataset;
    const target=data.card?$$('.hand [data-card]').find(b=>b.dataset.card===data.card)
      : data.action?$(`.action-dock [data-action="${data.action}"]`)
      : $$('#view [data-table-panel]').find(p=>p.dataset.tablePanel===tableFocus.parentElement.dataset.tablePanel)?.querySelector('summary');
    target?.focus({preventScroll:true});
  }
  if(g && lastPhase!==g.phase){if(!lastPhase||lastPhase==='over'||['play','over'].includes(g.phase))window.scrollTo({top:0,behavior:'instant'});if(g.phase==='over'){clearTimeout(toastTimer);$('#toast').classList.remove('show');}if(lastPhase==='rps'&&g.phase==='play')toast('猜拳获胜：'+r.players[g.turn].name+'，先出牌。');hintMoves=[];hintIndex=0;lastPhase=g.phase;}
  if(!g){if(lastPhase==='over')window.scrollTo({top:0,behavior:'instant'});lastPhase='';}
  observePartyPlay(r);
  gameAudio.observe(r);

}
function titleBadge(title){return `<strong class="title-badge">${esc(title)}</strong>`;}
const shopArt={'鎏金烟火':'✺','星河流陨':'☄','樱吹雪':'❀','极光之幕':'≋','冰晶飘雪':'❄','流萤夜光':'●','紫电穿云':'ϟ','彩带':'🎊','星芒绽放':'✦','碧波涟漪':'◎','红枫飞舞':'🍁','银笔高手':'♠','黑金大师':'♣','牌桌宗师':'♦','无冕传奇':'♛'};
function shopScreen(equipment=false){
 const u=state.user;
 if(!u)return lobby();
 const shelf=(group,heading)=>{
  const catalog=state.features.shop[group];
  const names=new Set([...u[group],...Object.keys(catalog),...(group==='titles'?['墨线新秀','五年的陪伴',...(u.titleCatalog||[]).filter(t=>!['早期测试者','管理员'].includes(t))]:[])]);
  if(group==='titles')names.delete('VGC缔造者');
  const items=equipment?[...names].map(name=>[name,catalog[name]]):Object.entries(catalog);
  return `<section><h2>${heading}</h2><div class="shop-grid">${items.map(([name,price])=>{
   const fx=group==='effects',owned=u[group].includes(name),active=(fx?u.effect:u.title)===name;
   const milestone=fx&&name==='彩带'?7:!fx&&name==='五年的陪伴'?15:0;
   const activity=state.campaigns?.find(c=>c.active&&c.tiers?.some(t=>t.kind===group&&t.reward===name));
   const source=fx&&price==null&&name!=='彩带'?'其他':activity?'活动 · '+activity.name:name==='2027跨年纪念'?'活动奖励':milestone?(state.anniversary?.active===false?'五周年预热 · 活动已结束':'五周年预热 · 完成 '+milestone+' 场对局')
    :typeof price==='number'?'商城购买 · '+price+' 积分':name==='墨线新秀'?'注册即得':'服务器发放';
   const status=equipment?(active?'已装备':owned?'已拥有':source):price==null?source:owned?'已拥有':price+' 积分';
   const action=equipment?(owned?(active?'remove':'equip'):''):owned||price==null?'':'buy';
   const short=action==='buy'&&u.points<price;
   return `<article class="shop-item" data-state="${equipment?(active?'equipped':owned?'owned':'locked'):'store'}" data-group="${group}" data-item="${esc(name)}">
    <div class="shop-art" aria-hidden="true">${shopArt[name]||'✧'}</div>
    <strong>${esc(name)}</strong><small>${esc(status)}</small>
    <div>${fx?'<button class="text-button" data-action="preview-shop">全屏预览</button>':''}
    ${action?`<button class="secondary" data-action="shop-item" data-operation="${action}" ${short?'disabled':''}>${equipment?(active?'卸下':'装备'):short?'积分不足':'购买'}</button>`:''}</div>
   </article>`;
  }).join('')||'<p>暂无出牌特效，可前往商城预览。</p>'}</div></section>`;
 };
 return `<div class="shop-page"><div class="flow-heading"><button class="menu-back" data-action="home">← 返回主菜单</button><h1>${equipment?'装备':'商城'}</h1><strong>余额 ${u.points} 积分</strong><button class="secondary" data-action="${equipment?'shop':'equipment'}">${equipment?'前往商城':'我的装备'} →</button></div>
 <p>${equipment?'称号和出牌特效各可装备一件，出牌特效对同桌玩家可见。':'购买后永久拥有，请前往装备页面使用。'}</p>
 ${shelf('effects',equipment?'出牌特效':'购买特效')}${shelf('titles',equipment?'称号':'购买称号')}</div>`;
}
function playCosmetic(name,target){
 if(!target||!name||document.hidden||window.matchMedia('(prefers-reduced-motion: reduce)').matches)return;
 partyBurst?.remove();
 const canvas=document.createElement('canvas'),ctx=canvas.getContext('2d');
 if(!ctx)return;
 partyBurst=canvas;
 canvas.className='play-fx';
 canvas.setAttribute('aria-hidden','true');
 const w=innerWidth,h=innerHeight,d=Math.hypot(w,h),tau=2*Math.PI;
 const scale=Math.min(devicePixelRatio||1,1.25,Math.sqrt(1200000/(w*h)));
 canvas.width=Math.ceil(w*scale);canvas.height=Math.ceil(h*scale);
 ctx.scale(scale,scale);ctx.lineCap='round';
 document.body.append(canvas);
 const rnd=Math.random, size=Math.min(1.25,Math.max(.72,d/1500));
 const seeds=Array.from({length:w<650?40:72},(_,i)=>({x:rnd(),y:rnd(),a:i*2.39996,r:.5+rnd()*.5,delay:rnd()*.2}));
 const colors=['#ffba3a','#ff5687','#32dfce','#a390ff','#ff7741','#77bdff'];
 function line(x,y,u,v,color,width){
  ctx.strokeStyle=color;ctx.lineWidth=width;ctx.beginPath();ctx.moveTo(x,y);ctx.lineTo(u,v);ctx.stroke();
 }
 // Cache small textures across plays, never a full screen bitmap.
 const textures=playCosmetic.textures??=new Map();
 function texture(key,width,height,paint){
  if(!textures.has(key)){
   const image=document.createElement('canvas');
   image.width=width;image.height=height;
   paint(image.getContext('2d'));
   textures.set(key,image);
  }
  return textures.get(key);
 }
 function glow(x,y,r,color){
  const image=texture(color,64,64,c=>{
   const g=c.createRadialGradient(32,32,0,32,32,32);
   g.addColorStop(0,'#ffffff');g.addColorStop(.18,color);g.addColorStop(1,color+'00');
   c.fillStyle=g;c.fillRect(0,0,64,64);
  });
  ctx.drawImage(image,x-r,y-r,2*r,2*r);
 }
 const aurora=name==='极光之幕'?['#17edb6','#4594ff','#be72ff'].map((rgb,i)=>
  texture('sky'+i,768,160,c=>{
   const g=c.createLinearGradient(0,0,0,160);
   g.addColorStop(0,rgb+'00');g.addColorStop(.55,rgb);g.addColorStop(1,rgb+'00');
   c.fillStyle=g;
   for(let x=0;x<768;x++){
    const a=tau*x/384;
    const y=87+38*Math.sin(a+i*.9)+21*Math.cos(2*a+i);
    c.globalAlpha=.12+.14*Math.sin(9*a)**4;
    c.fillRect(x,0,1,y);
    c.globalAlpha=.55;c.fillRect(x,y,1,1);
   }
  })):null;
 let previous=0,slow=0,limit=seeds.length;
 const start=performance.now(), duration=name==='紫电穿云'?740:name==='极光之幕'?2100:1650;
 function frame(now){
  if(!canvas.isConnected)return;
  const t=Math.max(0,(now-start)/duration);
  if(t>=1||document.hidden){canvas.remove();if(partyBurst===canvas)partyBurst=null;return;}
  ctx.clearRect(0,0,w,h);
  const fade=Math.min(1,t*7,(1-t)*4);
  if(previous && now-previous>23)slow++;
  else slow=Math.max(0,slow-1);
  previous=now;
  if(slow>=3 && limit>24){limit=Math.max(24,Math.floor(limit*.72));slow=0;}
  if(aurora){
   ctx.globalAlpha=fade;
   for(let i=0;i<3;i++){
    const x=(i===1?1-t:t)*(245+i*48);
    ctx.drawImage(aurora[i],x,0,384,160,0,0,w,h*(.54+.04*Math.sin(t*tau+i)));
   }
   ctx.globalAlpha=1;
  }
  if(name==='碧波涟漪'){
   for(let i=0;i<5;i++){
    const p=(t-i*.075)/.7;if(p<0||p>1)continue;
    ctx.globalAlpha=fade*(1-p);ctx.beginPath();ctx.arc(w/2,h/2,d*.52*p,0,tau);
    for(const [color,width] of [['#13bde448',16],['#53ebff',4],['#edffff',1.5]]){
     ctx.strokeStyle=color;ctx.lineWidth=width;ctx.stroke();
    }
   }
  }
  if(name==='紫电穿云'){
   for(let k=0;k<4;k++){
    const p=t-k*.085;if(p<0)continue;
    let x=w*(k%2? 0.95:.05),y=k<2?0:h;
    ctx.globalAlpha=fade*Math.max(0,1-p);
    ctx.beginPath();ctx.moveTo(x,y);
    for(let j=1;j<=30&&j<=p*145;j++){
     const s=seeds[k*6+j%20],u=j/30;
     if(j%4===0){ctx.lineTo(x+90*(s.r-.75),y+110*(s.y-.5));ctx.moveTo(x,y);}
     x=w*((k%2?.95:.05)*(1-u)+.5*u)+36*(s.x-.5);
     y=h*((k<2?0:1)*(1-u)+.5*u)+44*(s.y-.5);
     ctx.lineTo(x,y);
    }
    for(const [color,width] of [['#903aff44',16],['#ba84ff',5],['#fffaff',1.6]]){
     ctx.strokeStyle=color;ctx.lineWidth=width;ctx.stroke();
    }
   }
   ctx.globalAlpha=fade*.55;glow(w/2,h/2,110*size,'#ae6bff');
  }else seeds.forEach(({x,y,a,r,delay},i)=>{
   if(i>=limit)return;
   const p=(t-delay)/.8;if(p<=0||p>=1)return;
   const ease=1-(1-p)**3;
   ctx.save();ctx.globalAlpha=fade*Math.min(1,p*9,(1-p)*5);
   if(name==='鎏金烟火'||name==='星芒绽放'){
    const gold=name==='鎏金烟火',k=i%3;
    const cx=gold?[.18,.8,.47][k]*w:w/2,cy=gold?[.36,.29,.62][k]*h:h/2;
    const dx=Math.cos(a)*r*(gold? 0.23:.61)*d,dy=Math.sin(a)*r*(gold? 0.23:.61)*d;
    const X=cx+dx*ease,Y=cy+dy*ease+(gold?120*p*p:0);
    line(X,Y,X-dx*.12*(1-p),Y-dy*.12*(1-p),'#ffb638bb',2*size);
    glow(X,Y,(gold?7:12)*size,'#ffd15a');
    if(!gold){line(X-9,Y,X+9,Y,'#fff5ba',1);line(X,Y-12,X,Y+12,'#fff5ba',1);}
   }else if(name==='星河流陨'){
    const X=x*(w+h*.6)-p*h*.72,Y=(p*1.5-.25+y*.25)*h;
    const meteor=texture('meteor',116,226,c=>{
     const tail=c.createLinearGradient(3,223,113,3);
     tail.addColorStop(0,'#bbfaff');tail.addColorStop(1,'#525bff00');
     c.strokeStyle=tail;c.lineWidth=2;c.beginPath();c.moveTo(3,223);c.lineTo(113,3);c.stroke();
    });
    ctx.drawImage(meteor,X-3*r,Y-223*r,116*r,226*r);glow(X,Y,7*r,'#6dcaff');
   }else if(name==='流萤夜光'||name==='极光之幕'||name==='碧波涟漪'){
    const fire=name==='流萤夜光';
    ctx.globalAlpha*=.6+.4*Math.sin(a+10*p);
    glow(x*w+24*Math.sin(a+p*6),y*h+(fire?80:14)*(.5-p),fire?14*r:5*r,fire?'#caff5b':'#81eaff');
   }else{
    const ribbon=name==='彩带',snow=name==='冰晶飘雪',petal=name==='樱吹雪';
    const X=ribbon?w*(i%2?1-.68*r*p:.68*r*p):w*x+55*Math.sin(a+5*p);
    const Y=ribbon?h*(.93-3.7*r*p+3*p*p):h*(1.35*p-.3+y*.25);
    ctx.translate(X,Y);ctx.rotate(a+p*(snow?3:8));ctx.scale(size*r,size*r);
    if(ribbon){ctx.fillStyle=colors[i%colors.length];ctx.fillRect(-4,-10,8,20*Math.cos(a+10*p));}
    else if(petal){
     ctx.fillStyle=i%2?'#ff95bb':'#ffcedf';ctx.scale(Math.cos(a+p*5),1);
     ctx.beginPath();ctx.moveTo(0,12);ctx.bezierCurveTo(-18,-2,-7,-17,0,-9);ctx.bezierCurveTo(7,-17,18,-2,0,12);ctx.fill();
     line(0,10,0,1,'#eb608c',1);
    }else{
     const icon=texture(name,64,64,c=>{
      c.font='50px serif';c.fillStyle='#97e4ff';c.fillText(snow?'❄':'🍁',5,50);
     });
     ctx.drawImage(icon,-16,-16,32,32);
    }
   }
   ctx.restore();
  });
  requestAnimationFrame(frame);
 }
 requestAnimationFrame(frame);
}
const eventModes={standard110:'标准 110 张',standard150:'标准（自选 DLC）',conveyor:'传送带',trio:'三人版',basic:'经典414',landlord:'经典斗地主',guandan:'经典掼蛋'};
function rewardEditor(kind){
 const points=kind==='points',fx=kind==='effects';
 const choices=fx?Object.keys(state.features.shop.effects):state.user.titleCatalog||[];
 return `<fieldset data-tier="${kind}"><legend>${points?'积分':fx?'出牌特效':'称号'}</legend>
 <label>${points?'奖励积分<input name="reward" type="number" required min="1" max="1000000" value="20">':
 '选择奖励<select name="reward" required>'+choices.map(t=>`<option value="${esc(t)}">${esc(t)}</option>`).join('')+'</select>'}</label>
 <div class="campaign-pair"><label>发放条件<select name="rule">
 ${points?'<option value="each-games">单局游戏</option><option value="each-wins">单局胜利</option>':''}
 <option value="once-games">里程碑 · 游戏场次</option><option value="once-wins">里程碑 · 胜场数</option></select></label>
 <label ${points?'hidden':''}>目标场次<input name="target" type="number" min="1" max="1000000" required value="1" ${points?'disabled':''}></label></div>
 <button type="button" class="text-button" data-action="remove-tier">移除此奖励</button></fieldset>`;
}
function campaignForm(){
 return `<h2>创建活动</h2><form class="form" id="campaign-form">
 <label>活动名称<input name="name" required maxlength="50" placeholder="例如 周末挑战"></label>
 <label>截止时间（北京时间 UTC+8）<input name="deadline" type="datetime-local" required></label>
 <fieldset><legend>模式要求 · 多选，不勾选则不限模式</legend><div class="campaign-pair">
 ${Object.entries(eventModes).map(([id,t])=>`<label class="checkbox"><input type="checkbox" name="mode" value="${id}">${esc(t)}</label>`).join('')}</div></fieldset>
 <div class="reward-list">${rewardEditor('points')}</div>
 <div class="tier-actions">${['积分','特效','称号'].map((label,i)=>`<button type="button" class="secondary" data-action="add-tier" data-kind="${['points','effects','titles'][i]}">＋ ${label}</button>`).join('')}</div>
 <p class="form-note">至少一名真人参与的正常对局计入进度。各项奖励独立累计，特效和称号达标自动解锁，积分请在截止前领取。</p>
 <p class="form-error" role="alert"></p><div class="phase-actions"><button type="button" class="secondary" data-action="close">取消</button><button type="submit" class="primary">发布活动</button></div></form>`;
}
document.addEventListener('change',e=>{
 if(e.target.id==='avatar-upload')return uploadAvatar(e.target);
 if(e.target.matches('#bonus-form [name=day]')){
  const end=e.target.form.elements.deadline;
  end.min=e.target.value;
  if(end.value<end.min)end.value=end.min;
 }
 if(e.target.matches('#bonus-form select[name=kind]')){
  const field=e.target.form.elements.amount;
  field.disabled=field.parentElement.hidden=e.target.value!=='points';
  return;
 }
 if(!e.target.matches('#campaign-form [name=rule]'))return;
 const input=e.target.closest('[data-tier]').querySelector('[name=target]');
 input.disabled=input.parentElement.hidden=e.target.value.startsWith('each-');
});
function tierView(c,t,i){
 const goal=t.goal==='wins'?'获胜':'完成',points=t.kind==='points';
 const reward=points?t.reward+' 积分':(t.kind==='effects'?'出牌特效 · ':'称号 · ')+t.reward;
 const condition=t.repeat?'每'+goal+' 1 场 · 已'+goal+' '+t.progress+' 场':goal+' '+t.target+' 场 · '+t.progress+' / '+t.target;
 const label=!c.active?'已结束':t.available?'领取 '+t.available+' 积分':t.repeat?'暂无可领积分':'还需'+goal+(t.target-t.progress)+'场';
 return `<div class="event-content event-claim"><div><strong>${esc(reward)}</strong><p>${condition}</p>
 ${t.repeat?'':`<progress value="${t.progress}" max="${t.target}" aria-label="奖励进度"></progress>`}</div>
 ${!t.repeat&&t.claimed?(points?'已领取':'已解锁'):points?`<button class="primary" data-action="campaign-claim" data-id="${c.id}" data-slot="${i}" ${c.active&&t.available?'':'disabled'}>${label}</button>`:c.active?'达标自动解锁':'已结束'}</div>`;
}
function eventsScreen(){
 const a=state.anniversary;
 if(!state.user||!a)return lobby();
 const remove=id=>state.features?.skillAdmin?`<button class="text-button remove-event" data-action="campaign-delete" data-id="${id}">删除活动</button>`:'';
 const campaigns=(state.campaigns||[]).map(c=>{
  const modes=c.modes?.length?c.modes.map(id=>eventModes[id]||names[id]).join(' / '):names[c.mode]||'不限模式';
  if(c.tiers)return `<section class="anniversary custom-event"><header><small>${c.active?'进行中':'已结束'} · 北京时间 ${esc(c.deadline)} 截止</small>
   <h2>${esc(c.name)}</h2>${esc(modes)} · 至少一名真人参与，正常完成对局</header>
   ${c.tiers.map((t,i)=>tierView(c,t,i)).join('')}${remove(c.id)}</section>`;
  const ready=c.active&&!c.claimed&&c.progress>=c.target;
  const goal=c.goal==='wins'?'获胜':'完成';
  const reward=Object.entries(c.rewards||{[c.kind]:c.reward}).map(([k,v])=>k==='points'?v+' 积分':(k==='effects'?'出牌特效 · ':'称号 · ')+v).join(' ＋ ');
  return `<section class="anniversary"><header><small>${c.active?'进行中':'已结束'} · 北京时间 ${esc(c.deadline)} 截止</small>
   <h2>${esc(c.name)}</h2><div>${esc(modes)} · ${goal} ${c.target} 场　<b>${c.progress}</b> / ${c.target}</div>
   <progress value="${c.progress}" max="${c.target}" aria-label="活动进度"></progress></header>
   <div class="event-content event-claim"><div><strong>${esc(reward)}</strong><p>正常完成对局后累计，截止前每人限领一次。</p></div>
   <button class="primary" data-action="campaign-claim" data-id="${c.id}" ${ready?'':'disabled'}>${c.claimed?'已领取':!c.active?'已结束':ready?'领取奖励':'还需'+goal+(c.target-c.progress)+'场'}</button></div>${remove(c.id)}</section>`;
 }).join('');
 const unlock=(n,name)=>`<article><small>累计 ${n} 场</small><strong>${name}</strong><span>${a.played>=n?'已解锁':a.active?'还差 '+(n-a.played)+' 场':'未解锁'}</span></article>`;
 return `<div class="shop-page events-page">
 <div class="flow-heading"><button class="menu-back" data-action="home">← 返回主菜单</button><h1>活动</h1><strong>余额 ${state.user.points} 积分</strong>${state.features?.skillAdmin?'<button class="primary" data-action="campaign-create">＋ 创建活动</button>':''}</div>
 ${campaigns}
 ${a.deleted?(campaigns?'':'<p>暂无活动</p>'):`<section class="anniversary"><header><small>${a.active?'进行中':'已结束'} · 北京时间 2027 年 2 月 17 日 23:59 截止</small>
 <h2>Fieldlark Group五周年预热</h2><div>累计完成 <b>${a.played}</b> 场</div>
 <progress value="${Math.min(a.played,15)}" max="15" aria-label="活动解锁进度"></progress></header>
 <div class="event-content"><div class="event-claim"><div><strong>每场 20 积分</strong><p>已领取 ${a.claimed*20} 积分 · 达到 15 场后仍可继续累积</p></div>
 <button class="primary" data-action="anniversary-claim" ${a.available?'':'disabled'}>${!a.active?'已结束':a.available?'领取 '+a.available+' 积分':'暂无可领取积分'}</button></div>
 <div class="milestones">${unlock(7,'彩带 · 出牌特效')}${unlock(15,'五年的陪伴 · 称号')}</div>
 <p>活动期间，正常完成有真人参与的对局即可计入，包括与 AI 同桌。提前离开或认输不计。积分请在截止前领取。</p>
 <p>达标后奖励自动解锁，活动结束后仍可使用。</p>
 <button class="text-button" data-action="equipment">查看装备 →</button></div>${remove(0)}</section>`}</div>`;
}
function lobby() {
  const u=state.user;
  return `<section class="game-home"><div class="home-copy"><h1 class="home-title">VGC<span>扑克牌俱乐部</span></h1><div class="title-splash">${esc(titleSplash)}</div><div class="main-menu"><button class="main-menu-item" data-action="open-create"><span class="menu-label">多人游戏</span><span class="menu-arrow">↗</span></button><button class="main-menu-item" data-action="events"><span class="menu-label">活动${state.anniversary?.available||state.campaigns?.some(c=>c.active&&(c.tiers?c.tiers.some(t=>t.available):!c.claimed&&c.progress>=c.target))?'<small class="event-dot">可领取</small>':''}</span><span class="menu-arrow">↗</span></button><button class="main-menu-item" data-action="shop"><span class="menu-label">商城</span><span class="menu-arrow">↗</span></button><button class="main-menu-item" data-action="equipment"><span class="menu-label">装备</span><span class="menu-arrow">↗</span></button><button class="main-menu-item" data-action="settings"><span class="menu-label">设置</span><span class="menu-arrow">↗</span></button>${u?dailyCheckinButton():''}</div><div class="home-bottom"><span class="home-account">${u?avatarHTML(u)+esc(u.name)+(u.rank?' · '+titleBadge(u.rank):'')+' / '+u.points+' 积分':''}</span><button class="text-button" data-action="${u?'leaderboard':'auth'}">${u?'积分榜':'登录 / 注册'} ↗</button></div></div><div class="home-scene" aria-hidden="true"><div class="sketch-ring ring-one"></div><div class="sketch-ring ring-two"></div><div class="home-card-fan">${[['4','♣'],['A','♥'],['4','♠'],['A','♦'],['4','♣']].map(([r,s],i)=>`<div class="home-art-card ${s==='♥'||s==='♦'?'red':''}" data-index="${i}"><span>${r}<small>${s}</small></span><b>${s}</b><i>${r}<small>${s}</small></i></div>`).join('')}</div></div></section>`;
}
function dailyCheckinButton(){
 const checkin=state.checkin;
 if(!checkin)return '';
 return `<button class="main-menu-item" data-action="checkin" ${checkin.checked?'disabled':''} title="每天随机获得 30–60 积分，连续签到第 7 天起为 60–120 积分。连续 7 天未签到后，回归签到额外获得 100 积分。"><span class="menu-label">${checkin.checked?`已签到 · +${checkin.reward} · 连续 ${checkin.streak} 天`:checkin.returnBonus?`回归签到 · 额外 +${checkin.returnBonus}`:'每日签到'}</span><span class="menu-arrow">↗</span></button>`;
}
function flowScreen(){
 const single=screen==='single';
 return `<div class="flow-heading"><button class="menu-back" data-action="home">← 返回主菜单</button><h1>${single?'单人模式':'多人游戏'}</h1></div><div class="mode-layout"><section class="mode-grid">${[['standard','四人 / 110张 / 1.3','4A'],['conveyor','四人 / 个人 / 技能','↻'],['brawl','四人 / 每人 2–4 个技能','✦'],['trio','三人 / 86 张','♧'],['basic','四人 / 54 张','4'],['landlord','三人 / 54 张','♠'],['guandan','四人 / 108 张 / 对座组队','♥']].map(([m,n,mark])=>`<section class="mode-choice"><button class="mode-card" data-action="choose-mode" data-mode="${m}"><span class="mode-symbol">${mark}</span><h2>${names[m]}</h2><div class="mode-foot"><small>${n}</small><span>选择 →</span></div></button>${single?'':`<button class="secondary match-button" data-action="match" data-mode="${m}" ${!(state.matchCounts?.[m])?'disabled':''}>匹配 · ${state.matchCounts?.[m]||0} 个房间</button>`}</section>`).join('')}</section><aside class="flow-aside">${single?`<div class="side-panel"><h3>加入房间</h3><form id="join-form"><input id="join-code" class="join-code" inputmode="numeric" pattern="[0-9]{6}" maxlength="6" required placeholder="— — —" aria-label="六位房间号" autocomplete="off"><button class="secondary full" type="submit">加入房间 →</button></form><div class="divider"></div><button class="text-button" data-action="settings-api">模型 API 设置 ↗</button><p>单人模式不计积分。</p></div>`:`<div class="side-panel"><h3>加入房间</h3><form id="join-form"><input id="join-code" class="join-code" inputmode="numeric" pattern="[0-9]{6}" maxlength="6" required placeholder="— — —" aria-label="六位房间号" autocomplete="off"><button class="secondary full" type="submit">加入房间 →</button><button class="secondary full" type="button" data-action="watch">观战 →</button></form><div class="divider"></div><p>仅全真人对局计分。</p></div>`}</aside></div>`;
}
function settingsScreen(){
 const u=state.user, pref=state.preferences||{};
 const tabs=[['account','账号信息'],['audio','声音'],['api','模型 API'],['archive','积分与战绩']];
 if(u&&state.features?.playtest)tabs.push(['playtest','自动对局']);
 if(u&&state.features?.skillAdmin)tabs.push(['skills','临时禁用技能'],['bonus','额外签到奖励']);
 let content='';
 if(settingsTab==='bonus'&&u&&state.features?.skillAdmin){
  const opts=(kind,items)=>items.map(v=>`<option value="${kind}|${esc(v)}">${esc(v)}</option>`).join('');
  content=`<h2>额外签到奖励</h2><p>按北京时间统计，含起止日。断签只重置连续进度。每项达标自动发放一次，同一天可叠加多项奖励。额外积分不翻倍，删除不追回已领取奖励。</p>
  <form class="form" id="bonus-form"><div class="campaign-pair"><label>开始日期<input type="date" name="day" min="${state.features.today}" value="${state.features.today}" required></label>
  <label>截止日期<input type="date" name="deadline" min="${state.features.today}" value="${state.features.today}" required></label></div>
  <div class="campaign-pair"><label>获取方式<select name="rule"><option value="total">累计签到</option><option value="streak">连续签到</option></select></label>
  <label>目标天数<input type="number" name="target" min="1" value="1" required></label></div>
  <label>奖励<select name="kind"><option value="points">积分</option><optgroup label="特效">${opts('effects',Object.keys(state.features.shop.effects))}</optgroup><optgroup label="称号">${opts('titles',u.titleCatalog)}</optgroup></select></label>
  <label>额外积分<input name="amount" type="number" required min="1" max="1000000" value="50"></label><p class="form-error"></p><button type="submit" class="primary">添加奖励</button></form>
  ${state.features.checkinExtras.map(x=>`<p>${x.day===x.deadline?x.day:x.day+' 至 '+x.deadline} · ${x.rule==='streak'?'连续':'累计'}签到 ${x.target} 天 · ${esc(x.reward)}${({points:' 积分',effects:'（特效）',titles:'（称号）'})[x.kind]} <button class="text-button" data-action="delete-bonus" data-id="${x.id}">删除</button></p>`).join('')||'<p>暂无额外奖励</p>'}`;
 }
 else if(settingsTab==='skills'&&u&&state.features?.skillAdmin)content=`<h2>临时禁用技能</h2><p class="modal-desc">勾选即禁用，取消勾选即可恢复。对所有房间的新选技生效，已开局的技能保留。</p><div class="admin-skills">${state.features.conveyorSkills.map(s=>`<label class="checkbox"><input type="checkbox" data-admin-skill="${esc(s.id)}" ${s.disabled?'checked':''}>${esc(s.name)}${s.testing?'（测试技能）':''}</label>`).join('')}</div>`;
 else if(settingsTab==='audio')content=`<h2>声音</h2><div class="audio-controls">${[['effects','音效'],['music','音乐'],['voice','语音']].map(([key,label])=>`<label><span>${label}<output id="volume-${key}">${Math.round(gameAudio.volumes[key]*100)}%</output></span><input type="range" min="0" max="100" value="${Math.round(gameAudio.volumes[key]*100)}" data-volume="${key}" aria-label="${label}音量"></label>`).join('')}</div><div class="phase-actions"><button class="secondary" data-action="preview-effect">试听音效</button><button class="secondary" data-action="preview-voice">试听语音</button></div>`;
 else if(!u)content='<h2>请先登录</h2><p class="modal-desc">登录后管理账号、保存模型 API 和查看战绩。</p><button class="primary" data-action="auth">登录 / 注册 →</button>';
 else if(settingsTab==='account')content=`<h2>账号信息</h2><div class="avatar-edit">${avatarHTML(u)}<div><strong>玩家 ID　${u.id}</strong><div>账号名　${esc(u.accountName)}</div>
 <label class="secondary">上传头像<input type="file" id="avatar-upload" accept="image/jpeg,image/png,image/webp"></label>
 <small role="status">选择后自动居中裁剪至 1024 × 1024 并压缩上传</small></div></div><p class="modal-desc">${u.rank?titleBadge(u.rank)+' · ':''}${u.points} 积分 · ${u.games} 场真人对局</p><form class="form" id="account-form"><label>玩家昵称<input name="nickname" value="${esc(u.name)}" required minlength="2" maxlength="18" autocomplete="nickname"></label><label>当前密码<input name="currentPassword" type="password" required autocomplete="current-password" placeholder="保存信息时验证身份"></label><label>新密码<input name="newPassword" type="password" minlength="8" maxlength="128" autocomplete="new-password" placeholder="留空表示保留当前密码"></label><p class="form-note">修改昵称不影响登录账号名。修改密码后，其他设备的登录会话将退出。</p><p class="form-error"></p><button class="primary" type="submit">保存账号信息 →</button></form><div class="divider"></div><button class="text-button" data-action="logout">退出账号 ↗</button>`;
 else if(settingsTab==='api')content=`<h2>模型 API</h2><p class="modal-desc">${pref.configured?'已配置 · 密钥已保存到本次服务的内存中':'兼容 Chat Completions 的 HTTPS API。'}</p><form class="form" id="api-settings-form"><label>API 基础地址<input name="endpoint" type="url" required value="${esc(pref.endpoint||'')}" placeholder="https://api.example.com/v1"></label><label>模型名称<input name="model" required maxlength="100" value="${esc(pref.model||'')}" placeholder="模型 ID"></label><label>API 密钥<input name="key" type="password" ${pref.configured?'':'required'} autocomplete="off" placeholder="${pref.configured?'密钥已保存；留空表示不更换':'输入你的 API Key'}"></label><p class="form-note">模型只看到自己的手牌与公开局面。无效回答或请求失败时使用规则 AI。密钥不会返回浏览器或写入数据库，服务重启后需要重新配置。模型提供商可能按请求收费。</p><p class="form-error"></p><button class="primary" type="submit">保存模型配置 →</button></form>${pref.configured?'<div class="divider"></div><button class="text-button" data-action="clear-api">清除 API 配置 ↗</button>':''}`;
 else if(settingsTab==='playtest'&&state.features?.playtest)content='<h2>自动对局</h2><div id="playtest-panel"></div>';
 else content=`<h2>积分与战绩</h2><p class="modal-desc">仅全真人对局计分。</p><div class="profile-stats"><div><strong>${u.points}</strong><small>${u.rank?titleBadge(u.rank):'未佩戴称号'}</small></div><div><strong>${u.games}</strong><small>真人对局</small></div><div><strong>${u.games?Math.round(u.wins/u.games*100):0}%</strong><small>获胜比例</small></div></div><div class="phase-actions"><button class="secondary" data-action="profile">最近战绩 →</button><button class="secondary" data-action="leaderboard">查看积分榜 →</button></div>`;
 return `<div class="flow-heading"><button class="menu-back" data-action="home">← 返回主菜单</button><h1>设置</h1></div><div class="settings-layout"><nav class="settings-tabs">${tabs.map(([k,t])=>`<button class="${settingsTab===k?'active':''}" data-action="settings-tab" data-tab="${k}">${t}<span>→</span></button>`).join('')}<div class="divider"></div><button data-action="rules">玩法手册 <span>↗</span></button></nav><section class="settings-content">${content}</section></div>`;
}
document.addEventListener('change',async e=>{
 const input=e.target;
 if(!input.dataset.adminSkill)return;
 input.disabled=true;
 try{
  await api('skill-status',{skill:input.dataset.adminSkill,disabled:input.checked});
  await sync();
  if(state.room&&modalKind==='settings')showSettingsModal();
  toast(input.checked?'技能已禁用':'技能已恢复');
 }catch(error){input.checked=!input.checked;toast(error.message);}
 finally{input.disabled=false;}
});
function showSettingsModal(){showModal('settings',settingsScreen(),'SETTINGS');mountPlaytest($('#modal #playtest-panel'));}
function navigate(next){screen=next;renderedKey='';render();window.scrollTo({top:0});}

function roomHeading(r,playing=false,history=''){
  const g=r.game;
  const promoted=g&&Object.values(g.promotions).includes(g.main);
  const mainBadge=playing&&r.mode!=='landlord'?`<span class="main-indicator">主牌 <b>${ranks[g.main]}</b>${promoted?' · 升变':''}</span>`:'';
  if(r.replay)return mainBadge?`<div class="replay-main">${mainBadge}</div>`:'';
  const active=playing&&g.phase!=='over';
  const point=r.options?.matchPoint;
  const lengthLabel=point?' · '+({6:'东风 · 6 赛点',9:'半庄 · 9 赛点',14:'全庄 · A 赛点'})[point]:'';
  const action=r.finishedWatch?'resume-finished':active&&!r.spectator?'resign':'leave';
  const short=r.spectator?'退出':active?'结束':'离开';
  const label=r.spectator?'退出观战':active?(r.single?'结束本局':'返回大厅'):'离开房间';
  return `<div class="room-heading"><div><h1>${esc(names[r.options?.skillCount?'brawl':r.mode])}<span class="muted"> · ${r.spectator?'观战':playing?'对局':'准备室'}${lengthLabel}</span></h1>${mainBadge}</div><div class="room-heading-actions">${history}${r.finishedWatch?'<button class="secondary" data-action="chat-menu">发言</button>':''}<button class="room-number" data-action="copy"><small>房间号</small>${r.code} <small>⧉</small></button><button class="secondary room-exit" data-short-label="${short}" data-action="${action}">${label} ↗</button>${active&&!r.spectator&&r.canLeave?'<button class="text-button" data-action="leave">离开房间 ↗</button>':''}</div></div>`;
}
function waiting(r) {
  if(r.mode==='conveyor')return conveyorWaiting(r);
  if(r.spectator)return roomHeading(r)+`<div class="prep-room">${preparationSeats(r)}<p>等待房主开始</p></div>`;
  const host=r.host===state.user.id;
  const rules={guandan:'四人 · 108 张 · 从 2 打到 A',landlord:'三人 · 54 张 · 叫分抢地主',trio:'三人 · 86 张 · 个人争先',basic:'四人 · 54 张 · 对座组队',standard:'四人 · '+anniversarySize(r.options.dlc)+' 张 · 对座组队'};
  return roomHeading(r)+`<div class="prep-room">${preparationSeats(r)}<div class="prep-controls"><p>${rules[r.mode]} · ${r.rated?'计入积分':'练习对局'}</p><button class="primary" data-action="start" ${!host||r.players.length!==r.capacity?'disabled':''}>${host?'开始对局 →':'等待房主开始'}</button><button class="text-button" data-action="rules">本桌玩法</button></div></div>`;

}
function table(r,g) {
  if(r.mode==='conveyor')return conveyorTable(r,g);
  const me=r.seat??r.viewSeat??0;
  let ownProfile='';
  const positions=r.capacity===3?['bottom','left','right']:r.mode==='guandan'?['bottom','right','top','left']:['bottom','left','top','right'];
  const seatGrade=seat=>g.mode==='guandan'?'等级 '+ranks[[15,3,4,5,6,7,8,9,10,11,12,13,14][g.scores[seat%2]]]:`等级 ${ranks[3+(g.scores?.[g.mode==='trio'?seat:seat%2]||0)]}`;
  const seats=r.players.map((p,s)=>{
    const relative=(s-me+r.capacity)%r.capacity;
    const finish=g.finished.indexOf(s);
    const role=g.mode!=='landlord'?seatGrade(s):g.landlord!=null?(g.landlord===s?'地主':'农民'):'';
    const played=g.seatPlays?.[s]||(!g.seatPlays&&g.lastSeat===s?{...g.last,order:1}:null);
    const playNumber=g.playNumber??1;
    const playStatus=g.phase==='play'&&!g.priorityWaiting&&g.turn===s?'<div class="playing" role="status">出牌中...</div>':'';
    const playedCards=['setup','rps'].includes(g.phase)?`<div class="seat-play opening-display">${openingDisplay(g,g.reveals.includes(s),g.ready.includes(s))}</div>`:played||playStatus?`<div class="seat-play ${played&&!played.passed&&played.order===playNumber?'latest':played&&!playStatus?'older':''}">${playStatus}${played?seatPlayCards(played,g):''}</div>`:'';
    const own=!r.spectator&&!r.replay&&s===r.seat;
    const turn=['play','bid'].includes(g.phase)&&!g.priorityWaiting&&g.turn===s;
    const portrait=`<div class="seat-portrait">${playerAvatar(p,s)}${role?`<small class="seat-role">${role}</small>`:''}</div>`;
    const count=g.counts[s];
    const meta=`<div class="seat-meta">${g.urgentLast.includes(s)?'急牌末名':g.phase==='over'&&count>0?'剩 '+count+' 张':finish>=0?'第 '+(finish+1)+' 名':count!=null?count+' 张牌':''}${p.autoplay?'<span class="autoplay-status">托管中</span>':''}${!p.connected?' · 离线':''}</div>`;
    if(own)ownProfile=`<div class="own-player ${turn?'turn':''}" data-own-seat="${s}">${portrait}${meta}</div>`;
    return `<div class="seat ${positions[relative]} ${own?'own-seat':''} ${turn?'turn':''} ${finish>=0?'finished':''}">${own?'':portrait}<div>${own?'':meta}${seatRevealedHand(r,g,s)}</div>${playedCards}${r.bubbles?.[s]?`<div class="speech-bubble" role="status" aria-label="${esc(p.name)}的发言">${esc(r.bubbles[s])}</div>`:''}</div>`;
  }).join('');
  let center='',openingActions='';
  if(g.phase==='bid') center=`<div class="table-prompt">${g.turn===me?'轮到你叫分':esc(r.players[g.turn].name)+' 正在叫分'}</div><p class="table-sub">当前最高叫分 ${g.bid} · 三分直接成为地主</p>${g.turn===me?`<div class="phase-actions">${[0,1,2,3].map(n=>`<button class="${n===3?'primary':'secondary'}" data-action="bid" data-value="${n}" ${n&&n<=g.bid?'disabled':''}>${n?n+' 分':'不叫'}</button>`).join('')}</div>`:''}`;
  else if(g.phase==='setup') {
    const count={};g.hand.forEach(c=>count[c.rank]=(count[c.rank]||0)+1);
    const promotions=g.mode==='basic'?[]:Object.keys(count).filter(k=>Number(k)<16&&count[k]>=6);
    center=`<div class="table-prompt">${g.openingFirst===null?'开局亮牌':'开局升变'}</div>${openingCountdown(g)}<p class="table-sub">${g.openingFirst===null?'无人亮牌则随机先手':esc(r.players[g.openingFirst].name)+'先出'}</p>`;
    if(!r.spectator&&g.confirmationSeats?.includes(me))openingActions=`<div class="phase-actions opening-actions">${g.openingFirst===null&&g.hand.some(c=>c.suit==='S'&&c.rank===3)&&!g.reveals.includes(me)?'<button class="secondary" data-action="reveal">亮黑桃 3</button>':''}${promotions.map(k=>`<button class="secondary" data-action="promote" data-rank="${k}" ${Number(k)===g.promotions[me]?'disabled':''}>升变 ${ranks[k]}</button>`).join('')}</div>`;
  } else if(g.phase==='rps') {
    center=`<div class="table-prompt">猜拳定先手</div>${openingCountdown(g)}`;
    openingActions=rpsActions(r,g,g.reveals.includes(me),g.ready.includes(me));
  }
  else if(g.phase==='tribute') {
    const t=g.tribute, offer=t.offers.find(o=>o.recipient===me&&!o.returned), canChoose=t.stage==='choose'&&t.receivers.includes(me)&&!t.offers.some(o=>o.recipient===me);
    center='<div class="table-prompt">进贡</div>';
    const waiting=t.offers.filter(o=>o.recipient!==null&&!o.returned).map(o=>esc(r.players[o.recipient].name)).join('、');
    openingActions=`<section class="tribute-panel"><h3>${canChoose?'选择一张贡牌':offer?(g.mode==='guandan'?'还牌 ≤ 10，没有则还最小牌':'选一张手牌返还'):'进贡进行中'}</h3><p>${canChoose?'收下贡牌后，返还一张手牌。':offer?'还给 '+esc(r.players[offer.donor].name):t.stage==='return'?'等待 '+waiting+' 还牌':'等待队友选择贡牌'}</p><div class="tribute-offers">${t.offers.map(o=>`<button class="secondary tribute-card ${['T','X'].includes(o.card.suit)?'violet-suit':['H','D'].includes(o.card.suit)||o.card.rank===17?'red':''}" data-action="tribute-pick" data-seat="${o.donor}" ${!canChoose||o.recipient!==null?'disabled':''}><span>${ranks[o.card.rank]}${suits[o.card.suit]}</span><small>${esc(r.players[o.donor].name)}${o.recipient!==null?' → '+esc(r.players[o.recipient].name):''}</small></button>`).join('')}</div></section>`;
  }
  else if(g.phase==='play') center=g.mode==='landlord'&&!g.last&&g.bottom.length?`<div class="bottom-cards">${g.bottom.map(visibleCard).join('')}</div>`:'';
  else center='<div class="table-prompt">本局已结束</div>';
  if(r.spectator&&!['setup','rps','over'].includes(g.phase)&&!(r.replay&&g.phase==='play'))center=['bid','tribute'].includes(g.phase)?'<div class="table-prompt">'+({bid:'正在叫分',tribute:'进贡中'})[g.phase]+'</div>':'';
  if(g.phase==='play'&&g.priorityWaiting)center=priorityStatus(g);
  const canPlay=!r.spectator&&g.phase==='play'&&!g.finished.includes(me)&&!r.players[me].autoplay;
  const canReturn=!r.spectator&&!r.players[me].autoplay&&g.phase==='tribute'&&g.tribute.stage==='return'&&g.tribute.offers.some(o=>o.recipient===me&&!o.returned);
  const remainingHands=g.remainingHands?`<div class="settlement-hands">${g.remainingHands.map((hand,s)=>`<section class="settlement-hand"><h3>${esc(r.players[s].name)} <small>${g.mode!=='landlord'?seatGrade(s)+' · ':''}剩余 ${hand.length} 张</small></h3><div class="settlement-cards">${hand.length?hand.map(c=>`<span class="settlement-card ${['T','X'].includes(c.suit)?'violet-suit':['H','D'].includes(c.suit)||c.rank===17?'red':''}">${ranks[c.rank]}${suits[c.suit]}</span>`).join(''):'<span class="muted">已出完</span>'}</div></section>`).join('')}</div>`:'';
  const notice=g.matchPointNotice?`<strong class="point-notice" role="status">${esc(g.matchPointNotice)}</strong>`:'';
  const result=g.phase==='over'?r.spectator?`<div class="result-banner"><h2>本局结束</h2>${notice}<p>${g.winner.map(s=>esc(r.players[s].name)).join('、')} 获胜</p>${remainingHands}</div>`:`<div class="result-banner"><h2>${g.winner.includes(me)?'胜利':'失败'}</h2>${notice}<p>${g.winner.map(s=>esc(r.players[s].name)).join('、')} 获胜<br>${r.rated?'真人对局 · '+(g.ratingChange==null?(g.winner.includes(me)?'+':'−')+(g.mode==='landlord'?24:20):(g.ratingChange>0?'+':'')+g.ratingChange)+' 积分':'练习对局 · 不结算积分'}${g.mode!=='landlord'?(g.roundComplete?(g.mode==='guandan'?'<br>过 A 成功，下轮从 2 开始':'<br>本轮结束，下轮主牌 3'):'' )+'<br>出完顺序：'+(g.finished.filter(s=>g.counts[s]===0).map(s=>esc(r.players[s].name)).join(' → ')||'尚无人出完'):''}</p>${remainingHands}${r.host!==state.user.id?'<p class="table-sub">等待房主开始下一局。</p>':''}</div>`:'';
  const options=!['landlord','basic','guandan'].includes(g.mode)&&g.hand.some(c=>c.rank===14&&c.suit==='S')?'<button class="text-button" data-action="declare-wild" hidden>指定赖子</button>':'';
  const controls=canReturn
    ? `<div class="hand-controls"><button class="text-button" data-action="deselect">清空<span class="keyboard-shortcut"> · Esc</span></button><button class="primary" data-action="tribute-return" ${selected.size!==1?'disabled':''}>还牌<span class="keyboard-shortcut"> · Enter</span></button></div>`
    : canPlay?actionDock(options):'';
  const handArea=r.spectator?'':`<section class="hand-area"><div class="hand-top">${ownProfile}<div class="hand-tools">${handTools(r)}</div></div>${openingActions}<div class="hand ${g.hand.length>23?'dense':''}">${g.hand.map(c=>card(c,canPlay||canReturn,g)).join('')}</div>${controls}</section>`;
  const summary=g.mode==='landlord'?`地主叫分 <b>${g.bid}</b>`:g.mode==='trio'?'三人个人争先':`${r.spectator?'一队':'我方'} <b>${seatGrade(me)}</b> · ${r.spectator?'二队':'对方'} <b>${seatGrade(me+1)}</b>`;
  const history=tableHistory(g,`${summary}<br>${r.rated?'计入积分与段位':'练习 · 不计积分'}`,r.replay);
  if(result&&!r.replay)return roomHeading(r,true,history)+settlement(r,result);
  return roomHeading(r,true,history)+`<div class="table-layout"><section class="board" data-table="${esc(tableKey(r))}">${seats}<div class="table-center">${center}</div></section>${r.replay?history:''}</div>${handArea}${publicHandsPanel(r,g)}${r.replay?result:''}`;
}

function showHandButton(r,g){return g.phase!=='over'?`<button class="secondary" data-action="show-hand" ${(g.publicHands||[]).some(h=>h.owner===r.seat)?'disabled':''}>${(g.publicHands||[]).some(h=>h.owner===r.seat)?'已明牌':'明牌'}</button>`:'';}
function priorityText(g){
  const clock=g.priorityClock;
  const suffix=clock&&!clock.paused?' · '+clock.remaining+' 秒':'';
  return '优先管牌'+suffix;
}
function priorityStatus(g){
  return `<div class="playing priority-clock" role="status">${priorityText(g)}</div>`;
}
function openingCountdown(g){
  const clock=g.openingClock;
  return clock?`<p class="opening-clock">${clock.waiting?'发牌或播报中':clock.remaining+' 秒'}</p>`:'';
}
function openingDisplay(g,revealed,submitted){
  const state=g.phase==='rps'&&revealed?`<div class="seat-play-label">${submitted?'已出拳':'待出拳'}</div>`:'';
  return state+(revealed?'<div class="seat-play-cards" aria-label="亮出黑桃 3"><span class="seat-play-card"><b>3</b><small>♠</small></span></div>':'');
}
function rpsActions(r,g,eligible,submitted){
  if(r.spectator)return '';
  if(!eligible||submitted)return `<p class="opening-wait">${submitted?'已出拳，等待其他玩家':'亮牌玩家正在猜拳'}</p>`;
  const report=[...g.log].reverse().find(text=>text.startsWith('猜拳平局')||text.startsWith('猜拳胜者'));
  const buttons=[['rock','石头'],['scissors','剪刀'],['paper','布']].map(([v,n])=>`<button class="secondary" data-action="rps" data-value="${v}">${n}</button>`).join('');
  return (report?`<p class="rps-feedback" role="status">${esc(report)}</p>`:'')+`<div class="phase-actions opening-actions">${buttons}</div>`;
}
function roundActions(r){
  const host=r.host===state.user.id;
  const stay=r.canLeave&&!r.single&&!r.spectator;
  const prepare=r.mode==='conveyor';
  const wait=prepare?'已留在房间，等待房主继续':stay?'已留在房间，等待房主开局':'等待房主开局';
  const next=r.spectator?'':!host&&(prepare||stay)?`<span class="round-wait" role="status">${wait}</span>`:
    `<button class="primary" data-action="${prepare?'prepare-next':'start'}" ${host?'':'disabled'}>${host?(prepare?'继续 · 选择下一局技能 →':'再来一局 →'):wait}</button>`;
  return `<nav class="round-actions" aria-label="本局结束操作">${next}${r.spectator?'':'<button class="secondary" data-action="chat-menu">发言</button>'}<button class="secondary" data-action="leave">${stay||prepare?'离开房间':'回到主菜单'}</button></nav>`;
}
function settlement(r,result){
  return `<section class="result-stage" data-table="${esc(tableKey(r))}"><div class="score-sheet"><div class="score-scroll">${result}${Object.entries(r.bubbles||{}).map(([i,text])=>`<p role="status">${esc(r.players[i].name)}：${esc(text)}</p>`).join('')}</div>${roundActions(r)}</div></section>`;
}
function preparationSeats(r){
  const capacity=r.capacity||4, host=!r.spectator&&r.host===state.user?.id;
  const positions=capacity===3?['bottom','left','right']:r.mode==='guandan'?['bottom','right','top','left']:['bottom','left','top','right'];
  const seats=Array.from({length:capacity},(_,i)=>{
    const p=r.players[i], side=positions[(i-(r.seat??0)+capacity)%capacity];
    const skill=r.mode==='conveyor'&&(p?.skill||p?.botSkill);
    const detail=p?.skillSet?.length?p.skillSet.map(k=>conveyorSkill(k)?.name).join(' · '):skill?conveyorSkill(skill)?.name:r.skillTurn===i?'选技中':p?.bot&&r.mode==='conveyor'?'等待选技':p?.bot?(p.model?'模型 AI':'规则 AI'):p?.id===r.host?'房主':p?.connected?'已落座':'暂时离线';
    if(!p&&host)return `<button class="prep-seat ${side} vacant" data-action="invite-ai"><span class="avatar">＋</span><strong>邀请 AI</strong></button>`;
    return `<div class="prep-seat ${side}${p?'':' vacant'}">${p?playerAvatar(p,i):'<span class="avatar">＋</span><strong>空座位</strong>'}${p&&r.mode!=='landlord'?'<small class="prep-grade">等级 '+ranks[r.seatGrades?.[i]??3]+'</small>':''}<small>${p?esc(detail):'等待加入'}</small>${host&&p?.bot?`<button class="seat-remove" data-action="remove" data-seat="${i}" aria-label="移除${esc(p.name)}">×</button>`:''}</div>`;
  }).join('');
  return `<div class="prep-map" data-table="prep/${esc(r.code)}"><div class="prep-count"><strong>${r.players.length}<small> / ${capacity}</small></strong><span>已入座</span></div>${seats}</div>`;
}
function playerAvatar(p,seat){
  return `<button type="button" class="avatar player-avatar" data-action="seat-profile" data-player-seat="${seat}" aria-label="查看${esc(p.name)}的玩家资料" aria-haspopup="dialog">${tableAvatar(p,seat)}</button>`;
}
async function openPlayerProfile(r,seat){
  const p=r.players[seat], dialog=$('#seat-profile');
  const detail=dialog.querySelector('.seat-profile-detail');
  dialog.querySelector('.profile-suit').innerHTML=tableAvatar(p,seat);
  dialog.querySelector('h2').textContent=p.name;
  dialog.querySelector('.profile-id').textContent=p.bot?(r.replay?'自动对局 AI':p.model?'模型 AI':'规则 AI'):'ID '+p.id;
  detail.textContent=p.bot?'AI 不计段位积分。':'正在读取积分…';
  const request=String(p.id);
  dialog.dataset.player=request;
  dialog.showModal();
  if(p.bot)return;
  try{
    const profile=p.id===state.user?.id?state.user:(await api('leaderboard?roomPlayer='+encodeURIComponent(p.id))).players.find(u=>u.id===p.id);
    if(!profile)throw Error('暂无该玩家的积分记录。');
    if(dialog.open&&dialog.dataset.player===request){
      detail.innerHTML=`<p>账号名　${esc(profile.accountName)}</p><div class="profile-score"><strong>${esc(profile.points)}</strong> 积分</div><p>${esc(profile.rank)} · ${esc(profile.games)} 场 · ${esc(profile.wins)} 胜</p>`;
    }
  }catch(error){if(dialog.open&&dialog.dataset.player===request)detail.textContent=error.message;}
}
function tableKey(r){return r.code+'/'+r.matchId;}
function handTools(r){
  const autoplay=!!r.players[r.seat]?.autoplay;
  const control=r.canWatchFinished?'<button class="secondary" data-action="watch-finished">本局转观战</button>':r.game?.phase==='over'?'':`<button class="secondary" data-action="autoplay" aria-pressed="${autoplay}">${autoplay?'取消托管':'托管'}</button>`;
  return control+'<button class="secondary chat-button" data-action="chat-menu" aria-haspopup="dialog">发言</button><button class="secondary table-tools-button" data-action="table-tools" aria-haspopup="dialog">更多</button>';
}
function actionDock(options=''){
  return `<div class="action-dock">
    <div class="action-feedback" role="status" aria-live="polite">
      <strong data-turn-label></strong><span data-play-preview></span>
    </div>
    <div class="hand-controls">
      <div class="controls-left">${options}</div>
      <div class="controls-right">
        <button class="text-button" data-action="deselect">清空<span class="keyboard-shortcut"> · Esc</span></button>
        <button class="secondary" data-action="hint">提示</button>
        <button class="secondary" data-action="pass">不出</button>
        <button class="primary" data-action="play"><span data-play-label>出牌</span><span class="keyboard-shortcut"> · Enter</span></button>
      </div>
    </div>
  </div>`;
}
function seatPlayCards(play,g){
  if(play.passed)return `<span class="pass-mark">${play.kind==='不出'?'不出':`不出（${esc(play.kind)}）`}</span>`;
  const cards=[];
  play.cards.forEach((card,i)=>{
    const effective=play.ranks[i]??card.rank, effectiveSuit=play.suits?.[i]||card.suit;
    const existing=cards.find(c=>c.rank===card.rank&&c.suit===card.suit&&!!c.deepBlue===!!card.deepBlue&&c.effective===effective&&c.effectiveSuit===effectiveSuit);
    if(existing)existing.count++;
    else cards.push({...card,effective,effectiveSuit,count:1});
  });
  return `<div class="seat-play-label">${esc(play.kind)}</div><div class="seat-play-cards">${cards.map(c=>{
    const changed=c.rank!==c.effective||c.suit!==c.effectiveSuit;
    const effectiveLabel=(g.mode==='conveyor'&&c.effective===g.main&&c.rank!==c.effective?'主':'')+ranks[c.effective]+(suits[c.effectiveSuit]||'○');
    return `<span class="seat-play-card ${c.deepBlue?'deep-blue':['T','X'].includes(c.suit)?'violet-suit':['H','D'].includes(c.suit)||c.rank===17?'red':''}" data-suit="${esc(c.suit)}" title="${ranks[c.rank]}${suits[c.suit]||'○'}${changed?' → '+effectiveLabel:''}"><b>${ranks[c.rank]}${c.count>1?`<em>×${c.count}</em>`:''}</b><small>${suits[c.suit]||'○'}${changed?'<span class="played-change '+(['T','X'].includes(c.effectiveSuit)?'violet-suit':['H','D'].includes(c.effectiveSuit)?'red':'black')+'">→'+effectiveLabel+'</span>':''}</small></span>`;
  }).join('')}</div>`;
}
function tableHistory(g,summary,replay=false){
  const wide=replay&&globalThis.matchMedia?.('(min-width: 1000px) and (min-height: 540px)').matches;
  return `<details class="table-archive" data-table-panel="history" ${wide?'open':''}><summary>牌桌动态</summary><div class="table-log"><div class="match-meta">${summary}</div><div class="log-entries">${g.log.map(text=>`<div class="log-entry">${esc(text)}</div>`).join('')}</div><button class="text-button" data-action="rules">玩法手册</button></div></details>`;
}
function visibleCard(c,g){
  const main=['standard','trio','basic','conveyor','guandan'].includes(g?.mode)?g.main:null;
  const face=rank=>(rank===main?'主':'')+ranks[rank];
  const changed=c.effective!==undefined&&c.effective!==c.rank;
  return `<span data-suit="${esc(c.suit)}" class="${c.deepBlue?'deep-blue':['T','X'].includes(c.suit)?'violet-suit':['H','D'].includes(c.suit)||c.rank===17?'red':''}">${face(c.rank)}${suits[c.suit]||''}${changed?'→'+face(c.effective):''}</span>`;
}
function seatRevealedHand(r,g,seat){
  if(g.phase==='over')return '';
  const hands=(g.publicHands||[]).filter(h=>h.owner===seat);
  if(!hands.length)return '';
  const name=esc(r.players[seat].name),id=(r.replay?'replay':'table')+'-revealed-'+seat;
  const cards=hands.flatMap(h=>h.cards);
  return `<button class="seat-reveal" data-reveal-hand="${id}" aria-haspopup="dialog" aria-label="查看${name}的全部明牌"><small>明牌</small><span class="reveal-strip">${cards.slice(0,12).map(c=>visibleCard(c,g)).join('')}</span><b>${cards.length>12?'…':'›'}</b></button>
    <dialog class="reveal-sheet" id="${id}" aria-label="${name}的明牌"><header><strong>${name} · 明牌</strong><button class="icon-button" data-close-revealed aria-label="关闭明牌">×</button></header>
    ${hands.map((h,i)=>`<div>${hands.length>1?'手牌 '+(i?'B':'A')+' · ':''}${h.cards.length} 张<div class="public-hand-cards">${h.cards.map(c=>visibleCard(c,g)).join('')}</div></div>`).join('')}</dialog>`;
}
function tableAvatar(p,seat){
  const version=p.avatar||(typeof state!=='undefined'&&p.id!=null&&state.user?.id===p.id&&state.user.avatar);
  if(version&&!p.bot)return `<img class="table-face" alt="" src="/api/avatar?v=${encodeURIComponent(version)}">`;
  const color=['#395b86','#965338','#307568','#744a90'][seat%4]||'#395b86';
  const icon=p.bot?`<path stroke="white" stroke-width="2" d="M20 8v6"/><circle cx="20" cy="8" r="2"/><rect x="7" y="13" width="26" height="18" rx="6"/><path stroke="${color}" stroke-width="4" d="M15 20v5m10-5v5"/>`:
    '<circle cx="20" cy="15" r="8"/><path d="M4 40a16 15 0 0 1 32 0Z"/>';
  return `<svg class="table-face" aria-hidden="true" viewBox="0 0 40 40" fill="white"><circle cx="20" cy="20" r="20" fill="${color}"/>${icon}</svg>`;
}
function publicHandsPanel(r,g){
  const hands=g.publicHands||[];
  if(!r.spectator||g.phase==='over'||!hands.length)return '';
  return `<details class="public-hands spectator-hands" data-table-panel="public" open><summary>全员手牌</summary><div class="public-hand-grid">${hands.map(h=>`<section><strong>${tableAvatar(r.players[h.owner],h.owner)}${esc(r.players[h.owner].name)}${hands.filter(other=>other.owner===h.owner).length>1?' · '+(hands.find(other=>other.owner===h.owner)===h?'A':'B'):''} <small>${h.cards.length} 张</small></strong><div class="public-hand-cards">${h.cards.map(c=>visibleCard(c,g)).join('')}</div></section>`).join('')}</div></details>`;
}
function showAuth(tab='login') {
  authTab=tab;
  showModal('auth',`<h2 class="modal-title">${tab==='login'?'登录':'注册'}</h2><div class="switch-tabs"><button data-action="auth-login" class="${tab==='login'?'active':''}">登录</button><button data-action="auth-register" class="${tab==='register'?'active':''}">注册</button></div><form class="form" id="auth-form"><label>账号名<input name="name" required minlength="2" maxlength="18" autocomplete="username" placeholder="登录用的固定账号名"></label><label>密码<input name="password" type="password" required minlength="8" maxlength="128" autocomplete="${tab==='login'?'current-password':'new-password'}" placeholder="至少 8 个字符"></label><p class="form-error"></p><button class="primary full" type="submit">${tab==='login'?'登录':'注册'} →</button><p class="form-note">${tab==='register'?'初始 1000 积分。注册后可在设置中修改玩家昵称。':''}</p></form>`,'WELCOME TO THE CLUB');
}
function showCreate(mode='landlord') {
  createMode=mode;
  const brawl=mode==='brawl';
  if(brawl)mode='conveyor';
  const single=screen==='single',capacity=mode==='landlord'||mode==='trio'?3:4,pref=state.preferences||{};
  const advanced=['standard','trio','conveyor'].includes(mode);
  const lengthField=brawl?'<label>每人技能数<select name="skillCount"><option value="2">2 个</option><option value="3">3 个</option><option value="4">4 个</option></select></label><p class="form-note">每轮每人选一个技能，自己不能重复选。开局发牌数、保留数分别取最大值。抽牌方式冲突时，先选的技能优先。</p>':mode==='guandan'?'<p class="form-note">对座组队，每人 27 张。从 2 打到 A，红桃级牌自动配牌，次副起进贡。三次冲 A 未过退回 2。</p>':mode==='standard'?`<label>对局长度<select name="matchPoint"><option value="6">东风 · 6 赛点</option><option value="9">半庄 · 9 赛点</option><option value="14" selected>全庄 · A 赛点</option></select></label><p class="form-note">升级最多到赛点。已到赛点的队伍再次获胜，双方重回等级 3。</p>`:'';
  const options=`${mode==='conveyor'?conveyorCreateOptions():''}${advanced?'<label class="checkbox"><input type="checkbox" name="disableAdvancedHui">不启用回进阶版</label><label class="checkbox"><input type="checkbox" name="disableAdvancedDead">不启用死压进阶版</label>':''}${['basic','standard'].includes(mode)?'<label class="checkbox"><input type="checkbox" name="tribute">启用进贡</label>':''}${['standard','conveyor'].includes(mode)?anniversaryOptions():''}`;
  showModal('create',`<h2 class="modal-title">${esc(names[createMode])}</h2><form class="form" id="create-form">${lengthField}<fieldset class="ai-invitation"><legend>${single?'AI 对手':'邀请 AI'}</legend>${single?`<p class="form-note">${capacity-1} 位 AI</p>`:`<label>邀请人数<select name="botCount">${Array.from({length:capacity},(_,n)=>`<option value="${n}">${n===0?'不邀请':n+' 位 AI'}</option>`).join('')}</select></label>`}<label data-ai-type ${single?'':'hidden'}>AI 类型<select name="aiType"><option value="rules">规则 AI</option><option value="model" ${pref.configured?'':'disabled'}>模型 AI ${pref.configured?'· '+esc(pref.model):'· 需配置 API'}</option></select></label></fieldset>${!single?'<fieldset class="room-access"><legend>房间权限</legend><label>加入方式<select name="joinPolicy"><option value="match" selected>允许匹配加入</option><option value="code">仅房间号加入</option></select></label><label class="checkbox"><input type="checkbox" name="disableSpectators">不允许观战</label></fieldset>':''}${options?`<details class="room-options"><summary>规则选项${advanced?' · 默认开启进阶规则':''}</summary><div>${options}</div></details>`:''}<div class="create-submit"><p class="form-note">${single?'单人模式不计积分。':'全真人对局计分，含 AI 对局不计分。'}</p><p class="form-error" role="alert"></p><button class="primary full" type="submit">${single?'开始单人游戏':'创建房间'} →</button></div></form>`);
}

function anniversarySize(d){
 return 110+(d?.urgent||0)+(d?.aces||0)+(d?.delta?26:0)+(d?.jokers?2:0);
}
function anniversaryValues(form){
 const e=form.elements;
 return e.extraUrgent?{urgent:Number(e.extraUrgent.value),aces:Number(e.extraAces.value),delta:e.extraDelta.checked,jokers:e.extraJokers.checked}:false;
}
function anniversaryOptions(){
 const counts=n=>Array.from({length:n+1},(_,i)=>`<option value="${i}">${i} 张</option>`).join('');
 return `<details class="room-options"><summary>Fieldlark三周年DLC</summary><div>
 <label>额外加入急牌（最多 7 张）<select name="extraUrgent">${counts(7)}</select></label>
 <label>额外加入黑桃 A（最多 3 张）<select name="extraAces">${counts(3)}</select></label>
 <label class="checkbox"><input type="checkbox" name="extraDelta">加入 Δ 花色（A 至 K 各两张，共 26 张）</label>
 <label class="checkbox"><input type="checkbox" name="extraJokers">加入额外王牌（大王、小王各一张）</label>
 </div></details>`;
}

function avatarHTML(u){
 return u.avatar?`<img class="avatar-face" alt="" loading="lazy" src="/api/avatar?v=${encodeURIComponent(u.avatar)}">`:`<span class="avatar-face">${esc(Array.from(u.name)[0]||'?')}</span>`;
}
async function uploadAvatar(input){
 const file=input.files[0];
 if(!file)return;
 const note=input.closest('.avatar-edit').querySelector('small');
 input.disabled=true;
 note.textContent='正在处理头像…';
 let img;
 try{
  if(typeof createImageBitmap==='function'){
   try{img=await createImageBitmap(file);}catch{/* Fall back to an inline image for older codecs. */}
  }
  if(!img){
   const reader=new FileReader();
   const data=await new Promise((resolve,reject)=>{
    reader.onload=()=>resolve(reader.result);
    reader.onerror=()=>reject(reader.error);
    reader.readAsDataURL(file);
   });
   img=new Image();
   img.src=data;
   await img.decode();
  }
  const width=img.naturalWidth||img.width,height=img.naturalHeight||img.height;
  const canvas=document.createElement('canvas');
  canvas.width=canvas.height=1024;
  const ctx=canvas.getContext('2d'),side=Math.min(width,height);
  ctx.fillStyle='#fff';ctx.fillRect(0,0,1024,1024);
  ctx.imageSmoothingQuality='high';
  ctx.drawImage(img,(width-side)/2,(height-side)/2,side,side,0,0,1024,1024);
  for(const quality of [.9,.8,.65,.45]){
   const image=canvas.toDataURL('image/jpeg',quality).split(',')[1];
   if(image.length>1398100)continue;
   await api('avatar',{image});
   await sync();
   if(state.room&&modalKind==='settings')showSettingsModal();
   toast('头像已更新');
   return;
  }
  throw Error('图片压缩后仍过大，请换一张图片。');
 }catch(err){note.textContent=err.name==='EncodingError'?'无法读取图片，请换一张图片。':err.message;}
 finally{img?.close?.();input.disabled=false;input.value='';}
}
let rankedPlayers=[];
function rankedProfile(p){
 const rate=p.games?(100*p.wins/p.games).toFixed(1)+'%':'—';
 return `<div class="rank-profile">${avatarHTML(p)}<h2>${esc(p.name)}</h2><p>ID ${p.id} · ${p.points} 积分</p><p>账号名　${esc(p.accountName)}</p></div>
 <div class="profile-stats"><div><strong>${rate}</strong><small>胜率</small></div><div><strong>${p.games}</strong><small>真人对局</small></div><div><strong>${p.wins}</strong><small>胜场</small></div></div>
 <p>已装备称号　${p.rank?titleBadge(p.rank):'未佩戴'}</p><p>已装备特效　${esc(p.effect||'未装备')}</p>
 <button class="secondary full" data-action="leaderboard">返回积分榜</button>`;
}
async function showLeaderboard(){
 requireUser(async()=>{
  showModal('leaderboard','<h2 class="modal-title">积分榜</h2><div class="empty">加载中…</div>','THE LEADERBOARD');
  try{
   const d=await api('leaderboard');
   if(modalKind!=='leaderboard')return;
   rankedPlayers=d.players;
   $('#modal-content').innerHTML='<h2 class="modal-title">积分榜</h2><p class="modal-desc">点击头像查看玩家资料</p>'+rankedPlayers.map((p,i)=>`<div class="leader-row ranked"><span class="place">${String(i+1).padStart(2,'0')}</span>
   <button class="avatar-link" data-action="rank-profile" data-index="${i}" aria-label="查看${esc(p.name)}的资料">${avatarHTML(p)}</button>
   <div>${esc(p.name)}${p.id===state.user.id?' · 你':''}<small>${p.rank?titleBadge(p.rank)+' / ':''}${p.wins} 胜 ${p.games} 场</small></div><span class="points">${p.points}</span></div>`).join('');
  }catch(e){toast(e.message);}
 });
}
async function showProfile(){requireUser(async()=>{const u=state.user;showModal('profile',`<h2 class="modal-title">${esc(u.name)}</h2>${u.rank?`<p class="modal-desc">${titleBadge(u.rank)}</p>`:''}<div class="profile-stats"><div><strong>${u.points}</strong><small>当前积分</small></div><div><strong>${u.games}</strong><small>真人对局</small></div><div><strong>${u.games?Math.round(u.wins/u.games*100):0}%</strong><small>获胜比例</small></div></div><div id="history"><p class="empty">正在加载战绩…</p></div><div class="divider"></div><button class="secondary full" data-action="logout">退出账号</button>`,'PLAYER ARCHIVE');try{const d=await api('history');if(modalKind!=='profile')return;$('#history').innerHTML=d.history.length?''+d.history.map(h=>`<div class="leader-row"><span>${h.delta>0?'胜':'负'}</span><div>${names[h.mode]}<small>${new Date(h.created*1000).toLocaleString('zh-CN')}</small></div><span class="points">${h.delta>0?'+':''}${h.delta}</span></div>`).join(''):'<p class="empty">暂无真人战绩。</p>';}catch(e){toast(e.message);}});}
function showRules(){
 if(state.room?.mode==='guandan'){
  showModal('rules',`<h2>经典掼蛋</h2><p>四人两队，对座搭档。两副牌共 108 张，每人 27 张。从 2 开始，首副随机先手，逆时针出牌。可选择不出，一圈无人压制时由最后出牌者领出，已走完则由搭档接风。</p>
  <h3>牌型与大小</h3><p>大王 ＞ 小王 ＞ 级牌 ＞ A 至 2。红桃级牌自动配成除王外的牌，多解时取能压过上家的最强解。单张、对子、三张、三带一对、三连对、钢板（两连三张）、五张顺子须同型比较。连续牌按原点数，A 可作 1，不可跨 K 接 2。</p>
  <p>四大天王 ＞ 六张及以上炸弹 ＞ 同花顺 ＞ 五炸 ＞ 四炸 ＞ 普通牌型。炸弹先比张数，再比点数。</p>
  <h3>升级与进贡</h3><p>头游的搭档为二、三、四游时分别升 3、2、1 级，最高停在 A。打 A 方拿头游且搭档非末游即过关，三次冲 A 失败退回 2。</p>
  <p>下游向头游进贡最大牌（红桃级牌除外）。双下时两人进贡，大贡给头游，同点时由头游的下家向头游进贡并先出。还牌不超过 10，否则还最小牌。大贡方先出，进贡方持两张大王则抗贡，由头游先出。</p>`);
  return;
 }
 if(state.room?.mode==='conveyor'){conveyorRules();return;}
 showModal('rules',`<h2 class="modal-title">玩法手册</h2><div class="switch-tabs"><button class="active" data-action="rules-classic">斗地主</button><button data-action="rules-special">4A4A4 2.4</button></div><div id="rule-text" class="rules"></div>`,'THE RULEBOOK');ruleText('classic');
}
function ruleText(type){
 $$('.switch-tabs button').forEach(b=>b.classList.toggle('active',b.dataset.action==='rules-'+type));
 $('#rule-text').innerHTML=type==='classic'?`<h3>三人 · 一副牌</h3><p>每人 17 张，余下 3 张归地主。顺时针轮流叫 1–3 分，只能叫更高的分；叫 3 分立即成为地主。全部不叫时，本实现将最后叫分玩家设为 1 分地主。</p><h3>常见牌型</h3><p>单张、对子、三张、三带一、三带一对、顺子（至少 5 张，不含 2 和王）、连对（至少 3 对）、飞机及带单/带对、四带二、四带两对。飞机的翅膀不能包含机身点数；单翼允许同点。</p><p>相同牌型、相同张数比大小。四张同点炸弹压普通牌；一小王加一大王为最大王炸。点数 3 最小，2 大于 A，大王最大。</p><h3>胜负与积分</h3><p>地主先出完则地主胜，任一农民先出完则两位农民胜。全真人牌桌胜方每人 +24，负方每人 −24，最低 0；有 AI 不结算积分。</p>`:`<h3>标准版与变体</h3><p>标准版四人，基础 110 张，含两副牌和两张急牌。标准版和传送带可通过 Fieldlark三周年DLC 自选加牌，最多 148 张。对座组队，主牌初始为 3，点数大于 2、小于小王。主牌可按原点数组成顺子、连对和飞机；2 和王不参与连续牌型。</p><p>三人 86 张：去掉两副牌的黑桃 3–K、两张小王和一张急牌，加入一张大王；每人独立争先。基础版四人 54 张：一副牌，三张起炸，顺子至少三张、连对至少两对，不允许任何带牌组合，仅额外支持勾、叉、4A4，同样亮黑桃 3 定先手，不使用升变。</p><p>Fieldlark DLC 额外加入黑桃 A ×5、Delta A ×2、Delta 2–K 各2张、大小王各1张、急牌×7，共额外40张。可在创建标准房间时选择。</p><h3>开局</h3><p>可展示至少六张原生同点牌进行升变，多人升变取自然点数最大的牌为主。全桌共用 10 秒亮牌和升变，倒计时结束自动继续。多人亮黑桃 3 时用猜拳决定先手，每轮共用 10 秒，可同时出拳。无人亮牌时随机选先手。下一局由上一局最先出完者先发牌、先出牌。正常出牌按顺时针轮转。</p><h3>带牌</h3><p>标准版与三人版：N 张同点牌可带 1 至 N−2 个单位（N 至少为 3）。单位按单牌或对子计数。同点对子可以重复携带，大小王也可配对。首出时飞机优先，例如 55556666 算四张飞机。扣除飞机主体后，多出的同点牌也可作单牌或组成对子带出。其余带牌能全部配对就优先按对子计算，例如 6666AA 为四带一对，6666667777 为六带两对。单牌附件按实际张数计算，允许混合单牌、对子及更多同点牌。例如五带三可带一单加一对，六带四可带两单加一对或一单加三张同点牌；全部对子也可按张数跟单牌附件。附件不能与主组同点。连续两组及以上同样张数的主体也可组成飞机：每组四张可带一或两个单位，每组五张可带一至三个单位，以此类推；各组带牌单位数及类型一致。相同主组张数、附件单位数与单位类型才可比大小。基础版不允许带牌。</p><h3>特殊出牌</h3><p>大小王可压普通点，不能参与其他特殊管牌。</p><table><tr><th>出法</th><th>条件与效果</th></tr><tr><td>叉</td><td>两张同点，管同点单张；叉后只能勾，无人勾则叉牌者继续出牌。</td></tr><tr><td>勾</td><td>一张同点，管叉出的两张牌；勾后可用同点对子再叉，再用同点单牌勾；无人再叉则勾牌者自由出牌。</td></tr><tr><td>点</td><td>一张同点，管非勾叉对子。</td></tr><tr><td>死点</td><td>用同点单张点对 2 或对主牌，取得自由牌权。传送带中，死点者先抽牌，其余玩家自动不出并抽牌，然后由死点者领出。</td></tr><tr><td>压</td><td>普通点之后按出牌顺序响应。轮到自己时，可用一张大王、小王、2 或主牌压点，取得自由牌权。</td></tr><tr><td>死压</td><td>三张同点，管非勾叉对子，直接获牌权。进阶版可用四张同点截获死压牌权。</td></tr><tr><td>回</td><td>同花色单牌管小于 2 的非特殊单牌，每轮一次。进阶版要求相同牌型、张数，主体各点数组的花色构成逐组相同，带牌附件任意；不比较点数。2 和主牌不能作为双方主体。附件仍须符合带牌规则，且不能包含王。</td></tr><tr><td>黑桃 A</td><td>可以作为普通 A 单出；组合中可代替 3 到 2 的普通牌，不能代替王或急牌。可自动配牌或手动指定替代点数和花色。</td></tr><tr><td>急牌</td><td>可同时选多张急牌，每张搭配一张非急牌，在正式出牌阶段随时一起赠给同一位仍在场的其他玩家，公开显示赠送牌的花色与点数；急牌弃掉，不占出牌次数，可继续正常出牌或使用急牌。仅剩一张急牌自动末名。</td></tr></table><h3>炸弹与 4A4A4</h3><p>四炸 &lt; 双王 &lt; 五炸 &lt; 六炸 &lt; 三王 &lt; 七炸 &lt; 八炸 &lt; 四王 &lt; 九炸 &lt; 十炸 &lt; 基础 4A4A4 &lt; 更大 4A4A4。炸弹可以管普通牌；叉只能用勾管，勾可以再叉再勾。更多同点炸弹继续按张数排列。</p><p>标准 4A4A4 至少三张 4 和两张 A，4 的数量必须多于 A；等级只计算能配齐的组合：至少三张 4、两张 A，使用全部 A 和比 A 多一张的 4 计级；额外的 4 可以一起出，但不升级，例如 44444AA 与 444AA 同级。基础版最低两张 4 和一张 A。</p><h3>优先管牌</h3><p>叉、勾、点、死压可在优先窗口直接响应。联机限时十秒；窗口结束后，只能按当前桌面继续出牌。</p><h3>进贡</h3><p>创建房间时可勾选启用，默认关闭。启用后，下一局发牌后，被抓住的玩家交出最大普通牌（急牌不参与）。抓一人时首位出完者收贡；抓两人时胜方对家各选一张贡牌。收贡者分别还任意一张手牌给对应进贡者，完成后才能开局。</p><h3>胜负、主牌与爆牌</h3><p>其他在场玩家都不出时，牌权持有者可任意领出合法牌型。四人局已出完者的最后一手无人管牌时，牌权交给其仍在场的对家。四人局首位出完者所在队获胜，其对家出完后剩 1 人升 1 级、剩 2 人升 2 级、无人剩余不升级；败队不升级。两队各自从 3 升至 A，超过 A 停在 A；已达 A 的队伍再次升级时本轮结束，下一轮两队归零、主牌回 3 并重新亮黑桃 3。轮内后续对局不再亮黑桃 3，下一局使用胜队的主牌。三人各自累计等级，第一位出完者获胜并升两级，第二位出完者升一级。升级最多到 A，任一已达 A 的玩家再次升级时，本局结算后全员回到 3。下一局使用第一名的主牌。</p><p>每人每局首次降至 10 张及以下时公布剩余张数，此后不再重复爆牌。“分”玩法停用。真人 4A4A4 胜方 +20、负方 −20，有 AI 不结算积分。多人对局返回大厅后由规则 AI 托管座位，对局继续；单人模式可随时结束本局。</p><h3>称号</h3><p>所有玩家均可选择墨线新秀。默认不佩戴，可在装备页面选择已获得的称号。</p>`;
}
function $$(s){return [...document.querySelectorAll(s)];}
async function gameAction(action,extra={}){
  const room=state.room;
  if(!room)return;
  if(action==='skill'&&room.options?.skillCount)extra={skillKey:room.game.conveyor.skill,...extra};
  const opening=room.game?.openingClock;
  const window=opening&&['reveal','promote','rps'].includes(action)?{matchId:room.matchId,openingPhase:room.game.phase,openingRound:opening.round}:{};
  return await mutation('action',{action,revision:room.revision,...window,...extra});
}
function wildRank(value){return typeof value==='object'?value?.rank:value;}
function wildcardPayload(){
  const cards=(state.room?.game?.hand||[]).filter(c=>selected.has(c.id));
  const wildIds=new Set(cards.filter(c=>(c.rank===14&&c.suit==='S'||[13,14].includes(c.rank)&&(state.room?.game?.conveyor?.skill==='wild'||state.room?.game?.conveyor?.skillSet?.includes('wild')))&&(!state.room?.game?.conveyor||!splitFor(c.id))).map(c=>c.id));
  if(!wildIds.size)return undefined;
  if(state.room?.game?.conveyor?.skill!=='wild'&&cards.every(c=>c.rank===14)&&(!state.room?.game?.conveyor||!conveyorDouble||!activeSplits().length))return undefined;
  const map=Object.fromEntries(Object.entries(wildcardMap).filter(([id,value])=>wildIds.has(id)&&wildRank(value)>=3&&wildRank(value)<=((state.room?.game?.conveyor?.skill==='wild'||state.room?.game?.conveyor?.skillSet?.includes('wild'))?17:15)));
  return Object.keys(map).length?map:undefined;
}
function urgentSelected(){
 return !!state.room?.game?.hand?.some(c=>selected.has(c.id)&&(c.effective??c.rank)===18);
}
function selectedPlay(){
  const c=state.room.game.conveyor;
  const args={ids:[...selected]};
  const wild=wildcardPayload();
  if(wild!==undefined)args.wildcard=wild;
  if(c){
    args.actor=c.actor;
    const splits=activeSplits();if(splits.length)args.double=splits.length===1?splits[0]:splits;
  }
  return args;
}
let lastReminder=null, lastRotation=null;
let previewKey='', previewTimer, previewText='';
function refreshActionFeedback(r,g){
  const canUrgent=urgentSelected()&&(!!g.conveyor||['standard','trio'].includes(g.mode));
  updateActionFeedback(r,g,canActNow(r,g),canUrgent);
}
function updateActionFeedback(r,g,canAct,canUrgent){
  const feedback=$('.action-feedback');
  if(!feedback)return;
  const clock=g.priorityClock;
  const ownsClock=clock?.mine;
  const special=g.response?.moves?.[0]?.label;
  const yourTurn=g.turn===r.seat&&(!g.conveyor||g.conveyor.turnActor===g.conveyor.actor);
  const banned=!!g.conveyor?.resources?.ban;
  let turnLabel;
  if(ownsClock)turnLabel=(special?'可'+special:'优先管牌')+' · '+(clock.paused?'计时暂停':clock.remaining+' 秒');
  else if(clock)turnLabel='等待优先管牌';
  else if(g.priorityWaiting)turnLabel=g.response?'轮到你 · '+(special?'可'+special:'优先管牌'):'等待优先管牌';
  else if(yourTurn&&g.conveyor?.resources?.actingFor!=null)turnLabel='替身 · 代为跟牌';
  else if(yourTurn)turnLabel=banned?'轮到你 · 禁手':g.conveyor?.mustScavenge?'轮到你 · 取牌并跳过':special?'轮到你 · 可'+special:g.last&&g.lastSeat!==(g.conveyor?.actor??r.seat)?'轮到你 · 跟牌':'轮到你 · 自由出牌';
  else if(special&&canAct)turnLabel='可'+special;
  else turnLabel=r.players[g.turn].name+' · 出牌中';
  if(yourTurn&&g.autoPassSeconds!=null)turnLabel+=' · '+g.autoPassSeconds+' 秒后自动不出';
  const turn=$('[data-turn-label]',feedback);
  updateDebugPanel(r);
  const turnText=turnLabel+(r.audioWaiting?(canAct&&!banned||canUrgent?' · 播报中，可出牌':' · 播报中'):'');
  if(turn.textContent!==turnText)turn.textContent=turnText;
  const myAction=canAct&&!banned&&!g.conveyor?.waiting&&!r.players[r.seat].autoplay;
  feedback.classList.toggle('your-action',myAction);
  const reminder=myAction?tableKey(r)+'/'+(g.conveyor?.actor??r.seat):null;
  if(reminder&&reminder!==lastReminder&&turn.animate&&!window.matchMedia('(prefers-reduced-motion: reduce)').matches){
    turn.animate([{backgroundColor:'#ffce58'},{backgroundColor:'transparent'}],{duration:650});
  }
  lastReminder=reminder;

  const args=selected.size&&!banned&&!g.conveyor?.mustScavenge&&!canUrgent&&(canAct||r.audioWaiting)&&!urgentSelected()?selectedPlay():null;
  const key=args?JSON.stringify([tableKey(r),r.revision,args]):'';
  const output=$('[data-play-preview]',feedback);
  if(key!==previewKey){
    clearTimeout(previewTimer);
    previewKey=key;
    previewText='';
    if(key)previewTimer=setTimeout(async()=>{
      try{
        const result=await api('play-preview',{...args,revision:r.revision});
        if(key!==previewKey||!state.room||tableKey(state.room)!==tableKey(r)||state.room.revision!==r.revision)return;
        previewText=result.stale?'':(result.kind||result.reason||'');
        const current=$('[data-play-preview]');
        if(current&&previewText)current.textContent=previewText;
      }catch{/* Older sessions and transient disconnects still allow ordinary submission. */}
    },100);
  }
  const summary=urgentSelected()?(g.conveyor?'急牌 · 选择效果':'急牌 · 赠牌'):selected.size?previewText||selected.size+' 张已选':'';
  if(output.textContent!==summary)output.textContent=summary;
}
function showWildcard(){
  const fresh=state.room?.game?.hand.filter(c=>selected.has(c.id))||[];
  const wild=fresh.filter(c=>(c.rank===14&&c.suit==='S'||[13,14].includes(c.rank)&&(state.room?.game?.conveyor?.skill==='wild'||state.room?.game?.conveyor?.skillSet?.includes('wild')))&&(!state.room?.game?.conveyor||!splitFor(c.id)));
  if(state.room?.game?.conveyor?.skill!=='wild'&&!state.room?.game?.conveyor?.skillSet?.includes('wild')&&fresh.length>1&&fresh.every(card=>card.rank===14)&&!(state.room?.mode==='conveyor'&&activeSplits().length>0)){toast('全是 A 时按原点数和花色出牌。');return;}
  const conveyor=state.room?.mode==='conveyor', label=(state.room?.game?.conveyor?.skill==='wild'||state.room?.game?.conveyor?.skillSet?.includes('wild'))?'A 和 K':'黑桃 A';
  if(!wild.length||selected.size===1){toast('单张牌不能替代，请再选一张牌。');return;}
  const autoButton='<button type="button" class="secondary full" data-action="auto-wild">自动配最大牌型</button>';
  if(conveyor){
    const options=wild.map((c,i)=>{
      const declared=wildcardMap[c.id];
      const points=wildRanks().concat(label==='A 和 K'?[16,17]:[]).map(n=>[n,ranks[n]]);
      const rankOptions=skillOptions('rank:'+c.id,'第 '+(i+1)+' 张 '+ranks[c.rank]+suits[c.suit]+' 的点数',points,{value:wildRank(declared)??c.rank});
      const suitPicker=skillOptions('suit:'+c.id,'花色',suitOptions(),{className:'skill-suit-options',value:declared?.suit??c.suit});
      return `<section class="skill-card-pair">${rankOptions}${suitPicker}</section>`;
    }).join('');
    showModal('wildcard',`<h2 class="modal-title">${label} 配牌</h2><form class="form" id="wildcard-form">${options}<button class="primary full" type="submit">确认配牌</button>${autoButton}</form>`);
    return;
  }
  showModal('wildcard',`<h2 class="modal-title">${label} 配牌</h2><p class="modal-desc">每张${label}可以独立代替非王牌。选择 A 表示保留原点数。</p><form class="form" id="wildcard-form">${wild.map((c,i)=>`<label>第 ${i+1} 张${label}<select name="rank:${esc(c.id)}">${wildRanks().map(n=>`<option value="${n}" ${n===(wildRank(wildcardMap[c.id])||14)?'selected':''}>${ranks[n]}</option>`).join('')}</select><select name="suit:${esc(c.id)}" aria-label="替代花色">${Object.entries(suits).filter(([s])=>['S','H','C','D'].includes(s)||s==='T'&&state.room.options.dlc?.delta).map(([s,label])=>`<option class="${s==='T'?'violet-suit':''}" value="${s}" ${s===(wildcardMap[c.id]?.suit||c.suit)?'selected':''}>${label}</option>`).join('')}</select></label>`).join('')}<button class="primary full" type="submit">确认配牌 →</button>${autoButton}</form>`,'WILDCARD DECLARATION');
}
function selectionUpdate(){
 if(state.room?.mode==='conveyor')conveyorAfterRender();
 $$('.hand .card').forEach(b=>{b.classList.toggle('selected',selected.has(b.dataset.card));b.setAttribute('aria-pressed',selected.has(b.dataset.card));});
 const returned=$('[data-action="tribute-return"]');if(returned)returned.disabled=selected.size!==1;
 const g=state.room.game,r=state.room;
 if(g.conveyor?.skill==='stash'&&stashView){
   const add=$('[data-action="cv-retrieve"]');
   if(add){add.disabled=!selected.size||r.players[r.seat].autoplay;add.dataset.ready=add.disabled?'off':'play';}
   return;
 }
 const ownTurn=g.turn===r.seat&&(!g.conveyor||g.conveyor.turnActor===g.conveyor.actor);
 const canAct=canActNow(r,g);
 const pass=$('[data-action="pass"]');
 if(pass){
   const declining=!!g.response&&(g.priorityWaiting||g.priorityClock||g.conveyor?.directPending||!ownTurn);
   pass.value=declining?'priority-decline':'pass';
   pass.textContent=declining?'放弃优先':'不出';
   pass.disabled=r.players[r.seat].autoplay||!!g.conveyor?.waiting||!canAct||!g.response&&((!g.last||g.lastSeat===(g.conveyor?g.conveyor.actor:r.seat))&&!g.conveyor?.resources?.ban&&g.conveyor?.resources?.actingFor==null);
 }
 const urgent=urgentSelected();
 const canUrgent=urgent&&(g.conveyor?true:['standard','trio'].includes(g.mode));
 const btn=$('[data-action="play"]');
 if(btn){
   $('[data-play-label]').textContent=urgent?'急!':'出牌';
   const blocked=(urgent?!canUrgent:!!g.conveyor?.waiting||!canAct||g.conveyor?.directPending&&!g.response||!!g.conveyor?.resources?.ban||g.conveyor?.mustScavenge)||r.players[r.seat].autoplay;
   btn.disabled=blocked||!selected.size;
   btn.dataset.ready=blocked?'off':selected.size?'play':'select';
 }
 const hint=$('[data-action="hint"]');if(hint)hint.disabled=!!g.conveyor?.mustScavenge;
 const wildcardButton=$('[data-action="declare-wild"]');
 if(wildcardButton){
   const hasOther=(g.conveyor?.skill==='wild'||g.conveyor?.skillSet?.includes('wild'))&&selected.size>1||g.hand.some(c=>selected.has(c.id)&&(c.rank!==14||g.conveyor&&splitFor(c.id)));
   wildcardButton.hidden=!hasOther||!g.hand.some(c=>selected.has(c.id)&&(c.rank===14&&c.suit==='S'||[13,14].includes(c.rank)&&(g.conveyor?.skill==='wild'||g.conveyor?.skillSet?.includes('wild')))&&(!g.conveyor||!splitFor(c.id)));
   const declared=wildcardPayload();
   for(const card of $$('.hand [data-card]')){
     const match=g.hand.find(c=>c.id===card.dataset.card&&(c.rank===14&&c.suit==='S'||[13,14].includes(c.rank)&&(g.conveyor?.skill==='wild'||g.conveyor?.skillSet?.includes('wild'))));
     const change=match&&selected.has(match.id)?(typeof declared==='object'?declared[match.id]:declared):null;
     if(change)card.dataset.declaration='→'+ranks[wildRank(change)]+(suits[change.suit]||'');
     else delete card.dataset.declaration;
   }
 }
 const splitButton=$('[data-action="cv-double"]');
 if(g.conveyor?.skill==='double'){
   for(const card of $$('.hand [data-card]')){
     delete card.dataset.splitDeclaration;
     const split=splitFor(card.dataset.card);
     if(split&&selected.has(split.id)){
       card.dataset.splitDeclaration='→ '+split.ranks.map((rank,i)=>ranks[rank]+suits[split.suits[i]]).join(' ');
     }
   }
 }
 if(splitButton)splitButton.hidden=!ownTurn||!!g.conveyor?.resources?.ban||!!g.conveyor?.resources?.skillBan||g.conveyor?.resources?.splitAt!=null&&g.conveyor.resources.splitAt===g.conveyor.resources.turns||!g.hand.some(c=>selected.has(c.id)&&[14,15,g.main].includes(c.rank));
 if($('.action-feedback'))updateActionFeedback(r,g,canAct,canUrgent);
}
function canActNow(r,g){
  const ownTurn=g.turn===r.seat&&(!g.conveyor||g.conveyor.turnActor===g.conveyor.actor);
  return g.priorityClock?g.priorityClock.mine&&!!g.response:!!g.response||!g.priorityWaiting&&ownTurn;
}
let cardSweep=null, suppressCardClick=false, renderAfterSweep=false;
function sweepCard(card){
 if(!card||!cardSweep||cardSweep.visited.has(card.dataset.card))return;
 cardSweep.visited.add(card.dataset.card);
 cardSweep.selecting?selected.add(card.dataset.card):selected.delete(card.dataset.card);
}
document.addEventListener('pointerdown',e=>{
 if(e.isPrimary===false||cardSweep&&e.pointerId!==cardSweep.pointerId)return;
 cardSweep=null;suppressCardClick=false;
 if(!['mouse','touch','pen'].includes(e.pointerType)||e.button!==0)return;
 const card=e.target.closest('.hand [data-card]');if(!card)return;
 cardSweep={pointerId:e.pointerId,selecting:!selected.has(card.dataset.card),visited:new Set(),x:e.clientX,y:e.clientY};
 suppressCardClick=true;card.setPointerCapture?.(e.pointerId);sweepCard(card);selectionUpdate();e.preventDefault();
});
document.addEventListener('pointermove',e=>{
 if(!cardSweep||e.pointerId!==cardSweep.pointerId||e.pointerType==='mouse'&&!(e.buttons&1))return;
 const {x,y}=cardSweep, steps=Math.max(1,Math.ceil(Math.hypot(e.clientX-x,e.clientY-y)/8));
 for(let i=1;i<=steps;i++)sweepCard(document.elementFromPoint(x+(e.clientX-x)*i/steps,y+(e.clientY-y)*i/steps)?.closest('.hand [data-card]'));
 cardSweep.x=e.clientX;cardSweep.y=e.clientY;selectionUpdate();e.preventDefault();
});
function endCardSweep(e){
 if(e.pointerId!==cardSweep?.pointerId)return;
 cardSweep=null;
 if(e.type==='pointercancel')suppressCardClick=false;
 if(renderAfterSweep){renderAfterSweep=false;render();}
}
document.addEventListener('pointerup',endCardSweep);
document.addEventListener('pointercancel',endCardSweep);
document.addEventListener('click',async e=>{
 const c=e.target.closest('[data-card]');if(c){if(suppressCardClick&&(e.detail||['touch','pen'].includes(e.pointerType))){suppressCardClick=false;return;}selected.has(c.dataset.card)?selected.delete(c.dataset.card):selected.add(c.dataset.card);selectionUpdate();return;}
 const b=e.target.closest('[data-action]');if(!b||b.disabled)return;
 const action=b.dataset.action;
 try{
 switch(action){
 case 'preview-effect':gameAudio.effect('play');break;
 case 'preview-voice':gameAudio.speak('三带一对');break;
 case 'close':closeModal();break;
 case 'auth':showAuth();break;
 case 'auth-login':showAuth('login');break;
 case 'auth-register':showAuth('register');break;
 case 'open-create':navigate('create');if(!state.user)showAuth();break;
 case 'campaign-delete':{
  const id=Number(b.dataset.id),title=b.closest('section').querySelector('h2').textContent;
  showModal('delete-event',`<h2>删除「${esc(title)}」？</h2><p>活动将从所有玩家的列表消失，未领取奖励将无法领取。已发放的奖励保留。</p><div class="phase-actions"><button class="secondary" data-action="close">取消</button><button class="primary" data-action="confirm-delete-event" data-id="${id}">确认删除</button></div>`);
  break;
 }
 case 'confirm-delete-event':if(await mutation('campaign-delete',{id:Number(b.dataset.id)})){closeModal();toast('活动已删除');}break;
 case 'add-tier':b.form.querySelector('.reward-list').insertAdjacentHTML('beforeend',rewardEditor(b.dataset.kind));break;
 case 'remove-tier':b.closest('[data-tier]').remove();break;
 case 'campaign-create':if(state.features?.skillAdmin)showModal('campaign',campaignForm());break;
 case 'campaign-claim':if(await mutation('campaign-claim',{id:Number(b.dataset.id),slot:b.dataset.slot===undefined?undefined:Number(b.dataset.slot)}))toast('活动奖励已领取');break;
 case 'anniversary-claim':{
  const result=await mutation('anniversary-claim');
  if(result)toast('已领取 '+result.reward+' 积分');
  break;
 }
 case 'events':case 'equipment':case 'shop':requireUser(()=>navigate(action));break;
 case 'preview-shop':{
  const tile=b.closest('.shop-item');
  playCosmetic(tile.dataset.item,tile.querySelector('.shop-art'));break;
 }
 case 'shop-item':{
  const {group,item}=b.closest('.shop-item').dataset,op=b.dataset.operation;
  if(op==='buy'){
   const price=state.features.shop[group][item];
   showModal('purchase',`<h2>购买「${esc(item)}」</h2><p>扣除 ${price} 积分后，余额为 ${state.user.points-price} 积分。</p><div class="phase-actions"><button class="secondary" data-action="close">取消</button><button class="primary" data-action="confirm-shop" data-group="${group}" data-item="${esc(item)}">确认购买</button></div>`);
  }else if(await mutation('shop',{group,item,action:op}))toast(op==='equip'?'已佩戴 '+item:'已卸下 '+item);
  break;
 }
 case 'confirm-shop':{
  const {group,item}=b.dataset;
  closeModal();
  if(await mutation('shop',{group,item,action:'buy'}))toast('已购买 '+item+'，可在装备页面使用。');
  break;
 }
 case 'choose-mode':requireUser(()=>showCreate(b.dataset.mode));break;
 case 'home':if(state.room){toast('请先离开当前房间再返回主菜单。');break;}closeModal();navigate('home');break;
 case 'delete-bonus':
   if(await mutation('checkin-extra-delete',{id:Number(b.dataset.id)})&&state.room)showSettingsModal();
   break;
 case 'checkin':{
   const result=await mutation('checkin');
   if(result)toast('签到获得 '+result.checkin.reward+' 积分'+(result.checkin.returnBonus?'（含回归奖励 +'+result.checkin.returnBonus+'）':'')+(result.checkin.extras?'（含额外奖励 '+result.checkin.extras.join('、')+'）':'')+'，已连续 '+result.checkin.streak+' 天。'+(result.checkin.hints||[]).map(line=>'\n'+line).join(''),result.checkin.hints?7500+1500*result.checkin.hints.length:3500);
   break;
 }
 case 'settings':case 'settings-api':settingsTab=action==='settings-api'?'api':'account';if(state.room)showSettingsModal();else navigate('settings');break;
 case 'settings-tab':settingsTab=b.dataset.tab;if(state.room)showSettingsModal();else{renderedKey='';render();}break;
 case 'lobby':if(state.room)toast('当前仍在房间中。请离开房间后返回主菜单。');else {closeModal();navigate('home');}break;
 case 'seat-profile':await openPlayerProfile(state.room,Number(b.dataset.playerSeat));break;
 case 'table-tools':showModal('table-tools',`<h2 class="modal-title">牌桌操作</h2><div class="table-tool-list">${showHandButton(state.room,state.room.game)}<button class="secondary" data-action="rules">玩法手册</button><button class="secondary" data-action="settings">设置</button></div>`);break;
 case 'autoplay':if(await mutation('autoplay',{enabled:!state.room.players[state.room.seat].autoplay})){selected.clear();wildcardMap={};renderedKey='';render();}break;
 case 'match':requireUser(async()=>{await mutation('match',{mode:b.dataset.mode});});break;
 case 'watch-finished':case 'resume-finished':await mutation('watch-finished',{enabled:action==='watch-finished'});break;
 case 'watch':{const input=$('#join-code');if(input.reportValidity())requireUser(async()=>{await mutation('watch',{code:input.value});});break;}
 case 'show-hand':if(await mutation('show-hand',{})&&modalKind==='table-tools')closeModal();break;
 case 'chat-menu':showModal('chat',`<h2 class="modal-title">发言</h2><div class="chat-choices">${(state.features?.chatPhrases||[]).map(text=>`<button class="secondary" data-action="chat-send" data-text="${esc(text)}">${esc(text)}</button>`).join('')}</div>`);break;
 case 'chat-send':if(await mutation('chat',{text:b.dataset.text}))closeModal();break;
 case 'rules':showRules();break;
 case 'rules-classic':ruleText('classic');break;
 case 'rules-special':ruleText('special');break;
 case 'rank-profile':{
  const player=rankedPlayers[Number(b.dataset.index)];
  const data=await api('leaderboard?rankPlayer='+encodeURIComponent(player.id));
  if(modalKind==='leaderboard')showModal('rank-profile',rankedProfile(data.players[0]));
  break;
 }
 case 'leaderboard':showLeaderboard();break;
 case 'profile':showProfile();break;
 case 'logout':await mutation('logout');closeModal();navigate('home');break;
 case 'copy':try{await navigator.clipboard.writeText(state.room.code);toast('房间号已复制：'+state.room.code);}catch{toast('房间号：'+state.room.code);}break;
 case 'invite-ai':showModal('invite-ai',`<h2 class="modal-title">邀请 AI</h2><div class="gift-players"><button class="secondary" data-action="bot">规则 AI</button><button class="secondary" data-action="model-bot" ${state.preferences?.configured?'':'disabled'}>模型 AI ${state.preferences?.configured?'':'· 需配置 API'}</button><button class="text-button" data-action="settings-api">API 设置 ↗</button></div>`);break;
 case 'bot':if(await mutation('bot')){if(modalKind==='invite-ai')closeModal();}break;
 case 'remove':await mutation('remove',{seat:Number(b.dataset.seat)});break;
 case 'model-bot':if(await mutation('bot',{model:true})){if(modalKind==='invite-ai')closeModal();}break;
 case 'clear-api':await mutation('model-settings',{clear:true});if(state.room)showSettingsModal();else{renderedKey='';render();}toast('API 配置已清除。');break;
 case 'prepare-next':await mutation('prepare-next',{matchId:state.room.matchId});break;
 case 'start':selected.clear();await mutation('start');break;
 case 'leave':{
   const r=state.room;
   if(r?.canLeave&&!r.single&&!r.spectator&&r.game?.phase==='over'){
     showModal('leave-room',`<h2 class="modal-title">离开房间？</h2><div class="phase-actions"><button class="primary" data-action="close">留在房间</button><button class="secondary" data-action="leave-room-confirm" data-code="${esc(r.code)}" data-match-id="${esc(r.matchId)}">确认离开</button></div><p class="form-error" role="alert"></p>`);
   }else await mutation('leave');
   break;
 }
 case 'leave-room-confirm':await mutation('leave',{code:b.dataset.code,matchId:b.dataset.matchId});break;
 case 'resign':showModal('resign',`<h2 class="modal-title">${state.room.single?'结束这一局？':'返回大厅？'}</h2><p class="modal-desc">${state.room.single?'本局将立即结束。':'离开后由规则 AI 托管你的座位，对局继续。'}</p><div class="phase-actions"><button class="secondary" data-action="close">继续打牌</button><button class="primary" data-action="resign-confirm">${state.room.single?'结束本局':'返回大厅'}</button></div>`);break;
 case 'resign-confirm':await mutation('resign');closeModal();break;
 case 'tribute-pick':await gameAction('tribute-pick',{target:Number(b.dataset.seat)});break;
 case 'tribute-return':if(await gameAction('tribute-return',{ids:[...selected]})){selected.clear();renderedKey='';render();}break;
 case 'bid':await gameAction('bid',{value:Number(b.dataset.value)});break;
 case 'pass':await gameAction(b.value||'pass',state.room.mode==='conveyor'?{actor:state.room.game.conveyor.actor}:{});break;
 case 'reveal':case 'confirm':await gameAction(action);break;
 case 'promote':await gameAction('promote',{rank:Number(b.dataset.rank)});break;
 case 'rps':await gameAction('rps',{value:b.dataset.value});break;
 case 'auto-wild':wildcardMap={};closeModal();renderedKey='';render();break;
 case 'declare-wild':showWildcard();break;
 case 'deselect':selected.clear();selectionUpdate();break;
 case 'hint':{
   const hintRoom=state.room?.code,hintMatch=state.room?.matchId;
   const result=await api('hint',{});if(state.room?.code!==hintRoom||state.room?.matchId!==hintMatch||state.room?.game?.phase!=='play'||state.room.game.finished.includes(state.room.seat))return;hintMoves=result.moves;if(!hintMoves.length){toast(result.reason||'未找到提示方案，可手动选牌或选择不出。');return;}
   const move=hintMoves[hintIndex++%hintMoves.length];if(state.room.mode==='conveyor')conveyorDouble=move.double||null;selected=new Set(move.ids);wildcardMap=move.wildcard||{};renderedKey='';render();break;
 }
 case 'gift-player':{
   const args={ids:JSON.parse(b.dataset.ids),target:Number(b.dataset.seat),matchId:b.dataset.matchId};
   const result=await gameAction('urgent',args);if(result){closeModal();wildcardMap={};renderedKey='';render();toast('赠牌完成。');}break;
 }
 case 'play':{
   if(state.room.mode==='conveyor'){await conveyorPlay();break;}
   if(urgentSelected()){
     const r=state.room,cards=r.game.hand.filter(c=>selected.has(c.id));
     const gifts=cards.filter(c=>c.rank!==18);
     if(!gifts.length||cards.length!==2*gifts.length){toast('每张急牌需搭配一张非急牌。');break;}
     const ids=esc(JSON.stringify(cards.map(c=>c.id)));
     showModal('gift',`<h2 class="modal-title">赠送给谁？</h2><p class="modal-desc">${gifts.map(c=>esc(ranks[c.rank]+(suits[c.suit]||''))).join('、')}</p><div class="gift-players">${r.players.map((p,s)=>s!==r.seat&&!r.game.finished.includes(s)?`<button class="secondary" data-action="gift-player" data-seat="${s}" data-match-id="${esc(r.matchId)}" data-ids="${ids}">${esc(p.name)}${r.game.counts[s]!=null?` <small>${r.game.counts[s]} 张手牌</small>`:''}</button>`:'').join('')}</div><p class="form-error" role="alert"></p>`);
     break;
   }
   await gameAction('auto',selectedPlay());break;
 }
 }
 }catch(error){toast(error.message);}
});
function openRevealedHand(sheet){
 if(!sheet)return;
 if(!sheet.open)sheet.showModal();
 const anchor=sheet.previousElementSibling.getBoundingClientRect();
 const width=sheet.offsetWidth,height=sheet.offsetHeight;
 const left=Math.min(Math.max(8,anchor.left),window.innerWidth-width-8);
 const top=anchor.bottom+height+12<=window.innerHeight?anchor.bottom+4:Math.max(8,anchor.top-height-4);
 sheet.style.left=left+'px';sheet.style.top=top+'px';
}
window.addEventListener('resize',()=>openRevealedHand($('.reveal-sheet[open]')));
// Replay handles ordinary table clicks inside its own dialog.
document.addEventListener('click',e=>{
 const button=e.target.closest('[data-reveal-hand],[data-close-revealed]');
 if(!button)return;
 if(button.hasAttribute('data-close-revealed'))button.closest('dialog').close();
 else openRevealedHand(document.getElementById(button.dataset.revealHand));
},true);
document.addEventListener('input',e=>{const key=e.target.dataset.volume;if(key){gameAudio.setVolume(key,e.target.value/100);$('#volume-'+key).textContent=e.target.value+'%';}});
document.addEventListener('keydown',e=>{
 if(e.repeat||modal.open||$('#seat-profile')?.open||(e.key==='Enter'&&e.target.closest('button[data-player-seat]'))||$('.reveal-sheet[open]')||(e.key==='Enter'&&e.target.closest('[data-reveal-hand]'))||$('#playtest-replay-dialog')?.open||e.target.closest('input,textarea,select,[contenteditable="true"]'))return;
 const action=e.key==='Enter'?(state.room?.game?.phase==='tribute'?'tribute-return':'play'):e.key==='Escape'?'deselect':null;
 if(!action)return;const button=$(`[data-action="${action}"]`);
 if(button&&!button.disabled){e.preventDefault();button.click();}
});
document.addEventListener('change',e=>{
 if(e.target.name==='botCount'){const field=$('[data-ai-type]',e.target.form);if(field)field.hidden=e.target.value==='0';}
});
document.addEventListener('submit',async e=>{
 if(e.target.method==='dialog')return;
 e.preventDefault();const f=e.target;
 if(f.id==='join-form'){const code=$('#join-code').value;requireUser(async()=>{await mutation('join',{code,...(screen==='single'?{single:true}:{})});});return;}
 const error=$('.form-error',f);const submit=$('button[type=submit]',f);if(submit)submit.disabled=true;
 try{
 if(f.id==='wildcard-form'){const data=new FormData(f);const declarations=Object.fromEntries([...data].filter(([name])=>name.startsWith('rank:')).map(([name,v])=>{const id=name.slice(5);return [id,{rank:Number(v),suit:data.get('suit:'+id)}];}));
   const cards=state.room.game.hand.filter(c=>selected.has(c.id));
   if(!cards.some(c=>!declarations[c.id]||(declarations[c.id].rank===c.rank&&declarations[c.id].suit===c.suit))){
     toast('使用赖子时至少保留一张原点数、原花色的牌。');return;
   }
   wildcardMap=declarations;closeModal();renderedKey='';render();
 }
 if(f.id==='bonus-form'){
  const data=new FormData(f),choice=data.get('kind'),kind=choice.split('|')[0];
  await api('checkin-extra',{day:data.get('day'),deadline:data.get('deadline'),rule:data.get('rule'),target:Number(data.get('target')),kind,reward:kind==='points'?data.get('amount'):choice.slice(kind.length+1)});
  await sync();if(state.room)showSettingsModal();toast('签到奖励已添加');
 }
 if(f.id==='campaign-form'){
  const data=new FormData(f);
  const tiers=[...f.querySelectorAll('[data-tier]')].map(row=>{
   const [type,goal]=row.querySelector('[name=rule]').value.split('-');
   return {kind:row.dataset.tier,reward:row.querySelector('[name=reward]').value,goal,repeat:type==='each',target:type==='each'?1:Number(row.querySelector('[name=target]').value)};
  });
  if(!tiers.length)throw Error('请至少选择一项奖励。');
  await api('campaign-create',{name:data.get('name'),deadline:data.get('deadline'),modes:data.getAll('mode'),tiers});
  closeModal();await sync();toast('活动已发布');
 }
 if(f.id==='auth-form'){const data=Object.fromEntries(new FormData(f));await api(authTab,data);closeModal();renderedKey='';await sync();if(!state.room)toast(authTab==='login'?'欢迎回到VGC。':'注册成功，牌桌在等你。');}
 if(f.id==='create-form'){await api('create',{mode:createMode,single:screen==='single',options:{...(createMode==='standard'?{matchPoint:Number(f.elements.matchPoint.value)}:{}),allowMatching:f.elements.joinPolicy?.value==='match',allowSpectators:screen!=='single'&&!f.elements.disableSpectators?.checked,advancedHui:['standard','trio','conveyor','brawl'].includes(createMode)&&!f.elements.disableAdvancedHui?.checked,advancedDead:['standard','trio','conveyor','brawl'].includes(createMode)&&!f.elements.disableAdvancedDead?.checked,dlc:anniversaryValues(f),tribute:f.elements.tribute?.checked||false,...(['conveyor','brawl'].includes(createMode)?conveyorFormOptions(f):{}),skillCount:Number(f.elements.skillCount?.value||1)}});const count=screen==='single'?(createMode==='landlord'||createMode==='trio'?2:3):Number(f.elements.botCount.value);for(let i=0;i<count;i++)await api('bot',{model:f.elements.aiType.value==='model'});if(screen==='single'&&!['conveyor','brawl'].includes(createMode))await api('start',{});closeModal();await sync();}
 if(f.id==='api-settings-form'){await api('model-settings',Object.fromEntries(new FormData(f)));f.reset();await sync();if(state.room)showSettingsModal();toast('模型 API 已保存。');}
 if(f.id==='account-form'){await api('account',Object.fromEntries(new FormData(f)));f.elements.currentPassword.value='';f.elements.newPassword.value='';await sync();if(state.room)showSettingsModal();toast('账号信息已更新。');}
 }catch(e){if(error)error.textContent=e.message;else toast(e.message);}finally{if(submit)submit.disabled=false;}
});
modal.addEventListener('click',e=>{if(e.target===modal){const r=modal.getBoundingClientRect();if(e.clientX<r.left||e.clientX>r.right||e.clientY<r.top||e.clientY>r.bottom)closeModal();}});
modal.addEventListener('close',()=>{modalKind='';});
document.addEventListener('visibilitychange',()=>{if(!document.hidden){clearTimeout(pollTimer);poll();}});
render();poll();
