"""Compares JSON results whose numbers can differ in their last digits."""

import json
import math


def same(one, two):
    return close(json.loads(one), json.loads(two), 1e-9)


def nearly(one, two):
    """For methods that come nearer step by step, and stop when it is good enough."""
    return close(json.loads(one), json.loads(two), 1e-5)


def close(one, two, allowed):
    if isinstance(one, dict) and isinstance(two, dict):
        return one.keys() == two.keys() and all(close(one[key], two[key], allowed) for key in one)
    if isinstance(one, list) and isinstance(two, list):
        return len(one) == len(two) and all(close(a, b, allowed) for a, b in zip(one, two))
    if isinstance(one, float) and isinstance(two, float):
        return math.isclose(one, two, rel_tol=allowed, abs_tol=allowed)
    return one == two
