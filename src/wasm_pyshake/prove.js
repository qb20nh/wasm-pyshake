// Checks that a file with blocks left out can only stop where the original goes on.
// It never gives another result. The check is wasmshake's, not this project's own:
// https://github.com/sudo-kw/wasmshake (MIT)
//
// Usage: node prove.js <wasmshake.wasm> <original> <stripped>
// Prints nothing if that is so, and otherwise the reason.
import { readFileSync } from "node:fs";

const [checker, original, stripped] = process.argv.slice(2).map((path) => readFileSync(path));
const module = new WebAssembly.Module(checker);
// It only needs functions for its own error messages.
const imports = {};
for (const { module: from, name, kind } of WebAssembly.Module.imports(module)) {
  if (kind !== "function") throw new Error(`The checker needs a ${kind}`);
  (imports[from] ??= {})[name] = () => 0;
}
const { exports } = new WebAssembly.Instance(module, imports);
const put = (address, bytes) => {
  if (!address) throw new Error("The checker has no room");
  new Uint8Array(exports.memory.buffer, address, bytes.length).set(bytes);
};
put(exports.ws_alloc_in(original.length), original);
put(exports.ws_alloc_snapshot(stripped.length), stripped);
// The last argument says that JavaScript calls functions in the table but does not change it.
const result = exports.ws_verify_shake(original.length, stripped.length, 1);
if (result < 0) console.log(`the checker could not read the files (${result})`);
else if (result > 0) {
  const text = new Uint8Array(exports.memory.buffer, exports.ws_report_ptr(), exports.ws_report_len());
  console.log(new TextDecoder().decode(text) || "no reason given");
}
