import assert from "node:assert/strict";
import { test } from "node:test";
import { createSession, fileStore, foldersOf, plainPath } from "../../src/wasm_pyshake/runtime/files.js";
import { Waiting } from "../../src/wasm_pyshake/runtime/instance.js";

const SIZES = { "/lib/a/one.txt": 3, "/lib/a/b/two.txt": 1, "/lib/c.txt": 0 };

test("folders have their files and folders", () => {
  assert.deepEqual(Object.fromEntries(foldersOf(SIZES)), {
    "/": ["lib"], "/lib": ["a", "c.txt"], "/lib/a": ["b", "one.txt"], "/lib/a/b": ["two.txt"],
  });
});

test("paths lose what means nothing", () => {
  assert.deepEqual(["/a//b/", "a/./b", "/a/x/../b", "/../..", "."].map(plainPath), ["/a/b", "/a/b", "/a/b", "/", "/"]);
});

const setUp = (load) => {
  const memory = new Uint8Array(200);
  const store = fileStore(SIZES, load);
  const session = store();
  session.begin(() => memory.buffer);
  const at = (path) => (memory.fill(0, 0, 100), memory.set(new TextEncoder().encode(path)), 0);
  return { memory, store, at, ...session.imports };
};

test("a file is fetched once, when it is first opened", async () => {
  const asked = [];
  const { memory, at, file_size, file_take } = setUp(async (path) => (asked.push(path), Uint8Array.of(7, 8, 9)));
  assert.deepEqual([file_size(at("/lib/a/one.txt")), file_size(at("/lib/a")), file_size(at("/no")), file_size(at("/constructor"))], [3, -2, -1, -1]);
  let waiting;
  assert.throws(() => file_take(at("/lib/a/one.txt"), 100), (error) => ((waiting = error), error instanceof Waiting));
  await waiting.promise;
  file_take(at("/lib/a/../a/one.txt"), 100);
  assert.deepEqual([...memory.slice(100, 103)], [7, 8, 9]);
  assert.deepEqual(asked, ["/lib/a/one.txt"]);
});

test("a file with another size than the build had is refused", async () => {
  const { store } = setUp(async () => Uint8Array.of(1));
  await assert.rejects(store.preload(["/lib/a/one.txt"]), /has 1 bytes instead of 3/);
});

test("names in a folder come one by one", () => {
  const { memory, at, file_name } = setUp();
  assert.equal(file_name(at("/lib/a"), 1, 100, 50), 7);
  assert.equal(new TextDecoder().decode(memory.slice(100, 108)), "one.txt\0");
  assert.equal(file_name(at("/lib/a"), 2, 100, 50), -1);
});

test("files can have any name", async (context) => {
  const asked = [];
  const path = "/lib/a b/x#1?%41.txt";
  context.mock.method(globalThis, "fetch", async (url) => {
    asked.push(url.href);
    return new Response(url.href.endsWith("files.json") ? JSON.stringify({ sizes: { [path]: 1 }, first: [path] }) : "x");
  });
  await createSession("https://example.com/dist/");
  const { pathname, search, hash } = new URL(asked[1]);
  assert.deepEqual([decodeURIComponent(pathname), search, hash], [`/dist/files${path}`, "", ""]);
});
