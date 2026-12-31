"""A fit, an integral, an interpolation, a filter and statistics, with SciPy."""

import json

import numpy as np
from hypothesis import strategies as st
from scipy import integrate, interpolate, linalg, optimize, signal, sparse, spatial, stats

from wasm_pyshake import entry

NUMBER = st.integers(-80, 80).map(lambda n: n / 8)


@entry(values=st.lists(NUMBER, min_size=8, max_size=30), kind=st.sampled_from(["fit", "solve", "smooth", "test", "near"]))
def analyse(values, kind):
    data = np.array(values)
    x = np.linspace(0, 1, len(data))
    match kind:
        case "fit":
            line = optimize.least_squares(lambda p: p[0] * x + p[1] - data, [0.0, 0.0])
            low = optimize.minimize(lambda p: (p[0] - 1) ** 2 + (p[1] + data[0]) ** 2, [0.0, 0.0], method="BFGS")
            result = [line.x.round(5).tolist(), low.x.round(5).tolist(), optimize.brentq(lambda t: t**3 - 2, 0, 2)]
        case "solve":
            matrix = np.eye(len(data)) * 30 + np.outer(data, data) / 50
            grid = sparse.diags([4.0, -1.0, -1.0], [0, 1, -1], shape=(len(data), len(data)), format="csc")
            result = [linalg.cho_solve(linalg.cho_factor(matrix), data).tolist(), linalg.eigvalsh(matrix)[-1],
                      sparse.linalg.spsolve(grid, data).tolist(), linalg.expm(matrix[:2, :2] / 100).tolist()]  # fmt: skip
        case "smooth":
            curve = interpolate.CubicSpline(x, data)
            b, a = signal.butter(2, 0.3)
            result = [float(curve(0.4)), float(curve.integrate(0, 1)), signal.lfilter(b, a, data).tolist(),
                      integrate.quad(lambda t: np.exp(-(t**2)), 0, 2)[0]]  # fmt: skip
        case "test":
            half = len(data) // 2
            result = [*map(float, stats.ttest_ind(data[:half] + x[:half], data[half:])), *map(float, stats.spearmanr(x, data + x)),
                      float(stats.norm.cdf(data[0])), float(stats.skew(data + x))]  # fmt: skip
        case "near":
            points = np.column_stack([data, x * 9])
            distance, place = spatial.cKDTree(points).query([0.0, 4.0], k=2)
            result = [distance.tolist(), place.tolist(), spatial.ConvexHull(points).volume if np.ptp(data) else 0.0]
    return json.dumps(result)
