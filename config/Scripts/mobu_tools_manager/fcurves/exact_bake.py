"""Exact Hermite multi-layer animation baking without tangent ringing or jitter.

MotionBuilder's built-in ``FBTake.MergeLayers`` (which plots at 24 fps regardless
of transport rate) and ``PlotTakeOnSelected`` / ``FBCharacter.PlotAnimation``
(which discard pre-bake curve derivatives and recompute ``Auto`` / ``Smooth``
tangents from values alone, and can inject half-frame keys via ``Gimbal Killer``)
introduce overshoot, wobble, and sub-frame noise.

This module reconstructs each segment ``[t0, t1]`` from four evaluated samples
``(0, 1/3, 2/3, 1)`` using exact cubic Hermite derivatives, continuous Euler
unwrapping, and stepped-key detection. During sampling, active scene solvers
(``FBCharacter.ActiveInput``, ``FBConstraint.Active``, and ``FBStory.Mute``)
are temporarily suspended and unkeyed properties are filtered out so HumanIK
Control Rig effectors evaluate purely from the animation-layer stack without
solver feedback or unkeyed FK/skeleton pollution.
"""

from __future__ import absolute_import

from contextlib import contextmanager


DEFAULT_EXACT_BAKE_SETTINGS = {
    "selected_only": False,
    "per_frame": True,
    "merge_to_base": True,
    "all_takes": False,
}

EXACT_BAKE_SETTING_KEYS = (
    "selected_only",
    "per_frame",
    "merge_to_base",
    "all_takes",
)

_SKIP_PROPERTY_NAMES = frozenset(
    (
        "Show",
        "Visibility",
        "Visibility Inheritance",
        "Pickable",
        "Transformable",
        "QuaternionInterpolate",
        "RotationOrder",
        "RotationActive",
    )
)


def normalize_exact_bake_settings(settings=None):
    normalized = dict(DEFAULT_EXACT_BAKE_SETTINGS)
    if settings:
        for key in EXACT_BAKE_SETTING_KEYS:
            if key in settings:
                val = settings[key]
                if isinstance(val, str):
                    normalized[key] = val.strip().lower() in (
                        "1",
                        "true",
                        "yes",
                        "on",
                    )
                else:
                    normalized[key] = bool(val)
    return normalized


def solve_cubic_hermite_derivatives(y0, y1, y2, y3, dt_seconds):
    """Return ``(d0_right, d1_left)`` in units/s from samples at u = 0, 1/3, 2/3, 1."""
    dt = float(dt_seconds)
    if dt <= 1e-12:
        return 0.0, 0.0
    inv_dt = 1.0 / dt
    d0_right = (-5.5 * y0 + 9.0 * y1 - 4.5 * y2 + y3) * inv_dt
    d1_left = (-y0 + 4.5 * y1 - 9.0 * y2 + 5.5 * y3) * inv_dt
    return d0_right, d1_left


def evaluate_cubic_hermite(y0, y3, d0_right, d1_left, dt_seconds, u):
    """Evaluate a cubic Hermite segment at normalized parameter ``u`` in ``[0, 1]``."""
    u = float(u)
    u2 = u * u
    u3 = u2 * u
    h00 = 2.0 * u3 - 3.0 * u2 + 1.0
    h10 = u3 - 2.0 * u2 + u
    h01 = -2.0 * u3 + 3.0 * u2
    h11 = u3 - u2
    dt = float(dt_seconds)
    return (
        h00 * y0
        + h10 * dt * d0_right
        + h01 * y3
        + h11 * dt * d1_left
    )


def is_constant_segment(y0, y1, y2, y3, y_pre_end, tol=1e-5):
    """Detect a stepped (Constant) hold followed by a discontinuity at ``t1``."""
    jump = abs(float(y3) - float(y0))
    if jump <= max(tol * 10.0, 1e-4):
        return False
    return (
        abs(float(y1) - float(y0)) <= tol
        and abs(float(y2) - float(y0)) <= tol
        and abs(float(y_pre_end) - float(y0)) <= tol
    )


def is_constant_next_segment(y0, y1, y2, y3, y_post_start, tol=1e-5):
    """Detect a stepped-next (Constant Next) jump immediately after ``t0``."""
    jump = abs(float(y3) - float(y0))
    if jump <= max(tol * 10.0, 1e-4):
        return False
    return (
        abs(float(y1) - float(y3)) <= tol
        and abs(float(y2) - float(y3)) <= tol
        and abs(float(y_post_start) - float(y3)) <= tol
    )


def unwrap_euler_degree(prev_deg, cur_deg):
    """Shift ``cur_deg`` by a multiple of 360 so ``|cur - prev| <= 180``."""
    delta = (float(cur_deg) - float(prev_deg) + 180.0) % 360.0 - 180.0
    return float(prev_deg) + delta


def unwrap_euler_sequence(samples_xyz):
    """Continuously unwrap a sequence of 3D Euler degree tuples."""
    unwrapped = []
    prev = None
    for item in samples_xyz:
        cur = (float(item[0]), float(item[1]), float(item[2]))
        if prev is not None:
            cur = (
                unwrap_euler_degree(prev[0], cur[0]),
                unwrap_euler_degree(prev[1], cur[1]),
                unwrap_euler_degree(prev[2], cur[2]),
            )
        prev = cur
        unwrapped.append(cur)
    return unwrapped


def _sdk(context=None):
    if context is not None and getattr(context, "sdk", None) is not None:
        return context.sdk
    import pyfbsdk

    return pyfbsdk


@contextmanager
def _undo_transaction(label, context=None, sdk=None):
    undo_service = getattr(context, "undo", None) if context is not None else None
    if undo_service is not None and hasattr(undo_service, "transaction"):
        with undo_service.transaction(label):
            yield
        return

    sdk = sdk or _sdk(context)
    undo_mgr = None
    owns_tx = False
    try:
        undo_mgr = sdk.FBUndoManager()
        owns_tx = bool(undo_mgr.TransactionBegin(label))
    except Exception:
        undo_mgr = None
        owns_tx = False
    try:
        yield
    finally:
        if owns_tx and undo_mgr is not None:
            try:
                undo_mgr.TransactionEnd()
            except Exception:
                pass


def _is_ignored_component(comp, sdk):
    for type_name in (
        "FBAnimationLayer",
        "FBTake",
        "FBStoryTrack",
        "FBStoryClip",
        "FBStoryFolder",
        "FBFolder",
        "FBCameraSwitcher",
    ):
        cls = getattr(sdk, type_name, None)
        if cls is not None and isinstance(comp, cls):
            return True
    return False


def _read_property_channels(prop):
    """Return numeric channel values tuple for ``prop`` or ``None`` if unsupported."""
    try:
        data = prop.Data
    except Exception:
        return None
    if data is None or isinstance(data, bool):
        return None
    if isinstance(data, (int, float)):
        return (float(data),)
    try:
        length = len(data)
    except Exception:
        return None
    if length == 3:
        try:
            return (float(data[0]), float(data[1]), float(data[2]))
        except Exception:
            return None
    return None


def _property_target_spec(comp, prop):
    """Inspect property shape without mutating or allocating layer curves."""
    try:
        if not prop.IsAnimatable() or not prop.IsAnimated():
            return None
    except Exception:
        return None
    name = getattr(prop, "Name", "") or ""
    if name in _SKIP_PROPERTY_NAMES:
        return None
    values = _read_property_channels(prop)
    if values is None:
        return None
    return {
        "component": comp,
        "property": prop,
        "name": name,
        "channel_count": len(values),
        "is_rotation": name == "Lcl Rotation",
    }


def collect_bake_targets(scene, selected_only=False, sdk=None):
    """Collect animatable animated properties for selected or all scene components."""
    sdk = sdk or _sdk()
    components = []
    seen = set()

    if selected_only:
        try:
            model_list = sdk.FBModelList()
            sdk.FBGetSelectedModels(model_list)
            for model in model_list:
                if id(model) not in seen:
                    seen.add(id(model))
                    components.append(model)
        except Exception:
            pass
        for comp in getattr(scene, "Components", ()):
            if id(comp) in seen or _is_ignored_component(comp, sdk):
                continue
            try:
                if getattr(comp, "Selected", False):
                    seen.add(id(comp))
                    components.append(comp)
            except Exception:
                continue
    else:
        for comp in getattr(scene, "Components", ()):
            if id(comp) in seen or _is_ignored_component(comp, sdk):
                continue
            seen.add(id(comp))
            components.append(comp)

    targets = []
    for comp in components:
        try:
            props = list(comp.PropertyList)
        except Exception:
            continue
        for prop in props:
            spec = _property_target_spec(comp, prop)
            if spec is not None:
                targets.append(spec)
    return targets


def _active_layer_indices(take, sdk):
    """Return unmuted layer indices respecting Solo state."""
    count = max(1, int(take.GetLayerCount()))
    layers = [take.GetLayer(i) for i in range(count)]
    any_solo = any(
        layer is not None and bool(getattr(layer, "Solo", False))
        for layer in layers
    )
    active = []
    for i, layer in enumerate(layers):
        if layer is None:
            continue
        if bool(getattr(layer, "Mute", False)):
            continue
        if any_solo and i > 0 and not bool(getattr(layer, "Solo", False)):
            continue
        active.append(i)
    if 0 not in active:
        active.insert(0, 0)
    return active


def _is_active_override_layer(layer, layer_idx, sdk):
    if layer_idx <= 0 or layer is None or bool(getattr(layer, "Mute", False)):
        return False
    additive_mode = getattr(
        getattr(sdk, "FBLayerMode", None),
        "kFBLayerModeAdditive",
        None,
    )
    mode = getattr(layer, "LayerMode", None)
    return additive_mode is None or mode != additive_mode


@contextmanager
def _suspend_scene_solvers(scene, sdk):
    """Temporarily disable HIK Character input, scene constraints, and Story.

    While a HumanIK Control Rig is active (``FBCharacter.ActiveInput = True``),
    ``Scene.Evaluate()`` runs the HIK solver and writes clamped/solved feedback
    back into effector ``Lcl Translation`` / ``Lcl Rotation`` properties (for
    example when Hips and Chest IK effectors both have 100% Reach T/R).
    Suspending scene solvers during layer evaluation ensures we read the pure
    Animation Layer stack (Additive/Override/Weight/Quaternion) with zero HIK
    feedback noise.
    """
    saved_chars = []
    for char in getattr(scene, "Characters", ()):
        try:
            active = bool(char.ActiveInput)
            if active:
                saved_chars.append((char, active))
                char.ActiveInput = False
        except Exception:
            pass

    saved_constraints = []
    for constraint in getattr(scene, "Constraints", ()):
        try:
            active = bool(constraint.Active)
            if active:
                saved_constraints.append((constraint, active))
                constraint.Active = False
        except Exception:
            pass

    saved_story = None
    story_cls = getattr(sdk, "FBStory", None)
    if callable(story_cls):
        try:
            story = story_cls()
            if story is not None and not bool(getattr(story, "Mute", True)):
                saved_story = (story, False)
                story.Mute = True
        except Exception:
            saved_story = None

    try:
        scene.Evaluate()
    except Exception:
        pass

    try:
        yield
    finally:
        if saved_story is not None:
            story, orig_mute = saved_story
            try:
                story.Mute = orig_mute
            except Exception:
                pass
        for constraint, orig_active in saved_constraints:
            try:
                constraint.Active = orig_active
            except Exception:
                pass
        for char, orig_active in saved_chars:
            try:
                char.ActiveInput = orig_active
            except Exception:
                pass


def filter_keyed_targets(
    take,
    targets,
    start_ticks,
    stop_ticks,
    player,
    scene,
    frame_ticks,
    sdk=None,
):
    """Return only targets that actually have keys on at least one active layer.

    Checks Layer 0 and unmuted Additive layers via ``KeyCount``.  For unmuted
    Override/OverridePassthrough layers, detects keyed properties via safe
    Mute-diff probing without ever touching unkeyed Override sub-nodes.
    """
    if not targets:
        return []
    sdk = sdk or _sdk()
    layer_count = max(1, int(take.GetLayerCount()))
    try:
        orig_layer = int(take.GetCurrentLayer())
    except Exception:
        orig_layer = 0

    keyed_indices = set()
    override_layers = []

    try:
        for layer_idx in range(layer_count):
            layer = take.GetLayer(layer_idx)
            if layer is None or bool(getattr(layer, "Mute", False)):
                continue
            if _is_active_override_layer(layer, layer_idx, sdk):
                override_layers.append(layer)
                continue
            take.SetCurrentLayer(layer_idx)
            for idx, target in enumerate(targets):
                if idx in keyed_indices:
                    continue
                prop = target["property"]
                try:
                    root = prop.GetAnimationNode()
                except Exception:
                    root = None
                if root is None:
                    continue
                nodes = list(getattr(root, "Nodes", ())) or [root]
                for node in nodes:
                    try:
                        if int(node.KeyCount) > 0:
                            keyed_indices.add(idx)
                            break
                    except Exception:
                        continue
    finally:
        try:
            take.SetCurrentLayer(orig_layer)
        except Exception:
            pass

    remaining_indices = [i for i in range(len(targets)) if i not in keyed_indices]
    if remaining_indices and override_layers:
        probe_ticks = sorted(
            {
                int(start_ticks),
                int((start_ticks + stop_ticks) // 2),
                int(stop_ticks),
            }
        )
        remaining_targets = [targets[i] for i in remaining_indices]
        unmuted_cache = _sample_all_targets_at_times(
            probe_ticks,
            remaining_targets,
            player,
            scene,
            frame_ticks,
            sdk,
        )
        saved_mutes = [(layer, bool(layer.Mute)) for layer in override_layers]
        try:
            for layer, _ in saved_mutes:
                layer.Mute = True
            muted_cache = _sample_all_targets_at_times(
                probe_ticks,
                remaining_targets,
                player,
                scene,
                frame_ticks,
                sdk,
            )
        finally:
            for layer, orig_mute in saved_mutes:
                try:
                    layer.Mute = orig_mute
                except Exception:
                    pass
            try:
                scene.Evaluate()
            except Exception:
                pass

        for r_idx, orig_idx in enumerate(remaining_indices):
            ch_count = targets[orig_idx]["channel_count"]
            for t_ticks in probe_ticks:
                vals_u = unmuted_cache[t_ticks][r_idx]
                vals_m = muted_cache[t_ticks][r_idx]
                if any(abs(vals_u[c] - vals_m[c]) > 1e-5 for c in range(ch_count)):
                    keyed_indices.add(orig_idx)
                    break

    return [targets[i] for i in range(len(targets)) if i in keyed_indices]


def _safe_layer_key_ticks(take, targets, start_ticks, stop_ticks, sdk):
    """Collect key timestamps safely without touching unkeyed Override sub-nodes.

    Returns ``(ticks_set, has_active_override_layer)``.
    """
    ticks_set = set()
    has_active_override = False
    layer_count = max(1, int(take.GetLayerCount()))
    additive_mode = getattr(
        getattr(sdk, "FBLayerMode", None),
        "kFBLayerModeAdditive",
        None,
    )
    try:
        orig_layer = int(take.GetCurrentLayer())
    except Exception:
        orig_layer = 0

    try:
        for layer_idx in range(layer_count):
            layer = take.GetLayer(layer_idx)
            if layer is None or bool(getattr(layer, "Mute", False)):
                continue
            if layer_idx > 0:
                mode = getattr(layer, "LayerMode", None)
                if additive_mode is None or mode != additive_mode:
                    # Never access .KeyCount/.FCurve on unkeyed Override layers:
                    # MotionBuilder lazily allocates a blocking (0,0,0) curve.
                    has_active_override = True
                    continue
            take.SetCurrentLayer(layer_idx)
            for target in targets:
                prop = target["property"]
                try:
                    root = prop.GetAnimationNode()
                except Exception:
                    root = None
                if root is None:
                    continue
                nodes = list(getattr(root, "Nodes", ())) or [root]
                for node in nodes:
                    try:
                        if int(node.KeyCount) <= 0:
                            continue
                        curve = getattr(node, "FCurve", None)
                    except Exception:
                        continue
                    if curve is None:
                        continue
                    try:
                        keys = curve.Keys
                    except Exception:
                        continue
                    for key in keys:
                        try:
                            kt = int(key.Time.Get())
                        except Exception:
                            continue
                        if start_ticks <= kt <= stop_ticks:
                            ticks_set.add(kt)
    finally:
        try:
            take.SetCurrentLayer(orig_layer)
        except Exception:
            pass
    return ticks_set, has_active_override


def collect_sample_ticks(
    take,
    targets,
    start_ticks,
    stop_ticks,
    frame_ticks,
    per_frame=True,
    merge_to_base=True,
    sdk=None,
):
    """Build sorted sample timestamps in ``[start_ticks, stop_ticks]``."""
    del merge_to_base
    sdk = sdk or _sdk()
    ticks_set = {int(start_ticks), int(stop_ticks)}

    extra_ticks, has_active_override = _safe_layer_key_ticks(
        take,
        targets,
        start_ticks,
        stop_ticks,
        sdk,
    )
    ticks_set.update(extra_ticks)

    if (per_frame or has_active_override) and frame_ticks > 0:
        cur = int(start_ticks)
        while cur <= stop_ticks:
            ticks_set.add(cur)
            cur += int(frame_ticks)

    return sorted(ticks_set)


def _evaluate_at_ticks(player, scene, ticks, bump_ticks, sdk, first_eval=False):
    if first_eval and bump_ticks:
        try:
            cur = int(sdk.FBSystem().LocalTime.Get())
        except Exception:
            cur = None
        if cur == ticks:
            player.Goto(sdk.FBTime(int(ticks + bump_ticks)))
            scene.Evaluate()
    player.Goto(sdk.FBTime(int(ticks)))
    scene.Evaluate()


def _sample_all_targets_at_times(
    times_ticks,
    targets,
    player,
    scene,
    bump_ticks,
    sdk,
):
    """Evaluate scene once per unique timestamp and return ``{ticks: [values]}``."""
    unique_ticks = sorted(set(int(t) for t in times_ticks))
    cache = {}
    for idx, t_ticks in enumerate(unique_ticks):
        _evaluate_at_ticks(
            player,
            scene,
            t_ticks,
            bump_ticks,
            sdk,
            first_eval=(idx == 0),
        )
        row = []
        for target in targets:
            vals = _read_property_channels(target["property"])
            if vals is None:
                vals = (0.0,) * target["channel_count"]
            row.append(vals)
        cache[t_ticks] = row
    return cache


def _ensure_target_curves(prop, channel_count, sdk):
    try:
        prop.SetAnimated(True)
    except Exception:
        pass
    root = prop.GetAnimationNode()
    if root is None:
        return ()
    sub_nodes = list(getattr(root, "Nodes", ()))
    if channel_count == 1 and not sub_nodes:
        curve = getattr(root, "FCurve", None)
        return (curve,) if curve is not None else ()
    curves = []
    for idx in range(min(channel_count, len(sub_nodes))):
        curve = getattr(sub_nodes[idx], "FCurve", None)
        if curve is not None:
            curves.append(curve)
    return tuple(curves)


def _write_exact_fcurve(curve, key_times, values, left_derivs, right_derivs, seg_types, sdk):
    """Write an exact Hermite/Constant FCurve onto ``curve``."""
    curve.EditClear()
    n = len(key_times)
    for idx in range(n):
        curve.KeyAdd(sdk.FBTime(int(key_times[idx])), float(values[idx]))

    interp_cubic = sdk.FBInterpolation.kFBInterpolationCubic
    interp_const = sdk.FBInterpolation.kFBInterpolationConstant
    tmode_break = sdk.FBTangentMode.kFBTangentModeBreak
    wmode_none = sdk.FBTangentWeightMode.kFBTangentWeightModeNone
    const_enum = getattr(sdk, "FBTangentConstantMode", None)
    const_normal = getattr(const_enum, "kFBTangentConstantModeNormal", None)
    const_next = getattr(const_enum, "kFBTangentConstantModeNext", None)

    for idx in range(n):
        seg_type = seg_types[idx] if idx < n - 1 else "cubic"
        if seg_type in ("constant", "constant_normal", "constant_next"):
            curve.KeySetInterpolation(idx, interp_const)
            mode_val = const_next if seg_type == "constant_next" else const_normal
            if mode_val is not None and hasattr(curve, "KeySetTangentConstantMode"):
                curve.KeySetTangentConstantMode(idx, mode_val)
            continue
        curve.KeySetInterpolation(idx, interp_cubic)
        curve.KeySetTangentMode(idx, tmode_break)
        curve.KeySetTangentWeightMode(idx, wmode_none)
        ld = right_derivs[0] if idx == 0 else left_derivs[idx]
        rd = left_derivs[-1] if idx == n - 1 else right_derivs[idx]
        curve.KeySetLeftDerivative(idx, float(ld))
        curve.KeySetRightDerivative(idx, float(rd))


def _prepare_target_layer(take, merge_to_base, sdk):
    euler_mode = getattr(
        getattr(sdk, "FBLayerRotationMode", None),
        "kFBLayerRotationModeEulerRotation",
        None,
    )
    override_mode = getattr(
        getattr(sdk, "FBLayerMode", None),
        "kFBLayerModeOverride",
        None,
    )
    layer_count = max(1, int(take.GetLayerCount()))
    if merge_to_base:
        # Remove contributing upper layers while preserving intentionally muted layers.
        for idx in range(layer_count - 1, 0, -1):
            layer = take.GetLayer(idx)
            if layer is not None and not bool(getattr(layer, "Mute", False)):
                take.RemoveLayer(idx)
        take.SetCurrentLayer(0)
        base_layer = take.GetLayer(0)
        if base_layer is not None and euler_mode is not None:
            try:
                base_layer.LayerRotationMode = euler_mode
            except Exception:
                pass
        return 0

    for idx in range(1, layer_count):
        layer = take.GetLayer(idx)
        if layer is not None:
            try:
                layer.Mute = True
            except Exception:
                pass
    take.CreateNewLayer()
    new_idx = int(take.GetLayerCount()) - 1
    new_layer = take.GetLayer(new_idx)
    if new_layer is not None:
        try:
            new_layer.Name = "Exact Baked"
        except Exception:
            pass
        if override_mode is not None:
            try:
                new_layer.LayerMode = override_mode
            except Exception:
                pass
        if euler_mode is not None:
            try:
                new_layer.LayerRotationMode = euler_mode
            except Exception:
                pass
        try:
            new_layer.Weight = 100.0
            new_layer.Mute = False
        except Exception:
            pass
    take.SetCurrentLayer(new_idx)
    return new_idx


def _build_channel_curves_for_take(
    take,
    targets,
    sample_ticks,
    player,
    scene,
    frame_ticks,
    ticks_per_sec,
    per_frame,
    sdk,
    adaptive_tol=1e-4,
    max_subdiv_depth=3,
):
    """Evaluate all segments in batched passes and solve exact Hermite keys."""
    if not targets or len(sample_ticks) < 2:
        return {}

    # Track per-target interval grids (identical initially; sparse mode may
    # subdivide intervals only on targets whose midpoint residual > adaptive_tol).
    intervals = [
        [(sample_ticks[i], sample_ticks[i + 1]) for i in range(len(sample_ticks) - 1)]
        for _ in targets
    ]

    # Step 1: Gather all initial endpoints + 1/3 + 2/3 sample timestamps
    query_ticks = set(sample_ticks)
    for t0, t1 in intervals[0]:
        dt = t1 - t0
        if dt > 2:
            query_ticks.add(int(round(t0 + dt / 3.0)))
            query_ticks.add(int(round(t0 + 2.0 * dt / 3.0)))
            if not per_frame:
                query_ticks.add((t0 + t1) // 2)

    cache = _sample_all_targets_at_times(
        query_ticks,
        targets,
        player,
        scene,
        frame_ticks,
        sdk,
    )

    # Step 2: Adaptive midpoint refinement for Sparse mode (handles Quaternion
    # rotations, animated layer weights, or non-polynomial constraints).
    if not per_frame:
        min_dt = max(2, int(frame_ticks) if frame_ticks > 0 else 2)
        for _depth in range(max_subdiv_depth):
            next_queries = set()
            any_split = False
            for t_idx, target in enumerate(targets):
                ch_count = target["channel_count"]
                is_rot = target["is_rotation"]
                new_segs = []
                prev_end_rot = None
                for seg in intervals[t_idx]:
                    t0, t1 = seg
                    dt_ticks = t1 - t0
                    if dt_ticks <= min_dt:
                        new_segs.append(seg)
                        continue
                    t_a = int(round(t0 + dt_ticks / 3.0))
                    t_b = int(round(t0 + 2.0 * dt_ticks / 3.0))
                    t_mid = (t0 + t1) // 2
                    y0_raw = cache[t0][t_idx]
                    y1_raw = cache[t_a][t_idx]
                    y2_raw = cache[t_b][t_idx]
                    y3_raw = cache[t1][t_idx]
                    ym_raw = cache[t_mid][t_idx]
                    if is_rot:
                        base_r = prev_end_rot if prev_end_rot is not None else y0_raw
                        y0_u = tuple(unwrap_euler_degree(base_r[c], y0_raw[c]) for c in range(3))
                        y1_u = tuple(unwrap_euler_degree(y0_u[c], y1_raw[c]) for c in range(3))
                        y2_u = tuple(unwrap_euler_degree(y1_u[c], y2_raw[c]) for c in range(3))
                        y3_u = tuple(unwrap_euler_degree(y2_u[c], y3_raw[c]) for c in range(3))
                        ym_u = tuple(unwrap_euler_degree(y0_u[c], ym_raw[c]) for c in range(3))
                        prev_end_rot = y3_u
                    else:
                        y0_u, y1_u, y2_u, y3_u, ym_u = y0_raw, y1_raw, y2_raw, y3_raw, ym_raw

                    dt_sec = dt_ticks / ticks_per_sec
                    tol = adaptive_tol * (10.0 if is_rot else 1.0)
                    needs_split = False
                    for c in range(ch_count):
                        d0, d1 = solve_cubic_hermite_derivatives(
                            y0_u[c], y1_u[c], y2_u[c], y3_u[c], dt_sec
                        )
                        pred = evaluate_cubic_hermite(
                            y0_u[c], y3_u[c], d0, d1, dt_sec, 0.5
                        )
                        if abs(ym_u[c] - pred) > tol:
                            needs_split = True
                            break
                    if needs_split:
                        any_split = True
                        for sub0, sub1 in ((t0, t_mid), (t_mid, t1)):
                            new_segs.append((sub0, sub1))
                            sub_dt = sub1 - sub0
                            if sub_dt > 2:
                                next_queries.add(int(round(sub0 + sub_dt / 3.0)))
                                next_queries.add(int(round(sub0 + 2.0 * sub_dt / 3.0)))
                                next_queries.add((sub0 + sub1) // 2)
                    else:
                        new_segs.append(seg)
                intervals[t_idx] = new_segs
            if not any_split:
                break
            missing = [t for t in next_queries if t not in cache]
            if missing:
                cache.update(
                    _sample_all_targets_at_times(
                        missing,
                        targets,
                        player,
                        scene,
                        frame_ticks,
                        sdk,
                    )
                )

    # Step 3: Check near-boundary samples ONLY for candidate stepped segments
    pre_end_candidates = {}
    post_start_candidates = {}
    boundary_queries = set()
    for t_idx, target in enumerate(targets):
        ch_count = target["channel_count"]
        for s_idx, (t0, t1) in enumerate(intervals[t_idx]):
            dt_ticks = t1 - t0
            if dt_ticks <= 2:
                continue
            t_a = int(round(t0 + dt_ticks / 3.0))
            t_b = int(round(t0 + 2.0 * dt_ticks / 3.0))
            y0 = cache[t0][t_idx]
            y1 = cache[t_a][t_idx]
            y2 = cache[t_b][t_idx]
            y3 = cache[t1][t_idx]
            for c in range(ch_count):
                if abs(y3[c] - y0[c]) <= 1e-4:
                    continue
                if abs(y1[c] - y0[c]) <= 1e-5 and abs(y2[c] - y0[c]) <= 1e-5:
                    t_pre = t1 - max(1, dt_ticks // 1000)
                    pre_end_candidates[(t_idx, s_idx)] = t_pre
                    if t_pre not in cache:
                        boundary_queries.add(t_pre)
                    break
                if abs(y1[c] - y3[c]) <= 1e-5 and abs(y2[c] - y3[c]) <= 1e-5:
                    t_post = t0 + max(1, dt_ticks // 1000)
                    post_start_candidates[(t_idx, s_idx)] = t_post
                    if t_post not in cache:
                        boundary_queries.add(t_post)
                    break

    if boundary_queries:
        cache.update(
            _sample_all_targets_at_times(
                boundary_queries,
                targets,
                player,
                scene,
                frame_ticks,
                sdk,
            )
        )

    # Step 4: Solve derivatives & channel payloads per target
    solved = {}
    for t_idx, target in enumerate(targets):
        segs = intervals[t_idx]
        ch_count = target["channel_count"]
        is_rot = target["is_rotation"]

        key_times = [segs[0][0]] + [seg[1] for seg in segs]
        n = len(key_times)
        endpoint_vals = [[0.0] * n for _ in range(ch_count)]
        left_d = [[0.0] * n for _ in range(ch_count)]
        right_d = [[0.0] * n for _ in range(ch_count)]
        seg_types = [["cubic"] * (n - 1) for _ in range(ch_count)]

        prev_rot = None
        for idx, t_ticks in enumerate(key_times):
            raw = cache[t_ticks][t_idx]
            if is_rot and prev_rot is not None:
                raw = tuple(unwrap_euler_degree(prev_rot[c], raw[c]) for c in range(3))
            if is_rot:
                prev_rot = raw
            for c in range(ch_count):
                endpoint_vals[c][idx] = float(raw[c])

        for s_idx, (t0, t1) in enumerate(segs):
            dt_ticks = t1 - t0
            dt_sec = dt_ticks / ticks_per_sec
            if dt_sec <= 1e-12:
                continue
            t_a = int(round(t0 + dt_ticks / 3.0))
            t_b = int(round(t0 + 2.0 * dt_ticks / 3.0))
            y1_raw = cache[t_a][t_idx]
            y2_raw = cache[t_b][t_idx]
            t_pre = pre_end_candidates.get((t_idx, s_idx))
            y_pre_raw = cache[t_pre][t_idx] if t_pre is not None else None
            t_post = post_start_candidates.get((t_idx, s_idx))
            y_post_raw = cache[t_post][t_idx] if t_post is not None else None

            for c in range(ch_count):
                y0 = endpoint_vals[c][s_idx]
                y3 = endpoint_vals[c][s_idx + 1]
                y1 = y1_raw[c]
                y2 = y2_raw[c]
                y_pre = y_pre_raw[c] if y_pre_raw is not None else y2
                y_post = y_post_raw[c] if y_post_raw is not None else y1
                if is_rot:
                    y1 = unwrap_euler_degree(y0, y1)
                    y2 = unwrap_euler_degree(y1, y2)
                    y_pre = unwrap_euler_degree(y2, y_pre)
                    y_post = unwrap_euler_degree(y0, y_post)

                if t_pre is not None and is_constant_segment(y0, y1, y2, y3, y_pre):
                    seg_types[c][s_idx] = "constant_normal"
                    right_d[c][s_idx] = 0.0
                    left_d[c][s_idx + 1] = 0.0
                elif t_post is not None and is_constant_next_segment(y0, y1, y2, y3, y_post):
                    seg_types[c][s_idx] = "constant_next"
                    right_d[c][s_idx] = 0.0
                    left_d[c][s_idx + 1] = 0.0
                else:
                    d0, d1 = solve_cubic_hermite_derivatives(
                        y0, y1, y2, y3, dt_sec
                    )
                    right_d[c][s_idx] = d0
                    left_d[c][s_idx + 1] = d1

        solved[t_idx] = (key_times, endpoint_vals, left_d, right_d, seg_types)

    return solved


def bake_take_layers_exact(take, settings=None, context=None, sdk=None):
    """Bake all unmuted layers in ``take`` to one layer using exact Hermite tangents."""
    sdk = sdk or _sdk(context)
    cfg = normalize_exact_bake_settings(settings)
    system = sdk.FBSystem()
    scene = system.Scene
    player = sdk.FBPlayerControl()

    if take is None:
        return {"baked_takes": 0, "baked_properties": 0, "baked_keys": 0}

    takes_to_bake = list(scene.Takes) if cfg["all_takes"] else [take]
    orig_take = system.CurrentTake
    orig_time = sdk.FBTime(int(system.LocalTime.Get()))
    orig_snap = player.SnapMode

    total_props = 0
    total_keys = 0
    baked_takes = 0

    try:
        player.SnapMode = sdk.FBTransportSnapMode.kFBTransportSnapModeNoSnap
        time_mode = player.GetTransportFps()
        frame_ticks = int(sdk.FBTime(0, 0, 0, 1, 0, time_mode).Get())
        ticks_per_sec = float(sdk.FBTime(0, 0, 1, 0).Get())

        with _suspend_scene_solvers(scene, sdk):
            with _undo_transaction("Exact Bake Animation Layers", context=context, sdk=sdk):
                for target_take in takes_to_bake:
                    system.CurrentTake = target_take
                    scene.Evaluate()

                    span = target_take.LocalTimeSpan
                    start_ticks = int(span.GetStart().Get())
                    stop_ticks = int(span.GetStop().Get())
                    if stop_ticks < start_ticks:
                        continue

                    raw_targets = collect_bake_targets(
                        scene,
                        selected_only=cfg["selected_only"],
                        sdk=sdk,
                    )
                    targets = filter_keyed_targets(
                        target_take,
                        raw_targets,
                        start_ticks,
                        stop_ticks,
                        player,
                        scene,
                        frame_ticks,
                        sdk=sdk,
                    )
                    if not targets:
                        continue

                    sample_ticks = collect_sample_ticks(
                        target_take,
                        targets,
                        start_ticks,
                        stop_ticks,
                        frame_ticks,
                        per_frame=cfg["per_frame"],
                        merge_to_base=cfg["merge_to_base"],
                        sdk=sdk,
                    )
                    if len(sample_ticks) < 2:
                        continue

                    solved = _build_channel_curves_for_take(
                        target_take,
                        targets,
                        sample_ticks,
                        player,
                        scene,
                        frame_ticks,
                        ticks_per_sec,
                        per_frame=cfg["per_frame"],
                        sdk=sdk,
                    )
                    if not solved:
                        continue

                    _prepare_target_layer(
                        target_take,
                        merge_to_base=cfg["merge_to_base"],
                        sdk=sdk,
                    )

                    for t_idx, target in enumerate(targets):
                        if t_idx not in solved:
                            continue
                        key_times, endpoint_vals, left_d, right_d, seg_types = solved[t_idx]
                        curves = _ensure_target_curves(
                            target["property"],
                            target["channel_count"],
                            sdk,
                        )
                        if not curves:
                            continue
                        total_props += 1
                        for c_idx, curve in enumerate(curves):
                            _write_exact_fcurve(
                                curve,
                                key_times,
                                endpoint_vals[c_idx],
                                left_d[c_idx],
                                right_d[c_idx],
                                seg_types[c_idx],
                                sdk,
                            )
                            total_keys += len(key_times)

                    baked_takes += 1
                    scene.Evaluate()
    finally:
        try:
            player.SnapMode = orig_snap
        except Exception:
            pass
        try:
            if orig_take is not None:
                system.CurrentTake = orig_take
        except Exception:
            pass
        try:
            player.Goto(orig_time)
            scene.Evaluate()
        except Exception:
            pass

    return {
        "baked_takes": baked_takes,
        "baked_properties": total_props,
        "baked_keys": total_keys,
    }
