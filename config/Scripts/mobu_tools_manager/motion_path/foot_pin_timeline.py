"""Transparent Timeline sibling overlay for 3D Foot Pin (viewer.foot_pin)."""

from __future__ import annotations

from typing import Any, Dict, List, Optional, Tuple


TIMELINE_LEFT_GUTTER = 28.0
TIMELINE_RIGHT_GUTTER = 8.0
HANDLE_WIDTH_PX = 12.0
HANDLE_HIT_PAD_PX = 4.0


def _qt_modules() -> Optional[Tuple[Any, Any, Any, Any]]:
    """Return (QtCore, QtGui, QtWidgets, shiboken) for PySide6 or PySide2."""
    for qt_pkg, shib_pkg in (
        ("PySide6", "shiboken6"),
        ("PySide2", "shiboken2"),
    ):
        try:
            qt_mod = __import__(qt_pkg, fromlist=["QtCore", "QtGui", "QtWidgets"])
            shib = __import__(shib_pkg)
            return qt_mod.QtCore, qt_mod.QtGui, qt_mod.QtWidgets, shib
        except Exception:
            continue
    return None


def _qt_enum(owner: Any, enum_name: str, member_name: str) -> Any:
    """Resolve PySide6 scoped enums cleanly across PySide2/PySide6."""
    enum_cls = getattr(owner, enum_name, None)
    if enum_cls is not None and hasattr(enum_cls, member_name):
        return getattr(enum_cls, member_name)
    return getattr(owner, member_name)


def _is_valid_qobject(obj: Any, shiboken: Any) -> bool:
    """Return True if a Shiboken QObject wrapper still references a live C++ object."""
    if obj is None:
        return False
    if shiboken is not None:
        try:
            if not shiboken.isValid(obj):
                return False
        except Exception:
            return False
    try:
        obj.objectName()
    except RuntimeError:
        return False
    except Exception:
        return False
    return True


def _time_ticks(fb_time: Any) -> Optional[int]:
    """Extract integer MotionBuilder ticks from an FBTime-like object."""
    if fb_time is None:
        return None
    getter = getattr(fb_time, "Get", None)
    if callable(getter):
        try:
            return int(getter())
        except Exception:
            return None
    return None


def timeline_track_bounds(width: float) -> Tuple[float, float]:
    """Return `(track_left, track_width)` inside MotionBuilder's TimeCursor pane."""
    w = max(0.0, float(width))
    left = min(TIMELINE_LEFT_GUTTER, max(0.0, w * 0.25))
    right = min(TIMELINE_RIGHT_GUTTER, max(0.0, w * 0.1))
    track_width = max(1.0, w - left - right)
    return float(left), float(track_width)


def timeline_time_to_x(
    ticks: Optional[int],
    start_ticks: Optional[int],
    stop_ticks: Optional[int],
    track_left: float,
    track_width: float,
) -> Optional[float]:
    """Map integer FBTime ticks onto a horizontal pixel coordinate inside track bounds."""
    if ticks is None or start_ticks is None or stop_ticks is None:
        return None
    span = int(stop_ticks) - int(start_ticks)
    if span <= 0 or track_width <= 0.0:
        return None
    ratio = float(int(ticks) - int(start_ticks)) / float(span)
    return float(track_left) + ratio * float(track_width)


def _clamp_segment(
    x0: float,
    x1: float,
    min_x: float,
    max_x: float,
) -> Optional[Tuple[float, float]]:
    """Clamp segment `[x0, x1]` to `[min_x, max_x]`; return None if outside."""
    lo = min(float(x0), float(x1))
    hi = max(float(x0), float(x1))
    clamped_lo = max(float(min_x), lo)
    clamped_hi = min(float(max_x), hi)
    if clamped_hi <= clamped_lo:
        return None
    return clamped_lo, clamped_hi


def timeline_x_to_frame(
    x_in_overlay: float,
    start_ticks: Optional[int],
    stop_ticks: Optional[int],
    track_left: float,
    track_width: float,
    frame_ticks: int,
) -> Optional[int]:
    """Map an overlay-local X coordinate onto the nearest integer timeline frame."""
    if start_ticks is None or stop_ticks is None:
        return None
    span = int(stop_ticks) - int(start_ticks)
    if span <= 0 or track_width <= 0.0 or int(frame_ticks) <= 0:
        return None
    ratio = (float(x_in_overlay) - float(track_left)) / float(track_width)
    ratio = max(0.0, min(1.0, ratio))
    ticks = float(start_ticks) + ratio * float(span)
    return int(round(ticks / float(frame_ticks)))


def compute_handle_rects(
    start_x: Optional[float],
    end_x: Optional[float],
    band_top: float,
    handle_height: float,
    track_left: float,
    track_right: float,
) -> Tuple[
    Optional[Tuple[float, float, float, float]],
    Optional[Tuple[float, float, float, float]],
]:
    """Compute non-overlapping `[Start]` and `[End]` draggable grip rects."""
    if start_x is None or end_x is None or float(track_right) - float(track_left) <= 2.0:
        return None, None
    hw = min(HANDLE_WIDTH_PX, max(4.0, (float(track_right) - float(track_left)) * 0.25))
    hh = max(10.0, float(handle_height))
    sx = max(float(track_left), min(float(track_right), float(start_x)))
    ex = max(float(track_left), min(float(track_right), float(end_x)))
    if ex < sx:
        sx, ex = ex, sx

    if ex - sx >= hw + 2.0:
        start_rx = sx - hw * 0.5
        end_rx = ex - hw * 0.5
    else:
        start_rx = sx - hw
        end_rx = ex

    start_rx = max(float(track_left), min(float(track_right) - hw, start_rx))
    end_rx = max(float(track_left), min(float(track_right) - hw, end_rx))
    if abs(start_rx - end_rx) < hw and ex - sx < hw + 2.0:
        if sx - float(track_left) >= hw:
            start_rx = sx - hw
            end_rx = min(float(track_right) - hw, sx)
        else:
            start_rx = float(track_left)
            end_rx = min(float(track_right) - hw, float(track_left) + hw)

    return (
        (float(start_rx), float(band_top), float(hw), float(hh)),
        (float(end_rx), float(band_top), float(hw), float(hh)),
    )


def hit_test_timeline_handle(
    local_x: float,
    local_y: float,
    geom: Optional[Dict[str, Any]],
    pad_px: float = HANDLE_HIT_PAD_PX,
) -> Optional[str]:
    """Return `'start'`, `'end'`, or `None` for overlay-local coordinates."""
    if not geom:
        return None
    lx = float(local_x)
    ly = float(local_y)
    pad = max(0.0, float(pad_px))
    candidates: List[Tuple[float, str]] = []
    for key, handle_name in (
        ("start_handle_rect", "start"),
        ("end_handle_rect", "end"),
    ):
        rect = geom.get(key)
        if not rect or len(rect) < 4:
            continue
        rx, ry, rw, rh = float(rect[0]), float(rect[1]), float(rect[2]), float(rect[3])
        if (
            (rx - pad) <= lx <= (rx + rw + pad)
            and (ry - pad) <= ly <= (ry + rh + pad)
        ):
            center_x = rx + rw * 0.5
            candidates.append((abs(lx - center_x), handle_name))
    if not candidates:
        return None
    candidates.sort(key=lambda item: item[0])
    return candidates[0][1]


def compute_timeline_overlay_geometry(
    *,
    width: float,
    height: float,
    start_ticks: Optional[int],
    stop_ticks: Optional[int],
    anchor_ticks: Optional[int],
    anchor_frame: Optional[int],
    pinned_start_ticks: Optional[int] = None,
    pinned_end_ticks: Optional[int] = None,
    falloff_left_ticks: Optional[int] = None,
    falloff_right_ticks: Optional[int] = None,
    bwd_frames: int = 0,
    fwd_frames: int = 0,
    falloff_frames: int = 0,
    active_direction: Optional[str] = None,
    unpinned_preview: bool = False,
    mode: str = "click_range",
    staged: bool = False,
    hovered_handle: Optional[str] = None,
    dragging_handle: Optional[str] = None,
) -> Dict[str, Any]:
    """Compute pure-Python paint geometry for the Foot Pin Timeline sibling overlay.

    This helper performs zero Qt imports so unit tests can validate range bands,
    anchor coordinates, falloff bands, draggable handle rects, and pill labels offline.
    """
    w = max(0.0, float(width))
    h = max(0.0, float(height))
    track_left, track_width = timeline_track_bounds(w)
    track_right = track_left + track_width
    band_top = 2.0
    band_height = max(6.0, min(14.0, h * 0.34))
    handle_height = max(12.0, min(h - 4.0, band_height + 2.0))

    anchor_x = timeline_time_to_x(
        anchor_ticks, start_ticks, stop_ticks, track_left, track_width
    )
    if anchor_x is not None and (anchor_x < track_left - 2.0 or anchor_x > track_right + 2.0):
        anchor_x = None

    bwd_band: Optional[Tuple[float, float]] = None
    fwd_band: Optional[Tuple[float, float]] = None
    falloff_bands: List[Tuple[float, float]] = []
    start_handle_rect: Optional[Tuple[float, float, float, float]] = None
    end_handle_rect: Optional[Tuple[float, float, float, float]] = None

    if staged and pinned_start_ticks is not None and pinned_end_ticks is not None:
        p0_x = timeline_time_to_x(
            pinned_start_ticks, start_ticks, stop_ticks, track_left, track_width
        )
        p1_x = timeline_time_to_x(
            pinned_end_ticks, start_ticks, stop_ticks, track_left, track_width
        )
        if mode == "click_range" and anchor_ticks is not None:
            ax_raw = timeline_time_to_x(
                anchor_ticks, start_ticks, stop_ticks, track_left, track_width
            )
            if p0_x is not None and ax_raw is not None and int(pinned_start_ticks) < int(anchor_ticks):
                bwd_band = _clamp_segment(p0_x, ax_raw, track_left, track_right)
            if p1_x is not None and ax_raw is not None and int(pinned_end_ticks) > int(anchor_ticks):
                fwd_band = _clamp_segment(ax_raw, p1_x, track_left, track_right)
            sx = p0_x if p0_x is not None else ax_raw
            ex = p1_x if p1_x is not None else ax_raw
            start_handle_rect, end_handle_rect = compute_handle_rects(
                sx, ex, band_top, handle_height, track_left, track_right
            )
        elif p0_x is not None and p1_x is not None:
            fwd_band = _clamp_segment(p0_x, p1_x, track_left, track_right)

        if int(falloff_frames) > 0:
            if falloff_left_ticks is not None and p0_x is not None:
                fl_x = timeline_time_to_x(
                    falloff_left_ticks, start_ticks, stop_ticks, track_left, track_width
                )
                if fl_x is not None and fl_x < p0_x:
                    seg = _clamp_segment(fl_x, p0_x, track_left, track_right)
                    if seg is not None:
                        falloff_bands.append(seg)
            if falloff_right_ticks is not None and p1_x is not None:
                fr_x = timeline_time_to_x(
                    falloff_right_ticks, start_ticks, stop_ticks, track_left, track_width
                )
                if fr_x is not None and fr_x > p1_x:
                    seg = _clamp_segment(p1_x, fr_x, track_left, track_right)
                    if seg is not None:
                        falloff_bands.append(seg)

    if active_direction == "forward":
        if unpinned_preview:
            direction_text = "FWD -> +%df (UNPINNED)" % int(fwd_frames)
        else:
            direction_text = "FWD -> +%df" % int(fwd_frames)
    elif active_direction == "backward":
        if unpinned_preview:
            direction_text = "<- BWD -%df (UNPINNED)" % int(bwd_frames)
        else:
            direction_text = "<- BWD -%df" % int(bwd_frames)
    else:
        direction_text = ""

    anchor_label = (
        "PIN F%d" % int(anchor_frame)
        if anchor_frame is not None
        else "PIN"
    )
    if direction_text:
        pill_text = "%s | %s" % (anchor_label, direction_text)
    elif staged:
        pill_text = "%s [-%df..+%df]" % (
            anchor_label,
            int(bwd_frames),
            int(fwd_frames),
        )
    else:
        pill_text = anchor_label

    return {
        "width": w,
        "height": h,
        "start_ticks": int(start_ticks) if start_ticks is not None else None,
        "stop_ticks": int(stop_ticks) if stop_ticks is not None else None,
        "track_left": track_left,
        "track_right": track_right,
        "track_width": track_width,
        "anchor_x": anchor_x,
        "anchor_label": anchor_label,
        "bwd_band": bwd_band,
        "fwd_band": fwd_band,
        "falloff_bands": falloff_bands,
        "start_handle_rect": start_handle_rect,
        "end_handle_rect": end_handle_rect,
        "hovered_handle": hovered_handle,
        "dragging_handle": dragging_handle,
        "active_direction": active_direction,
        "direction_text": direction_text,
        "pill_text": pill_text,
        "unpinned_preview": bool(unpinned_preview),
        "staged": bool(staged),
        "mode": str(mode),
    }


def _make_timeline_overlay_widget_class(qt_core: Any, qt_gui: Any, qt_widgets: Any) -> Any:
    """Create the transparent sibling overlay QWidget subclass for the Timeline pane."""
    qwidget_cls = qt_widgets.QWidget

    class _FootPinTimelineOverlayWidget(qwidget_cls):
        def __init__(self, parent: Any = None) -> None:
            super().__init__(parent)
            self._geometry: Dict[str, Any] = {}
            self.setObjectName("MobuToolsFootPinTimelineOverlay")
            self.setFocusPolicy(_qt_enum(qt_core.Qt, "FocusPolicy", "NoFocus"))
            self.setAttribute(
                _qt_enum(qt_core.Qt, "WidgetAttribute", "WA_TransparentForMouseEvents"),
                True,
            )
            self.setAttribute(
                _qt_enum(qt_core.Qt, "WidgetAttribute", "WA_NoSystemBackground"),
                True,
            )
            self.setAttribute(
                _qt_enum(qt_core.Qt, "WidgetAttribute", "WA_TranslucentBackground"),
                True,
            )

        def set_overlay_geometry(self, geometry: Dict[str, Any]) -> None:
            self._geometry = dict(geometry or {})
            self.update()

        def paintEvent(self, event: Any) -> None:
            geom = self._geometry
            if not geom:
                return
            w = float(self.width())
            h = float(self.height())
            if w <= 2.0 or h <= 2.0:
                return

            painter = qt_gui.QPainter(self)
            try:
                painter.setRenderHint(
                    _qt_enum(qt_gui.QPainter, "RenderHint", "Antialiasing"),
                    True,
                )
                painter.setRenderHint(
                    _qt_enum(qt_gui.QPainter, "RenderHint", "TextAntialiasing"),
                    True,
                )

                band_top = 2.0
                band_height = max(6.0, min(14.0, h * 0.34))
                active_dir = geom.get("active_direction")
                unpinned = bool(geom.get("unpinned_preview"))

                # Falloff edge bands (amber)
                for seg in geom.get("falloff_bands") or ():
                    x0, x1 = float(seg[0]), float(seg[1])
                    rect = qt_core.QRectF(x0, band_top + 1.0, max(2.0, x1 - x0), band_height - 2.0)
                    painter.setPen(qt_gui.QPen(qt_gui.QColor(255, 196, 70, 175), 1.0))
                    painter.setBrush(qt_gui.QColor(255, 196, 70, 52))
                    painter.drawRect(rect)

                # Backward range band (cyan)
                bwd_band = geom.get("bwd_band")
                if bwd_band is not None:
                    x0, x1 = float(bwd_band[0]), float(bwd_band[1])
                    alpha_fill = 55 if unpinned and active_dir == "backward" else (
                        110 if active_dir == "backward" else 70
                    )
                    pen_style = (
                        _qt_enum(qt_core.Qt, "PenStyle", "DashLine")
                        if unpinned and active_dir == "backward"
                        else _qt_enum(qt_core.Qt, "PenStyle", "SolidLine")
                    )
                    pen = qt_gui.QPen(qt_gui.QColor(80, 210, 255, 225), 1.4, pen_style)
                    painter.setPen(pen)
                    painter.setBrush(qt_gui.QColor(60, 185, 240, alpha_fill))
                    painter.drawRect(
                        qt_core.QRectF(x0, band_top, max(2.0, x1 - x0), band_height)
                    )

                # Forward range band (emerald)
                fwd_band = geom.get("fwd_band")
                if fwd_band is not None:
                    x0, x1 = float(fwd_band[0]), float(fwd_band[1])
                    alpha_fill = 55 if unpinned and active_dir == "forward" else (
                        110 if active_dir == "forward" else 70
                    )
                    pen_style = (
                        _qt_enum(qt_core.Qt, "PenStyle", "DashLine")
                        if unpinned and active_dir == "forward"
                        else _qt_enum(qt_core.Qt, "PenStyle", "SolidLine")
                    )
                    pen = qt_gui.QPen(qt_gui.QColor(70, 235, 150, 225), 1.4, pen_style)
                    painter.setPen(pen)
                    painter.setBrush(qt_gui.QColor(55, 210, 130, alpha_fill))
                    painter.drawRect(
                        qt_core.QRectF(x0, band_top, max(2.0, x1 - x0), band_height)
                    )

                # Anchor marker F0 (amber/gold vertical line + top diamond)
                anchor_x = geom.get("anchor_x")
                if anchor_x is not None:
                    ax = float(anchor_x)
                    line_pen = qt_gui.QPen(qt_gui.QColor(255, 214, 70, 240), 2.0)
                    painter.setPen(line_pen)
                    painter.drawLine(
                        qt_core.QPointF(ax, 2.0),
                        qt_core.QPointF(ax, h - 2.0),
                    )
                    diamond = qt_gui.QPolygonF([
                        qt_core.QPointF(ax, 1.0),
                        qt_core.QPointF(ax + 4.5, 5.5),
                        qt_core.QPointF(ax, 10.0),
                        qt_core.QPointF(ax - 4.5, 5.5),
                    ])
                    painter.setBrush(qt_gui.QColor(255, 214, 70, 240))
                    painter.setPen(qt_gui.QPen(qt_gui.QColor(35, 28, 12, 220), 1.0))
                    painter.drawPolygon(diamond)

                # Draggable [Start] (cyan) and [End] (emerald) handles
                hovered_handle = geom.get("hovered_handle")
                dragging_handle = geom.get("dragging_handle")
                for h_name, h_rect_key, base_rgb, is_active_side, is_left in (
                    (
                        "start",
                        "start_handle_rect",
                        (80, 210, 255),
                        active_dir == "backward",
                        True,
                    ),
                    (
                        "end",
                        "end_handle_rect",
                        (70, 235, 150),
                        active_dir == "forward",
                        False,
                    ),
                ):
                    h_rect = geom.get(h_rect_key)
                    if not h_rect:
                        continue
                    hx, hy, hw_r, hh_r = (
                        float(h_rect[0]),
                        float(h_rect[1]),
                        float(h_rect[2]),
                        float(h_rect[3]),
                    )
                    is_hot = dragging_handle == h_name or hovered_handle == h_name
                    r, g, b = base_rgb
                    fill_alpha = 230 if dragging_handle == h_name else (
                        205 if hovered_handle == h_name else (175 if is_active_side else 115)
                    )
                    border_width = 1.6 if (is_hot or is_active_side) else 1.0
                    border_col = (
                        qt_gui.QColor(255, 250, 220, 245)
                        if is_hot
                        else qt_gui.QColor(r, g, b, 240)
                    )
                    painter.setPen(qt_gui.QPen(border_col, border_width))
                    painter.setBrush(qt_gui.QColor(r, g, b, fill_alpha))
                    painter.drawRoundedRect(qt_core.QRectF(hx, hy, hw_r, hh_r), 2.5, 2.5)
                    # Draw chevron (< or >) inside grip
                    cx = hx + hw_r * 0.5
                    cy = hy + hh_r * 0.5
                    dx_c = 2.2 if is_left else -2.2
                    painter.setPen(qt_gui.QPen(qt_gui.QColor(18, 22, 26, 235), 1.4))
                    painter.drawLine(
                        qt_core.QPointF(cx + dx_c, cy - 3.0),
                        qt_core.QPointF(cx - dx_c, cy),
                    )
                    painter.drawLine(
                        qt_core.QPointF(cx - dx_c, cy),
                        qt_core.QPointF(cx + dx_c, cy + 3.0),
                    )

                # Pill badge (kept clear of F0 and End handle)
                pill_text = str(geom.get("pill_text") or "")
                if pill_text:
                    font = painter.font()
                    font.setPointSize(8)
                    font.setBold(True)
                    painter.setFont(font)
                    metrics = qt_gui.QFontMetrics(font)
                    pw = float(metrics.horizontalAdvance(pill_text) + 12)
                    ph = float(metrics.height() + 4)
                    track_left = float(geom.get("track_left", TIMELINE_LEFT_GUTTER))
                    track_right = float(geom.get("track_right", w - TIMELINE_RIGHT_GUTTER))
                    end_hr = geom.get("end_handle_rect")
                    if anchor_x is not None:
                        px = float(anchor_x) + 7.0
                    else:
                        px = track_left + 4.0
                    if end_hr is not None:
                        px = max(px, float(end_hr[0]) + float(end_hr[2]) + 6.0)
                    if px + pw > track_right - 2.0:
                        px = max(track_left + 2.0, track_right - pw - 2.0)
                    py = max(2.0, band_top + 1.0)

                    if active_dir == "forward":
                        border_color = qt_gui.QColor(70, 235, 150, 235)
                    elif active_dir == "backward":
                        border_color = qt_gui.QColor(80, 210, 255, 235)
                    else:
                        border_color = qt_gui.QColor(255, 214, 70, 225)

                    painter.setPen(qt_gui.QPen(border_color, 1.1))
                    painter.setBrush(qt_gui.QColor(20, 24, 28, 220))
                    painter.drawRoundedRect(qt_core.QRectF(px, py, pw, ph), 3.5, 3.5)
                    painter.setPen(qt_gui.QColor(242, 247, 250))
                    painter.drawText(
                        qt_core.QRectF(px + 6.0, py + 1.0, pw - 12.0, ph - 2.0),
                        _qt_enum(qt_core.Qt, "AlignmentFlag", "AlignCenter"),
                        pill_text,
                    )
            finally:
                painter.end()

    return _FootPinTimelineOverlayWidget


class FootPinTimelineOverlayController:
    """Manager-owned transparent sibling overlay on MotionBuilder's main Timeline."""

    def __init__(self, context: Any = None) -> None:
        self._context = context
        self._qt = _qt_modules()
        self._widget: Any = None
        self._host: Any = None
        self._widget_cls: Any = None
        self._last_state: Dict[str, Any] = {}
        self._last_geometry: Optional[Dict[str, Any]] = None
        self._overlay_global_rect: Optional[Tuple[float, float, float, float]] = None
        self._last_error: Optional[str] = None
        self._destroyed = False

    @property
    def widget(self) -> Any:
        return self._widget

    @property
    def overlay_global_rect(self) -> Optional[Tuple[float, float, float, float]]:
        return self._overlay_global_rect

    @property
    def last_geometry(self) -> Optional[Dict[str, Any]]:
        return self._last_geometry

    @property
    def last_state(self) -> Dict[str, Any]:
        return dict(self._last_state)

    def _visible_timeline_span(self) -> Tuple[Optional[int], Optional[int]]:
        """Read the visible Timeline zoom span, falling back to the active take span."""
        ctx = self._context
        if ctx is None:
            return None, None

        player = getattr(ctx, "player_control", None)
        if player is not None:
            try:
                start_t = _time_ticks(getattr(player, "ZoomWindowStart", None))
                stop_t = _time_ticks(getattr(player, "ZoomWindowStop", None))
                if start_t is not None and stop_t is not None and stop_t > start_t:
                    return start_t, stop_t
            except Exception:
                pass

        take = getattr(ctx, "take", None)
        if take is not None:
            try:
                span = getattr(take, "LocalTimeSpan", None)
                if span is not None:
                    start_t = _time_ticks(span.GetStart())
                    stop_t = _time_ticks(span.GetStop())
                    if start_t is not None and stop_t is not None and stop_t > start_t:
                        return start_t, stop_t
            except Exception:
                pass

        return None, None

    def _ensure_widget(self) -> Optional[Tuple[Any, Tuple[int, int, int, int]]]:
        """Attach or reattach the sibling overlay widget onto the Timeline pane host."""
        if self._destroyed or self._qt is None or self._context is None:
            return None

        find_surface = getattr(self._context, "find_ui_surface_attachment", None)
        if not callable(find_surface):
            return None

        try:
            attachment = find_surface("timeline")
        except Exception:
            attachment = None
        if not attachment:
            return None

        host, rect = attachment
        qt_core, qt_gui, qt_widgets, shib = self._qt
        if not _is_valid_qobject(host, shib):
            return None

        if self._widget_cls is None:
            self._widget_cls = _make_timeline_overlay_widget_class(
                qt_core, qt_gui, qt_widgets
            )

        same_parent = False
        if _is_valid_qobject(self._widget, shib):
            try:
                same_parent = self._widget.parentWidget() == host
            except Exception:
                same_parent = False

        if not _is_valid_qobject(self._widget, shib) or not same_parent:
            self._dispose_widget()
            self._widget = self._widget_cls(host)

        x, y, w, h = int(rect[0]), int(rect[1]), max(0, int(rect[2])), max(0, int(rect[3]))
        if w <= 2 or h <= 2:
            self._widget.hide()
            return None

        try:
            self._widget.setGeometry(x, y, w, h)
            self._widget.show()
            self._widget.raise_()
        except RuntimeError as exc:
            self._last_error = str(exc)
            self._dispose_widget()
            return None

        try:
            top_left = self._widget.mapToGlobal(qt_core.QPoint(0, 0))
            self._overlay_global_rect = (
                float(top_left.x()),
                float(top_left.y()),
                float(w),
                float(h),
            )
        except Exception:
            try:
                top_left = host.mapToGlobal(qt_core.QPoint(x, y))
                self._overlay_global_rect = (
                    float(top_left.x()),
                    float(top_left.y()),
                    float(w),
                    float(h),
                )
            except Exception:
                pass

        return self._widget, (x, y, w, h)

    def _dispose_widget(self) -> None:
        widget = self._widget
        self._widget = None
        self._host = None
        self._overlay_global_rect = None
        if widget is None:
            return
        shib = self._qt[3] if self._qt is not None else None
        if not _is_valid_qobject(widget, shib):
            return
        try:
            widget.hide()
            widget.setParent(None)
            widget.deleteLater()
        except Exception:
            pass

    def update(self, state: Dict[str, Any]) -> Optional[Dict[str, Any]]:
        """Update and repaint the Timeline overlay from FootPinController state."""
        if self._destroyed:
            return None

        self._last_state = dict(state or {})
        start_ticks, stop_ticks = self._visible_timeline_span()

        attached = self._ensure_widget()
        if attached is not None:
            widget, (_x, _y, w, h) = attached
        else:
            widget = None
            w = float(self._last_state.get("fallback_width", 800.0))
            h = float(self._last_state.get("fallback_height", 36.0))
            fallback_rect = self._last_state.get("fallback_global_rect")
            if fallback_rect and len(fallback_rect) >= 4:
                self._overlay_global_rect = (
                    float(fallback_rect[0]),
                    float(fallback_rect[1]),
                    float(fallback_rect[2]),
                    float(fallback_rect[3]),
                )

        geom = compute_timeline_overlay_geometry(
            width=float(w),
            height=float(h),
            start_ticks=start_ticks,
            stop_ticks=stop_ticks,
            anchor_ticks=self._last_state.get("anchor_ticks"),
            anchor_frame=self._last_state.get("anchor_frame"),
            pinned_start_ticks=self._last_state.get("pinned_start_ticks"),
            pinned_end_ticks=self._last_state.get("pinned_end_ticks"),
            falloff_left_ticks=self._last_state.get("falloff_left_ticks"),
            falloff_right_ticks=self._last_state.get("falloff_right_ticks"),
            bwd_frames=int(self._last_state.get("bwd_frames", 0) or 0),
            fwd_frames=int(self._last_state.get("fwd_frames", 0) or 0),
            falloff_frames=int(self._last_state.get("falloff_frames", 0) or 0),
            active_direction=self._last_state.get("active_direction"),
            unpinned_preview=bool(self._last_state.get("unpinned_preview", False)),
            mode=str(self._last_state.get("mode", "click_range")),
            staged=bool(self._last_state.get("staged", False)),
            hovered_handle=self._last_state.get("hovered_handle"),
            dragging_handle=self._last_state.get("dragging_handle"),
        )
        self._last_geometry = geom

        if widget is not None:
            try:
                widget.set_overlay_geometry(geom)
            except RuntimeError:
                self._dispose_widget()

        return geom

    def contains_global_point(self, global_cursor: Optional[Tuple[float, float]]) -> bool:
        """Return True if global cursor lies inside the attached Timeline overlay."""
        if global_cursor is None or self._overlay_global_rect is None:
            return False
        gx, gy, gw, gh = self._overlay_global_rect
        cx, cy = float(global_cursor[0]), float(global_cursor[1])
        return gx <= cx <= (gx + gw) and gy <= cy <= (gy + gh)

    def hit_test_handle(self, global_cursor: Optional[Tuple[float, float]]) -> Optional[str]:
        """Return `'start'`, `'end'`, or `None` if cursor hits a Timeline handle."""
        if (
            self._destroyed
            or global_cursor is None
            or self._overlay_global_rect is None
            or self._last_geometry is None
        ):
            return None
        gx, gy, gw, gh = self._overlay_global_rect
        lx = float(global_cursor[0]) - float(gx)
        ly = float(global_cursor[1]) - float(gy)
        if (
            lx < -HANDLE_HIT_PAD_PX
            or lx > float(gw) + HANDLE_HIT_PAD_PX
            or ly < -HANDLE_HIT_PAD_PX
            or ly > float(gh) + HANDLE_HIT_PAD_PX
        ):
            return None
        return hit_test_timeline_handle(lx, ly, self._last_geometry)

    def global_x_to_frame(self, global_x: float, frame_ticks: int) -> Optional[int]:
        """Convert a global screen X coordinate to the nearest timeline frame."""
        if self._overlay_global_rect is None or self._last_geometry is None:
            return None
        gx = float(self._overlay_global_rect[0])
        return timeline_x_to_frame(
            float(global_x) - gx,
            self._last_geometry.get("start_ticks"),
            self._last_geometry.get("stop_ticks"),
            float(self._last_geometry.get("track_left", TIMELINE_LEFT_GUTTER)),
            float(self._last_geometry.get("track_width", 1.0)),
            int(frame_ticks),
        )

    def destroy(self) -> None:
        """Deterministically hide, detach, and schedule deletion of the overlay."""
        self._destroyed = True
        self._last_geometry = None
        self._last_state = {}
        self._overlay_global_rect = None
        self._dispose_widget()
