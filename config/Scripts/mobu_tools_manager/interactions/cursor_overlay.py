"""Shared cursor and viewport overlay presentation."""

from __future__ import absolute_import

import os


AXIS_COLORS = {
    "x": (235, 55, 55, 230),
    "y": (50, 220, 90, 230),
    "z": (75, 135, 255, 230),
}

CURSOR_STYLE_BY_OPERATION = {
    "move": "move",
    "rotate": "rotate",
    "scale": "scale",
    "flatten": "slider",
    "smooth_keys": "slider",
    "contact_lock": "slider",
    "knee_pop": "slider",
    "limb_pop_sculpt": "slider",
}
SCALE_CURSOR_ROTATION_OFFSET = 90.0
SCALE_CURSOR_SIZE_DIVISOR = 1.5
ROTATE_CURSOR_SIZE_DIVISOR = 1.5
ROTATE_TRACKBALL_RELATIVE_SCALE = 0.725


def _qt_modules():
    try:
        from PySide6 import QtCore, QtGui, QtWidgets
    except ImportError:
        from PySide2 import QtCore, QtGui, QtWidgets
    return QtCore, QtGui, QtWidgets


def _enum(container, nested_name, name):
    nested = getattr(container, nested_name, container)
    return getattr(nested, name)


def load_move_cursor():
    QtCore, QtGui, _QtWidgets = _qt_modules()
    scripts_root = os.path.dirname(
        os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    )
    icon_path = os.path.join(
        scripts_root,
        "custom",
        "icons",
        "4arrow.png",
    )
    if os.path.isfile(icon_path):
        pixmap = QtGui.QPixmap(icon_path)
        if not pixmap.isNull():
            target_width = max(1, int(round(pixmap.width() * 0.5)))
            target_height = max(1, int(round(pixmap.height() * 0.5)))
            transform = _enum(QtCore.Qt, "TransformationMode", "SmoothTransformation")
            pixmap = pixmap.scaled(
                target_width,
                target_height,
                _enum(QtCore.Qt, "AspectRatioMode", "KeepAspectRatio"),
                transform,
            )
            return QtGui.QCursor(
                pixmap,
                pixmap.width() // 2,
                pixmap.height() // 2,
            )
    return QtGui.QCursor(_enum(QtCore.Qt, "CursorShape", "SizeAllCursor"))


def load_blank_cursor():
    QtCore, QtGui, _QtWidgets = _qt_modules()
    return QtGui.QCursor(_enum(QtCore.Qt, "CursorShape", "BlankCursor"))


def load_slider_cursor():
    QtCore, QtGui, _QtWidgets = _qt_modules()
    return QtGui.QCursor(_enum(QtCore.Qt, "CursorShape", "SizeHorCursor"))


def _load_icon_pixmap(filename):
    _QtCore, QtGui, _QtWidgets = _qt_modules()
    scripts_root = os.path.dirname(
        os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    )
    icon_path = os.path.join(
        scripts_root,
        "custom",
        "icons",
        filename,
    )
    if not os.path.isfile(icon_path):
        return None
    pixmap = QtGui.QPixmap(icon_path)
    return None if pixmap.isNull() else pixmap


def load_scale_cursor_pixmap():
    return _load_icon_pixmap("2arrow.png")


def scale_cursor_draw_geometry(pixmap, radial_angle):
    source_width = float(pixmap.width())
    source_height = float(pixmap.height())
    return (
        float(radial_angle) + SCALE_CURSOR_ROTATION_OFFSET,
        source_width / SCALE_CURSOR_SIZE_DIVISOR,
        source_height / SCALE_CURSOR_SIZE_DIVISOR,
        source_width,
        source_height,
    )


def load_rotate_cursor_pixmaps():
    return {
        "orbit": _load_icon_pixmap("2arrow.png"),
        "trackball": _load_icon_pixmap("4arrow_colored.png"),
    }


def rotate_cursor_draw_angle(radial_angle, variant="orbit"):
    if str(variant or "orbit").lower() != "orbit":
        return 0.0
    # The orbit strategy already publishes the angle required by the vertical
    # two-arrow asset in MotionBuilder overlay coordinates. QPainter applies
    # that screen-space rotation directly; negating it here mirrors the
    # tangent and makes the cursor orbit in the opposite direction.
    return float(radial_angle)


def rotate_cursor_draw_geometry(pixmap, radial_angle, variant="orbit"):
    variant = str(variant or "orbit").lower()
    relative_scale = (
        ROTATE_TRACKBALL_RELATIVE_SCALE
        if variant == "trackball"
        else 1.0
    )
    scale = relative_scale / ROTATE_CURSOR_SIZE_DIVISOR
    return (
        rotate_cursor_draw_angle(radial_angle, variant),
        float(pixmap.width()) * scale,
        float(pixmap.height()) * scale,
        float(pixmap.width()),
        float(pixmap.height()),
    )


class InteractionOverlay(object):
    def __init__(self):
        QtCore, QtGui, QtWidgets = _qt_modules()
        self.QtCore = QtCore
        self.QtGui = QtGui
        self.QtWidgets = QtWidgets
        # This transient window owns active transform presentation and must
        # remain above MotionBuilder's native viewport until the interaction
        # commits or cancels.
        flags = (
            _enum(QtCore.Qt, "WindowType", "Tool")
            | _enum(QtCore.Qt, "WindowType", "FramelessWindowHint")
            | _enum(QtCore.Qt, "WindowType", "WindowStaysOnTopHint")
        )
        try:
            flags |= _enum(
                QtCore.Qt,
                "WindowType",
                "WindowDoesNotAcceptFocus",
            )
        except AttributeError:
            pass
        try:
            flags |= _enum(
                QtCore.Qt,
                "WindowType",
                "WindowTransparentForInput",
            )
        except AttributeError:
            pass

        outer = self

        class OverlayWidget(QtWidgets.QWidget):
            def paintEvent(self, event):
                outer._paint(self)

        self.widget = OverlayWidget()
        self.widget.setWindowFlags(flags)
        self.widget.setAttribute(
            _enum(QtCore.Qt, "WidgetAttribute", "WA_TranslucentBackground"),
            True,
        )
        self.widget.setAttribute(
            _enum(
                QtCore.Qt,
                "WidgetAttribute",
                "WA_TransparentForMouseEvents",
            ),
            True,
        )
        try:
            self.widget.setAttribute(
                _enum(
                    QtCore.Qt,
                    "WidgetAttribute",
                    "WA_ShowWithoutActivating",
                ),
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
        self.status = {}
        self.cursor_style = None
        self._hud_metrics_cache = None
        self.scale_cursor_pixmap = load_scale_cursor_pixmap()
        self.rotate_cursor_pixmaps = load_rotate_cursor_pixmaps()

    def set_cursor_style(self, style):
        value = str(style or "").strip().lower()
        self.cursor_style = value if value else None
        self.widget.update()

    def clear_status(self):
        self.status = {}
        try:
            visible = bool(self.widget.isVisible())
        except Exception:
            visible = False
        if visible:
            # Erase the translucent widget's backing store before it is hidden.
            # A queued update is too late: Qt can reuse the previous frame when
            # the next transform shows this shared widget.
            self.widget.repaint()
        else:
            self.widget.update()

    def set_rect(self, rect):
        self.widget.setGeometry(*[int(value) for value in rect])

    def show(self):
        self.widget.show()

    def repaint(self):
        self.widget.repaint()

    def hide(self):
        if self.status:
            self.clear_status()
        try:
            if self.QtWidgets.QWidget.mouseGrabber() is self.widget:
                self.widget.releaseMouse()
        except Exception:
            pass
        try:
            if self.QtWidgets.QWidget.keyboardGrabber() is self.widget:
                self.widget.releaseKeyboard()
        except Exception:
            pass
        try:
            self.widget.clearFocus()
        except Exception:
            pass
        self.widget.hide()

    def deleteLater(self):
        self.widget.deleteLater()

    def update(self, status):
        self.status = dict(status or {})
        self.widget.update()

    def _paint(self, widget):
        painter = self.QtGui.QPainter(widget)
        try:
            composition = getattr(
                self.QtGui.QPainter,
                "CompositionMode",
                self.QtGui.QPainter,
            )
            painter.setCompositionMode(
                getattr(composition, "CompositionMode_Source")
            )
            painter.fillRect(
                widget.rect(),
                self.QtGui.QColor(0, 0, 0, 0),
            )
            painter.setCompositionMode(
                getattr(composition, "CompositionMode_SourceOver")
            )
        except Exception:
            pass
        painter.setRenderHint(
            self.QtGui.QPainter.RenderHint.Antialiasing
            if hasattr(self.QtGui.QPainter, "RenderHint")
            else self.QtGui.QPainter.Antialiasing,
            True,
        )

        falloff_zones = self.status.get("falloff_zones") or ()
        if falloff_zones:
            falloff_fill = self.QtGui.QColor(255, 185, 70, 24)
            falloff_border = self.QtGui.QPen(
                self.QtGui.QColor(255, 195, 95, 130),
                1.0,
            )
            try:
                falloff_border.setStyle(
                    _enum(self.QtCore.Qt, "PenStyle", "DashLine")
                )
            except Exception:
                pass
            painter.setPen(falloff_border)
            painter.setBrush(falloff_fill)
            for zx, zy, zw, zh in falloff_zones:
                painter.drawRect(
                    self.QtCore.QRectF(
                        float(zx),
                        float(zy),
                        float(zw),
                        float(zh),
                    )
                )

        feather_zones = self.status.get("feather_zones") or ()
        if feather_zones:
            zone_rgba = self.status.get("zone_color")
            if zone_rgba and len(zone_rgba) >= 3:
                zr, zg, zb = (
                    int(zone_rgba[0]),
                    int(zone_rgba[1]),
                    int(zone_rgba[2]),
                )
                zone_fill = self.QtGui.QColor(zr, zg, zb, 36)
                zone_border = self.QtGui.QPen(
                    self.QtGui.QColor(zr, zg, zb, 130),
                    1.0,
                )
            else:
                zone_fill = self.QtGui.QColor(75, 165, 255, 34)
                zone_border = self.QtGui.QPen(
                    self.QtGui.QColor(110, 190, 255, 110),
                    1.0,
                )
            painter.setPen(zone_border)
            painter.setBrush(zone_fill)
            for zx, zy, zw, zh in feather_zones:
                painter.drawRect(
                    self.QtCore.QRectF(
                        float(zx),
                        float(zy),
                        float(zw),
                        float(zh),
                    )
                )

        brush_anchor_band = self.status.get("brush_anchor_band")
        if brush_anchor_band:
            ax0, ay0, ax1, ay1, anchor_rgba = brush_anchor_band
            anchor_color = self.QtGui.QColor(*anchor_rgba)
            anchor_pen = self.QtGui.QPen(anchor_color, 1.25)
            try:
                anchor_pen.setStyle(
                    _enum(self.QtCore.Qt, "PenStyle", "DashLine")
                )
            except Exception:
                pass
            painter.setPen(anchor_pen)
            painter.setBrush(
                _enum(self.QtCore.Qt, "BrushStyle", "NoBrush")
            )
            painter.drawLine(
                self.QtCore.QPointF(float(ax0), float(ay0)),
                self.QtCore.QPointF(float(ax0), float(ay1)),
            )
            painter.drawLine(
                self.QtCore.QPointF(float(ax1), float(ay0)),
                self.QtCore.QPointF(float(ax1), float(ay1)),
            )

        brush_band = self.status.get("brush_band")
        if brush_band:
            bx0, by0, bx1, by1, band_rgba = brush_band
            band_color = self.QtGui.QColor(*band_rgba)
            band_fill = self.QtGui.QColor(
                band_color.red(),
                band_color.green(),
                band_color.blue(),
                28,
            )
            painter.setPen(self.QtGui.QPen(band_color, 1.5))
            painter.setBrush(band_fill)
            painter.drawRect(
                self.QtCore.QRectF(
                    float(bx0),
                    float(by0),
                    float(bx1 - bx0),
                    float(by1 - by0),
                )
            )

        motion_paths = self.status.get("motion_paths") or ()
        if motion_paths:
            self._paint_motion_paths(painter, motion_paths)

        foot_pin = self.status.get("foot_pin_overlay")
        if isinstance(foot_pin, dict):
            self._paint_foot_pin(painter, foot_pin)

        highlight_points = self.status.get("highlight_points") or ()
        if highlight_points:
            painter.setPen(
                self.QtGui.QPen(self.QtGui.QColor(255, 215, 90, 230), 1.5)
            )
            painter.setBrush(self.QtGui.QColor(255, 200, 60, 170))
            for px, py in highlight_points:
                painter.drawEllipse(
                    self.QtCore.QPointF(float(px), float(py)),
                    3.5,
                    3.5,
                )

        brush_anchor_circle = self.status.get("brush_anchor_circle")
        if brush_anchor_circle:
            acx, acy, aradius, argba = brush_anchor_circle
            anchor_color = self.QtGui.QColor(*argba)
            anchor_pen = self.QtGui.QPen(anchor_color, 1.25)
            try:
                anchor_pen.setStyle(
                    _enum(self.QtCore.Qt, "PenStyle", "DashLine")
                )
            except Exception:
                pass
            painter.setPen(anchor_pen)
            painter.setBrush(
                _enum(self.QtCore.Qt, "BrushStyle", "NoBrush")
            )
            painter.drawEllipse(
                self.QtCore.QPointF(float(acx), float(acy)),
                float(aradius),
                float(aradius),
            )
            painter.setBrush(anchor_color)
            painter.drawEllipse(
                self.QtCore.QPointF(float(acx), float(acy)),
                2.0,
                2.0,
            )

        brush_circle = self.status.get("brush_circle")
        if brush_circle:
            cx, cy, radius, rgba = brush_circle
            ring_color = self.QtGui.QColor(*rgba)
            painter.setPen(self.QtGui.QPen(ring_color, 1.75))
            painter.setBrush(
                self.QtGui.QColor(
                    ring_color.red(),
                    ring_color.green(),
                    ring_color.blue(),
                    18,
                )
            )
            painter.drawEllipse(
                self.QtCore.QPointF(float(cx), float(cy)),
                float(radius),
                float(radius),
            )
            painter.setBrush(ring_color)
            painter.drawEllipse(
                self.QtCore.QPointF(float(cx), float(cy)),
                2.0,
                2.0,
            )

        radial_line = self.status.get("radial_line")
        if radial_line:
            radial_pen = self.QtGui.QPen(
                self.QtGui.QColor(255, 255, 255, 230),
                2.0,
            )
            radial_pen.setStyle(
                _enum(self.QtCore.Qt, "PenStyle", "DashLine")
            )
            painter.setPen(radial_pen)
            painter.drawLine(
                self.QtCore.QPointF(*radial_line[0]),
                self.QtCore.QPointF(*radial_line[1]),
            )

        axis = str(self.status.get("axis") or "").lower()
        line = self.status.get("axis_line")
        if axis in AXIS_COLORS and line:
            color = self.QtGui.QColor(*AXIS_COLORS[axis])
            painter.setPen(self.QtGui.QPen(color, 2.0))
            painter.drawLine(
                self.QtCore.QPointF(*line[0]),
                self.QtCore.QPointF(*line[1]),
            )

        cursor_point = self.status.get("cursor_point")
        if (
            self.cursor_style == "scale"
            and cursor_point
            and self.scale_cursor_pixmap is not None
        ):
            pixmap = self.scale_cursor_pixmap
            (
                angle,
                target_width,
                target_height,
                source_width,
                source_height,
            ) = scale_cursor_draw_geometry(
                pixmap,
                self.status.get("cursor_angle") or 0.0,
            )
            painter.save()
            painter.translate(self.QtCore.QPointF(*cursor_point))
            painter.rotate(angle)
            painter.drawPixmap(
                self.QtCore.QRectF(
                    -target_width * 0.5,
                    -target_height * 0.5,
                    target_width,
                    target_height,
                ),
                pixmap,
                self.QtCore.QRectF(
                    0.0,
                    0.0,
                    source_width,
                    source_height,
                ),
            )
            painter.restore()

        rotate_cursor = str(
            self.status.get("cursor_variant") or "orbit"
        ).lower()
        rotate_pixmap = self.rotate_cursor_pixmaps.get(rotate_cursor)
        if (
            self.cursor_style == "rotate"
            and cursor_point
            and rotate_pixmap is not None
        ):
            (
                angle,
                target_width,
                target_height,
                source_width,
                source_height,
            ) = rotate_cursor_draw_geometry(
                rotate_pixmap,
                self.status.get("cursor_angle") or 0.0,
                rotate_cursor,
            )
            painter.save()
            painter.translate(self.QtCore.QPointF(*cursor_point))
            painter.rotate(angle)
            painter.drawPixmap(
                self.QtCore.QRectF(
                    -target_width * 0.5,
                    -target_height * 0.5,
                    target_width,
                    target_height,
                ),
                rotate_pixmap,
                self.QtCore.QRectF(
                    0.0,
                    0.0,
                    source_width,
                    source_height,
                ),
            )
            painter.restore()

        motion_path_offset = self.status.get("motion_path_time_offset")
        if isinstance(motion_path_offset, dict):
            self._paint_motion_path_time_offset(
                painter, widget, motion_path_offset
            )
            painter.end()
            return

        warp_curve = self.status.get("warp_curve")
        if isinstance(warp_curve, dict):
            self._paint_warp_curve(painter, widget, warp_curve)
            painter.end()
            return

        slider = self.status.get("slider")
        if isinstance(slider, dict):
            self._paint_slider(painter, widget, slider)
            painter.end()
            return

        text = str(self.status.get("text") or "")
        if text:
            font = painter.font()
            font.setPointSize(10)
            painter.setFont(font)
            cached = self._hud_metrics_cache
            if cached is not None and cached[0] == text:
                width, height = cached[1], cached[2]
            else:
                metrics = self.QtGui.QFontMetrics(font)
                width = metrics.horizontalAdvance(text) + 20
                height = metrics.height() + 10
                self._hud_metrics_cache = (text, width, height)
            x = max(8, int((widget.width() - width) * 0.5))
            y = max(8, widget.height() - height - 18)
            background = self.QtGui.QColor(25, 25, 25, 215)
            painter.setPen(self.QtGui.QPen(self.QtGui.QColor(85, 85, 85, 230)))
            painter.setBrush(background)
            painter.drawRect(x, y, width, height)
            painter.setPen(self.QtGui.QColor(235, 235, 235))
            painter.drawText(
                self.QtCore.QRect(x + 10, y + 5, width - 20, height - 10),
                _enum(
                    self.QtCore.Qt,
                    "AlignmentFlag",
                    "AlignCenter",
                ),
                text,
            )
        painter.end()

    def _paint_motion_paths(self, painter, motion_paths):
        """Render 3D-projected motion path polylines, key dots, pins, and frame marker."""
        no_brush = _enum(self.QtCore.Qt, "BrushStyle", "NoBrush")
        dash_style = _enum(self.QtCore.Qt, "PenStyle", "DashLine")

        QPointF = self.QtCore.QPointF
        QPolygonF = getattr(self.QtGui, "QPolygonF", None)

        def _draw_segments(segments):
            for seg in segments or ():
                if len(seg) < 2:
                    continue
                qpts = [QPointF(float(pt[0]), float(pt[1])) for pt in seg]
                if QPolygonF is not None:
                    painter.drawPolyline(QPolygonF(qpts))
                else:
                    painter.drawPolyline(qpts)

        for entry in motion_paths:
            rgba = entry.get("color") or (95, 200, 255, 225)
            r, g, b = int(rgba[0]), int(rgba[1]), int(rgba[2])
            alpha = int(rgba[3]) if len(rgba) >= 4 else 225

            ghost_segments = entry.get("ghost_segments") or ()
            if ghost_segments:
                ghost_pen = self.QtGui.QPen(
                    self.QtGui.QColor(r, g, b, 105),
                    1.25,
                )
                try:
                    ghost_pen.setStyle(dash_style)
                except Exception:
                    pass
                painter.setPen(ghost_pen)
                painter.setBrush(no_brush)
                _draw_segments(ghost_segments)

            dim_segments = entry.get("dim_segments") or ()
            if dim_segments:
                painter.setPen(
                    self.QtGui.QPen(self.QtGui.QColor(r, g, b, 65), 1.5)
                )
                painter.setBrush(no_brush)
                _draw_segments(dim_segments)

            active_segments = entry.get("active_segments") or ()
            if active_segments:
                painter.setPen(
                    self.QtGui.QPen(self.QtGui.QColor(r, g, b, alpha), 2.2)
                )
                painter.setBrush(no_brush)
                _draw_segments(active_segments)

            endpoint_points = entry.get("endpoint_points") or ()
            if endpoint_points:
                painter.setPen(
                    self.QtGui.QPen(self.QtGui.QColor(24, 26, 30, 220), 1.1)
                )
                painter.setBrush(self.QtGui.QColor(175, 182, 195, 210))
                for px, py in endpoint_points:
                    painter.drawEllipse(
                        self.QtCore.QPointF(float(px), float(py)),
                        3.0,
                        3.0,
                    )

            key_points = entry.get("key_points") or ()
            if key_points:
                painter.setPen(
                    self.QtGui.QPen(self.QtGui.QColor(20, 22, 26, 200), 1.0)
                )
                painter.setBrush(self.QtGui.QColor(r, g, b, min(255, alpha + 20)))
                n_kp = len(key_points)
                last_kx = None
                last_ky = None
                for kp_i, (px, py) in enumerate(key_points):
                    fx = float(px)
                    fy = float(py)
                    if 0 < kp_i < n_kp - 1 and last_kx is not None:
                        dx = fx - last_kx
                        dy = fy - last_ky
                        if (dx * dx + dy * dy) < 12.25:
                            continue
                    painter.drawEllipse(
                        QPointF(fx, fy),
                        2.2,
                        2.2,
                    )
                    last_kx = fx
                    last_ky = fy

            locked_points = entry.get("locked_points") or ()
            if locked_points:
                painter.setPen(
                    self.QtGui.QPen(self.QtGui.QColor(30, 22, 20, 235), 1.2)
                )
                painter.setBrush(self.QtGui.QColor(255, 115, 75, 230))
                for px, py in locked_points:
                    painter.drawRect(
                        self.QtCore.QRectF(
                            float(px) - 3.0,
                            float(py) - 3.0,
                            6.0,
                            6.0,
                        )
                    )

            current_point = entry.get("current_point")
            if current_point is not None:
                painter.setPen(
                    self.QtGui.QPen(self.QtGui.QColor(255, 255, 255, 250), 1.8)
                )
                painter.setBrush(self.QtGui.QColor(80, 245, 150, 240))
                painter.drawEllipse(
                    self.QtCore.QPointF(
                        float(current_point[0]),
                        float(current_point[1]),
                    ),
                    4.8,
                    4.8,
                )

    def _paint_foot_pin(self, painter, payload):
        """Render 3D Foot Pin floor reticle, band/pinned/falloff dots, and range pill."""
        no_brush = _enum(self.QtCore.Qt, "BrushStyle", "NoBrush")
        dash_style = _enum(self.QtCore.Qt, "PenStyle", "DashLine")

        floor_ring = payload.get("floor_ring_points") or ()
        if len(floor_ring) >= 3:
            path = self.QtGui.QPainterPath()
            path.moveTo(float(floor_ring[0][0]), float(floor_ring[0][1]))
            for pt in floor_ring[1:]:
                path.lineTo(float(pt[0]), float(pt[1]))
            ring_pen = self.QtGui.QPen(
                self.QtGui.QColor(70, 235, 165, 220), 1.6
            )
            painter.setPen(ring_pen)
            painter.setBrush(self.QtGui.QColor(70, 235, 165, 26))
            painter.drawPath(path)

        floor_cross = payload.get("floor_cross_lines") or ()
        if floor_cross:
            painter.setPen(
                self.QtGui.QPen(self.QtGui.QColor(110, 245, 185, 210), 1.3)
            )
            painter.setBrush(no_brush)
            for p0, p1 in floor_cross:
                painter.drawLine(
                    self.QtCore.QPointF(float(p0[0]), float(p0[1])),
                    self.QtCore.QPointF(float(p1[0]), float(p1[1])),
                )

        drop_line = payload.get("floor_drop_line")
        if drop_line and len(drop_line) == 2:
            drop_pen = self.QtGui.QPen(
                self.QtGui.QColor(120, 235, 255, 190), 1.25
            )
            try:
                drop_pen.setStyle(dash_style)
            except Exception:
                pass
            painter.setPen(drop_pen)
            painter.setBrush(no_brush)
            painter.drawLine(
                self.QtCore.QPointF(float(drop_line[0][0]), float(drop_line[0][1])),
                self.QtCore.QPointF(float(drop_line[1][0]), float(drop_line[1][1])),
            )

        band_points = payload.get("band_points") or ()
        if band_points:
            painter.setPen(
                self.QtGui.QPen(self.QtGui.QColor(20, 32, 38, 200), 1.0)
            )
            painter.setBrush(self.QtGui.QColor(90, 215, 255, 190))
            for px, py in band_points:
                painter.drawEllipse(
                    self.QtCore.QPointF(float(px), float(py)), 3.0, 3.0
                )

        falloff_points = payload.get("falloff_points") or ()
        if falloff_points:
            painter.setPen(
                self.QtGui.QPen(self.QtGui.QColor(35, 24, 15, 220), 1.1)
            )
            painter.setBrush(self.QtGui.QColor(255, 185, 65, 230))
            for px, py in falloff_points:
                painter.drawEllipse(
                    self.QtCore.QPointF(float(px), float(py)), 3.5, 3.5
                )

        pinned_points = payload.get("pinned_points") or ()
        if pinned_points:
            painter.setPen(
                self.QtGui.QPen(self.QtGui.QColor(255, 255, 255, 245), 1.4)
            )
            painter.setBrush(self.QtGui.QColor(60, 235, 140, 245))
            for px, py in pinned_points:
                painter.drawEllipse(
                    self.QtCore.QPointF(float(px), float(py)), 4.5, 4.5
                )

        range_badge = payload.get("range_badge")
        if range_badge and len(range_badge) >= 3:
            bx, by, badge_text = (
                float(range_badge[0]),
                float(range_badge[1]),
                str(range_badge[2]),
            )
            accent_rgba = (
                tuple(int(c) for c in range_badge[3])
                if len(range_badge) >= 4 and range_badge[3] is not None
                else (70, 235, 150, 225)
            )
            font = painter.font()
            font.setPointSize(9)
            painter.setFont(font)
            metrics = self.QtGui.QFontMetrics(font)
            bw = metrics.horizontalAdvance(badge_text) + 14
            bh = metrics.height() + 8
            rx = max(6.0, bx)
            ry = max(6.0, by - float(bh) * 0.5)
            painter.setPen(
                self.QtGui.QPen(self.QtGui.QColor(*accent_rgba), 1.1)
            )
            painter.setBrush(self.QtGui.QColor(18, 24, 22, 215))
            painter.drawRoundedRect(
                self.QtCore.QRectF(rx, ry, float(bw), float(bh)), 4.0, 4.0
            )
            painter.setPen(self.QtGui.QColor(235, 250, 240))
            painter.drawText(
                self.QtCore.QRectF(rx + 7.0, ry + 3.0, float(bw - 14), float(bh - 6)),
                _enum(self.QtCore.Qt, "AlignmentFlag", "AlignCenter"),
                badge_text,
            )

    def _paint_slider(self, painter, widget, slider):
        """Render a Blender Breakdown-style bipolar or unipolar slider HUD."""
        mode = str(slider.get("mode") or "bipolar").strip().lower()
        is_unipolar = mode == "unipolar"
        subtitle = str(slider.get("subtitle") or "")
        custom_badges = slider.get("custom_badges") or ()

        widget_w = max(1, int(widget.width()))
        widget_h = max(1, int(widget.height()))
        max_panel_w = 580 if (is_unipolar or custom_badges) else 468
        panel_w = max(240, min(max_panel_w, widget_w - 24))
        panel_h = 88 if subtitle else 74
        panel_x = max(8, int((widget_w - panel_w) * 0.5))
        panel_y = max(8, int(widget_h - panel_h - 16))

        align_left = _enum(self.QtCore.Qt, "AlignmentFlag", "AlignLeft") | _enum(
            self.QtCore.Qt, "AlignmentFlag", "AlignVCenter"
        )
        align_right = _enum(self.QtCore.Qt, "AlignmentFlag", "AlignRight") | _enum(
            self.QtCore.Qt, "AlignmentFlag", "AlignVCenter"
        )
        align_center = _enum(self.QtCore.Qt, "AlignmentFlag", "AlignCenter")

        accent_rgba = slider.get("accent_color")
        if accent_rgba and len(accent_rgba) >= 3:
            ar, ag, ab = (
                int(accent_rgba[0]),
                int(accent_rgba[1]),
                int(accent_rgba[2]),
            )
            accent_fill = self.QtGui.QColor(ar, ag, ab, 210)
            accent_border = self.QtGui.QColor(
                min(255, ar + 30),
                min(255, ag + 30),
                min(255, ab + 30),
                245,
            )
            accent_text = self.QtGui.QColor(
                min(255, ar + 45),
                min(255, ag + 45),
                min(255, ab + 45),
            )
        else:
            accent_fill = self.QtGui.QColor(71, 114, 179, 235)
            accent_border = self.QtGui.QColor(102, 152, 224, 240)
            accent_text = self.QtGui.QColor(139, 184, 255)

        # Backdrop capsule
        backdrop_rect = self.QtCore.QRectF(
            float(panel_x),
            float(panel_y),
            float(panel_w),
            float(panel_h),
        )
        painter.setPen(self.QtGui.QPen(self.QtGui.QColor(88, 88, 88, 225), 1.0))
        painter.setBrush(self.QtGui.QColor(28, 28, 28, 234))
        painter.drawRoundedRect(backdrop_rect, 7.0, 7.0)

        pad_x = 14
        header_y = panel_y + 7
        header_h = 18

        # Right percentage readout
        percent_text = str(slider.get("percent_text") or "0%")
        if is_unipolar:
            factor = max(0.0, min(1.0, float(slider.get("factor") or 0.0)))
        else:
            factor = max(-1.0, min(1.0, float(slider.get("factor") or 0.0)))
        percent_font = painter.font()
        percent_font.setPointSize(9)
        percent_font.setBold(True)
        painter.setFont(percent_font)
        percent_metrics = self.QtGui.QFontMetrics(percent_font)
        percent_w = max(44, percent_metrics.horizontalAdvance(percent_text) + 6)
        percent_x = panel_x + panel_w - pad_x - percent_w
        painter.setPen(
            accent_text
            if abs(factor) > 0.0001
            else self.QtGui.QColor(238, 238, 238)
        )
        painter.drawText(
            self.QtCore.QRect(percent_x, header_y, percent_w, header_h),
            align_right,
            percent_text,
        )

        # Optional modifier/numeric/custom badges placed left of percentage readout
        badges = []
        if slider.get("numeric_text"):
            badges.append(
                (
                    "INPUT %s" % str(slider.get("numeric_text")),
                    self.QtGui.QColor(115, 198, 125, 220),
                )
            )
        if slider.get("snap"):
            badges.append(("SNAP", self.QtGui.QColor(94, 148, 224, 225)))
        if slider.get("precision"):
            badges.append(("PRECISION", self.QtGui.QColor(224, 168, 75, 225)))
        for badge_item in custom_badges:
            if not badge_item or len(badge_item) < 2:
                continue
            label_text, rgba = badge_item[0], badge_item[1]
            if not label_text:
                continue
            color = (
                self.QtGui.QColor(*rgba)
                if isinstance(rgba, (tuple, list)) and len(rgba) >= 3
                else self.QtGui.QColor(140, 190, 240, 225)
            )
            badges.append((str(label_text), color))

        badge_font = painter.font()
        badge_font.setPointSize(7)
        badge_font.setBold(True)
        painter.setFont(badge_font)
        badge_metrics = self.QtGui.QFontMetrics(badge_font)
        cursor_right = percent_x - 6
        for badge_text, badge_color in badges:
            bw = badge_metrics.horizontalAdvance(badge_text) + 10
            bx = cursor_right - bw
            if bx < panel_x + pad_x + 115:
                break
            brect = self.QtCore.QRectF(
                float(bx),
                float(header_y + 2),
                float(bw),
                float(header_h - 4),
            )
            painter.setPen(self.QtGui.QPen(badge_color, 1.0))
            painter.setBrush(
                self.QtGui.QColor(
                    badge_color.red(),
                    badge_color.green(),
                    badge_color.blue(),
                    38,
                )
            )
            painter.drawRoundedRect(brect, 3.0, 3.0)
            painter.setPen(badge_color)
            painter.drawText(
                self.QtCore.QRect(int(bx), header_y + 1, int(bw), header_h - 2),
                align_center,
                badge_text,
            )
            cursor_right = bx - 5

        # Left title
        title = str(slider.get("title") or "Flatten Keys")
        title_font = painter.font()
        title_font.setPointSize(9)
        title_font.setBold(True)
        painter.setFont(title_font)
        painter.setPen(self.QtGui.QColor(232, 232, 232))
        title_w = max(40, cursor_right - (panel_x + pad_x))
        painter.drawText(
            self.QtCore.QRect(panel_x + pad_x, header_y, title_w, header_h),
            align_left,
            title,
        )

        # Optional telemetry subtitle line (sensitivity, zone count, key count)
        if subtitle:
            sub_font = painter.font()
            sub_font.setPointSize(8)
            sub_font.setBold(False)
            painter.setFont(sub_font)
            painter.setPen(self.QtGui.QColor(186, 196, 210, 230))
            painter.drawText(
                self.QtCore.QRect(
                    panel_x + pad_x,
                    panel_y + 25,
                    panel_w - (pad_x * 2),
                    15,
                ),
                align_left,
                subtitle,
            )

        # Endpoint labels and track layout
        compact = panel_w < 360
        default_left = "0%" if is_unipolar else "-100%"
        default_right = "100%" if is_unipolar else "+100%"
        left_label = (
            default_left
            if compact
            else str(slider.get("left_label") or default_left)
        )
        right_label = (
            default_right
            if compact
            else str(slider.get("right_label") or default_right)
        )
        end_font = painter.font()
        end_font.setPointSize(8)
        end_font.setBold(False)
        painter.setFont(end_font)
        end_metrics = self.QtGui.QFontMetrics(end_font)
        left_w = end_metrics.horizontalAdvance(left_label) + 4
        right_w = end_metrics.horizontalAdvance(right_label) + 4

        track_y = panel_y + (46 if subtitle else 34)
        track_h = 10
        track_x = panel_x + pad_x + left_w + 8
        track_right = panel_x + panel_w - pad_x - right_w - 8
        track_w = max(80, track_right - track_x)

        painter.setPen(
            self.QtGui.QColor(190, 210, 240)
            if (not is_unipolar and factor < -0.0001)
            else self.QtGui.QColor(156, 156, 156)
        )
        painter.drawText(
            self.QtCore.QRect(
                panel_x + pad_x,
                track_y - 3,
                left_w,
                track_h + 6,
            ),
            align_left,
            left_label,
        )
        painter.setPen(
            self.QtGui.QColor(190, 210, 240)
            if factor > 0.0001
            else self.QtGui.QColor(156, 156, 156)
        )
        painter.drawText(
            self.QtCore.QRect(
                track_x + track_w + 8,
                track_y - 3,
                right_w,
                track_h + 6,
            ),
            align_right,
            right_label,
        )

        # Slider track background
        track_rect = self.QtCore.QRectF(
            float(track_x),
            float(track_y),
            float(track_w),
            float(track_h),
        )
        painter.setPen(self.QtGui.QPen(self.QtGui.QColor(74, 74, 74, 225), 1.0))
        painter.setBrush(self.QtGui.QColor(18, 18, 18, 242))
        painter.drawRoundedRect(track_rect, 3.0, 3.0)

        # Tick marks and active fill bar
        if is_unipolar:
            for step in range(0, 11):
                frac = float(step) / 10.0
                tx = float(track_x) + frac * float(track_w)
                if step in (0, 5, 10):
                    tick_pen = self.QtGui.QPen(
                        self.QtGui.QColor(145, 145, 145, 215),
                        1.2 if step == 5 else 1.0,
                    )
                    y0 = float(track_y) - 2.5
                    y1 = float(track_y + track_h) + 2.5
                else:
                    tick_pen = self.QtGui.QPen(
                        self.QtGui.QColor(92, 92, 92, 165),
                        1.0,
                    )
                    y0 = float(track_y) + 1.0
                    y1 = float(track_y + track_h) - 1.0
                painter.setPen(tick_pen)
                painter.drawLine(
                    self.QtCore.QPointF(tx, y0),
                    self.QtCore.QPointF(tx, y1),
                )

            handle_x = float(track_x) + (factor * float(track_w))
            fill_span = handle_x - float(track_x)
            if fill_span >= 0.75:
                fill_rect = self.QtCore.QRectF(
                    float(track_x),
                    float(track_y) + 1.0,
                    fill_span,
                    float(track_h) - 2.0,
                )
                painter.setPen(self.QtGui.QPen(accent_border, 1.0))
                painter.setBrush(accent_fill)
                painter.drawRoundedRect(fill_rect, 2.0, 2.0)
        else:
            for step in range(-10, 11):
                frac = float(step + 10) / 20.0
                tx = float(track_x) + frac * float(track_w)
                if step == 0:
                    tick_pen = self.QtGui.QPen(
                        self.QtGui.QColor(196, 196, 196, 235),
                        1.5,
                    )
                    y0 = float(track_y) - 4.0
                    y1 = float(track_y + track_h) + 4.0
                elif step in (-10, -5, 5, 10):
                    tick_pen = self.QtGui.QPen(
                        self.QtGui.QColor(135, 135, 135, 205),
                        1.0,
                    )
                    y0 = float(track_y) - 2.5
                    y1 = float(track_y + track_h) + 2.5
                else:
                    tick_pen = self.QtGui.QPen(
                        self.QtGui.QColor(92, 92, 92, 165),
                        1.0,
                    )
                    y0 = float(track_y) + 1.0
                    y1 = float(track_y + track_h) - 1.0
                painter.setPen(tick_pen)
                painter.drawLine(
                    self.QtCore.QPointF(tx, y0),
                    self.QtCore.QPointF(tx, y1),
                )

            center_x = float(track_x) + (float(track_w) * 0.5)
            handle_x = float(track_x) + (((factor + 1.0) * 0.5) * float(track_w))
            fill_span = abs(handle_x - center_x)
            if fill_span >= 0.75:
                fill_rect = self.QtCore.QRectF(
                    min(center_x, handle_x),
                    float(track_y) + 1.0,
                    fill_span,
                    float(track_h) - 2.0,
                )
                painter.setPen(self.QtGui.QPen(accent_border, 1.0))
                painter.setBrush(accent_fill)
                painter.drawRoundedRect(fill_rect, 2.0, 2.0)

        # Crisp white handle indicator pill
        handle_rect = self.QtCore.QRectF(
            handle_x - 3.0,
            float(track_y) - 3.0,
            6.0,
            float(track_h) + 6.0,
        )
        painter.setPen(self.QtGui.QPen(accent_fill, 1.2))
        painter.setBrush(self.QtGui.QColor(246, 246, 246, 250))
        painter.drawRoundedRect(handle_rect, 2.5, 2.5)

        # Bottom subtle hint line
        hint = str(slider.get("hint") or "")
        if hint:
            hint_font = painter.font()
            hint_font.setPointSize(7)
            hint_font.setBold(False)
            painter.setFont(hint_font)
            painter.setPen(self.QtGui.QColor(148, 148, 148, 220))
            hint_w = panel_w - (pad_x * 2)
            try:
                elide_mode = _enum(self.QtCore.Qt, "TextElideMode", "ElideRight")
                hint = self.QtGui.QFontMetrics(hint_font).elidedText(
                    hint,
                    elide_mode,
                    hint_w,
                )
            except Exception:
                pass
            painter.drawText(
                self.QtCore.QRect(
                    panel_x + pad_x,
                    panel_y + (67 if subtitle else 54),
                    hint_w,
                    14,
                ),
                align_center,
                hint,
            )

    def _paint_warp_curve(self, painter, widget, warp_curve):
        """Render the 2D Virtual Warp Curve splines, control nodes, and HUD."""
        curves = warp_curve.get("curves") or ()
        dash_style = _enum(self.QtCore.Qt, "PenStyle", "DashLine")
        dot_style = _enum(self.QtCore.Qt, "PenStyle", "DotLine")
        solid_style = _enum(self.QtCore.Qt, "PenStyle", "SolidLine")
        no_brush = _enum(self.QtCore.Qt, "BrushStyle", "NoBrush")

        # Draw inactive channels first so the active virtual curve stays on top
        ordered_curves = sorted(
            curves,
            key=lambda item: 1 if item.get("active") else 0,
        )
        for curve_data in ordered_curves:
            is_active = bool(curve_data.get("active"))
            rgb = curve_data.get("color") or (88, 224, 245)
            r, g, b = int(rgb[0]), int(rgb[1]), int(rgb[2])

            ghost_pts = curve_data.get("ghost") or ()
            if len(ghost_pts) >= 2:
                ghost_path = self.QtGui.QPainterPath()
                ghost_path.moveTo(float(ghost_pts[0][0]), float(ghost_pts[0][1]))
                for gx, gy in ghost_pts[1:]:
                    ghost_path.lineTo(float(gx), float(gy))
                ghost_pen = self.QtGui.QPen(
                    self.QtGui.QColor(r, g, b, 95 if is_active else 45),
                    1.2,
                    dash_style,
                )
                painter.setPen(ghost_pen)
                painter.setBrush(no_brush)
                painter.drawPath(ghost_path)

            warped_pts = curve_data.get("warped") or ()
            if len(warped_pts) >= 2:
                warp_path = self.QtGui.QPainterPath()
                warp_path.moveTo(float(warped_pts[0][0]), float(warped_pts[0][1]))
                for wx, wy in warped_pts[1:]:
                    warp_path.lineTo(float(wx), float(wy))
                if is_active:
                    shadow_pen = self.QtGui.QPen(
                        self.QtGui.QColor(15, 18, 22, 165),
                        4.2,
                        solid_style,
                    )
                    painter.setPen(shadow_pen)
                    painter.setBrush(no_brush)
                    painter.drawPath(warp_path)
                main_pen = self.QtGui.QPen(
                    self.QtGui.QColor(r, g, b, 240 if is_active else 120),
                    2.2 if is_active else 1.4,
                    solid_style,
                )
                painter.setPen(main_pen)
                painter.setBrush(no_brush)
                painter.drawPath(warp_path)

            nodes = curve_data.get("nodes") or ()
            for node in nodes:
                nx = float(node.get("x", 0.0))
                ny = float(node.get("y", 0.0))
                ox = float(node.get("orig_x", nx))
                oy = float(node.get("orig_y", ny))
                pinned = bool(node.get("pinned"))
                hovered = bool(node.get("hovered"))
                selected = bool(node.get("selected"))
                dragging = bool(node.get("dragging"))

                if ((nx - ox) ** 2 + (ny - oy) ** 2) > 2.25:
                    delta_pen = self.QtGui.QPen(
                        self.QtGui.QColor(255, 224, 120, 175 if is_active else 85),
                        1.1,
                        dot_style,
                    )
                    painter.setPen(delta_pen)
                    painter.drawLine(
                        self.QtCore.QPointF(ox, oy),
                        self.QtCore.QPointF(nx, ny),
                    )
                    painter.setBrush(
                        self.QtGui.QColor(r, g, b, 130 if is_active else 60)
                    )
                    painter.setPen(
                        self.QtGui.QPen(self.QtGui.QColor(20, 20, 20, 150), 1.0)
                    )
                    painter.drawEllipse(self.QtCore.QPointF(ox, oy), 2.5, 2.5)

                radius = 5.0 if is_active else 3.8
                if hovered or selected:
                    radius = 6.5
                if dragging:
                    radius = 7.2

                if dragging:
                    fill = self.QtGui.QColor(255, 214, 72, 250)
                    border = self.QtGui.QColor(255, 255, 255, 255)
                elif hovered:
                    fill = self.QtGui.QColor(255, 240, 150, 245)
                    border = self.QtGui.QColor(255, 255, 255, 255)
                elif pinned:
                    fill = self.QtGui.QColor(170, 178, 190, 220 if is_active else 130)
                    border = self.QtGui.QColor(35, 38, 42, 240)
                elif selected:
                    fill = self.QtGui.QColor(255, 205, 85, 240)
                    border = self.QtGui.QColor(255, 255, 255, 245)
                else:
                    fill = self.QtGui.QColor(r, g, b, 235 if is_active else 145)
                    border = self.QtGui.QColor(20, 22, 26, 240)

                painter.setPen(
                    self.QtGui.QPen(
                        border,
                        1.8 if (hovered or dragging or selected) else 1.3,
                    )
                )
                painter.setBrush(fill)
                if pinned:
                    side = radius * 1.65
                    painter.drawRect(
                        self.QtCore.QRectF(
                            nx - (side * 0.5),
                            ny - (side * 0.5),
                            side,
                            side,
                        )
                    )
                else:
                    painter.drawEllipse(
                        self.QtCore.QPointF(nx, ny),
                        radius,
                        radius,
                    )

        # Bottom HUD banner
        widget_w = max(1, int(widget.width()))
        widget_h = max(1, int(widget.height()))
        panel_w = max(320, min(640, widget_w - 24))
        panel_h = 52
        panel_x = max(8, int((widget_w - panel_w) * 0.5))
        panel_y = max(8, int(widget_h - panel_h - 14))

        align_left = _enum(self.QtCore.Qt, "AlignmentFlag", "AlignLeft") | _enum(
            self.QtCore.Qt, "AlignmentFlag", "AlignVCenter"
        )
        align_right = _enum(self.QtCore.Qt, "AlignmentFlag", "AlignRight") | _enum(
            self.QtCore.Qt, "AlignmentFlag", "AlignVCenter"
        )
        align_center = _enum(self.QtCore.Qt, "AlignmentFlag", "AlignCenter")

        painter.setPen(self.QtGui.QPen(self.QtGui.QColor(88, 96, 110, 225), 1.0))
        painter.setBrush(self.QtGui.QColor(24, 26, 30, 234))
        painter.drawRoundedRect(
            self.QtCore.QRectF(
                float(panel_x),
                float(panel_y),
                float(panel_w),
                float(panel_h),
            ),
            7.0,
            7.0,
        )

        pad_x = 12
        title_font = painter.font()
        title_font.setPointSize(8)
        title_font.setBold(True)
        painter.setFont(title_font)
        painter.setPen(self.QtGui.QColor(240, 244, 248, 250))
        title = str(warp_curve.get("title") or "Virtual Warp Curve")
        painter.drawText(
            self.QtCore.QRect(panel_x + pad_x, panel_y + 6, int(panel_w * 0.52), 18),
            align_left,
            title,
        )

        info_font = painter.font()
        info_font.setPointSize(8)
        info_font.setBold(False)
        painter.setFont(info_font)
        painter.setPen(self.QtGui.QColor(145, 200, 255, 245))
        info_text = str(warp_curve.get("info") or "")
        painter.drawText(
            self.QtCore.QRect(
                panel_x + int(panel_w * 0.48),
                panel_y + 6,
                int(panel_w * 0.52) - pad_x,
                18,
            ),
            align_right,
            info_text,
        )

        hint = str(warp_curve.get("hint") or "")
        if hint:
            hint_font = painter.font()
            hint_font.setPointSize(7)
            hint_font.setBold(False)
            painter.setFont(hint_font)
            painter.setPen(self.QtGui.QColor(156, 162, 172, 225))
            hint_w = panel_w - (pad_x * 2)
            try:
                elide_mode = _enum(self.QtCore.Qt, "TextElideMode", "ElideRight")
                hint = self.QtGui.QFontMetrics(hint_font).elidedText(
                    hint,
                    elide_mode,
                    hint_w,
                )
            except Exception:
                pass
            painter.drawText(
                self.QtCore.QRect(panel_x + pad_x, panel_y + 29, hint_w, 16),
                align_center,
                hint,
            )

    def _paint_motion_path_time_offset(self, painter, widget, motion_path):
        """Render 3D-projected Motion Paths, falloff heat zones, flow arrows, and HUD."""
        from ..motion_paths.timing_math import (
            heat_color_for_weight as _heat_color_for_weight,
        )

        dash_style = _enum(self.QtCore.Qt, "PenStyle", "DashLine")
        solid_style = _enum(self.QtCore.Qt, "PenStyle", "SolidLine")
        no_brush = _enum(self.QtCore.Qt, "BrushStyle", "NoBrush")

        tracks = motion_path.get("tracks") or ()
        ordered_tracks = sorted(
            tracks,
            key=lambda item: 1 if item.get("is_primary") else 0,
        )

        for track in ordered_tracks:
            is_primary = bool(track.get("is_primary"))
            rgb = track.get("color") or (95, 185, 245)
            r, g, b = int(rgb[0]), int(rgb[1]), int(rgb[2])

            for pts, is_future in (
                (track.get("past") or (), False),
                (track.get("future") or (), True),
            ):
                if len(pts) < 2:
                    continue
                path = self.QtGui.QPainterPath()
                path.moveTo(float(pts[0][0]), float(pts[0][1]))
                for px, py in pts[1:]:
                    path.lineTo(float(px), float(py))
                painter.setBrush(no_brush)
                painter.setPen(
                    self.QtGui.QPen(
                        self.QtGui.QColor(12, 14, 18, 165 if is_primary else 100),
                        4.0 if is_primary else 2.5,
                        solid_style,
                    )
                )
                painter.drawPath(path)
                if is_primary:
                    seg_color = (
                        self.QtGui.QColor(245, 175, 95, 225)
                        if is_future
                        else self.QtGui.QColor(r, g, b, 225)
                    )
                else:
                    seg_color = self.QtGui.QColor(r, g, b, 130)
                painter.setPen(
                    self.QtGui.QPen(
                        seg_color,
                        2.0 if is_primary else 1.3,
                        solid_style,
                    )
                )
                painter.drawPath(path)

            # Falloff heat gradient overlay
            for p0, p1, rgba in track.get("heat_segments") or ():
                pen = self.QtGui.QPen(
                    self.QtGui.QColor(
                        int(rgba[0]), int(rgba[1]), int(rgba[2]), int(rgba[3])
                    ),
                    4.5,
                    solid_style,
                )
                painter.setPen(pen)
                painter.drawLine(
                    self.QtCore.QPointF(float(p0[0]), float(p0[1])),
                    self.QtCore.QPointF(float(p1[0]), float(p1[1])),
                )

            # +/- Reach brackets
            brackets = track.get("reach_brackets") or ()
            if brackets:
                painter.setPen(
                    self.QtGui.QPen(self.QtGui.QColor(135, 215, 255, 215), 1.8)
                )
                for b0, b1 in brackets:
                    painter.drawLine(
                        self.QtCore.QPointF(float(b0[0]), float(b0[1])),
                        self.QtCore.QPointF(float(b1[0]), float(b1[1])),
                    )

            # Ghost spacing beads
            ghost_beads = track.get("ghost_beads") or ()
            if ghost_beads:
                painter.setPen(
                    self.QtGui.QPen(self.QtGui.QColor(210, 220, 235, 75), 1.0)
                )
                painter.setBrush(no_brush)
                for bx, by in ghost_beads:
                    painter.drawEllipse(
                        self.QtCore.QPointF(float(bx), float(by)), 1.8, 1.8
                    )

            # Live spacing beads
            live_beads = track.get("live_beads") or ()
            if live_beads:
                painter.setPen(
                    self.QtGui.QPen(self.QtGui.QColor(15, 18, 24, 180), 0.8)
                )
                painter.setBrush(
                    self.QtGui.QColor(
                        245, 248, 255, 215 if ghost_beads else 160
                    )
                )
                rad = 2.4 if ghost_beads else 1.8
                for bx, by in live_beads:
                    painter.drawEllipse(
                        self.QtCore.QPointF(float(bx), float(by)), rad, rad
                    )

            # Directional flow arrows along the arc
            for arrow in track.get("flow_arrows") or ():
                pts = arrow.get("points") or ()
                if len(pts) < 2:
                    continue
                rgba = arrow.get("color") or (255, 210, 75, 230)
                is_anc = bool(arrow.get("is_anchor"))
                acolor = self.QtGui.QColor(
                    int(rgba[0]), int(rgba[1]), int(rgba[2]), int(rgba[3])
                )
                apath = self.QtGui.QPainterPath()
                apath.moveTo(float(pts[0][0]), float(pts[0][1]))
                for ax, ay in pts[1:]:
                    apath.lineTo(float(ax), float(ay))
                painter.setBrush(no_brush)
                painter.setPen(
                    self.QtGui.QPen(acolor, 3.0 if is_anc else 2.0, solid_style)
                )
                painter.drawPath(apath)

                p_prev = pts[-2]
                p_tip = pts[-1]
                vx = float(p_tip[0]) - float(p_prev[0])
                vy = float(p_tip[1]) - float(p_prev[1])
                vlen = (vx * vx + vy * vy) ** 0.5
                if vlen > 1e-3:
                    ux, uy = vx / vlen, vy / vlen
                    nx, ny = -uy, ux
                    head = 8.0 if is_anc else 6.0
                    wing = 4.0 if is_anc else 3.0
                    poly = self.QtGui.QPolygonF(
                        [
                            self.QtCore.QPointF(float(p_tip[0]), float(p_tip[1])),
                            self.QtCore.QPointF(
                                float(p_tip[0]) - ux * head + nx * wing,
                                float(p_tip[1]) - uy * head + ny * wing,
                            ),
                            self.QtCore.QPointF(
                                float(p_tip[0]) - ux * head - nx * wing,
                                float(p_tip[1]) - uy * head - ny * wing,
                            ),
                        ]
                    )
                    painter.setBrush(acolor)
                    painter.setPen(self.QtGui.QPen(acolor, 1.0))
                    painter.drawPolygon(poly)

            # Keyframe diamonds
            for key_item in track.get("keys") or ():
                kx = float(key_item.get("x", 0.0))
                ky = float(key_item.get("y", 0.0))
                ox = float(key_item.get("orig_x", kx))
                oy = float(key_item.get("orig_y", ky))
                moved = bool(key_item.get("moved"))
                is_anc = bool(key_item.get("is_anchor"))
                weight = float(key_item.get("weight", 0.0))

                if moved:
                    ghost_r = 4.5
                    g_poly = self.QtGui.QPolygonF(
                        [
                            self.QtCore.QPointF(ox, oy - ghost_r),
                            self.QtCore.QPointF(ox + ghost_r, oy),
                            self.QtCore.QPointF(ox, oy + ghost_r),
                            self.QtCore.QPointF(ox - ghost_r, oy),
                        ]
                    )
                    painter.setPen(
                        self.QtGui.QPen(
                            self.QtGui.QColor(220, 225, 235, 165), 1.2, dash_style
                        )
                    )
                    painter.setBrush(no_brush)
                    painter.drawPolygon(g_poly)

                if weight > 0.02 and not is_anc:
                    hcol = _heat_color_for_weight(weight)
                    painter.setPen(
                        self.QtGui.QPen(
                            self.QtGui.QColor(hcol[0], hcol[1], hcol[2], 210), 1.5
                        )
                    )
                    painter.setBrush(no_brush)
                    ring_r = 5.5 + (3.5 * weight)
                    painter.drawEllipse(
                        self.QtCore.QPointF(kx, ky), ring_r, ring_r
                    )

                rad = 7.0 if is_anc else (5.4 if weight > 0.05 else 4.2)
                if is_anc:
                    fill = self.QtGui.QColor(255, 212, 72, 250)
                    border = self.QtGui.QColor(255, 255, 255, 255)
                elif weight > 0.05:
                    hcol = _heat_color_for_weight(weight)
                    fill = self.QtGui.QColor(hcol[0], hcol[1], hcol[2], 240)
                    border = self.QtGui.QColor(20, 22, 26, 240)
                else:
                    fill = self.QtGui.QColor(r, g, b, 230 if is_primary else 150)
                    border = self.QtGui.QColor(18, 20, 24, 240)

                poly = self.QtGui.QPolygonF(
                    [
                        self.QtCore.QPointF(kx, ky - rad),
                        self.QtCore.QPointF(kx + rad, ky),
                        self.QtCore.QPointF(kx, ky + rad),
                        self.QtCore.QPointF(kx - rad, ky),
                    ]
                )
                painter.setPen(
                    self.QtGui.QPen(border, 1.8 if is_anc else 1.2)
                )
                painter.setBrush(fill)
                painter.drawPolygon(poly)

            # Current playhead ring
            cur_pt = track.get("current_point")
            if cur_pt is not None:
                cx, cy = float(cur_pt[0]), float(cur_pt[1])
                painter.setPen(
                    self.QtGui.QPen(self.QtGui.QColor(255, 255, 255, 235), 1.8)
                )
                painter.setBrush(no_brush)
                painter.drawEllipse(self.QtCore.QPointF(cx, cy), 6.5, 6.5)

        # Horizontal fallback scrub guide
        scrub_guide = motion_path.get("scrub_guide")
        if scrub_guide:
            p0, p1 = scrub_guide
            painter.setPen(
                self.QtGui.QPen(
                    self.QtGui.QColor(255, 225, 115, 190), 1.5, dash_style
                )
            )
            painter.drawLine(
                self.QtCore.QPointF(float(p0[0]), float(p0[1])),
                self.QtCore.QPointF(float(p1[0]), float(p1[1])),
            )

        # De-cluttered screen delta labels
        labels = motion_path.get("labels") or ()
        if labels:
            lbl_font = painter.font()
            lbl_font.setPointSize(8)
            lbl_font.setBold(True)
            painter.setFont(lbl_font)
            lbl_metrics = self.QtGui.QFontMetrics(lbl_font)
            align_center = _enum(self.QtCore.Qt, "AlignmentFlag", "AlignCenter")
            for item in labels:
                txt = str(item.get("text") or "")
                if not txt:
                    continue
                tw = lbl_metrics.horizontalAdvance(txt) + 12
                th = lbl_metrics.height() + 4
                lx = float(item["x"]) - (tw * 0.5)
                ly = float(item["y"]) - (th * 0.5)
                lcol = item.get("color") or (255, 224, 110)
                painter.setPen(
                    self.QtGui.QPen(
                        self.QtGui.QColor(int(lcol[0]), int(lcol[1]), int(lcol[2]), 210),
                        1.0,
                    )
                )
                painter.setBrush(self.QtGui.QColor(20, 22, 26, 220))
                painter.drawRoundedRect(
                    self.QtCore.QRectF(lx, ly, float(tw), float(th)), 4.0, 4.0
                )
                painter.setPen(
                    self.QtGui.QColor(int(lcol[0]), int(lcol[1]), int(lcol[2]), 250)
                )
                painter.drawText(
                    self.QtCore.QRectF(lx, ly, float(tw), float(th)),
                    align_center,
                    txt,
                )

        # Bottom HUD with mini 1D falloff bell curve & timeline ticks
        hud = motion_path.get("hud") or {}
        if not hud:
            return
        widget_w = max(1, int(widget.width()))
        widget_h = max(1, int(widget.height()))
        panel_w = max(360, min(700, widget_w - 24))
        panel_h = 84
        panel_x = max(8, int((widget_w - panel_w) * 0.5))
        panel_y = max(8, int(widget_h - panel_h - 14))

        align_left = _enum(self.QtCore.Qt, "AlignmentFlag", "AlignLeft") | _enum(
            self.QtCore.Qt, "AlignmentFlag", "AlignVCenter"
        )
        align_center = _enum(self.QtCore.Qt, "AlignmentFlag", "AlignCenter")

        painter.setPen(self.QtGui.QPen(self.QtGui.QColor(88, 96, 110, 225), 1.0))
        painter.setBrush(self.QtGui.QColor(24, 26, 30, 236))
        painter.drawRoundedRect(
            self.QtCore.QRectF(
                float(panel_x),
                float(panel_y),
                float(panel_w),
                float(panel_h),
            ),
            7.0,
            7.0,
        )

        pad_x = 12
        badge_font = painter.font()
        badge_font.setPointSize(7)
        badge_font.setBold(True)
        painter.setFont(badge_font)
        badge_metrics = self.QtGui.QFontMetrics(badge_font)

        cursor_right = panel_x + panel_w - pad_x
        for badge_item in reversed(hud.get("badges") or ()):
            b_text, b_rgba = str(badge_item[0]), badge_item[1]
            bw = badge_metrics.horizontalAdvance(b_text) + 10
            bx = cursor_right - bw
            if bx < panel_x + pad_x + 150:
                break
            b_col = self.QtGui.QColor(
                int(b_rgba[0]), int(b_rgba[1]), int(b_rgba[2]), int(b_rgba[3])
            )
            painter.setPen(self.QtGui.QPen(b_col, 1.0))
            painter.setBrush(
                self.QtGui.QColor(b_col.red(), b_col.green(), b_col.blue(), 38)
            )
            painter.drawRoundedRect(
                self.QtCore.QRectF(float(bx), float(panel_y + 8), float(bw), 15.0),
                3.0,
                3.0,
            )
            painter.setPen(b_col)
            painter.drawText(
                self.QtCore.QRect(int(bx), panel_y + 7, int(bw), 16),
                align_center,
                b_text,
            )
            cursor_right = bx - 5

        title_font = painter.font()
        title_font.setPointSize(8)
        title_font.setBold(True)
        painter.setFont(title_font)
        painter.setPen(self.QtGui.QColor(240, 244, 248, 250))
        title_w = max(80, cursor_right - (panel_x + pad_x))
        painter.drawText(
            self.QtCore.QRect(panel_x + pad_x, panel_y + 6, title_w, 18),
            align_left,
            str(hud.get("title") or "Motion Path Time Offset"),
        )

        # Mini 1D Falloff Ribbon & Keyframe Ticks
        ribbon = hud.get("ribbon") or {}
        rib_x = float(panel_x + pad_x)
        rib_y = float(panel_y + 29)
        rib_w = float(panel_w - (pad_x * 2))
        rib_h = 26.0
        painter.setPen(self.QtGui.QPen(self.QtGui.QColor(60, 66, 76, 190), 1.0))
        painter.setBrush(self.QtGui.QColor(16, 18, 22, 210))
        painter.drawRoundedRect(
            self.QtCore.QRectF(rib_x, rib_y, rib_w, rib_h), 4.0, 4.0
        )

        bell = ribbon.get("bell") or ()
        if len(bell) >= 2:
            bell_path = self.QtGui.QPainterPath()
            bell_path.moveTo(rib_x + float(bell[0][0]) * rib_w, rib_y + rib_h - 2.0)
            for bu, bw in bell:
                bx = rib_x + float(bu) * rib_w
                by = rib_y + rib_h - 2.0 - (float(bw) * (rib_h - 6.0))
                bell_path.lineTo(bx, by)
            bell_path.lineTo(rib_x + float(bell[-1][0]) * rib_w, rib_y + rib_h - 2.0)
            bell_path.closeSubpath()
            painter.setPen(
                self.QtGui.QPen(self.QtGui.QColor(255, 195, 85, 185), 1.2)
            )
            painter.setBrush(self.QtGui.QColor(255, 180, 65, 45))
            painter.drawPath(bell_path)

        for tick in ribbon.get("ticks") or ():
            tx_orig = rib_x + float(tick.get("u_orig", 0.5)) * rib_w
            tx_new = rib_x + float(tick.get("u_new", 0.5)) * rib_w
            tw = float(tick.get("weight", 0.0))
            is_anc = bool(tick.get("is_anchor"))

            painter.setPen(
                self.QtGui.QPen(self.QtGui.QColor(150, 158, 170, 120), 1.0)
            )
            painter.drawLine(
                self.QtCore.QPointF(tx_orig, rib_y + 4.0),
                self.QtCore.QPointF(tx_orig, rib_y + rib_h - 3.0),
            )
            if abs(tx_new - tx_orig) >= 1.0:
                tcol = (
                    (255, 215, 75, 245)
                    if is_anc
                    else _heat_color_for_weight(tw)
                )
                painter.setPen(
                    self.QtGui.QPen(
                        self.QtGui.QColor(tcol[0], tcol[1], tcol[2], tcol[3]),
                        2.2 if is_anc else 1.5,
                    )
                )
                painter.drawLine(
                    self.QtCore.QPointF(tx_new, rib_y + 3.0),
                    self.QtCore.QPointF(tx_new, rib_y + rib_h - 3.0),
                )

        # Hint line
        hint = str(hud.get("hint") or "")
        if hint:
            hint_font = painter.font()
            hint_font.setPointSize(7)
            hint_font.setBold(False)
            painter.setFont(hint_font)
            painter.setPen(self.QtGui.QColor(156, 162, 172, 225))
            hint_w = panel_w - (pad_x * 2)
            try:
                elide_mode = _enum(self.QtCore.Qt, "TextElideMode", "ElideRight")
                hint = self.QtGui.QFontMetrics(hint_font).elidedText(
                    hint, elide_mode, hint_w
                )
            except Exception:
                pass
            painter.drawText(
                self.QtCore.QRect(panel_x + pad_x, panel_y + 62, hint_w, 16),
                align_center,
                hint,
            )


class SessionPresentation(object):
    def __init__(self, context, owner, rect):
        self.context = context
        self.owner = owner
        self.rect = rect
        self.surface = dict(
            getattr(owner, "invocation", {}) or {}
        ).get("surface")
        self.overlay = None
        self.cursor_claimed = False
        self.overlay_visible = False
        operation = str(
            dict(getattr(owner, "invocation", {}) or {}).get(
                "operation"
            )
            or ""
        ).lower()
        self.cursor_style = CURSOR_STYLE_BY_OPERATION.get(operation)

    def start(self):
        self.overlay = self.context.overlays.claim(self.owner, self.rect)
        try:
            claimed = self.context.overlays.claim_cursor(
                self.owner,
                self.surface,
                self.cursor_style,
            )
        except TypeError:
            claimed = self.context.overlays.claim_cursor(
                self.owner,
                self.surface,
            )
        self.cursor_claimed = bool(claimed)

    def update(self, status):
        status = dict(status or {})
        rect = status.pop("_overlay_rect", None)
        if rect is not None:
            rect = tuple(int(value) for value in rect)
            if rect != tuple(self.rect):
                self.overlay.set_rect(rect)
                self.rect = rect
        if self.cursor_claimed:
            self.context.overlays.ensure_cursor(
                self.owner,
                self.surface,
            )
        self.overlay.update(status)
        if not self.overlay_visible:
            # Install the new owner's complete first frame before mapping the
            # shared overlay, then paint it synchronously.  This prevents Qt
            # from presenting the previous tool's backing-store image.
            self.overlay.show()
            repaint = getattr(self.overlay, "repaint", None)
            if callable(repaint):
                repaint()
            self.overlay_visible = True

    def rebind_surface(self, surface):
        if surface is None or surface is self.surface:
            return False
        self.surface = surface
        if self.cursor_claimed:
            self.context.overlays.ensure_cursor(self.owner, surface)
        return True

    def close(self):
        # Hide and clear the shared overlay before cursor restoration flushes
        # Qt events.  Otherwise the previous scale radial line can repaint for
        # one frame while the next transform takes ownership.
        self.context.overlays.release(self.owner)
        self.overlay = None
        self.overlay_visible = False
        if self.cursor_claimed:
            self.context.overlays.release_cursor(self.owner)
            self.cursor_claimed = False
