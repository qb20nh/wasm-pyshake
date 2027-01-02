// For Emscripten: C functions that instance.js has, see webp.js and files.js.
addToLibrary({
  // The same everywhere: the language of a browser and the address of a page would
  // otherwise move all that the program has in memory.
  $getEnvStrings: () => ["HOME=/", "LANG=C.UTF-8", "PATH=/", "PWD=/"],
  $getEnvStrings__deps: [],
  webp_start: (width, height) => Module["services"]["webp_start"](width, height),
  webp_frame: (pixels, time, quality) => Module["services"]["webp_frame"](pixels, time, quality),
  webp_finish: (end, loop, background, still) => Module["services"]["webp_finish"](end, loop, background, still),
  webp_take: (target) => Module["services"]["webp_take"](target),
  file_size: (path) => Module["services"]["file_size"](path),
  file_take: (path, target) => Module["services"]["file_take"](path, target),
  file_name: (path, place, target, size) => Module["services"]["file_name"](path, place, target, size),
});
