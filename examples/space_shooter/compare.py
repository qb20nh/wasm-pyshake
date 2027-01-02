"""Tell whether two renders are the same animation."""

import io

from PIL import Image, ImageChops, ImageStat


def frames(data):
    image = Image.open(io.BytesIO(data))
    for index in range(image.n_frames):
        image.seek(index)
        yield image.convert("RGBA"), image.info.get("duration")


def same(actual, expected):
    """Lossless WebP can be packed in different ways, so compare its pictures."""
    if actual == expected or not (isinstance(actual, bytes) and actual[8:12] == b"WEBP"):
        return actual == expected
    if not (isinstance(expected, bytes) and expected[8:12] == b"WEBP"):
        return False
    ours, theirs = list(frames(actual)), list(frames(expected))
    return len(ours) == len(theirs) and all(
        time == other_time and not ImageChops.difference(image, other).getbbox(alpha_only=False)
        for (image, time), (other, other_time) in zip(ours, theirs, strict=True)
    )


def alike(actual, expected):
    """The same for builds with ``--browser webp``: colours can be a little off.

    One file can have a long frame where the other one repeats it.
    """
    if actual == expected or not (isinstance(actual, bytes) and actual[8:12] == b"WEBP"):
        return actual == expected
    ours, theirs = timeline(actual), timeline(expected)
    if ours[-1][0] != theirs[-1][0]:
        return False
    place = 0
    for end, image in theirs:
        while ours[place][0] < end:
            place += 1
        difference = ImageStat.Stat(ImageChops.difference(ours[place][1], image)).mean
        if max(difference) > 3:
            return False
    return True


def timeline(data):
    """Each frame, with the time when it ends."""
    time, result = 0, []
    for image, duration in frames(data):
        time += duration or 0
        result.append((time, image))
    return result
