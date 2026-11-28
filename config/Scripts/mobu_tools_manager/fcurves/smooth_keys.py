"""Endpoint-anchored bipolar FCurve smoothing and sharpening engine."""

from __future__ import absolute_import

from .flatten import (
    _begin_curve_edit,
    _end_curve_edit,
    _hermite_bridge,
    _is_cubic_key,
    _key_time_ticks,
    _key_value,
    _tangent_mode_enums,
)
from .snapshots import capture_selected_keys
from .tangents import EPSILON, TangentSnapshot, clamp


SUPPORTED_SMOOTH_KEYS_MODES = ("hermite", "linear")
DIFFUSION_SCALE = 0.12
DIFFUSION_EXPONENT = 1.6
SLOPE_LIMIT_MULTIPLIER = 2.5


class SmoothKeySpan(object):
    """Ordered selected key sequence (>= 3 keys) anchored at first and last key."""

    def __init__(self, indices, snapshots):
        self.indices = tuple(int(idx) for idx in indices)
        self.snapshots = tuple(snapshots)
        self.first_index = self.indices[0]
        self.last_index = self.indices[-1]
        self.interior_indices = self.indices[1:-1]
        self.interior_snapshots = self.snapshots[1:-1]


class CurveSmoothGroup(object):
    """Selected keys and endpoint-anchored spans on one visible FCurve."""

    def __init__(self, curve, snapshots, spans, times, original_values):
        self.curve = curve
        self.snapshots = tuple(snapshots)
        self.property = self.snapshots[0].property if self.snapshots else None
        self.spans = tuple(spans)
        self.times = tuple(times)
        self.original_values = tuple(original_values)
        self.snapshot_by_index = {
            int(item.original_index): item for item in self.snapshots
        }
        interior = []
        seen_indices = set()
        for span in self.spans:
            for snap in span.interior_snapshots:
                idx = int(snap.original_index)
                if idx not in seen_indices:
                    seen_indices.add(idx)
                    interior.append(snap)
        self.interior_snapshots = tuple(interior)


def _contiguous_islands(ordered_indices):
    islands = []
    if not ordered_indices:
        return islands
    start = [ordered_indices[0]]
    for idx in ordered_indices[1:]:
        if idx == start[-1] + 1:
            start.append(idx)
        else:
            islands.append(tuple(start))
            start = [idx]
    islands.append(tuple(start))
    return islands


def eligible_smooth_groups(records):
    """Return per-curve smooth groups for visible curves with >= 3 selected keys."""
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
        items = sorted(
            by_curve[curve],
            key=lambda item: (item.original_time, item.original_index),
        )
        if len(items) < 3:
            continue

        try:
            key_count = len(curve.Keys)
        except Exception:
            key_count = 0
        if key_count < 3:
            continue

        times = [_key_time_ticks(curve, idx) for idx in range(key_count)]
        orig_values = [_key_value(curve, idx) for idx in range(key_count)]
        snapshot_by_index = {}
        for item in items:
            idx = int(item.original_index)
            if 0 <= idx < key_count:
                snapshot_by_index[idx] = item
                orig_values[idx] = float(item.original_value)
                times[idx] = int(item.original_time)

        ordered_indices = sorted(snapshot_by_index.keys())
        if len(ordered_indices) < 3:
            continue

        islands = _contiguous_islands(ordered_indices)
        candidate_spans = [island for island in islands if len(island) >= 3]
        if not candidate_spans:
            # Sparse/cherry-picked selection fallback: treat all selected keys as one span.
            candidate_spans = [tuple(ordered_indices)]

        valid_spans = []
        for span_indices in candidate_spans:
            span_t = float(times[span_indices[-1]] - times[span_indices[0]])
            if span_t <= EPSILON:
                continue
            span_snaps = tuple(snapshot_by_index[idx] for idx in span_indices)
            valid_spans.append(SmoothKeySpan(span_indices, span_snaps))

        if not valid_spans:
            continue

        groups.append(
            CurveSmoothGroup(
                curve,
                items,
                valid_spans,
                times,
                orig_values,
            )
        )
    return tuple(groups)


def _compute_baseline(times, original_values, span_indices, mode, edge_tension):
    """Compute endpoint-pinned Linear or Curve-Adapted Hermite baseline values."""
    idx_first = span_indices[0]
    idx_last = span_indices[-1]
    t0 = float(times[idx_first])
    t1 = float(times[idx_last])
    span_t = t1 - t0
    v0 = float(original_values[idx_first])
    v1 = float(original_values[idx_last])

    if abs(span_t) <= EPSILON:
        return [float(original_values[idx]) for idx in span_indices]

    u_coords = [
        clamp((float(times[idx]) - t0) / span_t, 0.0, 1.0)
        for idx in span_indices
    ]
    u_coords[0] = 0.0
    u_coords[-1] = 1.0

    linear_vals = [v0 + ((v1 - v0) * u) for u in u_coords]
    mode_norm = str(mode or "hermite").strip().lower()
    tension = clamp(edge_tension, 0.0, 1.0)
    if mode_norm != "hermite" or tension <= EPSILON:
        linear_vals[0] = v0
        linear_vals[-1] = v1
        return linear_vals

    chord_slope = (v1 - v0) / span_t
    if idx_first > 0:
        dt_in = float(times[idx_first] - times[idx_first - 1])
        d0 = (
            (v0 - float(original_values[idx_first - 1])) / dt_in
            if dt_in > EPSILON
            else chord_slope
        )
    else:
        d0 = chord_slope

    if idx_last < len(times) - 1:
        dt_out = float(times[idx_last + 1] - times[idx_last])
        d1 = (
            (float(original_values[idx_last + 1]) - v1) / dt_out
            if dt_out > EPSILON
            else chord_slope
        )
    else:
        d1 = chord_slope

    span_vals = [float(original_values[idx]) for idx in span_indices]
    selection_span_v = max(span_vals) - min(span_vals)
    dv_limit = max(abs(v1 - v0), selection_span_v, 1e-4) * SLOPE_LIMIT_MULTIPLIER
    m0 = clamp(d0 * span_t, -dv_limit, dv_limit)
    m1 = clamp(d1 * span_t, -dv_limit, dv_limit)

    baseline = []
    for u, v_lin in zip(u_coords, linear_vals):
        v_herm = _hermite_bridge(u, v0, m0, v1, m1)
        baseline.append(((1.0 - tension) * v_lin) + (tension * v_herm))
    baseline[0] = v0
    baseline[-1] = v1
    return baseline


def solve_endpoint_diffusion(u_coords, residuals, strength_abs):
    """Solve (I + lam * L) r_hat = r with r_hat[0] = r_hat[-1] = 0 in O(n) time."""
    count = len(u_coords)
    if count < 3 or len(residuals) != count:
        return list(residuals)

    strength_abs = clamp(abs(float(strength_abs)), 0.0, 1.0)
    if strength_abs <= EPSILON:
        out = [float(val) for val in residuals]
        out[0] = 0.0
        out[-1] = 0.0
        return out
    if strength_abs >= 1.0 - 1e-5:
        return [0.0] * count

    lam = DIFFUSION_SCALE * (strength_abs ** DIFFUSION_EXPONENT) / (
        1.0 - strength_abs
    )
    interior_count = count - 2

    lower = [0.0] * interior_count
    diag = [0.0] * interior_count
    upper = [0.0] * interior_count
    rhs = [0.0] * interior_count

    for k in range(interior_count):
        i = k + 1
        h_l = max(float(u_coords[i] - u_coords[i - 1]), 1e-9)
        h_r = max(float(u_coords[i + 1] - u_coords[i]), 1e-9)
        h_avg = 0.5 * (h_l + h_r)
        lower[k] = -lam / (h_avg * h_l)
        upper[k] = -lam / (h_avg * h_r)
        diag[k] = 1.0 + (lam / h_avg) * ((1.0 / h_l) + (1.0 / h_r))
        rhs[k] = float(residuals[i])

    # Thomas tridiagonal forward elimination
    for k in range(1, interior_count):
        factor = lower[k] / diag[k - 1]
        diag[k] -= factor * upper[k - 1]
        rhs[k] -= factor * rhs[k - 1]

    # Back substitution
    solved = [0.0] * interior_count
    solved[-1] = rhs[-1] / diag[-1]
    for k in range(interior_count - 2, -1, -1):
        solved[k] = (rhs[k] - (upper[k] * solved[k + 1])) / diag[k]

    return [0.0] + solved + [0.0]


def compute_span_values(
    times,
    original_values,
    span_indices,
    signed_factor,
    mode="hermite",
    edge_tension=1.0,
):
    """Return {key_index: target_value} strictly for interior keys of one span."""
    if len(span_indices) < 3:
        return {}
    signed_factor = clamp(float(signed_factor), -1.0, 1.0)
    if abs(signed_factor) <= EPSILON:
        return {}

    t0 = float(times[span_indices[0]])
    t1 = float(times[span_indices[-1]])
    span_t = t1 - t0
    if abs(span_t) <= EPSILON:
        return {}

    u_coords = [
        clamp((float(times[idx]) - t0) / span_t, 0.0, 1.0)
        for idx in span_indices
    ]
    u_coords[0] = 0.0
    u_coords[-1] = 1.0

    baseline = _compute_baseline(
        times,
        original_values,
        span_indices,
        mode=mode,
        edge_tension=edge_tension,
    )
    residuals = [
        float(original_values[idx]) - float(baseline[pos])
        for pos, idx in enumerate(span_indices)
    ]
    residuals[0] = 0.0
    residuals[-1] = 0.0

    smoothed_residuals = solve_endpoint_diffusion(
        u_coords,
        residuals,
        abs(signed_factor),
    )

    updates = {}
    is_smooth = signed_factor >= 0.0
    for pos in range(1, len(span_indices) - 1):
        idx = int(span_indices[pos])
        if is_smooth:
            target = float(baseline[pos]) + float(smoothed_residuals[pos])
        else:
            detail = float(residuals[pos]) - float(smoothed_residuals[pos])
            target = float(baseline[pos]) + float(residuals[pos]) + detail
        updates[idx] = float(target)
    return updates


class SmoothKeysMutationService(object):
    """Interior-key smoothing/sharpening with lossless 0% and cancel restore."""

    def __init__(self, groups):
        self.groups = tuple(groups)
        self.snapshots = tuple(
            snap for group in self.groups for snap in group.interior_snapshots
        )
        self._tangents = {}
        self._cubic_keys = {}
        self._original_weight_modes = {}
        self._original_curve_tcb = {}
        self._dirty = False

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

            for snapshot in group.interior_snapshots:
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

    @staticmethod
    def _set_auto_tangent(curve, snapshot, tangent_mode_enum):
        idx = int(snapshot.original_index)
        if tangent_mode_enum is not None:
            try:
                curve.KeySetTangentBreak(idx, False)
                curve.KeySetTangentMode(idx, tangent_mode_enum.kFBTangentModeAuto)
                return
            except Exception:
                pass
        if hasattr(curve, "KeySetTangentMode"):
            try:
                curve.KeySetTangentBreak(idx, False)
            except Exception:
                pass
            try:
                curve.KeySetTangentMode(idx, "auto")
            except Exception:
                pass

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

    def preview_zones(self):
        """Return (t_start, t_end) tick pairs for every active span."""
        zones = []
        for group in self.groups:
            for span in group.spans:
                t0 = int(group.times[span.first_index])
                t1 = int(group.times[span.last_index])
                zones.append((min(t0, t1), max(t0, t1)))
        return tuple(zones)

    def interior_points(self):
        """Return (time_ticks, current_value) pairs for active interior keys."""
        points = []
        for group in self.groups:
            for snap in group.interior_snapshots:
                points.append((int(snap.original_time), float(snap.current_value)))
        return tuple(points)

    def apply(
        self,
        factor,
        mode="hermite",
        edge_tension=1.0,
        auto_tangents=True,
    ):
        """Apply bipolar smooth (>0) or sharpen (<0) factor in [-1.0, +1.0]."""
        factor = clamp(factor, -1.0, 1.0)
        if abs(factor) <= EPSILON:
            if not self._dirty:
                return False
            return self.restore()

        mode_norm = (
            "linear"
            if str(mode or "").strip().lower() == "linear"
            else "hermite"
        )
        tension = clamp(edge_tension, 0.0, 1.0)
        tangent_mode_enum = _tangent_mode_enums()
        any_updates = False

        for group in self.groups:
            updates = {}
            for span in group.spans:
                updates.update(
                    compute_span_values(
                        group.times,
                        group.original_values,
                        span.indices,
                        factor,
                        mode=mode_norm,
                        edge_tension=tension,
                    )
                )
            if not updates:
                continue

            any_updates = True
            curve = group.curve
            weight_modes = self._original_weight_modes.get(curve, ())
            curve_tcb = self._original_curve_tcb.get(curve, ())
            token = _begin_curve_edit(curve)
            try:
                for idx, new_value in updates.items():
                    snapshot = group.snapshot_by_index.get(idx)
                    if snapshot is None:
                        continue
                    self._set_value(curve, int(idx), new_value)
                    snapshot.current_value = float(new_value)
                    if self._cubic_keys.get(snapshot, False):
                        if auto_tangents:
                            self._set_auto_tangent(
                                curve,
                                snapshot,
                                tangent_mode_enum,
                            )
                        else:
                            self._restore_single_tangent(
                                curve,
                                snapshot,
                                tangent_mode_enum,
                                weight_modes=weight_modes,
                                curve_tcb=curve_tcb,
                            )
            finally:
                _end_curve_edit(curve, token)
                self._restore_selection(curve, group.snapshots)

        if any_updates:
            self._dirty = True
        return bool(any_updates)

    def restore(self):
        """Losslessly restore original interior key values, tangents, and selection."""
        tangent_mode_enum = _tangent_mode_enums()
        for group in self.groups:
            curve = group.curve
            if not group.interior_snapshots:
                continue
            token = _begin_curve_edit(curve)
            try:
                for snapshot in group.interior_snapshots:
                    index = int(snapshot.original_index)
                    self._set_value(curve, index, snapshot.original_value)
                    snapshot.current_value = float(snapshot.original_value)

                curve_tangents = [
                    (snapshot, self._tangents[snapshot])
                    for snapshot in group.interior_snapshots
                    if snapshot in self._tangents
                ]
                if curve_tangents and tangent_mode_enum is not None:
                    try:
                        # Break first so writing left/right derivatives never
                        # overwrites the opposite handle before mode restore.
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
