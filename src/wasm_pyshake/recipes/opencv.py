"""OpenCV, with the modules that work on images: without neural networks, cameras and windows."""

from __future__ import annotations

import os
import shutil
import sys
from pathlib import Path

from wasm_pyshake import wasm
from wasm_pyshake.recipes import Recipe, numpy
from wasm_pyshake.toolchain import COMMON, GITHUB, Toolchain

VERSION = "5.1.0"
OPENCV = (
    f"opencv-{VERSION}",
    "638c1dae7e37e45afea21aa217dc667ad7cf57acc66cdf652c074f1e0e5ad6d2",
    f"{GITHUB}/opencv/opencv/archive/refs/tags/{VERSION}.tar.gz",
)
PARTS = "core,imgproc,imgcodecs,geometry,flann,features,objdetect,photo,video,python3"
WITHOUT = """
    1394 ADE VTK EIGEN FFMPEG GSTREAMER GTK GTK_2_X IPP AVIF JASPER WEBP OPENEXR OPENJPEG OPENGL
    OPENNI OPENNI2 TBB TIFF V4L OPENCL OPENCL_SVM OPENCLAMDFFT OPENCLAMDBLAS GPHOTO2 LAPACK ITT
    PTHREADS_PF OPENMP GDAL GDCM PROTOBUF FLATBUFFERS QUIRC GIF SIMD
""".split()
OPTIONS = [
    "-DCMAKE_BUILD_TYPE=Release", "-DCPU_BASELINE=", "-DCPU_DISPATCH=", "-DCV_TRACE=OFF", "-DBUILD_SHARED_LIBS=OFF",
    "-DENABLE_PIC=OFF", "-DCV_ENABLE_INTRINSICS=OFF", *(f"-DWITH_{name}=OFF" for name in WITHOUT),
    "-DWITH_JPEG=ON", "-DWITH_PNG=ON", "-DBUILD_JPEG=ON", "-DBUILD_PNG=ON", "-DBUILD_ZLIB=ON",
    "-DENABLE_LIBJPEG_TURBO_SIMD=OFF", "-DPNG_HARDWARE_OPTIMIZATIONS=OFF", "-DPNG_INTEL_SSE=off", f"-DBUILD_LIST={PARTS}",
    "-DBUILD_TESTS=OFF", "-DBUILD_PERF_TESTS=OFF", "-DBUILD_EXAMPLES=OFF", "-DBUILD_DOCS=OFF", "-DBUILD_JAVA=OFF",
    "-DBUILD_opencv_apps=OFF", "-DBUILD_opencv_js=OFF", "-DBUILD_opencv_python3=ON",
    "-DBUILD_opencv_python_bindings_generator=ON", "-DOPENCV_PYTHON_SKIP_DETECTION=ON", "-DOPENCV_SKIP_PYTHON_LOADER=ON",
    "-DPYTHON3INTERP_FOUND=ON", "-DPYTHON3LIBS_FOUND=ON", "-DPYTHON3_VERSION_STRING=3.14.2", "-DPYTHON3_VERSION_MAJOR=3",
    "-DPYTHON3_VERSION_MINOR=14", "-DPYTHON3_CVPY_SUFFIX=.a", "-DPYTHON3_PACKAGES_PATH=python",
]  # fmt: skip
# OpenCV's own version of this file looks for a shared library on the disk.
START = '''"""OpenCV"""
import sys

import numpy

from . import _native

globals().update({
    name: item for name, item in vars(_native).items()
    if name not in ("__file__", "__loader__", "__spec__", "__name__", "__package__")
})
# These have parts in C++ and parts in Python.
_parts = {name: sys.modules.pop("cv2." + name, None) for name in ("mat_wrapper", "misc", "utils", "typing")}
import cv2.mat_wrapper
import cv2.misc
import cv2.utils
import cv2.typing

for _name, _part in _parts.items():
    if _part:
        _module = sys.modules["cv2." + _name]
        _module._native = _part
        for _key, _value in vars(_part).items():
            if not hasattr(_module, _key):
                setattr(_module, _key, _value)
        del _module, _key, _value
del _parts, _name, _part, cv2, sys, numpy
'''


def build(toolchain: Toolchain, include: list[Path]) -> Path:
    """A folder with ``lib.a``, and in ``typing`` the Python code that the build makes."""
    source = toolchain.fetch(*OPENCV)
    include = [*include, numpy.headers(toolchain, include)]
    flags = " ".join([*COMMON, "-fwasm-exceptions", *(f"-I{path}" for path in include)])

    def make(folder: Path) -> None:
        tools = {}
        for tool in ("cmake", "ninja"):
            path = shutil.which(tool, path=os.pathsep.join([str(Path(sys.executable).parent), os.environ["PATH"]]))
            if not path:
                sys.exit(f"Building OpenCV needs {tool}: install wasm-pyshake[cv2]")
            tools[tool] = path
        work = folder / "build"
        python = sys.executable
        toolchain.run(
            "emcmake", tools["cmake"], "-S", source, "-B", work, "-G", "Ninja", f"-DCMAKE_MAKE_PROGRAM={tools['ninja']}",
            *OPTIONS, f"-DPYTHON_DEFAULT_EXECUTABLE={python}", f"-DPYTHON3_EXECUTABLE={python}",
            f"-DPYTHON3_INCLUDE_PATH={';'.join(map(str, include[:-1]))}", f"-DPYTHON3_NUMPY_INCLUDE_DIRS={include[-1]}",
            f"-DCMAKE_C_FLAGS={flags}", f"-DCMAKE_CXX_FLAGS={flags}", log="opencv-setup",
        )  # fmt: skip
        toolchain.run(tools["ninja"], "-C", work, "opencv_python3", log="opencv-build")
        objects = sorted((work / "modules/python3").rglob("*.o"))
        archives = sorted([*(work / "lib").glob("libopencv_*.a"), *(work / "3rdparty/lib").glob("*.a")])
        module = toolchain.merge(work / "cv2.o", [*objects, *archives])
        toolchain.run("emar", "rcs", folder / "lib.a", module, log="opencv-ar")
        shutil.copytree(work / "modules/python_bindings_generator/cv2/typing", folder / "typing")
        shutil.rmtree(work)

    key = [VERSION, *COMMON, *OPTIONS, *map(str, include), Path(wasm.__file__).read_bytes()]
    return toolchain.cached("opencv", key, make)


def compile_opencv(toolchain: Toolchain, include: list[Path]) -> list[Path]:
    return [build(toolchain, include) / "lib.a"]


def python_source(toolchain: Toolchain) -> Path:
    from wasm_pyshake.recipes import cpython

    source = toolchain.fetch(*OPENCV) / "modules"
    typing = build(toolchain, cpython.includes(toolchain, cpython.build(toolchain))) / "typing"
    parts = [source / "python/package/extra_modules/misc", *sorted((source / "core/misc/python/package").iterdir()), typing]

    def copy(folder: Path) -> None:
        for part in parts:
            shutil.copytree(part, folder / "cv2" / part.name, ignore=shutil.ignore_patterns("*.pyi"))
        (folder / "cv2" / "__init__.py").write_text(START)

    return toolchain.cached("opencv-source", [START, str(typing)], copy)


# The module calls itself "cv2". Under a longer name that ends the same it would get that one.
RECIPE = Recipe(
    name="cv2",
    modules={"cv2._native": "PyInit_cv2"},
    python=python_source,
    compile=compile_opencv,
    link=numpy.RECIPE.link,
    needs=("numpy",),
)
