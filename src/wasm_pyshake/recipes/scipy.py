"""SciPy with OpenBLAS. ``scipy.odr`` is not there: it is the only part that needs Fortran."""

from __future__ import annotations

import re
import shutil
from pathlib import Path

from wasm_pyshake.recipes import Recipe, meson, numpy
from wasm_pyshake.toolchain import COMMON, GITHUB, Toolchain

VERSION = "1.18.1"
SCIPY = (
    f"scipy-{VERSION}",
    "52c4b7422442aba924d03ad4019852b08a92e64ea187b933135687bfe2747307",
    "https://files.pythonhosted.org/packages/7e/74/66de6258867beb2ef08f35f9f2ac017a52cacd5081714d239ff1a442d458/scipy-1.18.1.tar.gz",
)
OPENBLAS = (
    "openblas-0.3.30",
    "27342cff518646afb4c2b976d809102e368957974c250a25ccc965e53063c95d",
    f"{GITHUB}/OpenMathLib/OpenBLAS/archive/refs/tags/v0.3.30.tar.gz",
)
# Emscripten is not one of the machines that it knows. This one has only plain C code.
BLAS_OPTIONS = """
    CC=emcc HOSTCC=gcc AR=emar RANLIB=emranlib TARGET=RISCV64_GENERIC
    NOFORTRAN=1 NO_LAPACKE=1 USE_THREAD=0 NO_SHARED=1
""".split()
OPTIONS = ["-D_without-fortran=true", "-Dblas=openblas", "-Dlapack=openblas", "-Duse-pythran=false", "-Dblas-symbol-suffix="]
# Meson asks this about libraries. It is only to know this one, and by this exact name.
PKG_CONFIG = """#!/bin/sh
case "$*" in *scipy-openblas*) exit 1;; esac
case "$*" in
*--version*) case "$*" in *openblas*) echo 0.3.30;; *) echo 1.8.0;; esac;;
*openblas*) case "$*" in
    *--modversion*) echo 0.3.30;;
    *--cflags*) echo "-I{folder}/include";;
    *--libs*) echo "-L{folder}/lib -lopenblas";;
    *) echo "";;
    esac;;
*) exit 1;;
esac
"""
MODULES = """
    _cyutility _lib._ccallback_c _lib._fpumode _lib._uarray._uarray _lib.messagestream
    cluster.hierarchy._hierarchy cluster.hierarchy._optimal_leaf_ordering cluster.vq._vq
    fft._duccfft.pyduccfft fftpack.convolve integrate._dop integrate._odepack
    integrate._quadpack integrate._vode interpolate._dierckx interpolate._fitpack
    interpolate._interpnd interpolate._ppoly interpolate._rgi_cython
    io._fast_matrix_market._fmm_core io.matlab._mio5_utils io.matlab._mio_utils
    io.matlab._streams linalg._batched_linalg linalg._cythonized_array_utils
    linalg._decomp_interpolative linalg._decomp_update linalg._fblas linalg._flapack
    linalg._internal_matfuncs linalg._matfuncs_sqrtm_triu linalg._solve_toeplitz
    linalg.cython_blas linalg.cython_lapack ndimage._nd_image ndimage._ni_label
    ndimage._rank_filter_1d optimize._bglu_dense optimize._direct optimize._group_columns
    optimize._highspy._core optimize._highspy._highs_options optimize._lbfgsb optimize._lsap
    optimize._lsq.givens_elimination optimize._minpack optimize._moduleTNC optimize._pava_pybind
    optimize._slsqplib optimize._trlib._trlib optimize._zeros optimize.cython_optimize._zeros
    signal._max_len_seq_inner signal._peak_finding_utils signal._sigtools signal._sosfilt
    signal._spline signal._upfirdn_apply sparse._csparsetools sparse.csgraph._flow
    sparse.csgraph._matching sparse.csgraph._min_spanning_tree sparse.csgraph._reordering sparse.csgraph._shortest_path
    sparse.csgraph._tools sparse.csgraph._traversal sparse.linalg._dsolve._superlu
    sparse.linalg._eigen.arpack._arpacklib sparse.linalg._propack._propack
    sparse.sparsetools._sparsetools spatial._ckdtree spatial._distance_pybind
    spatial._distance_wrap spatial._hausdorff spatial._qhull spatial._voronoi
    spatial.transform._rigid_transform_cy spatial.transform._rotation_cy special._comb
    special._ellip_harm_2 special._gufuncs special._specfun special._special_ufuncs
    special._ufuncs special._ufuncs_cxx special.cython_special stats._ansari_swilk_statistics
    stats._biasedurn stats._levy_stable.levyst stats._qmc_cy stats._qmvnt_cy stats._rcont.rcont
    stats._sobol stats._stats stats._unuran.unuran_wrapper
"""


# Python packages that SciPy's build puts into ``scipy._external``, and where they are.
EXTERNAL = {
    "array_api_compat": "subprojects/array_api_compat/array_api_compat/array_api_compat",
    "array_api_extra": "subprojects/array_api_extra/src/array_api_extra",
    "cobyqa": "subprojects/cobyqa/cobyqa",
    "packaging_version": "scipy/_external/packaging_version/src",
    "pyprima": "subprojects/pyprima/pyprima/pyprima/src/pyprima",
}


# These are not where they are built.
MOVED = {
    "scipy.sparse.linalg._propack._propack": "scipy.sparse.linalg._propack",
    "scipy.sparse.sparsetools._sparsetools": "scipy.sparse._sparsetools",
}


def openblas(toolchain: Toolchain) -> Path:
    """A folder with the library, its headers, and a pkg-config that knows it."""
    original = toolchain.fetch(*OPENBLAS)

    def build(folder: Path) -> None:
        work = folder / "work"
        shutil.copytree(original, work, symlinks=True)
        for name in ("Makefile.riscv64", "Makefile.prebuild"):
            text = (work / name).read_text()
            (work / name).write_text(re.sub(r"-m(arch|abi|tune)=\S+", "", text))
        flags = f"CFLAGS={' '.join(COMMON)} -Wno-everything"
        for goal in (["libs", "netlib"], ["install", f"PREFIX={folder}"]):
            jobs = f"-j{toolchain.jobs if goal[0] == 'libs' else 1}"
            toolchain.run("make", jobs, *goal, *BLAS_OPTIONS, flags, log=f"openblas-{goal[0]}", cwd=work)
        (folder / "pkg-config").write_text(PKG_CONFIG.replace("{folder}", str(folder)))
        (folder / "pkg-config").chmod(0o755)
        shutil.rmtree(work)

    return toolchain.cached("openblas", [OPENBLAS[0], *BLAS_OPTIONS, *COMMON, PKG_CONFIG], build)


def compile_scipy(toolchain: Toolchain, include: list[Path]) -> list[Path]:
    blas = openblas(toolchain)
    built = meson.build(
        toolchain, "scipy", toolchain.fetch(*SCIPY), [*include, numpy.headers(toolchain, include)], OPTIONS, ("tests", "_test"),
        tools=("pybind11-config", "numpy-config", str(blas / "pkg-config")),
    )  # fmt: skip
    return [built / "lib.a", blas / "lib" / "libopenblas.a"]


def python_source(toolchain: Toolchain) -> Path:
    source = toolchain.fetch(*SCIPY)
    made = {
        "version.py": f'version = full_version = short_version = "{VERSION}"\ngit_revision = ""\nrelease = True\n',
        "__config__.py": "BLAS = {'cython blas ilp64': False, 'has ilp64': False}\n"
        "CONFIG = {'Build Dependencies': {'blas': BLAS, 'lapack': BLAS}}\n"
        "def show(mode=None): return CONFIG\n",
    }

    def copy(folder: Path) -> None:
        code = shutil.ignore_patterns("tests", "*.build", "*.pyx*", "*.pxd", "*.pyf*", "*.f", "*.in", "odrpack", "*.cxx", "*.hh")
        shutil.copytree(source / "scipy", folder / "scipy", ignore=code)
        for name, place in EXTERNAL.items():
            target = folder / "scipy" / "_external" / name
            shutil.rmtree(target, ignore_errors=True)
            shutil.copytree(source / place, target, ignore=code)
        for name, text in made.items():
            (folder / "scipy" / name).write_text(text)

    return toolchain.cached("scipy-source", [VERSION, *made.values(), *EXTERNAL.values()], copy)


RECIPE = Recipe(
    name="scipy",
    modules={MOVED.get(name, name): start for name, start in meson.starts("scipy", MODULES).items()},
    python=python_source,
    compile=compile_scipy,
    link=numpy.RECIPE.link,
    needs=("numpy",),
)
