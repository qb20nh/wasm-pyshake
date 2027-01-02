// Turns WebAssembly text into bytes with Binaryen's wasm-as.
// Set WASM_AS to it, or WASM_PYSHAKE_WORK to a folder that has Emscripten.
import { execFileSync } from "node:child_process";
import { mkdtempSync, readdirSync, readFileSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";

const work = process.env.WASM_PYSHAKE_WORK;
const sdk = work && readdirSync(work).find((name) => /^emsdk-[\d.]+$/.test(name));
const assembler = process.env.WASM_AS ?? (sdk && join(work, sdk, "upstream/bin/wasm-as"));
export const skip = assembler ? false : "wasm-as is not available";

export function assemble(text) {
  const folder = mkdtempSync(join(tmpdir(), "wasm-"));
  writeFileSync(join(folder, "a.wat"), text);
  execFileSync(assembler, ["--all-features", "-g", join(folder, "a.wat"), "-o", join(folder, "a.wasm")]);
  return readFileSync(join(folder, "a.wasm"));
}
