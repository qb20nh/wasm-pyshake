"""Make the small build: only what the measured calls ran."""

from __future__ import annotations

import json
from collections.abc import Iterable
from functools import cached_property
from pathlib import Path

from wasm_pyshake import blocks
from wasm_pyshake.bundle import pack
from wasm_pyshake.data import Layout, strip_data, without_notes
from wasm_pyshake.prove import prove
from wasm_pyshake.shake import Function, Line, Shaken, shake
from wasm_pyshake.toolchain import Toolchain
from wasm_pyshake.verify import NEVER, Outcome, run
from wasm_pyshake.wasm import function_names, imported_functions
from wasm_pyshake.whole import Whole

# What Emscripten uses for this build. All browsers have had these for years.
FEATURES = """
    bulk-memory bulk-memory-opt call-indirect-overlong exception-handling multivalue
    mutable-globals nontrapping-float-to-int reference-types sign-ext
""".split()
OPTIMISE = ["--mvp-features", *(f"--enable-{name}" for name in FEATURES), "-g"]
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
        self.lines: set[Line] = set()
        # Names that the program puts together, and names that nothing has.
        self.names: set[str] = set()
        self.absent: set[str] = set()
        # The first input that ran each block.
        self.first: list[int] = []
        self.shaken: Shaken = whole.shaken

    @cached_property
    def layout(self) -> Layout:
        read = self.folder.joinpath
        plain = json.loads(read("plain.json").read_text())
        return Layout(read("whole.wasm").read_bytes(), read("whole.map").read_text(), plain)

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
        self.shaken = shake(roots, whole.sources, whole.packages, whole.c_modules, whole.c_names, self.names, functions, self.lines, named)
        first = functions is None
        shaken = self.shaken
        data = pack(whole.entry, shaken.modules, shaken.packages, shaken.removed, self.absent, lines=first)
        name = "candidate.bin" if first else "app.bin"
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
                # A function, or a branch of it that starts on this line.
                module, name, line = what.split("\t")
                self.functions.add((module, name, int(line)))
                self.lines.add((module, int(line)))
            elif kind == "name":
                self._learn_names([what])

    def measure(self) -> list[Outcome]:
        """Run the inputs that were added, and note what they need.

        Returns their outcomes, whose ``blocks`` tell which did something new.
        """
        if not self.new:
            return []
        self._find_functions()
        self._shake(self.functions)
        start = len(self.inputs)
        self.inputs += self.new
        self.new = []
        outcomes = self._mark(list(range(start, len(self.inputs))))
        waiting = [i for i, outcome in outcomes.items() if outcome.missing]
        for _ in range(20):
            if not waiting:
                break
            # Once more, with the names of the functions that were left out.
            self._shake(self.functions, named=True)
            calls = [self.inputs[i] for i in waiting]
            self._learn(run(self.folder, (self.marking, "app.bin"), calls).outcomes)
            self._shake(self.functions)
            # Other functions can change how the program starts: mark that again too.
            outcomes |= self._mark(sorted({0, *waiting}))
            waiting = [i for i in waiting if outcomes[i].missing]
        else:
            raise SystemExit(f"The program needs other names every time it runs: {outcomes[waiting[0]].missing}")
        return [outcomes[i] for i in range(start, len(self.inputs))]

    def _find_functions(self) -> None:
        """Note the Python functions that run, and the names that the program makes up."""
        self._shake(None)
        for _ in range(20):
            found = run(self.folder, ("whole.wasm", "candidate.bin"), self.new, functions=True)
            self.functions |= found.functions
            self.lines |= found.lines
            before = len(self.names)
            self._learn_names(found.names)
            if len(self.names) == before:
                return
            # The program went on without them, so what it did then does not count for much.
            self._shake(None)
        raise SystemExit("The program asks for other names every time it runs")

    def _mark(self, numbers: list[int]) -> dict[int, Outcome]:
        """Note the first input that runs each block, for the inputs with these numbers."""
        calls = [self.inputs[i] for i in numbers]
        found = run(self.folder, (self.marking, "app.bin"), calls, cover=True)
        first = [NEVER if call == NEVER else numbers[call] for call in found.first]
        if self.first and first:
            self.first = [min(pair) for pair in zip(self.first, first, strict=True)]
        else:
            self.first = self.first or first
        return dict(zip(numbers, found.outcomes, strict=True))

    def write(self, insurance: int = 10, mode: str = "safe") -> None:
        """Write runtime.wasm and app.bin, and full.wasm and full.bin in safe mode."""
        early = bytes(call < len(self.inputs) / 2 for call in self.first)
        marks = bytes(call != NEVER for call in self.first)
        folder = self.folder
        # The marks of the measuring build have room for more blocks than there are.
        marks = blocks.insure(self.owners, early, marks, insurance, self.reporters)
        blocks.strip(folder / "whole.wasm", marks, folder / "stripped.wasm")
        prove(self.toolchain, folder / "whole.wasm", folder / "stripped.wasm")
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

    def run_whole(self, inputs: list[dict]) -> list[Outcome]:
        """The same with everything that there is, before anything was left out."""
        return run(self.folder, ("whole.wasm", "full.bin"), inputs).outcomes

    def _optimise(self, source: str, target: str, *level: str) -> None:
        paths = [self.folder / source, "-o", self.folder / target]
        self.toolchain.run("wasm-opt", *OPTIMISE, *level, *paths, log="wasm-opt")
