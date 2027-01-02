import { readFileSync, writeFileSync } from "node:fs";
const S="/tmp/claude-0/s/364357765254/scratchpad", W=S+"/exp/web";
const { sampleGraphs } = await import(W+"/test/sample.js"); const { startPython } = await import(W+"/src/python.js");
const { default: create } = await import(S+"/exp/none-out/runtime.mjs");
const [app,out,fmt,n]=process.argv.slice(2);
const { render } = await startPython(create, readFileSync(app), { instantiate: async (i)=>new WebAssembly.Instance(new WebAssembly.Module(readFileSync(S+"/exp/none-whole.wasm")), i) });
let seed=0; for (const data of sampleGraphs(Number(n))) render({data,strategy:["column","row","random"][seed%3],format:fmt,seed:seed++});
writeFileSync(out, render({format:"dump"}));
