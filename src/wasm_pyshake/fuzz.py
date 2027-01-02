"""Look for inputs that make a program do something new."""

from __future__ import annotations

import random
import sys
import time
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from types import CodeType

from wasm_pyshake.entry import Entry
from wasm_pyshake.inputs import ENTROPY, Sampler

Place = tuple[str, int, int]  # a file, a line, and where the code goes on


class Coverage:
    """Notes which way each branch in some folders goes, while used in ``with``."""

    def __init__(self, folders: list[Path]):
        self.folders = tuple(f"{folder.resolve()}/" for folder in folders)
        self.seen: set[Place] = set()
        self.codes: set[CodeType] = set()
        self.tool = sys.monitoring.COVERAGE_ID

    def __enter__(self) -> Coverage:
        monitoring = sys.monitoring
        events = monitoring.events
        monitoring.use_tool_id(self.tool, "wasm-pyshake")
        monitoring.register_callback(self.tool, events.PY_START, self._start)
        for event in (events.BRANCH_LEFT, events.BRANCH_RIGHT):
            monitoring.register_callback(self.tool, event, self._branch)
        monitoring.set_events(
            self.tool, events.PY_START | events.BRANCH_LEFT | events.BRANCH_RIGHT
        )
        return self

    def __exit__(self, *_) -> None:
        sys.monitoring.set_events(self.tool, 0)
        sys.monitoring.free_tool_id(self.tool)

    def _ours(self, code: CodeType) -> bool:
        return code.co_filename.startswith(self.folders)

    def _start(self, code: CodeType, offset: int) -> object:
        if self._ours(code):
            self.codes.add(code)
            self.seen.add((code.co_filename, code.co_firstlineno, -1))
        return sys.monitoring.DISABLE

    def _branch(self, code: CodeType, start: int, end: int) -> object:
        if self._ours(code):
            self.seen.add((code.co_filename, start + (code.co_firstlineno << 32), end))
        return sys.monitoring.DISABLE

    def unreached(self) -> list[str]:
        """Lines of the branches that never went one of their ways."""
        lines = set()
        for code in self.codes:
            table = [(start, end, line) for start, end, line in code.co_lines() if line]
            for start, left, right in code.co_branches():
                key = start + (code.co_firstlineno << 32)
                for way in (left, right):
                    if (code.co_filename, key, way) not in self.seen:
                        line = next((line for a, b, line in table if a <= way < b), code.co_firstlineno)
                        lines.add((Path(code.co_filename).stem, line))
        return [f"{name}:{line}" for name, line in sorted(lines)]


@dataclass(frozen=True)
class Case:
    """An input, and the random bytes that Hypothesis made it from."""

    data: bytes
    kwargs: dict

    def __hash__(self) -> int:
        return hash(self.data)


class Explorer:
    """Keeps the inputs that reached something new, and varies them to get further."""

    def __init__(self, entry: Entry, seed: int, folders: list[Path] | None = None):
        self.entry = entry
        self.sampler = Sampler(entry)
        self.random = random.Random(seed)
        # Ordinary packages count, the standard library and this tool do not.
        own = Path(entry.function.__code__.co_filename).parent
        self.coverage = Coverage([own, *(folders or [])])
        self.pool: list[Case] = []

    def draw(self) -> Case:
        while True:
            data = self.random.randbytes(ENTROPY)
            if (kwargs := self.sampler.from_bytes(data)) is not None:
                return Case(data, kwargs)

    def keep(self, case: Case) -> None:
        """Vary this input too, because it did something new elsewhere."""
        self.pool.append(case)

    def vary(self) -> Case:
        """An input that is like one of those that did something new."""
        while True:
            if case := self._varied() if self.pool else self.draw():
                return case

    def _varied(self) -> Case | None:
        # The newest inputs got furthest.
        weights = range(1, len(self.pool) + 1)
        data = bytearray(self.random.choices(self.pool, weights)[0].data)
        for _ in range(self.random.choice((1, 1, 2, 4, 16))):
            # Most strategies only read the start.
            position = min(int(self.random.expovariate(1 / 64)), len(data) - 1)
            match self.random.randrange(4):
                case 0:
                    data[position] = self.random.randrange(256)
                case 1:
                    size = self.random.choice((2, 4, 8, 32))
                    data[position : position + size] = self.random.randbytes(size)
                case 2:
                    other = self.random.choice(self.pool).data
                    data[position:] = other[position:]
                case 3:
                    data[position:position] = self.random.randbytes(self.random.randint(1, 8))
        data = bytes(data[:ENTROPY])
        kwargs = self.sampler.from_bytes(data)
        return None if kwargs is None else Case(data, kwargs)

    def explore(self, seconds: float, stop: Callable[[dict], bool] | None = None) -> list[Case]:
        """Inputs that each took a branch that none before did."""
        end = time.monotonic() + seconds
        found = []
        with self.coverage:
            while time.monotonic() < end:
                case = self._varied() if self.pool and self.random.random() < 0.9 else self.draw()
                if case is None:
                    continue
                before = len(self.coverage.seen)
                try:
                    self.entry.function(**case.kwargs)
                except Exception:
                    pass  # That is a result too.
                if len(self.coverage.seen) > before:
                    self.pool.append(case)
                    found.append(case)
                    if stop and stop(case.kwargs):
                        break
        return found
