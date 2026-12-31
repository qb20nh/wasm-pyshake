"""Python's module ``zlib``, with the library of that name. Every build can use it."""

from __future__ import annotations

from pathlib import Path

from wasm_pyshake.recipes import Recipe, cpython
from wasm_pyshake.toolchain import GITHUB, Toolchain

ZLIB = (
    "zlib-1.3.1",
    "17e88863f3600672ab49182f217281b6fc4d3c762bde361935e436a95214d05c",
    f"{GITHUB}/madler/zlib/archive/refs/tags/v1.3.1.tar.gz",
)
# The other files read and write files.
LIBRARY = "adler32 compress crc32 deflate infback inffast inflate inftrees trees uncompr zutil".split()


def compile_zlib(toolchain: Toolchain, include: list[Path]) -> list[Path]:
    library = toolchain.fetch(*ZLIB)
    python = cpython.source(toolchain)
    # Only what the module needs of Python's source, as all of it is part of the cache's key.
    names = ["zlibmodule.c", "clinic/zlibmodule.c.h"]
    texts = [(python / "Modules" / name).read_bytes() for name in names]

    def copy(folder: Path) -> None:
        (folder / "clinic").mkdir()
        for name, text in zip(names, texts, strict=True):
            (folder / name).write_bytes(text)

    source = toolchain.cached("zlib-module", texts, copy)
    flags = ["-O3", "-DNDEBUG", "-DPy_BUILD_CORE_MODULE", *(f"-I{path}" for path in include), f"-I{library}"]
    internal = [f"-I{path / 'internal'}" for path in include if (path / "internal").exists()]
    module = toolchain.compile("zlib-module", [*flags, *internal], [source / "zlibmodule.c"], source)
    return [module, toolchain.compile("zlib", ["-O3"], [library / f"{name}.c" for name in LIBRARY], library)]


def no_python(toolchain: Toolchain) -> Path:
    return toolchain.cached("nothing", [], lambda folder: None)


RECIPE = Recipe(name="zlib", modules={"zlib": "PyInit_zlib"}, python=no_python, compile=compile_zlib)
