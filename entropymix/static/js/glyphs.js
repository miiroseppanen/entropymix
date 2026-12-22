// entropymix gesture glyphs (v3): one drawn icon per spatial gesture, motion and live action, shared
// by Play (/play), the compact column, Presets and Source. 24 × 24, stroked with currentColor, so they
// take the colour of the button they sit on. Use: <svg class="ic"><use href="#g-arc"/></svg>, or glyph("arc").
// Drawn to read at 16–20 px in the dark: a filled dot is the sound, a line is where it goes.
(function(){
  const G={
    // Moments: one-shots that come back by themselves (a small ring = where it starts and ends)
    arc:    '<circle cx="6" cy="19" r="2"/><path d="M8 17.5C9 7 15 4 18.5 9c1.6 2.3 1.4 5.6-.5 8.3"/><path d="m14.6 15.4 3.4 2.4 1.9-3.6"/><circle fill="currentColor" stroke="none" cx="16.8" cy="5.8" r="1.6"/>',
    sweep:  '<path d="M3.5 15.5C7 7.5 17 7.5 20.5 15.5"/><path d="m3.2 11.6.3 3.9 3.8-.9"/><path d="m20.8 11.6-.3 3.9-3.8-.9"/><circle fill="currentColor" stroke="none" cx="12" cy="9.5" r="2"/>',
    bloom:  '<circle fill="currentColor" stroke="none" cx="12" cy="12" r="2.2"/><circle cx="12" cy="12" r="6" stroke-dasharray="2.2 2.4"/><path d="M12 2.5v2.5M12 19v2.5M2.5 12H5M19 12h2.5"/>',
    throw:  '<circle cx="5" cy="19" r="1.8"/><path d="M6.6 17.6C9 11 13 7.5 18.5 6"/><path d="m15 4.2 3.7 1.7-2 3.6"/><circle fill="currentColor" stroke="none" cx="10.5" cy="21" r=".9"/><circle fill="currentColor" stroke="none" cx="14" cy="19.6" r=".9"/>',
    orbit:  '<path d="M20 12a8 8 0 1 1-2.35-5.65"/><path d="M18.6 2.6v4.4h-4.4"/><circle fill="currentColor" stroke="none" cx="12" cy="12" r="2"/>',
    // Continuous: runs until Hold
    drift:  '<path d="M3 16c2.2-4.5 4.4-4.5 6 0s4 4.2 6-1.2 3.6-6.3 6-5.3"/><circle fill="currentColor" stroke="none" cx="21" cy="9.5" r="1.8"/>',
    swing:  '<path d="M4 12h16"/><path d="m7.5 8.5-3.5 3.5 3.5 3.5M16.5 8.5l3.5 3.5-3.5 3.5"/><circle fill="currentColor" stroke="none" cx="12" cy="12" r="2"/>',
    spin:   '<path d="M19.5 9A8 8 0 1 0 20 14"/><path d="M20.5 4v5h-5"/><circle fill="currentColor" stroke="none" cx="8.5" cy="12" r="1.7"/><circle fill="currentColor" stroke="none" cx="15.5" cy="12" r="1.7"/>',
    path:   '<path d="M4 18c3.5 0 3-6 7-6s4 4 9-6"/><circle cx="4" cy="18" r="1.6"/><circle cx="11" cy="12" r="1.6"/><circle fill="currentColor" stroke="none" cx="20" cy="6" r="1.8"/>',
    fig8:   '<path d="M12 12c-2.5-3.5-4-5-6-5a5 5 0 0 0 0 10c2 0 3.5-1.5 6-5s4-5 6-5a5 5 0 0 1 0 10c-2 0-3.5-1.5-6-5z"/><circle fill="currentColor" stroke="none" cx="18" cy="7" r="1.8"/>',
    still:  '<circle fill="currentColor" stroke="none" cx="12" cy="12" r="2.4"/><circle cx="12" cy="12" r="7"/>',
    // In / Out: the level moves with the place
    in:     '<path d="M2.5 12h8"/><path d="m7 8 4 4-4 4"/><circle cx="17" cy="12" r="4.5"/><circle fill="currentColor" stroke="none" cx="17" cy="12" r="1.8"/>',
    out:    '<circle cx="7" cy="12" r="4.5"/><path d="M13.5 12h8"/><path d="m17.5 8 4 4-4 4"/><circle fill="currentColor" stroke="none" cx="7" cy="12" r="1.8" opacity=".45"/>',
    // live actions
    hold:   '<path d="M4 9V4h5M15 4h5v5M20 15v5h-5M9 20H4v-5"/><circle fill="currentColor" stroke="none" cx="12" cy="12" r="2.6"/>',
    ret:    '<path d="M9 14 4 9l5-5"/><path d="M4 9h10.5a5.5 5.5 0 0 1 0 11H10"/>',
    home:   '<circle cx="12" cy="12" r="7.5"/><circle fill="currentColor" stroke="none" cx="12" cy="12" r="2.4"/><path d="M12 2v3M12 19v3M2 12h3M19 12h3"/>',
    everywhere:'<rect x="2.5" y="2.5" width="4" height="4" rx="1"/><rect x="17.5" y="2.5" width="4" height="4" rx="1"/><rect x="2.5" y="17.5" width="4" height="4" rx="1"/><rect x="17.5" y="17.5" width="4" height="4" rx="1"/><circle cx="12" cy="12" r="5" stroke-dasharray="2 2.2"/><circle fill="currentColor" stroke="none" cx="12" cy="12" r="2"/>',
    moment: '<circle cx="6" cy="18" r="2"/><path d="M7.8 16.5C9 9 15 6 18 10.5c1.3 2 1 4.6-.6 6.7"/><path d="m14.3 15.2 3.3 2.2 1.8-3.4"/>',
    flow:   '<path d="M12 12c-2.5-3.5-4-5-6-5a5 5 0 0 0 0 10c2 0 3.5-1.5 6-5s4-5 6-5a5 5 0 0 1 0 10c-2 0-3.5-1.5-6-5z"/>',
    inout:  '<path d="M4 8h9"/><path d="m10 4.5 3.5 3.5-3.5 3.5"/><path d="M20 16h-9"/><path d="m14 12.5-3.5 3.5 3.5 3.5"/>',
    map:    '<path d="M3 6.5 9 4l6 2.5L21 4v13.5L15 20l-6-2.5L3 20z"/><path d="M9 4v13.5M15 6.5V20"/>',
    more:   '<circle fill="currentColor" stroke="none" cx="5" cy="12" r="1.7"/><circle fill="currentColor" stroke="none" cx="12" cy="12" r="1.7"/><circle fill="currentColor" stroke="none" cx="19" cy="12" r="1.7"/>',
    scene:  '<rect x="3" y="4" width="18" height="16" rx="2"/><path d="M3 9h18"/><circle fill="currentColor" stroke="none" cx="8" cy="14.5" r="1.6"/><circle fill="currentColor" stroke="none" cx="15.5" cy="13" r="1.6"/>',
    mute:   '<path d="M4 9.5h3.5L12 5v14l-4.5-4.5H4z"/><path d="m16 9.5 5 5M21 9.5l-5 5"/>',
    play:   '<path d="M7 4.5v15L19.5 12z"/>',
    tempo:  '<path d="M7 21h10L14 3h-4z"/><path d="m12 15 5-7"/>',
  };
  const sprite=`<svg xmlns="http://www.w3.org/2000/svg" width="0" height="0" style="position:absolute" aria-hidden="true">${
    Object.entries(G).map(([k,v])=>`<symbol id="g-${k}" viewBox="0 0 24 24">${v}</symbol>`).join("")}</svg>`;
  const put=()=>document.body.insertAdjacentHTML("afterbegin",sprite);
  document.body?put():document.addEventListener("DOMContentLoaded",put);
  window.GLYPHS=Object.keys(G);
  window.glyph=(n,cls="ic")=>`<svg class="${cls} g" aria-hidden="true"><use href="#g-${n}"/></svg>`;
})();
