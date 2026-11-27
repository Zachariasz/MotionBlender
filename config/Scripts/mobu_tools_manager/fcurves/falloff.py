"""Shared Falloff Radius state, math, native OCR/sync, and overlay helpers."""

from __future__ import absolute_import

from collections import Counter
import math

from .snapshots import KeySnapshot, _key_selected


MIN_FALLOFF_RADIUS = 0.0
MAX_FALLOFF_RADIUS = 10000.0
WHEEL_STEP_DEFAULT = 1.0
WHEEL_STEP_CTRL = 5.0
WHEEL_STEP_SHIFT = 0.25
OCR_MAX_ERROR_RATIO = 0.48


def clamp_falloff_radius(value):
    try:
        numeric = float(value)
    except (TypeError, ValueError):
        return MIN_FALLOFF_RADIUS
    if not math.isfinite(numeric):
        return MIN_FALLOFF_RADIUS
    return round(
        max(MIN_FALLOFF_RADIUS, min(MAX_FALLOFF_RADIUS, numeric)),
        4,
    )


def cosine_falloff(distance_frames, radius_frames):
    """Return smooth C1 cosine weight in [0, 1] for an unselected key."""
    radius = float(radius_frames)
    if radius <= 0.0:
        return 0.0
    distance = abs(float(distance_frames))
    if distance <= 0.0:
        return 1.0
    if distance >= radius:
        return 0.0
    ratio = distance / radius
    return 0.5 * (1.0 + math.cos(math.pi * ratio))


def adjust_falloff_radius(
    current_radius,
    wheel_delta,
    remainder=0.0,
    control=False,
    shift=False,
):
    """Accumulate wheel ticks and step Falloff Radius in frames."""
    delta = int(wheel_delta or 0)
    if not delta:
        return clamp_falloff_radius(current_radius), float(remainder), False
    total = float(remainder) + float(delta)
    notches = int(total / 120.0)
    if not notches:
        return clamp_falloff_radius(current_radius), total, False
    new_remainder = total - float(notches * 120)
    if control:
        step = WHEEL_STEP_CTRL
    elif shift:
        step = WHEEL_STEP_SHIFT
    else:
        step = WHEEL_STEP_DEFAULT
    previous = clamp_falloff_radius(current_radius)
    updated = round(
        max(
            MIN_FALLOFF_RADIUS,
            min(MAX_FALLOFF_RADIUS, previous + (notches * step)),
        ),
        2,
    )
    return updated, new_remainder, abs(updated - previous) > 1e-6


class FalloffCapture(object):
    """Immutable key capture across active curves with per-key distances."""

    def __init__(
        self,
        all_snapshots,
        selected_snapshots,
        distance_by_snapshot,
        is_selected_by_snapshot,
        selected_times,
    ):
        self.all_snapshots = tuple(all_snapshots)
        self.selected_snapshots = tuple(selected_snapshots)
        self.distance_by_snapshot = dict(distance_by_snapshot)
        self.is_selected_by_snapshot = dict(is_selected_by_snapshot)
        self.selected_times = tuple(sorted(set(int(t) for t in selected_times)))

    def weight_for(self, snapshot, radius_frames):
        if self.is_selected_by_snapshot.get(snapshot, False):
            return 1.0
        distance = self.distance_by_snapshot.get(snapshot)
        if distance is None:
            return 0.0
        return cosine_falloff(distance, radius_frames)


def _nearest_distances_ticks(all_times, selected_times):
    """Return min |t - t_sel| for each t in sorted/unsorted ``all_times``."""
    ordered_sel = sorted(set(int(t) for t in selected_times))
    if not ordered_sel:
        return [None for _ in all_times]
    import bisect

    distances = []
    sel_count = len(ordered_sel)
    for t in all_times:
        pos = bisect.bisect_left(ordered_sel, t)
        best = None
        if pos < sel_count:
            best = abs(ordered_sel[pos] - t)
        if pos > 0:
            left_dist = abs(t - ordered_sel[pos - 1])
            if best is None or left_dist < best:
                best = left_dist
        distances.append(best)
    return distances


def capture_falloff_keys(records, frame_ticks):
    """Capture all keys on curves that contain at least one selected key."""
    ticks_per_frame = float(max(1, int(frame_ticks)))
    all_snapshots = []
    selected_snapshots = []
    distance_by_snapshot = {}
    is_selected_by_snapshot = {}
    selected_times_global = []

    for record in records:
        curve = record.curve
        try:
            keys = tuple(curve.Keys)
        except Exception:
            continue
        if not keys:
            continue

        selected_indices = []
        key_times = []
        for index, key in enumerate(keys):
            try:
                t_ticks = int(key.Time.Get())
            except Exception:
                t_ticks = None
            key_times.append(t_ticks)
            if _key_selected(curve, index):
                selected_indices.append(index)

        if not selected_indices:
            continue

        selected_set = set(selected_indices)
        curve_sel_times = [
            key_times[i] for i in selected_indices if key_times[i] is not None
        ]
        if not curve_sel_times:
            continue
        selected_times_global.extend(curve_sel_times)
        valid_times = [
            0 if t is None else int(t) for t in key_times
        ]
        nearest_ticks = _nearest_distances_ticks(valid_times, curve_sel_times)

        for index, key in enumerate(keys):
            is_sel = index in selected_set
            try:
                snapshot = KeySnapshot(record, index, key, selected=is_sel)
            except Exception:
                continue
            all_snapshots.append(snapshot)
            is_selected_by_snapshot[snapshot] = is_sel
            if is_sel:
                selected_snapshots.append(snapshot)
                distance_by_snapshot[snapshot] = 0.0
            else:
                dist_t = nearest_ticks[index]
                distance_by_snapshot[snapshot] = (
                    float(dist_t) / ticks_per_frame
                    if dist_t is not None
                    else float("inf")
                )

    return FalloffCapture(
        all_snapshots,
        selected_snapshots,
        distance_by_snapshot,
        is_selected_by_snapshot,
        selected_times_global,
    )


def _qt_modules():
    try:
        from PySide6 import QtCore, QtGui, QtWidgets
        from shiboken6 import isValid as _is_valid
    except ImportError:
        from PySide2 import QtCore, QtGui, QtWidgets
        from shiboken2 import isValid as _is_valid
    return QtCore, QtGui, QtWidgets, _is_valid


def _valid_widget(widget, is_valid_fn=None):
    if widget is None:
        return False
    if is_valid_fn is not None:
        try:
            return bool(is_valid_fn(widget))
        except Exception:
            pass
    try:
        widget.rect()
        return True
    except Exception:
        return False


def _accessible_name(widget):
    try:
        return str(widget.accessibleName() or "").strip()
    except Exception:
        return ""


def find_falloff_radius_widget(surface=None, app=None):
    """Locate the native visible, unclipped TopPanel/FallOffRadius widget."""
    try:
        _QtCore, _QtGui, QtWidgets, is_valid_fn = _qt_modules()
    except Exception:
        return None
    if app is None:
        try:
            app = QtWidgets.QApplication.instance()
        except Exception:
            app = None

    hosts = []
    if _valid_widget(surface, is_valid_fn):
        current = surface
        while _valid_widget(current, is_valid_fn):
            if _accessible_name(current).lower() == "fcurvepropertyview":
                hosts.append(current)
                break
            try:
                current = current.parentWidget()
            except Exception:
                break
    if not hosts and app is not None:
        try:
            for top in app.topLevelWidgets():
                if not _valid_widget(top, is_valid_fn):
                    continue
                if _accessible_name(top).lower() == "fcurvepropertyview":
                    hosts.append(top)
                try:
                    for child in top.findChildren(QtWidgets.QWidget):
                        if (
                            _valid_widget(child, is_valid_fn)
                            and _accessible_name(child).lower()
                            == "fcurvepropertyview"
                        ):
                            hosts.append(child)
                except Exception:
                    continue
        except Exception:
            pass

    for host in hosts:
        try:
            if not host.isVisible():
                continue
            children = host.findChildren(QtWidgets.QWidget)
        except Exception:
            continue
        for widget in children:
            if not _valid_widget(widget, is_valid_fn):
                continue
            if _accessible_name(widget).lower() != "falloffradius":
                continue
            try:
                if not widget.isVisible():
                    continue
                parent = widget.parentWidget()
                geo = widget.geometry()
                if int(geo.width()) < 20 or int(geo.height()) < 10:
                    continue
                if _valid_widget(parent, is_valid_fn):
                    parent_w = int(parent.width())
                    # Reject clipped off-screen controls in narrow docks.
                    if int(geo.x()) + 20 > parent_w or int(geo.right()) > parent_w + 2:
                        continue
                return widget
            except Exception:
                continue
    return None


def _extract_foreground_mask(image):
    """Extract normalized (x, y) foreground text pixels from an interior box."""
    width = int(image.width())
    height = int(image.height())
    if width < 10 or height < 8:
        return None
    luma_grid = []
    all_lumas = []
    x0, x1 = 2, width - 2
    y0, y1 = 2, height - 2
    for y in range(y0, y1):
        row = []
        for x in range(x0, x1):
            color = image.pixelColor(x, y)
            luma = int(
                round(
                    0.299 * color.red()
                    + 0.587 * color.green()
                    + 0.114 * color.blue()
                )
            )
            row.append(luma)
            all_lumas.append(luma)
        luma_grid.append(row)
    if not all_lumas:
        return None
    bg = Counter(all_lumas).most_common(1)[0][0]
    raw_points = []
    for dy, row in enumerate(luma_grid):
        for dx, luma in enumerate(row):
            if abs(luma - bg) >= 18:
                raw_points.append((dx, dy))
    if not raw_points:
        return None
    min_x = min(pt[0] for pt in raw_points)
    min_y = min(pt[1] for pt in raw_points)
    max_x = max(pt[0] for pt in raw_points)
    max_y = max(pt[1] for pt in raw_points)
    shifted = frozenset((px - min_x, py - min_y) for px, py in raw_points)
    return shifted, (max_x - min_x + 1), (max_y - min_y + 1)


def _render_text_mask(QtGui, font, text, canvas_w=96, canvas_h=24):
    image_format = (
        QtGui.QImage.Format.Format_RGB32
        if hasattr(QtGui.QImage, "Format")
        else QtGui.QImage.Format_RGB32
    )
    image = QtGui.QImage(canvas_w, canvas_h, image_format)
    image.fill(QtGui.QColor(32, 32, 32))
    painter = QtGui.QPainter(image)
    painter.setFont(font)
    painter.setPen(QtGui.QColor(240, 240, 240))
    metrics = QtGui.QFontMetrics(font)
    painter.drawText(2, 2 + metrics.ascent(), text)
    painter.end()

    pts = []
    for y in range(canvas_h):
        for x in range(canvas_w):
            if image.pixelColor(x, y).red() > 96:
                pts.append((x, y))
    if not pts:
        return frozenset(), 0, 0
    min_x = min(pt[0] for pt in pts)
    min_y = min(pt[1] for pt in pts)
    max_x = max(pt[0] for pt in pts)
    max_y = max(pt[1] for pt in pts)
    return (
        frozenset((px - min_x, py - min_y) for px, py in pts),
        max_x - min_x + 1,
        max_y - min_y + 1,
    )


def ocr_falloff_image(image, font):
    """Read a numeric string from a grabbed FallOffRadius QImage."""
    try:
        _QtCore, QtGui, _QtWidgets, _is_valid_fn = _qt_modules()
    except Exception:
        return None
    extracted = _extract_foreground_mask(image)
    if extracted is None:
        return None
    actual, actual_w, actual_h = extracted
    if not actual or actual_w <= 0 or actual_h <= 0:
        return None

    # First check vertical baseline offset by aligning top of rendered '0'
    # against actual_h; test small dy offsets (-2..2) for font ascent variance.
    mask_cache = {}

    def get_mask(txt):
        cached = mask_cache.get(txt)
        if cached is None:
            cached = _render_text_mask(QtGui, font, txt)
            mask_cache[txt] = cached
        return cached

    beam = [("", 0, 0)]
    completed = []
    for _step in range(8):
        next_beam = []
        for prefix, _w, _err in beam:
            for ch in "0123456789.":
                if ch == "." and ("." in prefix or not prefix):
                    continue
                cand_text = prefix + ch
                cand_mask, cand_w, _cand_h = get_mask(cand_text)
                if not cand_mask or cand_w > actual_w + 3:
                    continue
                slice_limit = max(1, cand_w - 1)
                slice_actual = {pt for pt in actual if pt[0] < slice_limit}
                slice_cand = {pt for pt in cand_mask if pt[0] < slice_limit}
                err = len(slice_actual ^ slice_cand)
                if not cand_text.endswith("."):
                    best_ratio = None
                    for dy in (0, -1, 1):
                        shifted_cand = (
                            cand_mask
                            if dy == 0
                            else {(px, py + dy) for px, py in cand_mask}
                        )
                        union = actual | shifted_cand
                        ratio = float(len(actual ^ shifted_cand)) / max(
                            1.0, float(len(union))
                        )
                        if best_ratio is None or ratio < best_ratio:
                            best_ratio = ratio
                    if best_ratio is not None and best_ratio <= OCR_MAX_ERROR_RATIO:
                        try:
                            val = float(cand_text)
                            if math.isfinite(val):
                                completed.append((best_ratio, val, cand_text))
                        except ValueError:
                            pass
                next_beam.append((cand_text, cand_w, err))
        if not next_beam:
            break
        next_beam.sort(key=lambda item: (item[2], -len(item[0])))
        beam = next_beam[:8]

    if not completed:
        return None
    completed.sort(key=lambda item: (item[0], -len(item[2])))
    return clamp_falloff_radius(completed[0][1])


def read_native_falloff_radius(widget):
    """Grab and OCR MotionBuilder's native FallOffRadius widget."""
    try:
        _QtCore, _QtGui, _QtWidgets, is_valid_fn = _qt_modules()
    except Exception:
        return None
    if not _valid_widget(widget, is_valid_fn):
        return None
    try:
        pixmap = widget.grab()
        if pixmap is None or pixmap.isNull():
            return None
        image = pixmap.toImage()
        if image is None or image.isNull():
            return None
        font = widget.font()
    except Exception:
        return None
    return ocr_falloff_image(image, font)


def _read_config_falloff_radius():
    try:
        from pyfbsdk import FBConfigFile

        cfg = FBConfigFile("@Application.txt")
        raw = cfg.Get("FCurve", "FallOffRadius")
        if raw is not None and str(raw).strip():
            return clamp_falloff_radius(float(str(raw).strip()))
    except Exception:
        pass
    return None


def resolve_initial_falloff_radius(context, surface=None):
    """Resolve Falloff Radius from native FCurves UI or manager settings."""
    settings = dict(getattr(context, "fcurves_settings", {}) or {})
    stored = clamp_falloff_radius(settings.get("falloff_radius", 0.0))

    widget = find_falloff_radius_widget(surface=surface)
    if widget is not None:
        native_value = read_native_falloff_radius(widget)
        if native_value is not None:
            return native_value

    if stored <= 0.0:
        cfg_value = _read_config_falloff_radius()
        if cfg_value is not None and cfg_value > 0.0:
            return cfg_value
    return stored


def persist_falloff_radius(radius_frames):
    """Persist Falloff Radius in manager settings (best-effort)."""
    value = clamp_falloff_radius(radius_frames)
    try:
        import builtins

        manager = getattr(builtins, "_motionbuilder_tools_manager", None)
        updater = getattr(manager, "update_fcurves_settings", None)
        if callable(updater):
            updater({"falloff_radius": value})
            return True
    except Exception:
        pass
    return False


def sync_native_falloff_radius(radius_frames, surface=None):
    """Best-effort sync of Application config and native widget if supported."""
    value = clamp_falloff_radius(radius_frames)
    try:
        from pyfbsdk import FBConfigFile

        cfg = FBConfigFile("@Application.txt")
        cfg.Set("FCurve", "FallOffRadius", "%.6f" % value)
    except Exception:
        pass
    # Note: MotionBuilder's KtEditNumber widget renders via internal C++ state
    # and does not expose a direct value setter in pyfbsdk/QAccessible.
    # Returning whether the widget was located lets callers know UI visibility.
    widget = find_falloff_radius_widget(surface=surface)
    return widget is not None


def build_falloff_overlay_zones(
    transform,
    selected_times,
    radius_frames,
    frame_ticks,
    plot_rect=None,
):
    """Return clamped (x, y, width, height) rects for +/- radius around keys."""
    radius = float(radius_frames)
    if transform is None or radius <= 0.0 or not selected_times:
        return ()
    rect = tuple(plot_rect or getattr(transform, "plot_rect", ()))
    if len(rect) != 4:
        return ()
    left, top, right, bottom = (float(v) for v in rect)
    height = max(0.0, bottom - top)
    if height <= 1.0 or right <= left:
        return ()

    radius_ticks = radius * float(max(1, int(frame_ticks)))
    intervals = []
    for time_ticks in sorted(int(t) for t in selected_times):
        start_t = float(time_ticks) - radius_ticks
        stop_t = float(time_ticks) + radius_ticks
        if intervals and start_t <= intervals[-1][1]:
            intervals[-1][1] = max(intervals[-1][1], stop_t)
        else:
            intervals.append([start_t, stop_t])

    zones = []
    for start_t, stop_t in intervals:
        x0 = max(left, min(right, float(transform.time_to_local_x(start_t))))
        x1 = max(left, min(right, float(transform.time_to_local_x(stop_t))))
        width = x1 - x0
        if width >= 1.0:
            zones.append((x0, top, width, height))
    return tuple(zones)
