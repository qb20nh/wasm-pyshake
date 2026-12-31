"""Builds packages that come with their own Meson files, such as NumPy.

Meson runs as it would for any other machine, with two changes. The compiler gets the
headers of the Python in the build, instead of those of the Python that runs Meson. And
extension modules do not become shared libraries: what would go into one is written
down, and goes into an archive for the only link that there is.
"""

from __future__ import annotations

import os
import shlex
import shutil
import sys
from pathlib import Path

from wasm_pyshake.toolchain import COMMON, Toolchain

COMPILER = '''#!{python}
import os, sys
tool, flags, include = {tool!r}, {flags!r}, {include!r}
arguments = [a for a in sys.argv[1:] if not (a.startswith(("-I", "-isystem")) and "/include/python3." in a)]
# There are no threads, and what they need is not supported.
arguments = [a for a in arguments if a != "-pthread"]
# These are for the Python that runs Meson. The sizes of types are other ones here.
arguments = [a for a in arguments if not a.endswith("site-packages/numpy/_core/include")]
if "-shared" in arguments:
    target = arguments[arguments.index("-o") + 1]
    parts = [os.path.abspath(a) for a in arguments if a.endswith((".o", ".a")) and a != target]
    with open(target, "w") as file:
        file.write("\\n".join(parts))
else:
    os.execvp(tool, [tool, *flags, *arguments, *include])
'''


def build(
    toolchain: Toolchain,
    name: str,
    source: Path,
    include: list[Path],
    options: list[str],
    skip: tuple[str, ...] = (),
    script: Path | None = None,
    tools: tuple[str, ...] = (),
) -> Path:
    """A folder with ``lib.a``, and in ``python`` and ``include`` the files that Meson made.

    Args:
        options: for ``meson setup``
        skip: words in the names of extension modules that are not wanted
        script: the package's own version of Meson, if it has one
        tools: other programs that the build runs, which come with this Python
    """

    def make(folder: Path) -> None:
        own = folder / "tools"
        own.mkdir()
        found = {}
        for tool in ("meson", "ninja", "cython", *tools):
            path = shutil.which(tool, path=os.pathsep.join([str(Path(sys.executable).parent), os.environ["PATH"]]))
            if not path:
                sys.exit(f"Building {name} needs {tool}: install wasm-pyshake[{name}]")
            found[tool] = path
        for tool, extra in (("emcc", []), ("em++", ["-fwasm-exceptions"])):
            text = COMPILER.format(
                python=sys.executable, tool=tool, flags=[*COMMON, *extra], include=[f"-I{path}" for path in include]
            )
            (own / tool).write_text(text)
            (own / tool).chmod(0o755)
        others = "\n".join(f"{tool} = '{found[tool]}'" for tool in tools)
        (folder / "cross.ini").write_text(f"""
[binaries]
c = '{own / "emcc"}'
cpp = '{own / "em++"}'
ar = 'emar'
python = '{sys.executable}'
cython = '{found["cython"]}'
{others}
[host_machine]
system = 'emscripten'
cpu_family = 'wasm32'
cpu = 'wasm32'
endian = 'little'
[properties]
needs_exe_wrapper = true
skip_sanity_check = true
longdouble_format = 'IEEE_QUAD_LE'
""")
        meson = [sys.executable, script] if script else [found["meson"]]
        work = folder / "build"
        path = os.pathsep.join([str(Path(found["ninja"]).parent), toolchain.environment["PATH"]])
        toolchain.run(
            *meson, "setup", work, source, "--cross-file", folder / "cross.ini", "--buildtype=release", *options,
            log=f"{name}-setup", PATH=path,
        )  # fmt: skip
        toolchain.run(found["ninja"], "-C", work, "-t", "targets", "all", log=f"{name}-targets", PATH=path)
        lines = (toolchain.work / f"{name}-targets.log").read_text().splitlines()
        targets = {line.partition(":")[0] for line in lines if ".so:" in line}
        targets = {t for t in targets if ".so.p/" not in t and not any(word in t for word in skip)}
        toolchain.run(found["ninja"], "-C", work, *sorted(targets), log=f"{name}-build", PATH=path)
        parts = {part: None for target in sorted(targets) for part in (work / target).read_text().split("\n")}
        archive(toolchain, name, list(map(Path, parts)), folder / "lib.a")
        for file in [*work.rglob("*.py"), *work.rglob("*.h")]:
            if not any(part.startswith("meson-") for part in file.parts):
                target = folder / ("python" if file.suffix == ".py" else "include") / file.relative_to(work)
                target.parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(file, target)
        shutil.rmtree(work)

    # The name of the source folder has its version.
    key = [source.name, COMPILER, *COMMON, *options, *skip, *tools, *map(str, include), Path(__file__).read_bytes()]
    return toolchain.cached(name, key, make)


def archive(toolchain: Toolchain, name: str, parts: list[Path], target: Path) -> None:
    """One archive with these objects, and with what is in these archives."""
    commands = [f"CREATE {target}"]
    commands += [f"{'ADDLIB' if part.suffix == '.a' else 'ADDMOD'} {part}" for part in parts]
    script = target.with_suffix(".mri")
    script.write_text("\n".join([*commands, "SAVE", "END"]) + "\n")
    toolchain.run("sh", "-c", f"llvm-ar -M < {shlex.quote(str(script))}", log=f"{name}-ar")
