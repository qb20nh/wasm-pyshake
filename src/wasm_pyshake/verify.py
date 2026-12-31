"""Run a build and ordinary Python on the same inputs, and compare."""

from __future__ import annotations

import base64
import json
import subprocess
import sys
import tempfile
from dataclasses import dataclass
from pathlib import Path

from wasm_pyshake.entry import Entry
from wasm_pyshake.inputs import decode, encode
from wasm_pyshake.link import RUNTIME


@dataclass(frozen=True)
class Outcome:
    """What a call gave. ``full`` tells whether it needed the full build."""

    result: bytes | str | None = None
    error: str | None = None
    full: bool = False


def expected(entry: Entry, kwargs: dict) -> Outcome:
    """The outcome in ordinary Python."""
    try:
        result = entry.function(**decode(encode(kwargs)))
    except Exception as error:
        return Outcome(error=f"{type(error).__name__}: {error}")
    if type(result) not in (bytes, str):
        kind = type(result).__qualname__
        return Outcome(error=f"TypeError: {entry.name}() must return bytes or str, not {kind}")
    return Outcome(result)


def run(folder: Path, wasm: str, app: str, inputs: list[dict]) -> list[Outcome]:
    """The outcomes in a WebAssembly build, one call after the other."""
    with tempfile.TemporaryDirectory() as temporary:
        data, output = Path(temporary, "inputs"), Path(temporary, "outputs")
        calls = [encode(kwargs) for kwargs in inputs]
        data.write_bytes(b"".join(len(call).to_bytes(4, "little") + call for call in calls))
        command = ["node", RUNTIME / "node.js", folder, wasm, app, data, output]
        done = subprocess.run(command, capture_output=True, text=True)
        if done.returncode:
            sys.exit(f"The build stopped:\n{done.stderr[-3000:]}")
        return [read_outcome(json.loads(line)) for line in output.read_text().splitlines()]


def read_outcome(line: dict) -> Outcome:
    if "error" in line:
        return Outcome(error=line["error"], full=line.get("full", False))
    result: bytes | str = base64.b64decode(line["result"])
    if line["text"]:
        result = result.decode("utf-8", "surrogatepass")
    return Outcome(result, full=line.get("full", False))
