"""3D Motion Path capture, cubic curve evaluation, camera projection, and sync."""

from __future__ import absolute_import

import bisect
import math
import sys

from ..fcurves.contact_lock import (
    IDENTITY_MAT3,
    _ancestor_chain,
    _capture_vector_property,
    _discover_target_models,
    _has_non_zero_pivots,
    _mat3_inverse,
    _mat3_mul_vec,
    _model_has_animated_trs,
    _model_parent,
    _read_world_mat3_and_pos,
    _transport_range_ticks,
    _vec3_from_prop,
)
from ..fcurves.feather import frame_ticks_for_context, ticks_per_second_for_context
from ..fcurves.flatten import _begin_curve_edit, _end_curve_edit
from ..fcurves.loop import (
    DEFAULT_TICKS_PER_SECOND,
    fcurve_loop_mode,
    sync_cyclic_boundary_tangents,
)
from .math_ops import ALL_AXES, _in_time_bounds
from ..object_transforms.targets import (
    _camera_view_proj_values,
    _project_ndc,
    camera_axes,
    current_camera,
    inverse_view_proj,
    viewport_rect,
)


AXIS_ORDER = ("x", "y", "z")
AXIS_INDEX = {"x": 0, "y": 1, "z": 2}
EPSILON = 1e-6
MAX_DISPLAY_SAMPLES = 600
MAX_SWEEP_SAMPLES = 24
MIN_VIEWPORT_WIDTH = 80
MIN_VIEWPORT_HEIGHT = 60
_FALLBACK_VIEWER_SURFACE_NAMES = ("viewer", "3d viewer", "viewport")

SMOOTH_PALETTE = (
    (90, 205, 255, 225),
    (165, 145, 255, 225),
    (95, 235, 175, 225),
    (255, 150, 190, 225),
)
GRAB_PALETTE = (
    (255, 175, 75, 230),
    (120, 210, 255, 225),
    (185, 145, 255, 225),
    (110, 235, 175, 225),
)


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


def local_cursor_in_rect(global_cursor, rect):
    if global_cursor is None or rect is None:
        return None
    return (
        float(global_cursor[0]) - float(rect[0]),
        float(global_cursor[1]) - float(rect[1]),
    )


def current_local_time_ticks(context):
    system = getattr(context, "system", None)
    if system is None:
        return None
    try:
        lt = getattr(system, "LocalTime", None)
        if lt is None:
            return None
        getter = getattr(lt, "Get", None)
        return int(getter()) if callable(getter) else int(lt)
    except Exception:
        return None


def _fb_time_class():
    mod = sys.modules.get("pyfbsdk")
    if mod is not None:
        return getattr(mod, "FBTime", None)
    try:
        from pyfbsdk import FBTime

        return FBTime
    except Exception:
        return None


def _evaluate_curve_at(curve, time_ticks, fallback):
    """Evaluate a MotionBuilder ``FBFCurve`` cubically at ``time_ticks``."""
    if curve is None:
        return float(fallback)
    evaluator = getattr(curve, "Evaluate", None)
    if not callable(evaluator):
        return float(fallback)
    fb_time_cls = _fb_time_class()
    if fb_time_cls is not None:
        try:
            return float(evaluator(fb_time_cls(int(time_ticks))))
        except Exception:
            pass
    try:
        return float(evaluator(int(time_ticks)))
    except Exception:
        return float(fallback)


def _tangent_mode_enum():
    mod = sys.modules.get("pyfbsdk")
    if mod is not None:
        return getattr(mod, "FBTangentMode", None)
    try:
        from pyfbsdk import FBTangentMode

        return FBTangentMode
    except Exception:
        return None


def _capture_axis_tangent_state(curve, idx, key_snap):
    """Capture a lightweight snapshot of key tangent state right before a stroke."""
    try:
        mode = curve.KeyGetTangentMode(idx)
        t_break = bool(curve.KeyGetTangentBreak(idx))
        w_mode = curve.KeyGetTangentWeightMode(idx)
        left_d = float(curve.KeyGetLeftDerivative(idx))
        right_d = float(curve.KeyGetRightDerivative(idx))
        left_w = float(curve.KeyGetLeftTangentWeight(idx))
        right_w = float(curve.KeyGetRightTangentWeight(idx))
    except Exception:
        return None
    opt = {}
    for getter_name, setter_name in (
        ("KeyGetTangentClampMode", "KeySetTangentClampMode"),
        ("KeyGetTangentConstantMode", "KeySetTangentConstantMode"),
        ("KeyGetTangentCustomIndex", "KeySetTangentCustomIndex"),
    ):
        try:
            opt[setter_name] = getattr(curve, getter_name)(idx)
        except Exception:
            pass
    tcb = []
    for getter_name in (
        "KeyGetTCBTension",
        "KeyGetTCBContinuity",
        "KeyGetTCBBias",
    ):
        try:
            tcb.append(float(getattr(curve, getter_name)(idx)))
        except Exception:
            tcb.append(None)
    return {
        "mode": mode,
        "break": t_break,
        "weight_mode": w_mode,
        "left_d": left_d,
        "right_d": right_d,
        "left_w": left_w,
        "right_w": right_w,
        "opt": opt,
        "tcb": tuple(tcb),
        "cubic": bool(key_snap),
    }


def _restore_axis_tangent_state(curve, idx, state, tangent_mode_enum):
    if state is None or tangent_mode_enum is None:
        return
    try:
        break_mode = getattr(tangent_mode_enum, "kFBTangentModeBreak", None)
        if break_mode is not None:
            curve.KeySetTangentMode(idx, break_mode)
        curve.KeySetTangentBreak(idx, True)
        curve.KeySetLeftDerivative(idx, state["left_d"])
        curve.KeySetRightDerivative(idx, state["right_d"])
        try:
            curve.KeySetLeftTangentWeight(idx, state["left_w"])
            curve.KeySetRightTangentWeight(idx, state["right_w"])
        except Exception:
            pass
        for setter_name, value in state["opt"].items():
            try:
                getattr(curve, setter_name)(idx, value)
            except Exception:
                pass
        if state["weight_mode"] is not None:
            try:
                curve.KeySetTangentWeightMode(idx, state["weight_mode"])
            except Exception:
                pass
        for setter_name, value in zip(
            ("KeySetTCBTension", "KeySetTCBContinuity", "KeySetTCBBias"),
            state["tcb"],
        ):
            if value is not None:
                try:
                    getattr(curve, setter_name)(idx, value)
                except Exception:
                    pass
        curve.KeySetTangentBreak(idx, state["break"])
        curve.KeySetTangentMode(idx, state["mode"])
    except Exception:
        pass


def _resolve_motion_path_time_range(context, translation_curves):
    """Resolve full transport/key span without cropping to FCurve key selection."""
    all_times = []
    for cap in translation_curves.values():
        if cap.times:
            all_times.append(cap.times[0])
            all_times.append(cap.times[-1])
    if not all_times:
        return (0, 0)
    full_lo = min(all_times)
    full_hi = max(all_times)

    transport = _transport_range_ticks(context)
    if transport is not None:
        t_lo, t_hi = transport
        if t_hi >= full_lo and t_lo <= full_hi:
            return (max(full_lo, t_lo), min(full_hi, t_hi))
    return (full_lo, full_hi)


def _build_display_times(range_start, range_end, grid_times, frame_ticks):
    """Build dense integer-frame timestamps unioned with key timestamps."""
    times = set(int(t) for t in grid_times)
    ft = max(1, int(frame_ticks or 1))
    lo = int(range_start)
    hi = int(range_end)
    if hi > lo and ft > 0:
        span_frames = max(1, int(math.ceil(float(hi - lo) / float(ft))))
        stride = max(1, int(math.ceil(float(span_frames) / float(MAX_DISPLAY_SAMPLES))))
        step_ticks = ft * stride
        # Align samples cleanly to transport frame multiples when possible
        first_frame = int(math.ceil(float(lo) / float(ft)))
        t = first_frame * ft
        if t < lo:
            t += ft
        while t <= hi:
            times.add(int(t))
            t += step_ticks
        times.add(lo)
        times.add(hi)
    return tuple(sorted(times))


class TrajectoryTarget(object):
    """One animated model with key-grid + dense cubic-evaluated 3D trajectory."""

    def __init__(
        self,
        model,
        prop,
        translation_curves,
        range_start,
        range_end,
        fallback_local=None,
        frame_ticks=None,
        ticks_per_second=None,
    ):
        self.model = model
        self.property = prop
        self.translation_curves = dict(translation_curves)
        self.range_start = int(range_start)
        self.range_end = int(range_end)
        self.ticks_per_second = (
            float(ticks_per_second)
            if ticks_per_second is not None and float(ticks_per_second) > 0.0
            else DEFAULT_TICKS_PER_SECOND
        )
        self.fallback_local = tuple(
            float(v) for v in (fallback_local or (0.0, 0.0, 0.0))[:3]
        )

        unified_times = set()
        for captured in self.translation_curves.values():
            for idx in captured.key_indices_in_range(
                self.range_start,
                self.range_end,
            ):
                unified_times.add(captured.times[idx])
        self.grid_times = tuple(sorted(unified_times))
        self.grid_index_by_time = {
            t: idx for idx, t in enumerate(self.grid_times)
        }

        self.display_times = _build_display_times(
            self.range_start,
            self.range_end,
            self.grid_times,
            frame_ticks,
        )
        self.display_index_by_time = {
            t: idx for idx, t in enumerate(self.display_times)
        }

        # Map each axis -> {grid_pos: key_index} and track per-axis current key values
        self.key_index_map = {}
        self.axis_key_values = {}
        for axis in AXIS_ORDER:
            captured = self.translation_curves.get(axis)
            pos_to_key = {}
            if captured is not None:
                self.axis_key_values[axis] = [float(v) for v in captured.values]
                for key_idx, t_ticks in enumerate(captured.times):
                    g_pos = self.grid_index_by_time.get(t_ticks)
                    if g_pos is not None:
                        pos_to_key[int(g_pos)] = int(key_idx)
            else:
                self.axis_key_values[axis] = []
            self.key_index_map[axis] = pos_to_key

        # Selected mask: True at grid_pos if any axis key at that timestamp is selected
        selected_flags = []
        for g_pos in range(len(self.grid_times)):
            is_sel = False
            for axis in AXIS_ORDER:
                captured = self.translation_curves.get(axis)
                key_idx = self.key_index_map[axis].get(g_pos)
                if captured is not None and key_idx is not None:
                    if captured.keys[key_idx].original_selected:
                        is_sel = True
                        break
            selected_flags.append(is_sel)
        self.selected_mask = tuple(selected_flags)

        # Per-axis loop detection (only when full curve span is covered)
        grid_count = len(self.grid_times)
        axis_loop_modes = {}
        for axis in AXIS_ORDER:
            captured = self.translation_curves.get(axis)
            mode = None
            if (
                captured is not None
                and grid_count >= 3
                and len(captured.times) >= 3
                and self.key_index_map[axis].get(0) == 0
                and self.key_index_map[axis].get(grid_count - 1) == len(captured.times) - 1
            ):
                mode = fcurve_loop_mode(captured.curve)
            axis_loop_modes[axis] = mode
        self.axis_loop_modes = axis_loop_modes
        self.has_loop = any(mode is not None for mode in axis_loop_modes.values())
        self.loop_period = (
            (int(self.grid_times[-1]) - int(self.grid_times[0]))
            if (
                self.has_loop
                and grid_count >= 3
                and int(self.grid_times[-1]) > int(self.grid_times[0])
            )
            else None
        )

        # Current local and world positions on key grid
        self.local_positions = self._compute_local_positions()
        self.world_positions = [list(pos) for pos in self.local_positions]

        # Parent transforms & residual world offsets for key grid and display samples
        self.parent_inv_by_index = None
        self.static_parent_inv = IDENTITY_MAT3
        self.parent_mat3_by_index = None
        self.static_parent_mat3 = IDENTITY_MAT3
        self.world_residual_by_index = None
        self.static_world_offset = (0.0, 0.0, 0.0)

        self.display_parent_mat3_by_index = None
        self.display_world_residual_by_index = None
        self.display_world_positions = []
        self._active_stroke_snapshot = None
        self._stroke_auto_tan_applied = {ax: set() for ax in AXIS_ORDER}
        self._last_dirty_grid_indices = None
        self._last_dirty_display_spans = ()
        self._last_dirty_time_span = None
        self.recompute_display_world_positions()

    def _sample_axis_linear(self, axis, time_ticks):
        captured = self.translation_curves.get(axis)
        if captured is None or not captured.times:
            return self.fallback_local[AXIS_INDEX[axis]]
        values = self.axis_key_values[axis]
        times = captured.times
        if time_ticks <= times[0]:
            return float(values[0])
        if time_ticks >= times[-1]:
            return float(values[-1])
        pos = bisect.bisect_left(times, time_ticks)
        if times[pos] == time_ticks:
            return float(values[pos])
        t0 = times[pos - 1]
        t1 = times[pos]
        if t1 == t0:
            return float(values[pos])
        alpha = float(time_ticks - t0) / float(t1 - t0)
        return float(values[pos - 1]) + alpha * (
            float(values[pos]) - float(values[pos - 1])
        )

    def _evaluate_axis_at(self, axis, time_ticks):
        fallback = self._sample_axis_linear(axis, time_ticks)
        captured = self.translation_curves.get(axis)
        if captured is None:
            return float(fallback)
        return _evaluate_curve_at(captured.curve, time_ticks, fallback)

    def _evaluate_local_at(self, time_ticks):
        return [
            self._evaluate_axis_at("x", time_ticks),
            self._evaluate_axis_at("y", time_ticks),
            self._evaluate_axis_at("z", time_ticks),
        ]

    def _compute_local_positions(self):
        return [
            [
                self._sample_axis_linear("x", t),
                self._sample_axis_linear("y", t),
                self._sample_axis_linear("z", t),
            ]
            for t in self.grid_times
        ]

    def set_world_space_data(
        self,
        world_positions,
        parent_inv_by_index=None,
        static_parent_inv=None,
        parent_mat3_by_index=None,
        static_parent_mat3=None,
        world_residual_by_index=None,
        static_world_offset=(0.0, 0.0, 0.0),
        display_parent_mat3_by_index=None,
        display_world_residual_by_index=None,
    ):
        self.world_positions = [
            [float(p[0]), float(p[1]), float(p[2])]
            for p in world_positions
        ]
        self.parent_inv_by_index = (
            tuple(parent_inv_by_index)
            if parent_inv_by_index is not None
            else None
        )
        self.static_parent_inv = (
            static_parent_inv if static_parent_inv is not None else IDENTITY_MAT3
        )
        self.parent_mat3_by_index = (
            tuple(parent_mat3_by_index)
            if parent_mat3_by_index is not None
            else None
        )
        self.static_parent_mat3 = (
            static_parent_mat3 if static_parent_mat3 is not None else IDENTITY_MAT3
        )
        self.world_residual_by_index = (
            tuple(tuple(float(c) for c in r) for r in world_residual_by_index)
            if world_residual_by_index is not None
            else None
        )
        self.static_world_offset = tuple(
            float(c) for c in (static_world_offset or (0.0, 0.0, 0.0))[:3]
        )
        self.display_parent_mat3_by_index = (
            tuple(display_parent_mat3_by_index)
            if display_parent_mat3_by_index is not None
            else None
        )
        self.display_world_residual_by_index = (
            tuple(
                tuple(float(c) for c in r)
                for r in display_world_residual_by_index
            )
            if display_world_residual_by_index is not None
            else None
        )
        self.recompute_display_world_positions()

    def parent_inv_at(self, grid_idx):
        if self.parent_inv_by_index is not None and 0 <= grid_idx < len(
            self.parent_inv_by_index
        ):
            return self.parent_inv_by_index[grid_idx]
        return self.static_parent_inv

    def parent_mat3_at(self, grid_idx):
        if self.parent_mat3_by_index is not None and 0 <= grid_idx < len(
            self.parent_mat3_by_index
        ):
            return self.parent_mat3_by_index[grid_idx]
        return self.static_parent_mat3

    def grid_residual_at(self, grid_idx):
        if (
            self.world_residual_by_index is not None
            and 0 <= grid_idx < len(self.world_residual_by_index)
        ):
            return self.world_residual_by_index[grid_idx]
        return self.static_world_offset

    def loop_world_axes(self):
        """Return world-space axes eligible for cyclic loop wrap-around."""
        if not self.has_loop or len(self.grid_times) < 3:
            return frozenset()
        animated_axes = {
            axis
            for axis in AXIS_ORDER
            if self.translation_curves.get(axis) is not None
            and len(self.translation_curves[axis].times) >= 3
        }
        looped_axes = {
            axis
            for axis in AXIS_ORDER
            if self.axis_loop_modes.get(axis) is not None
        }
        if not looped_axes:
            return frozenset()
        if animated_axes and animated_axes.issubset(looped_axes):
            return ALL_AXES

        # Partial axis loop: map looped local axes to world axes only when parent
        # orientation is axis-aligned so non-looped axes are never mixed in.
        mat = self.parent_mat3_at(0)
        world_axes = set()
        for local_i, axis in enumerate(AXIS_ORDER):
            if axis not in looped_axes:
                continue
            col = (abs(float(mat[0][local_i])), abs(float(mat[1][local_i])), abs(float(mat[2][local_i])))
            best_w = max(range(3), key=lambda w: col[w])
            others = [col[w] for w in range(3) if w != best_w]
            if col[best_w] >= 1e-3 and max(others) <= col[best_w] * 1e-3:
                world_axes.add(AXIS_ORDER[best_w])
        return frozenset(world_axes)

    def loop_offset_world(self):
        """Return expected world-space cycle offset (end - start) across the loop seam."""
        count = len(self.grid_times)
        if not self.has_loop or count < 3 or len(self.local_positions) < count:
            return (0.0, 0.0, 0.0)
        last_idx = count - 1
        l0 = self.local_positions[0]
        l_end = self.local_positions[last_idx]
        closed_local_end = [
            float(l0[idx]) if self.axis_loop_modes.get(axis) == "repeat" else float(l_end[idx])
            for idx, axis in enumerate(AXIS_ORDER)
        ]
        w0_vec = _mat3_mul_vec(self.parent_mat3_at(0), l0)
        res0 = self.grid_residual_at(0)
        w0 = (
            float(res0[0]) + float(w0_vec[0]),
            float(res0[1]) + float(w0_vec[1]),
            float(res0[2]) + float(w0_vec[2]),
        )
        w_end_vec = _mat3_mul_vec(self.parent_mat3_at(last_idx), closed_local_end)
        res_end = self.grid_residual_at(last_idx)
        w_end = (
            float(res_end[0]) + float(w_end_vec[0]),
            float(res_end[1]) + float(w_end_vec[1]),
            float(res_end[2]) + float(w_end_vec[2]),
        )
        return (w_end[0] - w0[0], w_end[1] - w0[1], w_end[2] - w0[2])

    def _display_transform_at(self, display_idx):
        if (
            self.display_parent_mat3_by_index is not None
            and 0 <= display_idx < len(self.display_parent_mat3_by_index)
        ):
            mat3 = self.display_parent_mat3_by_index[display_idx]
        else:
            mat3 = self.static_parent_mat3
        if (
            self.display_world_residual_by_index is not None
            and 0 <= display_idx < len(self.display_world_residual_by_index)
        ):
            res = self.display_world_residual_by_index[display_idx]
        else:
            res = self.static_world_offset
        return mat3, res

    def recompute_display_world_positions(self, start_ticks=None, end_ticks=None):
        """Evaluate cubic curves across ``display_times`` and map into World Space."""
        count = len(self.display_times)
        if count == 0:
            self.display_world_positions = []
            return
        if (
            start_ticks is None
            or end_ticks is None
            or len(self.display_world_positions) != count
        ):
            lo_idx, hi_idx = 0, count - 1
            if len(self.display_world_positions) != count:
                self.display_world_positions = [[0.0, 0.0, 0.0]] * count
        else:
            lo_idx = max(0, bisect.bisect_left(self.display_times, int(start_ticks)))
            hi_idx = min(
                count - 1,
                bisect.bisect_right(self.display_times, int(end_ticks)) - 1,
            )

        for idx in range(lo_idx, hi_idx + 1):
            t_ticks = self.display_times[idx]
            l_vec = self._evaluate_local_at(t_ticks)
            mat3, res = self._display_transform_at(idx)
            w_vec = _mat3_mul_vec(mat3, l_vec)
            self.display_world_positions[idx] = [
                float(res[0]) + float(w_vec[0]),
                float(res[1]) + float(w_vec[1]),
                float(res[2]) + float(w_vec[2]),
            ]
        return (lo_idx, hi_idx)

    def _project_points(self, view_proj_values, rect, points):
        if view_proj_values is None or rect is None or not points:
            return [None] * len(points)
        width = float(rect[2])
        height = float(rect[3])
        if width <= 0.0 or height <= 0.0:
            return [None] * len(points)
        projected = []
        for pt in points:
            ndc = _project_ndc(pt, view_proj_values)
            if ndc is None:
                projected.append(None)
                continue
            lx = (ndc[0] + 1.0) * 0.5 * width
            ly = (1.0 - ndc[1]) * 0.5 * height
            projected.append((float(lx), float(ly)))
        return projected

    def project(self, view_proj_values, rect, world_points=None):
        """Project key-grid world positions to overlay-local ``(lx, ly)``."""
        points = self.world_positions if world_points is None else world_points
        return self._project_points(view_proj_values, rect, points)

    def project_display(self, view_proj_values, rect, world_points=None):
        """Project dense cubic-evaluated world positions to overlay-local ``(lx, ly)``."""
        points = (
            self.display_world_positions
            if world_points is None
            else world_points
        )
        return self._project_points(view_proj_values, rect, points)

    def update_projected_slices(
        self,
        view_proj_values,
        rect,
        prev_grid_screen,
        prev_display_screen,
    ):
        """Incrementally reproject only grid/display indices dirtied by the last update."""
        dirty_grid = self._last_dirty_grid_indices
        dirty_disp = self._last_dirty_display_spans
        if (
            prev_grid_screen is None
            or len(prev_grid_screen) != len(self.world_positions)
            or dirty_grid is None
        ):
            grid_out = self.project(view_proj_values, rect)
        else:
            grid_out = list(prev_grid_screen)
            if dirty_grid:
                idx_list = sorted(dirty_grid)
                sub_pts = [self.world_positions[i] for i in idx_list]
                proj_sub = self._project_points(view_proj_values, rect, sub_pts)
                for i, p2d in zip(idx_list, proj_sub):
                    grid_out[i] = p2d

        if (
            prev_display_screen is None
            or len(prev_display_screen) != len(self.display_world_positions)
            or not dirty_disp
        ):
            disp_out = self.project_display(view_proj_values, rect)
        else:
            disp_out = list(prev_display_screen)
            for lo_i, hi_i in dirty_disp:
                if hi_i >= lo_i:
                    sub_pts = self.display_world_positions[lo_i : hi_i + 1]
                    disp_out[lo_i : hi_i + 1] = self._project_points(
                        view_proj_values,
                        rect,
                        sub_pts,
                    )
        return grid_out, disp_out

    def dirty_span_contains_time(self, time_ticks):
        if time_ticks is None:
            return True
        span = self._last_dirty_time_span
        if span is None:
            return True
        return int(span[0]) <= int(time_ticks) <= int(span[1])

    def _all_stroke_tangent_indices(self, axis):
        """Return in-range key indices plus immediate left/right boundary neighbors."""
        captured = self.translation_curves.get(axis)
        if captured is None or not captured.times:
            return ()
        indices = set(self.key_index_map[axis].values())
        if not indices:
            return ()
        lo = min(indices)
        hi = max(indices)
        total = len(captured.times)
        if lo - 1 >= 0:
            indices.add(lo - 1)
        if hi + 1 < total:
            indices.add(hi + 1)
        return tuple(sorted(indices))

    def capture_stroke_snapshot(self):
        """Capture lightweight stroke baseline; key tangents are captured lazily on first touch."""
        axis_values = {}
        axis_tangents = {}
        for axis in self.translation_curves:
            key_vals = {}
            for key_idx in sorted(set(self.key_index_map[axis].values())):
                key_vals[key_idx] = float(self.axis_key_values[axis][key_idx])
            axis_values[axis] = key_vals
            axis_tangents[axis] = {}
        snap = {
            "world_positions": [list(p) for p in self.world_positions],
            "display_world_positions": [
                list(p) for p in self.display_world_positions
            ],
            "local_positions": [list(p) for p in self.local_positions],
            "axis_values": axis_values,
            "axis_tangents": axis_tangents,
        }
        self._active_stroke_snapshot = snap
        self._stroke_auto_tan_applied = {ax: set() for ax in AXIS_ORDER}
        return snap

    def _capture_lazy_stroke_tangents(self, axis, captured, candidate_indices):
        snap = self._active_stroke_snapshot
        if snap is None:
            return
        axis_tans = snap.get("axis_tangents")
        if axis_tans is None:
            return
        key_tans = axis_tans.setdefault(axis, {})
        curve = captured.curve
        total = len(captured.times)
        for idx in candidate_indices:
            if 0 <= idx < total and idx not in key_tans:
                if captured.cubic_flags.get(idx, False):
                    tan_state = _capture_axis_tangent_state(curve, idx, True)
                    if tan_state is not None:
                        key_tans[idx] = tan_state

    @staticmethod
    def _set_curve_key_value(curve, idx, value):
        try:
            curve.KeySetValue(idx, float(value))
        except Exception:
            curve.Keys[idx].Value = float(value)

    @staticmethod
    def _set_auto_tangent(curve, idx, tangent_mode_enum):
        if tangent_mode_enum is None:
            return
        try:
            auto_mode = getattr(tangent_mode_enum, "kFBTangentModeAuto", None)
            if auto_mode is not None:
                curve.KeySetTangentBreak(idx, False)
                curve.KeySetTangentMode(idx, auto_mode)
        except Exception:
            pass

    def _is_key_index_locked(self, axis, key_idx, locked_mask):
        if locked_mask is None:
            return False
        captured = self.translation_curves.get(axis)
        if captured is None or key_idx < 0 or key_idx >= len(captured.times):
            return False
        g_pos = self.grid_index_by_time.get(captured.times[key_idx])
        if g_pos is not None and 0 <= g_pos < len(locked_mask):
            return bool(locked_mask[g_pos])
        return False

    def apply_world_updates(
        self,
        world_updates,
        auto_tangents=True,
        locked_mask=None,
    ):
        """Apply ``{grid_pos: target_world_vec3}`` across XYZ translation FCurves."""
        if not world_updates:
            return False

        per_axis_writes = {axis: [] for axis in AXIS_ORDER}
        touched_positions = set()

        for g_pos, target_world in world_updates.items():
            pos = int(g_pos)
            if pos < 0 or pos >= len(self.grid_times):
                continue
            cur_w = self.world_positions[pos]
            dW = [
                float(target_world[0]) - float(cur_w[0]),
                float(target_world[1]) - float(cur_w[1]),
                float(target_world[2]) - float(cur_w[2]),
            ]
            if max(abs(dW[0]), abs(dW[1]), abs(dW[2])) <= EPSILON:
                continue
            dL = _mat3_mul_vec(self.parent_inv_at(pos), dW)
            for ax_i, axis in enumerate(AXIS_ORDER):
                key_idx = self.key_index_map[axis].get(pos)
                if key_idx is None:
                    continue
                old_val = float(self.axis_key_values[axis][key_idx])
                new_val = old_val + float(dL[ax_i])
                if abs(new_val - old_val) <= EPSILON:
                    continue
                per_axis_writes[axis].append((key_idx, new_val, pos))
                touched_positions.add(pos)

        any_changed = False
        tan_enum = _tangent_mode_enum() if auto_tangents else None

        for axis, writes in per_axis_writes.items():
            if not writes:
                continue
            captured = self.translation_curves.get(axis)
            if captured is None:
                continue
            curve = captured.curve
            key_count = len(captured.times)
            is_loop_axis = (
                self.axis_loop_modes.get(axis) is not None and key_count >= 3
            )
            if self._active_stroke_snapshot is not None:
                lazy_candidates = set()
                for key_idx, _new_val, _pos in writes:
                    lazy_candidates.add(key_idx)
                    if key_idx - 1 >= 0:
                        lazy_candidates.add(key_idx - 1)
                    if key_idx + 1 < key_count:
                        lazy_candidates.add(key_idx + 1)
                    if is_loop_axis and key_idx in (
                        0,
                        1,
                        key_count - 2,
                        key_count - 1,
                    ):
                        lazy_candidates.update((0, 1, key_count - 2, key_count - 1))
                self._capture_lazy_stroke_tangents(axis, captured, lazy_candidates)

            tangent_indices = set()
            sync_loop_tan = False
            applied_auto_set = self._stroke_auto_tan_applied.setdefault(axis, set())
            token = _begin_curve_edit(curve)
            try:
                for key_idx, new_val, _pos in writes:
                    self._set_curve_key_value(curve, key_idx, new_val)
                    self.axis_key_values[axis][key_idx] = float(new_val)
                    any_changed = True
                    if auto_tangents:
                        tangent_indices.add(key_idx)
                        if key_idx - 1 >= 0 and not self._is_key_index_locked(
                            axis, key_idx - 1, locked_mask
                        ):
                            tangent_indices.add(key_idx - 1)
                        if (
                            key_idx + 1 < key_count
                            and not self._is_key_index_locked(
                                axis, key_idx + 1, locked_mask
                            )
                        ):
                            tangent_indices.add(key_idx + 1)
                        if is_loop_axis and key_idx in (
                            0,
                            1,
                            key_count - 2,
                            key_count - 1,
                        ):
                            end_locked = self._is_key_index_locked(
                                axis, 0, locked_mask
                            ) or self._is_key_index_locked(
                                axis, key_count - 1, locked_mask
                            )
                            if not end_locked:
                                sync_loop_tan = True
                if auto_tangents and is_loop_axis:
                    tangent_indices.discard(0)
                    tangent_indices.discard(key_count - 1)
                if auto_tangents and tangent_indices:
                    for t_idx in sorted(tangent_indices):
                        if (
                            t_idx not in applied_auto_set
                            and captured.cubic_flags.get(t_idx, False)
                        ):
                            self._set_auto_tangent(curve, t_idx, tan_enum)
                            if self._active_stroke_snapshot is not None:
                                applied_auto_set.add(t_idx)
                if (
                    auto_tangents
                    and sync_loop_tan
                    and (
                        captured.cubic_flags.get(0, False)
                        or captured.cubic_flags.get(key_count - 1, False)
                    )
                ):
                    sync_cyclic_boundary_tangents(
                        curve,
                        ticks_per_second=self.ticks_per_second,
                        already_editing=True,
                        tangent_mode_enum=tan_enum,
                    )
            finally:
                _end_curve_edit(curve, token)

        if not any_changed:
            return False

        # Recompute affected local/world positions exactly from residual + parent_mat3
        recompute_positions = set(touched_positions)
        if any(len(self.key_index_map[ax]) < len(self.grid_times) for ax in AXIS_ORDER):
            recompute_positions = set(range(len(self.grid_times)))
        self._last_dirty_grid_indices = recompute_positions

        for pos in recompute_positions:
            t_ticks = self.grid_times[pos]
            new_local = [
                self._sample_axis_linear("x", t_ticks),
                self._sample_axis_linear("y", t_ticks),
                self._sample_axis_linear("z", t_ticks),
            ]
            self.local_positions[pos] = new_local
            w_vec = _mat3_mul_vec(self.parent_mat3_at(pos), new_local)
            res = self.grid_residual_at(pos)
            self.world_positions[pos] = [
                float(res[0]) + float(w_vec[0]),
                float(res[1]) + float(w_vec[1]),
                float(res[2]) + float(w_vec[2]),
            ]

        # Re-evaluate dense cubic display samples spanning affected keys +/- 2 neighbors
        display_spans = []
        dirty_time_span = None
        if touched_positions:
            grid_len = len(self.grid_times)
            min_pos = max(0, min(touched_positions) - 2)
            max_pos = min(grid_len - 1, max(touched_positions) + 2)
            span0 = self.recompute_display_world_positions(
                self.grid_times[min_pos],
                self.grid_times[max_pos],
            )
            if span0 is not None:
                display_spans.append(span0)
            dirty_time_span = (
                int(self.grid_times[min_pos]),
                int(self.grid_times[max_pos]),
            )
            if self.has_loop and grid_len >= 3 and any(
                p in (0, 1, grid_len - 2, grid_len - 1) for p in touched_positions
            ):
                sp_a = self.recompute_display_world_positions(
                    self.grid_times[0],
                    self.grid_times[min(2, grid_len - 1)],
                )
                sp_b = self.recompute_display_world_positions(
                    self.grid_times[max(0, grid_len - 3)],
                    self.grid_times[grid_len - 1],
                )
                if sp_a is not None:
                    display_spans.append(sp_a)
                if sp_b is not None:
                    display_spans.append(sp_b)
                dirty_time_span = (
                    int(self.grid_times[0]),
                    int(self.grid_times[grid_len - 1]),
                )
        self._last_dirty_display_spans = tuple(display_spans)
        self._last_dirty_time_span = dirty_time_span
        return True

    def restore_stroke_snapshot(self, snapshot):
        """Losslessly restore curve values, tangents, and cached positions."""
        if not snapshot:
            return False
        tan_enum = _tangent_mode_enum()
        axis_values = snapshot.get("axis_values") or {}
        axis_tangents = snapshot.get("axis_tangents") or {}
        restored_any = False

        for axis in AXIS_ORDER:
            captured = self.translation_curves.get(axis)
            if captured is None:
                continue
            key_vals = axis_values.get(axis) or {}
            key_tans = axis_tangents.get(axis) or {}
            if not key_vals and not key_tans:
                continue
            curve = captured.curve
            token = _begin_curve_edit(curve)
            try:
                for key_idx, orig_val in key_vals.items():
                    self._set_curve_key_value(curve, key_idx, orig_val)
                    self.axis_key_values[axis][key_idx] = float(orig_val)
                    restored_any = True
                for key_idx, tan_state in key_tans.items():
                    _restore_axis_tangent_state(
                        curve, key_idx, tan_state, tan_enum
                    )
                    restored_any = True
            finally:
                _end_curve_edit(curve, token)

        self._stroke_auto_tan_applied = {ax: set() for ax in AXIS_ORDER}
        if self._active_stroke_snapshot is snapshot:
            self._active_stroke_snapshot = None
        self.local_positions = [list(p) for p in snapshot.get("local_positions", ())]
        self.world_positions = [list(p) for p in snapshot.get("world_positions", ())]
        if snapshot.get("display_world_positions"):
            self.display_world_positions = [
                list(p) for p in snapshot["display_world_positions"]
            ]
        else:
            self.recompute_display_world_positions()
        return restored_any

    def finish_stroke(self):
        self._active_stroke_snapshot = None
        self._stroke_auto_tan_applied = {ax: set() for ax in AXIS_ORDER}


def _resolve_take_and_layer(context):
    """Return ``(take, layer_idx, layer_obj)`` supporting CommandContext and mocks."""
    take = getattr(context, "current_take", None)
    if take is None:
        take = getattr(context, "take", None)
    if take is None:
        take = getattr(getattr(context, "system", None), "CurrentTake", None)

    raw_layer = getattr(context, "animation_layer", None)
    layer_idx = 0
    layer_obj = None

    if isinstance(raw_layer, int) and not isinstance(raw_layer, bool):
        layer_idx = int(raw_layer)
        if take is not None:
            getter = getattr(take, "GetLayer", None)
            if callable(getter):
                try:
                    layer_obj = getter(layer_idx)
                except Exception:
                    layer_obj = None
    else:
        layer_obj = raw_layer
        if take is not None:
            cur_getter = getattr(take, "GetCurrentLayer", None)
            if callable(cur_getter):
                try:
                    layer_idx = int(cur_getter())
                except Exception:
                    layer_idx = 0
            if layer_obj is None:
                getter = getattr(take, "GetLayer", None)
                if callable(getter):
                    try:
                        layer_obj = getter(layer_idx)
                    except Exception:
                        layer_obj = None

    return take, layer_idx, layer_obj


def _is_active_override_layer_safe(context):
    """Return True when active layer is an unmuted non-additive override layer."""
    take, layer_idx, layer_obj = _resolve_take_and_layer(context)
    if take is None or layer_idx <= 0 or layer_obj is None:
        return False
    if bool(getattr(layer_obj, "Mute", False)):
        return False
    try:
        from pyfbsdk import FBLayerMode

        additive_mode = getattr(FBLayerMode, "kFBLayerModeAdditive", None)
    except Exception:
        additive_mode = None
    mode = getattr(layer_obj, "LayerMode", None)
    return additive_mode is None or mode != additive_mode


def _has_multiple_unmuted_layers(context):
    take, layer_idx, _layer_obj = _resolve_take_and_layer(context)
    if take is None:
        return False
    if layer_idx > 0:
        return True
    try:
        layer_count = int(take.GetLayerCount())
        if layer_count > 1:
            unmuted = 0
            for idx in range(layer_count):
                layer = take.GetLayer(idx)
                if layer is not None and not bool(getattr(layer, "Mute", False)):
                    unmuted += 1
                    if unmuted > 1:
                        return True
    except Exception:
        pass
    return False


def _model_or_ancestor_has_active_constraint(scene, model, chain):
    constraints = getattr(scene, "Constraints", None)
    if not constraints:
        return False
    watched = {id(model)}
    for anc in chain:
        watched.add(id(anc))
    for constraint in constraints:
        try:
            if not bool(getattr(constraint, "Active", False)):
                continue
            ref_count_fn = getattr(constraint, "ReferenceGetCount", None)
            ref_get_fn = getattr(constraint, "ReferenceGet", None)
            if not callable(ref_count_fn) or not callable(ref_get_fn):
                return True
            group_count = int(getattr(constraint, "ReferenceGroupGetCount", lambda: 4)())
            for grp in range(group_count):
                for r_idx in range(int(ref_count_fn(grp))):
                    ref = ref_get_fn(grp, r_idx)
                    if ref is not None and id(ref) in watched:
                        return True
        except Exception:
            return True
    return False


def _story_has_active_tracks(scene):
    del scene
    try:
        from pyfbsdk import FBStory

        story = FBStory()
        if story is not None and not bool(getattr(story, "Mute", True)):
            root_folder = getattr(story, "RootFolder", None)
            tracks = getattr(root_folder, "Tracks", None) if root_folder is not None else None
            if tracks:
                for trk in tracks:
                    if not bool(getattr(trk, "Mute", False)):
                        return True
    except Exception:
        pass
    return False


def _scene_has_active_hik_or_story(scene):
    characters = getattr(scene, "Characters", None)
    if characters:
        for ch in characters:
            try:
                if bool(getattr(ch, "ActiveInput", False)):
                    return True
            except Exception:
                continue
    return _story_has_active_tracks(scene)


def _is_hik_control_rig_effector(model):
    """Return True for HIK Control Rig effectors (inputs to HIK, not driven by HIK)."""
    try:
        from pyfbsdk import FBModelMarker

        if isinstance(model, FBModelMarker):
            return True
    except Exception:
        pass
    name = str(getattr(model, "Name", "") or "")
    return name.endswith("Effector") or name.endswith("EffectorAux1") or name.endswith("EffectorAux2")


def _layer_has_animated_weight(lyr):
    weight_prop = getattr(lyr, "PropertyList", None)
    if weight_prop is None:
        return False
    w_prop = weight_prop.Find("Weight")
    if (
        w_prop is not None
        and callable(getattr(w_prop, "IsAnimated", None))
        and w_prop.IsAnimated()
    ):
        anode = w_prop.GetAnimationNode()
        if (
            anode is not None
            and getattr(anode, "FCurve", None) is not None
            and len(anode.FCurve.Keys) > 0
        ):
            return True
    return False


def _resolve_fast_layer_plan(take, target):
    """Build a safe, non-mutating layer evaluation plan for fast FCurve world-space.

    Returns ``(ok, active_idx, layers_to_eval, use_captured_active, needs_probe)``.
    NEVER inspects ``.FCurve``/``.KeyCount``/``.IsKey()`` on any Override or
    OverridePassthrough layer (strictly obeying MotionBuilder Override safety).
    """
    if take is None:
        return False, 0, (), False, False
    try:
        from pyfbsdk import FBLayerMode

        additive_mode = getattr(FBLayerMode, "kFBLayerModeAdditive", None)
    except Exception:
        return False, 0, (), False, False
    if additive_mode is None:
        return False, 0, (), False, False
    try:
        layer_count = int(take.GetLayerCount())
        active_idx = int(take.GetCurrentLayer())
    except Exception:
        return False, 0, (), False, False
    if layer_count <= 0:
        return False, 0, (), False, False

    unmuted = []
    for li in range(layer_count):
        try:
            lyr = take.GetLayer(li)
            if lyr is None or bool(getattr(lyr, "Mute", False)):
                continue
            if _layer_has_animated_weight(lyr):
                return False, active_idx, (), False, False
            is_additive = (li == 0) or (getattr(lyr, "LayerMode", None) == additive_mode)
            weight = float(getattr(lyr, "Weight", 100.0)) / 100.0
            unmuted.append((li, weight, is_additive))
        except Exception:
            return False, active_idx, (), False, False

    if not unmuted:
        return False, active_idx, (), False, False

    # Case 1: All unmuted layers are BaseAnimation + Additive (zero Override layers).
    if all(is_add for _li, _w, is_add in unmuted):
        return (
            True,
            active_idx,
            tuple((li, w) for li, w, _is_add in unmuted),
            False,
            False,
        )

    # Case 2: Active layer is a 100%-weight Override/OverridePassthrough with all 3
    # axes already safely captured in `target.translation_curves`, and every unmuted
    # layer above it is purely Additive. Lower layers are fully overridden.
    active_entry = next((item for item in unmuted if item[0] == active_idx), None)
    if (
        active_entry is not None
        and active_idx > 0
        and not active_entry[2]
        and active_entry[1] >= 0.999
        and len(getattr(target, "translation_curves", {}) or {}) == 3
    ):
        above = [(li, w, is_add) for li, w, is_add in unmuted if li > active_idx]
        if all(is_add for _li, _w, is_add in above):
            return (
                True,
                active_idx,
                tuple((li, w) for li, w, _is_add in above),
                True,
                True,
            )

    # Case 3: Active layer is BaseAnimation or Additive, and unmuted Override layers
    # exist elsewhere in the take (often keying other body parts, not this model).
    # Sum ONLY Base + Additive layers (never touching Override FCurves) and require
    # 2-frame live verification to confirm no Override layer drives this model.
    if active_entry is not None and active_entry[2]:
        additive_only = tuple((li, w) for li, w, is_add in unmuted if is_add)
        if additive_only:
            return True, active_idx, additive_only, False, True

    return False, active_idx, (), False, False


def _curve_is_varying(curve):
    """Return True only when an FCurve has >= 2 keys with non-constant values."""
    if curve is None:
        return False
    try:
        key_count = len(curve.Keys)
    except Exception:
        return True
    if key_count <= 1:
        return False
    try:
        first_val = float(curve.KeyGetValue(0))
        for idx in range(1, key_count):
            if abs(float(curve.KeyGetValue(idx)) - first_val) > 1e-5:
                return True
        return False
    except Exception:
        return True


def _chain_has_real_keys_on_layers(take, chain, safe_layers):
    """Return True if any ancestor model has varying keyframes on any safe layer."""
    if not chain:
        return False
    saved_layer = None
    try:
        saved_layer = int(take.GetCurrentLayer())
        for li, _w in safe_layers:
            take.SetCurrentLayer(li)
            for anc in chain:
                for prop_name in ("Translation", "Rotation", "Scaling"):
                    prop = getattr(anc, prop_name, None)
                    if prop is None:
                        continue
                    anode = (
                        prop.GetAnimationNode()
                        if callable(getattr(prop, "GetAnimationNode", None))
                        else None
                    )
                    if anode is None or not getattr(anode, "Nodes", None):
                        continue
                    for idx in range(len(anode.Nodes)):
                        curve = getattr(anode.Nodes[idx], "FCurve", None)
                        if _curve_is_varying(curve):
                            return True
    except Exception:
        return True
    finally:
        if saved_layer is not None:
            try:
                take.SetCurrentLayer(saved_layer)
            except Exception:
                pass
    return False


def _choose_probe_index(union_times, now_i, total_local):
    """Pick one distant frame index to confirm FCurve prediction against live MB."""
    n_pts = len(union_times)
    if n_pts < 2:
        return None
    now_t = union_times[now_i]
    now_v = total_local[now_i]
    best_idx = None
    best_score = (-1.0, -1)
    for idx in (0, n_pts - 1, n_pts // 2, n_pts // 3, (2 * n_pts) // 3):
        if idx == now_i or idx < 0 or idx >= n_pts:
            continue
        dt = abs(union_times[idx] - now_t)
        if dt <= 0:
            continue
        dv = max(
            abs(total_local[idx][0] - now_v[0]),
            abs(total_local[idx][1] - now_v[1]),
            abs(total_local[idx][2] - now_v[2]),
        )
        score = (1.0 if dv > 0.5 else 0.0, dt)
        if score > best_score:
            best_score = score
            best_idx = idx
    return best_idx


def _mat3_max_diff(m1, m2):
    return max(
        abs(float(m1[r][c]) - float(m2[r][c]))
        for r in range(3)
        for c in range(3)
    )


def _try_populate_additive_fast(context, target, parent, chain):
    """Fast O(N) multi-layer FCurve world-space evaluation with live verification.

    Supports Additive stacks, 100%-weight active Override layers, and scenes with
    active HIK/Story/Override layers elsewhere. Never inspects unverified Override
    FCurves. Verified against live world position at the current frame (and a
    second distant probe frame whenever HIK/Story/Override layers are active);
    automatically falls back to the sweep on any mismatch > 0.05 cm.
    """
    model = target.model
    scene = getattr(context, "scene", None)
    system = getattr(context, "system", None)
    player = getattr(context, "player_control", None)
    if model is None or scene is None or system is None:
        return False
    if _has_non_zero_pivots(model):
        return False
    if _model_or_ancestor_has_active_constraint(scene, model, chain):
        return False

    take, _layer_idx, _layer_obj = _resolve_take_and_layer(context)
    (
        ok_layers,
        active_idx,
        layers_to_eval,
        use_captured_active,
        needs_probe,
    ) = _resolve_fast_layer_plan(take, target)
    if not ok_layers:
        return False

    story_active = _story_has_active_tracks(scene)
    hik_active = _scene_has_active_hik_or_story(scene)
    if story_active or (hik_active and not _is_hik_control_rig_effector(model)):
        needs_probe = True

    if layers_to_eval and _chain_has_real_keys_on_layers(take, chain, layers_to_eval):
        return False
    if chain and use_captured_active:
        # Parent may have keys on lower/override layers; require live probe check.
        needs_probe = True

    fb_time_cls = _fb_time_class()
    if fb_time_cls is None:
        return False

    if parent is not None:
        parent_mat3, parent_pos = _read_world_mat3_and_pos(parent)
        if parent_mat3 is None:
            return False
        parent_inv = _mat3_inverse(parent_mat3)
    else:
        parent_mat3 = IDENTITY_MAT3
        parent_inv = IDENTITY_MAT3
        parent_pos = (0.0, 0.0, 0.0)

    _m_now, w_now = _read_world_mat3_and_pos(model)
    if w_now is None:
        return False

    now_ticks = int(system.LocalTime.Get())
    union_times = sorted(
        set(target.grid_times) | set(target.display_times) | {now_ticks}
    )
    time_to_pos = {t: i for i, t in enumerate(union_times)}
    fb_times = [fb_time_cls(int(t)) for t in union_times]
    n_pts = len(union_times)

    total_local = [[0.0, 0.0, 0.0] for _ in range(n_pts)]
    active_local = [[0.0, 0.0, 0.0] for _ in range(n_pts)]

    if use_captured_active:
        for ax_i, axis in enumerate(AXIS_ORDER):
            captured = target.translation_curves.get(axis)
            curve = captured.curve if captured is not None else None
            if curve is None:
                continue
            for i, fbt in enumerate(fb_times):
                v = float(curve.Evaluate(fbt))
                active_local[i][ax_i] = v
                total_local[i][ax_i] += v

    if layers_to_eval:
        saved_layer = int(take.GetCurrentLayer())
        try:
            for li, weight in layers_to_eval:
                if weight == 0.0:
                    continue
                take.SetCurrentLayer(li)
                trans_prop = getattr(model, "Translation", None)
                anode = trans_prop.GetAnimationNode() if trans_prop is not None else None
                if anode is None or len(anode.Nodes) < 3:
                    continue
                for ax in range(3):
                    curve = getattr(anode.Nodes[ax], "FCurve", None)
                    if curve is None or len(curve.Keys) == 0:
                        continue
                    if not use_captured_active and li == active_idx:
                        for i, fbt in enumerate(fb_times):
                            v = float(curve.Evaluate(fbt))
                            active_local[i][ax] = v
                            total_local[i][ax] += weight * v
                    else:
                        for i, fbt in enumerate(fb_times):
                            total_local[i][ax] += weight * float(curve.Evaluate(fbt))
        except Exception:
            return False
        finally:
            try:
                take.SetCurrentLayer(saved_layer)
            except Exception:
                pass

    # Live-frame verification guard at current time (0 Goto calls).
    now_i = time_to_pos[now_ticks]
    w_pred_vec = _mat3_mul_vec(parent_mat3, total_local[now_i])
    w_pred_now = (
        parent_pos[0] + w_pred_vec[0],
        parent_pos[1] + w_pred_vec[1],
        parent_pos[2] + w_pred_vec[2],
    )
    if max(abs(w_pred_now[k] - w_now[k]) for k in range(3)) > 0.05:
        return False

    # Secondary distant-frame live guard when HIK/Story/Override layers are present.
    if needs_probe:
        probe_i = _choose_probe_index(union_times, now_i, total_local)
        if probe_i is not None:
            if player is None:
                return False
            saved_time = getattr(system, "LocalTime", None)
            probe_ok = False
            try:
                player.Goto(fb_times[probe_i])
                scene.Evaluate()
                _mp, w_probe = _read_world_mat3_and_pos(model)
                if w_probe is not None:
                    parent_still_static = True
                    if parent is not None:
                        p_mat_probe, p_pos_probe = _read_world_mat3_and_pos(parent)
                        if (
                            p_mat_probe is None
                            or p_pos_probe is None
                            or max(
                                abs(p_pos_probe[k] - parent_pos[k])
                                for k in range(3)
                            )
                            > 0.05
                            or _mat3_max_diff(p_mat_probe, parent_mat3) > 1e-3
                        ):
                            parent_still_static = False
                    if parent_still_static:
                        wp_vec = _mat3_mul_vec(parent_mat3, total_local[probe_i])
                        w_pred_probe = (
                            parent_pos[0] + wp_vec[0],
                            parent_pos[1] + wp_vec[1],
                            parent_pos[2] + wp_vec[2],
                        )
                        if (
                            max(
                                abs(w_pred_probe[k] - w_probe[k])
                                for k in range(3)
                            )
                            <= 0.05
                        ):
                            probe_ok = True
            except Exception:
                probe_ok = False
            finally:
                if saved_time is not None:
                    try:
                        player.Goto(saved_time)
                        scene.Evaluate()
                    except Exception:
                        pass
            if not probe_ok:
                return False

    # Build grid world positions and per-sample world residuals relative to active layer
    grid_world = []
    grid_res = []
    for t_ticks in target.grid_times:
        u_i = time_to_pos[t_ticks]
        w_vec = _mat3_mul_vec(parent_mat3, total_local[u_i])
        w_pt = [
            parent_pos[0] + w_vec[0],
            parent_pos[1] + w_vec[1],
            parent_pos[2] + w_vec[2],
        ]
        a_vec = _mat3_mul_vec(parent_mat3, active_local[u_i])
        res = (
            w_pt[0] - a_vec[0],
            w_pt[1] - a_vec[1],
            w_pt[2] - a_vec[2],
        )
        grid_world.append(w_pt)
        grid_res.append(res)

    disp_res = []
    for t_ticks in target.display_times:
        u_i = time_to_pos[t_ticks]
        w_vec = _mat3_mul_vec(parent_mat3, total_local[u_i])
        w_pt0 = parent_pos[0] + w_vec[0]
        w_pt1 = parent_pos[1] + w_vec[1]
        w_pt2 = parent_pos[2] + w_vec[2]
        a_vec = _mat3_mul_vec(parent_mat3, active_local[u_i])
        disp_res.append((w_pt0 - a_vec[0], w_pt1 - a_vec[1], w_pt2 - a_vec[2]))

    target.set_world_space_data(
        grid_world,
        parent_inv_by_index=None,
        static_parent_inv=parent_inv,
        parent_mat3_by_index=None,
        static_parent_mat3=parent_mat3,
        world_residual_by_index=grid_res,
        static_world_offset=(0.0, 0.0, 0.0),
        display_parent_mat3_by_index=None,
        display_world_residual_by_index=disp_res,
    )
    return True


def _can_use_fast_local_to_world(context, model, parent, chain):
    """Allow O(N) fast path only when world == static_offset + parent_mat3 * L_curve."""
    if _has_multiple_unmuted_layers(context):
        return False
    if _has_non_zero_pivots(model):
        return False
    if any(_model_has_animated_trs(p) for p in chain):
        return False
    scene = getattr(context, "scene", None)
    if scene is not None:
        if _model_or_ancestor_has_active_constraint(scene, model, chain):
            return False
        if _scene_has_active_hik_or_story(scene):
            return False
    return True


def _select_sweep_anchor_times(
    sorted_times,
    now_ticks=None,
    max_samples=MAX_SWEEP_SAMPLES,
    frame_ticks=None,
):
    """Select evenly-spaced sweep anchors plus dense samples around the playhead."""
    n_total = len(sorted_times)
    if n_total <= max_samples:
        return sorted_times
    indices = {0, n_total - 1}
    if now_ticks is not None:
        now_int = int(now_ticks)
        pos = bisect.bisect_left(sorted_times, now_int)
        if pos >= n_total:
            pos = n_total - 1
        elif pos > 0 and abs(sorted_times[pos - 1] - now_int) < abs(
            sorted_times[pos] - now_int
        ):
            pos = pos - 1
        indices.add(pos)
        if frame_ticks is not None and int(frame_ticks) > 0:
            ft = int(frame_ticks)
            win_lo = now_int - 20 * ft
            win_hi = now_int + 20 * ft
            lo_i = bisect.bisect_left(sorted_times, win_lo)
            hi_i = bisect.bisect_right(sorted_times, win_hi)
            win_count = hi_i - lo_i
            if win_count > 0:
                stride = max(1, win_count // 20)
                for idx in range(lo_i, hi_i, stride):
                    indices.add(idx)
    step = float(n_total - 1) / float(max(1, max_samples - 1))
    for k in range(max_samples):
        indices.add(min(n_total - 1, int(round(k * step))))
    return [sorted_times[i] for i in sorted(indices)]


def _interp_mat3(m0, m1, u):
    inv_u = 1.0 - u
    return (
        (
            inv_u * m0[0][0] + u * m1[0][0],
            inv_u * m0[0][1] + u * m1[0][1],
            inv_u * m0[0][2] + u * m1[0][2],
        ),
        (
            inv_u * m0[1][0] + u * m1[1][0],
            inv_u * m0[1][1] + u * m1[1][1],
            inv_u * m0[1][2] + u * m1[1][2],
        ),
        (
            inv_u * m0[2][0] + u * m1[2][0],
            inv_u * m0[2][1] + u * m1[2][1],
            inv_u * m0[2][2] + u * m1[2][2],
        ),
    )


def _catmull_rom_vec3(times, residuals, seg_idx, t_ticks):
    """Non-uniform cubic Hermite (Catmull-Rom) interpolation for smooth world residuals."""
    n_anc = len(times)
    t0 = float(times[seg_idx])
    t1 = float(times[seg_idx + 1])
    dt = t1 - t0
    if dt <= 1e-9:
        return residuals[seg_idx]
    u = max(0.0, min(1.0, (float(t_ticks) - t0) / dt))
    r0 = residuals[seg_idx]
    r1 = residuals[seg_idx + 1]
    if n_anc <= 2:
        inv_u = 1.0 - u
        return (
            inv_u * r0[0] + u * r1[0],
            inv_u * r0[1] + u * r1[1],
            inv_u * r0[2] + u * r1[2],
        )
    if seg_idx > 0:
        span0 = float(times[seg_idx + 1] - times[seg_idx - 1])
        rp = residuals[seg_idx - 1]
        m0 = (
            ((r1[0] - rp[0]) / span0) * dt,
            ((r1[1] - rp[1]) / span0) * dt,
            ((r1[2] - rp[2]) / span0) * dt,
        )
    else:
        m0 = (r1[0] - r0[0], r1[1] - r0[1], r1[2] - r0[2])
    if seg_idx + 2 < n_anc:
        span1 = float(times[seg_idx + 2] - times[seg_idx])
        rn = residuals[seg_idx + 2]
        m1 = (
            ((rn[0] - r0[0]) / span1) * dt,
            ((rn[1] - r0[1]) / span1) * dt,
            ((rn[2] - r0[2]) / span1) * dt,
        )
    else:
        m1 = (r1[0] - r0[0], r1[1] - r0[1], r1[2] - r0[2])
    u2 = u * u
    u3 = u2 * u
    h00 = 2.0 * u3 - 3.0 * u2 + 1.0
    h10 = u3 - 2.0 * u2 + u
    h01 = -2.0 * u3 + 3.0 * u2
    h11 = u3 - u2
    return (
        h00 * r0[0] + h10 * m0[0] + h01 * r1[0] + h11 * m1[0],
        h00 * r0[1] + h10 * m0[1] + h01 * r1[1] + h11 * m1[1],
        h00 * r0[2] + h10 * m0[2] + h01 * r1[2] + h11 * m1[2],
    )


def _populate_world_space(context, targets):
    """Populate world positions & forward/inverse parent 3x3 + residuals for targets."""
    if not targets:
        return
    scene = getattr(context, "scene", None)
    player = getattr(context, "player_control", None)
    system = getattr(context, "system", None)
    sweep_targets = []

    for target in targets:
        model = target.model
        if model is None:
            continue
        parent = _model_parent(model, scene)
        chain = _ancestor_chain(model, scene)
        use_fast = _can_use_fast_local_to_world(context, model, parent, chain)

        if use_fast or player is None or scene is None:
            if parent is not None:
                parent_mat3, _parent_pos = _read_world_mat3_and_pos(parent)
                if parent_mat3 is None:
                    target.recompute_display_world_positions()
                    continue
            else:
                parent_mat3 = IDENTITY_MAT3
            _m, w_now = _read_world_mat3_and_pos(model)
            if w_now is None:
                target.recompute_display_world_positions()
                continue
            l_now = _vec3_from_prop(model, "Translation")
            mapped_now = _mat3_mul_vec(parent_mat3, l_now)
            offset = (
                w_now[0] - mapped_now[0],
                w_now[1] - mapped_now[1],
                w_now[2] - mapped_now[2],
            )
            parent_inv = _mat3_inverse(parent_mat3)
            world_pts = []
            for l_vec in target.local_positions:
                w_vec = _mat3_mul_vec(parent_mat3, l_vec)
                world_pts.append(
                    [
                        offset[0] + w_vec[0],
                        offset[1] + w_vec[1],
                        offset[2] + w_vec[2],
                    ]
                )
            target.set_world_space_data(
                world_pts,
                parent_inv_by_index=None,
                static_parent_inv=parent_inv,
                parent_mat3_by_index=None,
                static_parent_mat3=parent_mat3,
                world_residual_by_index=None,
                static_world_offset=offset,
            )
            continue

        if _try_populate_additive_fast(context, target, parent, chain):
            continue
        sweep_targets.append((target, parent))

    if not sweep_targets:
        return

    union_times = set()
    for target, _parent in sweep_targets:
        union_times.update(target.grid_times)
        union_times.update(target.display_times)
    sorted_times = sorted(union_times)
    if not sorted_times:
        return

    now_ticks = current_local_time_ticks(context)
    sweep_ft = frame_ticks_for_context(context)
    anchor_times = _select_sweep_anchor_times(
        sorted_times,
        now_ticks=now_ticks,
        max_samples=MAX_SWEEP_SAMPLES,
        frame_ticks=sweep_ft,
    )
    use_anchor_interp = len(anchor_times) < len(sorted_times)

    grid_world = {
        t: [[0.0, 0.0, 0.0] for _ in t.grid_times]
        for t, _p in sweep_targets
    }
    grid_inv = {
        t: [IDENTITY_MAT3] * len(t.grid_times)
        for t, _p in sweep_targets
    }
    grid_mat3 = {
        t: [IDENTITY_MAT3] * len(t.grid_times)
        for t, _p in sweep_targets
    }
    grid_res = {
        t: [(0.0, 0.0, 0.0)] * len(t.grid_times)
        for t, _p in sweep_targets
    }
    disp_mat3 = {
        t: [IDENTITY_MAT3] * len(t.display_times)
        for t, _p in sweep_targets
    }
    disp_res = {
        t: [(0.0, 0.0, 0.0)] * len(t.display_times)
        for t, _p in sweep_targets
    }
    anchor_samples = (
        {t: [] for t, _p in sweep_targets}
        if use_anchor_interp
        else None
    )

    fb_time_cls = _fb_time_class()
    saved_time = None
    try:
        if system is not None:
            saved_time = getattr(system, "LocalTime", None)
        for t_ticks in anchor_times:
            fb_t = (
                fb_time_cls(int(t_ticks))
                if fb_time_cls is not None
                else int(t_ticks)
            )
            player.Goto(fb_t)
            scene.Evaluate()
            for target, parent in sweep_targets:
                g_idx = target.grid_index_by_time.get(t_ticks)
                d_idx = target.display_index_by_time.get(t_ticks)
                if not use_anchor_interp and g_idx is None and d_idx is None:
                    continue
                _m, w_pos = _read_world_mat3_and_pos(target.model)
                if w_pos is None:
                    continue
                if parent is not None:
                    p_mat3, _p_pos = _read_world_mat3_and_pos(parent)
                    if p_mat3 is None:
                        p_mat3 = IDENTITY_MAT3
                        p_inv = IDENTITY_MAT3
                    else:
                        p_inv = _mat3_inverse(p_mat3)
                else:
                    p_mat3 = IDENTITY_MAT3
                    p_inv = IDENTITY_MAT3

                l_eval = target._evaluate_local_at(t_ticks)
                mapped = _mat3_mul_vec(p_mat3, l_eval)
                residual = (
                    float(w_pos[0]) - float(mapped[0]),
                    float(w_pos[1]) - float(mapped[1]),
                    float(w_pos[2]) - float(mapped[2]),
                )
                if use_anchor_interp:
                    anchor_samples[target].append(
                        (int(t_ticks), p_mat3, p_inv, residual)
                    )
                if g_idx is not None:
                    grid_world[target][g_idx] = [
                        float(w_pos[0]),
                        float(w_pos[1]),
                        float(w_pos[2]),
                    ]
                    grid_inv[target][g_idx] = p_inv
                    grid_mat3[target][g_idx] = p_mat3
                    grid_res[target][g_idx] = residual
                if d_idx is not None:
                    disp_mat3[target][d_idx] = p_mat3
                    disp_res[target][d_idx] = residual
    finally:
        if saved_time is not None:
            try:
                player.Goto(saved_time)
                scene.Evaluate()
            except Exception:
                pass

    if use_anchor_interp:
        for target, _parent in sweep_targets:
            samples = anchor_samples[target]
            if not samples:
                continue
            a_times = [s[0] for s in samples]
            a_mats = [s[1] for s in samples]
            a_invs = [s[2] for s in samples]
            a_res = [s[3] for s in samples]
            a_time_set = set(a_times)

            def _interp_at(t_ticks):
                if t_ticks <= a_times[0]:
                    return a_mats[0], a_invs[0], a_res[0]
                if t_ticks >= a_times[-1]:
                    return a_mats[-1], a_invs[-1], a_res[-1]
                pos = bisect.bisect_right(a_times, t_ticks) - 1
                pos = max(0, min(len(a_times) - 2, pos))
                t0 = a_times[pos]
                t1 = a_times[pos + 1]
                u = (
                    float(t_ticks - t0) / float(t1 - t0)
                    if t1 > t0
                    else 0.0
                )
                mat3 = _interp_mat3(a_mats[pos], a_mats[pos + 1], u)
                inv3 = _mat3_inverse(mat3)
                res = _catmull_rom_vec3(a_times, a_res, pos, t_ticks)
                return mat3, inv3, res

            for g_idx, t_ticks in enumerate(target.grid_times):
                if t_ticks in a_time_set:
                    continue
                p_mat3, p_inv, res = _interp_at(t_ticks)
                l_eval = target._evaluate_local_at(t_ticks)
                mapped = _mat3_mul_vec(p_mat3, l_eval)
                grid_world[target][g_idx] = [
                    float(res[0]) + float(mapped[0]),
                    float(res[1]) + float(mapped[1]),
                    float(res[2]) + float(mapped[2]),
                ]
                grid_inv[target][g_idx] = p_inv
                grid_mat3[target][g_idx] = p_mat3
                grid_res[target][g_idx] = res

            for d_idx, t_ticks in enumerate(target.display_times):
                if t_ticks in a_time_set:
                    continue
                p_mat3, _p_inv, res = _interp_at(t_ticks)
                disp_mat3[target][d_idx] = p_mat3
                disp_res[target][d_idx] = res

    for target, _parent in sweep_targets:
        target.set_world_space_data(
            grid_world[target],
            parent_inv_by_index=grid_inv[target],
            static_parent_inv=IDENTITY_MAT3,
            parent_mat3_by_index=grid_mat3[target],
            static_parent_mat3=IDENTITY_MAT3,
            world_residual_by_index=grid_res[target],
            static_world_offset=(0.0, 0.0, 0.0),
            display_parent_mat3_by_index=disp_mat3[target],
            display_world_residual_by_index=disp_res[target],
        )


def capture_motion_path_targets(context):
    """Capture selected models' animated ``Lcl Translation`` trajectories."""
    models = _discover_target_models(context)
    if not models:
        return ()

    _take, _layer_idx, layer_obj = _resolve_take_and_layer(context)
    is_override = _is_active_override_layer_safe(context)
    frame_ticks = frame_ticks_for_context(context)
    tps = ticks_per_second_for_context(context)
    targets = []

    for model in models:
        trans_prop = getattr(model, "Translation", None)
        translation_curves = _capture_vector_property(
            context,
            trans_prop,
            "translation",
            layer_obj,
            is_override,
            capture_tangents=False,
        )
        if not translation_curves:
            continue
        range_start, range_end = _resolve_motion_path_time_range(
            context,
            translation_curves,
        )
        if range_end <= range_start:
            continue
        fallback_local = _vec3_from_prop(model, "Translation")
        target = TrajectoryTarget(
            model,
            trans_prop,
            translation_curves,
            range_start,
            range_end,
            fallback_local=fallback_local,
            frame_ticks=frame_ticks,
            ticks_per_second=tps,
        )
        if len(target.grid_times) >= 2:
            targets.append(target)

    _populate_world_space(context, targets)
    return tuple(targets)


def is_plausible_viewport_rect(rect):
    """Return True if ``rect`` is a 4-tuple larger than a toolbar button."""
    if rect is None or len(rect) < 4:
        return False
    try:
        return (
            int(rect[2]) > MIN_VIEWPORT_WIDTH
            and int(rect[3]) > MIN_VIEWPORT_HEIGHT
        )
    except Exception:
        return False


def _apply_camera_viewport_offset(candidate, camera):
    if camera is None or candidate is None:
        return candidate
    try:
        viewport_width = int(camera.CameraViewportWidth)
        viewport_height = int(camera.CameraViewportHeight)
        window_width = int(camera.WindowWidth)
        window_height = int(camera.WindowHeight)
        if (
            viewport_width > 0
            and viewport_height > 0
            and abs(int(candidate[2]) - window_width) <= 4
            and abs(int(candidate[3]) - window_height) <= 4
        ):
            return (
                int(candidate[0]) + int(camera.CameraViewportX),
                int(candidate[1]) + int(camera.CameraViewportY),
                viewport_width,
                viewport_height,
            )
    except Exception:
        pass
    return candidate


def _canonical_viewer_names(context):
    runtime_obj = getattr(context, "_runtime", None)
    ui_service = getattr(runtime_obj, "ui", None) if runtime_obj is not None else None
    names = getattr(ui_service, "SURFACE_NAMES", {}).get("viewer", ())
    normalized = tuple(
        str(name or "").strip().lower()
        for name in names
        if str(name or "").strip()
    )
    return normalized or ("viewerwithrightbar",)


def _widget_viewer_priority(widget, canonical_names):
    if not valid_widget(widget):
        return None
    try:
        if not widget.isVisible():
            return None
        acc = str(widget.accessibleName() or "").strip().lower()
        width = int(widget.width())
        height = int(widget.height())
    except Exception:
        return None
    if width <= MIN_VIEWPORT_WIDTH or height <= MIN_VIEWPORT_HEIGHT:
        return None
    if acc in canonical_names:
        return (2, width * height)
    if acc in _FALLBACK_VIEWER_SURFACE_NAMES:
        return (1, width * height)
    return None


def _fallback_viewer_rect(context, camera):
    for attr in ("current_ui_surface_geometry", "find_ui_surface_geometry"):
        getter = getattr(context, attr, None)
        if callable(getter):
            try:
                geom = getter("viewer")
                if geom is not None and len(geom) >= 4:
                    rect = tuple(int(v) for v in geom[:4])
                    rect = _apply_camera_viewport_offset(rect, camera)
                    if is_plausible_viewport_rect(rect):
                        return rect
            except Exception:
                pass
    return None


def resolve_viewer_surface_and_rect(context, invocation=None):
    """Return ``(surface_widget, global_rect, camera)`` for the active 3D Viewer."""
    surface = None
    if invocation:
        surface = invocation.get("surface")
    if not valid_widget(surface):
        ui_ctx = getattr(context, "ui_context", None)
        if isinstance(ui_ctx, dict) or hasattr(ui_ctx, "get"):
            candidate = ui_ctx.get("surface")
            if valid_widget(candidate) and ui_ctx.get("hovered") == "viewer":
                surface = candidate
            elif not valid_widget(surface):
                active_surf = ui_ctx.get("active_surface")
                if valid_widget(active_surf) and ui_ctx.get("active") == "viewer":
                    surface = active_surf

    camera = current_camera(context)
    rect = None
    if valid_widget(surface):
        try:
            candidate_rect = viewport_rect(surface, camera)
            if is_plausible_viewport_rect(candidate_rect):
                rect = candidate_rect
            else:
                surface = None
        except Exception:
            rect = None

    if not valid_widget(surface):
        surface = reacquire_viewer_surface(context)
        if valid_widget(surface) and rect is None:
            try:
                candidate_rect = viewport_rect(surface, camera)
                if is_plausible_viewport_rect(candidate_rect):
                    rect = candidate_rect
            except Exception:
                rect = None

    if rect is None:
        rect = _fallback_viewer_rect(context, camera)
    return surface, rect, camera


def reacquire_viewer_surface(context):
    """Find a visible MotionBuilder 3D Viewer widget if cached one became invalid."""
    canonical_names = _canonical_viewer_names(context)
    runtime_obj = getattr(context, "_runtime", None)
    ui_service = (
        getattr(runtime_obj, "ui", None) if runtime_obj is not None else None
    )
    if ui_service is not None:
        for attr in ("hovered_surface", "active_surface"):
            candidate = getattr(ui_service, attr, None)
            score = _widget_viewer_priority(candidate, canonical_names)
            if score is not None and score[0] >= 2:
                return candidate
    try:
        try:
            from PySide6 import QtWidgets
        except ImportError:
            from PySide2 import QtWidgets
        app = QtWidgets.QApplication.instance()
        if app is not None:
            best_score = None
            best_widget = None
            for widget in app.allWidgets():
                score = _widget_viewer_priority(widget, canonical_names)
                if score is not None and (best_score is None or score > best_score):
                    best_score = score
                    best_widget = widget
            if best_widget is not None:
                return best_widget
    except Exception:
        pass
    return None


def capture_camera_state(context, surface, fallback_rect=None):
    """Return ``(camera, rect, view_proj_values, inv_view_proj, view_depth)``."""
    camera = current_camera(context)
    rect = None
    if valid_widget(surface):
        try:
            candidate_rect = viewport_rect(surface, camera)
            if is_plausible_viewport_rect(candidate_rect):
                rect = candidate_rect
        except Exception:
            pass
    if rect is None:
        rect = _fallback_viewer_rect(context, camera)
    if rect is None:
        rect = fallback_rect
    vp = _camera_view_proj_values(camera)
    inv_vp = inverse_view_proj(camera)
    _right, _up, depth = camera_axes(camera)
    return camera, rect, vp, inv_vp, depth


def _split_segments(screen_points, include_mask=None):
    """Group consecutive visible 2D points into polylines, breaking at ``None``."""
    segments = []
    current = []
    count = len(screen_points)
    for idx in range(count):
        pt = screen_points[idx]
        allowed = True if include_mask is None else bool(include_mask[idx])
        if pt is None or not allowed:
            if len(current) >= 2:
                segments.append(tuple(current))
            current = []
            continue
        current.append((float(pt[0]), float(pt[1])))
    if len(current) >= 2:
        segments.append(tuple(current))
    return tuple(segments)


def _interpolate_current_point(times, screen_points, current_ticks):
    if current_ticks is None or not times or len(times) != len(screen_points):
        return None
    t = int(current_ticks)
    if t < times[0] or t > times[-1]:
        return None
    pos = bisect.bisect_left(times, t)
    if pos < len(times) and times[pos] == t:
        return screen_points[pos]
    if pos <= 0 or pos >= len(times):
        return None
    p0 = screen_points[pos - 1]
    p1 = screen_points[pos]
    if p0 is None or p1 is None:
        return None
    t0 = times[pos - 1]
    t1 = times[pos]
    if t1 == t0:
        return p0
    alpha = float(t - t0) / float(t1 - t0)
    return (
        float(p0[0]) + alpha * (float(p1[0]) - float(p0[0])),
        float(p0[1]) + alpha * (float(p1[1]) - float(p0[1])),
    )


def build_motion_path_overlay_payload(
    targets,
    screen_points_by_target,
    ghost_screen_by_target=None,
    time_bounds=None,
    lock_selected=True,
    pin_endpoints=True,
    current_ticks=None,
    palette=SMOOTH_PALETTE,
    display_screen_by_target=None,
):
    """Build lightweight 2D overlay descriptors for all captured trajectories."""
    payload = []
    for idx, target in enumerate(targets):
        key_screen_pts = screen_points_by_target.get(target)
        if not key_screen_pts:
            continue
        disp_screen_pts = (
            display_screen_by_target.get(target)
            if display_screen_by_target is not None
            else None
        )
        if not disp_screen_pts:
            disp_screen_pts = key_screen_pts
            disp_times = target.grid_times
        else:
            disp_times = target.display_times

        key_times = target.grid_times
        key_count = len(key_times)
        disp_count = len(disp_times)
        color = palette[idx % len(palette)]

        if isinstance(pin_endpoints, dict):
            target_pin_endpoints = bool(pin_endpoints.get(target, True))
        elif callable(pin_endpoints):
            target_pin_endpoints = bool(pin_endpoints(target))
        else:
            target_pin_endpoints = bool(pin_endpoints)

        if time_bounds is not None:
            loop_period = getattr(target, "loop_period", None)
            key_in_mask = [
                _in_time_bounds(t, time_bounds, loop_period=loop_period)
                for t in key_times
            ]
            disp_in_mask = [
                _in_time_bounds(t, time_bounds, loop_period=loop_period)
                for t in disp_times
            ]
            dim_mask = [not flag for flag in disp_in_mask]
            for i in range(disp_count):
                if disp_in_mask[i]:
                    if i > 0:
                        dim_mask[i - 1] = True
                    if i + 1 < disp_count:
                        dim_mask[i + 1] = True
            active_segments = _split_segments(disp_screen_pts, disp_in_mask)
            dim_segments = _split_segments(disp_screen_pts, dim_mask)
        else:
            key_in_mask = [True] * key_count
            active_segments = _split_segments(disp_screen_pts)
            dim_segments = ()

        ghost_pts = (
            ghost_screen_by_target.get(target)
            if ghost_screen_by_target is not None
            else None
        )
        ghost_segments = _split_segments(ghost_pts) if ghost_pts else ()

        key_points = []
        locked_points = []
        endpoint_points = []
        for pos, sp in enumerate(key_screen_pts):
            if sp is None or not key_in_mask[pos]:
                continue
            pt2 = (float(sp[0]), float(sp[1]))
            if target_pin_endpoints and (pos == 0 or pos == key_count - 1):
                endpoint_points.append(pt2)
            elif lock_selected and target.selected_mask[pos]:
                locked_points.append(pt2)
            else:
                key_points.append(pt2)

        current_pt = _interpolate_current_point(
            disp_times,
            disp_screen_pts,
            current_ticks,
        )

        payload.append(
            {
                "color": color,
                "active_segments": active_segments,
                "dim_segments": dim_segments,
                "ghost_segments": ghost_segments,
                "key_points": tuple(key_points),
                "locked_points": tuple(locked_points),
                "endpoint_points": tuple(endpoint_points),
                "current_point": current_pt,
            }
        )
    return tuple(payload)
