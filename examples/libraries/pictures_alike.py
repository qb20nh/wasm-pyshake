"""Compares pictures whose colours can differ by one, as other processors round in another way."""

import base64
import json

import numpy as np


def same(one, two):
    if one == two:
        return True
    try:
        json.loads(one)
    except ValueError:
        first, second = (np.frombuffer(base64.b64decode(data), np.uint8).astype(int) for data in (one, two))
        return len(first) == len(second) and np.abs(first - second).max() <= 1
    return False  # Places and areas have to be the same.
