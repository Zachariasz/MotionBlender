"""Biomechanical knee-pop detection and lossless HIK Control Rig softening.

Detects two classes of knee popping on a HumanIK character across the active
time range (or selected FCurve key range):
  1. Hyperextension / 2-bone IK lock (extension ratio ``d / (L1 + L2)`` near 1.0).
  2. Rapid extension-then-flexion angular snap (positive second derivative of
     knee flexion angle while the leg is near extension).

Softens detected zones smoothly with an exponential Soft-IK ceiling combined
with cosine-feathered snap smoothing, distributing chord-length reduction across
``HipsEffector`` (vertical-preferred with dual-leg envelope) and
``Left/RightAnkleEffector`` according to ``auto``, ``hips``, ``foot``, or
``both`` (50/50) mode.  Supports both dense (baked) and sparse (hand-keyed)
curves with 100% lossless restoration on cancel or 0% strength.
"""

from __future__ import absolute_import

import bisect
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
from .discovery import displayed_curve_records
from .feather import frame_ticks_for_context
from .flatten import (
    _begin_curve_edit,
    _end_curve_edit,
    _tangent_mode_enums,
)
from .tangents import EPSILON, clamp


TARGET_MODES = ("auto", "hips", "foot", "both")
SIDE_FILTERS = ("both", "left", "right")
SIDES = ("left", "right")

MIN_SOFT_MARGIN = 0.002
MAX_SOFT_MARGIN = 0.08
DEFAULT_SOFT_MARGIN = 0.015

MIN_SNAP_THRESHOLD = 1.0
MAX_SNAP_THRESHOLD = 25.0
DEFAULT_SNAP_THRESHOLD = 4.5

DEFAULT_FEATHER_FRAMES = 4
MIN_FEATHER_FRAMES = 0
MAX_FEATHER_FRAMES = 20

DEFAULT_SNAP_MAX_ANGLE_DEG = 45.0
DEFAULT_ZONE_MERGE_GAP = 2
MAX_SAMPLE_FRAMES = 10000

LEFT_LEG_EFFECTOR_NAMES = (
    "kFBLeftAnkleEffectorId",
    "kFBLeftKneeEffectorId",
    "kFBLeftFootEffectorId",
    "kFBLeftToeBaseEffectorId",
)
RIGHT_LEG_EFFECTOR_NAMES = (
    "kFBRightAnkleEffectorId",
    "kFBRightKneeEffectorId",
    "kFBRightFootEffectorId",
    "kFBRightToeBaseEffectorId",
)
LEFT_LEG_NODE_NAMES = (
    "kFBLeftHipNodeId",
    "kFBLeftHipRollNodeId",
    "kFBLeftKneeNodeId",
    "kFBLeftKneeRollNodeId",
    "kFBLeftAnkleNodeId",
    "kFBLeftFootNodeId",
    "kFBLeftToeBaseNodeId",
)
RIGHT_LEG_NODE_NAMES = (
    "kFBRightHipNodeId",
    "kFBRightHipRollNodeId",
    "kFBRightKneeNodeId",
    "kFBRightKneeRollNodeId",
    "kFBRightAnkleNodeId",
    "kFBRightFootNodeId",
    "kFBRightToeBaseNodeId",
)


def _vec_sub(a, b):
    return (a[0] - b[0], a[1] - b[1], a[2] - b[2])


def _vec_add(a, b):
    return (a[0] + b[0], a[1] + b[1], a[2] + b[2])


def _vec_scale(v, s):
    return (v[0] * s, v[1] * s, v[2] * s)


def _vec_dot(a, b):
    return a[0] * b[0] + a[1] * b[1] + a[2] * b[2]


def _vec_len(v):
    return math.sqrt(v[0] * v[0] + v[1] * v[1] + v[2] * v[2])


def _cosine_falloff(u):
    u = clamp(float(u), 0.0, 1.0)
    return 0.5 * (1.0 + math.cos(math.pi * u))


def _smoothstep(edge0, edge1, x):
    if abs(edge1 - edge0) <= 1e-9:
        return 1.0 if x >= edge1 else 0.0
    t = clamp((float(x) - float(edge0)) / (float(edge1) - float(edge0)), 0.0, 1.0)
    return t * t * (3.0 - 2.0 * t)


def _gaussian_smooth_1d(values, radius=3):
    """Reflect-padded 1D Gaussian smoothing for continuous signals."""
    count = len(values)
    radius = max(0, int(radius))
    if count <= 1 or radius <= 0:
        return [float(v) for v in values]

    sigma = max(0.5, float(radius) * 0.5)
    weights = [
        math.exp(-0.5 * (float(d) / sigma) ** 2)
        for d in range(-radius, radius + 1)
    ]
    w_sum = sum(weights) or 1.0
    weights = [w / w_sum for w in weights]

    out = [0.0] * count
    last = count - 1
    for i in range(count):
        acc = 0.0
        for offset, w in enumerate(weights, start=-radius):
            idx = i + offset
            if idx < 0:
                idx = -idx
                if idx > last:
                    idx = last
            elif idx > last:
                idx = 2 * last - idx
                if idx < 0:
                    idx = 0
            acc += float(values[idx]) * w
        out[i] = acc
    return out


def compute_knee_metrics(hip_positions, knee_positions, ankle_positions, fps=30.0):
    """Compute per-frame leg bone lengths, extension ratio, knee angle, and snap accel.

    Returns a dictionary containing:
        ``L1`` (float): Median thigh bone length.
        ``L2`` (float): Median shin bone length.
        ``L_max`` (float): Combined straight-leg reach ``L1 + L2``.
        ``distances`` (tuple[float, ...]): Hip-to-ankle chord distances.
        ``ratios`` (tuple[float, ...]): Extension ratios ``d / L_max``.
        ``angles_deg`` (tuple[float, ...]): 3D knee flexion angle in degrees
            (``0.0`` = straight/hyperextended, ``90.0`` = right-angle bend).
        ``angular_accel`` (tuple[float, ...]): Second derivative of flexion
            angle normalized to a 30 FPS baseline (positive values indicate a
            sharp V-shaped extension trough / snap pop).
    """
    count = min(len(hip_positions), len(knee_positions), len(ankle_positions))
    if count == 0:
        return {
            "L1": 0.0,
            "L2": 0.0,
            "L_max": 0.0,
            "distances": (),
            "ratios": (),
            "angles_deg": (),
            "angular_accel": (),
        }

    thigh_lengths = []
    shin_lengths = []
    distances = []
    angles_deg = []

    for i in range(count):
        h = hip_positions[i]
        k = knee_positions[i]
        a = ankle_positions[i]
        u = _vec_sub(k, h)
        v = _vec_sub(a, k)
        chord = _vec_sub(a, h)

        lu = _vec_len(u)
        lv = _vec_len(v)
        lc = _vec_len(chord)
        thigh_lengths.append(lu)
        shin_lengths.append(lv)
        distances.append(lc)

        if lu > 1e-6 and lv > 1e-6:
            cos_phi = clamp(_vec_dot(u, v) / (lu * lv), -1.0, 1.0)
            angles_deg.append(math.degrees(math.acos(cos_phi)))
        else:
            angles_deg.append(0.0)

    l1 = _median(thigh_lengths)
    l2 = _median(shin_lengths)
    l_max = l1 + l2
    if l_max > 1e-6:
        ratios = tuple(d / l_max for d in distances)
    else:
        ratios = tuple(0.0 for _ in distances)

    # Normalize second derivative to 30 FPS so thresholds behave consistently across 24/30/60/120 fps.
    fps_val = max(1.0, float(fps or 30.0))
    fps_scale = (fps_val / 30.0) ** 2
    accel = [0.0] * count
    for i in range(1, count - 1):
        accel[i] = (angles_deg[i + 1] - 2.0 * angles_deg[i] + angles_deg[i - 1]) * fps_scale

    return {
        "L1": float(l1),
        "L2": float(l2),
        "L_max": float(l_max),
        "distances": tuple(distances),
        "ratios": ratios,
        "angles_deg": tuple(angles_deg),
        "angular_accel": tuple(accel),
    }


def compute_grounded_weights(ankle_positions, fps=30.0):
    """Return smooth per-frame foot-grounding weights in ``[0.0, 1.0]``.

    ``1.0`` indicates the foot is planted on/near the floor (low horizontal/3D
    velocity and low height above the take's lowest ankle frame), favouring
    ``HipsEffector`` absorption.  ``0.0`` indicates the foot is airborne,
    favouring ``AnkleEffector`` absorption.
    """
    count = len(ankle_positions)
    if count == 0:
        return ()
    if count == 1:
        return (1.0,)

    fps_val = max(1.0, float(fps or 30.0))
    speed_scale = fps_val / 30.0  # Convert to cm per 30fps-equivalent frame

    ys = [float(p[1]) for p in ankle_positions]
    min_y = min(ys)
    y_span = max(ys) - min_y

    speeds = [0.0] * count
    for i in range(count):
        if i == 0:
            step = _vec_len(_vec_sub(ankle_positions[1], ankle_positions[0]))
        elif i == count - 1:
            step = _vec_len(_vec_sub(ankle_positions[-1], ankle_positions[-2]))
        else:
            step = 0.5 * _vec_len(
                _vec_sub(ankle_positions[i + 1], ankle_positions[i - 1])
            )
        speeds[i] = step * speed_scale

    raw = []
    for i in range(count):
        # Foot is considered moving fast above ~4.0 cm/frame (at 30 fps)
        speed_ground = 1.0 - _smoothstep(0.8, 4.5, speeds[i])
        if y_span > 3.0:
            # Foot elevated significantly above its lowest stance height -> airborne
            height_above = ys[i] - min_y
            height_ground = 1.0 - _smoothstep(
                min(4.0, y_span * 0.20),
                max(8.0, min(22.0, y_span * 0.55)),
                height_above,
            )
            w = speed_ground * height_ground
        else:
            # Flat/in-place or minimal vertical lift: rely primarily on ankle speed
            w = speed_ground
        raw.append(clamp(w, 0.0, 1.0))

    smooth_radius = max(2, int(round(3.0 * (fps_val / 30.0))))
    smoothed = _gaussian_smooth_1d(raw, radius=min(smooth_radius, 8))
    return tuple(clamp(v, 0.0, 1.0) for v in smoothed)


class KneePopZone(object):
    """One contiguous detected knee-pop interval with feather bounds and peak."""

    __slots__ = (
        "side",
        "start_idx",
        "end_idx",
        "feather_start_idx",
        "feather_end_idx",
        "peak_idx",
        "peak_ratio",
        "peak_accel",
        "kind",
    )

    def __init__(
        self,
        side,
        start_idx,
        end_idx,
        feather_start_idx,
        feather_end_idx,
        peak_idx,
        peak_ratio,
        peak_accel,
        kind,
    ):
        self.side = str(side)
        self.start_idx = int(start_idx)
        self.end_idx = int(end_idx)
        self.feather_start_idx = int(feather_start_idx)
        self.feather_end_idx = int(feather_end_idx)
        self.peak_idx = int(peak_idx)
        self.peak_ratio = float(peak_ratio)
        self.peak_accel = float(peak_accel)
        self.kind = str(kind)


def detect_knee_pop_zones(
    side,
    ratios,
    angles_deg,
    angular_accel,
    soft_margin=DEFAULT_SOFT_MARGIN,
    snap_threshold=DEFAULT_SNAP_THRESHOLD,
    snap_max_angle_deg=DEFAULT_SNAP_MAX_ANGLE_DEG,
    min_gap=DEFAULT_ZONE_MERGE_GAP,
    feather_frames=DEFAULT_FEATHER_FRAMES,
):
    """Detect hyperextension and angular-snap knee pop zones for one leg."""
    count = min(len(ratios), len(angles_deg), len(angular_accel))
    if count < 2:
        return ()

    margin = clamp(float(soft_margin), MIN_SOFT_MARGIN, MAX_SOFT_MARGIN)
    ratio_thresh = 1.0 - margin
    snap_thresh = max(MIN_SNAP_THRESHOLD, float(snap_threshold))
    max_angle = float(snap_max_angle_deg)
    merge_gap = max(0, int(min_gap))
    feather = max(0, int(feather_frames))

    hyper_flags = [False] * count
    snap_flags = [False] * count
    for i in range(count):
        if ratios[i] >= ratio_thresh:
            hyper_flags[i] = True
        if angular_accel[i] >= snap_thresh and angles_deg[i] <= max_angle:
            snap_flags[i] = True

    any_flags = [hyper_flags[i] or snap_flags[i] for i in range(count)]
    runs = []
    i = 0
    while i < count:
        if not any_flags[i]:
            i += 1
            continue
        start = i
        while i + 1 < count and any_flags[i + 1]:
            i += 1
        end = i
        if runs and (start - runs[-1][1] - 1) <= merge_gap:
            runs[-1] = (runs[-1][0], end)
        else:
            runs.append((start, end))
        i += 1

    zones = []
    for start, end in runs:
        has_hyper = any(hyper_flags[k] for k in range(start, end + 1))
        has_snap = any(snap_flags[k] for k in range(start, end + 1))
        if has_hyper and has_snap:
            kind = "both"
        elif has_hyper:
            kind = "hyperextension"
        else:
            kind = "snap"

        best_idx = start
        best_score = -1.0
        peak_ratio = ratios[start]
        peak_accel = angular_accel[start]
        for k in range(start, end + 1):
            r_val = float(ratios[k])
            a_val = float(angular_accel[k])
            if r_val > peak_ratio:
                peak_ratio = r_val
            if a_val > peak_accel:
                peak_accel = a_val
            r_score = max(0.0, (r_val - ratio_thresh) / max(margin, 1e-4))
            a_score = max(0.0, a_val / max(snap_thresh, 1e-4))
            score = r_score + 0.5 * a_score
            if score > best_score:
                best_score = score
                best_idx = k

        f_start = max(0, start - feather)
        f_end = min(count - 1, end + feather)
        zones.append(
            KneePopZone(
                side=side,
                start_idx=start,
                end_idx=end,
                feather_start_idx=f_start,
                feather_end_idx=f_end,
                peak_idx=best_idx,
                peak_ratio=peak_ratio,
                peak_accel=peak_accel,
                kind=kind,
            )
        )
    return tuple(zones)


def _chord_for_flexion_angle(l1, l2, angle_deg):
    rad = math.radians(clamp(float(angle_deg), 0.0, 179.9))
    val = l1 * l1 + l2 * l2 + 2.0 * l1 * l2 * math.cos(rad)
    return math.sqrt(max(0.0, val))


def _soft_ik_distance(distance, l_max, soft_margin):
    """C1-smooth exponential Soft-IK compression ceiling (never stretches)."""
    if l_max <= 1e-6:
        return float(distance)
    d = float(distance)
    d_soft = l_max * clamp(float(soft_margin), MIN_SOFT_MARGIN, MAX_SOFT_MARGIN)
    d_start = l_max - d_soft
    if d <= d_start or d_soft <= 1e-6:
        return d
    excess = d - d_start
    return d_start + d_soft * (1.0 - math.exp(-excess / d_soft))


def compute_leg_chord_reductions(
    metrics,
    zones,
    strength,
    soft_margin=DEFAULT_SOFT_MARGIN,
    smooth_radius=3,
):
    """Compute per-frame nonnegative chord shortening ``delta_d[k]`` for one leg.

    Combines exponential Soft-IK ceiling with Gaussian snap-spike angle
    smoothing inside detected pop zones, feathered smoothly across zone edges.
    """
    distances = metrics.get("distances", ())
    angles_deg = metrics.get("angles_deg", ())
    l1 = float(metrics.get("L1", 0.0))
    l2 = float(metrics.get("L2", 0.0))
    l_max = float(metrics.get("L_max", 0.0))
    count = len(distances)
    if count == 0 or l_max <= 1e-6:
        return [0.0] * count

    s = clamp(float(strength), 0.0, 1.0)
    if s <= EPSILON or not zones:
        return [0.0] * count

    # Build smooth zone feather envelope in [0, 1]
    envelope = [0.0] * count
    snap_envelope = [0.0] * count
    for zone in zones:
        for i in range(zone.start_idx, zone.end_idx + 1):
            envelope[i] = 1.0
            if zone.kind in ("snap", "both"):
                snap_envelope[i] = 1.0
        # Left cosine ramp
        left_span = zone.start_idx - zone.feather_start_idx
        if left_span > 0:
            for i in range(zone.feather_start_idx, zone.start_idx):
                u = float(zone.start_idx - i) / float(left_span + 1)
                w = _cosine_falloff(u)
                if w > envelope[i]:
                    envelope[i] = w
                if zone.kind in ("snap", "both") and w > snap_envelope[i]:
                    snap_envelope[i] = w
        # Right cosine ramp
        right_span = zone.feather_end_idx - zone.end_idx
        if right_span > 0:
            for i in range(zone.end_idx + 1, zone.feather_end_idx + 1):
                u = float(i - zone.end_idx) / float(right_span + 1)
                w = _cosine_falloff(u)
                if w > envelope[i]:
                    envelope[i] = w
                if zone.kind in ("snap", "both") and w > snap_envelope[i]:
                    snap_envelope[i] = w

    # Precompute Gaussian-smoothed flexion angles for snap spikes
    has_snap_zones = any(z.kind in ("snap", "both") for z in zones)
    smoothed_angles = (
        _gaussian_smooth_1d(angles_deg, radius=max(2, int(smooth_radius)))
        if has_snap_zones
        else None
    )

    deltas = [0.0] * count
    for i in range(count):
        w = envelope[i]
        if w <= 1e-6:
            continue
        d_orig = float(distances[i])
        d_target = _soft_ik_distance(d_orig, l_max, soft_margin)

        if smoothed_angles is not None and snap_envelope[i] > 1e-6:
            # Never straighten the leg MORE than original; only soften into a gentler bend
            phi_smooth = max(float(angles_deg[i]), float(smoothed_angles[i]))
            d_snap = _chord_for_flexion_angle(l1, l2, phi_smooth)
            if d_snap < d_target:
                # Blend snap reduction using snap_envelope
                d_target = d_target + snap_envelope[i] * (d_snap - d_target)

        reduction = max(0.0, d_orig - d_target)
        deltas[i] = s * w * reduction
    return deltas


def _hips_world_delta_for_leg(hip_pos, ankle_pos, reduction):
    """Compute world-space Hips displacement to shorten hip-ankle chord by ``reduction``.

    Prefers pure vertical drop (``-Y``) for standing/walking/running stances so
    horizontal root trajectory (XZ) stays untouched.  Smoothly falls back toward
    the hip-to-ankle unit vector when the leg is nearly horizontal.
    """
    if reduction <= 1e-7:
        return (0.0, 0.0, 0.0)

    v = _vec_sub(hip_pos, ankle_pos)  # Vector from ankle up to hip
    d = _vec_len(v)
    if d <= 1e-6:
        return (0.0, 0.0, 0.0)

    d_new = max(1e-4, d - float(reduction))
    u_to_ankle = _vec_scale(v, -1.0 / d)  # Unit vector from hip toward ankle
    along_delta = _vec_scale(u_to_ankle, float(reduction))

    horiz_sq = v[0] * v[0] + v[2] * v[2]
    d_new_sq = d_new * d_new
    vertical_ratio = v[1] / d  # ~1.0 when hip directly above ankle

    if v[1] > 1e-4 and d_new_sq > horiz_sq and vertical_ratio > 0.35:
        new_vy = math.sqrt(d_new_sq - horiz_sq)
        drop_y = max(0.0, v[1] - new_vy)
        # Guard against excessive vertical leverage at shallow leg angles
        max_drop = float(reduction) * 2.5
        if drop_y <= max_drop:
            vert_delta = (0.0, -drop_y, 0.0)
            blend = _smoothstep(0.35, 0.60, vertical_ratio)
            return (
                along_delta[0] * (1.0 - blend) + vert_delta[0] * blend,
                along_delta[1] * (1.0 - blend) + vert_delta[1] * blend,
                along_delta[2] * (1.0 - blend) + vert_delta[2] * blend,
            )

    return along_delta


def _combine_hips_deltas(delta_left, delta_right):
    """Combine Left and Right leg Hips deltas safely via dominant/envelope rule.

    Vertical drops combine via ``min(dy_L, dy_R)`` (deepest negative drop) so
    fixing one leg never pulls the Hips upward and over-extends the other leg.
    Horizontal components (from near-horizontal fallback) pick the larger
    magnitude or average when aligned.
    """
    mag_l = _vec_len(delta_left)
    mag_r = _vec_len(delta_right)
    if mag_l <= 1e-7:
        return delta_right
    if mag_r <= 1e-7:
        return delta_left

    # Vertical: take the larger downward drop (more negative Y)
    if delta_left[1] <= 0.0 and delta_right[1] <= 0.0:
        dy = min(delta_left[1], delta_right[1])
    else:
        dy = delta_left[1] if abs(delta_left[1]) >= abs(delta_right[1]) else delta_right[1]

    # Horizontal XZ: combine non-opposing components cleanly
    dx = (
        delta_left[0]
        if abs(delta_left[0]) >= abs(delta_right[0])
        else delta_right[0]
    )
    dz = (
        delta_left[2]
        if abs(delta_left[2]) >= abs(delta_right[2])
        else delta_right[2]
    )
    return (dx, dy, dz)


def solve_knee_pop_deltas(
    leg_samples,
    zones_by_side,
    strength,
    soft_margin=DEFAULT_SOFT_MARGIN,
    target_mode="auto",
    side_filter="both",
    smooth_radius=3,
):
    """Compute world-space translation deltas for Hips and L/R Ankle effectors.

    Parameters
    ----------
    leg_samples : dict[str, dict]
        Per-side dict containing ``hip_positions``, ``ankle_positions``,
        ``metrics``, and ``grounded``.
    zones_by_side : dict[str, tuple[KneePopZone, ...]]
        Detected zones per side.
    strength : float
        Slider strength in ``[0.0, 1.0]``.
    soft_margin : float
        Soft-IK margin fraction in ``[0.01, 0.12]``.
    target_mode : str
        One of ``"auto"``, ``"hips"``, ``"foot"``, ``"both"``.
    side_filter : str
        One of ``"both"``, ``"left"``, ``"right"``.

    Returns
    -------
    tuple[list[tuple[float, float, float]], dict[str, list[tuple[float, float, float]]]]
        ``(hips_world_deltas, foot_world_deltas_by_side)``
    """
    active_sides = (
        SIDES if side_filter == "both" else (str(side_filter),)
    )
    frame_count = 0
    for side in SIDES:
        data = leg_samples.get(side)
        if data and data.get("hip_positions"):
            frame_count = max(frame_count, len(data["hip_positions"]))

    zero_vec = (0.0, 0.0, 0.0)
    hips_per_side = {
        side: [zero_vec] * frame_count for side in SIDES
    }
    foot_deltas = {
        side: [zero_vec] * frame_count for side in SIDES
    }
    if frame_count == 0 or clamp(float(strength), 0.0, 1.0) <= EPSILON:
        return [zero_vec] * frame_count, foot_deltas

    mode = str(target_mode or "auto").lower()
    if mode not in TARGET_MODES:
        mode = "auto"

    for side in active_sides:
        data = leg_samples.get(side)
        if not data:
            continue
        zones = zones_by_side.get(side, ())
        if not zones:
            continue
        hip_pos_arr = data["hip_positions"]
        ankle_pos_arr = data["ankle_positions"]
        metrics = data["metrics"]
        grounded = data.get("grounded") or (1.0,) * len(hip_pos_arr)

        reductions = compute_leg_chord_reductions(
            metrics,
            zones,
            strength=strength,
            soft_margin=soft_margin,
            smooth_radius=smooth_radius,
        )

        n = min(frame_count, len(hip_pos_arr), len(ankle_pos_arr), len(reductions))
        for i in range(n):
            red = reductions[i]
            if red <= 1e-7:
                continue
            if mode == "hips":
                hips_share = 1.0
            elif mode == "foot":
                hips_share = 0.0
            elif mode == "both":
                hips_share = 0.5
            else:
                hips_share = clamp(float(grounded[i]), 0.0, 1.0)

            foot_share = 1.0 - hips_share
            h_pos = hip_pos_arr[i]
            a_pos = ankle_pos_arr[i]

            if hips_share > 1e-6:
                hips_per_side[side][i] = _hips_world_delta_for_leg(
                    h_pos,
                    a_pos,
                    red * hips_share,
                )

            if foot_share > 1e-6:
                chord = _vec_sub(a_pos, h_pos)
                d = _vec_len(chord)
                if d > 1e-6:
                    # Move ankle toward hip along -u
                    scale = -(red * foot_share) / d
                    foot_deltas[side][i] = _vec_scale(chord, scale)

    hips_combined = [
        _combine_hips_deltas(hips_per_side["left"][i], hips_per_side["right"][i])
        for i in range(frame_count)
    ]
    return hips_combined, foot_deltas


# ---------------------------------------------------------------------------
# MotionBuilder SDK Character / Control Rig Discovery & FCurve Mutation
# ---------------------------------------------------------------------------


def _same_component(left, right):
    if left is None or right is None:
        return False
    if left is right:
        return True
    try:
        if left == right:
            return True
    except Exception:
        pass
    try:
        l_name = str(getattr(left, "LongName", "") or getattr(left, "Name", ""))
        r_name = str(getattr(right, "LongName", "") or getattr(right, "Name", ""))
        return bool(l_name and l_name == r_name)
    except Exception:
        return False


def _enum_member(sdk, enum_name, member_name):
    try:
        return getattr(getattr(sdk, enum_name), member_name)
    except Exception:
        return None


def _get_effector_model(character, sdk, effector_name):
    eid = _enum_member(sdk, "FBEffectorId", effector_name)
    if eid is None:
        return None
    default_set = _enum_member(sdk, "FBEffectorSetID", "kFBEffectorSetDefault")
    if default_set is not None:
        try:
            model = character.GetEffectorModel(eid, default_set)
            if model is not None:
                return model
        except Exception:
            pass
    try:
        return character.GetEffectorModel(eid)
    except Exception:
        return None


def _get_leg_bone_model(character, sdk, node_name):
    nid = _enum_member(sdk, "FBBodyNodeId", node_name)
    if nid is None:
        return None
    try:
        model = character.GetModel(nid)
        if model is not None:
            return model
    except Exception:
        pass
    try:
        return character.GetCtrlRigModel(nid)
    except Exception:
        return None


def _character_owns_model(character, sdk, model):
    """Return ``(owns_bool, side_hint)`` where ``side_hint`` is left/right/None."""
    if character is None or model is None:
        return False, None

    # Check leg effectors first for side hint
    for side, names in (
        ("left", LEFT_LEG_EFFECTOR_NAMES),
        ("right", RIGHT_LEG_EFFECTOR_NAMES),
    ):
        for ename in names:
            eff = _get_effector_model(character, sdk, ename)
            if _same_component(eff, model):
                return True, side

    # Check leg skeleton/ctrl bones for side hint
    for side, names in (
        ("left", LEFT_LEG_NODE_NAMES),
        ("right", RIGHT_LEG_NODE_NAMES),
    ):
        for nname in names:
            nid = _enum_member(sdk, "FBBodyNodeId", nname)
            if nid is None:
                continue
            for getter_name in ("GetModel", "GetCtrlRigModel"):
                getter = getattr(character, getter_name, None)
                if not callable(getter):
                    continue
                try:
                    node_model = getter(nid)
                except Exception:
                    node_model = None
                if _same_component(node_model, model):
                    return True, side

    # Check Hips and other common effectors
    for ename in (
        "kFBHipsEffectorId",
        "kFBChestOriginEffectorId",
        "kFBChestEndEffectorId",
        "kFBHeadEffectorId",
        "kFBLeftWristEffectorId",
        "kFBRightWristEffectorId",
        "kFBLeftElbowEffectorId",
        "kFBRightElbowEffectorId",
    ):
        if _same_component(_get_effector_model(character, sdk, ename), model):
            return True, None

    # Check Hips skeleton node
    hips_nid = _enum_member(sdk, "FBBodyNodeId", "kFBHipsNodeId")
    if hips_nid is not None:
        for getter_name in ("GetModel", "GetCtrlRigModel"):
            getter = getattr(character, getter_name, None)
            if callable(getter):
                try:
                    if _same_component(getter(hips_nid), model):
                        return True, None
                except Exception:
                    pass
    return False, None


def _character_has_usable_rig(character, sdk):
    if character is None:
        return False
    hips_eff = _get_effector_model(character, sdk, "kFBHipsEffectorId")
    l_ankle_eff = _get_effector_model(character, sdk, "kFBLeftAnkleEffectorId")
    r_ankle_eff = _get_effector_model(character, sdk, "kFBRightAnkleEffectorId")
    if hips_eff is None and l_ankle_eff is None and r_ankle_eff is None:
        return False
    # Need at least one full 3-joint leg chain
    for hip_n, knee_n, ankle_n in (
        ("kFBLeftHipNodeId", "kFBLeftKneeNodeId", "kFBLeftAnkleNodeId"),
        ("kFBRightHipNodeId", "kFBRightKneeNodeId", "kFBRightAnkleNodeId"),
    ):
        if (
            _get_leg_bone_model(character, sdk, hip_n) is not None
            and _get_leg_bone_model(character, sdk, knee_n) is not None
            and _get_leg_bone_model(character, sdk, ankle_n) is not None
        ):
            return True
    return False


def _resolve_character_and_side(context):
    """Find the target ``FBCharacter`` and initial ``side_filter`` from selection."""
    try:
        import pyfbsdk as sdk
    except Exception:
        return None, "both", None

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
        return None, "both", sdk

    selected_models = _discover_target_models(context)
    if selected_models:
        for char in characters:
            matched_any = False
            sides_found = set()
            non_side_selected = False
            for model in selected_models:
                owns, side_hint = _character_owns_model(char, sdk, model)
                if owns:
                    matched_any = True
                    if side_hint is not None:
                        sides_found.add(side_hint)
                    else:
                        non_side_selected = True
            if matched_any and _character_has_usable_rig(char, sdk):
                if len(sides_found) == 1 and not non_side_selected:
                    return char, next(iter(sides_found)), sdk
                return char, "both", sdk

    # Fallback: CurrentCharacter, then first character with usable rig
    if current_char is not None and _character_has_usable_rig(current_char, sdk):
        return current_char, "both", sdk
    for char in characters:
        if _character_has_usable_rig(char, sdk):
            return char, "both", sdk
    return None, "both", sdk


def _capture_effector_translation_curves(context, model, layer, is_override):
    """Capture ``Lcl Translation`` axis curves (supporting >= 1 key or static)."""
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

    if not was_animated:
        # Avoid touching unkeyed Override properties; skip unkeyed effectors cleanly.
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
            key_count = len(curve.Keys)
        except Exception:
            key_count = 0
        if key_count < 1:
            continue
        captured[axis] = CapturedAxisCurve(
            prop,
            subnode,
            curve,
            "translation",
            axis,
        )
    return captured


def _evaluate_curve_at_ticks(curve, t_ticks, fallback=0.0):
    try:
        from pyfbsdk import FBTime

        return float(curve.Evaluate(FBTime(int(t_ticks))))
    except Exception:
        pass
    try:
        return float(curve.Evaluate(int(t_ticks)))
    except Exception:
        return float(fallback)


def _resolve_analysis_time_range(context, effector_curves_list, frame_ticks):
    """Resolve ``(start_ticks, end_ticks, scoped_to_selection)``.

    Uses selected FCurve keys (if ``>= 2`` keys span ``t_hi > t_lo``),
    otherwise the active transport / take playback range, falling back to
    effector curve bounds.
    """
    selected_times = []
    # Check displayed FCurves first for explicit user key selection
    try:
        records = displayed_curve_records(context)
    except Exception:
        records = ()
    for record in records:
        curve = getattr(record, "curve", None)
        if curve is None:
            continue
        try:
            for idx, key in enumerate(curve.Keys):
                if bool(getattr(key, "Selected", False)):
                    try:
                        selected_times.append(int(curve.KeyGetTime(idx).Get()))
                    except Exception:
                        selected_times.append(int(key.Time.Get()))
        except Exception:
            pass

    for curves_dict in effector_curves_list:
        for cap in curves_dict.values():
            for idx in cap.selected_indices:
                selected_times.append(int(cap.times[idx]))

    if len(selected_times) >= 2:
        lo = min(selected_times)
        hi = max(selected_times)
        if hi > lo:
            return (lo, hi, True)

    # Active Take LocalTimeSpan
    take = getattr(context, "current_take", None)
    if take is not None:
        try:
            span = take.LocalTimeSpan
            start = int(span.GetStart().Get())
            stop = int(span.GetStop().Get())
            if stop > start:
                return (start, stop, False)
        except Exception:
            pass

    transport = _transport_range_ticks(context)
    if transport is not None:
        return (int(transport[0]), int(transport[1]), False)

    all_times = []
    for curves_dict in effector_curves_list:
        for cap in curves_dict.values():
            if cap.times:
                all_times.append(int(cap.times[0]))
                all_times.append(int(cap.times[-1]))
    if len(all_times) >= 2:
        lo = min(all_times)
        hi = max(all_times)
        if hi > lo:
            return (lo, hi, False)

    return (0, int(frame_ticks), False)


def _estimate_fps(context, frame_ticks):
    try:
        from pyfbsdk import FBTime

        one_sec = float(FBTime(0, 0, 1, 0).Get())
        if one_sec > 0.0 and frame_ticks > 0:
            return max(1.0, one_sec / float(frame_ticks))
    except Exception:
        pass
    try:
        player = getattr(context, "player_control", None)
        if player is not None and hasattr(player, "GetTransportFpsValue"):
            val = float(player.GetTransportFpsValue())
            if val > 0.0:
                return val
    except Exception:
        pass
    return 30.0


class EffectorCurveBundle(object):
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


class KneePopTarget(object):
    """Immutable snapshot of a character's leg biomechanics and editable effectors."""

    def __init__(
        self,
        character,
        frame_times,
        frame_ticks,
        fps,
        hips_bundle,
        foot_bundles,
        leg_samples,
        default_side_filter="both",
        scoped_to_selection=False,
    ):
        self.character = character
        self.frame_times = tuple(int(t) for t in frame_times)
        self.frame_ticks = int(frame_ticks)
        self.fps = float(fps)
        self.hips_bundle = hips_bundle
        self.foot_bundles = dict(foot_bundles or {})
        self.leg_samples = dict(leg_samples or {})
        self.default_side_filter = str(default_side_filter or "both")
        self.scoped_to_selection = bool(scoped_to_selection)

    def all_bundles(self):
        bundles = []
        if self.hips_bundle is not None:
            bundles.append(self.hips_bundle)
        for side in SIDES:
            bundle = self.foot_bundles.get(side)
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


def capture_knee_pop_target(context):
    """Resolve character, capture effector snapshots, and sample leg geometry once."""
    character, side_filter, sdk = _resolve_character_and_side(context)
    if character is None or sdk is None:
        return None

    frame_ticks = max(1, int(frame_ticks_for_context(context)))
    fps = _estimate_fps(context, frame_ticks)
    layer = getattr(context, "animation_layer", None)
    is_override = _is_active_override_layer(context)

    hips_eff = _get_effector_model(character, sdk, "kFBHipsEffectorId")
    ankle_effs = {
        "left": _get_effector_model(character, sdk, "kFBLeftAnkleEffectorId"),
        "right": _get_effector_model(character, sdk, "kFBRightAnkleEffectorId"),
    }
    leg_bones = {}
    for side, (hip_n, knee_n, ankle_n) in (
        ("left", ("kFBLeftHipNodeId", "kFBLeftKneeNodeId", "kFBLeftAnkleNodeId")),
        ("right", ("kFBRightHipNodeId", "kFBRightKneeNodeId", "kFBRightAnkleNodeId")),
    ):
        hb = _get_leg_bone_model(character, sdk, hip_n)
        kb = _get_leg_bone_model(character, sdk, knee_n)
        ab = _get_leg_bone_model(character, sdk, ankle_n)
        if hb is not None and kb is not None and ab is not None:
            leg_bones[side] = (hb, kb, ab)

    if not leg_bones:
        return None

    hips_curves = _capture_effector_translation_curves(
        context,
        hips_eff,
        layer,
        is_override,
    )
    foot_curves = {
        side: _capture_effector_translation_curves(
            context,
            ankle_effs.get(side),
            layer,
            is_override,
        )
        for side in SIDES
    }
    if not hips_curves and not any(foot_curves.values()):
        return None

    hips_bundle = (
        EffectorCurveBundle("hips", hips_eff, hips_curves)
        if hips_eff is not None and hips_curves
        else None
    )
    foot_bundles = {
        side: EffectorCurveBundle("foot_%s" % side, ankle_effs[side], foot_curves[side])
        for side in SIDES
        if ankle_effs.get(side) is not None and foot_curves.get(side)
    }

    range_start, range_end, scoped_sel = _resolve_analysis_time_range(
        context,
        [hips_curves, foot_curves["left"], foot_curves["right"]],
        frame_ticks,
    )
    if range_end <= range_start:
        return None

    # Build integer frame grid spanning [range_start, range_end]
    frame_times = []
    t = int(range_start)
    while t <= int(range_end) and len(frame_times) < MAX_SAMPLE_FRAMES:
        frame_times.append(t)
        t += frame_ticks
    if frame_times and frame_times[-1] < int(range_end) and len(frame_times) < MAX_SAMPLE_FRAMES:
        frame_times.append(int(range_end))
    if len(frame_times) < 2:
        return None

    player = getattr(context, "player_control", None)
    scene = getattr(context, "scene", None)
    system = getattr(context, "system", None)
    if player is None or scene is None:
        return None

    # Pre-evaluate immutable original curve values at each sampled frame
    all_bundles = []
    if hips_bundle is not None:
        all_bundles.append(hips_bundle)
    for side in SIDES:
        if side in foot_bundles:
            all_bundles.append(foot_bundles[side])

    for bundle in all_bundles:
        fallback_vec = _vec3_from_prop(bundle.model, "Translation")
        for axis_idx, axis in enumerate(AXIS_ORDER):
            cap = bundle.translation_curves.get(axis)
            if cap is not None:
                bundle.orig_local_samples[axis] = [
                    _evaluate_curve_at_ticks(
                        cap.curve,
                        t_ticks,
                        fallback=cap.sample_at(t_ticks),
                    )
                    for t_ticks in frame_times
                ]
            else:
                bundle.orig_local_samples[axis] = [
                    float(fallback_vec[axis_idx]) for _ in frame_times
                ]

    # Single timeline evaluation pass to collect 3D world bone positions & parent inverses
    raw_positions = {
        side: {"hip": [], "knee": [], "ankle": []}
        for side in leg_bones
    }
    bundle_parents = {
        bundle: _model_parent(bundle.model, scene)
        for bundle in all_bundles
    }

    FBTime = getattr(sdk, "FBTime", None)
    saved_time = getattr(system, "LocalTime", None) if system is not None else None
    try:
        for t_ticks in frame_times:
            fb_t = FBTime(int(t_ticks)) if FBTime is not None else int(t_ticks)
            player.Goto(fb_t)
            scene.Evaluate()

            for side, (hb, kb, ab) in leg_bones.items():
                _, hp = _read_world_mat3_and_pos(hb)
                _, kp = _read_world_mat3_and_pos(kb)
                _, ap = _read_world_mat3_and_pos(ab)
                raw_positions[side]["hip"].append(hp or (0.0, 0.0, 0.0))
                raw_positions[side]["knee"].append(kp or (0.0, 0.0, 0.0))
                raw_positions[side]["ankle"].append(ap or (0.0, 0.0, 0.0))

            for bundle in all_bundles:
                parent = bundle_parents[bundle]
                if parent is not None:
                    p_mat3, _ = _read_world_mat3_and_pos(parent)
                    p_inv = _mat3_inverse(p_mat3) if p_mat3 is not None else IDENTITY_MAT3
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

    leg_samples = {}
    for side, pos_dict in raw_positions.items():
        metrics = compute_knee_metrics(
            pos_dict["hip"],
            pos_dict["knee"],
            pos_dict["ankle"],
            fps=fps,
        )
        grounded = compute_grounded_weights(pos_dict["ankle"], fps=fps)
        leg_samples[side] = {
            "hip_positions": tuple(pos_dict["hip"]),
            "knee_positions": tuple(pos_dict["knee"]),
            "ankle_positions": tuple(pos_dict["ankle"]),
            "metrics": metrics,
            "grounded": grounded,
        }

    return KneePopTarget(
        character=character,
        frame_times=frame_times,
        frame_ticks=frame_ticks,
        fps=fps,
        hips_bundle=hips_bundle,
        foot_bundles=foot_bundles,
        leg_samples=leg_samples,
        default_side_filter=side_filter,
        scoped_to_selection=scoped_sel,
    )


def _find_curve_key_index_at_time(curve, t_ticks):
    """Locate exact key index at ``t_ticks`` via binary search, or ``-1``."""
    try:
        keys = curve.Keys
        count = len(keys)
    except Exception:
        return -1
    if count <= 0:
        return -1

    lo = 0
    hi = count - 1
    target = int(t_ticks)
    while lo <= hi:
        mid = (lo + hi) // 2
        try:
            k_time = int(curve.KeyGetTime(mid).Get())
        except Exception:
            try:
                k_time = int(keys[mid].Time.Get())
            except Exception:
                return -1
        if k_time == target:
            return mid
        if k_time < target:
            lo = mid + 1
        else:
            hi = mid - 1
    return -1


def _make_fbtime(t_ticks):
    try:
        from pyfbsdk import FBTime

        return FBTime(int(t_ticks))
    except Exception:
        return int(t_ticks)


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
        return int(idx) if idx is not None else _find_curve_key_index_at_time(curve, t_ticks)
    except Exception:
        return -1


def _set_auto_cubic_key(curve, idx):
    try:
        from pyfbsdk import FBInterpolation

        cubic_interp = getattr(FBInterpolation, "kFBInterpolationCubic", None)
    except Exception:
        cubic_interp = None
    tm_enum = _tangent_mode_enums()
    auto_mode = (
        getattr(tm_enum, "kFBTangentModeAuto", None)
        if tm_enum is not None
        else None
    )
    try:
        key_obj = curve.Keys[idx]
        if cubic_interp is not None:
            key_obj.Interpolation = cubic_interp
        if auto_mode is not None:
            key_obj.TangentMode = auto_mode
    except Exception:
        pass


def _restore_captured_curve(cap, inserted_times):
    """Losslessly remove inserted keys and restore exact original keys & tangents."""
    curve = cap.curve
    edit_token = _begin_curve_edit(curve)
    try:
        # 1. Remove any keys inserted during preview (in descending time order)
        for t_ticks in sorted(inserted_times, reverse=True):
            idx = _find_curve_key_index_at_time(curve, t_ticks)
            if idx >= 0:
                _delete_curve_key_index(curve, idx)

        # 2. Restore original key values, selection, tangents, weight modes, TCB
        for idx, snap in enumerate(cap.keys):
            try:
                key_obj = curve.Keys[idx]
            except Exception:
                continue
            try:
                key_obj.Value = float(snap.original_value)
            except Exception:
                pass
            try:
                key_obj.Selected = bool(snap.original_selected)
            except Exception:
                pass
            tangent = cap.tangents.get(idx)
            if tangent is not None:
                try:
                    tangent.restore(curve, idx)
                except Exception:
                    pass
            w_mode = cap.original_weight_modes[idx]
            if w_mode is not None:
                try:
                    curve.KeySetTangentWeightMode(idx, w_mode)
                except Exception:
                    pass
            tcb = cap.original_curve_tcb[idx]
            for setter_name, tcb_val in zip(
                ("KeySetTCBTension", "KeySetTCBContinuity", "KeySetTCBBias"),
                tcb,
            ):
                if tcb_val is not None:
                    try:
                        getattr(curve, setter_name)(idx, float(tcb_val))
                    except Exception:
                        pass
    finally:
        _end_curve_edit(curve, edit_token)
    inserted_times.clear()


class KneePopMutationService(object):
    """Stateful, lossless FCurve mutation engine for ``KneePopStrategy``."""

    def __init__(self, target):
        self.target = target
        self._inserted_times = {}  # id(cap) -> set[int]
        self._dirty_caps = set()
        self._cached_detect_sig = None
        self.zones_by_side = {"left": (), "right": ()}
        self.last_zone_count = 0
        self.last_affected_keys = 0
        self._last_modified_points = []  # (t_ticks, new_val) for FCurve overlay

    def detect(
        self,
        soft_margin=DEFAULT_SOFT_MARGIN,
        snap_threshold=DEFAULT_SNAP_THRESHOLD,
        feather_frames=DEFAULT_FEATHER_FRAMES,
        side_filter="both",
    ):
        sig = (
            round(float(soft_margin), 5),
            round(float(snap_threshold), 4),
            int(feather_frames),
            str(side_filter or "both"),
        )
        if sig == self._cached_detect_sig:
            return self.zones_by_side

        active_sides = SIDES if side_filter == "both" else (str(side_filter),)
        zones_by_side = {"left": (), "right": ()}
        total = 0
        for side in active_sides:
            data = self.target.leg_samples.get(side)
            if not data:
                continue
            metrics = data["metrics"]
            zones = detect_knee_pop_zones(
                side=side,
                ratios=metrics["ratios"],
                angles_deg=metrics["angles_deg"],
                angular_accel=metrics["angular_accel"],
                soft_margin=soft_margin,
                snap_threshold=snap_threshold,
                feather_frames=feather_frames,
            )
            zones_by_side[side] = zones
            total += len(zones)

        self.zones_by_side = zones_by_side
        self.last_zone_count = total
        self._cached_detect_sig = sig
        return zones_by_side

    def pop_peak_times(self):
        """Return sorted unique tick timestamps of all detected pop peaks."""
        frame_times = self.target.frame_times
        peaks = set()
        for side in SIDES:
            for zone in self.zones_by_side.get(side, ()):
                if 0 <= zone.peak_idx < len(frame_times):
                    peaks.add(int(frame_times[zone.peak_idx]))
        return tuple(sorted(peaks))

    def active_zone_time_spans(self):
        """Return ``((t0, t1), ...)`` spans of detected pop zones for FCurves HUD."""
        frame_times = self.target.frame_times
        spans = []
        for side in SIDES:
            for zone in self.zones_by_side.get(side, ()):
                if 0 <= zone.start_idx < len(frame_times) and 0 <= zone.end_idx < len(frame_times):
                    t0 = frame_times[zone.start_idx]
                    t1 = frame_times[zone.end_idx]
                    if t1 <= t0:
                        half = max(1, self.target.frame_ticks // 2)
                        t0 -= half
                        t1 += half
                    spans.append((int(t0), int(t1)))
        return tuple(spans)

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
        """Restore every modified effector curve to its exact starting snapshot."""
        self._restore_dirty_curves()
        self.last_affected_keys = 0
        self._last_modified_points = []

    def _apply_world_deltas_to_bundle(self, bundle, world_deltas):
        if bundle is None:
            return 0
        frame_times = self.target.frame_times
        count = min(len(frame_times), len(world_deltas))
        if count <= 0:
            return 0

        # Precompute local deltas per axis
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

            orig_samples = bundle.orig_local_samples[axis]
            orig_key_map = bundle.time_to_orig_key_index[axis]
            inserted = self._inserted_times.setdefault(id(cap), set())
            curve = cap.curve
            self._dirty_caps.add(cap)

            edit_token = _begin_curve_edit(curve)
            try:
                for i in non_zero_indices:
                    delta = axis_deltas[i]
                    if abs(delta) <= 1e-5:
                        continue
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
            finally:
                _end_curve_edit(curve, edit_token)
        return modified_keys

    def apply(
        self,
        strength,
        soft_margin=DEFAULT_SOFT_MARGIN,
        snap_threshold=DEFAULT_SNAP_THRESHOLD,
        feather_frames=DEFAULT_FEATHER_FRAMES,
        target_mode="auto",
        side_filter="both",
    ):
        """Recompute pop zones and apply softened effector deltas losslessly."""
        self.detect(
            soft_margin=soft_margin,
            snap_threshold=snap_threshold,
            feather_frames=feather_frames,
            side_filter=side_filter,
        )

        # Always start from exact clean snapshot so mode/strength/margin changes never accumulate drift or stale keys
        was_dirty = bool(self._dirty_caps)
        self._restore_dirty_curves()
        self._last_modified_points = []
        self.last_affected_keys = 0

        s = clamp(float(strength), 0.0, 1.0)
        if s <= EPSILON or self.last_zone_count == 0:
            return was_dirty

        smooth_radius = max(2, int(round(3.0 * (self.target.fps / 30.0))))
        hips_deltas, foot_deltas = solve_knee_pop_deltas(
            self.target.leg_samples,
            self.zones_by_side,
            strength=s,
            soft_margin=soft_margin,
            target_mode=target_mode,
            side_filter=side_filter,
            smooth_radius=min(smooth_radius, 8),
        )

        affected = 0
        affected += self._apply_world_deltas_to_bundle(
            self.target.hips_bundle,
            hips_deltas,
        )
        for side in SIDES:
            affected += self._apply_world_deltas_to_bundle(
                self.target.foot_bundles.get(side),
                foot_deltas.get(side, ()),
            )
        self.last_affected_keys = affected
        return affected > 0 or was_dirty
