"""pandas. Python files that its build makes come from there."""

from __future__ import annotations

import shutil
from pathlib import Path

from wasm_pyshake.recipes import Recipe, meson, numpy
from wasm_pyshake.toolchain import Toolchain

VERSION = "3.1.2"
PANDAS = (
    f"pandas-{VERSION}",
    "66c6613dbc2b5e47c1e716d8b74e78849e19ec8ef61b60d4752e725bf61e758b",
    "https://files.pythonhosted.org/packages/8e/1c/c72c50f6da0283a55096f004c67ecf8f4523eae4dc97fe2b124332ba58f6/pandas-3.1.2.tar.gz",
)
MODULES = """
    _libs._ujson _libs.algos _libs.arrays _libs.byteswap _libs.groupby _libs.hashing
    _libs.hashtable _libs.index _libs.indexing _libs.internals _libs.interval _libs.join
    _libs.lib _libs.missing _libs.ops _libs.ops_dispatch _libs.pandas_datetime
    _libs.pandas_parser _libs.parsers _libs.properties _libs.reshape _libs.sas _libs.sparse
    _libs.testing _libs.tslib _libs.tslibs.base _libs.tslibs.ccalendar _libs.tslibs.conversion
    _libs.tslibs.dtypes _libs.tslibs.fields _libs.tslibs.nattype _libs.tslibs.np_datetime
    _libs.tslibs.offsets _libs.tslibs.parsing _libs.tslibs.period _libs.tslibs.strptime
    _libs.tslibs.timedeltas _libs.tslibs.timestamps _libs.tslibs.timezones
    _libs.tslibs.tzconversion _libs.tslibs.vectorized _libs.window.aggregations
    _libs.window.indexers _libs.writers
"""


def compile_pandas(toolchain: Toolchain, include: list[Path]) -> list[Path]:
    include = [*include, numpy.headers(toolchain, include)]
    return [meson.build(toolchain, "pandas", toolchain.fetch(*PANDAS), include, []) / "lib.a"]


def python_source(toolchain: Toolchain) -> Path:
    source = toolchain.fetch(*PANDAS) / "pandas"
    version = f'__version__ = "{VERSION}"\n__git_version__ = ""\n'

    def copy(folder: Path) -> None:
        code = shutil.ignore_patterns("tests", "*.build", "*.pyx*", "*.pxd*", "*.pxi*", "*.pyi", "src", "include", "simd", "conftest.py", "*.c", "*.cpp", "*.h")
        shutil.copytree(source, folder / "pandas", ignore=code)
        (folder / "pandas" / "_version_meson.py").write_text(version)

    return toolchain.cached("pandas-source", [VERSION, version], copy)


RECIPE = Recipe(
    name="pandas",
    # The build makes this one at its top, for all others to share.
    modules={**meson.starts("pandas", MODULES), "pandas._libs._cyutility": "PyInit__cyutility"},
    python=python_source,
    compile=compile_pandas,
    link=numpy.RECIPE.link,
    needs=("numpy",),
)
