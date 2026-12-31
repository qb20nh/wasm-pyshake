"""Compares charts. Text in an image can be a pixel off, but SVG has to be the same."""

import numpy as np


def same(one, two):
    if one == two or one[:5] == b"<?xml" or len(one) != len(two):
        return one == two
    first, second = (np.frombuffer(data, np.uint8).astype(int) for data in (one, two))
    return np.abs(first - second).mean() < 12
