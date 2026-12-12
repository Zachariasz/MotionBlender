"""Pure math, floor raycast, island grouping, and sparse-key planning for 3D Foot Pin."""

from __future__ import absolute_import

import math

from ..object_transforms.targets import (
    dot,
    intersect_ray_plane,
    length,
    screen_ray,
    subtract,
)
from .math_ops import clamp


FLOOR_NORMAL = (0.0, 1.0, 0.0)
MAX_RAY_DISTANCE = 1e5
MIN_RAY_FLOOR_COS = 1e-3


def cosine_falloff(u):
    """Smooth cosine falloff from 1.0 (u=0) to 0.0 (u=1)."""
    u = clamp(u, 0.0, 1.0)
    return 0.5 * (1.0 + math.cos(math.pi * u))


def raycast_floor_plane(camera, screen_point, rect, inv_view_proj, floor_y=0.0):
    """Intersect a viewport screen cursor ray with the horizontal plane ``Y = floor_y``.

    Returns ``[hit_x, float(floor_y), hit_z]`` or ``None`` if the ray is parallel,
    behind the camera, or exceeds ``MAX_RAY_DISTANCE``.
    """
    ray = screen_ray(camera, screen_point, rect, inv_rows=inv_view_proj)
    if ray is None:
        return None
    ray_origin, ray_dir = ray
    if abs(float(ray_dir[1])) < MIN_RAY_FLOOR_COS:
        return None
    plane_y = float(floor_y)
    hit = intersect_ray_plane(
        ray_origin,
        ray_dir,
        [0.0, plane_y, 0.0],
        list(FLOOR_NORMAL),
    )
    if hit is None:
        return None
    offset = subtract(hit, ray_origin)
    if dot(offset, ray_dir) <= 0.0:
        return None
    if length(offset) > MAX_RAY_DISTANCE:
        return None
    return [float(hit[0]), plane_y, float(hit[2])]


def sample_floor_ring_world(center_xz, floor_y, radius_world=10.0, segments=24):
    """Return ``(ring_points_3d, cross_x_line_3d, cross_z_line_3d)`` on ``Y = floor_y``."""
    cx = float(center_xz[0])
    cz = float(center_xz[1])
    y = float(floor_y)
    r = max(0.5, float(radius_world))
    seg_count = max(8, int(segments))
    ring = []
    for idx in range(seg_count + 1):
        angle = (2.0 * math.pi * float(idx)) / float(seg_count)
        ring.append([cx + r * math.cos(angle), y, cz + r * math.sin(angle)])
    cross_r = r * 0.65
    cross_x = ([cx - cross_r, y, cz], [cx + cross_r, y, cz])
    cross_z = ([cx, y, cz - cross_r], [cx, y, cz + cross_r])
    return tuple(ring), cross_x, cross_z


def group_contiguous_indices(indices):
    """Group sorted unique integer indices into contiguous ``(start, end)`` spans."""
    ordered = sorted(set(int(i) for i in (indices or ())))
    if not ordered:
        return ()
    islands = []
    start = ordered[0]
    end = ordered[0]
    for idx in ordered[1:]:
        if idx == end + 1:
            end = idx
        else:
            islands.append((start, end))
            start = idx
            end = idx
    islands.append((start, end))
    return tuple(islands)


def collect_brush_hit_indices(
    screen_points,
    grid_times,
    local_cursor,
    radius_px,
    time_bounds=None,
):
    """Return sorted grid indices whose projected 2D point lies within ``radius_px``."""
    if not screen_points or not grid_times or local_cursor is None:
        return ()
    cx = float(local_cursor[0])
    cy = float(local_cursor[1])
    radius = max(1.0, float(radius_px))
    radius_sq = radius * radius
    lo_t = int(time_bounds[0]) if time_bounds is not None else None
    hi_t = int(time_bounds[1]) if time_bounds is not None else None

    hits = []
    count = min(len(screen_points), len(grid_times))
    for idx in range(count):
        if lo_t is not None and hi_t is not None:
            t_ticks = int(grid_times[idx])
            if t_ticks < lo_t or t_ticks > hi_t:
                continue
        sp = screen_points[idx]
        if sp is None:
            continue
        dx = float(sp[0]) - cx
        dy = float(sp[1]) - cy
        if dx * dx + dy * dy <= radius_sq:
            hits.append(idx)
    return tuple(hits)


def unwrap_euler_series(rotations_deg):
    """Unwrap consecutive Euler triplets (in degrees) across +/-180 deg seams."""
    if not rotations_deg:
        return ()
    unwrapped = [[float(v) for v in rotations_deg[0][:3]]]
    for rot in rotations_deg[1:]:
        prev = unwrapped[-1]
        cur = []
        for ax in range(3):
            val = float(rot[ax])
            delta = val - prev[ax]
            while delta > 180.0:
                val -= 360.0
                delta = val - prev[ax]
            while delta < -180.0:
                val += 360.0
                delta = val - prev[ax]
            cur.append(val)
        unwrapped.append(cur)
    return tuple(tuple(v) for v in unwrapped)


def mean_unwrapped_euler(rotations_deg):
    """Return the unwrapped arithmetic mean Euler triplet across ``rotations_deg``."""
    series = unwrap_euler_series(rotations_deg)
    if not series:
        return (0.0, 0.0, 0.0)
    count = float(len(series))
    return (
        sum(r[0] for r in series) / count,
        sum(r[1] for r in series) / count,
        sum(r[2] for r in series) / count,
    )


def compute_multi_target_click_xz(click_xz, anchor_world_positions):
    """Place single target or multi-target centroid at ``click_xz``, preserving relative XZ."""
    cx_target = float(click_xz[0])
    cz_target = float(click_xz[1])
    if not anchor_world_positions:
        return ()
    if len(anchor_world_positions) == 1:
        return ((cx_target, cz_target),)
    count = float(len(anchor_world_positions))
    centroid_x = sum(float(p[0]) for p in anchor_world_positions) / count
    centroid_z = sum(float(p[2]) for p in anchor_world_positions) / count
    dx = cx_target - centroid_x
    dz = cz_target - centroid_z
    return tuple(
        (float(p[0]) + dx, float(p[2]) + dz) for p in anchor_world_positions
    )


class PinPlan(object):
    """Calculated world-space pin, falloff, anchor, and tangent directives."""

    def __init__(
        self,
        pinned_intervals=(),
        pinned_world_by_time=None,
        falloff_world_by_time=None,
        pinned_rot_by_time=None,
        falloff_rot_by_time=None,
        anchor_preserve_times=(),
        flat_boundary_sides=None,
        pinned_grid_indices=(),
        falloff_grid_indices=(),
    ):
        self.pinned_intervals = tuple(pinned_intervals)
        self.pinned_world_by_time = dict(pinned_world_by_time or {})
        self.falloff_world_by_time = dict(falloff_world_by_time or {})
        self.pinned_rot_by_time = (
            dict(pinned_rot_by_time) if pinned_rot_by_time is not None else None
        )
        self.falloff_rot_by_time = (
            dict(falloff_rot_by_time) if falloff_rot_by_time is not None else None
        )
        self.anchor_preserve_times = tuple(sorted(set(int(t) for t in anchor_preserve_times)))
        self.flat_boundary_sides = {
            int(k): set(v) for k, v in (flat_boundary_sides or {}).items()
        }
        self.pinned_grid_indices = set(int(i) for i in pinned_grid_indices)
        self.falloff_grid_indices = set(int(i) for i in falloff_grid_indices)


def _add_flat_sides(flat_map, t_ticks, sides):
    bucket = flat_map.setdefault(int(t_ticks), set())
    bucket.update(sides)


def _collect_falloff_for_interval(
    t_start,
    t_end,
    target_start_world,
    orig_start_world,
    target_end_world,
    orig_end_world,
    falloff_ticks,
    grid_times,
    orig_world_positions,
    pinned_times_set,
    best_falloff_weights,
    falloff_world_by_time,
    falloff_grid_indices,
    anchor_preserve_times,
    existing_times_set,
    target_start_rot=None,
    orig_start_rot=None,
    target_end_rot=None,
    orig_end_rot=None,
    orig_rotations=None,
    falloff_rot_by_time=None,
):
    if falloff_ticks <= 0:
        return

    left_edge = int(t_start) - int(falloff_ticks)
    right_edge = int(t_end) + int(falloff_ticks)

    if left_edge not in existing_times_set:
        anchor_preserve_times.add(left_edge)

    if right_edge not in existing_times_set:
        anchor_preserve_times.add(right_edge)

    d_start = (
        float(target_start_world[0]) - float(orig_start_world[0]),
        float(target_start_world[1]) - float(orig_start_world[1]),
        float(target_start_world[2]) - float(orig_start_world[2]),
    )
    d_end = (
        float(target_end_world[0]) - float(orig_end_world[0]),
        float(target_end_world[1]) - float(orig_end_world[1]),
        float(target_end_world[2]) - float(orig_end_world[2]),
    )

    do_rot = (
        falloff_rot_by_time is not None
        and orig_rotations is not None
        and target_start_rot is not None
        and orig_start_rot is not None
        and target_end_rot is not None
        and orig_end_rot is not None
    )
    if do_rot:
        dr_start = tuple(float(target_start_rot[a]) - float(orig_start_rot[a]) for a in range(3))
        dr_end = tuple(float(target_end_rot[a]) - float(orig_end_rot[a]) for a in range(3))

    for idx, raw_t in enumerate(grid_times):
        t = int(raw_t)
        if t in pinned_times_set:
            continue
        if left_edge <= t < t_start:
            u = float(t_start - t) / float(falloff_ticks)
            w = cosine_falloff(u)
            if w <= 1e-6:
                continue
            if w > best_falloff_weights.get(t, -1.0):
                best_falloff_weights[t] = w
                orig = orig_world_positions[idx]
                falloff_world_by_time[t] = (
                    float(orig[0]) + w * d_start[0],
                    float(orig[1]) + w * d_start[1],
                    float(orig[2]) + w * d_start[2],
                )
                falloff_grid_indices.add(idx)
                if do_rot and idx < len(orig_rotations):
                    or_vec = orig_rotations[idx]
                    falloff_rot_by_time[t] = (
                        float(or_vec[0]) + w * dr_start[0],
                        float(or_vec[1]) + w * dr_start[1],
                        float(or_vec[2]) + w * dr_start[2],
                    )
        elif t_end < t <= right_edge:
            u = float(t - t_end) / float(falloff_ticks)
            w = cosine_falloff(u)
            if w <= 1e-6:
                continue
            if w > best_falloff_weights.get(t, -1.0):
                best_falloff_weights[t] = w
                orig = orig_world_positions[idx]
                falloff_world_by_time[t] = (
                    float(orig[0]) + w * d_end[0],
                    float(orig[1]) + w * d_end[1],
                    float(orig[2]) + w * d_end[2],
                )
                falloff_grid_indices.add(idx)
                if do_rot and idx < len(orig_rotations):
                    or_vec = orig_rotations[idx]
                    falloff_rot_by_time[t] = (
                        float(or_vec[0]) + w * dr_end[0],
                        float(or_vec[1]) + w * dr_end[1],
                        float(or_vec[2]) + w * dr_end[2],
                    )


def compute_brush_pin_plan(
    grid_times,
    orig_world_positions,
    painted_indices,
    floor_y,
    floor_y_offset,
    floor_snap_range,
    falloff_frames,
    frame_ticks,
    orig_rotations=None,
    lock_rotation=False,
    existing_times=None,
    parent_animated=False,
):
    """Build a ``PinPlan`` for Mode 1 (Motion Path Pin Brush)."""
    if not grid_times or not orig_world_positions or not painted_indices:
        return PinPlan()

    count = min(len(grid_times), len(orig_world_positions))
    valid_indices = [int(i) for i in painted_indices if 0 <= int(i) < count]
    islands = group_contiguous_indices(valid_indices)
    if not islands:
        return PinPlan()

    floor_y = float(floor_y)
    floor_y_offset = float(floor_y_offset)
    snap_range = max(0.0, float(floor_snap_range))
    frame_ticks = max(1, int(frame_ticks))
    falloff_ticks = max(0, int(falloff_frames)) * frame_ticks
    existing_set = set(
        int(t) for t in (existing_times if existing_times is not None else grid_times)
    )

    pinned_intervals = []
    pinned_world_by_time = {}
    pinned_grid_indices = set()
    flat_boundary_sides = {}
    do_rot = bool(lock_rotation and orig_rotations and len(orig_rotations) >= count)
    pinned_rot_by_time = {} if do_rot else None
    falloff_rot_by_time = {} if do_rot else None
    island_edge_records = []

    for start_idx, end_idx in islands:
        span_len = float(end_idx - start_idx + 1)
        mean_x = sum(float(orig_world_positions[i][0]) for i in range(start_idx, end_idx + 1)) / span_len
        mean_z = sum(float(orig_world_positions[i][2]) for i in range(start_idx, end_idx + 1)) / span_len
        mean_rot = (
            mean_unwrapped_euler([orig_rotations[i] for i in range(start_idx, end_idx + 1)])
            if do_rot
            else None
        )

        t_start = int(grid_times[start_idx])
        t_end = int(grid_times[end_idx])
        pinned_intervals.append((t_start, t_end))

        for i in range(start_idx, end_idx + 1):
            t_ticks = int(grid_times[i])
            orig_y = float(orig_world_positions[i][1])
            sole_y = orig_y - floor_y_offset
            if abs(sole_y - floor_y) <= snap_range:
                target_y = floor_y + floor_y_offset
            else:
                target_y = orig_y
            pinned_world_by_time[t_ticks] = (mean_x, target_y, mean_z)
            pinned_grid_indices.add(i)
            if do_rot:
                pinned_rot_by_time[t_ticks] = mean_rot

        if parent_animated and t_end > t_start:
            # Counter-key interior integer frames when parent moves on sparse curves
            step_t = t_start + frame_ticks
            while step_t < t_end:
                if step_t not in pinned_world_by_time:
                    # Interpolate Y across nearest grid keys (or snap to floor if within band)
                    target_y = _sample_linear_y_at(
                        grid_times,
                        orig_world_positions,
                        step_t,
                        floor_y,
                        floor_y_offset,
                        snap_range,
                    )
                    pinned_world_by_time[step_t] = (mean_x, target_y, mean_z)
                    if do_rot:
                        pinned_rot_by_time[step_t] = mean_rot
                step_t += frame_ticks

        if t_end > t_start:
            _add_flat_sides(flat_boundary_sides, t_start, ("right",))
            _add_flat_sides(flat_boundary_sides, t_end, ("left",))
            for i in range(start_idx + 1, end_idx):
                _add_flat_sides(flat_boundary_sides, int(grid_times[i]), ("left", "right"))

        island_edge_records.append(
            (
                t_start,
                t_end,
                pinned_world_by_time[t_start],
                orig_world_positions[start_idx],
                pinned_world_by_time[t_end],
                orig_world_positions[end_idx],
                mean_rot,
                orig_rotations[start_idx] if do_rot else None,
                orig_rotations[end_idx] if do_rot else None,
            )
        )

    pinned_times_set = set(pinned_world_by_time.keys())
    best_falloff_weights = {}
    falloff_world_by_time = {}
    falloff_grid_indices = set()
    anchor_preserve_times = set()

    for rec in island_edge_records:
        (
            t_start,
            t_end,
            t_w_start,
            o_w_start,
            t_w_end,
            o_w_end,
            t_rot,
            o_r_start,
            o_r_end,
        ) = rec
        _collect_falloff_for_interval(
            t_start=t_start,
            t_end=t_end,
            target_start_world=t_w_start,
            orig_start_world=o_w_start,
            target_end_world=t_w_end,
            orig_end_world=o_w_end,
            falloff_ticks=falloff_ticks,
            grid_times=grid_times,
            orig_world_positions=orig_world_positions,
            pinned_times_set=pinned_times_set,
            best_falloff_weights=best_falloff_weights,
            falloff_world_by_time=falloff_world_by_time,
            falloff_grid_indices=falloff_grid_indices,
            anchor_preserve_times=anchor_preserve_times,
            existing_times_set=existing_set,
            target_start_rot=t_rot,
            orig_start_rot=o_r_start,
            target_end_rot=t_rot,
            orig_end_rot=o_r_end,
            orig_rotations=orig_rotations,
            falloff_rot_by_time=falloff_rot_by_time,
        )

    anchor_preserve_times.difference_update(pinned_times_set)
    anchor_preserve_times.difference_update(falloff_world_by_time.keys())

    return PinPlan(
        pinned_intervals=pinned_intervals,
        pinned_world_by_time=pinned_world_by_time,
        falloff_world_by_time=falloff_world_by_time,
        pinned_rot_by_time=pinned_rot_by_time,
        falloff_rot_by_time=falloff_rot_by_time,
        anchor_preserve_times=anchor_preserve_times,
        flat_boundary_sides=flat_boundary_sides,
        pinned_grid_indices=pinned_grid_indices,
        falloff_grid_indices=falloff_grid_indices,
    )


def _sample_linear_y_at(
    grid_times,
    orig_world_positions,
    t_ticks,
    floor_y,
    floor_y_offset,
    snap_range,
):
    if not grid_times:
        return floor_y + floor_y_offset
    if t_ticks <= grid_times[0]:
        raw_y = float(orig_world_positions[0][1])
    elif t_ticks >= grid_times[-1]:
        raw_y = float(orig_world_positions[-1][1])
    else:
        raw_y = float(orig_world_positions[0][1])
        for i in range(len(grid_times) - 1):
            t0 = int(grid_times[i])
            t1 = int(grid_times[i + 1])
            if t0 <= t_ticks <= t1:
                if t1 == t0:
                    raw_y = float(orig_world_positions[i][1])
                else:
                    alpha = float(t_ticks - t0) / float(t1 - t0)
                    y0 = float(orig_world_positions[i][1])
                    y1 = float(orig_world_positions[i + 1][1])
                    raw_y = y0 + alpha * (y1 - y0)
                break
    sole_y = raw_y - floor_y_offset
    if abs(sole_y - floor_y) <= snap_range:
        return floor_y + floor_y_offset
    return raw_y


def compute_click_range_pin_plan(
    grid_times,
    orig_world_positions,
    anchor_ticks,
    bwd_frames,
    fwd_frames,
    frame_ticks,
    target_world_xz,
    floor_y,
    floor_y_offset,
    falloff_frames,
    orig_world_sampler,
    orig_rotations=None,
    orig_rot_sampler=None,
    lock_rotation=False,
    existing_times=None,
    parent_animated=False,
):
    """Build a ``PinPlan`` for Mode 2 (Floor Click & Ctrl/Shift+Wheel Range Pin)."""
    frame_ticks = max(1, int(frame_ticks))
    anchor_ticks = int(anchor_ticks)
    bwd = max(0, int(bwd_frames))
    fwd = max(0, int(fwd_frames))
    t_start = anchor_ticks - bwd * frame_ticks
    t_end = anchor_ticks + fwd * frame_ticks

    target_world = (
        float(target_world_xz[0]),
        float(floor_y) + float(floor_y_offset),
        float(target_world_xz[1]),
    )
    existing_set = set(
        int(t) for t in (existing_times if existing_times is not None else grid_times)
    )

    pinned_world_by_time = {}
    pinned_grid_indices = set()
    flat_boundary_sides = {}

    pinned_times = set((t_start, t_end))
    for idx, raw_t in enumerate(grid_times):
        t = int(raw_t)
        if t_start <= t <= t_end:
            pinned_times.add(t)
            pinned_grid_indices.add(idx)

    if parent_animated and t_end > t_start:
        step_t = t_start
        while step_t <= t_end:
            pinned_times.add(step_t)
            step_t += frame_ticks

    do_rot = bool(lock_rotation and callable(orig_rot_sampler))
    anchor_rot = (
        tuple(float(v) for v in orig_rot_sampler(anchor_ticks)[:3])
        if do_rot
        else None
    )
    pinned_rot_by_time = {} if do_rot else None
    falloff_rot_by_time = {} if do_rot else None

    for t in sorted(pinned_times):
        pinned_world_by_time[t] = target_world
        if do_rot:
            pinned_rot_by_time[t] = anchor_rot

    if t_end > t_start:
        for t in pinned_times:
            if t == t_start:
                _add_flat_sides(flat_boundary_sides, t, ("right",))
            elif t == t_end:
                _add_flat_sides(flat_boundary_sides, t, ("left",))
            else:
                _add_flat_sides(flat_boundary_sides, t, ("left", "right"))

    falloff_ticks = max(0, int(falloff_frames)) * frame_ticks
    orig_start_world = tuple(float(v) for v in orig_world_sampler(t_start)[:3])
    orig_end_world = tuple(float(v) for v in orig_world_sampler(t_end)[:3])
    orig_start_rot = (
        tuple(float(v) for v in orig_rot_sampler(t_start)[:3]) if do_rot else None
    )
    orig_end_rot = (
        tuple(float(v) for v in orig_rot_sampler(t_end)[:3]) if do_rot else None
    )

    best_falloff_weights = {}
    falloff_world_by_time = {}
    falloff_grid_indices = set()
    anchor_preserve_times = set()

    _collect_falloff_for_interval(
        t_start=t_start,
        t_end=t_end,
        target_start_world=target_world,
        orig_start_world=orig_start_world,
        target_end_world=target_world,
        orig_end_world=orig_end_world,
        falloff_ticks=falloff_ticks,
        grid_times=grid_times,
        orig_world_positions=orig_world_positions,
        pinned_times_set=pinned_times,
        best_falloff_weights=best_falloff_weights,
        falloff_world_by_time=falloff_world_by_time,
        falloff_grid_indices=falloff_grid_indices,
        anchor_preserve_times=anchor_preserve_times,
        existing_times_set=existing_set,
        target_start_rot=anchor_rot,
        orig_start_rot=orig_start_rot,
        target_end_rot=anchor_rot,
        orig_end_rot=orig_end_rot,
        orig_rotations=orig_rotations,
        falloff_rot_by_time=falloff_rot_by_time,
    )

    anchor_preserve_times.difference_update(pinned_times)
    anchor_preserve_times.difference_update(falloff_world_by_time.keys())

    return PinPlan(
        pinned_intervals=((t_start, t_end),),
        pinned_world_by_time=pinned_world_by_time,
        falloff_world_by_time=falloff_world_by_time,
        pinned_rot_by_time=pinned_rot_by_time,
        falloff_rot_by_time=falloff_rot_by_time,
        anchor_preserve_times=anchor_preserve_times,
        flat_boundary_sides=flat_boundary_sides,
        pinned_grid_indices=pinned_grid_indices,
        falloff_grid_indices=falloff_grid_indices,
    )
