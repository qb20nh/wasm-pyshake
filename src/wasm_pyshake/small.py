"""Make the small build: only what the measured calls ran."""

from __future__ import annotations

import json
import subprocess
import time
from collections.abc import Iterable, Iterator, Set
from functools import cached_property, partial
from itertools import islice
from pathlib import Path

from wasm_pyshake import blocks
from wasm_pyshake.audit import READ, Audit, audit, marks, merged, notes
from wasm_pyshake.audit import memory as data_of
from wasm_pyshake.bundle import pack
from wasm_pyshake.data import Layout, clear_freed, first_block, strip_data, without_notes
from wasm_pyshake.link import STACK
from wasm_pyshake.prove import prove
from wasm_pyshake.shake import Function, Line, Shaken, shake
from wasm_pyshake.toolchain import Toolchain
from wasm_pyshake.verify import NEVER, Outcome, run, show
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
# How often to look for more unused code, which each optimisation can uncover.
PASSES = 3
# The stack comes first in memory, and its far end is never used. So no address is near zero,
# and a small constant that is added to one can go into the instruction that uses it.
MERGED = ["--low-memory-unused", "--optimize-added-constants-propagate", "-Oz"]
REBUILT = ["--flatten", "--rereloop", "-Oz", "-Oz"]
# How often to look for what else the inputs need, and how many of them look first.
ATTEMPTS = 200
SCOUTS = 16
# How many different calls warm up the program.
WARM = 30
# The table of the last lookups in types, see cpython.py: how many, and the size of one.
LOOKUPS, LOOKUP = 4096, 12
# How often it makes each of them. Python replaces instructions after they ran a few times.
ROUNDS = 3
FULL = ("full.wasm", "full.bin")
SMALL = ("runtime.wasm", "app.bin")


class SmallBuild:
    """Collects measurements of a whole build, and writes a small one from them."""

    def __init__(self, toolchain: Toolchain, whole: Whole, exact: bool = False):
        """
        Args:
            exact: keep no code that did not run, and no data that was not read
        """
        self.toolchain = toolchain
        self.whole = whole
        self.folder = whole.folder
        self.inputs: list[dict] = []
        self.new: list[dict] = []
        self.outcomes: list[Outcome] = []
        self.functions: set[Function] = set()
        self.lines: set[Line] = set()
        self.docs: set[Function] = set()
        self.touched: set[Function] = set()
        self.files: set[str] = set()
        # Names that the program puts together, and names that nothing has.
        self.names: set[str] = set()
        self.absent: set[str] = set()
        # The names that were gone when all inputs ran.
        self.settled: Set[str] = frozenset()
        # The first input that ran each block.
        self.first: list[int] = []
        self.shaken: Shaken = whole.shaken
        self.exact = exact
        # What all measurements start from.
        self.source = "whole.wasm"
        # How often an exact build makes some calls before it is frozen.
        self.warm = ROUNDS
        # More inputs for an exact build, how long to try them, and those that were useful.
        self.feed: Iterator[dict] | None = None
        self.feed_seconds = 0.0
        self.fed: list[dict] = []
        self.finished = ("runtime.wasm", None) if exact else SMALL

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
        blocks.instrument(self.folder / self.source, self.folder / "marks.wasm")
        return "marks.wasm"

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
        self.shaken = shake(roots, whole.sources, whole.packages, whole.c_modules, whole.c_names, self.names, functions, self.lines, named, self.docs, self.touched)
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
            elif kind == "docstring":
                module, name, line = what.split("\t")
                self.docs.add((module, name, int(line)))
            elif kind == "name":
                self._learn_names([what])

    def measure(self) -> list[Outcome]:
        """Run the inputs that were added, and note what they need.

        Returns their outcomes, whose ``blocks`` tell which did something new.
        """
        if not self.new:
            return []
        self._find_functions()
        start = len(self.inputs)
        self.inputs += self.new
        self.new = []
        outcomes: dict[int, Outcome] = {}
        waiting = list(range(start, len(self.inputs)))
        for _ in range(ATTEMPTS):
            # Most inputs need the same things, so a few of them can tell first.
            self._learn_from(waiting[:: len(waiting) // SCOUTS + 1])
            # Other functions can change how the program starts: mark that again too.
            outcomes |= self._mark(sorted({0, *waiting}))
            waiting = [i for i in waiting if outcomes[i].missing]
            if not waiting:
                break
        else:
            raise SystemExit(f"The program needs other names every time it runs: {outcomes[waiting[0]].missing}")
        self.outcomes += [outcomes[i] for i in range(start, len(self.inputs))]
        return self.outcomes[start:]

    def _learn_from(self, numbers: list[int]) -> None:
        """Note what the inputs with these numbers need, until they have it all."""
        for _ in range(ATTEMPTS):
            # With the names of the functions that were left out.
            self._shake(self.functions, named=True)
            outcomes = run(self.folder, (self.marking, "app.bin"), [self.inputs[i] for i in numbers]).outcomes
            before = self._known
            self._learn(outcomes)
            numbers = [i for i, outcome in zip(numbers, outcomes, strict=True) if outcome.missing]
            if not numbers:
                break
            if self._known == before:
                missing = next(outcome.missing for outcome in outcomes if outcome.missing)
                raise SystemExit(f"The program still needs this after it was added: {missing}")
        self._shake(self.functions)

    @property
    def _known(self) -> int:
        """How much is known to be needed."""
        return sum(map(len, (self.functions, self.lines, self.docs, self.names, self.absent)))

    def _find_functions(self) -> None:
        """Note the Python functions that run, and the names that the program makes up."""
        self._shake(None)
        # Most inputs need the same things, so a few of them can tell first.
        scouts = self.new[:: len(self.new) // SCOUTS + 1]
        for inputs in [scouts, self.new] if len(scouts) < len(self.new) else [self.new]:
            self._find_functions_of(inputs)

    def _find_functions_of(self, inputs: list[dict]) -> None:
        for _ in range(ATTEMPTS):
            found = run(self.folder, (self.source, "candidate.bin"), inputs, functions=True)
            self.functions |= found.functions
            self.lines |= found.lines
            before = len(self.names) + len(self.docs)
            self._learn_names(found.names)
            self.docs |= found.docs
            self.touched |= found.touched
            if len(self.names) + len(self.docs) == before:
                if self.whole.entry not in {(module, name) for module, name, _ in self.functions}:
                    first = found.outcomes[0]
                    trace = "\n".join(line for line in first.trace.splitlines() if "_frozen_importlib" not in line)
                    raise SystemExit(f"The program does not start: {first.error}\n{trace}")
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
        self.files |= found.files
        return dict(zip(numbers, found.outcomes, strict=True))

    def _settle(self) -> None:
        """Let all inputs run once more if names have gone since they did.

        What later inputs need can bring in another module, without some of its names. And an
        input from before that can ask for one of those.
        """
        for _ in range(ATTEMPTS):
            if self.shaken.removed <= self.settled:
                return
            removed = self.shaken.removed
            outcomes = self._mark(list(range(len(self.inputs))))
            stopped = [i for i, outcome in outcomes.items() if outcome.missing]
            if not stopped:
                self.settled = removed
                return
            self._learn_from(stopped)
        raise SystemExit("The program needs other names every time it runs")

    def write(self, insurance: int = 10, mode: str = "safe") -> None:
        """Write runtime.wasm and app.bin, and full.wasm and full.bin in safe mode.

        Args:
            insurance: how much code that did not run to keep, if this is not an exact build
            mode: ``safe`` or ``strip``
        """
        self._settle()
        early = bytes(call < len(self.inputs) / 2 for call in self.first)
        ran = bytes(call != NEVER for call in self.first)
        folder = self.folder
        if self.exact:
            self._remove_unused()
        else:
            ran = blocks.insure(self.owners, early, ran, insurance, self.reporters)
            self._strip(self.source, ran)
            self._optimise("stripped.wasm", "optimised.wasm", "-Oz")
            numbers = blocks.constants(folder / "optimised.wasm")
            optimised = (folder / "optimised.wasm").read_bytes()
            (folder / "runtime.wasm").write_bytes(strip_data(optimised, self.layout, numbers))
        if mode == "strip" and not self.exact:
            self._shake(self.functions, named=True)
            (folder / "names.json").write_text(json.dumps(function_names(optimised)))
        elif mode != "strip":
            self._optimise("whole.wasm", "full.wasm")
            (folder / "full.wasm").write_bytes(without_notes((folder / "full.wasm").read_bytes()))

    def _strip(self, source: str, ran: bytes) -> None:
        """Write stripped.wasm, with only the blocks that ran."""
        source, target = self.folder / source, self.folder / "stripped.wasm"
        blocks.strip(source, ran, target)
        prove(self.toolchain, source, target)

    def _remove_unused(self) -> None:
        """Write runtime.wasm, with only the code that calls run and the data that they read.

        It has the memory of the program after it started, so nothing in it is for that.
        """
        folder = self.folder
        try:
            self._freeze()
            same = self.run_from("started.wasm") == self.outcomes
        except SystemExit:
            if not self.warm:
                raise
            same = False  # A later call needed something that no first one does.
        if self.warm and not same:
            # It remembers something from call to call. So let each one be the first.
            self.warm = 0
            self._freeze()
        source = "started.wasm"
        for number in range(PASSES):
            ran, found = marks(folder, source, None, self.inputs)
            self._expect_same(found.outcomes)
            self._strip(source, ran)
            source = "runtime.wasm"
            blocks.prune(folder / "stripped.wasm")
            # The optimiser moves and joins blocks, so the last pass goes without it.
            if number < PASSES - 1:
                self._make_smallest("stripped.wasm", "runtime.wasm")
        used, stores, found = notes(folder, "stripped.wasm", None, self.inputs)
        self._expect_same(found.outcomes)
        used = self._feed(used, stores)
        # Now all data that the file will have is known. So fewer instructions replace other data.
        (folder / "used").write_bytes(used + bytes(len(stores)))
        _, stores, _ = notes(folder, "stripped.wasm", None, self.inputs, seen=str(folder / "used"), end=len(used))
        (folder / "used").write_bytes(used + stores)
        self._guard("guard", "stripped.wasm", "runtime.wasm", folder / "used")
        self._expect_same(self.run(self.inputs, full=False))

    def run_from(self, wasm: str) -> list[Outcome]:
        return run(self.folder, (wasm, None), self.inputs).outcomes

    @property
    def most(self) -> int:
        """How much memory the largest call needs."""
        return max(outcome.memory for outcome in self.outcomes)

    def _freeze(self) -> None:
        """Write started.wasm: all code, and the memory of the program after it started.

        It also has made some calls by then. Python is faster after that, and programs have
        filled their caches. The code that did this is not needed any more either.
        """
        folder = self.folder
        memory, whole = folder / "memory", folder / "whole.wasm"
        calls = self.inputs[:: len(self.inputs) // WARM + 1]
        run(folder, (whole.name, "app.bin"), calls, memory=str(memory), stack=STACK, warm=self.warm, jobs=1)
        place = self.layout.find("sbrk_val")
        image = bytearray(memory.read_bytes())
        start = int.from_bytes(data_of(whole.read_bytes())[place : place + 4], "little")
        clear_freed(image, first_block(image, start))
        memory.write_bytes(image)
        table = int.from_bytes(image[(at := self.layout.find("pyshake_lookups")) : at + 4], "little")
        freeze = partial(self._guard, "freeze", whole.name, "started.wasm", place, memory, folder / "runtime.mjs", self.most, table, table + LOOKUPS * LOOKUP)
        freeze()
        # Python looks at any entry of this table, as the place of a name depends on its address.
        # Those that no call finds something in can as well be empty, which needs no data.
        used, _, _ = notes(folder, "started.wasm", None, calls)
        for entry in range(table, table + LOOKUPS * LOOKUP, LOOKUP):
            if used[entry + LOOKUP - 4] != READ:  # the value, after the version and the name
                image[entry : entry + LOOKUP] = bytes(LOOKUP)
        memory.write_bytes(image)
        freeze()

    def _feed(self, used: bytes, stores: bytes) -> bytes:
        """Look for more data that inputs read, with many of them.

        Few inputs are enough to find the code. But there is data for each small number, for
        example, and an input with another one would need the full build. The calls are fast
        now, so this tries many, and keeps those that read something new.

        To see what a call reads takes long. A file with the data that is known so far stops
        at the first thing that it does not have, so only the calls that stop are looked at.

        Returns:
            a note for each byte of data, for all inputs
        """
        self.fed = []
        notes_file = self.folder / "used"
        notes_file.write_bytes(used + stores)
        end, count = time.monotonic() + self.feed_seconds, 64
        while self.feed and time.monotonic() < end:
            self._guard("guard", "stripped.wasm", "runtime.wasm", notes_file)
            batch = list(islice(self.feed, count))
            begin = time.monotonic()
            tried = run(self.folder, ("runtime.wasm", None), batch).outcomes
            # A batch should have work for some seconds, as each needs a new file.
            count = max(64, min(4000, int(count * 8 / (time.monotonic() - begin))))
            stopped = [kwargs for kwargs, outcome in zip(batch, tried, strict=True) if outcome.missing]
            if not stopped:
                continue
            more, also, found = notes(self.folder, "stripped.wasm", None, stopped, seen=str(notes_file), end=len(used))
            used, stores = merged(used, more), merged(stores, also)
            notes_file.write_bytes(used + stores)
            self.fed += stopped
            useful = [(i, o) for i, o in zip(stopped, found.outcomes, strict=True) if o.data and not o.missing and o.memory < self.most * 2]
            self.inputs += [i for i, _ in useful]
            self.outcomes += [o for _, o in useful]
        return used

    def _guard(self, mode: str, source: str, target: str, *rest: Path | int) -> None:
        script = blocks.SCRIPT.with_name("guard.js")
        command = ["node", script, mode, self.folder / source, self.folder / target, *map(str, rest)]
        subprocess.run(command, check=True)

    def _expect_same(self, outcomes: list[Outcome]) -> None:
        for before, now in zip(self.outcomes, outcomes, strict=True):
            if now.missing or now != before:
                raise SystemExit(f"Leaving out code changed a result: {show(before)} became {show(now)}")

    def audit(self) -> Audit:
        """What the finished file has that no measured input used."""
        return audit(self.folder, *self.finished, self.inputs)

    def run(self, inputs: list[dict], full: bool) -> list[Outcome]:
        return run(self.folder, self.finished, inputs, full=FULL if full else None).outcomes

    def run_whole(self, inputs: list[dict]) -> list[Outcome]:
        """The same with everything that there is, before anything was left out."""
        return run(self.folder, ("whole.wasm", "full.bin"), inputs).outcomes

    def _make_smallest(self, source: str, target: str) -> None:
        try:
            self._optimise(source, target, *MERGED, *REBUILT)
        except SystemExit:  # Binaryen cannot rebuild functions that catch exceptions of C++.
            self._optimise(source, target, *MERGED)

    def _optimise(self, source: str, target: str, *level: str) -> None:
        paths = [self.folder / source, "-o", self.folder / target]
        self.toolchain.run("wasm-opt", *OPTIMISE, *level, *paths, log="wasm-opt")
