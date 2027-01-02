"""A table for a terminal, with Rich."""

import io

from hypothesis import strategies as st
from rich.console import Console
from rich.table import Table

from wasm_pyshake import entry

CELL = st.sampled_from(["plain", "[bold]bold[/bold]", "[red on blue]colour[/]", "wide 한국어", "a long text that has to wrap", ""])


@entry(title=st.sampled_from(["Table", "[i]Sizes[/i]"]), rows=st.lists(st.tuples(CELL, CELL), max_size=6), width=st.integers(20, 60))
def table(title, rows, width):
    result = Table(title=title, show_lines=len(rows) > 3)
    result.add_column("Name", style="cyan")
    result.add_column("Value", justify="right")
    for row in rows:
        result.add_row(*row)
    out = io.StringIO()
    Console(file=out, width=width, force_terminal=True, color_system="truecolor", legacy_windows=False, _environ={}).print(result)
    return out.getvalue()
