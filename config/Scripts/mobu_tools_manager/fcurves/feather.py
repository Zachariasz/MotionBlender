"""Anchor-locked neighbor feathering and relaxation for MotionBuilder FCurves."""

from __future__ import absolute_import

import math

from .snapshots import _key_selected, _key_value


EPSILON = 1e-6
MAX_CAPTURE_WINDOW_FRAMES = 240


def frame_ticks_for_context(context):
    """Return ticks per frame for the current MotionBuilder transport FPS."""
    try:
        mode = context.player_control.GetTransportFps()
        from pyfbsdk import FBTime

        return max(1, abs(int(FBTime(0, 0, 0, 1, 0, mode).Get())))
    except Exception:
        return 1


def _key_time_ticks(curve, index):
    try:
        return int(curve.KeyGetTime(index).Get())
    except Exception:
        pass
    try:
        return int(curve.Keys[index].Time.Get())
    except Exception:
        return 0


def _clamp(value, minimum, maximum):
    return max(float(minimum), min(float(maximum), float(value)))


def _cosine_falloff(u):
    u = _clamp(u, 0.0, 1.0)
    return 0.5 * (1.0 - math.cos(math.pi * u))


def ticks_per_second_for_context(context):
    """Return ticks per second for the active MotionBuilder transport FPS."""
    try:
        mode = context.player_control.GetTransportFps()
        from pyfbsdk import FBTime

        ticks = abs(int(FBTime(0, 0, 1, 0, 0, mode).Get()))
        if ticks > 0:
            return float(ticks)
    except Exception:
        pass
    try:
        from pyfbsdk import FBTime

        ticks = abs(int(FBTime(0, 0, 1, 0).Get()))
        if ticks > 0:
            return float(ticks)
    except Exception:
        pass
    return 46186158000.0


def _hermite_bridge(s, v0, m0, v1, m1):
    s = _clamp(s, 0.0, 1.0)
    s2 = s * s
    s3 = s2 * s
    h00 = 2.0 * s3 - 3.0 * s2 + 1.0
    h10 = s3 - 2.0 * s2 + s
    h01 = -2.0 * s3 + 3.0 * s2
    h11 = s3 - s2
    return (h00 * v0) + (h10 * m0) + (h01 * v1) + (h11 * m1)


class NeighborKeySnapshot(object):
    """Original value and tangent state of one unselected neighbor key."""

    def __init__(self, record, index, time_ticks, value):
        self.record = record
        self.property = record.property
        self.curve = record.curve
        self.index = int(index)
        self.time_ticks = int(time_ticks)
        self.original_value = float(value)
        self.current_value = float(value)
        self.original_tangent_mode = None
        self.original_tangent_break = None
        self.original_weight_mode = None
        self.original_left_derivative = None
        self.original_right_derivative = None
        self.tangent_dirty = False

        curve = record.curve
        for attr_name, getter_name in (
            ("original_tangent_mode", "KeyGetTangentMode"),
            ("original_tangent_break", "KeyGetTangentBreak"),
            ("original_weight_mode", "KeyGetTangentWeightMode"),
            ("original_left_derivative", "KeyGetLeftDerivative"),
            ("original_right_derivative", "KeyGetRightDerivative"),
        ):
            getter = getattr(curve, getter_name, None)
            if callable(getter):
                try:
                    setattr(self, attr_name, getter(self.index))
                except Exception:
                    pass


class FeatherWing(object):
    """One side (left or right) of a selected-key island."""

    def __init__(
        self,
        side,
        anchor_index,
        anchor_time,
        anchor_value,
        anchor_slope,
        candidate_indices,
        outer_fallback_index,
    ):
        self.side = str(side)
        self.anchor_index = int(anchor_index)
        self.anchor_time = int(anchor_time)
        self.anchor_value = float(anchor_value)
        self.anchor_slope = float(anchor_slope)
        # Ordered from nearest-to-anchor outward
        self.candidate_indices = tuple(int(idx) for idx in candidate_indices)
        self.outer_fallback_index = (
            int(outer_fallback_index)
            if outer_fallback_index is not None
            else None
        )


class CurveFeatherPlan(object):
    """Captured curve topology and immutable snapshots for neighbor feathering."""

    def __init__(
        self,
        record,
        times,
        values,
        selected_flags,
        wings,
        neighbor_map,
    ):
        self.record = record
        self.curve = record.curve
        self.property = record.property
        self.times = tuple(times)
        self.original_values = tuple(values)
        self.selected_flags = tuple(selected_flags)
        self.wings = tuple(wings)
        self.neighbor_map = dict(neighbor_map)


def _selected_islands(selected_flags):
    islands = []
    start = None
    for idx, flag in enumerate(selected_flags):
        if flag and start is None:
            start = idx
        elif not flag and start is not None:
            islands.append((start, idx - 1))
            start = None
    if start is not None:
        islands.append((start, len(selected_flags) - 1))
    return islands


def _island_edge_slope(times, values, start_idx, end_idx, side):
    if end_idx <= start_idx:
        return 0.0
    if side == "left":
        dt = float(times[start_idx + 1] - times[start_idx])
        if abs(dt) <= EPSILON:
            return 0.0
        return (values[start_idx + 1] - values[start_idx]) / dt
    dt = float(times[end_idx] - times[end_idx - 1])
    if abs(dt) <= EPSILON:
        return 0.0
    return (values[end_idx] - values[end_idx - 1]) / dt


def _outer_slope(times, values, outer_idx, side):
    if side == "left":
        if outer_idx > 0:
            dt = float(times[outer_idx] - times[outer_idx - 1])
            if abs(dt) > EPSILON:
                return (values[outer_idx] - values[outer_idx - 1]) / dt
        return 0.0
    if outer_idx < len(times) - 1:
        dt = float(times[outer_idx + 1] - times[outer_idx])
        if abs(dt) > EPSILON:
            return (values[outer_idx + 1] - values[outer_idx]) / dt
    return 0.0


def build_feather_plans(records, max_window_ticks):
    """Capture selected islands and neighboring keys across visible curves."""
    plans = []
    max_ticks = max(1, int(max_window_ticks))
    for record in records:
        curve = record.curve
        try:
            key_count = len(curve.Keys)
        except Exception:
            continue
        if key_count < 2:
            continue

        times = []
        values = []
        selected_flags = []
        for idx in range(key_count):
            times.append(_key_time_ticks(curve, idx))
            values.append(_key_value(curve, idx))
            selected_flags.append(_key_selected(curve, idx))

        islands = _selected_islands(selected_flags)
        if not islands:
            continue

        wings = []
        neighbor_indices = set()
        for island_pos, (start_idx, end_idx) in enumerate(islands):
            prev_island_end = (
                islands[island_pos - 1][1] if island_pos > 0 else -1
            )
            next_island_start = (
                islands[island_pos + 1][0]
                if island_pos + 1 < len(islands)
                else key_count
            )

            # Left wing (walking outward from start_idx - 1 down toward prev_island_end + 1)
            left_candidates = []
            outer_left = None
            t_start = times[start_idx]
            for idx in range(start_idx - 1, prev_island_end, -1):
                if (t_start - times[idx]) <= max_ticks:
                    left_candidates.append(idx)
                else:
                    outer_left = idx
                    break
            if outer_left is None and prev_island_end >= 0:
                outer_left = prev_island_end
            if left_candidates:
                wings.append(
                    FeatherWing(
                        "left",
                        start_idx,
                        t_start,
                        values[start_idx],
                        _island_edge_slope(times, values, start_idx, end_idx, "left"),
                        left_candidates,
                        outer_left,
                    )
                )
                neighbor_indices.update(left_candidates)

            # Right wing (walking outward from end_idx + 1 up toward next_island_start - 1)
            right_candidates = []
            outer_right = None
            t_end = times[end_idx]
            for idx in range(end_idx + 1, next_island_start):
                if (times[idx] - t_end) <= max_ticks:
                    right_candidates.append(idx)
                else:
                    outer_right = idx
                    break
            if outer_right is None and next_island_start < key_count:
                outer_right = next_island_start
            if right_candidates:
                wings.append(
                    FeatherWing(
                        "right",
                        end_idx,
                        t_end,
                        values[end_idx],
                        _island_edge_slope(times, values, start_idx, end_idx, "right"),
                        right_candidates,
                        outer_right,
                    )
                )
                neighbor_indices.update(right_candidates)

        has_wings = bool(wings)
        if not has_wings:
            continue

        neighbor_map = {}
        for idx in sorted(neighbor_indices):
            neighbor_map[idx] = NeighborKeySnapshot(
                record,
                idx,
                times[idx],
                values[idx],
            )
        plans.append(
            CurveFeatherPlan(
                record,
                times,
                values,
                selected_flags,
                wings,
                neighbor_map,
            )
        )
    return tuple(plans)


def _wing_active_keys(plan, wing, window_ticks):
    """Return (active_indices_outward, outer_anchor_index) for window_ticks."""
    active = []
    outer_idx = wing.outer_fallback_index
    for idx in wing.candidate_indices:
        dist = abs(plan.times[idx] - wing.anchor_time)
        if dist <= window_ticks:
            active.append(idx)
        else:
            outer_idx = idx
            break
    if not active:
        return (), None
    if outer_idx is None:
        # Window reached the end of the curve; keep the outermost key pinned.
        if len(active) == 1:
            return (), None
        outer_idx = active.pop()
    return tuple(active), int(outer_idx)


def _compute_bridge_wing(plan, wing, active_indices, outer_idx, strength):
    t_in = float(wing.anchor_time)
    v_in = float(wing.anchor_value)
    t_out = float(plan.times[outer_idx])
    v_out = float(plan.original_values[outer_idx])
    span = t_in - t_out
    if abs(span) <= EPSILON:
        return {}

    d_out = _outer_slope(plan.times, plan.original_values, outer_idx, wing.side)
    d_in = float(wing.anchor_slope)

    dv_limit = max(abs(v_in - v_out) * 2.5, 1e-4)
    m0 = _clamp(d_out * span, -dv_limit, dv_limit)
    m1 = _clamp(d_in * span, -dv_limit, dv_limit)

    updates = {}
    for idx in active_indices:
        t = float(plan.times[idx])
        s = _clamp((t - t_out) / span, 0.0, 1.0)
        v_bridge = _hermite_bridge(s, v_out, m0, v_in, m1)
        weight = _clamp(strength, 0.0, 1.0) * _cosine_falloff(s)
        v_orig = plan.original_values[idx]
        updates[idx] = ((1.0 - weight) * v_orig) + (weight * v_bridge)
    return updates


def _taubin_step(chain_indices, times, work_values, factor):
    deltas = {}
    for pos in range(1, len(chain_indices) - 1):
        idx_prev = chain_indices[pos - 1]
        idx_curr = chain_indices[pos]
        idx_next = chain_indices[pos + 1]
        dt_left = abs(float(times[idx_curr] - times[idx_prev]))
        dt_right = abs(float(times[idx_next] - times[idx_curr]))
        denom = dt_left + dt_right
        if denom <= EPSILON:
            continue
        target = (
            (dt_right * work_values[idx_prev])
            + (dt_left * work_values[idx_next])
        ) / denom
        deltas[idx_curr] = factor * (target - work_values[idx_curr])
    for idx, delta in deltas.items():
        work_values[idx] += delta


def _compute_relax_wing(plan, wing, active_indices, outer_idx, strength):
    strength = _clamp(strength, 0.0, 1.0)
    if strength <= 0.0 or not active_indices:
        return {}
    if wing.side == "left":
        chain = [outer_idx] + list(reversed(active_indices)) + [wing.anchor_index]
    else:
        chain = [wing.anchor_index] + list(active_indices) + [outer_idx]

    t_in = float(wing.anchor_time)
    t_out = float(plan.times[outer_idx])
    span = abs(t_in - t_out)
    if span <= EPSILON:
        return {}

    total_passes = strength * 12.0
    full_passes = int(math.floor(total_passes))
    frac = total_passes - float(full_passes)

    work = dict((idx, float(plan.original_values[idx])) for idx in chain)
    for _ in range(full_passes):
        _taubin_step(chain, plan.times, work, 0.5)
        _taubin_step(chain, plan.times, work, -0.46)

    next_work = dict(work)
    if frac > EPSILON:
        _taubin_step(chain, plan.times, next_work, 0.5)
        _taubin_step(chain, plan.times, next_work, -0.46)

    updates = {}
    for idx in active_indices:
        u = _clamp(abs(float(plan.times[idx]) - t_out) / span, 0.0, 1.0)
        falloff = _cosine_falloff(u)
        relaxed = ((1.0 - frac) * work[idx]) + (frac * next_work[idx])
        v_orig = plan.original_values[idx]
        updates[idx] = ((1.0 - falloff) * v_orig) + (falloff * relaxed)
    return updates


class FeatherService(object):
    """Applies, previews, and restores neighbor feathering safely."""

    def __init__(self, plans, ticks_per_second=None):
        self.plans = tuple(plans)
        self.ticks_per_second = (
            float(ticks_per_second)
            if ticks_per_second is not None and ticks_per_second > 0
            else 46186158000.0
        )

    def active_neighbor_snapshots(self, window_ticks, mode="bridge"):
        """Return active NeighborKeySnapshots for the requested mode/window."""
        del mode
        w_ticks = max(1, int(window_ticks))
        snapshots = []
        for plan in self.plans:
            seen = set()
            for wing in plan.wings:
                active, outer_idx = _wing_active_keys(plan, wing, w_ticks)
                if not active or outer_idx is None:
                    continue
                for idx in active:
                    if idx not in seen and idx in plan.neighbor_map:
                        seen.add(idx)
                        snapshots.append(plan.neighbor_map[idx])
        return tuple(snapshots)

    def preview_zones(self, window_ticks, mode="bridge"):
        """Return (t_start, t_end) tick pairs for every active zone."""
        del mode
        zones = []
        w_ticks = max(1, int(window_ticks))
        for plan in self.plans:
            for wing in plan.wings:
                active, outer_idx = _wing_active_keys(plan, wing, w_ticks)
                if not active or outer_idx is None:
                    continue
                t0 = min(plan.times[outer_idx], wing.anchor_time)
                t1 = max(plan.times[outer_idx], wing.anchor_time)
                zones.append((int(t0), int(t1)))
        return tuple(zones)

    def compute_targets(self, strength, window_ticks, mode="bridge"):
        """Compute {plan: {index: target_value}} for current parameters."""
        mode_norm = str(mode or "bridge").strip().lower()
        strength = _clamp(strength, 0.0, 1.0)
        w_ticks = max(1, int(window_ticks))
        all_targets = {}
        for plan in self.plans:
            accum = {}
            counts = {}
            for wing in plan.wings:
                active, outer_idx = _wing_active_keys(plan, wing, w_ticks)
                if not active or outer_idx is None:
                    continue
                if mode_norm == "relax":
                    wing_updates = _compute_relax_wing(
                        plan,
                        wing,
                        active,
                        outer_idx,
                        strength,
                    )
                else:
                    wing_updates = _compute_bridge_wing(
                        plan,
                        wing,
                        active,
                        outer_idx,
                        strength,
                    )
                for idx, val in wing_updates.items():
                    accum[idx] = accum.get(idx, 0.0) + float(val)
                    counts[idx] = counts.get(idx, 0) + 1
            plan_targets = {}
            for idx, snap in plan.neighbor_map.items():
                if idx in accum and counts.get(idx, 0) > 0:
                    plan_targets[idx] = accum[idx] / float(counts[idx])
                else:
                    plan_targets[idx] = snap.original_value
            all_targets[plan] = plan_targets
        return all_targets

    @staticmethod
    def _set_auto_tangent(curve, snap):
        try:
            from pyfbsdk import FBTangentMode

            curve.KeySetTangentBreak(snap.index, False)
            curve.KeySetTangentMode(snap.index, FBTangentMode.kFBTangentModeAuto)
            snap.tangent_dirty = True
            return
        except Exception:
            pass
        if hasattr(curve, "KeySetTangentMode"):
            try:
                curve.KeySetTangentMode(snap.index, "auto")
                snap.tangent_dirty = True
            except Exception:
                pass

    @staticmethod
    def _restore_tangent(curve, snap):
        if not snap.tangent_dirty:
            return
        try:
            if (
                snap.original_tangent_mode is not None
                and hasattr(curve, "KeySetTangentMode")
            ):
                curve.KeySetTangentMode(snap.index, snap.original_tangent_mode)
            if (
                snap.original_tangent_break is not None
                and hasattr(curve, "KeySetTangentBreak")
            ):
                curve.KeySetTangentBreak(
                    snap.index,
                    bool(snap.original_tangent_break),
                )
            if (
                snap.original_weight_mode is not None
                and hasattr(curve, "KeySetTangentWeightMode")
            ):
                curve.KeySetTangentWeightMode(
                    snap.index,
                    snap.original_weight_mode,
                )
            if (
                snap.original_left_derivative is not None
                and hasattr(curve, "KeySetLeftDerivative")
            ):
                curve.KeySetLeftDerivative(
                    snap.index,
                    float(snap.original_left_derivative),
                )
            if (
                snap.original_right_derivative is not None
                and hasattr(curve, "KeySetRightDerivative")
            ):
                curve.KeySetRightDerivative(
                    snap.index,
                    float(snap.original_right_derivative),
                )
        finally:
            snap.tangent_dirty = False

    def apply(self, strength, window_ticks, mode="bridge", auto_tangents=True):
        """Apply feather values and optional auto tangents on modified neighbors."""
        all_targets = self.compute_targets(strength, window_ticks, mode=mode)
        changed_count = 0
        for plan in self.plans:
            curve = plan.curve
            targets = all_targets.get(plan, {})
            dirty_snaps = []
            for idx, snap in plan.neighbor_map.items():
                target_val = float(targets.get(idx, snap.original_value))
                val_changed = abs(target_val - snap.current_value) > EPSILON
                modified_from_orig = (
                    abs(target_val - snap.original_value) > EPSILON
                )
                want_auto = bool(auto_tangents) and modified_from_orig
                if val_changed or want_auto or snap.tangent_dirty:
                    dirty_snaps.append((snap, target_val, want_auto))
            if not dirty_snaps:
                continue

            began = False
            try:
                try:
                    curve.EditBegin()
                    began = True
                except Exception:
                    try:
                        curve.KeyModifyBegin()
                        began = True
                    except Exception:
                        pass
                for snap, target_val, want_auto in dirty_snaps:
                    if abs(target_val - snap.current_value) > EPSILON:
                        try:
                            curve.KeySetValue(snap.index, target_val)
                        except Exception:
                            curve.Keys[snap.index].Value = target_val
                        snap.current_value = target_val
                        changed_count += 1
                    if want_auto:
                        self._set_auto_tangent(curve, snap)
                    elif snap.tangent_dirty:
                        self._restore_tangent(curve, snap)
            finally:
                if began:
                    try:
                        curve.EditEnd()
                    except Exception:
                        try:
                            curve.KeyModifyEnd()
                        except Exception:
                            pass
        return changed_count

    def restore(self):
        """Restore all neighbor keys and tangents."""
        for plan in self.plans:
            curve = plan.curve
            dirty = [
                snap
                for snap in plan.neighbor_map.values()
                if abs(snap.current_value - snap.original_value) > EPSILON
                or snap.tangent_dirty
            ]
            if not dirty:
                continue
            began = False
            try:
                try:
                    curve.EditBegin()
                    began = True
                except Exception:
                    try:
                        curve.KeyModifyBegin()
                        began = True
                    except Exception:
                        pass
                for snap in dirty:
                    try:
                        curve.KeySetValue(snap.index, snap.original_value)
                    except Exception:
                        curve.Keys[snap.index].Value = snap.original_value
                    snap.current_value = snap.original_value
                    self._restore_tangent(curve, snap)
            finally:
                if began:
                    try:
                        curve.EditEnd()
                    except Exception:
                        try:
                            curve.KeyModifyEnd()
                        except Exception:
                            pass
