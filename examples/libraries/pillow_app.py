"""Thumbnails with text, with Pillow."""

import io

from hypothesis import strategies as st
from PIL import Image, ImageDraw, ImageEnhance, ImageFilter, ImageOps

from wasm_pyshake import entry


def picture(width, height, step, kind):
    image = Image.new("RGB", (width, height))
    image.putdata([(x * step % 256, y * step % 256, (x ^ y) % 256) for y in range(height) for x in range(width)])
    out = io.BytesIO()
    image.save(out, kind)
    return out.getvalue()


@entry(
    data=st.builds(picture, st.integers(1, 90), st.integers(1, 90), st.integers(1, 40), st.sampled_from(["GIF", "BMP", "PPM"])),
    size=st.integers(8, 64),
    effect=st.sampled_from(["none", "blur", "grey", "rotate", "contrast"]),
    kind=st.sampled_from(["WEBP", "GIF", "BMP"]),
)
def thumbnail(data, size, effect, kind):
    image = ImageOps.fit(Image.open(io.BytesIO(data)).convert("RGB"), (size, size), Image.Resampling.LANCZOS)
    if effect == "blur":
        image = image.filter(ImageFilter.GaussianBlur(2))
    elif effect == "grey":
        image = ImageOps.grayscale(image).convert("RGB")
    elif effect == "rotate":
        image = image.rotate(30, Image.Resampling.BICUBIC, fillcolor="white")
    elif effect == "contrast":
        image = ImageEnhance.Contrast(image).enhance(1.5)
    draw = ImageDraw.Draw(image)
    draw.rectangle((0, 0, size - 1, size - 1), outline="red")
    draw.line((0, 0, size, size), fill=(0, 255, 0), width=2)
    out = io.BytesIO()
    image.save(out, kind, **({"lossless": True} if kind == "WEBP" else {}))
    return out.getvalue()
