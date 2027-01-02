import { readFileSync, writeFileSync } from "node:fs"; const S="/tmp/claude-0/s/364357765254/scratchpad", D=S+"/exp/br";
const { startPython } = await import(S+"/exp/web/src/python.js"); const { default: create } = await import(D+"/runtime.mjs");
const { instance } = await startPython(create, readFileSync(D+"/app.bin"), { instantiate: async (i) => new WebAssembly.Instance(new WebAssembly.Module(readFileSync(D+"/inst.wasm")), i) });
writeFileSync("start.cov", new Uint8Array(instance.exports.cov.buffer));
