"""Tell what a build has, and how sure that is."""

from __future__ import annotations

import dataclasses
import gzip
import json
from pathlib import Path

from wasm_pyshake.audit import Audit
from wasm_pyshake.build import Result

# What a browser loads first, and what it loads when code is missing.
FIRST = ["runtime.wasm", "app.bin", "runtime.mjs", "python.js", "files.json"]
# The share of inputs that needs the full build from which the small one is of little use.
MANY = 0.1
FALLBACK = ["full.wasm", "full.bin"]


def write_report(
    folder: Path, result: Result, reflection: list[str], absent: set[str], modules: int, audit: Audit, exact: bool = False
) -> str:
    """Write report.json and report.txt, and return the text."""
    sizes = {
        name: len(gzip.compress((folder / name).read_bytes(), 9))
        for name in [*FIRST, *FALLBACK]
        if (folder / name).exists()
    }
    if (folder / "files.json").exists():  # It names the data files that are loaded before the first call.
        for path in json.loads((folder / "files.json").read_text())["first"]:
            sizes[f"files{path}"] = len(gzip.compress((folder / f"files{path}").read_bytes(), 9))
    files = [size for name, size in sizes.items() if name.startswith("files/")]
    later = [*FALLBACK, *(["runtime.mjs"] if exact else [])]
    first = sum(sizes.get(name, 0) for name in FIRST if name not in later) + sum(files)
    fallback = sum(sizes.get(name, 0) for name in later)
    data = {
        "sizes": sizes,
        "first_download": first,
        "fallback_download": fallback,
        "python_modules": modules,
        "audit": dataclasses.asdict(audit),
        **dataclasses.asdict(result),
        "bound": result.bound,
        "reflection": reflection,
        "absent_c_modules": sorted(absent),
    }
    (folder / "report.json").write_text(json.dumps(data, indent=2) + "\n")

    lines = ["Sizes, compressed with gzip:"]
    lines += [f"  {name:14}{size:>12,}" for name, size in sizes.items() if not name.startswith("files/")]
    if files:
        lines += [f"  {f'{len(files)} data file' + 's' * (len(files) > 1):14}{sum(files):>12,}"]
    lines += [f"  {'First download':14}{first:>12,}"]
    if fallback:
        lines += [f"  {'If more needed':14}{fallback:>12,}"]
    lines += ["", f"Of runtime.wasm, {audit}.", ""]
    if result.complete is not None:
        lines += [f"All {result.complete:,} possible inputs were run and gave the right result."]
        lines += ["None of them needs code that was left out."]
    else:
        lines += [
            f"Measured with {result.inputs:,} inputs. Then {result.trials:,} new random inputs and "
            f"{result.guided:,} chosen ones gave the right result.",
            f"{result.failures:,} of the random ones needed code that was left out. With 95% "
            f"confidence, that is fewer than {result.bound:.3%} of all inputs like them.",
            "This is not a proof: it is about inputs as the strategies draw them, and the inputs of "
            "real users can differ.",
        ]
        if result.failures > result.trials * MANY:
            lines += [
                "That is a lot, and each of them loads the full build. More --rounds and --samples can "
                "help, and so can a build without --exact, which keeps data that other inputs can read.",
            ]
    for title, items in [
        ("Branches that no input reached", result.unreached),
        ("Code that looks up names by itself, which may not notice missing ones", reflection),
        ("C modules that the program mentions but that have no recipe", sorted(absent)),
    ]:
        if items:
            lines += ["", f"{title}:", *(f"  {item}" for item in items[:40])]
            if len(items) > 40:
                lines += [f"  and {len(items) - 40} more, in report.json"]
    text = "\n".join(lines) + "\n"
    (folder / "report.txt").write_text(text)
    return text
