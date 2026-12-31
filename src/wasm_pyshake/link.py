"""Link one WebAssembly file from the interpreter and C libraries.

It is the same for every program that uses these libraries.
"""

from __future__ import annotations

import json
import shutil
from pathlib import Path

from wasm_pyshake.blocks import constants
from wasm_pyshake.recipes import Recipe, cpython
from wasm_pyshake.toolchain import COMMON, Toolchain

RUNTIME = Path(__file__).with_name("runtime")
STACK = 5 << 20
MOVE = 1 << 16


def module_table(modules: dict[str, str]) -> str:
    """C code with the start function of every C module."""
    # ``builtins`` and ``sys`` have none: they are always there.
    starts = sorted({start for start in modules.values() if start != "NULL"})
    lines = ["#include <Python.h>"]
    lines += [f"extern PyObject *{start}(void);" for start in starts]
    lines += ["struct _inittab _PyImport_Inittab[] = {"]
    lines += [f'    {{"{name}", {start}}},' for name, start in sorted(modules.items())]
    lines += ["    {0, 0},", "};"]
    return "\n".join(lines) + "\n"


def link(toolchain: Toolchain, interpreter: Path, recipes: list[Recipe]) -> Path:
    """The folder with ``whole.wasm``, ``runtime.mjs`` and what goes with them.

    It has every C module that there is, because code that no measurement ran can
    need any of them. ``whole.map`` tells where the data is, and ``plain.json`` has
    the numbers in the code that are certainly not addresses.
    """
    include = cpython.includes(toolchain, interpreter)
    modules = cpython.modules(interpreter)
    archives: list[Path] = []
    for recipe in recipes:
        modules |= recipe.modules
        archives += recipe.compile(toolchain, include)
    archives += cpython.libraries(interpreter)
    table = module_table(modules)
    extra = sorted({flag for recipe in recipes for flag in recipe.link})
    code = [RUNTIME / "main.c", RUNTIME / "system.c", RUNTIME / "files.c"]
    library = RUNTIME / "services.lib.js"
    flags = [
        "-O3", *COMMON, "-lm", "--profiling-funcs",
        "-sMODULARIZE", "-sEXPORT_ES6", "-sENVIRONMENT=web,worker,node", "-sFILESYSTEM=0",
        "-sALLOW_MEMORY_GROWTH", "-sMAXIMUM_MEMORY=2GB",
        "-sEXPORTED_FUNCTIONS=_malloc", "-sEXPORTED_RUNTIME_METHODS=HEAPU8", f"--js-library={library}", *extra,
    ]  # fmt: skip

    # With the stack first, all data is above 5 MB, where few ordinary numbers are.
    flags += ["-Wl,--stack-first"]

    def build(folder: Path) -> None:
        (folder / "table.c").write_text(table)
        (folder / "moved").mkdir()

        def one(target: Path, stack: int) -> None:
            toolchain.run(
                "emcc", *flags, f"-sSTACK_SIZE={stack}",
                "-Wl,--emit-relocs", f"-Wl,-Map={target / 'whole.map'}",
                *(f"-I{path}" for path in include), *code, folder / "table.c", *archives,
                "-o", target / "runtime.mjs", log=f"link-{target.name}",
            )  # fmt: skip

        one(folder, STACK)
        # The same again, with all data moved up. An address in the code moves too,
        # but an ordinary number does not.
        one(folder / "moved", STACK + MOVE)
        (folder / "runtime.wasm").replace(folder / "whole.wasm")
        moved = set(constants(folder / "moved" / "runtime.wasm"))
        plain = [
            number
            for number in constants(folder / "whole.wasm")
            if number in moved and (number + MOVE) % 2**32 not in moved
        ]
        (folder / "plain.json").write_text(json.dumps(plain))
        shutil.rmtree(folder / "moved")

    # The folders of the archives are named after what is in them.
    key = [*flags, f"{STACK} {MOVE}", table, *(path.read_bytes() for path in [*code, library, RUNTIME / "services.h"]), *map(str, archives)]
    return toolchain.cached("whole", key, build)
