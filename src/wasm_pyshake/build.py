"""Measure, make a small build, check it with new inputs, and repeat."""

from __future__ import annotations

import sys
import time
from dataclasses import dataclass, field
from itertools import chain, islice
from pathlib import Path
from typing import Protocol

from wasm_pyshake.entry import Entry
from wasm_pyshake.fuzz import Explorer
from wasm_pyshake.inputs import Sampler, encode
from wasm_pyshake.verify import (
    Compare,
    Corpus,
    Outcome,
    expected,
    expected_all,
    mismatch,
    smallest,
    upper_bound,
)

# How often a round looks for inputs that go further than those before.
GENERATIONS = 2
# How long to look for a simpler input after a wrong result.
SHRINK_SECONDS = 60


class Small(Protocol):
    def add(self, inputs: list[dict]) -> None: ...
    def measure(self) -> list[Outcome]: ...
    def write(self, insurance: int, mode: str) -> None: ...
    def run(self, inputs: list[dict], full: bool) -> list[Outcome]: ...
    def run_whole(self, inputs: list[dict]) -> list[Outcome]: ...


@dataclass
class Settings:
    """
    Args:
        seconds: how long to look for inputs in each round
        samples: how many independent inputs to check in each round
        rounds: when to stop, although some inputs still need the full build
        limit: up to how many possible inputs all of them are used
        mode: ``safe`` or ``strip``
        insurance: how much code that did not run to keep, see ``blocks.insure``
        same: tells whether two results are equal enough
    """

    corpus: Corpus
    seconds: float = 60
    samples: int = 300
    rounds: int = 5
    limit: int = 10_000
    mode: str = "safe"
    insurance: int = 10
    same: Compare | None = None
    folders: list[Path] = field(default_factory=list)


@dataclass
class Result:
    rounds: int
    inputs: int = 0  # how many the build was measured with
    guided: int = 0  # how many the last check had that were chosen for what they reach
    trials: int = 0  # how many independent ones it had
    failures: int = 0  # how many of those needed the full build
    complete: int | None = None  # the number of possible inputs, if all were used
    unreached: list[str] = field(default_factory=list)

    @property
    def bound(self) -> float | None:
        return None if self.complete is not None else upper_bound(self.failures, self.trials)


def say(text: str) -> None:
    print(text, flush=True)


def improve(entry: Entry, small: Small, settings: Settings) -> Result:
    sampler = Sampler(entry)
    everything = sampler.exhaustive(settings.limit)
    if everything is not None:
        say(f"The entry function has {len(everything):,} possible inputs: using all of them")
        small.add(everything)
        small.measure()
        small.write(settings.insurance, settings.mode)
        check(entry, small, everything, settings)
        return Result(rounds=1, inputs=len(everything), complete=len(everything))

    explorer = Explorer(entry, seed=0, folders=settings.folders)
    saved = settings.corpus.load()
    waiting = [
        *saved,
        *sampler.covering(settings.limit, seed=0),
        *sampler.sweeping(),
        *sampler.varied(settings.samples // 4),
        *islice(sampler.independent(0), settings.samples),
    ]
    count = 0
    more = chain(sampler.sweeping(each=True), sampler.independent(-1))
    for number in range(1, settings.rounds + 1):
        for generation in range(GENERATIONS):
            cases = explorer.explore(settings.seconds / GENERATIONS / 2)
            # Try some more, whose Python code is not new, but whose C code may be.
            cases += [explorer.vary() for _ in range(len(cases) + 10)]
            waiting += [case.kwargs for case in cases]
            say(f"Round {number}: measuring {len(waiting):,} inputs")
            small.add(waiting)
            count += len(waiting)
            outcomes = small.measure()
            for case, outcome in zip(cases, outcomes[len(waiting) - len(cases) :], strict=True):
                if outcome.blocks:
                    explorer.keep(case)
            waiting = []
        small.feed, small.feed_seconds = more, settings.seconds
        small.write(settings.insurance, settings.mode)

        found = explorer.explore(settings.seconds / 4)
        guided = [case.kwargs for case in [*found, *(explorer.vary() for _ in range(20))]]
        fresh = list(islice(sampler.independent(number), settings.samples))
        guided += getattr(small, "fed", [])
        say(f"Round {number}: checking {len(saved) + len(guided) + len(fresh):,} new inputs")
        outcomes = check(entry, small, [*saved, *guided, *fresh], settings)
        needy = [outcome.missing is not None for outcome in outcomes]
        failures = sum(needy[len(outcomes) - len(fresh) :])
        waiting = [k for k, more in zip([*saved, *guided, *fresh], needy, strict=True) if more]
        for kwargs in waiting:
            settings.corpus.add(kwargs)
        result = Result(
            rounds=number,
            inputs=count,
            guided=len(guided),
            trials=len(fresh),
            failures=failures,
            unreached=explorer.coverage.unreached(),
        )
        if not waiting:
            break
        say(f"Round {number}: {len(waiting)} of them needed code that was left out")
    if waiting and settings.mode == "strip":
        sys.exit(
            f"{len(waiting)} inputs still need code that was left out, and a stripped build cannot "
            "load it. Allow more --rounds, or use --mode safe."
        )
    return result


def check(entry: Entry, small: Small, inputs: list[dict], settings: Settings) -> list[Outcome]:
    """The outcomes, unless one of them is wrong: then this stops the build."""
    outcomes = small.run(inputs, full=settings.mode == "safe")
    for kwargs, actual, wanted in zip(inputs, outcomes, expected_all(entry, inputs), strict=True):
        if settings.mode == "strip" and actual.missing:
            continue  # That is counted, not wrong.
        if mismatch(actual, wanted, settings.same):
            stop_with(entry, small, kwargs, settings)
    return outcomes


def stop_with(entry: Entry, small: Small, kwargs: dict, settings: Settings) -> None:
    say("A result is wrong. Looking for a simpler input that shows it")
    end = time.monotonic() + SHRINK_SECONDS

    def compare(kwargs: dict) -> str | None:
        (actual,) = small.run([kwargs], full=settings.mode == "safe")
        return mismatch(actual, expected(entry, kwargs), settings.same)

    def fails(kwargs: dict) -> bool:
        return time.monotonic() < end and compare(kwargs) is not None

    simple = smallest(entry, fails, kwargs)
    problem = compare(simple)
    if problem is None:  # The time was up while it tried this one.
        simple, problem = kwargs, compare(kwargs)
    settings.corpus.add(simple)
    text = str(simple)
    text = text if len(text) < 500 else f"{text[:500]}... ({len(encode(simple))} bytes)"
    message = f"Wrong result for {text}\n  {problem}\nThe input is saved in {settings.corpus.folder}"
    (whole,) = small.run_whole([simple])
    if mismatch(whole, expected(entry, simple), settings.same):
        message += (
            "\nNothing that was left out is the reason: Python with all its code gives this result in "
            "WebAssembly too. It has 32-bit numbers inside, so the order of a set and the last digit "
            "of some math functions can differ. Sort what comes from a set, or round such numbers."
        )
    sys.exit(message)


