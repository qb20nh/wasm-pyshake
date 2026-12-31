"""Matplotlib, and the two packages with C++ code that it needs besides NumPy and Pillow."""

from __future__ import annotations

import shutil
from collections.abc import Callable
from pathlib import Path

from wasm_pyshake.recipes import Recipe, meson, replace_once
from wasm_pyshake.toolchain import Toolchain

HOST = "https://files.pythonhosted.org/packages"
CPP = ("-lc++", "-lc++abi", "-fwasm-exceptions")

VERSION = "3.11.2"
MATPLOTLIB = (
    f"matplotlib-{VERSION}",
    "cec596316640f2b394b8f0daa0ea61a8eae82d017b620b9f202befb972a59ea4",
    f"{HOST}/e7/c8/9aa712a0afb882649424dd8de8ad9aa6235e796e84c6052e8f6dc1598d0d/matplotlib-{VERSION}.tar.gz",
)
CONTOURPY = (
    "contourpy-1.4.0",
    "20156f5a1ac4f8ce02656e39a61e82164a3d359796dc8026f75b062783d500e1",
    f"{HOST}/83/5a/a55177dd22553a277388e8a1b3220e92de91bacb28356cdc73caa240121d/contourpy-1.4.0.tar.gz",
)
KIWISOLVER = (
    "kiwisolver-1.5.1",
    "f1303ef2eec81262a4b708c3e858afe58d7c75ad91c1c05266eda7673369859a",
    f"{HOST}/ba/07/bd78e6a8fae171ea041ef5bba3ed21a003522fa088834b069b1909981f30/kiwisolver-1.5.1.tar.gz",
)
MODULES = """
    backends._backend_agg _c_internal_utils ft2font _image _path _qhull _tri
""".split()


# A module's C++ objects are normally made when Python loads it. In a single file all of
# them are made before Python starts. So what these do must wait until the module loads.
WAITING_ENUMS = {
    "          py::gil_scoped_acquire gil; \\\n": "          p11x::waiting().push_back([args] { \\\n",
    "          return 0; \\\n": "          }); \\\n          return 0; \\\n",
    "    auto bind_enums(py::module mod) -> void\n    {\n": """    auto waiting() -> std::vector<std::function<void()>>&
    {
      static std::vector<std::function<void()>> all;
      return all;
    }

    auto bind_enums(py::module mod) -> void
    {
      for (auto& make: waiting()) make();
      waiting().clear();
""",
    "#include <pybind11/pybind11.h>\n": "#include <pybind11/pybind11.h>\n\n#include <functional>\n#include <vector>\n",
}


def compile_contourpy(toolchain: Toolchain, include: list[Path]) -> list[Path]:
    source = toolchain.fetch(*CONTOURPY)
    return [meson.build(toolchain, "contourpy", source, include, [], ("tests",), tools=("pybind11-config",)) / "lib.a"]


def compile_kiwisolver(toolchain: Toolchain, include: list[Path]) -> list[Path]:
    import cppy

    source = toolchain.fetch(*KIWISOLVER)
    flags = ["-O3", "-std=c++17", "-fwasm-exceptions", *(f"-I{path}" for path in [*include, source, cppy.get_include()])]
    return [toolchain.compile("kiwisolver", flags, sorted((source / "py" / "src").glob("*.cpp")), source)]


def compile_matplotlib(toolchain: Toolchain, include: list[Path]) -> list[Path]:
    original = toolchain.fetch(*MATPLOTLIB)
    header = (original / "src" / "_enums.h").read_text()
    for old, new in WAITING_ENUMS.items():
        header = replace_once(header, old, new)

    def copy(folder: Path) -> None:
        shutil.copytree(original, folder, dirs_exist_ok=True)
        (folder / "src" / "_enums.h").write_text(header)

    source = toolchain.cached(f"{MATPLOTLIB[0]}-patched", [header], copy)
    options = ["-Dmacosx=false", "-DrcParams-backend=agg"]
    return [meson.build(toolchain, "matplotlib", source, include, options, ("_tkagg",), tools=("pybind11-config",)) / "lib.a"]


def python_files(archive: tuple[str, str, str], folder: str, made: dict[str, str]) -> Callable[[Toolchain], Path]:
    """The Python and data files of a package, with the files that its build makes."""

    def python(toolchain: Toolchain) -> Path:
        source = toolchain.fetch(*archive) / folder

        def copy(target: Path) -> None:
            shutil.copytree(source, target, dirs_exist_ok=True, ignore=shutil.ignore_patterns("tests", "sample_data", "meson.build"))
            for name, text in made.items():
                (target / name).write_text(text)

        return toolchain.cached(f"{archive[0]}-source", [folder, *made, *made.values()], copy)

    return python


RECIPES = [
    Recipe(
        name="contourpy",
        modules={"contourpy._contourpy": "PyInit__contourpy"},
        python=python_files(CONTOURPY, "lib", {"contourpy/util/_build_config.py": "def build_config(): return {}\n"}),
        compile=compile_contourpy,
        link=CPP,
        needs=("numpy",),
    ),
    Recipe(
        name="kiwisolver",
        modules={"kiwisolver._cext": "PyInit__cext"},
        python=python_files(KIWISOLVER, "py", {}),
        compile=compile_kiwisolver,
        link=CPP,
    ),
    Recipe(
        name="matplotlib",
        modules={f"matplotlib.{name}": f"PyInit_{name.rpartition('.')[2]}" for name in MODULES},
        python=python_files(
            MATPLOTLIB,
            "lib",
            {"matplotlib/_version.py": f'version = __version__ = "{VERSION}"\n__version_tuple__ = version_tuple = {tuple(map(int, VERSION.split(".")))}\n'},
        ),
        compile=compile_matplotlib,
        link=CPP,
        needs=("numpy", "PIL", "contourpy", "kiwisolver"),
    ),
]
