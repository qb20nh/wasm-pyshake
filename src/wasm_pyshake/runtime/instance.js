// One running interpreter.
import { dataNotes, prepareData, restorer } from "./exact.js";
import { startFrozen } from "./frozen.js";
import { decodeText } from "./marshal.js";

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

/** A call stopped until ``promise`` is done. Then it has to run again. */
export class Waiting extends Error {
  constructor(promise) {
    super("This call waits for the browser");
    this.promise = promise;
  }
}

// In services.h too.
const STOP = -1000;

/** What the C code gets if the browser does nothing for it. See webp.js and files.js. */
const NO_SERVICES = {
  begin() {},
  imports: { webp_start: () => 0, webp_frame() {}, webp_finish: () => 0, webp_take() {}, file_size: () => -1, file_take() {}, file_name: () => -1 },
};

/** One session with all that these do. Some of them can be undefined, or a promise. */
export async function combine(sessions) {
  const parts = [NO_SERVICES, ...(await Promise.all(sessions)).filter(Boolean)];
  return {
    begin: (...values) => parts.forEach((part) => part.begin(...values)),
    imports: Object.assign({}, ...parts.map((part) => part.imports)),
  };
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
 * @param app bytes of the Python code, unless the build already has it running
 * @param record whether to note which Python functions run
 * @param startServices what the browser does while the program starts, see ``call``
 */
export async function startInstance(createModule, wasm, app, record = false, startServices = NO_SERVICES) {
  const lines = [];
  let exports;
  let session = startServices;
  const services = {};
  let waiting;
  for (const name of Object.keys(NO_SERVICES.imports)) {
    // C++ code can catch an exception from here, and go on. So this only tells the C
    // code to stop by itself, which nothing can catch.
    services[name] = (...values) => {
      try {
        return session.imports[name](...values);
      } catch (error) {
        if (!(error instanceof Waiting)) throw error;
        waiting = error;
        return STOP;
      }
    };
  }
  const started = WebAssembly.Module.customSections(wasm, "pyshake.started").length;
  const prepare = (found) => {
    exports = found;
    const notes = dataNotes(wasm);
    if (notes) prepareData(Object.values(exports).find((item) => item instanceof WebAssembly.Memory), notes);
  };
  const createOther = () => new Promise((resolve, reject) => {
    createModule({
      printErr: (line) => lines.push(line),
      services,
      instantiateWasm(imports, done) {
        WebAssembly.instantiate(wasm, imports).then((instance) => {
          prepare(instance.exports);
          done(instance);
        }, reject);
        return {};
      },
    }).then(resolve, reject);
  });
  const module = started ? await startFrozen(wasm, services, prepare) : await createOther();
  const place = (bytes) => {
    const address = module._malloc(bytes.length || 1);
    module.HEAPU8.set(bytes, address);
    return address;
  };
  /** Run C code, and turn what stops it into an error with a reason. */
  const guard = (run) => {
    try {
      return run();
    } catch (error) {
      if (waiting) {
        error = waiting;
        waiting = undefined;
        throw error;
      }
      const bytes = module.HEAPU8.slice(missing, module.HEAPU8.indexOf(0, missing));
      throw new MissingCode(new TextDecoder().decode(bytes), error);
    }
  };
  // Any function can turn out to be missing, also in here.
  const read = () =>
    guard(() => {
      const start = module._result_data();
      return module.HEAPU8.slice(start, start + module._result_size());
    });
  const failure = () => new PythonError(decodeText(read()));

  /** Text with the functions that ran since the start. Needs ``record``. */
  const functionsRan = () => {
    module._functions_ran();
    return new TextDecoder().decode(read());
  };

  // Ask now, so that this function counts as one that every build needs.
  const missing = module._missing_name();
  if (record) module._record_functions();
  session.begin(() => module.HEAPU8.buffer, "start");
  // Python reads its code from here for as long as it runs. A frozen build already has it running.
  if (!started && guard(() => module._start_python(place(app))) === ERROR) {
    const error = lines.length ? new Error(lines.join("\n")) : failure();
    if (record) error.ran = functionsRan();
    throw error;
  }

  // Every call starts from this memory. So no call can see what another one did,
  // and objects that refer to each other do not pile up.
  const saved = module.HEAPU8.slice(0, module._heap_end());
  const notes = dataNotes(wasm);
  const restore = notes
    ? restorer(() => module.HEAPU8, saved, notes)
    : (last) => {
        module.HEAPU8.set(saved);
        module.HEAPU8.fill(0, saved.length, last);
      };
  const memoryUsed = () => guard(() => module._heap_end());
  let used = false;
  const reset = () => {
    // Notes about functions must last from call to call.
    if (!used || record) return;
    restore(memoryUsed());
    used = false;
  };
  return {
    exports,
    reset,
    /** The memory from which every call starts. */
    saved,
    /** Make a call from where the last one ended. Returns the memory after it. */
    goOn(data, services = NO_SERVICES) {
      session = services;
      session.begin(() => module.HEAPU8.buffer);
      guard(() => module._call(place(data), data.length));
      return module.HEAPU8.slice(0, module._heap_end());
    },
    /**
     * @param services what the browser does for this call and its repetitions
     * @returns {{text: boolean, bytes: Uint8Array}}
     */
    call(data, services = NO_SERVICES) {
      reset();
      session = services;
      session.begin(() => module.HEAPU8.buffer);
      used = true;
      const kind = guard(() => module._call(place(data), data.length));
      // What is after the limit says what is missing, and the call can have changed that.
      if (notes && memoryUsed() > notes.limit) throw new MissingCode(undefined, new Error("It needs more memory"));
      if (kind === ERROR) throw failure();
      return { text: kind === TEXT, bytes: read() };
    },
    functionsRan,
    /** Where the memory ends that the program got so far. */
    memory: memoryUsed,
  };
}
