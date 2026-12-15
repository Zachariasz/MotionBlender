"""Click-through 3D Viewport overlay and compact NoFocus control bar."""

from __future__ import absolute_import

from .settings import (
    AIM_AXIS_LABELS,
    COLOR_MODE_LABELS,
    DISPLAY_MODE_LABELS,
    EDIT_MODE_LABELS,
    GRAB_MODE_LABELS,
    SPACE_MODE_LABELS,
)


AXIS_X_COLOR = (235, 65, 65, 240)
AXIS_Y_COLOR = (60, 225, 95, 240)
AXIS_Z_COLOR = (80, 145, 255, 240)
RIBBON_EDGE_B_TINT = (230, 95, 210, 210)
KEY_MARKER_FILL = (255, 245, 195, 245)
KEY_MARKER_STROKE = (25, 28, 36, 235)
CURRENT_MARKER_FILL = (255, 255, 255, 250)
CURRENT_MARKER_RING = (255, 200, 60, 245)
BRUSH_HIGHLIGHT_COLOR = (255, 215, 85, 245)


def _qt_modules():
    try:
        from PySide6 import QtCore, QtGui, QtWidgets
    except ImportError:
        from PySide2 import QtCore, QtGui, QtWidgets
    return QtCore, QtGui, QtWidgets


def _enum(container, nested_name, name):
    nested = getattr(container, nested_name, container)
    return getattr(nested, name)


_SHIBOKEN_IS_VALID = False


def _get_shiboken_is_valid():
    global _SHIBOKEN_IS_VALID
    fn = _SHIBOKEN_IS_VALID
    if fn is False:
        try:
            from shiboken6 import isValid as fn
        except ImportError:
            try:
                from shiboken2 import isValid as fn
            except ImportError:
                fn = None
        _SHIBOKEN_IS_VALID = fn
    return fn


def valid_widget(widget):
    if widget is None:
        return False
    is_valid = _get_shiboken_is_valid()
    if is_valid is not None:
        try:
            return bool(is_valid(widget))
        except Exception:
            pass
    try:
        widget.rect()
        return True
    except Exception:
        return False


def sweep_stale_rotation_path_widgets(exclude_widgets=()):
    """Hide and destroy any orphaned Rotation Motion Path Qt top-level widgets."""
    try:
        _QtCore, _QtGui, QtWidgets = _qt_modules()
        app = QtWidgets.QApplication.instance()
    except Exception:
        return 0
    if app is None:
        return 0
    excluded = {w for w in exclude_widgets if w is not None}
    target_names = (
        RotationPathOverlayWidget.OBJECT_NAME,
        RotationPathControlBar.OBJECT_NAME,
    )
    removed = 0
    try:
        candidates = list(app.topLevelWidgets())
    except Exception:
        candidates = []
    for widget in candidates:
        if widget in excluded or not valid_widget(widget):
            continue
        try:
            if str(widget.objectName() or "") in target_names:
                widget.hide()
                widget.setParent(None)
                widget.deleteLater()
                removed += 1
        except Exception:
            continue
    return removed


def _qcolor(QtGui, rgba, alpha_override=None):
    r, g, b = int(rgba[0]), int(rgba[1]), int(rgba[2])
    a = int(rgba[3]) if len(rgba) >= 4 else 255
    if alpha_override is not None:
        a = max(0, min(255, int(alpha_override)))
    return QtGui.QColor(r, g, b, a)


def _draw_polyline(painter, QtCore, points, pen):
    if len(points) < 2:
        return
    painter.setPen(pen)
    qpts = [QtCore.QPointF(float(x), float(y)) for x, y in points]
    painter.drawPolyline(qpts)


def _draw_line(painter, QtCore, p0, p1, pen):
    if p0 is None or p1 is None:
        return
    painter.setPen(pen)
    painter.drawLine(
        QtCore.QPointF(float(p0[0]), float(p0[1])),
        QtCore.QPointF(float(p1[0]), float(p1[1])),
    )


def _draw_diamond(painter, QtCore, QtGui, pt, radius, fill_color, stroke_color):
    x, y = float(pt[0]), float(pt[1])
    r = float(radius)
    poly = QtGui.QPolygonF(
        [
            QtCore.QPointF(x, y - r),
            QtCore.QPointF(x + r, y),
            QtCore.QPointF(x, y + r),
            QtCore.QPointF(x - r, y),
        ]
    )
    painter.setBrush(QtGui.QBrush(fill_color))
    painter.setPen(QtGui.QPen(stroke_color, 1.25))
    painter.drawPolygon(poly)


class RotationPathOverlayWidget(object):
    """Transparent, click-through overlay anchored to MotionBuilder's 3D Viewer."""

    OBJECT_NAME = "MobuRotationMotionPathOverlay"

    def __init__(self, parent_window=None):
        QtCore, QtGui, QtWidgets = _qt_modules()
        self.QtCore = QtCore
        self.QtGui = QtGui
        self.QtWidgets = QtWidgets
        self.payload = ()
        self.brush_state = {}
        self._hud_metrics_cache = None

        flags = (
            _enum(QtCore.Qt, "WindowType", "Tool")
            | _enum(QtCore.Qt, "WindowType", "FramelessWindowHint")
            | _enum(QtCore.Qt, "WindowType", "WindowStaysOnTopHint")
        )
        for opt in ("WindowDoesNotAcceptFocus", "WindowTransparentForInput"):
            try:
                flags |= _enum(QtCore.Qt, "WindowType", opt)
            except AttributeError:
                pass

        outer = self

        class _Canvas(QtWidgets.QWidget):
            def paintEvent(self, event):
                del event
                outer._paint(self)

        parent = parent_window if valid_widget(parent_window) else None
        self.widget = _Canvas(parent)
        self.widget.setObjectName(self.OBJECT_NAME)
        self.widget.setWindowFlags(flags)
        self.widget.setAttribute(
            _enum(QtCore.Qt, "WidgetAttribute", "WA_TranslucentBackground"),
            True,
        )
        self.widget.setAttribute(
            _enum(QtCore.Qt, "WidgetAttribute", "WA_TransparentForMouseEvents"),
            True,
        )
        try:
            self.widget.setAttribute(
                _enum(QtCore.Qt, "WidgetAttribute", "WA_ShowWithoutActivating"),
                True,
            )
        except AttributeError:
            pass
        try:
            self.widget.setFocusPolicy(
                _enum(QtCore.Qt, "FocusPolicy", "NoFocus")
            )
        except AttributeError:
            pass

    def set_rect(self, rect):
        if not valid_widget(self.widget) or rect is None:
            return
        self.widget.setGeometry(
            int(rect[0]), int(rect[1]), max(1, int(rect[2])), max(1, int(rect[3]))
        )

    def update_payload(self, payload, brush_state=None, repaint_immediately=False):
        del repaint_immediately
        self.payload = tuple(payload or ())
        self.brush_state = dict(brush_state or {})
        if not valid_widget(self.widget):
            return
        self.widget.update()

    def update_brush_state(self, brush_state):
        self.brush_state = dict(brush_state or {})
        if valid_widget(self.widget):
            self.widget.update()

    def raise_top(self):
        if valid_widget(self.widget) and self.widget.isVisible():
            try:
                self.widget.raise_()
            except Exception:
                pass

    def show(self):
        if valid_widget(self.widget):
            self.widget.show()
            try:
                self.widget.raise_()
            except Exception:
                pass

    def hide(self):
        if valid_widget(self.widget):
            self.widget.hide()

    def is_visible(self):
        return bool(valid_widget(self.widget) and self.widget.isVisible())

    def destroy(self):
        self.payload = ()
        self.brush_state = {}
        self._hud_metrics_cache = None
        if valid_widget(self.widget):
            try:
                self.widget.hide()
                self.widget.setParent(None)
                self.widget.deleteLater()
            except Exception:
                pass
        self.widget = None

    def _paint(self, widget):
        QtCore = self.QtCore
        QtGui = self.QtGui
        painter = QtGui.QPainter(widget)
        try:
            composition = getattr(QtGui.QPainter, "CompositionMode", QtGui.QPainter)
            painter.setCompositionMode(
                getattr(composition, "CompositionMode_Source")
            )
            painter.fillRect(widget.rect(), QtGui.QColor(0, 0, 0, 0))
            painter.setCompositionMode(
                getattr(composition, "CompositionMode_SourceOver")
            )
        except Exception:
            pass
        painter.setRenderHint(
            _enum(QtGui.QPainter, "RenderHint", "Antialiasing"),
            True,
        )
        try:
            for item in self.payload:
                self._paint_track(painter, QtCore, QtGui, item)
            if self.brush_state:
                self._paint_brush_hud(painter, QtCore, QtGui, widget.rect())
        finally:
            painter.end()

    def _paint_brush_hud(self, painter, QtCore, QtGui, widget_rect):
        solid_pen = _enum(QtCore.Qt, "PenStyle", "SolidLine")
        dash_pen = _enum(QtCore.Qt, "PenStyle", "DashLine")
        no_brush = _enum(QtCore.Qt, "BrushStyle", "NoBrush")

        for pt in self.brush_state.get("highlight_points", ()) or ():
            if pt is None:
                continue
            painter.setPen(QtGui.QPen(QtGui.QColor(15, 18, 24, 220), 1.4))
            painter.setBrush(QtGui.QBrush(_qcolor(QtGui, BRUSH_HIGHLIGHT_COLOR)))
            painter.drawEllipse(
                QtCore.QPointF(float(pt[0]), float(pt[1])),
                4.2,
                4.2,
            )

        drag_line = self.brush_state.get("drag_line")
        if drag_line is not None and drag_line[0] is not None and drag_line[1] is not None:
            pen = QtGui.QPen(QtGui.QColor(255, 185, 80, 220), 1.6, dash_pen)
            _draw_line(painter, QtCore, drag_line[0], drag_line[1], pen)

        circle = self.brush_state.get("brush_circle")
        if circle is not None:
            cx, cy, radius, rgba = circle
            painter.setBrush(no_brush)
            painter.setPen(QtGui.QPen(QtGui.QColor(12, 16, 22, 150), 2.6, solid_pen))
            painter.drawEllipse(QtCore.QPointF(float(cx), float(cy)), float(radius), float(radius))
            painter.setPen(QtGui.QPen(_qcolor(QtGui, rgba), 1.5, solid_pen))
            painter.drawEllipse(QtCore.QPointF(float(cx), float(cy)), float(radius), float(radius))

        hud_text = self.brush_state.get("text")
        if hud_text:
            hud_str = str(hud_text)
            font = painter.font()
            font.setPointSize(9)
            font.setBold(False)
            painter.setFont(font)
            cached = self._hud_metrics_cache
            if cached is not None and cached[0] == hud_str:
                tw, th = cached[1], cached[2]
            else:
                metrics = painter.fontMetrics()
                tw = metrics.horizontalAdvance(hud_str) + 16
                th = metrics.height() + 8
                self._hud_metrics_cache = (hud_str, tw, th)
            bx = 12
            by = max(12, int(widget_rect.height()) - th - 12)
            bg_rect = QtCore.QRectF(bx, by, min(tw, max(80, widget_rect.width() - 24)), th)
            painter.setPen(QtGui.QPen(QtGui.QColor(95, 190, 245, 145), 1.0))
            painter.setBrush(QtGui.QBrush(QtGui.QColor(20, 24, 32, 215)))
            painter.drawRoundedRect(bg_rect, 4.0, 4.0)
            painter.setPen(QtGui.QColor(232, 240, 250, 245))
            painter.drawText(
                bg_rect.adjusted(8, 0, -8, 0),
                _enum(QtCore.Qt, "AlignmentFlag", "AlignVCenter")
                | _enum(QtCore.Qt, "AlignmentFlag", "AlignLeft"),
                hud_str,
            )

    def _paint_track(self, painter, QtCore, QtGui, item):
        mode = item.get("display_mode", "ribbon")
        space_mode = item.get("space_mode", "world")
        color = item.get("color", (80, 215, 255, 235))
        solid_pen = _enum(QtCore.Qt, "PenStyle", "SolidLine")
        dash_pen = _enum(QtCore.Qt, "PenStyle", "DashLine")
        no_pen = _enum(QtCore.Qt, "PenStyle", "NoPen")
        round_cap = _enum(QtCore.Qt, "PenCapStyle", "RoundCap")

        anchor_now = item.get("anchor_now")
        if space_mode in ("pivot", "local") and anchor_now is not None:
            ax, ay = float(anchor_now[0]), float(anchor_now[1])
            ring_pen = QtGui.QPen(_qcolor(QtGui, color, 130), 1.2, dash_pen)
            painter.setPen(ring_pen)
            painter.setBrush(_enum(QtCore.Qt, "BrushStyle", "NoBrush"))
            painter.drawEllipse(QtCore.QPointF(ax, ay), 6.0, 6.0)

        dim_segments = item.get("dim_segments", ())
        if dim_segments:
            dim_pen = QtGui.QPen(_qcolor(QtGui, color, 55), 1.25, solid_pen)
            for seg in dim_segments:
                _draw_polyline(painter, QtCore, seg, dim_pen)

        if mode in ("ribbon", "ribbon_triads"):
            quads = item.get("ribbon_quads", ())
            painter.setPen(no_pen)
            for q_pts, q_rgba in quads:
                poly = QtGui.QPolygonF(
                    [QtCore.QPointF(float(x), float(y)) for x, y in q_pts]
                )
                painter.setBrush(QtGui.QBrush(_qcolor(QtGui, q_rgba)))
                painter.drawPolygon(poly)

            edge_a_segs = item.get("ribbon_edge_a_segments", ())
            edge_b_segs = item.get("ribbon_edge_b_segments", ())
            if item.get("color_mode") == "glitch":
                pen_a = QtGui.QPen(QtGui.QColor(75, 140, 195, 100), 1.15, solid_pen)
                pen_b = QtGui.QPen(QtGui.QColor(110, 165, 205, 85), 1.05, solid_pen)
            else:
                pen_a = QtGui.QPen(_qcolor(QtGui, color, 195), 1.35, solid_pen)
                pen_b = QtGui.QPen(
                    _qcolor(QtGui, RIBBON_EDGE_B_TINT, 175), 1.25, solid_pen
                )
            for seg in edge_a_segs:
                _draw_polyline(painter, QtCore, seg, pen_a)
            for seg in edge_b_segs:
                _draw_polyline(painter, QtCore, seg, pen_b)

            fins = item.get("ribbon_fins", ())
            for p_left, p_right, fin_rgba in fins:
                fin_pen = QtGui.QPen(_qcolor(QtGui, fin_rgba, 150), 1.0, solid_pen)
                _draw_line(painter, QtCore, p_left, p_right, fin_pen)

        if mode in ("ribbon", "triads", "ribbon_triads"):
            active_polylines = item.get("active_tip_polylines", ())
            if active_polylines:
                bg_pen = QtGui.QPen(QtGui.QColor(12, 16, 22, 120), 4.0, solid_pen)
                bg_pen.setCapStyle(round_cap)
                fg_pen = QtGui.QPen(_qcolor(QtGui, color), 2.2, solid_pen)
                fg_pen.setCapStyle(round_cap)
                for seg in active_polylines:
                    _draw_polyline(painter, QtCore, seg, bg_pen)
                    _draw_polyline(painter, QtCore, seg, fg_pen)
            else:
                colored_segs = item.get("colored_tip_segments", ())
                bg_pen_norm = QtGui.QPen(QtGui.QColor(12, 16, 22, 120), 4.0, solid_pen)
                bg_pen_norm.setCapStyle(round_cap)
                for p0, p1, seg_rgba, width in colored_segs:
                    _draw_line(painter, QtCore, p0, p1, bg_pen_norm)
                    fg_pen = QtGui.QPen(_qcolor(QtGui, seg_rgba), width, solid_pen)
                    fg_pen.setCapStyle(round_cap)
                    _draw_line(painter, QtCore, p0, p1, fg_pen)

        if mode == "xyz_trails":
            axis_trails = item.get("axis_trail_segments", {})
            is_glitch_mode = item.get("color_mode") == "glitch"
            act_alpha = 115 if is_glitch_mode else 225
            for axis_key, axis_rgba in (
                ("x", AXIS_X_COLOR),
                ("y", AXIS_Y_COLOR),
                ("z", AXIS_Z_COLOR),
            ):
                dim_list = axis_trails.get(axis_key + "_dim", ())
                dim_pen = QtGui.QPen(_qcolor(QtGui, axis_rgba, 45 if is_glitch_mode else 55), 1.2, solid_pen)
                for seg in dim_list:
                    _draw_polyline(painter, QtCore, seg, dim_pen)

                act_list = axis_trails.get(axis_key, ())
                act_pen = QtGui.QPen(_qcolor(QtGui, axis_rgba, act_alpha), 1.8 if is_glitch_mode else 2.1, solid_pen)
                act_pen.setCapStyle(round_cap)
                for seg in act_list:
                    _draw_polyline(painter, QtCore, seg, act_pen)

            axis_glitch_segs = item.get("axis_glitch_segments", ())
            if axis_glitch_segs:
                bg_pen_g = QtGui.QPen(QtGui.QColor(12, 16, 22, 135), 4.6, solid_pen)
                bg_pen_g.setCapStyle(round_cap)
                for p0, p1, seg_rgba, width in axis_glitch_segs:
                    _draw_line(painter, QtCore, p0, p1, bg_pen_g)
                    fg_pen_g = QtGui.QPen(_qcolor(QtGui, seg_rgba), width, solid_pen)
                    fg_pen_g.setCapStyle(round_cap)
                    _draw_line(painter, QtCore, p0, p1, fg_pen_g)

            cur_axis_tips = item.get("current_axis_tips", {})
            if anchor_now is not None:
                for axis_key, axis_rgba in (
                    ("x", AXIS_X_COLOR),
                    ("y", AXIS_Y_COLOR),
                    ("z", AXIS_Z_COLOR),
                ):
                    tip_pt = cur_axis_tips.get(axis_key)
                    if tip_pt is not None:
                        spoke_pen = QtGui.QPen(
                            _qcolor(QtGui, axis_rgba, 180), 1.5, dash_pen
                        )
                        _draw_line(painter, QtCore, anchor_now, tip_pt, spoke_pen)
                        painter.setPen(QtGui.QPen(QtGui.QColor(15, 18, 24, 220), 1.2))
                        painter.setBrush(QtGui.QBrush(_qcolor(QtGui, axis_rgba, 245)))
                        painter.drawEllipse(
                            QtCore.QPointF(float(tip_pt[0]), float(tip_pt[1])),
                            3.6,
                            3.6,
                        )

        if mode in ("triads", "ribbon_triads"):
            triads = item.get("triads", ())
            for origin, px, py, pz, is_current in triads:
                w = 2.4 if is_current else 1.55
                alpha = 250 if is_current else 210
                for end_pt, axis_rgba in (
                    (px, AXIS_X_COLOR),
                    (py, AXIS_Y_COLOR),
                    (pz, AXIS_Z_COLOR),
                ):
                    if end_pt is None:
                        continue
                    shadow = QtGui.QPen(
                        QtGui.QColor(10, 12, 16, 120), w + 1.4, solid_pen
                    )
                    shadow.setCapStyle(round_cap)
                    _draw_line(painter, QtCore, origin, end_pt, shadow)
                    pen = QtGui.QPen(_qcolor(QtGui, axis_rgba, alpha), w, solid_pen)
                    pen.setCapStyle(round_cap)
                    _draw_line(painter, QtCore, origin, end_pt, pen)

        key_points = item.get("key_points", ())
        if key_points:
            fill_c = _qcolor(QtGui, KEY_MARKER_FILL)
            stroke_c = _qcolor(QtGui, KEY_MARKER_STROKE)
            n_kp = len(key_points)
            last_kx = None
            last_ky = None
            for kp_i, kp in enumerate(key_points):
                kx, ky = float(kp[0]), float(kp[1])
                if 0 < kp_i < n_kp - 1 and last_kx is not None:
                    dx = kx - last_kx
                    dy = ky - last_ky
                    if (dx * dx + dy * dy) < 12.25:
                        continue
                _draw_diamond(painter, QtCore, QtGui, kp, 3.6, fill_c, stroke_c)
                last_kx = kx
                last_ky = ky

        glitch_markers = item.get("glitch_markers", ())
        if glitch_markers:
            no_brush = _enum(QtCore.Qt, "BrushStyle", "NoBrush")
            for gx, gy, sev, _frame_num, _score_deg in glitch_markers:
                pt = QtCore.QPointF(float(gx), float(gy))
                hot = float(sev) >= 1.5
                outer_r = 8.0 if hot else 6.8
                inner_r = 4.6 if hot else 4.0
                painter.setPen(no_pen)
                painter.setBrush(
                    QtGui.QBrush(QtGui.QColor(255, 35, 85, 80 if hot else 58))
                )
                painter.drawEllipse(pt, outer_r, outer_r)
                painter.setBrush(no_brush)
                painter.setPen(
                    QtGui.QPen(
                        QtGui.QColor(255, 55, 100, 240),
                        1.8 if hot else 1.5,
                        solid_pen,
                    )
                )
                painter.drawEllipse(pt, inner_r, inner_r)
                painter.setPen(no_pen)
                painter.setBrush(
                    QtGui.QBrush(QtGui.QColor(255, 240, 210, 245))
                )
                painter.drawEllipse(pt, 1.8, 1.8)

        current_tip = item.get("current_tip")
        if current_tip is not None and mode != "xyz_trails":
            if anchor_now is not None:
                spoke_pen = QtGui.QPen(
                    _qcolor(QtGui, CURRENT_MARKER_RING, 185), 1.4, dash_pen
                )
                _draw_line(painter, QtCore, anchor_now, current_tip, spoke_pen)

            cur_wing_a = item.get("current_wing_a")
            cur_wing_b = item.get("current_wing_b")
            if cur_wing_a is not None and cur_wing_b is not None:
                wing_pen = QtGui.QPen(
                    _qcolor(QtGui, CURRENT_MARKER_RING, 240), 2.2, solid_pen
                )
                wing_pen.setCapStyle(round_cap)
                _draw_line(painter, QtCore, cur_wing_b, cur_wing_a, wing_pen)
                painter.setPen(QtGui.QPen(QtGui.QColor(15, 18, 24, 220), 1.0))
                painter.setBrush(QtGui.QBrush(_qcolor(QtGui, color, 255)))
                painter.drawEllipse(
                    QtCore.QPointF(float(cur_wing_a[0]), float(cur_wing_a[1])),
                    3.2,
                    3.2,
                )

            cx, cy = float(current_tip[0]), float(current_tip[1])
            painter.setPen(QtGui.QPen(_qcolor(QtGui, CURRENT_MARKER_RING), 2.0))
            painter.setBrush(QtGui.QBrush(_qcolor(QtGui, CURRENT_MARKER_FILL)))
            painter.drawEllipse(QtCore.QPointF(cx, cy), 4.8, 4.8)

        frame_labels = item.get("frame_labels", ())
        if frame_labels:
            font = painter.font()
            font.setPointSize(8)
            font.setBold(True)
            painter.setFont(font)
            for lx, ly, text in frame_labels:
                px = float(lx) + 6.0
                py = float(ly) - 5.0
                painter.setPen(QtGui.QColor(10, 12, 16, 210))
                painter.drawText(QtCore.QPointF(px + 1.0, py + 1.0), str(text))
                painter.setPen(QtGui.QColor(235, 240, 248, 235))
                painter.drawText(QtCore.QPointF(px, py), str(text))


class RotationPathControlBar(object):
    """Compact NoFocus floating control bar pinned to the 3D Viewer corner."""

    OBJECT_NAME = "MobuRotationMotionPathControlBar"

    def __init__(self, callbacks, parent_window=None):
        QtCore, QtGui, QtWidgets = _qt_modules()
        self.QtCore = QtCore
        self.QtGui = QtGui
        self.QtWidgets = QtWidgets
        self._callbacks = dict(callbacks or {})

        flags = (
            _enum(QtCore.Qt, "WindowType", "Tool")
            | _enum(QtCore.Qt, "WindowType", "FramelessWindowHint")
            | _enum(QtCore.Qt, "WindowType", "WindowStaysOnTopHint")
        )
        try:
            flags |= _enum(QtCore.Qt, "WindowType", "WindowDoesNotAcceptFocus")
        except AttributeError:
            pass

        parent = parent_window if valid_widget(parent_window) else None
        self.widget = QtWidgets.QFrame(parent)
        self.widget.setObjectName(self.OBJECT_NAME)
        self.widget.setWindowFlags(flags)
        try:
            self.widget.setAttribute(
                _enum(QtCore.Qt, "WidgetAttribute", "WA_ShowWithoutActivating"),
                True,
            )
        except AttributeError:
            pass
        no_focus = _enum(QtCore.Qt, "FocusPolicy", "NoFocus")
        self.widget.setFocusPolicy(no_focus)
        self.widget.setStyleSheet(
            "QFrame#%s {"
            "  background-color: rgba(24, 28, 36, 228);"
            "  border: 1px solid rgba(95, 190, 245, 145);"
            "  border-radius: 5px;"
            "}"
            "QLabel {"
            "  color: #DCE7F5;"
            "  font-size: 11px;"
            "  font-weight: 600;"
            "  padding: 0px 4px;"
            "  background: transparent;"
            "}"
            "QPushButton {"
            "  color: #E5EEF9;"
            "  background-color: rgba(48, 56, 70, 225);"
            "  border: 1px solid rgba(110, 125, 148, 130);"
            "  border-radius: 3px;"
            "  padding: 2px 6px;"
            "  font-size: 11px;"
            "}"
            "QPushButton:hover {"
            "  background-color: rgba(70, 88, 112, 240);"
            "  border-color: rgba(115, 210, 255, 210);"
            "}"
            "QPushButton[active='true'] {"
            "  background-color: rgba(45, 130, 175, 240);"
            "  border-color: rgba(120, 220, 255, 245);"
            "  color: #FFFFFF;"
            "}"
            "QPushButton[edit='true'][active='true'] {"
            "  background-color: rgba(205, 120, 42, 240);"
            "  border-color: rgba(255, 195, 110, 245);"
            "  color: #FFFFFF;"
            "}"
            "QPushButton[glitch='true'] {"
            "  background-color: rgba(195, 42, 78, 240);"
            "  border-color: rgba(255, 125, 155, 245);"
            "  color: #FFFFFF;"
            "}"
            "QPushButton#CloseBtn:hover {"
            "  background-color: rgba(190, 55, 55, 230);"
            "  border-color: rgba(255, 120, 120, 230);"
            "}" % self.OBJECT_NAME
        )

        layout = QtWidgets.QHBoxLayout(self.widget)
        layout.setContentsMargins(6, 3, 6, 3)
        layout.setSpacing(4)

        self.title_label = QtWidgets.QLabel("RotPath")
        self.title_label.setFocusPolicy(no_focus)
        layout.addWidget(self.title_label)

        self.btn_edit = self._make_btn("View", "Cycle interaction mode: View / Grab / Smooth (Tab / G / S)", "cycle_edit", no_focus)
        self.btn_edit.setProperty("edit", "true")
        self.btn_grab_mode = self._make_btn("Swing", "Toggle Grab mode: Swing vs Twist (M / R)", "toggle_grab_mode", no_focus)
        self.btn_loop_pin = self._make_btn("Ends:Pin", "Toggle loop start/end key pinning (P)", "toggle_loop_pin", no_focus)
        self.btn_loop_pin.setVisible(False)
        self.btn_mode = self._make_btn("Ribbon", "Cycle display mode: Ribbon / Triads / XYZ (V)", "cycle_mode", no_focus)
        self.btn_space = self._make_btn("World", "Cycle reference space: World / Pivot / Local (B)", "cycle_space", no_focus)
        self.btn_aim = self._make_btn("Auto", "Cycle bone aim axis: Auto / +-X / +-Y / +-Z (N)", "cycle_aim", no_focus)
        self.btn_color = self._make_btn("Track", "Cycle color mode: Track / Speed / Glitch (C)", "toggle_color", no_focus)
        self.btn_glitch_thresh = self._make_btn("8°", "Cycle glitch sensitivity threshold: 4° / 8° / 15° / 25°", "cycle_glitch_thresh", no_focus)
        self.btn_glitch_thresh.setVisible(False)
        self.btn_window = self._make_btn("+-30f", "Cycle time window (W toggle, ,/. resize)", "cycle_window", no_focus)
        self.btn_radius_down = self._make_btn("-", "Decrease arm radius (Alt+[)", "radius_down", no_focus)
        self.btn_radius_up = self._make_btn("+", "Increase arm radius (Alt+])", "radius_up", no_focus)
        self.btn_pin = self._make_btn("Pin", "Pin current bones while editing parents (Shift+P)", "toggle_pin", no_focus)
        self.btn_refresh = self._make_btn("R", "Re-sample animation", "refresh", no_focus)
        self.btn_close = self._make_btn("x", "Hide Rotation Motion Path", "close", no_focus)
        self.btn_close.setObjectName("CloseBtn")

        for btn in (
            self.btn_edit,
            self.btn_grab_mode,
            self.btn_loop_pin,
            self.btn_mode,
            self.btn_space,
            self.btn_aim,
            self.btn_color,
            self.btn_glitch_thresh,
            self.btn_window,
            self.btn_radius_down,
            self.btn_radius_up,
            self.btn_pin,
            self.btn_refresh,
            self.btn_close,
        ):
            layout.addWidget(btn)

        self._last_state = None
        self._last_geometry = None
        self.widget.adjustSize()

    def _make_btn(self, text, tooltip, cb_key, no_focus):
        btn = self.QtWidgets.QPushButton(text, self.widget)
        btn.setToolTip(tooltip)
        btn.setFocusPolicy(no_focus)
        cb = self._callbacks.get(cb_key)
        if callable(cb):
            btn.clicked.connect(cb)
        return btn

    def update_state(
        self,
        settings,
        track_labels=(),
        pinned=False,
        edit_mode="view",
        has_loop=False,
        loop_pin_endpoints=True,
    ):
        if not valid_widget(self.widget):
            return
        em = str(edit_mode or "view").lower()
        gm = str(settings.get("grab_mode", "swing")).lower()
        color_mode = settings.get("color_mode", "track")
        thresh = float(settings.get("glitch_threshold_deg", 8.0))
        win_en = bool(settings.get("window_enabled", True))
        win_fr = int(settings.get("window_frames", 30))
        state_key = (
            tuple(str(t) for t in (track_labels or ())),
            bool(pinned),
            em,
            gm,
            bool(has_loop),
            bool(loop_pin_endpoints),
            settings.get("display_mode"),
            settings.get("space_mode"),
            settings.get("aim_axis"),
            color_mode,
            thresh,
            win_en,
            win_fr,
        )
        if state_key == self._last_state:
            return
        self._last_state = state_key
        self._last_geometry = None

        if not track_labels:
            title = "RotPath: (select bone)"
        elif len(track_labels) == 1:
            name = str(track_labels[0])
            if len(name) > 16:
                name = name[:14] + ".."
            title = "RotPath: %s" % name
        else:
            title = "RotPath: %d bones" % len(track_labels)
        self.title_label.setText(title)

        self.btn_edit.setText(EDIT_MODE_LABELS.get(em, "View"))
        self._set_active_prop(self.btn_edit, em != "view")

        self.btn_grab_mode.setText(GRAB_MODE_LABELS.get(gm, "Swing"))
        self.btn_grab_mode.setVisible(em == "grab")
        self._set_active_prop(self.btn_grab_mode, gm == "twist")

        show_loop_pin = bool(has_loop) and em in ("grab", "smooth")
        self.btn_loop_pin.setText("Ends:Pin" if loop_pin_endpoints else "Ends:Free")
        self.btn_loop_pin.setVisible(show_loop_pin)
        self._set_active_prop(self.btn_loop_pin, bool(loop_pin_endpoints))

        self.btn_mode.setText(
            DISPLAY_MODE_LABELS.get(settings.get("display_mode"), "Ribbon")
        )
        self.btn_space.setText(
            SPACE_MODE_LABELS.get(settings.get("space_mode"), "World")
        )
        self.btn_aim.setText(
            AIM_AXIS_LABELS.get(settings.get("aim_axis"), "Auto")
        )
        self.btn_color.setText(COLOR_MODE_LABELS.get(color_mode, "Track"))
        self._set_dynamic_prop(self.btn_color, "glitch", color_mode == "glitch")
        self._set_active_prop(self.btn_color, color_mode == "angular_speed")

        self.btn_glitch_thresh.setText("%g°" % thresh)
        self.btn_glitch_thresh.setVisible(color_mode == "glitch")
        self._set_dynamic_prop(
            self.btn_glitch_thresh, "glitch", color_mode == "glitch"
        )

        if win_en:
            self.btn_window.setText("±%df" % win_fr)
        else:
            self.btn_window.setText("Full")

        self.btn_pin.setText("Pinned" if pinned else "Pin")
        self._set_active_prop(self.btn_pin, bool(pinned))

        self.widget.adjustSize()

    @staticmethod
    def _set_dynamic_prop(button, prop_name, is_active):
        prop_key = str(prop_name)
        desired = "true" if is_active else "false"
        try:
            if button.property(prop_key) == desired:
                return
        except Exception:
            pass
        button.setProperty(prop_key, desired)
        try:
            style = button.style()
            if style is not None:
                style.unpolish(button)
                style.polish(button)
        except Exception:
            pass

    @classmethod
    def _set_active_prop(cls, button, is_active):
        cls._set_dynamic_prop(button, "active", is_active)

    def position_in_rect(self, rect):
        if not valid_widget(self.widget) or rect is None:
            return
        rx, ry, rw, _rh = (int(v) for v in rect)
        hint = self.widget.sizeHint()
        bw = int(hint.width()) if hint.isValid() and hint.width() > 0 else self.widget.width()
        bh = int(hint.height()) if hint.isValid() and hint.height() > 0 else self.widget.height()
        margin_x = 12
        margin_y = 34
        x = max(rx + 8, rx + rw - bw - margin_x)
        y = ry + margin_y
        geom = (x, y, bw, bh)
        if geom == self._last_geometry:
            return
        self._last_geometry = geom
        self.widget.setGeometry(x, y, bw, bh)

    def raise_top(self):
        if valid_widget(self.widget) and self.widget.isVisible():
            try:
                self.widget.raise_()
            except Exception:
                pass

    def show(self):
        if valid_widget(self.widget):
            self.widget.show()
            try:
                self.widget.raise_()
            except Exception:
                pass

    def hide(self):
        if valid_widget(self.widget):
            self.widget.hide()

    def destroy(self):
        if valid_widget(self.widget):
            try:
                self.widget.hide()
                self.widget.setParent(None)
                self.widget.deleteLater()
            except Exception:
                pass
        self.widget = None
