"""NumPy with its own linear algebra instead of BLAS, and without SIMD variants."""

from __future__ import annotations

import shutil
from pathlib import Path

from wasm_pyshake.recipes import Recipe, meson
from wasm_pyshake.toolchain import Toolchain

VERSION = "2.6.0"
NUMPY = (
    f"numpy-{VERSION}",
    "6fcc9ec1756182441386a98badcdda90f3f4146b80732bbb8dd0f46e2e5ac42f",
    "https://files.pythonhosted.org/packages/fd/66/"
    f"434d5e79011b6858131da5fe68ec436187e4524c5448d8b070ecfa4b7088/numpy-{VERSION}.tar.gz",
)
OPTIONS = ["-Dblas=none", "-Dlapack=none", "-Dallow-noblas=true", "-Ddisable-optimization=true"]
MODULES = """
    _core._multiarray_umath fft._pocketfft_umath linalg._umath_linalg linalg.lapack_lite
    random._bounded_integers random._common random._generator random._mt19937 random._pcg64
    random._philox random._sfc64 random.bit_generator random.mtrand
""".split()


def compile_numpy(toolchain: Toolchain, include: list[Path]) -> list[Path]:
    return [build(toolchain, include) / "lib.a"]


def headers(toolchain: Toolchain, include: list[Path]) -> Path:
    """The folder with the headers for packages that use NumPy from C."""
    original = toolchain.fetch(*NUMPY) / "numpy" / "_core" / "include"
    made = build(toolchain, include) / "include" / "numpy" / "_core"

    names = ["_numpyconfig.h", "__multiarray_api.h", "__ufunc_api.h", "_public_dtype_api_table.h"]

    def copy(folder: Path) -> None:
        shutil.copytree(original, folder, dirs_exist_ok=True)
        for name in names:
            shutil.copyfile(made / name, folder / "numpy" / name)

    return toolchain.cached("numpy-headers", [str(made), *names], copy)


def build(toolchain: Toolchain, include: list[Path]) -> Path:
    source = toolchain.fetch(*NUMPY)
    script = source / "vendored-meson" / "meson" / "meson.py"
    return meson.build(toolchain, "numpy", source, include, OPTIONS, ("tests", "_simd"), script)


def python_source(toolchain: Toolchain) -> Path:
    """NumPy's own files, with the two that its build makes."""
    source = toolchain.fetch(*NUMPY) / "numpy"
    made = {
        "version.py": f'version = __version__ = full_version = short_version = "{VERSION}"\n'
        'git_revision = ""\nrelease = True\n',
        "__config__.py": "def show(mode=None): return {}\nshow_config = show\n",
    }

    def copy(folder: Path) -> None:
        unwanted = shutil.ignore_patterns("tests", "f2py", "distutils", "code_generators", "_build_utils", "_examples")
        shutil.copytree(source, folder / "numpy", ignore=unwanted)
        for name, text in made.items():
            (folder / "numpy" / name).write_text(text)

    return toolchain.cached("numpy-source", [VERSION, *made.values()], copy)


RECIPE = Recipe(
    name="numpy",
    modules={f"numpy.{name}": f"PyInit_{name.rpartition('.')[2]}" for name in MODULES},
    python=python_source,
    compile=compile_numpy,
    # Some of it is written in C++.
    link=("-lc++", "-lc++abi", "-fwasm-exceptions"),
)
