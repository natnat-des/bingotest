"""Read the 24 numbers from a photo of a printed bingo card.

read_card(image) returns 25 numbers, row by row. A square that couldn't be read for
sure is None, and the free space is 0. People always check the result before it is used.
"""
import re
import threading

import cv2
import numpy as np

LOCK = threading.Lock()  # one photo at a time keeps memory low on free hosting
LOOKALIKES = str.maketrans("OoQDIl|!SsZz", "000011115522")
CELL = 96
_engine = None


def engine():
    global _engine
    if _engine is None:
        from rapidocr import RapidOCR
        _engine = RapidOCR(params={"Global.log_level": "error",
                                   "EngineConfig.onnxruntime.intra_op_num_threads": 2})
    return _engine


def digits_in(text):
    """Return the digits of a text, or '' if it isn't a number."""
    text = re.sub(r"[ .,:;'`\"_()\[\]-]", "", text)
    if not re.search(r"\d", text):  # a lone letter is the BINGO heading, not a number
        return ""
    text = text.translate(LOOKALIKES)
    return text if text.isdigit() else ""


def to_number(text):
    digits = digits_in(text)
    return int(digits) if 1 <= len(digits) <= 2 and 1 <= int(digits) <= 75 else None


def split_row(digits, column=None):
    """Split tightly printed rows: 18455466 is 18 45 54 66 (I, N, G, O).

    Neighbours on a card are always in the next column, so only one split fits.
    """
    if not digits:
        return [[]]
    answers = []
    for size in (1, 2):
        part = digits[:size]
        if len(part) < size or part[0] == "0" or not 1 <= int(part) <= 75:
            continue
        own = (int(part) - 1) // 15
        if column is None or own == column + 1:
            answers += [[int(part)] + rest for rest in split_row(digits[size:], own)]
    return answers


def find_numbers(image):
    """Return ([(x, y, number)], [(x, y)] of any FREE text) seen in the photo."""
    result = engine()(image, use_det=True, use_cls=True, use_rec=True)
    found, free = [], []
    if getattr(result, "boxes", None) is None or not result.txts:
        return found, free
    for box, text in zip(result.boxes, result.txts):
        left, right = (box[0] + box[3]) / 2, (box[1] + box[2]) / 2

        def place(start, end):  # middle of a stretch of characters
            x, y = left + (right - left) * (start + end) / 2 / max(1, len(text))
            return float(x), float(y)

        for match in re.finditer(r"FREE|FRE|REE", text.upper()):
            free.append(place(*match.span()))
        for match in re.finditer(r"\S+", text):
            digits = digits_in(match[0])
            if len(digits) <= 2:
                number = to_number(match[0])
                if number:
                    found.append((*place(*match.span()), number))
                continue
            splits = split_row(digits)
            if len(splits) == 1:
                at = match.start()
                for number in splits[0]:
                    size = len(str(number))
                    found.append((*place(at, at + size), number))
                    at += size
    return found, free


def fit_columns(found):
    """Find column = a*x + b*y + c, using the fact that B is 1-15, I is 16-30..."""
    points = np.array([(x, y, 1.0) for x, y, _ in found])
    columns = np.array([(n - 1) // 15 for _, _, n in found], float)
    best, best_count = None, 0
    rng = np.random.default_rng(0)
    for _ in range(600):
        pick = rng.choice(len(found), 3, replace=False)
        if len(set(columns[pick])) < 2:
            continue
        try:
            model = np.linalg.solve(points[pick], columns[pick])
        except np.linalg.LinAlgError:
            continue
        count = int((abs(points @ model - columns) < 0.3).sum())
        if count > best_count:
            best, best_count = model, count
    if best is None:
        return None, 0
    good = abs(points @ best - columns) < 0.3
    return np.linalg.lstsq(points[good], columns[good], rcond=None)[0], best_count


def fit_grid(found):
    """Return the transform from photo to card squares, or None."""
    if len(found) < 8:
        return None
    model, count = fit_columns(found)
    if model is None or count < 7:
        return None
    a, b, _ = model
    step = 1 / np.hypot(a, b)  # pixels between columns
    points = np.array([(x, y) for x, y, _ in found])
    column = points @ model[:2] + model[2]
    keep = (abs(column - np.round(column)) < 0.35) & (column > -0.5) & (column < 4.5)
    points, column = points[keep], column[keep]
    if len(points) < 7:
        return None
    best_score, best_rows = 0, None
    for lean in np.linspace(-0.35, 0.35, 15):
        direction = np.array([-b, a]) * step + lean * np.array([a, b]) * step
        along = points @ direction
        for size in np.linspace(0.55, 1.6, 43) * step:
            for start in along:
                row = (along - start) / size
                near = np.round(row)
                ok = (abs(row - near) < 0.22) & (near >= 0) & (near <= 4)
                cells = {(int(r), int(c)) for r, c in zip(near[ok], np.round(column[ok]))}
                spread = len({r for r, _ in cells})
                score = len(cells) + spread * 0.5 - abs(row - near)[ok].sum() * 0.5
                if score > best_score:
                    best_score, best_rows = score, (near, ok)
    if best_rows is None or best_score < 8:
        return None
    near, ok = best_rows
    target = np.stack([np.round(column[ok]), near[ok]], 1)
    if ok.sum() < 6:
        return None
    matrix, _ = cv2.findHomography(points[ok], target, cv2.RANSAC, 0.25)
    if matrix is None:
        return None
    # Refit with every number that lands near a square of its own column.
    everything = np.array([(x, y) for x, y, _ in found])
    values = np.array([(n - 1) // 15 for _, _, n in found])
    for _ in range(3):
        spots = cv2.perspectiveTransform(everything[None], matrix)[0]
        near = np.round(spots)
        ok = ((abs(spots - near) < 0.3).all(1) & (near >= 0).all(1) & (near <= 4).all(1)
              & (near[:, 0] == values))
        if ok.sum() < 6:
            break
        refit, _ = cv2.findHomography(everything[ok], near[ok], cv2.RANSAC, 0.2)
        if refit is None:
            break
        matrix = refit
    return matrix


def read_square(flat, row, column):
    """Read one square again, close up. Return (number or None, confidence)."""
    x, y = int((column + 0.5) * CELL), int((row + 0.5) * CELL)
    best = (None, 0.0)
    for inset in (0.10, 0.18):
        edge = int(CELL * (0.5 - inset))
        crop = flat[max(0, y - edge):y + edge, max(0, x - edge):x + edge]
        result = engine()(crop, use_det=False, use_cls=False, use_rec=True)
        if getattr(result, "txts", None):
            number = to_number(result.txts[0])
            if number and (number - 1) // 15 == column and result.scores[0] > best[1]:
                best = (number, float(result.scores[0]))
    return best


def find_shift(image, matrix, found, spots, free):
    """Rows can be off by one or two. The FREE square is always in the middle."""
    if free:
        places = cv2.perspectiveTransform(np.array([free]), matrix)[0]
        rows = [round(y) - 2 for x, y in places if abs(x - 2) < 0.5 and -1 < y < 5]
        if rows:
            return rows[0]
    near = np.round(spots).astype(int)
    fits = {(r, c) for (c, r), (x, y), (_, _, n) in zip(near, spots, found)
            if c == (n - 1) // 15 and abs(x - c) < 0.4 and abs(y - r) < 0.4}
    options = []
    for k in (0, -1, 1, -2, 2):
        # Look closely at the square that would be the free space.
        move = np.array([[1, 0, 0], [0, 1, -k], [0, 0, 1.0]])
        scale = np.array([[CELL, 0, CELL / 2], [0, CELL, CELL / 2], [0, 0, 1.0]])
        flat = cv2.warpPerspective(image, scale @ move @ matrix, (CELL * 5, CELL * 5))
        if (k + 2, 2) in fits or read_square(flat, 2, 2)[0]:
            continue
        options.append((sum(k <= r <= k + 4 for r, _ in fits), k))
    if not options:
        return None
    top = max(count for count, _ in options)
    best = [k for count, k in options if count == top]
    return best[0] if len(best) == 1 else None


def read_upright(image):
    found, free = find_numbers(image)
    matrix = fit_grid(found)
    if matrix is None:
        return None
    seen = {}
    spots = cv2.perspectiveTransform(np.array([[(x, y) for x, y, _ in found]]), matrix)[0]
    scale = np.array([[CELL, 0, CELL / 2], [0, CELL, CELL / 2], [0, 0, 1.0]])
    shift = find_shift(image, matrix, found, spots, free)
    if shift is None:
        return None
    matrix = np.array([[1, 0, 0], [0, 1, -shift], [0, 0, 1.0]]) @ matrix
    spots = spots - [0, shift]
    for (column, row), (_, _, number) in zip(spots, found):
        c, r = round(column), round(row)
        if 0 <= c <= 4 and 0 <= r <= 4 and abs(column - c) < 0.4 and abs(row - r) < 0.4:
            seen.setdefault((r, c), []).append(number)

    flat = cv2.warpPerspective(image, scale @ matrix, (CELL * 5, CELL * 5),
                               flags=cv2.INTER_CUBIC, borderMode=cv2.BORDER_REPLICATE)
    card = []
    for r in range(5):
        for c in range(5):
            if r == c == 2:
                card.append(0)
                continue
            first = [n for n in seen.get((r, c), []) if (n - 1) // 15 == c]
            second, score = read_square(flat, r, c)
            if first and second in first:
                card.append(second)  # both looks agree
            elif not first and second and score > 0.8:
                card.append(second)
            else:
                card.append(None)  # unsure: let the person fill it in
    for number in set(card) - {0, None}:  # a number can't appear twice
        if card.count(number) > 1:
            card = [None if n == number else n for n in card]
    return card


def read_card(picture):
    """Read a PIL picture. Return 25 numbers with None for unsure squares."""
    image = cv2.cvtColor(np.array(picture.convert("RGB")), cv2.COLOR_RGB2BGR)
    size = max(image.shape[:2])
    if size > 1400:
        image = cv2.resize(image, None, fx=1400 / size, fy=1400 / size,
                           interpolation=cv2.INTER_AREA)
    best = None
    with LOCK:
        for turn in (None, cv2.ROTATE_90_CLOCKWISE, cv2.ROTATE_90_COUNTERCLOCKWISE,
                     cv2.ROTATE_180):
            card = read_upright(image if turn is None else cv2.rotate(image, turn))
            if card and (best is None or card.count(None) < best.count(None)):
                best = card
            if best and best.count(None) <= 6:
                break
    return best or [0 if i == 12 else None for i in range(25)]
