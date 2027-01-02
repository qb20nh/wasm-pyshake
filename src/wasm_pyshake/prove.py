"""Prove that leaving out blocks did not change what the rest does.

Uses the checker of wasmshake (https://github.com/sudo-kw/wasmshake, MIT). It was
written without regard to this project, so the two are unlikely to share a mistake.
"""

from __future__ import annotations

import subprocess
from pathlib import Path

from wasm_pyshake.toolchain import Toolchain

SCRIPT = Path(__file__).resolve().with_name("prove.js")
WASMSHAKE = (
    "wasmshake-0.10.4",
    "6d883df2b17c1a6da5eebc8938f80c27978b768939a8a7bf200e71a6166fb67f",
    "https://registry.npmjs.org/wasmshake/-/wasmshake-0.10.4.tgz",
)


def prove(toolchain: Toolchain, original: Path, stripped: Path) -> None:
    """Stop unless ``stripped`` always does the same as ``original``, or stops."""
    checker = toolchain.fetch(*WASMSHAKE) / "wasmshake.wasm"
    command = ["node", SCRIPT, checker, original, stripped]
    done = subprocess.run(command, capture_output=True, text=True)
    if done.returncode or done.stdout:
        reason = done.stdout.strip() or done.stderr[-2000:]
        raise SystemExit(f"{stripped.name} could give a different result than {original.name}: {reason}")
