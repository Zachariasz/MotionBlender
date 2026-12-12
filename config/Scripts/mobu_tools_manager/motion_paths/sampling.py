"""Layer-safe FCurve capture, mutation, and 2-tier 3D trajectory sampling."""

from __future__ import absolute_import

import math

from ..fcurves.contact_lock import (
    _ancestor_chain,
    _curve_for_node,
    _discover_target_models,
    _is_active_override_layer,
    _model_has_animated_trs,
    _model_parent,
    _property_has_safe_override_keys,
    _read_world_mat3_and_pos,
    _transport_range_ticks,
)
from ..fcurves.feather import frame_ticks_for_context
from ..fcurves.flatten import (
    _begin_curve_edit,
    _end_curve_edit,
    _tangent_mode_enums,
)
from ..fcurves.snapshots import _key_selected, _key_value
from .timing_math import classify_curve_density


MAX_TRACK_MODELS = 6
MAX_SWEEP_FRAMES = 300
MIN_WINDOW_SPAN_FRAMES = 10

TRACK_COLORS = (
    (95, 185, 245),   # Primary: cyan-blue
    (175, 145, 240),  # Secondary 1: soft violet
    (115, 215, 165),  # Secondary 2: mint
    (235, 155, 195),  # Secondary 3: rose
    (155, 200, 115),  # Secondary 4: lime
    (215, 180, 125),  # Secondary 5: sand
)

TRS_PROPERTY_GROUPS = (
    ("translation", ("Translation (Lcl)", "Lcl Translation")),
    ("rotation", ("Rotation (Lcl)", "Lcl Rotation")),
    ("scaling", ("Scaling (Lcl)", "Lcl Scaling")),
)


def _key_time_ticks(curve, index):
    try:
        return int(curve.KeyGetTime(index).Get())
    except Exception:
        pass
    try:
        return int(curve.Keys[index].Time.Get())
    except Exception:
        return 0


def _key_derivative(curve, index, side):
    attr_name = "LeftDerivative" if side == "left" else "RightDerivative"
    getter_name = (
        "KeyGetLeftDerivative" if side == "left" else "KeyGetRightDerivative"
    )
    try:
        getter = getattr(curve, getter_name, None)
        if callable(getter):
            return float(getter(index))
    except Exception:
        pass
    try:
        return float(getattr(curve.Keys[index], attr_name, 0.0))
    except Exception:
        return 0.0


def _key_interpolation(curve, index):
    try:
        getter = getattr(curve, "KeyGetInterpolation", None)
        if callable(getter):
            return getter(index)
    except Exception:
        pass
    try:
        return getattr(curve.Keys[index], "Interpolation", None)
    except Exception:
        return None


def _key_tangent_mode(curve, index):
    try:
        getter = getattr(curve, "KeyGetTangentMode", None)
        if callable(getter):
            return getter(index)
    except Exception:
        pass
    try:
        return getattr(curve.Keys[index], "TangentMode", None)
    except Exception:
        return None


def _key_tangent_break(curve, index):
    try:
        getter = getattr(curve, "KeyGetTangentBreak", None)
        if callable(getter):
            return bool(getter(index))
    except Exception:
        pass
    try:
        return bool(getattr(curve.Keys[index], "TangentBreak", False))
    except Exception:
        return False


def _is_constant_interp(interp):
    if interp is None:
        return False
    return "constant" in str(interp).lower()


def _is_auto_tangent(tangent_mode):
    if tangent_mode is None:
        return False
    return "auto" in str(tangent_mode).lower()


def _make_fb_time(ticks):
    try:
        from pyfbsdk import FBTime

        return FBTime(int(ticks))
    except Exception:
        return int(ticks)


class MotionPathKeySnapshot(object):
    """Immutable original key state + live tracked time/value for one key."""

    __slots__ = (
        "index",
        "orig_time",
        "orig_value",
        "orig_ld",
        "orig_rd",
        "orig_interp",
        "orig_tangent_mode",
        "orig_tangent_break",
        "orig_selected",
        "is_constant",
        "is_auto",
        "current_time",
        "current_value",
    )

    def __init__(self, curve, index):
        self.index = int(index)
        self.orig_time = _key_time_ticks(curve, index)
        self.orig_value = float(_key_value(curve, index))
        self.orig_ld = _key_derivative(curve, index, "left")
        self.orig_rd = _key_derivative(curve, index, "right")
        self.orig_interp = _key_interpolation(curve, index)
        self.orig_tangent_mode = _key_tangent_mode(curve, index)
        self.orig_tangent_break = _key_tangent_break(curve, index)
        self.orig_selected = bool(_key_selected(curve, index))
        self.is_constant = _is_constant_interp(self.orig_interp)
        self.is_auto = _is_auto_tangent(self.orig_tangent_mode)
        self.current_time = int(self.orig_time)
        self.current_value = float(self.orig_value)


class CapturedChannel(object):
    """Captured FCurve channel with sparse/dense mutation and lossless restore."""

    def __init__(self, model, prop, node, curve, channel_kind, axis_name):
        self.model = model
        self.property = prop
        self.node = node
        self.curve = curve
        self.channel_kind = str(channel_kind)
        self.axis_name = str(axis_name)
        self.keys = []
        try:
            key_count = len(curve.Keys)
        except Exception:
            key_count = 0
        for idx in range(key_count):
            try:
                self.keys.append(MotionPathKeySnapshot(curve, idx))
            except Exception:
                continue
        self.keys.sort(key=lambda item: item.orig_time)

    def key_tuples_for_sparse(self):
        return tuple(
            (
                item.index,
                item.orig_time,
                item.orig_value,
                item.orig_ld,
                item.orig_rd,
                item.is_auto,
                item.is_constant,
            )
            for item in self.keys
        )

    def key_tuples_for_dense(self):
        return tuple(
            (item.index, item.orig_time, item.orig_value)
            for item in self.keys
        )

    def evaluate_original(self, time_ticks):
        """Evaluate original curve cleanly if supported, else None."""
        eval_fn = getattr(self.curve, "Evaluate", None)
        if not callable(eval_fn):
            return None
        try:
            return float(eval_fn(_make_fb_time(time_ticks)))
        except Exception:
            return None

    def _resolve_key_indices(self):
        """Map each snapshot to its current FCurve key index via current_time."""
        try:
            curve_keys = tuple(self.curve.Keys)
        except Exception:
            curve_keys = ()
        by_time = {}
        for idx in range(len(curve_keys)):
            t_val = _key_time_ticks(self.curve, idx)
            by_time[int(t_val)] = idx
        resolved = {}
        for snap in self.keys:
            idx = by_time.get(int(snap.current_time))
            if idx is None and 0 <= snap.index < len(curve_keys):
                idx = snap.index
            if idx is not None:
                resolved[snap] = idx
        return resolved

    def _write_time(self, index, ticks):
        fb_time = _make_fb_time(ticks)
        try:
            self.curve.KeySetTime(index, fb_time)
            return
        except Exception:
            pass
        try:
            self.curve.Keys[index].Time = fb_time
        except Exception:
            pass

    def _write_value(self, index, value):
        try:
            self.curve.KeySetValue(index, float(value))
            return
        except Exception:
            pass
        try:
            self.curve.Keys[index].Value = float(value)
        except Exception:
            pass

    def _write_derivatives(self, index, ld, rd, restore_mode=False, orig_mode=None, orig_break=False):
        try:
            key_obj = self.curve.Keys[index]
        except Exception:
            key_obj = None
        if restore_mode and orig_mode is not None:
            try:
                self.curve.KeySetTangentMode(index, orig_mode)
            except Exception:
                if key_obj is not None:
                    try:
                        key_obj.TangentMode = orig_mode
                    except Exception:
                        pass
            try:
                self.curve.KeySetTangentBreak(index, bool(orig_break))
            except Exception:
                if key_obj is not None:
                    try:
                        key_obj.TangentBreak = bool(orig_break)
                    except Exception:
                        pass
        if key_obj is not None:
            try:
                key_obj.LeftDerivative = float(ld)
            except Exception:
                pass
            try:
                key_obj.RightDerivative = float(rd)
            except Exception:
                pass

    def _restore_selection(self):
        resolved = self._resolve_key_indices()
        for snap in self.keys:
            idx = resolved.get(snap)
            if idx is None:
                continue
            try:
                if bool(self.curve.Keys[idx].Selected) == bool(snap.orig_selected):
                    continue
            except Exception:
                pass
            try:
                self.curve.Keys[idx].Selected = bool(snap.orig_selected)
                continue
            except Exception:
                pass
            try:
                self.curve.KeySetSelected(idx, bool(snap.orig_selected))
            except Exception:
                pass

    def apply_sparse_targets(self, targets_by_index):
        """Apply sparse ``{orig_index: {time_ticks, value, ld, rd}}`` safely."""
        if not self.keys or not targets_by_index:
            return False
        changed_snaps = []
        for snap in self.keys:
            target = targets_by_index.get(snap.index)
            if target is None:
                continue
            t_ticks = int(target["time_ticks"])
            val = float(target["value"])
            if (
                t_ticks != int(snap.current_time)
                or abs(val - float(snap.current_value)) > 1e-6
            ):
                changed_snaps.append((snap, target))
        if not changed_snaps:
            return False

        moving_right = (
            sum(int(t["time_ticks"]) - int(s.current_time) for s, t in changed_snaps) > 0
        )
        ordered = sorted(
            changed_snaps,
            key=lambda pair: pair[0].current_time,
            reverse=moving_right,
        )
        token = _begin_curve_edit(self.curve)
        try:
            resolved = self._resolve_key_indices()
            for snap, target in ordered:
                idx = resolved.get(snap)
                if idx is None:
                    continue
                target_t = int(target["time_ticks"])
                target_v = float(target["value"])
                if abs(target_v - float(snap.current_value)) > 1e-6:
                    self._write_value(idx, target_v)
                    snap.current_value = target_v
                if target_t != int(snap.current_time):
                    self._write_time(idx, target_t)
                    snap.current_time = target_t
                if not snap.is_auto and not snap.is_constant:
                    self._write_derivatives(
                        idx,
                        target.get("ld", snap.orig_ld),
                        target.get("rd", snap.orig_rd),
                    )
        finally:
            _end_curve_edit(self.curve, token)
            self._restore_selection()
        return True

    def apply_dense_targets(self, targets_by_index):
        """Apply dense value-resample targets ``{orig_index: {time_ticks, value}}``."""
        if not self.keys or not targets_by_index:
            return False
        resolved = self._resolve_key_indices()
        changed = []
        for snap in self.keys:
            target = targets_by_index.get(snap.index)
            if target is None:
                continue
            val = float(target["value"])
            if abs(val - float(snap.current_value)) > 1e-6:
                changed.append((snap, val))
        if not changed:
            return False

        token = _begin_curve_edit(self.curve)
        try:
            for snap, val in changed:
                idx = resolved.get(snap)
                if idx is None:
                    continue
                self._write_value(idx, val)
                snap.current_value = val
        finally:
            _end_curve_edit(self.curve, token)
        return True

    def restore(self):
        """Restore exact original times, values, tangents, and selection."""
        if not self.keys:
            return False
        any_changed = any(
            int(s.current_time) != int(s.orig_time)
            or abs(float(s.current_value) - float(s.orig_value)) > 1e-6
            for s in self.keys
        )
        if not any_changed:
            return False

        moving_right = (
            sum(int(s.orig_time) - int(s.current_time) for s in self.keys) > 0
        )
        ordered = sorted(
            self.keys,
            key=lambda s: s.current_time,
            reverse=moving_right,
        )
        token = _begin_curve_edit(self.curve)
        try:
            resolved = self._resolve_key_indices()
            for snap in ordered:
                idx = resolved.get(snap)
                if idx is None:
                    continue
                if abs(float(snap.orig_value) - float(snap.current_value)) > 1e-6:
                    self._write_value(idx, snap.orig_value)
                    snap.current_value = snap.orig_value
                if int(snap.orig_time) != int(snap.current_time):
                    self._write_time(idx, snap.orig_time)
                    snap.current_time = snap.orig_time
                self._write_derivatives(
                    idx,
                    snap.orig_ld,
                    snap.orig_rd,
                    restore_mode=True,
                    orig_mode=snap.orig_tangent_mode,
                    orig_break=snap.orig_tangent_break,
                )
        finally:
            _end_curve_edit(self.curve, token)
            self._restore_selection()
        return True


class ModelMotionPathTrack(object):
    """Captured animation channels and 3D world trajectory for one model."""

    def __init__(
        self,
        model,
        name,
        color_rgb,
        is_primary,
        trs_channels,
        translation_channels,
        all_keyed_channels,
        world_samples,
        sampling_tier,
        frame_ticks,
    ):
        self.model = model
        self.name = str(name or "Model")
        self.color_rgb = tuple(int(c) for c in color_rgb[:3])
        self.is_primary = bool(is_primary)
        self.trs_channels = tuple(trs_channels)
        self.translation_channels = tuple(translation_channels)
        self.all_keyed_channels = tuple(all_keyed_channels)
        self.world_samples = tuple(world_samples)
        self.sampling_tier = str(sampling_tier)
        self.frame_ticks = max(1, int(frame_ticks))

    def channels_for_scope(self, scope="trs"):
        scope = str(scope or "trs").lower()
        if scope == "translation":
            return self.translation_channels or self.trs_channels
        if scope == "all_keyed":
            return self.all_keyed_channels or self.trs_channels
        return self.trs_channels or self.all_keyed_channels

    def key_frames_for_scope(self, scope="trs"):
        """Return sorted unique keyframe times in frames across active channels."""
        ft = float(self.frame_ticks)
        seen_ticks = set()
        frames = []
        for ch in self.channels_for_scope(scope):
            for snap in ch.keys:
                if snap.orig_time not in seen_ticks:
                    seen_ticks.add(snap.orig_time)
                    frames.append(round(float(snap.orig_time) / ft, 3))
        frames.sort()
        return tuple(frames)

    def key_ticks_for_scope(self, scope="trs"):
        seen = set()
        for ch in self.channels_for_scope(scope):
            for snap in ch.keys:
                seen.add(snap.orig_time)
        return tuple(sorted(seen))

    def detected_density(self, anchor_ticks, reach_frames, scope="trs"):
        ticks = self.key_ticks_for_scope(scope)
        return classify_curve_density(
            ticks,
            anchor_ticks,
            reach_frames,
            self.frame_ticks,
        )

    def restore_all(self):
        changed = False
        seen = set()
        for ch in self.all_keyed_channels:
            if id(ch.curve) in seen:
                continue
            seen.add(id(ch.curve))
            if ch.restore():
                changed = True
        return changed


def _find_property(model, names):
    prop_list = getattr(model, "PropertyList", None)
    if prop_list is None:
        return None
    for name in names:
        try:
            prop = prop_list.Find(name)
        except Exception:
            prop = None
        if prop is not None:
            return prop
    return None


def _collect_property_channels(context, model, prop, channel_kind, layer, is_override):
    if prop is None:
        return ()
    try:
        is_anim = getattr(prop, "IsAnimated", None)
        if callable(is_anim) and not bool(is_anim()):
            return ()
    except Exception:
        pass
    if is_override and not _property_has_safe_override_keys(context, prop, layer):
        return ()
    try:
        root = prop.GetAnimationNode()
    except Exception:
        root = None
    if root is None:
        return ()

    results = []
    try:
        children = tuple(root.Nodes)
    except Exception:
        children = ()

    if children:
        axis_names = ("x", "y", "z")
        for idx, subnode in enumerate(children):
            curve = _curve_for_node(subnode, layer)
            if curve is None:
                continue
            try:
                if len(curve.Keys) < 1:
                    continue
            except Exception:
                continue
            axis_label = (
                axis_names[idx]
                if idx < len(axis_names)
                else str(getattr(subnode, "Name", idx))
            )
            results.append(
                CapturedChannel(
                    model, prop, subnode, curve, channel_kind, axis_label
                )
            )
    else:
        curve = _curve_for_node(root, layer)
        if curve is not None:
            try:
                if len(curve.Keys) >= 1:
                    results.append(
                        CapturedChannel(
                            model, prop, root, curve, channel_kind, "value"
                        )
                    )
            except Exception:
                pass
    return tuple(results)


def _discover_model_channels(context, model, include_all_keyed=False):
    layer = getattr(context, "animation_layer", None)
    is_override = _is_active_override_layer(context)

    translation_channels = []
    trs_channels = []
    all_keyed_channels = []
    seen_curve_ids = set()

    for kind, names in TRS_PROPERTY_GROUPS:
        prop = _find_property(model, names)
        captured = _collect_property_channels(
            context, model, prop, kind, layer, is_override
        )
        for ch in captured:
            cid = id(ch.curve)
            if cid not in seen_curve_ids:
                seen_curve_ids.add(cid)
                all_keyed_channels.append(ch)
            trs_channels.append(ch)
            if kind == "translation":
                translation_channels.append(ch)

    if not include_all_keyed:
        return (
            tuple(trs_channels),
            tuple(translation_channels),
            tuple(all_keyed_channels),
        )

    prop_list = getattr(model, "PropertyList", ()) or ()
    for prop in prop_list:
        try:
            is_animatable = getattr(prop, "IsAnimatable", None)
            if callable(is_animatable) and not bool(is_animatable()):
                continue
            is_animated = getattr(prop, "IsAnimated", None)
            if callable(is_animated) and not bool(is_animated()):
                continue
        except Exception:
            continue
        pname = str(getattr(prop, "Name", "") or "")
        if pname in (
            "Translation (Lcl)",
            "Lcl Translation",
            "Rotation (Lcl)",
            "Lcl Rotation",
            "Scaling (Lcl)",
            "Lcl Scaling",
        ):
            continue
        captured = _collect_property_channels(
            context, model, prop, "other", layer, is_override
        )
        for ch in captured:
            cid = id(ch.curve)
            if cid not in seen_curve_ids:
                seen_curve_ids.add(cid)
                all_keyed_channels.append(ch)

    return (
        tuple(trs_channels),
        tuple(translation_channels),
        tuple(all_keyed_channels),
    )


def _current_frame_int(context, frame_ticks):
    try:
        t_ticks = int(context.system.LocalTime.Get())
        return int(round(float(t_ticks) / float(max(1, int(frame_ticks)))))
    except Exception:
        return 0


def _take_frame_bounds(context, frame_ticks):
    ft = float(max(1, int(frame_ticks)))
    take = getattr(context, "take", None)
    if take is not None:
        try:
            span = take.LocalTimeSpan
            lo = int(round(float(span.GetStart().Get()) / ft))
            hi = int(round(float(span.GetStop().Get()) / ft))
            if hi > lo:
                return lo, hi
        except Exception:
            pass
    transport = _transport_range_ticks(context)
    if transport is not None:
        lo = int(round(float(transport[0]) / ft))
        hi = int(round(float(transport[1]) / ft))
        if hi > lo:
            return lo, hi
    return 0, 120


def resolve_sample_frame_range(
    context,
    frame_ticks,
    window_mode="window",
    window_half_frames=40,
):
    """Return inclusive ``(start_frame, end_frame)`` clamped to sensible bounds."""
    take_lo, take_hi = _take_frame_bounds(context, frame_ticks)
    cur = _current_frame_int(context, frame_ticks)
    if str(window_mode or "window").lower() == "take":
        span = take_hi - take_lo + 1
        if span <= MAX_SWEEP_FRAMES:
            return take_lo, take_hi
        half = MAX_SWEEP_FRAMES // 2
        lo = max(take_lo, cur - half)
        hi = min(take_hi, lo + MAX_SWEEP_FRAMES - 1)
        return lo, hi

    half = max(MIN_WINDOW_SPAN_FRAMES, int(window_half_frames))
    lo = max(take_lo, cur - half)
    hi = min(take_hi, cur + half)
    if hi - lo < 2:
        lo, hi = take_lo, min(take_hi, take_lo + MAX_SWEEP_FRAMES - 1)
    return lo, hi


def _has_active_layer_stack(context, model=None):
    """Return True if another unmuted layer contributes to ``model`` translation."""
    try:
        take = getattr(context, "take", None)
        if take is None:
            return False
        layer_count = int(take.GetLayerCount())
        if layer_count <= 1:
            return False
    except Exception:
        return False

    if model is None:
        return True

    try:
        orig_layer_idx = int(take.GetCurrentLayer())
    except Exception:
        orig_layer_idx = 0

    try:
        from pyfbsdk import FBLayerMode

        additive_mode = getattr(FBLayerMode, "kFBLayerModeAdditive", None)
    except Exception:
        additive_mode = None

    trans_prop = _find_property(model, ("Translation (Lcl)", "Lcl Translation"))
    if trans_prop is None:
        return False

    switched = False
    try:
        for idx in range(layer_count):
            if idx == orig_layer_idx:
                continue
            try:
                layer = take.GetLayer(idx)
            except Exception:
                return True
            if layer is None or bool(getattr(layer, "Mute", False)):
                continue
            if idx > 0:
                mode = getattr(layer, "LayerMode", None)
                if additive_mode is None or mode != additive_mode:
                    # Unmuted Override / OverridePassthrough layer: conservatively use Tier 2
                    return True
            try:
                take.SetCurrentLayer(idx)
                switched = True
            except Exception:
                return True
            try:
                root = trans_prop.GetAnimationNode()
                subnodes = tuple(root.Nodes) if root is not None else ()
            except Exception:
                return True
            for subnode in subnodes:
                try:
                    if int(subnode.KeyCount) > 0:
                        return True
                except Exception:
                    return True
    finally:
        if switched:
            try:
                take.SetCurrentLayer(orig_layer_idx)
            except Exception:
                pass
    return False


def _model_has_active_constraint(scene, model):
    if scene is None or model is None:
        return False
    constraints = getattr(scene, "Constraints", None) or ()
    for con in constraints:
        try:
            if not bool(getattr(con, "Active", False)):
                continue
            ref_count = int(con.ReferenceGetCount(0))
            for idx in range(ref_count):
                if con.ReferenceGet(0, idx) == model:
                    return True
        except Exception:
            continue
    return False


def _can_use_tier1_fcurve_direct(context, model, translation_channels):
    """Return True when world trajectory can be computed from Lcl Translation FCurves."""
    if getattr(model, "get_world_mat3_and_pos", None) is not None:
        return False
    if len(translation_channels) < 3:
        return False
    if _has_active_layer_stack(context, model):
        return False
    scene = getattr(context, "scene", None)
    if _model_has_active_constraint(scene, model):
        return False
    for ancestor in _ancestor_chain(model, scene):
        if _model_has_animated_trs(ancestor):
            return False
    # Check non-zero pivots which alter local translation -> world transform
    for attr in (
        "PreRotation",
        "PostRotation",
        "RotationOffset",
        "RotationPivot",
        "ScalingOffset",
        "ScalingPivot",
    ):
        val = getattr(model, attr, None)
        if val is not None:
            try:
                if any(abs(float(val[i])) > 1e-4 for i in range(3)):
                    return False
            except Exception:
                pass
    return True


def _sample_tier1_world_positions(
    model,
    translation_channels,
    start_frame,
    end_frame,
    frame_ticks,
):
    by_axis = {ch.axis_name: ch for ch in translation_channels}
    cx, cy, cz = by_axis.get("x"), by_axis.get("y"), by_axis.get("z")
    if cx is None or cy is None or cz is None:
        return None

    parent = _model_parent(model)
    if parent is not None:
        p_mat, p_pos = _read_world_mat3_and_pos(parent)
        if p_mat is None or p_pos is None:
            return None
    else:
        p_mat = (
            (1.0, 0.0, 0.0),
            (0.0, 1.0, 0.0),
            (0.0, 0.0, 1.0),
        )
        p_pos = (0.0, 0.0, 0.0)

    samples = []
    for frame in range(int(start_frame), int(end_frame) + 1):
        ticks = int(frame) * int(frame_ticks)
        lx = cx.evaluate_original(ticks)
        ly = cy.evaluate_original(ticks)
        lz = cz.evaluate_original(ticks)
        if lx is None or ly is None or lz is None:
            return None
        wx = p_mat[0][0] * lx + p_mat[0][1] * ly + p_mat[0][2] * lz + p_pos[0]
        wy = p_mat[1][0] * lx + p_mat[1][1] * ly + p_mat[1][2] * lz + p_pos[1]
        wz = p_mat[2][0] * lx + p_mat[2][1] * ly + p_mat[2][2] * lz + p_pos[2]
        samples.append((int(frame), (float(wx), float(wy), float(wz))))
    return tuple(samples)


def _sample_tier2_world_sweep(context, models, start_frame, end_frame, frame_ticks):
    """Sample world-space positions across frames for all models in one sweep."""
    by_model = {id(m): [] for m in models}
    system = getattr(context, "system", None)
    player = getattr(context, "player_control", None)
    scene = getattr(context, "scene", None)

    orig_ticks = None
    if system is not None:
        try:
            orig_ticks = int(system.LocalTime.Get())
        except Exception:
            orig_ticks = None

    try:
        for frame in range(int(start_frame), int(end_frame) + 1):
            ticks = int(frame) * int(frame_ticks)
            if player is not None:
                try:
                    player.Goto(_make_fb_time(ticks))
                except Exception:
                    pass
            if scene is not None:
                try:
                    scene.Evaluate()
                except Exception:
                    pass
            for model in models:
                _mat, pos = _read_world_mat3_and_pos(model)
                if pos is None:
                    pos = (0.0, 0.0, 0.0)
                by_model[id(model)].append(
                    (int(frame), (float(pos[0]), float(pos[1]), float(pos[2])))
                )
    finally:
        if orig_ticks is not None and player is not None:
            try:
                player.Goto(_make_fb_time(orig_ticks))
            except Exception:
                pass
        if scene is not None:
            try:
                scene.Evaluate()
            except Exception:
                pass

    return {mid: tuple(samples) for mid, samples in by_model.items()}


def capture_motion_path_tracks(
    context,
    window_mode="window",
    window_half_frames=40,
    include_all_keyed=False,
):
    """Discover selected models, capture FCurves, and sample 3D Motion Paths."""
    models = list(_discover_target_models(context))[:MAX_TRACK_MODELS]
    if not models:
        return ()

    frame_ticks = frame_ticks_for_context(context)
    start_frame, end_frame = resolve_sample_frame_range(
        context,
        frame_ticks,
        window_mode=window_mode,
        window_half_frames=window_half_frames,
    )

    per_model_channels = {}
    tier1_samples = {}
    sweep_models = []

    for model in models:
        trs, trans, all_keyed = _discover_model_channels(
            context,
            model,
            include_all_keyed=include_all_keyed,
        )
        if not all_keyed:
            continue
        per_model_channels[id(model)] = (model, trs, trans, all_keyed)
        if _can_use_tier1_fcurve_direct(context, model, trans):
            s1 = _sample_tier1_world_positions(
                model, trans, start_frame, end_frame, frame_ticks
            )
            if s1 is not None:
                tier1_samples[id(model)] = s1
                continue
        sweep_models.append(model)

    if not per_model_channels:
        return ()

    tier2_samples = {}
    if sweep_models:
        tier2_samples = _sample_tier2_world_sweep(
            context, sweep_models, start_frame, end_frame, frame_ticks
        )

    tracks = []
    color_idx = 0
    for model in models:
        entry = per_model_channels.get(id(model))
        if entry is None:
            continue
        _m, trs, trans, all_keyed = entry
        if id(model) in tier1_samples:
            samples = tier1_samples[id(model)]
            tier = "fcurve_direct"
        else:
            samples = tier2_samples.get(id(model), ())
            tier = "world_sweep"
        color = TRACK_COLORS[color_idx % len(TRACK_COLORS)]
        is_primary = color_idx == 0
        color_idx += 1
        name = str(getattr(model, "Name", "") or "Model")
        tracks.append(
            ModelMotionPathTrack(
                model=model,
                name=name,
                color_rgb=color,
                is_primary=is_primary,
                trs_channels=trs,
                translation_channels=trans,
                all_keyed_channels=all_keyed,
                world_samples=samples,
                sampling_tier=tier,
                frame_ticks=frame_ticks,
            )
        )
    return tuple(tracks)
