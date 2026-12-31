// Runs many calls under Node, for the build and its tests.
// Usage: node node.js <folder> <wasm> <app> <inputs> <outputs>
// ``inputs`` has the length (4 bytes) and the marshalled arguments of each call.
// ``outputs`` gets one line of JSON for each.
import { readFileSync, writeFileSync } from "node:fs";
import { join, resolve } from "node:path";
import { pathToFileURL } from "node:url";
import { PythonError, startInstance } from "./instance.js";

const [folder, wasm, app, inputs, outputs] = process.argv.slice(2);
const { default: createModule } = await import(pathToFileURL(join(resolve(folder), "runtime.mjs")));
const instance = await startInstance(
  createModule,
  new WebAssembly.Module(readFileSync(join(folder, wasm))),
  readFileSync(join(folder, app)),
);
const data = readFileSync(inputs);
const lines = [];
for (let position = 0; position < data.length; ) {
  const size = data.readUInt32LE(position);
  position += 4 + size;
  try {
    const { text, bytes } = instance.call(data.subarray(position - size, position));
    lines.push({ text, result: Buffer.from(bytes).toString("base64") });
  } catch (error) {
    if (!(error instanceof PythonError)) throw error;
    lines.push({ error: `${error.name}: ${error.message}`, trace: error.trace });
  }
}
writeFileSync(outputs, lines.map((line) => JSON.stringify(line) + "\n").join(""));
