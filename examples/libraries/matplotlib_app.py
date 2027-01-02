"""A chart as an image or as SVG, with Matplotlib."""

import io

import matplotlib
from hypothesis import strategies as st

from wasm_pyshake import entry

matplotlib.use("agg")
matplotlib.rcParams["svg.hashsalt"] = "chart"  # The same names in the file every time.
matplotlib.rcParams["font.family"] = "DejaVu Sans"  # A browser has no other fonts for it.

from matplotlib.figure import Figure  # noqa: E402

NUMBER = st.integers(-100, 100).map(lambda n: n / 4)


@entry(
    values=st.lists(NUMBER, min_size=2, max_size=20),
    kind=st.sampled_from(["line", "bar", "scatter", "hist"]),
    title=st.sampled_from(["Sales", "Température", "$x^2$ over time"]),
    format=st.sampled_from(["svg", "rgba"]),
)
def chart(values, kind, title, format):
    figure = Figure(figsize=(4, 3), dpi=80, layout="tight")
    axes = figure.add_subplot()
    x = range(len(values))
    match kind:
        case "line":
            axes.plot(x, values, marker="o", label="a")
            axes.legend()
        case "bar":
            axes.bar(x, values, color="tab:orange")
        case "scatter":
            axes.scatter(x, values, c=values)
        case "hist":
            axes.hist(values, bins=5)
    axes.set_title(title)
    axes.set_xlabel("time")
    axes.grid(True)
    out = io.BytesIO()
    figure.savefig(out, format=format, metadata={"Date": None} if format == "svg" else None)
    return out.getvalue()
