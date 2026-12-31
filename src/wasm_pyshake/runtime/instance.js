// One running interpreter.

const BYTES = 0;
const ERROR = 2;

/** An exception that Python raised. ``name`` is its Python type. */
export class PythonError extends Error {
  constructor(text) {
    // The lines of the trace, an empty line, the type, and the message.
    const [, trace, name, message] = text.match(/^((?: {2}.*\n)*)\n(.*)\n([^]*)$/);
    super(message);
    this.name = name;
    this.trace = trace;
  }
}

/**
 * @param createModule the default export of runtime.mjs
 * @param wasm a WebAssembly.Module
 * @param app bytes of the Python code
 */
export async function startInstance(createModule, wasm, app) {
  const lines = [];
  let exports;
  const module = await createModule({
    printErr: (line) => lines.push(line),
    instantiateWasm(imports, done) {
      WebAssembly.instantiate(wasm, imports).then((instance) => {
        exports = instance.exports;
        done(instance);
      });
      return {};
    },
  });
  const place = (bytes) => {
    const address = module._malloc(bytes.length || 1);
    module.HEAPU8.set(bytes, address);
    return address;
  };
  const read = () => {
    const start = module._result_data();
    return module.HEAPU8.slice(start, start + module._result_size());
  };
  const failure = () => new PythonError(new TextDecoder().decode(read()));

  // Python reads its code from here for as long as it runs.
  if (module._start_python(place(app)) === ERROR) {
    throw lines.length ? new Error(lines.join("\n")) : failure();
  }
  return {
    exports,
    /** @returns {{text: boolean, bytes: Uint8Array}} */
    call(data) {
      const kind = module._call(place(data), data.length);
      if (kind === ERROR) throw failure();
      return { text: kind !== BYTES, bytes: read() };
    },
  };
}
