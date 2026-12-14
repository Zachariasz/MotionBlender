"""Pure 3D math for Motion Path Smooth and Grab brushes."""

from __future__ import absolute_import

import math

from ..object_transforms.targets import (
    GLOBAL_AXES,
    closest_axis_param,
    dot,
    intersect_ray_plane,
    length,
    multiply,
    screen_ray,
    subtract,
)


ALL_AXES = frozenset(("x", "y", "z"))
AXIS_ORDER = ("x", "y", "z")
AXIS_INDEX = {"x": 0, "y": 1, "z": 2}
EPSILON = 1e-6

SUPPORTED_FALLOFFS = ("smooth", "sphere", "linear", "sharp")
FALLOFF_LABELS = {
    "smooth": "Smooth",
    "sphere": "Sphere",
    "linear": "Linear",
    "sharp": "Sharp",
}


def clamp(value, minimum, maximum):
    return max(float(minimum), min(float(maximum), float(value)))


class MotionPathAxisConstraint(object):
    """2-state world-space single-axis (X/Y/Z) and plane-exclusion (Shift+X/Y/Z)."""

    def __init__(self, active_axes=None):
        if active_axes is not None:
            valid = frozenset(
                str(a).lower() for a in active_axes if str(a).lower() in ALL_AXES
            )
            self.active_axes = valid if valid else ALL_AXES
        else:
            self.active_axes = ALL_AXES

    @staticmethod
    def accepts(axis):
        return str(axis or "").lower() in ALL_AXES

    def reset(self):
        self.active_axes = ALL_AXES

    def toggle(self, axis, exclude=False):
        axis = str(axis or "").lower()
        if not self.accepts(axis):
            return False
        target = ALL_AXES - frozenset((axis,)) if exclude else frozenset((axis,))
        if self.active_axes == target:
            self.active_axes = ALL_AXES
        else:
            self.active_axes = target
        return True

    @property
    def ordered_axes(self):
        return tuple(a for a in AXIS_ORDER if a in self.active_axes)

    @property
    def single_axis(self):
        if len(self.active_axes) == 1:
            return next(iter(self.active_axes))
        return None

    @property
    def excluded_axis(self):
        if len(self.active_axes) == 2:
            missing = ALL_AXES - self.active_axes
            if len(missing) == 1:
                return next(iter(missing))
        return None

    @property
    def label(self):
        ordered = self.ordered_axes
        if len(ordered) == 3:
            return "ALL XYZ"
        if len(ordered) == 1:
            return "AXIS %s" % ordered[0].upper()
        return "PLANE %s" % "".join(a.upper() for a in ordered)

    def mask_delta(self, delta_vec3):
        return [
            float(delta_vec3[idx]) if AXIS_ORDER[idx] in self.active_axes else 0.0
            for idx in range(3)
        ]


def time_window_bounds(current_ticks, frame_ticks, window_frames):
    """Return inclusive ``(min_ticks, max_ticks)`` around ``current_ticks``."""
    if current_ticks is None:
        return None
    half = max(1, int(round(max(1, int(frame_ticks)) * max(1, int(window_frames)))))
    center = int(current_ticks)
    return (center - half, center + half)


def compute_grab_falloff(normalized_dist, falloff="smooth"):
    """Evaluate Blender-style normalized falloff weight for u in [0, 1)."""
    u = float(normalized_dist)
    if u >= 1.0:
        return 0.0
    u = max(0.0, u)
    kind = str(falloff or "smooth").strip().lower()
    if kind == "sphere":
        return math.sqrt(max(0.0, 1.0 - (u * u)))
    if kind == "linear":
        return 1.0 - u
    if kind == "sharp":
        return (1.0 - u) ** 2
    return (1.0 - (u * u)) ** 2


def _in_time_bounds(time_ticks, time_bounds, loop_period=None):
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


def compute_3d_smooth_step_updates(
    points_world,
    screen_points,
    times,
    locked_mask,
    local_cursor,
    radius_px,
    strength,
    active_axes=ALL_AXES,
    time_bounds=None,
    loop_axes=None,
    loop_offset_world=(0.0, 0.0, 0.0),
    pin_endpoints=True,
):
    """Compute time-weighted 3D Laplacian relax updates for keys under the brush.

    On non-looped curves, endpoints (``0`` and ``N-1``) are always kept pinned.
    When ``loop_axes`` is non-empty:
    - With ``pin_endpoints=True`` (default), endpoints remain fixed while seam
      neighbors (``1`` and ``N-2``) smooth coupled across the loop seam so
      incoming/outgoing velocities stay C1 continuous.
    - With ``pin_endpoints=False``, endpoints ``0`` and ``N-1`` smooth together
      as one fused cyclic seam vertex preserving ``loop_offset_world``.

    Points outside ``time_bounds`` (wrapped periodically when looped), locked
    keys, and behind-camera points (``None``) are skipped.
    Returns ``(updates_by_grid_index, highlights_2d)``.
    """
    count = len(points_world)
    if count < 3 or local_cursor is None:
        return {}, ()

    cx, cy = float(local_cursor[0]), float(local_cursor[1])
    radius = max(1.0, float(radius_px))
    radius_sq = radius * radius
    eff_strength = clamp(strength, 0.0, 1.0)
    axes_mask = tuple(AXIS_INDEX[a] for a in AXIS_ORDER if a in active_axes)
    if not axes_mask:
        return {}, ()

    loop_axis_indices = frozenset(
        AXIS_INDEX[a] for a in AXIS_ORDER if loop_axes and a in loop_axes
    )
    has_loop = bool(loop_axis_indices)
    loop_period = None
    if has_loop and len(times) >= count:
        span = int(times[count - 1]) - int(times[0])
        if span > 0:
            loop_period = span

    def _is_locked(idx):
        return bool(
            locked_mask is not None and idx < len(locked_mask) and locked_mask[idx]
        )

    def _probe_brush(idx):
        if _is_locked(idx):
            return False, 0.0, None
        if not _in_time_bounds(times[idx], time_bounds, loop_period=loop_period):
            return False, 0.0, None
        sp = screen_points[idx] if idx < len(screen_points) else None
        if sp is None:
            return False, 0.0, None
        px, py = float(sp[0]), float(sp[1])
        dx_px = px - cx
        dy_px = py - cy
        dist_sq = (dx_px * dx_px) + (dy_px * dy_px)
        if dist_sq > radius_sq:
            return False, 0.0, None
        normalized = dist_sq / radius_sq
        falloff = (1.0 - normalized) ** 2
        return True, eff_strength * falloff, (px, py)

    updates = {}
    highlights = []
    alpha_by_pos = {}
    lap_targets = {}

    for pos in range(1, count - 1):
        inside, alpha, pt2 = _probe_brush(pos)
        if not inside:
            continue
        highlights.append(pt2)
        if alpha <= EPSILON:
            continue

        dt_left = abs(float(times[pos] - times[pos - 1]))
        dt_right = abs(float(times[pos + 1] - times[pos]))
        denom = dt_left + dt_right
        if denom <= EPSILON:
            continue

        prev_w = points_world[pos - 1]
        cur_w = points_world[pos]
        next_w = points_world[pos + 1]

        target_w = [float(cur_w[0]), float(cur_w[1]), float(cur_w[2])]
        for c in axes_mask:
            target_w[c] = (
                (dt_right * float(prev_w[c])) + (dt_left * float(next_w[c]))
            ) / denom
        alpha_by_pos[pos] = alpha
        lap_targets[pos] = target_w

    end0_locked = _is_locked(0)
    end_last_locked = _is_locked(count - 1)
    effective_pin = bool(pin_endpoints) or end0_locked or end_last_locked

    # Pinned loop seam: couple keys 1 and N-2 across the fixed endpoints (0 / N-1)
    # so incoming and outgoing velocities match without moving 0 or N-1.
    if has_loop and effective_pin and count >= 4:
        idx_first = 1
        idx_last = count - 2
        a_first = alpha_by_pos.get(idx_first, 0.0)
        a_last = alpha_by_pos.get(idx_last, 0.0)
        if a_first > EPSILON or a_last > EPSILON:
            dt_out = abs(float(times[1] - times[0]))
            dt_in = abs(float(times[count - 1] - times[count - 2]))
            dt_seam = dt_in + dt_out
            if dt_seam > EPSILON:
                p0_w = points_world[0]
                p_end_w = points_world[count - 1]
                for c in axes_mask:
                    if c not in loop_axis_indices:
                        continue
                    q1 = (
                        lap_targets[idx_first][c]
                        if a_first > EPSILON
                        else float(points_world[idx_first][c])
                    )
                    q_last = (
                        lap_targets[idx_last][c]
                        if a_last > EPSILON
                        else float(points_world[idx_last][c])
                    )
                    err = (
                        (dt_out * (q_last - float(p_end_w[c])))
                        + (dt_in * (q1 - float(p0_w[c])))
                    ) / dt_seam
                    if a_first > EPSILON:
                        lap_targets[idx_first][c] = q1 - err
                    if a_last > EPSILON:
                        lap_targets[idx_last][c] = q_last - err

    for pos, target_w in lap_targets.items():
        alpha = alpha_by_pos[pos]
        cur_w = points_world[pos]
        new_w = [float(cur_w[0]), float(cur_w[1]), float(cur_w[2])]
        changed = False
        for c in axes_mask:
            delta_c = alpha * (float(target_w[c]) - float(cur_w[c]))
            if abs(delta_c) > EPSILON:
                new_w[c] = float(cur_w[c]) + delta_c
                changed = True
        if changed:
            updates[int(pos)] = new_w

    # Unlocked loop seam: smooth 0 and N-1 together as one fused cyclic vertex
    # using cyclic neighbors (N-2 - offset) and 1.
    if has_loop and not effective_pin:
        in_0, a_0, pt_0 = _probe_brush(0)
        in_end, a_end, pt_end = _probe_brush(count - 1)
        if in_0 or in_end:
            sp_0 = screen_points[0] if len(screen_points) > 0 else None
            sp_end = screen_points[count - 1] if count - 1 < len(screen_points) else None
            if pt_0 is not None:
                highlights.append(pt_0)
            elif sp_0 is not None:
                highlights.append((float(sp_0[0]), float(sp_0[1])))
            if pt_end is not None and pt_end != pt_0:
                highlights.append(pt_end)
            elif sp_end is not None:
                end_xy = (float(sp_end[0]), float(sp_end[1]))
                if end_xy != pt_0 and (sp_0 is None or end_xy != (float(sp_0[0]), float(sp_0[1]))):
                    highlights.append(end_xy)

            alpha_seam = max(a_0, a_end)
            if alpha_seam > EPSILON:
                dt_out = abs(float(times[1] - times[0]))
                dt_in = abs(float(times[count - 1] - times[count - 2]))
                dt_seam = dt_in + dt_out
                if dt_seam > EPSILON:
                    cur_0 = points_world[0]
                    cur_end = points_world[count - 1]
                    prev_w = points_world[count - 2]
                    next_w = points_world[1]
                    new_0 = [float(cur_0[0]), float(cur_0[1]), float(cur_0[2])]
                    new_end = [float(cur_end[0]), float(cur_end[1]), float(cur_end[2])]
                    changed_0 = False
                    changed_end = False
                    for c in axes_mask:
                        if c not in loop_axis_indices:
                            continue
                        off_c = float(loop_offset_world[c])
                        virt_prev = float(prev_w[c]) - off_c
                        target_0 = (
                            (dt_out * virt_prev) + (dt_in * float(next_w[c]))
                        ) / dt_seam
                        target_end = target_0 + off_c
                        d0 = alpha_seam * (target_0 - new_0[c])
                        d_end = alpha_seam * (target_end - new_end[c])
                        if abs(d0) > EPSILON:
                            new_0[c] += d0
                            changed_0 = True
                        if abs(d_end) > EPSILON:
                            new_end[c] += d_end
                            changed_end = True
                    if changed_0:
                        updates[0] = new_0
                    if changed_end:
                        updates[count - 1] = new_end

    return updates, tuple(highlights)


def capture_3d_grab_weights(
    points_world,
    screen_points,
    times,
    locked_mask,
    local_cursor,
    radius_px,
    strength,
    falloff="smooth",
    time_bounds=None,
    loop_period=None,
    pin_endpoints=False,
    sync_loop_endpoints=False,
):
    """Capture per-grid-index grab weights at stroke start for one 3D trajectory.

    On non-looped curves, endpoints (``0`` and ``N-1``) are movable by default.
    When ``pin_endpoints=True``, endpoints are excluded. When
    ``sync_loop_endpoints=True`` and ``pin_endpoints=False``, endpoints ``0``
    and ``N-1`` receive a synchronized weight ``max(w_0, w_{N-1})`` so they
    translate together without tearing the loop.
    Returns ``(weights_by_pos, highlights_2d, anchor_centroid_world)``.
    """
    count = len(points_world)
    if count == 0 or local_cursor is None:
        return {}, (), None

    cx, cy = float(local_cursor[0]), float(local_cursor[1])
    radius = max(1.0, float(radius_px))
    eff_strength = clamp(strength, 0.0, 1.0)

    def _is_locked(idx):
        return bool(
            locked_mask is not None and idx < len(locked_mask) and locked_mask[idx]
        )

    weights = {}
    highlights_by_pos = {}

    for pos in range(count):
        if pin_endpoints and (pos == 0 or pos == count - 1):
            continue
        if _is_locked(pos):
            continue
        if not _in_time_bounds(times[pos], time_bounds, loop_period=loop_period):
            continue
        sp = screen_points[pos] if pos < len(screen_points) else None
        if sp is None:
            continue

        px, py = float(sp[0]), float(sp[1])
        dist = math.hypot(px - cx, py - cy)
        if dist >= radius:
            continue

        alpha = eff_strength * compute_grab_falloff(dist / radius, falloff)
        if alpha <= EPSILON:
            continue

        weights[int(pos)] = float(alpha)
        highlights_by_pos[int(pos)] = (px, py)

    if sync_loop_endpoints and not pin_endpoints and count >= 2:
        last_idx = count - 1
        if _is_locked(0) or _is_locked(last_idx):
            weights.pop(0, None)
            weights.pop(last_idx, None)
            highlights_by_pos.pop(0, None)
            highlights_by_pos.pop(last_idx, None)
        elif 0 in weights or last_idx in weights:
            w_seam = max(weights.get(0, 0.0), weights.get(last_idx, 0.0))
            weights[0] = float(w_seam)
            weights[last_idx] = float(w_seam)
            for end_idx in (0, last_idx):
                if end_idx not in highlights_by_pos and end_idx < len(screen_points):
                    sp = screen_points[end_idx]
                    if sp is not None:
                        highlights_by_pos[end_idx] = (float(sp[0]), float(sp[1]))

    weighted_sum = [0.0, 0.0, 0.0]
    weight_total = 0.0
    for pos, alpha in weights.items():
        w_pt = points_world[pos]
        weighted_sum[0] += float(w_pt[0]) * alpha
        weighted_sum[1] += float(w_pt[1]) * alpha
        weighted_sum[2] += float(w_pt[2]) * alpha
        weight_total += alpha

    if weight_total <= EPSILON:
        return {}, (), None

    highlights = tuple(highlights_by_pos[pos] for pos in sorted(highlights_by_pos))
    centroid = [
        weighted_sum[0] / weight_total,
        weighted_sum[1] / weight_total,
        weighted_sum[2] / weight_total,
    ]
    return weights, highlights, centroid


def compute_3d_grab_world_delta(
    camera,
    rect,
    inv_view_proj,
    view_depth,
    anchor_world,
    start_cursor_global,
    effective_cursor_global,
    active_axes=ALL_AXES,
):
    """Map global screen drag delta to a 3D world-space displacement vector."""
    if (
        inv_view_proj is None
        or rect is None
        or anchor_world is None
        or start_cursor_global is None
        or effective_cursor_global is None
    ):
        return [0.0, 0.0, 0.0]

    dx_px = float(effective_cursor_global[0]) - float(start_cursor_global[0])
    dy_px = float(effective_cursor_global[1]) - float(start_cursor_global[1])
    if abs(dx_px) <= 1e-9 and abs(dy_px) <= 1e-9:
        return [0.0, 0.0, 0.0]

    ray0 = screen_ray(camera, start_cursor_global, rect, inv_view_proj)
    ray1 = screen_ray(camera, effective_cursor_global, rect, inv_view_proj)
    if ray0 is None or ray1 is None:
        return [0.0, 0.0, 0.0]

    def _camera_plane_delta():
        p0 = intersect_ray_plane(ray0[0], ray0[1], anchor_world, view_depth)
        p1 = intersect_ray_plane(ray1[0], ray1[1], anchor_world, view_depth)
        if p0 is None or p1 is None:
            return [0.0, 0.0, 0.0]
        return subtract(p1, p0)

    axes = frozenset(active_axes or ALL_AXES)
    if len(axes) == 1:
        axis = next(iter(axes))
        axis_dir = GLOBAL_AXES[axis]
        t0 = closest_axis_param(ray0[0], ray0[1], anchor_world, axis_dir)
        t1 = closest_axis_param(ray1[0], ray1[1], anchor_world, axis_dir)
        if t0 is not None and t1 is not None:
            return multiply(axis_dir, t1 - t0)
        cam_delta = _camera_plane_delta()
        return multiply(axis_dir, dot(cam_delta, axis_dir))

    if len(axes) == 2:
        missing = ALL_AXES - axes
        excluded = next(iter(missing)) if len(missing) == 1 else None
        if excluded is not None:
            plane_normal = GLOBAL_AXES[excluded]
            if (
                abs(dot(ray0[1], plane_normal)) > 0.08
                and abs(dot(ray1[1], plane_normal)) > 0.08
            ):
                p0 = intersect_ray_plane(ray0[0], ray0[1], anchor_world, plane_normal)
                p1 = intersect_ray_plane(ray1[0], ray1[1], anchor_world, plane_normal)
                if p0 is not None and p1 is not None:
                    delta = subtract(p1, p0)
                    # Guard against extreme horizon projection blowups
                    cam_delta = _camera_plane_delta()
                    cam_len = max(1.0, length(cam_delta))
                    if length(delta) <= cam_len * 12.0:
                        return [
                            float(delta[idx]) if AXIS_ORDER[idx] in axes else 0.0
                            for idx in range(3)
                        ]
        cam_delta = _camera_plane_delta()
        return [
            float(cam_delta[idx]) if AXIS_ORDER[idx] in axes else 0.0
            for idx in range(3)
        ]

    return _camera_plane_delta()


def compute_3d_grab_world_targets(start_world_points, weights_by_pos, world_delta):
    """Apply weighted ``world_delta`` to captured starting 3D world positions."""
    if not weights_by_pos:
        return {}
    dx, dy, dz = float(world_delta[0]), float(world_delta[1]), float(world_delta[2])
    targets = {}
    for pos, weight in weights_by_pos.items():
        idx = int(pos)
        if idx < 0 or idx >= len(start_world_points):
            continue
        base = start_world_points[idx]
        w = float(weight)
        targets[idx] = [
            float(base[0]) + (w * dx),
            float(base[1]) + (w * dy),
            float(base[2]) + (w * dz),
        ]
    return targets
