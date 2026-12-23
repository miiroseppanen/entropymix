// The PIN of this entropymix, for the pages beside the full view (Play). The same place as the full
// view keeps it in, so a device that has given it once is let in everywhere.
const Pin=(()=>{
  let session="";                                                                  // when the browser keeps nothing
  const get=()=>{ try{ return localStorage.getItem("em-pin")||session; }catch(e){ return session; } };
  const set=p=>{ session=p; try{ localStorage.setItem("em-pin",p); }catch(e){} };
  const q=new URLSearchParams(location.search).get("pin");                          // from a QR code
  if(q){ set(q); history.replaceState(null,"",location.pathname); }
  // m = the server's "auth" message. Nothing is tried while the question is open: each try counts.
  function ask(m,again){ const box=document.getElementById("pin"), inp=box.querySelector("input"), msg=box.querySelector("small");
    msg.textContent=m.wait?`Too many wrong tries: wait ${m.wait} seconds, then try again.`:m.wrong?"That is not the PIN. It may have been changed: try again."
      :"Type it once on this device.";
    box.hidden=false; inp.value=""; inp.focus();
    box.querySelector("form").onsubmit=e=>{ e.preventDefault(); const p=inp.value.trim(); if(!p) return inp.focus(); set(p); box.hidden=true; again(); }; }
  return {get,ask}; })();
