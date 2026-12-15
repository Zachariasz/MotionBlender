"""Rotation Motion Path controller: passive 3D overlay + Grab/Smooth ribbon editing."""

from __future__ import absolute_import

import math
import time

from ..fcurves.contact_lock import _read_world_mat3_and_pos
from ..fcurves.feather import frame_ticks_for_context
from ..motion_path.math_ops import (
    MotionPathAxisConstraint,
    _in_time_bounds,
    compute_3d_grab_world_delta,
    time_window_bounds,
)
from ..motion_path.trajectory import (
    capture_camera_state,
    current_local_time_ticks,
    is_plausible_viewport_rect,
    local_cursor_in_rect,
    reacquire_viewer_surface,
    resolve_viewer_surface_and_rect,
    valid_widget,
)
from ..object_transforms.targets import (
    _camera_view_proj_values,
    _project_ndc,
    camera_axes,
    current_camera,
    inverse_view_proj,
    viewport_rect,
)
from .editing import RotationEditTarget
from .math_ops import (
    angular_speed_color,
    axis_angle_mat3,
    capture_ribbon_brush_weights,
    clamp,
    compute_rotation_geometry,
    compute_rotation_smooth_step,
    find_glitch_peak_indices,
    find_nearest_sample_index,
    geodesic_angle_deg,
    glitch_severity_color,
    mat3_mul,
    mat3_mul_vec,
    orthonormalize_mat3,
    swing_delta_mat3,
    vec_add,
    vec_len,
    vec_scale,
    vec_sub,
)
from .overlay import (
    RotationPathControlBar,
    RotationPathOverlayWidget,
    sweep_stale_rotation_path_widgets,
)
from .sampling import (
    MAX_ROTATION_TARGETS,
    _is_valid_sdk_object,
    discover_rotation_models,
    model_curves_signature,
    sample_rotation_tracks,
)
from .settings import (
    FALLOFF_LABELS,
    GLITCH_THRESHOLD_PRESETS,
    SUPPORTED_AIM_AXES,
    SUPPORTED_COLOR_MODES,
    SUPPORTED_DISPLAY_MODES,
    SUPPORTED_EDIT_MODES,
    SUPPORTED_FALLOFFS,
    SUPPORTED_SPACE_MODES,
    validate_rotation_path_settings,
)


_ACTIVE_CONTROLLER = None

FAST_REPROJECT_MS = 16
RESAMPLE_DEBOUNCE_MS = 110
LIVE_DRIFT_DEG_THRESHOLD = 0.25
LIVE_DRIFT_POS_THRESHOLD = 0.05
WINDOW_CYCLE_PRESETS = (15, 30, 60, None)  # None = Full
RADIUS_STEPS = (0.35, 0.5, 0.75, 1.0, 1.35, 1.75, 2.5, 3.5)

MIN_BRUSH_RADIUS_PX = 15
MAX_BRUSH_RADIUS_PX = 400
BRUSH_RADIUS_STEP_PX = 6
STRENGTH_STEP = 0.05
TWIST_DEG_PER_PX = 0.45
MIN_SMOOTH_STEP_PX = 2.0
MIN_SMOOTH_INTERVAL_S = 0.025

GRAB_HOVER_COLOR = (255, 175, 75, 235)
GRAB_DRAG_COLOR = (255, 125, 50, 245)
SMOOTH_HOVER_COLOR = (95, 205, 255, 235)
SMOOTH_PAINT_COLOR = (90, 235, 145, 245)


def _qt_core():
    try:
        from PySide6 import QtCore
    except ImportError:
        from PySide2 import QtCore
    return QtCore


def _qt_widgets():
    try:
        from PySide6 import QtWidgets
    except ImportError:
        from PySide2 import QtWidgets
    return QtWidgets


def _qt_enum(container, group_name, value_name):
    group = getattr(container, group_name, container)
    return getattr(group, value_name)


def _event_type_value(QtCore, name):
    qevent = QtCore.QEvent
    group = getattr(qevent, "Type", qevent)
    val = getattr(qevent, name, None)
    if val is None:
        val = getattr(group, name, None)
    return val


def _any_qt_mouse_button_down():
    try:
        QtCore = _qt_core()
        QtWidgets = _qt_widgets()
        btns = QtWidgets.QApplication.mouseButtons()
        no_btn = _qt_enum(QtCore.Qt, "MouseButton", "NoButton")
        return btns != no_btn
    except Exception:
        return False


def _project_point_local(pt_3d, vp_values, rw, rh):
    if pt_3d is None or vp_values is None or rw <= 0.0 or rh <= 0.0:
        return None
    ndc = _project_ndc(pt_3d, vp_values)
    if ndc is None:
        return None
    nx, ny = ndc[0], ndc[1]
    if not (math.isfinite(nx) and math.isfinite(ny)):
        return None
    if abs(nx) > 15.0 or abs(ny) > 15.0:
        return None
    sx = (nx + 1.0) * 0.5 * rw
    sy = (1.0 - ny) * 0.5 * rh
    return (sx, sy)


def _project_list(points_3d, vp_values, rw, rh):
    return [_project_point_local(pt, vp_values, rw, rh) for pt in points_3d]


def _split_polylines(screen_pts, mask=None):
    segments = []
    cur = []
    for idx, pt in enumerate(screen_pts):
        ok = True if mask is None else bool(mask[idx])
        if pt is None or not ok:
            if len(cur) >= 2:
                segments.append(tuple(cur))
            cur = []
            continue
        cur.append(pt)
    if len(cur) >= 2:
        segments.append(tuple(cur))
    return tuple(segments)


def build_rotation_overlay_payload(
    tracks,
    settings,
    vp_values,
    rect,
    current_ticks=None,
):
    """Build 2D projected paint descriptors for all cached rotation tracks."""
    if not tracks or vp_values is None or rect is None:
        return ()
    rw = float(rect[2])
    rh = float(rect[3])
    if rw <= 1.0 or rh <= 1.0:
        return ()

    display_mode = settings.get("display_mode", "ribbon")
    space_mode = settings.get("space_mode", "world")
    aim_axis = settings.get("aim_axis", "auto")
    radius_scale = float(settings.get("radius_scale", 1.0))
    ribbon_width_ratio = float(settings.get("ribbon_width_ratio", 0.22))
    window_enabled = bool(settings.get("window_enabled", True))
    window_frames = int(settings.get("window_frames", 30))
    triad_step = max(1, int(settings.get("triad_step", 4)))
    triads_on_keys_only = bool(settings.get("triads_on_keys_only", False))
    color_mode = settings.get("color_mode", "track")
    glitch_thresh = float(settings.get("glitch_threshold_deg", 8.0))
    show_key_markers = bool(settings.get("show_key_markers", True))
    show_frame_numbers = bool(settings.get("show_frame_numbers", False))

    payload = []
    for track in tracks:
        count = len(track.sample_times)
        if count == 0:
            continue

        cur_idx = find_nearest_sample_index(track.sample_times, current_ticks)
        aim_u, up_u, arm_len = track.aim_and_up(
            aim_axis=aim_axis,
            radius_scale=radius_scale,
        )
        geom = compute_rotation_geometry(
            track.world_positions,
            track.world_rotations,
            parent_rotations=track.parent_rotations,
            space_mode=space_mode,
            current_index=cur_idx,
            aim_vec=aim_u,
            up_vec=up_u,
            length=arm_len,
            ribbon_width_ratio=ribbon_width_ratio,
            sample_times=track.sample_times,
            frame_ticks=track.frame_ticks,
            local_eulers=getattr(track, "local_eulers", None),
        )

        if window_enabled and current_ticks is not None:
            half_ticks = int(window_frames) * int(track.frame_ticks)
            lo_t = int(current_ticks) - half_ticks
            hi_t = int(current_ticks) + half_ticks
            loop_period = getattr(track, "loop_period", None)
            in_mask = [
                _in_time_bounds(t, (lo_t, hi_t), loop_period=loop_period)
                for t in track.sample_times
            ]
            dim_mask = [not flag for flag in in_mask]
            for i in range(count):
                if in_mask[i]:
                    if i > 0:
                        dim_mask[i - 1] = True
                    if i + 1 < count:
                        dim_mask[i + 1] = True
        else:
            in_mask = [True] * count
            dim_mask = [False] * count

        tip_2d = _project_list(geom["tip_points"], vp_values, rw, rh)
        anchor_now_2d = _project_point_local(
            geom["anchors"][cur_idx], vp_values, rw, rh
        )
        dim_segments = _split_polylines(tip_2d, dim_mask) if any(dim_mask) else ()

        speeds = geom["angular_speeds_deg"]
        peak_speed = max(speeds) if speeds else 0.0
        speed_ref = max(8.0, min(35.0, peak_speed))
        glitch_seg_scores = geom.get("glitch_segment_scores_deg", ())

        colored_tip_segments = []
        active_tip_polylines = ()
        if display_mode in ("ribbon", "triads", "ribbon_triads"):
            if color_mode == "angular_speed":
                for i in range(count - 1):
                    if not (in_mask[i] and in_mask[i + 1]):
                        continue
                    p0 = tip_2d[i]
                    p1 = tip_2d[i + 1]
                    if p0 is None or p1 is None:
                        continue
                    seg_rgba = angular_speed_color(speeds[i], speed_ref, alpha=240)
                    width = 2.8 if speeds[i] >= speed_ref * 0.65 else 2.2
                    colored_tip_segments.append((p0, p1, seg_rgba, width))
            elif color_mode == "glitch":
                for i in range(count - 1):
                    if not (in_mask[i] and in_mask[i + 1]):
                        continue
                    p0 = tip_2d[i]
                    p1 = tip_2d[i + 1]
                    if p0 is None or p1 is None:
                        continue
                    score = (
                        glitch_seg_scores[i]
                        if i < len(glitch_seg_scores)
                        else 0.0
                    )
                    sev = clamp(score / max(1.0, glitch_thresh), 0.0, 2.0)
                    alpha = int(round(155 + 95 * min(1.0, sev)))
                    seg_rgba = glitch_severity_color(
                        score, glitch_thresh, alpha=alpha
                    )
                    if score >= glitch_thresh:
                        width = 3.4
                    elif score >= glitch_thresh * 0.5:
                        width = 2.5
                    else:
                        width = 1.8
                    colored_tip_segments.append((p0, p1, seg_rgba, width))
            else:
                active_tip_polylines = _split_polylines(tip_2d, in_mask)
                for i in range(count - 1):
                    if not (in_mask[i] and in_mask[i + 1]):
                        continue
                    p0 = tip_2d[i]
                    p1 = tip_2d[i + 1]
                    if p0 is not None and p1 is not None:
                        colored_tip_segments.append((p0, p1, track.color, 2.2))

        ribbon_quads = []
        ribbon_edge_a_segments = ()
        ribbon_edge_b_segments = ()
        ribbon_fins = []
        cur_wing_a = None
        cur_wing_b = None
        if display_mode in ("ribbon", "ribbon_triads"):
            left_src = geom["ribbon_left"]
            right_src = geom["ribbon_right"]
            left_2d = [
                _project_point_local(left_src[i], vp_values, rw, rh)
                if (in_mask[i] or i == cur_idx)
                else None
                for i in range(count)
            ]
            right_2d = [
                _project_point_local(right_src[i], vp_values, rw, rh)
                if (in_mask[i] or i == cur_idx)
                else None
                for i in range(count)
            ]
            cur_wing_a = left_2d[cur_idx]
            cur_wing_b = right_2d[cur_idx]

            ribbon_edge_a_segments = _split_polylines(left_2d, in_mask)
            ribbon_edge_b_segments = _split_polylines(right_2d, in_mask)

            fin_stride = max(1, count // 60)
            for i in range(count - 1):
                if not (in_mask[i] and in_mask[i + 1]):
                    continue
                l0, r0 = left_2d[i], right_2d[i]
                l1, r1 = left_2d[i + 1], right_2d[i + 1]
                if l0 is None or r0 is None or l1 is None or r1 is None:
                    continue
                base_alpha = 72
                if window_enabled and window_frames > 0:
                    dist_f = abs(i - cur_idx)
                    fade = clamp(
                        1.0 - float(dist_f) / float(max(1, window_frames + 4)),
                        0.25,
                        1.0,
                    )
                    base_alpha = int(round(88 * fade))
                if color_mode == "angular_speed":
                    q_rgba = angular_speed_color(speeds[i], speed_ref, alpha=base_alpha)
                elif color_mode == "glitch":
                    score = (
                        glitch_seg_scores[i]
                        if i < len(glitch_seg_scores)
                        else 0.0
                    )
                    sev = clamp(score / max(1.0, glitch_thresh), 0.0, 2.0)
                    if score >= glitch_thresh:
                        quad_alpha = int(
                            round(115 + 40 * min(1.0, sev - 1.0))
                        )
                    elif score >= glitch_thresh * 0.35:
                        u = (score - glitch_thresh * 0.35) / max(
                            1e-6, glitch_thresh * 0.65
                        )
                        quad_alpha = int(round(42 + 65 * clamp(u, 0.0, 1.0)))
                    else:
                        quad_alpha = max(24, int(round(base_alpha * 0.45)))
                    q_rgba = glitch_severity_color(
                        score, glitch_thresh, alpha=quad_alpha
                    )
                else:
                    q_rgba = (
                        track.color[0],
                        track.color[1],
                        track.color[2],
                        base_alpha,
                    )
                ribbon_quads.append(((l0, r0, r1, l1), q_rgba))

                if i % fin_stride == 0:
                    ribbon_fins.append((l0, r0, q_rgba))

        triads_2d = []
        key_time_set = set(track.key_times)
        if display_mode in ("triads", "ribbon_triads"):
            for i, (_org, ex, ey, ez) in enumerate(geom["triads"]):
                if not in_mask[i]:
                    continue
                is_cur = i == cur_idx
                if not is_cur:
                    if triads_on_keys_only:
                        if track.sample_times[i] not in key_time_set:
                            continue
                    elif i % triad_step != 0:
                        continue
                p_org = tip_2d[i]
                if p_org is None:
                    continue
                triads_2d.append(
                    (
                        p_org,
                        _project_point_local(ex, vp_values, rw, rh),
                        _project_point_local(ey, vp_values, rw, rh),
                        _project_point_local(ez, vp_values, rw, rh),
                        is_cur,
                    )
                )

        axis_trail_segments = {}
        axis_glitch_segments = []
        axis_pts_2d = {}
        current_axis_tips = {}
        if display_mode == "xyz_trails":
            has_dim = any(dim_mask)
            for axis_key in ("x", "y", "z"):
                trail_src = geom["axis_trails"][axis_key]
                pts_2d = [
                    _project_point_local(trail_src[i], vp_values, rw, rh)
                    if (in_mask[i] or (has_dim and dim_mask[i]) or i == cur_idx)
                    else None
                    for i in range(count)
                ]
                axis_pts_2d[axis_key] = pts_2d
                axis_trail_segments[axis_key] = _split_polylines(pts_2d, in_mask)
                if has_dim:
                    axis_trail_segments[axis_key + "_dim"] = _split_polylines(
                        pts_2d, dim_mask
                    )
                current_axis_tips[axis_key] = pts_2d[cur_idx]
                if color_mode == "glitch":
                    for i in range(count - 1):
                        if not (in_mask[i] and in_mask[i + 1]):
                            continue
                        score = (
                            glitch_seg_scores[i]
                            if i < len(glitch_seg_scores)
                            else 0.0
                        )
                        if score < glitch_thresh * 0.5:
                            continue
                        p0 = pts_2d[i]
                        p1 = pts_2d[i + 1]
                        if p0 is None or p1 is None:
                            continue
                        seg_rgba = glitch_severity_color(
                            score, glitch_thresh, alpha=245
                        )
                        width = 3.3 if score >= glitch_thresh else 2.5
                        axis_glitch_segments.append((p0, p1, seg_rgba, width))

        glitch_markers = []
        if color_mode == "glitch" and glitch_seg_scores:
            peaks = find_glitch_peak_indices(
                glitch_seg_scores, threshold_deg=glitch_thresh
            )
            for p_idx, p_score in peaks:
                if p_idx < 0 or p_idx >= count or not in_mask[p_idx]:
                    continue
                if display_mode == "xyz_trails":
                    best_axis = "x"
                    best_disp = -1.0
                    prev_idx = max(0, p_idx - 1)
                    for axis_key in ("x", "y", "z"):
                        pts_3d = geom["axis_trails"][axis_key]
                        disp = vec_len(vec_sub(pts_3d[p_idx], pts_3d[prev_idx]))
                        if disp > best_disp:
                            best_disp = disp
                            best_axis = axis_key
                    pt = axis_pts_2d.get(best_axis, (None,) * count)[p_idx]
                else:
                    pt = tip_2d[p_idx]
                if pt is None:
                    continue
                sev = clamp(p_score / max(1.0, glitch_thresh), 1.0, 2.5)
                glitch_markers.append(
                    (
                        pt[0],
                        pt[1],
                        sev,
                        track.sample_frames[p_idx],
                        round(float(p_score), 1),
                    )
                )

        key_points = []
        if show_key_markers and track.key_times and display_mode != "xyz_trails":
            seen_idx = set()
            for kt in track.key_times:
                k_idx = find_nearest_sample_index(track.sample_times, kt)
                if k_idx in seen_idx or not in_mask[k_idx]:
                    continue
                if abs(track.sample_times[k_idx] - kt) <= track.frame_ticks:
                    pt = tip_2d[k_idx]
                    if pt is not None:
                        key_points.append(pt)
                        seen_idx.add(k_idx)

        frame_labels = []
        if show_frame_numbers and display_mode != "xyz_trails":
            last_xy = None
            label_step = max(triad_step, 5)
            for i in range(0, count, label_step):
                if not in_mask[i]:
                    continue
                pt = tip_2d[i]
                if pt is None:
                    continue
                if last_xy is not None:
                    dx = pt[0] - last_xy[0]
                    dy = pt[1] - last_xy[1]
                    if dx * dx + dy * dy < 900.0:
                        continue
                frame_labels.append((pt[0], pt[1], track.sample_frames[i]))
                last_xy = pt

        payload.append(
            {
                "label": track.label,
                "display_mode": display_mode,
                "space_mode": space_mode,
                "color_mode": color_mode,
                "color": track.color,
                "anchor_now": anchor_now_2d,
                "current_tip": tip_2d[cur_idx],
                "current_wing_a": cur_wing_a,
                "current_wing_b": cur_wing_b,
                "dim_segments": dim_segments,
                "active_tip_polylines": active_tip_polylines,
                "colored_tip_segments": tuple(colored_tip_segments),
                "ribbon_quads": tuple(ribbon_quads),
                "ribbon_edge_a_segments": ribbon_edge_a_segments,
                "ribbon_edge_b_segments": ribbon_edge_b_segments,
                "ribbon_fins": tuple(ribbon_fins),
                "triads": tuple(triads_2d),
                "axis_trail_segments": axis_trail_segments,
                "axis_glitch_segments": tuple(axis_glitch_segments),
                "current_axis_tips": current_axis_tips,
                "glitch_markers": tuple(glitch_markers),
                "key_points": tuple(key_points),
                "frame_labels": tuple(frame_labels),
            }
        )
    return tuple(payload)


class RotationPathController(object):
    """3D Rotation Motion Path visualization + Grab/Smooth ribbon editing."""

    handles_wheel = True
    wheel_requires_shift = True

    def __init__(self, context, surface=None, manager=None):
        self.context = context
        self.surface = surface
        self.manager = manager
        self.active = False

        self.settings = validate_rotation_path_settings()
        self.edit_mode = "view"  # "view" | "grab" | "smooth"
        self.pinned = False
        self._pinned_models = ()
        self._tracked_models = ()
        self.tracks = ()
        self._edit_targets = ()

        self.invocation = {
            "operation": "rotation_motion_path",
            "domain": "viewer",
            "ui_context": "viewer",
            "surface": surface,
        }

        self._overlay = None
        self._control_bar = None
        self._overlay_rect = None
        self._observer_attached = False
        self._time_observer_attached = False
        self._tick_timer = None
        self._resample_timer = None
        self._last_view_sig = None
        self._last_take_id = None
        self._last_selection_sig = None
        self._last_curves_sig = None
        self._app_active = True
        self._last_drift_check = 0.0

        # Edit brush / input state
        self._input_claimed = False
        self._cursor_claimed = False
        self._cursor_global = (0.0, 0.0)
        self._shift_down = False
        self._native_drag_active = False
        self._native_drag_button = None
        self._pending_right_exit = False
        self._suppress_next_right_release = False
        self.axis_constraint = MotionPathAxisConstraint()

        self._camera = None
        self._view_proj = None
        self._inv_view_proj = None
        self._view_depth = [0.0, 0.0, -1.0]
        self._last_payload = ()
        self._track_revision = 0
        self._cached_tips_world = {}  # track -> tuple of (x, y, z)
        self._cached_tips_screen = {}  # track -> list of (sx, sy) | None

        self._stroking = False
        self._stroke_undo = None
        self._stroke_snapshots = {}
        self._stroke_weights = {}  # edit_target -> {sample_idx: weight}
        self._stroke_orig_tips = {}  # edit_target -> tuple of (x, y, z)
        self._stroke_orig_rots = {}  # edit_target -> tuple of mat3
        self._stroke_anchor_world = None
        self._stroke_start_cursor = None
        self._stroke_last_cursor = None
        self._stroke_accum_dx = 0.0
        self._stroke_accum_dy = 0.0
        self._last_smooth_cursor = None
        self._last_smooth_time = 0.0
        self._status_notice = ""
        self._loop_pin_endpoints = True

    def _load_settings(self):
        raw = None
        if self.manager is not None and hasattr(
            self.manager, "rotation_path_settings"
        ):
            try:
                raw = self.manager.rotation_path_settings()
            except Exception:
                raw = None
        if not raw:
            raw = getattr(self.context, "rotation_path_settings", None)
        try:
            self.settings = validate_rotation_path_settings(raw)
        except Exception:
            self.settings = validate_rotation_path_settings()

    def _persist_settings(self):
        if self.manager is not None and hasattr(
            self.manager, "update_rotation_path_settings"
        ):
            try:
                self.manager.update_rotation_path_settings(dict(self.settings))
            except Exception:
                pass

    def _take_identity(self):
        take = getattr(self.context, "current_take", None)
        if take is None:
            system = getattr(self.context, "system", None)
            take = getattr(system, "CurrentTake", None) if system is not None else None
        if take is None:
            return None
        try:
            name = str(getattr(take, "Name", ""))
            layer = int(take.GetCurrentLayer())
            return (name, layer)
        except Exception:
            return str(getattr(take, "Name", ""))

    def _selection_signature(self, models):
        sig = []
        for m in models:
            try:
                sig.append(str(getattr(m, "LongName", "") or getattr(m, "Name", "")))
            except Exception:
                sig.append("")
        return tuple(sig)

    def _is_interaction_busy(self):
        if self._stroking or _any_qt_mouse_button_down():
            return True
        try:
            interactions = getattr(self.context, "interactions", None)
            if (
                interactions is not None
                and getattr(interactions, "active", None) is not None
            ):
                return True
        except Exception:
            pass
        try:
            player = getattr(self.context, "player_control", None)
            if player is not None and bool(getattr(player, "IsPlaying", False)):
                return True
        except Exception:
            pass
        return False

    def _parent_window_for_surface(self, surface):
        if valid_widget(surface):
            try:
                win = surface.window()
                if valid_widget(win):
                    return win
            except Exception:
                pass
        try:
            QtWidgets = _qt_widgets()
            app = QtWidgets.QApplication.instance()
            if app is not None:
                win = app.activeWindow()
                if valid_widget(win):
                    return win
                best = None
                best_area = -1
                for top in app.topLevelWidgets():
                    if not valid_widget(top) or not top.isVisible():
                        continue
                    if isinstance(top, QtWidgets.QMainWindow):
                        return top
                    area = int(top.width()) * int(top.height())
                    if area > best_area:
                        best_area = area
                        best = top
                if best is not None:
                    return best
        except Exception:
            pass
        return None

    def _is_application_active(self):
        try:
            QtCore = _qt_core()
            QtWidgets = _qt_widgets()
            app = QtWidgets.QApplication.instance()
            if app is None:
                return True
            state_fn = getattr(app, "applicationState", None)
            if callable(state_fn):
                active_enum = _qt_enum(
                    QtCore.Qt, "ApplicationState", "ApplicationActive"
                )
                return state_fn() == active_enum
        except Exception:
            pass
        return True

    def _sync_app_visibility(self):
        active_now = self._is_application_active()
        if active_now != self._app_active:
            self._app_active = active_now
            if active_now:
                if self._overlay is not None:
                    self._overlay.show()
                if self._control_bar is not None:
                    self._control_bar.show()
            else:
                if self._overlay is not None:
                    self._overlay.hide()
                if self._control_bar is not None:
                    self._control_bar.hide()
        return self._app_active

    def _ensure_surface(self):
        if valid_widget(self.surface):
            return self.surface
        reacquired = reacquire_viewer_surface(self.context)
        if valid_widget(reacquired):
            self.surface = reacquired
            self.invocation["surface"] = reacquired
            if self._input_claimed:
                try:
                    self.context.input.rebind_surface(self, reacquired)
                except Exception:
                    pass
            return reacquired
        return None

    def start(self):
        if self.active:
            return True
        self._load_settings()

        surface, rect, _camera = resolve_viewer_surface_and_rect(
            self.context,
            {"surface": self.surface},
        )
        if valid_widget(surface):
            self.surface = surface
            self.invocation["surface"] = surface
        if rect is None:
            return False
        self._overlay_rect = tuple(int(v) for v in rect)

        sweep_stale_rotation_path_widgets()
        self._app_active = self._is_application_active()
        parent_win = self._parent_window_for_surface(self.surface)
        self._overlay = RotationPathOverlayWidget(parent_window=parent_win)
        self._overlay.set_rect(self._overlay_rect)
        if self._app_active:
            self._overlay.show()

        self._control_bar = RotationPathControlBar(
            callbacks={
                "cycle_edit": self.cycle_edit_mode,
                "toggle_grab_mode": self.toggle_grab_mode,
                "toggle_loop_pin": self.toggle_loop_pin_endpoints,
                "cycle_mode": self.cycle_display_mode,
                "cycle_space": self.cycle_space_mode,
                "cycle_aim": self.cycle_aim_axis,
                "toggle_color": self.cycle_color_mode,
                "cycle_glitch_thresh": self.cycle_glitch_threshold,
                "cycle_window": self.cycle_window_preset,
                "radius_down": self.decrease_radius,
                "radius_up": self.increase_radius,
                "toggle_pin": self.toggle_pin,
                "refresh": self.force_resample,
                "close": self.stop,
            },
            parent_window=parent_win,
        )
        self._control_bar.position_in_rect(self._overlay_rect)
        if self._app_active:
            self._control_bar.show()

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
        self.force_resample()
        return True

    def stop(self):
        global _ACTIVE_CONTROLLER
        if _ACTIVE_CONTROLLER is self:
            _ACTIVE_CONTROLLER = None
        if not self.active and self._overlay is None and self._control_bar is None:
            return
        self._exit_edit_mode(commit=True)
        self.active = False
        self._stop_timers()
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
        if self._overlay is not None:
            self._overlay.destroy()
            self._overlay = None
        if self._control_bar is not None:
            self._control_bar.destroy()
            self._control_bar = None
        sweep_stale_rotation_path_widgets()
        self.tracks = ()
        self._tracked_models = ()
        self._pinned_models = ()
        self._edit_targets = ()
        self.pinned = False
        self._last_view_sig = None
        self._last_curves_sig = None

    def status(self):
        return {
            "active": bool(self.active),
            "edit_mode": str(self.edit_mode),
            "pinned": bool(self.pinned),
            "track_count": len(self.tracks),
            "tracks": tuple(t.label for t in self.tracks),
            "settings": dict(self.settings),
        }

    # --- Control bar actions ---

    def cycle_edit_mode(self):
        cur = str(self.edit_mode or "view").lower()
        idx = (
            SUPPORTED_EDIT_MODES.index(cur)
            if cur in SUPPORTED_EDIT_MODES
            else 0
        )
        nxt = SUPPORTED_EDIT_MODES[(idx + 1) % len(SUPPORTED_EDIT_MODES)]
        self.set_edit_mode(nxt)

    def toggle_grab_mode(self):
        cur = str(self.settings.get("grab_mode", "swing")).lower()
        self.settings["grab_mode"] = "twist" if cur != "twist" else "swing"
        self._persist_settings()
        self._sync_control_bar()
        self._reproject(force=True)

    def cycle_display_mode(self):
        cur = self.settings.get("display_mode", "ribbon")
        idx = (
            SUPPORTED_DISPLAY_MODES.index(cur)
            if cur in SUPPORTED_DISPLAY_MODES
            else 0
        )
        self.settings["display_mode"] = SUPPORTED_DISPLAY_MODES[
            (idx + 1) % len(SUPPORTED_DISPLAY_MODES)
        ]
        self._persist_settings()
        self._sync_control_bar()
        self._reproject(force=True)

    def cycle_space_mode(self):
        cur = self.settings.get("space_mode", "world")
        idx = (
            SUPPORTED_SPACE_MODES.index(cur)
            if cur in SUPPORTED_SPACE_MODES
            else 0
        )
        self.settings["space_mode"] = SUPPORTED_SPACE_MODES[
            (idx + 1) % len(SUPPORTED_SPACE_MODES)
        ]
        self._persist_settings()
        self._sync_control_bar()
        self._reproject(force=True)

    def cycle_aim_axis(self):
        cur = self.settings.get("aim_axis", "auto")
        idx = (
            SUPPORTED_AIM_AXES.index(cur) if cur in SUPPORTED_AIM_AXES else 0
        )
        self.settings["aim_axis"] = SUPPORTED_AIM_AXES[
            (idx + 1) % len(SUPPORTED_AIM_AXES)
        ]
        self._persist_settings()
        self._sync_control_bar()
        self._reproject(force=True)

    def cycle_color_mode(self):
        cur = self.settings.get("color_mode", "track")
        idx = (
            SUPPORTED_COLOR_MODES.index(cur)
            if cur in SUPPORTED_COLOR_MODES
            else 0
        )
        self.settings["color_mode"] = SUPPORTED_COLOR_MODES[
            (idx + 1) % len(SUPPORTED_COLOR_MODES)
        ]
        self._persist_settings()
        self._sync_control_bar()
        self._reproject(force=True)

    def toggle_color_mode(self):
        self.cycle_color_mode()

    def cycle_glitch_threshold(self):
        cur = float(self.settings.get("glitch_threshold_deg", 8.0))
        nxt = GLITCH_THRESHOLD_PRESETS[0]
        for preset in GLITCH_THRESHOLD_PRESETS:
            if preset > cur + 1e-4:
                nxt = preset
                break
        self.settings["glitch_threshold_deg"] = float(nxt)
        self._persist_settings()
        self._sync_control_bar()
        self._reproject(force=True)

    def cycle_window_preset(self):
        enabled = bool(self.settings.get("window_enabled", True))
        frames = int(settings_frames := self.settings.get("window_frames", 30))
        del settings_frames
        current_key = frames if enabled else None
        if current_key in WINDOW_CYCLE_PRESETS:
            nxt = WINDOW_CYCLE_PRESETS[
                (WINDOW_CYCLE_PRESETS.index(current_key) + 1)
                % len(WINDOW_CYCLE_PRESETS)
            ]
        else:
            nxt = WINDOW_CYCLE_PRESETS[0]
        if nxt is None:
            self.settings["window_enabled"] = False
        else:
            self.settings["window_enabled"] = True
            self.settings["window_frames"] = int(nxt)
        self._persist_settings()
        self._sync_control_bar()
        self._reproject(force=True)

    def decrease_radius(self):
        cur = float(self.settings.get("radius_scale", 1.0))
        lower = [v for v in RADIUS_STEPS if v < cur - 1e-4]
        self.settings["radius_scale"] = lower[-1] if lower else RADIUS_STEPS[0]
        self._persist_settings()
        self._reproject(force=True)

    def increase_radius(self):
        cur = float(self.settings.get("radius_scale", 1.0))
        higher = [v for v in RADIUS_STEPS if v > cur + 1e-4]
        self.settings["radius_scale"] = higher[0] if higher else RADIUS_STEPS[-1]
        self._persist_settings()
        self._reproject(force=True)

    def toggle_pin(self):
        if self.pinned:
            self.pinned = False
            self._pinned_models = ()
            self.force_resample()
        else:
            valid_current = tuple(
                m for m in self._tracked_models if _is_valid_sdk_object(m)
            )
            if not valid_current:
                valid_current = discover_rotation_models(
                    self.context, max_targets=MAX_ROTATION_TARGETS
                )
            if valid_current:
                self.pinned = True
                self._pinned_models = valid_current
                self._sync_control_bar()

    def _any_target_looped(self):
        if self._edit_targets:
            return any(bool(getattr(t, "is_looped", False)) for t in self._edit_targets)
        return any(bool(getattr(tr, "is_looped", False)) for tr in self.tracks)

    def _effective_pin_endpoints(self, target):
        if bool(getattr(target, "is_looped", False)):
            return bool(self._loop_pin_endpoints)
        return self.edit_mode == "smooth"

    def toggle_loop_pin_endpoints(self):
        self._loop_pin_endpoints = not self._loop_pin_endpoints
        self._sync_control_bar()
        self._update_brush_only()

    def set_settings(self, updates):
        merged = dict(self.settings)
        merged.update(dict(updates or {}))
        self.settings = validate_rotation_path_settings(merged)
        self._persist_settings()
        self._sync_control_bar()
        self._reproject(force=True)

    def force_resample(self):
        if not self.active:
            return ()
        if self.pinned:
            valid_pinned = tuple(
                m for m in self._pinned_models if _is_valid_sdk_object(m)
            )
            if not valid_pinned:
                self.pinned = False
                self._pinned_models = ()
        models = discover_rotation_models(
            self.context,
            pinned_models=self._pinned_models if self.pinned else None,
            max_targets=MAX_ROTATION_TARGETS,
        )
        if not models and not self.pinned:
            # Keep previously tracked valid models if the user clicked empty space
            preserved = tuple(
                m for m in self._tracked_models if _is_valid_sdk_object(m)
            )
            if preserved:
                models = preserved

        self._tracked_models = models
        self._last_take_id = self._take_identity()
        self._last_selection_sig = self._selection_signature(models)
        self._last_curves_sig = model_curves_signature(self.context, models)
        self.tracks = sample_rotation_tracks(self.context, models=models)
        self._track_revision += 1
        if self.edit_mode in ("grab", "smooth"):
            self._rebuild_edit_targets()
        self._sync_control_bar()
        self._reproject(force=True)
        return self.tracks

    # --- Edit Mode Lifecycle & Brush Input ---

    def _stop_other_modal_tools(self):
        try:
            interactions = getattr(self.context, "interactions", None)
            if (
                interactions is not None
                and getattr(interactions, "active", None) is not None
            ):
                interactions.cancel()
        except Exception:
            pass
        import sys

        for mod_name, fn_name in (
            ("mobu_tools_manager.fcurves.brush", "stop_active_brush"),
            ("mobu_tools_manager.fcurves.grab_brush", "stop_active_grab_brush"),
            ("mobu_tools_manager.motion_path.smooth_brush", "stop_active_motion_path_smooth_brush"),
            ("mobu_tools_manager.motion_path.grab_brush", "stop_active_motion_path_grab_brush"),
            ("mobu_tools_manager.motion_path.foot_pin", "stop_active_foot_pin"),
        ):
            mod = sys.modules.get(mod_name)
            if mod is None:
                continue
            try:
                fn = getattr(mod, fn_name, None)
                if callable(fn):
                    fn()
            except Exception:
                pass

    def _rebuild_edit_targets(self):
        targets = []
        for model, track in zip(self._tracked_models, self.tracks):
            if not _is_valid_sdk_object(model):
                continue
            targets.append(RotationEditTarget(self.context, model, track))
        self._edit_targets = tuple(targets)

    def set_edit_mode(self, mode):
        target_mode = str(mode or "view").strip().lower()
        if target_mode not in SUPPORTED_EDIT_MODES:
            target_mode = "view"
        if target_mode == "view":
            self._exit_edit_mode(commit=True)
            return True

        if not self.active:
            return False
        if not self.tracks:
            self.force_resample()
        if not self.tracks:
            self._status_notice = "Select a bone or effector first."
            self._reproject(force=True)
            return False

        was_view = self.edit_mode == "view"
        self._end_stroke(commit=True)
        if was_view:
            self._loop_pin_endpoints = True
        self._rebuild_edit_targets()
        self._status_notice = ""
        if not any(t.has_editable_keys() for t in self._edit_targets):
            self._status_notice = "No Lcl Rotation keys found on tracked bone."

        if not self._input_claimed:
            self._stop_other_modal_tools()
            surface = self._ensure_surface()
            try:
                self._cursor_global = self.context.input.cursor_position()
            except Exception:
                if self._overlay_rect is not None:
                    self._cursor_global = (
                        float(self._overlay_rect[0]) + float(self._overlay_rect[2]) * 0.5,
                        float(self._overlay_rect[1]) + float(self._overlay_rect[3]) * 0.5,
                    )
            try:
                self.context.input.claim(
                    self,
                    self.handle_input,
                    self._on_external_cancel,
                    surface,
                )
                self._input_claimed = True
            except Exception:
                self._input_claimed = False
            # Keep the normal OS pointer visible inside the brush circle so the
            # user can always see exact cursor position and click the control bar.
            self._cursor_claimed = False

        self.edit_mode = target_mode
        self._sync_control_bar()
        self._reproject(force=True)
        return True

    def _on_external_cancel(self):
        self._exit_edit_mode(commit=True)

    def _exit_edit_mode(self, commit=True):
        self._end_stroke(commit=commit)
        self._pending_right_exit = False
        self._suppress_next_right_release = False
        self._native_drag_active = False
        self._native_drag_button = None
        self.axis_constraint.reset()
        self._status_notice = ""
        if self._input_claimed:
            try:
                self.context.input.release(self)
            except Exception:
                pass
            self._input_claimed = False
        if self._cursor_claimed:
            try:
                self.context.overlays.release_cursor(self)
            except Exception:
                pass
            self._cursor_claimed = False
        self.edit_mode = "view"
        self._edit_targets = ()
        if self.active:
            self._sync_control_bar()
            self._reproject(force=True)

    def _payload_cursor(self, payload):
        pos = payload.get("cursor")
        if pos is None:
            pos = payload.get("global_pos")
        if pos is None:
            return None
        return (float(pos[0]), float(pos[1]))

    def _is_own_widget(self, obj):
        if obj is None:
            return False
        ovl_w = self._overlay.widget if self._overlay is not None else None
        bar_w = self._control_bar.widget if self._control_bar is not None else None
        if obj is ovl_w or obj is bar_w:
            return True
        if bar_w is not None:
            try:
                parent_fn = getattr(obj, "parent", None)
                if callable(parent_fn) and parent_fn() is bar_w:
                    return True
            except Exception:
                pass
        return False
    def _cursor_over_control_bar(self, global_pos):
        if self._control_bar is None or not self._control_bar.widget:
            return False
        if not valid_widget(self._control_bar.widget) or not self._control_bar.widget.isVisible():
            return False
        if global_pos is None:
            return False
        try:
            geom = self._control_bar.widget.geometry()
            gx, gy = float(global_pos[0]), float(global_pos[1])
            return bool(geom.contains(int(round(gx)), int(round(gy))))
        except Exception:
            return False

    def _cursor_in_overlay_rect(self, global_pos):
        if global_pos is None or self._overlay_rect is None:
            return True
        rx, ry, rw, rh = self._overlay_rect
        gx, gy = float(global_pos[0]), float(global_pos[1])
        return (rx <= gx <= (rx + rw)) and (ry <= gy <= (ry + rh))

    def should_pass_through(self, payload):
        event_type = payload.get("type")
        button = payload.get("button")
        raw_cursor = payload.get("cursor")
        if raw_cursor is None:
            raw_cursor = payload.get("global_pos")

        # Never swallow clicks meant for our floating control bar or panels outside the 3D Viewer (e.g. Timeline)!
        if not self._stroking and event_type in (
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
                    self._schedule_tick(FAST_REPROJECT_MS)
                elif event_type == "mouse_release" and self._native_drag_active:
                    self._native_drag_active = False
                    self._native_drag_button = None
                    self._schedule_tick(20)
                return True

        if event_type in ("key_press", "key_release"):
            key = str(payload.get("key") or "").upper()
            if key in ("SHIFT", "CONTROL", "ALT"):
                if key == "SHIFT":
                    self._shift_down = event_type == "key_press"
                    self._reproject(force=True)
                return True
            if not self._stroking:
                if payload.get("control") and not payload.get("alt") and key in ("Z", "Y"):
                    if event_type == "key_press":
                        self._schedule_resample(60)
                    return True
                if (
                    key in (" ", "SPACE")
                    and not payload.get("control")
                    and not payload.get("alt")
                    and not payload.get("shift")
                ):
                    self._schedule_tick(33)
                    return True
                if key in ("LEFT", "RIGHT", "UP", "DOWN"):
                    self._schedule_tick(33)
                    return True
                if (
                    key == "F"
                    and self.edit_mode == "smooth"
                    and not payload.get("control")
                    and not payload.get("alt")
                    and not payload.get("shift")
                ):
                    self._schedule_tick(60)
                    return True
                if (
                    key == "A"
                    and not payload.get("control")
                    and not payload.get("alt")
                    and not payload.get("shift")
                ):
                    self._schedule_tick(60)
                    return True
                if payload.get("keypad") and key in (
                    "0", "1", "3", "5", "7",
                    "N0", "N1", "N3", "N5", "N7",
                ):
                    self._schedule_tick(60)
                    return True

        if event_type in ("mouse_press", "mouse_move", "mouse_release"):
            if button == "middle" or self.context.input.mouse_button_down("middle"):
                if event_type == "mouse_press":
                    self._native_drag_active = True
                    self._native_drag_button = "middle"
                    self._schedule_tick(FAST_REPROJECT_MS)
                elif event_type == "mouse_release" and button == "middle":
                    self._native_drag_active = False
                    self._native_drag_button = None
                    self._schedule_tick(40)
                else:
                    self._schedule_tick(FAST_REPROJECT_MS)
                return True
            if (
                not self._stroking
                and event_type == "mouse_press"
                and button == "right"
                and payload.get("shift")
            ):
                self._native_drag_active = True
                self._native_drag_button = "right"
                self._schedule_tick(FAST_REPROJECT_MS)
                return True
            if not self._stroking and (
                payload.get("control") or payload.get("alt")
            ):
                if event_type == "mouse_press":
                    self._native_drag_active = True
                    self._native_drag_button = button
                    self._schedule_tick(FAST_REPROJECT_MS)
                elif event_type == "mouse_release":
                    self._native_drag_active = False
                    self._native_drag_button = None
                    self._schedule_tick(40)
                else:
                    self._schedule_tick(FAST_REPROJECT_MS)
                return True
            if self._native_drag_active:
                if event_type == "mouse_release" and (
                    self._native_drag_button is None
                    or button == self._native_drag_button
                ):
                    self._native_drag_active = False
                    self._native_drag_button = None
                    self._schedule_tick(40)
                else:
                    self._schedule_tick(FAST_REPROJECT_MS)
                return True

        if event_type == "wheel":
            if payload.get("control") or payload.get("alt") or not payload.get("shift"):
                self._schedule_tick(24)
                return True
        return False

    def _active_time_bounds(self, current_ticks):
        if not self.settings.get("window_enabled", True) or current_ticks is None:
            return None
        frame_ticks = frame_ticks_for_context(self.context)
        return time_window_bounds(
            current_ticks,
            frame_ticks,
            int(self.settings.get("window_frames", 30)),
        )

    def _begin_stroke(self):
        self._end_stroke(commit=True)
        self._reproject(force=True)
        if self._overlay_rect is None or not self._edit_targets:
            return False

        local_cursor = local_cursor_in_rect(
            self._cursor_global, self._overlay_rect
        )
        cur_ticks = current_local_time_ticks(self.context)
        time_bounds = self._active_time_bounds(cur_ticks)
        radius_px = int(self.settings.get("brush_radius_px", 75))
        falloff = str(self.settings.get("grab_falloff", "smooth"))
        lock_selected = bool(self.settings.get("lock_selected", False))
        is_smooth = self.edit_mode == "smooth"
        strength = (
            float(self.settings.get("smooth_strength", 0.35))
            if is_smooth
            else 1.0
        )

        weights_by_target = {}
        orig_tips_by_target = {}
        orig_rots_by_target = {}
        centroid_accum = [0.0, 0.0, 0.0]
        total_w = 0.0

        for target in self._edit_targets:
            if not target.has_editable_keys():
                continue
            track = target.track
            tips_w = self._cached_tips_world.get(track)
            tips_s = self._cached_tips_screen.get(track)
            if not tips_w or not tips_s:
                continue

            editable_set = set(target.editable_indices)
            locked = list(target.selected_mask) if lock_selected else [False] * len(track.sample_times)
            for idx in range(len(locked)):
                if idx not in editable_set:
                    locked[idx] = True

            weights, _hl, _cent = capture_ribbon_brush_weights(
                tips_w,
                tips_s,
                track.sample_times,
                locked,
                local_cursor,
                radius_px,
                strength=strength,
                falloff=("smooth" if is_smooth else falloff),
                time_bounds=time_bounds,
                pin_endpoints=self._effective_pin_endpoints(target),
                loop_period=target.loop_period,
                sync_loop_endpoints=bool(target.is_looped),
            )
            if not weights:
                continue
            weights_by_target[target] = weights
            orig_tips_by_target[target] = tips_w
            orig_rots_by_target[target] = tuple(track.world_rotations)
            for idx, w in weights.items():
                pt = tips_w[idx]
                centroid_accum[0] += float(pt[0]) * w
                centroid_accum[1] += float(pt[1]) * w
                centroid_accum[2] += float(pt[2]) * w
                total_w += w

        if not weights_by_target or total_w <= 1e-6:
            self._status_notice = "No editable rotation keys inside brush."
            return False

        self._status_notice = ""
        self._stroke_anchor_world = (
            centroid_accum[0] / total_w,
            centroid_accum[1] / total_w,
            centroid_accum[2] / total_w,
        )
        self._stroke_weights = weights_by_target
        self._stroke_orig_tips = orig_tips_by_target
        self._stroke_orig_rots = orig_rots_by_target
        self._stroke_start_cursor = (
            float(self._cursor_global[0]),
            float(self._cursor_global[1]),
        )
        self._stroke_last_cursor = self._stroke_start_cursor
        self._stroke_accum_dx = 0.0
        self._stroke_accum_dy = 0.0
        self._last_smooth_cursor = None
        self._last_smooth_time = 0.0
        if self._inv_view_proj is None and self._camera is not None:
            try:
                self._inv_view_proj = inverse_view_proj(self._camera)
            except Exception:
                self._inv_view_proj = None

        undo_label = (
            "Smooth Rotation Ribbon" if is_smooth else "Grab Rotation Ribbon"
        )
        self._stroke_undo = self.context.undo.begin(undo_label)
        self._stroke_snapshots = {}
        for target in weights_by_target:
            if target.property is not None:
                self._stroke_undo.add_property(target.property)
            self._stroke_snapshots[target] = target.capture_stroke_snapshot()
        self._stroking = True
        return True

    def _apply_grab_drag(self):
        if (
            not self._stroking
            or not self._stroke_weights
            or self._overlay_rect is None
            or self._stroke_start_cursor is None
            or self._stroke_anchor_world is None
        ):
            return False

        grab_mode = str(self.settings.get("grab_mode", "swing")).lower()
        auto_tangents = bool(self.settings.get("auto_tangents", True))
        aim_axis = self.settings.get("aim_axis", "auto")
        radius_scale = float(self.settings.get("radius_scale", 1.0))

        any_changed = False
        if grab_mode == "twist":
            twist_deg = float(self._stroke_accum_dx) * TWIST_DEG_PER_PX
            for target, weights in self._stroke_weights.items():
                track = target.track
                orig_rots = self._stroke_orig_rots[target]
                aim_u, _up_u, _arm_len = track.aim_and_up(
                    aim_axis=aim_axis, radius_scale=radius_scale
                )
                updates = {}
                for idx, w in weights.items():
                    r0 = orig_rots[idx]
                    aim_w = mat3_mul_vec(r0, aim_u)
                    delta = axis_angle_mat3(aim_w, twist_deg * float(w))
                    updates[idx] = mat3_mul(delta, r0)
                if target.apply_world_rotations(
                    updates, auto_tangents=auto_tangents
                ):
                    any_changed = True
        else:
            effective_cursor = (
                float(self._stroke_start_cursor[0]) + float(self._stroke_accum_dx),
                float(self._stroke_start_cursor[1]) + float(self._stroke_accum_dy),
            )
            world_delta = compute_3d_grab_world_delta(
                self._camera,
                self._overlay_rect,
                self._inv_view_proj,
                self._view_depth,
                self._stroke_anchor_world,
                self._stroke_start_cursor,
                effective_cursor,
                active_axes=self.axis_constraint.active_axes,
            )
            for target, weights in self._stroke_weights.items():
                track = target.track
                orig_tips = self._stroke_orig_tips[target]
                orig_rots = self._stroke_orig_rots[target]
                updates = {}
                for idx, w in weights.items():
                    pivot = track.world_positions[idx]
                    t0 = orig_tips[idx]
                    t1 = vec_add(t0, vec_scale(world_delta, w))
                    v0 = vec_sub(t0, pivot)
                    v1 = vec_sub(t1, pivot)
                    delta = swing_delta_mat3(v0, v1)
                    updates[idx] = mat3_mul(delta, orig_rots[idx])
                if target.apply_world_rotations(
                    updates, auto_tangents=auto_tangents
                ):
                    any_changed = True

        if any_changed:
            self._track_revision += 1
            try:
                self.context.evaluation.request_fcurve()
                self.context.evaluation.request()
            except Exception:
                pass
        return any_changed

    def _apply_smooth_step(self, global_cursor, force=False):
        if not self._stroking or self._overlay_rect is None:
            return False
        now = time.perf_counter()
        if not force and self._last_smooth_cursor is not None:
            dist = math.hypot(
                float(global_cursor[0]) - float(self._last_smooth_cursor[0]),
                float(global_cursor[1]) - float(self._last_smooth_cursor[1]),
            )
            if (
                dist < MIN_SMOOTH_STEP_PX
                and (now - self._last_smooth_time) < MIN_SMOOTH_INTERVAL_S
            ):
                return False
        self._last_smooth_cursor = (
            float(global_cursor[0]),
            float(global_cursor[1]),
        )
        self._last_smooth_time = now

        local_cursor = local_cursor_in_rect(global_cursor, self._overlay_rect)
        cur_ticks = current_local_time_ticks(self.context)
        time_bounds = self._active_time_bounds(cur_ticks)
        radius_px = int(self.settings.get("brush_radius_px", 75))
        base_str = float(self.settings.get("smooth_strength", 0.35))
        eff_str = base_str * (0.25 if self._shift_down else 1.0)
        lock_selected = bool(self.settings.get("lock_selected", False))
        auto_tangents = bool(self.settings.get("auto_tangents", True))

        any_changed = False
        for target in self._edit_targets:
            if not target.has_editable_keys():
                continue
            track = target.track
            tips_w = self._cached_tips_world.get(track)
            tips_s = self._cached_tips_screen.get(track)
            if not tips_w or not tips_s:
                continue

            editable_set = set(target.editable_indices)
            locked = (
                list(target.selected_mask)
                if lock_selected
                else [False] * len(track.sample_times)
            )
            for idx in range(len(locked)):
                if idx not in editable_set:
                    locked[idx] = True

            pin_ends = self._effective_pin_endpoints(target)
            weights, _hl, _cent = capture_ribbon_brush_weights(
                tips_w,
                tips_s,
                track.sample_times,
                locked,
                local_cursor,
                radius_px,
                strength=eff_str,
                falloff="smooth",
                time_bounds=time_bounds,
                pin_endpoints=pin_ends,
                loop_period=target.loop_period,
                sync_loop_endpoints=bool(target.is_looped),
            )
            if not weights:
                continue
            seam_next, seam_prev = target.seam_neighbor_indices()
            rot_updates = compute_rotation_smooth_step(
                track.world_rotations,
                weights,
                pin_endpoints=pin_ends,
                is_looped=bool(target.is_looped),
                loop_delta_quat=target.loop_delta_quat(track.world_rotations),
                sample_times=track.sample_times,
                seam_next_idx=seam_next,
                seam_prev_idx=seam_prev,
            )
            if rot_updates and target.apply_world_rotations(
                rot_updates, auto_tangents=auto_tangents
            ):
                any_changed = True

        if any_changed:
            self._track_revision += 1
            try:
                self.context.evaluation.request_fcurve()
                self.context.evaluation.request()
            except Exception:
                pass
        return any_changed

    def _end_stroke(self, commit=True):
        if not commit and self._stroke_snapshots:
            for target, snap in self._stroke_snapshots.items():
                target.restore_stroke_snapshot(snap)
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
        if commit and self._stroke_snapshots:
            try:
                self.context.evaluation.request_fcurve()
                self.context.evaluation.request()
            except Exception:
                pass
        self._stroking = False
        self._stroke_snapshots = {}
        self._stroke_weights = {}
        self._stroke_orig_tips = {}
        self._stroke_orig_rots = {}
        self._stroke_anchor_world = None
        self._stroke_start_cursor = None
        self._stroke_last_cursor = None
        self._stroke_accum_dx = 0.0
        self._stroke_accum_dy = 0.0
        self._last_smooth_cursor = None
        if self.active:
            self._last_curves_sig = model_curves_signature(
                self.context, self._tracked_models
            )
            self._reproject(force=True)

    def handle_input(self, payload):
        if not self.active or self.edit_mode == "view":
            return True
        event_type = payload.get("type")
        button = payload.get("button")
        cursor_pos = self._payload_cursor(payload)
        if cursor_pos is not None:
            self._cursor_global = cursor_pos
        self._shift_down = bool(payload.get("shift"))

        if event_type == "context_menu":
            return True

        if event_type == "mouse_press":
            if button == "left":
                self._pending_right_exit = False
                if self._begin_stroke():
                    if self.edit_mode == "smooth":
                        self._apply_smooth_step(self._cursor_global, force=True)
                    self._reproject(force=True)
                else:
                    self._update_brush_only()
                return True
            if button == "right":
                if self._stroking:
                    self._end_stroke(commit=False)
                    self._suppress_next_right_release = True
                else:
                    self._pending_right_exit = True
                return True
            return True

        if event_type == "mouse_move":
            if self._stroking:
                if self.edit_mode == "grab":
                    if self._stroke_last_cursor is None:
                        self._stroke_last_cursor = self._cursor_global
                    scale = 0.25 if self._shift_down else 1.0
                    dx = float(self._cursor_global[0]) - float(
                        self._stroke_last_cursor[0]
                    )
                    dy = float(self._cursor_global[1]) - float(
                        self._stroke_last_cursor[1]
                    )
                    self._stroke_accum_dx += dx * scale
                    self._stroke_accum_dy += dy * scale
                    self._stroke_last_cursor = self._cursor_global
                    if self._apply_grab_drag():
                        self._reproject(force=True)
                    else:
                        self._update_brush_only()
                else:
                    if self._apply_smooth_step(self._cursor_global, force=False):
                        self._reproject(force=True)
                    else:
                        self._update_brush_only()
            else:
                # Zero-cost hover path: update brush circle + highlights from cached screen pts!
                self._update_brush_only()
            return True

        if event_type == "mouse_release":
            if button == "left" and self._stroking:
                self._end_stroke(commit=True)
                return True
            if button == "right":
                if self._suppress_next_right_release:
                    self._suppress_next_right_release = False
                    self._pending_right_exit = False
                    self._arm_right_guard()
                    return True
                if self._pending_right_exit:
                    self._pending_right_exit = False
                    self._arm_right_guard()
                    self._exit_edit_mode(commit=True)
                    return True
            return True

        if event_type == "wheel":
            raw_delta = payload.get("wheel_delta")
            if raw_delta is None:
                raw_delta = payload.get("delta")
            delta = float(raw_delta or 0.0)
            if delta != 0.0 and self._shift_down:
                step = BRUSH_RADIUS_STEP_PX if delta > 0 else -BRUSH_RADIUS_STEP_PX
                cur = int(self.settings.get("brush_radius_px", 75))
                self.settings["brush_radius_px"] = int(
                    clamp(cur + step, MIN_BRUSH_RADIUS_PX, MAX_BRUSH_RADIUS_PX)
                )
                self._persist_settings()
                self._update_brush_only()
            return True

        if event_type == "key_press":
            key = str(payload.get("key") or "").upper()
            auto_repeat = bool(payload.get("auto_repeat"))
            alt_down = bool(payload.get("alt"))

            # Repeatable adjustment keys
            if key in ("[", "91", "BRACKETLEFT"):
                if alt_down:
                    self.decrease_radius()
                else:
                    cur = int(self.settings.get("brush_radius_px", 75))
                    self.settings["brush_radius_px"] = int(
                        clamp(
                            cur - BRUSH_RADIUS_STEP_PX,
                            MIN_BRUSH_RADIUS_PX,
                            MAX_BRUSH_RADIUS_PX,
                        )
                    )
                    self._persist_settings()
                    self._update_brush_only()
                return True
            if key in ("]", "93", "BRACKETRIGHT"):
                if alt_down:
                    self.increase_radius()
                else:
                    cur = int(self.settings.get("brush_radius_px", 75))
                    self.settings["brush_radius_px"] = int(
                        clamp(
                            cur + BRUSH_RADIUS_STEP_PX,
                            MIN_BRUSH_RADIUS_PX,
                            MAX_BRUSH_RADIUS_PX,
                        )
                    )
                    self._persist_settings()
                    self._update_brush_only()
                return True
            if key in ("-", "45", "MINUS") and self.edit_mode == "smooth":
                cur_s = float(self.settings.get("smooth_strength", 0.35))
                self.settings["smooth_strength"] = round(
                    clamp(cur_s - STRENGTH_STEP, 0.05, 1.0), 3
                )
                self._persist_settings()
                self._update_brush_only()
                return True
            if key in ("=", "+", "43", "61", "EQUAL") and self.edit_mode == "smooth":
                cur_s = float(self.settings.get("smooth_strength", 0.35))
                self.settings["smooth_strength"] = round(
                    clamp(cur_s + STRENGTH_STEP, 0.05, 1.0), 3
                )
                self._persist_settings()
                self._update_brush_only()
                return True
            if key in (",", "44", "<", "COMMA"):
                cur_w = int(self.settings.get("window_frames", 30))
                self.settings["window_frames"] = int(clamp(cur_w - 5, 5, 240))
                self.settings["window_enabled"] = True
                self._persist_settings()
                self._sync_control_bar()
                self._reproject(force=True)
                return True
            if key in (".", "46", ">", "PERIOD"):
                cur_w = int(self.settings.get("window_frames", 30))
                self.settings["window_frames"] = int(clamp(cur_w + 5, 5, 240))
                self.settings["window_enabled"] = True
                self._persist_settings()
                self._sync_control_bar()
                self._reproject(force=True)
                return True

            # Ignore key auto-repeat for toggles and mode transitions
            if auto_repeat:
                return True

            if key in ("ESCAPE", "ESC"):
                if self._stroking:
                    self._end_stroke(commit=False)
                else:
                    self._exit_edit_mode(commit=True)
                return True
            if key in ("ENTER", "RETURN"):
                self._exit_edit_mode(commit=True)
                return True
            if key == "TAB":
                nxt = "smooth" if self.edit_mode == "grab" else "grab"
                self.set_edit_mode(nxt)
                return True
            if key == "G" and not self._stroking:
                if self.edit_mode != "grab":
                    self.set_edit_mode("grab")
                return True
            if key == "S" and not self._stroking:
                if self.edit_mode != "smooth":
                    self.set_edit_mode("smooth")
                return True
            if key in ("M", "R") and self.edit_mode == "grab":
                self.toggle_grab_mode()
                if self._stroking:
                    self._apply_grab_drag()
                return True
            if key in ("X", "Y", "Z") and self.edit_mode == "grab":
                if self.axis_constraint.toggle(
                    key.lower(), exclude=bool(payload.get("shift"))
                ):
                    if self._stroking:
                        self._apply_grab_drag()
                    self._reproject(force=True)
                return True
            if key == "F" and self.edit_mode == "grab":
                cur_f = str(self.settings.get("grab_falloff", "smooth")).lower()
                idx = (
                    SUPPORTED_FALLOFFS.index(cur_f)
                    if cur_f in SUPPORTED_FALLOFFS
                    else 0
                )
                self.settings["grab_falloff"] = SUPPORTED_FALLOFFS[
                    (idx + 1) % len(SUPPORTED_FALLOFFS)
                ]
                self._persist_settings()
                self._update_brush_only()
                return True
            if key == "L":
                self.settings["lock_selected"] = not bool(
                    self.settings.get("lock_selected", False)
                )
                self._persist_settings()
                self._update_brush_only()
                return True
            if key == "T":
                self.settings["auto_tangents"] = not bool(
                    self.settings.get("auto_tangents", True)
                )
                self._persist_settings()
                self._update_brush_only()
                return True
            if key == "W":
                self.settings["window_enabled"] = not bool(
                    self.settings.get("window_enabled", True)
                )
                self._persist_settings()
                self._sync_control_bar()
                self._reproject(force=True)
                return True
            if key == "P" and not self._stroking:
                if payload.get("shift"):
                    self.toggle_pin()
                else:
                    self.toggle_loop_pin_endpoints()
                return True
            if key == "V":
                self.cycle_display_mode()
                return True
            if key == "C":
                self.toggle_color_mode()
                return True
            if key == "B":
                self.cycle_space_mode()
                return True
            if key == "N":
                self.cycle_aim_axis()
                return True
        return True

    def _arm_right_guard(self):
        try:
            guard = getattr(self.context.input, "arm_terminal_guard", None)
            if callable(guard):
                guard("right")
        except Exception:
            pass

    def _build_brush_state(self, current_ticks):
        if self.edit_mode not in ("grab", "smooth") or self._overlay_rect is None:
            return None
        local_x, local_y = local_cursor_in_rect(
            self._cursor_global, self._overlay_rect
        )
        radius_px = int(self.settings.get("brush_radius_px", 75))
        time_bounds = self._active_time_bounds(current_ticks)
        lock_selected = bool(self.settings.get("lock_selected", False))

        highlights = []
        if self._stroking:
            for target, weights in self._stroke_weights.items():
                tips_s = self._cached_tips_screen.get(target.track, ())
                for idx in weights:
                    if 0 <= idx < len(tips_s) and tips_s[idx] is not None:
                        highlights.append(tips_s[idx])
        else:
            for target in self._edit_targets:
                if not target.has_editable_keys():
                    continue
                track = target.track
                tips_w = self._cached_tips_world.get(track)
                tips_s = self._cached_tips_screen.get(track)
                if not tips_w or not tips_s:
                    continue
                editable_set = set(target.editable_indices)
                locked = (
                    list(target.selected_mask)
                    if lock_selected
                    else [False] * len(track.sample_times)
                )
                for idx in range(len(locked)):
                    if idx not in editable_set:
                        locked[idx] = True
                _w, hl, _c = capture_ribbon_brush_weights(
                    tips_w,
                    tips_s,
                    track.sample_times,
                    locked,
                    (local_x, local_y),
                    radius_px,
                    strength=1.0,
                    falloff="smooth",
                    time_bounds=time_bounds,
                    pin_endpoints=self._effective_pin_endpoints(target),
                    loop_period=target.loop_period,
                    sync_loop_endpoints=bool(target.is_looped),
                )
                if hl:
                    highlights.extend(hl)

        drag_line = None
        if self._stroking and self.edit_mode == "grab" and self._stroke_start_cursor is not None:
            p0 = local_cursor_in_rect(self._stroke_start_cursor, self._overlay_rect)
            drag_line = (p0, (float(local_x), float(local_y)))

        has_loop = self._any_target_looped()
        loop_hud = (
            (" | Loop:%s" % ("Pin" if self._loop_pin_endpoints else "Free"))
            if has_loop
            else ""
        )
        loop_hint = " | P:Ends" if has_loop else ""

        if self.edit_mode == "grab":
            circle_color = GRAB_DRAG_COLOR if self._stroking else GRAB_HOVER_COLOR
            grab_mode = str(self.settings.get("grab_mode", "swing")).lower()
            falloff_lbl = FALLOFF_LABELS.get(
                self.settings.get("grab_falloff", "smooth"), "Smooth"
            )
            axis_lbl = (
                "TWIST"
                if grab_mode == "twist"
                else self.axis_constraint.label
            )
            text = (
                "Ribbon Grab [%s] | R:%dpx | %s | %s | Lock:%s | Tan:%s%s"
                "  (Space:Play | M/R:Twist | X/Y/Z:Axis | F:Falloff%s | Tab/S:Smooth | V/B/C/Shift+P/N | Enter/Esc/RMB:View)"
                % (
                    "Twist" if grab_mode == "twist" else "Swing",
                    radius_px,
                    falloff_lbl,
                    axis_lbl,
                    "ON" if lock_selected else "OFF",
                    "ON" if self.settings.get("auto_tangents", True) else "OFF",
                    loop_hud,
                    loop_hint,
                )
            )
        else:
            circle_color = SMOOTH_PAINT_COLOR if self._stroking else SMOOTH_HOVER_COLOR
            eff_pct = int(
                round(
                    float(self.settings.get("smooth_strength", 0.35))
                    * (25.0 if self._shift_down else 100.0)
                )
            )
            text = (
                "Ribbon Smooth | R:%dpx | Str:%d%% | Lock:%s | Tan:%s%s"
                "  (Space:Play | [/] or Shift+Wheel:Size | -/=:Str%s | Tab/G:Grab | V/B/C/Shift+P/N | Enter/Esc/RMB:View)"
                % (
                    radius_px,
                    eff_pct,
                    "ON" if lock_selected else "OFF",
                    "ON" if self.settings.get("auto_tangents", True) else "OFF",
                    loop_hud,
                    loop_hint,
                )
            )

        if self._status_notice:
            text = "%s  —  %s" % (self._status_notice, text)

        return {
            "highlight_points": tuple(highlights),
            "drag_line": drag_line,
            "brush_circle": (float(local_x), float(local_y), float(radius_px), circle_color),
            "text": text,
        }

    # --- Event observation & coalesced scheduling ---

    def _stop_timers(self):
        for attr in ("_tick_timer", "_resample_timer"):
            timer = getattr(self, attr, None)
            if timer is not None:
                try:
                    timer.stop()
                    timer.deleteLater()
                except Exception:
                    pass
                setattr(self, attr, None)

    def _schedule_tick(self, delay_ms=FAST_REPROJECT_MS):
        if not self.active:
            return
        try:
            QtCore = _qt_core()
            if self._tick_timer is None:
                self._tick_timer = QtCore.QTimer()
                self._tick_timer.setSingleShot(True)
                self._tick_timer.timeout.connect(self._on_tick)
            if not self._tick_timer.isActive():
                self._tick_timer.start(int(delay_ms))
        except Exception:
            self._on_tick()

    def _schedule_resample(self, delay_ms=RESAMPLE_DEBOUNCE_MS):
        if not self.active:
            return
        try:
            QtCore = _qt_core()
            if self._resample_timer is None:
                self._resample_timer = QtCore.QTimer()
                self._resample_timer.setSingleShot(True)
                self._resample_timer.timeout.connect(self._on_debounced_resample)
            self._resample_timer.start(int(delay_ms))
        except Exception:
            self._on_debounced_resample()

    def _on_ui_event(self, obj, event):
        if not self.active:
            return False
        if self._is_own_widget(obj):
            return False
        try:
            QtCore = _qt_core()
            etype = event.type()
        except Exception:
            return False

        ev_deactivate = _event_type_value(QtCore, "ApplicationDeactivate")
        ev_activate = _event_type_value(QtCore, "ApplicationActivate")
        ev_win_activate = _event_type_value(QtCore, "WindowActivate")
        if etype == ev_deactivate:
            self._sync_app_visibility()
            return False
        if etype in (ev_activate, ev_win_activate):
            if self._sync_app_visibility():
                if self._overlay is not None:
                    self._overlay.raise_top()
                if self._control_bar is not None:
                    self._control_bar.raise_top()
                self._schedule_tick(32)
            return False

        if self._stroking:
            return False

        ev_release = _event_type_value(QtCore, "MouseButtonRelease")
        ev_move = _event_type_value(QtCore, "MouseMove")
        ev_wheel = _event_type_value(QtCore, "Wheel")
        ev_key_rel = _event_type_value(QtCore, "KeyRelease")
        ev_resize = _event_type_value(QtCore, "Resize")

        # Never thrash on idle bare mouse hover when no button is held!
        if etype == ev_move:
            if _any_qt_mouse_button_down():
                self._schedule_tick(24)
            return False
        if etype in (ev_wheel, ev_resize):
            self._schedule_tick(24)
        elif etype == ev_release:
            self._schedule_tick(24)
            self._schedule_resample(RESAMPLE_DEBOUNCE_MS)
        elif etype == ev_key_rel:
            self._schedule_tick(32)
            self._schedule_resample(RESAMPLE_DEBOUNCE_MS)
        return False

    def _on_time_changed(self, source=None):
        del source
        if not self.active or self._stroking:
            return
        if not self._sync_app_visibility():
            return
        before_sig = self._last_view_sig
        self._reproject(force=False)
        if self._last_view_sig == before_sig:
            self._schedule_tick(FAST_REPROJECT_MS)

    def _has_live_pose_drift(self, current_ticks):
        if not self.tracks or not self._tracked_models or current_ticks is None:
            return False
        cur_t = int(current_ticks)
        for model, track in zip(self._tracked_models, self.tracks):
            if not _is_valid_sdk_object(model):
                return True
            if not track.sample_times:
                continue
            idx = find_nearest_sample_index(track.sample_times, cur_t)
            # Only compare exact sampled frames to avoid false drift on sub-frames
            tol = max(2, int(track.frame_ticks) // 10)
            if abs(int(track.sample_times[idx]) - cur_t) > tol:
                continue
            m_mat, m_pos = _read_world_mat3_and_pos(model)
            if m_mat is None or m_pos is None:
                continue
            live_rot = orthonormalize_mat3(m_mat)
            cached_rot = track.world_rotations[idx]
            if geodesic_angle_deg(live_rot, cached_rot) > LIVE_DRIFT_DEG_THRESHOLD:
                return True
            cp = track.world_positions[idx]
            dx = float(m_pos[0]) - cp[0]
            dy = float(m_pos[1]) - cp[1]
            dz = float(m_pos[2]) - cp[2]
            if (dx * dx + dy * dy + dz * dz) > (
                LIVE_DRIFT_POS_THRESHOLD * LIVE_DRIFT_POS_THRESHOLD
            ):
                return True
        return False

    def _on_tick(self):
        if not self.active:
            return
        if not self._sync_app_visibility():
            return
        if self._stroking:
            return

        take_id = self._take_identity()
        if take_id != self._last_take_id and not self._is_interaction_busy():
            self.force_resample()
            return

        if not self._stroking:
            self._reproject(force=False)

        try:
            player = getattr(self.context, "player_control", None)
            if player is not None and bool(getattr(player, "IsPlaying", False)):
                self._schedule_tick(33)
        except Exception:
            pass

    def _on_debounced_resample(self):
        if not self.active or not self._sync_app_visibility():
            return
        if self._is_interaction_busy():
            self._schedule_resample(RESAMPLE_DEBOUNCE_MS)
            return

        take_id = self._take_identity()
        if take_id != self._last_take_id:
            self.force_resample()
            return

        if not self.pinned:
            models = discover_rotation_models(
                self.context, max_targets=MAX_ROTATION_TARGETS
            )
            if models:
                sel_sig = self._selection_signature(models)
                if sel_sig != self._last_selection_sig:
                    self.force_resample()
                    return
            elif any(not _is_valid_sdk_object(m) for m in self._tracked_models):
                self.force_resample()
                return

        now_s = time.monotonic()
        if now_s - self._last_drift_check >= 0.05:
            self._last_drift_check = now_s
            cur_ticks = current_local_time_ticks(self.context)
            if self._has_live_pose_drift(cur_ticks):
                self.force_resample()
                return
            curves_sig = model_curves_signature(self.context, self._tracked_models)
            if curves_sig != self._last_curves_sig:
                self.force_resample()
                return

        self._reproject(force=False)

    def _sync_control_bar(self):
        if self._control_bar is None:
            return
        labels = tuple(t.label for t in self.tracks)
        self._control_bar.update_state(
            self.settings,
            track_labels=labels,
            pinned=self.pinned,
            edit_mode=self.edit_mode,
            has_loop=self._any_target_looped(),
            loop_pin_endpoints=self._loop_pin_endpoints,
        )
        if self._overlay_rect is not None:
            self._control_bar.position_in_rect(self._overlay_rect)

    def _refresh_cached_tips(self, vp_values, rect_tuple, cur_ticks):
        rw = float(rect_tuple[2])
        rh = float(rect_tuple[3])
        space_mode = self.settings.get("space_mode", "world")
        aim_axis = self.settings.get("aim_axis", "auto")
        radius_scale = float(self.settings.get("radius_scale", 1.0))

        tips_world = {}
        tips_screen = {}
        for track in self.tracks:
            if not track.sample_times:
                continue
            cur_idx = find_nearest_sample_index(track.sample_times, cur_ticks)
            aim_u, up_u, arm_len = track.aim_and_up(
                aim_axis=aim_axis, radius_scale=radius_scale
            )
            geom = compute_rotation_geometry(
                track.world_positions,
                track.world_rotations,
                parent_rotations=track.parent_rotations,
                space_mode=space_mode,
                current_index=cur_idx,
                aim_vec=aim_u,
                up_vec=up_u,
                length=arm_len,
                ribbon_width_ratio=float(
                    self.settings.get("ribbon_width_ratio", 0.22)
                ),
            )
            tips_world[track] = geom["tip_points"]
            tips_screen[track] = _project_list(
                geom["tip_points"], vp_values, rw, rh
            )
        self._cached_tips_world = tips_world
        self._cached_tips_screen = tips_screen

    def _update_brush_only(self):
        """Fast 2D-only hover update: zero SDK calls, zero matrix inversion, zero 3D math."""
        if not self.active or self._overlay is None or self.edit_mode == "view":
            return
        cur_ticks = current_local_time_ticks(self.context)
        brush_state = self._build_brush_state(cur_ticks)
        if hasattr(self._overlay, "update_brush_state"):
            self._overlay.update_brush_state(brush_state)
        else:
            self._overlay.update_payload(self._last_payload, brush_state=brush_state)

    def _fast_camera_state(self, surface):
        """Read camera rect and VP matrix without expensive 4x4 inversion unless needed."""
        cam = current_camera(self.context)
        vp = _camera_view_proj_values(cam) if cam is not None else None
        if vp is None:
            return capture_camera_state(
                self.context, surface, fallback_rect=self._overlay_rect
            )
        rect = None
        if valid_widget(surface):
            try:
                candidate_rect = viewport_rect(surface, cam)
                if is_plausible_viewport_rect(candidate_rect):
                    rect = candidate_rect
            except Exception:
                pass
        if rect is None:
            return capture_camera_state(
                self.context, surface, fallback_rect=self._overlay_rect
            )
        _r, _u, depth = camera_axes(cam)
        return cam, rect, vp, None, depth

    def _reproject(self, force=False):
        if not self.active or self._overlay is None:
            return
        surface = self._ensure_surface()
        if self._stroking and self.edit_mode == "grab":
            cam, rect, vp_values, inv_vp, depth = capture_camera_state(
                self.context,
                surface,
                fallback_rect=self._overlay_rect,
            )
        else:
            cam, rect, vp_values, inv_vp, depth = self._fast_camera_state(surface)
        if rect is None:
            return
        self._camera = cam
        self._view_proj = vp_values
        if inv_vp is not None:
            self._inv_view_proj = inv_vp
        elif not self._stroking:
            self._inv_view_proj = None
        self._view_depth = depth

        rect_tuple = tuple(int(v) for v in rect)
        cur_ticks = current_local_time_ticks(self.context)

        vp_sig = tuple(round(float(v), 5) for v in vp_values) if vp_values else None
        view_sig = (
            rect_tuple,
            vp_sig,
            cur_ticks,
            len(self.tracks),
            self._track_revision,
            self.edit_mode,
        )
        if not force and view_sig == self._last_view_sig:
            if self.edit_mode in ("grab", "smooth"):
                self._update_brush_only()
            return
        self._last_view_sig = view_sig

        if rect_tuple != self._overlay_rect:
            self._overlay_rect = rect_tuple
            self._overlay.set_rect(rect_tuple)
            if self._control_bar is not None:
                self._control_bar.position_in_rect(rect_tuple)

        if self.edit_mode in ("grab", "smooth"):
            self._refresh_cached_tips(vp_values, rect_tuple, cur_ticks)
            brush_state = self._build_brush_state(cur_ticks)
        else:
            brush_state = None

        payload = build_rotation_overlay_payload(
            self.tracks,
            self.settings,
            vp_values,
            rect_tuple,
            current_ticks=cur_ticks,
        )
        self._last_payload = payload
        self._overlay.update_payload(
            payload, brush_state=brush_state, repaint_immediately=False
        )


def active_rotation_path():
    return _ACTIVE_CONTROLLER


def stop_active_rotation_path():
    global _ACTIVE_CONTROLLER
    ctrl = _ACTIVE_CONTROLLER
    _ACTIVE_CONTROLLER = None
    if ctrl is not None:
        try:
            ctrl.stop()
        except Exception:
            pass


def toggle_rotation_path(context, surface=None, manager=None):
    """Toggle the 3D Rotation Motion Path overlay ON/OFF."""
    global _ACTIVE_CONTROLLER
    if _ACTIVE_CONTROLLER is not None and _ACTIVE_CONTROLLER.active:
        stop_active_rotation_path()
        return None
    stop_active_rotation_path()
    ctrl = RotationPathController(context, surface=surface, manager=manager)
    if ctrl.start():
        _ACTIVE_CONTROLLER = ctrl
        return ctrl
    ctrl.stop()
    return None
