// One running interpreter.
import { dataNotes, prepareData } from "./exact.js";

const TEXT = 1;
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

/** The program needed code that this build left out. */
export class MissingCode extends Error {
  /** @param what the Python function or name, if it was that */
  constructor(what, cause) {
    super(
      what ? `This build left out the ${what.trim().replaceAll("\t", " ")}` : `This build stopped: ${cause.message}`,
    );
    this.name = "MissingCode";
    this.what = what;
    this.cause = cause;
  }

  /** Say which C function stopped, if it is not known what was missing. */
  addFunction(names) {
    const [, number] = this.cause.stack.match(/wasm-function\[(\d+)\]/) ?? [];
    if (!this.what && names[number]) this.message = `This build left out a part of the C function ${names[number]}`;
  }
}

/**
 * @param createModule the default export of runtime.mjs
 * @param wasm a WebAssembly.Module
 * @param app bytes of the Python code
 * @param record whether to note which Python functions run
 */
export async function startInstance(createModule, wasm, app, record = false) {
  const lines = [];
  let exports;
  const module = await new Promise((resolve, reject) => {
    createModule({
      printErr: (line) => lines.push(line),
      instantiateWasm(imports, done) {
        WebAssembly.instantiate(wasm, imports).then((instance) => {
          exports = instance.exports;
          const notes = dataNotes(wasm);
          if (notes) prepareData(Object.values(exports).find((item) => item instanceof WebAssembly.Memory), notes);
          done(instance);
        }, reject);
        return {};
      },
    }).then(resolve, reject);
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
  /** Run C code, and turn what stops it into an error with a reason. */
  const guard = (run) => {
    try {
      return run();
    } catch (error) {
      const bytes = module.HEAPU8.slice(missing, module.HEAPU8.indexOf(0, missing));
      throw new MissingCode(new TextDecoder().decode(bytes), error);
    }
  };
  const failure = () => new PythonError(new TextDecoder().decode(read()));

  // Ask now, so that this function counts as one that every build needs.
  const missing = module._missing_name();
  if (record) module._record_functions();
  // Python reads its code from here for as long as it runs.
  if (guard(() => module._start_python(place(app))) === ERROR) {
    throw lines.length ? new Error(lines.join("\n")) : failure();
  }

  // Every call starts from this memory. So no call can see what another one did,
  // and objects that refer to each other do not pile up.
  const saved = module.HEAPU8.slice(0, module._heap_end());
  let used = false;
  const reset = () => {
    // Notes about functions must last from call to call.
    if (!used || record) return;
    const last = module._heap_end();
    module.HEAPU8.set(saved);
    module.HEAPU8.fill(0, saved.length, last);
    used = false;
  };
  return {
    exports,
    reset,
    /** @returns {{text: boolean, bytes: Uint8Array}} */
    call(data) {
      reset();
      used = true;
      const kind = guard(() => module._call(place(data), data.length));
      if (kind === ERROR) throw failure();
      return { text: kind === TEXT, bytes: read() };
    },
    /** Text with the functions that ran since the start. Needs ``record``. */
    functionsRan() {
      module._functions_ran();
      return new TextDecoder().decode(read());
    },
  };
}
