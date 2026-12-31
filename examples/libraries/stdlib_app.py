"""A sales report with the standard library: csv, json, re, datetime, decimal, collections."""

import csv
import io
import json
import re
from collections import Counter, defaultdict
from dataclasses import asdict, dataclass
from datetime import date, timedelta
from decimal import ROUND_HALF_UP, Decimal

from hypothesis import strategies as st

from wasm_pyshake import entry

NAMES = ["tea", "coffee", "bread, white", 'the "big" cake', "빵"]
ROW = st.tuples(st.sampled_from(NAMES), st.integers(0, 99999), st.integers(1, 50), st.integers(0, 800))


@dataclass
class Sale:
    item: str
    price: Decimal
    count: int
    day: date


def make_csv(rows):
    out = io.StringIO()
    writer = csv.writer(out)
    writer.writerow(["item", "price", "count", "day"])
    for item, cents, count, days in rows:
        writer.writerow([item, f"${cents / 100:,.2f}", count, date(2025, 1, 1) + timedelta(days)])
    return out.getvalue()


@entry(text=st.lists(ROW, max_size=30).map(make_csv), indent=st.sampled_from([None, 2]))
def report(text, indent):
    sales = []
    for row in csv.DictReader(io.StringIO(text)):
        price = Decimal(re.sub(r"[$,]", "", row["price"]))
        sales.append(Sale(row["item"], price, int(row["count"]), date.fromisoformat(row["day"])))
    months = defaultdict(Decimal)
    for sale in sales:
        months[f"{sale.day:%Y-%m}"] += sale.price * sale.count
    tax = (sum(months.values(), Decimal()) * Decimal("0.0825")).quantize(Decimal("0.01"), ROUND_HALF_UP)
    result = {
        "months": dict(sorted(months.items())),
        "items": Counter(sale.item for sale in sales).most_common(3),
        "tax": tax,
        "last": asdict(max(sales, key=lambda sale: sale.day)) if sales else None,
    }
    return json.dumps(result, indent=indent, ensure_ascii=False, default=str)
