"""The command line."""

from __future__ import annotations

import argparse
import importlib
import json
import os
import shutil
import sys
from pathlib import Path

from wasm_pyshake.build import Settings, improve
from wasm_pyshake.entry import load_entry
from wasm_pyshake.inputs import Sampler
from wasm_pyshake.link import RUNTIME
from wasm_pyshake.recipes import Recipe, matplotlib, numpy, opencv, pandas, pillow, scipy, sklearn
from wasm_pyshake.report import FALLBACK, FIRST, write_report
from wasm_pyshake.script import bundle
from wasm_pyshake.small import SmallBuild
from wasm_pyshake.toolchain import Toolchain
from wasm_pyshake.verify import Corpus, check_deterministic
from wasm_pyshake.whole import build_whole, package_folder

RECIPES = {
    recipe.name: recipe
    for recipe in [numpy.RECIPE, opencv.RECIPE, pandas.RECIPE, pillow.RECIPE, scipy.RECIPE, sklearn.RECIPE, *matplotlib.RECIPES]
}


def parser() -> argparse.ArgumentParser:
    result = argparse.ArgumentParser(prog="wasm-pyshake", description=__doc__)
    commands = result.add_subparsers(required=True)
    build = commands.add_parser("build", help="build a program for WebAssembly")
    build.set_defaults(run=run_build)
    build.add_argument("entry", metavar="MODULE:FUNCTION", help="a function with an @entry decorator")
    build.add_argument("--path", type=Path, action="append", default=[], help="a folder with the program's modules")
    build.add_argument("--package", action="append", default=[], help="an installed package that it uses, by import name")
    build.add_argument("--out", type=Path, default=Path("dist"), help="where to put the result")
    build.add_argument("--mode", choices=["safe", "strip"], default="safe", help="safe: also write a full build, for calls that need more. strip: such calls fail")
    build.add_argument("--fuzz-seconds", type=float, default=60, help="how long to look for inputs in each round")
    build.add_argument("--samples", type=int, default=300, help="how many random inputs to check in each round")
    build.add_argument("--rounds", type=int, default=5, help="how often to build again for inputs that needed more code")
    build.add_argument("--exhaustive-limit", type=int, default=10_000, help="use every possible input if there are at most this many")
    build.add_argument("--insurance", type=int, default=10, help="keep functions whole that have at most this many unused blocks")
    build.add_argument("--exact", action="store_true", help="leave out all code that did not run, and all data that was not read. Smaller, but about half as fast, and more calls need the full build")
    build.add_argument("--browser", choices=["webp"], action="append", default=[], help="let the browser do this, instead of code in the build. webp: encoding images with Pillow. Faster, but animations get larger, and pixels can differ a little")
    build.add_argument("--corpus", type=Path, help="a folder with inputs to always use (default: corpus next to the program)")
    build.add_argument("--compare", metavar="MODULE:FUNCTION", help="takes two results, and tells if they are equal enough")
    default = os.environ.get("WASM_PYSHAKE_WORK", Path.home() / ".cache" / "wasm-pyshake")
    build.add_argument("--work", type=Path, default=default, help="a folder for downloads and libraries, which later builds use again")
    return result


def with_needs(names: list[str]) -> list[Recipe]:
    """The recipes with these names, after all others that they need."""
    found: dict[str, Recipe] = {}
    for name in names:
        if name in RECIPES:
            found |= {recipe.name: recipe for recipe in with_needs(list(RECIPES[name].needs))}
            found[name] = RECIPES[name]
    return list(found.values())


def run_build(options: argparse.Namespace) -> None:
    paths = [path.resolve() for path in options.path or [Path()]]
    entry = load_entry(options.entry, paths)
    same = None
    if options.compare:
        module, _, name = options.compare.partition(":")
        same = getattr(importlib.import_module(module), name)
    # A recipe is for all of a package, also if only a module of it is named.
    options.package = [top if (top := name.partition(".")[0]) in RECIPES else name for name in options.package]
    recipes = with_needs(options.package)
    folders = [package_folder(name) for name in options.package if name not in RECIPES]

    check_deterministic(options.entry, paths, Sampler(entry).varied(5))
    toolchain = Toolchain(options.work)
    build = toolchain.work / "builds" / options.entry.replace(":", "-")
    shutil.rmtree(build, ignore_errors=True)
    whole = build_whole(toolchain, entry, [*folders, *reversed(paths)], recipes, build)  # The last one counts.
    if options.browser:
        (build / "browser").touch()  # So that checks use it as well.
    small = SmallBuild(toolchain, whole, options.exact)
    settings = Settings(
        corpus=Corpus(options.corpus or Path(entry.function.__code__.co_filename).parent / "corpus"),
        seconds=options.fuzz_seconds,
        samples=options.samples,
        rounds=options.rounds,
        limit=options.exhaustive_limit,
        mode=options.mode,
        insurance=options.insurance,
        same=same,
        folders=[folder if isinstance(folder, Path) else folder[0] / folder[1] for folder in [*folders, *paths]],
    )
    result = improve(entry, small, settings)

    out = options.out
    out.mkdir(parents=True, exist_ok=True)
    for name in [*FIRST, *FALLBACK, *OLD]:
        (out / name).unlink(missing_ok=True)
        # A frozen program does not need its Python code any more.
        if (build / name).exists() and name != "files.json" and not (options.exact and name == "app.bin"):
            if not (options.mode == "strip" and name in ("full.wasm", "full.bin")):
                shutil.copyfile(build / name, out / name)
    services = write_services(out, "webp" in options.browser, whole.files, small.files)
    later = {'const glue = import(url("runtime.mjs"));\n': "", "await glue)": 'await import(url("runtime.mjs")))', 'load("runtime.wasm", "app.bin")': 'load("runtime.wasm")'}
    script = bundle(toolchain, RUNTIME / "python.js", {"services.js": services}, later if options.exact else {})
    (out / "python.js").write_text(script)
    shaken = small.shaken
    print()
    print(write_report(out, result, shaken.reflection, whole.absent, len(shaken.modules), small.audit(), options.exact), end="")


def write_services(out: Path, webp: bool, files: dict[str, Path], first: set[str]) -> str:
    """Write the data files of the packages. Returns services.js, which tells what the browser does.

    Args:
        first: files that measured inputs opened. Each call may need them.
    """
    shutil.rmtree(out / "files", ignore_errors=True)
    lines, sessions = [], []
    if files:
        for name, path in files.items():
            target = out / f"files{name}"
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(path, target)
        sizes = {name: path.stat().st_size for name, path in files.items()}
        (out / "files.json").write_text(json.dumps({"sizes": sizes, "first": sorted(first)}))
        lines.append('import { createSession as files } from "./files.js";')
        sessions.append("files(base)")
    if webp:
        lines.append('import { createSession as webp } from "./webp.js";')
        sessions.append("full ? undefined : webp()")
    if not sessions:
        return (RUNTIME / "services.js").read_text()
    lines.append('import { combine } from "./instance.js";')
    lines.append(f"export const createSession = (base, full) => combine([{', '.join(sessions)}]);")
    return "\n".join(lines) + "\n"


# Files that earlier versions wrote.
OLD = ["names.json", "instance.js", "exact.js", "marshal.js", "services.js", "webp.js", "files.js"]


def main() -> None:
    sys.stdout.reconfigure(line_buffering=True)
    options = parser().parse_args()
    # There is one thread in WebAssembly too. Those of OpenMP, which scikit-learn uses, do
    # not survive a fork, so working out what to expect would never end.
    os.environ["OMP_NUM_THREADS"] = "1"
    options.run(options)
