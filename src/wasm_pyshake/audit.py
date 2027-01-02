"""Look for code and data in a finished file that no call uses."""

from __future__ import annotations

import subprocess
from dataclasses import dataclass
from pathlib import Path

from wasm_pyshake import blocks
from wasm_pyshake.verify import NEVER, Measured, run
from wasm_pyshake.wasm import DATA, Reader, custom_sections, read_memory, sections, unpack

# The note of a byte that the program read, see runtime/node.js.
READ = 3
PAGE = 65536


@dataclass(frozen=True)
class Audit:
    """
    Args:
        blocks: how many blocks of code there are, without those that only stop the program
        unused_blocks: how many of them no call ran
        data: how many bytes of data there are, without zeros
        unused_data: how many of them no call read
        table: how many functions there are in the table for calls by number
        unused_table: how many of them only stop the program
        stops: how many functions of the file only stop the program
        missing: how many calls needed the full build
    """

    blocks: int
    unused_blocks: int
    data: int
    unused_data: int
    missing: int
    table: int = 0
    unused_table: int = 0
    stops: int = 0

    def __str__(self) -> str:
        return (
            f"{self.unused_blocks:,} of {self.blocks:,} blocks of code never ran, and "
            f"{self.unused_data:,} of {self.data:,} bytes of data were never read. "
            f"{self.unused_table:,} of {self.table:,} entries of the function table and {self.stops:,} functions only stop the program"
        )


def memory(wasm: bytes) -> bytes:
    """The data of a file, from address zero."""
    if packed := custom_sections(wasm).get("pyshake.data"):
        return unpack(packed)
    return bytes(next((read_memory(body) for number, body in sections(wasm) if number == DATA), b""))


def merged(one: bytes, other: bytes) -> bytes:
    """The notes of two runs together. One that stopped early has fewer, or none."""
    return bytes(map(max, *(notes.ljust(max(len(one), len(other)), b"\0") for notes in (one, other))))


def _measure(folder: Path, name: str, app: str | None, inputs: list[dict], **what: bool | str) -> Measured:
    found = run(folder, (name, app), inputs, **what)
    (folder / name).unlink()
    return found


def marks(folder: Path, wasm: str, app: str | None, inputs: list[dict]) -> tuple[bytes, Measured]:
    """For each block, whether a call ran it."""
    name = f"marking-{wasm}"
    blocks.instrument(folder / wasm, folder / name)
    found = _measure(folder, name, app, inputs, cover=True)
    return bytes(call != NEVER for call in found.first), found


def notes(folder: Path, wasm: str, app: str | None, inputs: list[dict], **more: str) -> tuple[bytes, bytes, Measured]:
    """For each byte of data, what the calls did with it, see runtime/node.js. And for each
    instruction that writes memory, whether it replaced data that nobody had read."""
    name = f"tracing-{wasm}"
    end = len(memory((folder / wasm).read_bytes()))
    subprocess.run(["node", blocks.SCRIPT.with_name("trace.js"), folder / wasm, folder / name, str(end)], check=True)
    found = _measure(folder, name, app, inputs, used=True, **more)
    pages = max(1, -(-end // PAGE))
    return found.used[:end], found.used[pages * PAGE :], found


def audit(folder: Path, wasm: str, app: str | None, inputs: list[dict]) -> Audit:
    filled = blocks.filled(folder / wasm)
    ran, found = marks(folder, wasm, app, inputs)
    used, _, _ = notes(folder, wasm, app, inputs)
    data = memory((folder / wasm).read_bytes())
    stops = blocks.stops(folder / wasm)
    return Audit(
        blocks=sum(filled),
        unused_blocks=sum(1 for full, mark in zip(filled, ran) if full and not mark),
        data=sum(1 for value in data if value),
        unused_data=sum(1 for value, note in zip(data, used, strict=True) if value and note != READ),
        missing=sum(outcome.missing is not None for outcome in found.outcomes),
        table=stops["of"],
        unused_table=stops["slots"],
        stops=stops["functions"],
    )
