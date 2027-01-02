"""CPython as a static library.

It has no file system, standard streams, command line or search path, because
all modules come from memory. Everything else is as it is.
"""

from __future__ import annotations

import re
import shutil
import sysconfig
from pathlib import Path

from wasm_pyshake.recipes import replace_body, replace_once
from wasm_pyshake.toolchain import GITHUB, Toolchain

VERSION = "3.14.2"
SHA = "452d758a660bf1faa31b0b5e39999721b6034421b1cb0a3a26223a344c4fa949"
FLAGS = "-DNDEBUG -O3 -flto -sSUPPORT_LONGJMP=wasm"

# Modules that need a library without a recipe, or sockets or processes. CPython
# leaves out others that Emscripten has no system calls for by itself.
UNSUPPORTED = """
    _bz2 _ctypes _curses _curses_panel _dbm _gdbm _hashlib _interpchannels _interpqueues
    _interpreters _lzma _multiprocessing _posixshmem _posixsubprocess _remote_debugging
    _scproxy _socket _sqlite3 _ssl _tkinter _uuid _zstd readline xxsubtype zlib
""".split()

SIGNALS = """
#define _Py_CHECK_EMSCRIPTEN_SIGNALS()
#define _Py_CHECK_EMSCRIPTEN_SIGNALS_PERIODICALLY()
#define Py_EMSCRIPTEN_SIGNAL_HANDLING 0
static int _Py_emscripten_signal_clock = 1;
"""
# main.c defines this function. It does not return if a build left out the name.
# While ``import *`` looks for a name, ``pyshake_star`` is 1. main.c makes it 2 if
# the name was left out.
MISSING = "extern int pyshake_star;\nstruct _object; void pyshake_missing(struct _object *name);\n"
MISSING += "void pyshake_missing_key(struct _object *dict, struct _object *key);\n"
# The dictionary of a module starts with its name.
MISSING_KEY = """
void pyshake_missing_key(PyObject *dict, PyObject *key)
{
    PyDictKeysObject *keys = ((PyDictObject *)dict)->ma_keys;
    if (DK_IS_UNICODE(keys) && keys->dk_nentries && DK_UNICODE_ENTRIES(keys)[0].me_key == &_Py_ID(__name__)) {
        pyshake_missing(key);
    }
}
"""
# Loops of references go away when the runtime resets its memory after a call.
# This looks for them only if a single call needs very much of it.
COLLECT_LATE = """
#include <unistd.h>
#define COLLECT_ABOVE (256u << 20)
"""


def source(toolchain: Toolchain) -> Path:
    url = f"{GITHUB}/python/cpython/archive/refs/tags/v{VERSION}.tar.gz"
    return toolchain.fetch(f"cpython-{VERSION}", SHA, url)


def edits(folder: Path) -> dict[str, str]:
    """The C files that differ from the original."""

    def read(file: str) -> str:
        return (folder / file).read_text("utf-8", "surrogateescape")

    codecs = replace_once(
        read("Python/codecs.c"),
        '    PyObject *mod = PyImport_ImportModule("encodings");\n',
        "    PyObject *mod = Py_NewRef(Py_None);\n",
    )
    # The interpreter handles the common encodings itself. Load others when needed.
    codecs = replace_once(
        codecs,
        "    const Py_ssize_t len = PyList_Size(interp->codecs.search_path);\n",
        "    if (PyList_GET_SIZE(interp->codecs.search_path) == 0) {\n"
        '        PyObject *encodings = PyImport_ImportModule("encodings");\n'
        "        if (encodings == NULL) goto onError;\n"
        "        Py_DECREF(encodings);\n"
        "    }\n"
        "    const Py_ssize_t len = PyList_Size(interp->codecs.search_path);\n",
    )
    lifecycle = replace_body(
        read("Python/pylifecycle.c"),
        "init_sys_streams",
        'PySys_SetObject("stdin", Py_None);\n'
        '    PySys_SetObject("stdout", Py_None);\n'
        '    PySys_SetObject("stderr", Py_None);\n'
        "    return PyStatus_Ok();",
    )
    collector = replace_once(
        read("Python/gc.c"),
        "void\n_Py_ScheduleGC(PyThreadState *tstate)\n{\n",
        COLLECT_LATE
        + "void\n_Py_ScheduleGC(PyThreadState *tstate)\n{\n"
        + "    if ((uintptr_t)sbrk(0) < COLLECT_ABOVE) return;\n",
    )
    # Notice when a program puts together a name that was left out.
    builtins = replace_once(
        MISSING + read("Python/bltinmodule.c"),
        "            PyObject *dflt = args[2];\n",
        "            PyObject *dflt = args[2];\n            pyshake_missing(name);\n",
    )
    builtins = replace_once(
        builtins,
        "        result = PyObject_GetAttr(v, name);\n    }\n    return result;\n",
        "        result = PyObject_GetAttr(v, name);\n"
        "        if (result == NULL) pyshake_missing(name);\n    }\n    return result;\n",
    )
    builtins = replace_once(
        builtins,
        "    if (v == NULL) {\n        Py_RETURN_FALSE;\n",
        "    if (v == NULL) {\n        pyshake_missing(name);\n        Py_RETURN_FALSE;\n",
    )
    imports = replace_body(
        MISSING + read("Python/import.c"), "_PyImport_InitExternal", "return PyStatus_Ok();"
    )
    imports = replace_once(
        imports,
        "    if (status == FROZEN_NOT_FOUND || status == FROZEN_DISABLED) {\n        Py_RETURN_NONE;\n",
        "    if (status == FROZEN_NOT_FOUND || status == FROZEN_DISABLED) {\n"
        "        pyshake_missing(name);\n        Py_RETURN_NONE;\n",
    )
    # Nor may a module from an unexpected place seem to lack a name.
    modules = replace_once(
        MISSING + read("Objects/moduleobject.c"),
        "    attr = _PyObject_GenericGetAttrWithDict((PyObject *)m, name, NULL, suppress);\n"
        "    if (attr) {\n        return attr;\n    }\n",
        "    attr = _PyObject_GenericGetAttrWithDict((PyObject *)m, name, NULL, suppress);\n"
        "    if (attr) {\n        return attr;\n    }\n    pyshake_missing(name);\n",
    )
    # ``import *`` goes on without them, and only using one later has to stop. But if there
    # is something else with that name, the program would use that one.
    stars = replace_once(
        MISSING + read("Python/intrinsics.c"),
        "        value = PyObject_GetAttr(v, name);\n        if (value == NULL)\n",
        "        pyshake_star = 1;\n"
        "        value = PyObject_GetAttr(v, name);\n"
        "        int left_out = pyshake_star == 2;\n"
        "        pyshake_star = 0;\n"
        "        if (value == NULL && left_out) {\n"
        "            _PyErr_Clear(tstate);\n"
        "            if (!PyDict_CheckExact(locals) || PyDict_GetItemWithError(locals, name)\n"
        "                || PyDict_GetItemWithError(PyEval_GetBuiltins(), name)) {\n"
        "                pyshake_missing(name);\n"
        "            }\n"
        "            Py_DECREF(name);\n"
        "            continue;\n"
        "        }\n"
        "        if (value == NULL)\n",
    )
    evaluation = replace_once(
        MISSING + read("Python/ceval.c"),
        "    obj_str = PyUnicode_AsUTF8(obj);\n    if (!obj_str)\n        return;\n\n    _PyErr_Format(tstate, exc, format_str, obj_str);\n",
        "    if (exc == PyExc_NameError) pyshake_missing(obj);\n"
        "    obj_str = PyUnicode_AsUTF8(obj);\n    if (!obj_str)\n        return;\n\n    _PyErr_Format(tstate, exc, format_str, obj_str);\n",
    )
    # Code can also look for a name in the dictionary of a module, such as globals().
    dictionaries = replace_once(
        MISSING + read("Objects/dictobject.c"),
        "static PyObject *\ndict_subscript(PyObject *self, PyObject *key)\n{\n",
        MISSING_KEY + "static PyObject *\ndict_subscript(PyObject *self, PyObject *key)\n{\n",
    )
    dictionaries = replace_once(
        dictionaries,
        "            else if (PyErr_Occurred())\n                return NULL;\n        }\n        _PyErr_SetKeyError(key);\n        return NULL;\n    }\n    return value;\n",
        "            else if (PyErr_Occurred())\n                return NULL;\n        }\n        pyshake_missing_key(self, key);\n"
        "        _PyErr_SetKeyError(key);\n        return NULL;\n    }\n    return value;\n",
    )
    dictionaries = replace_once(
        dictionaries,
        "        val = Py_NewRef(default_value);\n    }\n    return val;\n",
        "        pyshake_missing_key((PyObject *)self, key);\n        val = Py_NewRef(default_value);\n    }\n    return val;\n",
    )
    dictionaries = replace_once(
        dictionaries,
        "        dict_unhashable_type(key);\n        return -1;\n    }\n\n    return _PyDict_Contains_KnownHash(op, key, hash);\n",
        "        dict_unhashable_type(key);\n        return -1;\n    }\n\n"
        "    int found = _PyDict_Contains_KnownHash(op, key, hash);\n"
        "    if (found == 0) pyshake_missing_key(op, key);\n    return found;\n",
    )
    interpreter = replace_once(
        read("Python/generated_cases.c.h"),
        "                    _PyErr_SetKeyError(sub);\n",
        "                    pyshake_missing_key(dict, sub);\n                    _PyErr_SetKeyError(sub);\n",
    )
    # An exact build empties entries of the table with the last lookups of attributes. An empty
    # one has no name, instead of None, so that it takes no room.
    types = replace_once(
        read("Objects/typeobject.c"), "        entry->name = Py_None;\n        entry->value = NULL;\n", "        entry->value = NULL;\n"
    )
    types = replace_once(
        types,
        "update_cache(entry, name, assigned_version, res);\n        Py_DECREF(old_value);\n",
        "update_cache(entry, name, assigned_version, res);\n        Py_XDECREF(old_value);\n",
    )
    types += (
        "\n__attribute__((used)) struct type_cache_entry *const pyshake_lookups ="
        " _PyRuntime._main_interpreter.types.type_cache.hashtable;\n"
        "_Static_assert(sizeof(struct type_cache) == 4096 * 12, \"small.py knows this\");\n"
    )
    return {
        "Objects/typeobject.c": types,
        "Objects/dictobject.c": dictionaries,
        "Python/generated_cases.c.h": interpreter,
        "Objects/moduleobject.c": modules,
        "Python/ceval.c": evaluation,
        "Python/intrinsics.c": stars,
        "Python/bltinmodule.c": builtins,
        "Python/codecs.c": codecs,
        "Python/pylifecycle.c": lifecycle,
        "Python/gc.c": collector,
        "Python/import.c": imports,
        "Modules/getpath.c": replace_body(
            read("Modules/getpath.c"), "_PyConfig_InitPathConfig", "return PyStatus_Ok();"
        ),
        "Objects/unicodeobject.c": replace_body(
            read("Objects/unicodeobject.c"), "config_get_codec_name", "return 0;"
        ),
        "Python/frozen.c": without_frozen_modules(read("Python/frozen.c")),
        # These connect to JavaScript's file system and signals.
        "Python/emscripten_syscalls.c": "",
        "Python/emscripten_signal.c": "",
        "Include/internal/pycore_emscripten_signal.h": SIGNALS,
    }


def without_frozen_modules(text: str) -> str:
    """Empty the lists in frozen.c. The bundle has all modules, in a smaller form."""
    text = re.sub(r'^#include "frozen_modules/.*"\n', "", text, flags=re.MULTILINE)
    for table in ("bootstrap_modules", "stdlib_modules", "test_modules"):
        start = text.index("{", text.index(f"_frozen {table}[]")) + 1
        end = text.index("{0, 0, 0}", start)
        text = f"{text[:start]}\n    {text[end:]}"
    return text


def build(toolchain: Toolchain) -> Path:
    """The folder with ``source`` and ``target``, whose library is built."""
    original = source(toolchain)
    changed = edits(original)
    # The helper programs of the build run on this Python.
    helper = Path(sysconfig.get_config_var("BINDIR")) / "python3.14"

    def make(folder: Path) -> None:
        copy, target = folder / "source", folder / "target"
        ignore = shutil.ignore_patterns("test", "Doc", ".unpacked")
        shutil.copytree(original, copy, ignore=ignore, symlinks=True)
        (copy / "Lib" / "test").mkdir(exist_ok=True)
        for file, text in changed.items():
            (copy / file).write_text(text or "typedef int empty;\n", "utf-8", "surrogateescape")
        target.mkdir()
        site = (copy / "Tools/wasm/emscripten/config.site-wasm32-emscripten").read_text()
        site += "".join(f"\npy_cv_module_{name}=n/a" for name in UNSUPPORTED)
        (target / "config.site").write_text(site + "\n")
        # Naming these libraries keeps configure from downloading ports of them.
        toolchain.run(
            "emconfigure", copy / "configure", "-C", "--host=wasm32-unknown-emscripten",
            f"--build={sysconfig.get_config_var('BUILD_GNU_TYPE')}",
            f"--with-build-python={helper}", "--without-pymalloc", "--without-mimalloc",
            "--without-doc-strings", "--with-system-libmpdec=no",
            "--disable-test-modules", "--disable-ipv6", "--with-ensurepip=no",
            log="cpython-configure", cwd=target, CONFIG_SITE=str(target / "config.site"),
            LIBSQLITE3_LIBS="-lsqlite3", ZLIB_LIBS="-lz", BZIP2_LIBS="-lbz2",
        )  # fmt: skip
        # Set the flags only now: optimising each of configure's probes is slow.
        # binascii has its own checksum code, so it does not need zlib.
        makefile = (target / "Makefile").read_text()
        libraries = re.findall(r"^LIB(?:HACL|EXPAT|MPDEC)\w*_(?:A|LIB_STATIC)\s*=\s*(\S+\.a)", makefile, re.M)
        toolchain.run(
            "emmake", "make", f"-j{toolchain.jobs}", f"OPT={FLAGS}", "MODULE_BINASCII_CFLAGS=",
            "libpython3.14.a", *sorted(set(libraries)), log="cpython-make", cwd=target,
        )  # fmt: skip

    key = [VERSION, FLAGS, *UNSUPPORTED, *(part for item in changed.items() for part in item)]
    return toolchain.cached("cpython", key, make)


def includes(toolchain: Toolchain, folder: Path) -> list[Path]:
    """The headers, in a folder that stays the same as long as they do.

    What was compiled with them is then still good after a change in the interpreter.
    """
    original, config = folder / "source" / "Include", folder / "target" / "pyconfig.h"
    files = sorted(original.rglob("*.h"))

    def copy(target: Path) -> None:
        shutil.copytree(original, target, dirs_exist_ok=True)
        shutil.copyfile(config, target / "pyconfig.h")

    key = [config.read_bytes()]
    for file in files:
        key += [str(file.relative_to(original)), file.read_bytes()]
    return [toolchain.cached("cpython-headers", key, copy)]


def libraries(folder: Path) -> list[Path]:
    target = folder / "target"
    return [target / "libpython3.14.a", *sorted((target / "Modules").rglob("*.a"))]


def modules(folder: Path) -> dict[str, str]:
    """The start function of each C module that the library contains."""
    config = (folder / "target" / "Modules" / "config.c").read_text()
    return dict(re.findall(r'^ *\{"(\w+)", *(\w+)\}', config, re.MULTILINE))
