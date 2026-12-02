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


# = FIND A SHEET'S TWO SIDE-BY-SIDE BUTTONS, IN THE FRAME THAT IS ON SCREEN =============
#
# MEASURED on macos-15's own failure frames, four runs apart:
#
#     run 46731843204   Disagree x 846..955   Agree x 964..1073  row y 509..536
#     run 46740791126   Disagree x 846..955   Agree x 964..1073  row y 509..536
#
# and on this cluster's own 26 guest the same sheet, drawn by the same installer, at
#
#     Disagree x 880..965   Agree x 1000..1075   row y 515..536
#
# THE SHEET MOVES WITH THE WINDOW, which is the rule this family has now paid for repeatedly (a
# coordinate measured on one guest is not a coordinate on another). So it is not measured at all -
# it is FOUND, in the frame the runner is about to press.
#
# The thing being found is a signature, not a picture: a licences sheet draws exactly two buttons of
# similar width, side by side, a few pixels apart, on one row. Nothing else in these installers does.
SHEET_SEARCH = (0, 430, 1920, 640)


def sheet_agree(frame, search=SHEET_SEARCH):
    """The centre of the RIGHT of two side-by-side buttons in a sheet, or None.

    `search` is (x, y, w, h) like every other rectangle in this file. The pair must have similar
    widths and a small gap, which is what a `Disagree | Agree` row looks like and what nothing else
    on these pages does.
    """
    import io
    import numpy as np
    from PIL import Image
    a = np.asarray(Image.open(io.BytesIO(frame.png)).convert("RGB"), dtype=np.int16)
    x0, y0, w, h = search
    x1, y1 = min(x0 + w, a.shape[1]), min(y0 + h, a.shape[0])
    best = None
    for y in range(y0, y1):
        bright = a[y, x0:x1].mean(1) > 80
        xs = np.where(bright)[0]
        if len(xs) == 0:
            continue
        runs = []
        cur = [xs[0]]
        for x in xs[1:]:
            if x - cur[-1] <= 5:
                cur.append(x)
            else:
                runs.append([cur[0], cur[-1]])
                cur = [x]
        runs.append([cur[0], cur[-1]])
        big = [r for r in runs if 70 <= r[1] - r[0] <= 140]
        for i in range(len(big) - 1):
            left, right = big[i], big[i + 1]
            gap = right[0] - left[1]
            wl, wr = left[1] - left[0], right[1] - right[0]
            if 5 <= gap <= 40 and abs(wl - wr) <= 25:
                best = (y, left, right)
                break
        if best:
            break
    if not best:
        return None
    row, left, right = best
    # = AND IT MUST BE A SHEET, NOT THE PAGE UNDERNEATH ==================================
    #
    # MEASURED on the two pages this installer really draws, and they both have a pair of buttons:
    #
    #     the licence page itself   buttons at y 559, and the pixel 160 px to the LEFT of `Agree`
    #                               reads 255 - the white licence text of the page behind
    #     the sheet on top of it    buttons at y 522, and the same pixel reads 24..76 - the dark
    #                               dimmed page a sheet casts over
    #
    # A sheet FLOATS: everything just outside it is darker than it is. So the pair is only accepted
    # when the pixels to its left and right are dark, which is what tells the sheet from the page.
    cy = row
    outside = (a[cy, max(0, left[0] - 160):max(1, left[0] - 20)].mean(),
               a[cy, right[1] + 20:right[1] + 160].mean())
    if max(outside) > 120:
        return None
    # = AND THE THING ABOVE THE BUTTONS SAYS WHICH PAGE THIS IS ==========================
    #
    # MEASURED on macos-15's own recording, on the frames either side of the sheet appearing:
    #
    #     the welcome / licence page   buttons at y 586, and the 60 px above them hold 13205 lit
    #                                  pixels - a block of running body text
    #     the sheet on top of it       buttons at y 522, and the same band holds 5492 lit pixels -
    #                                  a three-line bold heading
    #
    # 13205 against 5492: the sheet's heading is less than half the page's body text, which is what
    # a sheet looks like and what a page does not.
    #
    # Both pages have two similar buttons a few pixels apart, so the pair alone cannot tell them
    # apart; the PAGE above the pair can. A sheet's heading is short and pure white, a licence page's
    # body is long and grey. Without this test, macos-15's frames from the welcome page were answered
    # with (1012,586) - the right answer to the wrong question.
    band = a[max(0, cy - 100):max(1, cy - 40), left[0]:right[1]]
    lit = int((band > 120).sum())
    if lit > 8000:
        return None
    # THE BUTTON'S OWN BOTTOM EDGE: scan down while the button's pixels stay lit. The label inside
    # is BRIGHTER than the button, so "lit" is measured against the button's own mean rather than a
    # fixed level - a fixed one stops at the first pixel of text.
    inside = a[row, right[0] + 4:right[1] - 4]
    lit = float(inside.mean())
    ys = []
    for yy in range(row, min(y1, row + 60)):
        if a[yy, right[0] + 4:right[1] - 4].mean() >= lit * 0.8:
            ys.append(yy)
        elif ys:
            break
    if not ys:
        return None
    return int((right[0] + right[1]) // 2) + x0, int((min(ys) + max(ys)) // 2)


# = THE DESTINATION PAGE'S CARDS, FOUND BY THEIR OWN SHAPE ==============================
#
# MEASURED on this cluster's own 26 guest, on the pages it really draws:
#
#     the destination page, two cards   (880, 591) and (1036, 592)
#     the destination page, one card    (959, 592)
#     the welcome card                  nothing
#     the licence page                  nothing
#     the licence sheet                 nothing
#     15's sheet                        nothing
#
# A disk card is a rounded rectangle about 150 px wide and 170 px tall, and it is the only thing on
# any of these pages with that shape. The install target is the LEFTMOST card: macOS lists the
# volumes it can install onto before the recovery volume it booted from, and on a healthy run the
# left card is `Macintosh HD` and the right is `macOS Base System`.
CARD_BAND = (0, 470, 1920, 700)


def disk_cards(frame, band=CARD_BAND):
    """The centres of the destination page's disk cards, left to right. Empty on any other page."""
    import io
    import numpy as np
    from PIL import Image
    a = np.asarray(Image.open(io.BytesIO(frame.png)).convert("RGB"), dtype=np.int16)
    x0, y0, w, h = band
    x1, y1 = min(x0 + w, a.shape[1]), min(y0 + h, a.shape[0])
    blocks = []
    for y in range(y0, y1):
        xs = np.where(a[y, x0:x1].mean(1) > 48)[0]
        if len(xs) == 0:
            continue
        runs = []
        cur = [xs[0]]
        for x in xs[1:]:
            if x - cur[-1] <= 10:
                cur.append(x)
            else:
                runs.append([cur[0], cur[-1]])
                cur = [x]
        runs.append([cur[0], cur[-1]])
        for s, e in runs:
            if 60 <= e - s <= 230:
                blocks.append((y, int(s) + x0, int(e) + x0))
    clusters = []
    for y, s, e in blocks:
        for c in clusters:
            if abs(c["s"] - s) < 25 and abs(c["e"] - e) < 25:
                c["ys"].append(y)
                break
        else:
            clusters.append({"s": s, "e": e, "ys": [y]})
    out = [((c["s"] + c["e"]) // 2, (min(c["ys"]) + max(c["ys"])) // 2)
           for c in clusters if len(c["ys"]) >= 60]
    out.sort()
    return out


# = MACOS 15's OWN LOADING STEP, WHICH 26 DOES NOT HAVE ================================
#
# MEASURED on macos-15's recording (run 46709053488), one frame a second:
#
#     the loader's own bar   (830..1095, 425..470)   brightness 131 while up, 47 when gone
#
# So one number separates "the installer is still thinking" from "the page is ready", and it is
# measured on the frames this leg really produces rather than inferred from the words, which OCR
# reads inconsistently on this dim overlay.
LOADING_BAND = (830, 425, 265, 45)
LOADING_LIT = 100.0


def loading_bar(frame, band=LOADING_BAND, lit=LOADING_LIT):
    """True while `Loading Installation Information...` is on screen."""
    import io
    import numpy as np
    from PIL import Image
    a = np.asarray(Image.open(io.BytesIO(frame.png)).convert("RGB"), dtype=np.int16)
    x0, y0, w, h = band
    x1, y1 = min(x0 + w, a.shape[1]), min(y0 + h, a.shape[0])
    return float(a[y0:y1, x0:x1].mean()) > lit
