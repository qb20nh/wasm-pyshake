"""Run a build and ordinary Python on the same inputs, and compare."""

from __future__ import annotations

import base64
import hashlib
import json
import math
import multiprocessing
import os
import re
import subprocess
import sys
import tempfile
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from pathlib import Path

from hypothesis import HealthCheck, find, settings
from hypothesis import strategies as st
from hypothesis.errors import Flaky, NoSuchExample

from wasm_pyshake.entry import Entry
from wasm_pyshake.inputs import as_sent, decode, encode
from wasm_pyshake.link import RUNTIME

NEVER = 0xFFFFFFFF


@dataclass(frozen=True)
class Outcome:
    """What a call gave.

    Args:
        missing: what the small build did not have, if the call needed the full one
        blocks: how many blocks of code it was the first to run, if that was measured
    """

    result: bytes | str | None = None
    error: str | None = None
    missing: str | None = field(default=None, compare=False)
    blocks: int = field(default=0, compare=False)
    data: int = field(default=0, compare=False)  # how many bytes of data it was the first to read
    trace: str = field(default="", compare=False)  # the functions that an error passed through
    memory: int = field(default=0, compare=False)  # how much the program had at the end


def expected(entry: Entry, kwargs: dict) -> Outcome:
    """The outcome in ordinary Python."""
    try:
        result = entry.function(**decode(encode(kwargs)))
    except Exception as error:
        return Outcome(error=f"{type(error).__name__}: {error}")
    if type(result) not in (bytes, str):
        kind = type(result).__qualname__
        return Outcome(error=f"TypeError: {entry.name}() must return bytes or str, not {kind}")
    return Outcome(result)


_shared: Entry | None = None


def _expected_shared(kwargs: dict) -> Outcome:
    return expected(_shared, kwargs)


def expected_all(entry: Entry, inputs: list[dict]) -> list[Outcome]:
    """The outcomes in ordinary Python, worked out in several processes."""
    global _shared
    _shared = entry  # A forked process has it, whatever it is.
    with multiprocessing.get_context("fork").Pool(os.cpu_count()) as pool:
        return pool.map(_expected_shared, inputs, chunksize=1)


@dataclass
class Measured:
    outcomes: list[Outcome]
    first: list[int]  # for each block, the first call that ran it
    functions: set[tuple[str, str, int]]
    lines: set[tuple[str, int]]
    docs: set[tuple[str, str, int]]  # functions whose docstring was read
    touched: set[tuple[str, str, int]]  # functions whose attributes were used
    used: bytes  # a note for each byte of data, see node.js
    names: set[str]  # that the program asked for, but that were left out
    files: set[str]  # that it opened


# What one process with a large program can need.
MEMORY_OF_A_JOB = 2 << 20  # kilobytes


def jobs_that_fit(meminfo: Path = Path("/proc/meminfo")) -> int:
    """How many calls to run at once: one for each processor, if there is enough memory."""
    jobs = os.cpu_count() or 1
    if meminfo.exists():  # only on Linux
        free = re.search(r"^MemAvailable: *(\d+)", meminfo.read_text(), re.MULTILINE)
        if free:
            jobs = min(jobs, max(1, int(free[1]) // MEMORY_OF_A_JOB))
    return jobs


def run(
    folder: Path,
    small: tuple[str, str | None],
    inputs: list[dict],
    full: tuple[str, str] | None = None,
    cover: bool = False,
    functions: bool = False,
    used: bool = False,
    jobs: int | None = None,
    **more: str | int,
) -> Measured:
    """Make these calls in a WebAssembly build.

    Args:
        small: the names of its wasm file and its Python code, unless that already runs
        full: the same for the build to turn to when code is missing
        cover: whether the wasm file marks its blocks
        used: whether the wasm file notes the use of its data
        functions: whether to note the Python functions and lines that run
        more: other settings of node.js
    """
    jobs = max(1, min(jobs or jobs_that_fit(), len(inputs)))
    # Some calls take much longer than others, so nobody gets too many at once.
    count = min(len(inputs), jobs * 4) if jobs > 1 and len(inputs) >= jobs * 8 else jobs

    def part(number: int) -> tuple[list[Outcome], bytes, str, bytes, list[str]]:
        with tempfile.TemporaryDirectory() as temporary:
            paths = {name: str(Path(temporary, name)) for name in ("inputs", "outputs", "cover", "functions", "used", "opened")}
            calls = [encode(kwargs) for kwargs in inputs[number::count]]
            Path(paths["inputs"]).write_bytes(
                b"".join(len(call).to_bytes(4, "little") + call for call in calls)
            )
            chosen = {"opened": False, "used": used, "cover": cover, "functions": functions, "inputs": True, "outputs": True}
            config = {name: path for name, path in paths.items() if chosen[name]}
            config |= {"folder": str(folder), "small": small, "full": full, **more}
            if (folder / "names.json").exists():
                config["names"] = "names.json"
            if (folder / "known-files.json").exists():
                config |= {"files": str(folder / "known-files.json"), "opened": paths["opened"]}
            if (folder / "browser").exists():
                config["python"] = sys.executable
            settings_file = Path(temporary, "settings")
            settings_file.write_text(json.dumps(config))
            command = ["node", RUNTIME / "node.js", settings_file]
            done = subprocess.run(command, capture_output=True, text=True)
            if done.returncode:
                raise SystemExit(f"The build stopped:\n{done.stderr[-3000:]}")
            if "memory" in more:
                return [], b"", "", b"", []
            lines = Path(paths["outputs"]).read_text().splitlines()
            return (
                [read_outcome(json.loads(line)) for line in lines],
                Path(paths["cover"]).read_bytes() if cover else b"",
                Path(paths["functions"]).read_text() if functions else "",
                Path(paths["used"]).read_bytes() if used else b"",
                json.loads(Path(paths["opened"]).read_text()) if "opened" in config else [],
            )

    with ThreadPoolExecutor(jobs) as pool:
        parts = list(pool.map(part, range(count)))
    outcomes = [Outcome()] * len(inputs)
    first: list[int] = []
    ran: set[tuple[str, str, int]] = set()
    lines: set[tuple[str, int]] = set()
    names: set[str] = set()
    docs: set[tuple[str, str, int]] = set()
    touched: set[tuple[str, str, int]] = set()
    notes = b""
    files: set[str] = set()
    for number, (own, marks, text, bytes_used, opened) in enumerate(parts):
        notes = bytes(map(max, notes, bytes_used)) if notes and bytes_used else notes or bytes_used
        outcomes[number::count] = own
        files.update(opened)
        # Turn the numbers of calls in this part into numbers in ``inputs``.
        mine = [
            NEVER if call == NEVER else number + call * count for call in memoryview(marks).cast("I")
        ]
        if mine and first:
            first = [min(pair) for pair in zip(first, mine, strict=True)]
        else:  # A part has no marks if all its calls needed other code.
            first = first or mine
        for line in text.splitlines():
            if line.startswith("?"):
                names.add(line[1:])
                continue
            module, name, number_of_line = line.lstrip("!@").split("\t")
            if line.startswith("@"):
                touched.add((module, name, int(number_of_line)))
                continue
            if line.startswith("!"):
                docs.add((module, name, int(number_of_line)))
                continue
            if name:
                ran.add((module, name, int(number_of_line)))
            else:
                lines.add((module, int(number_of_line)))
    return Measured(outcomes, first, ran, lines, docs, touched, notes, names, files)


def read_outcome(line: dict) -> Outcome:
    result: bytes | str | None = None
    if "result" in line:
        result = base64.b64decode(line["result"])
        if line["text"]:
            result = result.decode("utf-8", "surrogatepass")
    return Outcome(result, line.get("error"), line.get("missing"), line.get("blocks", 0), line.get("data", 0), line.get("trace", ""), line.get("memory", 0))


Compare = Callable[[bytes | str, bytes | str], bool]


def mismatch(actual: Outcome, wanted: Outcome, same: Compare | None = None) -> str | None:
    """What is wrong with an outcome, or None."""
    if actual == wanted and type(actual.result) is type(wanted.result):
        return None
    if same and None not in (actual.result, wanted.result) and same(actual.result, wanted.result):
        return None
    return f"WebAssembly gave {show(actual)}, Python gave {show(wanted)}"


def show(outcome: Outcome) -> str:
    if outcome.error is not None:
        return outcome.error
    text = repr(outcome.result)
    if len(text) <= 80:
        return text
    data = outcome.result if isinstance(outcome.result, bytes) else outcome.result.encode("utf-8", "surrogatepass")
    return f"{text[:60]}... ({len(data)} bytes, SHA-256 {hashlib.sha256(data).hexdigest()[:12]})"


def upper_bound(failures: int, trials: int) -> float:
    """The highest share of failing inputs that fits, with 95% confidence.

    This is the one-sided Clopper-Pearson bound. It is about inputs that are drawn
    like these ``trials``, each without regard to the others.
    """
    if failures >= trials:
        return 1.0

    # The numbers of ways are too large for a float, and the shares too small. Logarithms are not.
    total = math.lgamma(trials + 1)
    ways = [total - math.lgamma(k + 1) - math.lgamma(trials - k + 1) for k in range(failures + 1)]

    def at_most(share: float) -> float:
        yes, no = math.log(share), math.log1p(-share)
        return math.fsum(math.exp(way + k * yes + (trials - k) * no) for k, way in enumerate(ways))

    low, high = 0.0, 1.0
    for _ in range(50):
        middle = (low + high) / 2
        low, high = (middle, high) if at_most(middle) > 0.05 else (low, middle)
    return high


def check_deterministic(target: str, paths: list[Path], inputs: list[dict]) -> None:
    """Stop if ordinary Python gives different results for the same input."""
    code = (
        "import sys\n"
        "from pathlib import Path\n"
        "from wasm_pyshake.entry import load_entry\n"
        "from wasm_pyshake.inputs import decode\n"
        "from wasm_pyshake.verify import expected, show\n"
        "entry = load_entry(sys.argv[1], [Path(path) for path in sys.argv[2:]])\n"
        "for line in sys.stdin: print(ascii(show(expected(entry, decode(bytes.fromhex(line))))))\n"
    )
    calls = "\n".join(encode(kwargs).hex() for kwargs in inputs)
    command = [sys.executable, "-c", code, target, *map(str, paths)]

    def once(_: int) -> list[str]:
        done = subprocess.run(command, input=calls, capture_output=True, text=True)
        if done.returncode:
            raise SystemExit(done.stderr)
        return done.stdout.splitlines()

    with ThreadPoolExecutor(2) as pool:
        one, two = pool.map(once, range(2))
    for kwargs, first, second in zip(inputs, one, two, strict=True):
        if first != second:
            sys.exit(
                f"{target} gave two different results for {str(kwargs)[:200]}:\n  {first}\n  {second}\n"
                "Its result may only depend on its arguments. If it needs random numbers or the "
                "time, take a seed or a time as an argument."
            )


def smallest(entry: Entry, fails: Callable[[dict], bool], kwargs: dict) -> dict:
    """The simplest input that still fails, or ``kwargs`` if there is no simpler one."""
    names = list(entry.strategies)
    options = settings(
        database=None, deadline=None, max_examples=2000, suppress_health_check=list(HealthCheck)
    )
    strategy = st.tuples(*entry.strategies.values()).map(
        lambda values: as_sent(dict(zip(names, values, strict=True)))
    )
    failing = [kwargs]

    def note(kwargs: dict) -> bool:
        if failed := fails(kwargs):
            failing.append(kwargs)
        return failed

    try:
        return find(strategy, note, settings=options)
    except (NoSuchExample, Flaky):
        # The time can run out in the middle: then nothing seems to fail any more.
        return min(failing, key=lambda item: len(encode(item)))


class Corpus:
    """A folder with inputs that a build must always be measured with."""

    def __init__(self, folder: Path):
        self.folder = folder

    def load(self) -> list[dict]:
        return [as_sent(decode(path.read_bytes())) for path in sorted(self.folder.glob("*.marshal"))]

    def add(self, kwargs: dict) -> None:
        self.folder.mkdir(parents=True, exist_ok=True)
        data = encode(kwargs)
        name = hashlib.sha256(data).hexdigest()[:16]
        (self.folder / f"{name}.marshal").write_bytes(data)
