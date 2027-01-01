// Calls the entry function of a program that wasm-pyshake built.
import { encode } from "./marshal.js";
import { MissingCode, PythonError, startInstance, Waiting } from "./instance.js";
import { createSession } from "./services.js";

export { MissingCode, PythonError };

/**
 * @typedef {{wasm: WebAssembly.Module, app: Uint8Array}} Build
 * @param {object} options
 * @param options.createModule the default export of runtime.mjs
 * @param {() => Promise<Build>} options.small loads runtime.wasm and app.bin
 * @param {() => Promise<Build>} [options.full] loads full.wasm and full.bin. This
 *   happens only when a call needs code that the small build left out. The call
 *   then runs again from its start. Without it, such a call fails.
 * @param {() => Promise<Object<string, string>>} [options.names] loads names.json,
 *   for the message of such a failure
 * @param {(full: boolean) => Promise<object>} [options.session] what the browser does
 *   for one call, see ``combine`` in instance.js
 */
export function createPython({ createModule, small, full, names, session = async () => undefined }) {
  const load = async (build, name) => {
    try {
      return await build();
    } catch (cause) {
      throw new Error(`Could not load the ${name} build: ${cause.message}`, { cause });
    }
  };
  const keep = (build, name) => {
    let files;
    let instance;
    return {
      async call(data) {
        // After a failure, the next call tries again.
        const [own, services] = await Promise.all([files ?? load(build, name), session(name === "full")]);
        files = own;
        const run = async () => {
          instance ??= await startInstance(createModule, files.wasm, files.app, false, services);
          return instance.call(data, services);
        };
        try {
          for (;;) {
            try {
              return await run();
            } catch (error) {
              if (!(error instanceof Waiting)) throw error;
              instance = undefined;
              await error.promise;
            }
          }
        } catch (error) {
          // Python can go on after an exception, but not after a sudden stop.
          if (!(error instanceof PythonError)) instance = undefined;
          throw error;
        } finally {
          // Tidy up when nobody waits.
          const done = instance;
          setTimeout(() => done?.reset());
        }
      },
    };
  };
  const builds = { small: keep(small, "small"), full: full && keep(full, "full") };
  let current = builds.small;
  let queue = Promise.resolve();

  const run = async (data) => {
    if (current === builds.small) {
      try {
        return { ...(await current.call(data)), full: false };
      } catch (error) {
        if (!(error instanceof MissingCode)) throw error;
        if (!builds.full) {
          if (names) error.addFunction(await names().catch(() => ({})));
          throw error;
        }
      }
    }
    const result = await builds.full.call(data);
    current = builds.full; // It is here now, and has everything.
    return { ...result, full: true };
  };
  /** @param data arguments in marshal format */
  const callRaw = (data) => {
    const result = queue.then(() => run(data));
    queue = result.catch(() => {});
    return result;
  };
  return {
    callRaw,
    /**
     * @param kwargs an object with the arguments of the entry function
     * @returns {Promise<string | Uint8Array>} what it returned
     */
    async call(kwargs) {
      const { text, bytes } = await callRaw(encode(kwargs));
      return text ? new TextDecoder().decode(bytes) : bytes;
    },
  };
}

/** Load a build from the folder at ``base``, a URL, in a browser. */
export async function loadPython(base, { full = true } = {}) {
  const url = (name) => new URL(name, base);
  const get = async (name) => {
    const response = await fetch(url(name));
    if (!response.ok) throw new Error(`${name}: ${response.status}`);
    return response;
  };
  const load = (wasm, app) => async () => {
    const [module, code] = await Promise.all([
      WebAssembly.compileStreaming(get(wasm)),
      app && get(app).then((response) => response.arrayBuffer()),
    ]);
    return { wasm: module, app: app && new Uint8Array(code) };
  };
  const glue = import(url("runtime.mjs"));
  const createModule = async (options) => (await glue).default(options);
  return createPython({
    createModule,
    small: load("runtime.wasm", "app.bin"),
    full: full ? load("full.wasm", "full.bin") : undefined,
    names: async () => (await get("names.json")).json(),
    session: async (full) => createSession?.(base, full),
  });
}
