"use strict";
// ======================= the Cards theme =======================
// A user interface of its own around the same map, state and Setup as the other themes (index.html).
//   One card per sound. The card is the fader: slide it sideways, the colour is the level.
//   Tap a card and it opens with everything about that sound: stop, home, motion, Moments, width.
//   The room (the map) fills the rest, and what concerns every sound sits in one bar under it.
//   Setup, Scenes and the full details open in the cards' place ("the sheet"), with one way back.
// It uses the page's own functions (queue, send, sel, S …); /js/cards.css has the looks.
const Cards=(()=>{
  const $=id=>document.getElementById(id), esc=wesc, el=(tag,cls,html="")=>{ const n=document.createElement(tag); if(cls) n.className=cls; n.innerHTML=html; return n; };
  const set=(n,t)=>{ if(n.textContent!==t) n.textContent=t; }, setH=(n,h)=>{ if(n.dataset.h!==h){ n.dataset.h=h; n.innerHTML=h; } };
  const narrowMQ=matchMedia("(max-width:699px) and (min-height:501px), (max-width:559px)"),
    foldMQ=matchMedia("(max-width:699px),(max-height:500px)");       // little height: every card may be closed

  // ---- the parts, built once and shown by the theme's CSS only
  const col0=el("section","","");  col0.id="cstack"; col0.setAttribute("aria-label","Sounds");
  const top=el("div","ctop",`<b class="cwm">entropymix</b><span class="links" role="status" aria-live="polite"><i data-l="srv">${ic("monitor-smartphone")}</i><i data-l="mix">${ic("sliders-vertical")}</i><b class="demo" hidden>Demo</b><span class="lt"></span></span>
    <button class="cpill" data-go="play" title="Play: take the sounds in your hand">Play</button><button class="cpill" data-go="scenes">Scenes</button><button class="cpill" data-go="setup">Setup</button>`);
  const head=el("div","chead",`<button class="cpill" id="cback">${ic("arrow-left")}<span>Back</span></button><b></b>`);
  const warn=el("div","cwarnl"); warn.hidden=true;
  const list=el("div","clist2");
  const dock=el("section"); dock.id="cdock"; dock.setAttribute("aria-label","All sounds");
  dock.innerHTML=`<div class="cxf" hidden><span class="cxs" data-s="a"></span><div class="cxt"><i></i></div><span class="cxs" data-s="b"></span></div>
    <button class="cbig" id="choldall" title="Stop every motion where it is (Shift + Space)">${ic("g-hold")}<span>Hold all</span></button>
    <button class="cbig" id="chomeall" title="Every sound glides back home. Tap twice. Levels stay as they are (Shift + R twice)">${ic("g-home")}<span>All home</span></button>
    <button class="ctempo" id="ctempo" title="Tap the tempo (T)"><b></b><small></small></button>
    <div class="cmaster" id="cmaster"></div>
    <button class="cround" id="cmmute" aria-label="Mute everything" title="Mute everything: tap twice to mute, once to bring back">${ic("volume-2")}</button>`;
  col0.append(top,list); document.querySelector("main").prepend(head,warn,col0,dock);

  // ---- a bar you slide: relative (a touch never makes it jump), the text is drawn twice so it reads on both sides of the edge
  // o: {label, get() → 0..1, set(p), text() , snap}
  function slide(host,o){
    host.tabIndex=0; host.setAttribute("role","slider"); host.setAttribute("aria-valuemin","0"); host.setAttribute("aria-valuemax","100");
    let x0=0,y0=0,p0=0,w=1,on=null,moved=false;
    host.addEventListener("pointerdown",e=>{ if(e.button||e.target.closest("button")) return; on=e.pointerId; moved=false; x0=e.clientX; y0=e.clientY; p0=o.get(); w=host.getBoundingClientRect().width; });
    host.addEventListener("pointermove",e=>{ if(on!==e.pointerId) return;
      if(!moved){ if(Math.abs(e.clientX-x0)<5) return; if(Math.abs(e.clientY-y0)>Math.abs(e.clientX-x0)){ on=null; return; }
        moved=true; x0=e.clientX; p0=o.get(); host.setPointerCapture(on); busy.add(host); host.classList.add("sliding"); }
      o.set(Math.max(0,Math.min(1,p0+(e.clientX-x0)/w*(e.shiftKey?0.25:1)))); });
    const end=e=>{ if(on!==e.pointerId) return; on=null; busy.delete(host); host.classList.remove("sliding"); host.swallow=moved; setTimeout(()=>host.swallow=false,0); };
    ["pointerup","pointercancel","lostpointercapture"].forEach(k=>host.addEventListener(k,end));
    host.addEventListener("keydown",e=>{ if(e.target!==host) return; if(o.key&&o.key(e)){ e.preventDefault(); return; }
      const st=e.shiftKey?0.1:0.02, p=o.get(), n={ArrowRight:p+st,ArrowUp:p+st,ArrowLeft:p-st,ArrowDown:p-st,Home:0,End:1}[e.key];
      if(n===undefined) return; e.preventDefault(); o.set(Math.max(0,Math.min(1,n))); }); }
  const dbKey=(get,put)=>e=>{ const db=get(), st=e.shiftKey?3:0.5, n={ArrowRight:db+st,ArrowUp:db+st,ArrowLeft:db-st,ArrowDown:db-st,PageUp:db+6,PageDown:db-6,Home:-90,End:0}[e.key];
    if(n===undefined) return false; put(n<=-60&&n<db?-90:Math.max(-90,Math.min(10,Math.round(n*2)/2))); return true; };
  const paint2=(host,p,txt)=>{ host.style.setProperty("--p",(p*100).toFixed(2)+"%"); host.setAttribute("aria-valuenow",Math.round(p*100)); if(txt!=null) host.setAttribute("aria-valuetext",txt); };
  const two=(html)=>`<span class="lay off">${html}</span><span class="lay on" aria-hidden="true">${html}</span>`;

  // ---- what a sound is doing, in words
  const DIR=["Front","Front right","Right","Back right","Back","Back left","Left","Front left"];
  function where(x,y){ if(Math.hypot(x,y)<0.12) return "Centre"; const m=Math.hypot(x,y)*mpu();
    return `${DIR[((Math.round(Math.atan2(x,y)*4/Math.PI)%8)+8)%8]} ${m<10?m.toFixed(1):Math.round(m)} m`; }
  const running=s=>!!s.shot||trLive(s)||(s.motion&&s.motion!=="off"&&!s.everywhere);
  const out=s=>!!s.tr&&!trLive(s)&&!s.tr.fader&&(s.tr_gain??1)<0.98;
  const away=s=>{ const h=s.home; return !!h&&(running(s)||!!s.everywhere!==!!h.everywhere||Math.hypot(s.x-h.x,s.y-h.y)>0.03); };
  const homeTxt=h=>!h?"":h.everywhere?"Everywhere":where(h.x,h.y).replace(/ [\d.]+ m$/,"");
  const silent=s=>s.mute||s.fader<=-80||(s.xf_gain??1)<0.02||(s.tr_gain??1)<0.02;
  function status(s){
    if(s.mute) return "Muted";
    if(s.grab) return "In a hand";
    if(s.shot&&s.shot.kind==="letgo") return "Gliding home";
    if(s.shot&&s.shot.loop) return "Own move, round and round";
    if(s.shot){ const n=Math.ceil(s.shot.beats*(1-s.shot.u)); return `${momentName(s.shot.kind)}, back in ${n} beat${n===1?"":"s"}`; }
    if(s.tr&&s.tr.fader) return "In / Out on the fader";
    if(trLive(s)) return `${s.tr.dir>=0?"Coming in":"Going out"} ${Math.round((s.tr.dir>=0?s.tr.u:1-s.tr.u)*100)} %`;
    if(out(s)) return (s.tr_gain??1)<0.02?"Out, silent":"Held on the way out";
    if((s.xf_gain??1)<0.02) return "Closed by the crossfader";
    if(s.fader<=-80) return "Level is down";
    if(s.everywhere) return "Everywhere";
    const at=where(s.eff[0],s.eff[1]);
    if(running(s)) return `${(MOTIONS.find(m=>m[0]===s.motion)||[,s.motion])[1]}${s.motion==="orbit"?" "+turnArrow(s.motion_dir||1):""}${s.sync?`, ${s.sync} beats a lap`:""}`;
    return at; }

  // ---- the cards
  let sig="", openI=-1, folded=null;                                  // folded: on a phone every card may be closed
  const cards=[];
  const VUP=["diag","dots","bars","fade"];                           // the level meter's pattern: tells the cards apart without colour too
  function build(){
    list.innerHTML=""; cards.length=0;
    S.sources.forEach((s,i)=>{ const isFx=s.kind==="fx", stereo=s.channels.length===2, c=el("article","cc"); c.dataset.i=i;
      const face=`<span class="cn">${i+1}</span><span class="cname">${esc(s.name)}</span><span class="cst"></span><span class="cdb"></span>`;
      c.innerHTML=`<div class="chd">${two(face)}<i class="cvu ${VUP[i%4]}"></i><i class="czero" aria-hidden="true"></i></div>
        <div class="cq"><button class="cround chold" aria-label="Hold ${esc(s.name)}" title="Hold: stop it where it is">${ic("g-hold")}</button><button class="cround cmute" aria-label="Mute ${esc(s.name)}" title="Mute">${ic("volume-2")}</button></div>
        <div class="cbw"><div class="cbody">
          <div class="cact"><button class="cb1 bhold">${ic("g-hold")}<span>Hold</span></button><button class="cb1 bhome">${ic("g-home")}<span>Home</span><small></small></button>
            ${isFx?"":`<button class="cb1 bcue" title="Cue: listen in the headphones">${ic("headphones")}<span>Cue</span></button>`}<button class="cb1 bev" title="Everywhere: from all speakers at once">${ic("g-everywhere")}<span>Everywhere</span></button></div>
          <h3>Keep moving</h3>
          <div class="cmo" role="group" aria-label="Keep moving">${MOTIONS.filter(m=>m[0]!=="off").map(([k,t,g])=>`<button data-m="${k}"><i>${ic(g)}</i><span>${t}</span></button>`).join("")}</div>
          <div class="cspd"><div class="csl2" data-k="speed">${two('<span class="sl"></span><span class="sv"></span>')}</div><button class="cb1 bdir" title="Turn round" aria-label="Turn round">${ic("refresh-cw")}</button><button class="cb1 bsync" title="Beat: laps follow the tempo. Free: any speed">Beat</button></div>
          <h3>Do once</h3>
          <div class="cfav"></div>
          <h3>Size</h3>
          <div class="csz2">${stereo?`<div class="csl2" data-k="width">${two('<span class="sl"></span><span class="sv"></span>')}</div>`:""}<div class="csl2" data-k="spread">${two('<span class="sl"></span><span class="sv"></span>')}</div></div>
          <button class="cmore">${isFx?"Effect and all settings":"EQ, sends and all settings"}${ic("chevron-right")}</button>
        </div></div>`;
      list.appendChild(c);
      const hd=c.querySelector(".chd");
      const put=db=>{ S.sources[i].fader=db; queue(i,"fader",db); level(i); };
      hd.setAttribute("aria-label",`${s.name} level`);
      slide(hd,{get:()=>dbToPos(S.sources[i].fader), set:p=>put(Math.round(posToDb(p)*2)/2), key:dbKey(()=>S.sources[i].fader,put)});
      hd.addEventListener("click",()=>{ if(hd.swallow) return; pick(i,true); });
      hd.addEventListener("keydown",e=>{ if(e.key==="Enter"&&e.target===hd) pick(i,true); });
      const on=(q,fn)=>{ const b=c.querySelector(q); if(b) b.onclick=()=>fn(S.sources[i]); };
      on(".chold",()=>send({type:"hold",source:i})); on(".bhold",()=>send({type:"hold",source:i})); on(".bhome",()=>send({type:"return",source:i}));
      on(".cmute",x=>queue(i,"mute",!x.mute)); on(".bcue",x=>queue(i,"cue",!x.cue)); on(".bev",x=>queue(i,"everywhere",!x.everywhere));
      on(".bdir",x=>queue(i,"motion_dir",-(x.motion_dir||1)));
      on(".bsync",x=>{ const bpm=srcBpm(i)[0];                        // no jump in speed: the nearest beats a lap, and back
        if(x.sync){ queue(i,"motion_speed",+Math.min(RATE_MAX,bpm/60/x.sync).toFixed(5)); queue(i,"sync",0); }
        else { const beats=(x.motion_speed>0.0005?1/x.motion_speed:16*60/bpm)*bpm/60; queue(i,"sync",SYNC_STEPS.reduce((a,b)=>Math.abs(Math.log(b/beats))<Math.abs(Math.log(a/beats))?b:a)); } });
      on(".cmore",()=>{ sel=i; chanOpen=true; builtFor=null; go("source"); });
      c.querySelectorAll(".cmo button").forEach(b=>b.onclick=()=>{ const x=S.sources[i], m=b.dataset.m;
        if(m==="path"&&(x.motion==="path"||(x.path||[]).length<2)){ if(x.motion==="path") send({type:"hold",source:i}); drawPath=!drawPath; pickEntry=false; if(drawPath&&x.everywhere) queue(i,"everywhere",false); render(); return; }
        drawPath=false; if(x.motion===m&&!x.everywhere){ send({type:"hold",source:i}); return; }       // the lit one again: stops
        if(x.everywhere) queue(i,"everywhere",false); queue(i,"motion",m); });
      c.querySelectorAll(".csl2").forEach(b=>{ const k=b.dataset.k, x=()=>S.sources[i]; b.setAttribute("aria-label",{speed:"Speed",width:"Width",spread:"Blur"}[k]);
        slide(b,{get:()=>barPos(x(),k), set:p=>{ const y=x();
          if(k==="speed"){ if(y.sync){ const n=SYNC_STEPS[Math.round(p*(SYNC_STEPS.length-1))]; if(n!==y.sync){ y.sync=n; queue(i,"sync",n); } } else { y.motion_speed=RATE_MAX*Math.pow(p,RATE_CURVE); queue(i,"motion_speed",y.motion_speed); } }
          else { y[k]=+p.toFixed(3); if(k==="width"&&y.spread_lr===false) queue(i,"spread_lr",true); queue(i,k,y[k]); }
          bars(cards[i],y,i); }}); });
      cards.push(c); }); }
  const barPos=(x,k)=>k!=="speed"?x[k]:x.sync?Math.max(0,SYNC_STEPS.indexOf(x.sync))/(SYNC_STEPS.length-1):Math.pow(Math.min(1,x.motion_speed/RATE_MAX),1/RATE_CURVE);
  function bars(c,x,i){ c.querySelectorAll(".csl2").forEach(b=>{ const k=b.dataset.k, p=barPos(x,k);
      const t=k==="speed"?(x.sync?`${x.sync} beats a lap`:x.motion_speed<0.0005?"Stopped":lapTxt(1/x.motion_speed)+" a lap"):Math.round(p*100)+" %";
      b.querySelectorAll(".sl").forEach(n=>set(n,{speed:"Speed",width:"Width",spread:"Blur"}[k])); b.querySelectorAll(".sv").forEach(n=>set(n,t)); paint2(b,p,t); }); }
  function level(i){ const s=S.sources[i], c=cards[i]; if(!c) return; const hd=c.querySelector(".chd"), t=s.mute?"Off":fmtDb(s.fader);
    paint2(hd,dbToPos(s.fader),s.mute?"muted":t+" dB"); c.querySelectorAll(".cdb").forEach(n=>set(n,t)); }
  function pick(i,tap){ if(!S.sources[i]) return; const was=sel===i&&openI===i; sel=i; drawPath=false;
    folded=foldMQ.matches&&tap&&was;                                // on a phone the open card closes with a tap; beside the map one is always open
    render(); }
  function favs(c,i){ const x=S.sources[i], box=c.querySelector(".cfav"), fs=(S.favs||[]).map((f,n)=>[f,n]).filter(([f])=>f.kind!=="throw"||x.kind==="fx");
    const sg=JSON.stringify(fs); if(box.dataset.sig!==sg){ box.dataset.sig=sg;
      box.innerHTML=fs.map(([f,n])=>`<button class="cb1" data-n="${n}">${ic("g-"+f.kind)}<span>${esc(momentName(f.kind))}</span><small>${f.beats} beats</small></button>`).join("")+
        `<button class="cb1 bio">${ic("g-out")}<span>Out</span><small></small></button><button class="cb1 bnew" title="Build a new move and save it here" aria-label="New move">${ic("plus")}</button>`;
      box.querySelectorAll("[data-n]").forEach(b=>b.onclick=()=>{ const f=S.favs[+b.dataset.n], y=S.sources[i]; if(y.shot&&y.shot.kind===f.kind){ send({type:"hold",source:i}); return; }
        if(!arcWhy(y,f.kind)) send({type:"shot",source:i,kind:f.kind,beats:f.beats,size:f.size}); });
      box.querySelector(".bio").onclick=()=>{ const y=S.sources[i]; if(y.shot||trLive(y)){ send({type:"hold",source:i}); return; }
        const dir=out(y)?"in":"out"; send({type:"transition",source:i,dir,style:dir==="out"?CA.outS:CA.inS,beats:CA.beats,reach:1,floor:-90}); };
      box.querySelector(".bnew").onclick=()=>{ sel=i; go("presets"); }; }
    box.querySelectorAll("[data-n]").forEach(b=>{ const f=(S.favs||[])[+b.dataset.n]; if(!f) return; const on=!!x.shot&&x.shot.kind===f.kind, why=on?"":arcWhy(x,f.kind);
      b.classList.toggle("on",on); b.disabled=!!why; b.title=why||(on?"Running, comes back by itself. Tap to hold it here":`${f.beats} beats, then it comes back by itself`); });
    const io=box.querySelector(".bio"), live=trLive(x), inn=live?x.tr.dir>=0:out(x); io.classList.toggle("on",live); io.disabled=!!x.shot||!!(x.tr&&x.tr.fader);
    set(io.querySelector("span"),inn?"In":"Out"); set(io.querySelector("small"),live?"stop":CA.beats+" beats"); io.querySelector("use").setAttribute("href",inn?"#g-in":"#g-out");
    io.title=live?"Stop it on the way":inn?"Bring it back in":"Take it out of the room, slowly to silence"; }

  // ---- render
  // positions and progress come many times a second: only words and progress change here. When something starts,
  // stops or leaves home, the buttons change too, and the whole view is rendered once.
  let actSig=""; const act=()=>S.sources.map(s=>+running(s)+2*out(s)+4*away(s)+8*trLive(s)).join();
  function live(){ if(!S||!cards.length||cards.length!==S.sources.length) return; if(act()!==actSig) scheduleRender();
    S.sources.forEach((s,i)=>{ const c=cards[i], t=status(s); c.querySelectorAll(".cst").forEach(n=>set(n,t)); c.classList.toggle("quiet",silent(s));
      c.style.setProperty("--run",(s.shot||trLive(s)||(s.sync&&s.motion!=="off")?runP(s):0).toFixed(3)); }); }
  function render_(){ if(!S) return; sheet();
    const sg=S.sources.map(x=>x.kind+x.name+x.channels).join("|"); if(sg!==sig){ sig=sg; build(); }
    if(folded===null) folded=foldMQ.matches;                       // a phone starts with every card closed: all the sounds in one view
    { const was=openI; openI=folded&&foldMQ.matches?-1:sel; if(openI>=0&&openI!==was) setTimeout(()=>cards[openI]?.scrollIntoView({block:"nearest",behavior:"smooth"}),230); }   // once it has opened
    S.sources.forEach((s,i)=>{ const c=cards[i], run=running(s), open=i===openI; c.style.setProperty("--c",col(i));
      c.classList.toggle("open",open); c.classList.toggle("sel",i===sel); c.classList.toggle("muted",!!s.mute); c.classList.toggle("run",!!run); c.querySelector(".chd").setAttribute("aria-expanded",open);
      c.querySelector(".cbw").inert=!open;
      if(!busy.has(c.querySelector(".chd"))) level(i);
      const m=c.querySelector(".cmute"); m.classList.toggle("on",!!s.mute); m.setAttribute("aria-pressed",!!s.mute); m.querySelector("use").setAttribute("href",s.mute?"#i-volume-x":"#i-volume-2");
      if(!open) return;
      c.querySelector(".bhold").disabled=!run; c.querySelector(".bhold").classList.toggle("live",!!run);
      { const h=c.querySelector(".bhome"), aw=away(s); h.disabled=!aw; set(h.querySelector("small"),homeTxt(s.home)); h.title=s.home?`Glide back: ${homeTxt(s.home)}. Level, mute and EQ stay as they are`:"No home yet: move the sound first"; }
      c.querySelector(".bcue")?.classList.toggle("on",!!s.cue); c.querySelector(".bev").classList.toggle("on",!!s.everywhere);
      c.querySelectorAll(".cmo button").forEach(b=>{ const on=b.dataset.m==="path"&&drawPath||s.motion===b.dataset.m&&!s.everywhere; b.classList.toggle("on",on); b.setAttribute("aria-pressed",on);
        if(b.dataset.m==="path") set(b.querySelector("span"),drawPath?"Draw it":"Path"); });
      const mv=s.motion&&s.motion!=="off"&&!s.everywhere, sp=c.querySelector(".cspd"); sp.classList.toggle("shown",!!mv); sp.inert=!mv;
      c.querySelector(".bdir").hidden=s.motion!=="orbit"; c.querySelector(".bsync").classList.toggle("on",!!s.sync); set(c.querySelector(".bsync"),s.sync?"Beat":"Free");
      if(![...busy].some(b=>c.contains(b)&&b.classList.contains("csl2"))) bars(c,s,i);
      favs(c,i); });
    actSig=act(); live(); renderDock(); renderWarn(); }
  function renderWarn(){ const t=S&&!S.connected&&linkState().srv==="ok"?"No mixer: nothing here reaches the sound yet":linkLine(); warn.hidden=!t; setH(warn,t?ic("triangle-alert")+`<span>${esc(t)}</span>`:""); }
  setInterval(()=>{ if(cardsSkin()) renderWarn(); },1000);

  // ---- the bar for every sound at once
  const mast=$("cmaster"); mast.innerHTML=two('<span class="sl">Master</span><span class="sv"></span>')+'<i class="cvu fade"></i>'; mast.setAttribute("aria-label","Master level");
  const putM=db=>{ S.master=db; send({type:"master",value:db}); masterP(); };
  function masterP(){ const t=S.master_mute?"Muted":fmtDb(S.master); paint2(mast,dbToPos(S.master),t); mast.querySelectorAll(".sv").forEach(n=>set(n,t)); }
  slide(mast,{get:()=>dbToPos(S.master),set:p=>putM(Math.round(posToDb(p)*2)/2),key:dbKey(()=>S.master,putM)});
  const xf=dock.querySelector(".cxf"), xft=xf.querySelector(".cxt"); xft.setAttribute("aria-label","Crossfader");
  slide(xft,{get:()=>S.xfade,set:f=>{ if(Math.abs(f-0.5)<0.015) f=0.5; S.xfade=f; paint2(xft,f); pending.set("xfade",{type:"xfade",value:f}); }});
  // a big action asks for a second tap within two seconds
  function armed(b,word,act){ const sp=b.querySelector("span"), old=sp&&sp.textContent; let t=0;
    const off=()=>{ clearTimeout(t); t=0; b.classList.remove("armed"); if(sp) sp.textContent=old; };
    return ()=>{ if(t){ off(); act(); return; } b.classList.add("armed"); if(sp) sp.textContent=word; t=setTimeout(off,2000); }; }
  const homeAll=armed($("chomeall"),"Again: home",()=>send({type:"return",source:null})); $("chomeall").onclick=homeAll;
  $("choldall").onclick=()=>send({type:"hold",source:null});
  const muteAll=armed($("cmmute"),"",()=>send({type:"master_mute",value:true})); $("cmmute").onclick=()=>S.master_mute?send({type:"master_mute",value:false}):muteAll();
  const tap=()=>{ send({type:"tap"}); $("ctempo").animate([{transform:"scale(.94)"},{transform:"none"}],{duration:160}); };
  $("ctempo").onclick=()=>{ if(S.tempo_src!=="mixxx") tap(); };
  function renderDock(){ if(!busy.has(mast)) masterP(); mast.classList.toggle("muted",!!S.master_mute);
    const mm=$("cmmute"); mm.classList.toggle("on",!!S.master_mute); mm.querySelector("use").setAttribute("href",S.master_mute?"#i-volume-x":"#i-volume-2"); mm.setAttribute("aria-label",S.master_mute?"Bring the sound back":"Mute everything");
    const any=S.sources.some(running); $("choldall").disabled=!any; $("choldall").classList.toggle("live",any); $("chomeall").disabled=!S.sources.some(away);
    const mx=S.tempo_src==="mixxx", tb=$("ctempo"); set(tb.querySelector("b"),String(Math.round(S.bpm||120))); set(tb.querySelector("small"),mx?(S.tempo_from==="loops"?"BPM, files":"BPM, Mixxx"):"Tap tempo"); tb.classList.toggle("auto",mx);
    const side=k=>S.sources.map((s,i)=>s.xf===k?`<i style="background:${col(i)}"></i>`:"").join(""), used=S.sources.some(s=>s.xf!=="thru");   // the crossfader shows only when something is on it
    xf.hidden=!used; dock.classList.toggle("hasxf",used); if(used){ setH(xf.querySelector('[data-s="a"]'),"A"+side("a")); setH(xf.querySelector('[data-s="b"]'),side("b")+"B"); if(!busy.has(xft)) paint2(xft,S.xfade); } }

  // ---- the sheet: Setup, Scenes, the full settings and the move builder open in the cards' place
  const TITLES={setup:"Setup",scenes:"Scenes",presets:"New move",map:"Room"}; let more=false, shown="";
  function which(){ if(isCompact()) return {speakers:"setup",scenes:"scenes",presets:"presets",source:more?"source":"",map:editMode?"map":""}[view]||"";
    return editMode?"setup":deskView==="scenes"||deskView==="presets"?deskView:more?"source":""; }
  function sheet(){ const w=which(); if((document.body.dataset.sheet||"")!==w){ if(w) document.body.dataset.sheet=w; else delete document.body.dataset.sheet; requestAnimationFrame(size); }
    if(shown!==w){ shown=w; ["panel","scenesView","presetsView"].forEach(k=>$(k).scrollTop=0); }
    set(head.querySelector("b"),w==="source"?S.sources[sel].name:w==="presets"?"New move for "+S.sources[sel].name:TITLES[w]||""); set(head.querySelector("span"),w==="setup"?"Done":"Back"); }
  function go(w){ more=w==="source"; drawPath=false;
    if(isCompact()) setView({setup:"speakers",scenes:"scenes",presets:"presets",source:"source"}[w]||"mix"); else setDeskView({setup:"setup",scenes:"scenes",presets:"presets"}[w]||"source"); }
  top.querySelectorAll("[data-go]").forEach(b=>b.onclick=()=>{ if(b.dataset.go==="play") location.href="/play"; else go(b.dataset.go); });
  $("cback").onclick=()=>go(which()==="map"?"setup":"");

  // ---- the map: soft clouds of colour instead of lines. Where a cloud is, the sound is; its size is the blur, its light the level
  function box(){ const d=cdpr(), W=cv.width, H=cv.height||W, fs=document.body.classList.contains("mapfs"), t=(fs?24:narrowMQ.matches?14:34)*d, b=(fs?24:narrowMQ.matches||editMode?14:dock.offsetHeight+34)*d, sd=(narrowMQ.matches?30:56)*d;
    return {W,H,s:Math.max(20,Math.min(W-2*sd,H-t-b-(narrowMQ.matches?26:44)*d)/2),cx:W/2,cy:t+(H-t-b)/2}; }
  let grain=null;
  function noise(){ const n=document.createElement("canvas"); n.width=n.height=160; const g=n.getContext("2d"), im=g.createImageData(160,160);
    for(let k=0;k<im.data.length;k+=4){ const v=Math.random()*255; im.data[k]=im.data[k+1]=im.data[k+2]=v; im.data[k+3]=9; } g.putImageData(im,0,0); return ctx.createPattern(n,"repeat"); }
  function ground(d,cx0,cy0,R){ const W=cv.width,H=cv.height;
    ctx.save();
    ctx.fillStyle="#1a1a1e"; ctx.beginPath(); ctx.arc(cx0,cy0,R,0,7); ctx.fill(); ctx.globalCompositeOperation="lighter";
    const m=metersLive()&&meters.src;
    if(LY.glow) S.sources.forEach((s,i)=>{ if(silent(s)) return; const c=col(i), lv=dbToPos(s.fader)*(s.xf_gain??1)*(s.tr_gain??1), beat=m&&m[i]!=null?Math.max(0,Math.min(1,(m[i]+42)/36)):0.6, ev=s.ev||0;
      const cloud=(x,y,r,a)=>{ const g=ctx.createRadialGradient(x,y,0,x,y,r); g.addColorStop(0,hexA(c,a)); g.addColorStop(0.35,hexA(c,a*0.5)); g.addColorStop(0.7,hexA(c,a*0.14)); g.addColorStop(1,hexA(c,0)); ctx.fillStyle=g; ctx.fillRect(x-r,y-r,2*r,2*r); };
      const a=(0.25+0.75*lv)*(0.6+0.4*beat);
      if(ev<0.99){ let pts=s.points, dx=0,dy=0; if(local[i]&&s.motion==="off"){ dx=local[i].x-s.eff[0]; dy=local[i].y-s.eff[1]; }
        pts.forEach(p=>{ const [x,y]=toPx(p[0]+dx,p[1]+dy); cloud(x,y,R*(0.5+0.5*effSpread(s)),a*(1-ev)/(pts.length>1?1.25:1)); }); }
      if(ev>0.01) cloud(cx0,cy0,R*1.25,a*ev*0.7); });
    ctx.globalCompositeOperation="source-over"; ctx.fillStyle=grain||(grain=noise()); ctx.fillRect(0,0,W,H);
    // distance rings, every 5 m (10 in a big room)
    const st=mpu()>22?10:5; ctx.lineWidth=d; ctx.textAlign="left"; ctx.font=`500 ${11*d}px ${uiFont()}`;
    for(let k=st;k<mpu()-0.5;k+=st){ const r=R*k/mpu(); ctx.strokeStyle="rgba(255,255,255,.09)"; ctx.beginPath(); ctx.arc(cx0,cy0,r,0,7); ctx.stroke(); }
    ctx.strokeStyle="rgba(255,255,255,.22)"; ctx.beginPath(); ctx.arc(cx0,cy0,R,0,7); ctx.stroke();
    ctx.restore(); ctx.textAlign="center"; drawArea(d); drawStage(d); }

  function meters_(){ if(!meters) return; cards.forEach((c,i)=>c.style.setProperty("--vu",vuFrac(meters.src[i]).toFixed(3))); mast.style.setProperty("--vu",vuFrac(meters.out??-90).toFixed(3)); }
  setInterval(()=>{ if(cardsSkin()&&!metersLive()) [...cards,mast].forEach(c=>c.style.setProperty("--vu",0)); },800);

  // ---- keys, the same as in Play
  document.addEventListener("keydown",e=>{ if(!cardsSkin()||!S||e.metaKey||e.ctrlKey||e.altKey||/^(INPUT|SELECT|TEXTAREA)$/.test(e.target.tagName)||wizStep>=0) return;
    const k=e.key.toLowerCase(), c=cards[sel];
    if(e.key==="Escape"&&which()&&!document.body.classList.contains("mapfs")){ $("cback").click(); return; }
    if(which()) return;
    if(/^[1-9]$/.test(e.key)) pick(+e.key-1);
    else if(k===" "&&e.target.tagName!=="BUTTON") send({type:"hold",source:e.shiftKey?null:sel});
    else if(k==="m") queue(sel,"mute",!S.sources[sel].mute);
    else if("qwe".includes(k)&&c) c.querySelectorAll(".cfav [data-n]")["qwe".indexOf(k)]?.click();
    else if(k==="a"&&c) c.querySelector(".bio")?.click();
    else if(k==="r") e.shiftKey?homeAll():send({type:"return",source:sel});
    else if(k==="t"&&S.tempo_src!=="mixxx") tap();
    else return; e.preventDefault(); });
  foldMQ.addEventListener("change",()=>{ folded=null; if(cardsSkin()&&S) render(); });
  new ResizeObserver(()=>{ if(cardsSkin()) draw(); }).observe(dock);
  linkSig="";
  return {render:render_,live,meters:meters_,ground,box};
})();
if(S&&cardsSkin()) render();
