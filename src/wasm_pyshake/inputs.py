"""Draws inputs for an entry function, and turns them into bytes."""

from __future__ import annotations

import marshal
import random
from collections.abc import Callable, Iterator
from itertools import product

from hypothesis import HealthCheck, Phase, given, settings
from hypothesis import strategies as st
from hypothesis.statistics import collector

from wasm_pyshake.entry import Entry

# How many random bytes Hypothesis gets for one input.
ENTROPY = 8192
PLAIN = (type(None), bool, int, float, str, bytes)
# What Hypothesis says once it has generated everything that a strategy allows.
EXHAUSTED = "nothing left to do"


def encode(kwargs: dict) -> bytes:
    """The form in which arguments travel to the WebAssembly build."""
    check(kwargs)
    return marshal.dumps(kwargs, 2)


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
        return dict(zip(self.names, values, strict=True))

    def from_bytes(self, data: bytes) -> dict | None:
        """The input that these random bytes make, if they make one."""
        self._drawn.clear()
        self._fuzz(data)
        return self._named(self._drawn[0]) if self._drawn else None

    def independent(self, seed: int) -> Iterator[dict]:
        """Inputs that do not depend on each other, so that they can be counted."""
        source = random.Random(seed)
        while True:
            if (value := self.from_bytes(source.randbytes(ENTROPY))) is not None:
                yield value

    def varied(self, count: int) -> list[dict]:
        """Different inputs with many extreme values. They do depend on each other."""
        drawn: list[tuple] = []
        self._test(st.tuples(*self.strategies), drawn, count)()
        return [self._named(value) for value in drawn]

    def exhaustive(self, limit: int) -> list[dict] | None:
        """Every possible input, or None if there are more than ``limit``."""
        values = self._all(st.tuples(*self.strategies), limit)
        return None if values is None else [self._named(value) for value in values]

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
