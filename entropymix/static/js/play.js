"use strict";
// ======================= Play (/play) =======================
// The room is the instrument: take a sound, move it, let go. One choice says what letting go does.
// The panel is always the picked sound's, in its colour; Hold and Home stay in the same place.
// The page draws what the server says the sound does, never what the hand asked for: a ring at the
// hand and the sound's own dot are two things, and the dot stops when the mixer stops answering.
(()=>{
const $=id=>document.getElementById(id), qa=(q,r=document)=>[...r.querySelectorAll(q)];
const esc=s=>String(s).replace(/[&<>"']/g,c=>({"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;","'":"&#39;"}[c]));
const set=(n,t)=>{ if(n.textContent!==t) n.textContent=t; }, now=()=>performance.now();
const ic=n=>`<svg class="ic" aria-hidden="true"><use href="#${n}"/></svg>`;
const PALETTE=["#FF5A47","#6C93FF","#D3F04B","#B794FF","#E3BE85","#4BE0C2","#F1EFE8","#E79FE8"], col=i=>PALETTE[i%PALETTE.length];
const MOVES=[["orbit","Orbit","Q"],["arc","Arc","W"],["sweep","Sweep","E"],["bloom","Bloom","D"]];
const NAME={arc:"Arc",orbit:"Orbit",sweep:"Sweep",bloom:"Bloom",throw:"Throw",trace:"Your move",drift:"Drift",swing:"Swing",spin:"Spin",path:"Path"};
const BEATS=[2,4,8,16,32,64,128], SECS=[1,2,4,8,16,30,60];

// the light behind the sounds can be put out: the same choice as the Glow layer of the full view's map
let glow=true; const layers=()=>{ try{ return JSON.parse(localStorage.getItem("em-layers")||"{}")||{}; }catch(e){ return {}; } };

let S=null, tx=null, txT=0, meters=null, ws=null, up=false, last=0, sel=0, tapped=false;
const me={after:"home",beats:16,secs:8,size:.8,bar:false,loop:false};            // this device's choices
try{ Object.assign(me,JSON.parse(localStorage.getItem("em-play")||"{}")); }catch(e){}
const keep=()=>{ try{ localStorage.setItem("em-play",JSON.stringify(me)); }catch(e){} };

// ---------------------------------------------------------------- the server
function connect(){
  const pin=Pin.get(); let asking=false;
  ws=new WebSocket(`${location.protocol==="https:"?"wss":"ws"}://${location.host}/ws${pin?"?pin="+encodeURIComponent(pin):""}`);
  ws.onopen=()=>{ up=true; last=now(); links(); };
  ws.onclose=()=>{ up=false; hands.clear(); field.classList.remove("held"); links(); if(!asking) setTimeout(connect,1200); };   // the server lets go too
  ws.onmessage=ev=>{ last=now(); const m=JSON.parse(ev.data);
    if(m.type==="state"){ S=m; S.sources.forEach(x=>x.t=last); if(sel>=S.sources.length) sel=0; if(m.bars) bars(m.bars); all(); }
    else if(m.type==="auth"){ asking=true; Pin.ask(m,connect); }
    else if(!S) return;
    else if(m.type==="src"){ for(const [i,v] of Object.entries(m.sources)){ v.t=last; S.sources[+i]=v; } sounds(); }
    else if(m.type==="motion"){ m.sources.forEach((v,i)=>{ if(S.sources[i]) Object.assign(S.sources[i],v); }); sounds(); }
    else if(m.type==="meters") vus(meters=m);
    else if(m.type==="tx"){ health(m); tx=m; if(m.bars) bars(m.bars); links(); }
    else if(m.type==="refused") toast("The show lock is on: that can't be changed now"); }; }
function send(m){ if(ws&&ws.readyState===1) ws.send(JSON.stringify(m)); else toast("Not connected: nothing was sent"); }
let toastT=0;
function toast(t){ const n=$("toast"); n.textContent=t; n.hidden=false; clearTimeout(toastT); toastT=setTimeout(()=>n.hidden=true,2600); }

// ---------------------------------------------------------------- tempo and the bar
let barT=0, barL=[];
function bars(b){ barL=b; barT=now(); }
const bar=i=>barL[i]?(barL[i][0]+(now()-barT)/60000*barL[i][1])%4:null;            // 0..4, null = nobody has said where the 1 is
const musical=()=>S.tempo_src==="mixxx"||tapped;                                   // else a move is so many seconds long
const deckNo=i=>S.sources.filter(x=>x.kind!=="fx").indexOf(S.sources[i]);
const bpmOf=i=>barL[i]?barL[i][1]:(S.deck_bpm||[])[deckNo(i)]||S.bpm||120;
const beats=i=>musical()?me.beats:me.secs*bpmOf(i)/60;
const inBars=b=>b<4?`${b} beats`:b===4?"1 bar":`${b/4} bars`;
const plural=(n,w)=>`${n} ${w}${n===1?"":"s"}`;

// ---------------------------------------------------------------- what a sound is doing, in words
const DIR=["Front","Front right","Right","Back right","Back","Back left","Left","Front left"];
const where=(x,y)=>{ const d=Math.hypot(x,y); if(d<.12) return "Centre"; const m=d*(S.size_m||24)/2;
  return `${DIR[((Math.round(Math.atan2(x,y)*4/Math.PI)%8)+8)%8]} ${m<10?m.toFixed(1):Math.round(m)} m`; };
const trLive=x=>!!x.tr&&!x.tr.held&&!(x.tr.dir<0&&x.tr.u<=0);
const isOut=x=>!!x.tr&&!trLive(x)&&!x.tr.fader&&(x.tr_gain??1)<.98;
const busy=x=>!!x.shot||!!x.grab||!!x.wait||trLive(x)||(x.motion&&x.motion!=="off"&&!x.everywhere);
const away=x=>{ const h=x.home; return !!h&&!(x.shot&&x.shot.kind==="letgo")&&(busy(x)||!!x.everywhere!==!!h.everywhere||Math.hypot(x.x-h.x,x.y-h.y)>.03); };
const silent=x=>x.mute||x.fader<=-80||(x.xf_gain??1)<.02||(x.tr_gain??1)<.02;
const left=(b,secs)=>musical()?plural(Math.max(1,Math.ceil(b)),"beat"):`${Math.max(1,Math.ceil(secs))} s`;
function status(x,i){
  if(x.grab) return hasHand(i)?"In your hand":"In a hand on another device";
  if(x.wait){ const n=Math.max(0,x.wait.left-(now()-x.t)/60000*bpmOf(i)); return `${NAME[x.wait.kind]} on the 1, in ${plural(Math.max(1,Math.ceil(n)),"beat")}`; }
  if(x.shot){ const s=x.shot, r=1-s.u;
    if(s.kind==="letgo") return "Gliding home";
    if(s.loop) return "Your move, round and round";
    return `${NAME[s.kind]}, home in ${left(s.beats*r,s.secs*r)}`; }
  if(x.tr&&x.tr.fader) return "In / Out on the fader";
  if(trLive(x)) return `${x.tr.dir>=0?"Coming in":"Going out"} ${Math.round((x.tr.dir>=0?x.tr.u:1-x.tr.u)*100)} %`;
  if(x.mute) return "Muted";
  if(isOut(x)) return (x.tr_gain??1)<.02?"Out, silent":"Held on the way out";
  if((x.xf_gain??1)<.02) return "Closed by the crossfader";
  if(x.fader<=-80) return "Level is down";
  if(x.everywhere) return "Everywhere";
  if(x.motion&&x.motion!=="off") return `${NAME[x.motion]||x.motion}, going on${x.sync?`, ${x.sync} beats a lap`:""}`;
  return (away(x)?"Held: ":"")+where(x.eff[0],x.eff[1]); }
function whyNot(x,kind){
  if(x.grab) return "It is in a hand: let go first";
  if(x.everywhere) return "It plays everywhere: tap Everywhere to give it a place";
  if(x.tr&&(trLive(x)||x.tr.fader)) return "In / Out is moving it: Hold first";
  if(x.shot&&x.shot.kind==="bloom") return "Bloom is running: it ends by itself, or Hold";
  if(kind==="bloom"&&x.shot&&x.shot.kind!=="letgo") return "";
  if(kind==="bloom"&&x.spread>=.9&&(x.channels.length<2||!x.spread_lr||x.width>=.9)) return "It is already as wide as Bloom opens";
  return ""; }

// ---------------------------------------------------------------- a bar you slide; a touch never makes it jump
const dbToPos=db=>{ if(db<=-89) return 0; const f=db<-60?(db+90)/480:db<-30?(db+70)/160:db<-10?(db+50)/80:(db+30)/40; return Math.max(0,Math.min(1,f)); };
const posToDb=f=>f<=.002?-90:f<.0625?f*480-90:f<.25?f*160-70:f<.5?f*80-50:f*40-30;
const fmtDb=db=>db<=-89?"−∞":(db>0?"+":db<0?"−":"")+Math.abs(db).toFixed(1);
const two=h=>`<span class="lay off">${h}</span><span class="lay on" aria-hidden="true">${h}</span>`;
function slide(host,o){                                                            // o: get() 0..1, set(p), key(e)?
  host.tabIndex=0; host.setAttribute("role","slider"); host.setAttribute("aria-valuemin","0"); host.setAttribute("aria-valuemax","100");
  let x0=0,y0=0,p0=0,w=1,on=null,moved=false;
  host.addEventListener("pointerdown",e=>{ if(e.button||e.target.closest("button")||o.off&&o.off()) return; on=e.pointerId; moved=false; x0=e.clientX; y0=e.clientY; w=host.getBoundingClientRect().width; });
  host.addEventListener("pointermove",e=>{ if(on!==e.pointerId) return;
    if(!moved){ if(Math.abs(e.clientX-x0)<5) return; if(Math.abs(e.clientY-y0)>Math.abs(e.clientX-x0)){ on=null; return; }
      moved=true; x0=e.clientX; p0=o.get(); host.setPointerCapture(on); host.sliding=true; }
    o.set(Math.max(0,Math.min(1,p0+(e.clientX-x0)/w*(e.shiftKey?.25:1)))); });
  const end=e=>{ if(on!==e.pointerId) return; on=null; host.sliding=false; host.swallow=moved; setTimeout(()=>host.swallow=false,0); };
  ["pointerup","pointercancel","lostpointercapture"].forEach(k=>host.addEventListener(k,end));
  host.addEventListener("keydown",e=>{ if(e.target!==host) return; const st=e.shiftKey?.1:.025, p=o.get(), n={ArrowRight:p+st,ArrowUp:p+st,ArrowLeft:p-st,ArrowDown:p-st}[e.key];
    if(n!==undefined){ e.preventDefault(); e.stopPropagation(); o.set(Math.max(0,Math.min(1,n))); } }); }
const paint=(host,p,txt)=>{ host.style.setProperty("--p",(p*100).toFixed(2)+"%"); host.setAttribute("aria-valuenow",Math.round(p*100)); host.setAttribute("aria-valuetext",txt); };
let q=new Map(), qT=0;                                                              // slides send 30 times a second at most, the newest value
function queue(key,m){ q.set(key,m); if(!qT) qT=setTimeout(()=>{ qT=0; const l=[...q.values()]; q.clear(); l.forEach(send); },33); }
const param=(i,k,v)=>{ S.sources[i][k]=v; queue(i+k,{type:"set",source:i,param:k,value:v}); };

// ---------------------------------------------------------------- actions
function move(i,kind){ const x=S.sources[i]; if(!x) return; const why=whyNot(x,kind); if(why) return toast(why);
  const b=me.bar; if(b&&bar(i)==null) return toast("Tap The 1 on the first beat of a bar, or choose Start now");
  send({type:"shot",source:i,kind,beats:beats(i),size:me.size,bar:b,instead:true}); }
function own(i,index){ const x=S.sources[i]; if(!x) return; const why=whyNot(x,"trace"); if(why) return toast(why);
  if(me.bar&&bar(i)==null) return toast("Tap The 1 on the first beat of a bar, or choose Start now");
  send({type:"gesture_play",source:i,index,loop:me.loop,bar:me.bar,instead:true}); }
function inOut(i){ const x=S.sources[i]; if(!x) return; if(trLive(x)) return hold(i);
  if(x.tr&&x.tr.fader) return toast("The fader moves it now");
  let io={style:"stage"}; try{ Object.assign(io,JSON.parse(localStorage.getItem("em-live-io")||"{}")); }catch(e){}
  send({type:"transition",source:i,dir:isOut(x)?"in":"out",style:io.style,beats:Math.max(4,beats(i)),reach:1,floor:-90}); }
function every(i){ const x=S.sources[i]; if(!x) return; if(x.grab||trLive(x)) return toast("Hold it first");
  send({type:"set",source:i,param:"everywhere",value:!x.everywhere,glide:true}); }
const hold=i=>send({type:"hold",source:i}), home=i=>send({type:"return",source:i});
function twice(b,label,ask,fn){                                                     // the second tap does it
  if(b.arm&&now()-b.arm<2500){ b.arm=0; b.classList.remove("armed"); label(); fn(); return; }
  b.arm=now(); b.classList.add("armed"); ask(); setTimeout(()=>{ if(b.arm&&now()-b.arm>=2490){ b.arm=0; b.classList.remove("armed"); label(); } },2500); }
const homeAll=()=>twice($("homeall"),()=>set($("homeall").lastElementChild,"All home"),()=>set($("homeall").lastElementChild,"Tap again"),()=>send({type:"return",source:null}));
const touch=matchMedia("(pointer:coarse)");                                          // a finger, not a mouse or a trackpad
const muteAll=()=>!S?0:S.master_mute||touch.matches?send({type:"master_mute",value:!S.master_mute}):twice($("mm"),()=>{},()=>toast("Tap again to mute everything"),()=>send({type:"master_mute",value:true}));
// On a touch screen master and mute open from a button, and shut by themselves: on ×, a press elsewhere, Esc or after a while
let mT=0;
function master(open){ const b=$("mbox"); clearTimeout(mT); if(open) mT=setTimeout(()=>$("mast").sliding?master(true):master(false),8000);
  if(b.hidden!==open) return; if(!open&&b.contains(document.activeElement)) $("mopen").focus({preventScroll:true}); b.hidden=!open; $("mopen").setAttribute("aria-expanded",open); if(open&&S) paintMaster(); }
function lock(){ if(!S) return; if(!S.show){ send({type:"show",on:true}); toast("Show lock on: only playing can be changed, on every device"); return; }
  twice($("lock"),lockP,()=>set($("lock").lastElementChild,"Unlock?"),()=>send({type:"show",on:false})); }
function tempoTap(){ if(S.tempo_src==="mixxx") return; tapped=true; send({type:"tap"}); panel(); }

// ---------------------------------------------------------------- the parts
const cardsEl=$("cards"); let cards=[], sig="";
function build(){
  cardsEl.innerHTML=S.sources.map((x,i)=>`<div class="sd" data-i="${i}" style="--c:${col(i)}" aria-label="${esc(x.name)} level">${two(`<span class="n">${i+1}</span><span class="nm">${esc(x.name)}</span><span class="st"></span><span class="db"></span>`)}<span class="vu"></span><button class="round" aria-label="Mute ${esc(x.name)}"></button></div>`).join("");
  cards=qa(".sd",cardsEl);
  cards.forEach((c,i)=>{ const put=p=>{ param(i,"fader",Math.round(posToDb(p)*2)/2); level(i); };
    slide(c,{get:()=>dbToPos(S.sources[i].fader),set:put,off:()=>narrow.matches});
    c.onclick=e=>{ if(!c.swallow&&!e.target.closest("button")) pick(i); };
    c.addEventListener("keydown",e=>{ if(e.key==="Enter"&&e.target===c) pick(i); });
    c.querySelector(".round").onclick=()=>send({type:"set",source:i,param:"mute",value:!S.sources[i].mute}); }); }
const narrow=matchMedia("(max-width:759px),(max-width:999px) and (orientation:portrait),(max-height:500px)"),   // the same as in play.html
  upright=matchMedia("(max-width:759px) and (min-height:501px),(max-width:999px) and (orientation:portrait)");
function pick(i){ if(!S||!S.sources[i]) return; sel=i; padSig=""; sounds(); panel(); }
function level(i){ const x=S.sources[i], c=cards[i], t=fmtDb(x.fader); paint(c,narrow.matches?1:dbToPos(x.fader),t+" dB"); qa(".db",c).forEach(n=>set(n,t));
  if(i===sel){ const l=$("sLevel"); paint(l,dbToPos(x.fader),t+" dB"); qa(".v",l).forEach(n=>set(n,t)); } }
function sounds(){ if(!S) return; const g=S.sources.map(x=>x.name+x.kind).join("|"); if(g!==sig){ sig=g; build(); padSig=""; }
  S.sources.forEach((x,i)=>{ const c=cards[i], t=status(x,i); c.classList.toggle("sel",i===sel); c.classList.toggle("muted",!!x.mute); c.classList.toggle("quiet",silent(x));
    qa(".st",c).forEach(n=>set(n,t)); const b=c.querySelector(".round"); if(b.m!==!!x.mute){ b.m=!!x.mute; b.innerHTML=ic(x.mute?"i-volx":"i-vol"); b.classList.toggle("on",b.m); b.setAttribute("aria-pressed",b.m); }
    if(!c.sliding) level(i); });
  picked(); const any=S.sources.some(busy); $("holdall").classList.toggle("live",any); wake(); }
const thumb=g=>{ const s=40, p=g.pts.filter((_,k)=>k%Math.max(1,Math.floor(g.pts.length/40))===0||k===g.pts.length-1).map(([x,y])=>`${(s/2+x*s*.45).toFixed(1)} ${(s/2-y*s*.45).toFixed(1)}`);
  const [a,b]=p[p.length-1].split(" "); return `<svg class="tr" viewBox="0 0 ${s} ${s}" aria-hidden="true"><path d="M${p.join("L")}"/><circle cx="${a}" cy="${b}" r="3.4" fill="currentColor" stroke="none"/></svg>`; };
let padSig="", editing=false;
function panel(){ if(!S) return; const x=S.sources[sel]; if(!x) return; const el=$("panel"), fx=x.kind==="fx"; el.style.setProperty("--c",col(sel));
  const s=JSON.stringify([sel,x.name,fx,isOut(x),trLive(x),!!x.everywhere,(S.gestures||[]).map(g=>g.pts.length+g.secs),S.last_gesture&&S.last_gesture.pts,editing]);
  if(s!==padSig){ padSig=s;
    set($("say").firstElementChild,x.name);
    const out=isOut(x);
    $("pads").classList.toggle("fx",fx);
    $("pads").innerHTML=MOVES.map(([k,t,key])=>`<button class="pad" data-k="${k}" title="${t}: comes back home by itself (${key})">${ic("g-"+k)}<span>${t}</span></button>`).join("")
      +(fx?`<button class="pad" data-k="throw" title="Throw: the echo flies off to the back and drifts home (F)">${ic("g-throw")}<span>Throw</span></button>`:"")
      +`<button class="pad" data-k="io" title="${out?"Comes in from the stage, level too":"Leaves the room, level too"} (A)">${ic(out?"g-in":"g-out")}<span>${trLive(x)?"Stop":out?"In":"Out"}</span></button>
        <button class="pad ${x.everywhere?"on":""}" data-k="every" title="From all speakers at once; tap again to give it back its place" aria-pressed="${!!x.everywhere}">${ic("g-everywhere")}<span>${narrow.matches?"All":"Everywhere"}</span></button>`;
    qa(".pad",$("pads")).forEach(b=>b.onclick=()=>{ const k=b.dataset.k; k==="io"?inOut(sel):k==="every"?every(sel):move(sel,k); });
    const gs=S.gestures||[], n=S.last_gesture;
    $("own").innerHTML=(n?`<button class="pad new" data-n="-1" title="The move you just made (G)">${thumb(n)}<span>Again</span></button><button class="pad" id="keepg" title="Keep this move"${gs.length>=6?" disabled":""}><span>Keep</span></button>`:"")
      +gs.map((g,k)=>`<button class="pad" data-n="${k}" title="Your move ${k+1}, ${g.secs.toFixed(1)} s (${"ZXCVBN"[k]})" aria-label="Your move ${k+1}">${thumb(g)}${editing?`<span class="x">${ic("i-x")}</span>`:""}</button>`).join("")
      ||`<span class="hint">Take the sound in the room and draw with it. What you did appears here.</span>`;
    qa("[data-n]",$("own")).forEach(b=>b.onclick=()=>editing&&+b.dataset.n>=0?send({type:"gesture_remove",index:+b.dataset.n}):own(sel,+b.dataset.n));
    if(n) $("keepg").onclick=()=>send({type:"gesture_keep",name:""});
    $("ownedit").hidden=!gs.length; if(!gs.length) editing=false; $("ownedit").classList.toggle("on",editing); set($("ownedit"),editing?"Done":"Edit"); }
  set($("len").children[1],musical()?inBars(me.beats):`${me.secs} s`);
  const st=$("start"); set(st,me.bar?"Start on the 1":"Start now"); st.classList.toggle("on",me.bar); st.title=me.bar?"A move waits for the next bar. Tap to start at once instead":"A move starts at once. Tap to make it wait for the next bar";
  const lp=$("ownloop"); set(lp,me.loop?"Loop":"Once"); lp.classList.toggle("on",me.loop); lp.hidden=!((S.gestures||[]).length||S.last_gesture);
  if(!$("sSize").sliding) paintSize();
  const w=$("sWidth"), stereo=x.channels.length===2; w.hidden=!stereo; if(stereo&&!w.sliding) paintWidth();
  picked(); }
function picked(){ if(!S) return; const x=S.sources[sel]; if(!x) return;
  set($("say").lastElementChild,status(x,sel));
  const b=busy(x), a=away(x); $("hold").classList.toggle("live",b); $("hold").disabled=!b;
  $("home").classList.toggle("live",a&&!b); $("home").disabled=!a;
  $("mkhome").hidden=!(a&&!b&&!x.everywhere);
  const run=x.shot?x.shot.kind:null, w=x.wait?x.wait.kind:null;
  qa(".pad[data-k]",$("pads")).forEach(p=>{ const k=p.dataset.k; if(k==="every") return; const on=k==="io"?trLive(x):k===run;
    p.classList.toggle("on",on); p.classList.toggle("wait",k===w); if(on) p.style.setProperty("--run",(k==="io"?(x.tr.dir>=0?x.tr.u:1-x.tr.u):x.shot.u).toFixed(3));
    const off=k==="io"?!!x.grab:!on&&!!whyNot(x,k); if(p.dim!==off){ p.dim=off; p.style.opacity=off?.45:""; } });
  const s2=[isOut(x),trLive(x),!!x.everywhere].join(); if(picked.s!==s2+sel){ picked.s=s2+sel; panel(); } }
function paintSize(){ const n=$("sSize"), t=Math.round(me.size*100)+" %"; paint(n,(me.size-.2)/.8,t); qa(".v",n).forEach(v=>set(v,t)); }
function paintWidth(){ const n=$("sWidth"), v=S.sources[sel].width, t=Math.round(v*100)+" %"; paint(n,v,t); qa(".v",n).forEach(e=>set(e,t)); }
function paintMaster(){ const m=$("mast"), t=S.master_mute?"Muted":fmtDb(S.master); paint(m,dbToPos(S.master),t); qa(".v",m).forEach(v=>set(v,t)); m.classList.toggle("muted",!!S.master_mute); const o=$("mopen"); set(o.firstElementChild,t); o.classList.toggle("on",!!S.master_mute); }
function lockP(){ const b=$("lock"); if(b.arm) return; b.innerHTML=`${ic(S.show?"i-lock":"i-open")}<span>${S.show?"Show":"Lock"}</span>`; b.classList.toggle("on",!!S.show); b.setAttribute("aria-pressed",!!S.show);
  b.title=S.show?"The show lock is on: setup, routing, inputs and test sounds are refused on every device. Tap twice to unlock":"Lock for the show: only playing can be changed, on every device"; }
function dock(){ const mx=S.tempo_src==="mixxx", t=$("tempo"); set(t.firstElementChild,(S.bpm||120).toFixed(mx?1:0)); set(t.lastElementChild,mx?(S.tempo_from==="loops"?"From the files":"From Mixxx"):"Tap tempo"); t.classList.toggle("auto",mx);
  t.title=mx?"The tempo comes by itself":"Tap the tempo (T)"; if(!$("mast").sliding) paintMaster();
  const m=$("mm"), n=S.master_mute?1:0, k=n+(touch.matches?"t":""); if(m.dataset.on!==k){ m.dataset.on=k; m.innerHTML=ic(n?"i-volx":"i-vol")+(touch.matches?`<span>${n?"Unmute":"Mute all"}</span>`:""); m.setAttribute("aria-label",n?"Bring the sound back":"Mute everything"); m.classList.toggle("on",!!n); } }
function all(){ sounds(); panel(); lockP(); dock(); links(); wake(); }
const db01=v=>Math.max(0,Math.min(1,(v+60)/60));
function vus(m){ const ok=tx&&tx.link==="ok"; cards.forEach((c,i)=>c.querySelector(".vu").style.setProperty("--vu",ok&&m.src&&m.src[i]!=null?db01(m.src[i]).toFixed(3):0)); wake(); }

// ---------------------------------------------------------------- is it true what we show?
let hurt=null;                                                                      // the sound engine's latest trouble, shown for a while
function health(m){ const e=m.engine, o=tx&&tx.engine; if(!e) return;
  if(o&&e.xruns>o.xruns) hurt=["The sound dropped out for a moment: this computer is short of time",now()];
  else if(e.limit_db<-6) hurt=[`The limiter is turning the sound down ${Math.round(-e.limit_db)} dB: lower the master`,now()]; }
const mixOk=()=>up&&now()-last<2500&&(tx?tx.link==="ok":S&&S.connected);
function links(){ const srv=!up?"off":now()-last>2500?"quiet":"ok", mix=!S?"off":tx?tx.link:S.connected?"ok":"off";
  $("lnkDev").className=srv; $("lnkMix").className=srv==="ok"?mix:"off"; $("demo").hidden=!(tx&&tx.demo);
  const t=srv==="off"?"No connection to entropymix. The sound goes on as it was.":srv==="quiet"?"entropymix is not answering"
    :mix==="off"?"No mixer: nothing here reaches the sound":mix==="quiet"?"The mixer is not answering: the dots stand where it last did"
    :S&&S.master_mute?"Everything is muted":hurt&&now()-hurt[1]<8000?hurt[0]:"";
  const w=$("warn"); w.hidden=!t; w.classList.toggle("bad",srv==="off"||mix==="off"); set(w.lastElementChild,t); }
setInterval(()=>{ links(); if(S) sounds(); },500);

// ---------------------------------------------------------------- the room
const field=$("field"), cx=field.getContext("2d"), haze=document.createElement("canvas"), hx=haze.getContext("2d");
let box={s:1,x:0,y:0}, W=1, H=1, D=1, frame=0, awake=0, lastF=0;
const dots=[];                                                                      // what is drawn: follows the server's places smoothly
const hands=new Map();                                                              // pointer id -> {i, x0, y0, from, to, on}
const hasHand=i=>[...hands.values()].some(h=>h.i===i&&h.on);
new ResizeObserver(()=>{ const r=field.getBoundingClientRect(); D=Math.min(2,devicePixelRatio||1); W=field.width=Math.max(1,Math.round(r.width*D)); H=field.height=Math.max(1,Math.round(r.height*D));
  const wide=!narrow.matches, top=(wide?70:62)*D, bot=(wide?96:upright.matches?18:64)*D, side=(wide?64:24)*D, s=Math.max(30*D,Math.min(W-2*side,H-top-bot)/2); box={s,x:W/2,y:top+(H-top-bot)/2};
  haze.width=Math.ceil(W/6); haze.height=Math.ceil(H/6); if(S){ sounds(); padSig=""; panel(); } wake(); }).observe(field);
const P=(x,y)=>[box.x+x*box.s,box.y-y*box.s];
function wake(){ awake=now()+1500; if(!frame) frame=requestAnimationFrame(draw); }
function draw(t){ frame=0; const dt=Math.min(.1,(t-lastF)/1000||.016); lastF=t; if(S) paintRoom(dt,now()); beat(); if(now()<awake||hands.size) frame=requestAnimationFrame(draw); }
function paintRoom(dt,tm){
  const live=mixOk(); cx.fillStyle="#121214"; cx.fillRect(0,0,W,H); hx.globalCompositeOperation="source-over"; hx.clearRect(0,0,haze.width,haze.height); hx.globalCompositeOperation="lighter";
  const ms=live&&meters&&meters.src;
  S.sources.forEach((x,i)=>{ const d=dots[i]||(dots[i]={x:x.eff[0],y:x.eff[1],pts:[],trail:[]}), k=1-Math.exp(-dt/.05);
    if(live){ d.x+=(x.eff[0]-d.x)*k; d.y+=(x.eff[1]-d.y)*k; const pts=x.points||[]; d.pts=pts.map((p,n)=>{ const o=d.pts[n]||p; return [o[0]+(p[0]-o[0])*k,o[1]+(p[1]-o[1])*k]; }); }
    const lt=d.trail[d.trail.length-1]; if(!lt||Math.hypot(lt[0]-d.x,lt[1]-d.y)>.006) d.trail.push([d.x,d.y,tm]); while(d.trail.length&&tm-d.trail[0][2]>1400) d.trail.shift();
    // the sound as light: where it is heard, how wide, how loud
    const lv=silent(x)?0:Math.min(1,dbToPos(x.fader)*1.25)*(x.tr_gain??1)*(x.xf_gain??1), be=ms&&ms[i]!=null?Math.max(0,Math.min(1,(ms[i]+42)/36)):.55, a=lv*(.35+.65*be), ev=x.ev||0; if(!glow||a<.01) return;
    const hs=haze.width/W, blob=(px,py,r,al)=>{ const [a0,b0]=P(px,py), X=a0*hs, Y=b0*hs, R=r*box.s*hs, g=hx.createRadialGradient(X,Y,0,X,Y,R); g.addColorStop(0,rgba(col(i),al)); g.addColorStop(.45,rgba(col(i),al*.38)); g.addColorStop(1,rgba(col(i),0)); hx.fillStyle=g; hx.fillRect(X-R,Y-R,2*R,2*R); };
    d.pts.forEach(p=>blob(p[0],p[1],.42+.5*(x.eff_spread||0),a*.62*(1-ev))); if(ev>.01) (S.speakers||[]).forEach(sp=>blob(sp.x,sp.y,.6,a*.4*ev)); });
  cx.imageSmoothingEnabled=true; cx.imageSmoothingQuality="high"; if(glow){ cx.drawImage(haze,0,0,W,H); grain(cx,W,H); }
  // the room
  cx.lineWidth=D; cx.strokeStyle="rgba(255,255,255,.2)"; ring(0,0,1); cx.strokeStyle="rgba(255,255,255,.07)"; ring(0,0,.66); ring(0,0,.33);
  const L=S.listen||{x:0,y:0}, [lx,ly]=P(L.x,L.y); cx.strokeStyle="rgba(255,255,255,.4)"; cx.beginPath(); cx.moveTo(lx-6*D,ly); cx.lineTo(lx+6*D,ly); cx.moveTo(lx,ly-6*D); cx.lineTo(lx,ly+6*D); cx.stroke();
  (S.speakers||[]).forEach((sp,k)=>{ const [x,y]=P(sp.x,sp.y), v=live&&meters&&meters.spk&&meters.spk[k]!=null?db01(meters.spk[k]):0;
    cx.fillStyle="#0c0c0e"; disc(x,y,11*D); cx.fillStyle=`rgba(243,241,236,${.14+.8*v*v})`; disc(x,y,(5+4*v)*D); cx.strokeStyle="rgba(255,255,255,.35)"; cx.lineWidth=1.5*D; cx.beginPath(); cx.arc(x,y,11*D,0,7); cx.stroke(); });
  // the picked sound last, on top of the others
  S.sources.map((_,i)=>i).sort((a,b)=>(a===sel)-(b===sel)).forEach(i=>sound(S.sources[i],i,dots[i],tm,live));
  hands.forEach(h=>{ if(!h.on) return; const [x,y]=P(...h.to); cx.strokeStyle="rgba(255,255,255,.8)"; cx.lineWidth=1.5*D; cx.setLineDash([3*D,4*D]); cx.beginPath(); cx.arc(x,y,32*D,0,7); cx.stroke(); cx.setLineDash([]); }); }
function sound(x,i,d,tm,live){ const c=col(i), pickd=i===sel, [px,py]=P(d.x,d.y), quiet=silent(x), h=x.home, R=(pickd?20:16)*D*(narrow.matches?.85:1);
  if(x.way&&x.way.length>1&&x.shot){ cx.strokeStyle=rgba(c,.75); cx.lineWidth=2*D; cx.setLineDash([1*D,6*D]); cx.lineCap="round"; cx.beginPath(); x.way.forEach((p,k)=>{ const [a,b]=P(p[0],p[1]); k?cx.lineTo(a,b):cx.moveTo(a,b); }); if(x.shot.loop) cx.closePath(); cx.stroke(); cx.setLineDash([]); cx.lineCap="butt"; }
  // home, when the sound is not there: an empty ring and a thread to it
  if(h&&!h.everywhere&&!x.everywhere&&Math.hypot(h.x-d.x,h.y-d.y)>.05){ const [a,b]=P(h.x,h.y); cx.strokeStyle=rgba(c,pickd?.8:.4); cx.lineWidth=2*D; cx.beginPath(); cx.arc(a,b,R*.8,0,7); cx.stroke();
    if(pickd){ const l=Math.hypot(px-a,py-b); if(l>R*2){ cx.lineWidth=1*D; cx.beginPath(); cx.moveTo(a+(px-a)*R*.8/l,b+(py-b)*R*.8/l); cx.lineTo(px-(px-a)*R/l,py-(py-b)*R/l); cx.stroke(); } } }
  // where it has just been
  if(!quiet) comet(d.trail,c,R*.75,tm);
  if((x.ev||0)<.5&&d.pts.length===2&&pickd){ cx.strokeStyle=rgba(c,.6); cx.lineWidth=2*D; const [a,b]=P(...d.pts[0]), [e,g]=P(...d.pts[1]); cx.beginPath(); cx.moveTo(a,b); cx.lineTo(e,g); cx.stroke(); cx.fillStyle=c; disc(a,b,4*D); disc(e,g,4*D); }
  cx.globalAlpha=live?1:.5; if(quiet||(x.ev||0)>.5||!live){ cx.fillStyle="#17171a"; disc(px,py,R); cx.strokeStyle=c; cx.lineWidth=2.5*D; if(!live) cx.setLineDash([4*D,4*D]); cx.beginPath(); cx.arc(px,py,R-1*D,0,7); cx.stroke(); cx.setLineDash([]); cx.fillStyle=c; }
  else { cx.fillStyle=c; disc(px,py,R); cx.fillStyle="#0c0c0e"; }
  cx.font=`600 ${Math.round(R*.95)}px "Schibsted Grotesk Variable",sans-serif`; cx.textAlign="center"; cx.textBaseline="middle"; cx.fillText(i+1,px,py+1*D);
  if(pickd){ cx.strokeStyle="#fff"; cx.lineWidth=2.5*D; cx.beginPath(); cx.arc(px,py,R+4*D,0,7); cx.stroke(); }
  if(pickd||!narrow.matches){ cx.font=`600 ${13*D}px "Schibsted Grotesk Variable",sans-serif`; cx.fillStyle=pickd?"#fff":"rgba(255,255,255,.75)"; const over=py-R-26*D>0; cx.fillText(x.name,px,over?py-R-15*D:py+R+16*D); }
  cx.globalAlpha=1; }
function comet(T,c,w,tm){                                                            // where it has just been: one ribbon that thins out
  const l=[], r=[]; for(let k=0;k<T.length;k++){ const f=Math.max(0,1-(tm-T[k][2])/1400), a=T[Math.max(0,k-1)], b=T[Math.min(T.length-1,k+1)], dx=b[0]-a[0], dy=b[1]-a[1], d=Math.hypot(dx,dy); if(!d) continue;
    const [x,y]=P(T[k][0],T[k][1]), h=w*f*f, nx=dy/d*h, ny=dx/d*h; l.push([x+nx,y+ny]); r.push([x-nx,y-ny]); }
  if(l.length<2) return; cx.fillStyle=rgba(c,.6); cx.beginPath(); [...l,...r.reverse()].forEach((p,k)=>k?cx.lineTo(...p):cx.moveTo(...p)); cx.fill("nonzero"); }
const RG={}; function rgba(h,a){ const v=RG[h]||(RG[h]=[1,3,5].map(k=>parseInt(h.slice(k,k+2),16))); return `rgba(${v[0]},${v[1]},${v[2]},${a.toFixed(3)})`; }
function disc(x,y,r){ cx.beginPath(); cx.arc(x,y,r,0,7); cx.fill(); }
function ring(x,y,r){ const [a,b]=P(x,y); cx.beginPath(); cx.arc(a,b,r*box.s,0,7); cx.stroke(); }
let beatK="";
function beat(){ if(!S) return; const b=bar(sel), k=b==null?"none":String(Math.floor(b)); if(k===beatK) return; beatK=k; const o=$("one"); qa("i",o).forEach((n,j)=>n.classList.toggle("b",b!=null&&j===Math.floor(b)));
  set(o.lastElementChild,b==null?"Tap the 1":"The 1"); o.title=b==null?"Tap on the first beat of a bar: moves can then start on the 1 (Enter)":"The bar is known. Tap again on a first beat to correct it (Enter)"; }

// ---------------------------------------------------------------- a sound in the hand
// A press on a sound takes it; a press on empty floor takes the picked one from afar, so a finger
// needn't cover it. Either way the sound moves as much as the hand does: it never jumps to it.
const at=e=>{ const r=field.getBoundingClientRect(); return [((e.clientX-r.left)*D-box.x)/box.s,(box.y-(e.clientY-r.top)*D)/box.s]; };
function nearest(p,e){ let best=-1, bd=(e.pointerType==="mouse"?26:40)*D/box.s; dots.forEach((d,i)=>{ if(!S.sources[i]) return; const k=Math.hypot(d.x-p[0],d.y-p[1])-(i===sel?.01:0); if(k<bd){ bd=k; best=i; } }); return best; }
field.addEventListener("pointerdown",e=>{ if(!S||e.button) return; e.preventDefault(); const p=at(e); let i=nearest(p,e); if(i>=0) pick(i); else i=sel;
  if([...hands.values()].some(h=>h.i===i)) return;
  field.setPointerCapture(e.pointerId); hands.set(e.pointerId,{i,p0:p,on:false}); wake(); });
field.addEventListener("pointermove",e=>{ const h=hands.get(e.pointerId); if(!h) return; const p=at(e), x=S.sources[h.i]; if(!x) return;
  if(!h.on){ if(Math.hypot(p[0]-h.p0[0],p[1]-h.p0[1])*box.s<6*D) return;
    const why=!mixOk()&&!up?"Not connected":x.grab?"It is in a hand on another device":x.tr?"It is out of the room: tap In first":S.test?"A test sound is playing: stop it first":"";
    if(why){ toast(why); hands.delete(e.pointerId); return; }
    h.on=true; h.p0=p; h.from=[dots[h.i].x,dots[h.i].y]; h.to=h.from; field.classList.add("held"); send({type:"grab",source:h.i,x:h.from[0],y:h.from[1]}); }
  let X=h.from[0]+p[0]-h.p0[0], Y=h.from[1]+p[1]-h.p0[1]; const r=Math.hypot(X,Y); if(r>1){ X/=r; Y/=r; } h.to=[X,Y];
  queue("m"+h.i,{type:"move",source:h.i,x:+X.toFixed(4),y:+Y.toFixed(4)}); wake(); });
const drop=e=>{ const h=hands.get(e.pointerId); if(!h) return; hands.delete(e.pointerId); if(!hands.size) field.classList.remove("held");
  if(h.on){ q.delete("m"+h.i); send({type:"move",source:h.i,x:h.to[0],y:h.to[1]}); send({type:"let_go",source:h.i,how:e.type==="pointerup"?me.after:"home"}); } };
["pointerup","pointercancel","lostpointercapture"].forEach(k=>field.addEventListener(k,drop));

// ---------------------------------------------------------------- wiring
$("hold").onclick=()=>hold(sel); $("home").onclick=()=>home(sel); $("mkhome").onclick=()=>{ send({type:"home_set",source:sel}); toast("This is its home now"); };
$("holdall").onclick=()=>send({type:"hold",source:null}); $("homeall").onclick=homeAll; $("mm").onclick=muteAll;
// a computer has everything in the bar, in a narrow window too; on a touch screen Hold all and All home are on the right
function arrange(){ const t=touch.matches, d=$("dock"), b=$("mbox"); master(false); $("app").classList.toggle("touch",t); $("mopen").hidden=!t; $("mm").classList.toggle("sq",!t);
  d.append(...(t?["tempo","one","mopen","holdall","homeall"]:["holdall","homeall","tempo","one","mopen","mast","mm"]).map($)); if(t) b.prepend($("mast"),$("mm")); if(S) dock(); }
touch.addEventListener("change",arrange); arrange();
$("mopen").onclick=()=>master($("mbox").hidden); $("mclose").onclick=()=>master(false);
["pointerdown","keydown"].forEach(k=>$("mbox").addEventListener(k,()=>master(true)));
addEventListener("pointerdown",e=>{ if(!e.target.closest("#mbox,#mopen")) master(false); },true);
addEventListener("keydown",e=>{ if(e.key==="Escape") master(false); });
 $("lock").onclick=lock;
$("tempo").onclick=tempoTap; $("one").onpointerdown=()=>send({type:"one"}); $("one").onkeydown=e=>{ if(e.key===" "||e.key==="Enter"){ e.preventDefault(); e.stopPropagation(); send({type:"one"}); } };
$("start").onclick=()=>{ me.bar=!me.bar; keep(); panel(); }; $("ownloop").onclick=()=>{ me.loop=!me.loop; keep(); panel(); }; $("ownedit").onclick=()=>{ editing=!editing; panel(); };
qa("#len button").forEach(b=>b.onclick=()=>{ const k=musical()?"beats":"secs", l=musical()?BEATS:SECS, n=l.indexOf(me[k]); me[k]=l[Math.max(0,Math.min(l.length-1,(n<0?3:n)+ +b.dataset.d))]; keep(); panel(); });
function afterP(){ qa("#after button").forEach(b=>{ const on=b.dataset.a===me.after; b.classList.toggle("on",on); b.setAttribute("aria-checked",on); }); }
qa("#after button").forEach(b=>b.onclick=()=>{ me.after=b.dataset.a; keep(); afterP(); }); afterP();
function glowP(){ glow=layers().glow!==false; const b=$("glow"); b.setAttribute("aria-pressed",glow); b.title=glow?"Turn the glow behind the sounds off":"Turn the glow behind the sounds on"; wake(); }
$("glow").onclick=()=>{ try{ localStorage.setItem("em-layers",JSON.stringify({...layers(),glow:!glow})); }catch(e){} glowP(); }; glowP();
addEventListener("storage",e=>{ if(e.key==="em-layers") glowP(); });
const lbl=(id,t)=>{ $(id).innerHTML=two(`<span>${t}</span><span class="v"></span>`); $(id).setAttribute("aria-label",t); };
lbl("sSize","Size"); lbl("sWidth","Width"); lbl("sLevel","Level"); lbl("mast","Master");
slide($("sSize"),{get:()=>(me.size-.2)/.8,set:p=>{ me.size=Math.round((.2+.8*p)*100)/100; keep(); paintSize(); const x=S&&S.sources[sel]; if(x&&x.shot&&!["letgo","trace","bloom"].includes(x.shot.kind)) queue("size",{type:"shot_size",source:sel,value:me.size}); }});
slide($("sWidth"),{get:()=>S.sources[sel].width,set:p=>{ param(sel,"width",Math.round(p*100)/100); paintWidth(); }});
slide($("sLevel"),{get:()=>dbToPos(S.sources[sel].fader),set:p=>{ param(sel,"fader",Math.round(posToDb(p)*2)/2); level(sel); }});
slide($("mast"),{get:()=>dbToPos(S.master),set:p=>{ S.master=Math.round(posToDb(p)*2)/2; queue("master",{type:"master",value:S.master}); paintMaster(); }});
addEventListener("keydown",e=>{ if(!S||e.metaKey||e.ctrlKey||e.altKey||e.repeat||e.target.matches("input")) return; const k=e.key.toLowerCase();
  if(k>="1"&&k<="8") return pick(+k-1);
  const z="zxcvbn".indexOf(k), mv=MOVES.find(m=>m[2].toLowerCase()===k);
  if(k===" "){ e.preventDefault(); if(document.activeElement&&document.activeElement.blur) document.activeElement.blur(); return e.shiftKey?send({type:"hold",source:null}):hold(sel); }
  if(e.key==="Enter"&&!e.target.closest("button,a,[role=slider]")) return send({type:"one"});
  if(mv) move(sel,mv[0]); else if(k==="f"&&S.sources[sel].kind==="fx") move(sel,"throw"); else if(k==="a") inOut(sel); else if(k==="r") e.shiftKey?homeAll():home(sel);
  else if(k==="t") tempoTap(); else if(k==="g"&&S.last_gesture) own(sel,-1); else if(k==="l"){ const l=["home","stay","loop"]; me.after=l[(l.indexOf(me.after)+1)%3]; keep(); afterP(); }
  else if(z>=0&&(S.gestures||[])[z]) own(sel,z); });
addEventListener("visibilitychange",()=>{ if(!document.hidden) wake(); });
if(navigator.wakeLock){ const wl=()=>{ if(!document.hidden) navigator.wakeLock.request("screen").catch(()=>{}); }; wl(); document.addEventListener("visibilitychange",wl); }   // the screen stays on during a set
connect();
})();
