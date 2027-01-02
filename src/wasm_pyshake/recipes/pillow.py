"""Pillow with FreeType and libwebp, like its wheels but without other libraries.

Files that need libjpeg or another library cannot be read or written: such
as PNG, JPEG and TIFF.
"""

from __future__ import annotations

import re
import shutil
import sys
from pathlib import Path

from wasm_pyshake.recipes import Recipe, replace_once
from wasm_pyshake.toolchain import GITHUB, Toolchain

VERSION = "12.2.0"
PILLOW = (
    f"pillow-{VERSION}",
    "a830b1a40919539d07806aa58e1b114df53ddd43213d9c8b75847eee6c0182b5",
    "https://files.pythonhosted.org/packages/8c/21/"
    f"c2bcdd5906101a30244eaffc1b6e6ce71a31bd0742a01eb89e660ebfac2d/pillow-{VERSION}.tar.gz",
)
FREETYPE = (
    "freetype-2-14-3",
    "dc49de6b01a266eef4876a4dd34d9842c475d3e28ff2eff63bd2fb760ab56261",
    f"{GITHUB}/freetype/freetype/archive/refs/tags/VER-2-14-3.tar.gz",
)
WEBP = (
    "libwebp-1.6.0",
    "e4ab7009bf0629fd11982d4c2aa83964cf244cffba7347ecd39019a9e38c4564",
    "https://storage.googleapis.com/downloads.webmproject.org/releases/webp/libwebp-1.6.0.tar.gz",
)

FREETYPE_SOURCES = """
    autofit/autofit base/ftbase base/ftbbox base/ftbitmap base/ftdebug base/ftfstype base/ftgasp
    base/ftglyph base/ftinit base/ftmm base/ftstroke base/ftsynth base/ftsystem bdf/bdf cff/cff
    cid/type1cid gzip/ftgzip lzw/ftlzw pcf/pcf pfr/pfr psaux/psaux pshinter/pshinter
    psnames/psnames raster/raster sdf/sdf sfnt/sfnt smooth/smooth svg/svg truetype/truetype
    type1/type1 type42/type42 winfonts/winfnt
""".split()

# These functions take fewer parameters than Python passes them. Native machines
# do not mind, but WebAssembly checks every call and would stop.
MISSING_ARGUMENT = {
    "_imaging.c": [
        "_isblock", "_getextrema", "_getprojection", "_split", "_getpalettemode", "_chop_invert",
        "ExportArrowSchemaPyCapsule", "ExportArrowArrayPyCapsule",
    ],
    "_imagingft.c": ["font_getvarnames", "font_getvaraxes"],
    "_webp.c": ["_anim_decoder_get_info", "_anim_decoder_get_next", "_anim_decoder_reset"],
    "encode.c": ["_encode_to_pyfd"],
}  # fmt: skip


SERVICES = Path(__file__).parent.parent / "runtime" / "services.h"

# With ``--browser webp`` the browser encodes these files. ``webp_start`` tells whether.
BROWSER_WEBP = {
    "/* Frame import ": '''/* The browser as an encoder. See webp.js of wasm-pyshake. */
#include "services.h"

static void
send_frame(Imaging im, int time, float quality) {
    UINT8 *pixels = malloc((size_t)im->xsize * im->ysize * 4), *target = pixels;
    for (int y = 0; y < im->ysize; y++, target += im->xsize * 4) {
        memcpy(target, im->image32[y], im->xsize * 4);
        if (im->mode != IMAGING_MODE_RGBA) {
            for (int x = 0; x < im->xsize; x++) {
                target[x * 4 + 3] = 255;
            }
        }
    }
    webp_frame(pixels, time, quality);
    free(pixels);
}

static PyObject *
receive_file(int end, int loop, uint32_t background, int still) {
    PyObject *file = PyBytes_FromStringAndSize(NULL, answer(webp_finish(end, loop, background, still)));
    if (file) {
        webp_take(PyBytes_AS_STRING(file));
    }
    return file;
}

/* Frame import ''',
    "    WebPPicture frame;\n} WebPAnimEncoderObject;": "    WebPPicture frame;\n    int browser, end, loop;\n    uint32_t background;\n} WebPAnimEncoderObject;",
    "        if (WebPPictureInit(&(encp->frame))) {\n": '''        if (WebPPictureInit(&(encp->frame))) {
            encp->browser = webp_start(width, height);
            encp->loop = loop_count;
            encp->background = bgcolor;
            if (encp->browser) {
                encp->enc = NULL;
                return (PyObject *)encp;
            }
''',
    "    if (i0 == Py_None) {\n": "    if (i0 == Py_None && encp->browser) {\n        encp->end = timestamp;\n        Py_RETURN_NONE;\n    }\n    if (i0 == Py_None) {\n",
    "    // Setup config for this frame\n": "    if (encp->browser) {\n        send_frame(im, timestamp, lossless ? 100 : quality_factor);\n        Py_RETURN_NONE;\n    }\n\n    // Setup config for this frame\n",
    "    // Init the output buffer\n": '''    if (encp->browser) {
        if (icc_size || exif_size || xmp_size) {
            __builtin_trap(); /* The full build can add these. */
        }
        return receive_file(encp->end, encp->loop, encp->background, 0);
    }

    // Init the output buffer
''',
}
BROWSER_WEBP_STILL = '''    if (!icc_size && !exif_size && !xmp_size && webp_start(im->xsize, im->ysize)) {
        send_frame(im, 0, lossless ? 100 : quality_factor);
        return receive_file(0, 0, 0, 1);
    }

    // Setup config for this frame
'''


def use_browser(text: str) -> str:
    before, name, after = text.partition("\nWebPEncode_wrapper(")
    for old, new in BROWSER_WEBP.items():
        before = replace_once(before, old, new)
    return before + name + replace_once(after, "    // Setup config for this frame\n", BROWSER_WEBP_STILL)


def add_missing_arguments(text: str, functions: list[str]) -> str:
    for function in functions:
        text, count = re.subn(
            rf"^({function}\([^,()]+)\) \{{",
            r"\1, PyObject *Py_UNUSED(args)) {",
            text,
            flags=re.MULTILINE,
        )
        if count != 1:
            sys.exit(f"Expected one C function {function}, found {count}")
    return text


def fixed_source(toolchain: Toolchain) -> Path:
    original = toolchain.fetch(*PILLOW) / "src"
    changed = {
        file: add_missing_arguments((original / file).read_text(), functions)
        for file, functions in MISSING_ARGUMENT.items()
    }

    changed["_webp.c"] = use_browser(changed["_webp.c"])
    changed["services.h"] = SERVICES.read_text()

    def copy(folder: Path) -> None:
        shutil.copytree(original, folder, dirs_exist_ok=True)
        for file, text in changed.items():
            (folder / file).write_text(text)

    return toolchain.cached("pillow-source", [VERSION, *changed.values()], copy)


def compile_pillow(toolchain: Toolchain, include: list[Path]) -> list[Path]:
    webp = toolchain.fetch(*WEBP)
    original = toolchain.fetch(*FREETYPE)
    # This file takes back the name that ``renames`` gives this function.
    old = "#  undef FT_MulFix\n"
    calc = replace_once((original / "src/base/ftcalc.c").read_text(), old, f"{old}#  define FT_MulFix PIL_FT_MulFix\n")

    def copy(folder: Path) -> None:
        shutil.copytree(original, folder, dirs_exist_ok=True)
        (folder / "src/base/ftcalc.c").write_text(calc)

    freetype = toolchain.cached("freetype-source", [FREETYPE[0], calc], copy)
    source = fixed_source(toolchain)
    options = ["-O3", f"-I{freetype / 'include'}", "-DFT2_BUILD_LIBRARY"]
    files = [freetype / "src" / f"{name}.c" for name in FREETYPE_SOURCES]
    # Matplotlib has a copy with other settings, and both go into the same file.
    own_names = toolchain.renames("PIL", toolchain.compile("freetype", options, files, freetype))
    fonts = toolchain.compile("freetype", [*options, "-include", str(own_names)], files, freetype)
    codec = toolchain.compile(
        "webp",
        ["-O3", f"-I{webp}"],
        sorted([*webp.glob("src/[demu]*/*.c"), *webp.glob("sharpyuv/*.c")]),
        webp,
    )
    flags = ["-O3", *(f"-I{path}" for path in include), f"-I{freetype / 'include'}", "-include", str(own_names)]
    flags += [f"-I{webp / 'src'}", f"-I{source / 'libImaging'}", f'-DPILLOW_VERSION="{VERSION}"']
    names = "_imaging _imagingft _imagingmath _imagingmorph decode encode map display outline path"
    files = [source / f"{name}.c" for name in names.split()]
    files += sorted((source / "libImaging").glob("*.c"))
    main = toolchain.compile("pillow", flags, files, source)
    # Pillow's modules are normally separate files, and this one repeats two helpers.
    renamed = [f"-DImagingSection{name}=WebPSection{name}" for name in ("Enter", "Leave")]
    extra = toolchain.compile("pillow-webp", [*flags, *renamed], [source / "_webp.c"], source)
    return [main, extra, codec, fonts]


def python_source(toolchain: Toolchain) -> Path:
    return fixed_source(toolchain)


RECIPE = Recipe(
    name="PIL",
    modules={
        "PIL._imaging": "PyInit__imaging",
        "PIL._imagingft": "PyInit__imagingft",
        "PIL._imagingmath": "PyInit__imagingmath",
        "PIL._imagingmorph": "PyInit__imagingmorph",
        "PIL._webp": "PyInit__webp",
    },
    python=python_source,
    compile=compile_pillow,
)
