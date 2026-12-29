'use strict';
const test=require('node:test'),assert=require('node:assert/strict'),fs=require('node:fs'),vm=require('node:vm');
const source=fs.readFileSync('public/app.js','utf8');
function flow(screen,counts={}){
  const context={screen,state:{matchCounts:counts}};vm.createContext(context);
  vm.runInContext(source.slice(source.indexOf('const names ='),source.indexOf('const ranks =')),context);
  return vm.runInContext(source.slice(source.indexOf('function flowScreen(){'),source.indexOf('function settingsScreen(){'))+'\nflowScreen();',context);
}
test('single and multiplayer flows expose an unlabeled room-number entrance',()=>{
  for(const screen of ['single','create']){
    const html=flow(screen);
    assert.ok(html.includes('id="join-form"'));
    assert.ok(html.includes('id="join-code"'));
    assert.ok(!html.includes('001255'));
    assert.ok(!html.includes('68686'));
    assert.ok(!html.includes('_alternate'));
  }
});
test('reserved-room guests see that their seat is kept at settlement',()=>{
  const r={host:1,canLeave:true,single:false,spectator:false};
  const context={r,state:{user:{id:2}}};vm.createContext(context);
  vm.runInContext(source.slice(source.indexOf('function roundActions('),source.indexOf('function settlement(')),context);
  const guest=vm.runInContext('roundActions(r)',context);
  assert.match(guest,/已留在房间，等待房主开局/);
  assert.match(guest,/data-action="leave">离开房间/);
  assert.doesNotMatch(guest,/data-action="start"|回到主菜单/);
  context.state.user.id=1;
  assert.match(vm.runInContext('roundActions(r)',context),/data-action="start"[^>]*>再来一局/);
});
test('conveyor settlement sends the room to preparation before the next game',()=>{
  const r={mode:'conveyor',host:1,spectator:false};
  const context={r,state:{user:{id:1}}};vm.createContext(context);
  vm.runInContext(source.slice(source.indexOf('function roundActions('),source.indexOf('function settlement(')),context);
  const host=vm.runInContext('roundActions(r)',context);
  assert.match(host,/data-action="prepare-next"[^>]*>继续 · 选择下一局技能/);
  assert.doesNotMatch(host,/data-action="start"/);
  context.state.user.id=2;
  const guest=vm.runInContext('roundActions(r)',context);
  assert.match(guest,/已留在房间，等待房主继续/);
  assert.doesNotMatch(guest,/data-action="prepare-next"|data-action="start"/);
});
test('trio shows a personal grade at every seat and in settlement',()=>{
  const r={seat:0,capacity:3,players:[{id:1,name:'甲'},{id:2,name:'乙'},{id:3,name:'丙'}],rated:true};
  const g={mode:'trio',phase:'play',turn:0,finished:[],urgentLast:[],counts:[1,null,2],hand:[],scores:[2,1,11],log:[]};
  const context={state:{user:{id:1}},esc:String,ranks:{4:'4',5:'5',14:'A'},suits:{},selected:new Set(),roomHeading:()=>'',card:()=>'',r,g};
  vm.createContext(context);
  vm.runInContext(source.slice(source.indexOf('function table('),source.indexOf('function showAuth(')),context);
  const live=vm.runInContext('table(r,g)',context);
  assert.match(live,/<div class="seat left [^"]*">.*?等级 4/);
  assert.match(live,/<div class="seat right [^"]*">.*?等级 A/);
  assert.match(live,/data-own-seat="0">.*?等级 5/);
  assert.doesNotMatch(live,/null 张/);
  assert.match(live,/data-own-seat="0">.*?1 张牌/);
  assert.match(live,/<div class="seat right [^"]*">.*?2 张牌/);
  Object.assign(g,{phase:'over',winner:[0],remainingHands:[[],[],[]]});
  const result=vm.runInContext('table(r,g)',context);
  for(const grade of ['5','4','A'])assert.ok(result.includes('等级 '+grade+' · 剩余'));
});
test('tribute is an unchecked option only for supported modes in either flow',()=>{
  for(const screen of ['single','create'])for(const mode of ['basic','standard','trio','landlord']){
    let html='';const context={screen,mode,state:{preferences:{}},names:{},esc:x=>x,showModal:(kind,content)=>{html=content;}};
    vm.createContext(context);
    vm.runInContext(source.slice(source.indexOf('function showCreate('),source.indexOf('\nasync function showLeaderboard('))+'\nshowCreate(mode);',context);
    assert.equal(html.includes('name="matchPoint"'),mode==='standard');
    if(mode==='standard')assert.match(html,/东风 · 6 赛点.*半庄 · 9 赛点.*selected>全庄 · A 赛点/);
    assert.equal(html.includes('name="tribute"'),['basic','standard'].includes(mode));
    assert.ok(!/<input[^>]*name="tribute"[^>]*\bchecked\b/.test(html));
  }
});

test('advanced rules use unchecked opt-out controls in supported modes',()=>{
  for(const screen of ['single','create'])for(const mode of ['standard','trio','basic','landlord']){
    let html='';const context={screen,mode,state:{preferences:{}},names:{},esc:x=>x,showModal:(kind,content)=>{html=content;}};
    vm.createContext(context);
    vm.runInContext(source.slice(source.indexOf('function showCreate('),source.indexOf('\nasync function showLeaderboard('))+'\nshowCreate(mode);',context);
    for(const name of ['disableAdvancedHui','disableAdvancedDead']){
      assert.equal(html.includes(`name="${name}"`),['standard','trio'].includes(mode));
      assert.ok(!new RegExp(`<input[^>]*name="${name}"[^>]*\\bchecked\\b`).test(html));
    }
  }
});
test('current player keeps their previous play underneath the in-seat status',()=>{
  const start=source.indexOf('const playStatus=');
  const expression=source.slice(start,source.indexOf('    const own=',start));
  for(const turn of [0,1]){
    const context={g:{phase:'play',turn},s:0,played:{kind:'旧出牌',order:1},playNumber:1,seatPlayCards:play=>play.kind};
    vm.createContext(context);
    const html=vm.runInContext(expression+'\nplayedCards',context);
    assert.equal(html.includes('出牌中...'),turn===0);
    assert.ok(html.includes('旧出牌'));
  }
});
test('priority hides the responding seat on the board',()=>{
  const start=source.indexOf('const playStatus=');
  const expression=source.slice(start,source.indexOf('    const own=',start));
  for(const s of [0,2]){
    const context={g:{phase:'play',turn:2,priorityWaiting:true},s,played:null,playNumber:1};
    vm.createContext(context);
    const html=vm.runInContext(expression+'\nplayedCards',context);
    assert.ok(!html.includes('优先管牌'));
    assert.ok(!html.includes('出牌中...'));
  }
});
test('autoplay shows badges and cancellation while removing manual play controls',()=>{
 for(const enabled of [false,true]){
  const players=Array.from({length:4},(_,i)=>({id:i+1,name:String(i),connected:true,autoplay:i===0&&enabled}));
  const r={seat:0,capacity:4,players,rated:true,bubbles:{0:'悲',1:'你能秒我？',2:'你可以来点核',3:'どうぞ。'}};
  const g={mode:'basic',phase:'play',turn:0,finished:[],urgentLast:[],counts:[2,2,2,2],hand:[],scores:[0,0],log:[]};
  const context={state:{user:{id:1}},esc:String,ranks:{},suits:{},selected:new Set(),roomHeading:()=>'',card:()=>'',r,g};vm.createContext(context);
  const html=vm.runInContext(source.slice(source.indexOf('function table('),source.indexOf('function showAuth('))+'\ntable(r,g);',context);
  assert.equal(html.includes('取消托管'),enabled);
  assert.equal(html.includes('class="autoplay-status"'),enabled);
  assert.equal(html.includes('data-action="play"'),!enabled);
  assert.ok(html.includes('data-action="autoplay"'));
  assert.equal((html.match(/class="speech-bubble"/g)||[]).length,4);
  const board=html.slice(html.indexOf('<section class="board"'),html.indexOf('</section>'));
  assert.doesNotMatch(board,/data-player-seat="0"/);
  assert.match(html,/<div class="own-player[^"]*" data-own-seat="0">.*data-player-seat="0"/);
  for(let seat=0;seat<4;seat++)assert.ok(html.includes(`aria-label="${seat}的发言"`));
  assert.ok(!html.includes('table-chat'));
 }
});


test('multiplayer modes show matching counts and room-code spectating',()=>{
 const html=flow('create',{landlord:2,standard:1});
 assert.equal((html.match(/data-action="match"/g)||[]).length,7);
 assert.ok(html.includes('匹配 · 2 个房间'));
 assert.ok(html.includes('匹配 · 1 个房间'));
 assert.ok(html.includes('data-action="watch"'));
 assert.ok(!flow('single').includes('data-action="match"'));
 assert.ok(!flow('single').includes('data-action="watch"'));
});
test('multiplayer creation defaults to matching and spectating',()=>{
 for(const screen of ['single','create']){
  let html='';const context={screen,state:{preferences:{}},names:{},esc:String,showModal:(kind,content)=>{html=content;}};
  vm.createContext(context);
  vm.runInContext(source.slice(source.indexOf('function showCreate('),source.indexOf('async function showLeaderboard('))+'\nshowCreate("standard");',context);
  assert.equal(html.includes('name="joinPolicy"'),screen==='create');
  if(screen==='create')assert.match(html,/value="match" selected>允许匹配加入.*value="code">仅房间号加入.*不允许观战/);
  assert.equal(html.includes('name="disableSpectators"'),screen==='create');
  assert.ok(!/<input[^>]*name="disableSpectators"[^>]*checked/.test(html));
 }
});
test('spectator table opens all-hand panel without action controls',()=>{
 const players=Array.from({length:4},(_,i)=>({id:i+1,name:String(i),connected:true}));
 const r={seat:null,spectator:true,capacity:4,players,rated:true};
 const g={mode:'basic',phase:'play',turn:0,finished:[],urgentLast:[],counts:[1,1,1,1],hand:[],scores:[0,0],log:[],
  publicHands:players.map((_,owner)=>({owner,actor:owner,cards:[{rank:owner+4,suit:'S'}]}))};
 const context={state:{user:{id:9}},esc:String,ranks:{4:4,5:5,6:6,7:7},suits:{S:'♠'},selected:new Set(),roomHeading:()=>'',card:()=>'',r,g};vm.createContext(context);
 vm.runInContext(source.slice(source.indexOf('function table('),source.indexOf('function showAuth(')),context);
 for(const phase of ['play','over']){
  g.phase=phase;g.winner=[0];const html=vm.runInContext('table(r,g)',context);
  assert.ok(!html.includes('class="hand-area"'));
  assert.ok(!html.includes('data-action="play"'));
  assert.ok(!html.includes('data-action="autoplay"'));
  assert.ok(!html.includes(' · 你'));
  assert.ok(!html.includes('data-own-seat'));
  if(phase==='play'){
   assert.match(html,/data-table-panel="public" open><summary>全员手牌/);
   for(const rank of [4,5,6,7])assert.ok(html.includes(rank+'♠'));
  }
  if(phase==='over'){assert.ok(html.includes('本局结束'));assert.ok(!html.includes('失败'));}
 }
});

test('room setup keeps rule switches available in expandable options and a separate submit area',()=>{
 for(const screen of ['single','create']){
  let html='';const context={screen,state:{preferences:{}},names:{standard:'4A4A4'},esc:String,showModal:(_,content)=>html=content};vm.createContext(context);
  vm.runInContext(source.slice(source.indexOf('function showCreate('),source.indexOf('\nasync function showLeaderboard('))+'\nshowCreate("standard");',context);
  assert.ok(html.includes('class="room-options"'));
  assert.ok(html.includes('name="tribute"'));assert.ok(html.includes('name="disableAdvancedHui"'));
  assert.ok(html.includes('class="create-submit"'));
  assert.equal(html.includes('data-ai-type hidden'),screen==='create');
  assert.equal(html.includes('name="joinPolicy"'),screen==='create');
 }
});

test('seat reveal previews use only visible hands and keep both twin identities in order',()=>{
 const ctx={esc:String,ranks:{3:'3',9:'9',14:'A'},suits:{S:'♠',H:'♥'}};
 vm.createContext(ctx);
 vm.runInContext(source.slice(source.indexOf('function visibleCard('),source.indexOf('function publicHandsPanel(')),ctx);
 const room={players:[{name:'甲'},{name:'乙'}]};
 const game={phase:'play',hand:[{rank:14,suit:'S'}],publicHands:[
  {owner:1,cards:[{rank:3,suit:'H',effective:9}]},{owner:1,cards:[{rank:9,suit:'S'}]}
 ]};
 assert.equal(ctx.seatRevealedHand(room,game,0),'');
 const html=ctx.seatRevealedHand(room,game,1);
 assert.match(html,/手牌 A[\s\S]*3♥→9[\s\S]*手牌 B[\s\S]*9♠/);
 assert.doesNotMatch(html,/A♠/);
 assert.match(ctx.seatRevealedHand({...room,replay:true},game,1),/id="replay-revealed-1"/);
});

test('brawl offers two to four skills and conveyor room settings',()=>{
  let html='';
  const ctx={screen:'create',state:{preferences:{}},names:{brawl:'Fieldlark414大乱斗'},esc:String,
    conveyorCreateOptions:()=>'<input name="disableRmBan">',showModal:(_,content)=>{html=content;}};
  vm.runInNewContext(source.slice(source.indexOf('function showCreate('),source.indexOf('async function showLeaderboard('))+";showCreate('brawl')",ctx);
  assert.match(html,/Fieldlark414大乱斗/);
  assert.match(html,/name="skillCount".*value="2".*value="3".*value="4"/);
  assert.match(html,/disableRmBan/);
  assert.equal(ctx.createMode,'brawl');
});

test('S1 menus share the same mode order and standard version',()=>{
 for(const screen of ['single','create']){
  const html=flow(screen);
  assert.deepEqual([...html.matchAll(/<h2>([^<]+)<\/h2>/g)].map(m=>m[1]),['Fieldlark414标准','Fieldlark414传送带','Fieldlark414大乱斗','Fieldlark414三人','经典414','经典斗地主','经典掼蛋']);
  assert.match(html,/四人 \/ 110张 \/ 1\.3/);
 }
});

test('传送带准备座位显示初始和续局等级，空位无等级',()=>{
  const ctx={state:{},playerAvatar:p=>p.name,esc:String,r:{mode:'conveyor',spectator:true,players:[{name:'甲'},{name:'乙',bot:true}]}};
  vm.runInNewContext(source.match(/const ranks = [^;]+;/)[0]+source.slice(source.indexOf('function preparationSeats('),source.indexOf('function playerAvatar(')),ctx);
  const grades=()=>ctx.preparationSeats(ctx.r).match(/等级 [^<]+/g);
  assert.deepEqual(grades(),['等级 3','等级 3']);
  for(const mode of ['standard','trio','basic','landlord']){
    ctx.r.mode=mode;
    assert.deepEqual(grades(),mode==='landlord'?null:['等级 3','等级 3']);
  }
  ctx.r.mode='conveyor';
  ctx.r.seatGrades=[11,14];
  assert.deepEqual(grades(),['等级 J','等级 A']);
});

test('商城按余额和持有状态展示购买、佩戴、卸下，并保留预览',()=>{
 const user={effects:[],titles:["早期测试者"],points:1500};
 const ctx={state:{user,features:{shop:{effects:{星芒绽放:1500,彩带:null},titles:{无冕传奇:2400}}}},esc:String};
 vm.runInNewContext(source.slice(source.indexOf('function titleBadge('),source.indexOf('function playCosmetic(')),ctx);
 const html=ctx.shopScreen();
 for(const text of ['购买特效','购买称号','预览','积分不足','data-operation="buy"'])assert.ok(html.includes(text));
 user.effects.push('星芒绽放');user.points=0;
 assert.doesNotMatch(ctx.shopScreen(),/data-operation="equip"/);
 assert.match(ctx.shopScreen(true),/早期测试者/);
 user.titleCatalog=['早期测试者','管理员','VGC缔造者','纪念'];
 const gear=ctx.shopScreen(true);
 assert.doesNotMatch(gear,/未拥有|管理员|VGC缔造者/);
 assert.match(gear,/商城购买 · 2400 积分/);
 assert.match(gear,/五周年预热 · 完成 15 场对局/);
 assert.match(gear,/服务器发放/);
 assert.match(html,/五周年预热 · 完成 7 场对局/);
 assert.doesNotMatch(html,/仅展示/);
 assert.match(ctx.shopScreen(true),/无冕传奇/);
 assert.match(ctx.shopScreen(true),/data-state="owned"/);
 assert.match(ctx.shopScreen(true),/data-operation="equip"/);
 assert.doesNotMatch(html.split('data-item="彩带"')[1].split('</article>')[0],/积分|shop-item/);
 user.effect='星芒绽放';
 assert.match(ctx.shopScreen(true),/data-operation="remove"/);
 assert.match(ctx.shopScreen(true),/data-state="equipped"/);
 assert.match(ctx.titleBadge('墨线新秀'),/<strong/);
});

test('五周年预热展示里程碑、可领取积分和截止状态',()=>{
 const anniversary={played:7,claimed:2,active:true,available:100};
 const ctx={state:{anniversary,user:{points:25}}};
 vm.runInNewContext(source.slice(source.indexOf('function eventsScreen('),source.indexOf('function lobby(')),ctx);
 const html=ctx.eventsScreen();
 for(const text of ['Fieldlark Group五周年预热','领取 100 积分','已解锁','还差 8 场'])assert.ok(html.includes(text));
 Object.assign(anniversary,{active:false,available:0});
 assert.match(ctx.eventsScreen(),/disabled>已结束/);
});

test('活动列表按管理员权限显示创建按钮，按进度开放领取',()=>{
 const c={name:'周末挑战',id:2,goal:'wins',mode:'basic',target:2,progress:1,active:true,kind:'points',reward:'80',deadline:'2027-01-01 12:00'};
 const ctx={state:{campaigns:[c],anniversary:{active:true,played:0,claimed:0},features:{},user:{points:20}},names:{basic:'经典414'},esc:String};
 vm.runInNewContext(source.slice(source.indexOf('function eventsScreen('),source.indexOf('function lobby(')),ctx);
 const normal=ctx.eventsScreen();
 assert.doesNotMatch(normal,/campaign-create/);
 for(const text of ['周末挑战','经典414','还需获胜1场','80 积分','北京时间 2027-01-01 12:00'])assert.ok(normal.includes(text));
 ctx.state.features.skillAdmin=true;c.progress=2;
 assert.match(ctx.eventsScreen(),/campaign-create/);
 assert.match(ctx.eventsScreen(),/领取奖励/);
 c.claimed=1;
 assert.match(ctx.eventsScreen(),/disabled>已领取/);
});

test('多模式共用进度，多奖励同时显示，删除入口仅管理员可见',()=>{
 const c={name:'双模式',id:9,modes:['conveyor','standard110'],target:2,progress:2,active:true,rewards:{points:'80',titles:'冠军',effects:'彩带'}};
 const ctx={state:{user:{points:20},anniversary:{deleted:true},features:{shop:{effects:{彩带:null},titles:{}}},campaigns:[c]},esc:String,document:{addEventListener(){}}};
 vm.runInNewContext(source.slice(source.indexOf('const eventModes='),source.indexOf('function lobby(')),ctx);
 const html=ctx.eventsScreen();
 assert.match(html,/传送带 \/ 标准 110 张/);
 assert.match(html,/80 积分 ＋ 称号 · 冠军 ＋ 出牌特效 · 彩带/);
 assert.doesNotMatch(html,/五周年预热|删除活动/);
 ctx.state.features.skillAdmin=true;
 assert.match(ctx.eventsScreen(),/删除活动/);
 assert.equal((ctx.campaignForm().match(/data-action="add-tier"/g)||[]).length,3);
 ctx.state.user.titleCatalog=['2027跨年纪念'];
 assert.match(ctx.rewardEditor('titles'),/2027跨年纪念/);
 for(const kind of ['titles','effects'])assert.doesNotMatch(ctx.rewardEditor(kind),/each-|<input name="reward"/);
 assert.match(ctx.rewardEditor('points'),/单局胜利/);
 c.tiers=[{kind:'points',reward:'20',repeat:true,goal:'games',progress:2,available:40},{kind:'titles',reward:'2027跨年纪念',goal:'wins',progress:1,target:3}];
 assert.match(ctx.eventsScreen(),/领取 40 积分/);
 assert.match(ctx.eventsScreen(),/获胜 3 场 · 1 \/ 3/);
 assert.equal((ctx.campaignForm().match(/type="checkbox" name="mode"/g)||[]).length,7);
});

test('Δ and ★ stay purple in hand, spectator panel, reveal strip and enlarged hand',()=>{
 const ctx={esc:String,ranks:{4:'4'},suits:{T:'Δ',X:'★',S:'♠',D:'♦'},selected:new Set()};
 vm.createContext(ctx);
 vm.runInContext(source.slice(source.indexOf('function card('),source.indexOf('function render()')),ctx);
 vm.runInContext(source.slice(source.indexOf('function seatPlayCards('),source.indexOf('function showAuth(')),ctx);
 vm.runInContext(source.slice(source.indexOf('function playerAvatar('),source.indexOf('async function openPlayerProfile(')),ctx);
 const r={spectator:true,players:[{name:'甲',avatar:'v 1'}]};
 Object.assign(ctx.ranks,{5:'5',24:'4',14:'A'});
 const watch={mode:'conveyor',main:4,phase:'play',publicHands:[{owner:0,cards:[
  {rank:4,suit:'S',effective:5},{rank:14,suit:'D',effective:4},
  {rank:5,suit:'S',effective:24},{rank:4,suit:'D',effective:4}
 ]}]};
 for(const html of [ctx.seatRevealedHand(r,watch,0),ctx.publicHandsPanel(r,watch)]){
  assert.match(html,/主4♠→5/);
  assert.match(html,/A♦→主4/);
  assert.match(html,/5♠→4/);
  assert.match(html,/主4♦<\/span>/);
 }
 const marked=(skill,main)=>ctx.card({rank:5,effective:4,suit:'S',id:'1'},true,{mode:'conveyor',main,conveyor:{skill}});
 assert.equal(marked('ascend',3),marked('chase_force',3));
 assert.match(marked('ascend',3),/class="effective-rank">→ 4</);
 assert.match(marked('ascend',4),/class="effective-rank">→ 主4</);
 assert.match(ctx.playerAvatar(r.players[0],0),/src="\/api\/avatar\?v=v%201"/);
 assert.match(ctx.publicHandsPanel(r,{publicHands:[{owner:0,cards:[]}]}),/avatar\?v=v%201/);
 for(const bot of [true,false])assert.match(ctx.playerAvatar({name:'乙',bot},1),/<svg class="table-face"/);
 for(const mode of ['standard','trio','basic','landlord','guandan','conveyor']){
  for(const suit of ['T','X']){
   const card={rank:4,suit,id:'1'},g={mode,phase:'play',publicHands:[{owner:0,cards:[card]}]};
   for(const html of [ctx.card(card,true,g),ctx.seatPlayCards({kind:"单张",cards:[card],ranks:[4]},g),ctx.publicHandsPanel(r,g),ctx.seatRevealedHand(r,g,0)]){
    assert.ok(html.includes('data-suit="'+suit+'"'));
    assert.match(html,/violet-suit/);
    assert.ok(html.includes(ctx.suits[suit]));
   }
  }
 }
 assert.doesNotMatch(ctx.visibleCard({rank:4,suit:'S'}),/violet-suit/);
 assert.match(ctx.visibleCard({rank:4,suit:'D'}),/class="red"/);
});
