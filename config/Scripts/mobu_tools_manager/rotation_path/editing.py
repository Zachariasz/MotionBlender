"""Layer-safe Lcl Rotation FCurve snapshot, world-delta inversion, and undoable editing."""

from __future__ import absolute_import

from ..fcurves.contact_lock import (
    _capture_vector_property,
    _is_active_override_layer,
    _vec3_from_prop,
)
from ..fcurves.feather import ticks_per_second_for_context
from ..fcurves.flatten import _begin_curve_edit, _end_curve_edit
from ..fcurves.loop import (
    DEFAULT_TICKS_PER_SECOND,
    fcurve_loop_mode,
    sync_cyclic_boundary_tangents,
)
from ..motion_path.trajectory import (
    _capture_axis_tangent_state,
    _evaluate_curve_at,
    _restore_axis_tangent_state,
    _tangent_mode_enum,
)
from .math_ops import (
    IDENTITY_MAT3,
    euler_to_mat3,
    geodesic_angle_deg,
    mat3_mul,
    mat3_to_euler,
    mat3_to_quat,
    mat3_transpose,
    quat_conj,
    quat_mul,
)


AXIS_ORDER = ("x", "y", "z")
AXIS_INDEX = {"x": 0, "y": 1, "z": 2}


def _resolve_take_and_layer(context):
    take = getattr(context, "current_take", None)
    if take is None:
        system = getattr(context, "system", None)
        take = getattr(system, "CurrentTake", None) if system is not None else None
    layer_idx = 0
    layer_obj = None
    if take is not None:
        try:
            layer_idx = int(take.GetCurrentLayer())
        except Exception:
            layer_idx = 0
        try:
            layer_obj = take.GetLayer(layer_idx)
        except Exception:
            layer_obj = None
    return take, layer_idx, layer_obj


class RotationEditTarget(object):
    """Mutable binding between a cached RotationTrackCache and live Lcl Rotation FCurves."""

    def __init__(self, context, model, track):
        self.context = context
        self.model = model
        self.track = track
        self.property = getattr(model, "Rotation", None)

        _take, _layer_idx, layer_obj = _resolve_take_and_layer(context)
        try:
            is_override = bool(_is_active_override_layer(context))
        except Exception:
            is_override = False

        self.rotation_curves = (
            _capture_vector_property(
                context,
                self.property,
                "rotation",
                layer_obj,
                is_override,
                capture_tangents=False,
            )
            if self.property is not None
            else {}
        )
        self.fallback_local = _vec3_from_prop(model, "Rotation")
        self.ticks_per_second = ticks_per_second_for_context(context)
        self.sample_times = track.sample_times
        self.key_time_set = set(int(t) for t in track.key_times)
        self.editable_indices = self._build_editable_indices()
        self.selected_mask = self._build_selected_mask()
        self.axis_loop_modes = self._detect_axis_loop_modes()
        self.is_looped = any(
            mode is not None for mode in self.axis_loop_modes.values()
        )
        self.loop_period = (
            (int(self.sample_times[-1]) - int(self.sample_times[0]))
            if (
                self.is_looped
                and len(self.sample_times) >= 3
                and int(self.sample_times[-1]) > int(self.sample_times[0])
            )
            else None
        )
        try:
            self.track.is_looped = self.is_looped
            self.track.loop_period = self.loop_period
        except Exception:
            pass
        self._stroke_snapshot = None

    def _detect_axis_loop_modes(self):
        modes = {}
        if not self.rotation_curves or len(self.sample_times) < 3:
            return {axis: None for axis in AXIS_ORDER}
        tol = max(1, int(self.track.frame_ticks * 0.4))
        lo_t = int(self.sample_times[0])
        hi_t = int(self.sample_times[-1])
        for axis in AXIS_ORDER:
            cap = self.rotation_curves.get(axis)
            mode = None
            if (
                cap is not None
                and len(cap.times) >= 3
                and abs(int(cap.times[0]) - lo_t) <= tol
                and abs(int(cap.times[-1]) - hi_t) <= tol
            ):
                mode = fcurve_loop_mode(cap.curve)
            modes[axis] = mode
        return modes

    def seam_neighbor_indices(self):
        """Return ``(seam_next_idx, seam_prev_idx)`` for dense or sparse rotation keys."""
        count = len(self.sample_times)
        if len(self.editable_indices) >= 4:
            first_e = int(self.editable_indices[0])
            last_e = int(self.editable_indices[-1])
            if first_e == 0 and last_e == count - 1:
                return int(self.editable_indices[1]), int(self.editable_indices[-2])
        return 1, max(1, count - 2)

    def loop_delta_quat(self, world_rotations=None):
        """Return world-space SO(3) cycle offset ``q_{N-1} * q_0^{-1}`` (identity for pure repeat)."""
        rots = (
            self.track.world_rotations
            if world_rotations is None
            else world_rotations
        )
        if not self.is_looped or len(rots) < 2:
            return (1.0, 0.0, 0.0, 0.0)
        looped_modes = [
            m for m in self.axis_loop_modes.values() if m is not None
        ]
        all_repeat = bool(looped_modes) and all(m == "repeat" for m in looped_modes)
        parent_rots = getattr(self.track, "parent_rotations", ()) or ()
        parent_cyclic = True
        if len(parent_rots) >= 2:
            parent_cyclic = geodesic_angle_deg(parent_rots[0], parent_rots[-1]) < 0.5
        if all_repeat and parent_cyclic:
            return (1.0, 0.0, 0.0, 0.0)
        q0 = mat3_to_quat(rots[0])
        q_end = mat3_to_quat(rots[-1])
        return quat_mul(q_end, quat_conj(q0))

    def _build_editable_indices(self):
        if not self.rotation_curves or not self.sample_times:
            return ()
        tol = max(1, int(self.track.frame_ticks * 0.4))
        key_indices = []
        for idx, t in enumerate(self.sample_times):
            if t in self.key_time_set or any(
                abs(t - kt) <= tol for kt in self.key_time_set
            ):
                key_indices.append(idx)
        return tuple(key_indices)

    def _build_selected_mask(self):
        count = len(self.sample_times)
        mask = [False] * count
        if not self.rotation_curves or count == 0:
            return tuple(mask)
        tol = max(1, int(self.track.frame_ticks * 0.4))
        sel_times = set()
        for cap in self.rotation_curves.values():
            for idx in getattr(cap, "selected_indices", ()) or ():
                if 0 <= idx < len(cap.times):
                    sel_times.add(int(cap.times[idx]))
        if not sel_times:
            return tuple(mask)
        for i, t in enumerate(self.sample_times):
            if t in sel_times or any(abs(t - st) <= tol for st in sel_times):
                mask[i] = True
        return tuple(mask)

    def has_editable_keys(self):
        return bool(self.editable_indices and self.rotation_curves)

    def _evaluate_local_deg_at(self, t_ticks):
        out = [
            float(self.fallback_local[0]),
            float(self.fallback_local[1]),
            float(self.fallback_local[2]),
        ]
        for axis in AXIS_ORDER:
            cap = self.rotation_curves.get(axis)
            if cap is not None:
                out[AXIS_INDEX[axis]] = _evaluate_curve_at(
                    cap.curve, t_ticks, out[AXIS_INDEX[axis]]
                )
        return (out[0], out[1], out[2])

    def capture_stroke_snapshot(self):
        """Capture exact key values, tangents, and world/local matrices for undo & cancel."""
        curves_snap = {}
        key_map_by_sample = {}  # sample_idx -> {axis: key_idx}
        tol = max(1, int(self.track.frame_ticks * 0.4))

        for axis, cap in self.rotation_curves.items():
            curve = cap.curve
            values_by_idx = {}
            tangents_by_idx = {}
            time_lookup = {}
            cubic_flags = getattr(cap, "cubic_flags", {}) or {}
            any_cubic = False
            for k_idx, (t_val, val) in enumerate(zip(cap.times, cap.values)):
                values_by_idx[k_idx] = float(val)
                time_lookup[int(t_val)] = k_idx
                is_cubic_k = bool(cubic_flags.get(k_idx, False))
                if is_cubic_k:
                    any_cubic = True
                tangents_by_idx[k_idx] = _capture_axis_tangent_state(
                    curve, k_idx, is_cubic_k
                )
            curves_snap[axis] = {
                "curve": curve,
                "values": values_by_idx,
                "tangents": tangents_by_idx,
                "is_cubic": any_cubic,
            }
            for s_idx in self.editable_indices:
                st = int(self.sample_times[s_idx])
                k_idx = time_lookup.get(st)
                if k_idx is None:
                    best_k = None
                    best_dt = tol + 1
                    for kt, idx_cand in time_lookup.items():
                        dt = abs(kt - st)
                        if dt <= tol and dt < best_dt:
                            best_dt = dt
                            best_k = idx_cand
                    k_idx = best_k
                if k_idx is not None:
                    key_map_by_sample.setdefault(s_idx, {})[axis] = k_idx

        orig_world_rots = list(self.track.world_rotations)
        orig_local_eulers = list(getattr(self.track, "local_eulers", ()) or ())
        orig_lcl_deg = {}
        orig_lcl_mat = {}
        left_rots = {}
        for s_idx in self.editable_indices:
            st = self.sample_times[s_idx]
            deg = self._evaluate_local_deg_at(st)
            orig_lcl_deg[s_idx] = deg
            orig_lcl_mat[s_idx] = euler_to_mat3(
                deg, order=self.track.rotation_order
            )
            p_rot = (
                self.track.parent_rotations[s_idx]
                if s_idx < len(self.track.parent_rotations)
                else IDENTITY_MAT3
            )
            left_rots[s_idx] = mat3_mul(p_rot, self.track.pre_rot_mat3)

        snap = {
            "curves": curves_snap,
            "key_map": key_map_by_sample,
            "orig_world_rots": orig_world_rots,
            "orig_local_eulers": orig_local_eulers,
            "orig_lcl_deg": orig_lcl_deg,
            "orig_lcl_mat": orig_lcl_mat,
            "left_rots": left_rots,
        }
        self._stroke_snapshot = snap
        return snap

    def apply_world_rotations(self, world_rot_updates, auto_tangents=True):
        """Convert ``{sample_idx: target_world_mat3}`` into Lcl Rotation keys.

        Returns True if any curve key was updated.
        """
        snap = self._stroke_snapshot
        if snap is None or not world_rot_updates:
            return False

        key_map = snap["key_map"]
        orig_world = snap["orig_world_rots"]
        orig_lcl_deg = snap["orig_lcl_deg"]
        orig_lcl_mat = snap["orig_lcl_mat"]
        left_rots = snap["left_rots"]

        axis_writes = {axis: [] for axis in AXIS_ORDER}
        for s_idx, new_w_rot in world_rot_updates.items():
            k_axes = key_map.get(s_idx)
            if not k_axes:
                continue
            w0 = orig_world[s_idx]
            l0_mat = orig_lcl_mat[s_idx]
            l0_deg = orig_lcl_deg[s_idx]
            left_r = left_rots[s_idx]

            delta_world = mat3_mul(new_w_rot, mat3_transpose(w0))
            delta_local = mat3_mul(
                mat3_transpose(left_r), mat3_mul(delta_world, left_r)
            )
            new_lcl_mat = mat3_mul(delta_local, l0_mat)
            new_deg = mat3_to_euler(
                new_lcl_mat,
                order=self.track.rotation_order,
                reference_deg=l0_deg,
            )

            for axis in AXIS_ORDER:
                k_idx = k_axes.get(axis)
                if k_idx is not None:
                    axis_writes[axis].append((k_idx, float(new_deg[AXIS_INDEX[axis]])))

            # Update cached track rotation immediately for 60Hz overlay feedback
            self.track.world_rotations[s_idx] = new_w_rot
            local_eulers = getattr(self.track, "local_eulers", None)
            if local_eulers is not None and s_idx < len(local_eulers):
                local_eulers[s_idx] = (
                    float(new_deg[0]),
                    float(new_deg[1]),
                    float(new_deg[2]),
                )

        any_written = False
        t_enum = _tangent_mode_enum()
        auto_mode = getattr(t_enum, "kFBTangentModeAuto", None) if t_enum is not None else None
        for axis in AXIS_ORDER:
            writes = axis_writes[axis]
            if not writes:
                continue
            c_info = snap["curves"].get(axis)
            if c_info is None:
                continue
            curve = c_info["curve"]
            cap = self.rotation_curves.get(axis)
            key_count = len(cap.times) if cap is not None else len(c_info["values"])
            is_loop_axis = (
                self.axis_loop_modes.get(axis) is not None and key_count >= 3
            )
            sync_loop_tan = False
            token = _begin_curve_edit(curve)
            try:
                for k_idx, val in writes:
                    curve.Keys[k_idx].Value = float(val)
                    any_written = True
                    if auto_tangents:
                        if is_loop_axis and k_idx in (
                            0,
                            1,
                            key_count - 2,
                            key_count - 1,
                        ):
                            sync_loop_tan = True
                        if auto_mode is not None and not (
                            is_loop_axis and k_idx in (0, key_count - 1)
                        ):
                            try:
                                curve.KeySetTangentMode(k_idx, auto_mode)
                            except Exception:
                                pass
                if auto_tangents and sync_loop_tan and c_info.get("is_cubic", True):
                    sync_cyclic_boundary_tangents(
                        curve,
                        ticks_per_second=self.ticks_per_second,
                        already_editing=True,
                        tangent_mode_enum=t_enum,
                    )
            finally:
                _end_curve_edit(curve, token)
            if not auto_tangents:
                tangents = c_info["tangents"]
                for k_idx, _val in writes:
                    t_state = tangents.get(k_idx)
                    if t_state is not None:
                        _restore_axis_tangent_state(
                            curve, k_idx, t_state, t_enum
                        )
        return any_written

    def restore_stroke_snapshot(self, snap=None):
        """Losslessly restore all modified keys, tangents, and cached track rotations."""
        snap = snap or self._stroke_snapshot
        if snap is None:
            return False
        t_enum = _tangent_mode_enum()
        for axis in AXIS_ORDER:
            c_info = snap["curves"].get(axis)
            if c_info is None:
                continue
            curve = c_info["curve"]
            token = _begin_curve_edit(curve)
            try:
                for k_idx, orig_val in c_info["values"].items():
                    curve.Keys[k_idx].Value = float(orig_val)
                for k_idx, t_state in c_info["tangents"].items():
                    if t_state is not None:
                        _restore_axis_tangent_state(curve, k_idx, t_state, t_enum)
            finally:
                _end_curve_edit(curve, token)

        orig_world = snap.get("orig_world_rots")
        if orig_world and len(orig_world) == len(self.track.world_rotations):
            self.track.world_rotations[:] = orig_world
        orig_eulers = snap.get("orig_local_eulers")
        local_eulers = getattr(self.track, "local_eulers", None)
        if (
            orig_eulers
            and local_eulers is not None
            and len(orig_eulers) == len(local_eulers)
        ):
            local_eulers[:] = orig_eulers
        return True
