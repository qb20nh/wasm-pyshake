"""Build everything that a program could need: the start of every smaller build."""

from __future__ import annotations

import ast
import importlib.util
import json
import sys
from collections.abc import Iterable
from dataclasses import dataclass, field
from pathlib import Path

from wasm_pyshake.bundle import host_c_modules, pack, read_files, read_sources
from wasm_pyshake.entry import Entry
from wasm_pyshake.link import link
from wasm_pyshake.recipes import Recipe, cpython, names_in_folder, zlib
from wasm_pyshake.shake import Shaken, shake
from wasm_pyshake.toolchain import Toolchain

# Takes the place of the modules that describe the inputs, which a build does
# not have. Code at the top of a program's module may still build strategies.
ANYTHING = """
class Anything:
    def __call__(self, *args, **kwargs): return self
    __getattr__ = __getitem__ = __or__ = __ror__ = __call__
anything = Anything()
def __getattr__(name):
    if name.startswith("__"): raise AttributeError(name)
    return anything
"""
OWN_STAND_INS = {
    "wasm_pyshake": "from wasm_pyshake.entry import entry",
    "wasm_pyshake.entry": "def entry(**strategies): return lambda function: function",
}


def stand_ins(trees: Iterable[ast.Module]) -> dict[str, str]:
    """Code for all modules of Hypothesis that a program can import, and for this package."""
    names = {"hypothesis", "hypothesis.strategies"}
    for tree in trees:
        for node in ast.walk(tree):
            match node:
                case ast.Import(names=aliases):
                    names.update(alias.name for alias in aliases)
                case ast.ImportFrom(module=str(name), level=0, names=aliases):
                    names.update([name, *(f"{name}.{alias.name}" for alias in aliases if name == "hypothesis.extra")])
    parts = [name.split(".") for name in names if name.split(".")[0] == "hypothesis"]
    return dict.fromkeys(sorted(".".join(part[: i + 1]) for part in parts for i in range(len(part))), ANYTHING) | OWN_STAND_INS


def package_folder(name: str) -> tuple[Path, str]:
    """The folder from which Python imports an installed package, and the path of it in there.

    For ``package.module`` this is all of ``package``, which Python loads first. Some packages
    share a folder that is none itself, and then only the one with this name counts.
    """
    parts = name.split(".")
    try:
        found = importlib.util.find_spec(name)
    except ModuleNotFoundError:
        found = None
    if found is None or not found.origin:
        sys.exit(f"There is no installed package named {name}")
    specs = (importlib.util.find_spec(".".join(parts[: i + 1])) for i in range(len(parts)))
    depth, spec = next((i, spec) for i, spec in enumerate(specs) if spec.origin)
    path = Path(spec.origin)
    folder = path.parents[depth + (path.name == "__init__.py")]
    name = "/".join(parts[: depth + 1])
    compiled = [*(folder / name).rglob("*.so"), *(folder / name).rglob("*.pyd")]
    if compiled:
        print(f"{name} has compiled modules without a recipe, such as {compiled[0].name}")
    return folder, name


@dataclass
class Whole:
    """A finished build, and what it takes to make its Python code smaller."""

    folder: Path
    entry: tuple[str, str]
    sources: dict[str, str]
    packages: set[str]
    c_modules: dict[str, set[str] | None]
    c_names: set[str]
    shaken: Shaken
    absent: set[str]
    files: dict[str, Path] = field(default_factory=dict)


def build_whole(
    toolchain: Toolchain, entry: Entry, paths: list[Path | tuple[Path, str]], recipes: list[Recipe], out: Path
) -> Whole:
    """Write ``whole.wasm``, ``runtime.mjs``, ``app.bin`` and ``full.bin`` to ``out``."""
    out.mkdir(parents=True, exist_ok=True)
    recipes = [zlib.RECIPE, *recipes]
    folders = [cpython.source(toolchain) / "Lib", *(recipe.python(toolchain) for recipe in recipes)]
    sources, packages = read_sources([*folders, *paths])
    start = (entry.module, entry.name)
    interpreter = cpython.build(toolchain)
    names = host_c_modules()
    c_modules: dict[str, set[str] | None] = {
        name: names.get(name) for name in cpython.modules(interpreter)
    }
    for recipe in recipes:
        c_modules |= {name: names.get(name) for name in recipe.modules}
    c_names = set().union(
        *(names_in_folder(interpreter / "source" / part) for part in ("Python", "Objects", "Modules")),
        *(names_in_folder(recipe.python(toolchain)) for recipe in recipes),
    )
    shaken = shake([start], sources, packages, c_modules, c_names)
    (out / "app.bin").write_bytes(pack(start, shaken.modules, shaken.packages, shaken.removed))
    (out / "full.bin").write_bytes(pack_all(start, sources, packages))
    linked = link(toolchain, interpreter, recipes)
    for path in linked.iterdir():
        if path.suffix in (".wasm", ".mjs", ".map", ".json"):
            (out / path.name).unlink(missing_ok=True)
            (out / path.name).symlink_to(path)
    files = read_files([*paths, *zip(folders[1:], (recipe.name for recipe in recipes), strict=True)])
    if files:
        known = {name: {"size": path.stat().st_size, "from": str(path.resolve())} for name, path in files.items()}
        (out / "known-files.json").write_text(json.dumps(known))
    absent = shaken.c_modules - c_modules.keys()
    return Whole(out, start, sources, packages, c_modules, c_names, shaken, absent, files)


def pack_all(entry: tuple[str, str], sources: dict[str, str], packages: set[str]) -> bytes:
    trees = {}
    for name, text in sources.items():
        try:
            trees[name] = ast.parse(text)
        except SyntaxError:
            print(f"Leaving out {name}, which is not valid Python", file=sys.stderr)
    others = stand_ins(trees.values())
    return pack(entry, trees | {name: ast.parse(text) for name, text in others.items()}, packages | others.keys())
