"""Encodes images like a browser, for node.js, which cannot do that.

The input is a line of JSON with the width and height of each image, and
the quality from 0 to 1, and then the pixels. A quality of 1 is without loss. The
output has the size of each file in 4 bytes, and the file.
"""

import io
import json
import sys
from concurrent.futures import ThreadPoolExecutor

from PIL import Image


def main() -> None:
    sizes, quality = json.loads(sys.stdin.buffer.readline())
    pictures = [(tuple(size), sys.stdin.buffer.read(size[0] * size[1] * 4)) for size in sizes]

    def encode(picture: tuple[tuple[int, int], bytes]) -> bytes:
        size, pixels = picture
        out = io.BytesIO()
        options = {"lossless": True, "quality": 75} if quality >= 1 else {"quality": quality * 100}
        Image.frombytes("RGBA", size, pixels).save(out, "WEBP", **options)
        return out.getvalue()

    with ThreadPoolExecutor() as pool:
        for file in pool.map(encode, pictures):
            sys.stdout.buffer.write(len(file).to_bytes(4, "little") + file)


if __name__ == "__main__":
    main()
