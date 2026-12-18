// Runs entropymix's own calibration code (static/index.html) on simulated measurements.
// The functions are cut out of the page as they are, so this tests the real thing.
// usage: node prod_adapter.js path/to/index.html < trials.json > results.json
const fs = require("fs");
const html = fs.readFileSync(process.argv[2], "utf8");
function grab(name) {                       // a top-level "function name(" up to the next top-level line
  const i = html.indexOf("\nfunction " + name + "(");
  if (i < 0) throw new Error("not found: " + name);
  const rest = html.slice(i + 1), lines = rest.split("\n"); let out = [lines[0]];
  for (let k = 1; k < lines.length; k++) { const l = lines[k]; if (/^(function |const |let |\/\/|var )/.test(l) || l.startsWith("}")) { if (l.startsWith("}")) out.push(l); break; } out.push(l); }
  return out.join("\n");
}
const names = ["spkAim", "spkBeam", "beamAmp", "permsOf", "fitLayout", "solveRig", "gaussSolve", "rigCalls"];
const src = "const SOUND=343; let S={size_m:24};\n" + names.map(grab).join("\n") +
  "\nmodule.exports={fitLayout,solveRig,rigCalls,setSize:v=>{S.size_m=v;}};";
const m = { exports: {} }; new Function("module", src)(m); const P = m.exports;
const trials = JSON.parse(fs.readFileSync(0, "utf8"));
const out = trials.map(t => {
  P.setSize(t.size);
  const f = P.fitLayout(t.spk, t.pts, t.size, 0);
  const rig = f.moved ? null : P.solveRig(t.spk, f.good.map(i => t.pts[i]), t.size / 2);
  const calls = P.rigCalls(rig);
  return { perm: f.perm, moved: f.moved, size: f.size, out: f.out,
           calls: calls.map(c => ({ bus: c.bus, x: c.x, y: c.y, delay: c.delay, moveIt: c.moveIt, late: c.late })) };
});
process.stdout.write(JSON.stringify(out));
