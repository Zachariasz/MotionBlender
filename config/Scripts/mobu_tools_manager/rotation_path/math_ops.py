"""Pure 3D rotation path geometry, SO(3) orthonormalization, and heatmap math."""

from __future__ import absolute_import

import math


EPSILON = 1e-8
DEFAULT_BONE_LENGTH = 15.0
MIN_BONE_LENGTH = 2.0
DEFAULT_SPEED_MAX_DEG = 15.0
DEFAULT_GLITCH_THRESHOLD_DEG = 8.0

IDENTITY_MAT3 = (
    (1.0, 0.0, 0.0),
    (0.0, 1.0, 0.0),
    (0.0, 0.0, 1.0),
)

AXIS_VECTORS = {
    "x": (1.0, 0.0, 0.0),
    "y": (0.0, 1.0, 0.0),
    "z": (0.0, 0.0, 1.0),
    "-x": (-1.0, 0.0, 0.0),
    "-y": (0.0, -1.0, 0.0),
    "-z": (0.0, 0.0, -1.0),
}

TRACK_PALETTE = (
    (80, 215, 255, 235),   # Cyan
    (255, 165, 80, 235),   # Amber
    (165, 140, 255, 235),  # Violet
    (95, 235, 165, 235),   # Mint
    (255, 130, 185, 235),  # Rose
    (225, 215, 110, 235),  # Sand
)


def clamp(value, lo, hi):
    if value < lo:
        return lo
    if value > hi:
        return hi
    return value


def vec_add(a, b):
    return (a[0] + b[0], a[1] + b[1], a[2] + b[2])


def vec_sub(a, b):
    return (a[0] - b[0], a[1] - b[1], a[2] - b[2])


def vec_scale(v, scalar):
    s = float(scalar)
    return (v[0] * s, v[1] * s, v[2] * s)


def vec_dot(a, b):
    return a[0] * b[0] + a[1] * b[1] + a[2] * b[2]


def vec_cross(a, b):
    return (
        a[1] * b[2] - a[2] * b[1],
        a[2] * b[0] - a[0] * b[2],
        a[0] * b[1] - a[1] * b[0],
    )


def vec_len(v):
    return math.sqrt(max(0.0, vec_dot(v, v)))


def vec_norm(v, fallback=(1.0, 0.0, 0.0)):
    mag = vec_len(v)
    if mag <= EPSILON:
        return tuple(float(c) for c in fallback)
    inv = 1.0 / mag
    return (v[0] * inv, v[1] * inv, v[2] * inv)


def mat3_mul_vec(m, v):
    return (
        m[0][0] * v[0] + m[0][1] * v[1] + m[0][2] * v[2],
        m[1][0] * v[0] + m[1][1] * v[1] + m[1][2] * v[2],
        m[2][0] * v[0] + m[2][1] * v[1] + m[2][2] * v[2],
    )


def mat3_transpose(m):
    return (
        (m[0][0], m[1][0], m[2][0]),
        (m[0][1], m[1][1], m[2][1]),
        (m[0][2], m[1][2], m[2][2]),
    )


def mat3_mul(a, b):
    return (
        (
            a[0][0] * b[0][0] + a[0][1] * b[1][0] + a[0][2] * b[2][0],
            a[0][0] * b[0][1] + a[0][1] * b[1][1] + a[0][2] * b[2][1],
            a[0][0] * b[0][2] + a[0][1] * b[1][2] + a[0][2] * b[2][2],
        ),
        (
            a[1][0] * b[0][0] + a[1][1] * b[1][0] + a[1][2] * b[2][0],
            a[1][0] * b[0][1] + a[1][1] * b[1][1] + a[1][2] * b[2][1],
            a[1][0] * b[0][2] + a[1][1] * b[1][2] + a[1][2] * b[2][2],
        ),
        (
            a[2][0] * b[0][0] + a[2][1] * b[1][0] + a[2][2] * b[2][0],
            a[2][0] * b[0][1] + a[2][1] * b[1][1] + a[2][2] * b[2][1],
            a[2][0] * b[0][2] + a[2][1] * b[1][2] + a[2][2] * b[2][2],
        ),
    )


def orthonormalize_mat3(mat3):
    """Extract a clean right-handed rotation matrix in SO(3) from a 3x3 matrix.

    Columns correspond to local X, Y, Z axes in world space (matching
    ``contact_lock._fbmatrix_to_mat3_and_pos``).
    """
    if mat3 is None:
        return IDENTITY_MAT3
    try:
        col_x = (float(mat3[0][0]), float(mat3[1][0]), float(mat3[2][0]))
        col_y = (float(mat3[0][1]), float(mat3[1][1]), float(mat3[2][1]))
        col_z = (float(mat3[0][2]), float(mat3[1][2]), float(mat3[2][2]))
    except (TypeError, ValueError, IndexError):
        return IDENTITY_MAT3

    if vec_len(col_x) <= EPSILON:
        return IDENTITY_MAT3
    ux = vec_norm(col_x, (1.0, 0.0, 0.0))

    proj_y = vec_sub(col_y, vec_scale(ux, vec_dot(col_y, ux)))
    if vec_len(proj_y) <= EPSILON:
        # Degenerate Y column: choose a stable perpendicular vector.
        ref = (0.0, 1.0, 0.0) if abs(ux[1]) < 0.9 else (0.0, 0.0, 1.0)
        proj_y = vec_sub(ref, vec_scale(ux, vec_dot(ref, ux)))
    uy = vec_norm(proj_y, (0.0, 1.0, 0.0))

    uz = vec_norm(vec_cross(ux, uy), (0.0, 0.0, 1.0))
    # Preserve right-handed SO(3) basis even if input had negative scale.
    if vec_dot(uz, col_z) < 0.0:
        # Flip uy instead of creating a reflection (det = +1).
        uy = vec_scale(uy, -1.0)
        uz = vec_scale(uz, -1.0)

    return (
        (ux[0], uy[0], uz[0]),
        (ux[1], uy[1], uz[1]),
        (ux[2], uy[2], uz[2]),
    )


def choose_perpendicular_axis(aim_vec):
    """Return a clean unit vector perpendicular to ``aim_vec`` for ribbon wings."""
    aim = vec_norm(aim_vec, (1.0, 0.0, 0.0))
    # Pick the canonical basis axis most orthogonal to aim.
    best_ref = (0.0, 1.0, 0.0)
    best_abs_dot = 2.0
    for candidate in ((0.0, 1.0, 0.0), (0.0, 0.0, 1.0), (1.0, 0.0, 0.0)):
        d = abs(vec_dot(aim, candidate))
        if d < best_abs_dot:
            best_abs_dot = d
            best_ref = candidate
    perp = vec_sub(best_ref, vec_scale(aim, vec_dot(best_ref, aim)))
    return vec_norm(perp, (0.0, 1.0, 0.0))


def detect_bone_aim_and_up(
    child_local_offset=None,
    aim_axis="auto",
    default_length=DEFAULT_BONE_LENGTH,
):
    """Determine ``(aim_unit, up_unit, base_length)`` in the bone's local space.

    When ``aim_axis == 'auto'`` and a valid ``child_local_offset`` is provided,
    uses the direction and distance to the child joint as the bone tip vector.
    """
    base_len = max(MIN_BONE_LENGTH, float(default_length))
    normalized_setting = str(aim_axis or "auto").strip().lower()

    child_len = 0.0
    if child_local_offset is not None:
        try:
            offset = (
                float(child_local_offset[0]),
                float(child_local_offset[1]),
                float(child_local_offset[2]),
            )
            child_len = vec_len(offset)
        except (TypeError, ValueError, IndexError):
            offset = None
            child_len = 0.0
    else:
        offset = None

    if child_len >= MIN_BONE_LENGTH:
        base_len = child_len

    if normalized_setting == "auto":
        if offset is not None and child_len > EPSILON:
            aim_unit = vec_norm(offset, (1.0, 0.0, 0.0))
        else:
            aim_unit = (1.0, 0.0, 0.0)
    else:
        aim_unit = AXIS_VECTORS.get(normalized_setting, (1.0, 0.0, 0.0))

    up_unit = choose_perpendicular_axis(aim_unit)
    return aim_unit, up_unit, float(base_len)


def geodesic_angle_deg(r0, r1):
    """Return shortest SO(3) rotation angle in degrees between two 3x3 rotations.

    Immune to Euler angle wrapping and gimbal lock artifacts.
    """
    # trace(R0^T * R1) = Frobenius inner product sum_ij R0[i][j] * R1[i][j]
    trace_val = (
        r0[0][0] * r1[0][0] + r0[0][1] * r1[0][1] + r0[0][2] * r1[0][2]
        + r0[1][0] * r1[1][0] + r0[1][1] * r1[1][1] + r0[1][2] * r1[1][2]
        + r0[2][0] * r1[2][0] + r0[2][1] * r1[2][1] + r0[2][2] * r1[2][2]
    )
    cos_theta = clamp((trace_val - 1.0) * 0.5, -1.0, 1.0)
    return math.degrees(math.acos(cos_theta))


def angular_speed_color(speed_deg, max_ref_deg=DEFAULT_SPEED_MAX_DEG, alpha=235):
    """Map angular speed (deg/frame) to a readable cyan -> gold -> red RGBA."""
    ref = max(1.0, float(max_ref_deg))
    t = clamp(float(speed_deg) / ref, 0.0, 1.0)
    if t <= 0.5:
        u = t * 2.0
        # Cyan (70, 210, 255) -> Warm Yellow (255, 215, 70)
        r = int(round(70 + (255 - 70) * u))
        g = int(round(210 + (215 - 210) * u))
        b = int(round(255 + (70 - 255) * u))
    else:
        u = (t - 0.5) * 2.0
        # Warm Yellow (255, 215, 70) -> Pop Red (255, 55, 55)
        r = 255
        g = int(round(215 + (55 - 215) * u))
        b = int(round(70 + (55 - 70) * u))
    return (r, g, b, int(clamp(alpha, 0, 255)))


def mat3_log_deg(r_delta):
    """Return shortest-arc 3D rotation vector (rx, ry, rz) in degrees for ``r_delta``."""
    w, x, y, z = mat3_to_quat(r_delta)
    if w < 0.0:
        w, x, y, z = -w, -x, -y, -z
    sin_half = math.sqrt(max(0.0, x * x + y * y + z * z))
    if sin_half <= EPSILON:
        return (0.0, 0.0, 0.0)
    angle_deg = 2.0 * math.degrees(math.atan2(sin_half, w))
    scale = angle_deg / sin_half
    return (x * scale, y * scale, z * scale)


def _median(values):
    ordered = sorted(values)
    n = len(ordered)
    if n == 0:
        return 0.0
    mid = n // 2
    if n % 2 == 1:
        return float(ordered[mid])
    return 0.5 * (float(ordered[mid - 1]) + float(ordered[mid]))


def _median_vec3(vectors):
    return (
        _median([v[0] for v in vectors]),
        _median([v[1] for v in vectors]),
        _median([v[2] for v in vectors]),
    )


def compute_rotation_glitch_scores(
    effective_rotations,
    sample_times=None,
    frame_ticks=1,
    local_eulers=None,
    local_rotations=None,
):
    """Compute per-segment glitch severity (deg/frame) via SO(3) + Euler outlier detection.

    Combines:
      1. Space-frame SO(3) angular-velocity vector residual against a symmetric
         local neighborhood median — stays ~0 deg on fast constant-speed arcs
         and smooth ramps while pinpointing 1-frame spikes, steps, freezes,
         direction kinks, twist pops, and mocap jitter without leaking into
         adjacent flat segments.
      2. Optional Euler FCurve gimbal/wrap excess when ``local_eulers`` is
         supplied — flags 180/360 deg Euler branch flips even when the 3D SO(3)
         pose at integer frames barely changes.

    Returns:
        ``(segment_scores, sample_scores)`` where ``segment_scores`` has length
        ``max(0, count - 1)`` and ``sample_scores`` has length ``count``.
    """
    count = len(effective_rotations)
    if count == 0:
        return (), ()
    if count == 1:
        return (), (0.0,)

    seg_count = count - 1
    ft = float(max(1, int(frame_ticks or 1)))
    has_times = sample_times is not None and len(sample_times) >= count

    omegas = []
    for i in range(seg_count):
        if has_times:
            dt_f = float(sample_times[i + 1] - sample_times[i]) / ft
            dt_f = max(0.25, dt_f)
        else:
            dt_f = 1.0
        r_delta = mat3_mul(
            effective_rotations[i + 1],
            mat3_transpose(effective_rotations[i]),
        )
        rv = mat3_log_deg(r_delta)
        inv_dt = 1.0 / dt_f
        omegas.append((rv[0] * inv_dt, rv[1] * inv_dt, rv[2] * inv_dt))

    so3_scores = []
    if seg_count == 1:
        so3_scores.append(0.0)
    else:
        for i in range(seg_count):
            if i == 0:
                d_adj = vec_len(vec_sub(omegas[0], omegas[1]))
                if seg_count >= 3:
                    med = _median_vec3(omegas[1 : min(seg_count, 4)])
                    d_med = vec_len(vec_sub(omegas[0], med))
                    so3_scores.append(min(d_adj, d_med))
                else:
                    so3_scores.append(d_adj)
            elif i == seg_count - 1:
                d_adj = vec_len(vec_sub(omegas[i], omegas[i - 1]))
                if seg_count >= 3:
                    med = _median_vec3(omegas[max(0, i - 3) : i])
                    d_med = vec_len(vec_sub(omegas[i], med))
                    so3_scores.append(min(d_adj, d_med))
                else:
                    so3_scores.append(d_adj)
            else:
                radius = min(3, i, (seg_count - 1) - i)
                neighbors = [
                    omegas[j]
                    for j in range(i - radius, i + radius + 1)
                    if j != i
                ]
                med = _median_vec3(neighbors)
                so3_scores.append(vec_len(vec_sub(omegas[i], med)))

    has_eulers = local_eulers is not None and len(local_eulers) >= count
    has_local_rots = (
        local_rotations is not None and len(local_rotations) >= count
    )
    seg_scores = []
    for i in range(seg_count):
        score = so3_scores[i]
        if has_eulers:
            e0 = local_eulers[i]
            e1 = local_eulers[i + 1]
            if e0 is not None and e1 is not None:
                max_euler_step = max(
                    abs(float(e1[0]) - float(e0[0])),
                    abs(float(e1[1]) - float(e0[1])),
                    abs(float(e1[2]) - float(e0[2])),
                )
                if (
                    has_local_rots
                    and local_rotations[i] is not None
                    and local_rotations[i + 1] is not None
                ):
                    geo_ref = geodesic_angle_deg(
                        local_rotations[i], local_rotations[i + 1]
                    )
                else:
                    geo_ref = geodesic_angle_deg(
                        effective_rotations[i], effective_rotations[i + 1]
                    )
                euler_excess = max(
                    0.0, max_euler_step - max(geo_ref * 1.5, 45.0)
                )
                if euler_excess > score:
                    score = euler_excess
        seg_scores.append(score)

    sample_scores = [0.0] * count
    for i in range(count):
        left = seg_scores[i - 1] if i > 0 else 0.0
        right = seg_scores[i] if i < seg_count else 0.0
        sample_scores[i] = max(left, right)

    return tuple(seg_scores), tuple(sample_scores)


def find_glitch_peak_indices(segment_scores, threshold_deg=DEFAULT_GLITCH_THRESHOLD_DEG):
    """Identify deduplicated sample indices representing glitch peaks.

    - Isolated hot segment ``i`` (e.g. step/snap/Euler wrap): marks vertex ``i + 1``.
    - Pair of adjacent hot segments ``(i, i + 1)`` (e.g. 1-frame spike/kink):
      marks the shared apex vertex ``i + 1``.
    - Longer contiguous hot run (e.g. sustained jitter): marks local vertex
      maxima within the run (always at least the strongest vertex).

    Returns:
        tuple of ``(sample_index, peak_score_deg)`` pairs sorted by index.
    """
    seg_count = len(segment_scores)
    if seg_count == 0:
        return ()
    thresh = max(0.5, float(threshold_deg))
    peaks = []
    i = 0
    while i < seg_count:
        if segment_scores[i] < thresh:
            i += 1
            continue
        run_start = i
        while i < seg_count and segment_scores[i] >= thresh:
            i += 1
        run_end = i - 1  # inclusive segment index
        run_len = run_end - run_start + 1

        if run_len == 1:
            peaks.append((run_start + 1, float(segment_scores[run_start])))
        elif run_len == 2:
            peaks.append(
                (
                    run_start + 1,
                    float(
                        max(
                            segment_scores[run_start],
                            segment_scores[run_end],
                        )
                    ),
                )
            )
        else:
            # Interior vertices of the hot run: run_start + 1 .. run_end
            v_scores = []
            for v in range(run_start + 1, run_end + 1):
                s_val = 0.5 * (
                    float(segment_scores[v - 1]) + float(segment_scores[v])
                )
                v_scores.append((v, s_val))
            found = []
            for k, (v, s_val) in enumerate(v_scores):
                prev_s = v_scores[k - 1][1] if k > 0 else -1.0
                next_s = v_scores[k + 1][1] if k + 1 < len(v_scores) else -1.0
                if s_val >= prev_s and s_val > next_s:
                    found.append(
                        (
                            v,
                            float(
                                max(segment_scores[v - 1], segment_scores[v])
                            ),
                        )
                    )
            if not found and v_scores:
                best_v, _best_s = max(v_scores, key=lambda pair: pair[1])
                found.append(
                    (
                        best_v,
                        float(
                            max(
                                segment_scores[best_v - 1],
                                segment_scores[best_v],
                            )
                        ),
                    )
                )
            peaks.extend(found)
    return tuple(peaks)


def glitch_severity_color(
    score_deg,
    threshold_deg=DEFAULT_GLITCH_THRESHOLD_DEG,
    alpha=240,
):
    """Map glitch score (deg/frame) to slate-blue (clean) -> amber -> crimson-magenta."""
    thresh = max(1.0, float(threshold_deg))
    score = max(0.0, float(score_deg))
    low = thresh * 0.35
    high = thresh * 2.0
    if score <= low:
        r, g, b = 75, 140, 195
    elif score <= thresh:
        u = clamp((score - low) / max(EPSILON, thresh - low), 0.0, 1.0)
        # Muted slate-blue (75, 140, 195) -> Warm Amber (255, 195, 45)
        r = int(round(75 + (255 - 75) * u))
        g = int(round(140 + (195 - 140) * u))
        b = int(round(195 + (45 - 195) * u))
    else:
        u = clamp((score - thresh) / max(EPSILON, high - thresh), 0.0, 1.0)
        # Warm Amber (255, 195, 45) -> Vivid Crimson-Magenta (255, 35, 85)
        r = 255
        g = int(round(195 + (35 - 195) * u))
        b = int(round(45 + (85 - 45) * u))
    return (r, g, b, int(clamp(alpha, 0, 255)))


def find_nearest_sample_index(sample_times, target_ticks):
    """Return index in sorted ``sample_times`` closest to ``target_ticks``."""
    if not sample_times:
        return 0
    if target_ticks is None:
        return 0
    t = int(target_ticks)
    lo = 0
    hi = len(sample_times) - 1
    if t <= sample_times[0]:
        return 0
    if t >= sample_times[hi]:
        return hi
    while lo <= hi:
        mid = (lo + hi) // 2
        mv = sample_times[mid]
        if mv == t:
            return mid
        if mv < t:
            lo = mid + 1
        else:
            hi = mid - 1
    # lo is first > t, hi is last < t
    if abs(sample_times[lo] - t) < abs(t - sample_times[hi]):
        return lo
    return hi


def compute_rotation_geometry(
    world_positions,
    world_rotations,
    parent_rotations=None,
    space_mode="world",
    current_index=0,
    aim_vec=(1.0, 0.0, 0.0),
    up_vec=(0.0, 1.0, 0.0),
    length=DEFAULT_BONE_LENGTH,
    ribbon_width_ratio=0.22,
    triad_scale=0.35,
    sample_times=None,
    frame_ticks=1,
    local_eulers=None,
):
    """Build 3D visualization primitives for a bone's sampled rotation track.

    Args:
        world_positions: sequence of ``(x, y, z)`` world pivot positions.
        world_rotations: sequence of orthonormal 3x3 world rotation matrices.
        parent_rotations: optional sequence of orthonormal 3x3 parent rotation
            matrices (used when ``space_mode == 'local'``).
        space_mode: ``'world'`` | ``'pivot'`` | ``'local'``.
        current_index: sample index corresponding to the current playhead.
        aim_vec: unit local vector pointing along the bone / tip arrow.
        up_vec: unit local vector perpendicular to ``aim_vec`` for twist wings.
        length: world-space length of the tip arm / sphere radius.
        ribbon_width_ratio: half-width of the twist ribbon relative to ``length``.
        triad_scale: length of mini-triad axes relative to ``length``.

    Returns:
        dict with keys:
          ``anchors``, ``tip_points``, ``ribbon_left``, ``ribbon_right``,
          ``triads`` (list of ``(origin, x_end, y_end, z_end)``),
          ``axis_trails`` (``{"x": [...], "y": [...], "z": [...]}``),
          ``angular_speeds_deg`` (per-sample geodesic delta in degrees),
          ``effective_rotations``.
    """
    count = min(len(world_positions), len(world_rotations))
    if count == 0:
        return {
            "anchors": (),
            "tip_points": (),
            "ribbon_left": (),
            "ribbon_right": (),
            "triads": (),
            "axis_trails": {"x": (), "y": (), "z": ()},
            "angular_speeds_deg": (),
            "glitch_scores_deg": (),
            "glitch_segment_scores_deg": (),
            "glitch_sample_scores_deg": (),
            "effective_rotations": (),
        }

    cur_idx = int(clamp(current_index, 0, count - 1))
    mode = str(space_mode or "world").strip().lower()
    arm_len = max(MIN_BONE_LENGTH * 0.25, float(length))
    wing_half = max(0.25, arm_len * float(ribbon_width_ratio))
    triad_len = max(0.5, arm_len * float(triad_scale))

    anchor_now = tuple(float(c) for c in world_positions[cur_idx])
    has_parents = (
        parent_rotations is not None and len(parent_rotations) >= count
    )
    parent_now = (
        parent_rotations[cur_idx]
        if (has_parents and parent_rotations[cur_idx] is not None)
        else IDENTITY_MAT3
    )

    anchors = []
    effective_rots = []
    local_rots = []
    tip_points = []
    ribbon_left = []
    ribbon_right = []
    triads = []
    trail_x = []
    trail_y = []
    trail_z = []

    for i in range(count):
        r_world = world_rotations[i]
        if mode == "world":
            anchor = tuple(float(c) for c in world_positions[i])
            r_eff = r_world
        elif mode == "pivot":
            anchor = anchor_now
            r_eff = r_world
        elif mode == "local":
            anchor = anchor_now
            if has_parents and parent_rotations[i] is not None:
                r_local = mat3_mul(mat3_transpose(parent_rotations[i]), r_world)
                r_eff = mat3_mul(parent_now, r_local)
            else:
                r_eff = r_world
        else:
            anchor = tuple(float(c) for c in world_positions[i])
            r_eff = r_world

        anchors.append(anchor)
        effective_rots.append(r_eff)
        if has_parents and parent_rotations[i] is not None:
            local_rots.append(
                mat3_mul(mat3_transpose(parent_rotations[i]), r_world)
            )
        else:
            local_rots.append(r_world)

        aim_w = mat3_mul_vec(r_eff, aim_vec)
        up_w = mat3_mul_vec(r_eff, up_vec)

        tip = vec_add(anchor, vec_scale(aim_w, arm_len))
        wing_vec = vec_scale(up_w, wing_half)
        tip_points.append(tip)
        ribbon_left.append(vec_add(tip, wing_vec))
        ribbon_right.append(vec_sub(tip, wing_vec))

        ax_x = (r_eff[0][0], r_eff[1][0], r_eff[2][0])
        ax_y = (r_eff[0][1], r_eff[1][1], r_eff[2][1])
        ax_z = (r_eff[0][2], r_eff[1][2], r_eff[2][2])

        # Mini-triad sits at tip in world mode (so it tracks along the arc) or
        # at the anchor in pivot/local? Putting triads at the tip in ALL modes
        # keeps every frame's orientation spatially separated along the arc!
        triad_origin = tip
        triads.append(
            (
                triad_origin,
                vec_add(triad_origin, vec_scale(ax_x, triad_len)),
                vec_add(triad_origin, vec_scale(ax_y, triad_len)),
                vec_add(triad_origin, vec_scale(ax_z, triad_len)),
            )
        )

        trail_x.append(vec_add(anchor, vec_scale(ax_x, arm_len)))
        trail_y.append(vec_add(anchor, vec_scale(ax_y, arm_len)))
        trail_z.append(vec_add(anchor, vec_scale(ax_z, arm_len)))

    # Geodesic angular speed per segment (deg/sample, duplicated on final sample)
    speeds = []
    for i in range(count):
        if i + 1 < count:
            speeds.append(
                geodesic_angle_deg(effective_rots[i], effective_rots[i + 1])
            )
        elif speeds:
            speeds.append(speeds[-1])
        else:
            speeds.append(0.0)

    seg_glitches, sample_glitches = compute_rotation_glitch_scores(
        effective_rots,
        sample_times=sample_times,
        frame_ticks=frame_ticks,
        local_eulers=local_eulers,
        local_rotations=local_rots,
    )
    if seg_glitches:
        glitch_padded = tuple(seg_glitches) + (seg_glitches[-1],)
    else:
        glitch_padded = (0.0,) * count

    return {
        "anchors": tuple(anchors),
        "tip_points": tuple(tip_points),
        "ribbon_left": tuple(ribbon_left),
        "ribbon_right": tuple(ribbon_right),
        "triads": tuple(triads),
        "axis_trails": {
            "x": tuple(trail_x),
            "y": tuple(trail_y),
            "z": tuple(trail_z),
        },
        "angular_speeds_deg": tuple(speeds),
        "glitch_scores_deg": glitch_padded,
        "glitch_segment_scores_deg": seg_glitches,
        "glitch_sample_scores_deg": sample_glitches,
        "effective_rotations": tuple(effective_rots),
    }


# ---------------------------------------------------------------------------
# Euler <-> SO(3), Quaternion SLERP, Swing/Twist deltas & Brush weights
# ---------------------------------------------------------------------------

EULER_ORDERS = ("XYZ", "XZY", "YXZ", "YZX", "ZXY", "ZYX")


def _single_axis_rot(axis_char, rad):
    c, s = math.cos(rad), math.sin(rad)
    if axis_char == "X":
        return (
            (1.0, 0.0, 0.0),
            (0.0, c, -s),
            (0.0, s, c),
        )
    if axis_char == "Y":
        return (
            (c, 0.0, s),
            (0.0, 1.0, 0.0),
            (-s, 0.0, c),
        )
    return (
        (c, -s, 0.0),
        (s, c, 0.0),
        (0.0, 0.0, 1.0),
    )


def normalize_rotation_order(order_value):
    """Normalize MotionBuilder RotationOrder enum/string to 3-letter code."""
    if order_value is None:
        return "XYZ"
    s = str(order_value).upper()
    for code in EULER_ORDERS:
        if s.endswith(code):
            return code
    return "XYZ"


def euler_to_mat3(deg_xyz, order="XYZ"):
    """Convert Euler angles (rx, ry, rz) in degrees to a 3x3 rotation matrix.

    Matches MotionBuilder's column-vector extrinsic convention:
    ``order = 'ABC'`` applies A first, then B, then C: ``R = R_C * R_B * R_A``.
    """
    code = normalize_rotation_order(order)
    axis_idx = {"X": 0, "Y": 1, "Z": 2}
    r_a = _single_axis_rot(code[0], math.radians(float(deg_xyz[axis_idx[code[0]]])))
    r_b = _single_axis_rot(code[1], math.radians(float(deg_xyz[axis_idx[code[1]]])))
    r_c = _single_axis_rot(code[2], math.radians(float(deg_xyz[axis_idx[code[2]]])))
    return mat3_mul(r_c, mat3_mul(r_b, r_a))


def unwrap_euler_deg(ref_deg, cur_deg):
    """Shift ``cur_deg`` by multiples of 360 to lie within +-180 of ``ref_deg``."""
    delta = (float(cur_deg) - float(ref_deg) + 180.0) % 360.0 - 180.0
    return float(ref_deg) + delta


def _mat3_to_euler_branches(m, code):
    """Return the two equivalent (a, b, c) degree branches for extrinsic ``code``."""
    # Extrinsic order ABC corresponds to intrinsic CBA.
    # Use parity of permutation (A, B, C):
    # Even permutations: XYZ, YZX, ZXY -> parity +1
    # Odd permutations:  XZY, YXZ, ZYX -> parity -1
    idx = {"X": 0, "Y": 1, "Z": 2}
    i, j, k = idx[code[0]], idx[code[1]], idx[code[2]]
    parity = 1 if code in ("XYZ", "YZX", "ZXY") else -1

    # R = R_k(c) * R_j(b) * R_i(a)
    # In column-vector form, element R[k][i] = -parity * sin(b)
    sin_b = clamp(-parity * float(m[k][i]), -1.0, 1.0)
    b1 = math.asin(sin_b)
    cos_b = math.cos(b1)

    if abs(cos_b) > 1e-6:
        if parity > 0:
            a1 = math.atan2(float(m[k][j]), float(m[k][k]))
            c1 = math.atan2(float(m[j][i]), float(m[i][i]))
        else:
            a1 = math.atan2(-float(m[k][j]), float(m[k][k]))
            c1 = math.atan2(-float(m[j][i]), float(m[i][i]))
        b2 = math.pi - b1
        a2 = a1 + math.pi
        c2 = c1 + math.pi
        branches = ((a1, b1, c1), (a2, b2, c2))
    else:
        # Gimbal lock: cos(b) ~ 0 -> combine a and c into a
        b1 = (math.pi * 0.5) if sin_b > 0.0 else (-math.pi * 0.5)
        if parity > 0:
            if sin_b > 0.0:
                a1 = math.atan2(float(m[i][j]), float(m[j][j]))
            else:
                a1 = math.atan2(-float(m[i][j]), float(m[j][j]))
        else:
            if sin_b > 0.0:
                a1 = math.atan2(-float(m[i][j]), float(m[j][j]))
            else:
                a1 = math.atan2(float(m[i][j]), float(m[j][j]))
        c1 = 0.0
        branches = ((a1, b1, c1),)

    out = []
    for a, b, c in branches:
        vec = [0.0, 0.0, 0.0]
        vec[i] = math.degrees(a)
        vec[j] = math.degrees(b)
        vec[k] = math.degrees(c)
        out.append((vec[0], vec[1], vec[2]))
    return tuple(out)


def mat3_to_euler(mat3, order="XYZ", reference_deg=None):
    """Convert 3x3 rotation matrix to (rx, ry, rz) degrees with branch-continuous unwrap."""
    code = normalize_rotation_order(order)
    m = orthonormalize_mat3(mat3)
    candidates = _mat3_to_euler_branches(m, code)
    if reference_deg is None:
        return candidates[0]

    ref = (
        float(reference_deg[0]),
        float(reference_deg[1]),
        float(reference_deg[2]),
    )
    best = None
    best_cost = None
    for cand in candidates:
        unwrapped = (
            unwrap_euler_deg(ref[0], cand[0]),
            unwrap_euler_deg(ref[1], cand[1]),
            unwrap_euler_deg(ref[2], cand[2]),
        )
        cost = (
            abs(unwrapped[0] - ref[0])
            + abs(unwrapped[1] - ref[1])
            + abs(unwrapped[2] - ref[2])
        )
        if best is None or cost < best_cost:
            best = unwrapped
            best_cost = cost
    return best


def axis_angle_mat3(axis, angle_deg):
    """Return 3x3 rotation matrix around ``axis`` by ``angle_deg`` degrees."""
    ux, uy, uz = vec_norm(axis, (1.0, 0.0, 0.0))
    rad = math.radians(float(angle_deg))
    c = math.cos(rad)
    s = math.sin(rad)
    t = 1.0 - c
    return (
        (c + ux * ux * t, ux * uy * t - uz * s, ux * uz * t + uy * s),
        (uy * ux * t + uz * s, c + uy * uy * t, uy * uz * t - ux * s),
        (uz * ux * t - uy * s, uz * uy * t + ux * s, c + uz * uz * t),
    )


def swing_delta_mat3(from_vec, to_vec):
    """Return shortest-arc 3x3 rotation matrix aligning ``from_vec`` to ``to_vec``."""
    u = vec_norm(from_vec, (1.0, 0.0, 0.0))
    v = vec_norm(to_vec, u)
    d = clamp(vec_dot(u, v), -1.0, 1.0)
    if d > 1.0 - 1e-7:
        return IDENTITY_MAT3
    if d < -1.0 + 1e-6:
        perp = choose_perpendicular_axis(u)
        return axis_angle_mat3(perp, 180.0)
    axis = vec_cross(u, v)
    angle_deg = math.degrees(math.acos(d))
    return axis_angle_mat3(axis, angle_deg)


def mat3_to_quat(m):
    """Convert orthonormal 3x3 matrix to normalized (w, x, y, z) quaternion."""
    trace = m[0][0] + m[1][1] + m[2][2]
    if trace > 0.0:
        s = math.sqrt(trace + 1.0) * 2.0
        q = (
            0.25 * s,
            (m[2][1] - m[1][2]) / s,
            (m[0][2] - m[2][0]) / s,
            (m[1][0] - m[0][1]) / s,
        )
    elif m[0][0] >= m[1][1] and m[0][0] >= m[2][2]:
        s = math.sqrt(max(EPSILON, 1.0 + m[0][0] - m[1][1] - m[2][2])) * 2.0
        q = (
            (m[2][1] - m[1][2]) / s,
            0.25 * s,
            (m[0][1] + m[1][0]) / s,
            (m[0][2] + m[2][0]) / s,
        )
    elif m[1][1] >= m[2][2]:
        s = math.sqrt(max(EPSILON, 1.0 + m[1][1] - m[0][0] - m[2][2])) * 2.0
        q = (
            (m[0][2] - m[2][0]) / s,
            (m[0][1] + m[1][0]) / s,
            0.25 * s,
            (m[1][2] + m[2][1]) / s,
        )
    else:
        s = math.sqrt(max(EPSILON, 1.0 + m[2][2] - m[0][0] - m[1][1])) * 2.0
        q = (
            (m[1][0] - m[0][1]) / s,
            (m[0][2] + m[2][0]) / s,
            (m[1][2] + m[2][1]) / s,
            0.25 * s,
        )
    mag = math.sqrt(q[0] * q[0] + q[1] * q[1] + q[2] * q[2] + q[3] * q[3])
    if mag <= EPSILON:
        return (1.0, 0.0, 0.0, 0.0)
    inv = 1.0 / mag
    return (q[0] * inv, q[1] * inv, q[2] * inv, q[3] * inv)


def quat_to_mat3(q):
    """Convert unit (w, x, y, z) quaternion to 3x3 rotation matrix."""
    w, x, y, z = q
    xx, yy, zz = x * x, y * y, z * z
    xy, xz, yz = x * y, x * z, y * z
    wx, wy, wz = w * x, w * y, w * z
    return (
        (1.0 - 2.0 * (yy + zz), 2.0 * (xy - wz), 2.0 * (xz + wy)),
        (2.0 * (xy + wz), 1.0 - 2.0 * (xx + zz), 2.0 * (yz - wx)),
        (2.0 * (xz - wy), 2.0 * (yz + wx), 1.0 - 2.0 * (xx + yy)),
    )


def quat_mul(a, b):
    """Hamilton product of two (w, x, y, z) quaternions."""
    w0, x0, y0, z0 = a
    w1, x1, y1, z1 = b
    return (
        w0 * w1 - x0 * x1 - y0 * y1 - z0 * z1,
        w0 * x1 + x0 * w1 + y0 * z1 - z0 * y1,
        w0 * y1 - x0 * z1 + y0 * w1 + z0 * x1,
        w0 * z1 + x0 * y1 - y0 * x1 + z0 * w1,
    )


def quat_conj(q):
    """Return conjugate (inverse for unit quaternions) of (w, x, y, z)."""
    return (q[0], -q[1], -q[2], -q[3])


def slerp_quat(q0, q1, alpha):
    """Shortest-path spherical linear interpolation between two unit quaternions."""
    t = clamp(float(alpha), 0.0, 1.0)
    w0, x0, y0, z0 = q0
    w1, x1, y1, z1 = q1
    dot = w0 * w1 + x0 * x1 + y0 * y1 + z0 * z1
    if dot < 0.0:
        w1, x1, y1, z1 = -w1, -x1, -y1, -z1
        dot = -dot
    if dot > 0.9995:
        out = (
            w0 + t * (w1 - w0),
            x0 + t * (x1 - x0),
            y0 + t * (y1 - y0),
            z0 + t * (z1 - z0),
        )
    else:
        theta_0 = math.acos(clamp(dot, -1.0, 1.0))
        theta = theta_0 * t
        sin_theta = math.sin(theta)
        sin_theta_0 = math.sin(theta_0)
        s1 = sin_theta / max(EPSILON, sin_theta_0)
        s0 = math.cos(theta) - dot * s1
        out = (
            s0 * w0 + s1 * w1,
            s0 * x0 + s1 * x1,
            s0 * y0 + s1 * y1,
            s0 * z0 + s1 * z1,
        )
    mag = math.sqrt(out[0] * out[0] + out[1] * out[1] + out[2] * out[2] + out[3] * out[3])
    if mag <= EPSILON:
        return q0
    inv = 1.0 / mag
    return (out[0] * inv, out[1] * inv, out[2] * inv, out[3] * inv)


def slerp_mat3(r0, r1, alpha):
    """Spherical linear interpolation between two 3x3 rotation matrices."""
    return quat_to_mat3(slerp_quat(mat3_to_quat(r0), mat3_to_quat(r1), alpha))


def brush_falloff_weight(dist_px, radius_px, falloff="smooth"):
    """Evaluate normalized [0, 1] brush falloff at screen distance ``dist_px``."""
    r = float(radius_px)
    if r <= 0.0 or dist_px > r:
        return 0.0
    u = clamp(float(dist_px) / r, 0.0, 1.0)
    kind = str(falloff or "smooth").strip().lower()
    if kind == "linear":
        return 1.0 - u
    if kind == "sphere":
        return math.sqrt(max(0.0, 1.0 - u * u))
    if kind == "sharp":
        v = 1.0 - u
        return v * v
    # smooth (cosine / C1)
    return 0.5 * (1.0 + math.cos(math.pi * u))


def _in_periodic_bounds(time_ticks, time_bounds, loop_period=None):
    if time_bounds is None:
        return True
    lo, hi = int(time_bounds[0]), int(time_bounds[1])
    t = int(time_ticks)
    if lo <= t <= hi:
        return True
    if loop_period is not None and int(loop_period) > 0:
        period = int(loop_period)
        if lo <= (t - period) <= hi or lo <= (t + period) <= hi:
            return True
    return False


def capture_ribbon_brush_weights(
    tip_points_world,
    screen_points,
    sample_times,
    locked_mask,
    local_cursor,
    radius_px,
    strength=1.0,
    falloff="smooth",
    time_bounds=None,
    pin_endpoints=False,
    loop_period=None,
    sync_loop_endpoints=False,
):
    """Collect per-index brush weights, screen highlights, and weighted 3D centroid."""
    if local_cursor is None or not screen_points:
        return {}, (), None
    cx, cy = float(local_cursor[0]), float(local_cursor[1])
    rad = float(radius_px)
    rad_sq = rad * rad
    count = min(len(tip_points_world), len(screen_points), len(sample_times))

    def _is_locked(idx):
        return bool(
            locked_mask is not None and idx < len(locked_mask) and locked_mask[idx]
        )

    weights = {}
    highlights_by_idx = {}

    for i in range(count):
        if pin_endpoints and (i == 0 or i == count - 1):
            continue
        if _is_locked(i):
            continue
        if not _in_periodic_bounds(
            sample_times[i], time_bounds, loop_period=loop_period
        ):
            continue
        sp = screen_points[i]
        if sp is None:
            continue
        dx = float(sp[0]) - cx
        dy = float(sp[1]) - cy
        d_sq = dx * dx + dy * dy
        if d_sq > rad_sq:
            continue
        w = brush_falloff_weight(math.sqrt(d_sq), rad, falloff=falloff) * float(
            strength
        )
        if w <= 1e-4:
            continue
        weights[i] = w
        highlights_by_idx[i] = (float(sp[0]), float(sp[1]))

    if sync_loop_endpoints and not pin_endpoints and count >= 2:
        last_idx = count - 1
        if _is_locked(0) or _is_locked(last_idx):
            weights.pop(0, None)
            weights.pop(last_idx, None)
            highlights_by_idx.pop(0, None)
            highlights_by_idx.pop(last_idx, None)
        elif 0 in weights or last_idx in weights:
            w_seam = max(weights.get(0, 0.0), weights.get(last_idx, 0.0))
            weights[0] = float(w_seam)
            weights[last_idx] = float(w_seam)
            for end_idx in (0, last_idx):
                if end_idx not in highlights_by_idx and end_idx < len(screen_points):
                    sp = screen_points[end_idx]
                    if sp is not None:
                        highlights_by_idx[end_idx] = (float(sp[0]), float(sp[1]))

    centroid = [0.0, 0.0, 0.0]
    w_sum = 0.0
    for i, w in weights.items():
        pt = tip_points_world[i]
        centroid[0] += float(pt[0]) * w
        centroid[1] += float(pt[1]) * w
        centroid[2] += float(pt[2]) * w
        w_sum += w

    if w_sum <= EPSILON:
        return {}, (), None
    highlights = tuple(highlights_by_idx[i] for i in sorted(highlights_by_idx))
    anchor_world = (
        centroid[0] / w_sum,
        centroid[1] / w_sum,
        centroid[2] / w_sum,
    )
    return weights, highlights, anchor_world


def compute_rotation_smooth_step(
    world_rotations,
    weights,
    pin_endpoints=True,
    is_looped=False,
    loop_delta_quat=None,
    sample_times=None,
    seam_next_idx=1,
    seam_prev_idx=None,
):
    """Compute one geodesic quaternion-Laplacian smoothing pass over ``world_rotations``.

    When ``is_looped=True``:
    - With ``pin_endpoints=True`` (default), endpoints ``0`` and ``N-1`` stay
      fixed while seam neighbors (``seam_next_idx`` and ``seam_prev_idx``) are
      projected onto the C1 geodesic manifold across the pinned seam.
    - With ``pin_endpoints=False``, endpoints ``0`` and ``N-1`` smooth together
      synchronously using cyclic neighbors across ``loop_delta_quat``.
    """
    count = len(world_rotations)
    if count < 3 or not weights:
        return ()
    quats = [mat3_to_quat(r) for r in world_rotations]

    # Interior geodesic Laplacian targets
    target_quats = {}
    for i, alpha in weights.items():
        if i <= 0 or i >= count - 1:
            continue
        q_prev = quats[i - 1]
        q_next = quats[i + 1]
        target_quats[i] = slerp_quat(q_prev, q_next, 0.5)

    if is_looped:
        q_delta = (
            tuple(float(v) for v in loop_delta_quat)
            if loop_delta_quat is not None
            else (1.0, 0.0, 0.0, 0.0)
        )
        q_delta_inv = quat_conj(q_delta)
        idx_next = int(
            clamp(
                seam_next_idx if seam_next_idx is not None else 1,
                1,
                count - 2,
            )
        )
        idx_prev = int(
            clamp(
                seam_prev_idx if seam_prev_idx is not None else (count - 2),
                1,
                count - 2,
            )
        )
        u_seam = 0.5
        if sample_times is not None and len(sample_times) >= count:
            dt_out = abs(float(sample_times[idx_next] - sample_times[0]))
            dt_in = abs(float(sample_times[count - 1] - sample_times[idx_prev]))
            denom = dt_in + dt_out
            if denom > EPSILON:
                u_seam = dt_in / denom

        if pin_endpoints and idx_next < idx_prev:
            has_next = idx_next in target_quats
            has_prev = idx_prev in target_quats
            if has_next or has_prev:
                q_l_next = target_quats[idx_next] if has_next else quats[idx_next]
                q_l_prev = target_quats[idx_prev] if has_prev else quats[idx_prev]
                q_prev_shifted = quat_mul(q_delta_inv, q_l_prev)
                q_mid = slerp_quat(q_prev_shifted, q_l_next, u_seam)
                q_err = quat_mul(q_mid, quat_conj(quats[0]))
                q_err_inv = quat_conj(q_err)
                if has_next:
                    target_quats[idx_next] = quat_mul(q_err_inv, q_l_next)
                if has_prev:
                    target_quats[idx_prev] = quat_mul(
                        q_delta, quat_mul(q_err_inv, q_prev_shifted)
                    )

    updates = {}
    for i, q_target in target_quats.items():
        alpha = float(weights.get(i, 0.0))
        if alpha <= EPSILON:
            continue
        updates[i] = quat_to_mat3(slerp_quat(quats[i], q_target, alpha))

    if is_looped and not pin_endpoints:
        a_0 = float(weights.get(0, 0.0))
        a_end = float(weights.get(count - 1, 0.0))
        a_seam = max(a_0, a_end)
        if a_seam > EPSILON:
            q_prev_shifted = quat_mul(q_delta_inv, quats[idx_prev])
            q_mid = slerp_quat(q_prev_shifted, quats[idx_next], u_seam)
            q_new_0 = slerp_quat(quats[0], q_mid, a_seam)
            q_new_end = slerp_quat(
                quats[count - 1], quat_mul(q_delta, q_mid), a_seam
            )
            updates[0] = quat_to_mat3(q_new_0)
            updates[count - 1] = quat_to_mat3(q_new_end)

    return updates

