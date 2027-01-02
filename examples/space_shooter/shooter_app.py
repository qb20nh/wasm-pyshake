"""gh-space-shooter as an entry function: a contribution graph becomes an animation."""

import random

from hypothesis import strategies as st
from PIL import GifImagePlugin, Image, WebPImagePlugin

from gh_space_shooter.animation_pipeline import encode_animation
from gh_space_shooter.game import ColumnStrategy, RandomStrategy, RowStrategy
from gh_space_shooter.output import output_path_for_format
from wasm_pyshake import entry

# Importing these two registers their formats. Pillow would otherwise look for
# every format it knows.
Image.plugins = (GifImagePlugin, WebPImagePlugin)
Image._initialized = 2

STRATEGIES = {"column": ColumnStrategy, "random": RandomStrategy, "row": RowStrategy}


def make_graph(weeks, top, quiet, seed):
    """A graph whose days have up to ``top``, and a ``quiet`` share of them nothing."""
    source = random.Random(seed)
    levels = [
        [0 if source.random() < quiet else source.randint(0, top) for _ in range(7)]
        for _ in range(weeks)
    ]
    if quiet:
        del levels[-1][source.randint(1, 7) :]
    days = [[{"date": "2026-01-01", "count": n, "level": n} for n in week] for week in levels]
    total = sum(map(sum, levels))
    return {"username": "octocat", "total_contributions": total, "weeks": [{"days": d} for d in days]}


GRAPHS = st.builds(
    make_graph,
    weeks=st.just(52) | st.integers(1, 52),
    top=st.integers(0, 4),
    quiet=st.sampled_from([0, 0.5, 0.8, 0.97]),
    seed=st.integers(0, 2**32 - 1),
)


@entry(
    data=GRAPHS,
    strategy=st.sampled_from(sorted(STRATEGIES)),
    format=st.sampled_from(["svg", "gif", "webp"]),
    seed=st.integers(0, 2**32 - 1),
)
def render(data, strategy, format, seed):
    random.seed(seed)
    return encode_animation(
        data,
        STRATEGIES[strategy](),
        output_path_for_format(format),
        fps=25,
        watermark=True,
        max_frames=250,
    )
