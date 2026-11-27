"""Pure-Python 2D (Time + Value) Virtual Warp Curve mathematics.

This module has zero ``pyfbsdk`` or Qt dependencies so every mathematical
invariant—zero-loss identity at zero deltas, overshoot-free PCHIP interpolation,
strictly monotonic time warping, analytical chain-rule derivatives, zero-pop
node insertion, and prominence-based extrema seeding—can be verified offline.
"""

from __future__ import absolute_import

from bisect import bisect_right
import math


SUPPORTED_INTERPOLATIONS = ("pchip", "catmull_rom", "linear")
EPSILON = 1e-9
MIN_TIME_DERIVATIVE = 1e-4


class WarpControlNode(object):
    """Single control handle along a curve's virtual warp spline."""

    __slots__ = (
        "initial_time",
        "time_ticks",
        "base_value",
        "delta_value",
        "pinned",
        "is_extremum",
        "is_boundary",
    )

    def __init__(
        self,
        initial_time,
        base_value,
        delta_value=0.0,
        time_ticks=None,
        pinned=False,
        is_extremum=False,
        is_boundary=False,
    ):
        self.initial_time = int(initial_time)
        self.time_ticks = (
            int(initial_time) if time_ticks is None else int(time_ticks)
        )
        self.base_value = float(base_value)
        self.delta_value = float(delta_value)
        self.pinned = bool(pinned)
        self.is_extremum = bool(is_extremum)
        self.is_boundary = bool(is_boundary)

    @property
    def value(self):
        return self.base_value + self.delta_value

    @property
    def delta_time(self):
        return int(self.time_ticks - self.initial_time)

    def clone(self):
        return WarpControlNode(
            initial_time=self.initial_time,
            base_value=self.base_value,
            delta_value=self.delta_value,
            time_ticks=self.time_ticks,
            pinned=self.pinned,
            is_extremum=self.is_extremum,
            is_boundary=self.is_boundary,
        )


def _clamp(value, minimum, maximum):
    return max(float(minimum), min(float(maximum), float(value)))


def _endpoint_pchip_slope(h0, h1, d0, d1):
    """Fritsch-Carlson non-centered 3-point endpoint slope with shape clamp."""
    if d0 == 0.0:
        return 0.0
    slope = (((2.0 * h0) + h1) * d0 - (h0 * d1)) / max(EPSILON, h0 + h1)
    if (slope * d0) <= 0.0:
        return 0.0
    if (d0 * d1) <= 0.0 and abs(slope) > abs(3.0 * d0):
        return 3.0 * d0
    if abs(slope) > abs(3.0 * d0):
        return 3.0 * d0
    return slope


def compute_pchip_slopes(xs, ys, clamp_left_slope=None, clamp_right_slope=None):
    """Compute overshoot-free Fritsch-Carlson monotone cubic Hermite slopes."""
    count = len(xs)
    if count < 2:
        return [0.0] * count

    hs = [float(xs[i + 1] - xs[i]) for i in range(count - 1)]
    ds = [
        (float(ys[i + 1]) - float(ys[i])) / max(EPSILON, hs[i])
        for i in range(count - 1)
    ]

    if count == 2:
        s0 = ds[0] if clamp_left_slope is None else float(clamp_left_slope)
        s1 = ds[0] if clamp_right_slope is None else float(clamp_right_slope)
        return [s0, s1]

    slopes = [0.0] * count
    for i in range(1, count - 1):
        d_prev = ds[i - 1]
        d_next = ds[i]
        if (d_prev * d_next) <= 0.0:
            slopes[i] = 0.0
            continue
        w1 = (2.0 * hs[i]) + hs[i - 1]
        w2 = hs[i] + (2.0 * hs[i - 1])
        denom = (w1 / d_prev) + (w2 / d_next)
        if abs(denom) <= EPSILON:
            slopes[i] = 0.0
        else:
            slopes[i] = (w1 + w2) / denom

    if clamp_left_slope is not None:
        slopes[0] = float(clamp_left_slope)
    else:
        slopes[0] = _endpoint_pchip_slope(hs[0], hs[1], ds[0], ds[1])

    if clamp_right_slope is not None:
        slopes[-1] = float(clamp_right_slope)
    else:
        slopes[-1] = _endpoint_pchip_slope(hs[-1], hs[-2], ds[-1], ds[-2])

    return slopes


def compute_catmull_rom_slopes(
    xs,
    ys,
    tension=0.0,
    clamp_left_slope=None,
    clamp_right_slope=None,
):
    """Compute smooth non-uniform Catmull-Rom tangent slopes."""
    count = len(xs)
    if count < 2:
        return [0.0] * count

    factor = 1.0 - _clamp(tension, -1.0, 1.0)
    slopes = [0.0] * count
    for i in range(count):
        if i == 0:
            if clamp_left_slope is not None:
                slopes[i] = float(clamp_left_slope)
            else:
                h = max(EPSILON, float(xs[1] - xs[0]))
                slopes[i] = factor * (float(ys[1]) - float(ys[0])) / h
        elif i == count - 1:
            if clamp_right_slope is not None:
                slopes[i] = float(clamp_right_slope)
            else:
                h = max(EPSILON, float(xs[-1] - xs[-2]))
                slopes[i] = factor * (float(ys[-1]) - float(ys[-2])) / h
        else:
            span = max(EPSILON, float(xs[i + 1] - xs[i - 1]))
            slopes[i] = factor * (float(ys[i + 1]) - float(ys[i - 1])) / span
    return slopes


def evaluate_piecewise_spline(xs, ys, slopes, x, mode="pchip", outside_slope=0.0):
    """Evaluate a piecewise cubic/linear spline and its derivative wrt ``x``."""
    count = len(xs)
    if count == 0:
        return 0.0, float(outside_slope)
    x = float(x)
    if count == 1:
        return float(ys[0]), float(outside_slope)
    if x <= float(xs[0]):
        return float(ys[0]), float(outside_slope)
    if x >= float(xs[-1]):
        return float(ys[-1]), float(outside_slope)

    seg = bisect_right(xs, x) - 1
    if seg < 0:
        seg = 0
    elif seg >= count - 1:
        seg = count - 2

    x0 = float(xs[seg])
    x1 = float(xs[seg + 1])
    h = x1 - x0
    if h <= EPSILON:
        return float(ys[seg]), float(outside_slope)

    y0 = float(ys[seg])
    y1 = float(ys[seg + 1])
    u = (x - x0) / h

    if str(mode or "pchip").lower() == "linear":
        slope = (y1 - y0) / h
        return y0 + (u * (y1 - y0)), slope

    m0 = float(slopes[seg])
    m1 = float(slopes[seg + 1])
    u2 = u * u
    u3 = u2 * u

    h00 = (2.0 * u3) - (3.0 * u2) + 1.0
    h10 = u3 - (2.0 * u2) + u
    h01 = (-2.0 * u3) + (3.0 * u2)
    h11 = u3 - u2
    value = (h00 * y0) + (h10 * h * m0) + (h01 * y1) + (h11 * h * m1)

    dh00 = (6.0 * u2) - (6.0 * u)
    dh10 = (3.0 * u2) - (4.0 * u) + 1.0
    dh01 = (-6.0 * u2) + (6.0 * u)
    dh11 = (3.0 * u2) - (2.0 * u)
    deriv = ((dh00 * y0) + (dh01 * y1)) / h + (dh10 * m0) + (dh11 * m1)
    return value, deriv


def build_warp_evaluators(
    nodes,
    mode="pchip",
    clamp_left_delta_slope=False,
    clamp_right_delta_slope=False,
):
    """Build reusable ``(eval_time, eval_delta)`` callables for ``nodes``.

    Time warping always uses strictly monotone interpolation (PCHIP, or Linear
    when ``mode == 'linear'``) so timestamps can never invert or fold over.
    """
    ordered = sorted(nodes, key=lambda node: node.initial_time)
    if len(ordered) < 2:
        return (
            lambda t: (float(t), 1.0),
            lambda t: (0.0, 0.0),
        )

    xs = [float(node.initial_time) for node in ordered]
    ts = [float(node.time_ticks) for node in ordered]
    dys = [float(node.delta_value) for node in ordered]

    mode_key = str(mode or "pchip").strip().lower()
    if mode_key not in SUPPORTED_INTERPOLATIONS:
        mode_key = "pchip"

    time_mode = "linear" if mode_key == "linear" else "pchip"
    left_time_slope = (
        1.0
        if (clamp_left_delta_slope and ordered[0].delta_time == 0)
        else None
    )
    right_time_slope = (
        1.0
        if (clamp_right_delta_slope and ordered[-1].delta_time == 0)
        else None
    )
    if time_mode == "pchip":
        time_slopes = compute_pchip_slopes(
            xs,
            ts,
            clamp_left_slope=left_time_slope,
            clamp_right_slope=right_time_slope,
        )
        # Guarantee strictly positive boundary slopes when clamped near steep
        # segments so Fritsch-Carlson monotonicity holds strictly.
        for idx in range(len(time_slopes)):
            if time_slopes[idx] < MIN_TIME_DERIVATIVE:
                time_slopes[idx] = MIN_TIME_DERIVATIVE
    else:
        time_slopes = [1.0] * len(xs)

    left_dy_slope = (
        0.0
        if (clamp_left_delta_slope and abs(ordered[0].delta_value) <= EPSILON)
        else None
    )
    right_dy_slope = (
        0.0
        if (clamp_right_delta_slope and abs(ordered[-1].delta_value) <= EPSILON)
        else None
    )
    if mode_key == "pchip":
        delta_slopes = compute_pchip_slopes(
            xs,
            dys,
            clamp_left_slope=left_dy_slope,
            clamp_right_slope=right_dy_slope,
        )
    elif mode_key == "catmull_rom":
        delta_slopes = compute_catmull_rom_slopes(
            xs,
            dys,
            clamp_left_slope=left_dy_slope,
            clamp_right_slope=right_dy_slope,
        )
    else:
        delta_slopes = [0.0] * len(xs)

    has_time_warp = any(node.delta_time != 0 for node in ordered)
    has_value_warp = any(abs(node.delta_value) > EPSILON for node in ordered)

    if not has_time_warp:
        def eval_time(t0):
            return float(t0), 1.0
    else:
        def eval_time(t0):
            t_val = float(t0)
            if t_val <= xs[0]:
                return t_val + (ts[0] - xs[0]), 1.0
            if t_val >= xs[-1]:
                return t_val + (ts[-1] - xs[-1]), 1.0
            val, deriv = evaluate_piecewise_spline(
                xs,
                ts,
                time_slopes,
                t_val,
                mode=time_mode,
                outside_slope=1.0,
            )
            return val, max(MIN_TIME_DERIVATIVE, deriv)

    if not has_value_warp:
        def eval_delta(_t0):
            return 0.0, 0.0
    else:
        def eval_delta(t0):
            return evaluate_piecewise_spline(
                xs,
                dys,
                delta_slopes,
                float(t0),
                mode=mode_key,
                outside_slope=0.0,
            )

    return eval_time, eval_delta


def invert_time_warp(
    nodes,
    target_warped_time,
    mode="pchip",
    clamp_left_delta_slope=False,
    clamp_right_delta_slope=False,
):
    """Invert the strictly monotone time warp ``T(t0) = target_warped_time``."""
    ordered = sorted(nodes, key=lambda node: node.initial_time)
    if len(ordered) < 2:
        return float(target_warped_time)

    target = float(target_warped_time)
    if target <= float(ordered[0].time_ticks):
        return float(ordered[0].initial_time) + (
            target - float(ordered[0].time_ticks)
        )
    if target >= float(ordered[-1].time_ticks):
        return float(ordered[-1].initial_time) + (
            target - float(ordered[-1].time_ticks)
        )

    eval_time, _eval_delta = build_warp_evaluators(
        ordered,
        mode=mode,
        clamp_left_delta_slope=clamp_left_delta_slope,
        clamp_right_delta_slope=clamp_right_delta_slope,
    )

    lo = float(ordered[0].initial_time)
    hi = float(ordered[-1].initial_time)
    for _ in range(36):
        mid = 0.5 * (lo + hi)
        val, _deriv = eval_time(mid)
        if abs(val - target) <= 0.25:
            return mid
        if val < target:
            lo = mid
        else:
            hi = mid
    return 0.5 * (lo + hi)


def compute_visual_backbone(keys, smooth_passes=None):
    """Build a lightly smoothed visual anchor curve ``[(t, y), ...]`` from ``keys``.

    ``keys`` is an ordered sequence of ``(time_ticks, value)`` pairs.  Endpoints
    remain pinned to exact original values.  This curve is strictly for visual
    placement of control handles—it never replaces the original FCurve data.
    """
    count = len(keys)
    if count == 0:
        return ()
    if count <= 2:
        return tuple((int(t), float(v)) for t, v in keys)

    times = [int(t) for t, _v in keys]
    values = [float(v) for _t, v in keys]

    if smooth_passes is None:
        if count <= 10:
            passes = 0
        elif count <= 40:
            passes = 2
        else:
            passes = min(8, max(2, count // 25))
    else:
        passes = max(0, int(smooth_passes))

    smoothed = list(values)
    for _ in range(passes):
        nxt = list(smoothed)
        for i in range(1, count - 1):
            nxt[i] = (
                (0.25 * smoothed[i - 1])
                + (0.5 * smoothed[i])
                + (0.25 * smoothed[i + 1])
            )
        smoothed = nxt

    return tuple((times[i], smoothed[i]) for i in range(count))


def evaluate_polyline(points, time_ticks):
    """Linearly sample a sorted ``[(time_ticks, value), ...]`` polyline."""
    count = len(points)
    if count == 0:
        return 0.0
    if count == 1 or time_ticks <= points[0][0]:
        return float(points[0][1])
    if time_ticks >= points[-1][0]:
        return float(points[-1][1])

    xs = [p[0] for p in points]
    idx = bisect_right(xs, time_ticks) - 1
    idx = max(0, min(count - 2, idx))
    t0, v0 = points[idx]
    t1, v1 = points[idx + 1]
    span = float(t1 - t0)
    if span <= EPSILON:
        return float(v0)
    u = (float(time_ticks) - float(t0)) / span
    return float(v0) + (u * (float(v1) - float(v0)))


def _candidate_prominence(values, idx, is_max):
    """Estimate topological prominence of a local extremum in a 1D sequence."""
    val = values[idx]
    count = len(values)

    # Scan left until we hit a higher peak (for max) or lower valley (for min)
    left_ref = val
    for i in range(idx - 1, -1, -1):
        cur = values[i]
        if is_max:
            if cur > val:
                break
            if cur < left_ref:
                left_ref = cur
        else:
            if cur < val:
                break
            if cur > left_ref:
                left_ref = cur

    right_ref = val
    for i in range(idx + 1, count):
        cur = values[i]
        if is_max:
            if cur > val:
                break
            if cur < right_ref:
                right_ref = cur
        else:
            if cur < val:
                break
            if cur > right_ref:
                right_ref = cur

    if is_max:
        base = max(left_ref, right_ref)
        return max(0.0, val - base)
    base = min(left_ref, right_ref)
    return max(0.0, base - val)


def seed_extrema_nodes(
    keys,
    subrange=False,
    max_nodes=9,
    min_prominence_ratio=0.08,
    min_separation_ratio=0.06,
    frame_ticks=1,
):
    """Create initial control nodes at range boundaries plus salient extrema.

    ``keys`` is an ordered sequence of ``(time_ticks, value)`` covering the
    active editing range.  All returned nodes have ``delta_value == 0.0`` and
    ``time_ticks == initial_time`` (exact zero-error identity).
    """
    count = len(keys)
    if count == 0:
        return []
    if count == 1:
        t0, v0 = keys[0]
        return [
            WarpControlNode(
                initial_time=int(t0),
                base_value=float(v0),
                pinned=bool(subrange),
                is_boundary=True,
            )
        ]

    backbone = compute_visual_backbone(keys)
    start_t, start_v = backbone[0]
    end_t, end_v = backbone[-1]
    total_span = max(1, int(end_t - start_t))

    start_node = WarpControlNode(
        initial_time=start_t,
        base_value=start_v,
        pinned=bool(subrange),
        is_boundary=True,
    )
    end_node = WarpControlNode(
        initial_time=end_t,
        base_value=end_v,
        pinned=bool(subrange),
        is_boundary=True,
    )

    max_nodes = max(2, int(max_nodes))
    if count < 3 or max_nodes <= 2 or total_span <= 1:
        return [start_node, end_node]

    # Slightly stronger smoothing for extremum detection to suppress mocap noise
    detect_passes = min(14, max(3, count // 14)) if count > 12 else 1
    detect_curve = compute_visual_backbone(keys, smooth_passes=detect_passes)
    d_values = [v for _t, v in detect_curve]
    v_min = min(d_values)
    v_max = max(d_values)
    v_range = float(v_max - v_min)

    if v_range <= 1e-6:
        # Flat curve: add one midpoint handle so user can immediately arc it
        mid_idx = count // 2
        mid_t, mid_v = backbone[mid_idx]
        if start_t < mid_t < end_t:
            return [
                start_node,
                WarpControlNode(
                    initial_time=mid_t,
                    base_value=mid_v,
                    pinned=False,
                    is_extremum=False,
                ),
                end_node,
            ]
        return [start_node, end_node]

    min_sep = max(
        int(max(1, frame_ticks) * 2),
        int(round(total_span * float(min_separation_ratio))),
    )
    min_prominence = v_range * float(min_prominence_ratio)

    candidates = []
    i = 1
    while i < count - 1:
        # Collapse flat plateaus around an extremum to the plateau center
        j = i
        while j + 1 < count - 1 and abs(d_values[j + 1] - d_values[i]) <= 1e-9:
            j += 1
        left_val = d_values[i - 1]
        cur_val = d_values[i]
        right_val = d_values[j + 1]
        center = (i + j) // 2

        is_max = cur_val > left_val and cur_val > right_val
        is_min = cur_val < left_val and cur_val < right_val
        if is_max or is_min:
            prominence = _candidate_prominence(d_values, center, is_max)
            if prominence >= min_prominence:
                candidates.append((prominence, center))
        i = j + 1

    # Greedily keep the most prominent extrema respecting minimum separation
    candidates.sort(key=lambda item: item[0], reverse=True)
    chosen_indices = []
    chosen_times = [start_t, end_t]
    interior_budget = max_nodes - 2

    for _prominence, idx in candidates:
        if len(chosen_indices) >= interior_budget:
            break
        cand_t = backbone[idx][0]
        if any(abs(cand_t - existing) < min_sep for existing in chosen_times):
            continue
        chosen_indices.append(idx)
        chosen_times.append(cand_t)

    # If the curve is monotonic (no interior extrema), add one helpful midpoint
    # handle so the user can still bend the arc right away without adding first.
    if not chosen_indices and total_span >= (min_sep * 2):
        mid_idx = count // 2
        mid_t = backbone[mid_idx][0]
        if (mid_t - start_t) >= min_sep and (end_t - mid_t) >= min_sep:
            chosen_indices.append(mid_idx)

    chosen_indices.sort()
    nodes = [start_node]
    for idx in chosen_indices:
        t_val, b_val = backbone[idx]
        nodes.append(
            WarpControlNode(
                initial_time=t_val,
                base_value=b_val,
                pinned=False,
                is_extremum=True,
            )
        )
    nodes.append(end_node)
    return nodes


def seed_uniform_nodes(keys, node_count=5, subrange=False):
    """Create evenly spaced control nodes along ``keys`` with zero deltas."""
    count = len(keys)
    if count == 0:
        return []
    backbone = compute_visual_backbone(keys)
    if count == 1:
        t0, v0 = backbone[0]
        return [
            WarpControlNode(
                initial_time=t0,
                base_value=v0,
                pinned=bool(subrange),
                is_boundary=True,
            )
        ]

    start_t, start_v = backbone[0]
    end_t, end_v = backbone[-1]
    node_count = max(2, int(node_count))
    nodes = [
        WarpControlNode(
            initial_time=start_t,
            base_value=start_v,
            pinned=bool(subrange),
            is_boundary=True,
        )
    ]
    for step in range(1, node_count - 1):
        u = float(step) / float(node_count - 1)
        target_t = int(round(start_t + (u * (end_t - start_t))))
        if target_t <= nodes[-1].initial_time or target_t >= end_t:
            continue
        nodes.append(
            WarpControlNode(
                initial_time=target_t,
                base_value=evaluate_polyline(backbone, target_t),
                pinned=False,
                is_extremum=False,
            )
        )
    nodes.append(
        WarpControlNode(
            initial_time=end_t,
            base_value=end_v,
            pinned=bool(subrange),
            is_boundary=True,
        )
    )
    return nodes


def insert_node_preserving_shape(
    nodes,
    backbone,
    warped_time_ticks,
    mode="pchip",
    clamp_left_delta_slope=False,
    clamp_right_delta_slope=False,
    min_gap_ticks=1,
):
    """Insert a new node at ``warped_time_ticks`` with zero curve jump.

    Returns ``(new_nodes, inserted_index)`` or ``(list(nodes), None)`` if the
    requested time is outside the spline range or too close to an existing node.
    """
    ordered = sorted(nodes, key=lambda node: node.initial_time)
    if len(ordered) < 2:
        return ordered, None

    target_t = int(round(warped_time_ticks))
    min_gap = max(1, int(min_gap_ticks))
    if target_t <= ordered[0].time_ticks + min_gap:
        return ordered, None
    if target_t >= ordered[-1].time_ticks - min_gap:
        return ordered, None
    if any(abs(target_t - node.time_ticks) < min_gap for node in ordered):
        return ordered, None

    t0_float = invert_time_warp(
        ordered,
        target_t,
        mode=mode,
        clamp_left_delta_slope=clamp_left_delta_slope,
        clamp_right_delta_slope=clamp_right_delta_slope,
    )
    t0 = int(round(t0_float))
    if t0 <= ordered[0].initial_time or t0 >= ordered[-1].initial_time:
        return ordered, None
    if any(abs(t0 - node.initial_time) < 1 for node in ordered):
        return ordered, None

    _eval_time, eval_delta = build_warp_evaluators(
        ordered,
        mode=mode,
        clamp_left_delta_slope=clamp_left_delta_slope,
        clamp_right_delta_slope=clamp_right_delta_slope,
    )
    delta_val, _delta_deriv = eval_delta(t0_float)
    base_val = evaluate_polyline(backbone, t0)

    new_node = WarpControlNode(
        initial_time=t0,
        time_ticks=target_t,
        base_value=base_val,
        delta_value=delta_val,
        pinned=False,
        is_extremum=False,
        is_boundary=False,
    )
    result = list(ordered)
    insert_at = 0
    for idx, node in enumerate(result):
        if node.initial_time < new_node.initial_time:
            insert_at = idx + 1
        else:
            break
    result.insert(insert_at, new_node)
    return result, insert_at


def clamp_node_time_target(
    nodes,
    node_index,
    proposed_time_ticks,
    min_gap_ticks=1,
    min_bound_ticks=None,
    max_bound_ticks=None,
):
    """Clamp a dragged node's time so neighbor ordering is strictly preserved."""
    ordered = list(nodes)
    count = len(ordered)
    if node_index < 0 or node_index >= count:
        return int(round(proposed_time_ticks))

    gap = max(1, int(min_gap_ticks))
    lo = min_bound_ticks
    hi = max_bound_ticks
    if node_index > 0:
        left_limit = int(ordered[node_index - 1].time_ticks) + gap
        lo = left_limit if lo is None else max(int(lo), left_limit)
    if node_index < count - 1:
        right_limit = int(ordered[node_index + 1].time_ticks) - gap
        hi = right_limit if hi is None else min(int(hi), right_limit)

    target = int(round(proposed_time_ticks))
    if lo is not None and hi is not None and lo > hi:
        return int(ordered[node_index].time_ticks)
    if lo is not None:
        target = max(int(lo), target)
    if hi is not None:
        target = min(int(hi), target)
    return int(target)


def enforce_strictly_increasing_ticks(
    times,
    min_tick=None,
    max_tick=None,
):
    """Guarantee strictly increasing integer ticks within optional bounds."""
    count = len(times)
    if count == 0:
        return []
    result = [int(round(t)) for t in times]

    if min_tick is not None:
        result[0] = max(int(min_tick), result[0])
    for i in range(1, count):
        if result[i] <= result[i - 1]:
            result[i] = result[i - 1] + 1

    if max_tick is not None and result[-1] > int(max_tick):
        result[-1] = int(max_tick)
        for i in range(count - 2, -1, -1):
            if result[i] >= result[i + 1]:
                result[i] = result[i + 1] - 1
        if min_tick is not None and result[0] < int(min_tick):
            # Span is narrower than number of keys; preserve strict order
            # starting at min_tick.
            result[0] = int(min_tick)
            for i in range(1, count):
                if result[i] <= result[i - 1]:
                    result[i] = result[i - 1] + 1

    return result


def compute_warped_keys(
    base_keys,
    nodes,
    mode="pchip",
    ticks_per_second=46186158000.0,
    clamp_left_delta_slope=False,
    clamp_right_delta_slope=False,
    min_tick=None,
    max_tick=None,
):
    """Evaluate 2D-warped ``(time, value, left_deriv, right_deriv)`` per key.

    ``base_keys`` is a sequence of dicts or tuples containing:
    ``(time_ticks, value, left_deriv, right_deriv, is_constant)``.
    Returns a list of ``(new_time_ticks, new_value, new_left_deriv, new_right_deriv)``.
    """
    if not base_keys:
        return []

    ordered = sorted(nodes, key=lambda node: node.initial_time)
    has_time_warp = any(node.delta_time != 0 for node in ordered)
    has_value_warp = any(abs(node.delta_value) > EPSILON for node in ordered)

    if len(ordered) < 2 or (not has_time_warp and not has_value_warp):
        return [
            (int(t), float(v), float(ld), float(rd))
            for t, v, ld, rd, _const in base_keys
        ]

    eval_time, eval_delta = build_warp_evaluators(
        ordered,
        mode=mode,
        clamp_left_delta_slope=clamp_left_delta_slope,
        clamp_right_delta_slope=clamp_right_delta_slope,
    )
    tps = max(1.0, float(ticks_per_second))
    start_t0 = ordered[0].initial_time
    end_t0 = ordered[-1].initial_time

    raw_times = []
    values = []
    left_derivs = []
    right_derivs = []

    for orig_t, orig_v, orig_ld, orig_rd, is_constant in base_keys:
        if orig_t < start_t0 or orig_t > end_t0:
            raw_times.append(int(orig_t))
            values.append(float(orig_v))
            left_derivs.append(float(orig_ld))
            right_derivs.append(float(orig_rd))
            continue

        new_t_float, dt_ratio = eval_time(orig_t)
        delta_v, ddelta_per_tick = eval_delta(orig_t)

        new_v = float(orig_v) + float(delta_v)
        if is_constant:
            new_ld = float(orig_ld)
            new_rd = float(orig_rd)
        else:
            ddelta_per_sec = float(ddelta_per_tick) * tps
            inv_dt = 1.0 / max(MIN_TIME_DERIVATIVE, float(dt_ratio))
            new_ld = (float(orig_ld) + ddelta_per_sec) * inv_dt
            new_rd = (float(orig_rd) + ddelta_per_sec) * inv_dt

        raw_times.append(int(round(new_t_float)))
        values.append(new_v)
        left_derivs.append(new_ld)
        right_derivs.append(new_rd)

    if has_time_warp:
        safe_times = enforce_strictly_increasing_ticks(
            raw_times,
            min_tick=min_tick,
            max_tick=max_tick,
        )
    else:
        safe_times = raw_times

    return [
        (safe_times[i], values[i], left_derivs[i], right_derivs[i])
        for i in range(len(base_keys))
    ]


def sample_virtual_curve(
    nodes,
    backbone,
    mode="pchip",
    clamp_left_delta_slope=False,
    clamp_right_delta_slope=False,
    samples=120,
):
    """Sample ``(ghost_points, warped_points)`` polylines in ``(ticks, value)``."""
    ordered = sorted(nodes, key=lambda node: node.initial_time)
    if len(ordered) < 2:
        pts = tuple((node.time_ticks, node.value) for node in ordered)
        return pts, pts

    start_t0 = float(ordered[0].initial_time)
    end_t0 = float(ordered[-1].initial_time)
    span = end_t0 - start_t0
    if span <= EPSILON:
        pts = tuple((node.time_ticks, node.value) for node in ordered)
        return pts, pts

    eval_time, eval_delta = build_warp_evaluators(
        ordered,
        mode=mode,
        clamp_left_delta_slope=clamp_left_delta_slope,
        clamp_right_delta_slope=clamp_right_delta_slope,
    )

    sample_count = max(16, int(samples))
    # Include every exact node initial_time so the polyline passes strictly
    # through every handle without missing sharp bends.
    t0_samples = [
        start_t0 + (span * (float(i) / float(sample_count)))
        for i in range(sample_count + 1)
    ]
    for node in ordered:
        t0_samples.append(float(node.initial_time))
    t0_samples.sort()

    ghost = []
    warped = []
    last_t0 = None
    for t0 in t0_samples:
        if last_t0 is not None and abs(t0 - last_t0) <= 0.5:
            continue
        last_t0 = t0
        base_v = evaluate_polyline(backbone, t0)
        new_t, _dt_ratio = eval_time(t0)
        delta_v, _ddelta = eval_delta(t0)
        ghost.append((t0, base_v))
        warped.append((new_t, base_v + delta_v))

    return tuple(ghost), tuple(warped)
