"""Draws inputs for an entry function, and turns them into bytes."""

from __future__ import annotations

import marshal
import math
import random
from collections.abc import Callable, Iterator
from itertools import product

from hypothesis import HealthCheck, Phase, given, settings
from hypothesis import strategies as st
from hypothesis.control import BuildContext
from hypothesis.errors import UnsatisfiedAssumption
from hypothesis.internal.conjecture.data import ConjectureData, StopTest
from hypothesis.statistics import collector

from wasm_pyshake.entry import Entry

# How many random bytes Hypothesis gets for one input.
ENTROPY = 8192
# Tables about characters have an entry for each. Up to this one, all are tried.
CHARACTERS = 0x250
# How long a text to put them in, if longer ones are allowed too.
WINDOW = 16
PLAIN = (type(None), bool, int, float, str, bytes)
# What Hypothesis says once it has generated everything that a strategy allows.
EXHAUSTED = "nothing left to do"


def encode(kwargs: dict) -> bytes:
    """The form in which arguments travel to the WebAssembly build."""
    check(kwargs)
    return marshal.dumps(kwargs, 2)


# The largest whole number that JavaScript does not round.
SAFE = 2**53 - 1


def as_sent(value: object) -> object:
    """The same value as it comes from JavaScript, which has no tuples, and no whole floats.

    A build that was never measured with a list would be surprised by one.
    """
    kind = type(value)
    if kind in (list, tuple):
        return [as_sent(item) for item in value]
    if kind is dict:
        return {key: as_sent(item) for key, item in value.items()}
    if kind is float and value.is_integer() and abs(value) <= SAFE and (value or math.copysign(1, value) > 0):
        return int(value)
    return value


def decode(data: bytes) -> dict:
    return marshal.loads(data)


def check(value: object) -> None:
    kind = type(value)
    if kind in (list, tuple):
        for item in value:
            check(item)
    elif kind is dict:
        for item in value.items():
            check(item)
    elif kind not in PLAIN:
        raise TypeError(f"An entry function cannot take a value of type {kind.__name__}")


def windows(letters: list[str], size: int, each: bool) -> Iterator[str]:
    """Texts of this size. Each letter of ASCII starts one, and each other one is in one.

    Args:
        each: whether the others start one too
    """
    near, far = [c for c in letters if c < "\x80"], [c for c in letters if c >= "\x80"]
    for own, step in (near, 1), (far, 1 if each else size):
        for start in range(0, len(own), step):
            yield "".join(own[(start + i) % len(own)] for i in range(size))


class Sampler:
    def __init__(self, entry: Entry):
        self.names = list(entry.strategies)
        self.strategies = list(entry.strategies.values())
        self._drawn: list[tuple] = []
        self._fuzz = self._test(st.tuples(*self.strategies), self._drawn).hypothesis.fuzz_one_input

    @staticmethod
    def _test(strategy: st.SearchStrategy, drawn: list, count: int = 1) -> Callable[[], None]:
        @settings(
            database=None,
            deadline=None,
            derandomize=True,
            max_examples=count,
            phases=[Phase.generate],
            suppress_health_check=list(HealthCheck),
        )
        @given(strategy)
        def test(value):
            drawn.append(value)

        return test

    def _named(self, values: tuple) -> dict:
        return as_sent(dict(zip(self.names, values, strict=True)))

    def from_bytes(self, data: bytes) -> dict | None:
        """The input that these random bytes make, if they make one."""
        self._drawn.clear()
        self._fuzz(data)
        return self._named(self._drawn[0]) if self._drawn else None

    def independent(self, seed: int) -> Iterator[dict]:
        """Inputs that do not depend on each other, so that they can be counted."""
        source = random.Random(f"{seed}")  # A number would lose its sign.
        while True:
            if (value := self.from_bytes(source.randbytes(ENTROPY))) is not None:
                yield value

    def varied(self, count: int) -> list[dict]:
        """Different inputs with many extreme values. They do depend on each other."""
        drawn: list[tuple] = []
        self._test(st.tuples(*self.strategies), drawn, count)()
        return [self._named(value) for value in drawn]

    def sweeping(self, attempts: int = 200, each: bool = False) -> list[dict]:
        """Inputs that have each character of the usual scripts in each place for text.

        A program that looks up characters in a table can work for all others without
        reading what it has for this one. So being near is not enough.

        Args:
            each: whether each character starts a text, which is short then. Programs such as
                ``text[0].upper()`` use the object for that one.
        """
        seen = set()
        inputs = []
        source = random.Random(0)
        for _ in range(attempts):
            data = ConjectureData(random=random.Random(source.random()))
            if self._draw(data) is None:
                continue
            for place, node in enumerate(data.nodes):
                if node.type != "string" or not node.constraints["max_size"]:
                    continue
                least, most = node.constraints["min_size"], node.constraints["max_size"]
                alphabet = node.constraints["intervals"]
                if (kind := (alphabet, least, most)) in seen:
                    continue
                seen.add(kind)
                letters = [chr(n) for start, end in alphabet.intervals for n in range(start, min(end + 1, CHARACTERS))]
                size = max(least, min(most, 2 if each else WINDOW))
                for text in windows(letters, size, each):
                    choices = [*data.choices[:place], text, *data.choices[place + 1 :]]
                    if (value := self._draw(ConjectureData.for_choices(choices))) is not None:
                        inputs.append(value)
        return inputs

    def _draw(self, data: ConjectureData) -> dict | None:
        try:
            with BuildContext(data, is_final=False, wrapped_test=lambda: None):
                return self._named(data.draw(st.tuples(*self.strategies)))
        except (StopTest, UnsatisfiedAssumption):
            return None

    def exhaustive(self, limit: int) -> list[dict] | None:
        """Every possible input, or None if there are more than ``limit``."""
        values = self._all(st.tuples(*self.strategies), limit)
        return None if values is None else list({encode(item): item for item in map(self._named, values)}.values())

    def covering(self, limit: int, seed: int) -> list[dict]:
        """Every combination of the arguments with few values, with others drawn."""
        choices: list[list] = []
        combinations = 1
        for strategy in self.strategies:
            values = self._all(strategy, limit // combinations)
            choices.append(values or [])
            combinations *= len(values or [None])
        drawn = self.independent(seed)
        inputs = []
        for combination in product(*(values or [None] for values in choices)):
            value = next(drawn)
            for name, values, chosen in zip(self.names, choices, combination, strict=True):
                if values:
                    value[name] = chosen
            inputs.append(value)
        return inputs

    def _all(self, strategy: st.SearchStrategy, limit: int) -> list | None:
        drawn: list = []
        statistics: list[dict] = []
        with collector.with_value(statistics.append):
            self._test(strategy, drawn, limit + 1)()
        if statistics[-1].get("stopped-because") != EXHAUSTED:
            return None
        # Overlapping strategies give some values twice.
        return list({encode({"": value}): value for value in drawn}.values())
