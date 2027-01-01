"""Algebra with symbols, with SymPy."""

import json

from hypothesis import strategies as st
from sympy import Matrix, diff, expand, factor, integrate, latex, limit, oo, series, simplify, sin, solve, symbols, sympify

from wasm_pyshake import entry

x, y = symbols("x y")
KINDS = ["expand", "factor", "solve", "derivative", "integral", "simplify", "series", "system", "matrix", "read"]


@entry(a=st.integers(-9, 9), b=st.integers(-9, 9), c=st.integers(1, 9), kind=st.sampled_from(KINDS))
def algebra(a, b, c, kind):
    polynomial = c * x**2 + a * x + b
    match kind:
        case "expand":
            result = expand((x + a) ** 3 * (y - b))
        case "factor":
            result = factor(expand((x - a) * (x + b) * (c * x + 1)))
        case "solve":
            result = sorted(solve(polynomial, x), key=str)
        case "derivative":
            result = diff(sin(a * x) * polynomial, x)
        case "integral":
            result = integrate(polynomial, x), integrate(polynomial, (x, 0, c))
        case "simplify":
            result = simplify((x**2 - a**2) / (x - a) + sin(x) ** 2 - 1)
        case "series":
            result = series(sin(c * x) + a, x, 0, 6), limit(sin(c * x) / x, x, 0), limit(a + b / x, x, oo)
        case "system":
            result = solve([c * x + y - a, x - c * y - b], [x, y])
        case "matrix":
            matrix = Matrix([[c, a], [b, 1]])
            result = matrix.det(), matrix * matrix, matrix.T
        case "read":
            result = sympify(f"{a}*x + sqrt({c})*y - {b}/3")
    return json.dumps([str(result), latex(result)])
