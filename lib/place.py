"""LOCATE A WINDOW IN THE FRAME THAT IS ON SCREEN NOW, INSTEAD OF GUESSING ITS PLACE.

= WHY THIS EXISTS =====================================================================

    A macOS guest draws its windows UNSIZED AND UNPOSITIONED: the Disk Utility window sits at
    (326,44) on one run and (735,313) on another - MEASURED, both frames of the same page. Every
    fixed rectangle measured on one of those is wrong on the other, and every fixed click point
    lands somewhere else. That is why this file's first version read 0.0725 and then 0.1124 for the
    same page, drawn correctly, for ten minutes.

    THE WALK THE PORT REPLACES SOLVED THIS WITH COLOUR: `at_color [40, 200, 64]` finds the window's
    GREEN TRAFFIC-LIGHT BUTTON, and everything after that is offset from where it was found. The
    screenshots are colour - MEASURED on Disk Utility, 1.2% of its pixels carry colour and the
    green button is (60..71, 46..55) - so the same technique works here.

= WHAT THIS MODULE GIVES A LEG =========================================================

    window_origin(frame)      the (x, y) of the window's green button, or None
    at(frame, dx, dy)         the absolute point `dx,dy` px from that button
    rect(frame, dx, dy, w, h)  the same, as a comparison rectangle

A LEG CALLS THESE PER FRAME - "compute it from the picture I am looking at" - and never stores an
absolute point. A click and the comparison that follows then agree with each other BY CONSTRUCTION,
which is the property the Linux legs get from their installers drawing at a fixed size.
"""

from __future__ import annotations

# THE WINDOW'S GREEN BUTTON, AS THE WALK FINDS IT: rgb ~(40,200,64), tolerance 45, searched in the
# top-left region because that is where a macOS window puts its traffic lights.
GREEN = (40, 200, 64)
GREEN_TOLERANCE = 45
SEARCH = (0, 30, 700, 400)


def window_origin(frame):
    """The top-left of the window's green traffic-light button, or None if no window is found.

    MEASURED on two frames of the same Disk Utility page: (60,46) and (469,314). Fourteen hundred
    pixels apart, and both are "the Disk Utility window".
    """
    import io
    import numpy as np
    from PIL import Image
    a = np.asarray(Image.open(io.BytesIO(frame.png)).convert("RGB"), dtype=np.int16)
    x1, y1, x2, y2 = SEARCH
    region = a[y1:y2, x1:x2]
    if region.size == 0:
        return None
    r, g, b = region[:, :, 0], region[:, :, 1], region[:, :, 2]
    cr, cg, cb = GREEN
    mask = (np.abs(r - cr) < GREEN_TOLERANCE) & (np.abs(g - cg) < GREEN_TOLERANCE) \
        & (np.abs(b - cb) < GREEN_TOLERANCE)
    ys, xs = np.where(mask)
    if len(ys) == 0:
        return None
    return int(x1 + xs.min()), int(y1 + ys.min())


def at(frame, dx: int, dy: int):
    """The absolute point `(dx, dy)` from the window's green button, in THIS frame.

    Returns None when there is no window to measure against - a caller must treat that as "the page
    is not there yet", not as "click at the offset", because a click with no window would land on
    the desktop.
    """
    origin = window_origin(frame)
    if origin is None:
        return None
    return origin[0] + dx, origin[1] + dy


def rect(frame, dx: int, dy: int, w: int, h: int):
    """A comparison rectangle `dx,dy` from the green button, `w` by `h`, in THIS frame."""
    origin = window_origin(frame)
    if origin is None:
        return None
    x, y = origin[0] + dx, origin[1] + dy
    return (x, y, x + w, y + h)


# = WHEN THE WINDOW'S OWN LAYOUT DIFFERS BETWEEN RUNS, FIND THE BUTTON ITSELF ============
#
# MEASURED, and it is the reason the offsets above are not enough: the two Disk Utility frames have
# DIFFERENT WINDOW LAYOUTS, not merely different positions -
#
#     success run t=175   Erase offset from the green button  (+756, +519)
#     the CI reference    Erase offset from the green button  (+807,  +18)
#
# - so a fixed offset from the window's corner names a different control on each. What is the same
# on both is the BUTTON'S OWN WORD: `Erase`, found by OCR with confidence 96 and 81 at (816,565) and
# (1276,332). A leg asks for the word, gets the button's centre in THIS frame, and clicks that.
WORD_MIN_CONFIDENCE = 60


def find_word(frame, word: str):
    """The centre of `word` in THIS frame by OCR, or None.

    THE CONFIDENCE FLOOR IS A MEASUREMENT, not a guess: the two frames above gave 96 and 81 for
    `Erase`, and a bare tesseract invents words on textured backgrounds with confidences in the
    twenties. 60 keeps both measured hits and drops the noise.
    """
    import io
    import pytesseract
    from PIL import Image
    try:
        img = Image.open(io.BytesIO(frame.png)).convert("RGB")
        data = pytesseract.image_to_data(img, output_type=pytesseract.Output.DICT)
    except Exception:  # noqa: BLE001 - OCR is a locator here, never the verdict
        return None
    want = word.lower()
    for i, text in enumerate(data["text"]):
        if text.strip().lower() != want:
            continue
        try:
            conf = float(data["conf"][i])
        except (TypeError, ValueError):
            continue
        if conf < WORD_MIN_CONFIDENCE:
            continue
        x, y = int(data["left"][i]), int(data["top"][i])
        w, h = int(data["width"][i]), int(data["height"][i])
        return x + w // 2, y + h // 2
    return None


def find_all_words(frame, word: str):
    """Every centre of `word` above the confidence floor, top-left first."""
    import io
    import pytesseract
    from PIL import Image
    try:
        img = Image.open(io.BytesIO(frame.png)).convert("RGB")
        data = pytesseract.image_to_data(img, output_type=pytesseract.Output.DICT)
    except Exception:  # noqa: BLE001
        return []
    want = word.lower()
    out = []
    for i, text in enumerate(data["text"]):
        if text.strip().lower() != want:
            continue
        try:
            conf = float(data["conf"][i])
        except (TypeError, ValueError):
            continue
        if conf < WORD_MIN_CONFIDENCE:
            continue
        x, y = int(data["left"][i]), int(data["top"][i])
        w, h = int(data["width"][i]), int(data["height"][i])
        out.append((x + w // 2, y + h // 2))
    return sorted(out, key=lambda p: (p[1], p[0]))
