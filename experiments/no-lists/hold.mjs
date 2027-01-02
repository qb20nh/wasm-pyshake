// New graphs: how often does the small build stop, and is it ever wrong?
import { readFileSync } from "node:fs"; import { createHash } from "node:crypto";
import { resetter } from "./reset.mjs";
const S="/tmp/claude-0/s/364357765254/scratchpad", W=S+"/exp/web";
const { sampleGraphs } = await import(W+"/test/sample.js"); const { startPython } = await import(W+"/src/python.js");
const [small, fmt, n, first, dir=S+"/exp/br"] = process.argv.slice(2);
const { default: create } = await import(dir+"/runtime.mjs"); const app = readFileSync(dir+"/app.bin");
const { default: createFull } = await import(S+"/exp/none-out/runtime.mjs"); const fullApp = readFileSync(S+"/exp/none-out/app.bin");
const load = (f) => new WebAssembly.Module(readFileSync(f)); const A = load(small), B = load(S+"/exp/none-whole.wasm");
const start = (c, a, m) => startPython(c, a, { instantiate: async (i) => new WebAssembly.Instance(m, i) });
let s = await start(create, app, A), r = resetter(s.instance); const full = await start(createFull, fullApp, B);
const h = (b) => createHash("sha256").update(b).digest("hex"); let stop = 0, wrong = 0, k = 0; const why = {};
let seed = Number(first) * 1000;
for (const data of sampleGraphs(Number(n) + 3, Number(first) * 1000)) {
  if (k++ < 3) continue; seed++;
  const q = { data, strategy: ["column","row","random"][seed % 3], format: fmt, seed };
  const want = h(full.render(q)); let got;
  try { r.reset(); got = h(s.render(q)); } catch (e) { stop++; const m = String(e.message).slice(0, 60); why[m] = (why[m] ?? 0) + 1; s = await start(create, app, A); r = resetter(s.instance); continue; }
  if (got !== want) wrong++;
}
console.log(fmt, { inputs: k - 3, stop, wrong, why }, r.stats());
