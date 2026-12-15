"""Interactive FCurve Grab Brush controller (Blender Sculpt Grab-style)."""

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
MAX_RADIUS_PX = 400
RADIUS_STEP_PX = 5
RADIUS_PRESETS_PX = (25, 45, 80, 130)
EVAL_THROTTLE_S = 0.033
EPSILON = 1e-6

SUPPORTED_FALLOFFS = ("smooth", "sphere", "linear", "sharp")
FALLOFF_LABELS = {
    "smooth": "Smooth",
    "sphere": "Sphere",
    "linear": "Linear",
    "sharp": "Sharp",
}

HOVER_COLOR = (255, 175, 75, 230)
DRAG_COLOR = (255, 130, 55, 245)
ANCHOR_COLOR = (255, 195, 115, 125)

_ACTIVE_GRAB_BRUSH = None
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


def _make_fb_time(ticks):
    from pyfbsdk import FBTime

    return FBTime(int(ticks))


def compute_grab_falloff(normalized_dist, falloff="smooth"):
    """Evaluate Blender-style normalized falloff weight for u in [0, 1)."""
    u = float(normalized_dist)
    if u >= 1.0:
        return 0.0
    u = max(0.0, u)
    kind = str(falloff or "smooth").strip().lower()
    if kind == "sphere":
        return math.sqrt(max(0.0, 1.0 - (u * u)))
    if kind == "linear":
        return 1.0 - u
    if kind == "sharp":
        return (1.0 - u) ** 2
    return (1.0 - (u * u)) ** 2


def _visible_grab_index_bounds(curve_keys, key_times, transform, cx, radius):
    count = len(curve_keys)
    if count <= 0:
        return 0, 0
    local_x_to_time = getattr(transform, "local_x_to_time", None)
    if key_times is None or not callable(local_x_to_time):
        return 0, count
    try:
        t_a = float(local_x_to_time(cx - radius - 2.0))
        t_b = float(local_x_to_time(cx + radius + 2.0))
    except Exception:
        return 0, count
    if not (math.isfinite(t_a) and math.isfinite(t_b)):
        return 0, count
    t_lo, t_hi = (t_a, t_b) if t_a <= t_b else (t_b, t_a)
    start_pos = max(0, bisect.bisect_left(key_times, t_lo) - 1)
    end_pos = min(count, bisect.bisect_right(key_times, t_hi) + 1)
    return start_pos, end_pos


def capture_grab_weights(
    curve_keys,
    transform,
    local_cursor,
    radius_px,
    strength,
    falloff="smooth",
    lock_selected=True,
    mode="2d",
    key_times=None,
):
    """Capture per-key grab weights at stroke start for one curve.

    ``curve_keys`` is an ordered sequence of ``(index, time_ticks, value, selected)``.
    Unlike Smooth Brush, endpoints (0 and N-1) are movable.
    Returns ``(weights_by_index, highlights)``.
    """
    if not curve_keys or transform is None:
        return {}, ()
    cx, cy = float(local_cursor[0]), float(local_cursor[1])
    radius = max(1.0, float(radius_px))
    effective_strength = _clamp(strength, 0.0, 1.0)
    mode = str(mode or "2d").lower()

    start_pos, end_pos = _visible_grab_index_bounds(
        curve_keys,
        key_times,
        transform,
        cx,
        radius,
    )
    if start_pos >= end_pos:
        return {}, ()

    weights = {}
    highlights = []
    for pos in range(start_pos, end_pos):
        index, time_ticks, value, selected = curve_keys[pos]
        if lock_selected and selected:
            continue
        px, py = transform.key_local_point(time_ticks, value)
        dx = float(px) - cx
        if mode == "1d_time":
            dist = abs(dx)
        else:
            dy = float(py) - cy
            dist = math.hypot(dx, dy)
        if dist >= radius:
            continue
        alpha = effective_strength * compute_grab_falloff(dist / radius, falloff)
        if alpha <= EPSILON:
            continue
        weights[int(index)] = float(alpha)
        highlights.append((float(px), float(py)))
    return weights, tuple(highlights)


def compute_grab_curve_targets(
    curve_keys,
    weights_by_index,
    delta_ticks,
    delta_value,
    frame_ticks=1,
):
    """Compute collision-free target (time_ticks, value) for grabbed keys.

    ``curve_keys`` is the frozen stroke-start list of
    ``(index, orig_time_ticks, orig_value, selected)`` ordered by time.
    Uses a direction-aware two-pass monotonic clamp on contiguous movable runs
    so keys never cross, collide, or scramble curve indices.
    """
    if not curve_keys or not weights_by_index:
        return {}

    count = len(curve_keys)
    orig_times = [int(entry[1]) for entry in curve_keys]
    indices = [int(entry[0]) for entry in curve_keys]
    movable = [
        float(weights_by_index.get(idx, 0.0)) > EPSILON for idx in indices
    ]

    new_values = {}
    for pos, entry in enumerate(curve_keys):
        idx = indices[pos]
        alpha = float(weights_by_index.get(idx, 0.0))
        if alpha > EPSILON:
            new_values[idx] = float(entry[2]) + (float(delta_value) * alpha)

    if abs(float(delta_ticks)) <= EPSILON:
        return {
            idx: (int(curve_keys[pos][1]), float(new_values[idx]))
            for pos, idx in enumerate(indices)
            if idx in new_values
        }

    min_sep = max(1, int(round(max(1, int(frame_ticks)) * 0.05)))
    gaps = [
        max(1, min(max(1, orig_times[k + 1] - orig_times[k]), min_sep))
        for k in range(count - 1)
    ]

    clamped_times = list(orig_times)
    for pos in range(count):
        if movable[pos]:
            alpha = float(weights_by_index.get(indices[pos], 0.0))
            clamped_times[pos] = orig_times[pos] + int(
                round(float(delta_ticks) * alpha)
            )

    pos = 0
    while pos < count:
        if not movable[pos]:
            pos += 1
            continue
        left = pos
        while pos + 1 < count and movable[pos + 1]:
            pos += 1
        right = pos

        left_bound = orig_times[left - 1] if left > 0 else None
        right_bound = orig_times[right + 1] if right < count - 1 else None

        def _forward_pass():
            if left_bound is not None:
                clamped_times[left] = max(
                    clamped_times[left],
                    left_bound + gaps[left - 1],
                )
            for k in range(left + 1, right + 1):
                clamped_times[k] = max(
                    clamped_times[k],
                    clamped_times[k - 1] + gaps[k - 1],
                )

        def _backward_pass():
            if right_bound is not None:
                clamped_times[right] = min(
                    clamped_times[right],
                    right_bound - gaps[right],
                )
            for k in range(right - 1, left - 1, -1):
                clamped_times[k] = min(
                    clamped_times[k],
                    clamped_times[k + 1] - gaps[k],
                )

        if float(delta_ticks) >= 0.0:
            _forward_pass()
            _backward_pass()
        else:
            _backward_pass()
            _forward_pass()

        pos = right + 1

    return {
        indices[k]: (int(clamped_times[k]), float(new_values[indices[k]]))
        for k in range(count)
        if indices[k] in new_values
    }


def _auto_tangent_mode():
    global _AUTO_TANGENT_MODE
    if _AUTO_TANGENT_MODE is None:
        try:
            from pyfbsdk import FBTangentMode

            _AUTO_TANGENT_MODE = FBTangentMode.kFBTangentModeAuto
        except Exception:
            return None
    return _AUTO_TANGENT_MODE


def _set_auto_tangent(curve, index):
    mode = _auto_tangent_mode()
    if mode is None:
        return
    try:
        curve.KeySetTangentBreak(index, False)
        curve.KeySetTangentMode(index, mode)
    except Exception:
        pass


def _restore_curve_selection(curve, entries):
    for entry in entries:
        index = int(entry[0])
        selected = bool(entry[3])
        try:
            if bool(curve.Keys[index].Selected) == selected:
                continue
        except Exception:
            pass
        try:
            curve.Keys[index].Selected = selected
            continue
        except Exception:
            pass
        try:
            curve.KeySetSelected(index, selected)
        except Exception:
            pass


def apply_curve_grab_targets(curve, current_entries, targets, auto_tangents=False):
    """Apply target (time_ticks, value) changes to ``curve`` safely.

    ``current_entries`` is a list of mutable ``[index, cur_time, cur_value, orig_selected]``
    rows aligned by ``index``. Uses directional ordering on ``KeySetTime`` so indices
    never shift or collide during batch retiming.
    """
    if not targets:
        return False

    by_index = {int(entry[0]): entry for entry in current_entries}
    value_updates = []
    right_movers = []
    left_movers = []
    tangent_indices = []

    for index, (new_time, new_value) in targets.items():
        entry = by_index.get(int(index))
        if entry is None:
            continue
        cur_time = int(entry[1])
        cur_value = float(entry[2])
        target_time = int(new_time)
        target_value = float(new_value)

        val_changed = abs(target_value - cur_value) > EPSILON
        time_changed = target_time != cur_time
        if val_changed:
            value_updates.append((int(index), target_value, entry))
        if time_changed:
            if target_time > cur_time:
                right_movers.append((int(index), target_time, entry))
            else:
                left_movers.append((int(index), target_time, entry))
        if val_changed or time_changed:
            tangent_indices.append(int(index))

    if not value_updates and not right_movers and not left_movers:
        return False

    right_movers.sort(key=lambda item: item[0], reverse=True)
    left_movers.sort(key=lambda item: item[0])
    any_time_changed = bool(right_movers or left_movers)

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

        for index, target_value, entry in value_updates:
            try:
                curve.KeySetValue(index, target_value)
            except Exception:
                curve.Keys[index].Value = target_value
            entry[2] = float(target_value)

        for index, target_time, entry in right_movers + left_movers:
            fb_time = _make_fb_time(target_time)
            try:
                curve.KeySetTime(index, fb_time)
            except Exception:
                curve.Keys[index].Time = fb_time
            entry[1] = int(target_time)

        if auto_tangents:
            for index in tangent_indices:
                _set_auto_tangent(curve, index)
    finally:
        if began:
            try:
                curve.EditEnd()
            except Exception:
                try:
                    curve.KeyModifyEnd()
                except Exception:
                    pass
        if any_time_changed:
            _restore_curve_selection(curve, current_entries)

    return True


class FCurveGrabBrushController(object):
    """Multi-stroke Blender-style Grab Brush operating over the FCurve editor."""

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
            "operation": "grab_brush",
            "domain": "fcurve",
            "ui_context": "fcurve",
            "surface": surface,
        }
        self.active = False
        self.dragging = False
        self.pending_right_exit = False
        self._suppress_next_right_release = False
        self.radius_px = 60
        self.strength = 1.0
        self.falloff = "smooth"
        self.lock_selected = True
        self.mode = "2d"
        self.auto_tangents = False
        self.camera_sync = "auto"
        self.axis_lock = None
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
        self._stroke_capture = {}
        self._stroke_dirty_eval = False
        self._last_eval_time = 0.0
        self._drag_origin_local = None
        self._last_drag_cursor = None
        self._accum_dx = 0.0
        self._accum_dy = 0.0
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
        if self.manager is not None and hasattr(self.manager, "fcurves_settings"):
            settings = dict(self.manager.fcurves_settings() or {})
        else:
            settings = dict(getattr(self.context, "fcurves_settings", {}) or {})
        self.radius_px = int(
            _clamp(
                settings.get("grab_brush_radius_px", 60),
                MIN_RADIUS_PX,
                MAX_RADIUS_PX,
            )
        )
        self.strength = float(
            _clamp(settings.get("grab_brush_strength", 1.0), 0.05, 1.0)
        )
        falloff = str(
            settings.get("grab_brush_falloff", "smooth") or "smooth"
        ).lower()
        self.falloff = falloff if falloff in SUPPORTED_FALLOFFS else "smooth"
        self.lock_selected = bool(settings.get("grab_brush_lock_selected", True))
        mode = str(settings.get("grab_brush_mode", "2d") or "2d").lower()
        self.mode = mode if mode in ("2d", "1d_time") else "2d"
        self.auto_tangents = bool(settings.get("grab_brush_auto_tangents", False))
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
                "grab_brush_radius_px": int(self.radius_px),
                "grab_brush_falloff": str(self.falloff),
                "grab_brush_lock_selected": bool(self.lock_selected),
                "grab_brush_mode": str(self.mode),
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
        self._persist_fcurves_settings({"brush_last_mode": "grab"})
        self._refresh_curve_cache()
        self._update_overlay(repaint_immediately=True)
        if self._control_bar is not None:
            self._control_bar.position_in_rect(self._overlay_rect)
            if self._app_active:
                self._control_bar.show()
        return True

    def stop(self):
        global _ACTIVE_GRAB_BRUSH
        if not self.active:
            self._destroy_control_bar()
            if _ACTIVE_GRAB_BRUSH is self:
                _ACTIVE_GRAB_BRUSH = None
            return
        self.active = False
        self.pending_right_exit = False
        self._suppress_next_right_release = False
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
        if _ACTIVE_GRAB_BRUSH is self:
            _ACTIVE_GRAB_BRUSH = None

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
                "switch_mode": self._switch_to_smooth_brush,
                "radius_down": self._toolbar_radius_down,
                "cycle_radius": self._toolbar_cycle_radius,
                "radius_up": self._toolbar_radius_up,
                "cycle_falloff": self._toolbar_cycle_falloff,
                "cycle_axis": self._toolbar_cycle_axis,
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
            tool_mode="grab",
            radius_px=self.radius_px,
            falloff=self.falloff,
            axis_lock=self.axis_lock,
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
        if not self.active or self._capturing_snapshot or self.dragging:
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
        if not self.active or self.dragging:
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
        if not self.dragging and event_type in (
            "mouse_press",
            "mouse_move",
            "mouse_release",
            "context_menu",
        ):
            if self._cursor_over_control_bar(cursor):
                return True
        prev_digest = getattr(self.transform, "snapshot_digest", None)
        if not self.dragging and event_type in ("key_press", "key_release"):
            key = str(payload.get("key") or "").upper()
            if (
                key in (" ", "SPACE")
                and not payload.get("control")
                and not payload.get("alt")
                and not payload.get("meta")
            ):
                return True
            if (
                key == "A"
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
            if not self.dragging and (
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
            if not self.dragging and event_type == "mouse_press" and button == "left":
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
        if self.transform is None or self._overlay_rect is None:
            return False
        local_cursor = _local_cursor_in_rect(
            self._cursor_global,
            self._overlay_rect,
        )
        captured = {}
        for record, entries in self._snapshot_cache.items():
            weights, _highlights = capture_grab_weights(
                entries,
                self.transform,
                local_cursor,
                self.radius_px,
                self.strength,
                falloff=self.falloff,
                lock_selected=self.lock_selected,
                mode=self.mode,
                key_times=self._snapshot_times.get(record),
            )
            if not weights:
                continue
            orig_entries = tuple(
                (int(e[0]), int(e[1]), float(e[2]), bool(e[3]))
                for e in entries
            )
            captured[record] = {
                "orig_entries": orig_entries,
                "weights": weights,
            }

        self._stroke_capture = captured
        self._drag_origin_local = (float(local_cursor[0]), float(local_cursor[1]))
        self._last_drag_cursor = (
            float(self._cursor_global[0]),
            float(self._cursor_global[1]),
        )
        self._accum_dx = 0.0
        self._accum_dy = 0.0
        if captured:
            self._stroke_undo = self.context.undo.begin("FCurve Grab Brush")
            for record in captured:
                if record.property is not None:
                    self._stroke_undo.add_property(record.property)
        else:
            self._stroke_undo = None
        self.dragging = True
        return True

    def _effective_pixel_delta(self):
        dx = float(self._accum_dx)
        dy = float(self._accum_dy)
        if self.axis_lock == "x":
            return dx, 0.0
        if self.axis_lock == "y":
            return 0.0, dy
        return dx, dy

    def _apply_drag_update(self):
        if not self.dragging or self.transform is None or not self._stroke_capture:
            return False
        dx, dy = self._effective_pixel_delta()
        delta_ticks = dx * float(self.transform.ticks_per_pixel)
        delta_value = -dy * float(self.transform.value_per_pixel)
        frame_ticks = int(getattr(self.transform, "frame_ticks", 1) or 1)

        any_changed = False
        for record, state in self._stroke_capture.items():
            live_entries = self._snapshot_cache.get(record)
            if not live_entries:
                continue
            targets = compute_grab_curve_targets(
                state["orig_entries"],
                state["weights"],
                delta_ticks,
                delta_value,
                frame_ticks=frame_ticks,
            )
            if apply_curve_grab_targets(
                record.curve,
                live_entries,
                targets,
                auto_tangents=self.auto_tangents,
            ):
                any_changed = True
        if any_changed:
            now = time.perf_counter()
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
        return any_changed

    def _cancel_stroke(self):
        if not self.dragging:
            return
        any_changed = False
        for record, state in self._stroke_capture.items():
            live_entries = self._snapshot_cache.get(record)
            if not live_entries:
                continue
            restore_targets = {
                int(entry[0]): (int(entry[1]), float(entry[2]))
                for entry in state["orig_entries"]
                if int(entry[0]) in state["weights"]
            }
            if apply_curve_grab_targets(
                record.curve,
                live_entries,
                restore_targets,
                auto_tangents=False,
            ):
                any_changed = True
        if any_changed or self._stroke_dirty_eval:
            self._stroke_dirty_eval = False
            self.context.evaluation.request_fcurve()
        self._end_stroke(commit=False)
        self._refresh_curve_cache()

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
        self._stroke_capture = {}
        self.dragging = False
        self.axis_lock = None
        self._drag_origin_local = None
        self._last_drag_cursor = None
        self._accum_dx = 0.0
        self._accum_dy = 0.0
        self._last_eval_time = 0.0

    def _collect_highlights(self, local_cursor):
        if self.transform is None or self._sync.suppress_highlights:
            return ()
        if self.dragging:
            points = []
            for record, state in self._stroke_capture.items():
                live_entries = self._snapshot_cache.get(record) or ()
                by_idx = {int(entry[0]): entry for entry in live_entries}
                for idx in state["weights"]:
                    entry = by_idx.get(int(idx))
                    if entry is None:
                        continue
                    px, py = self.transform.key_local_point(entry[1], entry[2])
                    points.append((float(px), float(py)))
            return tuple(points)

        highlights = []
        for record, entries in self._snapshot_cache.items():
            _weights, curve_highlights = capture_grab_weights(
                entries,
                self.transform,
                local_cursor,
                self.radius_px,
                self.strength,
                falloff=self.falloff,
                lock_selected=self.lock_selected,
                mode=self.mode,
                key_times=self._snapshot_times.get(record),
            )
            if curve_highlights:
                highlights.extend(curve_highlights)
        return tuple(highlights)

    def _update_overlay(self, repaint_immediately=False, sync_bar=True):
        if self._overlay is None or self._overlay_rect is None:
            return
        local_x, local_y = _local_cursor_in_rect(
            self._cursor_global,
            self._overlay_rect,
        )
        color = DRAG_COLOR if self.dragging else HOVER_COLOR
        highlights = self._collect_highlights((local_x, local_y))

        axis_label = "Free"
        if self.axis_lock == "x":
            axis_label = "Time (X)"
        elif self.axis_lock == "y":
            axis_label = "Value (Y)"
        prec_tag = " [0.25x]" if self._shift_down else ""
        sync_tag = ""
        if self._sync.syncing:
            sync_tag = " | [Syncing...]"
        elif self.transform is not None and not transform_is_synced(self.transform):
            sync_tag = " | [Desync - C: Snap]"

        status = {
            "text": (
                "Grab Brush | R: %dpx | Str: %d%%%s | %s | Axis: %s | Lock: %s | %s%s"
                "  ([/]: Size | X/Y: Axis | F: Falloff | M: 1D/2D | L: Lock | C: Sync | Tab/S: Smooth | Esc/RMB: Exit)"
                % (
                    int(self.radius_px),
                    int(round(self.strength * 100.0)),
                    prec_tag,
                    FALLOFF_LABELS.get(self.falloff, self.falloff.title()),
                    axis_label,
                    "ON" if self.lock_selected else "OFF",
                    "1D" if self.mode == "1d_time" else "2D",
                    sync_tag,
                )
            ),
            "highlight_points": highlights,
        }

        over_bar = (
            not self.dragging
            and self._cursor_over_control_bar(self._cursor_global)
        )
        if over_bar:
            status["highlight_points"] = ()

        if self.dragging and self._drag_origin_local is not None:
            ox, oy = self._drag_origin_local
            eff_dx, eff_dy = self._effective_pixel_delta()
            cx = ox + eff_dx
            cy = oy + eff_dy
            if self.mode == "1d_time" and self.transform is not None:
                plot_left, plot_top, plot_right, plot_bottom = self.transform.plot_rect
                status["brush_anchor_band"] = (
                    float(ox) - float(self.radius_px),
                    float(plot_top),
                    float(ox) + float(self.radius_px),
                    float(plot_bottom),
                    ANCHOR_COLOR,
                )
                status["brush_band"] = (
                    float(cx) - float(self.radius_px),
                    float(plot_top),
                    float(cx) + float(self.radius_px),
                    float(plot_bottom),
                    color,
                )
                status["radial_line"] = ((float(ox), float(oy)), (float(cx), float(cy)))
            else:
                status["brush_anchor_circle"] = (
                    float(ox),
                    float(oy),
                    float(self.radius_px),
                    ANCHOR_COLOR,
                )
                status["brush_circle"] = (
                    float(cx),
                    float(cy),
                    float(self.radius_px),
                    color,
                )
                status["radial_line"] = ((float(ox), float(oy)), (float(cx), float(cy)))

            if self.transform is not None and self.axis_lock in ("x", "y"):
                plot_left, plot_top, plot_right, plot_bottom = self.transform.plot_rect
                status["axis"] = self.axis_lock
                if self.axis_lock == "x":
                    status["axis_line"] = (
                        (float(plot_left), float(oy)),
                        (float(plot_right), float(oy)),
                    )
                else:
                    status["axis_line"] = (
                        (float(ox), float(plot_top)),
                        (float(ox), float(plot_bottom)),
                    )
        elif not over_bar:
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

    def _cycle_falloff(self):
        try:
            idx = SUPPORTED_FALLOFFS.index(self.falloff)
        except ValueError:
            idx = -1
        self.falloff = SUPPORTED_FALLOFFS[(idx + 1) % len(SUPPORTED_FALLOFFS)]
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

    def _toolbar_cycle_falloff(self):
        self._cycle_falloff()
        self._update_overlay()

    def _toolbar_cycle_axis(self):
        order = (None, "x", "y")
        idx = order.index(self.axis_lock) if self.axis_lock in order else 0
        self.axis_lock = order[(idx + 1) % len(order)]
        if self.dragging:
            self._apply_drag_update()
        self._update_overlay()

    def _toolbar_toggle_shape(self):
        self.mode = "1d_time" if self.mode == "2d" else "2d"
        self._save_settings()
        self._update_overlay()

    def _toolbar_toggle_lock(self):
        self.lock_selected = not self.lock_selected
        self._save_settings()
        self._update_overlay()

    def _switch_to_smooth_brush(self):
        from .brush import toggle_brush

        surface = self.surface
        transform = self.transform
        cursor = self._cursor_global
        context = self.context
        manager = self.manager
        self.stop()
        return toggle_brush(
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
            if key in ("ESCAPE", "ESC"):
                if self.dragging:
                    self._cancel_stroke()
                    self._update_overlay()
                else:
                    self.stop()
                return True
            if key in ("ENTER", "RETURN"):
                self.stop()
                return True
            if key in ("TAB", "S"):
                self._switch_to_smooth_brush()
                return True
            if key in ("[", "91"):
                self._adjust_radius(-RADIUS_STEP_PX)
            elif key in ("]", "93"):
                self._adjust_radius(RADIUS_STEP_PX)
            elif key == "X":
                self.axis_lock = None if self.axis_lock == "x" else "x"
                if self.dragging:
                    self._apply_drag_update()
            elif key == "Y":
                self.axis_lock = None if self.axis_lock == "y" else "y"
                if self.dragging:
                    self._apply_drag_update()
            elif key == "F":
                self._cycle_falloff()
            elif key == "M":
                self.mode = "1d_time" if self.mode == "2d" else "2d"
                self._save_settings()
            elif key == "L":
                self.lock_selected = not self.lock_selected
                self._save_settings()
            elif key == "C":
                if not self.dragging:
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
                self._update_overlay()
                return True
            if button == "right":
                if self.dragging:
                    self._cancel_stroke()
                    self._suppress_next_right_release = True
                    self._update_overlay()
                else:
                    self.pending_right_exit = True
                return True

        if event_type == "mouse_release":
            button = payload.get("button")
            if button == "left" and self.dragging:
                self._end_stroke(commit=True)
                self._refresh_curve_cache()
                self._update_overlay()
                return True
            if button == "right":
                if self._suppress_next_right_release:
                    self._suppress_next_right_release = False
                    self.context.input.arm_terminal_guard("right")
                    return True
                if self.pending_right_exit:
                    self.pending_right_exit = False
                    self.context.input.arm_terminal_guard("right")
                    self.stop()
                    return True

        if event_type == "mouse_move":
            refreshed = False
            if self.dragging and self._last_drag_cursor is not None:
                scale = 0.25 if self._shift_down else 1.0
                self._accum_dx += (
                    float(self._cursor_global[0]) - float(self._last_drag_cursor[0])
                ) * scale
                self._accum_dy += (
                    float(self._cursor_global[1]) - float(self._last_drag_cursor[1])
                ) * scale
                self._last_drag_cursor = (
                    float(self._cursor_global[0]),
                    float(self._cursor_global[1]),
                )
                self._apply_drag_update()
            elif self._transform_dirty and not self._sync.syncing:
                self._ensure_transform(force=True)
                self._refresh_curve_cache()
                refreshed = True
            self._update_overlay(sync_bar=refreshed)
            return True

        if event_type == "key_release":
            self._update_overlay()
        return True


def active_grab_brush():
    return _ACTIVE_GRAB_BRUSH


def toggle_grab_brush(
    context,
    surface,
    manager=None,
    initial_transform=None,
    initial_cursor=None,
):
    global _ACTIVE_GRAB_BRUSH
    if _ACTIVE_GRAB_BRUSH is not None:
        previous = _ACTIVE_GRAB_BRUSH
        previous.stop()
        if previous.surface is surface:
            return None
    import sys

    for mod_name, stop_fn in (
        ("mobu_tools_manager.fcurves.brush", "stop_active_brush"),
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
    controller = FCurveGrabBrushController(
        context,
        surface,
        manager=manager,
        initial_transform=initial_transform,
        initial_cursor=initial_cursor,
    )
    if controller.start():
        _ACTIVE_GRAB_BRUSH = controller
        return controller
    return None


def stop_active_grab_brush():
    global _ACTIVE_GRAB_BRUSH
    if _ACTIVE_GRAB_BRUSH is not None:
        _ACTIVE_GRAB_BRUSH.stop()
        _ACTIVE_GRAB_BRUSH = None
