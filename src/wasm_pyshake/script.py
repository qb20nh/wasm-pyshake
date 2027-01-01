"""Put the JavaScript of a build into one small file."""

from __future__ import annotations

import re
import subprocess
from pathlib import Path

from wasm_pyshake.toolchain import Toolchain

IMPORT = re.compile(r'^import \{([^}]*)\} from "\./([\w.]+)";\n', re.MULTILINE)
EXPORT = re.compile(r"^export (?:async )?(?:function|class|const|let) (\w+)", re.MULTILINE)
LIST = re.compile(r"^export \{([^}]*)\};\n", re.MULTILINE)


def bundle(toolchain: Toolchain, main: Path, other: dict[str, str] = {}, changes: dict[str, str] = {}) -> str:
    """A module that does the same as ``main`` and everything that it imports.

    Args:
        other: text of files that are not next to ``main``, by name
        changes: what to replace in the text of ``main``
    """
    done: dict[str, str] = {}

    def wrap(name: str) -> None:
        """Turn a module into an expression with its exports, after those that it imports."""
        text = other[name] if name in other else (main.parent / name).read_text()
        for needed in dict.fromkeys(file for _, file in IMPORT.findall(text)):
            if needed not in done:
                wrap(needed)
        names = EXPORT.findall(text) + [item.strip() for part in LIST.findall(text) for item in part.split(",")]
        text = IMPORT.sub(lambda match: f"const {{{match[1].replace(' as ', ': ')}}} = {variable(match[2])};\n", text)
        text = re.sub(r"^export (?!\{)", "", LIST.sub("", text), flags=re.MULTILINE)
        done[name] = f"const {variable(name)} = (() => {{\n{text}\nreturn {{{', '.join(names)}}};\n}})();\n"

    def variable(name: str) -> str:
        return "$" + re.sub(r"\W", "_", name)

    text = other.get(main.name) or main.read_text()
    for old, new in changes.items():
        if text.count(old) != 1:
            raise ValueError(f"Expected this once: {old}")
        text = text.replace(old, new)
    other = {**other, main.name: text}
    wrap(main.name)
    names = EXPORT.findall(text) + [item.strip() for part in LIST.findall(text) for item in part.split(",")]
    whole = "".join(done.values()) + f"const {{{', '.join(names)}}} = {variable(main.name)};\nexport {{{', '.join(names)}}};\n"
    terser = toolchain.emsdk / "upstream/emscripten/node_modules/terser/bin/terser"
    command = ["node", terser, "--module", "--compress", "passes=3,unsafe_arrows=true", "--mangle", "--ecma", "2022"]
    return subprocess.run(command, input=whole, capture_output=True, text=True, check=True).stdout
