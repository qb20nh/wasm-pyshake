"""Link one WebAssembly file from the interpreter, C libraries and a program."""

from __future__ import annotations

import json
from pathlib import Path

from wasm_pyshake.recipes import Recipe, cpython
from wasm_pyshake.toolchain import COMMON, Toolchain

RUNTIME = Path(__file__).with_name("runtime")

def program_source(module: str, function: str, modules: dict[str, str]) -> str:
    """C code with what main.c must know about the program."""
    # ``builtins`` and ``sys`` have no start function: they are always there.
    starts = sorted({start for start in modules.values() if start != "NULL"})
    lines = ["#include <Python.h>"]
    lines += [f"extern PyObject *{start}(void);" for start in starts]
    lines += ["struct _inittab _PyImport_Inittab[] = {"]
    lines += [f'    {{"{name}", {start}}},' for name, start in sorted(modules.items())]
    lines += ["    {0, 0},", "};"]
    lines += [f"const char pyshake_module[] = {json.dumps(module)};"]
    lines += [f"const char pyshake_function[] = {json.dumps(function)};"]
    return "\n".join(lines) + "\n"


def link(
    toolchain: Toolchain,
    interpreter: Path,
    recipes: list[Recipe],
    entry: tuple[str, str],
    used: set[str],
    out: Path,
) -> set[str]:
    """Write ``whole.wasm`` and ``runtime.mjs`` to ``out``.

    It has every C module that there is, because code that no measurement ran can
    need any of them. Returns those that the program imports but that are missing.
    """
    include = cpython.includes(interpreter)
    available = cpython.modules(interpreter)
    archives: list[Path] = []
    for recipe in recipes:
        available |= recipe.modules
        archives += recipe.compile(toolchain, include)
    out.mkdir(parents=True, exist_ok=True)
    program = out / "program.c"
    program.write_text(program_source(*entry, available))
    toolchain.run(
        "emcc", "-O3", *COMMON, *(f"-I{path}" for path in include),
        RUNTIME / "main.c", program, *archives, *cpython.libraries(interpreter),
        "-o", out / "runtime.mjs", "-lm", "--profiling-funcs",
        "-Wl,--emit-relocs", f"-Wl,-Map={out / 'whole.map'}",
        "-sMODULARIZE", "-sEXPORT_ES6", "-sENVIRONMENT=web,worker,node", "-sFILESYSTEM=0",
        "-sALLOW_MEMORY_GROWTH", "-sMAXIMUM_MEMORY=2GB", "-sSTACK_SIZE=5MB",
        "-sEXPORTED_FUNCTIONS=_malloc", "-sEXPORTED_RUNTIME_METHODS=HEAPU8",
        log="link",
    )  # fmt: skip
    (out / "runtime.wasm").replace(out / "whole.wasm")
    program.unlink()
    return used - available.keys()
