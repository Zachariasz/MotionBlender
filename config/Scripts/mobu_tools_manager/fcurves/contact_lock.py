"""Contact plateau detection and lossless FCurve stabilization for foot/contact lock.

Detects low-velocity contact phases (such as foot-plant frames with micro-bobbing
on Y or micro-sliding on X/Z) on selected models' ``Lcl Translation`` (and
optionally ``Lcl Rotation``) FCurves, then interactively flattens detected zones
with smooth anti-pop edge feathering and lossless cancel/axis-switch restoration.
"""

from __future__ import absolute_import

import bisect
import math

from .discovery import CurveRecord, displayed_curve_records
from .feather import frame_ticks_for_context
from .flatten import (
    _begin_curve_edit,
    _end_curve_edit,
    _is_cubic_key,
    _tangent_mode_enums,
)
from .snapshots import _key_selected, _key_value
from .tangents import EPSILON, TangentSnapshot, clamp


ALL_AXES = frozenset(("x", "y", "z"))
AXIS_ORDER = ("x", "y", "z")
AXIS_INDEX = {"x": 0, "y": 1, "z": 2}

MIN_SENSITIVITY = 0.05
MAX_SENSITIVITY = 20.0
DEFAULT_SENSITIVITY = 0.60

Y_TARGETS = ("floor_zero", "zone_min", "zone_median", "first_key")
XZ_TARGETS = ("zone_median", "zone_mean", "first_key")
DETECTION_MODES = ("auto", "3d", "per_axis")

APEX_MAX_SPAN_FRAMES = 8.0


def _key_time_ticks(curve, index):
    try:
        return int(curve.KeyGetTime(index).Get())
    except Exception:
        pass
    try:
        return int(curve.Keys[index].Time.Get())
    except Exception:
        return 0


def _median(values):
    ordered = sorted(float(v) for v in values)
    count = len(ordered)
    if count == 0:
        return 0.0
    mid = count // 2
    if count % 2 == 1:
        return ordered[mid]
    return 0.5 * (ordered[mid - 1] + ordered[mid])


def _mean(values):
    if not values:
        return 0.0
    return sum(float(v) for v in values) / float(len(values))


def _cosine_falloff(u):
    u = clamp(u, 0.0, 1.0)
    return 0.5 * (1.0 + math.cos(math.pi * u))


class ContactAxisConstraint(object):
    """2-state single-axis (X/Y/Z) and plane-exclusion (Shift+X/Y/Z) toggle."""

    def __init__(self):
        self.active_axes = ALL_AXES
        self._previous_axes = ALL_AXES
        self.space = "global"

    @property
    def axis(self):
        if len(self.active_axes) == 1:
            return next(iter(self.active_axes))
        return None

    @staticmethod
    def accepts(axis):
        return str(axis or "").lower() in ("x", "y", "z")

    def toggle(self, axis, exclude=False):
        axis = str(axis or "").lower()
        if not self.accepts(axis):
            return False
        self._previous_axes = self.active_axes
        if exclude:
            target = ALL_AXES - frozenset((axis,))
        else:
            target = frozenset((axis,))
        if self.active_axes == target:
            self.active_axes = ALL_AXES
        else:
            self.active_axes = target
        return True

    def press(self, axis):
        """Standard InteractionSession hook (single-axis 2-state toggle)."""
        return self.toggle(axis, exclude=False)

    def apply_shift_override(self, axis):
        """Reinterpret the just-completed press as a Shift plane exclusion."""
        axis = str(axis or "").lower()
        if not self.accepts(axis):
            return False
        self.active_axes = self._previous_axes
        return self.toggle(axis, exclude=True)

    @property
    def ordered_axes(self):
        return tuple(a for a in AXIS_ORDER if a in self.active_axes)

    @property
    def label(self):
        ordered = self.ordered_axes
        if len(ordered) == 3:
            return "ALL XYZ"
        if len(ordered) == 1:
            return "AXIS %s" % ordered[0].upper()
        return "PLANE %s" % "".join(a.upper() for a in ordered)

    @property
    def badge_color(self):
        ordered = self.ordered_axes
        if len(ordered) == 1:
            return {
                "x": (235, 85, 85, 235),
                "y": (65, 215, 105, 235),
                "z": (90, 155, 255, 235),
            }[ordered[0]]
        if len(ordered) == 2:
            return (195, 145, 255, 235)
        return (120, 195, 240, 235)

    @property
    def zone_color(self):
        ordered = self.ordered_axes
        if len(ordered) == 1:
            return {
                "x": (235, 85, 85, 120),
                "y": (65, 215, 105, 120),
                "z": (90, 155, 255, 120),
            }[ordered[0]]
        if len(ordered) == 2:
            return (180, 130, 245, 115)
        return (85, 175, 255, 115)


class ContactKeySnapshot(object):
    """Immutable original key state for one FCurve key."""

    def __init__(self, curve, index, time_ticks, value, selected):
        self.curve = curve
        self.original_index = int(index)
        self.time_ticks = int(time_ticks)
        self.original_value = float(value)
        self.current_value = float(value)
        self.original_selected = bool(selected)


class CapturedAxisCurve(object):
    """Captured immutable snapshot of a single axis FCurve (Translation or Rotation)."""

    def __init__(self, prop, node, curve, channel_kind, axis):
        self.property = prop
        self.node = node
        self.curve = curve
        self.channel_kind = str(channel_kind)  # "translation" | "rotation"
        self.axis = str(axis)  # "x" | "y" | "z"

        keys = []
        times = []
        values = []
        selected_indices = []
        try:
            key_count = len(curve.Keys)
        except Exception:
            key_count = 0

        for idx in range(key_count):
            t_ticks = _key_time_ticks(curve, idx)
            val = _key_value(curve, idx)
            sel = _key_selected(curve, idx)
            keys.append(ContactKeySnapshot(curve, idx, t_ticks, val, sel))
            times.append(t_ticks)
            values.append(val)
            if sel:
                selected_indices.append(idx)

        self.keys = tuple(keys)
        self.times = tuple(times)
        self.values = tuple(values)
        self.selected_indices = tuple(selected_indices)

        self.cubic_flags = {}
        self.tangents = {}
        weight_modes = []
        tcb_states = []
        for idx, snap in enumerate(self.keys):
            try:
                weight_modes.append(curve.KeyGetTangentWeightMode(idx))
            except Exception:
                weight_modes.append(None)
            tcb_vals = []
            for getter_name in (
                "KeyGetTCBTension",
                "KeyGetTCBContinuity",
                "KeyGetTCBBias",
            ):
                try:
                    tcb_vals.append(float(getattr(curve, getter_name)(idx)))
                except Exception:
                    tcb_vals.append(None)
            tcb_states.append(tuple(tcb_vals))

            key_obj = None
            try:
                key_obj = curve.Keys[idx]
            except Exception:
                key_obj = None
            is_cubic = _is_cubic_key(curve, idx, key_obj)
            self.cubic_flags[idx] = is_cubic
            if is_cubic:
                try:
                    self.tangents[idx] = TangentSnapshot(snap, idx)
                except Exception:
                    pass

        self.original_weight_modes = tuple(weight_modes)
        self.original_curve_tcb = tuple(tcb_states)

    def sample_at(self, time_ticks):
        """Piecewise-linear immutable sample of original values at ``time_ticks``."""
        times = self.times
        values = self.values
        if not times:
            return 0.0
        if time_ticks <= times[0]:
            return values[0]
        if time_ticks >= times[-1]:
            return values[-1]
        pos = bisect.bisect_left(times, time_ticks)
        if times[pos] == time_ticks:
            return values[pos]
        t0 = times[pos - 1]
        t1 = times[pos]
        if t1 == t0:
            return values[pos]
        alpha = float(time_ticks - t0) / float(t1 - t0)
        return values[pos - 1] + alpha * (values[pos] - values[pos - 1])

    def key_indices_in_range(self, start_ticks, end_ticks):
        if not self.times:
            return ()
        lo = bisect.bisect_left(self.times, int(start_ticks))
        hi = bisect.bisect_right(self.times, int(end_ticks))
        return tuple(range(lo, hi))


class ContactTargetModel(object):
    """One animated model with captured Translation and optional Rotation curves."""

    def __init__(
        self,
        model,
        translation_curves,
        rotation_curves,
        range_start,
        range_end,
        scoped_to_selection=False,
    ):
        self.model = model
        self.translation_curves = dict(translation_curves)
        self.rotation_curves = dict(rotation_curves)
        self.range_start = int(range_start)
        self.range_end = int(range_end)
        self.scoped_to_selection = bool(scoped_to_selection)

        # Precompute unified time grid over translation curves inside active range
        unified_times = set()
        for captured in self.translation_curves.values():
            for idx in captured.key_indices_in_range(
                self.range_start,
                self.range_end,
            ):
                unified_times.add(captured.times[idx])
        self.grid_times = tuple(sorted(unified_times))
        self.grid_samples = {
            axis: tuple(
                captured.sample_at(t) for t in self.grid_times
            )
            for axis, captured in self.translation_curves.items()
        }

    def all_captured_curves(self):
        curves = []
        for axis in AXIS_ORDER:
            if axis in self.translation_curves:
                curves.append(self.translation_curves[axis])
        for axis in AXIS_ORDER:
            if axis in self.rotation_curves:
                curves.append(self.rotation_curves[axis])
        return tuple(curves)


class ContactZone(object):
    """One detected low-velocity contact plateau interval."""

    def __init__(self, start_ticks, end_ticks, axes):
        self.start_ticks = int(start_ticks)
        self.end_ticks = int(end_ticks)
        self.axes = frozenset(axes)


def _is_active_override_layer(context):
    """Return True when current layer is an unmuted non-additive layer > 0."""
    try:
        take = getattr(context, "current_take", None)
        if take is None:
            return False
        layer_idx = int(take.GetCurrentLayer())
        if layer_idx <= 0:
            return False
        layer = getattr(context, "animation_layer", None)
        if layer is None or bool(getattr(layer, "Mute", False)):
            return False
        try:
            from pyfbsdk import FBLayerMode

            additive_mode = getattr(FBLayerMode, "kFBLayerModeAdditive", None)
        except Exception:
            additive_mode = None
        mode = getattr(layer, "LayerMode", None)
        return additive_mode is None or mode != additive_mode
    except Exception:
        return False


def _property_has_safe_override_keys(context, prop, layer):
    """Verify an Override-layer property actually carries animation without mutating it.

    On MotionBuilder 2024-2027, reading ``subnode.FCurve`` or ``subnode.KeyCount``
    on an unkeyed Override/OverridePassthrough property lazily allocates a blocking
    ``(0, 0, 0)`` curve.  We avoid that by checking FCurve focus first and falling
    back to non-mutating ``layer.Mute`` data diffing.
    """
    try:
        if bool(prop.IsFocused()):
            return True
    except Exception:
        pass
    try:
        member_count = int(prop.GetSubMemberCount())
        for idx in range(member_count):
            if bool(prop.IsFocusedChild(idx)):
                return True
    except Exception:
        pass

    # Fallback: safe Mute-toggle diff on current frame
    try:
        scene = getattr(context, "scene", None)
        val_unmuted = tuple(float(v) for v in prop.Data)
        prev_mute = bool(layer.Mute)
        try:
            layer.Mute = True
            if scene is not None:
                scene.Evaluate()
            val_muted = tuple(float(v) for v in prop.Data)
        finally:
            layer.Mute = prev_mute
            if scene is not None:
                scene.Evaluate()
        return any(
            abs(a - b) > 1e-5 for a, b in zip(val_unmuted, val_muted)
        )
    except Exception:
        return False


def _curve_for_node(node, layer):
    curve = None
    if layer is not None:
        try:
            curve = node.GetFCurve(layer)
        except Exception:
            curve = None
    if curve is None:
        try:
            curve = node.FCurve
        except Exception:
            curve = None
    return curve


def _capture_vector_property(context, prop, channel_kind, layer, is_override):
    if prop is None:
        return {}
    try:
        is_animated = getattr(prop, "IsAnimated", None)
        if callable(is_animated) and not bool(is_animated()):
            return {}
    except Exception:
        pass

    if is_override and not _property_has_safe_override_keys(context, prop, layer):
        return {}

    try:
        root = prop.GetAnimationNode()
    except Exception:
        root = None
    if root is None:
        return {}

    try:
        children = tuple(root.Nodes)
    except Exception:
        children = ()
    if not children:
        return {}

    captured = {}
    for axis, idx in (("x", 0), ("y", 1), ("z", 2)):
        if idx >= len(children):
            continue
        subnode = children[idx]
        curve = _curve_for_node(subnode, layer)
        if curve is None:
            continue
        try:
            if len(curve.Keys) < 2:
                continue
        except Exception:
            continue
        captured[axis] = CapturedAxisCurve(prop, subnode, curve, channel_kind, axis)
    return captured


def _transport_range_ticks(context):
    player = getattr(context, "player_control", None)
    if player is None:
        return None
    try:
        start = int(player.LoopStart.Get())
        stop = int(player.LoopStop.Get())
        if stop > start:
            return (start, stop)
    except Exception:
        pass
    try:
        zoom_start = int(player.ZoomWindowStart.Get())
        zoom_stop = int(player.ZoomWindowStop.Get())
        if zoom_stop > zoom_start:
            return (zoom_start, zoom_stop)
    except Exception:
        pass
    return None


def _resolve_model_time_range(context, translation_curves, rotation_curves):
    all_curves = list(translation_curves.values()) + list(rotation_curves.values())
    selected_times = []
    all_times = []
    for cap in all_curves:
        if cap.times:
            all_times.append(cap.times[0])
            all_times.append(cap.times[-1])
        for idx in cap.selected_indices:
            selected_times.append(cap.times[idx])

    if len(selected_times) >= 2:
        lo = min(selected_times)
        hi = max(selected_times)
        if hi > lo:
            return (lo, hi, True)

    if not all_times:
        return (0, 0, False)
    full_lo = min(all_times)
    full_hi = max(all_times)

    transport = _transport_range_ticks(context)
    if transport is not None:
        t_lo, t_hi = transport
        # Use transport range if it intersects the curve's key span
        if t_hi >= full_lo and t_lo <= full_hi:
            return (max(full_lo, t_lo), min(full_hi, t_hi), False)
    return (full_lo, full_hi, False)


def _discover_target_models(context):
    models = []
    seen = set()

    def _add_model(candidate):
        if candidate is None or id(candidate) in seen:
            return
        if getattr(candidate, "Translation", None) is None:
            return
        seen.add(id(candidate))
        models.append(candidate)

    selection = getattr(context, "selection", None)
    if selection is not None:
        raw_models = None
        for attr in ("snapshot", "models"):
            getter = getattr(selection, attr, None)
            if callable(getter):
                try:
                    raw_models = tuple(getter() or ())
                    break
                except Exception:
                    raw_models = None
        if raw_models is None:
            try:
                raw_models = tuple(selection)
            except Exception:
                raw_models = ()
        for model in raw_models:
            _add_model(model)

    if not models:
        try:
            from pyfbsdk import FBGetSelectedModels, FBModelList

            mlist = FBModelList()
            FBGetSelectedModels(mlist)
            for model in mlist:
                _add_model(model)
        except Exception:
            pass

    if not models:
        try:
            records = displayed_curve_records(context)
        except Exception:
            records = ()
        for record in records:
            prop = getattr(record, "property", None)
            owner_getter = getattr(prop, "GetOwner", None)
            owner = None
            if callable(owner_getter):
                try:
                    owner = owner_getter()
                except Exception:
                    owner = None
            _add_model(owner)
    return tuple(models)


def capture_contact_targets(context):
    """Capture immutable Translation (+ optional Rotation) targets for selected models."""
    models = _discover_target_models(context)
    if not models:
        return ()

    layer = getattr(context, "animation_layer", None)
    is_override = _is_active_override_layer(context)
    targets = []

    for model in models:
        trans_prop = getattr(model, "Translation", None)
        rot_prop = getattr(model, "Rotation", None)
        translation_curves = _capture_vector_property(
            context,
            trans_prop,
            "translation",
            layer,
            is_override,
        )
        if not translation_curves:
            continue
        rotation_curves = _capture_vector_property(
            context,
            rot_prop,
            "rotation",
            layer,
            is_override,
        )
        range_start, range_end, scoped_sel = _resolve_model_time_range(
            context,
            translation_curves,
            rotation_curves,
        )
        if range_end <= range_start:
            continue
        target = ContactTargetModel(
            model,
            translation_curves,
            rotation_curves,
            range_start,
            range_end,
            scoped_to_selection=scoped_sel,
        )
        if len(target.grid_times) >= 2:
            targets.append(target)
    return tuple(targets)


def _median_filter_3(values):
    count = len(values)
    if count <= 2:
        return list(values)
    out = [values[0]]
    for i in range(1, count - 1):
        a, b, c = values[i - 1], values[i], values[i + 1]
        if a <= b <= c or c <= b <= a:
            out.append(b)
        elif b <= a <= c or c <= a <= b:
            out.append(a)
        else:
            out.append(c)
    out.append(values[-1])
    return out


def _detect_runs_for_axes(
    grid_times,
    grid_samples,
    detect_axes,
    frame_ticks,
    sensitivity,
    min_frames,
):
    """Detect low-velocity contact intervals on ``detect_axes``."""
    count = len(grid_times)
    if count < 2:
        return ()
    available_axes = tuple(a for a in detect_axes if a in grid_samples)
    if not available_axes:
        return ()

    frame_ticks_f = max(1.0, float(frame_ticks))
    threshold = max(MIN_SENSITIVITY, float(sensitivity))
    min_span_frames = max(1.0, float(max(2, int(min_frames)) - 1))

    seg_count = count - 1
    seg_dt = []
    seg_speeds = []
    for i in range(seg_count):
        dt_frames = max(
            1e-4,
            float(grid_times[i + 1] - grid_times[i]) / frame_ticks_f,
        )
        seg_dt.append(dt_frames)
        sq_sum = 0.0
        for axis in available_axes:
            vals = grid_samples[axis]
            vel = (vals[i + 1] - vals[i]) / dt_frames
            sq_sum += vel * vel
        seg_speeds.append(math.sqrt(sq_sum))

    # Suppress isolated 1-frame mocap jitter spikes while keeping sharp lift-offs
    filtered = _median_filter_3(seg_speeds) if seg_count >= 5 else seg_speeds
    low = [
        (seg_speeds[i] <= threshold)
        or (filtered[i] <= threshold and seg_speeds[i] <= threshold * 1.5)
        for i in range(seg_count)
    ]

    # Bridge single-segment noise gaps inside a contact plateau
    if seg_count >= 3:
        bridged = list(low)
        for i in range(1, seg_count - 1):
            if (
                not low[i]
                and low[i - 1]
                and low[i + 1]
                and seg_dt[i] <= 1.5
                and seg_speeds[i] <= threshold * 1.5
            ):
                bridged[i] = True
        low = bridged

    zones = []
    i = 0
    y_samples = grid_samples.get("y")
    check_apex = ("y" in available_axes) and (y_samples is not None)
    apex_drop = max(0.25, threshold * 1.25)

    while i < seg_count:
        if not low[i]:
            i += 1
            continue
        start_seg = i
        while i < seg_count and low[i]:
            i += 1
        end_seg = i - 1

        idx_start = start_seg
        idx_end = end_seg + 1
        span_frames = (
            float(grid_times[idx_end] - grid_times[idx_start]) / frame_ticks_f
        )
        if span_frames + 1e-4 < min_span_frames:
            continue

        # Reject brief airborne swing apexes where Y rises to a peak and drops back
        if (
            check_apex
            and span_frames < APEX_MAX_SPAN_FRAMES
            and idx_start > 0
            and idx_end < count - 1
        ):
            before_idx = max(0, idx_start - 2)
            after_idx = min(count - 1, idx_end + 2)
            zone_min_y = min(y_samples[idx_start : idx_end + 1])
            if (
                y_samples[before_idx] < zone_min_y - apex_drop
                and y_samples[after_idx] < zone_min_y - apex_drop
            ):
                continue

        zones.append(
            ContactZone(
                grid_times[idx_start],
                grid_times[idx_end],
                available_axes,
            )
        )
    return tuple(zones)


def detect_contact_zones_for_target(
    target,
    active_axes,
    frame_ticks,
    sensitivity,
    detection_mode="auto",
    min_frames=3,
):
    """Return ``dict[axis -> tuple[ContactZone, ...]]`` for one target model."""
    active_ordered = tuple(a for a in AXIS_ORDER if a in active_axes)
    if not active_ordered:
        return {}

    mode = str(detection_mode or "auto").strip().lower()
    if mode not in DETECTION_MODES:
        mode = "auto"

    if mode == "3d":
        shared_zones = _detect_runs_for_axes(
            target.grid_times,
            target.grid_samples,
            AXIS_ORDER,
            frame_ticks,
            sensitivity,
            min_frames,
        )
        return {axis: shared_zones for axis in active_ordered}

    if mode == "per_axis":
        return {
            axis: _detect_runs_for_axes(
                target.grid_times,
                target.grid_samples,
                (axis,),
                frame_ticks,
                sensitivity,
                min_frames,
            )
            for axis in active_ordered
        }

    # "auto": detect using Euclidean speed over the active axes set
    shared_zones = _detect_runs_for_axes(
        target.grid_times,
        target.grid_samples,
        active_ordered,
        frame_ticks,
        sensitivity,
        min_frames,
    )
    return {axis: shared_zones for axis in active_ordered}


def _zone_target_value(
    values,
    channel_kind,
    axis,
    y_target="floor_zero",
    floor_y=0.0,
    xz_target="zone_median",
):
    if not values:
        return 0.0
    if channel_kind == "translation" and axis == "y":
        mode = str(y_target or "floor_zero").lower()
        if mode == "floor_zero":
            return float(floor_y)
        if mode == "zone_min":
            return min(values)
        if mode == "first_key":
            return float(values[0])
        return _median(values)

    mode = str(xz_target or "zone_median").lower()
    if mode == "zone_mean":
        return _mean(values)
    if mode == "first_key":
        return float(values[0])
    return _median(values)


class ContactLockMutationService(object):
    """Lossless key-value + inner-tangent mutation for Contact Lock."""

    def __init__(self, targets, frame_ticks):
        self.targets = tuple(targets)
        self.frame_ticks = max(1, int(frame_ticks))
        self._dirty_indices_by_curve = {}
        self._dirty = False
        self.last_zones_by_target = {}
        self.last_affected_keys = 0
        self.last_zone_count = 0

    @staticmethod
    def _set_value(curve, index, value):
        try:
            curve.KeySetValue(index, float(value))
            return
        except Exception:
            pass
        curve.Keys[index].Value = float(value)

    @staticmethod
    def _restore_selection(captured, indices):
        curve = captured.curve
        for idx in indices:
            expected = captured.keys[idx].original_selected
            try:
                if bool(curve.Keys[idx].Selected) == expected:
                    continue
            except Exception:
                pass
            try:
                curve.Keys[idx].Selected = expected
                continue
            except Exception:
                pass
            try:
                curve.KeySetSelected(idx, expected)
            except Exception:
                pass

    @staticmethod
    def _restore_key_tangent(captured, idx, tangent_mode_enum):
        tangent = captured.tangents.get(idx)
        if tangent is None or tangent_mode_enum is None:
            return
        curve = captured.curve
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
            if idx < len(captured.original_weight_modes):
                w_mode = captured.original_weight_modes[idx]
                if w_mode is not None:
                    try:
                        curve.KeySetTangentWeightMode(idx, w_mode)
                    except Exception:
                        pass
            if idx < len(captured.original_curve_tcb):
                for setter_name, value in zip(
                    (
                        "KeySetTCBTension",
                        "KeySetTCBContinuity",
                        "KeySetTCBBias",
                    ),
                    captured.original_curve_tcb[idx],
                ):
                    if value is not None:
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
    def _flatten_key_tangent(
        captured,
        idx,
        flatten_left,
        flatten_right,
        amount,
        tangent_mode_enum,
    ):
        tangent = captured.tangents.get(idx)
        if tangent is None or tangent_mode_enum is None:
            return
        if not flatten_left and not flatten_right:
            return
        curve = captured.curve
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
        try:
            curve.KeySetTangentMode(idx, mode)
            curve.KeySetTangentBreak(idx, needs_break)
            curve.KeySetLeftDerivative(idx, target_left)
            curve.KeySetRightDerivative(idx, target_right)
            tangent.current_left_derivative = target_left
            tangent.current_right_derivative = target_right
        except Exception:
            pass

    def _compute_curve_edits(
        self,
        captured,
        zones,
        range_start,
        range_end,
        strength,
        y_target,
        floor_y,
        xz_target,
        edge_feather_frames,
    ):
        """Return ``(value_map, inner_tangent_map)`` for one captured curve."""
        if not zones or strength <= EPSILON:
            return {}, {}

        value_map = {}
        inner_tangent_map = {}
        zone_key_set = set()
        zone_records = []

        for zone in zones:
            indices = captured.key_indices_in_range(
                zone.start_ticks,
                zone.end_ticks,
            )
            if not indices:
                continue
            orig_vals = [captured.values[idx] for idx in indices]
            target_val = _zone_target_value(
                orig_vals,
                captured.channel_kind,
                captured.axis,
                y_target=y_target,
                floor_y=floor_y,
                xz_target=xz_target,
            )
            idx_set = set(indices)
            zone_key_set.update(idx_set)
            for idx in indices:
                orig = captured.values[idx]
                value_map[idx] = orig + strength * (target_val - orig)
                inner_tangent_map[idx] = (
                    (idx - 1) in idx_set,
                    (idx + 1) in idx_set,
                )
            zone_records.append((zone, indices, target_val))

        feather_frames = max(0, int(edge_feather_frames))
        if feather_frames > 0 and zone_records:
            feather_ticks = feather_frames * self.frame_ticks
            denom = float(feather_ticks + self.frame_ticks)
            feather_accum = {}
            for zone, indices, target_val in zone_records:
                first_idx = indices[0]
                last_idx = indices[-1]
                left_delta = strength * (target_val - captured.values[first_idx])
                right_delta = strength * (target_val - captured.values[last_idx])

                # Left wing outside zone
                if abs(left_delta) > EPSILON:
                    k = first_idx - 1
                    while k >= 0:
                        t_k = captured.times[k]
                        if t_k < range_start:
                            break
                        dist = zone.start_ticks - t_k
                        if dist > feather_ticks:
                            break
                        if k not in zone_key_set and dist > 0:
                            w = _cosine_falloff(float(dist) / denom)
                            num, wsum = feather_accum.get(k, (0.0, 0.0))
                            feather_accum[k] = (num + w * left_delta, wsum + w)
                        k -= 1

                # Right wing outside zone
                if abs(right_delta) > EPSILON:
                    k = last_idx + 1
                    key_total = len(captured.keys)
                    while k < key_total:
                        t_k = captured.times[k]
                        if t_k > range_end:
                            break
                        dist = t_k - zone.end_ticks
                        if dist > feather_ticks:
                            break
                        if k not in zone_key_set and dist > 0:
                            w = _cosine_falloff(float(dist) / denom)
                            num, wsum = feather_accum.get(k, (0.0, 0.0))
                            feather_accum[k] = (num + w * right_delta, wsum + w)
                        k += 1

            for idx, (weighted_delta, weight_sum) in feather_accum.items():
                if idx in zone_key_set:
                    continue
                # Clamp combined weight to 1.0 when two adjacent zones overlap
                if weight_sum > 1.0:
                    delta = weighted_delta / weight_sum
                else:
                    delta = weighted_delta
                value_map[idx] = captured.values[idx] + delta

        return value_map, inner_tangent_map

    def detect(
        self,
        active_axes,
        sensitivity,
        detection_mode="auto",
        min_frames=3,
    ):
        """Recompute zones for all targets without mutating curves."""
        zones_by_target = {}
        unique_spans = set()
        for target in self.targets:
            per_axis = detect_contact_zones_for_target(
                target,
                active_axes=active_axes,
                frame_ticks=self.frame_ticks,
                sensitivity=sensitivity,
                detection_mode=detection_mode,
                min_frames=min_frames,
            )
            zones_by_target[target] = per_axis
            for zones in per_axis.values():
                for z in zones:
                    unique_spans.add((id(target), z.start_ticks, z.end_ticks))
        self.last_zones_by_target = zones_by_target
        self.last_zone_count = len(unique_spans)
        return zones_by_target

    def apply(
        self,
        strength,
        active_axes,
        sensitivity,
        y_target="floor_zero",
        floor_y=0.0,
        xz_target="zone_median",
        detection_mode="auto",
        min_frames=3,
        edge_feather_frames=2,
        include_rotation=False,
    ):
        """Apply stabilization across active axes and restore inactive/exited keys."""
        strength = clamp(strength, 0.0, 1.0)
        zones_by_target = self.detect(
            active_axes=active_axes,
            sensitivity=sensitivity,
            detection_mode=detection_mode,
            min_frames=min_frames,
        )

        if strength <= EPSILON:
            self.last_affected_keys = self._count_zone_keys(
                zones_by_target,
                include_rotation=include_rotation,
            )
            if not self._dirty:
                return False
            return self.restore()

        tangent_mode_enum = _tangent_mode_enums()
        any_changed = False
        affected_keys = 0

        for target in self.targets:
            per_axis_zones = zones_by_target.get(target) or {}
            # Build combined zones for rotation when per_axis mode is active
            all_target_zones = None
            if include_rotation and target.rotation_curves:
                all_target_zones = per_axis_zones

            for captured in target.all_captured_curves():
                is_rot = captured.channel_kind == "rotation"
                if is_rot and not include_rotation:
                    zones = ()
                elif captured.axis not in active_axes:
                    zones = ()
                elif is_rot:
                    zones = (all_target_zones or {}).get(captured.axis, ())
                    if not zones and all_target_zones:
                        # Fallback to any detected translation zone on this target
                        merged = []
                        seen_spans = set()
                        for z_list in all_target_zones.values():
                            for z in z_list:
                                span = (z.start_ticks, z.end_ticks)
                                if span not in seen_spans:
                                    seen_spans.add(span)
                                    merged.append(z)
                        zones = tuple(sorted(merged, key=lambda z: z.start_ticks))
                else:
                    zones = per_axis_zones.get(captured.axis, ())

                new_values, new_tangents = self._compute_curve_edits(
                    captured,
                    zones,
                    target.range_start,
                    target.range_end,
                    strength,
                    y_target=y_target,
                    floor_y=floor_y,
                    xz_target=xz_target,
                    edge_feather_frames=edge_feather_frames,
                )

                prev_dirty = self._dirty_indices_by_curve.get(captured, set())
                new_dirty = set(new_values.keys())
                to_restore = prev_dirty - new_dirty
                if not new_dirty and not to_restore:
                    continue

                curve = captured.curve
                token = _begin_curve_edit(curve)
                try:
                    for idx in sorted(to_restore):
                        snap = captured.keys[idx]
                        self._set_value(curve, idx, snap.original_value)
                        snap.current_value = snap.original_value
                        if captured.cubic_flags.get(idx, False):
                            self._restore_key_tangent(
                                captured,
                                idx,
                                tangent_mode_enum,
                            )
                        any_changed = True

                    for idx, val in sorted(new_values.items()):
                        snap = captured.keys[idx]
                        self._set_value(curve, idx, val)
                        snap.current_value = float(val)
                        if captured.cubic_flags.get(idx, False):
                            sides = new_tangents.get(idx)
                            if sides is not None:
                                self._flatten_key_tangent(
                                    captured,
                                    idx,
                                    sides[0],
                                    sides[1],
                                    strength,
                                    tangent_mode_enum,
                                )
                            elif idx in prev_dirty:
                                # Key shifted from zone interior to edge feather
                                self._restore_key_tangent(
                                    captured,
                                    idx,
                                    tangent_mode_enum,
                                )
                        any_changed = True
                finally:
                    _end_curve_edit(curve, token)
                    self._restore_selection(captured, prev_dirty | new_dirty)

                if new_dirty:
                    self._dirty_indices_by_curve[captured] = new_dirty
                    affected_keys += len(new_dirty)
                else:
                    self._dirty_indices_by_curve.pop(captured, None)

        self.last_affected_keys = affected_keys
        self._dirty = bool(self._dirty_indices_by_curve)
        return any_changed

    def _count_zone_keys(self, zones_by_target, include_rotation=False):
        total = 0
        for target, per_axis in zones_by_target.items():
            for axis, zones in per_axis.items():
                cap = target.translation_curves.get(axis)
                if cap is not None:
                    seen = set()
                    for z in zones:
                        seen.update(
                            cap.key_indices_in_range(z.start_ticks, z.end_ticks)
                        )
                    total += len(seen)
                if include_rotation:
                    rcap = target.rotation_curves.get(axis)
                    if rcap is not None:
                        seen = set()
                        for z in zones:
                            seen.update(
                                rcap.key_indices_in_range(
                                    z.start_ticks,
                                    z.end_ticks,
                                )
                            )
                        total += len(seen)
        return total

    def active_zone_time_spans(self):
        """Return deduplicated ``((start_ticks, end_ticks), ...)`` for overlay."""
        spans = set()
        for per_axis in self.last_zones_by_target.values():
            for zones in per_axis.values():
                for zone in zones:
                    spans.add((zone.start_ticks, zone.end_ticks))
        return tuple(sorted(spans))

    def active_zone_points(self, active_axes, include_rotation=False):
        """Return ``((time_ticks, current_value), ...)`` for detected zone keys."""
        points = []
        for target, per_axis in self.last_zones_by_target.items():
            for axis in AXIS_ORDER:
                if axis not in active_axes:
                    continue
                zones = per_axis.get(axis, ())
                if not zones:
                    continue
                curves = []
                if axis in target.translation_curves:
                    curves.append(target.translation_curves[axis])
                if include_rotation and axis in target.rotation_curves:
                    curves.append(target.rotation_curves[axis])
                for cap in curves:
                    seen = set()
                    for zone in zones:
                        for idx in cap.key_indices_in_range(
                            zone.start_ticks,
                            zone.end_ticks,
                        ):
                            if idx not in seen:
                                seen.add(idx)
                                snap = cap.keys[idx]
                                points.append((snap.time_ticks, snap.current_value))
        return tuple(points)

    def restore(self):
        """Losslessly restore every modified curve, tangent, and selection state."""
        if not self._dirty_indices_by_curve:
            self._dirty = False
            return False

        tangent_mode_enum = _tangent_mode_enums()
        for captured, dirty_indices in list(self._dirty_indices_by_curve.items()):
            if not dirty_indices:
                continue
            curve = captured.curve
            token = _begin_curve_edit(curve)
            try:
                for idx in sorted(dirty_indices):
                    snap = captured.keys[idx]
                    self._set_value(curve, idx, snap.original_value)
                    snap.current_value = snap.original_value
                    if captured.cubic_flags.get(idx, False):
                        self._restore_key_tangent(
                            captured,
                            idx,
                            tangent_mode_enum,
                        )
            finally:
                _end_curve_edit(curve, token)
                self._restore_selection(captured, dirty_indices)

        self._dirty_indices_by_curve.clear()
        self._dirty = False
        return True
