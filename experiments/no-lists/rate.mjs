// cover.mjs <format> <graphs> <first> <out-prefix>: coverage of each new graph, in a fresh start each; prints new blocks over time
import { readFileSync, writeFileSync } from "node:fs";
import { resetter } from "./reset.mjs";
const S="/tmp/claude-0/s/364357765254/scratchpad", W=S+"/exp/web", D=S+"/exp/br";
const { sampleGraphs } = await import(W+"/test/sample.js"); const { startPython } = await import(W+"/src/python.js");
const { default: create } = await import(D+"/runtime.mjs"); const app = readFileSync(D+"/app.bin"); const m = new WebAssembly.Module(readFileSync(D+"/inst.wasm"));
// rate.mjs <format> <graphs> <first> <kept...>: share of unseen graphs that need a block that was left out
const [fmt, n, first, ...kept] = process.argv.slice(2);
const sets = kept.map((f) => readFileSync(f)); const need = kept.map(() => 0);
const { render, instance } = await startPython(create, app, { instantiate: async (i) => new WebAssembly.Instance(m, i) });
const r = resetter(instance); let k = 0, seed = Number(first) * 1000; const c = new Uint8Array(instance.exports.cov.buffer);
for (const data of sampleGraphs(Number(n) + 3, seed)) { if (k++ < 3) continue; seed++; r.reset(); c.fill(0);
  render({ data, strategy: ["column","row","random"][seed % 3], format: fmt, seed });
  sets.forEach((s, j) => { for (let i = 0; i < c.length; i++) if (c[i] && !s[i]) { need[j]++; break; } }); }
console.log(fmt, k - 3, kept.map((f, j) => `${f}=${need[j]}`).join(" "));
