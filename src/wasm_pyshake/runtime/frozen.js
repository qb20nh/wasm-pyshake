// Starts a frozen build. It has its memory already, so there is little left to do for
// JavaScript, and runtime.mjs is not needed.

/** What C code of a frozen build can call, by name. ``memory`` tells where the program's memory is. */
const own = (memory) => ({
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
      return (bytes ??= new Uint8Array(exports.memory.buffer)); // It never grows.
    },
    ...Object.fromEntries(Object.entries(exports).map(([name, item]) => [`_${name}`, item])),
  };
}
