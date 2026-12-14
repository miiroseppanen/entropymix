// EntropyMix service worker: makes the page installable. It does not cache the app –
// EntropyMix only works with the running program anyway – it only shows a short
// notice when the program can't be reached.
self.addEventListener("install", () => self.skipWaiting());
self.addEventListener("activate", e => e.waitUntil(self.clients.claim()));
self.addEventListener("fetch", e => {
  if (e.request.mode !== "navigate") return;
  e.respondWith(fetch(e.request).catch(() => new Response(
    '<!doctype html><meta name="viewport" content="width=device-width,initial-scale=1">' +
    '<body style="background:#000;color:#ecebe6;font:15px system-ui;display:grid;place-items:center;height:100vh;margin:0;text-align:center">' +
    '<div><b style="letter-spacing:.14em">ENTROPYMIX</b><p style="color:#85827a">EntropyMix is not running or this device is on another network.<br>Start it and pull to reload.</p></div>',
    {headers: {"Content-Type": "text/html; charset=utf-8"}})));
});
