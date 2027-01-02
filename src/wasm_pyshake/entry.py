"""Marks the function that a build starts from, and finds it again."""

from __future__ import annotations

import importlib
import inspect
import sys
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, TypeVar

if TYPE_CHECKING:
    from hypothesis.strategies import SearchStrategy

F = TypeVar("F", bound=Callable)
MARK = "__wasm_pyshake__"


@dataclass(frozen=True)
class Entry:
    module: str
    name: str
    function: Callable
    strategies: dict[str, SearchStrategy]


def entry(**strategies: SearchStrategy) -> Callable[[F], F]:
    """Declare which inputs a function takes, with a Hypothesis strategy for each."""

    def mark(function: F) -> F:
        try:
            inspect.signature(function).bind(**strategies)
        except TypeError as error:
            raise TypeError(f"@entry does not fit {function.__qualname__}(): {error}") from None
        setattr(function, MARK, strategies)
        return function

    return mark


def load_entry(target: str, paths: list[Path]) -> Entry:
    """Import ``module:function``, looking in ``paths`` first."""
    module_name, colon, name = target.partition(":")
    if not (module_name and colon and name):
        sys.exit(f"{target}: write the entry as module:function")
    for path in reversed(paths):
        if str(path) not in sys.path:
            sys.path.insert(0, str(path))
    try:
        function = getattr(importlib.import_module(module_name), name, None)
    except ModuleNotFoundError as error:
        if error.name != module_name:
            raise
        sys.exit(f"{module_name}: no such module in {', '.join(map(str, paths))}")
    if function is None:
        sys.exit(f"{module_name} has no function named {name}")
    if not hasattr(function, MARK):
        sys.exit(f"{target} needs an @entry(...) decorator that describes its inputs")
    return Entry(module_name, name, function, getattr(function, MARK))
