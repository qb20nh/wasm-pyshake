"""Collect Python sources and pack modules into the file that the runtime reads."""

from __future__ import annotations

import ast
import importlib.util
import marshal
import struct
import sys
from collections.abc import Set
from pathlib import Path
from types import CodeType

from wasm_pyshake.shake import IMPORTLIB, for_large_trees, is_standard

# Folders of the standard library that no program needs.
IGNORED = {"test", "idlelib", "site-packages", "lib-dynload", "turtledemo", "ensurepip", "config"}


def read_sources(folders: list[Path | tuple[Path, str]]) -> tuple[dict[str, str], set[str]]:
    """The text of every module below ``folders``, and which ones are packages.

    A module in a later folder replaces one with the same name. A folder can come
    with the name of the only package or module to read from it.
    """
    sources: dict[str, str] = {}
    packages: set[str] = set()
    for item in folders:
        folder, only = item if isinstance(item, tuple) else (item, None)
        paths = folder.rglob("*.py")
        if only:
            paths = [*folder.glob(f"{only}.py"), *(folder / only).rglob("*.py")]
        # Python takes a package before a module with the same name.
        for path in sorted(paths, key=lambda path: (path.name == "__init__.py", path)):
            parts = path.relative_to(folder).with_suffix("").parts
            if parts[0] in IGNORED or any("." in part for part in parts):
                continue
            name = ".".join(parts).removesuffix(".__init__")
            try:
                # A file can name its encoding, or begin with a mark for it.
                sources[name] = importlib.util.decode_source(path.read_bytes())
            except (LookupError, SyntaxError, UnicodeDecodeError):
                continue  # Python cannot read it either, such as some tests in the standard library.
            packages.discard(name)
            if path.name == "__init__.py":
                packages.add(name)
        if "importlib._bootstrap" in sources:
            sources[IMPORTLIB] = sources["importlib._bootstrap"]
            # Python was built without this name for the module.
            sources["zipimport"] = sources["zipimport"].replace(
                "_frozen_importlib_external", "importlib._bootstrap_external"
            )
            for path in STAND_INS.glob("*.py"):
                sources[path.stem] = path.read_text("utf-8")
            # How Python was built is not known, and has no use here.
            sources["_sysconfigdata__emscripten_wasm32-emscripten"] = "build_time_vars = {}"
    # A folder without __init__.py is a package as well, with nothing in it.
    for name in list(sources):
        while name := name.rpartition(".")[0]:
            if name not in packages and not sources.get(name):
                sources[name] = ""
                packages.add(name)
    return sources, packages


# Python modules for C modules that a build cannot have.
STAND_INS = Path(__file__).parent / "modules"
# Where the files of packages seem to be.
LIBRARY = "/lib"
# These are not data.
CODE = {".py", ".pyc", ".pyi", ".pyx", ".pxd", ".so", ".pyd", ".c", ".h", ".cpp", ".hpp", ".a"}


def read_files(folders: list[Path | tuple[Path, str]]) -> dict[str, Path]:
    """The data files of packages, by the path that programs see.

    Only of packages, and not of the folders with the program itself. Those can have
    files that nobody meant to publish.
    """
    files = {}
    for folder, only in (item for item in folders if isinstance(item, tuple)):
        for path in sorted((folder / only).rglob("*")):
            parts = path.relative_to(folder).parts
            hidden = any(part.startswith(".") or part in ("tests", "__pycache__") for part in parts)
            if path.is_file() and path.suffix not in CODE and not hidden:
                files["/".join([LIBRARY, *parts])] = path
    return files


def looked_at(modules: dict[str, ast.Module]) -> set[str]:
    """Which of ``__file__`` and ``__path__`` a program asks other modules for."""
    return {
        node.attr
        for name, tree in modules.items()
        if not is_standard(name)
        for node in ast.walk(tree)
        if isinstance(node, ast.Attribute) and node.attr in ("__file__", "__path__")
    }


def add_place(tree: ast.Module, name: str, is_package: bool, asked: Set[str]) -> None:
    """Set ``__file__`` and ``__path__`` if the module, or another one, looks at them.

    Those of Python itself have no files to look for, and some take other paths then.
    """
    if is_standard(name):
        return
    asked = asked | {node.id for node in ast.walk(tree) if isinstance(node, ast.Name)}
    folder = "/".join([LIBRARY, *name.split(".")])
    lines = []
    if "__file__" in asked:
        lines.append(f"__file__ = {f'{folder}/__init__.py' if is_package else f'{folder}.py'!r}")
    if "__path__" in asked and is_package:
        lines.append(f"__path__ = [{folder!r}]")
    start = 0
    for item in tree.body:
        text = start == 0 and isinstance(item, ast.Expr) and isinstance(item.value, ast.Constant)
        if not text and not (isinstance(item, ast.ImportFrom) and item.module == "__future__"):
            break
        start += 1
    tree.body[start:start] = ast.parse("\n".join(lines)).body


# Names that every module has, so they say nothing about it.
EVERY_MODULE = {"__doc__", "__file__", "__loader__", "__name__", "__package__", "__spec__"}


def host_c_modules() -> dict[str, set[str]]:
    """The names in each C module of the Python that runs this tool."""
    names = {name for name in sys.stdlib_module_names if name not in ("antigravity", "this")}
    modules = {}
    for name in sorted(names):
        try:
            spec = importlib.util.find_spec(name)
        except (ImportError, ValueError):
            continue
        if spec and spec.origin and not spec.origin.endswith((".py", ".pyc")) and spec.origin != "frozen":
            modules[name] = set(dir(importlib.import_module(name))) - EVERY_MODULE
    return modules


# What a module uses to find out about line numbers.
LINE_READERS = {
    "co_firstlineno", "co_lines", "co_positions", "currentframe", "extract_stack", "extract_tb", "f_lineno",
    "getframeinfo", "getinnerframes", "getouterframes", "tb_lineno", "walk_stack", "walk_tb",
}  # fmt: skip


def reads_lines(tree: ast.Module) -> bool:
    """Whether a module looks at line numbers. Most often that is about its own ones."""
    return any(
        getattr(node, name, None) in LINE_READERS
        for node in ast.walk(tree)
        for name in {ast.Name: ("id",), ast.Attribute: ("attr",), ast.alias: ("name",)}.get(type(node), ())
    )


def without_line_tables(code: CodeType) -> CodeType:
    """Tracebacks do without line numbers: they are not worth their size."""
    constants = tuple(
        without_line_tables(item) if isinstance(item, CodeType) else item for item in code.co_consts
    )
    return code.replace(co_consts=constants, co_linetable=b"")


@for_large_trees
def pack(
    entry: tuple[str, str],
    modules: dict[str, ast.Module],
    packages: Set[str],
    removed: Set[str] = frozenset(),
    absent: Set[str] = frozenset(),
    lines: bool = False,
) -> bytes:
    """All modules in one file, which main.c reads. ``lines`` keeps line numbers.

    It has the module and name of the entry function, and a filter of the
    ``removed`` names, which does not have the ``absent`` ones by accident. Then follow the number of modules, and for each a name, its code size (negative for a
    package) and its code. Numbers have four bytes.
    """
    result = b"".join(name.encode() + b"\0" for name in entry)
    result += bloom(removed, absent) + struct.pack("<i", len(modules))
    asked = looked_at(modules)
    for name, tree in modules.items():
        add_place(tree, name, name in packages, asked)
        code = compile(tree, name, "exec", dont_inherit=True, optimize=0)
        data = marshal.dumps(code if lines or reads_lines(tree) else without_line_tables(code))
        size = -len(data) if name in packages else len(data)
        result += name.encode() + b"\0" + struct.pack("<i", size) + data
    return result


def unpack(data: bytes) -> list[tuple[str, bool, bytes]]:
    modules = []
    start = data.index(0, data.index(0) + 1) + 1
    (bits,) = struct.unpack_from("<I", data, start)
    position = start + 8 + (bits + 7) // 8 + 4
    while position < len(data):
        end = data.index(0, position)
        (size,) = struct.unpack_from("<i", data, end + 1)
        name, start = data[position:end].decode(), end + 5
        position = start + abs(size)
        modules.append((name, size < 0, data[start:position]))
    return modules


# How many bits the filter of names has for each name, and sets for each.
BITS_PER_NAME = 10
HASHES = 7


def places(name: str, bits: int, salt: int) -> list[int]:
    first = fnv1a(name.encode("utf-8", "surrogatepass"), 0x811C9DC5 + salt)
    step = fnv1a(name.encode("utf-8", "surrogatepass"), 0x01000193 + salt) | 1
    return [(first + i * step) % 2**32 % bits for i in range(HASHES)]


def fnv1a(data: bytes, value: int) -> int:
    for byte in data:
        value = (value ^ byte) * 0x01000193 % 2**32
    return value


def bloom(names: Set[str], absent: Set[str] = frozenset()) -> bytes:
    """A small filter that knows all ``names``, and wrongly about 1% of others.

    None of the others are in ``absent``. It has the number of bits and a number
    that changes all places, each in four bytes, then the bits. main.c reads it.
    """
    bits = len(names) * BITS_PER_NAME
    for salt in range(1000):
        table = bytearray((bits + 7) // 8)
        for name in names:
            for place in places(name, bits, salt):
                table[place // 8] |= 1 << place % 8
        result = struct.pack("<II", bits, salt) + table
        if not any(bloom_has(result, name) for name in absent - names):
            return result
    raise ValueError(f"No filter leaves out all of {len(absent)} names")


def bloom_has(data: bytes, name: str) -> bool:
    bits, salt = struct.unpack_from("<II", data)
    return bits > 0 and all(data[8 + p // 8] >> p % 8 & 1 for p in places(name, bits, salt))
