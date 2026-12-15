"""Shared lifecycle, camera projection sync, pass-through, and UI overlay logic."""

from __future__ import absolute_import

from ..fcurves.feather import frame_ticks_for_context
from ..interactions.floating_toolbar import (
    is_application_active,
    parent_window_for_surface,
    qt_application_instance,
)
from .math_ops import (
    ALL_AXES,
    MotionPathAxisConstraint,
    clamp,
    time_window_bounds,
)
from .trajectory import (
    SMOOTH_PALETTE,
    build_motion_path_overlay_payload,
    capture_camera_state,
    capture_motion_path_targets,
    current_local_time_ticks,
    local_cursor_in_rect,
    reacquire_viewer_surface,
    resolve_viewer_surface_and_rect,
    valid_widget,
)


MIN_WINDOW_FRAMES = 3
MAX_WINDOW_FRAMES = 240
WINDOW_STEP_FRAMES = 5
WINDOW_CYCLE_PRESETS = (None, 15, 30, 60)
AXIS_CYCLE_PRESETS = (
    ALL_AXES,
    frozenset(("x",)),
    frozenset(("y",)),
    frozenset(("z",)),
    frozenset(("y", "z")),
    frozenset(("x", "z")),
    frozenset(("x", "y")),
)


class MotionPathBrushBase(object):
    """Base controller for multi-stroke 3D Motion Path brushes in the Viewer."""

    handles_wheel = True
    wheel_requires_shift = True
    pass_through_space = True
    claim_blank_cursor = False
    operation_name = "motion_path_brush"
    undo_label = "3D Motion Path Brush"
    palette = SMOOTH_PALETTE
    pin_endpoints = True

    def __init__(
        self,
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
        self.context = context
        self.surface = surface
        self.manager = manager
        self.invocation = {
            "operation": self.operation_name,
            "domain": "viewer",
            "ui_context": "viewer",
            "surface": surface,
        }
        self.active = False
        self.pending_right_exit = False
        self._suppress_next_right_release = False
        self.targets = tuple(initial_targets) if initial_targets else ()
        self._has_initial_targets = initial_targets is not None
        self.axis_constraint = (
            MotionPathAxisConstraint(initial_axis_constraint.active_axes)
            if initial_axis_constraint is not None
            else MotionPathAxisConstraint()
        )
        self.window_enabled = False
        self.window_frames = 30
        self._initial_window_enabled = initial_window_enabled
        self._initial_window_frames = initial_window_frames
        self.radius_px = 55
        self.strength = 0.35
        self.lock_selected = False
        self.auto_tangents = True
        self.loop_pin_endpoints = (
            True
            if initial_loop_pin_endpoints is None
            else bool(initial_loop_pin_endpoints)
        )

        self._overlay = None
        self._overlay_rect = None
        self._control_bar = None
        self._app_active = True
        self._cursor_claimed = False
        self._cursor_global = (
            (float(initial_cursor[0]), float(initial_cursor[1]))
            if initial_cursor is not None
            else (0.0, 0.0)
        )
        self._has_initial_cursor = initial_cursor is not None
        self._shift_down = False
        self._native_drag_active = False
        self._native_drag_button = None
        self._refresh_timer = None
        self._observer_attached = False
        self._time_observer_attached = False

        self.camera = None
        self.view_proj = None
        self.inv_view_proj = None
        self.view_depth = [0.0, 0.0, -1.0]
        self._last_view_signature = None
        self._last_local_time = None
        self._screen_points = {}
        self._display_screen_points = {}
        self._ghost_screen_points = {}
        self._cached_motion_paths = None
        self._cached_motion_paths_key = None
        self._last_eval_time = 0.0
        self._stroke_dirty_eval = False
        self._stroke_snapshots = {}
        self._stroke_undo = None

    def _is_stroking(self):
        return False

    def _load_settings(self):
        raise NotImplementedError

    def _save_settings(self):
        raise NotImplementedError

    def _settings_dict(self):
        if self.manager is not None and hasattr(self.manager, "motion_path_settings"):
            return dict(self.manager.motion_path_settings() or {})
        return dict(getattr(self.context, "motion_path_settings", {}) or {})

    def _persist_settings(self, updates):
        if self.manager is not None and hasattr(
            self.manager, "update_motion_path_settings"
        ):
            try:
                current = (
                    self.manager.motion_path_settings()
                    if hasattr(self.manager, "motion_path_settings")
                    else None
                )
                if isinstance(current, dict) and all(
                    current.get(k) == v for k, v in updates.items()
                ):
                    return
                self.manager.update_motion_path_settings(updates)
            except Exception:
                pass

    def _apply_initial_window_overrides(self):
        if self._initial_window_enabled is not None:
            self.window_enabled = bool(self._initial_window_enabled)
            self._initial_window_enabled = None
        if self._initial_window_frames is not None:
            self.window_frames = int(
                clamp(self._initial_window_frames, MIN_WINDOW_FRAMES, MAX_WINDOW_FRAMES)
            )
            self._initial_window_frames = None

    def _ensure_surface(self):
        if valid_widget(self.surface):
            return self.surface
        reacquired = reacquire_viewer_surface(self.context)
        if valid_widget(reacquired):
            self.surface = reacquired
            self.invocation["surface"] = reacquired
            try:
                self.context.input.rebind_surface(self, reacquired)
            except Exception:
                pass
            return reacquired
        return None

    def _stop_other_modal_tools(self):
        try:
            interactions = getattr(self.context, "interactions", None)
            if interactions is not None and getattr(interactions, "active", None) is not None:
                interactions.cancel()
        except Exception:
            pass
        import sys

        for mod_name, active_fn, stop_fn in (
            ("mobu_tools_manager.fcurves.brush", None, "stop_active_brush"),
            ("mobu_tools_manager.fcurves.grab_brush", None, "stop_active_grab_brush"),
            (
                "mobu_tools_manager.motion_path.smooth_brush",
                "active_motion_path_smooth_brush",
                "stop_active_motion_path_smooth_brush",
            ),
            (
                "mobu_tools_manager.motion_path.grab_brush",
                "active_motion_path_grab_brush",
                "stop_active_motion_path_grab_brush",
            ),
            (
                "mobu_tools_manager.motion_path.foot_pin",
                "active_foot_pin",
                "stop_active_foot_pin",
            ),
        ):
            mod = sys.modules.get(mod_name)
            if mod is None:
                continue
            try:
                if active_fn is not None:
                    getter = getattr(mod, active_fn, None)
                    active_inst = getter() if callable(getter) else None
                    if active_inst is None or active_inst is self:
                        continue
                stopper = getattr(mod, stop_fn, None)
                if callable(stopper):
                    stopper()
            except Exception:
                pass

    def start(self):
        if self.active:
            return True
        self._stop_other_modal_tools()
        self._load_settings()
        self._apply_initial_window_overrides()

        surface, rect, camera = resolve_viewer_surface_and_rect(
            self.context,
            self.invocation,
        )
        if valid_widget(surface):
            self.surface = surface
            self.invocation["surface"] = surface
        self.camera = camera
        if rect is None:
            return False
        self._overlay_rect = tuple(int(v) for v in rect)

        if not self._has_initial_targets:
            self.targets = capture_motion_path_targets(self.context)
        self._has_initial_targets = False
        if not self.targets:
            return False

        if not self._has_initial_cursor:
            try:
                self._cursor_global = self.context.input.cursor_position()
            except Exception:
                self._cursor_global = (
                    float(self._overlay_rect[0]) + float(self._overlay_rect[2]) * 0.5,
                    float(self._overlay_rect[1]) + float(self._overlay_rect[3]) * 0.5,
                )

        self._overlay = self.context.overlays.claim(self, self._overlay_rect)
        if self.claim_blank_cursor:
            try:
                self._cursor_claimed = bool(
                    self.context.overlays.claim_cursor(
                        self,
                        self.surface,
                        "brush",
                    )
                )
            except Exception:
                self._cursor_claimed = False
        else:
            self._cursor_claimed = False
        self.context.input.claim(
            self,
            self.handle_input,
            self.stop,
            self.surface,
        )
        add_obs = getattr(self.context, "add_ui_event_observer", None)
        if not callable(add_obs):
            ui_ctx = getattr(self.context, "ui_context", None)
            add_obs = getattr(ui_ctx, "add_event_observer", None)
        if callable(add_obs) and not self._observer_attached:
            try:
                add_obs(self._on_ui_event)
                self._observer_attached = True
            except Exception:
                pass
        add_time_obs = getattr(self.context, "add_time_change_observer", None)
        if callable(add_time_obs) and not self._time_observer_attached:
            try:
                add_time_obs(self._on_time_changed)
                self._time_observer_attached = True
            except Exception:
                pass
        self.active = True
        self._app_active = is_application_active()
        self._create_control_bar()
        self._sync_camera_and_projection(force=True)
        self._update_overlay(repaint_immediately=True)
        if self._control_bar is not None:
            self._control_bar.position_in_rect(self._overlay_rect)
            if self._app_active:
                self._control_bar.show()
        if self._is_playing():
            self._schedule_projection_refresh(33)
        return True

    def stop(self):
        if not self.active:
            self._destroy_control_bar()
            return
        self.active = False
        self.pending_right_exit = False
        self._suppress_next_right_release = False
        self._native_drag_active = False
        self._native_drag_button = None
        self._destroy_control_bar()
        if self._observer_attached:
            rem_obs = getattr(self.context, "remove_ui_event_observer", None)
            if not callable(rem_obs):
                ui_ctx = getattr(self.context, "ui_context", None)
                rem_obs = getattr(ui_ctx, "remove_event_observer", None)
            if callable(rem_obs):
                try:
                    rem_obs(self._on_ui_event)
                except Exception:
                    pass
            self._observer_attached = False
        if self._time_observer_attached:
            rem_time_obs = getattr(
                self.context, "remove_time_change_observer", None
            )
            if callable(rem_time_obs):
                try:
                    rem_time_obs(self._on_time_changed)
                except Exception:
                    pass
            self._time_observer_attached = False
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

    def _stop_refresh_timer(self):
        timer = self._refresh_timer
        self._refresh_timer = None
        if timer is not None:
            try:
                timer.stop()
                timer.deleteLater()
            except Exception:
                pass

    def _ensure_refresh_timer(self):
        if not self.active:
            return None
        try:
            try:
                from PySide6 import QtCore
            except ImportError:
                from PySide2 import QtCore
        except Exception:
            return None
        if self._refresh_timer is None:
            timer = QtCore.QTimer()
            timer.setSingleShot(True)
            timer.timeout.connect(self._on_delayed_refresh)
            self._refresh_timer = timer
        return self._refresh_timer

    def _schedule_projection_refresh(self, delay_ms=45):
        timer = self._ensure_refresh_timer()
        if timer is None:
            return
        try:
            timer.start(int(delay_ms))
        except Exception:
            pass

    def _schedule_live_camera_refresh(self, interval_ms=16):
        """Throttle projection refreshes at ~60Hz during active camera drags."""
        timer = self._ensure_refresh_timer()
        if timer is None:
            return
        try:
            if not timer.isActive():
                timer.start(int(interval_ms))
        except Exception:
            pass

    def _create_control_bar(self):
        return None

    def _sync_control_bar(self):
        if self._control_bar is not None and self._overlay_rect is not None:
            self._control_bar.position_in_rect(self._overlay_rect)

    def _destroy_control_bar(self):
        bar = self._control_bar
        self._control_bar = None
        if bar is not None:
            try:
                bar.destroy()
            except Exception:
                pass

    def _control_bar_parent_window(self):
        if qt_application_instance() is None:
            return None
        return parent_window_for_surface(self.surface)

    def _payload_cursor(self, payload):
        pos = payload.get("cursor")
        if pos is None:
            pos = payload.get("global_pos")
        if pos is None:
            return self._cursor_global
        return (float(pos[0]), float(pos[1]))

    def _cursor_over_control_bar(self, global_pos):
        bar = self._control_bar
        if bar is None or global_pos is None:
            return False
        try:
            return bool(bar.contains_global_point(global_pos))
        except Exception:
            return False

    def _cursor_in_overlay_rect(self, global_pos):
        if global_pos is None or self._overlay_rect is None:
            return True
        rx, ry, rw, rh = self._overlay_rect
        gx, gy = float(global_pos[0]), float(global_pos[1])
        return (rx <= gx <= (rx + rw)) and (ry <= gy <= (ry + rh))

    def _invalidate_motion_paths_cache(self):
        self._cached_motion_paths = None
        self._cached_motion_paths_key = None

    def _request_throttled_eval(
        self,
        now=None,
        force=False,
        interval_s=0.033,
        touches_playhead=True,
    ):
        if force:
            if not self._stroke_dirty_eval:
                return
            self._stroke_dirty_eval = False
            try:
                self.context.evaluation.request_fcurve()
                self.context.evaluation.request()
            except Exception:
                pass
            return

        if not touches_playhead:
            self._stroke_dirty_eval = True
            try:
                self.context.evaluation.request()
            except Exception:
                pass
            return

        if now is None:
            import time as _time

            now = _time.perf_counter()
        if (now - self._last_eval_time) >= float(interval_s):
            self._last_eval_time = now
            self._stroke_dirty_eval = False
            try:
                self.context.evaluation.request_fcurve()
                self.context.evaluation.request()
            except Exception:
                pass
        else:
            self._stroke_dirty_eval = True
            try:
                # EvaluationScheduler coalesces trailing fcurve refresh if user stops mid-drag
                self.context.evaluation.request_fcurve()
            except Exception:
                pass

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

    def _target_labels(self):
        labels = []
        for target in self.targets:
            model = getattr(target, "model", None)
            name = ""
            if model is not None:
                try:
                    name = str(getattr(model, "Name", "") or "")
                except Exception:
                    name = ""
            if name:
                labels.append(name)
        return tuple(labels)

    def _on_overlay_rect_changed(self):
        if self._control_bar is not None and self._overlay_rect is not None:
            self._control_bar.position_in_rect(self._overlay_rect)
        return None

    def _on_surface_visibility_changed(self, visible):
        if self._control_bar is not None:
            if visible and self._app_active:
                self._control_bar.show()
            else:
                self._control_bar.hide()
        return None

    def _on_ui_event(self, watched, event):
        if not self.active or self._is_stroking():
            return False
        try:
            etype = event.type()
            ename = str(getattr(etype, "name", etype))
        except Exception:
            return False
        if ename in ("ApplicationActivate", "ApplicationDeactivate"):
            self._sync_app_visibility()
            return False
        if ename not in (
            "Wheel",
            "MouseButtonRelease",
            "Resize",
            "Move",
            "Show",
            "Hide",
            "MouseMove",
        ):
            return False
        if ename == "MouseMove" and not self._native_drag_active:
            return False
        if not valid_widget(watched):
            return False
        try:
            acc_name = ""
            if hasattr(watched, "accessibleName"):
                acc_name = str(watched.accessibleName() or "").strip().lower()
            is_viewer_surface = (
                watched is self.surface
                or acc_name in ("viewerwithrightbar", "viewer", "3d viewer")
            )
            if is_viewer_surface:
                if ename == "Hide" and watched is self.surface:
                    self._on_surface_visibility_changed(False)
                elif ename == "Show" and watched is self.surface:
                    self._on_surface_visibility_changed(True)
                    self._schedule_projection_refresh(30)
                elif ename == "MouseMove":
                    self._schedule_live_camera_refresh(16)
                elif ename in ("Resize", "Move"):
                    self._schedule_projection_refresh(30)
                else:
                    self._schedule_projection_refresh(45)
        except Exception:
            pass
        return False

    def _on_time_changed(self, source=None):
        del source
        if not self.active or self._is_stroking():
            return
        if self._sync_camera_and_projection(force=False):
            self._update_overlay()
        else:
            self._schedule_projection_refresh(16)

    def _is_playing(self):
        try:
            player = getattr(self.context, "player_control", None)
            return bool(player is not None and getattr(player, "IsPlaying", False))
        except Exception:
            return False

    def _resume_playback_refresh_if_playing(self):
        if self.active and not self._is_stroking() and self._is_playing():
            self._schedule_projection_refresh(33)

    def _on_delayed_refresh(self):
        if not self.active or self._is_stroking():
            return
        playing = self._is_playing()
        self._sync_camera_and_projection(force=not playing)
        self._update_overlay()
        if playing:
            self._schedule_projection_refresh(33)

    def should_pass_through(self, payload):
        event_type = payload.get("type")
        button = payload.get("button")
        raw_cursor = payload.get("cursor")
        if raw_cursor is None:
            raw_cursor = payload.get("global_pos")
        if not self._is_stroking() and event_type in (
            "mouse_press",
            "mouse_move",
            "mouse_release",
            "context_menu",
            "wheel",
        ):
            if self._cursor_over_control_bar(self._payload_cursor(payload)):
                return True
            if raw_cursor is not None and not self._cursor_in_overlay_rect(raw_cursor):
                if event_type == "mouse_press":
                    self._native_drag_active = True
                    self._native_drag_button = button
                    self._schedule_live_camera_refresh()
                elif event_type == "mouse_release" and self._native_drag_active:
                    self._native_drag_active = False
                    self._native_drag_button = None
                    self._schedule_projection_refresh(20)
                return True
        if event_type in ("key_press", "key_release"):
            key = str(payload.get("key") or "").upper()
            if key in ("SHIFT", "CONTROL", "ALT"):
                if key == "SHIFT":
                    self._shift_down = event_type == "key_press"
                    if self.active and hasattr(self, "_update_overlay"):
                        try:
                            self._update_overlay()
                        except Exception:
                            pass
                return True
            if not self._is_stroking():
                if (
                    self.pass_through_space
                    and key in (" ", "SPACE")
                    and not payload.get("control")
                    and not payload.get("alt")
                    and not payload.get("meta")
                ):
                    self._schedule_projection_refresh(33)
                    return True
                if (
                    key in ("F", "A")
                    and not payload.get("control")
                    and not payload.get("alt")
                    and not payload.get("shift")
                ):
                    # In Grab Brush, unmodified F cycles falloff instead of framing!
                    if key == "F" and self.operation_name == "motion_path_grab_brush":
                        return False
                    self._schedule_projection_refresh(60)
                    return True
                if payload.get("keypad") and key in (
                    "0", "1", "3", "5", "7",
                    "N0", "N1", "N3", "N5", "N7",
                ):
                    self._schedule_projection_refresh(60)
                    return True
        if event_type in ("mouse_press", "mouse_move", "mouse_release"):
            if button == "middle" or self.context.input.mouse_button_down("middle"):
                if event_type == "mouse_press":
                    self._native_drag_active = True
                    self._native_drag_button = "middle"
                    self._schedule_live_camera_refresh()
                elif event_type == "mouse_release" and button == "middle":
                    self._native_drag_active = False
                    self._native_drag_button = None
                    self._schedule_projection_refresh(40)
                else:
                    self._schedule_live_camera_refresh()
                return True
            if (
                not self._is_stroking()
                and event_type == "mouse_press"
                and button == "right"
                and payload.get("shift")
            ):
                self._native_drag_active = True
                self._native_drag_button = "right"
                self._schedule_live_camera_refresh()
                return True
            if not self._is_stroking() and (
                payload.get("control") or payload.get("alt")
            ):
                if event_type == "mouse_press":
                    self._native_drag_active = True
                    self._native_drag_button = button
                    self._schedule_live_camera_refresh()
                elif event_type == "mouse_release":
                    self._native_drag_active = False
                    self._native_drag_button = None
                    self._schedule_projection_refresh(40)
                else:
                    self._schedule_live_camera_refresh()
                return True
            if self._native_drag_active:
                if event_type == "mouse_release" and (
                    self._native_drag_button is None
                    or button == self._native_drag_button
                ):
                    self._native_drag_active = False
                    self._native_drag_button = None
                    self._schedule_projection_refresh(40)
                else:
                    self._schedule_live_camera_refresh()
                return True
        if event_type == "wheel":
            if not payload.get("shift"):
                self._schedule_projection_refresh(35)
                return True
        return False

    def _sync_camera_and_projection(self, force=False):
        self._ensure_surface()
        camera, rect, vp, inv_vp, depth = capture_camera_state(
            self.context,
            self.surface,
            fallback_rect=self._overlay_rect,
        )
        local_time = current_local_time_ticks(self.context)
        if rect is not None and tuple(rect) != tuple(self._overlay_rect or ()):
            self._overlay_rect = tuple(int(v) for v in rect)
            if self._overlay is not None:
                self._overlay.set_rect(self._overlay_rect)
            try:
                self._on_overlay_rect_changed()
            except Exception:
                pass
            force = True

        vp_sig = tuple(round(float(v), 6) for v in vp) if vp is not None else None
        sig = (vp_sig, self._overlay_rect, local_time)
        if not force and sig == self._last_view_signature:
            return False

        self.camera = camera
        self.view_proj = vp
        self.inv_view_proj = inv_vp
        self.view_depth = depth
        self._last_local_time = local_time
        self._last_view_signature = sig
        self._reproject_all_targets()
        return True

    def _reproject_all_targets(self):
        screen = {}
        display_screen = {}
        ghost = {}
        for target in self.targets:
            screen[target] = target.project(self.view_proj, self._overlay_rect)
            display_screen[target] = target.project_display(
                self.view_proj,
                self._overlay_rect,
            )
            snap = self._stroke_snapshots.get(target)
            if snap is not None:
                ghost_pts = snap.get("display_world_positions") or snap.get("world_positions")
                if ghost_pts:
                    ghost[target] = target.project_display(
                        self.view_proj,
                        self._overlay_rect,
                        world_points=ghost_pts,
                    )
        self._screen_points = screen
        self._display_screen_points = display_screen
        self._ghost_screen_points = ghost
        self._invalidate_motion_paths_cache()

    def _active_time_bounds(self):
        if not self.window_enabled:
            return None
        current_ticks = self._last_local_time
        if current_ticks is None:
            current_ticks = current_local_time_ticks(self.context)
        if current_ticks is None:
            return None
        frame_ticks = frame_ticks_for_context(self.context)
        return time_window_bounds(current_ticks, frame_ticks, self.window_frames)

    def _locked_key_count(self):
        if not self.lock_selected:
            return 0
        return sum(
            sum(1 for flag in target.selected_mask if flag)
            for target in self.targets
        )

    def _lock_status_label(self):
        if not self.lock_selected:
            return "OFF"
        locked_count = self._locked_key_count()
        return "ON(%d)" % locked_count if locked_count > 0 else "ON"

    def _any_target_looped(self):
        return any(bool(getattr(target, "has_loop", False)) for target in self.targets)

    def _effective_pin_endpoints(self, target):
        if bool(getattr(target, "has_loop", False)):
            return bool(self.loop_pin_endpoints)
        return bool(self.pin_endpoints)

    def _loop_hud_segment(self):
        if not self._any_target_looped():
            return ""
        return " | Loop: %s" % ("Pin" if self.loop_pin_endpoints else "Free")

    def _loop_hint_segment(self):
        if not self._any_target_looped():
            return ""
        return " | P: PinEnds"

    def _build_overlay_motion_paths(self):
        time_bounds = self._active_time_bounds()
        cache_key = (
            self._is_stroking(),
            time_bounds,
            bool(self.lock_selected),
            bool(self.loop_pin_endpoints),
            self._last_local_time,
        )
        if (
            self._cached_motion_paths is not None
            and self._cached_motion_paths_key == cache_key
        ):
            return self._cached_motion_paths
        payload = build_motion_path_overlay_payload(
            self.targets,
            self._screen_points,
            ghost_screen_by_target=(
                self._ghost_screen_points if self._is_stroking() else None
            ),
            time_bounds=time_bounds,
            lock_selected=self.lock_selected,
            pin_endpoints=self._effective_pin_endpoints,
            current_ticks=self._last_local_time,
            palette=self.palette,
            display_screen_by_target=self._display_screen_points,
        )
        self._cached_motion_paths = payload
        self._cached_motion_paths_key = cache_key
        return payload

    def _handle_common_hotkey(self, key, shift_down=False):
        if key in ("X", "Y", "Z"):
            if self.axis_constraint.toggle(key.lower(), exclude=bool(shift_down)):
                return "axis_changed"
        if key == "W":
            self.window_enabled = not self.window_enabled
            self._save_settings()
            return "handled"
        if key in (",", "44", "<", "COMMA"):
            new_frames = int(
                clamp(
                    self.window_frames - WINDOW_STEP_FRAMES,
                    MIN_WINDOW_FRAMES,
                    MAX_WINDOW_FRAMES,
                )
            )
            self.window_frames = new_frames
            self.window_enabled = True
            self._save_settings()
            return "handled"
        if key in (".", "46", ">", "PERIOD"):
            new_frames = int(
                clamp(
                    self.window_frames + WINDOW_STEP_FRAMES,
                    MIN_WINDOW_FRAMES,
                    MAX_WINDOW_FRAMES,
                )
            )
            self.window_frames = new_frames
            self.window_enabled = True
            self._save_settings()
            return "handled"
        if key == "L":
            self.lock_selected = not self.lock_selected
            self._save_settings()
            return "handled"
        if key == "T":
            self.auto_tangents = not self.auto_tangents
            self._save_settings()
            return "handled"
        if key == "P" and not shift_down:
            self.loop_pin_endpoints = not self.loop_pin_endpoints
            return "handled"
        return None

    def _cycle_axis_preset(self):
        cur = frozenset(self.axis_constraint.active_axes)
        try:
            idx = AXIS_CYCLE_PRESETS.index(cur)
        except ValueError:
            idx = -1
        nxt = AXIS_CYCLE_PRESETS[(idx + 1) % len(AXIS_CYCLE_PRESETS)]
        self.axis_constraint.active_axes = frozenset(nxt)
        self._update_overlay()

    def _cycle_window_preset(self):
        cur_key = int(self.window_frames) if self.window_enabled else None
        if cur_key in WINDOW_CYCLE_PRESETS:
            nxt = WINDOW_CYCLE_PRESETS[
                (WINDOW_CYCLE_PRESETS.index(cur_key) + 1)
                % len(WINDOW_CYCLE_PRESETS)
            ]
        else:
            nxt = WINDOW_CYCLE_PRESETS[0]
        if nxt is None:
            self.window_enabled = False
        else:
            self.window_enabled = True
            self.window_frames = int(nxt)
        self._save_settings()
        self._update_overlay()

    def _toggle_lock_selected(self):
        self.lock_selected = not self.lock_selected
        self._save_settings()
        self._update_overlay()

    def _toggle_auto_tangents(self):
        self.auto_tangents = not self.auto_tangents
        self._save_settings()
        self._update_overlay()

    def _toggle_loop_pin(self):
        self.loop_pin_endpoints = not self.loop_pin_endpoints
        self._update_overlay()
