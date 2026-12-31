"""Statistics, a least-squares fit, a transform and random numbers, with NumPy."""

import json

import numpy as np
from hypothesis import strategies as st

from wasm_pyshake import entry

NUMBER = st.integers(-1000, 1000).map(lambda n: n / 8)


@entry(values=st.lists(NUMBER, min_size=4, max_size=40), degree=st.integers(1, 3), seed=st.integers(0, 2**32 - 1))
def analyse(values, degree, seed):
    data = np.array(values)
    x = np.arange(len(data), dtype=np.float64)
    table = np.vander(x / len(x), degree + 1)
    fit = np.linalg.solve(table.T @ table + 0.01 * np.eye(degree + 1), table.T @ data)
    noisy = data + np.random.default_rng(seed).normal(0, 1, len(data))
    order = np.argsort(data, kind="stable")
    result = {
        "mean": data.mean(), "std": data.std(ddof=1), "median": np.median(data), "quartiles": np.percentile(data, [25, 75]).tolist(),
        "fit": fit.tolist(), "error": float(np.abs(table @ fit - data).max()), "spectrum": np.abs(np.fft.rfft(data)).tolist(),
        "order": order.tolist(), "unique": len(np.unique(data)), "positive": int((data > 0).sum()),
        "clipped": np.clip(data, -10, 10).reshape(2, -1).sum(axis=1).tolist() if len(data) % 2 == 0 else None,
        "noisy": noisy.tolist(), "matrix": np.array2string(np.outer(data[:3], data[:3]), precision=2),
    }  # fmt: skip
    return json.dumps(result, default=float)
