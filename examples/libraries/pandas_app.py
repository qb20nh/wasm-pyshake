"""Tables: reading, grouping, joining and dates, with pandas."""

import io

import pandas as pd
from hypothesis import strategies as st

from wasm_pyshake import entry

CITIES = ["Seoul", "Busan", "Jeju"]
KINDS = ["summary", "group", "join", "pivot", "dates", "csv", "missing", "text"]
ROWS = st.lists(
    st.tuples(st.sampled_from(CITIES), st.integers(0, 90), st.one_of(st.none(), st.integers(-80, 80).map(lambda n: n / 8))),
    min_size=3, max_size=20,
)  # fmt: skip


@entry(rows=ROWS, kind=st.sampled_from(KINDS))
def table(rows, kind):
    frame = pd.DataFrame([tuple(row) for row in rows], columns=["city", "day", "value"]).astype({"value": float})
    match kind:
        case "summary":
            result = frame.describe()
        case "group":
            result = frame.groupby("city").agg({"value": ["mean", "max"], "day": "count"})
        case "join":
            places = pd.DataFrame({"city": CITIES, "people": [9411, 3293, 675]})
            result = frame.merge(places, on="city", how="left").sort_values(["people", "day"], kind="stable")
        case "pivot":
            result = frame.pivot_table(index="day", columns="city", values="value", aggfunc="sum")
        case "dates":
            dates = pd.Timestamp("2024-01-01") + pd.to_timedelta(frame["day"], unit="D")
            result = frame.set_index(dates)["value"].resample("MS").sum().to_frame()
        case "csv":
            result = pd.read_csv(io.StringIO(frame.to_csv(index=False))).query("day > 30")
        case "missing":
            result = frame.assign(value=frame["value"].fillna(0).cumsum(), rank=frame["day"].rank())
        case "text":
            result = frame["city"].str.upper().str[:3].value_counts().sort_index().to_frame()
    return result.round(6).to_csv() + result.to_json(double_precision=6) + "\n" + result.head(3).to_string()
