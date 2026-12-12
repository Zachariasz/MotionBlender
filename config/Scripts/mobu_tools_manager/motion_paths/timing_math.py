"""Pure-Python math, falloff, time-warp, and projection helpers for Motion Paths."""

from __future__ import absolute_import

import bisect
import math


SUPPORTED_FALLOFFS = ("smooth", "linear", "sharp", "hold", "sphere")
FALLOFF_LABELS = {
    "smooth": "Smooth",
    "linear": "Linear",
    "sharp": "Sharp",
    "hold": "Hold",
    "sphere": "Sphere",
}

SUPPORTED_DRAG_MODES = ("key_time", "path_slide")
DRAG_MODE_LABELS = {
    "key_time": "Key Time",
    "path_slide": "Path Slide",
}

SUPPORTED_CHANNEL_SCOPES = ("trs", "translation", "all_keyed")
CHANNEL_SCOPE_LABELS = {
    "trs": "T+R+S",
    "translation": "Translation",
    "all_keyed": "All Keyed",
}

SUPPORTED_KEY_MODES = ("auto", "sparse", "dense")
KEY_MODE_LABELS = {
    "auto": "Auto",
    "sparse": "Sparse",
    "dense": "Dense",
}

SUPPORTED_OBJECT_SCOPES = ("active", "selected")
OBJECT_SCOPE_LABELS = {
    "active": "Active",
    "selected": "All Selected",
}

SUPPORTED_WINDOW_MODES = ("window", "take")
WINDOW_MODE_LABELS = {
    "window": "Window",
    "take": "Full Take",
}

DEFAULT_FALLOFF_REACH = 10.0
MIN_FALLOFF_REACH = 0.0
MAX_FALLOFF_REACH = 500.0
DEFAULT_WINDOW_HALF_FRAMES = 40
MIN_WINDOW_HALF_FRAMES = 5
MAX_WINDOW_HALF_FRAMES = 300

WHEEL_STEP_DEFAULT = 1.0
WHEEL_STEP_CTRL = 5.0
WHEEL_STEP_SHIFT = 0.25

DENSE_KEY_RATIO_THRESHOLD = 0.80
ARC_MIN_SPEED_PX_PER_FRAME = 3.0
HORIZONTAL_PX_PER_FRAME = 12.0
EPSILON = 1e-6

DEFAULTS = {
    "falloff_reach": DEFAULT_FALLOFF_REACH,
    "falloff_profile": "smooth",
    "drag_mode": "key_time",
    "channel_scope": "trs",
    "object_scope": "active",
    "key_mode": "auto",
    "window_mode": "window",
    "window_half_frames": DEFAULT_WINDOW_HALF_FRAMES,
    "integer_snap": True,
}


def _coerce_bool(value, default):
    if value is None:
        return bool(default)
    if isinstance(value, bool):
        return value
    if isinstance(value, str):
        normalized = value.strip().lower()
        if normalized in ("true", "1", "yes", "on"):
            return True
        if normalized in ("false", "0", "no", "off"):
            return False
    return bool(value)


def clamp_reach_frames(value):
    try:
        numeric = float(value)
    except (TypeError, ValueError):
        return DEFAULT_FALLOFF_REACH
    if not math.isfinite(numeric):
        return DEFAULT_FALLOFF_REACH
    return round(
        max(MIN_FALLOFF_REACH, min(MAX_FALLOFF_REACH, numeric)),
        2,
    )


def validate_motion_paths_settings(values=None):
    """Validate and normalize Motion Path Time Offset settings."""
    incoming = values if isinstance(values, dict) else {}

    try:
        reach = float(incoming.get("falloff_reach", DEFAULTS["falloff_reach"]))
    except (TypeError, ValueError):
        raise ValueError("Motion Path falloff reach must be numeric.")
    if not math.isfinite(reach) or reach < MIN_FALLOFF_REACH or reach > MAX_FALLOFF_REACH:
        raise ValueError(
            "Motion Path falloff reach must be between %.1f and %.1f."
            % (MIN_FALLOFF_REACH, MAX_FALLOFF_REACH)
        )

    profile = str(
        incoming.get("falloff_profile", DEFAULTS["falloff_profile"]) or ""
    ).strip().lower()
    if profile not in SUPPORTED_FALLOFFS:
        raise ValueError(
            "Unsupported falloff profile: %s" % profile
        )

    drag_mode = str(
        incoming.get("drag_mode", DEFAULTS["drag_mode"]) or ""
    ).strip().lower()
    if drag_mode not in SUPPORTED_DRAG_MODES:
        raise ValueError("Unsupported drag mode: %s" % drag_mode)

    channel_scope = str(
        incoming.get("channel_scope", DEFAULTS["channel_scope"]) or ""
    ).strip().lower()
    if channel_scope not in SUPPORTED_CHANNEL_SCOPES:
        raise ValueError("Unsupported channel scope: %s" % channel_scope)

    object_scope = str(
        incoming.get("object_scope", DEFAULTS["object_scope"]) or ""
    ).strip().lower()
    if object_scope not in SUPPORTED_OBJECT_SCOPES:
        raise ValueError("Unsupported object scope: %s" % object_scope)

    key_mode = str(
        incoming.get("key_mode", DEFAULTS["key_mode"]) or ""
    ).strip().lower()
    if key_mode not in SUPPORTED_KEY_MODES:
        raise ValueError("Unsupported key mode: %s" % key_mode)

    window_mode = str(
        incoming.get("window_mode", DEFAULTS["window_mode"]) or ""
    ).strip().lower()
    if window_mode not in SUPPORTED_WINDOW_MODES:
        raise ValueError("Unsupported window mode: %s" % window_mode)

    try:
        half_frames = int(
            incoming.get(
                "window_half_frames",
                DEFAULTS["window_half_frames"],
            )
        )
    except (TypeError, ValueError):
        raise ValueError("Motion Path window half-frames must be an integer.")
    if half_frames < MIN_WINDOW_HALF_FRAMES or half_frames > MAX_WINDOW_HALF_FRAMES:
        raise ValueError(
            "Motion Path window half-frames must be between %d and %d."
            % (MIN_WINDOW_HALF_FRAMES, MAX_WINDOW_HALF_FRAMES)
        )

    integer_snap = _coerce_bool(
        incoming.get("integer_snap", DEFAULTS["integer_snap"]),
        DEFAULTS["integer_snap"],
    )

    return {
        "falloff_reach": round(reach, 2),
        "falloff_profile": profile,
        "drag_mode": drag_mode,
        "channel_scope": channel_scope,
        "object_scope": object_scope,
        "key_mode": key_mode,
        "window_mode": window_mode,
        "window_half_frames": half_frames,
        "integer_snap": integer_snap,
    }


validate_motion_path_time_offset_settings = validate_motion_paths_settings


def evaluate_falloff_weight(distance_frames, reach_frames, profile="smooth"):
    """Evaluate falloff weight in [0, 1] at ``distance_frames`` from anchor."""
    distance = abs(float(distance_frames))
    if distance <= 1e-9:
        return 1.0
    reach = float(reach_frames)
    if reach <= 0.0 or distance >= reach:
        return 0.0
    u = max(0.0, min(1.0, distance / reach))
    kind = str(profile or "smooth").strip().lower()
    if kind == "linear":
        return 1.0 - u
    if kind == "sharp":
        return (1.0 - u) ** 2
    if kind == "sphere":
        return math.sqrt(max(0.0, 1.0 - (u * u)))
    if kind == "hold":
        if u <= 0.85:
            return 1.0
        taper = (u - 0.85) / 0.15
        return 0.5 * (1.0 + math.cos(math.pi * taper))
    return 0.5 * (1.0 + math.cos(math.pi * u))


def adjust_reach_frames(
    current_reach,
    wheel_delta,
    remainder=0.0,
    control=False,
    shift=False,
):
    """Accumulate wheel ticks and step Falloff Reach in frames."""
    delta = int(wheel_delta or 0)
    if not delta:
        return clamp_reach_frames(current_reach), float(remainder), False
    total = float(remainder) + float(delta)
    notches = int(total / 120.0)
    if not notches:
        return clamp_reach_frames(current_reach), total, False
    new_remainder = total - float(notches * 120)
    if control:
        step = WHEEL_STEP_CTRL
    elif shift:
        step = WHEEL_STEP_SHIFT
    else:
        step = WHEEL_STEP_DEFAULT
    previous = clamp_reach_frames(current_reach)
    updated = clamp_reach_frames(previous + (notches * step))
    return updated, new_remainder, abs(updated - previous) > 1e-6


def classify_curve_density(key_times_ticks, anchor_ticks, reach_frames, frame_ticks):
    """Classify a curve near ``anchor_ticks`` as ``'dense'`` or ``'sparse'``."""
    ft = float(max(1, int(frame_ticks)))
    times = sorted(int(t) for t in (key_times_ticks or ()))
    if len(times) < 4:
        return "sparse"
    half_span = max(float(reach_frames), 4.0) * ft
    lo = max(times[0], int(round(float(anchor_ticks) - half_span)))
    hi = min(times[-1], int(round(float(anchor_ticks) + half_span)))
    if hi <= lo:
        return "sparse"
    in_window = [t for t in times if lo <= t <= hi]
    if len(in_window) < 4:
        return "sparse"
    expected_frames = max(1.0, ((hi - lo) / ft) + 1.0)
    ratio = float(len(in_window)) / expected_frames
    if ratio < DENSE_KEY_RATIO_THRESHOLD:
        return "sparse"
    gaps = [
        float(in_window[i + 1] - in_window[i]) / ft
        for i in range(len(in_window) - 1)
        if in_window[i + 1] > in_window[i]
    ]
    if not gaps:
        return "sparse"
    gaps.sort()
    median_gap = gaps[len(gaps) // 2]
    return "dense" if median_gap <= 1.25 else "sparse"


def compute_sparse_time_shift(
    keys_data,
    anchor_ticks,
    delta_frames,
    reach_frames,
    frame_ticks,
    profile="smooth",
    integer_snap=False,
):
    """Compute collision-free target times & scaled tangents for sparse keys.

    ``keys_data`` is a time-ordered sequence of tuples:
        ``(index, orig_time_ticks, orig_value, orig_ld, orig_rd, is_auto, is_constant)``

    Returns a dict mapping ``index -> {time_ticks, value, ld, rd, weight, delta_frames}``.
    """
    if not keys_data:
        return {}
    ft = float(max(1, int(frame_ticks)))
    anchor_t = int(anchor_ticks)
    delta_f = float(delta_frames)
    reach_f = float(max(0.0, reach_frames))

    count = len(keys_data)
    indices = [int(item[0]) for item in keys_data]
    orig_times = [int(item[1]) for item in keys_data]
    orig_values = [float(item[2]) for item in keys_data]
    orig_lds = [float(item[3]) for item in keys_data]
    orig_rds = [float(item[4]) for item in keys_data]
    is_autos = [bool(item[5]) for item in keys_data]
    is_consts = [bool(item[6]) for item in keys_data]

    weights = []
    movable = []
    for t_ticks in orig_times:
        dist_f = abs(float(t_ticks - anchor_t)) / ft
        if dist_f <= 0.05:
            w = 1.0
        else:
            w = evaluate_falloff_weight(dist_f, reach_f, profile)
        weights.append(float(w))
        movable.append(float(w) > EPSILON and abs(delta_f) > EPSILON)

    if abs(delta_f) <= EPSILON:
        return {
            indices[k]: {
                "time_ticks": orig_times[k],
                "value": orig_values[k],
                "ld": orig_lds[k],
                "rd": orig_rds[k],
                "weight": weights[k],
                "delta_frames": 0.0,
            }
            for k in range(count)
        }

    desired_min_sep = (
        int(max(1, int(frame_ticks)))
        if integer_snap
        else max(1, int(round(ft * 0.05)))
    )
    gaps = [
        max(1, min(max(1, orig_times[k + 1] - orig_times[k]), desired_min_sep))
        for k in range(count - 1)
    ]

    clamped_times = list(orig_times)
    for k in range(count):
        if not movable[k]:
            continue
        raw_time = float(orig_times[k]) + (delta_f * ft * weights[k])
        if integer_snap:
            raw_time = round(raw_time / ft) * ft
        clamped_times[k] = int(round(raw_time))

    pos = 0
    while pos < count:
        if not movable[pos]:
            pos += 1
            continue
        left = pos
        while pos + 1 < count and movable[pos + 1]:
            pos += 1
        right = pos

        left_bound = orig_times[left - 1] if left > 0 else None
        right_bound = orig_times[right + 1] if right < count - 1 else None

        def _forward_pass():
            if left_bound is not None:
                clamped_times[left] = max(
                    clamped_times[left],
                    left_bound + gaps[left - 1],
                )
            for k in range(left + 1, right + 1):
                clamped_times[k] = max(
                    clamped_times[k],
                    clamped_times[k - 1] + gaps[k - 1],
                )

        def _backward_pass():
            if right_bound is not None:
                clamped_times[right] = min(
                    clamped_times[right],
                    right_bound - gaps[right],
                )
            for k in range(right - 1, left - 1, -1):
                clamped_times[k] = min(
                    clamped_times[k],
                    clamped_times[k + 1] - gaps[k],
                )

        if delta_f >= 0.0:
            _forward_pass()
            _backward_pass()
        else:
            _backward_pass()
            _forward_pass()

        pos = right + 1

    # Snap guarantee: if two passes pushed onto an adjacent occupied integer frame,
    # ensure strict monotonicity without ever overlapping.
    for k in range(count - 1):
        if clamped_times[k + 1] <= clamped_times[k]:
            clamped_times[k + 1] = clamped_times[k] + gaps[k]

    results = {}
    for k in range(count):
        new_ld = orig_lds[k]
        new_rd = orig_rds[k]
        if not is_autos[k] and not is_consts[k] and movable[k]:
            if k > 0:
                orig_dt = float(orig_times[k] - orig_times[k - 1])
                new_dt = float(clamped_times[k] - clamped_times[k - 1])
                if orig_dt > 0.0 and new_dt > 0.0:
                    ratio_l = max(0.1, min(10.0, orig_dt / new_dt))
                    new_ld = orig_lds[k] * ratio_l
            if k + 1 < count:
                orig_dt = float(orig_times[k + 1] - orig_times[k])
                new_dt = float(clamped_times[k + 1] - clamped_times[k])
                if orig_dt > 0.0 and new_dt > 0.0:
                    ratio_r = max(0.1, min(10.0, orig_dt / new_dt))
                    new_rd = orig_rds[k] * ratio_r

        results[indices[k]] = {
            "time_ticks": int(clamped_times[k]),
            "value": orig_values[k],
            "ld": float(new_ld),
            "rd": float(new_rd),
            "weight": weights[k],
            "delta_frames": float(clamped_times[k] - orig_times[k]) / ft,
        }
    return results


def _build_monotonic_warp_table(
    anchor_frame,
    delta_frames,
    reach_frames,
    profile="smooth",
    step=0.25,
):
    """Build strictly monotonic mapping ``(u_grid, t_out_grid)`` in frames."""
    anchor_f = float(anchor_frame)
    delta_f = float(delta_frames)
    reach_f = max(0.0, float(reach_frames))
    margin = reach_f + abs(delta_f) + 4.0
    u_min = anchor_f - margin
    u_max = anchor_f + margin
    n_steps = max(8, int(math.ceil((u_max - u_min) / float(step))))
    actual_step = (u_max - u_min) / float(n_steps)

    u_grid = [u_min + (i * actual_step) for i in range(n_steps + 1)]
    t_out = [
        u + (delta_f * evaluate_falloff_weight(abs(u - anchor_f), reach_f, profile))
        for u in u_grid
    ]

    min_sep = max(0.01, actual_step * 0.08)
    if delta_f >= 0.0:
        for i in range(1, len(t_out)):
            if t_out[i] < t_out[i - 1] + min_sep:
                t_out[i] = t_out[i - 1] + min_sep
    else:
        for i in range(len(t_out) - 2, -1, -1):
            if t_out[i] > t_out[i + 1] - min_sep:
                t_out[i] = t_out[i + 1] - min_sep
    return u_grid, t_out


def invert_warp_frame(target_frame, u_grid, t_out):
    """Map an output frame ``target_frame`` back to source frame ``u_src``."""
    t_val = float(target_frame)
    if t_val <= t_out[0]:
        return t_val - (t_out[0] - u_grid[0])
    if t_val >= t_out[-1]:
        return t_val - (t_out[-1] - u_grid[-1])
    pos = bisect.bisect_right(t_out, t_val)
    i0 = max(0, min(len(t_out) - 2, pos - 1))
    t0, t1 = t_out[i0], t_out[i0 + 1]
    u0, u1 = u_grid[i0], u_grid[i0 + 1]
    span = t1 - t0
    if abs(span) <= 1e-12:
        return u0
    frac = (t_val - t0) / span
    return u0 + frac * (u1 - u0)


def _interpolate_snapshot_value(times_ticks, values, query_ticks):
    """Piecewise-linear / cubic-Hermite Catmull-Rom fallback evaluator."""
    n = len(times_ticks)
    if n == 0:
        return 0.0
    if n == 1:
        return float(values[0])
    qt = float(query_ticks)
    if qt <= times_ticks[0]:
        return float(values[0])
    if qt >= times_ticks[-1]:
        return float(values[-1])

    pos = bisect.bisect_right(times_ticks, qt)
    i1 = max(0, min(n - 2, pos - 1))
    i2 = i1 + 1
    t1 = float(times_ticks[i1])
    t2 = float(times_ticks[i2])
    dt = t2 - t1
    if dt <= 1e-9:
        return float(values[i1])
    s = (qt - t1) / dt
    if s <= 1e-9:
        return float(values[i1])
    if s >= 1.0 - 1e-9:
        return float(values[i2])

    p1 = float(values[i1])
    p2 = float(values[i2])
    if n < 3:
        return p1 + s * (p2 - p1)

    i0 = max(0, i1 - 1)
    i3 = min(n - 1, i2 + 1)
    p0 = float(values[i0])
    p3 = float(values[i3])
    t0 = float(times_ticks[i0])
    t3 = float(times_ticks[i3])
    m1 = (
        ((p2 - p0) / max(1e-9, t2 - t0)) * dt
        if i1 > 0
        else (p2 - p1)
    )
    m2 = (
        ((p3 - p1) / max(1e-9, t3 - t1)) * dt
        if i2 < n - 1
        else (p2 - p1)
    )
    s2 = s * s
    s3 = s2 * s
    h00 = 2.0 * s3 - 3.0 * s2 + 1.0
    h10 = s3 - 2.0 * s2 + s
    h01 = -2.0 * s3 + 3.0 * s2
    h11 = s3 - s2
    return h00 * p1 + h10 * m1 + h01 * p2 + h11 * m2


def compute_dense_time_warp(
    keys_data,
    anchor_ticks,
    delta_frames,
    reach_frames,
    frame_ticks,
    profile="smooth",
    eval_fn=None,
):
    """Inverse monotonic time-warp resampling on fixed keyframe times.

    ``keys_data`` is a time-ordered sequence of ``(index, orig_time_ticks, orig_value, ...)``.
    When ``abs(delta_frames) <= EPSILON``, returns exact identity values.
    """
    if not keys_data:
        return {}
    ft = float(max(1, int(frame_ticks)))
    anchor_f = float(anchor_ticks) / ft
    delta_f = float(delta_frames)
    reach_f = float(max(0.0, reach_frames))

    indices = [int(item[0]) for item in keys_data]
    orig_times = [int(item[1]) for item in keys_data]
    orig_values = [float(item[2]) for item in keys_data]

    if abs(delta_f) <= EPSILON:
        return {
            indices[k]: {
                "time_ticks": orig_times[k],
                "value": orig_values[k],
                "weight": evaluate_falloff_weight(
                    abs((float(orig_times[k]) / ft) - anchor_f),
                    reach_f,
                    profile,
                ),
                "src_frame": float(orig_times[k]) / ft,
            }
            for k in range(len(keys_data))
        }

    u_grid, t_out = _build_monotonic_warp_table(
        anchor_f,
        delta_f,
        reach_f,
        profile=profile,
    )
    min_t = float(orig_times[0])
    max_t = float(orig_times[-1])

    results = {}
    for k in range(len(keys_data)):
        idx = indices[k]
        t_ticks = orig_times[k]
        t_frame = float(t_ticks) / ft
        u_src = invert_warp_frame(t_frame, u_grid, t_out)
        weight = evaluate_falloff_weight(abs(t_frame - anchor_f), reach_f, profile)
        if abs(u_src - t_frame) <= 1e-6:
            new_val = orig_values[k]
        else:
            src_ticks = max(min_t, min(max_t, u_src * ft))
            if eval_fn is not None:
                try:
                    new_val = float(eval_fn(int(round(src_ticks))))
                except Exception:
                    new_val = _interpolate_snapshot_value(
                        orig_times,
                        orig_values,
                        src_ticks,
                    )
            else:
                new_val = _interpolate_snapshot_value(
                    orig_times,
                    orig_values,
                    src_ticks,
                )
        results[idx] = {
            "time_ticks": t_ticks,
            "value": float(new_val),
            "weight": float(weight),
            "src_frame": float(u_src),
        }
    return results


def _point_to_segment_projection(px, py, ax, ay, bx, by):
    dx = bx - ax
    dy = by - ay
    len_sq = (dx * dx) + (dy * dy)
    if len_sq <= 1e-9:
        d2 = ((px - ax) ** 2) + ((py - ay) ** 2)
        return 0.0, d2, (ax, ay)
    t = ((px - ax) * dx + (py - ay) * dy) / len_sq
    t = max(0.0, min(1.0, t))
    proj_x = ax + t * dx
    proj_y = ay + t * dy
    d2 = ((px - proj_x) ** 2) + ((py - proj_y) ** 2)
    return t, d2, (proj_x, proj_y)


def project_cursor_to_frame_delta(
    screen_samples,
    anchor_frame,
    start_cursor,
    current_cursor,
    drag_mode="key_time",
    precision_scale=1.0,
    last_raw_frame=None,
    px_per_frame_fallback=HORIZONTAL_PX_PER_FRAME,
):
    """Map cursor drag to a continuous frame offset along 2D arc or horizontal fallback.

    ``screen_samples`` is an ordered sequence of ``(frame_float, sx, sy)``.
    Returns ``(delta_frames, input_kind, projected_point_2d)``.
    """
    mode = str(drag_mode or "key_time").strip().lower()
    sign = 1.0 if mode == "key_time" else -1.0
    scale = float(precision_scale)

    dx_total = (float(current_cursor[0]) - float(start_cursor[0])) * scale
    dy_total = (float(current_cursor[1]) - float(start_cursor[1])) * scale
    eff_x = float(start_cursor[0]) + dx_total
    eff_y = float(start_cursor[1]) + dy_total

    # Check local projected speed around anchor_frame (+/- 3 frames)
    anchor_f = float(anchor_frame)
    local_pts = [
        pt for pt in (screen_samples or ())
        if abs(float(pt[0]) - anchor_f) <= 3.5
    ]
    local_arc_px = 0.0
    for i in range(len(local_pts) - 1):
        local_arc_px += math.hypot(
            float(local_pts[i + 1][1]) - float(local_pts[i][1]),
            float(local_pts[i + 1][2]) - float(local_pts[i][2]),
        )
    local_frame_span = (
        max(1.0, float(local_pts[-1][0]) - float(local_pts[0][0]))
        if len(local_pts) >= 2
        else 1.0
    )
    local_speed = local_arc_px / local_frame_span

    if (
        screen_samples
        and len(screen_samples) >= 2
        and local_speed >= ARC_MIN_SPEED_PX_PER_FRAME
    ):
        center_frame = (
            float(last_raw_frame)
            if last_raw_frame is not None
            else anchor_f
        )
        max_jump = max(18.0, abs(center_frame - anchor_f) + 18.0)

        best_d2 = None
        best_frame = anchor_f
        best_pt = None
        for i in range(len(screen_samples) - 1):
            f0, x0, y0 = screen_samples[i]
            f1, x1, y1 = screen_samples[i + 1]
            mid_f = 0.5 * (float(f0) + float(f1))
            if abs(mid_f - center_frame) > max_jump:
                continue
            t, d2, proj_pt = _point_to_segment_projection(
                eff_x, eff_y, float(x0), float(y0), float(x1), float(y1)
            )
            if best_d2 is None or d2 < best_d2:
                best_d2 = d2
                best_frame = float(f0) + t * (float(f1) - float(f0))
                best_pt = proj_pt

        if best_pt is not None:
            raw_delta = best_frame - anchor_f
            return (sign * raw_delta, "arc", best_pt)

    fallback_delta = dx_total / max(1.0, float(px_per_frame_fallback))
    return (sign * fallback_delta, "horizontal", None)


def _sample_polyline_3d(frame_samples_3d, query_frame):
    """Linearly interpolate a 3D world position from sorted ``(frame, (x, y, z))``."""
    if not frame_samples_3d:
        return (0.0, 0.0, 0.0)
    qf = float(query_frame)
    if qf <= frame_samples_3d[0][0]:
        return tuple(float(v) for v in frame_samples_3d[0][1])
    if qf >= frame_samples_3d[-1][0]:
        return tuple(float(v) for v in frame_samples_3d[-1][1])
    frames = [float(item[0]) for item in frame_samples_3d]
    pos = bisect.bisect_right(frames, qf)
    i0 = max(0, min(len(frames) - 2, pos - 1))
    f0, p0 = frames[i0], frame_samples_3d[i0][1]
    f1, p1 = frames[i0 + 1], frame_samples_3d[i0 + 1][1]
    span = f1 - f0
    if span <= 1e-9:
        return tuple(float(v) for v in p0)
    frac = (qf - f0) / span
    return (
        float(p0[0]) + frac * (float(p1[0]) - float(p0[0])),
        float(p0[1]) + frac * (float(p1[1]) - float(p0[1])),
        float(p0[2]) + frac * (float(p1[2]) - float(p0[2])),
    )


def sample_warped_world_positions(
    frame_samples_3d,
    anchor_frame,
    delta_frames,
    reach_frames,
    profile="smooth",
):
    """Compute previewed integer-frame 3D bead positions under time-offset falloff.

    Returns a list of ``(frame_int, (wx, wy, wz))``.
    """
    if not frame_samples_3d:
        return ()
    if abs(float(delta_frames)) <= EPSILON:
        return tuple((int(round(f)), tuple(pos)) for f, pos in frame_samples_3d)

    u_grid, t_out = _build_monotonic_warp_table(
        float(anchor_frame),
        float(delta_frames),
        float(reach_frames),
        profile=profile,
    )
    warped = []
    for frame_val, _orig_pos in frame_samples_3d:
        u_src = invert_warp_frame(float(frame_val), u_grid, t_out)
        pos = _sample_polyline_3d(frame_samples_3d, u_src)
        warped.append((int(round(frame_val)), pos))
    return tuple(warped)


def declutter_screen_labels(labels, min_dist_px=34.0):
    """Filter overlapping screen labels, keeping higher-priority items first.

    ``labels`` is a sequence of dicts containing ``'x'``, ``'y'``, ``'priority'``,
    ``'text'``, and optional style fields.
    """
    if not labels:
        return ()
    ordered = sorted(
        labels,
        key=lambda item: float(item.get("priority", 0.0)),
        reverse=True,
    )
    kept = []
    min_d2 = float(min_dist_px) * float(min_dist_px)
    for item in ordered:
        lx = float(item["x"])
        ly = float(item["y"])
        if any(
            ((lx - float(other["x"])) ** 2) + ((ly - float(other["y"])) ** 2) < min_d2
            for other in kept
        ):
            continue
        kept.append(item)
    return tuple(kept)


def heat_color_for_weight(weight):
    """Interpolate cyan -> coral -> gold across falloff weight in [0, 1]."""
    w = max(0.0, min(1.0, float(weight)))
    if w >= 0.5:
        t = (w - 0.5) * 2.0
        r = 255
        g = int(round(120 + t * (205 - 120)))
        b = int(round(65 + t * (55 - 65)))
        a = int(round(205 + t * 40))
    else:
        t = w * 2.0
        r = int(round(85 + t * (255 - 85)))
        g = int(round(195 + t * (120 - 195)))
        b = int(round(245 + t * (65 - 245)))
        a = int(round(115 + t * 90))
    return (r, g, b, a)


def build_hud_falloff_ribbon(
    key_frames,
    anchor_frame,
    delta_frames,
    reach_frames,
    profile="smooth",
    key_shifts_by_frame=None,
):
    """Build normalized [0..1] 1D timeline + falloff bell-curve data for HUD."""
    anchor_f = float(anchor_frame)
    reach_f = max(0.0, float(reach_frames))
    delta_f = float(delta_frames)
    span_half = max(reach_f + abs(delta_f) + 3.0, 8.0)
    t_min = anchor_f - span_half
    t_max = anchor_f + span_half
    span = max(1e-6, t_max - t_min)

    def _norm(f):
        return max(0.0, min(1.0, (float(f) - t_min) / span))

    bell_points = []
    steps = 48
    for i in range(steps + 1):
        u = float(i) / float(steps)
        f = t_min + u * span
        w = evaluate_falloff_weight(abs(f - anchor_f), reach_f, profile)
        bell_points.append((u, float(w)))

    shifts = dict(key_shifts_by_frame or {})
    ticks = []
    for kf in key_frames or ():
        f_orig = float(kf)
        if f_orig < t_min or f_orig > t_max:
            continue
        f_new = float(shifts.get(kf, f_orig))
        w = evaluate_falloff_weight(abs(f_orig - anchor_f), reach_f, profile)
        ticks.append(
            {
                "u_orig": _norm(f_orig),
                "u_new": _norm(f_new),
                "weight": float(w),
                "is_anchor": abs(f_orig - anchor_f) <= 0.1,
            }
        )

    return {
        "bell": tuple(bell_points),
        "anchor_u": _norm(anchor_f),
        "anchor_new_u": _norm(anchor_f + delta_f),
        "reach_left_u": _norm(anchor_f - reach_f),
        "reach_right_u": _norm(anchor_f + reach_f),
        "ticks": tuple(ticks),
    }
