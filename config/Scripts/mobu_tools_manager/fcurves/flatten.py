"""Interactive bipolar FCurve key-flattening strategy and lossless mutation."""

from __future__ import absolute_import

import math

from .discovery import displayed_curve_records
from .feather import ticks_per_second_for_context
from .snapshots import capture_selected_keys
from .tangents import EPSILON, TangentSnapshot, clamp


HALF_SWEEP_PIXELS = 260.0
SNAP_INCREMENT = 0.10
SUPPORTED_FLATTEN_MODES = ("flatten", "match_edge")


def _key_time_ticks(curve, index):
    try:
        return int(curve.KeyGetTime(index).Get())
    except Exception:
        pass
    try:
        return int(curve.Keys[index].Time.Get())
    except Exception:
        return 0


def _key_value(curve, index):
    try:
        return float(curve.KeyGetValue(index))
    except Exception:
        pass
    try:
        return float(curve.Keys[index].Value)
    except Exception:
        return 0.0


def _cosine_falloff(u):
    u = clamp(u, 0.0, 1.0)
    return 0.5 * (1.0 - math.cos(math.pi * u))


def _hermite_bridge(s, v0, m0, v1, m1):
    s = clamp(s, 0.0, 1.0)
    s2 = s * s
    s3 = s2 * s
    h00 = 2.0 * s3 - 3.0 * s2 + 1.0
    h10 = s3 - 2.0 * s2 + s
    h01 = -2.0 * s3 + 3.0 * s2
    h11 = s3 - s2
    return (h00 * v0) + (h10 * m0) + (h01 * v1) + (h11 * m1)


def _hermite_derivative(s, v0, m0, v1, m1):
    s = clamp(s, 0.0, 1.0)
    s2 = s * s
    dh00 = 6.0 * s2 - 6.0 * s
    dh10 = 3.0 * s2 - 4.0 * s + 1.0
    dh01 = -6.0 * s2 + 6.0 * s
    dh11 = 3.0 * s2 - 2.0 * s
    return (dh00 * v0) + (dh10 * m0) + (dh01 * v1) + (dh11 * m1)


def _clamp_monotone_endpoint_slope(slope_u, chord_u):
    if abs(chord_u) <= EPSILON:
        return 0.0
    if (slope_u * chord_u) <= 0.0:
        return 0.0
    limit = 3.0 * abs(chord_u)
    if abs(slope_u) > limit:
        return math.copysign(limit, slope_u)
    return float(slope_u)


def _edge_outer_slope_dt(times, original_values, idx, direction_right):
    if direction_right:
        if idx < len(times) - 1:
            dt = float(times[idx + 1] - times[idx])
            if abs(dt) > EPSILON:
                return (original_values[idx + 1] - original_values[idx]) / dt
        return 0.0
    if idx > 0:
        dt = float(times[idx] - times[idx - 1])
        if abs(dt) > EPSILON:
            return (original_values[idx] - original_values[idx - 1]) / dt
    return 0.0


def _compute_match_edge_island(
    group,
    start_idx,
    end_idx,
    signed_strength,
    tension=0.65,
):
    """Adjust interior selected keys toward the left or right boundary of an island."""
    if (end_idx - start_idx) < 2:
        return {}
    strength_abs = clamp(abs(float(signed_strength)), 0.0, 1.0)
    if strength_abs <= EPSILON:
        return {}

    tension = clamp(tension, 0.0, 1.0)
    moving_right = float(signed_strength) > 0.0
    times = group.times
    orig_values = group.original_values
    if moving_right:
        anchor_idx = start_idx
        dest_idx = end_idx
        d_anchor_dt = _edge_outer_slope_dt(
            times, orig_values, start_idx, direction_right=False
        )
        d_dest_dt = _edge_outer_slope_dt(
            times, orig_values, end_idx, direction_right=True
        )
    else:
        anchor_idx = end_idx
        dest_idx = start_idx
        d_anchor_dt = _edge_outer_slope_dt(
            times, orig_values, end_idx, direction_right=True
        )
        d_dest_dt = _edge_outer_slope_dt(
            times, orig_values, start_idx, direction_right=False
        )

    t_anchor = float(times[anchor_idx])
    v_anchor = float(orig_values[anchor_idx])
    t_dest = float(times[dest_idx])
    v_dest = float(orig_values[dest_idx])
    span = t_dest - t_anchor
    if abs(span) <= EPSILON:
        return {}

    chord_u = v_dest - v_anchor
    m_anchor = _clamp_monotone_endpoint_slope(d_anchor_dt * span, chord_u)
    m_dest = _clamp_monotone_endpoint_slope(d_dest_dt * span, chord_u)

    updates = {}
    gamma = 1.4
    for idx in range(start_idx + 1, end_idx):
        t = float(times[idx])
        u = clamp((t - t_anchor) / span, 0.0, 1.0)
        v_linear = v_anchor + (chord_u * u)
        v_hermite = _hermite_bridge(u, v_anchor, m_anchor, v_dest, m_dest)
        dh_du = _hermite_derivative(u, v_anchor, m_anchor, v_dest, m_dest)

        if tension <= 0.5:
            blend = tension * 2.0
            v_target = ((1.0 - blend) * v_linear) + (blend * v_hermite)
            dv_du = ((1.0 - blend) * chord_u) + (blend * dh_du)
        else:
            blend = (tension - 0.5) * 2.0
            u_soft = _cosine_falloff(u)
            v_soft = v_anchor + (chord_u * u_soft)
            dv_soft_du = chord_u * (0.5 * math.pi * math.sin(math.pi * u))
            v_target = ((1.0 - blend) * v_hermite) + (blend * v_soft)
            dv_du = ((1.0 - blend) * dh_du) + (blend * dv_soft_du)

        weight = strength_abs ** (1.0 + (gamma * (1.0 - u)))
        v_orig = float(orig_values[idx])
        new_value = ((1.0 - weight) * v_orig) + (weight * v_target)
        slope_per_tick = dv_du / span
        updates[idx] = (new_value, weight, slope_per_tick)
    return updates


def _widget_global_rect(widget):
    rect = widget.rect()
    top_left = widget.mapToGlobal(rect.topLeft())
    return (
        int(top_left.x()),
        int(top_left.y()),
        int(rect.width()),
        int(rect.height()),
    )


def _is_cubic_key(curve, index, key=None):
    """Return False for Linear/Constant keys so their tangents stay untouched."""
    interpolation = None
    try:
        getter = getattr(curve, "KeyGetInterpolation", None)
        if callable(getter):
            interpolation = getter(index)
    except Exception:
        interpolation = None
    if interpolation is None and key is not None:
        try:
            interpolation = getattr(key, "Interpolation", None)
        except Exception:
            interpolation = None
    if interpolation is None:
        return True
    try:
        from pyfbsdk import FBInterpolation

        if interpolation in (
            FBInterpolation.kFBInterpolationLinear,
            FBInterpolation.kFBInterpolationConstant,
        ):
            return False
        if interpolation == FBInterpolation.kFBInterpolationCubic:
            return True
    except Exception:
        pass
    name = str(interpolation).lower()
    if "linear" in name or "constant" in name:
        return False
    return True


def _tangent_mode_enums():
    try:
        from pyfbsdk import FBTangentMode

        return FBTangentMode
    except Exception:
        return None


def _begin_curve_edit(curve):
    try:
        curve.EditBegin()
        return "edit"
    except Exception:
        try:
            curve.KeyModifyBegin()
            return "modify"
        except Exception:
            return None


def _end_curve_edit(curve, token):
    if token == "edit":
        try:
            curve.EditEnd()
        except Exception:
            pass
    elif token == "modify":
        try:
            curve.KeyModifyEnd()
        except Exception:
            pass


class _NoAxisConstraint(object):
    """No-op constraint so X/Y/Z presses are ignored cleanly by InteractionSession."""

    axis = None

    @staticmethod
    def accepts(_axis):
        return False


class CurveFlattenGroup(object):
    """Selected keys on one visible FCurve ordered by time."""

    def __init__(self, curve, snapshots):
        self.curve = curve
        self.snapshots = tuple(
            sorted(snapshots, key=lambda item: (item.original_time, item.original_index))
        )
        self.first_value = float(self.snapshots[0].original_value)
        self.last_value = float(self.snapshots[-1].original_value)
        selected_indices = set(int(item.original_index) for item in self.snapshots)
        self.snapshot_by_index = {
            int(item.original_index): item for item in self.snapshots
        }
        self.inner_sides = {}
        for item in self.snapshots:
            idx = int(item.original_index)
            self.inner_sides[item] = (
                (idx - 1) in selected_indices,
                (idx + 1) in selected_indices,
            )

        try:
            key_count = len(curve.Keys)
        except Exception:
            key_count = 0
        self.times = tuple(_key_time_ticks(curve, idx) for idx in range(key_count))
        self.original_values = tuple(
            _key_value(curve, idx) for idx in range(key_count)
        )
        for item in self.snapshots:
            idx = int(item.original_index)
            if 0 <= idx < key_count:
                self._sync_snapshot_origin(idx, item)

        ordered_indices = sorted(
            idx for idx in selected_indices if 0 <= idx < key_count
        )
        islands = []
        if ordered_indices:
            start_idx = ordered_indices[0]
            end_idx = ordered_indices[0]
            for idx in ordered_indices[1:]:
                if idx == end_idx + 1:
                    end_idx = idx
                else:
                    islands.append((start_idx, end_idx))
                    start_idx = idx
                    end_idx = idx
            islands.append((start_idx, end_idx))
        self.islands = tuple(islands)
        self.match_edge_islands = tuple(
            (start_idx, end_idx)
            for start_idx, end_idx in self.islands
            if (end_idx - start_idx) >= 2
        )

    def _sync_snapshot_origin(self, idx, snapshot):
        orig_vals = list(self.original_values)
        orig_vals[idx] = float(snapshot.original_value)
        self.original_values = tuple(orig_vals)


def eligible_curve_groups(records):
    """Return per-curve groups for visible curves with at least 2 selected keys."""
    snapshots = capture_selected_keys(records)
    by_curve = {}
    curve_order = []
    for snapshot in snapshots:
        if snapshot.property is None:
            continue
        curve = snapshot.curve
        if curve not in by_curve:
            by_curve[curve] = []
            curve_order.append(curve)
        by_curve[curve].append(snapshot)
    groups = []
    for curve in curve_order:
        items = by_curve[curve]
        if len(items) >= 2:
            groups.append(CurveFlattenGroup(curve, items))
    return tuple(groups)


class FlattenMutationService(object):
    """Value-only + inner-tangent mutation with lossless 0% / cancel restore."""

    def __init__(self, groups, ticks_per_second=None):
        self.groups = tuple(groups)
        self.ticks_per_second = (
            float(ticks_per_second)
            if ticks_per_second is not None and float(ticks_per_second) > 0.0
            else 46186158000.0
        )
        self.snapshots = tuple(
            snapshot for group in self.groups for snapshot in group.snapshots
        )
        self._tangents = {}
        self._cubic_keys = {}
        self._original_weight_modes = {}
        self._original_curve_tcb = {}
        self._dirty = False
        self._last_mode = "flatten"

        for group in self.groups:
            curve = group.curve
            try:
                key_count = len(curve.Keys)
            except Exception:
                key_count = 0
            weight_modes = []
            tcb_states = []
            for index in range(key_count):
                try:
                    weight_modes.append(curve.KeyGetTangentWeightMode(index))
                except Exception:
                    weight_modes.append(None)
                values = []
                for getter_name in (
                    "KeyGetTCBTension",
                    "KeyGetTCBContinuity",
                    "KeyGetTCBBias",
                ):
                    try:
                        values.append(float(getattr(curve, getter_name)(index)))
                    except Exception:
                        values.append(None)
                tcb_states.append(tuple(values))
            self._original_weight_modes[curve] = tuple(weight_modes)
            self._original_curve_tcb[curve] = tuple(tcb_states)

            for snapshot in group.snapshots:
                is_cubic = _is_cubic_key(
                    curve,
                    snapshot.original_index,
                    snapshot.key,
                )
                self._cubic_keys[snapshot] = is_cubic
                if is_cubic:
                    try:
                        self._tangents[snapshot] = TangentSnapshot(
                            snapshot,
                            snapshot.original_index,
                        )
                    except Exception:
                        pass

    @staticmethod
    def _set_value(curve, index, value):
        try:
            curve.KeySetValue(index, float(value))
            return
        except Exception:
            pass
        curve.Keys[index].Value = float(value)

    @staticmethod
    def _restore_selection(curve, snapshots):
        for snapshot in snapshots:
            index = int(snapshot.original_index)
            expected = bool(snapshot.original_selected)
            try:
                if bool(curve.Keys[index].Selected) == expected:
                    continue
            except Exception:
                pass
            try:
                curve.Keys[index].Selected = expected
                continue
            except Exception:
                pass
            try:
                curve.KeySetSelected(index, expected)
            except Exception:
                pass

    def _apply_tangent_for_factor(
        self,
        curve,
        snapshot,
        flatten_left,
        flatten_right,
        amount,
        tangent_mode_enum,
    ):
        tangent = self._tangents.get(snapshot)
        if tangent is None or tangent_mode_enum is None:
            return
        if not flatten_left and not flatten_right:
            return

        index = int(snapshot.original_index)
        remaining = 1.0 - float(amount)
        target_left = (
            tangent.original_left_derivative * remaining
            if flatten_left
            else tangent.original_left_derivative
        )
        target_right = (
            tangent.original_right_derivative * remaining
            if flatten_right
            else tangent.original_right_derivative
        )
        if abs(target_left) <= EPSILON:
            target_left = 0.0
        if abs(target_right) <= EPSILON:
            target_right = 0.0

        needs_break = bool(tangent.original_tangent_break) or (
            abs(target_left - target_right) > EPSILON
        )
        mode = (
            tangent_mode_enum.kFBTangentModeBreak
            if needs_break
            else tangent_mode_enum.kFBTangentModeUser
        )

        # Write independent mode before derivatives when handles differ so a
        # linked write cannot overwrite the opposite handle.
        curve.KeySetTangentMode(index, mode)
        curve.KeySetTangentBreak(index, needs_break)
        curve.KeySetLeftDerivative(index, target_left)
        curve.KeySetRightDerivative(index, target_right)
        tangent.current_left_derivative = target_left
        tangent.current_right_derivative = target_right

    def _restore_single_tangent(
        self,
        curve,
        snapshot,
        tangent_mode_enum,
        weight_modes=(),
        curve_tcb=(),
    ):
        tangent = self._tangents.get(snapshot)
        if tangent is None or tangent_mode_enum is None:
            return
        idx = int(snapshot.original_index)
        try:
            curve.KeySetTangentMode(idx, tangent_mode_enum.kFBTangentModeBreak)
            curve.KeySetTangentBreak(idx, True)
            curve.KeySetLeftDerivative(idx, tangent.original_left_derivative)
            curve.KeySetRightDerivative(idx, tangent.original_right_derivative)
            for setter_name, value in tangent.optional_attributes.values():
                try:
                    getattr(curve, setter_name)(idx, value)
                except Exception:
                    pass
            if idx < len(weight_modes) and weight_modes[idx] is not None:
                try:
                    curve.KeySetTangentWeightMode(idx, weight_modes[idx])
                except Exception:
                    pass
            if idx < len(curve_tcb):
                for setter_name, value in zip(
                    ("KeySetTCBTension", "KeySetTCBContinuity", "KeySetTCBBias"),
                    curve_tcb[idx],
                ):
                    if value is None:
                        continue
                    try:
                        getattr(curve, setter_name)(idx, value)
                    except Exception:
                        pass
            curve.KeySetTangentBreak(idx, tangent.original_tangent_break)
            curve.KeySetTangentMode(idx, tangent.original_tangent_mode)
            tangent.current_left_derivative = tangent.original_left_derivative
            tangent.current_right_derivative = tangent.original_right_derivative
        except Exception:
            pass

    @staticmethod
    def _is_auto_tangent(tangent, tangent_mode_enum):
        mode = tangent.original_tangent_mode
        if mode is None:
            return False
        if isinstance(mode, str):
            return mode.strip().lower() == "auto"
        if tangent_mode_enum is not None and hasattr(
            tangent_mode_enum, "kFBTangentModeAuto"
        ):
            try:
                return mode == tangent_mode_enum.kFBTangentModeAuto
            except Exception:
                pass
        return "auto" in str(mode).lower()

    def _apply_match_edge_tangent(
        self,
        curve,
        snapshot,
        weight,
        slope_per_tick,
        auto_tangents,
        tangent_mode_enum,
        weight_modes,
        curve_tcb,
    ):
        tangent = self._tangents.get(snapshot)
        if tangent is None or tangent_mode_enum is None:
            return
        if not auto_tangents or weight <= 0.05:
            self._restore_single_tangent(
                curve,
                snapshot,
                tangent_mode_enum,
                weight_modes=weight_modes,
                curve_tcb=curve_tcb,
            )
            return

        index = int(snapshot.original_index)
        if weight >= 0.70 or self._is_auto_tangent(tangent, tangent_mode_enum):
            curve.KeySetTangentBreak(index, False)
            curve.KeySetTangentMode(index, tangent_mode_enum.kFBTangentModeAuto)
            return

        target_deriv = float(slope_per_tick) * self.ticks_per_second
        new_left = ((1.0 - weight) * tangent.original_left_derivative) + (
            weight * target_deriv
        )
        new_right = ((1.0 - weight) * tangent.original_right_derivative) + (
            weight * target_deriv
        )
        if abs(new_left) <= EPSILON:
            new_left = 0.0
        if abs(new_right) <= EPSILON:
            new_right = 0.0

        needs_break = bool(tangent.original_tangent_break) or (
            abs(new_left - new_right) > EPSILON
        )
        mode = (
            tangent_mode_enum.kFBTangentModeBreak
            if needs_break
            else tangent_mode_enum.kFBTangentModeUser
        )
        curve.KeySetTangentMode(index, mode)
        curve.KeySetTangentBreak(index, needs_break)
        curve.KeySetLeftDerivative(index, new_left)
        curve.KeySetRightDerivative(index, new_right)
        tangent.current_left_derivative = new_left
        tangent.current_right_derivative = new_right

    def apply(self, factor, mode="flatten", edge_tension=0.65, auto_tangents=True):
        """Apply bipolar flatten or match-edge factor in [-1.0, +1.0].

        factor == 0.0 restores exact original values and tangent modes.
        factor <  0.0 adapts toward each curve's/island's left (first) key.
        factor >  0.0 adapts toward each curve's/island's right (last) key.
        """
        mode_norm = (
            "match_edge"
            if str(mode or "").strip().lower() == "match_edge"
            else "flatten"
        )
        factor = clamp(factor, -1.0, 1.0)
        amount = abs(factor)
        if amount <= EPSILON:
            self._last_mode = mode_norm
            if not self._dirty:
                return False
            return self.restore()

        restored_on_switch = False
        if self._dirty and mode_norm != self._last_mode:
            restored_on_switch = self.restore()
        self._last_mode = mode_norm

        tangent_mode_enum = _tangent_mode_enums()
        if mode_norm == "match_edge":
            tension = clamp(edge_tension, 0.0, 1.0)
            any_updates = False
            for group in self.groups:
                if not group.match_edge_islands:
                    continue
                curve = group.curve
                weight_modes = self._original_weight_modes.get(curve, ())
                curve_tcb = self._original_curve_tcb.get(curve, ())
                updates = {}
                for start_idx, end_idx in group.match_edge_islands:
                    updates.update(
                        _compute_match_edge_island(
                            group,
                            start_idx,
                            end_idx,
                            factor,
                            tension=tension,
                        )
                    )
                if not updates:
                    continue
                any_updates = True
                token = _begin_curve_edit(curve)
                try:
                    for idx, (new_value, weight, slope_tick) in updates.items():
                        snapshot = group.snapshot_by_index.get(idx)
                        if snapshot is None:
                            continue
                        self._set_value(curve, int(idx), new_value)
                        snapshot.current_value = float(new_value)
                        if self._cubic_keys.get(snapshot, False):
                            try:
                                self._apply_match_edge_tangent(
                                    curve,
                                    snapshot,
                                    weight,
                                    slope_tick,
                                    auto_tangents,
                                    tangent_mode_enum,
                                    weight_modes,
                                    curve_tcb,
                                )
                            except Exception:
                                pass
                finally:
                    _end_curve_edit(curve, token)
                    self._restore_selection(curve, group.snapshots)

            if any_updates:
                self._dirty = True
            return bool(any_updates or restored_on_switch)

        toward_last = factor > 0.0
        for group in self.groups:
            curve = group.curve
            target_value = group.last_value if toward_last else group.first_value
            token = _begin_curve_edit(curve)
            try:
                for snapshot in group.snapshots:
                    index = int(snapshot.original_index)
                    new_value = snapshot.original_value + (
                        amount * (target_value - snapshot.original_value)
                    )
                    self._set_value(curve, index, new_value)
                    snapshot.current_value = float(new_value)

                    if self._cubic_keys.get(snapshot, False):
                        flatten_left, flatten_right = group.inner_sides[snapshot]
                        try:
                            self._apply_tangent_for_factor(
                                curve,
                                snapshot,
                                flatten_left,
                                flatten_right,
                                amount,
                                tangent_mode_enum,
                            )
                        except Exception:
                            pass
            finally:
                _end_curve_edit(curve, token)
                self._restore_selection(curve, group.snapshots)

        self._dirty = True
        return True

    def restore(self):
        """Losslessly restore original key values, tangent modes, and selection."""
        tangent_mode_enum = _tangent_mode_enums()
        for group in self.groups:
            curve = group.curve
            token = _begin_curve_edit(curve)
            try:
                for snapshot in group.snapshots:
                    index = int(snapshot.original_index)
                    self._set_value(curve, index, snapshot.original_value)
                    snapshot.current_value = float(snapshot.original_value)

                curve_tangents = [
                    (snapshot, self._tangents[snapshot])
                    for snapshot in group.snapshots
                    if snapshot in self._tangents
                ]
                if curve_tangents and tangent_mode_enum is not None:
                    try:
                        # Break first so writing left/right derivatives never
                        # overwrites the opposite side before mode restore.
                        for snapshot, _tangent in curve_tangents:
                            idx = int(snapshot.original_index)
                            curve.KeySetTangentMode(
                                idx,
                                tangent_mode_enum.kFBTangentModeBreak,
                            )
                            curve.KeySetTangentBreak(idx, True)
                        weight_modes = self._original_weight_modes.get(curve, ())
                        curve_tcb = self._original_curve_tcb.get(curve, ())
                        for snapshot, tangent in curve_tangents:
                            idx = int(snapshot.original_index)
                            curve.KeySetLeftDerivative(
                                idx,
                                tangent.original_left_derivative,
                            )
                            curve.KeySetRightDerivative(
                                idx,
                                tangent.original_right_derivative,
                            )
                            for setter_name, value in tangent.optional_attributes.values():
                                try:
                                    getattr(curve, setter_name)(idx, value)
                                except Exception:
                                    pass
                        for idx, mode in enumerate(weight_modes):
                            if mode is not None:
                                try:
                                    curve.KeySetTangentWeightMode(idx, mode)
                                except Exception:
                                    pass
                        for idx, values in enumerate(curve_tcb):
                            for setter_name, value in zip(
                                (
                                    "KeySetTCBTension",
                                    "KeySetTCBContinuity",
                                    "KeySetTCBBias",
                                ),
                                values,
                            ):
                                if value is None:
                                    continue
                                try:
                                    getattr(curve, setter_name)(idx, value)
                                except Exception:
                                    pass
                        for snapshot, tangent in curve_tangents:
                            idx = int(snapshot.original_index)
                            curve.KeySetTangentBreak(
                                idx,
                                tangent.original_tangent_break,
                            )
                            curve.KeySetTangentMode(
                                idx,
                                tangent.original_tangent_mode,
                            )
                            tangent.current_left_derivative = (
                                tangent.original_left_derivative
                            )
                            tangent.current_right_derivative = (
                                tangent.original_right_derivative
                            )
                    except Exception:
                        pass
            finally:
                _end_curve_edit(curve, token)
                self._restore_selection(curve, group.snapshots)

        self._dirty = False
        return True


class FCurveFlattenStrategy(object):
    """Bipolar (-100% First Key .. 0% Original .. +100% Last Key) slider strategy."""

    undo_label = "Flatten FCurve Keys"

    def __init__(self, context, widget=None, overlay_geometry=None):
        self.context = context
        self.widget = widget
        self.constraint = _NoAxisConstraint()
        self.records = ()
        self.groups = ()
        self.snapshots = ()
        self.mutation = None
        self.mode = "flatten"
        self.edge_tension = 0.65
        self.auto_tangents = True
        self.current_factor = 0.0
        self.segment_factor = 0.0
        self._ignore_initial_precision = False
        self._initial_segment_started = False
        self._mode_generation = 0
        self._wheel_remainder = 0.0
        self._tension_modified = False
        self._last_applied_state = None
        self._overlay_geometry = (
            tuple(int(v) for v in overlay_geometry)
            if overlay_geometry is not None
            else None
        )

    def capture(self, session):
        del session
        self.records = displayed_curve_records(self.context)
        self.groups = eligible_curve_groups(self.records)
        if not self.groups:
            return False
        self.snapshots = tuple(
            snapshot for group in self.groups for snapshot in group.snapshots
        )
        settings = dict(getattr(self.context, "fcurves_settings", {}) or {})
        raw_tension = settings.get("flatten_edge_tension")
        if raw_tension is None:
            raw_tension = settings.get("feather_edge_tension", 0.65)
        try:
            self.edge_tension = clamp(float(raw_tension), 0.0, 1.0)
        except Exception:
            self.edge_tension = 0.65
        self.mode = "flatten"
        self.auto_tangents = True
        self._wheel_remainder = 0.0
        self._tension_modified = False
        self.mutation = FlattenMutationService(
            self.groups,
            ticks_per_second=ticks_per_second_for_context(self.context),
        )
        if self._overlay_geometry is None and self.widget is not None:
            try:
                self._overlay_geometry = _widget_global_rect(self.widget)
            except Exception:
                self._overlay_geometry = None
        if self._overlay_geometry is None:
            getter = getattr(
                self.context,
                "current_ui_surface_geometry",
                None,
            )
            if callable(getter):
                geom = getter("fcurve")
                if geom is not None:
                    self._overlay_geometry = tuple(int(v) for v in geom)
        if self._overlay_geometry is None:
            return False
        self.current_factor = 0.0
        self.segment_factor = 0.0
        self._last_applied_state = (
            0.0,
            self.mode,
            round(self.edge_tension, 4),
            self.auto_tangents,
        )
        return True

    def undo_properties(self):
        unique = {}
        for snapshot in self.snapshots:
            if snapshot.property is not None:
                unique[id(snapshot.property)] = snapshot.property
        return tuple(unique.values())

    def undo_models(self):
        return ()

    def overlay_rect(self):
        getter = getattr(
            self.context,
            "current_ui_surface_geometry",
            None,
        )
        if callable(getter):
            current_geometry = getter("fcurve")
            if current_geometry is not None:
                self._overlay_geometry = tuple(int(v) for v in current_geometry)
        if self._overlay_geometry is None and self.widget is not None:
            self._overlay_geometry = _widget_global_rect(self.widget)
        if self._overlay_geometry is None:
            raise RuntimeError("FCurve overlay geometry was not captured")
        return self._overlay_geometry

    def begin_segment(self, session):
        self.segment_factor = float(self.current_factor)
        if not self._initial_segment_started:
            self._initial_segment_started = True
            # Shift+V launches while Shift is physically held; suppress
            # Precision mode until that initial Shift press is released.
            self._ignore_initial_precision = bool(
                getattr(session, "precision_active", False)
            )

    def rebase(self, session):
        self.segment_factor = float(self.current_factor)

    def _effective_precision(self, session):
        if not bool(getattr(session, "precision_active", False)):
            self._ignore_initial_precision = False
            return False
        return not self._ignore_initial_precision

    def _precision_multiplier(self, session):
        if self._effective_precision(session):
            return float(session.policy.precision_multiplier)
        return 1.0

    def handles_key(self, session, payload):
        del session
        key = str(payload.get("key") or "").upper()
        if key == "TAB":
            return True
        if self.mode == "match_edge":
            return key in ("T", "UP", "DOWN", "[", "]", "91", "93")
        return False

    def handle_key_press(self, session, payload):
        del session
        key = str(payload.get("key") or "").upper()
        if key == "TAB":
            self.mode = "match_edge" if self.mode == "flatten" else "flatten"
            self._mode_generation += 1
        elif self.mode == "match_edge":
            if key == "T":
                self.auto_tangents = not self.auto_tangents
                self._mode_generation += 1
            elif key in ("UP", "]", "93"):
                self.edge_tension = round(min(1.0, self.edge_tension + 0.05), 4)
                self._tension_modified = True
            elif key in ("DOWN", "[", "91"):
                self.edge_tension = round(max(0.0, self.edge_tension - 0.05), 4)
                self._tension_modified = True

    def handle_wheel(self, session, payload):
        del session
        if self.mode != "match_edge":
            return False
        delta = int(payload.get("wheel_delta") or 0)
        if not delta:
            return False
        self._wheel_remainder += float(delta)
        notches = int(self._wheel_remainder / 120.0)
        if not notches:
            return False
        self._wheel_remainder -= float(notches * 120)
        step = 0.15 if payload.get("control") else 0.05
        previous = self.edge_tension
        self.edge_tension = round(
            clamp(self.edge_tension + (notches * step), 0.0, 1.0),
            4,
        )
        changed = abs(self.edge_tension - previous) > EPSILON
        if changed:
            self._tension_modified = True
        return changed

    def input_signature(self, session, payload):
        cursor = payload.get(
            "cursor",
            session.context.input.cursor_position(),
        )
        return (
            round(float(cursor[0]), 3),
            self._effective_precision(session),
            bool(session.snap_active),
            session.numeric.text,
            self.mode,
            self.edge_tension,
            self.auto_tangents,
            self._mode_generation,
        )

    def _compute_factor(self, session, payload):
        numeric = session.numeric.value
        if numeric is not None:
            return clamp(float(numeric) / 100.0, -1.0, 1.0)

        cursor = payload.get(
            "cursor",
            session.context.input.cursor_position(),
        )
        cursor_x = float(cursor[0])
        anchor_x = float(session.segment_anchor[0])
        multiplier = self._precision_multiplier(session)
        delta = ((cursor_x - anchor_x) / HALF_SWEEP_PIXELS) * multiplier
        raw = float(self.segment_factor) + delta

        # Dead-zone-free clamping: pulling the anchor at +/-100% ensures an
        # immediate response the instant the user reverses mouse direction.
        if raw > 1.0:
            raw = 1.0
            self.segment_factor = 1.0
            session.segment_anchor = (cursor_x, float(cursor[1]))
        elif raw < -1.0:
            raw = -1.0
            self.segment_factor = -1.0
            session.segment_anchor = (cursor_x, float(cursor[1]))

        factor = raw
        if session.snap_active:
            factor = clamp(
                round(factor / SNAP_INCREMENT) * SNAP_INCREMENT,
                -1.0,
                1.0,
            )
        if abs(factor) <= 0.0001:
            factor = 0.0
        return factor

    def preview(self, session, payload):
        self.overlay_rect()
        factor = self._compute_factor(session, payload)
        self.current_factor = factor
        state = (
            round(factor, 6),
            self.mode,
            round(self.edge_tension, 4),
            bool(self.auto_tangents),
        )
        if state == self._last_applied_state:
            return False

        changed = self.mutation.apply(
            factor,
            mode=self.mode,
            edge_tension=self.edge_tension,
            auto_tangents=self.auto_tangents,
        )
        self._last_applied_state = state
        if not changed:
            return False
        self._refresh_views()
        return False

    def commit(self, session):
        del session
        if self._tension_modified:
            try:
                import builtins

                manager = getattr(
                    builtins,
                    "_motionbuilder_tools_manager",
                    None,
                )
                updater = getattr(manager, "update_fcurves_settings", None)
                if callable(updater):
                    updater(
                        {
                            "flatten_edge_tension": round(
                                float(self.edge_tension), 4
                            )
                        }
                    )
            except Exception:
                pass
        return None

    def can_commit(self, session):
        del session
        return True

    def cancel(self, session):
        del session
        if self.mutation is not None:
            self.mutation.restore()
            self._last_applied_state = (
                0.0,
                self.mode,
                round(self.edge_tension, 4),
                bool(self.auto_tangents),
            )
        self.current_factor = 0.0
        self._refresh_views()

    def close(self, session):
        del session
        return None

    def _refresh_views(self):
        if self.widget is not None:
            try:
                self.widget.update()
            except Exception:
                pass
        callback = getattr(
            self.context.evaluation,
            "request_fcurve",
            None,
        )
        if callable(callback):
            callback()
        else:
            self.context.evaluation.request()

    @staticmethod
    def _format_percent(factor, precision=False):
        percent = float(factor) * 100.0
        if abs(percent) < (0.05 if precision else 0.5):
            return "0%"
        sign = "+" if percent > 0.0 else ""
        if precision:
            return "%s%.1f%%" % (sign, percent)
        return "%s%d%%" % (sign, int(round(percent)))

    def status(self, session):
        precision = self._effective_precision(session)
        factor = float(self.current_factor)
        percent_text = self._format_percent(factor, precision=precision)
        if self.mode == "match_edge":
            if factor < -EPSILON:
                title = "Match Edge \u2190 First"
            elif factor > EPSILON:
                title = "Match Edge \u2192 Last"
            else:
                title = "Match Edge"
            has_match_islands = any(
                bool(group.match_edge_islands) for group in self.groups
            )
            subtitle = (
                ""
                if has_match_islands
                else "Select at least 3 contiguous keys for Match Edge"
            )
            tension_pct = int(round(self.edge_tension * 100.0))
            tangents_text = "AUTO" if self.auto_tangents else "KEEP"
            slider_payload = {
                "mode": "bipolar",
                "title": title,
                "subtitle": subtitle,
                "factor": factor,
                "percent_text": percent_text,
                "left_label": "First (-100%)",
                "center_label": "0%",
                "right_label": "Last (+100%)",
                "accent_color": (76, 178, 152),
                "custom_badges": (
                    ("MATCH EDGE", (76, 178, 152, 235)),
                    ("TENSION %d%%" % tension_pct, (170, 200, 235, 225)),
                    ("TANGENTS: %s" % tangents_text, (190, 190, 200, 220)),
                ),
                "precision": precision,
                "snap": bool(session.snap_active),
                "numeric_text": str(session.numeric.text or ""),
                "hint": (
                    "LMB/Enter: Confirm  \u2022  RMB/Esc: Cancel  \u2022  "
                    "Tab: Flatten  \u2022  Wheel: Tension  \u2022  T: Tangents"
                ),
            }
        else:
            if factor < -EPSILON:
                title = "Flatten \u2190 First Key"
            elif factor > EPSILON:
                title = "Flatten \u2192 Last Key"
            else:
                title = "Flatten Keys"
            slider_payload = {
                "mode": "bipolar",
                "title": title,
                "factor": factor,
                "percent_text": percent_text,
                "left_label": "First (-100%)",
                "center_label": "0%",
                "right_label": "Last (+100%)",
                "custom_badges": (("FLATTEN", (102, 152, 224, 225)),),
                "precision": precision,
                "snap": bool(session.snap_active),
                "numeric_text": str(session.numeric.text or ""),
                "hint": (
                    "LMB/Enter: Confirm  \u2022  RMB/Esc: Cancel  \u2022  "
                    "Tab: Match Edge  \u2022  Shift: Precision  \u2022  Ctrl: Snap 10%"
                ),
            }
        return {
            "text": "",
            "slider": slider_payload,
            "_overlay_rect": self._overlay_geometry,
        }
