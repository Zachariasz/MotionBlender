"""Interactive 3D Viewport Foot Pin tool (Path Pin Brush & Floor Click+Range)."""

from __future__ import absolute_import

import bisect
import math

from ..fcurves.contact_lock import (
    IDENTITY_MAT3,
    CapturedAxisCurve,
    _ancestor_chain,
    _capture_vector_property,
    _discover_target_models,
    _has_non_zero_pivots,
    _is_active_override_layer,
    _key_selected,
    _key_time_ticks,
    _key_value,
    _mat3_inverse,
    _mat3_mul_vec,
    _model_has_animated_trs,
    _model_parent,
    _read_world_mat3_and_pos,
    _resolve_character_floor_offset_y,
    _resolve_model_time_range,
    _transport_range_ticks,
    _vec3_from_prop,
)
from ..fcurves.feather import frame_ticks_for_context
from ..fcurves.flatten import _begin_curve_edit, _end_curve_edit
from ..interactions.floating_toolbar import qt_application_instance
from ..interactions.numeric_input import NumericInput
from ..object_transforms.targets import (
    GLOBAL_AXES,
    FrozenAxisGuide,
    camera_axes,
    closest_axis_param,
    dot,
    screen_ray,
)
from ._base import MotionPathBrushBase
from .foot_pin_timeline import FootPinTimelineOverlayController
from .foot_pin_math import (
    collect_brush_hit_indices,
    compute_brush_pin_plan,
    compute_click_range_pin_plan,
    compute_multi_target_click_xz,
    raycast_floor_plane,
    sample_floor_ring_world,
)
from .math_ops import clamp
from .toolbar import FootPinControlBar, sweep_stale_motion_path_toolbars
from .trajectory import (
    AXIS_INDEX,
    AXIS_ORDER,
    EPSILON,
    TrajectoryTarget,
    _build_display_times,
    _capture_axis_tangent_state,
    _evaluate_curve_at,
    _fb_time_class,
    _is_active_override_layer_safe,
    _populate_world_space,
    _resolve_take_and_layer,
    _restore_axis_tangent_state,
    _tangent_mode_enum,
    current_local_time_ticks,
    local_cursor_in_rect,
    valid_widget,
)


MIN_RADIUS_PX = 10
MAX_RADIUS_PX = 300
RADIUS_STEP_PX = 5
RADIUS_PRESETS_PX = (30, 55, 90, 140)
MIN_FALLOFF_FRAMES = 0
MAX_FALLOFF_FRAMES = 60
FALLOFF_PRESETS_FRAMES = (0, 2, 4, 8, 12)
MIN_SNAP_RANGE = 0.0
MAX_SNAP_RANGE = 500.0
SNAP_RANGE_STEP = 1.0
SNAP_RANGE_PRESETS = (5.0, 15.0, 30.0, 60.0)
FLOOR_Y_STEP = 1.0
FLOOR_Y_FINE_STEP = 0.1
FLOOR_RING_RADIUS_CM = 10.0
RANGE_SETTLE_DELAY_MS = 400
AXIS_BADGE_COLORS = {
    "x": (255, 95, 95, 240),
    "y": (95, 235, 115, 240),
    "z": (95, 165, 255, 240),
}

HOVER_COLOR = (75, 220, 165, 230)
PAINT_COLOR = (60, 240, 140, 245)
FOOT_PIN_PALETTE = (
    (95, 205, 255, 225),
    (165, 145, 255, 225),
    (95, 235, 175, 225),
    (255, 150, 190, 225),
)

_ACTIVE_FOOT_PIN = None


def _make_fbtime(t_ticks):
    fb_time_cls = _fb_time_class()
    if fb_time_cls is not None:
        return fb_time_cls(int(t_ticks))
    return int(t_ticks)


def _qt_core_module():
    for pkg in ("PySide6", "PySide2"):
        try:
            return __import__(pkg, fromlist=["QtCore"]).QtCore
        except Exception:
            continue
    return None


def _delete_curve_key_index(curve, idx):
    for method_name in ("KeyDeleteByIndexRange", "KeyRemove"):
        method = getattr(curve, method_name, None)
        if callable(method):
            try:
                if method_name == "KeyDeleteByIndexRange":
                    method(int(idx), int(idx))
                else:
                    method(int(idx))
                return True
            except Exception:
                pass
    try:
        curve.Keys[idx].FBDelete()
        return True
    except Exception:
        return False


def _add_curve_key(curve, t_ticks, value):
    fb_t = _make_fbtime(t_ticks)
    try:
        idx = curve.KeyAdd(fb_t, float(value))
        return int(idx) if idx is not None else -1
    except Exception:
        return -1


def _curve_time_map(curve):
    mapping = {}
    try:
        count = len(curve.Keys)
    except Exception:
        count = 0
    for idx in range(count):
        t = _key_time_ticks(curve, idx)
        mapping[int(t)] = int(idx)
    return mapping


def _set_flat_tangent_sides(curve, idx, sides, tangent_mode_enum):
    if not sides or tangent_mode_enum is None:
        return
    try:
        if "left" in sides and "right" in sides:
            user_mode = getattr(
                tangent_mode_enum,
                "kFBTangentModeUser",
                getattr(tangent_mode_enum, "kFBTangentModeBreak", None),
            )
            curve.KeySetTangentBreak(idx, False)
            if user_mode is not None:
                curve.KeySetTangentMode(idx, user_mode)
            curve.KeySetLeftDerivative(idx, 0.0)
            curve.KeySetRightDerivative(idx, 0.0)
        else:
            break_mode = getattr(tangent_mode_enum, "kFBTangentModeBreak", None)
            if break_mode is not None:
                curve.KeySetTangentMode(idx, break_mode)
            curve.KeySetTangentBreak(idx, True)
            if "left" in sides:
                curve.KeySetLeftDerivative(idx, 0.0)
            if "right" in sides:
                curve.KeySetRightDerivative(idx, 0.0)
    except Exception:
        pass


def _capture_curve_snapshot(captured):
    curve = captured.curve
    keys_by_time = {}
    ordered_times = []
    try:
        count = len(curve.Keys)
    except Exception:
        count = 0
    for idx in range(count):
        t_ticks = int(_key_time_ticks(curve, idx))
        val = float(_key_value(curve, idx))
        sel = bool(_key_selected(curve, idx))
        try:
            interp = curve.Keys[idx].Interpolation
        except Exception:
            interp = None
        keys_by_time[t_ticks] = {
            "value": val,
            "selected": sel,
            "interp": interp,
            "tangent": None,
            "tan_captured": False,
        }
        ordered_times.append(t_ticks)
    return {
        "times": tuple(ordered_times),
        "keys": keys_by_time,
    }


def _expand_dirty_snap_times(curve_snap, touched_times):
    """Return existing snapshot key timestamps affected directly or as immediate neighbors."""
    if curve_snap is None or not touched_times:
        return set()
    snap_times = curve_snap["times"]
    n_snap = len(snap_times)
    if n_snap == 0:
        return set()
    dirty = set()
    for raw_t in touched_times:
        t_int = int(raw_t)
        pos = bisect.bisect_left(snap_times, t_int)
        if pos < n_snap:
            dirty.add(snap_times[pos])
            if snap_times[pos] == t_int and pos + 1 < n_snap:
                dirty.add(snap_times[pos + 1])
        if pos > 0:
            dirty.add(snap_times[pos - 1])
    return dirty


def _ensure_curve_snap_tangents(curve, curve_snap, existing_map, dirty_times):
    """Lazily capture tangent state only for existing keys about to be affected."""
    if curve_snap is None or not dirty_times:
        return
    keys_dict = curve_snap["keys"]
    for t_ticks in dirty_times:
        rec = keys_dict.get(int(t_ticks))
        if rec is None or rec.get("tan_captured"):
            continue
        idx = existing_map.get(int(t_ticks))
        if idx is not None:
            rec["tangent"] = _capture_axis_tangent_state(curve, idx, True)
            rec["tan_captured"] = True


def _restore_curve_snapshot(
    curve,
    curve_snap,
    inserted_times,
    tangent_mode_enum,
    dirty_times=None,
):
    if curve_snap is None:
        return
    if dirty_times is not None and not inserted_times and not dirty_times:
        return
    token = _begin_curve_edit(curve)
    try:
        if inserted_times:
            delete_set = set(int(t) for t in inserted_times)
            try:
                count = len(curve.Keys)
            except Exception:
                count = 0
            for idx in range(count - 1, -1, -1):
                if int(_key_time_ticks(curve, idx)) in delete_set:
                    _delete_curve_key_index(curve, idx)

        time_map = _curve_time_map(curve)
        keys_dict = curve_snap["keys"]
        target_times = (
            keys_dict.keys()
            if dirty_times is None
            else (t for t in dirty_times if t in keys_dict)
        )
        for t_ticks in target_times:
            rec = keys_dict[t_ticks]
            idx = time_map.get(int(t_ticks))
            if idx is None:
                idx = _add_curve_key(curve, int(t_ticks), rec["value"])
                if idx is None or idx < 0:
                    continue
            try:
                curve.KeySetValue(idx, float(rec["value"]))
            except Exception:
                curve.Keys[idx].Value = float(rec["value"])
            if rec.get("interp") is not None:
                try:
                    curve.Keys[idx].Interpolation = rec["interp"]
                except Exception:
                    pass
            tan_state = rec.get("tangent")
            if tan_state is not None:
                _restore_axis_tangent_state(curve, idx, tan_state, tangent_mode_enum)
            try:
                curve.Keys[idx].Selected = bool(rec["selected"])
            except Exception:
                pass
    finally:
        _end_curve_edit(curve, token)


class FootPinTarget(TrajectoryTarget):
    """Animated model target with world/local mapping, sole offset, and optional rotation."""

    def __init__(
        self,
        model,
        prop,
        translation_curves,
        range_start,
        range_end,
        fallback_local=None,
        frame_ticks=1,
        rotation_prop=None,
        rotation_curves=None,
        fallback_rot=(0.0, 0.0, 0.0),
        parent_animated=False,
        is_additive_layer=False,
    ):
        super(FootPinTarget, self).__init__(
            model,
            prop,
            translation_curves,
            range_start,
            range_end,
            fallback_local=fallback_local,
            frame_ticks=frame_ticks,
        )
        self.frame_ticks = max(1, int(frame_ticks))
        self.rotation_property = rotation_prop
        self.rotation_curves = dict(rotation_curves or {})
        self.fallback_rot = tuple(float(v) for v in (fallback_rot or (0.0, 0.0, 0.0))[:3])
        self.is_additive_layer = bool(is_additive_layer)
        self.parent_animated = bool(parent_animated or self.is_additive_layer)
        self.floor_y_offset = 0.0
        if self.is_additive_layer and self.range_end >= self.range_start:
            dense_grid = _build_display_times(
                self.range_start,
                self.range_end,
                self.grid_times,
                self.frame_ticks,
            )
            if dense_grid and tuple(dense_grid) != tuple(self.grid_times):
                self._rebuild_grid_arrays(dense_grid)
        self._orig_rotations = None
        self._preview_inserted_times = {}
        self._preview_dirty_times = {}
        self._preview_dirty_tracked = False
        self._preview_clean = True
        self._extra_transforms = {}

    @property
    def orig_rotations(self):
        if self._orig_rotations is None:
            self._orig_rotations = self._compute_rotations()
        return self._orig_rotations

    @orig_rotations.setter
    def orig_rotations(self, value):
        self._orig_rotations = value

    def _rebuild_grid_arrays(self, grid_times):
        self.grid_times = tuple(sorted(set(int(t) for t in grid_times)))
        self.grid_index_by_time = {t: idx for idx, t in enumerate(self.grid_times)}
        self.display_times = _build_display_times(
            self.range_start,
            self.range_end,
            self.grid_times,
            self.frame_ticks,
        )
        self.display_index_by_time = {t: idx for idx, t in enumerate(self.display_times)}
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
        self.local_positions = self._compute_local_positions()
        self.world_positions = [list(p) for p in self.local_positions]
        self.recompute_display_world_positions()

    def _sample_rot_axis_linear(self, axis, time_ticks):
        captured = self.rotation_curves.get(axis)
        if captured is None or not captured.times:
            return self.fallback_rot[AXIS_INDEX[axis]]
        values = captured.values
        times = captured.times
        if time_ticks <= times[0]:
            return float(values[0])
        if time_ticks >= times[-1]:
            return float(values[-1])
        pos = bisect.bisect_left(times, time_ticks)
        if times[pos] == time_ticks:
            return float(values[pos])
        t0, t1 = times[pos - 1], times[pos]
        if t1 == t0:
            return float(values[pos])
        alpha = float(time_ticks - t0) / float(t1 - t0)
        return float(values[pos - 1]) + alpha * (float(values[pos]) - float(values[pos - 1]))

    def _evaluate_rot_at(self, time_ticks):
        out = []
        for axis in AXIS_ORDER:
            fallback = self._sample_rot_axis_linear(axis, time_ticks)
            captured = self.rotation_curves.get(axis)
            if captured is None:
                out.append(float(fallback))
            else:
                out.append(_evaluate_curve_at(captured.curve, time_ticks, fallback))
        return out

    def _compute_rotations(self):
        return [self._evaluate_rot_at(t) for t in self.grid_times]

    def _world_transform_for_time(self, t_ticks, context=None):
        t_int = int(t_ticks)
        g_idx = self.grid_index_by_time.get(t_int)
        if g_idx is not None:
            return (
                self.parent_mat3_at(g_idx),
                self.parent_inv_at(g_idx),
                self.grid_residual_at(g_idx),
            )
        d_idx = self.display_index_by_time.get(t_int)
        if d_idx is not None:
            mat3, res = self._display_transform_at(d_idx)
            return mat3, _mat3_inverse(mat3), res
        if not self.parent_animated:
            return (
                self.static_parent_mat3,
                self.static_parent_inv,
                self.static_world_offset,
            )
        cached = self._extra_transforms.get(t_int)
        if cached is not None:
            return cached
        scene = getattr(context, "scene", None) if context is not None else None
        player = getattr(context, "player_control", None) if context is not None else None
        system = getattr(context, "system", None) if context is not None else None
        if scene is None or player is None:
            return (
                self.static_parent_mat3,
                self.static_parent_inv,
                self.static_world_offset,
            )
        parent = _model_parent(self.model, scene)
        saved_time = getattr(system, "LocalTime", None) if system is not None else None
        try:
            player.Goto(_make_fbtime(t_int))
            scene.Evaluate()
            _m, w_pos = _read_world_mat3_and_pos(self.model)
            if parent is not None:
                p_mat3, _p_pos = _read_world_mat3_and_pos(parent)
                if p_mat3 is None:
                    p_mat3 = IDENTITY_MAT3
            else:
                p_mat3 = IDENTITY_MAT3
            p_inv = _mat3_inverse(p_mat3)
            l_eval = self._evaluate_local_at(t_int)
            mapped = _mat3_mul_vec(p_mat3, l_eval)
            if w_pos is not None:
                residual = (
                    float(w_pos[0]) - float(mapped[0]),
                    float(w_pos[1]) - float(mapped[1]),
                    float(w_pos[2]) - float(mapped[2]),
                )
            else:
                residual = self.static_world_offset
            result = (p_mat3, p_inv, residual)
            self._extra_transforms[t_int] = result
            return result
        finally:
            if saved_time is not None:
                try:
                    player.Goto(saved_time)
                    scene.Evaluate()
                except Exception:
                    pass

    def evaluate_world_at(self, t_ticks, context=None):
        l_vec = self._evaluate_local_at(int(t_ticks))
        mat3, _inv, res = self._world_transform_for_time(t_ticks, context=context)
        w_vec = _mat3_mul_vec(mat3, l_vec)
        return [
            float(res[0]) + float(w_vec[0]),
            float(res[1]) + float(w_vec[1]),
            float(res[2]) + float(w_vec[2]),
        ]

    def existing_translation_times(self):
        times = set()
        for captured in self.translation_curves.values():
            times.update(int(t) for t in captured.times)
        return times

    def capture_pin_snapshot(self):
        curves_snap = {}
        for axis, captured in self.translation_curves.items():
            curves_snap[("translation", axis)] = _capture_curve_snapshot(captured)
        for axis, captured in self.rotation_curves.items():
            curves_snap[("rotation", axis)] = _capture_curve_snapshot(captured)
        self._preview_inserted_times = {}
        self._preview_dirty_times = {}
        self._preview_dirty_tracked = True
        self._preview_clean = True
        return {
            "curves": curves_snap,
            "world_positions": [list(p) for p in self.world_positions],
            "local_positions": [list(p) for p in self.local_positions],
            "display_world_positions": [list(p) for p in self.display_world_positions],
            "orig_rotations": (
                [list(r) for r in self._orig_rotations]
                if self._orig_rotations is not None
                else None
            ),
            "axis_key_values": {
                ax: list(vals) for ax, vals in self.axis_key_values.items()
            },
            "key_index_map": {
                ax: dict(m) for ax, m in self.key_index_map.items()
            },
        }

    def restore_pin_snapshot(self, snapshot):
        if not snapshot:
            return False
        if getattr(self, "_preview_dirty_tracked", False) and getattr(
            self, "_preview_clean", False
        ):
            return True
        tan_enum = _tangent_mode_enum()
        curves_snap = snapshot.get("curves") or {}
        use_diff = bool(getattr(self, "_preview_dirty_tracked", False))
        for key, curve_snap in curves_snap.items():
            kind, axis = key
            captured = (
                self.translation_curves.get(axis)
                if kind == "translation"
                else self.rotation_curves.get(axis)
            )
            if captured is None:
                continue
            inserted = self._preview_inserted_times.get(key)
            dirty = self._preview_dirty_times.get(key, ()) if use_diff else None
            _restore_curve_snapshot(
                captured.curve,
                curve_snap,
                inserted,
                tan_enum,
                dirty_times=dirty,
            )

        self._preview_inserted_times = {}
        self._preview_dirty_times = {}
        self._preview_clean = True
        self.axis_key_values = {
            ax: list(vals)
            for ax, vals in (snapshot.get("axis_key_values") or {}).items()
        }
        self.key_index_map = {
            ax: dict(m) for ax, m in (snapshot.get("key_index_map") or {}).items()
        }
        self.local_positions = [list(p) for p in snapshot.get("local_positions", ())]
        self.world_positions = [list(p) for p in snapshot.get("world_positions", ())]
        self.display_world_positions = [
            list(p) for p in snapshot.get("display_world_positions", ())
        ]
        return True

    def _sync_cached_axis_values_from_curves(self, min_ticks=None, max_ticks=None):
        for axis in AXIS_ORDER:
            captured = self.translation_curves.get(axis)
            if captured is None:
                self.axis_key_values[axis] = []
                continue
            time_map = _curve_time_map(captured.curve)
            self.axis_key_values[axis] = [
                float(_key_value(captured.curve, time_map[t]))
                if t in time_map
                else self.fallback_local[AXIS_INDEX[axis]]
                for t in captured.times
            ]
        n_grid = len(self.grid_times)
        if min_ticks is not None and max_ticks is not None and n_grid > 0:
            lo_g = max(0, bisect.bisect_left(self.grid_times, int(min_ticks)) - 2)
            hi_g = min(
                n_grid - 1,
                bisect.bisect_right(self.grid_times, int(max_ticks)) + 1,
            )
            span_lo = self.grid_times[lo_g]
            span_hi = self.grid_times[hi_g]
        else:
            lo_g = 0
            hi_g = n_grid - 1
            span_lo = None
            span_hi = None

        for pos in range(lo_g, hi_g + 1):
            t_ticks = self.grid_times[pos]
            new_local = self._evaluate_local_at(t_ticks)
            self.local_positions[pos] = new_local
            w_vec = _mat3_mul_vec(self.parent_mat3_at(pos), new_local)
            res = self.grid_residual_at(pos)
            self.world_positions[pos] = [
                float(res[0]) + float(w_vec[0]),
                float(res[1]) + float(w_vec[1]),
                float(res[2]) + float(w_vec[2]),
            ]
        self.recompute_display_world_positions(span_lo, span_hi)

    def apply_pin_plan(self, plan, snapshot, auto_tangents=True, context=None):
        """Restore snapshot, insert required sparse/anchor keys, write values & tangents."""
        self.restore_pin_snapshot(snapshot)
        if not plan.pinned_world_by_time and not plan.falloff_world_by_time:
            return False

        needed_times = (
            set(plan.anchor_preserve_times)
            | set(plan.pinned_world_by_time.keys())
            | set(plan.falloff_world_by_time.keys())
        )
        orig_local_by_t = {}
        orig_world_by_t = {}
        transform_by_t = {}
        for t in sorted(needed_times):
            l_vec = self._evaluate_local_at(t)
            mat3, p_inv, res = self._world_transform_for_time(t, context=context)
            w_vec = _mat3_mul_vec(mat3, l_vec)
            orig_local_by_t[t] = l_vec
            transform_by_t[t] = (mat3, p_inv, res)
            orig_world_by_t[t] = [
                float(res[0]) + float(w_vec[0]),
                float(res[1]) + float(w_vec[1]),
                float(res[2]) + float(w_vec[2]),
            ]

        target_local_by_t = {}
        for t in plan.anchor_preserve_times:
            target_local_by_t[t] = list(orig_local_by_t[t])
        for mapping in (plan.falloff_world_by_time, plan.pinned_world_by_time):
            for t, target_w in mapping.items():
                orig_w = orig_world_by_t[t]
                dW = [
                    float(target_w[0]) - float(orig_w[0]),
                    float(target_w[1]) - float(orig_w[1]),
                    float(target_w[2]) - float(orig_w[2]),
                ]
                _mat3, p_inv, _res = transform_by_t[t]
                dL = _mat3_mul_vec(p_inv, dW)
                ol = orig_local_by_t[t]
                target_local_by_t[t] = [
                    float(ol[0]) + float(dL[0]),
                    float(ol[1]) + float(dL[1]),
                    float(ol[2]) + float(dL[2]),
                ]

        tan_enum = _tangent_mode_enum()
        insert_times = set(plan.anchor_preserve_times) | set(
            plan.pinned_world_by_time.keys()
        )
        if self.is_additive_layer:
            insert_times |= set(plan.falloff_world_by_time.keys())
        write_times = set(plan.pinned_world_by_time.keys()) | set(
            plan.falloff_world_by_time.keys()
        )
        falloff_only_times = set(plan.falloff_world_by_time.keys()) - set(
            plan.pinned_world_by_time.keys()
        )

        curves_snap = (snapshot or {}).get("curves") or {}
        touched_trans_times = (
            insert_times
            | write_times
            | set(plan.flat_boundary_sides.keys())
            | (falloff_only_times if auto_tangents else set())
        )
        self._preview_clean = False
        self._preview_dirty_tracked = True

        for ax_i, axis in enumerate(AXIS_ORDER):
            captured = self.translation_curves.get(axis)
            if captured is None:
                continue
            curve = captured.curve
            ckey = ("translation", axis)
            curve_snap = curves_snap.get(ckey)
            inserted = self._preview_inserted_times.setdefault(ckey, set())
            dirty_set = self._preview_dirty_times.setdefault(ckey, set())
            dirty_existing = _expand_dirty_snap_times(curve_snap, touched_trans_times)
            token = _begin_curve_edit(curve)
            try:
                existing_map = _curve_time_map(curve)
                if dirty_existing:
                    _ensure_curve_snap_tangents(
                        curve, curve_snap, existing_map, dirty_existing
                    )
                    dirty_set.update(dirty_existing)
                for t in sorted(insert_times):
                    if t not in existing_map:
                        _add_curve_key(curve, t, orig_local_by_t[t][ax_i])
                        inserted.add(int(t))
                time_map = _curve_time_map(curve) if len(inserted) > 0 else existing_map
                for t in sorted(write_times):
                    idx = time_map.get(t)
                    if idx is not None:
                        self._set_curve_key_value(
                            curve, idx, target_local_by_t[t][ax_i]
                        )
                for t, sides in plan.flat_boundary_sides.items():
                    idx = time_map.get(t)
                    if idx is not None:
                        _set_flat_tangent_sides(curve, idx, sides, tan_enum)
                if auto_tangents:
                    for t in sorted(falloff_only_times):
                        if t in plan.flat_boundary_sides:
                            continue
                        idx = time_map.get(t)
                        if idx is not None:
                            self._set_auto_tangent(curve, idx, tan_enum)
            finally:
                _end_curve_edit(curve, token)

        # Optional Rotation lock
        if self.rotation_curves and (
            plan.pinned_rot_by_time is not None
            or plan.falloff_rot_by_time is not None
        ):
            pinned_rot = plan.pinned_rot_by_time or {}
            falloff_rot = plan.falloff_rot_by_time or {}
            rot_times = (
                set(plan.anchor_preserve_times)
                | set(pinned_rot.keys())
                | set(falloff_rot.keys())
            )
            orig_rot_by_t = {t: self._evaluate_rot_at(t) for t in rot_times}
            rot_insert_times = set(plan.anchor_preserve_times) | set(
                pinned_rot.keys()
            )
            if self.is_additive_layer:
                rot_insert_times |= set(falloff_rot.keys())
            rot_write_times = set(pinned_rot.keys()) | set(falloff_rot.keys())
            rot_falloff_only = set(falloff_rot.keys()) - set(pinned_rot.keys())
            target_rot_by_t = {}
            target_rot_by_t.update(falloff_rot)
            target_rot_by_t.update(pinned_rot)
            touched_rot_times = (
                rot_insert_times
                | rot_write_times
                | set(plan.flat_boundary_sides.keys())
                | (rot_falloff_only if auto_tangents else set())
            )

            for ax_i, axis in enumerate(AXIS_ORDER):
                captured = self.rotation_curves.get(axis)
                if captured is None:
                    continue
                curve = captured.curve
                ckey = ("rotation", axis)
                curve_snap = curves_snap.get(ckey)
                inserted = self._preview_inserted_times.setdefault(ckey, set())
                dirty_set = self._preview_dirty_times.setdefault(ckey, set())
                dirty_existing = _expand_dirty_snap_times(curve_snap, touched_rot_times)
                token = _begin_curve_edit(curve)
                try:
                    existing_map = _curve_time_map(curve)
                    if dirty_existing:
                        _ensure_curve_snap_tangents(
                            curve, curve_snap, existing_map, dirty_existing
                        )
                        dirty_set.update(dirty_existing)
                    for t in sorted(rot_insert_times):
                        if t not in existing_map:
                            _add_curve_key(curve, t, orig_rot_by_t[t][ax_i])
                            inserted.add(int(t))
                    time_map = _curve_time_map(curve) if len(inserted) > 0 else existing_map
                    for t in sorted(rot_write_times):
                        idx = time_map.get(t)
                        if idx is not None:
                            self._set_curve_key_value(
                                curve, idx, target_rot_by_t[t][ax_i]
                            )
                    for t, sides in plan.flat_boundary_sides.items():
                        idx = time_map.get(t)
                        if idx is not None:
                            _set_flat_tangent_sides(curve, idx, sides, tan_enum)
                    if auto_tangents:
                        for t in sorted(rot_falloff_only):
                            if t in plan.flat_boundary_sides:
                                continue
                            idx = time_map.get(t)
                            if idx is not None:
                                self._set_auto_tangent(curve, idx, tan_enum)
                finally:
                    _end_curve_edit(curve, token)

        dirty_bounds_src = touched_trans_times or needed_times
        if dirty_bounds_src:
            d_min = min(dirty_bounds_src)
            d_max = max(dirty_bounds_src)
            for dirty_s in self._preview_dirty_times.values():
                if dirty_s:
                    d_min = min(d_min, min(dirty_s))
                    d_max = max(d_max, max(dirty_s))
            self._sync_cached_axis_values_from_curves(min_ticks=d_min, max_ticks=d_max)
        else:
            self._sync_cached_axis_values_from_curves()
        return True

    def commit_pin_snapshot(self, context=None):
        """Finalize committed preview keys and refresh target grids for next stroke."""
        had_insertions = any(bool(s) for s in self._preview_inserted_times.values())
        self._preview_inserted_times = {}
        self._preview_dirty_times = {}
        self._preview_clean = True
        if had_insertions:
            # Refresh CapturedCurve wrappers and grid arrays cleanly
            new_trans = {}
            for axis, captured in self.translation_curves.items():
                new_trans[axis] = CapturedAxisCurve(
                    captured.property,
                    captured.node,
                    captured.curve,
                    "translation",
                    axis,
                    capture_tangents=False,
                )
            self.translation_curves = new_trans
            new_rot = {}
            for axis, captured in self.rotation_curves.items():
                new_rot[axis] = CapturedAxisCurve(
                    captured.property,
                    captured.node,
                    captured.curve,
                    "rotation",
                    axis,
                    capture_tangents=False,
                )
            self.rotation_curves = new_rot

            unified_times = set(self.grid_times)
            for captured in self.translation_curves.values():
                for idx in captured.key_indices_in_range(
                    self.range_start, self.range_end
                ):
                    unified_times.add(int(captured.times[idx]))
            self.grid_times = tuple(sorted(unified_times))
            self.grid_index_by_time = {
                t: idx for idx, t in enumerate(self.grid_times)
            }
            self.display_times = _build_display_times(
                self.range_start,
                self.range_end,
                self.grid_times,
                self.frame_ticks,
            )
            self.display_index_by_time = {
                t: idx for idx, t in enumerate(self.display_times)
            }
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
            self.local_positions = self._compute_local_positions()
            self.world_positions = [list(p) for p in self.local_positions]
            if context is not None:
                _populate_world_space(context, (self,))
            else:
                self.recompute_display_world_positions()
        self._orig_rotations = None


def _capture_single_or_multi_curves(
    context,
    prop,
    channel_kind,
    layer,
    is_override,
    allow_empty=False,
):
    """Capture animated XYZ FCurves, allowing 1-key or empty additive layer curves."""
    captured = _capture_vector_property(
        context, prop, channel_kind, layer, is_override, capture_tangents=False
    )
    if captured and not allow_empty:
        return captured
    if prop is None or is_override:
        return captured or {}
    try:
        is_anim = getattr(prop, "IsAnimated", None)
        if callable(is_anim) and not bool(is_anim()):
            return captured or {}
        root = prop.GetAnimationNode()
        children = tuple(root.Nodes) if root is not None else ()
    except Exception:
        return captured or {}
    out = dict(captured or {})
    for axis, idx in (("x", 0), ("y", 1), ("z", 2)):
        if axis in out or idx >= len(children):
            continue
        subnode = children[idx]
        curve = None
        if layer is not None:
            try:
                curve = subnode.GetFCurve(layer)
            except Exception:
                curve = None
        if curve is None:
            try:
                curve = subnode.FCurve
            except Exception:
                curve = None
        if curve is None:
            continue
        try:
            key_count = len(curve.Keys)
        except Exception:
            continue
        if key_count < 1 and not allow_empty:
            continue
        out[axis] = CapturedAxisCurve(
            prop, subnode, curve, channel_kind, axis, capture_tangents=False
        )
    return out


def capture_foot_pin_targets(context):
    """Capture selected animated models as ``FootPinTarget`` objects."""
    models = _discover_target_models(context)
    if not models:
        return ()

    _take, layer_idx, layer_obj = _resolve_take_and_layer(context)
    layer = layer_obj if layer_obj is not None else getattr(context, "animation_layer", None)
    is_override = bool(
        _is_active_override_layer_safe(context) or _is_active_override_layer(context)
    )
    is_additive_layer = bool(layer_idx > 0 and not is_override)
    frame_ticks = frame_ticks_for_context(context)
    scene = getattr(context, "scene", None)
    targets = []

    for model in models:
        trans_prop = getattr(model, "Translation", None)
        translation_curves = _capture_single_or_multi_curves(
            context,
            trans_prop,
            "translation",
            layer,
            is_override,
            allow_empty=is_additive_layer,
        )
        if not translation_curves:
            continue
        rot_prop = getattr(model, "Rotation", None)
        rotation_curves = _capture_single_or_multi_curves(
            context,
            rot_prop,
            "rotation",
            layer,
            is_override,
            allow_empty=is_additive_layer,
        )
        has_any_keys = any(
            bool(c.times)
            for c in (
                list(translation_curves.values()) + list(rotation_curves.values())
            )
        )
        range_start, range_end, scoped = _resolve_model_time_range(
            context, translation_curves, rotation_curves
        )
        transport = _transport_range_ticks(context)
        if not has_any_keys:
            if transport is not None and transport[1] > transport[0]:
                range_start = int(transport[0])
                range_end = int(transport[1])
            else:
                cur_t = current_local_time_ticks(context) or 0
                range_start = int(cur_t)
                range_end = int(cur_t) + frame_ticks
        elif is_additive_layer and not scoped and transport is not None and transport[1] > transport[0]:
            range_start = min(int(range_start), int(transport[0]))
            range_end = max(int(range_end), int(transport[1]))
        if range_end < range_start:
            continue
        if range_end == range_start:
            if transport is not None and transport[1] > transport[0]:
                range_start = min(range_start, int(transport[0]))
                range_end = max(range_end, int(transport[1]))
            else:
                range_end = range_start + frame_ticks

        chain = _ancestor_chain(model, scene)
        parent_animated = bool(
            is_additive_layer
            or _has_non_zero_pivots(model)
            or any(_model_has_animated_trs(p) for p in chain)
        )
        if is_additive_layer:
            fallback_local = (0.0, 0.0, 0.0)
            fallback_rot = (0.0, 0.0, 0.0)
        else:
            fallback_local = _vec3_from_prop(model, "Translation")
            fallback_rot = _vec3_from_prop(model, "Rotation")
        target = FootPinTarget(
            model,
            trans_prop,
            translation_curves,
            range_start,
            range_end,
            fallback_local=fallback_local,
            frame_ticks=frame_ticks,
            rotation_prop=rot_prop,
            rotation_curves=rotation_curves,
            fallback_rot=fallback_rot,
            parent_animated=parent_animated,
            is_additive_layer=is_additive_layer,
        )
        if len(target.grid_times) >= 1:
            targets.append(target)

    _populate_world_space(context, targets)
    for target in targets:
        y_samples = [p[1] for p in target.world_positions]
        target.floor_y_offset = _resolve_character_floor_offset_y(
            context,
            target.model,
            y_samples,
        )
    return tuple(targets)


class FootPinController(MotionPathBrushBase):
    """Unified 3D Viewport Foot Pin controller (Mode 1 Brush <-> Mode 2 Click+Range)."""

    handles_wheel = False
    wheel_requires_shift = False
    wheel_exclusive = False
    claim_blank_cursor = False
    operation_name = "viewer_foot_pin"
    undo_label = "3D Foot Pin"
    palette = FOOT_PIN_PALETTE
    pin_endpoints = False
    pass_through_space = False

    def __init__(self, *args, **kwargs):
        super(FootPinController, self).__init__(*args, **kwargs)
        self.mode = "brush"
        self.radius_px = 55
        self.floor_y = 0.0
        self.floor_snap_range = 15.0
        self.falloff_frames = 4
        self.lock_rotation = False
        self.auto_tangents = True
        self.lock_selected = False

        self.staged = False
        self.painting = False
        self.dragging_click = False
        self._staged_undo = None
        self._staged_snapshots = {}
        self._active_plans = {}

        # Mode 1 state
        self._painted_by_target = {}

        # Mode 2 state
        self._click_anchor_ticks = None
        self._click_world_xz = None
        self._bwd_frames = 0
        self._fwd_frames = 0
        self._anchor_saved_time = None
        self._range_unpinned_preview = False
        self._active_range_side = "forward"
        self._active_direction = None
        self._range_settle_timer = None
        self._dragging_timeline_handle = None
        self._hovered_timeline_handle = None
        self._drag_start_hit_xz = None
        self._drag_start_pin_xz = None
        self._drag_start_floor_y = None
        self._timeline_overlay = None
        self._external_drag_active = False
        self._external_drag_button = None
        self._brush_circle_visible = False

        # Axis-constrained precision move (X/Z slide, Y = manual Floor Y)
        self._axis_move_axis = None
        self._axis_move_from_drag = False
        self._axis_start_xz = None
        self._axis_start_floor_y = 0.0
        self._axis_seg_xz = None
        self._axis_seg_floor_y = 0.0
        self._axis_seg_cursor = None
        self._axis_precision_active = False
        self._axis_numeric = NumericInput()
        self._axis_guide = FrozenAxisGuide()

    def _is_stroking(self):
        return bool(
            self.painting
            or self.dragging_click
            or self._axis_move_axis is not None
            or self._dragging_timeline_handle is not None
        )

    def _end_stroke(self, commit=True):
        if not commit and self.staged:
            self._cancel_staged()
        self.painting = False
        self.dragging_click = False

    def _load_settings(self):
        settings = self._settings_dict()
        mode = str(settings.get("foot_pin_mode", "brush") or "brush").strip().lower()
        self.mode = mode if mode in ("brush", "click_range") else "brush"
        self.radius_px = int(
            clamp(settings.get("foot_pin_radius_px", 55), MIN_RADIUS_PX, MAX_RADIUS_PX)
        )
        self.floor_y = float(
            clamp(settings.get("foot_pin_floor_y", 0.0), -100000.0, 100000.0)
        )
        self.floor_snap_range = float(
            clamp(settings.get("foot_pin_snap_range", 15.0), MIN_SNAP_RANGE, MAX_SNAP_RANGE)
        )
        self.falloff_frames = int(
            clamp(
                settings.get("foot_pin_falloff_frames", 4),
                MIN_FALLOFF_FRAMES,
                MAX_FALLOFF_FRAMES,
            )
        )
        self.lock_rotation = bool(settings.get("foot_pin_lock_rotation", False))
        self.auto_tangents = bool(settings.get("foot_pin_auto_tangents", True))
        self.window_enabled = bool(settings.get("window_enabled", False))
        self.window_frames = int(clamp(settings.get("window_frames", 30), 3, 240))

    def _save_settings(self):
        self._persist_settings(
            {
                "foot_pin_mode": str(self.mode),
                "foot_pin_radius_px": int(self.radius_px),
                "foot_pin_floor_y": float(self.floor_y),
                "foot_pin_snap_range": float(self.floor_snap_range),
                "foot_pin_falloff_frames": int(self.falloff_frames),
                "foot_pin_lock_rotation": bool(self.lock_rotation),
                "foot_pin_auto_tangents": bool(self.auto_tangents),
                "window_enabled": bool(self.window_enabled),
                "window_frames": int(self.window_frames),
            }
        )

    def _surface_is_visible(self):
        if self.surface is None or not valid_widget(self.surface):
            return True
        is_vis = getattr(self.surface, "isVisible", None)
        if callable(is_vis):
            try:
                return bool(is_vis())
            except Exception:
                return True
        return True

    def _cursor_in_viewer(self, cursor):
        if not self._surface_is_visible() or self._overlay_rect is None:
            return False
        if cursor is None:
            return True
        rx, ry, rw, rh = (
            float(self._overlay_rect[0]),
            float(self._overlay_rect[1]),
            float(self._overlay_rect[2]),
            float(self._overlay_rect[3]),
        )
        if rw <= 0.0 or rh <= 0.0:
            return False
        cx, cy = float(cursor[0]), float(cursor[1])
        return rx <= cx <= (rx + rw) and ry <= cy <= (ry + rh)

    def _cursor_in_timeline(self, cursor):
        if cursor is None or self._timeline_overlay is None:
            return False
        try:
            return bool(self._timeline_overlay.contains_global_point(cursor))
        except Exception:
            return False

    @staticmethod
    def _is_external_context(payload):
        return bool(
            payload.get("popup_or_modal")
            or payload.get("outside_surface_window")
        )

    def native_wheel_scope_rects(self):
        if self._is_stroking():
            return None
        if not self._surface_is_visible() or self._overlay_rect is None:
            return ()
        return (tuple(int(v) for v in self._overlay_rect),)

    def _on_overlay_rect_changed(self):
        super(FootPinController, self)._on_overlay_rect_changed()
        self._sync_wheel_ownership()

    def _on_surface_visibility_changed(self, visible):
        super(FootPinController, self)._on_surface_visibility_changed(visible)
        if not visible and self._overlay is not None:
            try:
                self._overlay.hide()
            except Exception:
                pass
        self._sync_wheel_ownership()

    def _create_control_bar(self):
        if qt_application_instance() is None:
            return None
        sweep_stale_motion_path_toolbars()
        bar = FootPinControlBar(
            callbacks={
                "toggle_mode": self._toolbar_toggle_mode,
                "radius_down": self._toolbar_radius_down,
                "cycle_radius": self._toolbar_cycle_radius,
                "radius_up": self._toolbar_radius_up,
                "snap_down": self._toolbar_snap_down,
                "cycle_snap": self._toolbar_cycle_snap,
                "snap_up": self._toolbar_snap_up,
                "snap_under_foot": self._toolbar_snap_under_foot,
                "flip_side": self._toolbar_flip_side,
                "range_down": self._toolbar_range_down,
                "range_up": self._toolbar_range_up,
                "axis_x": self._toolbar_axis_x,
                "axis_y": self._toolbar_axis_y,
                "axis_z": self._toolbar_axis_z,
                "floor_down": self._toolbar_floor_down,
                "floor_up": self._toolbar_floor_up,
                "floor_pick": self._toolbar_floor_pick,
                "floor_zero": self._toolbar_floor_zero,
                "falloff_down": self._toolbar_falloff_down,
                "cycle_falloff": self._toolbar_cycle_falloff,
                "falloff_up": self._toolbar_falloff_up,
                "toggle_rot": self._toolbar_toggle_rotation,
                "toggle_tan": self._toolbar_toggle_tangents,
                "apply_staged": self._toolbar_apply_staged,
                "cancel_staged": self._toolbar_cancel_staged,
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
            mode=self.mode,
            staged=self.staged,
            radius_px=self.radius_px,
            floor_y=self.floor_y,
            floor_snap_range=self.floor_snap_range,
            falloff_frames=self.falloff_frames,
            lock_rotation=self.lock_rotation,
            auto_tangents=self.auto_tangents,
            bwd_frames=self._bwd_frames,
            fwd_frames=self._fwd_frames,
            active_range_side=self._active_range_side,
            axis_move_axis=self._axis_move_axis,
        )
        if self._overlay_rect is not None:
            bar.position_in_rect(self._overlay_rect)

    def _toolbar_finish_axis_move_if_active(self):
        if self._axis_move_axis is not None:
            self._confirm_axis_move()

    def _toolbar_toggle_mode(self):
        self._switch_mode()
        self._update_overlay()

    def _toolbar_radius_down(self):
        self._toolbar_finish_axis_move_if_active()
        self.radius_px = int(
            clamp(self.radius_px - RADIUS_STEP_PX, MIN_RADIUS_PX, MAX_RADIUS_PX)
        )
        self._save_settings()
        self._update_overlay()

    def _toolbar_radius_up(self):
        self._toolbar_finish_axis_move_if_active()
        self.radius_px = int(
            clamp(self.radius_px + RADIUS_STEP_PX, MIN_RADIUS_PX, MAX_RADIUS_PX)
        )
        self._save_settings()
        self._update_overlay()

    def _toolbar_cycle_radius(self):
        self._toolbar_finish_axis_move_if_active()
        nxt = RADIUS_PRESETS_PX[0]
        for preset in RADIUS_PRESETS_PX:
            if preset > int(self.radius_px):
                nxt = preset
                break
        self.radius_px = int(clamp(nxt, MIN_RADIUS_PX, MAX_RADIUS_PX))
        self._save_settings()
        self._update_overlay()

    def _toolbar_snap_down(self):
        self._toolbar_finish_axis_move_if_active()
        step = 0.5 if self._shift_down else SNAP_RANGE_STEP
        self.floor_snap_range = float(
            clamp(self.floor_snap_range - step, MIN_SNAP_RANGE, MAX_SNAP_RANGE)
        )
        self._save_settings()
        if self.staged:
            self._recompute_staged_preview()
        self._update_overlay()

    def _toolbar_snap_up(self):
        self._toolbar_finish_axis_move_if_active()
        step = 0.5 if self._shift_down else SNAP_RANGE_STEP
        self.floor_snap_range = float(
            clamp(self.floor_snap_range + step, MIN_SNAP_RANGE, MAX_SNAP_RANGE)
        )
        self._save_settings()
        if self.staged:
            self._recompute_staged_preview()
        self._update_overlay()

    def _toolbar_cycle_snap(self):
        self._toolbar_finish_axis_move_if_active()
        nxt = SNAP_RANGE_PRESETS[0]
        for preset in SNAP_RANGE_PRESETS:
            if preset > float(self.floor_snap_range) + 1e-4:
                nxt = preset
                break
        self.floor_snap_range = float(clamp(nxt, MIN_SNAP_RANGE, MAX_SNAP_RANGE))
        self._save_settings()
        if self.staged:
            self._recompute_staged_preview()
        self._update_overlay()

    def _toolbar_snap_under_foot(self):
        self._toolbar_finish_axis_move_if_active()
        if self.mode == "click_range" and not self.staged:
            self._stage_click_under_foot()
            self._update_overlay()

    def _toolbar_flip_side(self):
        self._toolbar_finish_axis_move_if_active()
        self._flip_range_side()

    def _toolbar_adjust_range(self, step):
        self._toolbar_finish_axis_move_if_active()
        if self.mode != "click_range" or not self.staged or self._click_anchor_ticks is None:
            return
        self._cancel_range_settle_timer()
        frame_ticks = max(1, int(frame_ticks_for_context(self.context)))
        if self._active_range_side == "backward":
            self._bwd_frames = max(0, int(self._bwd_frames) + int(step))
            edge_ticks = int(self._click_anchor_ticks) - int(self._bwd_frames) * frame_ticks
        else:
            self._fwd_frames = max(0, int(self._fwd_frames) + int(step))
            edge_ticks = int(self._click_anchor_ticks) + int(self._fwd_frames) * frame_ticks
        self._active_direction = self._active_range_side
        self._range_unpinned_preview = False
        self._recompute_staged_preview()
        self._goto_ticks(edge_ticks)
        self._sync_camera_and_projection()
        self._update_overlay()

    def _toolbar_range_down(self):
        self._toolbar_adjust_range(-1)

    def _toolbar_range_up(self):
        self._toolbar_adjust_range(1)

    def _toolbar_toggle_axis(self, axis):
        axis = str(axis or "").lower()
        if not self._axis_allowed(axis):
            return
        self._cancel_range_settle_timer()
        if self._axis_move_axis == axis:
            self._confirm_axis_move()
        elif self._axis_move_axis is not None:
            self._switch_axis_move(axis)
        else:
            self._start_axis_move(axis, from_drag=False)
        self._update_overlay()

    def _toolbar_axis_x(self):
        self._toolbar_toggle_axis("x")

    def _toolbar_axis_y(self):
        self._toolbar_toggle_axis("y")

    def _toolbar_axis_z(self):
        self._toolbar_toggle_axis("z")

    def _toolbar_floor_down(self):
        self._toolbar_finish_axis_move_if_active()
        self._cancel_range_settle_timer()
        self._active_direction = (
            self._active_range_side
            if (self.mode == "click_range" and self.staged)
            else None
        )
        delta = FLOOR_Y_FINE_STEP if self._shift_down else FLOOR_Y_STEP
        self._set_floor_y(self.floor_y - delta)
        self._update_overlay()

    def _toolbar_floor_up(self):
        self._toolbar_finish_axis_move_if_active()
        self._cancel_range_settle_timer()
        self._active_direction = (
            self._active_range_side
            if (self.mode == "click_range" and self.staged)
            else None
        )
        delta = FLOOR_Y_FINE_STEP if self._shift_down else FLOOR_Y_STEP
        self._set_floor_y(self.floor_y + delta)
        self._update_overlay()

    def _toolbar_floor_pick(self):
        self._toolbar_finish_axis_move_if_active()
        self._cancel_range_settle_timer()
        self._active_direction = (
            self._active_range_side
            if (self.mode == "click_range" and self.staged)
            else None
        )
        self._pick_floor_y_from_target()
        self._update_overlay()

    def _toolbar_floor_zero(self):
        self._toolbar_finish_axis_move_if_active()
        self._cancel_range_settle_timer()
        self._active_direction = (
            self._active_range_side
            if (self.mode == "click_range" and self.staged)
            else None
        )
        self._set_floor_y(0.0)
        self._update_overlay()

    def _toolbar_set_falloff(self, new_frames):
        self._toolbar_finish_axis_move_if_active()
        self._cancel_range_settle_timer()
        clamped = int(clamp(new_frames, MIN_FALLOFF_FRAMES, MAX_FALLOFF_FRAMES))
        need_repin = bool(self._range_unpinned_preview)
        self._range_unpinned_preview = False
        if self.mode == "click_range" and self.staged:
            self._active_direction = self._active_range_side
        if clamped != self.falloff_frames:
            self.falloff_frames = clamped
            self._save_settings()
            need_repin = True
        if self.staged and need_repin:
            self._recompute_staged_preview()
        self._update_overlay()

    def _toolbar_falloff_down(self):
        self._toolbar_set_falloff(self.falloff_frames - 1)

    def _toolbar_falloff_up(self):
        self._toolbar_set_falloff(self.falloff_frames + 1)

    def _toolbar_cycle_falloff(self):
        nxt = FALLOFF_PRESETS_FRAMES[0]
        for preset in FALLOFF_PRESETS_FRAMES:
            if preset > int(self.falloff_frames):
                nxt = preset
                break
        self._toolbar_set_falloff(nxt)

    def _toolbar_toggle_rotation(self):
        self._toolbar_finish_axis_move_if_active()
        self._cancel_range_settle_timer()
        self.lock_rotation = not self.lock_rotation
        self._save_settings()
        if self.staged:
            self._range_unpinned_preview = False
            self._active_direction = (
                self._active_range_side if self.mode == "click_range" else None
            )
            self._recompute_staged_preview()
        self._update_overlay()

    def _toolbar_toggle_tangents(self):
        self._toolbar_finish_axis_move_if_active()
        self._cancel_range_settle_timer()
        self.auto_tangents = not self.auto_tangents
        self._save_settings()
        if self.staged:
            self._range_unpinned_preview = False
            self._active_direction = (
                self._active_range_side if self.mode == "click_range" else None
            )
            self._recompute_staged_preview()
        self._update_overlay()

    def _toolbar_apply_staged(self):
        self._toolbar_finish_axis_move_if_active()
        if self.staged:
            self._commit_staged()
            self._update_overlay()

    def _toolbar_cancel_staged(self):
        self._toolbar_finish_axis_move_if_active()
        if self.staged:
            self._cancel_staged()
            self._update_overlay()

    def _on_ui_event(self, watched, event):
        super(FootPinController, self)._on_ui_event(watched, event)
        if not self.active or self._is_stroking():
            return False
        try:
            etype = event.type()
            ename = str(getattr(etype, "name", etype))
        except Exception:
            return False
        if ename in ("Wheel", "MouseButtonRelease"):
            self._schedule_projection_refresh(45)
        return False

    def _sync_wheel_ownership(self):
        if self.staged:
            self.handles_wheel = True
            self.wheel_requires_shift = False
            self.wheel_exclusive = True
        elif self.mode == "brush":
            self.handles_wheel = True
            self.wheel_requires_shift = True
            self.wheel_exclusive = False
        else:
            self.handles_wheel = False
            self.wheel_requires_shift = False
            self.wheel_exclusive = False

        input_svc = getattr(self.context, "input", None)
        refresher = getattr(input_svc, "refresh_owner_wheel_mode", None)
        if callable(refresher):
            try:
                refresher(self)
            except Exception:
                pass

    def _capture_targets(self):
        return capture_foot_pin_targets(self.context)

    def start(self):
        if self.active:
            return True
        if not self._has_initial_targets:
            self.targets = self._capture_targets()
            self._has_initial_targets = True
        started = super(FootPinController, self).start()
        if not started:
            return False
        self._timeline_overlay = FootPinTimelineOverlayController(self.context)
        if self.mode == "click_range":
            self._stage_click_under_foot()
        self._sync_wheel_ownership()
        self._update_overlay(repaint_immediately=True)
        return True

    def stop(self):
        global _ACTIVE_FOOT_PIN
        try:
            if self.active:
                self._cancel_staged()
            if self._timeline_overlay is not None:
                self._timeline_overlay.destroy()
                self._timeline_overlay = None
            self._cancel_range_settle_timer()
            self._dragging_timeline_handle = None
            self._hovered_timeline_handle = None
            self._external_drag_active = False
            self._external_drag_button = None
            self._clear_axis_move_state()
            self.handles_wheel = False
            self.wheel_requires_shift = False
            self.wheel_exclusive = False
            super(FootPinController, self).stop()
        finally:
            if _ACTIVE_FOOT_PIN is self:
                _ACTIVE_FOOT_PIN = None

    def _begin_staged(self):
        self._commit_staged()
        self._sync_camera_and_projection()
        self._staged_undo = self.context.undo.begin(self.undo_label)
        self._staged_snapshots = {}
        self._active_plans = {}
        for target in self.targets:
            if target.property is not None:
                self._staged_undo.add_property(target.property)
            if target.rotation_property is not None:
                self._staged_undo.add_property(target.rotation_property)
            self._staged_snapshots[target] = target.capture_pin_snapshot()
        self._stroke_snapshots = self._staged_snapshots
        self.staged = True
        self._sync_wheel_ownership()

    def _commit_staged(self):
        if not self.staged:
            return False
        self._cancel_range_settle_timer()
        self._dragging_timeline_handle = None
        self._hovered_timeline_handle = None
        if self._range_unpinned_preview:
            self._range_unpinned_preview = False
            self._recompute_staged_preview()
        if self._staged_undo is not None:
            try:
                self._staged_undo.commit()
            except Exception:
                pass
            self._staged_undo = None
        for target in self.targets:
            target.commit_pin_snapshot(context=self.context)
        self._clear_staged_state()
        self._reproject_all_targets()
        self._request_eval(include_fcurve=True)
        self._sync_wheel_ownership()
        return True

    def _cancel_staged(self):
        self._cancel_range_settle_timer()
        self._dragging_timeline_handle = None
        self._hovered_timeline_handle = None
        if not self.staged:
            self.painting = False
            self.dragging_click = False
            return False
        for target, snap in self._staged_snapshots.items():
            target.restore_pin_snapshot(snap)
        if self._staged_undo is not None:
            try:
                self._staged_undo.cancel()
            except Exception:
                pass
            self._staged_undo = None
        if self.mode == "click_range" and self._anchor_saved_time is not None:
            self._goto_time_obj(self._anchor_saved_time)
        self._clear_staged_state()
        self._sync_camera_and_projection(force=True)
        self._request_eval(include_fcurve=True)
        self._sync_wheel_ownership()
        return True

    def _clear_staged_state(self):
        self.staged = False
        self.painting = False
        self.dragging_click = False
        self._staged_snapshots = {}
        self._stroke_snapshots = {}
        self._active_plans = {}
        self._painted_by_target = {}
        self._click_anchor_ticks = None
        self._click_world_xz = None
        self._bwd_frames = 0
        self._fwd_frames = 0
        self._anchor_saved_time = None
        self._range_unpinned_preview = False
        self._active_range_side = "forward"
        self._active_direction = None
        self._cancel_range_settle_timer()
        self._dragging_timeline_handle = None
        self._hovered_timeline_handle = None
        self._drag_start_hit_xz = None
        self._drag_start_pin_xz = None
        self._drag_start_floor_y = None
        self._external_drag_active = False
        self._external_drag_button = None
        self._brush_circle_visible = False
        self._clear_axis_move_state()
        self._ghost_screen_points = {}

    def _stage_click_under_foot(self):
        if not self.targets:
            return False
        anchor_t = current_local_time_ticks(self.context)
        if anchor_t is None and self.targets[0].grid_times:
            anchor_t = self.targets[0].grid_times[0]
        if anchor_t is None:
            return False
        system = getattr(self.context, "system", None)
        saved_obj = getattr(system, "LocalTime", None) if system is not None else None
        anchor_worlds = [
            target.evaluate_world_at(int(anchor_t), context=self.context)
            for target in self.targets
        ]
        count = float(len(anchor_worlds))
        cx = sum(float(p[0]) for p in anchor_worlds) / count
        cz = sum(float(p[2]) for p in anchor_worlds) / count
        self._begin_staged()
        self._cancel_range_settle_timer()
        self._dragging_timeline_handle = None
        self._hovered_timeline_handle = None
        self._click_anchor_ticks = int(anchor_t)
        self._anchor_saved_time = saved_obj
        self._click_world_xz = (float(cx), float(cz))
        self._bwd_frames = 0
        self._fwd_frames = 0
        self._range_unpinned_preview = False
        self._active_range_side = "forward"
        self._active_direction = "forward"
        self._recompute_staged_preview()
        return True

    def _cancel_range_settle_timer(self):
        timer = self._range_settle_timer
        self._range_settle_timer = None
        if timer is None:
            return
        try:
            timer.stop()
            timer.deleteLater()
        except Exception:
            pass

    def _on_range_settle_timeout(self):
        self._range_settle_timer = None
        if not self.active or not self.staged:
            return
        self._settle_range_preview()

    def _schedule_range_settle(self):
        self._cancel_range_settle_timer()
        qt_core = _qt_core_module()
        if qt_core is None:
            return
        try:
            timer = qt_core.QTimer()
            timer.setSingleShot(True)
            timer.timeout.connect(self._on_range_settle_timeout)
            timer.start(int(RANGE_SETTLE_DELAY_MS))
            self._range_settle_timer = timer
        except Exception:
            self._range_settle_timer = None

    def _settle_range_preview(self):
        self._cancel_range_settle_timer()
        if not self.staged:
            return False
        if not self._range_unpinned_preview:
            return False
        self._range_unpinned_preview = False
        self._recompute_staged_preview()
        cur_t = current_local_time_ticks(self.context)
        if cur_t is not None:
            self._goto_ticks(cur_t)
        self._sync_camera_and_projection()
        self._update_overlay()
        return True

    def _flip_range_side(self):
        if self.mode != "click_range" or not self.staged:
            return False
        self._cancel_range_settle_timer()
        if self._range_unpinned_preview:
            self._range_unpinned_preview = False
            self._recompute_staged_preview()
        self._active_range_side = (
            "backward" if self._active_range_side == "forward" else "forward"
        )
        self._active_direction = self._active_range_side
        if self._click_anchor_ticks is not None:
            frame_ticks = max(1, int(frame_ticks_for_context(self.context)))
            if self._active_range_side == "forward":
                target_ticks = int(self._click_anchor_ticks) + int(self._fwd_frames) * frame_ticks
            else:
                target_ticks = int(self._click_anchor_ticks) - int(self._bwd_frames) * frame_ticks
            self._goto_ticks(target_ticks)
        self._sync_camera_and_projection()
        self._update_overlay()
        return True

    def _update_timeline_handle_drag(self, global_cursor):
        if (
            not self.staged
            or self._timeline_overlay is None
            or self._click_anchor_ticks is None
            or self._dragging_timeline_handle not in ("start", "end")
        ):
            return False
        frame_ticks = max(1, int(frame_ticks_for_context(self.context)))
        frame = self._timeline_overlay.global_x_to_frame(global_cursor[0], frame_ticks)
        if frame is None:
            return False
        anchor_frame = int(round(float(self._click_anchor_ticks) / float(frame_ticks)))
        if self._dragging_timeline_handle == "start":
            self._bwd_frames = max(0, anchor_frame - int(frame))
            self._active_range_side = "backward"
            edge_ticks = int(self._click_anchor_ticks) - int(self._bwd_frames) * frame_ticks
        else:
            self._fwd_frames = max(0, int(frame) - anchor_frame)
            self._active_range_side = "forward"
            edge_ticks = int(self._click_anchor_ticks) + int(self._fwd_frames) * frame_ticks
        self._active_direction = self._active_range_side
        self._range_unpinned_preview = True
        self._recompute_staged_preview()
        self._goto_ticks(edge_ticks)
        self._sync_camera_and_projection()
        return True

    def _request_eval(self, include_fcurve=False):
        try:
            if include_fcurve:
                self.context.evaluation.request_fcurve()
            self.context.evaluation.request()
        except Exception:
            pass

    def _goto_time_obj(self, time_obj):
        player = getattr(self.context, "player_control", None)
        scene = getattr(self.context, "scene", None)
        if player is None or time_obj is None:
            return
        try:
            player.Goto(time_obj)
            if scene is not None:
                scene.Evaluate()
        except Exception:
            pass

    def _goto_ticks(self, t_ticks):
        player = getattr(self.context, "player_control", None)
        scene = getattr(self.context, "scene", None)
        if player is None:
            return
        try:
            player.Goto(_make_fbtime(int(t_ticks)))
            if scene is not None:
                scene.Evaluate()
        except Exception:
            pass

    def _recompute_staged_preview(self):
        if not self.staged:
            return False
        # Restore baseline curves first so original samplers and key-time probes
        # never read previously applied preview/pinned values when falloff changes.
        for target in self.targets:
            snap = self._staged_snapshots.get(target)
            if snap is not None:
                target.restore_pin_snapshot(snap)

        frame_ticks = frame_ticks_for_context(self.context)
        any_changed = False
        plans = {}

        if self.mode == "brush":
            for target in self.targets:
                snap = self._staged_snapshots.get(target)
                if snap is None:
                    continue
                painted = self._painted_by_target.get(target) or set()
                if not painted:
                    continue
                orig_rots = (
                    snap["orig_rotations"]
                    if snap.get("orig_rotations") is not None
                    else (target.orig_rotations if self.lock_rotation else ())
                )
                if self.lock_rotation and snap.get("orig_rotations") is None:
                    snap["orig_rotations"] = [list(r) for r in orig_rots]
                plan = compute_brush_pin_plan(
                    grid_times=target.grid_times,
                    orig_world_positions=snap["world_positions"],
                    painted_indices=painted,
                    floor_y=self.floor_y,
                    floor_y_offset=target.floor_y_offset,
                    floor_snap_range=self.floor_snap_range,
                    falloff_frames=self.falloff_frames,
                    frame_ticks=frame_ticks,
                    orig_rotations=orig_rots,
                    lock_rotation=self.lock_rotation,
                    existing_times=target.existing_translation_times(),
                    parent_animated=target.parent_animated,
                )
                plans[target] = plan
                if self._range_unpinned_preview:
                    any_changed = True
                elif target.apply_pin_plan(
                    plan,
                    snap,
                    auto_tangents=self.auto_tangents,
                    context=self.context,
                ):
                    any_changed = True
        else:
            if self._click_anchor_ticks is None or self._click_world_xz is None:
                return False
            anchor_worlds = [
                target.evaluate_world_at(self._click_anchor_ticks, context=self.context)
                if target not in self._staged_snapshots
                else self._snapshot_world_at(target, self._click_anchor_ticks)
                for target in self.targets
            ]
            per_target_xz = compute_multi_target_click_xz(
                self._click_world_xz, anchor_worlds
            )
            for target, xz in zip(self.targets, per_target_xz):
                snap = self._staged_snapshots.get(target)
                if snap is None:
                    continue
                orig_rots = (
                    snap["orig_rotations"]
                    if snap.get("orig_rotations") is not None
                    else (target.orig_rotations if self.lock_rotation else ())
                )
                if self.lock_rotation and snap.get("orig_rotations") is None:
                    snap["orig_rotations"] = [list(r) for r in orig_rots]
                plan = compute_click_range_pin_plan(
                    grid_times=target.grid_times,
                    orig_world_positions=snap["world_positions"],
                    anchor_ticks=self._click_anchor_ticks,
                    bwd_frames=self._bwd_frames,
                    fwd_frames=self._fwd_frames,
                    frame_ticks=frame_ticks,
                    target_world_xz=xz,
                    floor_y=self.floor_y,
                    floor_y_offset=target.floor_y_offset,
                    falloff_frames=self.falloff_frames,
                    orig_world_sampler=lambda t, _tgt=target: self._snapshot_world_at(_tgt, t),
                    orig_rotations=orig_rots,
                    orig_rot_sampler=lambda t, _tgt=target: _tgt._evaluate_rot_at(t),
                    lock_rotation=self.lock_rotation,
                    existing_times=target.existing_translation_times(),
                    parent_animated=target.parent_animated,
                )
                plans[target] = plan
                if self._range_unpinned_preview:
                    any_changed = True
                elif target.apply_pin_plan(
                    plan,
                    snap,
                    auto_tangents=self.auto_tangents,
                    context=self.context,
                ):
                    any_changed = True

        self._active_plans = plans
        self._reproject_all_targets()
        self._request_eval(include_fcurve=True)
        return any_changed

    def _snapshot_world_at(self, target, t_ticks):
        snap = self._staged_snapshots.get(target)
        if snap is not None:
            g_idx = target.grid_index_by_time.get(int(t_ticks))
            if g_idx is not None and 0 <= g_idx < len(snap["world_positions"]):
                return list(snap["world_positions"][g_idx])
        return target.evaluate_world_at(t_ticks, context=self.context)

    def _is_disconnected_brush_hit(self, hits_by_target):
        if not self.staged or not self._painted_by_target:
            return False
        for target, hits in hits_by_target.items():
            if not hits:
                continue
            existing = self._painted_by_target.get(target)
            if not existing:
                continue
            for idx in hits:
                if any(abs(int(idx) - int(prev)) <= 2 for prev in existing):
                    return False
        return any(bool(h) for h in hits_by_target.values())

    def _paint_brush_at(self, global_cursor):
        self._sync_camera_and_projection()
        if self._overlay_rect is None:
            return False
        local_cursor = local_cursor_in_rect(global_cursor, self._overlay_rect)
        time_bounds = self._active_time_bounds()
        hits_by_target = {}
        for target in self.targets:
            screen_pts = self._screen_points.get(target)
            if not screen_pts:
                continue
            hits = collect_brush_hit_indices(
                screen_pts,
                target.grid_times,
                local_cursor,
                self.radius_px,
                time_bounds=time_bounds,
            )
            if hits:
                hits_by_target[target] = hits

        if not hits_by_target:
            return False

        if not self.staged:
            self._begin_staged()
        elif not self.painting and self._is_disconnected_brush_hit(hits_by_target):
            self._commit_staged()
            self._begin_staged()

        added_new = False
        for target, hits in hits_by_target.items():
            bucket = self._painted_by_target.setdefault(target, set())
            before = len(bucket)
            bucket.update(hits)
            if len(bucket) != before:
                added_new = True

        self.painting = True
        if added_new or not self._active_plans:
            return self._recompute_staged_preview()
        return False

    def _raycast_cursor_to_floor(self, global_cursor):
        if self._overlay_rect is None:
            return None
        return raycast_floor_plane(
            self.camera,
            global_cursor,
            self._overlay_rect,
            self.inv_view_proj,
            floor_y=self.floor_y,
        )

    def _pick_floor_y_from_target(self):
        if not self.targets:
            return False
        target = self.targets[0]
        cur_t = self._last_local_time
        if cur_t is None:
            cur_t = current_local_time_ticks(self.context)
        if cur_t is not None:
            world_pt = target.evaluate_world_at(cur_t, context=self.context)
        elif target.world_positions:
            world_pt = target.world_positions[0]
        else:
            return False
        new_floor_y = round(float(world_pt[1]) - float(target.floor_y_offset), 3)
        self.floor_y = float(clamp(new_floor_y, -100000.0, 100000.0))
        self._save_settings()
        if self.staged:
            self._range_unpinned_preview = False
            self._recompute_staged_preview()
        return True

    def _set_floor_y(self, new_y):
        self.floor_y = float(clamp(new_y, -100000.0, 100000.0))
        self._save_settings()
        if self.staged:
            self._range_unpinned_preview = False
            self._recompute_staged_preview()

    def _clear_axis_move_state(self):
        self._axis_move_axis = None
        self._axis_move_from_drag = False
        self._axis_start_xz = None
        self._axis_start_floor_y = float(self.floor_y)
        self._axis_seg_xz = None
        self._axis_seg_floor_y = float(self.floor_y)
        self._axis_seg_cursor = None
        self._axis_precision_active = False
        self._axis_numeric.clear()
        self._axis_guide.clear()

    def _axis_allowed(self, axis):
        axis = str(axis or "").lower()
        if self.mode == "click_range":
            return bool(self.staged and axis in ("x", "y", "z"))
        return bool(self.mode == "brush" and axis == "y")

    def _axis_center_world(self):
        if self.mode == "click_range" and self._click_world_xz is not None:
            return [
                float(self._click_world_xz[0]),
                float(self.floor_y),
                float(self._click_world_xz[1]),
            ]
        if self.targets:
            target = self.targets[0]
            cur_t = self._last_local_time
            if cur_t is None:
                cur_t = current_local_time_ticks(self.context)
            if cur_t is not None:
                pt = target.evaluate_world_at(cur_t, context=self.context)
                return [float(pt[0]), float(self.floor_y), float(pt[2])]
            if target.world_positions:
                pt = target.world_positions[0]
                return [float(pt[0]), float(self.floor_y), float(pt[2])]
        return [0.0, float(self.floor_y), 0.0]

    def _precision_multiplier(self, shift_down):
        if not shift_down:
            return 1.0
        policy = getattr(self.context, "policy", None)
        return float(getattr(policy, "precision_multiplier", 0.25))

    def _start_axis_move(self, axis, from_drag=False):
        axis = str(axis or "").lower()
        if not self._axis_allowed(axis):
            return False
        need_recompute = bool(self._range_unpinned_preview)
        self._range_unpinned_preview = False
        self._active_direction = None
        if need_recompute and self.staged:
            self._recompute_staged_preview()
        self._sync_camera_and_projection()
        if from_drag and self._drag_start_pin_xz is not None:
            start_xz = tuple(float(v) for v in self._drag_start_pin_xz)
        elif self._click_world_xz is not None:
            start_xz = tuple(float(v) for v in self._click_world_xz)
        else:
            start_xz = None
        if from_drag and self._drag_start_floor_y is not None:
            start_floor_y = float(self._drag_start_floor_y)
        else:
            start_floor_y = float(self.floor_y)

        self._axis_start_xz = start_xz
        self._axis_start_floor_y = start_floor_y
        if from_drag:
            if start_xz is not None:
                self._click_world_xz = tuple(start_xz)
            self.floor_y = float(start_floor_y)

        self._axis_seg_xz = tuple(self._click_world_xz) if self._click_world_xz is not None else None
        self._axis_seg_floor_y = float(self.floor_y)
        self._axis_seg_cursor = tuple(float(v) for v in self._cursor_global)
        self._axis_precision_active = bool(self._shift_down)
        self._axis_numeric.clear()
        self._axis_guide.clear()
        self._axis_move_axis = axis
        self._axis_move_from_drag = bool(from_drag)
        if from_drag and self.staged:
            self._recompute_staged_preview()
        return True

    def _rebase_axis_segment(self, cursor, shift_down):
        self._axis_seg_xz = tuple(self._click_world_xz) if self._click_world_xz is not None else None
        self._axis_seg_floor_y = float(self.floor_y)
        self._axis_seg_cursor = tuple(float(v) for v in cursor)
        self._axis_precision_active = bool(shift_down)

    def _compute_axis_delta(self, axis, global_cursor):
        anchor = (
            self._axis_seg_cursor
            if self._axis_seg_cursor is not None
            else tuple(float(v) for v in global_cursor)
        )
        precision = self._precision_multiplier(self._axis_precision_active)
        eff_cursor = (
            float(anchor[0]) + (float(global_cursor[0]) - float(anchor[0])) * precision,
            float(anchor[1]) + (float(global_cursor[1]) - float(anchor[1])) * precision,
        )
        base_xz = (
            self._axis_seg_xz
            if self._axis_seg_xz is not None
            else self._click_world_xz
        )
        if base_xz is not None:
            base_3d = [float(base_xz[0]), float(self._axis_seg_floor_y), float(base_xz[1])]
        else:
            base_3d = self._axis_center_world()
            base_3d[1] = float(self._axis_seg_floor_y)
        direction = GLOBAL_AXES[axis]
        if (
            self.camera is not None
            and self.inv_view_proj is not None
            and self._overlay_rect is not None
        ):
            ray0 = screen_ray(self.camera, anchor, self._overlay_rect, self.inv_view_proj)
            ray1 = screen_ray(self.camera, eff_cursor, self._overlay_rect, self.inv_view_proj)
            if ray0 is not None and ray1 is not None:
                t0 = closest_axis_param(ray0[0], ray0[1], base_3d, direction)
                t1 = closest_axis_param(ray1[0], ray1[1], base_3d, direction)
                if t0 is not None and t1 is not None:
                    return float(t1 - t0)

        dx = (float(global_cursor[0]) - float(anchor[0])) * precision * 0.25
        dy = (float(global_cursor[1]) - float(anchor[1])) * precision * 0.25
        if self.camera is not None:
            view_right, view_up, _view_depth = camera_axes(self.camera)
        else:
            view_right, view_up = [1.0, 0.0, 0.0], [0.0, 1.0, 0.0]
        raw_offset = [
            float(view_right[i]) * dx + float(view_up[i]) * (-dy)
            for i in range(3)
        ]
        proj = float(dot(raw_offset, direction))
        if abs(proj) >= 1e-4:
            return proj
        return float(-dy if axis == "y" else dx)

    def _apply_axis_displacement(self, base_xz, base_floor_y, delta):
        axis = self._axis_move_axis
        if axis == "x" and base_xz is not None:
            self._click_world_xz = (float(base_xz[0]) + float(delta), float(base_xz[1]))
        elif axis == "z" and base_xz is not None:
            self._click_world_xz = (float(base_xz[0]), float(base_xz[1]) + float(delta))
        elif axis == "y":
            self.floor_y = float(
                clamp(float(base_floor_y) + float(delta), -100000.0, 100000.0)
            )
        if self.staged:
            self._recompute_staged_preview()

    def _apply_axis_move_current(self):
        if self._axis_move_axis is None:
            return
        numeric_val = self._axis_numeric.value
        if numeric_val is not None:
            self._apply_axis_displacement(
                self._axis_start_xz,
                self._axis_start_floor_y,
                numeric_val,
            )
            return
        delta = self._compute_axis_delta(self._axis_move_axis, self._cursor_global)
        self._apply_axis_displacement(
            self._axis_seg_xz,
            self._axis_seg_floor_y,
            delta,
        )

    def _switch_axis_move(self, new_axis):
        new_axis = str(new_axis or "").lower()
        if not self._axis_allowed(new_axis):
            return False
        if self._axis_start_xz is not None:
            self._click_world_xz = tuple(self._axis_start_xz)
        self.floor_y = float(self._axis_start_floor_y)
        self._axis_move_axis = new_axis
        self._axis_guide.clear()
        self._rebase_axis_segment(self._cursor_global, self._shift_down)
        self._apply_axis_move_current()
        return True

    def _confirm_axis_move(self):
        was_y = self._axis_move_axis == "y"
        self._clear_axis_move_state()
        if was_y:
            self._save_settings()

    def _cancel_axis_move(self):
        if self._axis_start_xz is not None:
            self._click_world_xz = tuple(self._axis_start_xz)
        self.floor_y = float(self._axis_start_floor_y)
        self._clear_axis_move_state()
        if self.staged:
            self._recompute_staged_preview()

    def _current_axis_delta(self):
        axis = self._axis_move_axis
        if axis == "y":
            return float(self.floor_y) - float(self._axis_start_floor_y)
        if axis == "x" and self._click_world_xz is not None and self._axis_start_xz is not None:
            return float(self._click_world_xz[0]) - float(self._axis_start_xz[0])
        if axis == "z" and self._click_world_xz is not None and self._axis_start_xz is not None:
            return float(self._click_world_xz[1]) - float(self._axis_start_xz[1])
        return 0.0

    def _project_world_point(self, world_pt):
        if not self.targets:
            return None
        pts = self.targets[0].project(
            self.view_proj, self._overlay_rect, world_points=(world_pt,)
        )
        return pts[0] if pts else None

    def _build_foot_pin_overlay_payload(self, local_cursor):
        pinned_points = []
        falloff_points = []
        band_points = []

        for target in self.targets:
            screen_pts = self._screen_points.get(target) or ()
            plan = self._active_plans.get(target)
            if plan is not None:
                for idx in plan.pinned_grid_indices:
                    if 0 <= idx < len(screen_pts) and screen_pts[idx] is not None:
                        pinned_points.append(screen_pts[idx])
                for idx in plan.falloff_grid_indices:
                    if 0 <= idx < len(screen_pts) and screen_pts[idx] is not None:
                        falloff_points.append(screen_pts[idx])
            if self.mode == "brush":
                for idx, world_pt in enumerate(target.world_positions):
                    if idx < len(screen_pts) and screen_pts[idx] is not None:
                        if plan is not None and (
                            idx in plan.pinned_grid_indices
                            or idx in plan.falloff_grid_indices
                        ):
                            continue
                        sole_y = float(world_pt[1]) - float(target.floor_y_offset)
                        if abs(sole_y - self.floor_y) <= self.floor_snap_range:
                            band_points.append(screen_pts[idx])

        floor_ring_points = ()
        floor_cross_lines = ()
        floor_drop_line = None
        range_badge = None

        ring_xz = None
        if self.mode == "click_range" and self.staged and self._click_world_xz is not None:
            ring_xz = self._click_world_xz

        if ring_xz is not None:
            ring_3d, cx_3d, cz_3d = sample_floor_ring_world(
                ring_xz, self.floor_y, radius_world=FLOOR_RING_RADIUS_CM
            )
            if self.targets:
                t0 = self.targets[0]
                proj_ring = t0.project(
                    self.view_proj, self._overlay_rect, world_points=ring_3d
                )
                floor_ring_points = tuple(p for p in proj_ring if p is not None)
                px0 = self._project_world_point(cx_3d[0])
                px1 = self._project_world_point(cx_3d[1])
                pz0 = self._project_world_point(cz_3d[0])
                pz1 = self._project_world_point(cz_3d[1])
                lines = []
                if px0 is not None and px1 is not None:
                    lines.append((px0, px1))
                if pz0 is not None and pz1 is not None:
                    lines.append((pz0, pz1))
                floor_cross_lines = tuple(lines)

                center_2d = self._project_world_point(
                    (ring_xz[0], self.floor_y, ring_xz[1])
                )
                cur_t = self._last_local_time
                if cur_t is not None and center_2d is not None:
                    cur_w = t0.evaluate_world_at(cur_t, context=self.context)
                    foot_2d = self._project_world_point(cur_w)
                    if foot_2d is not None:
                        floor_drop_line = (foot_2d, center_2d)

        if self.staged:
            anchor_2d = None
            if self.mode == "click_range" and self._click_world_xz is not None:
                anchor_2d = self._project_world_point(
                    (self._click_world_xz[0], self.floor_y, self._click_world_xz[1])
                )
                f0 = self._frame_number(self._click_anchor_ticks)
                prefix = "RANGE" if self._range_unpinned_preview else "PIN"
                dir_tag = ""
                accent_rgba = (70, 235, 150, 225)
                if self._axis_move_axis is not None:
                    delta_val = self._current_axis_delta()
                    dir_tag = " [AXIS %s %+.2fcm]" % (
                        self._axis_move_axis.upper(),
                        delta_val,
                    )
                    accent_rgba = AXIS_BADGE_COLORS.get(
                        self._axis_move_axis, (70, 235, 150, 225)
                    )
                elif self._active_direction == "forward":
                    dir_tag = " [FWD ->]"
                    accent_rgba = (70, 235, 150, 240)
                elif self._active_direction == "backward":
                    dir_tag = " [<- BWD]"
                    accent_rgba = (80, 210, 255, 240)
                elif self._range_unpinned_preview:
                    accent_rgba = (255, 200, 75, 235)
                suffix = " (UNPINNED)" if self._range_unpinned_preview else ""
                badge_text = "%s%s [-%df | F%s | +%df]%s  Falloff %df" % (
                    prefix,
                    dir_tag,
                    int(self._bwd_frames),
                    str(f0),
                    int(self._fwd_frames),
                    suffix,
                    int(self.falloff_frames),
                )
            else:
                accent_rgba = (70, 235, 150, 225)
                if pinned_points:
                    anchor_2d = pinned_points[len(pinned_points) // 2]
                elif local_cursor is not None:
                    anchor_2d = local_cursor
                pin_count = sum(
                    len(p.pinned_grid_indices) for p in self._active_plans.values()
                )
                badge_text = "PIN %d keys  Falloff %df" % (
                    int(pin_count),
                    int(self.falloff_frames),
                )
            if anchor_2d is not None:
                range_badge = (
                    float(anchor_2d[0]) + 14.0,
                    float(anchor_2d[1]) - 22.0,
                    badge_text,
                    accent_rgba,
                )

        return {
            "pinned_points": tuple(pinned_points),
            "falloff_points": tuple(falloff_points),
            "band_points": tuple(band_points),
            "floor_ring_points": floor_ring_points,
            "floor_cross_lines": floor_cross_lines,
            "floor_drop_line": floor_drop_line,
            "range_badge": range_badge,
        }

    def _frame_number(self, t_ticks):
        if t_ticks is None:
            return "?"
        ft = max(1, int(frame_ticks_for_context(self.context)))
        return int(round(float(t_ticks) / float(ft)))

    def _build_timeline_overlay_state(self):
        frame_ticks = max(1, int(frame_ticks_for_context(self.context)))
        falloff_ticks = int(self.falloff_frames) * frame_ticks
        pinned_start_ticks = None
        pinned_end_ticks = None
        falloff_left_ticks = None
        falloff_right_ticks = None

        if self.mode == "click_range":
            anchor_ticks = self._click_anchor_ticks
            if anchor_ticks is None:
                anchor_ticks = current_local_time_ticks(self.context)
            if self.staged and anchor_ticks is not None:
                pinned_start_ticks = int(anchor_ticks) - int(self._bwd_frames) * frame_ticks
                pinned_end_ticks = int(anchor_ticks) + int(self._fwd_frames) * frame_ticks
                if falloff_ticks > 0:
                    falloff_left_ticks = pinned_start_ticks - falloff_ticks
                    falloff_right_ticks = pinned_end_ticks + falloff_ticks
        else:
            anchor_ticks = current_local_time_ticks(self.context)
            pinned_times = []
            for target, plan in self._active_plans.items():
                for idx in plan.pinned_grid_indices:
                    if 0 <= int(idx) < len(target.grid_times):
                        pinned_times.append(int(target.grid_times[int(idx)]))
            if pinned_times:
                pinned_start_ticks = min(pinned_times)
                pinned_end_ticks = max(pinned_times)
                if falloff_ticks > 0:
                    falloff_left_ticks = pinned_start_ticks - falloff_ticks
                    falloff_right_ticks = pinned_end_ticks + falloff_ticks

        anchor_frame = (
            self._frame_number(anchor_ticks)
            if anchor_ticks is not None
            else None
        )
        return {
            "anchor_ticks": int(anchor_ticks) if anchor_ticks is not None else None,
            "anchor_frame": anchor_frame,
            "pinned_start_ticks": pinned_start_ticks,
            "pinned_end_ticks": pinned_end_ticks,
            "falloff_left_ticks": falloff_left_ticks,
            "falloff_right_ticks": falloff_right_ticks,
            "bwd_frames": int(self._bwd_frames),
            "fwd_frames": int(self._fwd_frames),
            "falloff_frames": int(self.falloff_frames),
            "active_direction": self._active_direction,
            "unpinned_preview": bool(self._range_unpinned_preview),
            "mode": self.mode,
            "staged": bool(self.staged),
            "hovered_handle": self._hovered_timeline_handle,
            "dragging_handle": self._dragging_timeline_handle,
        }

    def _update_timeline_overlay(self):
        if self._timeline_overlay is None:
            return None
        return self._timeline_overlay.update(self._build_timeline_overlay_state())

    def _update_overlay(self, repaint_immediately=False, sync_bar=True):
        self._update_timeline_overlay()
        if self._overlay is None or self._overlay_rect is None:
            return
        if not self._surface_is_visible():
            try:
                self._overlay.hide()
            except Exception:
                pass
            if self._control_bar is not None:
                self._control_bar.hide()
            return
        local_x, local_y = local_cursor_in_rect(
            self._cursor_global,
            self._overlay_rect,
        )
        mode_label = "BRUSH" if self.mode == "brush" else "CLICK+RANGE"
        rot_label = "ON" if self.lock_rotation else "OFF"
        tan_label = "ON" if self.auto_tangents else "OFF"
        floor_str = "%.1f" % self.floor_y
        axis_line = None

        if self._axis_move_axis is not None:
            axis_upper = self._axis_move_axis.upper()
            delta_val = self._current_axis_delta()
            if abs(delta_val) < 0.0005:
                delta_val = 0.0
            fine_tag = " [FINE]" if self._axis_precision_active else ""
            num_tag = (
                ("  [Type: %s]" % self._axis_numeric.text)
                if self._axis_numeric.active
                else ""
            )
            if self._axis_move_axis == "y":
                hud_text = (
                    "3D Foot Pin [%s]%s | Floor Y: %.2fcm (%+.2fcm) along GLOBAL Y%s"
                    "  (Shift: Fine | Type cm | X/Y/Z: Axis | LMB/Enter: Apply | Esc/RMB: Cancel)"
                    % (
                        mode_label,
                        fine_tag,
                        float(self.floor_y),
                        delta_val,
                        num_tag,
                    )
                )
            else:
                hud_text = (
                    "3D Foot Pin [%s]%s | Move %+.2fcm along GLOBAL %s%s"
                    "  (Shift: Fine | Type cm | X/Y/Z: Axis | LMB/Enter: Apply | Esc/RMB: Cancel)"
                    % (
                        mode_label,
                        fine_tag,
                        delta_val,
                        axis_upper,
                        num_tag,
                    )
                )
            if self.camera is not None and self._overlay_rect is not None:
                axis_line = self._axis_guide.overlay_line(
                    self.camera,
                    self._overlay_rect,
                    self._axis_move_axis,
                    "global",
                    self._axis_center_world(),
                    GLOBAL_AXES[self._axis_move_axis],
                )
        elif self.mode == "brush":
            hud_text = (
                "3D Foot Pin [%s] | Floor Y: %scm | Snap: %.1fcm | Falloff: %df | R: %dpx | Rot: %s | Tan: %s"
                "  (Tab: Mode | Wheel: Falloff | Shift+Wheel/[/]: Size | -/=: Snap | Y/G/0/Up/Down: Floor | R: Rot | Enter: Pin | Esc/RMB)"
                % (
                    mode_label,
                    floor_str,
                    self.floor_snap_range,
                    int(self.falloff_frames),
                    int(self.radius_px),
                    rot_label,
                    tan_label,
                )
            )
        else:
            dir_prefix = ""
            if self._active_direction == "forward":
                dir_prefix = "[FWD ->] "
            elif self._active_direction == "backward":
                dir_prefix = "[<- BWD] "
            if self.staged:
                unpinned_tag = " [UNPINNED]" if self._range_unpinned_preview else ""
                range_str = "%s[-%df..+%df]%s" % (
                    dir_prefix,
                    int(self._bwd_frames),
                    int(self._fwd_frames),
                    unpinned_tag,
                )
            else:
                range_str = "[Space/LMB: Snap Under Foot]"
            hud_text = (
                "3D Foot Pin [%s] %s | Floor Y: %scm | Falloff: %df | Rot: %s | Tan: %s"
                "  (Wheel: +/-Range | Tab: Flip Side | Shift+Wheel: Falloff | Ctrl+Wheel: Scrub | Shift+Tab/B: Mode | LMB Drag: Move | X/Z: Axis | Y/G/0/Up/Down: Floor | R: Rot | Enter/Space/Esc)"
                % (
                    mode_label,
                    range_str,
                    floor_str,
                    int(self.falloff_frames),
                    rot_label,
                    tan_label,
                )
            )

        status = {
            "motion_paths": self._build_overlay_motion_paths(),
            "foot_pin_overlay": self._build_foot_pin_overlay_payload(
                (local_x, local_y)
            ),
            "text": hud_text,
        }
        if self._axis_move_axis is not None:
            status["axis"] = self._axis_move_axis
            status["axis_line"] = axis_line
        self._brush_circle_visible = False
        over_bar = (
            not self.painting
            and self._cursor_over_control_bar(self._cursor_global)
        )
        if (
            self.mode == "brush"
            and not over_bar
            and (self.painting or self._cursor_in_viewer(self._cursor_global))
        ):
            color = PAINT_COLOR if self.painting else HOVER_COLOR
            status["brush_circle"] = (
                float(local_x),
                float(local_y),
                float(self.radius_px),
                color,
            )
            self._brush_circle_visible = True

        self._overlay.update(status)
        if not self._overlay.widget.isVisible():
            self._overlay.show()
            if repaint_immediately:
                self._overlay.repaint()
        if sync_bar:
            self._sync_control_bar()

    def should_pass_through(self, payload):
        event_type = payload.get("type")
        button = payload.get("button")
        cursor = payload.get("cursor")
        if cursor is None:
            cursor = self._cursor_global

        if (
            not (
                self.painting
                or self.dragging_click
                or self._dragging_timeline_handle is not None
            )
            and event_type
            in ("mouse_press", "mouse_move", "mouse_release", "context_menu")
            and self._cursor_over_control_bar(cursor)
        ):
            if event_type == "mouse_move" and cursor is not None:
                self._cursor_global = (float(cursor[0]), float(cursor[1]))
                if self.mode == "brush" and self._brush_circle_visible:
                    self._update_overlay()
            return True

        if self._axis_move_axis is not None or self._dragging_timeline_handle is not None:
            return False

        if self.pending_right_exit and event_type == "mouse_release" and button == "right":
            return False

        if self._is_stroking():
            return False

        if self._external_drag_active:
            if event_type == "mouse_press":
                self._external_drag_active = False
                self._external_drag_button = None
            elif event_type == "mouse_move":
                if payload.get("any_button_down") is False:
                    self._external_drag_active = False
                    self._external_drag_button = None
                else:
                    return True
            elif event_type == "mouse_release":
                if (
                    self._external_drag_button is None
                    or button == self._external_drag_button
                ):
                    self._external_drag_active = False
                    self._external_drag_button = None
                    self._schedule_projection_refresh(40)
                return True
            elif event_type == "context_menu":
                return True

        external_ctx = self._is_external_context(payload)
        in_viewer = (not external_ctx) and self._cursor_in_viewer(cursor)

        if event_type in ("mouse_press", "mouse_move", "mouse_release", "context_menu"):
            if (
                not external_ctx
                and self.mode == "click_range"
                and self.staged
                and self._timeline_overlay is not None
                and cursor is not None
                and event_type in ("mouse_press", "mouse_move", "mouse_release")
            ):
                hit_handle = self._timeline_overlay.hit_test_handle(cursor)
                if hit_handle is not None:
                    if event_type == "mouse_press" and button == "left":
                        return False
                    if event_type == "mouse_move":
                        return False
                elif self._hovered_timeline_handle is not None:
                    self._hovered_timeline_handle = None
                    self._update_timeline_overlay()

            if not in_viewer:
                if cursor is not None:
                    self._cursor_global = (float(cursor[0]), float(cursor[1]))
                if event_type == "mouse_move":
                    if self.mode == "brush" and self._brush_circle_visible:
                        self._update_overlay()
                elif event_type == "mouse_press":
                    self._external_drag_active = True
                    self._external_drag_button = button
                elif event_type == "mouse_release":
                    self._schedule_projection_refresh(45)
                return True

        if event_type == "wheel":
            if not in_viewer:
                self._schedule_projection_refresh(45)
                return True
            if self.staged:
                return False
            if self.mode == "brush":
                if not payload.get("shift"):
                    self._schedule_projection_refresh()
                    return True
                return False
            self._schedule_projection_refresh()
            return True

        if event_type in ("key_press", "key_release"):
            if payload.get("focus_blocked") or payload.get("popup_or_modal"):
                return True
            key = str(payload.get("key") or "").upper()
            in_timeline = (not external_ctx) and self._cursor_in_timeline(cursor)
            if not in_viewer and not in_timeline:
                if key in ("ESCAPE", "ESC", "ENTER", "RETURN"):
                    return False
                return True
            if (
                key in ("F", "A")
                and not payload.get("control")
                and not payload.get("alt")
                and not payload.get("shift")
            ):
                self._schedule_projection_refresh(60)
                return True

        return super(FootPinController, self).should_pass_through(payload)

    def _switch_mode(self):
        self._cancel_range_settle_timer()
        self._dragging_timeline_handle = None
        self._hovered_timeline_handle = None
        self._clear_axis_move_state()
        if self.staged:
            self._commit_staged()
        self.mode = "click_range" if self.mode == "brush" else "brush"
        self._save_settings()
        if self.mode == "click_range":
            self._stage_click_under_foot()
        self._sync_wheel_ownership()

    def _handle_wheel(self, payload):
        if self._axis_move_axis is not None:
            self._confirm_axis_move()
        delta = int(payload.get("wheel_delta") or 0)
        if not delta:
            return True
        step = 1 if delta > 0 else -1
        shift = bool(payload.get("shift"))
        ctrl = bool(payload.get("control"))

        if self.mode == "brush":
            if shift:
                new_r = int(
                    clamp(
                        self.radius_px + step * RADIUS_STEP_PX,
                        MIN_RADIUS_PX,
                        MAX_RADIUS_PX,
                    )
                )
                if new_r != self.radius_px:
                    self.radius_px = new_r
                    self._save_settings()
                self._update_overlay()
                return True
            if self.staged:
                new_f = int(
                    clamp(
                        self.falloff_frames + step,
                        MIN_FALLOFF_FRAMES,
                        MAX_FALLOFF_FRAMES,
                    )
                )
                if new_f != self.falloff_frames:
                    self.falloff_frames = new_f
                    self._save_settings()
                    self._recompute_staged_preview()
                self._update_overlay()
                return True
            return True

        # Mode 2: click_range
        if not self.staged:
            return True
        frame_ticks = max(1, int(frame_ticks_for_context(self.context)))
        if shift:
            self._cancel_range_settle_timer()
            new_f = int(
                clamp(
                    self.falloff_frames + step,
                    MIN_FALLOFF_FRAMES,
                    MAX_FALLOFF_FRAMES,
                )
            )
            need_repin = bool(self._range_unpinned_preview)
            self._range_unpinned_preview = False
            self._active_direction = self._active_range_side
            if new_f != self.falloff_frames:
                self.falloff_frames = new_f
                self._save_settings()
                need_repin = True
            if need_repin:
                self._recompute_staged_preview()
            self._update_overlay()
            return True

        if ctrl:
            self._cancel_range_settle_timer()
            self._active_direction = self._active_range_side
            if self._range_unpinned_preview:
                self._range_unpinned_preview = False
                self._recompute_staged_preview()
            cur_t = current_local_time_ticks(self.context)
            if cur_t is None:
                cur_t = self._click_anchor_ticks
            if cur_t is not None:
                self._goto_ticks(int(cur_t) + step * frame_ticks)
            self._sync_camera_and_projection()
            self._update_overlay()
            return True

        # Bare Wheel controls active side range (FWD -> or <- BWD) with unpinned preview + auto-settle
        if self._active_range_side == "backward":
            new_bwd = max(0, int(self._bwd_frames) + step)
            need_preview = (not self._range_unpinned_preview) or (new_bwd != self._bwd_frames)
            self._bwd_frames = new_bwd
            preview_ticks = int(self._click_anchor_ticks) - int(self._bwd_frames) * frame_ticks
        else:
            new_fwd = max(0, int(self._fwd_frames) + step)
            need_preview = (not self._range_unpinned_preview) or (new_fwd != self._fwd_frames)
            self._fwd_frames = new_fwd
            preview_ticks = int(self._click_anchor_ticks) + int(self._fwd_frames) * frame_ticks

        self._range_unpinned_preview = True
        self._active_direction = self._active_range_side
        if need_preview:
            self._recompute_staged_preview()
        self._goto_ticks(preview_ticks)
        self._sync_camera_and_projection()
        self._schedule_range_settle()
        self._update_overlay()
        return True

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
            return self._handle_wheel(payload)

        if event_type == "key_press" and not payload.get("auto_repeat"):
            key = str(payload.get("key") or "").upper()
            if self._axis_move_axis is not None:
                if key in ("ESCAPE", "ESC"):
                    self._cancel_axis_move()
                elif key in ("ENTER", "RETURN"):
                    self._confirm_axis_move()
                elif key in ("X", "Y", "Z") and self._axis_allowed(key.lower()):
                    axis_key = key.lower()
                    if axis_key == self._axis_move_axis:
                        self._confirm_axis_move()
                    else:
                        self._switch_axis_move(axis_key)
                elif key == "SHIFT":
                    if not self._axis_precision_active:
                        if not self._axis_numeric.active:
                            self._apply_axis_move_current()
                        self._rebase_axis_segment(self._cursor_global, True)
                elif self._axis_numeric.feed(key, payload.get("text", "")):
                    self._apply_axis_move_current()
                self._update_overlay()
                return True
            if key in ("ESCAPE", "ESC"):
                if self.mode == "click_range":
                    self.stop()
                elif self.staged:
                    self._cancel_staged()
                    self._update_overlay()
                else:
                    self.stop()
                return True
            if key in ("ENTER", "RETURN"):
                if self.staged:
                    was_click_range = self.mode == "click_range"
                    self._commit_staged()
                    if was_click_range:
                        self.stop()
                    else:
                        self._update_overlay()
                else:
                    self.stop()
                return True
            if key in ("SPACE", " "):
                if self.staged:
                    self._commit_staged()
                elif self.mode == "click_range":
                    self._stage_click_under_foot()
                self._update_overlay()
                return True
            if key == "BACKTAB" or (key == "TAB" and self._shift_down):
                self._switch_mode()
                self._update_overlay()
                return True
            if key == "TAB":
                if self.mode == "click_range" and self.staged:
                    self._flip_range_side()
                else:
                    self._switch_mode()
                    self._update_overlay()
                return True
            if key == "B":
                self._switch_mode()
                self._update_overlay()
                return True
            if key == "R":
                self._cancel_range_settle_timer()
                self.lock_rotation = not self.lock_rotation
                self._save_settings()
                if self.staged:
                    self._range_unpinned_preview = False
                    self._active_direction = (
                        self._active_range_side if self.mode == "click_range" else None
                    )
                    self._recompute_staged_preview()
            elif key == "G":
                self._cancel_range_settle_timer()
                self._active_direction = (
                    self._active_range_side
                    if (self.mode == "click_range" and self.staged)
                    else None
                )
                self._pick_floor_y_from_target()
            elif key in ("X", "Y", "Z") and self._axis_allowed(key.lower()):
                self._cancel_range_settle_timer()
                self._start_axis_move(key.lower(), from_drag=self.dragging_click)
            elif key == "0":
                self._cancel_range_settle_timer()
                self._active_direction = (
                    self._active_range_side
                    if (self.mode == "click_range" and self.staged)
                    else None
                )
                self._set_floor_y(0.0)
            elif key == "UP":
                self._cancel_range_settle_timer()
                self._active_direction = (
                    self._active_range_side
                    if (self.mode == "click_range" and self.staged)
                    else None
                )
                delta = FLOOR_Y_FINE_STEP if self._shift_down else FLOOR_Y_STEP
                self._set_floor_y(self.floor_y + delta)
            elif key == "DOWN":
                self._cancel_range_settle_timer()
                self._active_direction = (
                    self._active_range_side
                    if (self.mode == "click_range" and self.staged)
                    else None
                )
                delta = FLOOR_Y_FINE_STEP if self._shift_down else FLOOR_Y_STEP
                self._set_floor_y(self.floor_y - delta)
            elif key in ("[", "91") and self.mode == "brush":
                self.radius_px = int(
                    clamp(self.radius_px - RADIUS_STEP_PX, MIN_RADIUS_PX, MAX_RADIUS_PX)
                )
                self._save_settings()
            elif key in ("]", "93") and self.mode == "brush":
                self.radius_px = int(
                    clamp(self.radius_px + RADIUS_STEP_PX, MIN_RADIUS_PX, MAX_RADIUS_PX)
                )
                self._save_settings()
            elif key in ("-", "45") and self.mode == "brush":
                step = 0.5 if self._shift_down else SNAP_RANGE_STEP
                self.floor_snap_range = float(
                    clamp(self.floor_snap_range - step, MIN_SNAP_RANGE, MAX_SNAP_RANGE)
                )
                self._save_settings()
                if self.staged:
                    self._recompute_staged_preview()
            elif key in ("=", "+", "61", "43") and self.mode == "brush":
                step = 0.5 if self._shift_down else SNAP_RANGE_STEP
                self.floor_snap_range = float(
                    clamp(self.floor_snap_range + step, MIN_SNAP_RANGE, MAX_SNAP_RANGE)
                )
                self._save_settings()
                if self.staged:
                    self._recompute_staged_preview()
            else:
                outcome = self._handle_common_hotkey(key, shift_down=self._shift_down)
                if outcome == "handled" and key == "T" and self.staged:
                    self._cancel_range_settle_timer()
                    self._range_unpinned_preview = False
                    self._active_direction = (
                        self._active_range_side if self.mode == "click_range" else None
                    )
                    self._recompute_staged_preview()
            self._update_overlay()
            return True

        if event_type == "mouse_press":
            button = payload.get("button")
            if self._axis_move_axis is not None:
                if button == "left":
                    self._confirm_axis_move()
                    self._update_overlay()
                    return True
                if button == "right":
                    self._cancel_axis_move()
                    self._suppress_next_right_release = True
                    self._update_overlay()
                    return True
            if button == "left":
                if self.mode == "brush":
                    self._paint_brush_at(self._cursor_global)
                else:
                    if not self.staged:
                        self._stage_click_under_foot()
                    if self.staged:
                        hit_handle = (
                            self._timeline_overlay.hit_test_handle(self._cursor_global)
                            if self._timeline_overlay is not None
                            else None
                        )
                        if hit_handle in ("start", "end"):
                            self._cancel_range_settle_timer()
                            self._dragging_timeline_handle = hit_handle
                            self._active_range_side = (
                                "backward" if hit_handle == "start" else "forward"
                            )
                            self._active_direction = self._active_range_side
                            self._range_unpinned_preview = True
                            self._recompute_staged_preview()
                            if self._click_anchor_ticks is not None:
                                ft = max(1, int(frame_ticks_for_context(self.context)))
                                edge_ticks = (
                                    int(self._click_anchor_ticks) - int(self._bwd_frames) * ft
                                    if hit_handle == "start"
                                    else int(self._click_anchor_ticks) + int(self._fwd_frames) * ft
                                )
                                self._goto_ticks(edge_ticks)
                            self._sync_camera_and_projection()
                            self._update_overlay()
                            return True
                        self._cancel_range_settle_timer()
                        self._active_direction = self._active_range_side
                        if self._range_unpinned_preview:
                            self._range_unpinned_preview = False
                            self._recompute_staged_preview()
                        self._sync_camera_and_projection()
                        hit = self._raycast_cursor_to_floor(self._cursor_global)
                        if hit is not None and self._click_world_xz is not None:
                            self._drag_start_hit_xz = (float(hit[0]), float(hit[2]))
                            self._drag_start_pin_xz = (
                                float(self._click_world_xz[0]),
                                float(self._click_world_xz[1]),
                            )
                            self._drag_start_floor_y = float(self.floor_y)
                            self.dragging_click = True
                self._update_overlay()
                return True
            if button == "right":
                if self.mode == "click_range":
                    self.pending_right_exit = True
                elif self.staged:
                    self._cancel_staged()
                    self._suppress_next_right_release = True
                    self._update_overlay()
                else:
                    self.pending_right_exit = True
                return True

        if event_type == "mouse_release":
            button = payload.get("button")
            if button == "left":
                if self._dragging_timeline_handle is not None:
                    self._dragging_timeline_handle = None
                    self._settle_range_preview()
                    return True
                if self._axis_move_axis is not None and self._axis_move_from_drag:
                    self._confirm_axis_move()
                self.painting = False
                self.dragging_click = False
                self._drag_start_hit_xz = None
                self._drag_start_pin_xz = None
                self._drag_start_floor_y = None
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
            sync_bar_on_move = False
            if self._dragging_timeline_handle is not None:
                self._update_timeline_handle_drag(self._cursor_global)
                sync_bar_on_move = True
            elif self._axis_move_axis is not None:
                shift_now = bool(payload.get("shift"))
                if shift_now != self._axis_precision_active:
                    if not self._axis_numeric.active:
                        self._apply_axis_move_current()
                    self._rebase_axis_segment(self._cursor_global, shift_now)
                elif not self._axis_numeric.active:
                    self._apply_axis_move_current()
                sync_bar_on_move = self._axis_move_axis == "y"
            elif self.mode == "brush" and self.painting:
                self._paint_brush_at(self._cursor_global)
                sync_bar_on_move = True
            elif self.mode == "click_range" and self.dragging_click and self.staged:
                hit = self._raycast_cursor_to_floor(self._cursor_global)
                if (
                    hit is not None
                    and self._drag_start_hit_xz is not None
                    and self._drag_start_pin_xz is not None
                ):
                    dx = float(hit[0]) - self._drag_start_hit_xz[0]
                    dz = float(hit[2]) - self._drag_start_hit_xz[1]
                    self._click_world_xz = (
                        self._drag_start_pin_xz[0] + dx,
                        self._drag_start_pin_xz[1] + dz,
                    )
                    self._recompute_staged_preview()
            else:
                if (
                    self.mode == "click_range"
                    and self.staged
                    and self._timeline_overlay is not None
                ):
                    self._hovered_timeline_handle = self._timeline_overlay.hit_test_handle(
                        self._cursor_global
                    )
                else:
                    self._hovered_timeline_handle = None
                self._sync_camera_and_projection()
            self._update_overlay(sync_bar=sync_bar_on_move)
            return True

        if event_type == "key_release":
            rel_key = str(payload.get("key") or "").upper()
            if (
                self._axis_move_axis is not None
                and rel_key == "SHIFT"
                and not payload.get("shift")
                and self._axis_precision_active
            ):
                if not self._axis_numeric.active:
                    self._apply_axis_move_current()
                self._rebase_axis_segment(self._cursor_global, False)
                self._update_overlay()
                return True
            self._update_overlay()
        return True


def active_foot_pin():
    return _ACTIVE_FOOT_PIN


def toggle_foot_pin(context, surface=None, manager=None):
    global _ACTIVE_FOOT_PIN
    if _ACTIVE_FOOT_PIN is not None:
        previous = _ACTIVE_FOOT_PIN
        _ACTIVE_FOOT_PIN = None
        was_active = bool(getattr(previous, "active", False))
        try:
            previous.stop()
        except Exception:
            pass
        if was_active:
            return None
    controller = FootPinController(
        context,
        surface=surface,
        manager=manager,
    )
    if controller.start():
        _ACTIVE_FOOT_PIN = controller
        return controller
    return None


def stop_active_foot_pin():
    global _ACTIVE_FOOT_PIN
    if _ACTIVE_FOOT_PIN is not None:
        _ACTIVE_FOOT_PIN.stop()
        _ACTIVE_FOOT_PIN = None
