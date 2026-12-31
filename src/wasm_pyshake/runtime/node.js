// Runs many calls under Node, for the build and its tests.
// Usage: node node.js <settings>, a JSON file with
//   folder     where the build is
//   small      its wasm and app file
//   full       the same for the full build, if calls may need it
//   names      its file with the names of C functions, if it has one
//   inputs     a file with the length (4 bytes) and the marshalled arguments of each call
//   outputs    gets one line of JSON for each call
//   cover      gets the first call (4 bytes) that ran each block, for an instrumented file
//   used       gets a byte for each byte of data, for a file that trace.js changed:
//              0 if no call used it, 1 if it is written before the first call, 2 if some
//              call wrote it before reading it, and 3 if the program read it
//   functions  gets the Python functions that ran
import { readFileSync, writeFileSync } from "node:fs";
import { join, resolve } from "node:path";
import { pathToFileURL } from "node:url";
import { MissingCode, PythonError, startInstance } from "./instance.js";

const NEVER = 0xffffffff;
const settings = JSON.parse(readFileSync(process.argv[2]));
const { folder, small, full, inputs, outputs, cover, used, functions } = settings;
const { default: createModule } = await import(pathToFileURL(join(resolve(folder), "runtime.mjs")));
const starter = ([wasm, app]) => {
  let files;
  return () => {
    files ??= [new WebAssembly.Module(readFileSync(join(folder, wasm))), readFileSync(join(folder, app))];
    return startInstance(createModule, ...files, Boolean(functions));
  };
};
const start = starter(small);
const startFull = full && starter(full);
const names = settings.names && JSON.parse(readFileSync(join(folder, settings.names)));
let instance;
let fullInstance;
let first; // for each block, the first call that ran it
let known = 0;

const note = (index) => {
  const marks = new Uint8Array(instance.exports.cov.buffer);
  first ??= new Uint32Array(marks.length).fill(NEVER);
  const before = known;
  for (let place = 0; place < marks.length; place++) {
    if (marks[place] && first[place] === NEVER) {
      first[place] = index;
      known++;
    }
  }
  return known - before;
};

// What was written before a call is not there any more after a reset.
let atStart;
const READ = 2;
const startNotes = () => {
  const notes = new Uint8Array(instance.exports.used.buffer);
  atStart ??= notes.slice();
  for (let i = 0; i < notes.length; i++) if (notes[i] !== READ) notes[i] = atStart[i];
};
let total;
const keepNotes = () => {
  const notes = new Uint8Array(instance.exports.used.buffer);
  total ??= new Uint8Array(notes.length);
  for (let i = 0; i < notes.length; i++) {
    if (!notes[i]) continue;
    const note = notes[i] === READ ? 3 : atStart[i] ? 1 : 2;
    if (note > total[i]) total[i] = note;
  }
};

const call = async (data) => {
  const line = {};
  let outcome;
  try {
    if (!instance) {
      instance = await start();
      atStart = undefined;
    }
    if (used) startNotes();
    outcome = instance.call(data);
  } catch (error) {
    if (error instanceof MissingCode) {
      line.missing = error.what || "code";
      instance = undefined;
      if (names) error.addFunction(names);
      if (startFull) {
        fullInstance ??= await startFull();
        try {
          outcome = fullInstance.call(data);
        } catch (another) {
          if (!(another instanceof PythonError)) throw another;
          error = another;
        }
      }
    }
    if (!outcome) line.error = `${error.name}: ${error.message}`;
  }
  if (outcome) Object.assign(line, { text: outcome.text, result: Buffer.from(outcome.bytes).toString("base64") });
  return line;
};

const data = readFileSync(inputs);
const lines = [];
const ran = new Set();
const keepFunctions = () => instance?.functionsRan().split("\n").forEach((line) => line && ran.add(line));
for (let position = 0; position < data.length; ) {
  const size = data.readUInt32LE(position);
  position += 4 + size;
  const line = await call(data.subarray(position - size, position));
  if (used && instance) keepNotes();
  if (cover && instance) line.blocks = note(lines.length);
  lines.push(line);
}
if (functions) {
  keepFunctions();
  writeFileSync(functions, [...ran].join("\n"));
}
if (used) writeFileSync(used, total ?? "");
if (cover) writeFileSync(cover, first ? Buffer.from(first.buffer) : "");
writeFileSync(outputs, lines.map((line) => JSON.stringify(line) + "\n").join(""));
