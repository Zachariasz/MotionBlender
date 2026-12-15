"""Shared cached screen/time/value transform for FCurve interactions."""

from __future__ import absolute_import

import bisect
import itertools
import math


AXIS_LABEL_WIDTH = 41
X_AXIS_LABEL_WIDTH = 84
AXIS_LABEL_HEIGHT = 8
OCR_MAX_SCORE = 0.75
MARKER_DENSITY_RADIUS = 3
MARKER_MIN_DENSITY = 24
MARKER_MIN_SEPARATION = 8.0
MARKER_MAX_FIT_COMBINATIONS = 6000
MARKER_MAX_RESIDUAL = 2.5
GRID_INCREMENT_RELATIVE_TOLERANCE = 0.08


def _bit_count(value):
    try:
        return int(value).bit_count()
    except AttributeError:
        return bin(int(value)).count("1")


def _mask_to_bits(mask):
    """Encode an (x, y) pixel set into a column-major integer bitmask."""
    bits = 0
    for x, y in mask:
        if x >= 0 and 0 <= y < AXIS_LABEL_HEIGHT:
            bits |= 1 << ((int(x) * AXIS_LABEL_HEIGHT) + int(y))
    return bits


def _extract_image_red_mask(image, width, height, threshold=90):
    """Extract {(x, y)} where red > threshold via raw buffer (fallback to pixelColor)."""
    try:
        QtGui = _qt_gui()
        rgba_fmt = (
            QtGui.QImage.Format.Format_RGBA8888
            if hasattr(QtGui.QImage, "Format")
            else QtGui.QImage.Format_RGBA8888
        )
        converted = image if image.format() == rgba_fmt else image.convertToFormat(rgba_fmt)
        size = (
            int(converted.sizeInBytes())
            if hasattr(converted, "sizeInBytes")
            else int(converted.byteCount())
        )
        bpl = int(converted.bytesPerLine())
        bits = converted.bits()
        try:
            bits.setsize(size)
        except Exception:
            pass
        raw = bytes(bits)
        if len(raw) >= size and bpl >= width * 4:
            mask = set()
            for iy in range(height):
                row_off = iy * bpl
                for ix in range(width):
                    if raw[row_off + (ix * 4)] > threshold:
                        mask.add((ix, iy))
            return mask
    except Exception:
        pass
    return {
        (image_x, image_y)
        for image_y in range(height)
        for image_x in range(width)
        if image.pixelColor(image_x, image_y).red() > threshold
    }


def _axes_strip_digest(snapshot):
    """Hash left Y-axis label strip + bottom X-axis ruler strip for fast cache reuse."""
    if not snapshot:
        return None
    image, raw, bytes_per_line = snapshot
    raw_len = len(raw)
    if raw_len <= 0 or bytes_per_line <= 0:
        return None
    width = int(image.width())
    height = int(image.height())
    if width <= 4 or height <= 4:
        return None
    y_strip_bytes = min(bytes_per_line, max(4, min(width, 48)) * 4)
    y_end = min(height, max(1, height - 34))
    chunks = bytearray()
    for iy in range(0, y_end, 2):
        row_off = iy * bytes_per_line
        if row_off + y_strip_bytes <= raw_len:
            chunks.extend(raw[row_off : row_off + y_strip_bytes])
    ruler_top = max(0, height - 36)
    for iy in range(ruler_top, height):
        row_off = iy * bytes_per_line
        row_end = min(raw_len, row_off + width * 4)
        if row_end > row_off:
            chunks.extend(raw[row_off:row_end])
    return hash(bytes(chunks))

class _SurfaceProxy(object):
    """Cached widget metrics captured before grab() can invalidate wrappers."""

    def __init__(self, width, height, font):
        self._width = float(width)
        self._height = float(height)
        self._font = font

    def width(self):
        return self._width

    def height(self):
        return self._height

    def font(self):
        return self._font


class FCurveViewTransformCache(object):
    """Runtime-owned visual calibration cache and instrumentation."""

    def __init__(self):
        self.transforms = {}
        self.axes_transforms = {}
        self.font_resources = {}
        self.label_masks = {}
        self.label_bitmasks = {}
        self.expensive_capture_count = 0

    def get(self, widget, signature):
        cached = self.transforms.get(id(widget))
        if cached is not None and cached.signature == signature:
            return cached
        return None

    def put(self, widget, transform):
        self.transforms[id(widget)] = transform

    def get_by_axes(self, axes_key):
        if axes_key is None:
            return None
        return self.axes_transforms.get(axes_key)

    def put_by_axes(self, axes_key, transform):
        if axes_key is None:
            return
        if len(self.axes_transforms) >= 16:
            self.axes_transforms.clear()
        self.axes_transforms[axes_key] = transform

    def note_expensive_capture(self):
        self.expensive_capture_count += 1

    def invalidate_surface(self, widget):
        if widget is not None:
            self.transforms.pop(id(widget), None)

    def clear(self):
        self.transforms = {}
        self.axes_transforms = {}
        self.font_resources = {}
        self.label_masks = {}
        self.label_bitmasks = {}


def _qt_gui():
    try:
        from PySide6 import QtGui
    except ImportError:
        from PySide2 import QtGui
    return QtGui


def _snapshot(widget):
    QtGui = _qt_gui()
    pixmap = widget.grab()
    image = pixmap.toImage()
    if pixmap.isNull() or image.isNull():
        return None
    image_format = (
        QtGui.QImage.Format.Format_RGBA8888
        if hasattr(QtGui.QImage, "Format")
        else QtGui.QImage.Format_RGBA8888
    )
    image = image.convertToFormat(image_format)
    size = (
        int(image.sizeInBytes())
        if hasattr(image, "sizeInBytes")
        else int(image.byteCount())
    )
    bits = image.bits()
    try:
        bits.setsize(size)
    except Exception:
        pass
    raw = bytes(bits)
    if len(raw) < size:
        return None
    return image, raw, int(image.bytesPerLine())


def _median_spacing(rows):
    if len(rows) < 2:
        return None
    differences = sorted(
        float(rows[index + 1] - rows[index])
        for index in range(len(rows) - 1)
    )
    middle = len(differences) // 2
    if len(differences) % 2:
        return differences[middle]
    return (differences[middle - 1] + differences[middle]) * 0.5


def _grid_layout(snapshot):
    image, raw, bytes_per_line = snapshot
    width = int(image.width())
    height = int(image.height())
    sample_xs = list(range(60, max(61, width - 30), 12))
    if not sample_xs:
        return (), None
    major_rows = []
    all_rows = []
    minimum_score = max(3, int(len(sample_xs) * 0.8))
    for image_y in range(4, max(5, height - 34)):
        row_offset = image_y * bytes_per_line
        major_score = 0
        grid_score = 0
        for image_x in sample_xs:
            offset = row_offset + (image_x * 4)
            red = raw[offset]
            green = raw[offset + 1]
            blue = raw[offset + 2]
            if red != green or green != blue:
                continue
            if 45 <= red <= 88:
                grid_score += 1
            if 72 <= red <= 88:
                major_score += 1
        if grid_score >= minimum_score:
            if not all_rows or image_y - all_rows[-1] > 2:
                all_rows.append(image_y)
        if major_score >= minimum_score:
            if not major_rows or image_y - major_rows[-1] > 2:
                major_rows.append(image_y)
    return tuple(major_rows), _median_spacing(all_rows)


def _resolve_render_font(QtGui, font, aliased=False):
    if not aliased or font is None:
        return font
    try:
        render_font = QtGui.QFont(font)
        strategy_ns = getattr(QtGui.QFont, "StyleStrategy", QtGui.QFont)
        no_aa = getattr(strategy_ns, "NoAntialias", None)
        if no_aa is not None:
            render_font.setStyleStrategy(no_aa)
        hint_ns = getattr(QtGui.QFont, "HintingPreference", QtGui.QFont)
        default_hint = getattr(hint_ns, "PreferDefaultHinting", None)
        if default_hint is not None:
            render_font.setHintingPreference(default_hint)
        return render_font
    except Exception:
        return font


def _font_resources(font, cache, aliased=False):
    try:
        key = (font.toString(), bool(aliased))
    except Exception:
        key = (str(font), bool(aliased))
    cached = cache.font_resources.get(key)
    if cached is not None:
        return cached
    QtGui = _qt_gui()
    render_font = _resolve_render_font(QtGui, font, aliased=aliased)
    image_format = (
        QtGui.QImage.Format.Format_RGBA8888
        if hasattr(QtGui.QImage, "Format")
        else QtGui.QImage.Format_RGBA8888
    )
    metrics = QtGui.QFontMetrics(render_font)
    glyph_masks = {}
    for character in "-0123456789.":
        image = QtGui.QImage(12, AXIS_LABEL_HEIGHT, image_format)
        image.fill(QtGui.QColor(41, 41, 41))
        painter = QtGui.QPainter(image)
        painter.setFont(render_font)
        painter.setPen(QtGui.QColor(199, 199, 199))
        painter.drawText(0, AXIS_LABEL_HEIGHT, character)
        painter.end()
        glyph_masks[character] = _extract_image_red_mask(
            image,
            int(image.width()),
            AXIS_LABEL_HEIGHT,
            threshold=90,
        )
    cached = metrics, glyph_masks
    cache.font_resources[key] = cached
    return cached


def _render_label_mask(
    text,
    font,
    metrics,
    cache,
    align_right=True,
    width=None,
    aliased=False,
):
    image_width = int(width) if width is not None else AXIS_LABEL_WIDTH
    try:
        font_key = font.toString()
    except Exception:
        font_key = str(font)
    if align_right and image_width == AXIS_LABEL_WIDTH and not aliased:
        key = (font_key, text)
    else:
        key = (
            font_key,
            ("right" if align_right else "left", image_width, bool(aliased), text),
        )
    cached = cache.label_masks.get(key)
    if cached is not None:
        return cached
    QtGui = _qt_gui()
    render_font = _resolve_render_font(QtGui, font, aliased=aliased)
    image_format = (
        QtGui.QImage.Format.Format_RGBA8888
        if hasattr(QtGui.QImage, "Format")
        else QtGui.QImage.Format_RGBA8888
    )
    image = QtGui.QImage(
        image_width,
        AXIS_LABEL_HEIGHT,
        image_format,
    )
    image.fill(QtGui.QColor(41, 41, 41))
    painter = QtGui.QPainter(image)
    painter.setFont(render_font)
    painter.setPen(QtGui.QColor(199, 199, 199))
    draw_x = (
        image_width - metrics.horizontalAdvance(text)
        if align_right
        else 0
    )
    painter.drawText(
        draw_x,
        AXIS_LABEL_HEIGHT,
        text,
    )
    painter.end()
    mask = _extract_image_red_mask(
        image,
        image_width,
        AXIS_LABEL_HEIGHT,
        threshold=90,
    )
    cache.label_masks[key] = mask
    bitmasks = getattr(cache, "label_bitmasks", None)
    if isinstance(bitmasks, dict):
        bitmasks[key] = _mask_to_bits(mask)
    return mask


def _render_label_bitmask(
    text,
    font,
    metrics,
    cache,
    align_right=True,
    width=None,
    aliased=False,
):
    image_width = int(width) if width is not None else AXIS_LABEL_WIDTH
    try:
        font_key = font.toString()
    except Exception:
        font_key = str(font)
    if align_right and image_width == AXIS_LABEL_WIDTH and not aliased:
        key = (font_key, text)
    else:
        key = (
            font_key,
            ("right" if align_right else "left", image_width, bool(aliased), text),
        )
    bitmasks = getattr(cache, "label_bitmasks", None)
    if isinstance(bitmasks, dict):
        cached_bits = bitmasks.get(key)
        if cached_bits is not None:
            return cached_bits
    mask = _render_label_mask(
        text,
        font,
        metrics,
        cache,
        align_right=align_right,
        width=image_width,
        aliased=aliased,
    )
    bits = _mask_to_bits(mask)
    if isinstance(bitmasks, dict):
        bitmasks[key] = bits
    return bits


def _label_mask(text, font, metrics, cache, aliased=False):
    return _render_label_mask(
        text,
        font,
        metrics,
        cache,
        align_right=True,
        aliased=aliased,
    )


def _nearby_label_candidates(font, anchor_values, cache, aliased=False):
    metrics, _glyph_masks = _font_resources(font, cache, aliased=aliased)
    labels = set()
    for anchor in anchor_values:
        try:
            anchor = float(anchor)
        except Exception:
            continue
        if not math.isfinite(anchor):
            continue
        for exponent in range(-10, 13):
            for mantissa in (1.0, 2.0, 5.0):
                increment = mantissa * (10.0 ** exponent)
                decimals = max(0, -int(math.floor(math.log10(increment))))
                center = int(round(anchor / increment))
                for offset in range(-8, 9):
                    value = (center + offset) * increment
                    fixed = "%.*f" % (decimals, value)
                    labels.add(fixed)
                    if decimals > 0:
                        labels.add(fixed.rstrip("0").rstrip("."))
                        labels.add("%.*f" % (decimals + 1, value))
    candidates = []
    for text in labels:
        if not text or text == "-":
            continue
        if metrics.horizontalAdvance(text) > AXIS_LABEL_WIDTH:
            continue
        try:
            value = float(text)
        except Exception:
            continue
        candidates.append(
            (text, value, _label_mask(text, font, metrics, cache, aliased=aliased))
        )
    return candidates


def _mask_is_aliased(snapshot, start_x, start_y, mask):
    if not mask or len(mask) < 4:
        return False
    image, raw, bytes_per_line = snapshot
    img_w = int(image.width())
    img_h = int(image.height())
    raw_len = len(raw)
    if raw_len <= 0 or bytes_per_line <= 0:
        return False
    bright = 0
    total = 0
    for local_x, local_y in mask:
        sample_x = int(start_x) + int(local_x)
        sample_y = int(start_y) + int(local_y)
        if sample_x < 0 or sample_x >= img_w or sample_y < 0 or sample_y >= img_h:
            continue
        offset = (sample_y * bytes_per_line) + (sample_x * 4)
        if offset + 2 >= raw_len:
            continue
        total += 1
        if raw[offset] >= 175:
            bright += 1
    return total >= 4 and (float(bright) / float(total)) >= 0.85


def _trim_x_label_mask(mask, min_gap=4, max_lead=10):
    if not mask:
        return set()
    xs = sorted({point[0] for point in mask})
    if xs[0] > max_lead:
        return set()
    for idx in range(len(xs) - 1):
        if xs[idx + 1] - xs[idx] > min_gap:
            cutoff = xs[idx]
            return {point for point in mask if point[0] <= cutoff}
    return mask


def _extract_greyscale_mask(snapshot, start_x, start_y, max_width, max_height, x_limit=None):
    image, raw, bytes_per_line = snapshot
    img_w = int(image.width())
    img_h = int(image.height())
    raw_len = len(raw)
    if raw_len <= 0 or bytes_per_line <= 0:
        return set()
    end_x = img_w if x_limit is None else min(img_w, int(x_limit))
    mask = set()
    for local_y in range(max_height):
        sample_y = int(start_y) + local_y
        if sample_y < 0 or sample_y >= img_h:
            continue
        row_offset = sample_y * bytes_per_line
        for local_x in range(max_width):
            sample_x = int(start_x) + local_x
            if sample_x < 0 or sample_x >= end_x:
                continue
            offset = row_offset + (sample_x * 4)
            if offset + 2 >= raw_len:
                continue
            red = raw[offset]
            green = raw[offset + 1]
            blue = raw[offset + 2]
            if (
                red > 90
                and abs(red - green) <= 3
                and abs(green - blue) <= 3
            ):
                mask.add((local_x, local_y))
    return mask


def _axis_row_mask(snapshot, image_y):
    return _extract_greyscale_mask(
        snapshot,
        0,
        int(image_y) - 3,
        AXIS_LABEL_WIDTH,
        AXIS_LABEL_HEIGHT,
    )


def _row_candidates(snapshot, rows, widget, anchors, cache):
    actuals = [_axis_row_mask(snapshot, image_y) for image_y in rows]
    aliased = any(
        _mask_is_aliased(snapshot, 0, int(image_y) - 3, actual)
        for image_y, actual in zip(rows, actuals)
        if actual
    )
    labels = _nearby_label_candidates(
        widget.font(),
        anchors,
        cache,
        aliased=aliased,
    )
    result = []
    for actual in actuals:
        scored = []
        for text, value, candidate in labels:
            union = actual | candidate
            score = float(len(actual ^ candidate)) / max(
                1.0,
                float(len(union)),
            )
            if score <= OCR_MAX_SCORE:
                scored.append((score, value, text))
        result.append(sorted(scored)[:24])
    return result


def _zero_axis_row(snapshot):
    """Detect the blue horizontal 0-axis row if visible inside the plot."""
    image, raw, bytes_per_line = snapshot
    if not raw or bytes_per_line <= 0:
        return None
    width = int(image.width())
    height = int(image.height())
    raw_len = len(raw)
    sample_xs = list(range(60, max(61, width - 30), 12))
    if not sample_xs:
        return None
    minimum_score = max(3, int(len(sample_xs) * 0.8))
    best = None
    for image_y in range(4, max(5, height - 34)):
        row_offset = image_y * bytes_per_line
        if row_offset + ((sample_xs[-1] * 4) + 2) >= raw_len:
            continue
        score = 0
        for image_x in sample_xs:
            offset = row_offset + (image_x * 4)
            red = raw[offset]
            green = raw[offset + 1]
            blue = raw[offset + 2]
            if blue >= 140 and blue - max(red, green) >= 40:
                score += 1
        if score >= minimum_score:
            if best is None or score > best[0]:
                best = (score, image_y)
    return None if best is None else best[1]


def _direct_row_candidates(snapshot, rows, font, cache):
    """Read numeric axis row labels directly by right-to-left glyph matching."""
    actuals = [_axis_row_mask(snapshot, image_y) for image_y in rows]
    aliased = any(
        _mask_is_aliased(snapshot, 0, int(image_y) - 3, actual)
        for image_y, actual in zip(rows, actuals)
        if actual
    )
    metrics, glyph_masks = _font_resources(font, cache, aliased=aliased)
    glyph_bits = {ch: _mask_to_bits(mask) for ch, mask in glyph_masks.items()}
    adv_cache = {}

    def _adv(text):
        val = adv_cache.get(text)
        if val is None:
            val = int(metrics.horizontalAdvance(text))
            adv_cache[text] = val
        return val

    result = []
    for actual in actuals:
        if not actual:
            result.append([])
            continue
        actual_bits = _mask_to_bits(actual)
        min_actual_x = min(point[0] for point in actual)
        beam = [("", AXIS_LABEL_WIDTH, 0)]
        completed_best = {}
        for _step in range(9):
            next_beam = []
            for suffix, prev_left_x, _err in beam:
                if suffix.startswith("-"):
                    continue
                for ch in "0123456789.-":
                    if ch == ".":
                        if not suffix or not suffix.isdigit():
                            continue
                    elif ch == "-":
                        if not suffix or suffix.startswith("."):
                            continue
                    candidate_text = ch + suffix
                    advance = _adv(candidate_text)
                    left_x = AXIS_LABEL_WIDTH - advance
                    if left_x < 0 or advance <= 0 or left_x >= prev_left_x:
                        continue
                    width_cols = prev_left_x - left_x
                    shift = left_x * AXIS_LABEL_HEIGHT
                    slice_mask = ((1 << (width_cols * AXIS_LABEL_HEIGHT)) - 1) << shift
                    slice_actual = actual_bits & slice_mask
                    slice_cand = (glyph_bits[ch] << shift) & slice_mask
                    total_err = _err + _bit_count(slice_actual ^ slice_cand)
                    if (
                        candidate_text != "-"
                        and not candidate_text.startswith(".")
                        and not candidate_text.startswith("-.")
                        and left_x <= min_actual_x + 5
                    ):
                        prev_best = completed_best.get(candidate_text)
                        if prev_best is None or total_err < prev_best:
                            completed_best[candidate_text] = total_err
                    if left_x > max(0, min_actual_x - 4):
                        next_beam.append((candidate_text, left_x, total_err))
            if not next_beam:
                break
            next_beam.sort(key=lambda item: (item[2], -len(item[0])))
            beam = next_beam[:10]

        completed = {}
        ranked = sorted(
            completed_best.items(),
            key=lambda item: (item[1], -len(item[0]), item[0]),
        )[:32]
        best_full = 1.0
        best_approx = ranked[0][1] if ranked else 0
        for rank_idx, (candidate_text, approx_err) in enumerate(ranked):
            if rank_idx >= 12 and best_full <= 0.08 and approx_err > best_approx + 8:
                break
            cand_bits = _render_label_bitmask(
                candidate_text,
                font,
                metrics,
                cache,
                align_right=True,
                width=AXIS_LABEL_WIDTH,
                aliased=aliased,
            )
            union_cnt = _bit_count(actual_bits | cand_bits)
            full_score = float(_bit_count(actual_bits ^ cand_bits)) / max(
                1.0, float(union_cnt)
            )
            if full_score < best_full:
                best_full = full_score
            if full_score <= OCR_MAX_SCORE:
                try:
                    val = float(candidate_text)
                except Exception:
                    val = None
                if val is not None and math.isfinite(val):
                    existing = completed.get(candidate_text)
                    if existing is None or full_score < existing[0]:
                        completed[candidate_text] = (
                            full_score,
                            val,
                            candidate_text,
                        )
        result.append(sorted(completed.values())[:24])
    return result


def _rescore_direct_hypotheses(
    snapshot,
    rows,
    font,
    candidates,
    hypotheses,
    cache,
):
    """Score top hypotheses across all visible rows to avoid beam-prune misses."""
    if not hypotheses or len(rows) < 3:
        return hypotheses
    spacing = _median_spacing(rows)
    if spacing is None or spacing <= 0.0:
        return hypotheses
    actual_masks = [_axis_row_mask(snapshot, image_y) for image_y in rows]
    aliased = any(
        _mask_is_aliased(snapshot, 0, int(image_y) - 3, actual)
        for image_y, actual in zip(rows, actual_masks)
        if actual
    )
    metrics, _glyph_masks = _font_resources(font, cache, aliased=aliased)
    non_empty = sum(1 for mask in actual_masks if mask)
    if non_empty < 3:
        return hypotheses

    # Select distinct cadence-friendly or top-supported candidate grids to verify across all rows
    seen_grids = set()
    to_check = []
    for hyp in sorted(
        hypotheses,
        key=lambda item: (
            -item[0],
            round(_grid_increment_error(item[2], rows) or 99.0, 2),
            item[1],
        ),
    ):
        vpp = float(hyp[2])
        y0 = float(hyp[3])
        increment = vpp * float(spacing)
        exp_key = int(math.floor(math.log10(max(1e-9, increment))))
        sig = (exp_key, round(increment / (10.0 ** exp_key), 1), round(y0, 2))
        if sig in seen_grids:
            continue
        seen_grids.add(sig)
        to_check.append((vpp, y0, increment))
        if len(to_check) >= 16:
            break

    refined = list(hypotheses)
    actual_bits_list = [
        _mask_to_bits(mask) if mask else 0 for mask in actual_masks
    ]
    for vpp, y0, increment in to_check:
        matches = []
        for row_y, actual, actual_bits in zip(rows, actual_masks, actual_bits_list):
            if not actual:
                continue
            predicted = y0 - (float(row_y) * vpp)
            best_row = None
            for text in _axis_label_texts(predicted, increment):
                if metrics.horizontalAdvance(text) > AXIS_LABEL_WIDTH:
                    continue
                cand_bits = _render_label_bitmask(
                    text,
                    font,
                    metrics,
                    cache,
                    align_right=True,
                    width=AXIS_LABEL_WIDTH,
                    aliased=aliased,
                )
                union_cnt = _bit_count(actual_bits | cand_bits)
                score = float(_bit_count(actual_bits ^ cand_bits)) / max(
                    1.0,
                    float(union_cnt),
                )
                if score <= OCR_MAX_SCORE:
                    if best_row is None or score < best_row[0]:
                        best_row = (score, predicted, text)
            if best_row is not None:
                matches.append((row_y, best_row))
        if len(matches) >= 2:
            fit = _linear_fit(
                [float(item[0]) for item in matches],
                [float(item[1][1]) for item in matches],
            )
            if fit is not None and fit[0] < -1e-12:
                avg_score = sum(item[1][0] for item in matches) / float(
                    len(matches)
                )
                refined.append((len(matches), avg_score, -fit[0], fit[1]))
    return refined


def _grid_unit_spacing(coords):
    """Find the base grid spacing even when one line is occluded."""
    if len(coords) < 2:
        return None
    diffs = [
        float(coords[idx + 1] - coords[idx])
        for idx in range(len(coords) - 1)
        if coords[idx + 1] - coords[idx] >= 12
    ]
    if not diffs:
        return _median_spacing(coords)
    min_diff = min(diffs)
    base = [diff for diff in diffs if diff <= min_diff * 1.35]
    return sum(base) / float(len(base))


def _time_grid_columns(snapshot, width, height):
    """Detect vertical major time-grid columns using plot lines and bottom ruler ticks."""
    image, raw, bytes_per_line = snapshot
    raw_len = len(raw)
    if raw_len <= 0 or bytes_per_line <= 0:
        return ()
    img_w = int(image.width())
    img_h = int(image.height())
    scale_x = float(img_w) / max(1.0, float(width))
    scale_y = float(img_h) / max(1.0, float(height))
    x_start = max(42, int(round(48.0 * scale_x)))
    x_end = min(img_w - 2, img_w - max(16, int(round(20.0 * scale_x))))
    y_end = max(12, img_h - max(36, int(round(40.0 * scale_y))))
    sample_ys = list(
        range(
            max(4, int(round(8.0 * scale_y))),
            y_end,
            max(6, int(round(10.0 * scale_y))),
        )
    )
    if len(sample_ys) < 3 or x_end <= x_start:
        return ()
    min_plot_score = max(3, int(len(sample_ys) * 0.75))
    tick_ys = [
        max(0, min(img_h - 1, img_h - int(round(offset * scale_y))))
        for offset in (33.0, 32.0, 21.0, 20.0)
    ]
    cols = []
    for image_x in range(x_start, x_end):
        plot_score = 0
        for sample_y in sample_ys:
            offset = (sample_y * bytes_per_line) + (image_x * 4)
            if offset + 2 >= raw_len:
                continue
            red = raw[offset]
            green = raw[offset + 1]
            blue = raw[offset + 2]
            if (
                72 <= red <= 88
                and abs(red - green) <= 3
                and abs(green - blue) <= 3
            ):
                plot_score += 1
        if plot_score < min_plot_score:
            continue
        tick_score = 0
        for tick_y in tick_ys:
            offset = (tick_y * bytes_per_line) + (image_x * 4)
            if offset + 2 >= raw_len:
                continue
            red = raw[offset]
            green = raw[offset + 1]
            blue = raw[offset + 2]
            if (
                red > 95
                and abs(red - green) <= 3
                and abs(green - blue) <= 3
            ):
                tick_score += 1
        if tick_score >= 2:
            if not cols or image_x - cols[-1] > 2:
                cols.append(image_x)
    return tuple(cols)


def _direct_x_candidates(snapshot, cols, font, cache, scale_x=1.0, scale_y=1.0):
    """Read bottom time-ruler frame labels via left-to-right glyph beam search."""
    image, _raw, _bpl = snapshot
    ruler_top = int(image.height()) - int(round(31.0 * scale_y))
    x_limit = int(image.width()) - max(18, int(round(22.0 * scale_x)))
    text_offset = max(4, int(round(5.0 * scale_x)))
    min_gap = max(4, int(round(4.0 * scale_x)))
    max_lead = max(10, int(round(10.0 * scale_x)))

    raw_masks = []
    for col_x in cols:
        start_x = int(col_x) + text_offset
        available_width = x_limit - start_x
        if available_width <= 4:
            raw_masks.append((start_x, set(), True))
            continue
        raw_actual = _extract_greyscale_mask(
            snapshot,
            start_x,
            ruler_top,
            X_AXIS_LABEL_WIDTH,
            AXIS_LABEL_HEIGHT,
            x_limit=x_limit,
        )
        actual = _trim_x_label_mask(raw_actual, min_gap=min_gap, max_lead=max_lead)
        max_raw_x = max((point[0] for point in actual), default=-1)
        is_clipped = (
            available_width < X_AXIS_LABEL_WIDTH
            and max_raw_x >= available_width - 3
        )
        raw_masks.append((start_x, actual, is_clipped))

    aliased = any(
        _mask_is_aliased(snapshot, start_x, ruler_top, actual)
        for start_x, actual, is_clipped in raw_masks
        if actual and not is_clipped
    ) or any(
        _mask_is_aliased(snapshot, start_x, ruler_top, actual)
        for start_x, actual, _is_clipped in raw_masks
        if actual
    )
    metrics, glyph_masks = _font_resources(font, cache, aliased=aliased)
    glyph_bits = {ch: _mask_to_bits(mask) for ch, mask in glyph_masks.items()}
    adv_cache = {}

    def _adv(text):
        val = adv_cache.get(text)
        if val is None:
            val = int(metrics.horizontalAdvance(text))
            adv_cache[text] = val
        return val

    unclipped_count = sum(
        1
        for _sx, actual, is_clipped in raw_masks
        if actual and not is_clipped
    )
    result = []
    for _start_x, actual, is_clipped in raw_masks:
        if not actual or (is_clipped and unclipped_count >= 2):
            result.append([])
            continue
        actual_bits = _mask_to_bits(actual)
        max_actual_x = max(point[0] for point in actual)
        beam = [("", 0, 0)]
        completed_best = {}
        for _step in range(12):
            next_beam = []
            for prefix, prev_adv, _err in beam:
                for ch in "-0123456789.":
                    if ch == "-":
                        if prefix:
                            continue
                    elif ch == ".":
                        if not prefix or prefix == "-" or "." in prefix:
                            continue
                    elif prefix in ("0", "-0") and ch != ".":
                        continue
                    candidate_text = prefix + ch
                    advance = _adv(candidate_text)
                    if advance <= prev_adv or advance > X_AXIS_LABEL_WIDTH:
                        continue
                    width_cols = advance - prev_adv
                    shift = prev_adv * AXIS_LABEL_HEIGHT
                    slice_mask = ((1 << (width_cols * AXIS_LABEL_HEIGHT)) - 1) << shift
                    slice_actual = actual_bits & slice_mask
                    slice_cand = (glyph_bits[ch] << shift) & slice_mask
                    total_err = _err + _bit_count(slice_actual ^ slice_cand)
                    if (
                        candidate_text not in ("-", ".")
                        and not candidate_text.endswith(".")
                        and advance >= max_actual_x - 5
                    ):
                        prev_err = completed_best.get(candidate_text)
                        if prev_err is None or total_err < prev_err:
                            completed_best[candidate_text] = total_err
                    if advance <= min(X_AXIS_LABEL_WIDTH, max_actual_x + 4):
                        next_beam.append((candidate_text, advance, total_err))
            if not next_beam:
                break
            next_beam.sort(key=lambda item: (item[2], -len(item[0])))
            beam = next_beam[:8]

        completed = {}
        ranked = sorted(
            completed_best.items(),
            key=lambda item: (item[1], -len(item[0]), item[0]),
        )[:32]
        best_full = 1.0
        best_approx = ranked[0][1] if ranked else 0
        for rank_idx, (candidate_text, approx_err) in enumerate(ranked):
            if rank_idx >= 12 and best_full <= 0.08 and approx_err > best_approx + 8:
                break
            cand_bits = _render_label_bitmask(
                candidate_text,
                font,
                metrics,
                cache,
                align_right=False,
                width=X_AXIS_LABEL_WIDTH,
                aliased=aliased,
            )
            union_cnt = _bit_count(actual_bits | cand_bits)
            full_score = float(_bit_count(actual_bits ^ cand_bits)) / max(
                1.0, float(union_cnt)
            )
            if full_score < best_full:
                best_full = full_score
            if full_score <= OCR_MAX_SCORE:
                try:
                    val = float(candidate_text)
                except Exception:
                    val = None
                if val is not None and math.isfinite(val):
                    existing = completed.get(candidate_text)
                    if existing is None or full_score < existing[0]:
                        completed[candidate_text] = (
                            full_score,
                            val,
                            candidate_text,
                        )
        result.append(sorted(completed.values())[:24])
    return result


def _prepare_value_index(candidates):
    """Pre-sort per-slot candidates by numeric value for O(log K) tolerance lookup."""
    indexed = []
    for slot in candidates:
        ordered = sorted(slot, key=lambda item: item[1])
        vals = [item[1] for item in ordered]
        indexed.append((vals, ordered))
    return indexed


def _best_candidate_near(vals, ordered, predicted, tolerance):
    if not vals:
        return None
    lo = bisect.bisect_left(vals, predicted - tolerance)
    hi = bisect.bisect_right(vals, predicted + tolerance)
    if lo >= hi:
        return None
    best = ordered[lo]
    for idx in range(lo + 1, hi):
        cand = ordered[idx]
        if cand < best:
            best = cand
    return best


def _anchor_pair_indices(count, max_anchors=10):
    if count <= max_anchors:
        return list(range(count))
    return [
        min(count - 1, int(round(i * (count - 1) / float(max_anchors - 1))))
        for i in range(max_anchors)
    ]


def _x_axis_hypotheses(cols, candidates):
    """Build monotonic left-to-right frame-per-pixel hypotheses from ruler OCR."""
    spacing = _grid_unit_spacing(cols)
    if spacing is None or spacing <= 0.0:
        return ()
    inv_spacing = 1.0 / float(spacing)
    n_cols = len(cols)
    non_empty = sum(1 for slot in candidates if slot)
    if non_empty < 2:
        return ()
    indexed = _prepare_value_index(candidates)
    rel_steps = [
        [int(round(float(cols[j] - cols[i]) * inv_spacing)) for j in range(n_cols)]
        for i in range(n_cols)
    ]
    anchor_indices = _anchor_pair_indices(n_cols, max_anchors=10)
    seen_grids = set()
    hypotheses = []

    def _run_pass(max_cands, pair_indices):
        best_strong = False
        for pos_a in range(len(pair_indices)):
            first_index = pair_indices[pos_a]
            first_slot = candidates[first_index]
            if not first_slot:
                continue
            first_pool = first_slot if max_cands is None else first_slot[:max_cands]
            steps_from_first = rel_steps[first_index]
            col_0_step = steps_from_first[0]
            for pos_b in range(pos_a + 1, len(pair_indices)):
                second_index = pair_indices[pos_b]
                second_slot = candidates[second_index]
                if not second_slot:
                    continue
                second_pool = second_slot if max_cands is None else second_slot[:max_cands]
                step_count = max(1, steps_from_first[second_index])
                inv_step = 1.0 / float(step_count)
                for first in first_pool:
                    f_val = first[1]
                    for second in second_pool:
                        grid_increment = (second[1] - f_val) * inv_step
                        if grid_increment <= 0.0:
                            continue
                        origin_val = f_val + (col_0_step * grid_increment)
                        grid_key = (round(grid_increment, 5), round(origin_val, 4))
                        if grid_key in seen_grids:
                            continue
                        seen_grids.add(grid_key)
                        matches = []
                        tol_inc = abs(grid_increment) * 0.05
                        for col_index in range(n_cols):
                            vals, ordered = indexed[col_index]
                            if not vals:
                                continue
                            predicted = f_val + (steps_from_first[col_index] * grid_increment)
                            tolerance = max(tol_inc, abs(predicted) * 0.000001, 1e-9)
                            hit = _best_candidate_near(vals, ordered, predicted, tolerance)
                            if hit is not None:
                                matches.append((cols[col_index], hit))
                        m_len = len(matches)
                        if m_len < 2:
                            continue
                        fit = _linear_fit(
                            [float(item[0]) for item in matches],
                            [float(item[1][1]) for item in matches],
                        )
                        if fit is None or fit[0] <= 1e-12:
                            continue
                        avg_score = sum(item[1][0] for item in matches) / float(m_len)
                        hypotheses.append((m_len, avg_score, fit[0], fit[1]))
                        if m_len >= max(2, non_empty - 1) and avg_score <= 0.25:
                            best_strong = True
        return best_strong

    if not _run_pass(8, anchor_indices):
        _run_pass(None, list(range(n_cols)))
    return tuple(hypotheses)


def _x_axis_time_span(snapshot, width, height, font, cache):
    """Calibrate (frames_per_image_px, frame_at_origin) directly from X-ruler pixels."""
    if font is None or cache is None:
        return None
    cols = _time_grid_columns(snapshot, width, height)
    if len(cols) < 2:
        return None
    image = snapshot[0]
    scale_x = float(image.width()) / max(1.0, float(width))
    scale_y = float(image.height()) / max(1.0, float(height))
    candidates = _direct_x_candidates(
        snapshot,
        cols,
        font,
        cache,
        scale_x=scale_x,
        scale_y=scale_y,
    )
    hypotheses = _x_axis_hypotheses(cols, candidates)
    if not hypotheses:
        return None
    best = min(
        hypotheses,
        key=lambda item: (-item[0], round(float(item[1]), 4), item[2], item[3]),
    )
    if best[1] > OCR_MAX_SCORE:
        return None
    return best[2], best[3]


def _guide_alignment_error(
    anchors,
    guide_y,
    value_per_image_pixel,
    value_at_image_origin,
):
    if guide_y is None or value_per_image_pixel <= 0.0:
        return None
    errors = []
    for anchor in anchors:
        try:
            anchor = float(anchor)
        except Exception:
            continue
        if not math.isfinite(anchor):
            continue
        predicted_y = (
            float(value_at_image_origin) - anchor
        ) / float(value_per_image_pixel)
        if math.isfinite(predicted_y):
            errors.append(abs(predicted_y - float(guide_y)))
    return min(errors) if errors else None


def _guide_rows_alignment_error(
    anchors,
    guide_rows,
    value_per_image_pixel,
    value_at_image_origin,
):
    if not guide_rows or value_per_image_pixel <= 0.0:
        return None
    predicted = []
    for anchor in anchors:
        try:
            anchor = float(anchor)
        except Exception:
            continue
        if not math.isfinite(anchor):
            continue
        image_y = (
            float(value_at_image_origin) - anchor
        ) / float(value_per_image_pixel)
        if math.isfinite(image_y):
            predicted.append(image_y)
    predicted.sort()
    unique_predicted = []
    for image_y in predicted:
        if not unique_predicted or abs(image_y - unique_predicted[-1]) > 2.0:
            unique_predicted.append(image_y)
    guides = sorted(float(image_y) for image_y in guide_rows)
    if not unique_predicted or not guides:
        return None
    smaller, larger = (
        (unique_predicted, guides)
        if len(unique_predicted) <= len(guides)
        else (guides, unique_predicted)
    )
    best = None
    for subset in itertools.combinations(larger, len(smaller)):
        error = sum(
            abs(first - second)
            for first, second in zip(smaller, subset)
        ) / float(len(smaller))
        if best is None or error < best:
            best = error
    return best


def _axis_label_texts(value, increment):
    decimals = max(
        0,
        -int(math.floor(math.log10(float(increment)))),
    )
    fixed = "%.*f" % (decimals, float(value))
    texts = {fixed}
    if decimals > 0:
        texts.add(fixed.rstrip("0").rstrip("."))
        texts.add("%.*f" % (decimals + 1, float(value)))
    return tuple(text for text in texts if text and text != "-")


def _guided_axis_scale(snapshot, rows, widget, anchors, cache, guide_y):
    spacing = _median_spacing(rows)
    if (
        guide_y is None
        or spacing is None
        or spacing <= 0.0
        or not anchors
    ):
        return None
    actuals = [_axis_row_mask(snapshot, image_y) for image_y in rows]
    aliased = any(
        _mask_is_aliased(snapshot, 0, int(image_y) - 3, actual)
        for image_y, actual in zip(rows, actuals)
        if actual
    )
    metrics, _glyph_masks = _font_resources(
        widget.font(),
        cache,
        aliased=aliased,
    )
    actual_masks = actuals
    best = None
    for anchor in anchors:
        try:
            anchor = float(anchor)
        except Exception:
            continue
        if not math.isfinite(anchor):
            continue
        for exponent in range(-10, 13):
            for mantissa in (1.0, 2.0, 5.0):
                increment = mantissa * (10.0 ** exponent)
                value_per_image_pixel = increment / float(spacing)
                value_at_image_origin = (
                    anchor
                    + (float(guide_y) * value_per_image_pixel)
                )
                scores = []
                for image_y, actual in zip(rows, actual_masks):
                    predicted = value_at_image_origin - (
                        float(image_y) * value_per_image_pixel
                    )
                    label_scores = []
                    for text in _axis_label_texts(predicted, increment):
                        if metrics.horizontalAdvance(text) > AXIS_LABEL_WIDTH:
                            continue
                        candidate = _label_mask(
                            text,
                            widget.font(),
                            metrics,
                            cache,
                            aliased=aliased,
                        )
                        union = actual | candidate
                        label_scores.append(
                            float(len(actual ^ candidate))
                            / max(1.0, float(len(union)))
                        )
                    if label_scores:
                        scores.append(min(label_scores))
                if len(scores) < 2:
                    continue
                scores.sort()
                retained = scores[:max(2, len(scores) - 1)]
                average_score = sum(retained) / float(len(retained))
                candidate = (
                    average_score,
                    value_per_image_pixel,
                    value_at_image_origin,
                )
                if best is None or candidate < best:
                    best = candidate
    if best is None or best[0] > OCR_MAX_SCORE:
        return None
    return best[1], best[2]


def _grid_increment_error(value_per_image_pixel, rows):
    """Measure distance from MotionBuilder's 1/2/5 major-grid cadence."""
    spacing = _median_spacing(rows)
    increment = abs(float(value_per_image_pixel) * float(spacing or 0.0))
    if increment <= 0.0 or not math.isfinite(increment):
        return None
    exponent = math.floor(math.log10(increment))
    normalized = increment / (10.0 ** exponent)
    return min(
        abs(normalized - mantissa) / mantissa
        for mantissa in (1.0, 2.0, 5.0, 10.0)
    )


def _multi_key_guide_scale(anchors, guide_rows, rows):
    """Derive graph scale/origin from selected-value bounding guides."""
    values = sorted(
        set(
            float(anchor)
            for anchor in anchors
            if math.isfinite(float(anchor))
        )
    )
    guides = sorted(set(float(image_y) for image_y in guide_rows))
    if len(values) < 2 or len(guides) < 2:
        return None
    top = guides[0]
    bottom = guides[-1]
    pixel_span = bottom - top
    value_span = values[-1] - values[0]
    if pixel_span < 4.0 or value_span <= 0.000000000001:
        return None
    value_per_image_pixel = value_span / pixel_span
    cadence_error = _grid_increment_error(value_per_image_pixel, rows)
    if (
        cadence_error is None
        or cadence_error > GRID_INCREMENT_RELATIVE_TOLERANCE
    ):
        return None
    value_at_image_origin = values[-1] + (
        top * value_per_image_pixel
    )
    return value_per_image_pixel, value_at_image_origin


def _select_axis_hypothesis(
    hypotheses,
    anchors,
    guide_y,
    rows,
    guide_rows=None,
):
    hypotheses = tuple(hypotheses)
    maximum_matches = max(item[0] for item in hypotheses)
    supported = tuple(
        hypothesis
        for hypothesis in hypotheses
        if hypothesis[0] >= max(2, maximum_matches - 1)
    )
    cadence_aligned = []
    for hypothesis in supported:
        cadence_error = _grid_increment_error(hypothesis[2], rows)
        if (
            cadence_error is not None
            and cadence_error <= GRID_INCREMENT_RELATIVE_TOLERANCE
        ):
            cadence_aligned.append(hypothesis)
    cadence_aligned = tuple(cadence_aligned)
    if cadence_aligned:
        hypotheses = cadence_aligned

    def cadence_rank(hypothesis):
        error = _grid_increment_error(hypothesis[2], rows)
        if error is None:
            return float("inf")
        return round(float(error), 4)

    if guide_rows and anchors:
        tolerance = max(
            3.0,
            float(_median_spacing(rows) or 0.0) * 0.15,
        )
        row_aligned = []
        maximum_matches = max(item[0] for item in hypotheses)
        for hypothesis in hypotheses:
            if hypothesis[0] < max(2, maximum_matches - 1):
                continue
            alignment_error = _guide_rows_alignment_error(
                anchors,
                guide_rows,
                hypothesis[2],
                hypothesis[3],
            )
            if (
                alignment_error is not None
                and alignment_error <= tolerance
            ):
                row_aligned.append((alignment_error, hypothesis))
        if row_aligned:
            return min(
                row_aligned,
                key=lambda item: (
                    -item[1][0],
                    item[0],
                    cadence_rank(item[1]),
                    item[1][1],
                    item[1][2],
                    item[1][3],
                ),
            )[1]

    best = min(
        hypotheses,
        key=lambda item: (
            -item[0],
            cadence_rank(item),
            item[1],
            item[2],
            item[3],
        ),
    )
    if guide_y is None or not anchors:
        return best
    maximum_matches = max(item[0] for item in hypotheses)
    tolerance = max(
        3.0,
        float(_median_spacing(rows) or 0.0) * 0.15,
    )
    aligned = []
    for hypothesis in hypotheses:
        if hypothesis[0] < max(2, maximum_matches - 1):
            continue
        alignment_error = _guide_alignment_error(
            anchors,
            guide_y,
            hypothesis[2],
            hypothesis[3],
        )
        if alignment_error is not None and alignment_error <= tolerance:
            aligned.append((alignment_error, hypothesis))
    if not aligned:
        return best
    return min(
        aligned,
        key=lambda item: (
            -item[1][0],
            item[0],
            cadence_rank(item[1]),
            item[1][1],
            item[1][2],
            item[1][3],
        ),
    )[1]


def _axis_hypotheses(rows, candidates):
    """Build value-axis fits from logical major-grid steps.

    Qt rasterization makes evenly spaced graph rows alternate between nearby
    integer pixel gaps (for example 42/43 pixels).  Treating one pair's raw
    pixel distance as exact makes the predicted labels drift at later rows and
    can give a coherent OCR misread more matches than the real scale.  Match
    labels by rounded major-grid steps first, then fit the matched values back
    to their physical image rows.
    """
    spacing = _median_spacing(rows)
    if spacing is None or spacing <= 0.0:
        return []
    inv_spacing = 1.0 / float(spacing)
    n_rows = len(rows)
    non_empty = sum(1 for slot in candidates if slot)
    if non_empty < 2:
        return []
    indexed = _prepare_value_index(candidates)
    rel_steps = [
        [int(round(float(rows[j] - rows[i]) * inv_spacing)) for j in range(n_rows)]
        for i in range(n_rows)
    ]
    anchor_indices = _anchor_pair_indices(n_rows, max_anchors=10)
    seen_grids = set()
    hypotheses = []

    def _run_pass(max_cands, pair_indices):
        best_strong = False
        for pos_a in range(len(pair_indices) - 1):
            first_index = pair_indices[pos_a]
            first_slot = candidates[first_index]
            if not first_slot:
                continue
            first_pool = first_slot if max_cands is None else first_slot[:max_cands]
            steps_from_first = rel_steps[first_index]
            row_0_step = steps_from_first[0]
            for pos_b in range(pos_a + 1, len(pair_indices)):
                second_index = pair_indices[pos_b]
                second_slot = candidates[second_index]
                if not second_slot:
                    continue
                second_pool = second_slot if max_cands is None else second_slot[:max_cands]
                step_count = max(1, steps_from_first[second_index])
                inv_step = 1.0 / float(step_count)
                for first in first_pool:
                    f_val = first[1]
                    for second in second_pool:
                        grid_increment = (f_val - second[1]) * inv_step
                        if grid_increment <= 0.0:
                            continue
                        origin_val = f_val - (row_0_step * grid_increment)
                        grid_key = (round(grid_increment, 6), round(origin_val, 5))
                        if grid_key in seen_grids:
                            continue
                        seen_grids.add(grid_key)
                        matches = []
                        tol_inc = abs(grid_increment) * 0.05
                        for row_index in range(n_rows):
                            vals, ordered = indexed[row_index]
                            if not vals:
                                continue
                            predicted = f_val - (steps_from_first[row_index] * grid_increment)
                            tolerance = max(tol_inc, abs(predicted) * 0.000001, 0.000000000001)
                            hit = _best_candidate_near(vals, ordered, predicted, tolerance)
                            if hit is not None:
                                matches.append((rows[row_index], hit))
                        m_len = len(matches)
                        if m_len < 2:
                            continue
                        fit = _linear_fit(
                            [float(item[0]) for item in matches],
                            [float(item[1][1]) for item in matches],
                        )
                        if fit is None or fit[0] >= -0.000000000001:
                            continue
                        score = sum(item[1][0] for item in matches) / float(m_len)
                        vpp = -fit[0]
                        hypotheses.append((m_len, score, vpp, fit[1]))
                        if m_len >= max(2, non_empty - 1) and score <= 0.25:
                            cad_err = _grid_increment_error(vpp, rows)
                            if cad_err is not None and cad_err <= GRID_INCREMENT_RELATIVE_TOLERANCE:
                                best_strong = True
        return best_strong

    if not _run_pass(8, anchor_indices):
        _run_pass(None, list(range(n_rows)))
    return hypotheses


def _inject_zero_axis_row(snapshot, rows):
    zero_y = _zero_axis_row(snapshot)
    if zero_y is None:
        return rows, None
    zero_y = int(zero_y)
    if any(abs(zero_y - int(row_y)) < 6 for row_y in rows):
        return rows, zero_y
    combined = tuple(sorted(list(int(row_y) for row_y in rows) + [zero_y]))
    return combined, zero_y


def _merge_zero_candidate(effective_rows, candidates, zero_y):
    if zero_y is None:
        return candidates
    merged = list(candidates)
    for idx, row_y in enumerate(effective_rows):
        if int(row_y) == int(zero_y):
            row_list = list(merged[idx])
            if not any(abs(float(val)) <= 1e-9 for _s, val, _t in row_list):
                row_list.insert(0, (0.0, 0.0, "0"))
            merged[idx] = row_list
    return merged


def _axis_scale(snapshot, rows, widget, anchors, cache, prefer_direct=False):
    effective_rows, zero_y = _inject_zero_axis_row(snapshot, rows)
    if len(effective_rows) < 2:
        return None
    if prefer_direct:
        horizontal_guides = ()
        guide = None
    else:
        horizontal_guides = _selected_horizontal_guides(snapshot, widget)
        if anchors:
            bounded = _multi_key_guide_scale(
                anchors,
                horizontal_guides,
                effective_rows,
            )
            if bounded is not None:
                return bounded
        guide = _selected_guides(snapshot, widget)
        if anchors:
            guided = _guided_axis_scale(
                snapshot,
                effective_rows,
                widget,
                anchors,
                cache,
                None if guide is None else guide[1],
            )
            if guided is not None:
                return guided
    hypotheses = ()
    if prefer_direct:
        direct_candidates = _direct_row_candidates(
            snapshot,
            effective_rows,
            widget.font(),
            cache,
        )
        direct_candidates = _merge_zero_candidate(
            effective_rows,
            direct_candidates,
            zero_y,
        )
        hypotheses = _axis_hypotheses(effective_rows, direct_candidates)
        if hypotheses:
            hypotheses = _rescore_direct_hypotheses(
                snapshot,
                effective_rows,
                widget.font(),
                direct_candidates,
                hypotheses,
                cache,
            )
        if not hypotheses and anchors:
            candidates = _row_candidates(
                snapshot,
                effective_rows,
                widget,
                anchors,
                cache,
            )
            candidates = _merge_zero_candidate(
                effective_rows,
                candidates,
                zero_y,
            )
            hypotheses = _axis_hypotheses(effective_rows, candidates)
    else:
        if anchors:
            candidates = _row_candidates(
                snapshot,
                effective_rows,
                widget,
                anchors,
                cache,
            )
            candidates = _merge_zero_candidate(
                effective_rows,
                candidates,
                zero_y,
            )
            hypotheses = _axis_hypotheses(effective_rows, candidates)
        need_direct = not hypotheses
        if hypotheses:
            best_anchor = _select_axis_hypothesis(
                hypotheses,
                anchors,
                None if guide is None else guide[1],
                effective_rows,
                horizontal_guides,
            )
            cadence_error = _grid_increment_error(
                best_anchor[2],
                effective_rows,
            )
            if (
                best_anchor[0] < len(effective_rows)
                or best_anchor[1] > 0.35
                or cadence_error is None
                or cadence_error > GRID_INCREMENT_RELATIVE_TOLERANCE
            ):
                need_direct = True
        if need_direct:
            direct_candidates = _direct_row_candidates(
                snapshot,
                effective_rows,
                widget.font(),
                cache,
            )
            direct_candidates = _merge_zero_candidate(
                effective_rows,
                direct_candidates,
                zero_y,
            )
            direct_hypotheses = _axis_hypotheses(
                effective_rows,
                direct_candidates,
            )
            if direct_hypotheses:
                direct_hypotheses = _rescore_direct_hypotheses(
                    snapshot,
                    effective_rows,
                    widget.font(),
                    direct_candidates,
                    direct_hypotheses,
                    cache,
                )
                hypotheses = tuple(hypotheses) + tuple(direct_hypotheses)
    if not hypotheses:
        return None

    best = _select_axis_hypothesis(
        hypotheses,
        anchors,
        None if guide is None else guide[1],
        effective_rows,
        horizontal_guides,
    )
    return best[2], best[3]


def _evenly_spaced(start, stop, maximum):
    count = max(0, int(stop) - int(start))
    if count <= maximum:
        return list(range(int(start), int(stop)))
    return [
        int(start) + min(
            count - 1,
            int(((index + 0.5) * count) / maximum),
        )
        for index in range(maximum)
    ]


def _selected_guides(snapshot, widget):
    image, raw, bytes_per_line = snapshot
    width = int(image.width())
    height = int(image.height())
    scale_x = float(width) / max(1.0, float(widget.width()))
    scale_y = float(height) / max(1.0, float(widget.height()))
    left = max(8, int(round(50.0 * scale_x)))
    right = max(left + 1, width - max(8, int(round(20.0 * scale_x))))
    top = max(4, int(round(4.0 * scale_y)))
    bottom = max(
        top + 1,
        height
        - max(int(round(34.0 * scale_y)), int(round(height * 0.15))),
    )
    sampled_xs = _evenly_spaced(left, right, 96)
    sampled_ys = _evenly_spaced(top, bottom, 64)
    row_scores = []
    for image_y in range(top, bottom):
        row_offset = image_y * bytes_per_line
        score = sum(
            1
            for image_x in sampled_xs
            if min(
                raw[row_offset + image_x * 4],
                raw[row_offset + image_x * 4 + 1],
                raw[row_offset + image_x * 4 + 2],
            )
            >= 200
        )
        row_scores.append((score, image_y))
    column_scores = []
    for image_x in range(left, right):
        score = sum(
            1
            for image_y in sampled_ys
            if min(
                raw[image_y * bytes_per_line + image_x * 4],
                raw[image_y * bytes_per_line + image_x * 4 + 1],
                raw[image_y * bytes_per_line + image_x * 4 + 2],
            )
            >= 200
        )
        column_scores.append((score, image_x))
    row_score, image_y = max(row_scores) if row_scores else (0, 0)
    column_score, image_x = max(column_scores) if column_scores else (0, 0)
    if row_score < max(8, int(round(len(sampled_xs) * 0.22))):
        return None
    if column_score < max(8, int(round(len(sampled_ys) * 0.35))):
        return None
    return float(image_x), float(image_y)


def _selected_horizontal_guides(snapshot, widget):
    """Return strong selected-key horizontal guide rows in image pixels."""
    image, raw, bytes_per_line = snapshot
    width = int(image.width())
    height = int(image.height())
    scale_x = float(width) / max(1.0, float(widget.width()))
    scale_y = float(height) / max(1.0, float(widget.height()))
    left = max(8, int(round(50.0 * scale_x)))
    right = max(left + 1, width - max(8, int(round(20.0 * scale_x))))
    top = max(4, int(round(4.0 * scale_y)))
    bottom = max(
        top + 1,
        height
        - max(int(round(34.0 * scale_y)), int(round(height * 0.15))),
    )
    sampled_xs = _evenly_spaced(left, right, 96)
    scores = []
    for image_y in range(top, bottom):
        row_offset = image_y * bytes_per_line
        score = 0
        for image_x in sampled_xs:
            offset = row_offset + image_x * 4
            red = raw[offset]
            green = raw[offset + 1]
            blue = raw[offset + 2]
            if (
                min(red, green, blue) >= 145
                and max(red, green, blue) - min(red, green, blue) <= 8
            ):
                score += 1
        scores.append((score, image_y))
    maximum_score = max((item[0] for item in scores), default=0)
    minimum_score = max(
        8,
        int(round(len(sampled_xs) * 0.22)),
        int(round(maximum_score * 0.5)),
    )
    peaks = []
    for score, image_y in sorted(scores, reverse=True):
        if score < minimum_score:
            break
        if any(abs(image_y - existing_y) <= 2 for existing_y in peaks):
            continue
        peaks.append(image_y)
    return tuple(sorted(peaks))


def _single_key_axis_scale(snapshot, rows, widget, snapshots, cache):
    if len(rows) != 1 or len(snapshots) != 1:
        return None
    guide = _selected_guides(snapshot, widget)
    if guide is None:
        return None
    pixel_delta = float(guide[1]) - float(rows[0])
    if abs(pixel_delta) < 4.0:
        return None
    selected_value = float(snapshots[0].original_value)
    candidates = _row_candidates(
        snapshot,
        rows,
        widget,
        [selected_value],
        cache,
    )[0]
    if not candidates:
        return None
    _score, axis_value, _text = min(candidates)
    value_per_image_pixel = (
        float(axis_value) - selected_value
    ) / pixel_delta
    if value_per_image_pixel <= 0.0000001:
        return None
    return (
        value_per_image_pixel,
        selected_value + (float(guide[1]) * value_per_image_pixel),
    )


def _linear_fit(inputs, outputs):
    average_input = sum(inputs) / float(len(inputs))
    average_output = sum(outputs) / float(len(outputs))
    denominator = sum(
        (value - average_input) ** 2
        for value in inputs
    )
    if denominator <= 0.000001:
        return None
    slope = sum(
        (input_value - average_input) * (output_value - average_output)
        for input_value, output_value in zip(inputs, outputs)
    ) / denominator
    intercept = average_output - slope * average_input
    residual = math.sqrt(
        sum(
            (
                output_value
                - (intercept + slope * input_value)
            ) ** 2
            for input_value, output_value in zip(inputs, outputs)
        )
        / float(len(inputs))
    )
    return slope, intercept, residual


def _dense_markers(snapshot):
    image, raw, bytes_per_line = snapshot
    width = int(image.width())
    height = int(image.height())
    pixels = set()
    for image_y in range(max(0, height - 34)):
        offset = image_y * bytes_per_line
        for image_x in range(width):
            red = raw[offset]
            green = raw[offset + 1]
            blue = raw[offset + 2]
            maximum = max(red, green, blue)
            minimum = min(red, green, blue)
            if maximum >= 145 and maximum - minimum >= 40:
                pixels.add((image_x, image_y))
            offset += 4
    radius = MARKER_DENSITY_RADIUS
    dense = []
    for image_x, image_y in pixels:
        density = sum(
            1
            for neighbor_y in range(image_y - radius, image_y + radius + 1)
            for neighbor_x in range(image_x - radius, image_x + radius + 1)
            if (neighbor_x, neighbor_y) in pixels
        )
        if density >= MARKER_MIN_DENSITY:
            dense.append((density, image_x, image_y))
    markers = []
    minimum_distance = MARKER_MIN_SEPARATION ** 2
    for density, image_x, image_y in sorted(dense, reverse=True):
        if any(
            (image_x - marker_x) ** 2 + (image_y - marker_y) ** 2
            <= minimum_distance
            for _density, marker_x, marker_y in markers
        ):
            continue
        markers.append((density, image_x, image_y))
    return sorted(markers, key=lambda marker: marker[1])


def _x_aligned_marker_fit(snapshot, widget, entries, markers, time_span):
    span_start, span_stop = sorted(time_span)
    visible_ticks = float(span_stop - span_start)
    if visible_ticks <= 0.0 or len(entries) < 3 or len(markers) < 3:
        return None
    image = snapshot[0]
    width = max(1.0, float(widget.width()))
    image_width = max(1.0, float(image.width()))
    scale_x = image_width / width
    plot_left = min(width - 1.0, 50.0)
    plot_right = max(plot_left + 1.0, width - 20.0)
    plot_span_px = max(1.0, plot_right - plot_left)
    tolerance_x = max(4.0, 4.5 * scale_x)

    marker_xs = [float(marker[1]) for marker in markers]
    marker_ys = [float(marker[2]) for marker in markers]
    used_markers = set()
    matched_values = []
    matched_ys = []
    for ticks, value in entries:
        expected_x = (
            plot_left
            + (float(ticks - span_start) / visible_ticks) * plot_span_px
        ) * scale_x
        best_idx = None
        best_dist = tolerance_x + 1.0
        for m_idx, mx in enumerate(marker_xs):
            if m_idx in used_markers:
                continue
            dist = abs(mx - expected_x)
            if dist <= tolerance_x and dist < best_dist:
                best_dist = dist
                best_idx = m_idx
        if best_idx is not None:
            used_markers.add(best_idx)
            matched_values.append(float(value))
            matched_ys.append(marker_ys[best_idx])
    if len(matched_values) < 3:
        return None
    if max(matched_values) - min(matched_values) <= 1e-6:
        return None
    vertical = _linear_fit(matched_values, matched_ys)
    if vertical is None:
        return None
    if vertical[0] >= -0.000001 or vertical[2] > MARKER_MAX_RESIDUAL:
        return None
    return (
        -len(matched_values),
        vertical[2],
        vertical[0],
        vertical[1],
    )


def _marker_value_scale(snapshot, widget, records, time_span):
    markers = _dense_markers(snapshot)
    if len(markers) < 2:
        return None
    span_start, span_stop = sorted(time_span)
    best = None
    tested = 0
    for record in records:
        entries = []
        tick_entries = []
        try:
            keys = tuple(record.curve.Keys)
        except Exception:
            continue
        for key in keys:
            try:
                ticks = int(key.Time.Get())
                if span_start <= ticks <= span_stop:
                    entries.append(
                        (
                            float(key.Time.GetSecondDouble()),
                            float(key.Value),
                        )
                    )
                    tick_entries.append((ticks, float(key.Value)))
            except Exception:
                pass
        entries.sort()
        tick_entries.sort()
        x_fit = _x_aligned_marker_fit(
            snapshot,
            widget,
            tick_entries,
            markers,
            time_span,
        )
        if x_fit is not None and (best is None or x_fit[:2] < best[:2]):
            best = x_fit
        maximum = min(len(entries), len(markers))
        minimum = 2 if maximum == 2 else max(3, maximum - 2)
        for size in range(maximum, minimum - 1, -1):
            combinations = (
                math.comb(len(entries), size)
                * math.comb(len(markers), size)
            )
            if tested + combinations > MARKER_MAX_FIT_COMBINATIONS:
                continue
            for key_subset in itertools.combinations(entries, size):
                times = [entry[0] for entry in key_subset]
                values = [entry[1] for entry in key_subset]
                for marker_subset in itertools.combinations(markers, size):
                    tested += 1
                    xs = [float(marker[1]) for marker in marker_subset]
                    ys = [float(marker[2]) for marker in marker_subset]
                    horizontal = _linear_fit(times, xs)
                    vertical = _linear_fit(values, ys)
                    if horizontal is None or vertical is None:
                        continue
                    if horizontal[0] <= 0.000001 or vertical[0] >= -0.000001:
                        continue
                    if (
                        horizontal[2] > MARKER_MAX_RESIDUAL
                        or vertical[2] > MARKER_MAX_RESIDUAL
                    ):
                        continue
                    candidate = (
                        -size,
                        horizontal[2] + vertical[2],
                        vertical[0],
                        vertical[1],
                    )
                    if best is None or candidate[:2] < best[:2]:
                        best = candidate
    if best is None:
        return None
    image = snapshot[0]
    image_scale_y = float(image.height()) / max(1.0, float(widget.height()))
    image_pixels_per_value = best[2]
    value_per_image_pixel = -1.0 / image_pixels_per_value
    value_at_image_origin = -best[3] / image_pixels_per_value
    return (
        value_per_image_pixel * image_scale_y,
        value_at_image_origin,
    )


def _collect_record_values(records, time_span=None):
    visible = []
    all_values = []
    span_bounds = sorted(time_span) if time_span is not None else None
    for record in records:
        try:
            keys = tuple(record.curve.Keys)
        except Exception:
            continue
        for key in keys:
            try:
                value = float(key.Value)
                if not math.isfinite(value):
                    continue
                all_values.append(value)
                if span_bounds is not None:
                    ticks = int(key.Time.Get())
                    if span_bounds[0] <= ticks <= span_bounds[1]:
                        visible.append(value)
            except Exception:
                pass
    return visible, all_values


def _sample_anchor_values(values, maximum=12):
    unique = sorted({round(float(val), 6) for val in values if math.isfinite(val)})
    if not unique:
        return [0.0]
    if len(unique) <= maximum:
        sampled = list(unique)
    else:
        sampled = [
            unique[
                min(
                    len(unique) - 1,
                    int(round(index * (len(unique) - 1) / float(maximum - 1))),
                )
            ]
            for index in range(maximum)
        ]
    if 0.0 not in sampled:
        sampled.append(0.0)
    return sampled


def _fallback_value_scale(records, widget, time_span=None):
    visible_values, all_values = _collect_record_values(records, time_span)
    values = visible_values if visible_values else all_values
    graph_height = max(1.0, float(widget.height()) - 38.0)
    if not values:
        return 2.0 / graph_height
    value_range = max(values) - min(values)
    if value_range <= 0.0001:
        value_range = 2.0
    else:
        value_range = max(value_range * 1.2, 0.25)
    return value_range / graph_height


def _single_row_minor_scale(
    snapshot,
    rows,
    minor_spacing,
    widget,
    anchors,
    visible_values,
    cache,
):
    """Calibrate deep zoom when only one major grid row + minor grid exist."""
    if len(rows) != 1 or minor_spacing is None or float(minor_spacing) < 3.0:
        return None
    row_y = float(rows[0])
    row_cands = _direct_row_candidates(snapshot, rows, widget.font(), cache)[0]
    if not row_cands and anchors:
        row_cands = _row_candidates(snapshot, rows, widget, anchors, cache)[0]
    if not row_cands:
        return None
    best_ocr, row_val, _row_text = min(row_cands, key=lambda item: item[0])
    if best_ocr > OCR_MAX_SCORE:
        return None

    height = max(1.0, float(widget.height()))
    plot_top = 4.0
    plot_bottom = max(plot_top + 1.0, height - max(34.0, height * 0.15))
    image_scale_y = float(snapshot[0].height()) / height
    pool = visible_values if visible_values else [float(row_val)]
    v_min = min(pool)
    v_max = max(pool)

    candidates = []
    min_major_for_single_row = max(
        row_y - (plot_top * image_scale_y),
        (plot_bottom * image_scale_y) - row_y,
    ) * 0.85
    for subdiv_rank, subdiv in enumerate((5, 10, 4, 2)):
        major_image_px = float(minor_spacing) * float(subdiv)
        if major_image_px < 12.0 or major_image_px > float(snapshot[0].height()) * 2.0:
            continue
        approx_vpp = 1.0 / (major_image_px * image_scale_y)
        base_exp = int(math.floor(math.log10(max(1e-9, approx_vpp * major_image_px))))
        for exp in range(base_exp - 3, base_exp + 4):
            for mantissa in (1.0, 2.0, 5.0):
                inc = mantissa * (10.0 ** exp)
                ratio = float(row_val) / inc
                if abs(ratio - round(ratio)) > 0.02 and abs(row_val) > 1e-6:
                    continue
                vpp_img = inc / major_image_px
                vpp = vpp_img * image_scale_y
                y0 = float(row_val) + (row_y * vpp_img)
                top_val = y0 - (plot_top * vpp)
                bot_val = y0 - (plot_bottom * vpp)
                outside = max(0.0, v_max - top_val) + max(0.0, bot_val - v_min)
                span_val = max(1e-9, top_val - bot_val)
                coverage = (v_max - v_min) / span_val
                if coverage > 1.35:
                    continue
                single_row_penalty = (
                    2.0 if major_image_px < min_major_for_single_row else 0.0
                )
                penalty = (
                    single_row_penalty
                    + (outside / span_val) * 10.0
                    + abs(coverage - 0.5)
                    + (subdiv_rank * 0.01)
                )
                candidates.append((penalty, vpp_img, y0))
    if not candidates:
        return None
    _pen, best_vpp_img, best_y0 = min(candidates)
    return best_vpp_img, best_y0


def _frame_ticks(context):
    try:
        mode = context.player_control.GetTransportFps()
        from pyfbsdk import FBTime

        return max(1, abs(int(FBTime(0, 0, 0, 1, 0, mode).Get())))
    except Exception:
        return 1


def _ticks_per_second(context):
    try:
        mode = context.player_control.GetTransportFps()
        from pyfbsdk import FBTime

        frame = FBTime(0, 0, 0, 1, 0, mode)
        seconds = abs(float(frame.GetSecondDouble()))
        if seconds > 0.000000001:
            return abs(float(frame.Get())) / seconds
    except Exception:
        pass
    return float(_frame_ticks(context))


def _snapshot_digest(snapshot):
    """Compute a fast fingerprint over sampled plot/ruler pixels for repaint checks."""
    if not snapshot:
        return None
    image, raw, bytes_per_line = snapshot
    raw_len = len(raw)
    if raw_len <= 0 or bytes_per_line <= 0:
        return None
    width = int(image.width())
    height = int(image.height())
    if width <= 4 or height <= 4:
        return None
    sample_xs = _evenly_spaced(4, width - 2, 16)
    sample_ys = _evenly_spaced(4, height - 2, 12)
    chunks = bytearray()
    for iy in sample_ys:
        row_offset = iy * bytes_per_line
        for ix in sample_xs:
            offset = row_offset + (ix * 4)
            if offset + 2 < raw_len:
                chunks.append(raw[offset])
                chunks.append(raw[offset + 1])
                chunks.append(raw[offset + 2])
    return hash(bytes(chunks))


def verify_curve_alignment(
    snapshot,
    transform,
    records,
    scale_x=1.0,
    scale_y=1.0,
    max_samples=40,
    search_radius_px=3,
):
    """Verify projected visible key coordinates against rendered curve pixels.

    Returns ``(hit_ratio, checked_count)``.  ``hit_ratio`` is ``None`` when
    fewer than one key projects inside the plot area or the snapshot has no
    pixel buffer.
    """
    if not snapshot or transform is None or not records:
        return None, 0
    image, raw, bytes_per_line = snapshot
    raw_len = len(raw)
    if raw_len <= 0 or bytes_per_line <= 0:
        return None, 0
    img_w = int(image.width())
    img_h = int(image.height())
    if img_w <= 4 or img_h <= 4:
        return None, 0

    plot_left, plot_top, plot_right, plot_bottom = transform.plot_rect
    inset_l = float(plot_left) + 2.0
    inset_r = float(plot_right) - 2.0
    inset_t = float(plot_top) + 2.0
    inset_b = float(plot_bottom) - 2.0
    if inset_r <= inset_l or inset_b <= inset_t:
        return None, 0

    visible_points = []
    for record in records:
        curve = getattr(record, "curve", None)
        if curve is None:
            continue
        try:
            keys = curve.Keys
            count = len(keys)
        except Exception:
            continue
        for idx in range(count):
            try:
                ticks = int(curve.KeyGetTime(idx).Get())
            except Exception:
                try:
                    ticks = int(keys[idx].Time.Get())
                except Exception:
                    continue
            try:
                val = float(curve.KeyGetValue(idx))
            except Exception:
                try:
                    val = float(keys[idx].Value)
                except Exception:
                    continue
            if not math.isfinite(val):
                continue
            px, py = transform.key_local_point(ticks, val)
            if inset_l <= px <= inset_r and inset_t <= py <= inset_b:
                visible_points.append((float(px), float(py)))

    if not visible_points:
        return None, 0

    if len(visible_points) > max_samples:
        step = float(len(visible_points) - 1) / float(max_samples - 1)
        sampled = [
            visible_points[int(round(i * step))] for i in range(max_samples)
        ]
    else:
        sampled = visible_points

    rad_x = max(2, int(round(float(search_radius_px) * float(scale_x))))
    rad_y = max(2, int(round(float(search_radius_px) * float(scale_y))))
    hits = 0
    checked = 0
    for px, py in sampled:
        cx = int(round(px * float(scale_x)))
        cy = int(round(py * float(scale_y)))
        if cx < 0 or cx >= img_w or cy < 0 or cy >= img_h:
            continue
        checked += 1
        y_lo = max(0, cy - rad_y)
        y_hi = min(img_h - 1, cy + rad_y)
        x_lo = max(0, cx - rad_x)
        x_hi = min(img_w - 1, cx + rad_x)
        matched = False
        for iy in range(y_lo, y_hi + 1):
            row_offset = iy * bytes_per_line
            for ix in range(x_lo, x_hi + 1):
                offset = row_offset + (ix * 4)
                if offset + 2 >= raw_len:
                    continue
                red = raw[offset]
                green = raw[offset + 1]
                blue = raw[offset + 2]
                c_max = max(red, green, blue)
                c_min = min(red, green, blue)
                if (c_max - c_min) >= 25 or c_min >= 180:
                    matched = True
                    break
            if matched:
                break
        if matched:
            hits += 1

    if checked == 0:
        return None, 0
    return float(hits) / float(checked), checked


class FCurveViewTransform(object):
    def __init__(
        self,
        ticks_per_pixel,
        value_per_pixel,
        frame_ticks,
        plot_rect,
        signature,
        time_span=None,
        value_at_y_zero=0.0,
        derivative_scale=None,
        sdk_time_span=None,
        x_calibrated=False,
        y_calibrated=False,
        alignment_score=None,
        alignment_checked=0,
        snapshot_digest=None,
    ):
        self.ticks_per_pixel = float(ticks_per_pixel)
        self.value_per_pixel = float(value_per_pixel)
        self.frame_ticks = int(frame_ticks)
        self.plot_rect = tuple(plot_rect)
        self.signature = signature
        self.time_span = tuple(time_span or (0, 0))
        self.sdk_time_span = (
            tuple(sdk_time_span)
            if sdk_time_span is not None
            else self.time_span
        )
        self.value_at_y_zero = float(value_at_y_zero)
        self.derivative_scale = max(
            0.000001,
            float(derivative_scale or self.value_per_pixel),
        )
        self.x_calibrated = bool(x_calibrated)
        self.y_calibrated = bool(y_calibrated)
        self.alignment_score = (
            float(alignment_score) if alignment_score is not None else None
        )
        self.alignment_checked = int(alignment_checked or 0)
        self.snapshot_digest = snapshot_digest

    @property
    def is_synced(self):
        if self.alignment_checked >= 2:
            if self.alignment_score is None or self.alignment_score < 0.60:
                return False
            return True
        return bool(self.x_calibrated and self.y_calibrated)

    def time_to_local_x(self, time_ticks):
        start, stop = self.time_span
        left, _top, right, _bottom = self.plot_rect
        span = float(stop - start)
        if abs(span) <= 0.000001:
            return float(left)
        return float(left) + (
            (float(time_ticks) - float(start))
            * (float(right) - float(left))
            / span
        )

    def value_to_local_y(self, value):
        if abs(self.value_per_pixel) <= 0.000000001:
            return float(self.plot_rect[1])
        return (
            self.value_at_y_zero - float(value)
        ) / self.value_per_pixel

    def key_local_point(self, time_ticks, value):
        return (
            self.time_to_local_x(time_ticks),
            self.value_to_local_y(value),
        )

    def local_x_to_time(self, local_x):
        start, stop = self.time_span
        left, _top, right, _bottom = self.plot_rect
        width = float(right) - float(left)
        if abs(width) <= 0.000001:
            return float(start)
        return float(start) + (
            (float(local_x) - float(left))
            * float(stop - start)
            / width
        )

    def local_y_to_value(self, local_y):
        return self.value_at_y_zero - (float(local_y) * self.value_per_pixel)

    @classmethod
    def capture(
        cls,
        context,
        widget,
        records,
        key_snapshots,
        force_refresh=False,
        reuse_axes_cache=False,
    ):
        try:
            time_span_object = context.fcurves.displayed_time_span(widget)
            sdk_time_span = (
                int(time_span_object.GetStart().Get()),
                int(time_span_object.GetStop().Get()),
            )
        except Exception:
            sdk_time_span = (0, _frame_ticks(context))
        time_span = sdk_time_span
        property_signature = tuple(
            sorted(id(record.property) for record in records)
        )
        try:
            dpr = round(float(widget.devicePixelRatioF()), 4)
        except Exception:
            dpr = 1.0
        raw_width = max(1.0, float(widget.width()))
        raw_height = max(1.0, float(widget.height()))
        try:
            widget_font = widget.font()
        except Exception:
            widget_font = None
        signature = (
            int(raw_width),
            int(raw_height),
            dpr,
            sdk_time_span,
            property_signature,
            id(context.animation_layer),
            context.surface_generation(widget),
        )
        cache = context.graph_transforms
        if not force_refresh:
            cached = cache.get(widget, signature)
            if cached is not None:
                return cached

        surface_proxy = _SurfaceProxy(raw_width, raw_height, widget_font)
        cache.note_expensive_capture()
        snapshot = _snapshot(widget)
        if snapshot is None:
            cache.invalidate_surface(widget)
            raise RuntimeError("could not capture the FCurve graph")
        image = snapshot[0]
        width = raw_width
        height = raw_height
        image_scale_x = float(image.width()) / width
        image_scale_y = float(image.height()) / height
        axes_digest = _axes_strip_digest(snapshot)
        axes_key = (
            (
                int(raw_width),
                int(raw_height),
                dpr,
                sdk_time_span,
                id(context.animation_layer),
                context.surface_generation(widget),
                axes_digest,
            )
            if axes_digest is not None
            else None
        )
        if not force_refresh and axes_key is not None:
            get_by_axes = getattr(cache, "get_by_axes", None)
            cached_axis = get_by_axes(axes_key) if callable(get_by_axes) else None
            if (
                cached_axis is not None
                and cached_axis.x_calibrated
                and cached_axis.y_calibrated
            ):
                digest = _snapshot_digest(snapshot)
                reused = cls(
                    cached_axis.ticks_per_pixel,
                    cached_axis.value_per_pixel,
                    cached_axis.frame_ticks,
                    cached_axis.plot_rect,
                    signature,
                    cached_axis.time_span,
                    cached_axis.value_at_y_zero,
                    cached_axis.derivative_scale,
                    sdk_time_span=sdk_time_span,
                    x_calibrated=True,
                    y_calibrated=True,
                    snapshot_digest=digest,
                )
                alignment_score, alignment_checked = verify_curve_alignment(
                    snapshot,
                    reused,
                    records,
                    scale_x=image_scale_x,
                    scale_y=image_scale_y,
                )
                reused.alignment_score = alignment_score
                reused.alignment_checked = alignment_checked
                cache.put(widget, reused)
                return reused

        rows, _minor_spacing = _grid_layout(snapshot)
        plot_left = min(width - 1.0, 50.0)
        plot_right = max(plot_left + 1.0, width - 20.0)
        plot_top = 4.0
        plot_bottom = max(plot_top + 1.0, height - max(34.0, height * 0.15))
        x_calibrated = False
        calibrated_x = _x_axis_time_span(
            snapshot,
            width,
            height,
            surface_proxy.font(),
            cache,
        )
        if calibrated_x is not None:
            frames_per_img_px, frame_at_origin = calibrated_x
            frame_ticks = float(_frame_ticks(context))
            frame_at_left = frame_at_origin + (
                (plot_left * image_scale_x) * frames_per_img_px
            )
            frame_at_right = frame_at_origin + (
                (plot_right * image_scale_x) * frames_per_img_px
            )
            calibrated_span = (
                int(round(frame_at_left * frame_ticks)),
                int(round(frame_at_right * frame_ticks)),
            )
            if calibrated_span[1] > calibrated_span[0]:
                time_span = calibrated_span
                x_calibrated = True
        visible_ticks = abs(float(time_span[1] - time_span[0]))
        ticks_per_pixel = visible_ticks / max(1.0, plot_right - plot_left)

        anchors = [
            snapshot_state.original_value
            for snapshot_state in key_snapshots
        ]
        visible_values, all_values = _collect_record_values(records, time_span)
        if not anchors:
            anchors = _sample_anchor_values(
                visible_values if visible_values else all_values
            )
        value_calibration = _axis_scale(
            snapshot,
            rows,
            surface_proxy,
            anchors,
            cache,
            prefer_direct=not bool(key_snapshots),
        )
        if value_calibration is None:
            value_calibration = _single_key_axis_scale(
                snapshot,
                rows,
                surface_proxy,
                key_snapshots,
                cache,
            )
        image_scale_y = float(image.height()) / height
        value_at_y_zero = None
        y_calibrated = False
        if value_calibration is not None:
            image_value_per_pixel, value_at_y_zero = value_calibration
            value_per_pixel = image_value_per_pixel * image_scale_y
            y_calibrated = True
        else:
            value_per_pixel = None
        if value_per_pixel is None:
            value_calibration = _marker_value_scale(
                snapshot,
                surface_proxy,
                records,
                time_span,
            )
            if isinstance(value_calibration, (tuple, list)):
                value_per_pixel, value_at_y_zero = value_calibration
                y_calibrated = True
            elif value_calibration is not None:
                value_per_pixel = value_calibration
                y_calibrated = True
        if value_per_pixel is None:
            value_calibration = _single_row_minor_scale(
                snapshot,
                rows,
                _minor_spacing,
                surface_proxy,
                anchors,
                visible_values if visible_values else all_values,
                cache,
            )
            if value_calibration is not None:
                image_value_per_pixel, value_at_y_zero = value_calibration
                value_per_pixel = image_value_per_pixel * image_scale_y
                y_calibrated = True
        if value_per_pixel is None:
            value_per_pixel = _fallback_value_scale(
                records,
                surface_proxy,
                time_span=time_span,
            )
        if value_at_y_zero is None:
            selected_values = sorted(
                float(snapshot_state.original_value)
                for snapshot_state in key_snapshots
            )
            fallback_pool = (
                selected_values
                or sorted(visible_values)
                or sorted(all_values)
            )
            if fallback_pool:
                middle = len(fallback_pool) // 2
                if len(fallback_pool) % 2:
                    center_value = fallback_pool[middle]
                else:
                    center_value = (
                        fallback_pool[middle - 1]
                        + fallback_pool[middle]
                    ) * 0.5
            else:
                center_value = 0.0
            plot_center_y = (plot_top + plot_bottom) * 0.5
            value_at_y_zero = center_value + (
                plot_center_y * value_per_pixel
            )

        derivative_scale = value_per_pixel * (
            _ticks_per_second(context)
            / max(0.000001, ticks_per_pixel)
        )
        digest = _snapshot_digest(snapshot)
        transform = cls(
            ticks_per_pixel,
            value_per_pixel,
            _frame_ticks(context),
            (plot_left, plot_top, plot_right, plot_bottom),
            signature,
            time_span,
            value_at_y_zero,
            derivative_scale,
            sdk_time_span=sdk_time_span,
            x_calibrated=x_calibrated,
            y_calibrated=y_calibrated,
            snapshot_digest=digest,
        )
        alignment_score, alignment_checked = verify_curve_alignment(
            snapshot,
            transform,
            records,
            scale_x=image_scale_x,
            scale_y=image_scale_y,
        )
        transform.alignment_score = alignment_score
        transform.alignment_checked = alignment_checked
        cache.put(widget, transform)
        if axes_key is not None and x_calibrated and y_calibrated:
            put_by_axes = getattr(cache, "put_by_axes", None)
            if callable(put_by_axes):
                put_by_axes(axes_key, transform)
        return transform
