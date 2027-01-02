"""Changing pictures and finding things in them, with OpenCV."""

import base64
import json

import cv2
import numpy as np
from hypothesis import strategies as st

from wasm_pyshake import entry

KINDS = ["resize", "edges", "outlines", "corners", "turn", "threshold", "png"]


@entry(
    width=st.integers(16, 64), height=st.integers(16, 64), x=st.integers(0, 40), y=st.integers(0, 40),
    size=st.integers(3, 20), kind=st.sampled_from(KINDS),
)  # fmt: skip
def look(width, height, x, y, size, kind):
    image = np.zeros((height, width, 3), np.uint8)
    cv2.rectangle(image, (x, y), (x + size, y + size), (40, 180, 250), -1)
    cv2.circle(image, (width // 2, height // 2), size // 2 + 2, (200, 30, 90), 2)
    gray = cv2.cvtColor(image, cv2.COLOR_BGR2GRAY)
    match kind:
        case "resize":
            found = cv2.resize(image, (20, 12), interpolation=cv2.INTER_LINEAR)
        case "edges":
            found = cv2.Canny(cv2.GaussianBlur(gray, (5, 5), 0), 50, 150)
        case "outlines":
            outlines, _ = cv2.findContours(gray, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
            return json.dumps([[cv2.contourArea(line), cv2.boundingRect(line)] for line in outlines])
        case "corners":
            corners = cv2.goodFeaturesToTrack(gray, 6, 0.05, 4)
            return json.dumps([] if corners is None else corners.round(2).tolist())
        case "turn":
            matrix = cv2.getRotationMatrix2D((width / 2, height / 2), 30, 1.2)
            found = cv2.warpAffine(image, matrix, (width, height))
        case "threshold":
            level, found = cv2.threshold(gray, 0, 255, cv2.THRESH_BINARY + cv2.THRESH_OTSU)
            found = cv2.morphologyEx(found, cv2.MORPH_OPEN, np.ones((3, 3), np.uint8))
        case "png":
            done, data = cv2.imencode(".png", image)
            found = cv2.imdecode(data, cv2.IMREAD_COLOR)
    return base64.b64encode(found.tobytes()).decode()
