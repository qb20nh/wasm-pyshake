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
//              call wrote it before reading it, and 3 if the program read it. After
//              those, a byte for each instruction that writes, 1 if it replaced unread data
//   functions  gets the Python functions that ran
//   files      a file with the real place and the size of each file that the program can read
//   opened     gets the ones that it opened
//   seen       a file with such notes from before, whose data has an ``end``
//   memory     gets the memory that the program has after it started, and then made the
//              calls in inputs ``warm`` times
//   python     a Python with Pillow, if the browser is to encode images. That does it here.
import { readFileSync, writeFileSync } from "node:fs";
import { join, resolve } from "node:path";
import { pathToFileURL } from "node:url";
import { execFileSync } from "node:child_process";
import { fileStore } from "./files.js";
import { combine, MissingCode, PythonError, startInstance, Waiting } from "./instance.js";
import { webpSession } from "./webp.js";

const NEVER = 0xffffffff;
const settings = JSON.parse(readFileSync(process.argv[2]));
const { folder, small, full, inputs, outputs, cover, used, functions, python, files, opened, memory } = settings;
const { default: createModule } = await import(pathToFileURL(join(resolve(folder), "runtime.mjs")));
const starter = ([wasm, app]) => {
  let files;
  return (session) => {
    files ??= [new WebAssembly.Module(readFileSync(join(folder, wasm))), app && readFileSync(join(folder, app))];
    return startInstance(createModule, ...files, Boolean(functions), session);
  };
};
const start = starter(small);
const startFull = full && starter(full);
const names = settings.names && JSON.parse(readFileSync(join(folder, settings.names)));
let instance;
let fullInstance;
let first; // for each block, the first call that ran it
let marked = 0;

const note = (index) => {
  const marks = new Uint8Array(instance.exports.cov.buffer);
  first ??= new Uint32Array(marks.length).fill(NEVER);
  const before = marked;
  for (let place = 0; place < marks.length; place++) {
    if (marks[place] && first[place] === NEVER) {
      first[place] = index;
      marked++;
    }
  }
  return marked - before;
};

// What was written before a call is not there any more after a reset.
let atStart;
const seen = settings.seen && new Uint8Array(readFileSync(settings.seen));
let prepared;
const READ = 2;
/** Visit all bytes of the words that are not zero, which are few. */
const eachWord = (notes, visit) => {
  const words = new Uint32Array(notes.buffer);
  for (let word = 0; word < words.length; word++) {
    if (words[word]) for (let i = word * 4; i < word * 4 + 4; i++) visit(i);
  }
};
const startNotes = () => {
  const notes = new Uint8Array(instance.exports.used.buffer);
  if (!atStart) {
    atStart = notes.slice();
    // What replaces data before the first call does that every time.
    new Uint8Array(instance.exports.stores.buffer).fill(0);
  }
  if (seen && prepared !== notes.buffer) {
    // The file will have these, so nothing has to tell that they were replaced.
    prepared = notes.buffer;
    for (let i = 0; i < settings.end; i++) if (seen[i] === 3) notes[i] = READ;
  }
  eachWord(notes, (i) => {
    if (notes[i] !== READ) notes[i] = atStart[i];
  });
};
const ran = new Set();
const keepFunctions = (text = instance?.functionsRan() ?? "") => text.split("\n").forEach((line) => line && ran.add(line));
let total, stores;
const keepNotes = () => {
  const notes = new Uint8Array(instance.exports.used.buffer);
  if (total?.length !== notes.length) {
    const before = total ?? seen?.subarray(0, settings.end) ?? [];
    total = new Uint8Array(notes.length);
    total.set(before);
  }
  // Bytes that no call before this one read, and instructions that were not known to replace some.
  let found = 0;
  eachWord(notes, (i) => {
    if (!notes[i]) return;
    const note = notes[i] === READ ? 3 : atStart[i] ? 1 : 2;
    if (note === 3 && total[i] !== 3) found++;
    if (note > total[i]) total[i] = note;
  });
  const own = new Uint8Array(instance.exports.stores.buffer);
  stores ??= new Uint8Array(own.length);
  eachWord(own, (i) => {
    if (!own[i] || stores[i]) return;
    stores[i] = 1;
    if (!seen?.[settings.end + i]) found++;
  });
  return found;
};

// Node cannot encode images. stills.py makes the same kinds of files as a browser.
const encoder = {
  async encode(pictures, quality) {
    const input = Buffer.concat([Buffer.from(JSON.stringify([pictures.map(({ width, height }) => [width, height]), quality]) + "\n"), ...pictures.map(({ pixels }) => Buffer.from(pixels.buffer))]);
    const output = execFileSync(python, ["-m", "wasm_pyshake.stills"], { input, maxBuffer: 2 ** 31 });
    const files = [];
    for (let at = 0; at < output.length; ) {
      const size = output.readUInt32LE(at);
      files.push(new Uint8Array(output.subarray(at + 4, (at += 4 + size))));
    }
    return files;
  },
};

const known = files ? JSON.parse(readFileSync(files)) : {};
const store = files && fileStore(
  Object.fromEntries(Object.entries(known).map(([path, { size }]) => [path, size])),
  async (path) => new Uint8Array(readFileSync(known[path].from)),
);

// To start again for each file would take long.
await store?.preload(Object.keys(known));

/** Run a call again until it does not have to wait. */
const callAndWait = async (data) => {
  const session = await combine([store?.(), python && webpSession(encoder)]);
  for (;;) {
    try {
      if (!instance) {
        instance = await start(session);
        atStart = undefined;
      }
      if (used) startNotes();
      return instance.call(data, session);
    } catch (error) {
      if (!(error instanceof Waiting)) throw error;
      // What this try used counts too.
      if (used) keepNotes();
      if (cover) blocks += note(index);
      if (functions) keepFunctions();
      instance = undefined;
      await error.promise;
    }
  }
};

let index = 0; // of the call
let blocks = 0; // that it was the first to run
const call = async (data) => {
  const line = {};
  let outcome;
  try {
    outcome = await callAndWait(data);
  } catch (error) {
    // It did not start, but what it did until then helps to find out why.
    if (functions && error.ran) keepFunctions(error.ran);
    if (error instanceof MissingCode) {
      line.missing = error.what || "code";
      instance = undefined;
      if (names) error.addFunction(names);
      if (startFull) {
        try {
          for (const session = await combine([store?.()]); ; ) {
            try {
              outcome = (fullInstance ??= await startFull(session)).call(data, session);
              break;
            } catch (another) {
              if (!(another instanceof Waiting)) throw another;
              fullInstance = undefined;
              await another.promise;
            }
          }
        } catch (another) {
          if (!(another instanceof PythonError)) throw another;
          error = another;
        }
      }
    }
    if (!outcome) {
      line.error = `${error.name}: ${error.message}`;
      const trace = error.trace ?? (error instanceof PythonError ? undefined : error.stack);
      if (trace) line.trace = trace;
    }
  }
  if (outcome) Object.assign(line, { text: outcome.text, result: Buffer.from(outcome.bytes).toString("base64") });
  return line;
};

if (memory) {
  for (const session = await combine([store?.()]); !instance; ) {
    try {
      instance = await start(session);
    } catch (error) {
      if (!(error instanceof Waiting)) throw error;
      await error.promise;
    }
  }
  let { saved } = instance;
  const warm = readFileSync(inputs);
  // Calls that take long go through their loops often, so few of them are enough.
  const end = performance.now() + 20_000;
  for (let round = 0; round < settings.warm; round++) {
    for (let position = 0; position < warm.length && performance.now() < end; ) {
      const size = warm.readUInt32LE(position);
      position += 4 + size;
      saved = instance.goOn(warm.subarray(position - size, position), await combine([store?.()]));
    }
  }
  saved.fill(0, 0, settings.stack); // Nothing on the stack is in use now.
  writeFileSync(memory, saved);
  process.exit();
}
const data = readFileSync(inputs);
const lines = [];
for (let position = 0; position < data.length; ) {
  const size = data.readUInt32LE(position);
  position += 4 + size;
  index = lines.length;
  blocks = 0;
  const line = await call(data.subarray(position - size, position));
  if (used && instance) line.data = keepNotes();
  if (instance) line.memory = instance.memory();
  if (cover && instance) line.blocks = blocks + note(index);
  lines.push(line);
}
if (functions) {
  keepFunctions();
  writeFileSync(functions, [...ran].join("\n"));
}
if (opened) writeFileSync(opened, JSON.stringify([...(store?.opened ?? [])]));
if (used) writeFileSync(used, Buffer.concat([total ?? [], stores ?? []].map((notes) => Buffer.from(notes))));
if (cover) writeFileSync(cover, first ? Buffer.from(first.buffer) : "");
writeFileSync(outputs, lines.map((line) => JSON.stringify(line) + "\n").join(""));
