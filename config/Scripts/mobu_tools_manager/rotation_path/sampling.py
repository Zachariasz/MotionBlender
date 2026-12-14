"""Layer-safe MotionBuilder scene sampling for 3D Rotation Motion Paths."""

from __future__ import absolute_import

import math

from ..fcurves.contact_lock import (
    _capture_vector_property,
    _discover_target_models,
    _is_active_override_layer,
    _model_parent,
    _read_world_mat3_and_pos,
    _transport_range_ticks,
)
from ..fcurves.feather import frame_ticks_for_context
from ..fcurves.loop import fcurve_loop_mode
from .math_ops import (
    DEFAULT_BONE_LENGTH,
    IDENTITY_MAT3,
    MIN_BONE_LENGTH,
    TRACK_PALETTE,
    detect_bone_aim_and_up,
    euler_to_mat3,
    mat3_mul_vec,
    mat3_transpose,
    normalize_rotation_order,
    orthonormalize_mat3,
    vec_len,
    vec_sub,
)


MAX_ROTATION_TARGETS = 6
MAX_ROTATION_SAMPLES = 360


def _is_valid_sdk_object(obj):
    if obj is None:
        return False
    validator = getattr(obj, "IsValid", None)
    if callable(validator):
        try:
            return bool(validator())
        except Exception:
            return False
    return True


def _model_label(model):
    for attr in ("Name", "LongName"):
        try:
            val = getattr(model, attr, None)
            if isinstance(val, str) and val.strip():
                return val.strip()
        except Exception:
            continue
    return "Bone"


def _model_long_name(model):
    for attr in ("LongName", "Name"):
        try:
            val = getattr(model, attr, None)
            if isinstance(val, str) and val.strip():
                return val.strip()
        except Exception:
            continue
    return str(id(model))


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


def _is_override_layer_safe(context):
    try:
        return bool(_is_active_override_layer(context))
    except Exception:
        return False


def _detect_child_local_offset(model):
    """Estimate bone aim direction & length from its first spatial child."""
    try:
        children = tuple(getattr(model, "Children", ()) or ())
    except Exception:
        children = ()
    if not children:
        return None

    m_mat3, m_pos = _read_world_mat3_and_pos(model)
    if m_mat3 is None or m_pos is None:
        return None
    r_inv = mat3_transpose(orthonormalize_mat3(m_mat3))

    best_offset = None
    best_dist = 0.0
    for child in children:
        if not _is_valid_sdk_object(child):
            continue
        _c_mat3, c_pos = _read_world_mat3_and_pos(child)
        if c_pos is None:
            continue
        delta_w = vec_sub(
            (float(c_pos[0]), float(c_pos[1]), float(c_pos[2])),
            (float(m_pos[0]), float(m_pos[1]), float(m_pos[2])),
        )
        dist = vec_len(delta_w)
        if dist >= MIN_BONE_LENGTH and (best_offset is None or dist > best_dist):
            # Prefer skeleton bone children if we encounter one first
            best_offset = mat3_mul_vec(r_inv, delta_w)
            best_dist = dist
            cls_name = type(child).__name__.lower()
            if "skeleton" in cls_name or "joint" in cls_name:
                return best_offset
    return best_offset


def _collect_rotation_key_times_and_curves(context, model, layer_obj, is_override):
    """Safely collect sorted Lcl Rotation key timestamps and captured curves."""
    rot_prop = getattr(model, "Rotation", None)
    if rot_prop is None:
        return (), {}
    try:
        curves = _capture_vector_property(
            context,
            rot_prop,
            "rotation",
            layer_obj,
            is_override,
        )
    except Exception:
        curves = {}
    times = set()
    for cap in (curves or {}).values():
        for t in getattr(cap, "times", ()) or ():
            times.add(int(t))
    return tuple(sorted(times)), (curves or {})


def _collect_rotation_key_times(context, model, layer_obj, is_override):
    """Safely collect sorted Lcl Rotation key timestamps without mutating override layers."""
    times, _curves = _collect_rotation_key_times_and_curves(
        context, model, layer_obj, is_override
    )
    return times


def _curves_have_full_cycle_loop(curves, sample_times, frame_ticks):
    if not curves or len(sample_times) < 3:
        return False
    tol = max(1, int(frame_ticks * 0.4))
    lo_t = int(sample_times[0])
    hi_t = int(sample_times[-1])
    for cap in curves.values():
        if len(getattr(cap, "times", ()) or ()) < 3:
            continue
        if (
            abs(int(cap.times[0]) - lo_t) <= tol
            and abs(int(cap.times[-1]) - hi_t) <= tol
            and fcurve_loop_mode(cap.curve) is not None
        ):
            return True
    return False


def _resolve_sample_range(context, key_times_by_model):
    """Determine ``(start_ticks, end_ticks)`` from transport or key bounds."""
    transport = _transport_range_ticks(context)
    if transport is not None and transport[1] > transport[0]:
        return int(transport[0]), int(transport[1])

    all_keys = []
    for kt in key_times_by_model.values():
        if kt:
            all_keys.append(kt[0])
            all_keys.append(kt[-1])
    if len(all_keys) >= 2:
        lo = min(all_keys)
        hi = max(all_keys)
        if hi > lo:
            return int(lo), int(hi)
    return None


def _build_sample_times(range_start, range_end, frame_ticks, extra_times=()):
    """Build evenly spaced integer-frame sample timestamps bounded by MAX_ROTATION_SAMPLES."""
    lo = int(range_start)
    hi = int(range_end)
    ft = max(1, int(frame_ticks or 1))
    if hi <= lo:
        return (lo,)
    span_frames = max(1, int(math.ceil(float(hi - lo) / float(ft))))
    stride = max(1, int(math.ceil(float(span_frames) / float(MAX_ROTATION_SAMPLES))))
    step = ft * stride

    first_frame = int(math.ceil(float(lo) / float(ft)))
    t = first_frame * ft
    if t < lo:
        t += ft
    times_set = {lo, hi}
    while t < hi:
        times_set.add(int(t))
        t += step
    for kt in extra_times or ():
        k_val = int(kt)
        if lo <= k_val <= hi:
            times_set.add(k_val)
    return tuple(sorted(times_set))


def model_rotation_order(model):
    """Return normalized 3-letter Euler rotation order for ``model``."""
    try:
        order = getattr(model, "RotationOrder", None)
        if order is not None:
            return normalize_rotation_order(order)
    except Exception:
        pass
    try:
        prop = model.PropertyList.Find("RotationOrder")
        if prop is not None:
            return normalize_rotation_order(getattr(prop, "Data", prop))
    except Exception:
        pass
    return "XYZ"


def model_pre_rotation_mat3(model):
    """Return PreRotation 3x3 matrix if RotationActive is enabled, else identity."""
    try:
        active_prop = model.PropertyList.Find("RotationActive")
        if active_prop is not None and not bool(getattr(active_prop, "Data", True)):
            return IDENTITY_MAT3
    except Exception:
        pass
    try:
        pre_prop = model.PropertyList.Find("PreRotation")
        if pre_prop is None:
            return IDENTITY_MAT3
        data = getattr(pre_prop, "Data", None)
        if data is None:
            return IDENTITY_MAT3
        vec = (float(data[0]), float(data[1]), float(data[2]))
        if abs(vec[0]) <= 1e-6 and abs(vec[1]) <= 1e-6 and abs(vec[2]) <= 1e-6:
            return IDENTITY_MAT3
        return euler_to_mat3(vec, order="XYZ")
    except Exception:
        return IDENTITY_MAT3


def model_curves_signature(context, models):
    """Return an ultra-lightweight O(1)-per-curve signature of Lcl Rotation/Translation."""
    if not models:
        return ()
    _take, layer_idx, _layer_obj = _resolve_take_and_layer(context)
    is_override = _is_override_layer_safe(context)
    sig = [int(layer_idx)]
    # On unverified Override layers, avoid touching .FCurve to prevent lazy zero-curve allocation.
    if is_override:
        return tuple(sig)
    for model in models:
        if not _is_valid_sdk_object(model):
            sig.append(None)
            continue
        m_sig = []
        for attr in ("Rotation", "Translation"):
            prop = getattr(model, attr, None)
            if prop is None:
                m_sig.append(None)
                continue
            try:
                anim_node = prop.GetAnimationNode()
                nodes = getattr(anim_node, "Nodes", None) if anim_node is not None else None
            except Exception:
                nodes = None
            if not nodes:
                m_sig.append(None)
                continue
            for node in tuple(nodes)[:3]:
                try:
                    curve = getattr(node, "FCurve", None)
                    keys = getattr(curve, "Keys", None) if curve is not None else None
                    n = len(keys) if keys is not None else 0
                    if n == 0:
                        m_sig.append(0)
                        continue
                    k0 = keys[0]
                    km = keys[n // 2]
                    kl = keys[n - 1]
                    m_sig.append(
                        (
                            n,
                            int(k0.Time.Get()),
                            round(float(k0.Value), 3),
                            round(float(km.Value), 3),
                            int(kl.Time.Get()),
                            round(float(kl.Value), 3),
                        )
                    )
                except Exception:
                    m_sig.append(None)
        sig.append(tuple(m_sig))
    return tuple(sig)


def _read_local_euler(model):
    """Read local Euler (rx, ry, rz) degrees safely without mutating Override layers."""
    mock_getter = getattr(model, "get_local_euler", None)
    if callable(mock_getter):
        try:
            val = mock_getter()
            if val is not None and len(val) >= 3:
                return (float(val[0]), float(val[1]), float(val[2]))
        except Exception:
            pass

    if not hasattr(model, "GetVector"):
        return None
    try:
        from pyfbsdk import FBModelTransformationType, FBVector3d

        vec = FBVector3d()
        model.GetVector(
            vec,
            FBModelTransformationType.kModelRotation,
            False,
        )
        return (float(vec[0]), float(vec[1]), float(vec[2]))
    except Exception:
        return None


def _make_fb_time(ticks):
    try:
        from pyfbsdk import FBTime

        return FBTime(int(ticks))
    except Exception:
        return int(ticks)


class RotationTrackCache(object):
    """Pure-Python cached 3D pose samples for one bone/model across a frame range."""

    __slots__ = (
        "model_key",
        "label",
        "color",
        "sample_times",
        "sample_frames",
        "key_times",
        "world_positions",
        "world_rotations",
        "parent_rotations",
        "local_eulers",
        "child_local_offset",
        "default_length",
        "frame_ticks",
        "rotation_order",
        "pre_rot_mat3",
        "is_looped",
        "loop_period",
    )

    def __init__(
        self,
        model_key,
        label,
        color,
        sample_times,
        sample_frames,
        key_times,
        world_positions,
        world_rotations,
        parent_rotations,
        child_local_offset=None,
        default_length=DEFAULT_BONE_LENGTH,
        frame_ticks=1,
        rotation_order="XYZ",
        pre_rot_mat3=IDENTITY_MAT3,
        local_eulers=(),
        is_looped=False,
    ):
        self.model_key = str(model_key)
        self.label = str(label)
        self.color = tuple(int(c) for c in color)
        self.sample_times = tuple(int(t) for t in sample_times)
        self.sample_frames = tuple(int(f) for f in sample_frames)
        self.key_times = tuple(int(t) for t in key_times)
        self.world_positions = list(world_positions)
        self.world_rotations = list(world_rotations)
        self.parent_rotations = tuple(parent_rotations)
        self.local_eulers = list(local_eulers) if local_eulers else []
        self.child_local_offset = (
            tuple(float(v) for v in child_local_offset)
            if child_local_offset is not None
            else None
        )
        self.default_length = float(default_length)
        self.frame_ticks = max(1, int(frame_ticks or 1))
        self.rotation_order = str(rotation_order or "XYZ")
        self.pre_rot_mat3 = pre_rot_mat3 or IDENTITY_MAT3
        self.is_looped = bool(is_looped)
        self.loop_period = (
            (int(self.sample_times[-1]) - int(self.sample_times[0]))
            if (
                self.is_looped
                and len(self.sample_times) >= 3
                and int(self.sample_times[-1]) > int(self.sample_times[0])
            )
            else None
        )

    def aim_and_up(self, aim_axis="auto", radius_scale=1.0):
        aim_u, up_u, base_len = detect_bone_aim_and_up(
            child_local_offset=self.child_local_offset,
            aim_axis=aim_axis,
            default_length=self.default_length,
        )
        return aim_u, up_u, base_len * float(radius_scale)


def _live_selected_models():
    """Query live MotionBuilder selection directly to avoid stale SelectionCache."""
    try:
        from pyfbsdk import FBGetSelectedModels, FBModelList

        mlist = FBModelList()
        FBGetSelectedModels(mlist)
        return [
            m
            for m in mlist
            if m is not None
            and getattr(m, "Translation", None) is not None
            and _is_valid_sdk_object(m)
        ]
    except Exception:
        return None


def discover_rotation_models(context, pinned_models=None, max_targets=MAX_ROTATION_TARGETS):
    """Return up to ``max_targets`` valid models (pinned if set, else selected)."""
    if pinned_models:
        valid = [m for m in pinned_models if _is_valid_sdk_object(m)]
        if valid:
            return tuple(valid[: int(max_targets)])
    live = _live_selected_models()
    if live is not None:
        return tuple(live[: int(max_targets)])
    models = _discover_target_models(context)
    valid = [m for m in models if _is_valid_sdk_object(m)]
    return tuple(valid[: int(max_targets)])


def sample_rotation_tracks(
    context,
    models=None,
    pinned_models=None,
    max_targets=MAX_ROTATION_TARGETS,
):
    """Sample world + parent 3x3 rotation matrices across the active transport range.

    Restores MotionBuilder's playhead and scene evaluation cleanly in ``finally``.
    """
    if models is None:
        models = discover_rotation_models(
            context,
            pinned_models=pinned_models,
            max_targets=max_targets,
        )
    else:
        models = tuple(
            m for m in models if _is_valid_sdk_object(m)
        )[: int(max_targets)]

    if not models:
        return ()

    _take, _layer_idx, layer_obj = _resolve_take_and_layer(context)
    is_override = _is_override_layer_safe(context)
    frame_ticks = max(1, int(frame_ticks_for_context(context) or 1))

    key_times_by_model = {}
    rot_curves_by_model = {}
    child_offsets = {}
    parents = {}
    for model in models:
        kt, r_curves = _collect_rotation_key_times_and_curves(
            context, model, layer_obj, is_override
        )
        key_times_by_model[model] = kt
        rot_curves_by_model[model] = r_curves
        child_offsets[model] = _detect_child_local_offset(model)
        parents[model] = _model_parent(model)

    time_range = _resolve_sample_range(context, key_times_by_model)
    if time_range is None:
        return ()

    all_extra = set()
    for kt in key_times_by_model.values():
        all_extra.update(kt)
    sample_times = _build_sample_times(
        time_range[0], time_range[1], frame_ticks, extra_times=all_extra
    )
    if not sample_times:
        return ()

    sample_frames = tuple(
        int(round(float(t) / float(frame_ticks))) for t in sample_times
    )

    positions_by_model = {m: [] for m in models}
    rotations_by_model = {m: [] for m in models}
    parent_rots_by_model = {m: [] for m in models}
    local_eulers_by_model = {m: [] for m in models}

    player = getattr(context, "player_control", None)
    scene = getattr(context, "scene", None)
    system = getattr(context, "system", None)

    saved_time = None
    if system is not None:
        try:
            saved_time = _make_fb_time(int(system.LocalTime.Get()))
        except Exception:
            saved_time = None

    can_sweep = (
        player is not None
        and callable(getattr(player, "Goto", None))
        and scene is not None
        and callable(getattr(scene, "Evaluate", None))
    )

    try:
        if can_sweep:
            for t_ticks in sample_times:
                player.Goto(_make_fb_time(t_ticks))
                scene.Evaluate()
                for model in models:
                    m_mat, m_pos = _read_world_mat3_and_pos(model)
                    pos = (
                        (float(m_pos[0]), float(m_pos[1]), float(m_pos[2]))
                        if m_pos is not None
                        else (0.0, 0.0, 0.0)
                    )
                    rot = orthonormalize_mat3(m_mat)
                    positions_by_model[model].append(pos)
                    rotations_by_model[model].append(rot)
                    local_eulers_by_model[model].append(_read_local_euler(model))

                    parent = parents.get(model)
                    if parent is not None and _is_valid_sdk_object(parent):
                        p_mat, _p_pos = _read_world_mat3_and_pos(parent)
                        parent_rots_by_model[model].append(
                            orthonormalize_mat3(p_mat)
                        )
                    else:
                        parent_rots_by_model[model].append(IDENTITY_MAT3)
        else:
            # Offline / mock fallback without player sweep: sample current pose
            for _t_ticks in sample_times:
                for model in models:
                    m_mat, m_pos = _read_world_mat3_and_pos(model)
                    pos = (
                        (float(m_pos[0]), float(m_pos[1]), float(m_pos[2]))
                        if m_pos is not None
                        else (0.0, 0.0, 0.0)
                    )
                    positions_by_model[model].append(pos)
                    rotations_by_model[model].append(orthonormalize_mat3(m_mat))
                    local_eulers_by_model[model].append(_read_local_euler(model))
                    parent = parents.get(model)
                    if parent is not None:
                        p_mat, _p_pos = _read_world_mat3_and_pos(parent)
                        parent_rots_by_model[model].append(
                            orthonormalize_mat3(p_mat)
                        )
                    else:
                        parent_rots_by_model[model].append(IDENTITY_MAT3)
    finally:
        if can_sweep and saved_time is not None:
            try:
                player.Goto(saved_time)
                scene.Evaluate()
            except Exception:
                pass

    tracks = []
    for idx, model in enumerate(models):
        tracks.append(
            RotationTrackCache(
                model_key=_model_long_name(model),
                label=_model_label(model),
                color=TRACK_PALETTE[idx % len(TRACK_PALETTE)],
                sample_times=sample_times,
                sample_frames=sample_frames,
                key_times=key_times_by_model[model],
                world_positions=positions_by_model[model],
                world_rotations=rotations_by_model[model],
                parent_rotations=parent_rots_by_model[model],
                child_local_offset=child_offsets[model],
                default_length=DEFAULT_BONE_LENGTH,
                frame_ticks=frame_ticks,
                rotation_order=model_rotation_order(model),
                pre_rot_mat3=model_pre_rotation_mat3(model),
                local_eulers=local_eulers_by_model[model],
                is_looped=_curves_have_full_cycle_loop(
                    rot_curves_by_model.get(model),
                    sample_times,
                    frame_ticks,
                ),
            )
        )
    return tuple(tracks)
