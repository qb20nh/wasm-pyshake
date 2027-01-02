// Gives a program the data files of its packages, such as fonts. It can only read them.
//
// A file is fetched when the program first opens it. Its call stops for that, and then
// runs again, see webp.js.
import { Waiting } from "./instance.js";

/** What every folder has in it. ``sizes`` has the size of each file by its path. */
export function foldersOf(sizes) {
  const folders = new Map([["/", new Set()]]);
  for (const path of Object.keys(sizes)) {
    for (let at = path.lastIndexOf("/"), inner = path; at >= 0; inner = inner.slice(0, at), at = inner.lastIndexOf("/")) {
      const folder = inner.slice(0, at) || "/";
      const known = folders.has(folder);
      if (!known) folders.set(folder, new Set());
      folders.get(folder).add(inner.slice(at + 1));
      if (known) break;
    }
  }
  return new Map([...folders].map(([folder, names]) => [folder, [...names].sort()]));
}

/** The path without ``.`` and ``..``, and without slashes that mean nothing. */
export function plainPath(path) {
  const parts = [];
  for (const part of path.split("/")) {
    if (part === "..") parts.pop();
    else if (part && part !== ".") parts.push(part);
  }
  return `/${parts.join("/")}`;
}

/**
 * @param {Object<string, number>} sizes the size of each file by its path
 * @param {(path: string) => Promise<Uint8Array>} load gets a file
 * @returns a function that makes what C code calls, for one call of the program. All
 *   of them share the files that were loaded.
 */
export function fileStore(sizes, load) {
  const folders = foldersOf(sizes);
  const loaded = new Map();
  const opened = new Set();
  const get = async (path) => {
    const bytes = await load(path);
    if (bytes.length !== sizes[path]) throw new Error(`${path} has ${bytes.length} bytes instead of ${sizes[path]}`);
    loaded.set(path, bytes);
  };
  const session = () => {
    let memory;
    const text = (address) => {
      const bytes = new Uint8Array(memory());
      return plainPath(new TextDecoder().decode(bytes.slice(address, bytes.indexOf(0, address))));
    };
    return {
      begin(getMemory) {
        memory = getMemory;
      },
      imports: {
        /** The size of a file, -1 if there is none, and -2 for a folder. */
        file_size(path) {
          const name = text(path);
          return folders.has(name) ? -2 : Object.hasOwn(sizes, name) ? sizes[name] : -1;
        },
        file_take(path, target) {
          const name = text(path);
          opened.add(name);
          if (!loaded.has(name)) throw new Waiting(get(name));
          new Uint8Array(memory()).set(loaded.get(name), target);
        },
        /** Write the name at this place in a folder. Returns its length, or -1 after the last. */
        file_name(path, place, target, size) {
          const name = folders.get(text(path))?.[place];
          if (name === undefined) return -1;
          const bytes = new TextEncoder().encode(`${name}\0`);
          if (bytes.length > size) throw new Error(`The name ${name} is too long`);
          new Uint8Array(memory()).set(bytes, target);
          return bytes.length - 1;
        },
      },
    };
  };
  /** Get these at once, instead of when a call needs them. */
  session.preload = (paths) => Promise.all(paths.map(get));
  /** What the program looked into so far. */
  session.opened = opened;
  return session;
}

const stores = new Map();
/** What services.js gives to builds with files. ``base`` is the URL of the build. */
export async function createSession(base) {
  const key = String(base);
  if (!stores.has(key)) {
    const get = async (name) => {
      const response = await fetch(new URL(name, base));
      if (!response.ok) throw new Error(`${name}: ${response.status}`);
      return response;
    };
    const make = async () => {
      const { sizes, first } = await (await get("files.json")).json();
      const load = async (path) => new Uint8Array(await (await get(`files${path.split("/").map(encodeURIComponent).join("/")}`)).arrayBuffer());
      const store = fileStore(sizes, load);
      await store.preload(first);
      return store;
    };
    stores.set(key, make());
    stores.get(key).catch(() => stores.delete(key)); // The next call tries again.
  }
  return (await stores.get(key))();
}
