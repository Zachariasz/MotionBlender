"""Interactive blue Parent/Child Offset key overlay on the main Timeline.

This is a manager-native resident service.  It observes MotionBuilder UI events
through the manager's single application event filter and owns one transparent
child overlay sibling to ``TimeCursor`` plus one coalescing, single-shot timer.
"""

from __future__ import absolute_import

from ..constraints import offset_keys


FEATURE_ID = "objects.parent_child_timeline_keys"
OVERLAY_OBJECT_NAME = "MobuParentChildTimelineKeysOverlay"
KEY_HIT_RADIUS_PX = 6.0
DRAG_THRESHOLD_PX = 3.0
EDIT_SETTLE_MS = 60

_SERVICE = None


def _qt_modules():
    try:
        from PySide6 import QtCore, QtGui, QtWidgets
    except ImportError:
        from PySide2 import QtCore, QtGui, QtWidgets
    return QtCore, QtGui, QtWidgets


def _qt_enum(QtCore, group_name, value_name):
    group = getattr(QtCore.Qt, group_name, None)
    if group is not None and hasattr(group, value_name):
        return getattr(group, value_name)
    return getattr(QtCore.Qt, value_name)


def _event_value(QtCore, name):
    qevent = QtCore.QEvent
    group = getattr(qevent, "Type", qevent)
    value = getattr(qevent, name, None)
    if value is None:
        value = getattr(group, name, None)
    return value


def _safe(callback, default=None):
    try:
        return callback()
    except (AttributeError, RuntimeError, ReferenceError, TypeError, ValueError):
        return default


def _is_valid_qobject(value):
    if value is None:
        return False
    try:
        try:
            import shiboken6 as shiboken
        except ImportError:
            import shiboken2 as shiboken
        return bool(shiboken.isValid(value))
    except Exception:
        return _safe(lambda: value.metaObject() is not None, False)


def _time_ticks(value):
    return offset_keys._time_ticks(value)


TIMELINE_LEFT_GUTTER = 28.0
TIMELINE_RIGHT_GUTTER = 8.0


def _timeline_track_bounds(width):
    w = float(width)
    if w > (TIMELINE_LEFT_GUTTER + TIMELINE_RIGHT_GUTTER + 16.0):
        left = TIMELINE_LEFT_GUTTER
        right = w - TIMELINE_RIGHT_GUTTER
    else:
        left = 0.0
        right = max(0.0, w - 1.0)
    return left, max(1.0, right - left)


def _time_to_x(ticks, start_ticks, stop_ticks, width):
    """Map timeline ticks into the canonical TimeCursor surface."""
    try:
        span = float(stop_ticks - start_ticks)
        width = float(width)
    except (TypeError, ValueError):
        return None
    if span <= 0.0 or width <= 1.0:
        return None
    ratio = float(ticks - start_ticks) / span
    if ratio < 0.0 or ratio > 1.0:
        return None
    left, track_span = _timeline_track_bounds(width)
    return left + ratio * track_span


def _frame_from_ticks(ticks, start_ticks, stop_ticks, start_frame, stop_frame):
    try:
        span_ticks = float(stop_ticks - start_ticks)
        span_frames = float(stop_frame - start_frame)
    except (TypeError, ValueError):
        return None
    if span_ticks <= 0.0:
        return None
    ratio = float(ticks - start_ticks) / span_ticks
    return float(start_frame) + ratio * span_frames


def _event_global_pos(event):
    for attr in ("globalPosition", "globalPos"):
        getter = getattr(event, attr, None)
        if callable(getter):
            pos = _safe(getter, None)
            if pos is not None:
                to_point = getattr(pos, "toPoint", None)
                return to_point() if callable(to_point) else pos
    return None


def _event_button(event):
    getter = getattr(event, "button", None)
    return _safe(getter, None) if callable(getter) else None


def _event_buttons(event):
    getter = getattr(event, "buttons", None)
    return _safe(getter, None) if callable(getter) else None


def _event_modifiers(event):
    getter = getattr(event, "modifiers", None)
    return _safe(getter, None) if callable(getter) else None


def _event_key(event):
    getter = getattr(event, "key", None)
    return _safe(getter, None) if callable(getter) else None


def _has_modifier(modifiers, flag):
    if modifiers is None or flag is None:
        return False
    try:
        return bool(modifiers & flag)
    except Exception:
        return False


def _hit_test_offset_key(offset_keys_list, start_ticks, stop_ticks, width, local_x, radius=KEY_HIT_RADIUS_PX):
    """Return the closest offset key entry within ``radius`` pixels of ``local_x``."""
    best_entry = None
    best_distance = float(radius) + 0.001
    for entry in offset_keys_list:
        ticks = entry[1]
        key_x = _time_to_x(ticks, start_ticks, stop_ticks, width)
        if key_x is None:
            continue
        distance = abs(float(local_x) - float(key_x))
        if distance <= best_distance:
            best_distance = distance
            best_entry = entry
    return best_entry


def _frames_in_marquee(
    offset_keys_list,
    start_ticks,
    stop_ticks,
    width,
    x_a,
    x_b,
):
    left_x = min(float(x_a), float(x_b))
    right_x = max(float(x_a), float(x_b))
    matched = set()
    for entry in offset_keys_list:
        key_x = _time_to_x(entry[1], start_ticks, stop_ticks, width)
        if key_x is None:
            continue
        if (left_x - KEY_HIT_RADIUS_PX * 0.5) <= key_x <= (
            right_x + KEY_HIT_RADIUS_PX * 0.5
        ):
            matched.add(int(entry[0]))
    return matched


def _make_overlay_class(QtCore, QtGui, QtWidgets):
    transparent_mouse = _qt_enum(
        QtCore, "WidgetAttribute", "WA_TransparentForMouseEvents"
    )
    translucent_background = _qt_enum(
        QtCore, "WidgetAttribute", "WA_TranslucentBackground"
    )
    no_system_background = _qt_enum(
        QtCore, "WidgetAttribute", "WA_NoSystemBackground"
    )
    show_without_activating = _qt_enum(
        QtCore, "WidgetAttribute", "WA_ShowWithoutActivating"
    )
    no_focus = _qt_enum(QtCore, "FocusPolicy", "NoFocus")
    align_center = _qt_enum(QtCore, "AlignmentFlag", "AlignCenter")
    antialiasing = getattr(
        getattr(QtGui.QPainter, "RenderHint", QtGui.QPainter),
        "Antialiasing",
    )

    class ParentChildTimelineKeysOverlay(QtWidgets.QWidget):
        def __init__(self, parent):
            super(ParentChildTimelineKeysOverlay, self).__init__(parent)
            self.setObjectName(OVERLAY_OBJECT_NAME)
            self.setAttribute(transparent_mouse, True)
            self.setAttribute(translucent_background, True)
            self.setAttribute(no_system_background, True)
            self.setAttribute(show_without_activating, True)
            self.setFocusPolicy(no_focus)
            self._state = (
                None,
                None,
                None,
                None,
                (),
                (),
                (),
                None,
                None,
                None,
            )

        def set_state(
            self,
            start_ticks,
            stop_ticks,
            start_frame,
            stop_frame,
            offset_keys_list,
            weight_keys_list,
            selected_frames,
            hovered_frame,
            drag_preview,
            marquee_rect,
        ):
            state = (
                start_ticks,
                stop_ticks,
                start_frame,
                stop_frame,
                tuple(offset_keys_list),
                tuple(weight_keys_list),
                tuple(sorted(int(f) for f in (selected_frames or ()))),
                int(hovered_frame) if hovered_frame is not None else None,
                tuple(drag_preview) if drag_preview is not None else None,
                tuple(marquee_rect) if marquee_rect is not None else None,
            )
            if state == self._state:
                return False
            self._state = state
            self.update()
            return True

        def clear(self):
            return self.set_state(
                None, None, None, None, (), (), (), None, None, None
            )

        def _draw_diamond(self, painter, center_x, center_y, half_w, half_h):
            poly = QtGui.QPolygonF(
                [
                    QtCore.QPointF(center_x, center_y - half_h),
                    QtCore.QPointF(center_x + half_w, center_y),
                    QtCore.QPointF(center_x, center_y + half_h),
                    QtCore.QPointF(center_x - half_w, center_y),
                ]
            )
            painter.drawPolygon(poly)

        def paintEvent(self, event):
            del event
            (
                start_ticks,
                stop_ticks,
                start_frame,
                stop_frame,
                offset_keys_list,
                weight_keys_list,
                selected_frames,
                hovered_frame,
                drag_preview,
                marquee_rect,
            ) = self._state
            if start_ticks is None or stop_ticks is None:
                return
            if (
                not offset_keys_list
                and not weight_keys_list
                and marquee_rect is None
            ):
                return
            width = int(self.width())
            height = int(self.height())
            if width <= 1 or height <= 8:
                return

            selected_set = set(selected_frames)
            painter = QtGui.QPainter(self)
            try:
                painter.setRenderHint(antialiasing, True)

                # 1. Secondary read-only Weight transition markers (amber)
                weight_y = float(max(6, height - 5))
                for frame, ticks, _names in weight_keys_list:
                    wx = _time_to_x(ticks, start_ticks, stop_ticks, width)
                    if wx is None:
                        continue
                    painter.setPen(QtGui.QPen(QtGui.QColor(253, 230, 138, 210), 1.0))
                    painter.setBrush(QtGui.QColor(245, 158, 11, 210))
                    self._draw_diamond(painter, wx, weight_y, 3.0, 3.0)

                # 2. Primary blue Parent/Child Offset keys
                key_center_y = min(9.5, float(height) * 0.38)
                tick_bottom_y = min(float(height - 2), key_center_y + 8.5)
                for frame, ticks, _has_t, _has_r, _names in offset_keys_list:
                    kx = _time_to_x(ticks, start_ticks, stop_ticks, width)
                    if kx is None:
                        continue
                    is_selected = int(frame) in selected_set
                    is_hovered = hovered_frame == int(frame)
                    if is_selected:
                        fill = QtGui.QColor(56, 189, 248, 245)
                        stroke = QtGui.QColor(255, 255, 255, 255)
                        pen_width = 1.6
                        half_w = 5.0
                        half_h = 5.0
                        painter.setPen(QtGui.QPen(QtGui.QColor(56, 189, 248, 120), 3.0))
                        self._draw_diamond(painter, kx, key_center_y, half_w + 1.5, half_h + 1.5)
                    elif is_hovered:
                        fill = QtGui.QColor(96, 165, 250, 245)
                        stroke = QtGui.QColor(219, 234, 254, 255)
                        pen_width = 1.4
                        half_w = 4.6
                        half_h = 4.6
                    else:
                        fill = QtGui.QColor(37, 99, 235, 235)
                        stroke = QtGui.QColor(147, 197, 253, 245)
                        pen_width = 1.2
                        half_w = 4.2
                        half_h = 4.2

                    painter.setPen(QtGui.QPen(stroke, 1.1))
                    painter.drawLine(
                        QtCore.QPointF(kx, key_center_y + half_h * 0.5),
                        QtCore.QPointF(kx, tick_bottom_y),
                    )
                    painter.setPen(QtGui.QPen(stroke, pen_width))
                    painter.setBrush(fill)
                    self._draw_diamond(painter, kx, key_center_y, half_w, half_h)

                # 3. Active Drag Ghost Preview & Frame Delta Pill
                if (
                    drag_preview is not None
                    and start_frame is not None
                    and stop_frame is not None
                ):
                    delta_frames, anchor_frame = drag_preview
                    span_frames = float(stop_frame - start_frame)
                    if span_frames > 0.0 and delta_frames != 0:
                        _left, track_span = _timeline_track_bounds(width)
                        px_per_frame = track_span / span_frames
                        dx_px = float(delta_frames) * px_per_frame
                        for frame, ticks, _has_t, _has_r, _names in offset_keys_list:
                            if int(frame) not in selected_set:
                                continue
                            orig_x = _time_to_x(ticks, start_ticks, stop_ticks, width)
                            if orig_x is None:
                                continue
                            ghost_x = orig_x + dx_px
                            if 0.0 <= ghost_x <= float(width - 1):
                                painter.setPen(
                                    QtGui.QPen(QtGui.QColor(191, 219, 254, 230), 1.4)
                                )
                                painter.setBrush(QtGui.QColor(59, 130, 246, 150))
                                self._draw_diamond(
                                    painter, ghost_x, key_center_y, 4.8, 4.8
                                )

                        # Compact frame-offset badge near dragged anchor
                        anchor_x = None
                        for frame, ticks, _ht, _hr, _nm in offset_keys_list:
                            if int(frame) == int(anchor_frame):
                                anchor_x = _time_to_x(
                                    ticks, start_ticks, stop_ticks, width
                                )
                                break
                        if anchor_x is not None:
                            badge_x = max(
                                4.0,
                                min(float(width - 74), anchor_x + dx_px + 8.0),
                            )
                            sign = "+" if delta_frames > 0 else ""
                            label = "{0}{1}f -> {2}".format(
                                sign, int(delta_frames), int(anchor_frame + delta_frames)
                            )
                            font = painter.font()
                            font.setPointSizeF(8.0)
                            painter.setFont(font)
                            metrics = QtGui.QFontMetrics(font)
                            tw = _safe(
                                lambda: metrics.horizontalAdvance(label),
                                _safe(lambda: metrics.width(label), 56),
                            )
                            badge_rect = QtCore.QRectF(
                                badge_x, 2.0, float(tw + 10), float(height - 4)
                            )
                            painter.setPen(
                                QtGui.QPen(QtGui.QColor(147, 197, 253, 240), 1.0)
                            )
                            painter.setBrush(QtGui.QColor(15, 23, 42, 225))
                            painter.drawRoundedRect(badge_rect, 3.0, 3.0)
                            painter.setPen(QtGui.QColor(239, 246, 255))
                            painter.drawText(badge_rect, align_center, label)

                # 4. Shift+Drag Marquee Box
                if marquee_rect is not None:
                    mx1, mx2 = marquee_rect
                    left = max(0.0, min(float(mx1), float(mx2)))
                    right = min(float(width - 1), max(float(mx1), float(mx2)))
                    rect = QtCore.QRectF(left, 1.0, max(2.0, right - left), float(height - 2))
                    painter.setPen(QtGui.QPen(QtGui.QColor(96, 165, 250, 220), 1.0))
                    painter.setBrush(QtGui.QColor(59, 130, 246, 52))
                    painter.drawRect(rect)
            finally:
                painter.end()

    return ParentChildTimelineKeysOverlay


class ParentChildTimelineKeysService(object):
    """Resident overlay & interactive editor for Parent/Child Offset timeline keys."""

    def __init__(
        self,
        context,
        qt_modules=None,
        overlay_factory=None,
        snapshot_reader=None,
        key_mover=None,
        key_deleter=None,
    ):
        self.context = context
        modules = qt_modules or _qt_modules()
        self.QtCore, self.QtGui, self.QtWidgets = modules
        self._overlay_factory = overlay_factory
        self._overlay_class = None
        self._snapshot_reader = snapshot_reader or offset_keys.collect_offset_key_snapshot
        self._key_mover = key_mover or offset_keys.move_offset_keys_frames
        self._key_deleter = key_deleter or offset_keys.delete_offset_keys_frames

        self._observer = self._observe_ui_event
        self._timer = self.QtCore.QTimer(context.qt_application)
        self._timer.setSingleShot(True)
        self._timer.timeout.connect(self._refresh_now)

        self._mouse_press_event = _event_value(self.QtCore, "MouseButtonPress")
        self._mouse_dbl_event = _event_value(self.QtCore, "MouseButtonDblClick")
        self._mouse_move_event = _event_value(self.QtCore, "MouseMove")
        self._mouse_release_event = _event_value(self.QtCore, "MouseButtonRelease")
        self._context_menu_event = _event_value(self.QtCore, "ContextMenu")
        self._key_press_event = _event_value(self.QtCore, "KeyPress")
        self._key_release_event = _event_value(self.QtCore, "KeyRelease")
        self._shortcut_override_event = _event_value(self.QtCore, "ShortcutOverride")
        self._wheel_event = _event_value(self.QtCore, "Wheel")
        self._hide_event = _event_value(self.QtCore, "Hide")
        self._activation_events = set(
            v
            for v in (
                _event_value(self.QtCore, "ApplicationActivate"),
                _event_value(self.QtCore, "WindowActivate"),
            )
            if v is not None
        )
        self._deactivation_events = set(
            v
            for v in (
                _event_value(self.QtCore, "ApplicationDeactivate"),
                _event_value(self.QtCore, "WindowDeactivate"),
            )
            if v is not None
        )
        self._geometry_events = set(
            v
            for v in (
                _event_value(self.QtCore, "Resize"),
                _event_value(self.QtCore, "Show"),
                _event_value(self.QtCore, "LayoutRequest"),
            )
            if v is not None
        )

        self._left_button = _qt_enum(self.QtCore, "MouseButton", "LeftButton")
        self._right_button = _qt_enum(self.QtCore, "MouseButton", "RightButton")
        self._ctrl_mod = _qt_enum(self.QtCore, "KeyboardModifier", "ControlModifier")
        self._shift_mod = _qt_enum(self.QtCore, "KeyboardModifier", "ShiftModifier")
        self._key_delete = _qt_enum(self.QtCore, "Key", "Key_Delete")
        self._key_backspace = _qt_enum(self.QtCore, "Key", "Key_Backspace")
        self._key_escape = _qt_enum(self.QtCore, "Key", "Key_Escape")

        self.geometry = None
        self.overlay = None
        self.visible = True
        self.running = False
        self._application = None
        self._file_new_callback = None
        self._file_open_callback = None

        self._start_ticks = None
        self._stop_ticks = None
        self._start_frame = None
        self._stop_frame = None
        self._offset_keys = ()
        self._weight_keys = ()
        self._selected_frames = set()
        self._anchor_frame = None
        self._hovered_frame = None
        self._timeline_key_focus = False
        self._drag_state = None
        self._marquee_state = None
        self._suppress_next_context_menu = False
        self._active_menu = None

        self.last_offset_key_count = 0
        self.last_weight_key_count = 0
        self.last_error = None

    def _record(self, event, **data):
        diagnostics = getattr(self.context, "diagnostics", None)
        callback = getattr(diagnostics, "record", None)
        if callable(callback):
            try:
                callback(event, FEATURE_ID, **data)
            except Exception:
                pass

    def start(self):
        if self.running:
            return self
        self.context.add_ui_event_observer(self._observer)
        self._register_file_callbacks()
        self.running = True
        self._schedule()
        self._record("parent_child_timeline_keys_started")
        return self

    def stop(self):
        self.running = False
        self._cancel_interactions()
        self.clear_selection()
        if self.context is not None:
            _safe(lambda: self.context.remove_ui_event_observer(self._observer), None)
        self._unregister_file_callbacks()
        _safe(self._timer.stop, None)
        _safe(lambda: self._timer.timeout.disconnect(self._refresh_now), None)
        self._close_context_menu()
        self._destroy_overlay()
        _safe(self._timer.deleteLater, None)
        self._record("parent_child_timeline_keys_stopped")

    def _register_file_callbacks(self):
        sdk = getattr(self.context, "sdk", None)
        if sdk is None:
            return
        app = _safe(sdk.FBApplication, None)
        if app is None:
            return
        self._application = app
        self._file_new_callback = self._on_file_changed
        self._file_open_callback = self._on_file_changed
        _safe(lambda: app.OnFileNewCompleted.Add(self._file_new_callback), None)
        _safe(lambda: app.OnFileOpenCompleted.Add(self._file_open_callback), None)

    def _unregister_file_callbacks(self):
        app = self._application
        if app is None:
            return
        if self._file_new_callback is not None:
            _safe(lambda: app.OnFileNewCompleted.Remove(self._file_new_callback), None)
        if self._file_open_callback is not None:
            _safe(lambda: app.OnFileOpenCompleted.Remove(self._file_open_callback), None)
        self._application = None
        self._file_new_callback = None
        self._file_open_callback = None

    def _on_file_changed(self, *_args):
        self._cancel_interactions()
        self.clear_selection()
        self._schedule(delay_ms=EDIT_SETTLE_MS)

    def _schedule(self, delay_ms=0):
        if not self.running:
            return
        try:
            delay_ms = max(0, int(delay_ms))
            if delay_ms > 0:
                self._timer.start(delay_ms)
            elif not self._timer.isActive():
                self._timer.start(0)
        except Exception:
            self._record("parent_child_timeline_keys_schedule_error")

    def refresh(self):
        if not self.running:
            return
        self._schedule(delay_ms=0)

    def clear_selection(self):
        changed = bool(self._selected_frames or self._timeline_key_focus)
        self._selected_frames = set()
        self._anchor_frame = None
        self._timeline_key_focus = False
        if changed:
            self._redraw_overlay()
        return changed

    def set_visible(self, visible):
        visible = bool(visible)
        changed = visible != self.visible
        self.visible = visible
        if not visible:
            self._cancel_interactions()
            self.clear_selection()
        self._sync_visibility()
        if visible:
            self._schedule()
        if changed:
            self._record(
                "parent_child_timeline_keys_visibility_changed",
                visible=self.visible,
            )
        return self.visible

    def toggle_visibility(self):
        return self.set_visible(not self.visible)

    def _create_overlay(self, parent):
        if _is_valid_qobject(self.overlay):
            return self.overlay
        # Own a sibling of TimeCursor on its stable Transport Controls pane.
        # Never parent directly to the volatile QOpenGLWidget.
        if self._overlay_factory is not None:
            overlay = self._overlay_factory(parent)
        else:
            if self._overlay_class is None:
                self._overlay_class = _make_overlay_class(
                    self.QtCore, self.QtGui, self.QtWidgets
                )
            overlay = self._overlay_class(parent)
        self.overlay = overlay
        return overlay

    def _destroy_overlay(self):
        overlay = self.overlay
        self.overlay = None
        self.geometry = None
        if overlay is None:
            return
        _safe(overlay.clear)
        _safe(overlay.hide)
        _safe(lambda: overlay.setParent(None))
        _safe(overlay.close)
        _safe(overlay.deleteLater)

    def _sync_geometry(self):
        attachment = _safe(
            lambda: self.context.find_ui_surface_attachment("timeline"),
            None,
        )
        try:
            host, geometry = attachment
            x, y, width, height = tuple(geometry)
            geometry = (int(x), int(y), int(width), int(height))
            if not _is_valid_qobject(host):
                raise ValueError("invalid timeline host")
        except (TypeError, ValueError):
            self.geometry = None
            if _is_valid_qobject(self.overlay):
                _safe(self.overlay.hide)
            return False
        if geometry[2] <= 20 or geometry[3] <= 10:
            self.geometry = None
            if _is_valid_qobject(self.overlay):
                _safe(self.overlay.hide)
            return False
        if _is_valid_qobject(self.overlay):
            same_parent = _safe(
                lambda: self.overlay.parentWidget() == host, False
            )
            if not same_parent:
                self._destroy_overlay()
        self.geometry = geometry
        overlay = self._create_overlay(host)
        if not _is_valid_qobject(overlay):
            return False
        rect = self.QtCore.QRect(*geometry)
        _safe(lambda: overlay.setGeometry(rect))
        return True

    def _sync_visibility(self):
        if not _is_valid_qobject(self.overlay):
            return False
        should_show = self.geometry is not None and self.visible
        if should_show:
            _safe(self.overlay.show)
            _safe(self.overlay.raise_)
        else:
            _safe(self.overlay.hide)
        return should_show

    def _redraw_overlay(self):
        if not _is_valid_qobject(self.overlay):
            return
        drag_preview = None
        if self._drag_state is not None and self._drag_state.get("dragging"):
            drag_preview = (
                int(self._drag_state["delta_frames"]),
                int(self._drag_state["anchor_frame"]),
            )
        marquee_rect = None
        if self._marquee_state is not None:
            marquee_rect = (
                float(self._marquee_state["start_x"]),
                float(self._marquee_state["current_x"]),
            )
        self.overlay.set_state(
            self._start_ticks,
            self._stop_ticks,
            self._start_frame,
            self._stop_frame,
            self._offset_keys,
            self._weight_keys,
            self._selected_frames,
            self._hovered_frame,
            drag_preview,
            marquee_rect,
        )

    def _interaction_active(self):
        input_router = getattr(self.context, "input", None)
        return getattr(input_router, "owner", None) is not None

    def _shortcut_focus_blocked(self):
        input_router = getattr(self.context, "input", None)
        checker = getattr(input_router, "_shortcut_focus_is_blocked", None)
        if callable(checker):
            return bool(_safe(checker, False))
        focus_widget = _safe(self.QtWidgets.QApplication.focusWidget, None)
        if focus_widget is None:
            return False
        for cls_name in (
            "QLineEdit",
            "QTextEdit",
            "QPlainTextEdit",
            "QAbstractSpinBox",
        ):
            cls = getattr(self.QtWidgets, cls_name, None)
            if cls is not None and isinstance(focus_widget, cls):
                return True
        combo = getattr(self.QtWidgets, "QComboBox", None)
        if combo is not None and isinstance(focus_widget, combo):
            return bool(_safe(focus_widget.isEditable, False))
        return False

    def _is_timeline_widget(self, watched):
        if not _is_valid_qobject(self.overlay) or watched is None:
            return False
        host = _safe(self.overlay.parentWidget, None)
        if host is None:
            return False
        if watched is host or watched is self.overlay:
            return True
        is_ancestor = getattr(host, "isAncestorOf", None)
        if callable(is_ancestor):
            return bool(_safe(lambda: is_ancestor(watched), False))
        return False

    def _local_point_in_overlay(self, global_pos):
        if global_pos is None or not _is_valid_qobject(self.overlay):
            return None
        local = _safe(lambda: self.overlay.mapFromGlobal(global_pos), None)
        if local is None:
            return None
        width = _safe(self.overlay.width, 0) or 0
        height = _safe(self.overlay.height, 0) or 0
        lx = float(local.x())
        ly = float(local.y())
        if 0.0 <= lx <= float(width) and 0.0 <= ly <= float(height):
            return lx, ly
        return None

    def _delta_frames_from_dx(self, dx):
        if (
            self._start_frame is None
            or self._stop_frame is None
            or not _is_valid_qobject(self.overlay)
        ):
            return 0
        width = float(_safe(self.overlay.width, 0) or 0)
        span_frames = float(self._stop_frame - self._start_frame)
        if width <= 1.0 or span_frames <= 0.0:
            return 0
        _left, track_span = _timeline_track_bounds(width)
        px_per_frame = track_span / span_frames
        if px_per_frame <= 0.0:
            return 0
        return int(round(float(dx) / px_per_frame))

    def _cancel_interactions(self):
        changed = self._drag_state is not None or self._marquee_state is not None
        self._drag_state = None
        self._marquee_state = None
        if changed:
            self._redraw_overlay()
        return changed

    def _close_context_menu(self):
        menu = self._active_menu
        self._active_menu = None
        if menu is not None:
            _safe(menu.close, None)
            _safe(menu.deleteLater, None)

    def _select_range(self, anchor_frame, target_frame, additive=False):
        ordered_frames = [int(entry[0]) for entry in self._offset_keys]
        if anchor_frame not in ordered_frames or target_frame not in ordered_frames:
            base = set(self._selected_frames) if additive else set()
            base.add(int(target_frame))
            self._selected_frames = base
            return
        i0 = ordered_frames.index(anchor_frame)
        i1 = ordered_frames.index(target_frame)
        lo, hi = min(i0, i1), max(i0, i1)
        span = set(ordered_frames[lo : hi + 1])
        if additive:
            self._selected_frames = set(self._selected_frames) | span
        else:
            self._selected_frames = span

    def _commit_delete_selected(self):
        if not self._selected_frames:
            return False
        frames_to_delete = sorted(self._selected_frames)
        result = self._key_deleter(self.context, frames_to_delete)
        self._selected_frames = set()
        self._anchor_frame = None
        self._refresh_now()
        self._record(
            "parent_child_timeline_keys_deleted",
            frames=frames_to_delete,
            deleted=int(result.get("deleted_keys", 0)),
        )
        return True

    def _commit_move_selected(self, delta_frames):
        if not self._selected_frames or int(delta_frames) == 0:
            return False
        frames_to_move = sorted(self._selected_frames)
        result = self._key_mover(self.context, frames_to_move, int(delta_frames))
        new_frames = result.get("new_frames")
        if new_frames:
            self._selected_frames = set(int(f) for f in new_frames)
            if self._anchor_frame is not None:
                self._anchor_frame = int(self._anchor_frame) + int(delta_frames)
        else:
            self._selected_frames = set(int(f) + int(delta_frames) for f in frames_to_move)
        self._refresh_now()
        self._record(
            "parent_child_timeline_keys_moved",
            frames=frames_to_move,
            delta=int(delta_frames),
            moved=int(result.get("moved_keys", 0)),
        )
        return True

    def _jump_to_frame(self, frame):
        sdk = getattr(self.context, "sdk", None)
        if sdk is None:
            return
        try:
            player = sdk.FBPlayerControl()
            transport = _safe(player.GetTransportFps, None)
            tpf = offset_keys._ticks_per_frame(sdk, transport)
            target_time = offset_keys._time_for_frame(
                sdk, int(frame), tpf, transport
            )
            if target_time is not None and hasattr(player, "Goto"):
                player.Goto(target_time)
        except Exception:
            pass

    def _open_context_menu(self, global_pos, clicked_frame):
        self._close_context_menu()
        menu = self.QtWidgets.QMenu(
            self.overlay.window() if _is_valid_qobject(self.overlay) else None
        )
        self._active_menu = menu
        count = len(self._selected_frames)
        delete_label = (
            "Delete Selected Offset Key"
            if count == 1
            else "Delete Selected Offset Keys ({0})".format(count)
        )
        act_delete = menu.addAction(delete_label)
        act_delete.setEnabled(count > 0)
        act_select_all = menu.addAction("Select All Offset Keys")
        act_select_all.setEnabled(bool(self._offset_keys))
        act_jump = menu.addAction("Jump to Frame {0}".format(int(clicked_frame)))

        def _cleanup():
            if self._active_menu is menu:
                self._active_menu = None
            _safe(menu.deleteLater, None)

        menu.aboutToHide.connect(_cleanup)
        chosen = menu.exec_(global_pos) if hasattr(menu, "exec_") else menu.exec(global_pos)
        if chosen is act_delete:
            self._commit_delete_selected()
        elif chosen is act_select_all:
            self._selected_frames = set(int(entry[0]) for entry in self._offset_keys)
            self._timeline_key_focus = bool(self._selected_frames)
            self._redraw_overlay()
        elif chosen is act_jump:
            self._jump_to_frame(clicked_frame)

    def _handle_mouse_press(self, watched, event):
        if not self.visible or not _is_valid_qobject(self.overlay):
            return False
        if not self._offset_keys:
            if self._timeline_key_focus or self._selected_frames:
                self.clear_selection()
            return False

        button = _event_button(event)
        global_pos = _event_global_pos(event)
        inside_timeline = self._is_timeline_widget(watched)
        local = self._local_point_in_overlay(global_pos) if inside_timeline else None
        active_popup = _safe(self.QtWidgets.QApplication.activePopupWidget, None)
        if active_popup is not None:
            return False

        if local is None:
            # Clicking outside the timeline releases timeline key-focus so DEL
            # in the Viewport/Navigator always deletes objects, never keys.
            if self._timeline_key_focus:
                self._timeline_key_focus = False
            return False

        lx, _ly = local
        width = float(_safe(self.overlay.width, 0) or 0)
        hit = _hit_test_offset_key(
            self._offset_keys, self._start_ticks, self._stop_ticks, width, lx
        )
        modifiers = _event_modifiers(event)
        ctrl = _has_modifier(modifiers, self._ctrl_mod)
        shift = _has_modifier(modifiers, self._shift_mod)

        if button == self._right_button:
            if hit is not None:
                hit_frame = int(hit[0])
                if hit_frame not in self._selected_frames:
                    self._selected_frames = set((hit_frame,))
                    self._anchor_frame = hit_frame
                self._timeline_key_focus = True
                self._redraw_overlay()
                self._suppress_next_context_menu = True
                self._open_context_menu(global_pos, hit_frame)
                return True
            self._timeline_key_focus = False
            return False

        if button != self._left_button:
            return False

        if hit is not None:
            hit_frame = int(hit[0])
            was_selected = hit_frame in self._selected_frames
            collapse_on_release = False
            if ctrl:
                if was_selected:
                    self._selected_frames.discard(hit_frame)
                else:
                    self._selected_frames.add(hit_frame)
                    self._anchor_frame = hit_frame
            elif shift and self._anchor_frame is not None:
                self._select_range(self._anchor_frame, hit_frame, additive=False)
            elif not was_selected:
                self._selected_frames = set((hit_frame,))
                self._anchor_frame = hit_frame
            else:
                # Keep multi-selection intact until release so dragging moves all.
                collapse_on_release = len(self._selected_frames) > 1

            self._timeline_key_focus = bool(self._selected_frames)
            if hit_frame in self._selected_frames:
                self._drag_state = {
                    "press_x": lx,
                    "anchor_frame": hit_frame,
                    "delta_frames": 0,
                    "dragging": False,
                    "collapse_on_release": collapse_on_release,
                    "clicked_frame": hit_frame,
                }
            self._redraw_overlay()
            return True

        if shift:
            self._marquee_state = {
                "start_x": lx,
                "current_x": lx,
                "additive": ctrl,
                "base_selection": set(self._selected_frames) if ctrl else set(),
            }
            self._timeline_key_focus = True
            self._redraw_overlay()
            return True

        # Empty timeline click: clear blue selection and let MoBu scrub normally.
        self.clear_selection()
        return False

    def _handle_mouse_move(self, watched, event):
        if self._drag_state is not None:
            global_pos = _event_global_pos(event)
            local = _safe(lambda: self.overlay.mapFromGlobal(global_pos), None)
            if local is None:
                return True
            lx = float(local.x())
            dx = lx - float(self._drag_state["press_x"])
            if not self._drag_state["dragging"] and abs(dx) >= DRAG_THRESHOLD_PX:
                self._drag_state["dragging"] = True
            if self._drag_state["dragging"]:
                delta = self._delta_frames_from_dx(dx)
                if delta != self._drag_state["delta_frames"]:
                    self._drag_state["delta_frames"] = delta
                    self._redraw_overlay()
            return True

        if self._marquee_state is not None:
            global_pos = _event_global_pos(event)
            local = _safe(lambda: self.overlay.mapFromGlobal(global_pos), None)
            if local is None:
                return True
            width = float(_safe(self.overlay.width, 0) or 0)
            lx = max(0.0, min(width - 1.0, float(local.x())))
            self._marquee_state["current_x"] = lx
            in_box = _frames_in_marquee(
                self._offset_keys,
                self._start_ticks,
                self._stop_ticks,
                width,
                self._marquee_state["start_x"],
                lx,
            )
            self._selected_frames = set(self._marquee_state["base_selection"]) | in_box
            self._redraw_overlay()
            return True

        if not self.visible or not self._offset_keys or not _is_valid_qobject(self.overlay):
            return False
        if not self._is_timeline_widget(watched):
            if self._hovered_frame is not None:
                self._hovered_frame = None
                self._redraw_overlay()
            return False
        local = self._local_point_in_overlay(_event_global_pos(event))
        if local is None:
            if self._hovered_frame is not None:
                self._hovered_frame = None
                self._redraw_overlay()
            return False
        width = float(_safe(self.overlay.width, 0) or 0)
        hit = _hit_test_offset_key(
            self._offset_keys, self._start_ticks, self._stop_ticks, width, local[0]
        )
        new_hover = int(hit[0]) if hit is not None else None
        if new_hover != self._hovered_frame:
            self._hovered_frame = new_hover
            self._redraw_overlay()
        return False

    def _handle_mouse_release(self, event):
        if self._drag_state is not None:
            drag = self._drag_state
            self._drag_state = None
            if drag.get("dragging"):
                delta = int(drag.get("delta_frames") or 0)
                if delta != 0:
                    self._commit_move_selected(delta)
                else:
                    self._redraw_overlay()
            elif drag.get("collapse_on_release"):
                clicked = int(drag["clicked_frame"])
                self._selected_frames = set((clicked,))
                self._anchor_frame = clicked
                self._redraw_overlay()
            else:
                self._redraw_overlay()
            return True

        if self._marquee_state is not None:
            self._marquee_state = None
            self._timeline_key_focus = bool(self._selected_frames)
            if self._selected_frames:
                self._anchor_frame = min(self._selected_frames)
            self._redraw_overlay()
            return True

        # Non-overlay mouse release can change scene selection or timeline zoom.
        self._schedule(delay_ms=EDIT_SETTLE_MS)
        return False

    def _handle_key_event(self, event, is_shortcut_override=False):
        key = _event_key(event)
        if self._drag_state is not None or self._marquee_state is not None:
            if key == self._key_escape:
                if is_shortcut_override:
                    _safe(event.accept, None)
                    return False
                self._cancel_interactions()
                return True
            return False

        if not self._timeline_key_focus or not self._selected_frames:
            return False
        if self._shortcut_focus_blocked():
            return False

        if key in (self._key_delete, self._key_backspace):
            if is_shortcut_override:
                _safe(event.accept, None)
                return False
            return self._commit_delete_selected()

        if key == self._key_escape:
            if is_shortcut_override:
                _safe(event.accept, None)
                return False
            return self.clear_selection()

        return False

    def _observe_ui_event(self, watched, event):
        if not self.running or watched is self.overlay:
            return False
        if self._interaction_active():
            return False

        event_type = _safe(event.type, None)

        if event_type in self._deactivation_events:
            self._cancel_interactions()
            self._timeline_key_focus = False
            self._schedule(delay_ms=50)
            return False

        if event_type in self._activation_events or event_type in self._geometry_events:
            self._schedule(delay_ms=50)
            return False

        if event_type == self._wheel_event:
            self._schedule(delay_ms=30)
            return False

        if event_type == self._context_menu_event and self._suppress_next_context_menu:
            self._suppress_next_context_menu = False
            return True

        if event_type in (self._mouse_press_event, self._mouse_dbl_event):
            return self._handle_mouse_press(watched, event)

        if event_type == self._mouse_move_event:
            return self._handle_mouse_move(watched, event)

        if event_type == self._mouse_release_event:
            return self._handle_mouse_release(event)

        if event_type == self._shortcut_override_event:
            return self._handle_key_event(event, is_shortcut_override=True)

        if event_type == self._key_press_event:
            return self._handle_key_event(event, is_shortcut_override=False)

        if event_type == self._key_release_event:
            if not self._shortcut_focus_blocked():
                self._schedule(delay_ms=EDIT_SETTLE_MS)
            return False

        if event_type == self._hide_event:
            is_popup = _safe(
                lambda: isinstance(
                    watched, (self.QtWidgets.QMenu, self.QtWidgets.QDialog)
                ),
                False,
            )
            if is_popup:
                self._schedule(delay_ms=EDIT_SETTLE_MS)

        return False

    @staticmethod
    def _fallback_time_span(take):
        span = _safe(lambda: take.LocalTimeSpan, None)
        if span is None:
            return None, None
        start = _safe(span.GetStart, _safe(lambda: span.Start, None))
        stop = _safe(span.GetStop, _safe(lambda: span.Stop, None))
        return start, stop

    def _refresh_now(self):
        if not self.running or self._interaction_active():
            return
        if self._drag_state is not None or self._marquee_state is not None:
            return
        active_modal = _safe(self.QtWidgets.QApplication.activeModalWidget, None)
        if active_modal is not None:
            return
        if not self._sync_geometry() or self.overlay is None:
            return
        try:
            take = self.context.take
            player = self.context.player_control
            start_time = _safe(lambda: player.ZoomWindowStart, None)
            stop_time = _safe(lambda: player.ZoomWindowStop, None)
            start_ticks = _time_ticks(start_time)
            stop_ticks = _time_ticks(stop_time)
            if (
                start_ticks is None
                or stop_ticks is None
                or stop_ticks <= start_ticks
            ):
                start_time, stop_time = self._fallback_time_span(take)
                start_ticks = _time_ticks(start_time)
                stop_ticks = _time_ticks(stop_time)

            sdk = getattr(self.context, "sdk", None)
            transport = offset_keys._transport_mode(sdk)
            tpf = offset_keys._ticks_per_frame(sdk, transport)
            self._start_ticks = start_ticks
            self._stop_ticks = stop_ticks
            self._start_frame = (
                offset_keys._frame_from_time(start_time, tpf)
                if start_time is not None
                else None
            )
            self._stop_frame = (
                offset_keys._frame_from_time(stop_time, tpf)
                if stop_time is not None
                else None
            )

            snapshot = self._snapshot_reader(self.context)
            self._offset_keys = tuple(snapshot.get("offset_keys", ()) or ())
            self._weight_keys = tuple(snapshot.get("weight_keys", ()) or ())
            valid_frames = set(int(entry[0]) for entry in self._offset_keys)
            self._selected_frames &= valid_frames
            if self._anchor_frame not in valid_frames:
                self._anchor_frame = None
            if not self._selected_frames:
                self._timeline_key_focus = False

            self._redraw_overlay()
            self._sync_visibility()
            self.last_offset_key_count = len(self._offset_keys)
            self.last_weight_key_count = len(self._weight_keys)
            self.last_error = None
        except Exception as error:
            self.last_error = str(error)
            self.last_offset_key_count = 0
            self.last_weight_key_count = 0
            self._offset_keys = ()
            self._weight_keys = ()
            self._selected_frames = set()
            _safe(self.overlay.clear)
            self._record(
                "parent_child_timeline_keys_refresh_error",
                error=self.last_error,
            )

    def status(self):
        return {
            "running": bool(self.running),
            "surface_attached": bool(
                self.geometry is not None and _is_valid_qobject(self.overlay)
            ),
            "visible": bool(self.visible),
            "offset_key_count": int(self.last_offset_key_count),
            "weight_key_count": int(self.last_weight_key_count),
            "selected_frames": tuple(sorted(self._selected_frames)),
            "timeline_key_focus": bool(self._timeline_key_focus),
            "timer_active": bool(_safe(self._timer.isActive, False)),
            "last_error": self.last_error,
        }


def start(context):
    global _SERVICE
    if _SERVICE is not None:
        if _SERVICE.context is context:
            return _SERVICE.start()
        _SERVICE.stop()
    _SERVICE = ParentChildTimelineKeysService(context)
    return _SERVICE.start()


def stop():
    global _SERVICE
    if _SERVICE is not None:
        _SERVICE.stop()
    _SERVICE = None


def refresh():
    if _SERVICE is not None and _SERVICE.running:
        _SERVICE.refresh()
        return True
    return False


def clear_selection():
    if _SERVICE is not None:
        return _SERVICE.clear_selection()
    return False


def toggle_visibility():
    if _SERVICE is not None:
        return _SERVICE.toggle_visibility()
    return False


def status():
    if _SERVICE is None:
        return {"running": False}
    return _SERVICE.status()
