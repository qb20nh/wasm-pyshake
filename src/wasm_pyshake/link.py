"""Link one WebAssembly file from the interpreter and C libraries.

It is the same for every program that uses these libraries.
"""

from __future__ import annotations

from pathlib import Path

from wasm_pyshake.blocks import instrument
from wasm_pyshake.recipes import Recipe, cpython
from wasm_pyshake.toolchain import COMMON, Toolchain

RUNTIME = Path(__file__).with_name("runtime")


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
    """The folder with ``whole.wasm``, ``runtime.mjs``, ``whole.map`` and ``marking.wasm``.

    It has every C module that there is, because code that no measurement ran can
    need any of them. ``marking.wasm`` also marks the blocks of code that run.
    """
    include = cpython.includes(interpreter)
    modules = cpython.modules(interpreter)
    archives: list[Path] = []
    for recipe in recipes:
        modules |= recipe.modules
        archives += recipe.compile(toolchain, include)
    archives += cpython.libraries(interpreter)
    table = module_table(modules)
    flags = [
        "-O3", *COMMON, "-lm", "--profiling-funcs",
        "-sMODULARIZE", "-sEXPORT_ES6", "-sENVIRONMENT=web,worker,node", "-sFILESYSTEM=0",
        "-sALLOW_MEMORY_GROWTH", "-sMAXIMUM_MEMORY=2GB", "-sSTACK_SIZE=5MB",
        "-sEXPORTED_FUNCTIONS=_malloc", "-sEXPORTED_RUNTIME_METHODS=HEAPU8",
    ]  # fmt: skip

    def build(folder: Path) -> None:
        (folder / "table.c").write_text(table)
        toolchain.run(
            "emcc", *flags, "-Wl,--emit-relocs", f"-Wl,-Map={folder / 'whole.map'}",
            *(f"-I{path}" for path in include), RUNTIME / "main.c", folder / "table.c", *archives,
            "-o", folder / "runtime.mjs", log="link",
        )  # fmt: skip
        (folder / "runtime.wasm").replace(folder / "whole.wasm")
        instrument(folder / "whole.wasm", folder / "marking.wasm")

    # The folders of the archives are named after what is in them.
    key = [*flags, table, (RUNTIME / "main.c").read_bytes(), *map(str, archives)]
    return toolchain.cached("whole", key, build)
