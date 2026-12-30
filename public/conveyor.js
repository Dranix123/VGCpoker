'use strict';
function resetConveyorSelection(){selected.clear();responseKey='';markResponse();}
let stashView=false;
let nextFocus=null, savingFocus=false;
async function focusHand(r,actor){
 const g=r.game,c=g.conveyor;
 if(c.actor===actor)return;
 selected.clear();wildcardMap={};
 if(c.ownHands?.[actor]){
  g.hand=c.ownHands[actor];c.actor=actor;
  c.resources=c.actors.find(a=>a.id===actor).resources;
  c.choice=null;g.response=null;renderedKey='';render();
 }
 nextFocus={action:'focus',actor,matchId:r.matchId,revision:r.revision};
 if(savingFocus)return;
 savingFocus=true;
 try{
  while(nextFocus){
   const request=nextFocus;nextFocus=null;
   const result=await api('action',request);
   if(!nextFocus&&state.room?.matchId===request.matchId&&result.room.revision>=state.room.revision){
    state.room=result.room;markResponse();render();
   }
  }
 }catch(error){toast(error.message);await sync();}
 finally{savingFocus=false;}
}
function activeSplits(){
 return [conveyorDouble].flat().filter(pair=>pair&&selected.has(pair.id));
}
function splitFor(id){return activeSplits().find(pair=>pair.id===id);}
let conveyorChosen=[], conveyorChoiceKey='', conveyorDouble=null;
const conveyorHandChoices=new Set(['split','discard','give','duel','stash','redemption','inspire','swap','gift-card']);
const conveyorActiveSkills=new Set(['mutation','balance','gift','pressure','ascend','seven','judgment','trade','scavenge','stars','formless','show','coerce','encourage','redirect']);
const skillOrigins={
  "balance": "来自Fieldlark Tabletop™ 414传送带",
  "anchor": "来自Fieldlark Tabletop™ 414传送带",
  "leap": "来自Fieldlark Tabletop™ 414传送带",
  "stars": "来自Fieldlark Tabletop™ 414传送带，在Season 1 Split 2重置",
  "reflux": "来自Fieldlark Tabletop™ 414传送带，在Season 1 Split 1重置",
  "clean": "来自Fieldlark Tabletop™ 414传送带",
  "money": "来自Fieldlark Tabletop™ 414传送带，在Season 1 Split 2重置",
  "gift": "来自DLC突破",
  "stash": "来自DLC突破",
  "scavenge": "来自DLC突破，在Season 1 Split 1重置",
  "pressure": "来自DLC突破",
  "suitmark": "来自DLC突破",
  "double": "来自DLC突破",
  "seven": "来自DLC重生",
  "formless": "来自DLC重生，在Season 1 Split 1重置",
  "blood": "来自DLC重生",
  "ascend": "来自DLC重生",
  "extra": "来自DLC重生，在Season 1 Split 2重置",
  "wild": "来自DLC多多益善",
  "redirect": "来自DLC多多益善，在Season 1 Split 1重置",
  "request": "来自DLC多多益善",
  "gather": "来自DLC多多益善",
  "twins": "来自DLC多多益善",
  "pursuit": "来自DLC多多益善",
  "debt": "来自DLC多多益善",
  "judgment": "来自DLC智谋",
  "trade": "来自DLC智谋",
  "bond": "来自DLC智谋",
  "duel": "来自DLC智谋",
  "formation": "来自DLC智谋，在Season 1 Split 2重置",
  "coerce": "来自DLC智谋续篇，在Season 1 Split 1新加入",
  "redemption": "来自DLC终极力量，在Season 0新加入",
  "chase_force": "来自DLC终极力量，在Season 1 Split 1重置",
  "equilibrium": "来自DLC终极力量，在Season 0新加入",
  "shadow": "来自DLC终极力量，在Season 0新加入",
  "imprison": "来自DLC终极力量，在Season 0新加入",
  "encourage": "来自DLC终极力量，在Season 0新加入",
  "show": "来自DLC Fieldlark Group五周年，在Season 1 Split 1新加入",
  "blaze": "来自DLC Fieldlark Group五周年，在Season 1 Split 1新加入",
  "party": "来自DLC Fieldlark Group五周年，在Season 1 Split 1新加入",
  "mutation": "来自DLC裂隙第一章，在Season 1 Split 2新加入"
};
function skillIcon(id){
 return id?`<svg class="skill-icon" aria-hidden="true"><use href="#skill-${esc(id)}"></use></svg>`:'';
}
function skillDescription(skill){
 const origin=skillOrigins[skill.id];
 return (skill.disabled?'<strong class="skill-repair">该技能已被禁用，正在修复中</strong>':'')+(origin?'<em class="skill-origin">'+esc(origin)+'</em>':'')+(skill.id==='mutation'?'开局选牌：12选12\n\n':skill.id==='party'?'开局选牌：10选1\n\n':'')+esc(skill.text);
}
const conveyorSkill = id => (state.features?.conveyorSkills||state.room?.skills||[]).find(s=>s.id===id);
function conveyorCreateOptions(){
 return '<label class="checkbox"><input type="checkbox" name="firstOutEndsRound">首位走完即结算（仅第一名加 2 分）</label><div class="rm-option"><label class="checkbox"><input type="checkbox" name="disableRmBan" aria-describedby="rm-note">不使用实验性RM禁用技能</label><small id="rm-note">默认启用，勾选后关闭。同房间每局结束后禁用本局所有人选用的技能。可选不足 6 个时，仅解禁最早一局的技能。</small></div>';
}
function conveyorFormOptions(form){return {firstOutEndsRound:form.elements.firstOutEndsRound.checked,rmBan:!form.elements.disableRmBan.checked};}
function canPickSkill(r){
 const player=r.players[r.skillTurn];
 return player&&!r.spectator&&(r.skillTurn===r.seat||player.bot&&r.host===state.user?.id);
}
function conveyorWaiting(r){
 const host=r.host===state.user?.id;
 const mine=r.players[r.seat]?.skill, picker=r.players[r.skillTurn];
 const ready=r.players.length===4&&r.players.every(p=>r.options?.skillCount?p.skillSet?.length===r.options.skillCount:p.skill);
 const status=r.players.length<4?'还差 '+(4-r.players.length)+' 位玩家，满员后随机首选':
   picker?(r.skillTurn===r.seat?'轮到你':esc(picker.name))+'选技能'+(r.skillTurn===r.skillFirst?' · 本局先出':''):
   host?'已准备好，可以开始':'已准备好，等待房主开始';
 if(r.spectator)return roomHeading(r)+`<div class="prep-room">${preparationSeats(r)}<p>${status}</p></div>`;
 const botSkills=picker?.bot&&host?`<button class="secondary full" data-action="cv-skill-select" data-seat="${r.skillTurn}">为${esc(picker.name)}随机选择</button>`:'';
 const catalog=`<div class="skill-grid">${r.skills.map(s=>{
   const chosen=r.players[r.seat]?.skillSet?.includes(s.id)||mine===s.id;
   return `<button class="skill-card ${chosen?'chosen':''}" data-action="cv-skill-info" data-skill="${s.id}" aria-pressed="${chosen}"><strong>${skillIcon(s.id)}${s.name}</strong><small>${s.deal} 选 ${s.keep} · ${conveyorActiveSkills.has(s.id)?'主动技能':'按时机生效'}</small><span>${s.disabled?'已禁用':picker&&r.skillTurn===r.skillFirst&&s.keep===1?'不能首出':chosen?'已选择 ✓':'查看说明 →'}</span></button>`;
  }).join('')}</div>`;
 return roomHeading(r)+`<div class="conveyor-lobby"><section>${preparationSeats(r)}<div class="skill-catalog"><p>${r.options?.skillCount?'大乱斗 · 每人 '+r.options.skillCount+' 个技能'+(picker?' · 第 '+((picker.skillSet?.length||0)+1)+' 轮':''):'传送带 V1.3'} · ${r.options?.dlc?anniversarySize(r.options.dlc):110} 张 · 可选 ${r.skills.filter(s=>!s.disabled).length} 项 ${r.options?.rmBan?" · RM 禁用："+((r.options.rmBanned||[]).map(id=>esc(conveyorSkill(id)?.name||id)).join("、")||"暂无"):""}</p>${catalog}</div></section><aside class="side-panel skill-ready"><h3>${mine?skillIcon(mine)+'已选 · '+esc(conveyorSkill(mine)?.name):'选择你的技能'}</h3><p>${r.options?.firstOutEndsRound?'首位走完即结束本轮 · 仅第一名加 2 分':'各自为战 · 第一名升 2 级，第二名升 1 级'}</p><p class="ready-status" role="status">${status}</p><button class="primary full" data-action="start" ${!host||!ready?'disabled':''}>${host?'开始对局 →':'等待房主开始'}</button>${host?`<button class="secondary full" data-action="bot" ${r.players.length===4?'disabled':''}>邀请规则 AI</button><button class="secondary full" data-action="model-bot" ${r.players.length===4||!state.preferences?.configured?'disabled':''}>邀请模型 AI</button>`:''}${botSkills}</aside></div>`;
}
// Use public status and hand counts so live games and saved replays show the same modifiers.
function levelStatuses(actor,actors){
 const r=actor.resources;
 const immune=hasSkill(actor,'anchor')||(hasSkill(actor,'party'));
 const balance=actors.filter(a=>!a.finished&&a.id!==actor.id&&hasSkill(a,'equilibrium')&&!a.resources.skillBan);
 const penalty=Math.max(0,...balance.map(a=>actor.count-a.count));
 const locked=!immune&&actor.skill!=='equilibrium'&&(penalty>=8||balance.some(a=>a.id===r.lockedBy&&a.count<actor.count));
 const changes=[];
 const add=(amount,duration)=>{if(amount)changes.push({amount,duration});};
 add(r.bonus,'（演出）本局持续');
 add(r.flash,'（演出）至下次出牌');
 if(r.party&&r.partyMode==='rank')add(3,'（狂欢）至其他玩家获得自由牌权');
 if(!r.skillBan&&!locked){
  if(hasSkill(actor,'leap'))add(3,'（跨级）');
  if(hasSkill(actor,'ascend'))add((r.boost||0)-1,'（至高强化）');
  if(hasSkill(actor,'chase_force'))add((r.chase||0)-3,'（追击）');
  if(hasSkill(actor,'chase_force'))for(const t of r.pursuitTimers||[])add(2,'（追击）剩余'+t+'回合');
  if(hasSkill(actor,'equilibrium'))add(3*actors.filter(a=>!a.finished&&a.count>actor.count).length,'（平衡）');
  if(hasSkill(actor,'blaze'))add(r.joy,'（爆燃）');
 }
 if(!immune){

  if(r.lower)add(-1,'（'+(r.sources?.lower?.[0]?.[0]||'烙印')+'）剩余'+r.lower+'回合');
 }
 const level=n=>n>0?'手牌增加'+n+'级':n<0?'手牌减少'+(-n)+'级':'手牌级数不变';
 const lines=changes.map(x=>level(x.amount)+x.duration);
 if(locked)lines.push('禁用技能（平衡）手牌不多于对方时解除');
 return lines;
}
function conveyorResources(actor,label='',actors=[]){
 const r=actor.resources,stats=actor.finished?[]:levelStatuses(actor,actors);
 const timed=(key,name,origin='')=>{
  if(!r[key])return;
  const entries=r.sources?.[key]||[];
  const parts=entries.length?entries:[[origin,r[key]]];
  for(const [source,n] of parts)stats.push(name+(source?'（'+source+'）':'')+'剩余'+n+'回合');
 };
 timed('ban','禁手',hasSkill(actor,'party')?'狂欢':'');
 timed('skillBan','禁用技能');
 timed('shield','免抽','急牌');
 timed('reveal','强制明牌','阴影');
 if(r.party&&r.partyMode!=='rank')stats.push(({extra:'额外抽四张',bomb:'三张起炸',refresh:'换手牌'}[r.partyMode]||'狂欢')+'（狂欢）至其他玩家获得自由牌权');
 if(r.blind)timed('blind','失明','回收');
 if(r.watch)stats.push('守望 '+r.watch+' 枚');
 if(r.reinforced)stats.push('炸弹强化（节流）本局持续');
 if(hasSkill(actor,'anchor'))stats.push('急牌强化（稳阵）');
 if(hasSkill(actor,'money'))stats.push('金钱 '+r.money);
 if(hasSkill(actor,'blood'))stats.push('嗜血 '+r.blood);
 if(hasSkill(actor,'seven'))stats.push('七音 '+(r.marks||0)+'/7');
 if(hasSkill(actor,'ascend'))stats.push('强化 '+r.boost+' 枚');
 if(r.actingFor!=null)stats.push('代为出牌（替身）');
 if(r.coerce)stats.push('胁迫 '+r.coerce);
 if(r.joy)stats.push('爆燃 '+r.joy+' 枚');
 if(r.energy)stats.push((r.freeForm?'万化中 ':r.energy===100?'万化已就绪 ':'万化 ')+r.energy+'%');
 if(r.bomb)stats.push('单牌作炸弹（激励）剩余1次');
 if(r.prison)stats.push('禁锢 '+r.prison);
 if(r.inspire)stats.push('激励 '+r.inspire);
 if(r.judgeBoost)stats.push('判定强化+5（急牌）剩余'+r.judgeBoost+'次');
 if(r.debt)stats.push('奉还 '+r.debt);
 if(actor.zoneCount)stats.push('展示区 '+actor.zoneCount+' 张');
 if(actor.boundTo?.length)stats.push('绑定（灵魂绑定）'+actor.boundTo.join('、'));
 const marks=r.suits||[];
 if(!stats.length&&!marks.length)return '';
 return `<div class="conveyor-resources">${label?`<strong>${label}</strong>`:''}${stats.map(text=>`<span title="${esc(text)}">${esc(text)}</span>`).join('')}${marks.length?`<span class="conveyor-marks" aria-label="烙印 ${marks.map(s=>suits[s]).join(' ')}">烙印 ${marks.map(s=>`<b class="${['T','X'].includes(s)?'violet-suit':['H','D'].includes(s)?'red':''}">${suits[s]}</b>`).join('')}</span>`:''}</div>`;
}
let brawlFocus={};
function applyBrawlFocus(r,c){
 if(c.skillSet?.length>1){
  c.skill=brawlFocus.match===r.matchId&&brawlFocus.actor===c.actor&&c.skillSet.includes(brawlFocus.key)?brawlFocus.key:c.skillSet[0];
  c.playSkillBlocked=c.blockedSkills?.includes(c.skill);
 }
}

function hasSkill(actor,key){return actor?.skillSet?.includes(key)||actor?.skill===key;}
function conveyorTable(r,g){
 const c=g.conveyor, me=r.seat??r.viewSeat??0, actor=c.actors.find(a=>a.id===c.actor), own=r.players[me], controlled=!r.spectator&&!own.autoplay&&!g.finished.includes(me), q=c.choice;
 applyBrawlFocus(r,c);
 const activeSkill=conveyorActiveSkills.has(c.skill)&&!c.resources?.skillBan&&c.resources?.actingFor==null;
 const available=controlled&&g.phase==='play'&&(!c.waiting||g.hand.some(x=>x.rank===18))&&!g.finished.includes(me);
 const positions=['bottom','left','top','right'];
 const waitingActor=c.waitingActor??(c.waiting?c.actors.find(a=>a.name===c.waiting)?.id:null);
 const actingSeat=waitingActor!=null?c.actors.find(a=>a.id===waitingActor)?.owner:g.phase==='play'&&!g.priorityWaiting?g.turn:null;
 let ownProfile='';
 const board=r.players.map((p,s)=>{
  const actors=c.actors.filter(a=>a.owner===s),place=g.finished.indexOf(s),skill=conveyorSkill(actors[0]?.skill??p.skill);
  const local=!r.spectator&&!r.replay&&s===r.seat, turn=actingSeat===s;
  const portrait=`<div class="seat-portrait">${playerAvatar(p,s)}<small class="seat-role">等级 ${ranks[(g.scores[s]||0)+3]}</small></div>`;
  const details=`<div><div class="seat-meta">${place>=0?'第 '+(place+1)+' 名 · 已走完':actors.map((a,i)=>a.count+(actors.length>1?' 张（'+(i===0?'A':'B')+'）':' 张')).join(' / ')}${p.autoplay?'<span class="autoplay-status">托管中</span>':''}${p.connected===false?' · 离线':''}</div>${(actors[0]?.skillSet?.map(conveyorSkill)||[skill]).filter(Boolean).map(skill=>`<button type="button" class="text-button seat-skill" data-action="cv-skill-info" data-skill="${esc(skill.id)}" aria-label="查看 ${esc(p.name)} 的技能：${esc(skill.name)}">${skillIcon(skill.id)}${esc(skill.name)}</button>`).join('')}${actors.map((a,i)=>conveyorResources(a,actors.length>1?i===0?'A':'B':'',c.actors)).join('')}</div>`;
  if(local)ownProfile=`<div class="own-player ${turn?'turn':''}" data-own-seat="${s}">${portrait}${details}</div>`;
  const plays=actors.map((a,i)=>{
   let content='';
   if(waitingActor===a.id)content='<div class="playing">选择中...</div>';
   else if(g.phase==='draft'&&i===0)content=a.drafted?'<div class="seat-play-label">已选牌</div>':'<div class="playing">选牌中...</div>';
   else if(['setup','rps'].includes(g.phase))content=openingDisplay(g,c.revealActors?.includes(a.id)??(i===0&&g.reveals.includes(s)),a.confirmed);
   else if(g.phase==='play'){
    if(!g.priorityWaiting&&c.turnActor===a.id&&!c.waiting&&!c.directPending)content='<div class="playing">出牌中...</div>';
   }
   if(!['setup','draft','rps'].includes(g.phase)){
    const normal=a.play?seatPlayCards(a.play,g):'';
    if(a.judgments?.length){
     const judged=seatPlayCards({kind:'判定',cards:a.judgments,ranks:[]},g);
     content+=`<div class="judgment-row">${normal?`<div class="normal-play">${normal}</div>`:''}<div class="judgment-play">${judged}</div></div>`;
    }else content+=normal;
   }
   return `<div class="actor-play ${a.judgments?.length||a.play?.order===g.playNumber?'latest':'older'}">${content}</div>`;
  }).join('');
  return `<div class="seat ${positions[(s-me+4)%4]} ${local?'own-seat':''} ${turn?'turn':''}">${local?'':portrait+details}<div>${seatRevealedHand(r,g,s)}</div><div class="seat-play conveyor-seat-plays">${plays}</div>${r.bubbles?.[s]?`<div class="speech-bubble" role="status" aria-label="${esc(p.name)}的发言">${esc(r.bubbles[s])}</div>`:''}</div>`;
 }).join('');
 let center='',openingActions='';
 if(c.resources?.actingFor!=null)center='<div class="table-prompt">替身 · 请选择能管上的牌，或不出</div>';
 const pile=`<div class="draw-pile" aria-label="牌堆 ${c.pile} 张"><span class="pile-back">VGC</span><strong>${c.pile} 张</strong></div>`;
 if(g.phase==='draft'){
  const ready=new Set(c.actors.filter(a=>a.drafted).map(a=>a.owner)).size;
  center=c.waiting?'<div class="table-prompt">开局技能确认</div>':
   `<div class="table-prompt">开局选牌</div><p role="status">已确认 ${ready} / ${r.players.length} 人${!r.spectator&&c.drafted?' · 等待其他玩家':''}</p>`;
 }
 if(g.phase==='setup'){
  center='<div class="table-prompt">开局亮牌</div>'+openingCountdown(g);
  if(!r.spectator&&g.openingFirst===null&&c.confirmationActors?.includes(c.actor)&&!c.revealActors?.includes(c.actor))
   openingActions='<div class="phase-actions opening-actions"><button class="secondary" data-action="reveal">亮黑桃 3</button></div>';
 }
 if(g.phase==='rps'){
  center='<div class="table-prompt">猜拳定先手</div>'+openingCountdown(g);
  openingActions=rpsActions(r,g,c.revealActors?.includes(c.actor)??g.reveals.includes(me),actor?.confirmed??g.ready.includes(me));
 }
 if(g.phase==='play'&&g.priorityWaiting)center=priorityStatus(g);
 const order=[...g.finished,...r.players.map((_,seat)=>seat).filter(seat=>!g.finished.includes(seat))];
 const standings=g.phase==='over'&&g.winner.length?`<table class="conveyor-standings"><thead><tr><th>名次</th><th>玩家</th><th>等级</th></tr></thead><tbody>${order.map((seat,index)=>`<tr><td>${r.options?.firstOutEndsRound&&index>0?'未走完':index+1}</td><td>${esc(r.players[seat].name)}</td><td>${ranks[g.scores[seat]+3]}${c.gradeChanges?.[seat]?'（+'+c.gradeChanges[seat]+'）':'（不变）'}</td></tr>`).join('')}</tbody></table>`:'';
 const result=g.phase==='over'?`<section class="result-banner"><h2>${r.spectator||!g.winner.length?'本局结束':g.winner.includes(me)?'胜利':'失败'}</h2><p>${g.winner.length?g.winner.map(s=>esc(r.players[s].name)).join('、')+' 获胜 · '+(g.roundComplete?'本轮结束 · 下一轮主牌 ':'下一局主牌 ')+ranks[g.nextMain]:'等级不变'}${g.ratingChange==null?'':' · '+(g.ratingChange>0?'+':'')+g.ratingChange+' 积分'}</p>${standings}<div class="settlement-hands">${c.actors.filter(a=>c.remainingActorHands?.[a.id]?.length).map(a=>{const cards=c.remainingActorHands[a.id];return `<section class="settlement-hand"><h3>${esc(a.name)} <small>剩余 ${cards.length} 张</small></h3><div class="settlement-cards">${cards.length?cards.map(x=>`<span class="settlement-card ${x.deepBlue?'deep-blue':['T','X'].includes(x.suit)?'violet-suit':['H','D'].includes(x.suit)||x.rank===17?'red':''}">${ranks[x.rank]}${suits[x.suit]}</span>`).join(''):'<span class="muted">已出完</span>'}</div></section>`;}).join('')}</div></section>`:'';
 const history=tableHistory(g,`弃牌堆 ${c.discard} 张<br>已销毁急牌 ${c.destroyedUrgent??0} 张<br>已销毁普通牌 ${c.destroyedNormal??0} 张`,r.replay);
 if(g.phase==='over'&&!r.replay)return roomHeading(r,true,history)+settlement(r,result);
 const focus=c.actors.filter(a=>a.owner===me);
 const cardOptions=g.hand.some(x=>(x.rank===14&&x.suit==='S'||[13,14].includes(x.rank)&&hasSkill(c,'wild')))?'<button class="text-button" data-action="declare-wild" hidden>指定赖子</button>':'';
 const options=cardOptions+(c.skill==='double'?'<button class="text-button" data-action="cv-double" hidden>拆解</button>':'');
 const skillTabs=c.skillSet?.length>1?`<div class="brawl-tabs">${c.skillSet.map(k=>`<button type="button" class="${k===c.skill?'primary':'secondary'}" data-action="cv-focus-skill" data-skill="${k}" aria-pressed="${k===c.skill}">${esc(conveyorSkill(k)?.name)}</button>`).join('')}</div>`:'';
 const skillButton=`<button class="${activeSkill?'secondary':'text-button'} conveyor-skill-button" data-action="cv-skill-use" ${activeSkill&&(c.skill==='formless'&&(c.resources.energy!==100||c.resources.freeForm)||c.skill==='stars'&&!c.resources.watch||c.skill==='redirect'&&(!g.last||g.last.direct||g.lastSeat===c.actor)||!controlled||g.phase!=='play'||(c.skill==='mutation'?!c.mutationTargets?.length:c.skill!=='pressure'&&!(c.skill==='seven'&&c.resources.marks===7)&&(c.waiting||c.turnActor!==c.actor))||c.playSkillBlocked)?'disabled':''}>${c.skill==='mutation'&&c.resources?.mutationUsed?'异变已使用':activeSkill&&c.skill==='scavenge'?'顺手牵羊':(activeSkill?'发动':'查看')+esc(conveyorSkill(c.skill)?.name||'技能')}</button>`;
 const stash=c.skill==='stash'&&g.phase==='play'&&controlled&&!q;
 const inZone=stash&&stashView&&c.zone.length>0;
 const showing=inZone?c.zone:g.hand;
 const focusButtons=stash?`<div class="hand-identities" aria-label="切换手牌"><button class="${inZone?'secondary':'primary'}" data-action="cv-zone" data-zone="hand">手牌 A · ${g.hand.length}</button><button class="${inZone?'primary':'secondary'}" data-action="cv-zone" data-zone="zone" ${c.zone.length?'':'disabled'}>展示区 B · ${c.zone.length}</button></div>`:focus.length>1&&g.phase!=='draft'?`<div class="hand-identities" aria-label="切换手牌">${focus.map((a,i)=>`<button class="${a.id===c.actor?'primary':'secondary'}" data-action="cv-focus" data-actor="${a.id}" aria-pressed="${a.id===c.actor}">手牌 ${i===0?'A':'B'} · ${a.count}${g.phase==='play'&&a.id===c.turnActor?' · 出牌':''}</button>`).join('')}</div>`:'';
 const draft=g.phase==='draft'&&!c.drafted?`<div class="draft-controls"><span>${(c.splittingHands??hasSkill(c,'twins'))?'选择给手牌 A 的 '+c.keep+' 张，其余给 B':'请选择 '+c.keep+' 张保留'}</span><button class="primary" data-action="cv-keep" ${!controlled?'disabled':''}>确认保留 ${c.keep} 张</button></div>`:'';
 const boundCard=x=>`<span class="${x.deepBlue?'deep-blue':['T','X'].includes(x.suit)?'violet-suit':['H','D'].includes(x.suit)||x.rank===17?'red':''}">${ranks[x.rank]}${suits[x.suit]}${x.effective!==undefined&&x.effective!==x.rank?'→'+(x.effective===g.main?'主':'')+ranks[x.effective]:''}</span>`;
 const zones=c.boundHands.map(h=>`<details class="bound-cards" data-table-panel="bound-${esc(h.seat??h.name)}"><summary>绑定手牌 · ${esc(h.name)}</summary>${h.cards.map(boundCard).join(' ')}${h.zone?.length?`<p>未出展示区：${h.zone.map(boundCard).join(' ')}</p>`:''}</details>`).join('');
 const hand=r.spectator?'':`<section class="hand-area"><div class="hand-top">${ownProfile}<div class="hand-tools">${skillButton}${handTools(r)}</div></div>${skillTabs}${focusButtons}${openingActions}<div class="hand ${showing.length>23?'dense':''}">${showing.map(x=>card(x,controlled&&g.phase!=='over'&&(g.phase!=='draft'||!c.drafted),g)).join('')}</div>${inZone?'<div class="action-dock"><div class="hand-controls"><div class="controls-right"><button class="text-button" data-action="deselect">清空</button><button class="primary" data-action="cv-retrieve" disabled>加入手牌</button></div></div></div>':available?actionDock(options):''}${draft}${zones}</section>`;
 return roomHeading(r,true,history)+`<div class="table-layout conveyor-table"><section class="board" data-table="${esc(tableKey(r))}">${board}<div class="table-center">${pile}${center}</div></section>${r.replay?history:''}</div>${q&&!own?.autoplay&&!conveyorHandChoices.has(q.kind)?conveyorChoice(q,c):''}${hand}${q&&!own?.autoplay&&conveyorHandChoices.has(q.kind)?conveyorChoice(q,c):''}${publicHandsPanel(r,g)}${r.replay?result:''}`;
}
function skillOptions(name, legend, choices, {value=choices.find(choice=>!choice[2])?.[0], className='', hidden=false}={}){
 return `<fieldset class="skill-options ${className}" ${hidden?'hidden':''}><legend>${esc(legend)}</legend><div class="skill-option-grid">${choices.map(([id,label,disabled])=>`<label><input type="radio" name="${esc(name)}" value="${esc(id)}" ${id===value?'checked':''} ${disabled?'disabled':''}><span${['Δ','★'].some(symbol=>String(label).includes(symbol))?' class="violet-suit"':''}>${esc(label)}</span></label>`).join('')}</div></fieldset>`;
}
const suitOptions=(keys=['S','H','C','D'])=>keys.map(s=>[s,suits[s]]);
function conveyorTargets(c, exclude=true){
 return c.actors.filter(a=>!a.finished&&(!exclude||a.id!==c.actor)).map(a=>[a.id,a.name+' · '+a.count+' 张']);
}
function conveyorChoice(q,c){
 if(['mutation-window','mutation-draw'].includes(q.kind)){
  const targets=(q.targets||[]).map(id=>esc(c.actors.find(a=>a.id===id)?.name)).join('、');
  return `<section class="conveyor-choice"><h3>${esc(q.title)}</h3>${targets?'<p>禁手一回合：'+targets+'</p>':''}<div class="choice-actions"><button class="primary" data-action="cv-mutation" data-value="1">${targets?'发动异变':'生成一张'}</button><button class="secondary" data-action="cv-mutation" data-value="0">跳过</button></div></section>`;
 }
 const key=JSON.stringify([state.room?.matchId,q.kind,q.seat,q.cards?.map(x=>x.id),q.count,q.maximum,q.left]);
 if(key!==conveyorChoiceKey){conveyorChoiceKey=key;conveyorChosen=q.kind==='harvest-gift'?q.cards.filter(x=>x.rank===18).map(x=>x.id):[];}
 const cards=q.cards||[];
 const cardChoice=cards.length?`<div class="choice-cards">${cards.map(x=>`<button type="button" aria-pressed="${conveyorChosen.includes(x.id)}" class="choice-card ${conveyorChosen.includes(x.id)?'chosen':''} ${x.deepBlue?'deep-blue':['T','X'].includes(x.suit)?'violet-suit':['H','D'].includes(x.suit)||x.rank===17?'red':''}" data-action="cv-choice-card" ${q.kind==='harvest-gift'&&x.rank===18?'disabled':''} data-id="${esc(x.id)}">${ranks[x.rank]}${suits[x.suit]||'○'}${q.prices?' · '+q.prices[x.id]+'金':''}${q.kind==='stars'&&conveyorChosen.includes(x.id)?`<small class="choice-order" aria-hidden="true">${conveyorChosen.indexOf(x.id)+1}</small>`:''}</button>`).join('')}</div><p>${conveyorChosen.map(id=>{const x=cards.find(x=>x.id===id);return visibleCard(x);}).join(q.kind==='stars'?' → ':' · ')}</p>`:'<p>需要选牌时，请在手牌中选择。</p>';
 let extra='';
 const skill=q.skill===undefined?c.skill:q.skill;
 if(q.kind==='harvest-gift'||(q.kind==='gift-card'&&q.targets))extra+=skillOptions('target','赠送给',conveyorTargets(c));
 if(q.kind==='deal'&&skill==='request'){
  const alternate={redirect:['redirect','转给别人'],request:['request','向其他人窃取'],trade:['judge','翻牌判定']}[skill];
  extra+=skillOptions('effect','方式',[['normal','普通发牌'],alternate]);
 }
 if(['star-count','pursuit','deal','miss','anchor-draw'].includes(q.kind)){
  const minimum=['star-count','pursuit'].includes(q.kind)?0:skill==='extra'&&q.kind==='deal'?2:1;
  const counts=Array.from({length:(q.maximum??10)-minimum+1},(_,i)=>i+minimum);
  extra+=skillOptions('value',q.kind==='star-count'?'查看张数':'获得张数',counts.map(n=>[n,n+' 张']),{className:'skill-draw-count'});
 }
 if(q.kind==='deal'&&skill==='redirect')extra+=skillOptions('target','目标',conveyorTargets(c),{className:'skill-draw-target'});
 if(q.kind==='redeem-ban')extra=skillOptions('target','目标',conveyorTargets(c).filter(([id])=>q.targets.includes(id)));
 if(q.kind==='bond')extra=skillOptions('target','目标',[...(q.required?[]:[['','保持现状']]),...conveyorTargets(c)]);
 if(q.kind==='suitmark')extra=skillOptions('suit','烙印花色',suitOptions(q.suits),{className:'skill-suit-options'});
 if(q.kind==='duel-start')extra=skillOptions('value','选择',[[0,'不发动'],[1,'发起死斗']]);
 return `<section class="conveyor-choice ${conveyorHandChoices.has(q.kind)&&!q.cards?'hand-choice':''}" role="region" aria-label="${esc(q.title)}"><h3>${esc(q.title)}</h3><form id="cv-choice-form" data-choice-key="${esc(key)}" class="form">${cards.length||conveyorHandChoices.has(q.kind)?cardChoice:''}${extra}<p class="form-error"></p><div class="choice-actions"><p class="choice-progress" role="status"></p>${q.kind==='stars'?'<button type="button" class="secondary" data-action="cv-choice-original">保持原顺序</button>':''}<button class="primary" type="submit">确认选择 →</button></div></form></section>`;
}
function conveyorChoiceProgress(q,handCount){
 const count=q.cards?conveyorChosen.length:selected.size;
 const exact=['maximum','urgent-max','duel','gift-card'].includes(q.kind)?1:['discard','give','swap-other'].includes(q.kind)?Math.min(q.count,handCount):q.kind==='stars'?q.cards.length:null;
 const maximum=q.kind==='retain'?1:q.kind==='buy'?Math.min(q.cards.length,q.maximum??q.cards.length):q.kind==='split'?handCount-1:['redemption','inspire','scavenge'].includes(q.kind)?q.maximum??null:null;
 const minimum=['split','scavenge'].includes(q.kind)?1:0;
 const labels={harvest:'未自留的急牌必须赠送','harvest-gift':'赠送选中的牌，急牌必选',redemption:q.title,inspire:q.title,discard:q.title,give:q.title,duel:q.title,stars:'按点击顺序排列，左侧先发',retain:'选中的牌会保留',buy:'可多选，已选花费 '+conveyorChosen.reduce((n,id)=>n+(q.prices?.[id]||0),0)+' 金钱',reflux:'选中的已出牌放回牌堆底',stash:'选中的手牌存入展示区',split:'选中的牌分给手牌 B'};
 const hasCards=!!q.cards||conveyorHandChoices.has(q.kind);
 return {valid:exact!==null?count===exact:count>=minimum&&(maximum===null||count<=maximum),text:hasCards?`${labels[q.kind]||'选择手牌'} · 已选 ${count}${exact!==null?' / '+exact:maximum!==null?' / 最多 '+maximum:minimum?' / 至少 '+minimum:''} 张`:''};
}
function conveyorAfterRender(){
 const r=state.room,g=r.game;
 if(!g)return;
 const q=g.conveyor.choice;
 if(q?.kind==='mutation-window'){
  const button=$('[data-action="cv-mutation"][data-value="1"]');
  const end=Date.now()+q.remainingMs;
  function tick(){
   if(!button?.isConnected)return;
   const left=Math.max(0,Math.ceil((end-Date.now())/1000));
   button.textContent='发动异变 · '+left+' 秒';
   if(left)setTimeout(tick,100);
   else button.disabled=true;
  }
  tick();
 }
 if(q){const progress=conveyorChoiceProgress(q,g.hand.length),label=$('.choice-progress'),submit=$('#cv-choice-form button[type="submit"]');if(label)label.textContent=progress.text;if(submit)submit.disabled=!progress.valid;}
 if(g.phase==='draft'&&!g.conveyor.drafted){const b=$('[data-action="cv-keep"]');if(b){b.textContent=((g.conveyor.splittingHands??hasSkill(g.conveyor,'twins'))?'确认分牌':'确认保留')+' · '+selected.size+' / '+g.conveyor.keep;b.disabled=!!r.players[r.seat]?.autoplay||selected.size!==g.conveyor.keep;}}
 if(r.players[r.seat]?.autoplay)$$('[data-action^="cv-"]').filter(b=>!['cv-focus','cv-keep','cv-skill-info','cv-skill-card'].includes(b.dataset.action)&&!(b.dataset.action==='cv-skill-use'&&!conveyorActiveSkills.has(g.conveyor.skill))).forEach(b=>b.disabled=true);

}
async function conveyorPlay(pressure=false){
 const g=state.room.game,c=g.conveyor;
 if(pressure||urgentSelected()){

  const urgentIds=g.hand.filter(x=>selected.has(x.id)&&(x.effective??x.rank)===(pressure?15:18)).map(x=>x.id);
  if(urgentIds.length!==1){toast('请选择一张急牌，施压则选一张实际点数为 2 的牌。');return;}
  const uses=pressure?0:g.hand.find(x=>x.id===urgentIds[0]).urgentUses||0,forced=uses>=3;
  const boosted=hasSkill(c,'anchor');
  const effects=boosted?[
   ['draw','目标获得十张'],['discard','弃置零至四张'],['ban','目标禁手四回合'],['shield','八回合免抽'],['maximum','目标弃两张最大牌'],['silence','封禁八回合'],['judge-boost','两次判定强化'],['rotate','对家互换并销毁']
  ].map(([effect,text])=>[effect,text,forced&&effect!=='rotate']):[
   ['draw','目标获得五张'],['discard','弃置零至两张'],['ban','目标禁手两回合'],
   ['shield','自己四回合免发牌'],['maximum','目标弃最大牌'],['silence','封禁目标技能四回合'],
   ['judge-boost','强化判定点数和花色'],['rotate','轮换并销毁急牌']
  ].map(([effect,text])=>[effect,text,forced&&effect!=='rotate']);
  if(pressure)effects.pop();
  const targets=skillOptions('target','目标',conveyorTargets(c,false),{className:'urgent-target'});
  const directions=skillOptions('direction','轮换方向',[['counterclockwise','逆时针'],['clockwise','顺时针']],{className:'urgent-direction',hidden:true});
  showModal('cv-urgent',`<h2>${pressure?'施压':'急牌'}</h2><p ${pressure?'hidden':''}>急牌共享额度已使用 ${uses} 次${forced?'，本次必须轮换并销毁':'；共可使用三次，废弃一张后重置'}。</p><form id="cv-urgent-form" data-pressure="${pressure}" class="form">${urgentIds.map(id=>`<input type="hidden" name="urgentIds" value="${esc(id)}">`).join('')}${skillOptions('effect','效果',effects,{className:'urgent-effects'})}<div class="urgent-discard-picker" hidden><p class="urgent-discard-count">选择要弃的牌（最多两张，可不选）</p><div class="choice-cards">${g.hand.filter(x=>!urgentIds.includes(x.id)&&(x.effective??x.rank)!==18).map(x=>`<label class="urgent-discard-card ${x.deepBlue?'deep-blue':['T','X'].includes(x.suit)?'violet-suit':['H','D'].includes(x.suit)?'red':''}"><span>${ranks[x.rank]}${suits[x.suit]}</span><input type="checkbox" name="discardIds" value="${esc(x.id)}" ${selected.has(x.id)?'checked':''}></label>`).join('')}</div></div>${targets}${directions}<p class="form-error"></p><button class="primary" type="submit">使用急牌</button></form>`);
  conveyorUrgentUpdate($('#cv-urgent-form'));
  return;
 }
 if(await gameAction('auto',selectedPlay())){conveyorDouble=null;wildcardMap={};resetConveyorSelection();renderedKey='';render();}
}
async function conveyorUseSkill(){
 const c=state.room.game.conveyor;
 if(c.resources?.skillBan){const s=conveyorSkill(c.skill);showModal('cv-description',`<h2>${skillIcon(s.id)}${esc(s.name)}</h2><p>技能封禁 · 剩余 ${c.resources.skillBan} 回合</p><p class="skill-description">${skillDescription(s)}</p><button class="secondary" data-action="close">关闭</button>`);return;}
 if(c.skill==='pressure')return conveyorPlay(true);
 if(['mutation','formless','show','coerce','encourage'].includes(c.skill)){await gameAction('skill',{actor:c.actor});resetConveyorSelection();return;}
 const active={stars:'守望',scavenge:'顺手牵羊',redirect:'替身',balance:'转换',gift:'恩赐',pressure:'施压',ascend:'至高强化',seven:'七音',judgment:'投骰',trade:'献祭',bond:'灵魂绑定'};
 if(!active[c.skill]){const s=conveyorSkill(c.skill);showModal('cv-description',`<h2>${skillIcon(s.id)}${esc(s.name)}</h2><p class="skill-description">${skillDescription(s)}</p><p>对应时机会提供操作。</p><button class="secondary" data-action="close">关闭</button>`);return;}
 const targetOptions=['gift','pressure','redirect','scavenge','stars'].includes(c.skill)?skillOptions('target','目标',conveyorTargets(c)):'';
 const sevenOptions=c.skill==='seven'?`${skillOptions('effect','操作',[['store','储存所选手牌'],['release','指定七张牌加入手牌',c.resources.marks!==7]])}<section class="seven-picker" hidden>
  <div class="seven-suits">${Array.from({length:7},(_,i)=>`<div class="seven-suit-row">${skillOptions('markRank'+i,'第 '+(i+1)+' 张',Array.from({length:15},(_,j)=>[j+3,ranks[j+3]]))}${skillOptions('markSuit'+i,'花色',suitOptions(['S','H','C','D','T','X']))}</div>`).join('')}</div>
 </section>`:'';
 showModal('cv-skill',`<h2>${skillIcon(c.skill)}${active[c.skill]}</h2><p class="skill-description">${skillDescription(conveyorSkill(c.skill))}</p>${['judgment','redirect','stars'].includes(c.skill)?'':`<p class="skill-picked-count">当前选中 ${selected.size} 张牌。</p><div class="skill-hand-picker" aria-label="技能选牌">${state.room.game.hand.map(x=>`<button type="button" class="choice-card ${selected.has(x.id)?'chosen':''} ${x.deepBlue?'deep-blue':['T','X'].includes(x.suit)?'violet-suit':['H','D'].includes(x.suit)?'red':''}" aria-pressed="${selected.has(x.id)}" data-action="cv-skill-card" data-id="${esc(x.id)}">${ranks[x.rank]}${suits[x.suit]}</button>`).join('')}</div>`}<form class="form" id="cv-skill-form">${targetOptions}${c.skill==='scavenge'?'<label>取牌数量<input name="value" type="number" min="1" value="1" required></label>':''}${sevenOptions}<p class="form-error"></p><button class="primary" type="submit">${c.skill==='balance'?'换 '+selected.size+' 张并结束行动':c.skill==='judgment'?'翻牌判定':'确认使用'}</button></form>`);
}
document.addEventListener('click',async e=>{
 const b=e.target.closest('[data-action^="cv-"]');if(!b||b.disabled)return;
 const action=b.dataset.action,c=state.room?.game?.conveyor;
 try{
 if(action==='cv-focus-skill'&&c?.skillSet?.includes(b.dataset.skill)){
  brawlFocus={match:state.room.matchId,actor:c.actor,key:b.dataset.skill};
  stashView=false;resetConveyorSelection();renderedKey='';render();return;
 }
 if(action==='cv-skill-info'){const s=conveyorSkill(b.dataset.skill);if(!s)return;
 const r=state.room;
 const allowed=!c&&!s.disabled&&canPickSkill(r)&&!r.players[r.skillTurn]?.skillSet?.includes(s.id)&&(r.skillFirst!==r.skillTurn||s.keep>1);
 const picker=r.players?.[r.skillTurn];
 showModal('cv-skill-info',`<h2>${skillIcon(s.id)}${esc(s.name)}</h2><p>${s.deal} 选 ${s.keep}</p><p class="skill-description">${skillDescription(s)}</p><div class="phase-actions"><button class="secondary" data-action="close">${c?'关闭':'取消'}</button>${!allowed?'':`<button class="primary" data-action="cv-skill-select" data-seat="${r.skillTurn}" data-skill="${s.id}">${picker.bot?'为'+esc(picker.name)+'选择':'确认选择'}</button>`}</div>`);}
 if(action==='cv-skill-select'){
  const seat=Number(b.dataset.seat),r=state.room;
  if(r.skillTurn!==seat||!canPickSkill(r)){closeModal();return;}
  const body={skill:b.dataset.skill||null};
  if(r.players[seat].bot)body.botSeat=seat;
  if(await mutation('skill',body)&&b.dataset.skill)closeModal();
 }
 if(action==='cv-keep'){if(await gameAction('keep',{ids:[...selected],actor:c.actor,matchId:state.room.matchId})){resetConveyorSelection();renderedKey='';render();}}
 if(action==='cv-focus')await focusHand(state.room,Number(b.dataset.actor));
 if(action==='cv-mutation')await gameAction('choice',{actor:c.actor,value:Number(b.dataset.value)});
 if(action==='cv-choice-original'){conveyorChosen=c.choice.cards.map(x=>x.id);$('#cv-choice-form').requestSubmit();}
 if(action==='cv-choice-card'){const id=b.dataset.id;conveyorChosen=conveyorChosen.includes(id)?conveyorChosen.filter(i=>i!==id):[...conveyorChosen,id];renderedKey='';render();}
 if(action==='cv-skill-card'){const id=b.dataset.id;selected.has(id)?selected.delete(id):selected.add(id);b.classList.toggle('chosen',selected.has(id));b.setAttribute('aria-pressed',selected.has(id));$('.skill-picked-count').textContent='当前选中 '+selected.size+' 张牌。';if(c.skill==='balance')$('#cv-skill-form button[type=submit], #cv-skill-form button.primary').textContent='换 '+selected.size+' 张并结束行动';selectionUpdate();}
 if(action==='cv-skill-use'){
  if(c.resources?.actingFor!=null){const s=conveyorSkill(c.skill);showModal('cv-description',`<h2>${skillIcon(s.id)}${esc(s.name)}</h2><p class="skill-description">${skillDescription(s)}</p>`);}
  else conveyorUseSkill();
 }
 if(action==='cv-zone'){stashView=b.dataset.zone==='zone';selected.clear();wildcardMap={};renderedKey='';render();}
 if(action==='cv-retrieve'&&stashView&&await gameAction('skill',{effect:'retrieve',actor:c.actor,ids:[...selected]})){
  stashView=false;resetConveyorSelection();renderedKey='';render();
 }
 if(action==='cv-double'){
  const hand=state.room.game.hand.filter(x=>selected.has(x.id)&&[14,15,state.room.game.main].includes(x.rank));
  if(!hand.length){toast('先选择一张 A、2 或主牌。');return;}
  const numbers=Array.from({length:15},(_,i)=>i+3).map(rank=>[rank,ranks[rank]]);
  showModal('cv-double',`<h2>拆解</h2><form class="form" id="cv-double-form">
   ${skillOptions('sourceCard','原牌',hand.map(x=>[x.id,ranks[x.rank]+suits[x.suit]+(splitFor(x.id)?'（已拆）':'')]))}
   ${skillOptions('size','拆解数量',[[2,'两张'],[3,'三张']],{value:activeSplits()[0]?.ranks.length||2})}
   ${[0,1,2].map(i=>`<section class="skill-card-pair"><h3>第 ${i+1} 张</h3>${skillOptions('rank'+i,'点数',numbers,{value:activeSplits().at(-1)?.ranks[i]??numbers[0][0]})}${skillOptions('suit'+i,'花色',suitOptions(['S','H','C','D','T','X']),{className:'skill-suit-options',value:activeSplits().at(-1)?.suits[i]??'S'})}</section>`).join('')}
   <button class="primary" type="submit">拆解并加入手牌</button>

   <button class="secondary" type="submit" value="reset">取消拆解</button>
  </form>`);
 }
 }catch(error){toast(error.message);}
});
function conveyorUrgentUpdate(form){
 const effect=form.elements.effect.value;
 form.querySelector('.urgent-discard-picker').hidden=effect!=='discard';
 form.querySelector('.urgent-target').hidden=!['draw','ban','maximum','silence'].includes(effect);
 form.querySelector('.urgent-direction').hidden=effect!=='rotate';
 const boxes=[...form.querySelectorAll('[name=discardIds]')],count=boxes.filter(x=>x.checked).length,discard=form.elements.effect.value==='discard',limit=Math.min(state.room.game.conveyor.skill==='anchor'?4:2,Math.max(0,state.room.game.hand.length-1));
 form.querySelector('.urgent-discard-count').textContent='已选 '+count+' / '+limit+' 张，可以出完';
 boxes.forEach(x=>{x.disabled=count>=limit&&!x.checked;x.closest('label').classList.toggle('chosen',x.checked);});
 form.querySelector('button.primary').disabled=discard&&count>limit;
}
document.addEventListener('change',async e=>{
 const f=e.target.closest('form');
 if(!f)return;
 if(f.id==='cv-urgent-form')conveyorUrgentUpdate(f);
 if(f.id==='cv-skill-form'&&e.target.name==='startRank'){
  [...f.querySelectorAll('[data-seven-rank]')].forEach((label,index)=>label.textContent=ranks[Number(e.target.value)+index]);
 }
 if(e.target.name!=='effect')return;
 if(f.id==='cv-skill-form'&&f.querySelector('.seven-picker')){const release=e.target.value==='release';f.querySelector('.seven-picker').hidden=!release;$('#modal .skill-hand-picker').hidden=release;$('#modal .skill-picked-count').hidden=release;}
});
document.addEventListener('submit',async e=>{
 const f=e.target;if(!(f instanceof HTMLFormElement)||!f.id.startsWith('cv-'))return;e.preventDefault();
 const c=state.room.game?.conveyor;
 try{
 if(f.id==='cv-double-form'){
  const data=new FormData(f);
  const id=data.get('sourceCard');
  const g=state.room.game;
  const ids=g.hand.filter(x=>selected.has(x.id)&&[14,15,g.main].includes(x.rank)&&id===x.id).map(x=>x.id);
  if(!ids.length)throw Error('请选择还在手中的原牌。');
  const mode=e.submitter?.value;
  const pairs=[];
  const indices=data.get('size')==='3'?[0,1,2]:[0,1];
  if(!mode)for(const source of ids){
   pairs.push({id:source,ranks:indices.map(i=>Number(data.get('rank'+i))),suits:indices.map(i=>data.get('suit'+i))});
   delete wildcardMap[source];
  }
  if(!pairs.length){closeModal();return;}
  const pair=pairs[0];
  if(await gameAction('skill',{actor:c.actor,ids:[pair.id],ranks:pair.ranks,suits:pair.suits})){
   resetConveyorSelection();closeModal();renderedKey='';render();
  }
  return;
 }
 const error=f.querySelector('.form-error');if(error)error.textContent='';
 const args={actor:c.actor,ids:['judgment','redirect','stars'].includes(c.skill)&&f.id==='cv-skill-form'?[]:[...selected]};let action='skill';
 if(f.id==='cv-choice-form'){
  action='choice';args.ids=c.choice.cards?conveyorChosen:[...selected];
  if(f.elements.value)args.value=c.choice.kind==='duel-start'?f.elements.value.value==='1':Number(f.elements.value.value);
 }
 if(f.id==='cv-urgent-form'){action=f.dataset.pressure==='true'?'skill':'urgent';args.matchId=state.room.matchId;args.ids=[...f.querySelectorAll('[name=urgentIds]')].map(x=>x.value);if(f.elements.effect.value==='discard')args.ids.push(...[...f.querySelectorAll('[name=discardIds]:checked')].map(x=>x.value));args.direction=f.elements.direction.value;}
 if(f.elements.target&&f.elements.target.value!=='')args.target=Number(f.elements.target.value);
 if(f.elements.effect)args.effect=f.elements.effect.value;
 if(f.elements.suit)args.suit=f.elements.suit.value;
 if(f.id==='cv-skill-form'&&f.elements.value)args.value=Number(f.elements.value.value);
 if(f.elements.markRank0&&args.effect==='release'){args.ranks=Array.from({length:7},(_,i)=>Number(f.elements['markRank'+i].value));args.suits=Array.from({length:7},(_,i)=>f.elements['markSuit'+i].value);}
 if(await gameAction(action,args)){resetConveyorSelection();conveyorChosen=[];if(f.id!=='cv-choice-form')closeModal();renderedKey='';render();}
 }catch(error){const target=f.querySelector('.form-error');if(target)target.textContent=error.message;else toast(error.message);}
});

function conveyorRules(){showModal('cv-rules',`<h2>传送带 · S1 Split 2 · V1.3</h2><p>四人各自为战，基础 110 张牌，可通过三周年 DLC 加牌，不使用爆牌、进贡和升变，沿用 4A4A4 标准牌型。每人独立记录等级，第一名升两级、第二名升一级，其他人不变；下一局使用第一名的主牌。通常打到只剩一人时结算。建房启用「首位走完即结算」后，首位走完的人加 2 分，其余不加分，本轮立即结束。行动后自动发一张；前两次轮到自己时，出空仍继续发一张；第三次起走完手牌与未出展示区才可获胜。两张急牌共用三次不销毁额度，废弃任意一张后重置。轮换手牌不触发获得牌的技能。急牌销毁后，随机回收一半普通弃牌（向下取整），其余普通弃牌销毁，再洗匀整个牌堆。4A4 类组合按牌面上的 4 和 A 判定。</p><p>限制单牌时，自由领出只能出单牌。失明时隐藏手牌数值和花色，可用提示。迷惑时随机显示打出的牌，实际数值不变。技能可以重复选择。出牌、不出或被跳过后进入抽牌阶段，默认抽一张，随后扣除已生效的回合效果。插入勾、点、叉也算一次行动。特殊出牌直接取得牌权时，完成响应后，其余在场玩家各结算一次抽牌，再由持有自由牌权的人领出。开局先手不触发自由牌权技能。前两次出空仍抽一张，第三次起清空手牌和未出展示区后即走完。</p><p>2 为 15，主牌为 16。判定时小王为 20、大王为 25、急牌为 2。主牌参与顺子时按原点数。判定牌视为已打出，结算后进入弃牌堆。</p><p>禁手期间，出牌阶段自动不出，出牌前、抽牌时和出牌后的技能仍可发动。技能封禁另行计算。急牌可以随时使用。可令目标抓五张、弃自己零至两张（可出完）、禁手两回合、免抽四回合、弃最大牌、封禁技能四回合或强化下一次判定。第四次必须轮换，随机回收一半已打出的非急牌，其余销毁。RM 模式每局禁用已选技能，可选少于六个时仅解禁最早一局的技能。</p>${(state.room.skills||[]).map(s=>`<details><summary>${esc(s.name)} · ${s.deal} 选 ${s.keep}</summary><p class="skill-description">${skillDescription(s)}</p></details>`).join('')}`);}
