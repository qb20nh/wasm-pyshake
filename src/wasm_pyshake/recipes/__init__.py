"""How to build each C library for WebAssembly.

A recipe has what a build needs, and nothing about what a program uses.
"""

from __future__ import annotations

import re
import sys
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path

from wasm_pyshake.toolchain import Toolchain


@dataclass(frozen=True)
class Recipe:
    """A Python package with C code.

    Args:
        modules: the name of the C function that starts each module, by module
        python: the folder with the package's Python code
        compile: makes the archives to link, given the folders of CPython's headers
        link: more options for the linker
        needs: other packages with recipes that it needs
    """

    name: str
    modules: dict[str, str]
    python: Callable[[Toolchain], Path]
    compile: Callable[[Toolchain, list[Path]], list[Path]] = field(compare=False)
    link: tuple[str, ...] = ()
    needs: tuple[str, ...] = ()


# Calls in which C code gives the name of a Python object, or of a module.
C_LOOKUP = re.compile(
    r"\b\w*(?:AttrString|CallMethod\w*|call_typing_\w+|ImportModule\w*|cache_import\w*|IMPORT_GLOBAL|INTERN_STRING|InternFromString)\(([^;]*?)\)"
)
C_NAME = re.compile(r"_Py_ID\((\w+)\)")


def names_in_c(text: str) -> set[str]:
    """Names of Python objects that this C code looks up."""
    names = set(C_NAME.findall(text))
    for arguments in C_LOOKUP.findall(text):
        names |= set(re.findall(r'"([A-Za-z_][\w.]*)"', arguments))
    return names


def names_in_folder(folder: Path) -> set[str]:
    names = set()
    for path in (path for kind in ("*.c", "*.cpp") for path in folder.rglob(kind)):
        if "test" not in path.name:
            names |= names_in_c(path.read_text("utf-8", "surrogateescape"))
    return names


def replace_body(text: str, function: str, body: str) -> str:
    """Give a C function another body."""
    # Clinic can leave a comment before the body.
    pattern = rf"^[ ]*(?:\w[\w \t*()]*[ *])?{function}\([^;{{}}]*?\)\s*(?:/\*[^/]*\*/\s*)?\{{"
    matches = list(re.finditer(pattern, text, re.MULTILINE))
    if len(matches) != 1:
        sys.exit(f"Expected one C function {function}, found {len(matches)}")
    (match,) = matches
    end = text.index("\n}", match.end())
    return f"{text[: match.end()]}\n    {body}{text[end:]}"


def replace_once(text: str, old: str, new: str) -> str:
    if text.count(old) != 1:
        sys.exit(f"Expected this C code once, found it {text.count(old)} times: {old!r}")
    return text.replace(old, new)
