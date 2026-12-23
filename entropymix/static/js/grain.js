// A fine grain on the glow behind the sounds, the same on the full view's map (Cards) and in Play.
// "Overlay" lets it show as much as there is light under it: the dark room stays clean.
const grain=(()=>{ const tiles=new WeakMap();
  function tile(cx){ const n=document.createElement("canvas"), N=n.width=n.height=256, g=n.getContext("2d"), im=g.createImageData(N,N), p=im.data;
    for(let k=0;k<p.length;k+=4){ p[k]=p[k+1]=p[k+2]=(Math.random()+Math.random())*127.5; p[k+3]=255; }
    g.putImageData(im,0,0); const t=cx.createPattern(n,"repeat"); tiles.set(cx,t); return t; }
  return (cx,w,h,much=.34)=>{ cx.save(); cx.globalCompositeOperation="overlay"; cx.globalAlpha=much; cx.fillStyle=tiles.get(cx)||tile(cx); cx.fillRect(0,0,w,h); cx.restore(); }; })();
