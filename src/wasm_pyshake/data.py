"""Leave out data that the remaining code cannot reach.

Missing code stops a program, but missing data would read as zeros. So this does
not look at which data a program read. It follows the notes that the linker made
of every address in the code and in the data, and leaves out only what no
remaining address leads to.
"""

from __future__ import annotations

import re
from bisect import bisect_right
from collections import defaultdict
from collections.abc import Iterable
from dataclasses import dataclass

from wasm_pyshake.wasm import (
    CUSTOM,
    DATA,
    DATA_COUNT,
    Reader,
    custom_sections,
    join,
    read_memory,
    sections,
    unsigned,
    write_memory,
)

# Kinds of notes that are about addresses in memory: in code, code, and data.
ADDRESSES = {3, 4, 5}
WITH_ADDEND = {3, 4, 5, 8, 9, 11, 14, 15, 16, 17, 21, 22, 23, 25}
# The optimiser can add numbers to an address that has no note any more. Code
# also points before the start of a table, as in ``table[x - 'A']``.
SLACK = 256


@dataclass(frozen=True)
class Symbol:
    name: str
    start: int
    end: int


class Layout:
    """Where the linker put each piece of data, and what refers to it.

    Args:
        wasm: a file linked with ``--emit-relocs``
        link_map: what the linker wrote for ``-Map``
        plain: numbers in the code that are certainly not addresses
    """

    def __init__(self, wasm: bytes, link_map: str, plain: Iterable[int] = ()):
        self.plain = set(plain)
        notes = custom_sections(wasm)
        names, symbols = read_linking(notes["linking"])
        rows = [
            (int(address, 16), int(offset, 16), name)
            for address, offset, name in re.findall(
                r"^ *([0-9a-f]+|(?<= )-) +([0-9a-f]+) +[0-9a-f]+ (.*)$",
                link_map.replace("       - ", "       0 "),
                re.MULTILINE,
            )
        ]
        section = next(offset for _, offset, name in rows if name.strip() == "DATA")
        base, shift = {}, []
        for index, (address, _, name) in enumerate(rows):
            if name.strip() in names and name.strip() == name:
                base[name] = address
                first_address, first_offset, _ = rows[index + 1]
                shift.append((first_offset - section, first_address))
        shift.sort()
        self.symbols = [
            symbol and Symbol(symbol[0], base[names[symbol[1]]] + symbol[2], base[names[symbol[1]]] + symbol[2] + symbol[3])
            for symbol in symbols
        ]
        self.ordered = sorted(
            (i for i, s in enumerate(self.symbols) if s and s.end > s.start),
            key=lambda i: self.symbols[i].start,
        )
        self.starts = [self.symbols[i].start for i in self.ordered]
        self.longest = max((s.end - s.start for s in self.symbols if s), default=0)

        # Addresses in the code, and the pieces of data that they are about.
        self.code: dict[int, set[int]] = defaultdict(set)
        for _, symbol, addend in read_notes(notes.get("reloc.CODE")):
            if self.symbols[symbol]:
                self.code[(self.symbols[symbol].start + addend) % 2**32].add(symbol)
        # Pieces of data that have the address of another one.
        self.inside: dict[int, set[int]] = defaultdict(set)
        for offset, symbol, _ in read_notes(notes.get("reloc.DATA")):
            first_offset, first_address = shift[bisect_right(shift, (offset, 2**32)) - 1]
            for holder in self.around(first_address + offset - first_offset):
                self.inside[holder].add(symbol)

    def targets(self) -> dict[int, set[str]]:
        return {address: {self.symbols[i].name for i in found} for address, found in self.code.items()}

    def find(self, name: str) -> int:
        """The address of the only piece of data with this name."""
        (address,) = {symbol.start for symbol in self.symbols if symbol and symbol.name == name}
        return address

    def around(self, address: int, slack: int = 0) -> set[int]:
        """Pieces that have this address, or start up to ``slack`` after it."""
        found = set()
        index = bisect_right(self.starts, address + slack) - 1
        while index >= 0 and self.starts[index] + self.longest > address:
            symbol = self.symbols[self.ordered[index]]
            if address < symbol.end:
                found.add(self.ordered[index])
            index -= 1
        return found

    def reachable(self, numbers: Iterable[int]) -> set[int]:
        """The pieces of data that code with these numbers in it can reach."""
        found: set[int] = set()
        for number in numbers:
            if number < self.starts[0]:
                continue  # Too small for an address.
            exact = self.code.get(number, set())
            if number in self.plain and not exact:
                continue
            found |= exact | self.around(number, 0 if exact else SLACK)
        queue = list(found)
        while queue:
            for symbol in self.inside.get(queue.pop(), set()) - found:
                found.add(symbol)
                queue.append(symbol)
        return found


def read_notes(body: bytes | None) -> list[tuple[int, int, int]]:
    """The offset, symbol and addend of every note about an address in memory."""
    if body is None:
        return []
    reader = Reader(body)
    reader.unsigned()  # which section the notes are about
    notes = []
    for _ in range(reader.unsigned()):
        kind, offset, symbol = reader.byte(), reader.unsigned(), reader.unsigned()
        addend = reader.signed() if kind in WITH_ADDEND else 0
        if kind in ADDRESSES:
            notes.append((offset, symbol, addend))
        elif kind in WITH_ADDEND - {8, 9, 22}:
            raise ValueError(f"The linker used an address in a way that is not supported: {kind}")
    return notes


def read_linking(body: bytes) -> tuple[list[str], list[tuple[str, int, int, int] | None]]:
    """The names of the segments; and name, segment, offset and size of data symbols."""
    reader = Reader(body)
    reader.unsigned()  # the version
    segments: list[str] = []
    symbols: list[tuple[str, int, int, int] | None] = []
    while reader.position < len(body):
        kind, size = reader.byte(), reader.unsigned()
        end = reader.position + size
        if kind == 5:
            for _ in range(reader.unsigned()):
                segments.append(reader.text())
                reader.unsigned(), reader.unsigned()  # alignment and flags
        elif kind == 8:
            for _ in range(reader.unsigned()):
                symbols.append(read_symbol(reader))
        reader.position = end
    return segments, symbols


def read_symbol(reader: Reader) -> tuple[str, int, int, int] | None:
    kind, flags = reader.byte(), reader.unsigned()
    undefined, named = flags & 0x10, flags & 0x40
    if kind == 1:
        name = reader.text()
        if undefined:
            return None
        return name, reader.unsigned(), reader.unsigned(), reader.unsigned()
    reader.unsigned()  # a function, global, section, tag or table
    if kind != 3 and (not undefined or named):
        reader.text()
    return None


def is_note(number: int, body: bytes) -> bool:
    return number == CUSTOM and Reader(body).text().startswith(
        ("reloc.", "linking", ".objcopy", "name", "producers", ".debug", "target_features")
    )


def without_notes(wasm: bytes) -> bytes:
    """The same file without names, and what the linker wrote for ``Layout``."""
    return join([part for part in sections(wasm) if not is_note(*part)])


def strip_data(wasm: bytes, layout: Layout, numbers: Iterable[int]) -> bytes:
    """The same file without unreachable data, and without the linker's notes.

    Args:
        numbers: every number in the code of ``wasm``
    """
    live = layout.reachable(numbers)
    parts = []
    for number, body in sections(wasm):
        if is_note(number, body):
            continue
        if number == DATA:
            memory = read_memory(body)
            original = bytes(memory)
            for index, symbol in enumerate(layout.symbols):
                if symbol and index not in live:
                    size = min(symbol.end, len(memory)) - symbol.start
                    memory[symbol.start : symbol.start + size] = bytes(max(0, size))
            # Strings can share their ends.
            for index in live:
                symbol = layout.symbols[index]
                memory[symbol.start : symbol.end] = original[symbol.start : symbol.end]
            count, body = write_memory(memory)
        parts.append((number, body))
    return join([(n, unsigned(count) if n == DATA_COUNT else body) for n, body in parts])


def clear_freed(memory: bytearray, start: int) -> None:
    """Zero what is left in blocks that the program gave back to ``malloc``.

    Nobody may look at that. Otherwise a call that gets such a block would seem to replace
    something. In memory, each block follows the one before, with its size and in the second
    lowest bit whether it is in use. A free one starts with the lists of ``malloc``.
    """
    while start + 8 <= len(memory):
        word = int.from_bytes(memory[start + 4 : start + 8], "little")
        size = word & ~7
        if size < 16 or start + size > len(memory):
            break
        if not word & 2 and size > FREE_HEAD:
            memory[start + FREE_HEAD : start + size] = bytes(size - FREE_HEAD)
        start += size


FREE_HEAD = 32


def first_block(memory: bytes, start: int) -> int:
    """Where the blocks of ``malloc`` begin, which is a little after ``start``."""

    def blocks(at: int) -> int:
        count = 0
        while at + 8 <= len(memory):
            size = int.from_bytes(memory[at + 4 : at + 8], "little") & ~7
            if size < 16 or at + size > len(memory):
                break
            count, at = count + 1, at + size
        return count

    return max(range(start, start + 24, 4), key=blocks)
