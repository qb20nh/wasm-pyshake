"""Calls blocks.js, which works on the blocks of code in a WebAssembly file."""

from __future__ import annotations

import json
import subprocess
import tempfile
from collections import defaultdict
from collections.abc import Set
from pathlib import Path

SCRIPT = Path(__file__).resolve().with_name("blocks.js")


def node(*arguments: str | Path) -> None:
    subprocess.run(["node", SCRIPT, *arguments], check=True)


def instrument(wasm: Path, out: Path) -> None:
    node("instrument", wasm, out)


def strip(wasm: Path, marks: bytes, out: Path) -> None:
    with tempfile.TemporaryDirectory() as folder:
        path = Path(folder, "marks")
        path.write_bytes(marks)
        node("strip", wasm, path, out)


def prune(wasm: Path) -> None:
    """Leave functions out of the file that only stop the program."""
    node("prune", wasm, wasm)


def stops(wasm: Path) -> dict[str, int]:
    """How many ``functions`` only stop the program, and how many ``slots`` ``of`` the function table have one."""
    return _numbers("stops", wasm)


def _numbers(mode: str, wasm: Path) -> list[int] | dict[str, int]:
    with tempfile.TemporaryDirectory() as folder:
        path = Path(folder, "numbers")
        node(mode, wasm, path)
        return json.loads(path.read_text())


def owners(wasm: Path) -> list[int]:
    """The function that each block is in."""
    return _numbers("owners", wasm)


def filled(wasm: Path) -> list[int]:
    """For each block, whether it has code, and does not only stop the program."""
    return _numbers("filled", wasm)


def constants(wasm: Path) -> list[int]:
    return _numbers("constants", wasm)


def insure(
    owners: list[int],
    early: bytes,
    marks: bytes,
    limit: int = 10,
    always: Set[int] = frozenset(),
) -> bytes:
    """Mark more blocks, which other inputs are likely to need.

    Args:
        early: marks from the first few inputs
        marks: marks from all inputs
        limit: how many blocks without a mark a function can have to stay whole
        always: functions that stay whole
    """
    places = defaultdict(list)
    for place, owner in enumerate(owners):
        places[owner].append(place)
    result = bytearray(marks[: len(owners)])
    for owner, own in places.items():
        ran = [place for place in own if marks[place]]
        late = any(not early[place] for place in ran)
        few = len(own) - len(ran) <= limit
        if owner in always or (ran and (late or few)):
            for place in own:
                result[place] = 1
    return bytes(result)
