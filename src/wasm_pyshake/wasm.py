"""Just enough of the WebAssembly file format to change its data."""

from __future__ import annotations

from collections.abc import Iterator

CUSTOM = 0
DATA = 11
DATA_COUNT = 12


class Reader:
    def __init__(self, data: bytes, position: int = 0):
        self.data = data
        self.position = position

    def byte(self) -> int:
        self.position += 1
        return self.data[self.position - 1]

    def unsigned(self) -> int:
        result = shift = 0
        while True:
            byte = self.byte()
            result |= (byte & 127) << shift
            shift += 7
            if byte < 128:
                return result

    def signed(self) -> int:
        result = shift = 0
        while True:
            byte = self.byte()
            result |= (byte & 127) << shift
            shift += 7
            if byte < 128:
                return result - (1 << shift) if byte & 64 else result

    def take(self, size: int) -> bytes:
        self.position += size
        return self.data[self.position - size : self.position]

    def text(self) -> str:
        return self.take(self.unsigned()).decode()


def unsigned(value: int) -> bytes:
    result = bytearray()
    while value > 127:
        result.append(value & 127 | 128)
        value >>= 7
    return bytes([*result, value])


def signed(value: int) -> bytes:
    result = bytearray()
    while not -64 <= value < 64:
        result.append(value & 127 | 128)
        value >>= 7
    return bytes([*result, value & 127])


def sections(wasm: bytes) -> Iterator[tuple[int, bytes]]:
    reader = Reader(wasm, 8)
    while reader.position < len(wasm):
        number = reader.byte()
        yield number, reader.take(reader.unsigned())


def custom_sections(wasm: bytes) -> dict[str, bytes]:
    found = {}
    for number, body in sections(wasm):
        if number == CUSTOM:
            reader = Reader(body)
            name = reader.text()
            found[name] = body[reader.position :]
    return found


def function_names(wasm: bytes) -> dict[int, str]:
    """Names by number, from the section for debuggers."""
    names = {}
    body = custom_sections(wasm).get("name", b"")
    reader = Reader(body)
    while reader.position < len(body):
        kind, size = reader.byte(), reader.unsigned()
        end = reader.position + size
        if kind == 1:
            for _ in range(reader.unsigned()):
                number = reader.unsigned()
                names[number] = reader.text()
        reader.position = end
    return names


def imported_functions(wasm: bytes) -> int:
    for number, body in sections(wasm):
        if number == 2:
            reader = Reader(body)
            count = 0
            for _ in range(reader.unsigned()):
                reader.text(), reader.text()
                kind = reader.byte()
                if kind == 0:
                    count += 1
                    reader.unsigned()
                elif kind == 3:
                    reader.byte(), reader.byte()
                elif kind == 4:
                    reader.byte(), reader.unsigned()
                else:  # a table or a memory
                    if kind == 1:
                        reader.byte()
                    if reader.unsigned() & 1:
                        reader.unsigned()
                    reader.unsigned()
            return count
    return 0


def join(parts: list[tuple[int, bytes]]) -> bytes:
    header = b"\0asm\1\0\0\0"
    return header + b"".join(bytes([n]) + unsigned(len(body)) + body for n, body in parts)


def read_memory(body: bytes) -> bytearray:
    """The start of the memory that a data section fills."""
    reader = Reader(body)
    memory = bytearray()
    for _ in range(reader.unsigned()):
        if reader.unsigned() != 0 or reader.byte() != 0x41:
            raise ValueError("Expected data with a fixed address")
        address = reader.signed()
        reader.byte()  # the end of the address
        data = reader.take(reader.unsigned())
        memory.extend(bytes(max(0, address + len(data) - len(memory))))
        memory[address : address + len(data)] = data
    return memory


def unpack(packed: bytes) -> bytes:
    """The memory that guard.js packed."""
    reader = Reader(packed)
    gaps = [reader.unsigned() for _ in range(reader.unsigned())]
    lengths = [reader.unsigned() for _ in gaps]
    words = sum(lengths)
    content = bytearray(words * 4)
    for place in range(4):
        content[place::4] = reader.take(words)
    reader = Reader(bytes(content))
    return b"".join(bytes(gap * 4) + reader.take(length * 4) for gap, length in zip(gaps, lengths, strict=True))


# A new segment costs about this many bytes, so shorter runs of zeros stay.
GAP = 12


def write_memory(memory: bytes) -> tuple[int, bytes]:
    """The number of segments, and a data section that fills this memory."""
    segments = []
    position = 0
    while position < len(memory):
        if not memory[position]:
            position += 1
            continue
        end = memory.find(bytes(GAP), position)
        end = len(memory) if end < 0 else end
        data = bytes(memory[position:end]).rstrip(b"\0")
        segments.append(b"\0\x41" + signed(position) + b"\x0b" + unsigned(len(data)) + data)
        position = end
    return len(segments), unsigned(len(segments)) + b"".join(segments)


# In the symbols of an object file: https://github.com/WebAssembly/tool-conventions
SYMBOLS, COMDAT = 8, 7
BINDING, LOCAL, UNDEFINED, OWN_NAME = 0x03, 0x02, 0x10, 0x40


def close(wasm: bytes, keep: str) -> bytes:
    """An object file whose symbols only it can use, except those that start with ``keep``.

    Two files can then have different things with the same name, as shared libraries can.
    """
    parts = []
    for number, body in sections(wasm):
        reader = Reader(body)
        if number == CUSTOM and reader.text() == "linking":
            head = body[: reader.position]
            result = unsigned(reader.unsigned())  # the version
            while reader.position < len(body):
                kind, inner = reader.byte(), reader.take(reader.unsigned())
                if kind == SYMBOLS:
                    inner = _close_symbols(inner, keep)
                if kind != COMDAT:  # That is for things that files share by their names.
                    result += bytes([kind]) + unsigned(len(inner)) + inner
            body = head + result
        parts.append((number, body))
    return join(parts)


def _close_symbols(body: bytes, keep: str) -> bytes:
    reader = Reader(body)
    count = reader.unsigned()
    result = unsigned(count)
    for _ in range(count):
        kind, flags = reader.byte(), reader.unsigned()
        start = reader.position
        name = ""
        if kind == 1:  # data
            name = reader.text()
            if not flags & UNDEFINED:
                reader.unsigned(), reader.unsigned(), reader.unsigned()
        else:
            reader.unsigned()
            if kind != 3 and (not flags & UNDEFINED or flags & OWN_NAME):
                name = reader.text()
        if not flags & UNDEFINED and kind != 3 and not name.startswith(keep):
            flags = flags & ~BINDING | LOCAL
        result += bytes([kind]) + unsigned(flags) + body[start : reader.position]
    return result
