"""Make the small build: only what the measured calls ran."""

from __future__ import annotations

import json
from collections.abc import Iterable
from functools import cached_property
from pathlib import Path

from wasm_pyshake import blocks
from wasm_pyshake.bundle import pack
from wasm_pyshake.data import Layout, strip_data, without_notes
from wasm_pyshake.shake import Function, Shaken, shake
from wasm_pyshake.toolchain import Toolchain
from wasm_pyshake.verify import NEVER, Outcome, run
from wasm_pyshake.wasm import function_names, imported_functions
from wasm_pyshake.whole import Whole

OPTIMISE = ["--all-features", "--disable-custom-descriptors", "-g"]
# Functions of main.c that must be able to report what is missing.
REPORTERS = {"pyshake_stop", "pyshake_left_out"}
FULL = ("full.wasm", "full.bin")
SMALL = ("runtime.wasm", "app.bin")


class SmallBuild:
    """Collects measurements of a whole build, and writes a small one from them."""

    def __init__(self, toolchain: Toolchain, whole: Whole):
        self.toolchain = toolchain
        self.whole = whole
        self.folder = whole.folder
        self.inputs: list[dict] = []
        self.new: list[dict] = []
        self.functions: set[Function] = set()
        # Names that the program puts together, and names that nothing has.
        self.names: set[str] = set()
        self.absent: set[str] = set()
        # The first input that ran each block.
        self.first: list[int] = []
        self.shaken: Shaken = whole.shaken

    @cached_property
    def layout(self) -> Layout:
        return Layout((self.folder / "whole.wasm").read_bytes(), (self.folder / "whole.map").read_text())

    @cached_property
    def owners(self) -> list[int]:
        return blocks.owners(self.folder / "whole.wasm")

    @cached_property
    def marking(self) -> str:
        if not (self.folder / "marking.wasm").exists():
            blocks.instrument(self.folder / "whole.wasm", self.folder / "marking.wasm")
        return "marking.wasm"

    def add(self, inputs: Iterable[dict]) -> None:
        """Inputs whose code must be in the small build."""
        self.new += inputs

    @cached_property
    def reporters(self) -> set[int]:
        wasm = (self.folder / "whole.wasm").read_bytes()
        imported = imported_functions(wasm)
        found = {n - imported for n, name in function_names(wasm).items() if name in REPORTERS}
        if len(found) != len(REPORTERS):
            raise SystemExit("The functions that report missing code are not in the build")
        return found

    def _shake(self, functions: set[Function] | None, named: bool = False) -> None:
        whole = self.whole
        modules = sorted(self.names & whole.sources.keys())
        roots = [whole.entry, *((name, "") for name in modules)]
        self.shaken = shake(roots, whole.sources, whole.packages, whole.c_modules, whole.c_names, self.names, functions, named)
        data = pack(whole.entry, self.shaken.modules, self.shaken.packages, self.shaken.removed, self.absent)
        name = "candidate.bin" if functions is None else "app.bin"
        (self.folder / name).write_bytes(data)

    def _learn_names(self, names: Iterable[str]) -> None:
        """Note names that the program asks for by itself."""
        for name in names:
            parts = {name, *name.split(".")}
            if parts & self.shaken.removed:
                self.names |= parts
            else:  # Nothing has it. The filter only seemed to know it.
                self.absent.add(name)

    def _learn(self, outcomes: list[Outcome]) -> None:
        """Note what calls to a build with names for all that is missing needed."""
        for text in {outcome.missing for outcome in outcomes if outcome.missing}:
            kind, _, what = text.partition(" ")
            if kind == "function":
                module, name, line = what.split("\t")
                self.functions.add((module, name, int(line)))
            elif kind == "name":
                self._learn_names([what])

    def measure(self) -> list[Outcome]:
        """Run the inputs that were added, and note what they need.

        Returns their outcomes, whose ``blocks`` tell which did something new.
        """
        if not self.new:
            return []
        self._shake(None)
        for _ in range(20):
            found = run(self.folder, ("whole.wasm", "candidate.bin"), self.new, functions=True)
            self.functions |= found.functions
            if not found.names:
                break
            self._learn_names(found.names)
            self._shake(None)
        for _ in range(20):
            self._shake(self.functions)
            # Other functions can change how the program starts: measure that again.
            inputs = [*self.inputs[:1], *self.new]
            found = run(self.folder, (self.marking, "app.bin"), inputs, cover=True)
            if not any(outcome.missing for outcome in found.outcomes):
                break
            # Once more, with the names of the functions that were left out.
            self._shake(self.functions, named=True)
            self._learn(run(self.folder, (self.marking, "app.bin"), inputs).outcomes)
        else:
            raise SystemExit("The program needs other names every time it runs")
        offset = len(self.inputs)
        moved = [NEVER if call == NEVER else call + offset for call in found.first]
        self.first = [min(pair) for pair in zip(self.first, moved)] if self.first else moved
        self.inputs += self.new
        self.new = []
        return found.outcomes[len(inputs) - (len(self.inputs) - offset) :]

    def write(self, insurance: int = 150, mode: str = "safe") -> None:
        """Write runtime.wasm and app.bin, and full.wasm and full.bin in safe mode."""
        early = bytes(call < len(self.inputs) / 2 for call in self.first)
        marks = bytes(call != NEVER for call in self.first)
        folder = self.folder
        # The marks of the measuring build have room for more blocks than there are.
        marks = blocks.insure(self.owners, early, marks, insurance, self.reporters)
        blocks.strip(folder / "whole.wasm", marks, folder / "stripped.wasm")
        self._optimise("stripped.wasm", "optimised.wasm", "-Oz")
        numbers = blocks.constants(folder / "optimised.wasm")
        optimised = (folder / "optimised.wasm").read_bytes()
        (folder / "runtime.wasm").write_bytes(strip_data(optimised, self.layout, numbers))
        if mode == "strip":
            self._shake(self.functions, named=True)
            (folder / "names.json").write_text(json.dumps(function_names(optimised)))
        else:
            self._optimise("whole.wasm", "full.wasm")
            (folder / "full.wasm").write_bytes(without_notes((folder / "full.wasm").read_bytes()))

    def run(self, inputs: list[dict], full: bool) -> list[Outcome]:
        return run(self.folder, SMALL, inputs, full=FULL if full else None).outcomes

    def _optimise(self, source: str, target: str, *level: str) -> None:
        paths = [self.folder / source, "-o", self.folder / target]
        self.toolchain.run("wasm-opt", *OPTIMISE, *level, *paths, log="wasm-opt")
