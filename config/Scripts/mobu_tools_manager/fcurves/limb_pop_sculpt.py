"""Interactive 4-limb HumanIK pop sculpting engine (arms & legs).

Allows the artist to park on any frame with a visible limb pop, select any
bone or effector of that limb (knee, elbow, ankle, wrist, FK/skeleton, or Aux),
and smoothly bend or straighten the limb around the playhead using a bipolar
angular parameterization with an adjustable core frame range and C1 cosine
falloff wings.

Supports all four HumanIK limbs (``left_leg``, ``right_leg``, ``left_arm``,
``right_arm``), Distal / Proximal / Both controller distribution, lazy frame
caching for instant startup on long takes, and lossless FCurve mutation across
``BaseAnimation`` and ``Additive`` layers (with strict ``Override`` guards).
"""

from __future__ import absolute_import

import math

from .contact_lock import (
    AXIS_ORDER,
    IDENTITY_MAT3,
    CapturedAxisCurve,
    _curve_for_node,
    _discover_target_models,
    _is_active_override_layer,
    _mat3_inverse,
    _mat3_mul_vec,
    _median,
    _model_parent,
    _property_has_safe_override_keys,
    _read_world_mat3_and_pos,
    _transport_range_ticks,
    _vec3_from_prop,
)
from .feather import frame_ticks_for_context
from .flatten import (
    _begin_curve_edit,
    _end_curve_edit,
)
from .knee_pop import (
    _add_curve_key,
    _delete_curve_key_index,
    _enum_member,
    _estimate_fps,
    _evaluate_curve_at_ticks,
    _find_curve_key_index_at_time,
    _get_effector_model,
    _get_leg_bone_model,
    _make_fbtime,
    _restore_captured_curve,
    _same_component,
    _set_auto_cubic_key,
    _smoothstep,
    _vec_add,
    _vec_dot,
    _vec_len,
    _vec_scale,
    _vec_sub,
)
from .tangents import EPSILON, clamp


LIMB_KINDS = ("left_leg", "right_leg", "left_arm", "right_arm")
TARGET_MODES = ("both", "distal", "proximal")
SPARSE_MODES = ("smart", "per_frame")

DEFAULT_CORE_FRAMES = 2
MIN_CORE_FRAMES = 0
MAX_CORE_FRAMES = 120

DEFAULT_FALLOFF_FRAMES = 4
MIN_FALLOFF_FRAMES = 0
MAX_FALLOFF_FRAMES = 120

DEFAULT_MAX_ANGLE_DEG = 45.0
MIN_BEND_PARAM_DEG = -10.0
MAX_BEND_PARAM_DEG = 155.0
OVERSTRETCH_STEP_FRAC = 0.005

INITIAL_SAMPLE_MARGIN = 8
MIN_INITIAL_HALF_WINDOW = 24
MAX_EXPAND_LIMIT = 4000
DENSE_WINDOW_THRESHOLD = 0.80

EFFECTOR_SET_LIMIT = 16

LIMB_TOPOLOGY = {
    "left_leg": {
        "label": "LEFT LEG",
        "distal_label": "FOOT",
        "proximal_label": "HIPS",
        "is_leg": True,
        "effector_names": (
            "kFBLeftAnkleEffectorId",
            "kFBLeftKneeEffectorId",
            "kFBLeftFootEffectorId",
            "kFBLeftToeBaseEffectorId",
        ),
        "node_names": (
            "kFBLeftHipNodeId",
            "kFBLeftHipRollNodeId",
            "kFBLeftKneeNodeId",
            "kFBLeftKneeRollNodeId",
            "kFBLeftAnkleNodeId",
            "kFBLeftFootNodeId",
            "kFBLeftToeBaseNodeId",
        ),
        "chain_nodes": (
            "kFBLeftHipNodeId",
            "kFBLeftKneeNodeId",
            "kFBLeftAnkleNodeId",
        ),
        "distal_effector": "kFBLeftAnkleEffectorId",
        "proximal_effectors": ("kFBHipsEffectorId",),
        "shoulder_effector": None,
    },
    "right_leg": {
        "label": "RIGHT LEG",
        "distal_label": "FOOT",
        "proximal_label": "HIPS",
        "is_leg": True,
        "effector_names": (
            "kFBRightAnkleEffectorId",
            "kFBRightKneeEffectorId",
            "kFBRightFootEffectorId",
            "kFBRightToeBaseEffectorId",
        ),
        "node_names": (
            "kFBRightHipNodeId",
            "kFBRightHipRollNodeId",
            "kFBRightKneeNodeId",
            "kFBRightKneeRollNodeId",
            "kFBRightAnkleNodeId",
            "kFBRightFootNodeId",
            "kFBRightToeBaseNodeId",
        ),
        "chain_nodes": (
            "kFBRightHipNodeId",
            "kFBRightKneeNodeId",
            "kFBRightAnkleNodeId",
        ),
        "distal_effector": "kFBRightAnkleEffectorId",
        "proximal_effectors": ("kFBHipsEffectorId",),
        "shoulder_effector": None,
    },
    "left_arm": {
        "label": "LEFT ARM",
        "distal_label": "HAND",
        "proximal_label": "CHEST",
        "is_leg": False,
        "effector_names": (
            "kFBLeftWristEffectorId",
            "kFBLeftElbowEffectorId",
            "kFBLeftHandEffectorId",
            "kFBLeftShoulderEffectorId",
        ),
        "node_names": (
            "kFBLeftCollarNodeId",
            "kFBLeftShoulderNodeId",
            "kFBLeftShoulderRollNodeId",
            "kFBLeftElbowNodeId",
            "kFBLeftElbowRollNodeId",
            "kFBLeftWristNodeId",
            "kFBLeftHandNodeId",
        ),
        "chain_nodes": (
            "kFBLeftShoulderNodeId",
            "kFBLeftElbowNodeId",
            "kFBLeftWristNodeId",
        ),
        "distal_effector": "kFBLeftWristEffectorId",
        "proximal_effectors": ("kFBChestEndEffectorId", "kFBChestOriginEffectorId"),
        "shoulder_effector": "kFBLeftShoulderEffectorId",
    },
    "right_arm": {
        "label": "RIGHT ARM",
        "distal_label": "HAND",
        "proximal_label": "CHEST",
        "is_leg": False,
        "effector_names": (
            "kFBRightWristEffectorId",
            "kFBRightElbowEffectorId",
            "kFBRightHandEffectorId",
            "kFBRightShoulderEffectorId",
        ),
        "node_names": (
            "kFBRightCollarNodeId",
            "kFBRightShoulderNodeId",
            "kFBRightShoulderRollNodeId",
            "kFBRightElbowNodeId",
            "kFBRightElbowRollNodeId",
            "kFBRightWristNodeId",
            "kFBRightHandNodeId",
        ),
        "chain_nodes": (
            "kFBRightShoulderNodeId",
            "kFBRightElbowNodeId",
            "kFBRightWristNodeId",
        ),
        "distal_effector": "kFBRightWristEffectorId",
        "proximal_effectors": ("kFBChestEndEffectorId", "kFBChestOriginEffectorId"),
        "shoulder_effector": "kFBRightShoulderEffectorId",
    },
}


# ---------------------------------------------------------------------------
# Pure Biomechanical Math & Temporal Envelope
# ---------------------------------------------------------------------------


def temporal_envelope_weight(dt_frames, core_frames, falloff_frames):
    """Return C1-smooth weight in ``[0.0, 1.0]`` around the center frame.

    ``1.0`` inside ``[-core_frames, +core_frames]``, smoothly decaying with a
    cosine bell across ``falloff_frames`` on each side, ``0.0`` beyond.
    """
    dt = abs(float(dt_frames))
    core = max(0.0, float(core_frames))
    if dt <= core + 1e-9:
        return 1.0
    falloff = max(0.0, float(falloff_frames))
    if falloff <= 1e-9:
        return 0.0
    dist_beyond = dt - core
    if dist_beyond >= falloff - 1e-9:
        return 0.0
    u = clamp(dist_beyond / falloff, 0.0, 1.0)
    return 0.5 * (1.0 + math.cos(math.pi * u))


def chord_from_bend_param(l1, l2, param_deg):
    """Convert signed bend parameter ``param_deg`` to root-to-end chord length.

    ``param_deg >= 0`` corresponds to 3D flexion angle in degrees (``0`` =
    straight).  ``param_deg < 0`` smoothly extends into effector overstretch
    beyond ``L1 + L2`` so straightened limbs have no dead zone.
    """
    l1_f = max(0.0, float(l1))
    l2_f = max(0.0, float(l2))
    l_max = l1_f + l2_f
    if l_max <= 1e-6:
        return 0.0
    p = float(param_deg)
    if p >= 0.0:
        rad = math.radians(clamp(p, 0.0, 179.9))
        val = l1_f * l1_f + l2_f * l2_f + 2.0 * l1_f * l2_f * math.cos(rad)
        return math.sqrt(max(0.0, val))
    return l_max + (-p) * (l_max * OVERSTRETCH_STEP_FRAC)


def bend_param_from_chord(l1, l2, distance):
    """Inverse of :func:`chord_from_bend_param` for a given chord distance."""
    l1_f = max(0.0, float(l1))
    l2_f = max(0.0, float(l2))
    l_max = l1_f + l2_f
    if l1_f <= 1e-6 or l2_f <= 1e-6 or l_max <= 1e-6:
        return 0.0
    d = max(0.0, float(distance))
    if d <= l_max:
        cos_phi = clamp(
            (d * d - l1_f * l1_f - l2_f * l2_f) / (2.0 * l1_f * l2_f),
            -1.0,
            1.0,
        )
        return math.degrees(math.acos(cos_phi))
    step = max(l_max * OVERSTRETCH_STEP_FRAC, 1e-6)
    return -(d - l_max) / step


def _hips_vertical_world_delta(hip_pos, ankle_pos, delta_d):
    """Compute signed world-space Hips displacement to change chord by ``delta_d``.

    ``delta_d < 0`` bends the leg (drops Hips ``-Y``); ``delta_d > 0`` extends
    the leg (lifts Hips ``+Y``).  Smoothly falls back toward the limb axis
    when the leg is nearly horizontal.
    """
    if abs(delta_d) <= 1e-7:
        return (0.0, 0.0, 0.0)

    v = _vec_sub(hip_pos, ankle_pos)
    d = _vec_len(v)
    if d <= 1e-6:
        return (0.0, 0.0, 0.0)

    u_from_ankle = _vec_scale(v, 1.0 / d)
    along_delta = _vec_scale(u_from_ankle, float(delta_d))

    d_new = max(1e-4, d + float(delta_d))
    horiz_sq = v[0] * v[0] + v[2] * v[2]
    d_new_sq = d_new * d_new
    vertical_ratio = v[1] / d

    if v[1] > 1e-4 and d_new_sq > horiz_sq and vertical_ratio > 0.35:
        new_vy = math.sqrt(d_new_sq - horiz_sq)
        dy = new_vy - v[1]
        max_dy = abs(float(delta_d)) * 2.5
        if abs(dy) <= max_dy:
            vert_delta = (0.0, dy, 0.0)
            blend = _smoothstep(0.35, 0.60, vertical_ratio)
            return (
                along_delta[0] * (1.0 - blend) + vert_delta[0] * blend,
                along_delta[1] * (1.0 - blend) + vert_delta[1] * blend,
                along_delta[2] * (1.0 - blend) + vert_delta[2] * blend,
            )

    return along_delta


def compute_limb_bone_lengths(root_positions, mid_positions, end_positions):
    """Return median ``(L1, L2)`` limb segment lengths across sampled frames."""
    count = min(len(root_positions), len(mid_positions), len(end_positions))
    if count <= 0:
        return 0.0, 0.0
    upper = []
    lower = []
    for i in range(count):
        upper.append(_vec_len(_vec_sub(mid_positions[i], root_positions[i])))
        lower.append(_vec_len(_vec_sub(end_positions[i], mid_positions[i])))
    return float(_median(upper)), float(_median(lower))


def solve_limb_sculpt_deltas(
    frame_samples,
    center_idx,
    delta_deg,
    core_frames=DEFAULT_CORE_FRAMES,
    falloff_frames=DEFAULT_FALLOFF_FRAMES,
    target_mode="both",
    limb_kind="left_leg",
    hips_vertical=False,
):
    """Compute world-space translation deltas for Distal and Proximal effectors.

    Parameters
    ----------
    frame_samples : dict
        Contains ``root_positions``, ``mid_positions``, ``end_positions``,
        optional ``distal_eff_positions``, ``L1``, and ``L2``.
    center_idx : int
        Index of the playhead anchor frame inside ``frame_samples``.
    delta_deg : float
        Signed angular offset in degrees: negative bends (shortens chord),
        positive extends/straightens (lengthens chord).
    core_frames : int or float
        Half-width of the full-strength plateau around ``center_idx``.
    falloff_frames : int or float
        Width of each C1 cosine feather wing outside ``core_frames``.
    target_mode : str
        One of ``"both"``, ``"distal"``, ``"proximal"``.
    limb_kind : str
        One of :data:`LIMB_KINDS`.
    hips_vertical : bool
        When ``True`` on legs, prefer vertical ``Y`` motion for ``Hips``.

    Returns
    -------
    tuple[list[tuple[float, float, float]], list[tuple[float, float, float]], dict]
        ``(distal_world_deltas, proximal_world_deltas, center_telemetry)``
    """
    root_pos_arr = frame_samples.get("root_positions") or ()
    end_pos_arr = frame_samples.get("end_positions") or ()
    distal_eff_arr = frame_samples.get("distal_eff_positions") or end_pos_arr
    mid_pos_arr = frame_samples.get("mid_positions") or ()

    count = min(len(root_pos_arr), len(distal_eff_arr))
    zero_vec = (0.0, 0.0, 0.0)
    telemetry = {
        "center_orig_angle_deg": 0.0,
        "center_new_angle_deg": 0.0,
        "center_delta_cm": 0.0,
    }
    if count <= 0:
        return [], [], telemetry

    l1 = float(frame_samples.get("L1") or 0.0)
    l2 = float(frame_samples.get("L2") or 0.0)
    if (l1 <= 1e-6 or l2 <= 1e-6) and len(mid_pos_arr) >= count and len(end_pos_arr) >= count:
        l1, l2 = compute_limb_bone_lengths(root_pos_arr, mid_pos_arr, end_pos_arr)

    c_idx = max(0, min(count - 1, int(center_idx)))
    center_chord = _vec_len(_vec_sub(distal_eff_arr[c_idx], root_pos_arr[c_idx]))
    center_s_orig = bend_param_from_chord(l1, l2, center_chord)
    telemetry["center_orig_angle_deg"] = max(0.0, float(center_s_orig))
    telemetry["center_new_angle_deg"] = max(0.0, float(center_s_orig))

    if l1 <= 1e-6 or l2 <= 1e-6 or abs(float(delta_deg)) <= 1e-6:
        return [zero_vec] * count, [zero_vec] * count, telemetry

    mode = str(target_mode or "both").lower()
    if mode == "distal":
        distal_share, proximal_share = 1.0, 0.0
    elif mode == "proximal":
        distal_share, proximal_share = 0.0, 1.0
    else:
        distal_share, proximal_share = 0.5, 0.5

    is_leg = str(limb_kind) in ("left_leg", "right_leg")
    use_hips_vert = bool(hips_vertical) and is_leg

    distal_deltas = [zero_vec] * count
    proximal_deltas = [zero_vec] * count

    for i in range(count):
        w = temporal_envelope_weight(i - c_idx, core_frames, falloff_frames)
        if w <= 1e-6:
            continue

        r_pos = root_pos_arr[i]
        e_pos = distal_eff_arr[i]
        chord_vec = _vec_sub(e_pos, r_pos)
        d_eff = _vec_len(chord_vec)
        if d_eff <= 1e-6:
            continue

        u = _vec_scale(chord_vec, 1.0 / d_eff)
        s_orig = bend_param_from_chord(l1, l2, d_eff)
        s_new = clamp(
            s_orig - (w * float(delta_deg)),
            MIN_BEND_PARAM_DEG,
            MAX_BEND_PARAM_DEG,
        )
        d_target = chord_from_bend_param(l1, l2, s_new)
        delta_d = d_target - d_eff

        if i == c_idx:
            telemetry["center_orig_angle_deg"] = max(0.0, float(s_orig))
            telemetry["center_new_angle_deg"] = max(0.0, float(s_new))
            telemetry["center_delta_cm"] = float(delta_d)

        if abs(delta_d) <= 1e-7:
            continue

        if distal_share > 1e-6:
            distal_deltas[i] = _vec_scale(u, delta_d * distal_share)

        if proximal_share > 1e-6:
            prox_step = delta_d * proximal_share
            if use_hips_vert:
                proximal_deltas[i] = _hips_vertical_world_delta(
                    r_pos,
                    e_pos,
                    prox_step,
                )
            else:
                proximal_deltas[i] = _vec_scale(u, -prox_step)

    return distal_deltas, proximal_deltas, telemetry


# ---------------------------------------------------------------------------
# MotionBuilder HIK Discovery, Layer Safety & Lazy Frame Cache
# ---------------------------------------------------------------------------


def _is_active_additive_layer(context):
    """Return ``True`` when the active animation layer > 0 is Additive."""
    try:
        take = getattr(context, "current_take", None)
        if take is None:
            return False
        layer_idx = int(take.GetCurrentLayer())
        if layer_idx <= 0:
            return False
        layer = take.GetLayer(layer_idx)
        if layer is None:
            return False
        mode = getattr(layer, "LayerMode", None)
        mode_text = str(mode).lower()
        return ("additive" in mode_text) and ("override" not in mode_text)
    except Exception:
        return False


def _read_effector_reach_t(model):
    if model is None:
        return None
    try:
        prop = model.PropertyList.Find("IK Reach Translation")
        if prop is None:
            return None
        val = getattr(prop, "Data", prop)
        return float(val)
    except Exception:
        return None


def _get_effector_by_set(character, sdk, effector_name, set_index=0):
    eid = _enum_member(sdk, "FBEffectorId", effector_name)
    if eid is None:
        return None
    if set_index == 0:
        return _get_effector_model(character, sdk, effector_name)
    try:
        set_enum = sdk.FBEffectorSetID(int(set_index))
    except Exception:
        return None
    try:
        return character.GetEffectorModel(eid, set_enum)
    except Exception:
        return None


def _resolve_character_limb(context):
    """Return ``(character, limb_kind, selected_distal_aux_or_None, sdk)``."""
    try:
        import pyfbsdk as sdk
    except Exception:
        return None, None, None, None

    scene = getattr(context, "scene", None)
    system = getattr(context, "system", None)
    characters = []
    if scene is not None:
        try:
            characters = list(getattr(scene, "Characters", ()) or ())
        except Exception:
            characters = []

    current_char = None
    if system is not None:
        try:
            current_char = getattr(system, "CurrentCharacter", None)
        except Exception:
            current_char = None
    if current_char is not None and not any(
        _same_component(c, current_char) for c in characters
    ):
        characters.insert(0, current_char)

    if not characters:
        return None, None, None, sdk

    selected_models = _discover_target_models(context)
    if not selected_models:
        return None, None, None, sdk

    for char in characters:
        for model in selected_models:
            for limb_kind, spec in LIMB_TOPOLOGY.items():
                # 1. Check all effectors (including Aux sets 1..15)
                distal_ename = spec["distal_effector"]
                for ename in spec["effector_names"]:
                    for set_idx in range(EFFECTOR_SET_LIMIT):
                        eff = _get_effector_by_set(char, sdk, ename, set_idx)
                        if eff is not None and _same_component(eff, model):
                            aux_model = (
                                eff
                                if (set_idx > 0 and ename == distal_ename)
                                else None
                            )
                            return char, limb_kind, aux_model, sdk

                # 2. Check skeleton / FK control rig nodes
                for nname in spec["node_names"]:
                    nid = _enum_member(sdk, "FBBodyNodeId", nname)
                    if nid is None:
                        continue
                    for getter_name in ("GetModel", "GetCtrlRigModel"):
                        getter = getattr(char, getter_name, None)
                        if not callable(getter):
                            continue
                        try:
                            node_model = getter(nid)
                        except Exception:
                            node_model = None
                        if node_model is not None and _same_component(node_model, model):
                            return char, limb_kind, None, sdk

    return None, None, None, sdk


def _capture_effector_translation_curves_sculpt(
    context,
    model,
    layer,
    is_override,
    is_additive,
):
    """Capture ``Lcl Translation`` axis curves safely across layer modes."""
    if model is None:
        return {}
    prop = getattr(model, "Translation", None)
    if prop is None:
        return {}

    if is_override and not _property_has_safe_override_keys(context, prop, layer):
        return {}

    was_animated = True
    try:
        is_anim = getattr(prop, "IsAnimated", None)
        if callable(is_anim):
            was_animated = bool(is_anim())
    except Exception:
        was_animated = True

    if not was_animated and not is_additive:
        return {}

    if is_additive and not was_animated:
        setter = getattr(prop, "SetAnimated", None)
        if callable(setter):
            try:
                setter(True)
            except Exception:
                pass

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
            key_count = len(curve.Keys)
        except Exception:
            key_count = 0
        if key_count < 1 and not is_additive:
            continue
        captured[axis] = CapturedAxisCurve(
            prop,
            subnode,
            curve,
            "translation",
            axis,
        )
    return captured


class LimbEffectorBundle(object):
    """Captured effector model, its Lcl Translation curves, and sampled base values."""

    def __init__(self, role, model, translation_curves):
        self.role = str(role)
        self.model = model
        self.translation_curves = dict(translation_curves or {})
        self.orig_local_samples = {axis: [] for axis in AXIS_ORDER}
        self.parent_inv_by_index = []
        self.time_to_orig_key_index = {
            axis: {int(t): idx for idx, t in enumerate(cap.times)}
            for axis, cap in self.translation_curves.items()
        }
        self.orig_key_times_set = {
            axis: set(int(t) for t in cap.times)
            for axis, cap in self.translation_curves.items()
        }


def _take_bounds_ticks(context, frame_ticks):
    take = getattr(context, "current_take", None)
    if take is not None:
        try:
            span = take.LocalTimeSpan
            start = int(span.GetStart().Get())
            stop = int(span.GetStop().Get())
            if stop > start:
                return start, stop
        except Exception:
            pass
    transport = _transport_range_ticks(context)
    if transport is not None:
        return int(transport[0]), int(transport[1])
    return 0, int(frame_ticks)


def _snap_center_time(local_ticks, take_start, frame_ticks):
    if frame_ticks <= 0:
        return int(local_ticks)
    offset = int(local_ticks) - int(take_start)
    nearest = int(round(float(offset) / float(frame_ticks))) * int(frame_ticks)
    if abs(offset - nearest) <= max(10, int(frame_ticks * 0.001)):
        return int(take_start) + nearest
    return int(local_ticks)


def _sample_bundle_local_values(bundle, timestamps, is_additive):
    fallback_vec = _vec3_from_prop(bundle.model, "Translation")
    per_axis = {}
    for axis_idx, axis in enumerate(AXIS_ORDER):
        cap = bundle.translation_curves.get(axis)
        if cap is not None:
            if is_additive and not cap.keys:
                per_axis[axis] = [0.0 for _ in timestamps]
            else:
                per_axis[axis] = [
                    _evaluate_curve_at_ticks(
                        cap.curve,
                        t_ticks,
                        fallback=cap.sample_at(t_ticks),
                    )
                    for t_ticks in timestamps
                ]
        else:
            per_axis[axis] = [float(fallback_vec[axis_idx]) for _ in timestamps]
    return per_axis


class LimbSculptTarget(object):
    """Immutable-baseline HIK limb snapshot with lazy range expansion."""

    def __init__(
        self,
        context,
        sdk,
        character,
        limb_kind,
        frame_ticks,
        fps,
        take_start,
        take_end,
        center_time_ticks,
        frame_times,
        center_idx,
        chain_models,
        distal_bundle,
        proximal_bundles,
        root_positions,
        mid_positions,
        end_positions,
        distal_eff_positions,
        l1,
        l2,
        is_additive=False,
        reach_warning="",
    ):
        self.context = context
        self.sdk = sdk
        self.character = character
        self.limb_kind = str(limb_kind)
        self.frame_ticks = int(frame_ticks)
        self.fps = float(fps)
        self.take_start = int(take_start)
        self.take_end = int(take_end)
        self.center_time_ticks = int(center_time_ticks)
        self.frame_times = [int(t) for t in frame_times]
        self.center_idx = int(center_idx)
        self.chain_models = tuple(chain_models)
        self.distal_bundle = distal_bundle
        self.proximal_bundles = tuple(proximal_bundles or ())
        self.root_positions = list(root_positions)
        self.mid_positions = list(mid_positions)
        self.end_positions = list(end_positions)
        self.distal_eff_positions = list(distal_eff_positions)
        self.L1 = float(l1)
        self.L2 = float(l2)
        self.L_max = float(l1) + float(l2)
        self.is_additive = bool(is_additive)
        self.reach_warning = str(reach_warning or "")

    def all_bundles(self):
        bundles = []
        if self.distal_bundle is not None:
            bundles.append(self.distal_bundle)
        for bundle in self.proximal_bundles:
            if bundle is not None:
                bundles.append(bundle)
        return tuple(bundles)

    def all_captured_curves(self):
        curves = []
        for bundle in self.all_bundles():
            for axis in AXIS_ORDER:
                cap = bundle.translation_curves.get(axis)
                if cap is not None:
                    curves.append(cap)
        return tuple(curves)

    def available_left_frames(self):
        return int(self.center_idx)

    def available_right_frames(self):
        return max(0, len(self.frame_times) - 1 - int(self.center_idx))

    def ensure_radius(self, required_frames):
        """Expand sampled frame cache lazily if ``required_frames`` exceeds bounds."""
        req = max(0, min(MAX_EXPAND_LIMIT, int(required_frames)))
        if not self.frame_times or self.frame_ticks <= 0:
            return False

        left_missing = []
        t_left = self.frame_times[0] - self.frame_ticks
        min_left_target = max(
            self.take_start,
            self.center_time_ticks - req * self.frame_ticks,
        )
        while t_left >= min_left_target:
            left_missing.append(t_left)
            t_left -= self.frame_ticks
        left_missing.reverse()

        right_missing = []
        t_right = self.frame_times[-1] + self.frame_ticks
        max_right_target = min(
            self.take_end,
            self.center_time_ticks + req * self.frame_ticks,
        )
        while t_right <= max_right_target:
            right_missing.append(t_right)
            t_right += self.frame_ticks

        if not left_missing and not right_missing:
            return False

        player = getattr(self.context, "player_control", None)
        scene = getattr(self.context, "scene", None)
        system = getattr(self.context, "system", None)
        if player is None or scene is None:
            return False

        all_bundles = self.all_bundles()
        bundle_parents = {
            bundle: _model_parent(bundle.model, scene)
            for bundle in all_bundles
        }
        root_b, mid_b, end_b = self.chain_models
        distal_model = (
            self.distal_bundle.model if self.distal_bundle is not None else end_b
        )

        # Sample FCurve values cleanly (must be called while curves are clean!)
        for new_ts, prepend in ((left_missing, True), (right_missing, False)):
            if not new_ts:
                continue
            for bundle in all_bundles:
                sampled = _sample_bundle_local_values(
                    bundle,
                    new_ts,
                    self.is_additive,
                )
                for axis in AXIS_ORDER:
                    if prepend:
                        bundle.orig_local_samples[axis] = (
                            sampled[axis] + bundle.orig_local_samples[axis]
                        )
                    else:
                        bundle.orig_local_samples[axis].extend(sampled[axis])

        saved_time = (
            getattr(system, "LocalTime", None) if system is not None else None
        )
        left_eval = {"r": [], "m": [], "e": [], "de": [], "pinv": {b: [] for b in all_bundles}}
        right_eval = {"r": [], "m": [], "e": [], "de": [], "pinv": {b: [] for b in all_bundles}}

        try:
            for new_ts, bucket in ((left_missing, left_eval), (right_missing, right_eval)):
                for t_ticks in new_ts:
                    player.Goto(_make_fbtime(t_ticks))
                    scene.Evaluate()
                    _, rp = _read_world_mat3_and_pos(root_b)
                    _, mp = _read_world_mat3_and_pos(mid_b)
                    _, ep = _read_world_mat3_and_pos(end_b)
                    _, dep = _read_world_mat3_and_pos(distal_model)
                    bucket["r"].append(rp or (0.0, 0.0, 0.0))
                    bucket["m"].append(mp or (0.0, 0.0, 0.0))
                    bucket["e"].append(ep or (0.0, 0.0, 0.0))
                    bucket["de"].append(dep or ep or (0.0, 0.0, 0.0))
                    for bundle in all_bundles:
                        parent = bundle_parents[bundle]
                        if parent is not None:
                            p_mat3, _ = _read_world_mat3_and_pos(parent)
                            p_inv = (
                                _mat3_inverse(p_mat3)
                                if p_mat3 is not None
                                else IDENTITY_MAT3
                            )
                        else:
                            p_inv = IDENTITY_MAT3
                        bucket["pinv"][bundle].append(p_inv)
        finally:
            if saved_time is not None:
                try:
                    player.Goto(saved_time)
                    scene.Evaluate()
                except Exception:
                    pass

        if left_missing:
            self.frame_times = left_missing + self.frame_times
            self.root_positions = left_eval["r"] + self.root_positions
            self.mid_positions = left_eval["m"] + self.mid_positions
            self.end_positions = left_eval["e"] + self.end_positions
            self.distal_eff_positions = left_eval["de"] + self.distal_eff_positions
            for bundle in all_bundles:
                bundle.parent_inv_by_index = (
                    left_eval["pinv"][bundle] + bundle.parent_inv_by_index
                )
            self.center_idx += len(left_missing)

        if right_missing:
            self.frame_times.extend(right_missing)
            self.root_positions.extend(right_eval["r"])
            self.mid_positions.extend(right_eval["m"])
            self.end_positions.extend(right_eval["e"])
            self.distal_eff_positions.extend(right_eval["de"])
            for bundle in all_bundles:
                bundle.parent_inv_by_index.extend(right_eval["pinv"][bundle])

        return True


def _resolve_distal_effector_model(character, sdk, spec, selected_aux, context, layer, is_override, is_additive):
    if selected_aux is not None:
        return selected_aux
    default_eff = _get_effector_model(character, sdk, spec["distal_effector"])
    default_reach = _read_effector_reach_t(default_eff)
    if default_reach is not None and default_reach > 1.0:
        return default_eff

    # Check Aux effectors in case animation is driven via Aux1..AuxN
    for set_idx in range(1, EFFECTOR_SET_LIMIT):
        aux = _get_effector_by_set(character, sdk, spec["distal_effector"], set_idx)
        if aux is None:
            continue
        aux_reach = _read_effector_reach_t(aux)
        if aux_reach is not None and aux_reach > 1.0:
            curves = _capture_effector_translation_curves_sculpt(
                context,
                aux,
                layer,
                is_override,
                is_additive,
            )
            if curves:
                return aux
    return default_eff


def capture_limb_sculpt_target(context, initial_half_window=MIN_INITIAL_HALF_WINDOW):
    """Discover the selected HIK limb and build a lazy ``LimbSculptTarget``."""
    character, limb_kind, selected_aux, sdk = _resolve_character_limb(context)
    if character is None or limb_kind is None or sdk is None:
        return None

    spec = LIMB_TOPOLOGY[limb_kind]
    root_n, mid_n, end_n = spec["chain_nodes"]
    root_b = _get_leg_bone_model(character, sdk, root_n)
    mid_b = _get_leg_bone_model(character, sdk, mid_n)
    end_b = _get_leg_bone_model(character, sdk, end_n)
    if root_b is None or mid_b is None or end_b is None:
        return None

    frame_ticks = max(1, int(frame_ticks_for_context(context)))
    fps = _estimate_fps(context, frame_ticks)
    layer = getattr(context, "animation_layer", None)
    is_override = _is_active_override_layer(context)
    is_additive = _is_active_additive_layer(context)

    distal_eff = _resolve_distal_effector_model(
        character,
        sdk,
        spec,
        selected_aux,
        context,
        layer,
        is_override,
        is_additive,
    )
    distal_curves = _capture_effector_translation_curves_sculpt(
        context,
        distal_eff,
        layer,
        is_override,
        is_additive,
    )
    distal_bundle = (
        LimbEffectorBundle("distal", distal_eff, distal_curves)
        if distal_eff is not None and distal_curves
        else None
    )

    proximal_bundles = []
    primary_prox_eff = None
    for p_name in spec["proximal_effectors"]:
        eff = _get_effector_model(character, sdk, p_name)
        if eff is None:
            continue
        curves = _capture_effector_translation_curves_sculpt(
            context,
            eff,
            layer,
            is_override,
            is_additive,
        )
        if curves:
            primary_prox_eff = eff
            proximal_bundles.append(LimbEffectorBundle("proximal", eff, curves))
            break
    if primary_prox_eff is None and spec["proximal_effectors"]:
        primary_prox_eff = _get_effector_model(
            character,
            sdk,
            spec["proximal_effectors"][0],
        )

    shoulder_name = spec.get("shoulder_effector")
    if shoulder_name:
        sh_eff = _get_effector_model(character, sdk, shoulder_name)
        sh_reach = _read_effector_reach_t(sh_eff)
        if sh_eff is not None and sh_reach is not None and sh_reach > 1.0:
            sh_curves = _capture_effector_translation_curves_sculpt(
                context,
                sh_eff,
                layer,
                is_override,
                is_additive,
            )
            if sh_curves:
                proximal_bundles.append(
                    LimbEffectorBundle("proximal_shoulder", sh_eff, sh_curves)
                )

    if distal_bundle is None and not proximal_bundles:
        return None

    # Build reach warning if an effector has 0% IK Reach Translation
    warnings = []
    d_reach = _read_effector_reach_t(distal_eff)
    if d_reach is not None and d_reach <= 1.0:
        warnings.append("%s Reach T: 0%%" % spec["distal_label"].title())
    p_reach = _read_effector_reach_t(primary_prox_eff)
    if p_reach is not None and p_reach <= 1.0 and not spec["is_leg"]:
        warnings.append("Chest Reach T: 0%")
    reach_warning = "  |  ".join(warnings)

    player = getattr(context, "player_control", None)
    scene = getattr(context, "scene", None)
    system = getattr(context, "system", None)
    if player is None or scene is None:
        return None

    take_start, take_end = _take_bounds_ticks(context, frame_ticks)
    try:
        local_ticks = int(system.LocalTime.Get())
    except Exception:
        local_ticks = int(take_start)
    center_ticks = _snap_center_time(local_ticks, take_start, frame_ticks)
    if center_ticks < take_start:
        take_start = center_ticks
    if center_ticks > take_end:
        take_end = center_ticks

    half_win = max(MIN_INITIAL_HALF_WINDOW, int(initial_half_window))
    win_start = max(take_start, center_ticks - half_win * frame_ticks)
    win_end = min(take_end, center_ticks + half_win * frame_ticks)

    frame_times = []
    t = center_ticks
    while t >= win_start:
        frame_times.append(t)
        t -= frame_ticks
    frame_times.reverse()
    center_idx = len(frame_times) - 1
    t = center_ticks + frame_ticks
    while t <= win_end:
        frame_times.append(t)
        t += frame_ticks

    if not frame_times:
        frame_times = [center_ticks]
        center_idx = 0

    all_bundles = []
    if distal_bundle is not None:
        all_bundles.append(distal_bundle)
    all_bundles.extend(proximal_bundles)

    for bundle in all_bundles:
        sampled = _sample_bundle_local_values(bundle, frame_times, is_additive)
        for axis in AXIS_ORDER:
            bundle.orig_local_samples[axis] = sampled[axis]

    bundle_parents = {
        bundle: _model_parent(bundle.model, scene)
        for bundle in all_bundles
    }
    distal_model = distal_bundle.model if distal_bundle is not None else end_b

    root_positions = []
    mid_positions = []
    end_positions = []
    distal_eff_positions = []
    saved_time = (
        getattr(system, "LocalTime", None) if system is not None else None
    )

    try:
        for t_ticks in frame_times:
            player.Goto(_make_fbtime(t_ticks))
            scene.Evaluate()

            _, rp = _read_world_mat3_and_pos(root_b)
            _, mp = _read_world_mat3_and_pos(mid_b)
            _, ep = _read_world_mat3_and_pos(end_b)
            _, dep = _read_world_mat3_and_pos(distal_model)

            root_positions.append(rp or (0.0, 0.0, 0.0))
            mid_positions.append(mp or (0.0, 0.0, 0.0))
            end_positions.append(ep or (0.0, 0.0, 0.0))
            distal_eff_positions.append(dep or ep or (0.0, 0.0, 0.0))

            for bundle in all_bundles:
                parent = bundle_parents[bundle]
                if parent is not None:
                    p_mat3, _ = _read_world_mat3_and_pos(parent)
                    p_inv = (
                        _mat3_inverse(p_mat3)
                        if p_mat3 is not None
                        else IDENTITY_MAT3
                    )
                else:
                    p_inv = IDENTITY_MAT3
                bundle.parent_inv_by_index.append(p_inv)
    finally:
        if saved_time is not None:
            try:
                player.Goto(saved_time)
                scene.Evaluate()
            except Exception:
                pass

    l1, l2 = compute_limb_bone_lengths(
        root_positions,
        mid_positions,
        end_positions,
    )
    if l1 <= 1e-6 or l2 <= 1e-6:
        return None

    return LimbSculptTarget(
        context=context,
        sdk=sdk,
        character=character,
        limb_kind=limb_kind,
        frame_ticks=frame_ticks,
        fps=fps,
        take_start=take_start,
        take_end=take_end,
        center_time_ticks=center_ticks,
        frame_times=frame_times,
        center_idx=center_idx,
        chain_models=(root_b, mid_b, end_b),
        distal_bundle=distal_bundle,
        proximal_bundles=proximal_bundles,
        root_positions=root_positions,
        mid_positions=mid_positions,
        end_positions=end_positions,
        distal_eff_positions=distal_eff_positions,
        l1=l1,
        l2=l2,
        is_additive=is_additive,
        reach_warning=reach_warning,
    )


class LimbSculptMutationService(object):
    """Lossless FCurve mutation engine for ``LimbPopSculptStrategy``."""

    def __init__(self, target):
        self.target = target
        self._inserted_times = {}  # id(cap) -> set[int]
        self._dirty_caps = set()
        self.last_affected_keys = 0
        self.last_telemetry = {
            "center_orig_angle_deg": 0.0,
            "center_new_angle_deg": 0.0,
            "center_delta_cm": 0.0,
        }
        self._last_modified_points = []
        # Populate initial angle telemetry at 0 deg
        _, _, init_tel = solve_limb_sculpt_deltas(
            {
                "root_positions": target.root_positions,
                "mid_positions": target.mid_positions,
                "end_positions": target.end_positions,
                "distal_eff_positions": target.distal_eff_positions,
                "L1": target.L1,
                "L2": target.L2,
            },
            center_idx=target.center_idx,
            delta_deg=0.0,
        )
        self.last_telemetry = init_tel

    def active_zone_points(self):
        return tuple(self._last_modified_points)

    def _restore_dirty_curves(self):
        if not self._dirty_caps:
            return
        for cap in tuple(self._dirty_caps):
            inserted = self._inserted_times.setdefault(id(cap), set())
            _restore_captured_curve(cap, inserted)
        self._dirty_caps.clear()

    def restore(self):
        """Restore every modified curve to its exact starting snapshot."""
        self._restore_dirty_curves()
        self.last_affected_keys = 0
        self._last_modified_points = []

    def _select_write_indices(
        self,
        cap,
        bundle,
        axis,
        non_zero_indices,
        win_lo,
        win_hi,
        sparse_mode,
        count,
    ):
        """Determine which frame indices to write (and which neutral anchors)."""
        if str(sparse_mode).lower() == "per_frame":
            return list(non_zero_indices), []

        frame_times = self.target.frame_times
        orig_set = bundle.orig_key_times_set.get(axis, set())
        win_len = max(1, (win_hi - win_lo + 1))
        existing_in_win = [
            i for i in range(win_lo, win_hi + 1)
            if frame_times[i] in orig_set
        ]
        # Dense curve: update existing keys in window without inserting new ones
        if len(existing_in_win) >= max(2, int(win_len * DENSE_WINDOW_THRESHOLD)):
            return [i for i in non_zero_indices if frame_times[i] in orig_set], []

        # Sparse / Additive curve: update existing keys inside window + center key
        write_set = set(
            i for i in non_zero_indices
            if frame_times[i] in orig_set
        )
        c_idx = self.target.center_idx
        if 0 <= c_idx < count and c_idx in non_zero_indices:
            write_set.add(c_idx)

        # Boundary anchors keep surrounding sparse spans undisturbed
        anchors = []
        left_anchor = max(0, win_lo - 1)
        right_anchor = min(count - 1, win_hi + 1)
        for a_idx in (left_anchor, right_anchor):
            if a_idx in write_set:
                continue
            t_a = frame_times[a_idx]
            has_near_key = any(
                abs(t_a - frame_times[j]) <= self.target.frame_ticks
                for j in existing_in_win
            ) or (t_a in orig_set)
            if not has_near_key:
                anchors.append(a_idx)

        return sorted(write_set), anchors

    def _apply_world_deltas_to_bundle(
        self,
        bundle,
        world_deltas,
        win_lo,
        win_hi,
        sparse_mode,
    ):
        if bundle is None:
            return 0
        frame_times = self.target.frame_times
        count = min(len(frame_times), len(world_deltas))
        if count <= 0:
            return 0

        local_by_axis = {"x": [], "y": [], "z": []}
        non_zero_indices = []
        for i in range(count):
            wd = world_deltas[i]
            if abs(wd[0]) <= 1e-6 and abs(wd[1]) <= 1e-6 and abs(wd[2]) <= 1e-6:
                local_by_axis["x"].append(0.0)
                local_by_axis["y"].append(0.0)
                local_by_axis["z"].append(0.0)
                continue
            p_inv = (
                bundle.parent_inv_by_index[i]
                if i < len(bundle.parent_inv_by_index)
                else IDENTITY_MAT3
            )
            ld = _mat3_mul_vec(p_inv, wd)
            local_by_axis["x"].append(ld[0])
            local_by_axis["y"].append(ld[1])
            local_by_axis["z"].append(ld[2])
            non_zero_indices.append(i)

        if not non_zero_indices:
            return 0

        modified_keys = 0
        for axis in AXIS_ORDER:
            cap = bundle.translation_curves.get(axis)
            if cap is None:
                continue
            axis_deltas = local_by_axis[axis]
            if not any(abs(axis_deltas[i]) > 1e-5 for i in non_zero_indices):
                continue

            write_indices, anchor_indices = self._select_write_indices(
                cap,
                bundle,
                axis,
                non_zero_indices,
                win_lo,
                win_hi,
                sparse_mode,
                count,
            )
            if not write_indices and not anchor_indices:
                continue

            orig_samples = bundle.orig_local_samples[axis]
            orig_key_map = bundle.time_to_orig_key_index[axis]
            inserted = self._inserted_times.setdefault(id(cap), set())
            curve = cap.curve
            self._dirty_caps.add(cap)

            edit_token = _begin_curve_edit(curve)
            try:
                for i in write_indices:
                    delta = axis_deltas[i]
                    t_ticks = frame_times[i]
                    new_val = float(orig_samples[i]) + float(delta)
                    orig_idx = orig_key_map.get(t_ticks)
                    if orig_idx is not None:
                        k_idx = _find_curve_key_index_at_time(curve, t_ticks)
                        if k_idx >= 0:
                            curve.Keys[k_idx].Value = new_val
                            modified_keys += 1
                            self._last_modified_points.append((int(t_ticks), new_val))
                    else:
                        k_idx = _add_curve_key(curve, t_ticks, new_val)
                        if k_idx >= 0:
                            _set_auto_cubic_key(curve, k_idx)
                            inserted.add(int(t_ticks))
                            modified_keys += 1
                            self._last_modified_points.append((int(t_ticks), new_val))

                for a_idx in anchor_indices:
                    t_ticks = frame_times[a_idx]
                    orig_val = float(orig_samples[a_idx])
                    if orig_key_map.get(t_ticks) is None:
                        k_idx = _add_curve_key(curve, t_ticks, orig_val)
                        if k_idx >= 0:
                            _set_auto_cubic_key(curve, k_idx)
                            inserted.add(int(t_ticks))
            finally:
                _end_curve_edit(curve, edit_token)
        return modified_keys

    def apply(
        self,
        delta_deg,
        core_frames=DEFAULT_CORE_FRAMES,
        falloff_frames=DEFAULT_FALLOFF_FRAMES,
        target_mode="both",
        sparse_mode="smart",
        hips_vertical=False,
    ):
        """Recompute limb deltas and apply them losslessly from clean snapshot."""
        was_dirty = bool(self._dirty_caps)
        self._restore_dirty_curves()
        self._last_modified_points = []
        self.last_affected_keys = 0

        core = max(MIN_CORE_FRAMES, min(MAX_CORE_FRAMES, int(core_frames)))
        falloff = max(MIN_FALLOFF_FRAMES, min(MAX_FALLOFF_FRAMES, int(falloff_frames)))
        total_radius = core + falloff

        if abs(float(delta_deg)) <= 1e-5:
            _, _, zero_tel = solve_limb_sculpt_deltas(
                {
                    "root_positions": self.target.root_positions,
                    "mid_positions": self.target.mid_positions,
                    "end_positions": self.target.end_positions,
                    "distal_eff_positions": self.target.distal_eff_positions,
                    "L1": self.target.L1,
                    "L2": self.target.L2,
                },
                center_idx=self.target.center_idx,
                delta_deg=0.0,
            )
            self.last_telemetry = zero_tel
            return was_dirty

        # Ensure lazy frame cache covers core + falloff + 1 anchor frame on both sides
        self.target.ensure_radius(total_radius + 1)

        distal_deltas, proximal_deltas, telemetry = solve_limb_sculpt_deltas(
            {
                "root_positions": self.target.root_positions,
                "mid_positions": self.target.mid_positions,
                "end_positions": self.target.end_positions,
                "distal_eff_positions": self.target.distal_eff_positions,
                "L1": self.target.L1,
                "L2": self.target.L2,
            },
            center_idx=self.target.center_idx,
            delta_deg=float(delta_deg),
            core_frames=core,
            falloff_frames=falloff,
            target_mode=target_mode,
            limb_kind=self.target.limb_kind,
            hips_vertical=hips_vertical,
        )
        self.last_telemetry = telemetry

        n = len(self.target.frame_times)
        win_lo = max(0, self.target.center_idx - total_radius)
        win_hi = min(n - 1, self.target.center_idx + total_radius)

        affected = 0
        affected += self._apply_world_deltas_to_bundle(
            self.target.distal_bundle,
            distal_deltas,
            win_lo,
            win_hi,
            sparse_mode,
        )
        for prox_bundle in self.target.proximal_bundles:
            affected += self._apply_world_deltas_to_bundle(
                prox_bundle,
                proximal_deltas,
                win_lo,
                win_hi,
                sparse_mode,
            )
        self.last_affected_keys = affected
        return affected > 0 or was_dirty
