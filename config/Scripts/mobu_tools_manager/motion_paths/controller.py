"""Interactive 3D Motion Path Keyframe Time Offset controller."""

from __future__ import absolute_import

import builtins
import math
import time

from ..interactions.numeric_input import NumericInput
from ..object_transforms.targets import (
    _camera_view_proj_values,
    _project_ndc,
    current_camera,
    project_point,
    viewport_rect,
)
from .sampling import (
    capture_motion_path_tracks,
    resolve_sample_frame_range,
)
from .timing_math import (
    CHANNEL_SCOPE_LABELS,
    DRAG_MODE_LABELS,
    EPSILON,
    FALLOFF_LABELS,
    KEY_MODE_LABELS,
    OBJECT_SCOPE_LABELS,
    SUPPORTED_CHANNEL_SCOPES,
    SUPPORTED_DRAG_MODES,
    SUPPORTED_FALLOFFS,
    SUPPORTED_KEY_MODES,
    SUPPORTED_OBJECT_SCOPES,
    SUPPORTED_WINDOW_MODES,
    WINDOW_MODE_LABELS,
    _sample_polyline_3d,
    adjust_reach_frames,
    build_hud_falloff_ribbon,
    compute_dense_time_warp,
    compute_sparse_time_shift,
    declutter_screen_labels,
    evaluate_falloff_weight,
    heat_color_for_weight,
    project_cursor_to_frame_delta,
    sample_warped_world_positions,
    validate_motion_paths_settings,
)


KEY_HIT_RADIUS_PX = 13.0
MIN_UPDATE_INTERVAL_S = 0.016

_ACTIVE_MOTION_PATH = None


def _valid_widget(widget):
    if widget is None:
        return False
    try:
        try:
            from shiboken6 import isValid
        except ImportError:
            from shiboken2 import isValid
        return bool(isValid(widget))
    except Exception:
        try:
            widget.rect()
            return True
        except Exception:
            return False


def _qt_core():
    try:
        from PySide6 import QtCore
    except ImportError:
        from PySide2 import QtCore
    return QtCore


def _local_cursor(global_cursor, rect):
    gx, gy, _w, _h = rect
    return float(global_cursor[0]) - float(gx), float(global_cursor[1]) - float(gy)


def find_visible_viewer_surface(context=None):
    """Locate a visible 3D Viewer surface widget."""
    ui_ctx = dict(getattr(context, "ui_context", None) or {})
    surface = ui_ctx.get("surface")
    if (
        str(ui_ctx.get("hovered") or "").lower() == "viewer"
        and _valid_widget(surface)
    ):
        return surface

    finder = getattr(context, "find_ui_surface_attachment", None)
    if callable(finder):
        try:
            attachment = finder("viewer")
            if isinstance(attachment, (tuple, list)) and attachment:
                candidate = attachment[0]
                if _valid_widget(candidate):
                    return candidate
        except Exception:
            pass

    try:
        try:
            from PySide6 import QtWidgets
        except ImportError:
            from PySide2 import QtWidgets
        app = QtWidgets.QApplication.instance()
        if app is not None:
            for top in app.topLevelWidgets():
                if not _valid_widget(top) or not top.isVisible():
                    continue
                for child in top.findChildren(QtWidgets.QWidget):
                    if not _valid_widget(child) or not child.isVisible():
                        continue
                    try:
                        acc = str(child.accessibleName() or "").strip().lower()
                    except Exception:
                        acc = ""
                    if "viewer" in acc and child.width() > 60 and child.height() > 60:
                        return child
    except Exception:
        pass
    return surface if _valid_widget(surface) else None


def _project_points_local(camera, points_3d, rect, use_batch=True):
    """Project 3D points to overlay-local (x, y) tuples (None if clipped)."""
    if not points_3d or not rect:
        return [None] * len(points_3d)
    rx, ry, rw, rh = (float(v) for v in rect)
    if rw <= 0.0 or rh <= 0.0:
        return [None] * len(points_3d)

    vp_values = _camera_view_proj_values(camera) if use_batch else None
    projected = []
    if vp_values is not None:
        for pt in points_3d:
            ndc = _project_ndc(pt, vp_values)
            if ndc is None or not (
                math.isfinite(ndc[0]) and math.isfinite(ndc[1])
            ):
                projected.append(None)
            else:
                sx = (ndc[0] + 1.0) * 0.5 * rw
                sy = (1.0 - ndc[1]) * 0.5 * rh
                projected.append((sx, sy))
        return projected

    for pt in points_3d:
        res = project_point(camera, pt, rect)
        if res is None:
            projected.append(None)
        else:
            projected.append((float(res[0]) - rx, float(res[1]) - ry))
    return projected


def _arc_slice_points(frame_screen_pairs, f_start, f_end):
    """Extract an ordered 2D polyline along the arc between ``f_start`` and ``f_end``."""
    if not frame_screen_pairs or abs(f_end - f_start) <= 1e-4:
        return ()
    lo = min(float(f_start), float(f_end))
    hi = max(float(f_start), float(f_end))
    pts = []
    for i in range(len(frame_screen_pairs) - 1):
        f0, x0, y0 = frame_screen_pairs[i]
        f1, x1, y1 = frame_screen_pairs[i + 1]
        if f1 < lo or f0 > hi:
            continue
        seg_len = max(1e-9, float(f1) - float(f0))
        if f0 < lo <= f1:
            t = (lo - float(f0)) / seg_len
            pts.append((float(x0) + t * (float(x1) - float(x0)), float(y0) + t * (float(y1) - float(y0))))
        elif lo <= f0 <= hi:
            pts.append((float(x0), float(y0)))
        if f0 <= hi < f1:
            t = (hi - float(f0)) / seg_len
            pts.append((float(x0) + t * (float(x1) - float(x0)), float(y0) + t * (float(y1) - float(y0))))
    last_f, lx, ly = frame_screen_pairs[-1]
    if lo <= last_f <= hi:
        pts.append((float(lx), float(ly)))
    if f_end < f_start:
        pts.reverse()
    return tuple(pts)


class MotionPathTimeOffsetController(object):
    """Interactive 3D Motion Path keyframe timing offset with neighbor falloff."""

    handles_wheel = True

    def __init__(self, context, surface, manager=None):
        self.context = context
        self.surface = surface
        self.manager = manager
        self.active = False
        self.dragging = False

        settings = validate_motion_paths_settings()
        self.falloff_reach = settings["falloff_reach"]
        self.falloff_profile = settings["falloff_profile"]
        self.drag_mode = settings["drag_mode"]
        self.channel_scope = settings["channel_scope"]
        self.object_scope = settings["object_scope"]
        self.key_mode = settings["key_mode"]
        self.window_mode = settings["window_mode"]
        self.window_half_frames = settings["window_half_frames"]
        self.integer_snap = settings["integer_snap"]

        self.tracks = ()
        self._overlay = None
        self._overlay_rect = None
        self._observer_registered = False
        self._refresh_timer = None
        self._projection_dirty = False
        self._last_signature = None

        self._cursor_global = (0.0, 0.0)
        self._shift_down = False
        self._ctrl_down = False
        self._alt_down = False
        self._wheel_remainder = 0.0

        self.hovered_key = None  # (track_idx, key_frame, key_ticks)
        self._drag_track_idx = None
        self._drag_anchor_frame = 0.0
        self._drag_anchor_ticks = 0
        self._drag_start_cursor = (0.0, 0.0)
        self._drag_delta_frames = 0.0
        self._drag_raw_frame = None
        self._drag_input_kind = "arc"
        self._drag_effective_mode = "sparse"
        self._drag_last_apply_time = 0.0
        self._numeric = NumericInput()
        self._status_notice = ""

    @property
    def wheel_requires_shift(self):
        # Plain wheel zooms the 3D Viewport while hovering; captures during drag.
        return not self.dragging

    def _load_settings(self):
        raw = getattr(self.context, "motion_path_time_offset_settings", None)
        if not raw and self.manager is not None:
            getter = getattr(
                self.manager, "motion_path_time_offset_settings", None
            )
            if callable(getter):
                try:
                    raw = getter()
                except Exception:
                    raw = None
        validated = validate_motion_paths_settings(raw)
        self.falloff_reach = validated["falloff_reach"]
        self.falloff_profile = validated["falloff_profile"]
        self.drag_mode = validated["drag_mode"]
        self.channel_scope = validated["channel_scope"]
        self.object_scope = validated["object_scope"]
        self.key_mode = validated["key_mode"]
        self.window_mode = validated["window_mode"]
        self.window_half_frames = validated["window_half_frames"]
        self.integer_snap = validated["integer_snap"]

    def _save_settings(self):
        mgr = self.manager or getattr(
            builtins, "_motionbuilder_tools_manager", None
        )
        updater = getattr(mgr, "update_motion_path_time_offset_settings", None)
        if callable(updater):
            try:
                updater(
                    {
                        "falloff_reach": self.falloff_reach,
                        "falloff_profile": self.falloff_profile,
                        "drag_mode": self.drag_mode,
                        "channel_scope": self.channel_scope,
                        "object_scope": self.object_scope,
                        "key_mode": self.key_mode,
                        "window_mode": self.window_mode,
                        "window_half_frames": self.window_half_frames,
                        "integer_snap": self.integer_snap,
                    }
                )
            except Exception:
                pass

    def _ensure_surface(self):
        if not _valid_widget(self.surface):
            self.surface = find_visible_viewer_surface(self.context)
        return self.surface

    def _current_camera_and_rect(self):
        surface = self._ensure_surface()
        if surface is None:
            return None, None
        camera = current_camera(self.context)
        try:
            rect = viewport_rect(surface, camera)
        except Exception:
            rect = None
        return camera, rect

    def _current_frame(self):
        if not self.tracks:
            return 0
        ft = float(self.tracks[0].frame_ticks)
        try:
            return int(round(float(self.context.system.LocalTime.Get()) / ft))
        except Exception:
            return 0

    def _current_signature(self):
        camera, rect = self._current_camera_and_rect()
        vp = _camera_view_proj_values(camera)
        vp_sig = tuple(round(v, 4) for v in vp) if vp else None
        sel_gen = getattr(
            getattr(self.context, "_runtime", None),
            "selection",
            None,
        )
        gen_num = getattr(sel_gen, "generation", 0)
        return (vp_sig, rect, self._current_frame(), gen_num)

    def _capture_tracks(self):
        self.tracks = capture_motion_path_tracks(
            self.context,
            window_mode=self.window_mode,
            window_half_frames=self.window_half_frames,
            include_all_keyed=(self.channel_scope == "all_keyed"),
        )
        if not self.tracks:
            return False
        return True

    def _start_refresh_timer(self):
        if self._refresh_timer is not None:
            if not self._refresh_timer.isActive():
                self._refresh_timer.start(0)
            return
        try:
            QtCore = _qt_core()
            timer = QtCore.QTimer()
            timer.setSingleShot(True)
            timer.timeout.connect(self._on_refresh_timer)
            self._refresh_timer = timer
            timer.start(0)
        except Exception:
            self._refresh_timer = None

    def _stop_refresh_timer(self):
        timer = self._refresh_timer
        self._refresh_timer = None
        if timer is not None:
            try:
                timer.stop()
            except Exception:
                pass
            try:
                timer.deleteLater()
            except Exception:
                pass

    def _on_refresh_timer(self):
        if not self.active:
            return
        self._projection_dirty = False
        sig = self._current_signature()
        if sig == self._last_signature:
            return
        prev_sel = self._last_signature[3] if self._last_signature else None
        prev_frame = self._last_signature[2] if self._last_signature else None
        self._last_signature = sig

        if not self.dragging:
            if prev_sel is not None and sig[3] != prev_sel:
                self._capture_tracks()
            elif prev_frame != sig[2] and self.tracks:
                # Re-sample if playhead left the cached window
                samples = self.tracks[0].world_samples
                if samples:
                    lo, hi = samples[0][0], samples[-1][0]
                    cur_f = sig[2]
                    if cur_f < lo + 2 or cur_f > hi - 2:
                        self._capture_tracks()

        self._update_overlay(repaint_immediately=True)

    def _on_ui_event(self, _watched, _event):
        if not self.active or self.dragging:
            return False
        if not self._projection_dirty:
            self._projection_dirty = True
            self._start_refresh_timer()
        return False

    def start(self):
        if self.active:
            return True
        if self._ensure_surface() is None:
            return False
        try:
            from ..motion_path import stop_all_motion_path_brushes

            stop_all_motion_path_brushes()
        except Exception:
            pass
        self._load_settings()
        if not self._capture_tracks():
            self._notify_status(
                "Motion Path Time Offset: select at least one keyed object."
            )
            return False

        camera, rect = self._current_camera_and_rect()
        if rect is None:
            return False
        self._overlay_rect = rect
        self._cursor_global = self.context.input.cursor_position()
        self._overlay = self.context.overlays.claim(self, self._overlay_rect)

        try:
            self.context.input.claim(
                self,
                self.handle_input,
                self.cancel,
                self.surface,
            )
        except Exception:
            self._release_resources()
            return False

        add_obs = getattr(self.context, "add_ui_event_observer", None)
        if callable(add_obs):
            try:
                add_obs(self._on_ui_event)
                self._observer_registered = True
            except Exception:
                self._observer_registered = False

        self.active = True
        self._last_signature = self._current_signature()
        self._status_notice = ""
        self._update_overlay(repaint_immediately=True)
        return True

    def _release_resources(self):
        global _ACTIVE_MOTION_PATH
        self.active = False
        self.dragging = False
        self._drag_track_idx = None
        self._stop_refresh_timer()
        if self._observer_registered:
            rem_obs = getattr(self.context, "remove_ui_event_observer", None)
            if callable(rem_obs):
                try:
                    rem_obs(self._on_ui_event)
                except Exception:
                    pass
            self._observer_registered = False
        try:
            self.context.input.release(self)
        except Exception:
            pass
        try:
            self.context.overlays.release(self)
        except Exception:
            pass
        self._overlay = None
        if _ACTIVE_MOTION_PATH is self:
            _ACTIVE_MOTION_PATH = None

    def cancel(self):
        """Abort active drag/session and restore all tracks losslessly."""
        if not self.active:
            self._release_resources()
            return
        for track in self.tracks:
            try:
                track.restore_all()
            except Exception:
                pass
        self._request_evaluation()
        self._release_resources()

    def close(self):
        self.cancel()

    def stop(self):
        self.cancel()

    def _notify_status(self, message):
        application = getattr(self.context, "application", None)
        update = getattr(application, "UpdateStatusBar", None)
        if callable(update):
            try:
                update(str(message))
            except Exception:
                pass

    def _request_evaluation(self):
        try:
            self.context.evaluation.request(self.context.scene)
        except Exception:
            pass

    def _update_wheel_mode(self):
        updater = getattr(self.context.input, "_update_owner_wheel_mode", None)
        if callable(updater):
            try:
                updater()
            except Exception:
                pass

    def _affected_tracks(self):
        if not self.tracks:
            return ()
        if self.object_scope == "selected":
            return self.tracks
        if self.dragging and self._drag_track_idx is not None:
            if 0 <= self._drag_track_idx < len(self.tracks):
                return (self.tracks[self._drag_track_idx],)
        if self.hovered_key is not None:
            t_idx = self.hovered_key[0]
            if 0 <= t_idx < len(self.tracks):
                return (self.tracks[t_idx],)
        return (self.tracks[0],)

    def _resolve_effective_key_mode(self, track, anchor_ticks):
        if self.key_mode in ("sparse", "dense"):
            return self.key_mode
        return track.detected_density(
            anchor_ticks,
            self.falloff_reach,
            scope=self.channel_scope,
        )

    def _compute_channel_targets(self, track, anchor_ticks, delta_frames, mode):
        channels = track.channels_for_scope(self.channel_scope)
        ft = track.frame_ticks
        per_channel = []
        for ch in channels:
            if mode == "dense":
                targets = compute_dense_time_warp(
                    ch.key_tuples_for_dense(),
                    anchor_ticks,
                    delta_frames,
                    self.falloff_reach,
                    ft,
                    profile=self.falloff_profile,
                    eval_fn=None,
                )
            else:
                targets = compute_sparse_time_shift(
                    ch.key_tuples_for_sparse(),
                    anchor_ticks,
                    delta_frames,
                    self.falloff_reach,
                    ft,
                    profile=self.falloff_profile,
                    integer_snap=self.integer_snap,
                )
            per_channel.append((ch, targets))
        return per_channel

    def _apply_live_preview(self, force=False):
        if not self.dragging or self._drag_track_idx is None:
            return False
        now = time.perf_counter()
        if not force and (now - self._drag_last_apply_time) < MIN_UPDATE_INTERVAL_S:
            return False
        self._drag_last_apply_time = now

        anchor_ticks = self._drag_anchor_ticks
        delta_f = float(self._drag_delta_frames)
        any_changed = False

        for track in self._affected_tracks():
            mode = self._resolve_effective_key_mode(track, anchor_ticks)
            if track is self.tracks[self._drag_track_idx]:
                self._drag_effective_mode = mode
            pairs = self._compute_channel_targets(
                track, anchor_ticks, delta_f, mode
            )
            for ch, targets in pairs:
                if mode == "dense":
                    if ch.apply_dense_targets(targets):
                        any_changed = True
                else:
                    if ch.apply_sparse_targets(targets):
                        any_changed = True

        if any_changed:
            self._request_evaluation()
        return any_changed

    def _project_track_screen_samples(self, track, camera, rect):
        """Return ``((frame, sx, sy), ...)`` for visible samples of ``track``."""
        if not track.world_samples:
            return ()
        pts_3d = [item[1] for item in track.world_samples]
        pts_2d = _project_points_local(camera, pts_3d, rect)
        out = []
        for (frame_int, _pos), pt2 in zip(track.world_samples, pts_2d):
            if pt2 is not None:
                out.append((float(frame_int), float(pt2[0]), float(pt2[1])))
        return tuple(out)

    def _hit_test_key(self, local_x, local_y, camera, rect):
        best = None
        best_d2 = KEY_HIT_RADIUS_PX * KEY_HIT_RADIUS_PX
        for t_idx, track in enumerate(self.tracks):
            if not track.world_samples:
                continue
            key_frames = track.key_frames_for_scope(self.channel_scope)
            if not key_frames:
                continue
            lo_f = float(track.world_samples[0][0])
            hi_f = float(track.world_samples[-1][0])
            in_range_frames = [kf for kf in key_frames if lo_f <= kf <= hi_f]
            if not in_range_frames:
                continue
            pts_3d = [
                _sample_polyline_3d(track.world_samples, kf)
                for kf in in_range_frames
            ]
            pts_2d = _project_points_local(camera, pts_3d, rect)
            for kf, pt2 in zip(in_range_frames, pts_2d):
                if pt2 is None:
                    continue
                d2 = ((float(pt2[0]) - local_x) ** 2) + (
                    (float(pt2[1]) - local_y) ** 2
                )
                if d2 <= best_d2:
                    best_d2 = d2
                    ticks = int(round(float(kf) * float(track.frame_ticks)))
                    best = (t_idx, float(kf), ticks)
        return best

    def _begin_drag(self, hit, global_cursor):
        t_idx, key_frame, key_ticks = hit
        self.dragging = True
        self._drag_track_idx = t_idx
        self._drag_anchor_frame = float(key_frame)
        self._drag_anchor_ticks = int(key_ticks)
        self._drag_start_cursor = (
            float(global_cursor[0]),
            float(global_cursor[1]),
        )
        self._drag_delta_frames = 0.0
        self._drag_raw_frame = float(key_frame)
        self._drag_input_kind = "arc"
        self._numeric.clear()
        self._drag_effective_mode = self._resolve_effective_key_mode(
            self.tracks[t_idx], key_ticks
        )
        self._status_notice = ""
        self._update_wheel_mode()

    def _update_drag_from_cursor(self, global_cursor):
        if not self.dragging or self._drag_track_idx is None:
            return
        if self._numeric.active and self._numeric.value is not None:
            delta_f = float(self._numeric.value)
            self._drag_input_kind = "numeric"
        else:
            camera, rect = self._current_camera_and_rect()
            track = self.tracks[self._drag_track_idx]
            screen_samples = (
                self._project_track_screen_samples(track, camera, rect)
                if rect is not None
                else ()
            )
            scale = 0.1 if self._shift_down else 1.0
            delta_f, input_kind, _proj = project_cursor_to_frame_delta(
                screen_samples,
                self._drag_anchor_frame,
                self._drag_start_cursor,
                global_cursor,
                drag_mode=self.drag_mode,
                precision_scale=scale,
                last_raw_frame=self._drag_raw_frame,
            )
            self._drag_input_kind = input_kind
            sign = 1.0 if self.drag_mode == "key_time" else -1.0
            self._drag_raw_frame = self._drag_anchor_frame + (sign * delta_f)

        snap_active = self.integer_snap ^ self._ctrl_down
        if snap_active and not self._numeric.active:
            delta_f = float(round(delta_f))
        self._drag_delta_frames = float(delta_f)
        self._apply_live_preview(force=False)

    def _finish_drag(self, revert=False):
        if not self.dragging:
            return
        if revert or abs(self._drag_delta_frames) <= 1e-4:
            for track in self.tracks:
                track.restore_all()
            self._request_evaluation()
        else:
            self._commit_drag_undo()
            self._capture_tracks()

        self.dragging = False
        self._drag_track_idx = None
        self._drag_delta_frames = 0.0
        self._drag_raw_frame = None
        self._numeric.clear()
        self._update_wheel_mode()

    def _commit_drag_undo(self):
        anchor_ticks = self._drag_anchor_ticks
        delta_f = float(self._drag_delta_frames)
        affected = self._affected_tracks()

        # Precompute final targets per track/channel before restoring originals
        plan = []
        touched_props = []
        seen_prop_ids = set()
        for track in affected:
            mode = self._resolve_effective_key_mode(track, anchor_ticks)
            pairs = self._compute_channel_targets(
                track, anchor_ticks, delta_f, mode
            )
            plan.append((mode, pairs))
            for ch, _targets in pairs:
                if ch.property is not None and id(ch.property) not in seen_prop_ids:
                    seen_prop_ids.add(id(ch.property))
                    touched_props.append(ch.property)

        for track in affected:
            track.restore_all()

        undo_tx = self.context.undo.begin("Motion Path Key Time Offset")
        for prop in touched_props:
            undo_tx.add_property(prop)
        try:
            for mode, pairs in plan:
                for ch, targets in pairs:
                    if mode == "dense":
                        ch.apply_dense_targets(targets)
                    else:
                        ch.apply_sparse_targets(targets)
            undo_tx.commit()
            self._notify_status(
                "Motion Path Time Offset applied (%+.2ff)." % delta_f
            )
        except Exception:
            undo_tx.cancel()
            for track in affected:
                try:
                    track.restore_all()
                except Exception:
                    pass
        self._request_evaluation()

    def _build_overlay_state(self):
        camera, rect = self._current_camera_and_rect()
        if rect is None or not self.tracks:
            return {}
        self._overlay_rect = rect

        active_anchor = None
        if self.dragging and self._drag_track_idx is not None:
            active_anchor = (
                self._drag_track_idx,
                self._drag_anchor_frame,
                self._drag_anchor_ticks,
            )
        elif self.hovered_key is not None:
            active_anchor = self.hovered_key

        delta_f = float(self._drag_delta_frames) if self.dragging else 0.0
        cur_frame = self._current_frame()
        snap_active = self.integer_snap ^ self._ctrl_down

        tracks_payload = []
        raw_labels = []
        hud_ribbon = None
        active_track = (
            self.tracks[active_anchor[0]]
            if active_anchor is not None and 0 <= active_anchor[0] < len(self.tracks)
            else self.tracks[0]
        )

        for t_idx, track in enumerate(self.tracks):
            if not track.world_samples:
                continue
            screen_samples = self._project_track_screen_samples(
                track, camera, rect
            )
            if len(screen_samples) < 2:
                continue

            is_focus_track = (
                active_anchor is not None
                and (
                    active_anchor[0] == t_idx
                    or self.object_scope == "selected"
                )
            )

            # Determine past/future split around cur_frame
            past_pts = []
            future_pts = []
            for f_val, sx, sy in screen_samples:
                if f_val <= float(cur_frame):
                    past_pts.append((sx, sy))
                if f_val >= float(cur_frame):
                    future_pts.append((sx, sy))

            # Spacing beads
            ghost_beads = ()
            live_beads = ()
            if is_focus_track and self.dragging and abs(delta_f) > 0.05:
                ghost_beads = tuple((sx, sy) for _f, sx, sy in screen_samples)
                warped_3d = sample_warped_world_positions(
                    track.world_samples,
                    active_anchor[1],
                    delta_f,
                    self.falloff_reach,
                    profile=self.falloff_profile,
                )
                warped_2d = _project_points_local(
                    camera, [item[1] for item in warped_3d], rect
                )
                live_beads = tuple(pt for pt in warped_2d if pt is not None)
            elif track.is_primary or is_focus_track:
                live_beads = tuple((sx, sy) for _f, sx, sy in screen_samples)

            # Falloff heat segments and +/- reach brackets
            heat_segments = []
            reach_brackets = []
            if is_focus_track and active_anchor is not None:
                anc_f = float(active_anchor[1])
                reach_f = max(0.0, float(self.falloff_reach))
                lo_r = anc_f - reach_f
                hi_r = anc_f + reach_f
                for i in range(len(screen_samples) - 1):
                    f0, x0, y0 = screen_samples[i]
                    f1, x1, y1 = screen_samples[i + 1]
                    mid_f = 0.5 * (f0 + f1)
                    if mid_f < lo_r or mid_f > hi_r:
                        continue
                    w = evaluate_falloff_weight(
                        abs(mid_f - anc_f), reach_f, self.falloff_profile
                    )
                    if w > 0.02:
                        heat_segments.append(
                            ((x0, y0), (x1, y1), heat_color_for_weight(w))
                        )

                if reach_f > 0.1:
                    for b_frame in (lo_r, hi_r):
                        if (
                            screen_samples[0][0] <= b_frame <= screen_samples[-1][0]
                        ):
                            b_pt = _project_points_local(
                                camera,
                                [_sample_polyline_3d(track.world_samples, b_frame)],
                                rect,
                            )[0]
                            p_prev = _project_points_local(
                                camera,
                                [_sample_polyline_3d(track.world_samples, b_frame - 0.5)],
                                rect,
                            )[0]
                            p_next = _project_points_local(
                                camera,
                                [_sample_polyline_3d(track.world_samples, b_frame + 0.5)],
                                rect,
                            )[0]
                            if b_pt is not None and p_prev is not None and p_next is not None:
                                tx = p_next[0] - p_prev[0]
                                ty = p_next[1] - p_prev[1]
                                tlen = math.hypot(tx, ty)
                                if tlen > 1e-4:
                                    nx, ny = -ty / tlen, tx / tlen
                                    reach_brackets.append(
                                        (
                                            (b_pt[0] - nx * 8.0, b_pt[1] - ny * 8.0),
                                            (b_pt[0] + nx * 8.0, b_pt[1] + ny * 8.0),
                                        )
                                    )

            # Keyframe markers, flow arrows, and labels
            key_frames = track.key_frames_for_scope(self.channel_scope)
            lo_f = float(track.world_samples[0][0])
            hi_f = float(track.world_samples[-1][0])
            visible_keys = [kf for kf in key_frames if lo_f <= kf <= hi_f]

            key_markers = []
            flow_arrows = []
            key_shifts_map = {}

            if visible_keys:
                orig_3d = [
                    _sample_polyline_3d(track.world_samples, kf)
                    for kf in visible_keys
                ]
                orig_2d = _project_points_local(camera, orig_3d, rect)

                sparse_preview_deltas = {}
                if self.dragging and is_focus_track and active_anchor is not None:
                    eff_mode_vis = self._resolve_effective_key_mode(
                        track, active_anchor[2]
                    )
                    if eff_mode_vis == "sparse":
                        ft = track.frame_ticks
                        synth = [
                            (
                                i,
                                int(round(float(kf) * ft)),
                                0.0,
                                0.0,
                                0.0,
                                True,
                                False,
                            )
                            for i, kf in enumerate(visible_keys)
                        ]
                        shifted_vis = compute_sparse_time_shift(
                            synth,
                            active_anchor[2],
                            delta_f,
                            self.falloff_reach,
                            ft,
                            profile=self.falloff_profile,
                            integer_snap=snap_active and not self._numeric.active,
                        )
                        for i, kf in enumerate(visible_keys):
                            sparse_preview_deltas[kf] = float(
                                shifted_vis[i]["delta_frames"]
                            )

                # Compute sparse/dense per-key frame deltas for visualization
                for kf, pt_orig in zip(visible_keys, orig_2d):
                    if pt_orig is None:
                        continue
                    is_anc = (
                        is_focus_track
                        and active_anchor is not None
                        and abs(float(kf) - float(active_anchor[1])) <= 0.1
                    )
                    w = (
                        evaluate_falloff_weight(
                            abs(float(kf) - float(active_anchor[1])),
                            self.falloff_reach,
                            self.falloff_profile,
                        )
                        if (is_focus_track and active_anchor is not None)
                        else 0.0
                    )
                    if is_anc:
                        w = 1.0
                    if self.dragging and is_focus_track:
                        if kf in sparse_preview_deltas:
                            kd = sparse_preview_deltas[kf]
                        else:
                            kd = delta_f * w
                            if snap_active and not self._numeric.active:
                                kd = float(round(kd))
                    else:
                        kd = 0.0
                    target_f = float(kf) + kd
                    key_shifts_map[kf] = target_f

                    pt_target = pt_orig
                    if self.dragging and is_focus_track and abs(kd) > 0.05:
                        clamped_tf = max(lo_f, min(hi_f, target_f))
                        pt_t = _project_points_local(
                            camera,
                            [_sample_polyline_3d(track.world_samples, clamped_tf)],
                            rect,
                        )[0]
                        if pt_t is not None:
                            pt_target = pt_t
                            arc_pts = _arc_slice_points(
                                screen_samples, float(kf), clamped_tf
                            )
                            if len(arc_pts) >= 2:
                                flow_arrows.append(
                                    {
                                        "points": arc_pts,
                                        "color": heat_color_for_weight(w),
                                        "is_anchor": is_anc,
                                    }
                                )

                            if is_anc:
                                label_txt = "f%g -> f%g (%+.1ff)" % (
                                    round(kf, 1),
                                    round(target_f, 1),
                                    kd,
                                )
                                raw_labels.append(
                                    {
                                        "x": float(pt_target[0]),
                                        "y": float(pt_target[1]) - 18.0,
                                        "text": label_txt,
                                        "priority": 100.0,
                                        "is_anchor": True,
                                        "color": (255, 224, 110),
                                    }
                                )
                            elif w >= 0.15:
                                raw_labels.append(
                                    {
                                        "x": float(pt_target[0]),
                                        "y": float(pt_target[1]) - 15.0,
                                        "text": "%+.1ff" % kd,
                                        "priority": 10.0 + (w * 50.0),
                                        "is_anchor": False,
                                        "color": heat_color_for_weight(w)[:3],
                                    }
                                )

                    key_markers.append(
                        {
                            "x": float(pt_target[0]),
                            "y": float(pt_target[1]),
                            "orig_x": float(pt_orig[0]),
                            "orig_y": float(pt_orig[1]),
                            "moved": bool(
                                self.dragging and is_focus_track and abs(kd) > 0.05
                            ),
                            "is_anchor": is_anc,
                            "weight": float(w),
                        }
                    )
                key_markers.sort(
                    key=lambda item: (1 if item["is_anchor"] else 0, item["weight"])
                )

            # Current playhead ring
            cur_pt = None
            if lo_f <= float(cur_frame) <= hi_f:
                cur_pt = _project_points_local(
                    camera,
                    [_sample_polyline_3d(track.world_samples, float(cur_frame))],
                    rect,
                )[0]

            if (
                active_anchor is not None
                and active_anchor[0] == t_idx
            ):
                hud_ribbon = build_hud_falloff_ribbon(
                    visible_keys,
                    active_anchor[1],
                    delta_f,
                    self.falloff_reach,
                    profile=self.falloff_profile,
                    key_shifts_by_frame=key_shifts_map,
                )

            tracks_payload.append(
                {
                    "is_primary": track.is_primary,
                    "color": track.color_rgb,
                    "past": tuple(past_pts),
                    "future": tuple(future_pts),
                    "ghost_beads": ghost_beads,
                    "live_beads": live_beads,
                    "heat_segments": tuple(heat_segments),
                    "reach_brackets": tuple(reach_brackets),
                    "flow_arrows": tuple(flow_arrows),
                    "keys": tuple(key_markers),
                    "current_point": cur_pt,
                }
            )

        if hud_ribbon is None:
            anchor_f = float(cur_frame)
            hud_ribbon = build_hud_falloff_ribbon(
                active_track.key_frames_for_scope(self.channel_scope),
                anchor_f,
                0.0,
                self.falloff_reach,
                profile=self.falloff_profile,
            )

        # Horizontal fallback scrub guide when dragging on stationary/foreshortened path
        scrub_guide = None
        if self.dragging and self._drag_input_kind == "horizontal" and active_anchor is not None:
            tr = self.tracks[active_anchor[0]]
            anc_pt = _project_points_local(
                camera,
                [_sample_polyline_3d(tr.world_samples, active_anchor[1])],
                rect,
            )[0]
            if anc_pt is not None:
                lx, _ly = _local_cursor(self._cursor_global, rect)
                scrub_guide = ((anc_pt[0], anc_pt[1]), (lx, anc_pt[1]))

        eff_mode = (
            self._drag_effective_mode
            if self.dragging
            else self._resolve_effective_key_mode(
                active_track,
                active_anchor[2]
                if active_anchor is not None
                else cur_frame * active_track.frame_ticks,
            )
        )

        title = "Motion Path Time Offset — %s" % active_track.name
        if self.dragging:
            title = "Offset %+.2ff (%s)" % (
                delta_f,
                DRAG_MODE_LABELS.get(self.drag_mode, self.drag_mode),
            )

        badges = [
            ("REACH ±%gf" % self.falloff_reach, (255, 195, 80, 235)),
            (FALLOFF_LABELS.get(self.falloff_profile, self.falloff_profile).upper(), (110, 195, 255, 235)),
            (DRAG_MODE_LABELS.get(self.drag_mode, self.drag_mode).upper(), (140, 225, 165, 235)),
            (eff_mode.upper(), (200, 165, 255, 235)),
            (CHANNEL_SCOPE_LABELS.get(self.channel_scope, self.channel_scope).upper(), (175, 195, 215, 225)),
        ]
        if snap_active:
            badges.append(("SNAP", (95, 165, 240, 235)))
        if self._shift_down:
            badges.append(("PRECISION", (235, 175, 75, 235)))
        if self._numeric.active:
            badges.append(("INPUT %s" % self._numeric.text, (115, 210, 130, 240)))

        hint = (
            "LMB Drag: Offset Key  |  Wheel/[ ]: Reach  |  F: Falloff  |  "
            "D: Direction  |  C: Channels  |  M: Mode  |  A: Scope  |  T: Span  |  Esc: Exit"
        )
        if self._status_notice:
            hint = self._status_notice

        return {
            "motion_path_time_offset": {
                "tracks": tuple(tracks_payload),
                "labels": declutter_screen_labels(raw_labels),
                "scrub_guide": scrub_guide,
                "hud": {
                    "title": title,
                    "badges": tuple(badges),
                    "ribbon": hud_ribbon,
                    "hint": hint,
                    "dragging": self.dragging,
                    "delta_frames": delta_f,
                },
            }
        }

    def _update_overlay(self, repaint_immediately=False):
        if self._overlay is None or not self.active:
            return
        state = self._build_overlay_state()
        if not state or self._overlay_rect is None:
            return
        self._overlay.set_rect(self._overlay_rect)
        self._overlay.update(state)
        self._overlay.show()
        if repaint_immediately:
            repaint = getattr(self._overlay, "repaint", None)
            if callable(repaint):
                repaint()

    def should_pass_through(self, payload):
        event_type = payload.get("type")
        button = payload.get("button")
        if self.dragging:
            return False
        if event_type == "wheel" and not payload.get("shift"):
            self._projection_dirty = True
            self._start_refresh_timer()
            return True
        if event_type in ("mouse_press", "mouse_move", "mouse_release"):
            if (
                button == "middle"
                or self.context.input.mouse_button_down("middle")
                or bool(payload.get("alt"))
                or (bool(payload.get("control")) and bool(payload.get("shift")))
            ):
                self._projection_dirty = True
                self._start_refresh_timer()
                return True
        return False

    def _adjust_reach(self, wheel_delta=0, step_frames=None):
        if step_frames is not None:
            wheel_delta = int(round(float(step_frames) * 120.0))
        updated, rem, changed = adjust_reach_frames(
            self.falloff_reach,
            wheel_delta,
            self._wheel_remainder,
            control=self._ctrl_down,
            shift=self._shift_down,
        )
        self._wheel_remainder = rem
        if changed:
            self.falloff_reach = updated
            self._save_settings()
            if self.dragging:
                self._apply_live_preview(force=True)
            self._update_overlay(repaint_immediately=True)
        return changed

    def handle_input(self, payload):
        if not self.active:
            return False
        if self.should_pass_through(payload):
            return False

        event_type = payload.get("type")
        cursor = payload.get("cursor")
        if cursor is not None:
            self._cursor_global = (float(cursor[0]), float(cursor[1]))
        if "shift" in payload:
            self._shift_down = bool(payload.get("shift"))
        if "control" in payload:
            self._ctrl_down = bool(payload.get("control"))
        if "alt" in payload:
            self._alt_down = bool(payload.get("alt"))

        if event_type == "wheel":
            self._adjust_reach(wheel_delta=payload.get("delta") or 0)
            return True

        if event_type == "key_press":
            key = str(payload.get("key") or "").upper()
            text = str(payload.get("text") or "")

            if key in ("ESCAPE", "ESC"):
                if self.dragging:
                    self._finish_drag(revert=True)
                    self._update_overlay(repaint_immediately=True)
                else:
                    self.cancel()
                return True

            if key in ("RETURN", "ENTER"):
                if self.dragging:
                    self._finish_drag(revert=False)
                    self._update_overlay(repaint_immediately=True)
                else:
                    self.cancel()
                return True

            if key == "M" and bool(payload.get("shift")):
                if self.dragging:
                    self._finish_drag(revert=True)
                self.cancel()
                return True

            if self.dragging and self._numeric.feed(key, text):
                self._update_drag_from_cursor(self._cursor_global)
                self._update_overlay(repaint_immediately=True)
                return True

            if key in ("BRACKETLEFT", "["):
                self._adjust_reach(step_frames=-1.0)
                return True
            if key in ("BRACKETRIGHT", "]"):
                self._adjust_reach(step_frames=1.0)
                return True

            if key == "F":
                idx = SUPPORTED_FALLOFFS.index(self.falloff_profile)
                self.falloff_profile = SUPPORTED_FALLOFFS[
                    (idx + 1) % len(SUPPORTED_FALLOFFS)
                ]
                self._save_settings()
                if self.dragging:
                    self._apply_live_preview(force=True)
                self._update_overlay(repaint_immediately=True)
                return True

            if key == "D":
                idx = SUPPORTED_DRAG_MODES.index(self.drag_mode)
                self.drag_mode = SUPPORTED_DRAG_MODES[
                    (idx + 1) % len(SUPPORTED_DRAG_MODES)
                ]
                self._save_settings()
                if self.dragging:
                    self._update_drag_from_cursor(self._cursor_global)
                self._update_overlay(repaint_immediately=True)
                return True

            if key == "C":
                if self.dragging:
                    for tr in self.tracks:
                        tr.restore_all()
                idx = SUPPORTED_CHANNEL_SCOPES.index(self.channel_scope)
                self.channel_scope = SUPPORTED_CHANNEL_SCOPES[
                    (idx + 1) % len(SUPPORTED_CHANNEL_SCOPES)
                ]
                self._save_settings()
                if not self.dragging and self.channel_scope == "all_keyed":
                    self._capture_tracks()
                if self.dragging:
                    self._apply_live_preview(force=True)
                self._update_overlay(repaint_immediately=True)
                return True

            if key == "M" and not bool(payload.get("shift")):
                if self.dragging:
                    for tr in self.tracks:
                        tr.restore_all()
                idx = SUPPORTED_KEY_MODES.index(self.key_mode)
                self.key_mode = SUPPORTED_KEY_MODES[
                    (idx + 1) % len(SUPPORTED_KEY_MODES)
                ]
                self._save_settings()
                if self.dragging:
                    self._apply_live_preview(force=True)
                self._update_overlay(repaint_immediately=True)
                return True

            if key == "A" and not self.dragging:
                idx = SUPPORTED_OBJECT_SCOPES.index(self.object_scope)
                self.object_scope = SUPPORTED_OBJECT_SCOPES[
                    (idx + 1) % len(SUPPORTED_OBJECT_SCOPES)
                ]
                self._save_settings()
                self._update_overlay(repaint_immediately=True)
                return True

            if key == "T" and not self.dragging:
                idx = SUPPORTED_WINDOW_MODES.index(self.window_mode)
                self.window_mode = SUPPORTED_WINDOW_MODES[
                    (idx + 1) % len(SUPPORTED_WINDOW_MODES)
                ]
                self._save_settings()
                self._capture_tracks()
                self._update_overlay(repaint_immediately=True)
                return True

            if key == "S":
                self.integer_snap = not self.integer_snap
                self._save_settings()
                if self.dragging:
                    self._update_drag_from_cursor(self._cursor_global)
                self._update_overlay(repaint_immediately=True)
                return True

            return self.dragging

        if event_type == "key_release":
            if self.dragging:
                self._update_drag_from_cursor(self._cursor_global)
                self._update_overlay()
            return self.dragging

        if event_type == "mouse_press":
            button = payload.get("button")
            camera, rect = self._current_camera_and_rect()
            if rect is None:
                return False
            lx, ly = _local_cursor(self._cursor_global, rect)

            if button == "right":
                if self.dragging:
                    self._finish_drag(revert=True)
                    self._update_overlay(repaint_immediately=True)
                else:
                    self.cancel()
                return True

            if button == "left":
                hit = self._hit_test_key(lx, ly, camera, rect)
                if hit is not None:
                    self._begin_drag(hit, self._cursor_global)
                    self._update_overlay(repaint_immediately=True)
                    return True
                return False

        if event_type == "mouse_move":
            camera, rect = self._current_camera_and_rect()
            if rect is None:
                return False
            if self.dragging:
                self._update_drag_from_cursor(self._cursor_global)
                self._update_overlay()
                return True
            lx, ly = _local_cursor(self._cursor_global, rect)
            hit = self._hit_test_key(lx, ly, camera, rect)
            if hit != self.hovered_key:
                self.hovered_key = hit
                self._update_overlay()
            return False

        if event_type == "mouse_release":
            if payload.get("button") == "left" and self.dragging:
                self._finish_drag(revert=False)
                self._update_overlay(repaint_immediately=True)
                return True
            return False

        return False


def active_motion_path_tool():
    return _ACTIVE_MOTION_PATH


def stop_active_motion_path_tool(commit=False):
    global _ACTIVE_MOTION_PATH
    controller = _ACTIVE_MOTION_PATH
    _ACTIVE_MOTION_PATH = None
    if controller is not None:
        if commit and controller.dragging:
            controller._finish_drag(revert=False)
        controller.cancel()


def toggle_motion_path_time_offset(context, surface, manager=None):
    global _ACTIVE_MOTION_PATH
    if _ACTIVE_MOTION_PATH is not None and _ACTIVE_MOTION_PATH.active:
        stop_active_motion_path_tool(commit=False)
        return None
    controller = MotionPathTimeOffsetController(
        context, surface, manager=manager
    )
    if controller.start():
        _ACTIVE_MOTION_PATH = controller
        return controller
    return None
