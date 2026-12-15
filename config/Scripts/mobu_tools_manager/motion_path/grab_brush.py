"""Interactive 3D Motion Path Grab Brush controller (Blender Sculpt Grab-style)."""

from __future__ import absolute_import

from ..interactions.floating_toolbar import qt_application_instance
from ..object_transforms.targets import GLOBAL_AXES, FrozenAxisGuide
from ._base import MotionPathBrushBase
from .math_ops import (
    FALLOFF_LABELS,
    SUPPORTED_FALLOFFS,
    capture_3d_grab_weights,
    clamp,
    compute_3d_grab_world_delta,
    compute_3d_grab_world_targets,
)
from .toolbar import MotionPathBrushControlBar, sweep_stale_motion_path_toolbars
from .trajectory import GRAB_PALETTE, local_cursor_in_rect


MIN_RADIUS_PX = 10
MAX_RADIUS_PX = 400
RADIUS_STEP_PX = 5
RADIUS_PRESETS_PX = (30, 55, 90, 140)

HOVER_COLOR = (255, 175, 75, 230)
DRAG_COLOR = (255, 130, 55, 245)
ANCHOR_COLOR = (255, 195, 115, 125)

_ACTIVE_MOTION_PATH_GRAB_BRUSH = None


class MotionPathGrabBrushController(MotionPathBrushBase):
    """Multi-stroke Blender-style 3D Grab Brush over projected Motion Paths."""

    operation_name = "motion_path_grab_brush"
    undo_label = "3D Motion Path Grab Brush"
    palette = GRAB_PALETTE
    pin_endpoints = False

    def __init__(self, *args, **kwargs):
        super(MotionPathGrabBrushController, self).__init__(*args, **kwargs)
        self.dragging = False
        self.falloff = "smooth"
        self._stroke_weights = {}
        self._anchor_centroid_world = None
        self._drag_origin_local = None
        self._drag_start_cursor = None
        self._last_drag_cursor = None
        self._accum_dx = 0.0
        self._accum_dy = 0.0
        self._axis_guide = FrozenAxisGuide()

    def _is_stroking(self):
        return bool(self.dragging)

    def _load_settings(self):
        settings = self._settings_dict()
        self.radius_px = int(
            clamp(settings.get("grab_radius_px", 70), MIN_RADIUS_PX, MAX_RADIUS_PX)
        )
        self.strength = float(
            clamp(settings.get("grab_strength", 1.0), 0.05, 1.0)
        )
        falloff = str(settings.get("grab_falloff", "smooth") or "smooth").lower()
        self.falloff = falloff if falloff in SUPPORTED_FALLOFFS else "smooth"
        self.lock_selected = bool(settings.get("grab_lock_selected", False))
        self.auto_tangents = bool(settings.get("grab_auto_tangents", False))
        self.window_enabled = bool(settings.get("window_enabled", False))
        self.window_frames = int(clamp(settings.get("window_frames", 30), 3, 240))

    def _save_settings(self):
        self._persist_settings(
            {
                "grab_radius_px": int(self.radius_px),
                "grab_falloff": str(self.falloff),
                "grab_lock_selected": bool(self.lock_selected),
                "grab_auto_tangents": bool(self.auto_tangents),
                "window_enabled": bool(self.window_enabled),
                "window_frames": int(self.window_frames),
            }
        )

    def start(self):
        started = super(MotionPathGrabBrushController, self).start()
        if started:
            self._persist_settings({"brush_last_mode": "grab"})
        return started

    def _create_control_bar(self):
        if qt_application_instance() is None:
            return None
        sweep_stale_motion_path_toolbars()
        bar = MotionPathBrushControlBar(
            callbacks={
                "switch_mode": self._switch_to_smooth_brush,
                "radius_down": self._toolbar_radius_down,
                "cycle_radius": self._toolbar_cycle_radius,
                "radius_up": self._toolbar_radius_up,
                "cycle_falloff": self._toolbar_cycle_falloff,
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
            mode="grab",
            target_labels=self._target_labels(),
            radius_px=self.radius_px,
            falloff=self.falloff,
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
        global _ACTIVE_MOTION_PATH_GRAB_BRUSH
        self._axis_guide.clear()
        super(MotionPathGrabBrushController, self).stop()
        if _ACTIVE_MOTION_PATH_GRAB_BRUSH is self:
            _ACTIVE_MOTION_PATH_GRAB_BRUSH = None

    def _begin_stroke(self):
        self._end_stroke(commit=True)
        self._sync_camera_and_projection()
        if self._overlay_rect is None:
            return False

        local_cursor = local_cursor_in_rect(
            self._cursor_global,
            self._overlay_rect,
        )
        time_bounds = self._active_time_bounds()

        weights_by_target = {}
        centroid_accum = [0.0, 0.0, 0.0]
        total_weight = 0.0
        for target in self.targets:
            screen_pts = self._screen_points.get(target)
            if not screen_pts:
                continue
            weights, _hl, _centroid = capture_3d_grab_weights(
                target.world_positions,
                screen_pts,
                target.grid_times,
                target.selected_mask if self.lock_selected else None,
                local_cursor,
                self.radius_px,
                self.strength,
                falloff=self.falloff,
                time_bounds=time_bounds,
                loop_period=target.loop_period,
                pin_endpoints=self._effective_pin_endpoints(target),
                sync_loop_endpoints=bool(target.has_loop),
            )
            if not weights:
                continue
            weights_by_target[target] = weights
            for pos, w in weights.items():
                pt = target.world_positions[pos]
                centroid_accum[0] += float(pt[0]) * float(w)
                centroid_accum[1] += float(pt[1]) * float(w)
                centroid_accum[2] += float(pt[2]) * float(w)
                total_weight += float(w)

        if not weights_by_target or total_weight <= 1e-6:
            return False

        self._anchor_centroid_world = [
            centroid_accum[0] / total_weight,
            centroid_accum[1] / total_weight,
            centroid_accum[2] / total_weight,
        ]
        self._stroke_weights = weights_by_target
        self._drag_origin_local = (float(local_cursor[0]), float(local_cursor[1]))
        self._drag_start_cursor = (
            float(self._cursor_global[0]),
            float(self._cursor_global[1]),
        )
        self._last_drag_cursor = self._drag_start_cursor
        self._accum_dx = 0.0
        self._accum_dy = 0.0
        self._axis_guide.clear()

        self._stroke_undo = self.context.undo.begin(self.undo_label)
        self._stroke_snapshots = {}
        for target in self.targets:
            if target in weights_by_target and target.property is not None:
                self._stroke_undo.add_property(target.property)
            self._stroke_snapshots[target] = target.capture_stroke_snapshot()
        self._reproject_all_targets()
        self._last_eval_time = 0.0
        self._stroke_dirty_eval = False
        self.dragging = True
        return True

    def _apply_drag_update(self):
        if (
            not self.dragging
            or not self._stroke_weights
            or self._overlay_rect is None
            or self._drag_start_cursor is None
            or self._anchor_centroid_world is None
        ):
            return False

        effective_cursor = (
            float(self._drag_start_cursor[0]) + float(self._accum_dx),
            float(self._drag_start_cursor[1]) + float(self._accum_dy),
        )
        world_delta = compute_3d_grab_world_delta(
            self.camera,
            self._overlay_rect,
            self.inv_view_proj,
            self.view_depth,
            self._anchor_centroid_world,
            self._drag_start_cursor,
            effective_cursor,
            active_axes=self.axis_constraint.active_axes,
        )

        any_changed = False
        touches_playhead = False
        cur_ticks = self._last_local_time
        for target, weights in self._stroke_weights.items():
            snap = self._stroke_snapshots.get(target)
            if snap is None:
                continue
            world_targets = compute_3d_grab_world_targets(
                snap["world_positions"],
                weights,
                world_delta,
            )
            if target.apply_world_updates(
                world_targets,
                auto_tangents=self.auto_tangents,
                locked_mask=(target.selected_mask if self.lock_selected else None),
            ):
                grid_2d, disp_2d = target.update_projected_slices(
                    self.view_proj,
                    self._overlay_rect,
                    self._screen_points.get(target),
                    self._display_screen_points.get(target),
                )
                self._screen_points[target] = grid_2d
                self._display_screen_points[target] = disp_2d
                if target.dirty_span_contains_time(cur_ticks):
                    touches_playhead = True
                any_changed = True
        if any_changed:
            self._invalidate_motion_paths_cache()
            self._request_throttled_eval(touches_playhead=touches_playhead)
        return any_changed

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
        self._stroke_weights = {}
        self._stroke_snapshots = {}
        self._ghost_screen_points = {}
        self._invalidate_motion_paths_cache()
        self._anchor_centroid_world = None
        self._drag_origin_local = None
        self._drag_start_cursor = None
        self._last_drag_cursor = None
        self._accum_dx = 0.0
        self._accum_dy = 0.0
        self._axis_guide.clear()
        self.dragging = False
        self._resume_playback_refresh_if_playing()

    def _collect_highlights(self, local_cursor):
        if self.dragging:
            points = []
            for target, weights in self._stroke_weights.items():
                screen_pts = self._screen_points.get(target) or ()
                for pos in weights:
                    if 0 <= pos < len(screen_pts) and screen_pts[pos] is not None:
                        points.append(screen_pts[pos])
            return tuple(points)

        if local_cursor is None:
            return ()
        time_bounds = self._active_time_bounds()
        highlights = []
        for target in self.targets:
            screen_pts = self._screen_points.get(target)
            if not screen_pts:
                continue
            _w, target_hl, _c = capture_3d_grab_weights(
                target.world_positions,
                screen_pts,
                target.grid_times,
                target.selected_mask if self.lock_selected else None,
                local_cursor,
                self.radius_px,
                self.strength,
                falloff=self.falloff,
                time_bounds=time_bounds,
                loop_period=target.loop_period,
                pin_endpoints=self._effective_pin_endpoints(target),
                sync_loop_endpoints=bool(target.has_loop),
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
        color = DRAG_COLOR if self.dragging else HOVER_COLOR
        highlights = self._collect_highlights((local_x, local_y))
        win_label = (
            "+/-%df" % int(self.window_frames) if self.window_enabled else "FULL"
        )
        falloff_label = FALLOFF_LABELS.get(self.falloff, self.falloff.title())
        precision_tag = " [0.25x]" if self._shift_down else ""

        over_bar = (
            not self.dragging
            and self._cursor_over_control_bar(self._cursor_global)
        )
        status = {
            "motion_paths": self._build_overlay_motion_paths(),
            "highlight_points": () if over_bar else highlights,
            "text": (
                "3D Grab Brush%s | R: %dpx | Falloff: %s | %s | Win: %s | Lock: %s | AutoTan: %s%s"
                "  ([/]: Size | F: Falloff | X/Y/Z: Axis | W: Win | ,/.: +/-f | L: Lock | T: Tan%s | Tab/S: Smooth | Esc/RMB: Exit)"
                % (
                    precision_tag,
                    int(self.radius_px),
                    falloff_label,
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
        if self.dragging and self._drag_origin_local is not None:
            status["brush_anchor_circle"] = (
                float(self._drag_origin_local[0]),
                float(self._drag_origin_local[1]),
                float(self.radius_px),
                ANCHOR_COLOR,
            )
            single_axis = self.axis_constraint.single_axis
            if single_axis is not None and self._anchor_centroid_world is not None:
                line = self._axis_guide.overlay_line(
                    self.camera,
                    self._overlay_rect,
                    single_axis,
                    "global",
                    self._anchor_centroid_world,
                    GLOBAL_AXES[single_axis],
                )
                if line is not None:
                    status["axis"] = single_axis
                    status["axis_line"] = line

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
        self.radius_px = int(clamp(nxt, MIN_RADIUS_PX, MAX_RADIUS_PX))
        self._save_settings()
        self._update_overlay()

    def _toolbar_cycle_falloff(self):
        self._cycle_falloff()
        self._update_overlay()

    def _switch_to_smooth_brush(self):
        from .smooth_brush import toggle_motion_path_smooth_brush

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
        return toggle_motion_path_smooth_brush(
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
                if self.dragging:
                    self._end_stroke(commit=False)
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
            elif key == "F":
                self._cycle_falloff()
            else:
                outcome = self._handle_common_hotkey(key, shift_down=self._shift_down)
                if outcome == "axis_changed" and self.dragging:
                    self._axis_guide.clear()
                    self._apply_drag_update()
            self._update_overlay()
            return True

        if event_type == "mouse_press":
            button = payload.get("button")
            if button == "left":
                self._begin_stroke()
                self._update_overlay()
                return True
            if button == "right":
                if self.dragging:
                    self._end_stroke(commit=False)
                    self._suppress_next_right_release = True
                    self._update_overlay()
                else:
                    self.pending_right_exit = True
                return True

        if event_type == "mouse_release":
            button = payload.get("button")
            if button == "left" and self.dragging:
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
            else:
                self._sync_camera_and_projection()
            self._update_overlay(sync_bar=False)
            return True

        if event_type == "key_release":
            self._update_overlay()
        return True


def active_motion_path_grab_brush():
    return _ACTIVE_MOTION_PATH_GRAB_BRUSH


def toggle_motion_path_grab_brush(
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
    global _ACTIVE_MOTION_PATH_GRAB_BRUSH
    if _ACTIVE_MOTION_PATH_GRAB_BRUSH is not None:
        previous = _ACTIVE_MOTION_PATH_GRAB_BRUSH
        previous.stop()
        if initial_targets is None:
            return None
    try:
        from .smooth_brush import stop_active_motion_path_smooth_brush

        stop_active_motion_path_smooth_brush()
    except Exception:
        pass
    controller = MotionPathGrabBrushController(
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
        _ACTIVE_MOTION_PATH_GRAB_BRUSH = controller
        return controller
    return None


def stop_active_motion_path_grab_brush():
    global _ACTIVE_MOTION_PATH_GRAB_BRUSH
    if _ACTIVE_MOTION_PATH_GRAB_BRUSH is not None:
        _ACTIVE_MOTION_PATH_GRAB_BRUSH.stop()
        _ACTIVE_MOTION_PATH_GRAB_BRUSH = None
