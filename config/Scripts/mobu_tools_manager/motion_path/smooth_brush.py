"""Interactive 3D Motion Path Smooth Brush controller."""

from __future__ import absolute_import

import math
import time

from ..interactions.floating_toolbar import qt_application_instance
from ._base import MotionPathBrushBase
from .math_ops import clamp, compute_3d_smooth_step_updates
from .toolbar import MotionPathBrushControlBar, sweep_stale_motion_path_toolbars
from .trajectory import SMOOTH_PALETTE, local_cursor_in_rect


MIN_RADIUS_PX = 10
MAX_RADIUS_PX = 300
RADIUS_STEP_PX = 5
RADIUS_PRESETS_PX = (30, 55, 90, 140)
STRENGTH_STEP = 0.05
STRENGTH_PRESETS = (0.15, 0.35, 0.60, 0.85)
MIN_STEP_DISTANCE_PX = 2.0
MIN_STEP_INTERVAL_S = 0.025

HOVER_COLOR = (95, 200, 255, 225)
PAINT_COLOR = (90, 235, 145, 240)

_ACTIVE_MOTION_PATH_SMOOTH_BRUSH = None


class MotionPathSmoothBrushController(MotionPathBrushBase):
    """Multi-stroke 3D Laplacian smooth brush over projected Motion Paths."""

    operation_name = "motion_path_smooth_brush"
    undo_label = "3D Motion Path Smooth Brush"
    palette = SMOOTH_PALETTE
    pin_endpoints = True

    def __init__(self, *args, **kwargs):
        super(MotionPathSmoothBrushController, self).__init__(*args, **kwargs)
        self.painting = False
        self._last_paint_cursor = None
        self._last_paint_time = 0.0

    def _is_stroking(self):
        return bool(self.painting)

    def _load_settings(self):
        settings = self._settings_dict()
        self.radius_px = int(
            clamp(settings.get("smooth_radius_px", 55), MIN_RADIUS_PX, MAX_RADIUS_PX)
        )
        self.strength = float(
            clamp(settings.get("smooth_strength", 0.35), 0.05, 1.0)
        )
        self.lock_selected = bool(settings.get("smooth_lock_selected", False))
        self.auto_tangents = bool(settings.get("smooth_auto_tangents", True))
        self.window_enabled = bool(settings.get("window_enabled", False))
        self.window_frames = int(clamp(settings.get("window_frames", 30), 3, 240))

    def _save_settings(self):
        self._persist_settings(
            {
                "smooth_radius_px": int(self.radius_px),
                "smooth_strength": float(self.strength),
                "smooth_lock_selected": bool(self.lock_selected),
                "smooth_auto_tangents": bool(self.auto_tangents),
                "window_enabled": bool(self.window_enabled),
                "window_frames": int(self.window_frames),
            }
        )

    def start(self):
        started = super(MotionPathSmoothBrushController, self).start()
        if started:
            self._persist_settings({"brush_last_mode": "smooth"})
        return started

    def _create_control_bar(self):
        if qt_application_instance() is None:
            return None
        sweep_stale_motion_path_toolbars()
        bar = MotionPathBrushControlBar(
            callbacks={
                "switch_mode": self._switch_to_grab_brush,
                "radius_down": self._toolbar_radius_down,
                "cycle_radius": self._toolbar_cycle_radius,
                "radius_up": self._toolbar_radius_up,
                "strength_down": self._toolbar_strength_down,
                "cycle_strength": self._toolbar_cycle_strength,
                "strength_up": self._toolbar_strength_up,
                "cycle_axis": self._cycle_axis_preset,
                "cycle_window": self._cycle_window_preset,
                "toggle_lock": self._toggle_lock_selected,
                "toggle_tangents": self._toggle_auto_tangents,
                "toggle_loop_pin": self._toggle_loop_pin,
                "close": self.stop,
            },
            parent_window=self._control_bar_parent_window(),
        )
        self._control_bar = bar
        return bar

    def _sync_control_bar(self):
        bar = self._control_bar
        if bar is None:
            return
        bar.update_state(
            mode="smooth",
            target_labels=self._target_labels(),
            radius_px=self.radius_px,
            strength=self.strength,
            axis_label=self.axis_constraint.label,
            window_enabled=self.window_enabled,
            window_frames=self.window_frames,
            lock_selected=self.lock_selected,
            locked_count=self._locked_key_count(),
            auto_tangents=self.auto_tangents,
            has_loop=self._any_target_looped(),
            loop_pin_endpoints=self.loop_pin_endpoints,
            shift_down=self._shift_down,
        )
        if self._overlay_rect is not None:
            bar.position_in_rect(self._overlay_rect)

    def stop(self):
        global _ACTIVE_MOTION_PATH_SMOOTH_BRUSH
        super(MotionPathSmoothBrushController, self).stop()
        if _ACTIVE_MOTION_PATH_SMOOTH_BRUSH is self:
            _ACTIVE_MOTION_PATH_SMOOTH_BRUSH = None

    def _begin_stroke(self):
        self._end_stroke(commit=True)
        self._sync_camera_and_projection()
        self._stroke_undo = self.context.undo.begin(self.undo_label)
        self._stroke_snapshots = {}
        for target in self.targets:
            if target.property is not None:
                self._stroke_undo.add_property(target.property)
            self._stroke_snapshots[target] = target.capture_stroke_snapshot()
        self._reproject_all_targets()
        self.painting = True
        self._last_paint_cursor = None
        self._last_paint_time = 0.0
        self._last_eval_time = 0.0
        self._stroke_dirty_eval = False

    def _end_stroke(self, commit=True):
        if not commit and self._stroke_snapshots:
            for target, snap in self._stroke_snapshots.items():
                target.restore_stroke_snapshot(snap)
            self._reproject_all_targets()
            try:
                self.context.evaluation.request_fcurve()
                self.context.evaluation.request()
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
        if commit:
            self._request_throttled_eval(force=True)
        for target in self.targets:
            finish_fn = getattr(target, "finish_stroke", None)
            if callable(finish_fn):
                finish_fn()
        self._stroke_snapshots = {}
        self._ghost_screen_points = {}
        self._invalidate_motion_paths_cache()
        self.painting = False
        self._last_paint_cursor = None
        self._resume_playback_refresh_if_playing()

    def _apply_brush_at(self, global_cursor, force=False):
        if not self.painting:
            self._sync_camera_and_projection()
        if self._overlay_rect is None:
            return False
        now = time.perf_counter()
        if not force and self._last_paint_cursor is not None:
            dist = math.hypot(
                float(global_cursor[0]) - float(self._last_paint_cursor[0]),
                float(global_cursor[1]) - float(self._last_paint_cursor[1]),
            )
            if (
                dist < MIN_STEP_DISTANCE_PX
                and (now - self._last_paint_time) < MIN_STEP_INTERVAL_S
            ):
                return False
        self._last_paint_cursor = (
            float(global_cursor[0]),
            float(global_cursor[1]),
        )
        self._last_paint_time = now

        local_cursor = local_cursor_in_rect(global_cursor, self._overlay_rect)
        eff_strength = self.strength * 0.25 if self._shift_down else self.strength
        time_bounds = self._active_time_bounds()
        active_axes = self.axis_constraint.active_axes

        any_changed = False
        touches_playhead = False
        cur_ticks = self._last_local_time
        for target in self.targets:
            screen_pts = self._screen_points.get(target)
            if not screen_pts:
                continue
            updates, _highlights = compute_3d_smooth_step_updates(
                target.world_positions,
                screen_pts,
                target.grid_times,
                target.selected_mask if self.lock_selected else None,
                local_cursor,
                self.radius_px,
                eff_strength,
                active_axes=active_axes,
                time_bounds=time_bounds,
                loop_axes=target.loop_world_axes(),
                loop_offset_world=target.loop_offset_world(),
                pin_endpoints=self._effective_pin_endpoints(target),
            )
            if not updates:
                continue
            if target.apply_world_updates(
                updates,
                auto_tangents=self.auto_tangents,
                locked_mask=(target.selected_mask if self.lock_selected else None),
            ):
                grid_2d, disp_2d = target.update_projected_slices(
                    self.view_proj,
                    self._overlay_rect,
                    screen_pts,
                    self._display_screen_points.get(target),
                )
                self._screen_points[target] = grid_2d
                self._display_screen_points[target] = disp_2d
                if target.dirty_span_contains_time(cur_ticks):
                    touches_playhead = True
                any_changed = True
        if any_changed:
            self._invalidate_motion_paths_cache()
            self._request_throttled_eval(now=now, touches_playhead=touches_playhead)
        return any_changed

    def _collect_highlights(self, local_cursor):
        if local_cursor is None:
            return ()
        time_bounds = self._active_time_bounds()
        active_axes = self.axis_constraint.active_axes
        highlights = []
        for target in self.targets:
            screen_pts = self._screen_points.get(target)
            if not screen_pts:
                continue
            _updates, target_hl = compute_3d_smooth_step_updates(
                target.world_positions,
                screen_pts,
                target.grid_times,
                target.selected_mask if self.lock_selected else None,
                local_cursor,
                self.radius_px,
                0.0,
                active_axes=active_axes,
                time_bounds=time_bounds,
                loop_axes=target.loop_world_axes(),
                loop_offset_world=target.loop_offset_world(),
                pin_endpoints=self._effective_pin_endpoints(target),
            )
            if target_hl:
                highlights.extend(target_hl)
        return tuple(highlights)

    def _update_overlay(self, repaint_immediately=False, sync_bar=True):
        if self._overlay is None or self._overlay_rect is None:
            return
        local_x, local_y = local_cursor_in_rect(
            self._cursor_global,
            self._overlay_rect,
        )
        color = PAINT_COLOR if self.painting else HOVER_COLOR
        highlights = self._collect_highlights((local_x, local_y))
        win_label = (
            "+/-%df" % int(self.window_frames) if self.window_enabled else "FULL"
        )
        eff_pct = int(
            round(self.strength * (25.0 if self._shift_down else 100.0))
        )
        over_bar = (
            not self.painting
            and self._cursor_over_control_bar(self._cursor_global)
        )
        status = {
            "motion_paths": self._build_overlay_motion_paths(),
            "highlight_points": () if over_bar else highlights,
            "text": (
                "3D Smooth Brush | R: %dpx | Str: %d%% | %s | Win: %s | Lock: %s | AutoTan: %s%s"
                "  ([/]: Size | -/=: Str | X/Y/Z: Axis | W: Win | ,/.: +/-f | L: Lock | T: Tan%s | Tab/G: Grab | Esc/RMB: Exit)"
                % (
                    int(self.radius_px),
                    eff_pct,
                    self.axis_constraint.label,
                    win_label,
                    self._lock_status_label(),
                    "ON" if self.auto_tangents else "OFF",
                    self._loop_hud_segment(),
                    self._loop_hint_segment(),
                )
            ),
        }
        if not over_bar:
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
        new_radius = int(clamp(self.radius_px + delta_px, MIN_RADIUS_PX, MAX_RADIUS_PX))
        if new_radius != self.radius_px:
            self.radius_px = new_radius
            self._save_settings()

    def _adjust_strength(self, delta):
        new_strength = round(float(clamp(self.strength + delta, 0.05, 1.0)), 2)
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
        self.radius_px = int(clamp(nxt, MIN_RADIUS_PX, MAX_RADIUS_PX))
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
        self.strength = round(float(clamp(nxt, 0.05, 1.0)), 2)
        self._save_settings()
        self._update_overlay()

    def _switch_to_grab_brush(self):
        from .grab_brush import toggle_motion_path_grab_brush

        context = self.context
        surface = self.surface
        manager = self.manager
        targets = self.targets
        cursor = self._cursor_global
        axis = self.axis_constraint
        win_en = self.window_enabled
        win_fr = self.window_frames
        loop_pin = self.loop_pin_endpoints
        self.stop()
        return toggle_motion_path_grab_brush(
            context,
            surface=surface,
            manager=manager,
            initial_targets=targets,
            initial_cursor=cursor,
            initial_axis_constraint=axis,
            initial_window_enabled=win_en,
            initial_window_frames=win_fr,
            initial_loop_pin_endpoints=loop_pin,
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
                if self.painting:
                    self._end_stroke(commit=False)
                    self._update_overlay()
                else:
                    self.stop()
                return True
            if key in ("ENTER", "RETURN"):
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
            else:
                self._handle_common_hotkey(key, shift_down=self._shift_down)
            self._update_overlay()
            return True

        if event_type == "mouse_press":
            button = payload.get("button")
            if button == "left":
                self._begin_stroke()
                self._apply_brush_at(self._cursor_global, force=True)
                self._update_overlay()
                return True
            if button == "right":
                if self.painting:
                    self._end_stroke(commit=False)
                    self._suppress_next_right_release = True
                    self._update_overlay()
                else:
                    self.pending_right_exit = True
                return True

        if event_type == "mouse_release":
            button = payload.get("button")
            if button == "left" and self.painting:
                self._end_stroke(commit=True)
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
            if self.painting:
                self._apply_brush_at(self._cursor_global)
            else:
                self._sync_camera_and_projection()
            self._update_overlay(sync_bar=False)
            return True

        if event_type == "key_release":
            self._update_overlay()
        return True


def active_motion_path_smooth_brush():
    return _ACTIVE_MOTION_PATH_SMOOTH_BRUSH


def toggle_motion_path_smooth_brush(
    context,
    surface=None,
    manager=None,
    initial_targets=None,
    initial_cursor=None,
    initial_axis_constraint=None,
    initial_window_enabled=None,
    initial_window_frames=None,
    initial_loop_pin_endpoints=None,
):
    global _ACTIVE_MOTION_PATH_SMOOTH_BRUSH
    if _ACTIVE_MOTION_PATH_SMOOTH_BRUSH is not None:
        previous = _ACTIVE_MOTION_PATH_SMOOTH_BRUSH
        previous.stop()
        if initial_targets is None:
            return None
    try:
        from .grab_brush import stop_active_motion_path_grab_brush

        stop_active_motion_path_grab_brush()
    except Exception:
        pass
    controller = MotionPathSmoothBrushController(
        context,
        surface=surface,
        manager=manager,
        initial_targets=initial_targets,
        initial_cursor=initial_cursor,
        initial_axis_constraint=initial_axis_constraint,
        initial_window_enabled=initial_window_enabled,
        initial_window_frames=initial_window_frames,
        initial_loop_pin_endpoints=initial_loop_pin_endpoints,
    )
    if controller.start():
        _ACTIVE_MOTION_PATH_SMOOTH_BRUSH = controller
        return controller
    return None


def stop_active_motion_path_smooth_brush():
    global _ACTIVE_MOTION_PATH_SMOOTH_BRUSH
    if _ACTIVE_MOTION_PATH_SMOOTH_BRUSH is not None:
        _ACTIVE_MOTION_PATH_SMOOTH_BRUSH.stop()
        _ACTIVE_MOTION_PATH_SMOOTH_BRUSH = None
