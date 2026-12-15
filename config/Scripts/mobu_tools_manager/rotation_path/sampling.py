"""Layer-safe MotionBuilder scene sampling for 3D Rotation Motion Paths."""

from __future__ import absolute_import

import bisect
import math

from ..fcurves.contact_lock import (
    _ancestor_chain,
    _capture_vector_property,
    _discover_target_models,
    _has_non_zero_pivots,
    _is_active_override_layer,
    _mat3_mul_vec,
    _model_parent,
    _read_world_mat3_and_pos,
    _transport_range_ticks,
    _vec3_from_prop,
)
from ..fcurves.feather import frame_ticks_for_context
from ..fcurves.loop import fcurve_loop_mode
from ..motion_path.trajectory import (
    _catmull_rom_vec3,
    _chain_has_real_keys_on_layers,
    _is_hik_control_rig_effector,
    _mat3_max_diff,
    _model_or_ancestor_has_active_constraint,
    _resolve_fast_layer_plan,
    _scene_has_active_hik_or_story,
    _select_sweep_anchor_times,
    _story_has_active_tracks,
    current_local_time_ticks,
)
from .math_ops import (
    DEFAULT_BONE_LENGTH,
    IDENTITY_MAT3,
    MIN_BONE_LENGTH,
    TRACK_PALETTE,
    detect_bone_aim_and_up,
    euler_to_mat3,
    geodesic_angle_deg,
    mat3_mul,
    mat3_mul_vec,
    mat3_to_euler,
    mat3_transpose,
    normalize_rotation_order,
    orthonormalize_mat3,
    slerp_mat3,
    vec_len,
    vec_sub,
)


MAX_ROTATION_TARGETS = 6
MAX_ROTATION_SAMPLES = 360
MAX_ROTATION_SWEEP_SAMPLES = 24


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
            capture_tangents=False,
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


def _model_post_rotation_inv_mat3(model):
    """Return PostRotation^-1 3x3 matrix if RotationActive is enabled, else identity."""
    try:
        active_prop = model.PropertyList.Find("RotationActive")
        if active_prop is not None and not bool(getattr(active_prop, "Data", True)):
            return IDENTITY_MAT3
    except Exception:
        pass
    try:
        post_prop = model.PropertyList.Find("PostRotation")
        if post_prop is None:
            return IDENTITY_MAT3
        data = getattr(post_prop, "Data", None)
        if data is None:
            return IDENTITY_MAT3
        vec = (float(data[0]), float(data[1]), float(data[2]))
        if abs(vec[0]) <= 1e-6 and abs(vec[1]) <= 1e-6 and abs(vec[2]) <= 1e-6:
            return IDENTITY_MAT3
        return mat3_transpose(euler_to_mat3(vec, order="XYZ"))
    except Exception:
        return IDENTITY_MAT3


def _layer_uses_euler_rot_accum(take, layer_idx):
    try:
        from pyfbsdk import FBLayerRotationMode

        euler_mode = getattr(FBLayerRotationMode, "kFBLayerRotationModeEulerRotation", None)
        if euler_mode is None:
            return False
        lyr = take.GetLayer(layer_idx)
        return getattr(lyr, "LayerRotationMode", None) == euler_mode
    except Exception:
        return False


def _try_sample_model_fast(
    context,
    model,
    parent,
    sample_times,
    rot_order,
    pre_rot_mat3,
    rot_curves,
):
    """Fast O(N) FCurve evaluation for rotation tracks with 2-frame live verification.

    Supports PreRotation, PostRotation, and multi-layer Additive Quaternion/Euler
    rotation composition. Returns ``(positions, rotations, parent_rots, local_eulers)``
    on verified exact match (<= 0.05 cm & <= 0.15 deg), or ``None`` to fall back.
    """
    scene = getattr(context, "scene", None)
    system = getattr(context, "system", None)
    player = getattr(context, "player_control", None)
    if model is None or scene is None or system is None:
        return None
    if _has_non_zero_pivots(model):
        return None
    chain = _ancestor_chain(model, scene)
    if _model_or_ancestor_has_active_constraint(scene, model, chain):
        return None

    take, _layer_idx, _layer_obj = _resolve_take_and_layer(context)
    rot_proxy = type("_RotProxy", (), {"translation_curves": rot_curves})()
    (
        ok_layers,
        _active_idx,
        layers_to_eval,
        use_captured_active,
        needs_probe,
    ) = _resolve_fast_layer_plan(take, rot_proxy)
    if not ok_layers or use_captured_active:
        return None

    story_active = _story_has_active_tracks(scene)
    hik_active = _scene_has_active_hik_or_story(scene)
    if story_active or (hik_active and not _is_hik_control_rig_effector(model)):
        needs_probe = True

    if layers_to_eval and _chain_has_real_keys_on_layers(take, chain, layers_to_eval):
        return None

    if parent is not None and _is_valid_sdk_object(parent):
        parent_mat3, parent_pos = _read_world_mat3_and_pos(parent)
        if parent_mat3 is None or parent_pos is None:
            return None
        parent_rot = orthonormalize_mat3(parent_mat3)
    else:
        parent_mat3 = IDENTITY_MAT3
        parent_pos = (0.0, 0.0, 0.0)
        parent_rot = IDENTITY_MAT3

    m_mat_now, m_pos_now = _read_world_mat3_and_pos(model)
    if m_mat_now is None or m_pos_now is None:
        return None
    m_rot_now = orthonormalize_mat3(m_mat_now)

    now_ticks = current_local_time_ticks(context)
    if now_ticks is None:
        return None

    eval_times = list(sample_times)
    now_in_samples = False
    now_i = 0
    for i, t in enumerate(eval_times):
        if int(t) == int(now_ticks):
            now_in_samples = True
            now_i = i
            break
    if not now_in_samples:
        now_i = len(eval_times)
        eval_times.append(int(now_ticks))

    fb_times = [_make_fb_time(t) for t in eval_times]
    n_pts = len(eval_times)

    t_static = _vec3_from_prop(model, "Translation")
    r_static = _read_local_euler(model) or (0.0, 0.0, 0.0)
    total_t = [[0.0, 0.0, 0.0] for _ in range(n_pts)]
    has_t_key = [False, False, False]
    rot_layer_evals = []  # [(layer_idx, weight, is_euler_accum, [[rx,ry,rz], ...])]
    any_r_key = False

    saved_layer = int(take.GetCurrentLayer())
    try:
        for li, weight in layers_to_eval:
            if weight == 0.0:
                continue
            take.SetCurrentLayer(li)
            # Translation additive sum
            t_prop = getattr(model, "Translation", None)
            t_anode = t_prop.GetAnimationNode() if t_prop is not None else None
            if t_anode is not None and len(t_anode.Nodes) >= 3:
                for ax in range(3):
                    curve = getattr(t_anode.Nodes[ax], "FCurve", None)
                    if curve is None or len(curve.Keys) == 0:
                        continue
                    has_t_key[ax] = True
                    for i, fbt in enumerate(fb_times):
                        total_t[i][ax] += weight * float(curve.Evaluate(fbt))

            # Rotation per-layer capture (composed via matrix/quaternion or Euler)
            r_prop = getattr(model, "Rotation", None)
            r_anode = r_prop.GetAnimationNode() if r_prop is not None else None
            if r_anode is not None and len(r_anode.Nodes) >= 3:
                layer_r = [[0.0, 0.0, 0.0] for _ in range(n_pts)]
                layer_has_r = False
                for ax in range(3):
                    curve = getattr(r_anode.Nodes[ax], "FCurve", None)
                    if curve is None or len(curve.Keys) == 0:
                        continue
                    layer_has_r = True
                    any_r_key = True
                    for i, fbt in enumerate(fb_times):
                        layer_r[i][ax] = float(curve.Evaluate(fbt))
                if layer_has_r:
                    rot_layer_evals.append(
                        (
                            li,
                            weight,
                            _layer_uses_euler_rot_accum(take, li) if li > 0 else False,
                            layer_r,
                        )
                    )
    except Exception:
        return None
    finally:
        try:
            take.SetCurrentLayer(saved_layer)
        except Exception:
            pass

    for ax in range(3):
        if not has_t_key[ax]:
            v = float(t_static[ax])
            for i in range(n_pts):
                total_t[i][ax] = v

    parent_pre = mat3_mul(parent_rot, pre_rot_mat3)
    post_rot_inv = _model_post_rotation_inv_mat3(model)
    has_post = post_rot_inv is not IDENTITY_MAT3

    def _compose_anim_rot(idx):
        if not any_r_key or not rot_layer_evals:
            lr = (float(r_static[0]), float(r_static[1]), float(r_static[2]))
            return euler_to_mat3(lr, order=rot_order), lr
        if len(rot_layer_evals) == 1:
            _li, w, _eu, l_vals = rot_layer_evals[0]
            raw_r = l_vals[idx]
            lr = (raw_r[0] * w, raw_r[1] * w, raw_r[2] * w) if abs(w - 1.0) > 1e-4 else (raw_r[0], raw_r[1], raw_r[2])
            return euler_to_mat3(lr, order=rot_order), lr

        # Multi-layer: compose Base * Add1 * Add2 ... (Euler sum if requested)
        r_mat = IDENTITY_MAT3
        euler_acc = None
        for pos_idx, (_li, w, is_euler_acc, l_vals) in enumerate(rot_layer_evals):
            rv = l_vals[idx]
            if pos_idx == 0:
                if abs(w - 1.0) > 1e-4:
                    r_mat = slerp_mat3(IDENTITY_MAT3, euler_to_mat3(rv, order=rot_order), w)
                    euler_acc = [rv[0] * w, rv[1] * w, rv[2] * w]
                else:
                    r_mat = euler_to_mat3(rv, order=rot_order)
                    euler_acc = [rv[0], rv[1], rv[2]]
            elif is_euler_acc and euler_acc is not None:
                euler_acc[0] += rv[0] * w
                euler_acc[1] += rv[1] * w
                euler_acc[2] += rv[2] * w
                r_mat = euler_to_mat3(euler_acc, order=rot_order)
            else:
                if abs(rv[0]) <= 1e-7 and abs(rv[1]) <= 1e-7 and abs(rv[2]) <= 1e-7:
                    continue
                add_m = euler_to_mat3(rv, order=rot_order)
                if abs(w - 1.0) > 1e-4:
                    add_m = slerp_mat3(IDENTITY_MAT3, add_m, w)
                r_mat = mat3_mul(r_mat, add_m)
                euler_acc = None
        lr = tuple(euler_acc) if euler_acc is not None else mat3_to_euler(r_mat, order=rot_order)
        return r_mat, lr

    def _pred_at(idx):
        lt = total_t[idx]
        w_vec = _mat3_mul_vec(parent_mat3, lt)
        w_pos = (
            parent_pos[0] + w_vec[0],
            parent_pos[1] + w_vec[1],
            parent_pos[2] + w_vec[2],
        )
        r_anim, lr = _compose_anim_rot(idx)
        w_rot = mat3_mul(parent_pre, r_anim)
        if has_post:
            w_rot = mat3_mul(w_rot, post_rot_inv)
        w_rot = orthonormalize_mat3(w_rot)
        return w_pos, w_rot, lr

    w_pos_pred_now, w_rot_pred_now, _lr_now = _pred_at(now_i)
    if (
        max(abs(w_pos_pred_now[k] - float(m_pos_now[k])) for k in range(3)) > 0.05
        or geodesic_angle_deg(w_rot_pred_now, m_rot_now) > 0.15
    ):
        return None

    if needs_probe and len(sample_times) >= 2:
        if player is None:
            return None
        n_s = len(sample_times)
        probe_i = max(
            (0, n_s - 1, n_s // 2),
            key=lambda idx: abs(int(sample_times[idx]) - int(now_ticks)),
        )
        if int(sample_times[probe_i]) != int(now_ticks):
            saved_time = _make_fb_time(int(now_ticks))
            probe_ok = False
            try:
                player.Goto(fb_times[probe_i])
                scene.Evaluate()
                pm_mat, pm_pos = _read_world_mat3_and_pos(model)
                if pm_mat is not None and pm_pos is not None:
                    parent_ok = True
                    if parent is not None and _is_valid_sdk_object(parent):
                        pp_mat, pp_pos = _read_world_mat3_and_pos(parent)
                        if (
                            pp_mat is None
                            or pp_pos is None
                            or max(abs(float(pp_pos[k]) - parent_pos[k]) for k in range(3)) > 0.05
                            or _mat3_max_diff(pp_mat, parent_mat3) > 1e-3
                        ):
                            parent_ok = False
                    if parent_ok:
                        pred_p, pred_r, _ = _pred_at(probe_i)
                        if (
                            max(abs(pred_p[k] - float(pm_pos[k])) for k in range(3)) <= 0.05
                            and geodesic_angle_deg(pred_r, orthonormalize_mat3(pm_mat)) <= 0.15
                        ):
                            probe_ok = True
            except Exception:
                probe_ok = False
            finally:
                try:
                    player.Goto(saved_time)
                    scene.Evaluate()
                except Exception:
                    pass
            if not probe_ok:
                return None

    positions = []
    rotations = []
    parent_rots = []
    local_eulers = []
    for i in range(len(sample_times)):
        w_pos, w_rot, lr = _pred_at(i)
        positions.append(w_pos)
        rotations.append(w_rot)
        parent_rots.append(parent_rot)
        local_eulers.append(lr)
    return positions, rotations, parent_rots, local_eulers


def _interp_euler(e0, e1, u):
    if e0 is None or e1 is None:
        return e0 if e0 is not None else e1
    inv_u = 1.0 - u
    return (
        inv_u * e0[0] + u * e1[0],
        inv_u * e0[1] + u * e1[1],
        inv_u * e0[2] + u * e1[2],
    )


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
    rot_orders = {}
    pre_rots = {}
    for model in models:
        kt, r_curves = _collect_rotation_key_times_and_curves(
            context, model, layer_obj, is_override
        )
        key_times_by_model[model] = kt
        rot_curves_by_model[model] = r_curves
        child_offsets[model] = _detect_child_local_offset(model)
        parents[model] = _model_parent(model)
        rot_orders[model] = model_rotation_order(model)
        pre_rots[model] = model_pre_rotation_mat3(model)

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

    sweep_models = []
    if can_sweep:
        for model in models:
            fast = _try_sample_model_fast(
                context,
                model,
                parents.get(model),
                sample_times,
                rot_orders[model],
                pre_rots[model],
                rot_curves_by_model.get(model) or {},
            )
            if fast is not None:
                positions_by_model[model], rotations_by_model[model], parent_rots_by_model[model], local_eulers_by_model[model] = fast
            else:
                sweep_models.append(model)
    else:
        sweep_models = list(models)

    if sweep_models:
        now_ticks = current_local_time_ticks(context)
        anchor_times = (
            _select_sweep_anchor_times(
                sample_times,
                now_ticks=now_ticks,
                max_samples=MAX_ROTATION_SWEEP_SAMPLES,
            )
            if can_sweep
            else list(sample_times)
        )
        use_anchor_interp = can_sweep and len(anchor_times) < len(sample_times)
        anc_pos = {m: [] for m in sweep_models}
        anc_rot = {m: [] for m in sweep_models}
        anc_prot = {m: [] for m in sweep_models}
        anc_euler = {m: [] for m in sweep_models}

        try:
            if can_sweep:
                for t_ticks in anchor_times:
                    player.Goto(_make_fb_time(t_ticks))
                    scene.Evaluate()
                    for model in sweep_models:
                        m_mat, m_pos = _read_world_mat3_and_pos(model)
                        pos = (
                            (float(m_pos[0]), float(m_pos[1]), float(m_pos[2]))
                            if m_pos is not None
                            else (0.0, 0.0, 0.0)
                        )
                        rot = orthonormalize_mat3(m_mat)
                        euler = _read_local_euler(model)
                        parent = parents.get(model)
                        if parent is not None and _is_valid_sdk_object(parent):
                            p_mat, _p_pos = _read_world_mat3_and_pos(parent)
                            prot = orthonormalize_mat3(p_mat)
                        else:
                            prot = IDENTITY_MAT3

                        if use_anchor_interp:
                            anc_pos[model].append(pos)
                            anc_rot[model].append(rot)
                            anc_prot[model].append(prot)
                            anc_euler[model].append(euler)
                        else:
                            positions_by_model[model].append(pos)
                            rotations_by_model[model].append(rot)
                            parent_rots_by_model[model].append(prot)
                            local_eulers_by_model[model].append(euler)
            else:
                # Offline / mock fallback without player sweep: sample current pose
                for _t_ticks in sample_times:
                    for model in sweep_models:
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

        if use_anchor_interp:
            a_times = [int(t) for t in anchor_times]
            a_index = {t: i for i, t in enumerate(a_times)}
            for model in sweep_models:
                m_pos_list = anc_pos[model]
                m_rot_list = anc_rot[model]
                m_prot_list = anc_prot[model]
                m_euler_list = anc_euler[model]
                if not m_pos_list:
                    continue
                for t_ticks in sample_times:
                    t_int = int(t_ticks)
                    exact = a_index.get(t_int)
                    if exact is not None:
                        positions_by_model[model].append(m_pos_list[exact])
                        rotations_by_model[model].append(m_rot_list[exact])
                        parent_rots_by_model[model].append(m_prot_list[exact])
                        local_eulers_by_model[model].append(m_euler_list[exact])
                        continue
                    if t_int <= a_times[0]:
                        positions_by_model[model].append(m_pos_list[0])
                        rotations_by_model[model].append(m_rot_list[0])
                        parent_rots_by_model[model].append(m_prot_list[0])
                        local_eulers_by_model[model].append(m_euler_list[0])
                        continue
                    if t_int >= a_times[-1]:
                        positions_by_model[model].append(m_pos_list[-1])
                        rotations_by_model[model].append(m_rot_list[-1])
                        parent_rots_by_model[model].append(m_prot_list[-1])
                        local_eulers_by_model[model].append(m_euler_list[-1])
                        continue
                    seg = bisect.bisect_right(a_times, t_int) - 1
                    seg = max(0, min(len(a_times) - 2, seg))
                    t0 = a_times[seg]
                    t1 = a_times[seg + 1]
                    u = float(t_int - t0) / float(t1 - t0) if t1 > t0 else 0.0
                    positions_by_model[model].append(
                        _catmull_rom_vec3(a_times, m_pos_list, seg, t_int)
                    )
                    rotations_by_model[model].append(
                        slerp_mat3(m_rot_list[seg], m_rot_list[seg + 1], u)
                    )
                    parent_rots_by_model[model].append(
                        slerp_mat3(m_prot_list[seg], m_prot_list[seg + 1], u)
                    )
                    local_eulers_by_model[model].append(
                        _interp_euler(m_euler_list[seg], m_euler_list[seg + 1], u)
                    )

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
                rotation_order=rot_orders[model],
                pre_rot_mat3=pre_rots[model],
                local_eulers=local_eulers_by_model[model],
                is_looped=_curves_have_full_cycle_loop(
                    rot_curves_by_model.get(model),
                    sample_times,
                    frame_ticks,
                ),
            )
        )
    return tuple(tracks)
