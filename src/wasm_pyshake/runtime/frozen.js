// Starts a frozen build. It has its memory already, so there is little left to do for
// JavaScript, and runtime.mjs is not needed.

const PAGE = 65536;
const MOST = 2 ** 31; // what link.py allows

/** What C code of a frozen build can call, by name. ``memory`` tells where the program's memory is. */
const own = (memory) => ({
  emscripten_resize_heap(wanted) {
    const size = memory().buffer.byteLength;
    if (wanted >>> 0 > MOST) return 0;
    // Some more, because there are often many small steps.
    const next = Math.min(MOST, Math.max(wanted >>> 0, size * 1.2));
    try {
      memory().grow(Math.ceil((next - size) / PAGE));
      return 1;
    } catch {
      return 0;
    }
  },
  emscripten_get_heap_max: () => MOST,
  _gmtime_js(time, target) {
    const date = new Date(Number(time) * 1000);
    const year = date.getUTCFullYear();
    new Int32Array(memory().buffer, target, 8).set([
      date.getUTCSeconds(), date.getUTCMinutes(), date.getUTCHours(), date.getUTCDate(), date.getUTCMonth(), year - 1900,
      date.getUTCDay(), (Date.UTC(year, date.getUTCMonth(), date.getUTCDate()) - Date.UTC(year, 0, 1)) / 864e5,
    ]);
  },
});

/** The same as the default export of runtime.mjs gives, with what a call needs. */
export async function startFrozen(wasm, services, prepare) {
  let exports;
  let bytes;
  const functions = { ...own(() => exports.memory), ...services };
  const used = WebAssembly.Module.imports(wasm).map(({ name }) => [
    name,
    functions[name] ??
      (() => {
        throw new WebAssembly.RuntimeError(`A frozen build has no ${name}`);
      }),
  ]);
  exports = (await WebAssembly.instantiate(wasm, { a: Object.fromEntries(used) })).exports;
  prepare(exports);
  return {
    get HEAPU8() {
      // It is another one after memory grew.
      return bytes?.length ? bytes : (bytes = new Uint8Array(exports.memory.buffer));
    },
    ...Object.fromEntries(Object.entries(exports).map(([name, item]) => [`_${name}`, item])),
  };
}
