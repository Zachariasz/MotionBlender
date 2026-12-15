"""Interactive FCurve Smooth / Relax Brush controller."""

from __future__ import absolute_import

import bisect
import math
import time

from ..interactions.floating_toolbar import (
    is_application_active,
    parent_window_for_surface,
    qt_application_instance,
)
from .brush_toolbar import (
    FCurveBrushControlBar,
    sweep_stale_fcurve_brush_toolbars,
)
from .discovery import displayed_curve_records, find_visible_fcurve_surface
from .snapshots import _key_selected, _key_value
from .view_sync import (
    DEFAULT_SETTLE_MS,
    SUPPORTED_CAMERA_SYNC_MODES,
    WHEEL_SETTLE_MS,
    CameraSyncController,
    transform_is_synced,
    transform_sdk_span,
)
from .view_transform import FCurveViewTransform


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


def _valid_widget(widget):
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


MIN_RADIUS_PX = 10
MAX_RADIUS_PX = 250
RADIUS_STEP_PX = 5
RADIUS_PRESETS_PX = (25, 45, 80, 130)
STRENGTH_STEP = 0.05
STRENGTH_PRESETS = (0.15, 0.35, 0.60, 0.85)
MIN_STEP_DISTANCE_PX = 2.0
MIN_STEP_INTERVAL_S = 0.016
HOLD_STEP_INTERVAL_S = 0.030
EVAL_THROTTLE_S = 0.033
EPSILON = 1e-6

HOVER_COLOR = (95, 195, 255, 225)
PAINT_COLOR = (90, 235, 145, 240)

_ACTIVE_BRUSH = None
_AUTO_TANGENT_MODE = None


def _clamp(value, minimum, maximum):
    return max(float(minimum), min(float(maximum), float(value)))


def _widget_global_rect(widget):
    rect = widget.rect()
    top_left = widget.mapToGlobal(rect.topLeft())
    return (
        int(top_left.x()),
        int(top_left.y()),
        int(rect.width()),
        int(rect.height()),
    )


def _key_time_ticks(curve, index):
    try:
        return int(curve.KeyGetTime(index).Get())
    except Exception:
        pass
    try:
        return int(curve.Keys[index].Time.Get())
    except Exception:
        return 0


def _local_cursor_in_rect(global_cursor, rect):
    gx, gy, _w, _h = rect
    return float(global_cursor[0]) - float(gx), float(global_cursor[1]) - float(gy)


def _auto_tangent_mode():
    global _AUTO_TANGENT_MODE
    if _AUTO_TANGENT_MODE is None:
        try:
            from pyfbsdk import FBTangentMode

            _AUTO_TANGENT_MODE = FBTangentMode.kFBTangentModeAuto
        except Exception:
            return None
    return _AUTO_TANGENT_MODE


def _visible_key_index_bounds(curve_keys, key_times, transform, cx, radius):
    count = len(curve_keys)
    if count < 3:
        return 1, 1
    local_x_to_time = getattr(transform, "local_x_to_time", None)
    if key_times is None or not callable(local_x_to_time):
        return 1, count - 1
    try:
        t_a = float(local_x_to_time(cx - radius - 2.0))
        t_b = float(local_x_to_time(cx + radius + 2.0))
    except Exception:
        return 1, count - 1
    if not (math.isfinite(t_a) and math.isfinite(t_b)):
        return 1, count - 1
    t_lo, t_hi = (t_a, t_b) if t_a <= t_b else (t_b, t_a)
    start_pos = max(1, bisect.bisect_left(key_times, t_lo) - 1)
    end_pos = min(count - 1, bisect.bisect_right(key_times, t_hi) + 1)
    return start_pos, end_pos


def compute_brush_step_updates(
    curve_keys,
    transform,
    local_cursor,
    radius_px,
    strength,
    lock_selected=True,
    mode="2d",
    key_times=None,
):
    """Compute relaxed values for keys on one curve inside the brush reach.

    ``curve_keys`` is an ordered sequence of ``(index, time_ticks, value, selected)``.
    Endpoints (0 and N-1) are always kept pinned.  Returns a dict ``{index: new_value}``
    plus a list of ``(px, py)`` local coordinates for highlighted keys.
    """
    count = len(curve_keys)
    if count < 3:
        return {}, ()

    cx, cy = float(local_cursor[0]), float(local_cursor[1])
    radius = max(1.0, float(radius_px))
    radius_sq = radius * radius
    strength = _clamp(strength, 0.0, 1.0)
    mode = str(mode or "2d").lower()

    start_pos, end_pos = _visible_key_index_bounds(
        curve_keys,
        key_times,
        transform,
        cx,
        radius,
    )
    if start_pos >= end_pos:
        return {}, ()

    updates = {}
    highlights = []
    for pos in range(start_pos, end_pos):
        index, time_ticks, value, selected = curve_keys[pos]
        if lock_selected and selected:
            continue
        px, py = transform.key_local_point(time_ticks, value)
        dx = float(px) - cx
        if mode == "1d_time":
            dist_sq = dx * dx
        else:
            dy = float(py) - cy
            dist_sq = (dx * dx) + (dy * dy)
        if dist_sq > radius_sq:
            continue

        normalized = dist_sq / radius_sq
        falloff = (1.0 - normalized) ** 2
        alpha = strength * falloff
        if alpha <= EPSILON:
            highlights.append((float(px), float(py)))
            continue

        _pi, prev_t, prev_v, _ps = curve_keys[pos - 1]
        _ni, next_t, next_v, _ns = curve_keys[pos + 1]
        dt_left = abs(float(time_ticks - prev_t))
        dt_right = abs(float(next_t - time_ticks))
        denom = dt_left + dt_right
        if denom <= EPSILON:
            highlights.append((float(px), float(py)))
            continue
        target = ((dt_right * float(prev_v)) + (dt_left * float(next_v))) / denom
        new_value = float(value) + (alpha * (target - float(value)))
        if abs(new_value - float(value)) > EPSILON:
            updates[int(index)] = float(new_value)
            _upx, upy = transform.key_local_point(time_ticks, new_value)
            highlights.append((float(px), float(upy)))
        else:
            highlights.append((float(px), float(py)))

    return updates, tuple(highlights)


class FCurveSmoothBrushController(object):
    """Multi-stroke interactive relax brush operating over the FCurve editor."""

    handles_wheel = True
    wheel_requires_shift = True

    def __init__(
        self,
        context,
        surface,
        manager=None,
        initial_transform=None,
        initial_cursor=None,
    ):
        self.context = context
        self.surface = surface
        self.manager = manager
        self.invocation = {
            "operation": "brush",
            "domain": "fcurve",
            "ui_context": "fcurve",
            "surface": surface,
        }
        self.active = False
        self.painting = False
        self.pending_right_exit = False
        self.radius_px = 45
        self.strength = 0.35
        self.lock_selected = True
        self.mode = "2d"
        self.auto_tangents = True
        self.camera_sync = "auto"
        self.records = ()
        self.transform = initial_transform
        self._initial_transform = initial_transform
        self._transform_dirty = False
        self._overlay_rect = None
        self._overlay = None
        self._control_bar = None
        self._app_active = True
        self._cursor_claimed = False
        self._stroke_undo = None
        self._stroke_dirty_eval = False
        self._stroke_auto_tangent_done = set()
        self._last_eval_time = 0.0
        self._last_paint_cursor = None
        self._last_paint_time = 0.0
        self._cursor_global = (
            (float(initial_cursor[0]), float(initial_cursor[1]))
            if initial_cursor is not None
            else (0.0, 0.0)
        )
        self._has_initial_cursor = initial_cursor is not None
        self._shift_down = False
        self._snapshot_cache = {}
        self._snapshot_times = {}
        self._native_drag_active = False
        self._middle_drag_active = False
        self._sync = CameraSyncController(self._on_delayed_refresh)
        self._capturing_snapshot = False
        self._observer_attached = False
        self._last_layer_id = None

    def _load_settings(self):
        settings = {}
        if self.manager is not None and hasattr(self.manager, "fcurves_settings"):
            settings = dict(self.manager.fcurves_settings() or {})
        else:
            settings = dict(getattr(self.context, "fcurves_settings", {}) or {})
        self.radius_px = int(
            _clamp(settings.get("brush_radius_px", 45), MIN_RADIUS_PX, MAX_RADIUS_PX)
        )
        self.strength = float(
            _clamp(settings.get("brush_strength", 0.35), 0.05, 1.0)
        )
        self.lock_selected = bool(settings.get("brush_lock_selected", True))
        mode = str(settings.get("brush_mode", "2d") or "2d").lower()
        self.mode = mode if mode in ("2d", "1d_time") else "2d"
        self.auto_tangents = bool(settings.get("feather_auto_tangents", True))
        camera_sync = str(
            settings.get("brush_camera_sync", "auto") or "auto"
        ).strip().lower()
        self.camera_sync = (
            camera_sync if camera_sync in SUPPORTED_CAMERA_SYNC_MODES else "auto"
        )

    def _persist_fcurves_settings(self, updates):
        if self.manager is not None and hasattr(
            self.manager, "update_fcurves_settings"
        ):
            try:
                current = (
                    self.manager.fcurves_settings()
                    if hasattr(self.manager, "fcurves_settings")
                    else None
                )
                if isinstance(current, dict) and all(
                    current.get(k) == v for k, v in updates.items()
                ):
                    return
                self.manager.update_fcurves_settings(dict(updates))
            except Exception:
                pass

    def _save_settings(self):
        self._persist_fcurves_settings(
            {
                "brush_radius_px": int(self.radius_px),
                "brush_strength": float(self.strength),
                "brush_lock_selected": bool(self.lock_selected),
                "brush_mode": str(self.mode),
            }
        )

    def _ensure_surface(self):
        if _valid_widget(self.surface):
            return self.surface
        reacquired = find_visible_fcurve_surface(self.context)
        if _valid_widget(reacquired):
            self.surface = reacquired
            self.invocation["surface"] = reacquired
            try:
                self.context.input.rebind_surface(self, reacquired)
            except Exception:
                pass
            return reacquired
        return None

    def start(self):
        if self.active:
            return True
        if self._ensure_surface() is None:
            return False
        self._load_settings()
        self.records = displayed_curve_records(self.context)
        self._overlay_rect = _widget_global_rect(self.surface)
        if not self._has_initial_cursor:
            self._cursor_global = self.context.input.cursor_position()
        if self._initial_transform is not None:
            self.transform = self._initial_transform
            self._initial_transform = None
            _, self._last_layer_id = self._current_view_state()
        else:
            self._ensure_transform(force=True)
            if self.records:
                prev_digest = getattr(self.transform, "snapshot_digest", None)
                should_snap = (
                    self.camera_sync == "always_frame"
                    or (
                        self.camera_sync == "auto"
                        and not transform_is_synced(self.transform)
                    )
                )
                if should_snap:
                    self._sync.trigger_camera_snap(
                        self.context,
                        surface=self.surface,
                        selected_only=False,
                        previous_digest=prev_digest,
                    )
        self._overlay = self.context.overlays.claim(self, self._overlay_rect)
        # Keep the normal OS pointer visible so the user can click the floating toolbar.
        self._cursor_claimed = False
        self.context.input.claim(
            self,
            self.handle_input,
            self.stop,
            self.surface,
        )
        ui_ctx = getattr(self.context, "ui_context", None)
        add_obs = getattr(ui_ctx, "add_event_observer", None)
        if callable(add_obs) and not self._observer_attached:
            try:
                add_obs(self._on_ui_event)
                self._observer_attached = True
            except Exception:
                pass
        self.active = True
        self._app_active = is_application_active()
        self._create_control_bar()
        self._persist_fcurves_settings({"brush_last_mode": "smooth"})
        self._refresh_curve_cache()
        self._update_overlay(repaint_immediately=True)
        if self._control_bar is not None:
            self._control_bar.position_in_rect(self._overlay_rect)
            if self._app_active:
                self._control_bar.show()
        return True

    def stop(self):
        global _ACTIVE_BRUSH
        if not self.active:
            self._destroy_control_bar()
            if _ACTIVE_BRUSH is self:
                _ACTIVE_BRUSH = None
            return
        self.active = False
        self.painting = False
        self.pending_right_exit = False
        self._native_drag_active = False
        self._middle_drag_active = False
        self._destroy_control_bar()
        if self._observer_attached:
            ui_ctx = getattr(self.context, "ui_context", None)
            rem_obs = getattr(ui_ctx, "remove_event_observer", None)
            if callable(rem_obs):
                try:
                    rem_obs(self._on_ui_event)
                except Exception:
                    pass
            self._observer_attached = False
        self._stop_refresh_timer()
        self._end_stroke(commit=True)
        try:
            self.context.input.release(self)
        except Exception:
            pass
        try:
            self.context.overlays.release(self)
        except Exception:
            pass
        if self._cursor_claimed:
            try:
                self.context.overlays.release_cursor(self)
            except Exception:
                pass
            self._cursor_claimed = False
        self._overlay = None
        if _ACTIVE_BRUSH is self:
            _ACTIVE_BRUSH = None

    def _stop_refresh_timer(self):
        self._sync.stop()

    def _schedule_transform_refresh(
        self,
        delay_ms=DEFAULT_SETTLE_MS,
        keep_navigating=False,
    ):
        self._transform_dirty = True
        if not self.active:
            return
        prev_digest = getattr(self.transform, "snapshot_digest", None)
        self._sync.schedule_settle(
            delay_ms=delay_ms,
            previous_digest=prev_digest,
            allow_retry=True,
            keep_navigating=keep_navigating,
        )

    def _create_control_bar(self):
        if qt_application_instance() is None:
            return None
        sweep_stale_fcurve_brush_toolbars()
        bar = FCurveBrushControlBar(
            callbacks={
                "switch_mode": self._switch_to_grab_brush,
                "radius_down": self._toolbar_radius_down,
                "cycle_radius": self._toolbar_cycle_radius,
                "radius_up": self._toolbar_radius_up,
                "strength_down": self._toolbar_strength_down,
                "cycle_strength": self._toolbar_cycle_strength,
                "strength_up": self._toolbar_strength_up,
                "toggle_shape": self._toolbar_toggle_shape,
                "toggle_lock": self._toolbar_toggle_lock,
                "sync_view": self._snap_and_resync_camera,
                "close": self.stop,
            },
            parent_window=parent_window_for_surface(self.surface),
        )
        self._control_bar = bar
        return bar

    def _sync_control_bar(self):
        bar = self._control_bar
        if bar is None:
            return
        desynced = bool(
            self.transform is not None and not transform_is_synced(self.transform)
        )
        bar.update_state(
            tool_mode="smooth",
            radius_px=self.radius_px,
            strength=self.strength,
            reach_mode=self.mode,
            lock_selected=self.lock_selected,
            desynced=desynced,
            shift_down=self._shift_down,
        )
        if self._overlay_rect is not None:
            bar.position_in_rect(self._overlay_rect)

    def _destroy_control_bar(self):
        bar = self._control_bar
        self._control_bar = None
        if bar is not None:
            try:
                bar.destroy()
            except Exception:
                pass

    def _cursor_over_control_bar(self, global_pos):
        bar = self._control_bar
        if bar is None or global_pos is None:
            return False
        try:
            return bool(bar.contains_global_point(global_pos))
        except Exception:
            return False

    def _sync_app_visibility(self):
        active_now = is_application_active()
        if active_now != self._app_active:
            self._app_active = active_now
            if self._control_bar is not None:
                if active_now:
                    self._control_bar.show()
                else:
                    self._control_bar.hide()
        return self._app_active

    def _on_ui_event(self, watched, event):
        if not self.active or self._capturing_snapshot or self.painting:
            return False
        try:
            etype = event.type()
            ename = str(getattr(etype, "name", etype))
        except Exception:
            return False
        if ename in ("ApplicationActivate", "ApplicationDeactivate"):
            self._sync_app_visibility()
            return False
        if ename not in ("Wheel", "MouseButtonRelease", "Resize", "Move"):
            return False
        try:
            cls_name = ""
            acc_name = ""
            if hasattr(watched, "accessibleName"):
                acc_name = str(watched.accessibleName() or "")
            if hasattr(watched, "metaObject"):
                cls_name = str(watched.metaObject().className() or "")
            if (
                watched is self.surface
                or "FCurve" in acc_name
                or "TopPanel" in acc_name
                or "FrameAll" in acc_name
                or "FCurve" in cls_name
            ):
                delay = WHEEL_SETTLE_MS if ename == "Wheel" else 50
                self._schedule_transform_refresh(delay)
        except Exception:
            pass
        return False

    def _on_delayed_refresh(self):
        if not self.active or self.painting:
            return
        self._transform_dirty = True
        self._ensure_transform(force=True)
        self._refresh_curve_cache()
        new_digest = getattr(self.transform, "snapshot_digest", None)
        self._sync.finish_or_retry(new_digest)
        self._update_overlay()

    def _snap_and_resync_camera(self):
        prev_digest = getattr(self.transform, "snapshot_digest", None)
        self._transform_dirty = True
        if self._sync.trigger_camera_snap(
            self.context,
            surface=self.surface,
            selected_only=False,
            previous_digest=prev_digest,
        ):
            self._update_overlay()
            return True
        self._ensure_transform(force=True)
        self._refresh_curve_cache()
        self._update_overlay()
        return False

    def _cursor_outside_plot(self, payload):
        cursor = payload.get("cursor") or self._cursor_global
        if self._overlay_rect is None or self.transform is None or cursor is None:
            return False
        local_x, local_y = _local_cursor_in_rect(cursor, self._overlay_rect)
        plot_left, plot_top, plot_right, plot_bottom = self.transform.plot_rect
        return (
            local_x < float(plot_left)
            or local_x > float(plot_right)
            or local_y < float(plot_top)
            or local_y > float(plot_bottom)
        )

    def should_pass_through(self, payload):
        event_type = payload.get("type")
        button = payload.get("button")
        cursor = payload.get("cursor") or payload.get("global_pos") or self._cursor_global
        if not self.painting and event_type in (
            "mouse_press",
            "mouse_move",
            "mouse_release",
            "context_menu",
        ):
            if self._cursor_over_control_bar(cursor):
                return True
        prev_digest = getattr(self.transform, "snapshot_digest", None)
        if event_type in ("key_press", "key_release"):
            key = str(payload.get("key") or "").upper()
            if (
                not self.painting
                and key in (" ", "SPACE")
                and not payload.get("control")
                and not payload.get("alt")
                and not payload.get("meta")
            ):
                return True
            if (
                key in ("F", "A")
                and not payload.get("control")
                and not payload.get("alt")
                and not payload.get("shift")
            ):
                if event_type == "key_press":
                    self._schedule_transform_refresh(60, keep_navigating=True)
                    self._update_overlay()
                else:
                    self._schedule_transform_refresh(60)
                return True
        if event_type in ("mouse_press", "mouse_move", "mouse_release"):
            if button == "middle" or self.context.input.mouse_button_down("middle"):
                if event_type == "mouse_release" and button == "middle":
                    self._middle_drag_active = False
                    self._schedule_transform_refresh(DEFAULT_SETTLE_MS)
                else:
                    was_nav = self._sync.navigating
                    self._middle_drag_active = True
                    self._transform_dirty = True
                    self._sync.begin_navigation(prev_digest)
                    if not was_nav:
                        self._update_overlay()
                return True
            if self._middle_drag_active:
                self._middle_drag_active = False
                self._schedule_transform_refresh(DEFAULT_SETTLE_MS)
            if not self.painting and (
                payload.get("control") or payload.get("alt")
            ):
                if event_type == "mouse_press":
                    self._native_drag_active = True
                    self._transform_dirty = True
                    self._sync.begin_navigation(prev_digest)
                    self._update_overlay()
                elif event_type == "mouse_release":
                    self._native_drag_active = False
                    self._schedule_transform_refresh(DEFAULT_SETTLE_MS)
                elif self._native_drag_active:
                    self._transform_dirty = True
                    self._sync.begin_navigation(prev_digest)
                else:
                    self._schedule_transform_refresh(DEFAULT_SETTLE_MS)
                return True
            if not self.painting and event_type == "mouse_press" and button == "left":
                if self._cursor_outside_plot(payload):
                    self._native_drag_active = True
                    self._transform_dirty = True
                    self._sync.begin_navigation(prev_digest)
                    self._update_overlay()
                    return True
            if self._native_drag_active:
                if event_type == "mouse_release":
                    self._native_drag_active = False
                    self._schedule_transform_refresh(DEFAULT_SETTLE_MS)
                else:
                    self._transform_dirty = True
                    self._sync.begin_navigation(prev_digest)
                return True
        if event_type == "wheel":
            if not payload.get("shift"):
                was_nav = self._sync.navigating
                self._schedule_transform_refresh(
                    WHEEL_SETTLE_MS,
                    keep_navigating=True,
                )
                if not was_nav:
                    self._update_overlay()
                return True
        return False

    def _current_view_state(self):
        layer_id = id(getattr(self.context, "animation_layer", None))
        span_tuple = None
        try:
            span = self.context.fcurves.displayed_time_span(self.surface)
            span_tuple = (int(span.GetStart().Get()), int(span.GetStop().Get()))
        except Exception:
            pass
        return span_tuple, layer_id

    def _ensure_transform(self, force=False):
        if self._ensure_surface() is None:
            self.transform = None
            return
        span_tuple, layer_id = self._current_view_state()
        last_sdk_span = transform_sdk_span(self.transform)
        if (
            self.transform is not None
            and span_tuple is not None
            and last_sdk_span is not None
            and span_tuple != last_sdk_span
        ):
            force = True
            self._transform_dirty = True
        if self._last_layer_id is not None and layer_id != self._last_layer_id:
            force = True
            self._transform_dirty = True
            self._refresh_curve_cache()
        if self._transform_dirty or self.transform is None or force:
            if self._transform_dirty or force:
                try:
                    self.context.graph_transforms.invalidate_surface(
                        self.surface
                    )
                except Exception:
                    pass
                self._transform_dirty = False
            try:
                self._overlay_rect = _widget_global_rect(self.surface)
                if self._overlay is not None:
                    self._overlay.set_rect(self._overlay_rect)
                if self._control_bar is not None:
                    self._control_bar.position_in_rect(self._overlay_rect)
            except Exception:
                pass
            surface_before = self.surface
            self._capturing_snapshot = True
            try:
                self.transform = FCurveViewTransform.capture(
                    self.context,
                    surface_before,
                    self.records,
                    (),
                )
                self._last_layer_id = layer_id
            except Exception:
                self.transform = None
            finally:
                self._capturing_snapshot = False
            if not _valid_widget(surface_before):
                reacquired = self._ensure_surface()
                if reacquired is not None:
                    if self.transform is not None:
                        try:
                            self.context.graph_transforms.put(
                                reacquired,
                                self.transform,
                            )
                        except Exception:
                            pass
                    try:
                        self._overlay_rect = _widget_global_rect(reacquired)
                        if self._overlay is not None:
                            self._overlay.set_rect(self._overlay_rect)
                    except Exception:
                        pass

    def _refresh_curve_cache(self):
        self.records = displayed_curve_records(self.context)
        cache = {}
        times_cache = {}
        for record in self.records:
            curve = record.curve
            try:
                key_count = len(curve.Keys)
            except Exception:
                continue
            entries = []
            times = []
            for idx in range(key_count):
                t_ticks = _key_time_ticks(curve, idx)
                entries.append(
                    [
                        idx,
                        t_ticks,
                        _key_value(curve, idx),
                        _key_selected(curve, idx),
                    ]
                )
                times.append(t_ticks)
            cache[record] = entries
            times_cache[record] = tuple(times)
        self._snapshot_cache = cache
        self._snapshot_times = times_cache

    def _begin_stroke(self):
        self._end_stroke(commit=True)
        self._refresh_curve_cache()
        self._stroke_undo = self.context.undo.begin("FCurve Smooth Brush")
        for record in self.records:
            if record.property is not None:
                self._stroke_undo.add_property(record.property)
        self.painting = True
        self._stroke_dirty_eval = False
        self._stroke_auto_tangent_done = set()
        self._last_eval_time = 0.0
        self._last_paint_cursor = None
        self._last_paint_time = 0.0

    def _end_stroke(self, commit=True):
        if self._stroke_dirty_eval:
            self._stroke_dirty_eval = False
            try:
                self.context.evaluation.request_fcurve()
            except Exception:
                pass
        if self._stroke_undo is not None:
            try:
                if commit:
                    self._stroke_undo.commit()
                else:
                    self._stroke_undo.cancel()
            except Exception:
                pass
            self._stroke_undo = None
        self.painting = False
        self._stroke_auto_tangent_done = set()
        self._last_paint_cursor = None

    @staticmethod
    def _set_auto_tangent(curve, index):
        mode = _auto_tangent_mode()
        if mode is None:
            return
        try:
            curve.KeySetTangentBreak(index, False)
            curve.KeySetTangentMode(index, mode)
        except Exception:
            pass

    def _request_throttled_eval(self, now):
        if (now - self._last_eval_time) >= EVAL_THROTTLE_S:
            self._last_eval_time = now
            self._stroke_dirty_eval = False
            self.context.evaluation.request_fcurve()
        else:
            self._stroke_dirty_eval = True
            if _valid_widget(self.surface):
                try:
                    self.surface.update()
                except Exception:
                    pass

    def _apply_brush_at(self, global_cursor, force=False):
        if self.transform is None or self._overlay_rect is None:
            return False, None
        now = time.perf_counter()
        if not force and self._last_paint_cursor is not None:
            elapsed = now - self._last_paint_time
            if elapsed < MIN_STEP_INTERVAL_S:
                return False, None
            dist = math.hypot(
                float(global_cursor[0]) - float(self._last_paint_cursor[0]),
                float(global_cursor[1]) - float(self._last_paint_cursor[1]),
            )
            if (
                dist < MIN_STEP_DISTANCE_PX
                and elapsed < HOLD_STEP_INTERVAL_S
            ):
                return False, None
        self._last_paint_cursor = (
            float(global_cursor[0]),
            float(global_cursor[1]),
        )
        self._last_paint_time = now

        local_cursor = _local_cursor_in_rect(
            global_cursor,
            self._overlay_rect,
        )
        effective_strength = (
            self.strength * 0.25 if self._shift_down else self.strength
        )
        any_changed = False
        all_highlights = []
        for record, entries in self._snapshot_cache.items():
            updates, curve_highlights = compute_brush_step_updates(
                entries,
                self.transform,
                local_cursor,
                self.radius_px,
                effective_strength,
                lock_selected=self.lock_selected,
                mode=self.mode,
                key_times=self._snapshot_times.get(record),
            )
            if curve_highlights:
                all_highlights.extend(curve_highlights)
            if not updates:
                continue
            curve = record.curve
            curve_id = id(curve)
            began = False
            try:
                try:
                    curve.EditBegin()
                    began = True
                except Exception:
                    try:
                        curve.KeyModifyBegin()
                        began = True
                    except Exception:
                        pass
                for index, new_value in updates.items():
                    try:
                        curve.KeySetValue(index, new_value)
                    except Exception:
                        curve.Keys[index].Value = new_value
                    entries[index][2] = float(new_value)
                    if self.auto_tangents:
                        tan_key = (curve_id, index)
                        if tan_key not in self._stroke_auto_tangent_done:
                            self._set_auto_tangent(curve, index)
                            self._stroke_auto_tangent_done.add(tan_key)
                any_changed = True
            finally:
                if began:
                    try:
                        curve.EditEnd()
                    except Exception:
                        try:
                            curve.KeyModifyEnd()
                        except Exception:
                            pass
        if any_changed:
            self._request_throttled_eval(now)
        return any_changed, tuple(all_highlights)

    def _collect_highlights(self, local_cursor):
        if self.transform is None or self._sync.suppress_highlights:
            return ()
        highlights = []
        for record, entries in self._snapshot_cache.items():
            _updates, curve_highlights = compute_brush_step_updates(
                entries,
                self.transform,
                local_cursor,
                self.radius_px,
                0.0,
                lock_selected=self.lock_selected,
                mode=self.mode,
                key_times=self._snapshot_times.get(record),
            )
            if curve_highlights:
                highlights.extend(curve_highlights)
        return tuple(highlights)

    def _update_overlay(self, repaint_immediately=False, highlights=None, sync_bar=True):
        if self._overlay is None or self._overlay_rect is None:
            return
        local_x, local_y = _local_cursor_in_rect(
            self._cursor_global,
            self._overlay_rect,
        )
        color = PAINT_COLOR if self.painting else HOVER_COLOR
        if self._sync.suppress_highlights:
            resolved_highlights = ()
        elif highlights is not None:
            resolved_highlights = tuple(highlights)
        else:
            resolved_highlights = self._collect_highlights((local_x, local_y))

        sync_tag = ""
        if self._sync.syncing:
            sync_tag = " | [Syncing...]"
        elif self.transform is not None and not transform_is_synced(self.transform):
            sync_tag = " | [Desync - C: Snap]"

        over_bar = (
            not self.painting
            and self._cursor_over_control_bar(self._cursor_global)
        )
        status = {
            "text": (
                "Smooth Brush | R: %dpx | Str: %d%% | Lock Sel: %s | Mode: %s%s"
                "  ([/]: Size | -/=: Str | L: Lock | X: 1D/2D | C: Sync | Tab/G: Grab | Esc/RMB: Exit)"
                % (
                    int(self.radius_px),
                    int(round(self.strength * (25.0 if self._shift_down else 100.0))),
                    "ON" if self.lock_selected else "OFF",
                    "1D" if self.mode == "1d_time" else "2D",
                    sync_tag,
                )
            ),
            "highlight_points": () if over_bar else resolved_highlights,
        }
        if not over_bar:
            if self.mode == "1d_time" and self.transform is not None:
                _pl, plot_top, _pr, plot_bottom = self.transform.plot_rect
                status["brush_band"] = (
                    float(local_x) - float(self.radius_px),
                    float(plot_top),
                    float(local_x) + float(self.radius_px),
                    float(plot_bottom),
                    color,
                )
            else:
                status["brush_circle"] = (
                    float(local_x),
                    float(local_y),
                    float(self.radius_px),
                    color,
                )
        self._overlay.update(status)
        if not self._overlay.widget.isVisible():
            self._overlay.show()
            if repaint_immediately:
                self._overlay.repaint()
        if sync_bar:
            self._sync_control_bar()

    def _adjust_radius(self, delta_px):
        new_radius = int(
            _clamp(self.radius_px + delta_px, MIN_RADIUS_PX, MAX_RADIUS_PX)
        )
        if new_radius != self.radius_px:
            self.radius_px = new_radius
            self._save_settings()

    def _adjust_strength(self, delta):
        new_strength = round(float(_clamp(self.strength + delta, 0.05, 1.0)), 2)
        if abs(new_strength - self.strength) > 1e-6:
            self.strength = new_strength
            self._save_settings()

    def _toolbar_radius_down(self):
        self._adjust_radius(-RADIUS_STEP_PX)
        self._update_overlay()

    def _toolbar_radius_up(self):
        self._adjust_radius(RADIUS_STEP_PX)
        self._update_overlay()

    def _toolbar_cycle_radius(self):
        nxt = RADIUS_PRESETS_PX[0]
        for preset in RADIUS_PRESETS_PX:
            if preset > int(self.radius_px):
                nxt = preset
                break
        self.radius_px = int(_clamp(nxt, MIN_RADIUS_PX, MAX_RADIUS_PX))
        self._save_settings()
        self._update_overlay()

    def _toolbar_strength_down(self):
        self._adjust_strength(-STRENGTH_STEP)
        self._update_overlay()

    def _toolbar_strength_up(self):
        self._adjust_strength(STRENGTH_STEP)
        self._update_overlay()

    def _toolbar_cycle_strength(self):
        nxt = STRENGTH_PRESETS[0]
        for preset in STRENGTH_PRESETS:
            if preset > float(self.strength) + 1e-4:
                nxt = preset
                break
        self.strength = round(float(_clamp(nxt, 0.05, 1.0)), 2)
        self._save_settings()
        self._update_overlay()

    def _toolbar_toggle_shape(self):
        self.mode = "1d_time" if self.mode == "2d" else "2d"
        self._save_settings()
        self._update_overlay()

    def _toolbar_toggle_lock(self):
        self.lock_selected = not self.lock_selected
        self._save_settings()
        self._update_overlay()

    def _switch_to_grab_brush(self):
        from .grab_brush import toggle_grab_brush

        surface = self.surface
        transform = self.transform
        cursor = self._cursor_global
        context = self.context
        manager = self.manager
        self.stop()
        return toggle_grab_brush(
            context,
            surface,
            manager=manager,
            initial_transform=transform,
            initial_cursor=cursor,
        )

    def handle_input(self, payload):
        if not self.active:
            return False
        event_type = payload.get("type")
        if "cursor" in payload and payload["cursor"] is not None:
            self._cursor_global = (
                float(payload["cursor"][0]),
                float(payload["cursor"][1]),
            )
        self._shift_down = bool(payload.get("shift"))

        if event_type == "context_menu":
            return True

        if event_type == "wheel":
            delta = int(payload.get("wheel_delta") or 0)
            if delta and self._shift_down:
                step = RADIUS_STEP_PX if delta > 0 else -RADIUS_STEP_PX
                self._adjust_radius(step)
                self._update_overlay()
            return True

        if event_type == "key_press" and not payload.get("auto_repeat"):
            key = str(payload.get("key") or "").upper()
            if key in ("ESCAPE", "ESC", "ENTER", "RETURN"):
                if key in ("ESCAPE", "ESC") and self.painting:
                    self._end_stroke(commit=False)
                    self._refresh_curve_cache()
                    self._update_overlay()
                else:
                    self.stop()
                return True
            if key in ("TAB", "G"):
                self._switch_to_grab_brush()
                return True
            if key in ("[", "91"):
                self._adjust_radius(-RADIUS_STEP_PX)
            elif key in ("]", "93"):
                self._adjust_radius(RADIUS_STEP_PX)
            elif key in ("-", "45", "MINUS"):
                self._adjust_strength(-STRENGTH_STEP)
            elif key in ("=", "+", "61", "43"):
                self._adjust_strength(STRENGTH_STEP)
            elif key == "L":
                self.lock_selected = not self.lock_selected
                self._save_settings()
            elif key == "X":
                self.mode = "1d_time" if self.mode == "2d" else "2d"
                self._save_settings()
            elif key == "C":
                self._snap_and_resync_camera()
                return True
            self._update_overlay()
            return True

        if event_type == "mouse_press":
            button = payload.get("button")
            if button == "left":
                needs_flush = (
                    self._sync.syncing
                    or self._sync.navigating
                    or self._transform_dirty
                    or self.transform is None
                )
                self._sync.cancel_pending()
                self._ensure_transform(force=needs_flush)
                self._begin_stroke()
                _changed, step_highlights = self._apply_brush_at(
                    self._cursor_global,
                    force=True,
                )
                self._update_overlay(highlights=step_highlights)
                return True
            if button == "right":
                self.pending_right_exit = True
                return True

        if event_type == "mouse_release":
            button = payload.get("button")
            if button == "left" and self.painting:
                self._end_stroke(commit=True)
                self._update_overlay()
                return True
            if button == "right" and self.pending_right_exit:
                self.pending_right_exit = False
                self.context.input.arm_terminal_guard("right")
                self.stop()
                return True

        if event_type == "mouse_move":
            if self.painting:
                _changed, step_highlights = self._apply_brush_at(
                    self._cursor_global
                )
                self._update_overlay(highlights=step_highlights, sync_bar=False)
                return True
            refreshed = False
            if self._transform_dirty and not self._sync.syncing:
                self._ensure_transform(force=True)
                self._refresh_curve_cache()
                refreshed = True
            self._update_overlay(sync_bar=refreshed)
            return True

        if event_type == "key_release":
            self._update_overlay()
        return True


def active_brush():
    return _ACTIVE_BRUSH


def toggle_brush(
    context,
    surface,
    manager=None,
    initial_transform=None,
    initial_cursor=None,
):
    global _ACTIVE_BRUSH
    if _ACTIVE_BRUSH is not None:
        previous = _ACTIVE_BRUSH
        previous.stop()
        if previous.surface is surface:
            return None
    import sys

    for mod_name, stop_fn in (
        ("mobu_tools_manager.fcurves.grab_brush", "stop_active_grab_brush"),
        ("mobu_tools_manager.motion_path", "stop_all_motion_path_brushes"),
    ):
        mod = sys.modules.get(mod_name)
        if mod is None:
            continue
        try:
            stopper = getattr(mod, stop_fn, None)
            if callable(stopper):
                stopper()
        except Exception:
            pass
    controller = FCurveSmoothBrushController(
        context,
        surface,
        manager=manager,
        initial_transform=initial_transform,
        initial_cursor=initial_cursor,
    )
    if controller.start():
        _ACTIVE_BRUSH = controller
        return controller
    return None


def stop_active_brush():
    global _ACTIVE_BRUSH
    if _ACTIVE_BRUSH is not None:
        _ACTIVE_BRUSH.stop()
        _ACTIVE_BRUSH = None
