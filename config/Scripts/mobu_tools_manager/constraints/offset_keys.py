"""Layer-safe reading, moving, and deleting of Parent/Child offset keys."""

from __future__ import absolute_import

from . import parent_child_ops as ops


def _safe(callback, default=None):
    try:
        return callback()
    except (AttributeError, RuntimeError, ReferenceError, TypeError, ValueError):
        return default


def _time_ticks(value):
    if value is None:
        return None
    getter = getattr(value, "Get", None)
    if callable(getter):
        result = _safe(getter, None)
        if result is not None:
            return _safe(lambda: int(result), None)
    ticks_attr = getattr(value, "ticks", None)
    if ticks_attr is not None:
        return _safe(lambda: int(ticks_attr), None)
    return _safe(lambda: int(value), None)


def _transport_mode(sdk):
    player_cls = getattr(sdk, "FBPlayerControl", None)
    if player_cls is None:
        return None
    player = _safe(player_cls, None)
    if player is None:
        return None
    getter = getattr(player, "GetTransportFps", None)
    if callable(getter):
        return _safe(getter, None)
    return None


def _ticks_per_frame(sdk, transport_mode=None):
    fb_time = getattr(sdk, "FBTime", None)
    if fb_time is not None:
        for args in (
            (0, 0, 0, 1, 0, transport_mode) if transport_mode is not None else None,
            (0, 0, 0, 1),
        ):
            if args is None:
                continue
            ticks = _time_ticks(_safe(lambda args=args: fb_time(*args), None))
            if ticks is not None and ticks > 0:
                return int(ticks)
    return None


def _frame_from_time(time_obj, ticks_per_frame=None):
    get_frame = getattr(time_obj, "GetFrame", None)
    if callable(get_frame):
        frame_val = _safe(get_frame, None)
        if frame_val is not None:
            try:
                return int(round(float(frame_val)))
            except (TypeError, ValueError):
                pass
    ticks = _time_ticks(time_obj)
    if ticks is None:
        return None
    if ticks_per_frame and ticks_per_frame > 0:
        return int(round(float(ticks) / float(ticks_per_frame)))
    return int(ticks)


def _time_for_frame(sdk, frame, ticks_per_frame=None, transport_mode=None):
    frame_int = int(round(float(frame)))
    fb_time = getattr(sdk, "FBTime", None)
    if fb_time is not None:
        if transport_mode is not None:
            time_obj = _safe(
                lambda: fb_time(0, 0, 0, frame_int, 0, transport_mode), None
            )
            if time_obj is not None:
                return time_obj
        time_obj = _safe(lambda: fb_time(0, 0, 0, frame_int), None)
        if time_obj is not None:
            return time_obj
        if ticks_per_frame and ticks_per_frame > 0:
            time_obj = _safe(
                lambda: fb_time(int(frame_int * ticks_per_frame)), None
            )
            if time_obj is not None:
                return time_obj
    return None


def _current_layer_index(take):
    if take is None:
        return None
    getter = getattr(take, "GetCurrentLayer", None)
    if not callable(getter):
        return None
    current = _safe(getter, None)
    if current is None:
        return None
    if isinstance(current, int):
        return int(current)
    layer_count = _safe(take.GetLayerCount, 0) or 0
    for index in range(int(layer_count)):
        candidate = _safe(lambda index=index: take.GetLayer(index), None)
        if candidate is current:
            return index
    return None


def _is_override_layer(take, layer_index):
    if take is None or layer_index is None or int(layer_index) <= 0:
        return False
    layer = _safe(lambda: take.GetLayer(int(layer_index)), None)
    if layer is None:
        return False
    mode = _safe(lambda: getattr(layer, "LayerMode", None), None)
    if mode is None:
        return False
    return "override" in str(mode).casefold()


def _curve_for_node(node, layer_index, avoid_lazy_override=False):
    if node is None:
        return None
    if layer_index is not None:
        get_fcurve = getattr(node, "GetFCurve", None)
        if callable(get_fcurve):
            return _safe(lambda: get_fcurve(int(layer_index)), None)
    if avoid_lazy_override:
        # Never touch .FCurve directly on an unverified Override layer; reading
        # it lazily allocates a (0, 0, 0) override curve blocking BaseAnimation.
        return None
    return getattr(node, "FCurve", None)


def _curves_for_property(prop, layer_index, take=None):
    """Return FCurves for an already-animated property without mutating unkeyed nodes."""
    if prop is None:
        return ()
    is_animated = getattr(prop, "IsAnimated", None)
    if callable(is_animated) and not bool(_safe(is_animated, False)):
        return ()
    get_node = getattr(prop, "GetAnimationNode", None)
    if not callable(get_node):
        return ()
    root = _safe(get_node, None)
    if root is None:
        return ()
    avoid_lazy_override = _is_override_layer(take, layer_index)
    sub_nodes = tuple(_safe(lambda: getattr(root, "Nodes", ()), ()) or ())
    nodes = sub_nodes if sub_nodes else (root,)
    curves = []
    seen = set()
    for node in nodes:
        curve = _curve_for_node(
            node, layer_index, avoid_lazy_override=avoid_lazy_override
        )
        if curve is not None and id(curve) not in seen:
            seen.add(id(curve))
            curves.append(curve)
    return tuple(curves)


def _selected_models(context, models=None, sdk=None):
    if models is not None:
        return tuple(m for m in models if ops.is_valid_component(m))
    selection = getattr(context, "selection", None)
    if selection is not None:
        getter = getattr(selection, "models", None)
        if callable(getter):
            resolved = _safe(getter, ()) or ()
        elif isinstance(selection, (tuple, list, set)):
            resolved = selection
        else:
            resolved = ()
        if resolved:
            return tuple(m for m in resolved if ops.is_valid_component(m))
    sdk = sdk or ops._sdk(context)
    if sdk is not None:
        model_list_cls = getattr(sdk, "FBModelList", None)
        get_selected = getattr(sdk, "FBGetSelectedModels", None)
        if callable(model_list_cls) and callable(get_selected):
            selected = _safe(model_list_cls, None)
            if selected is not None:
                _safe(lambda: get_selected(selected))
                return tuple(m for m in selected if ops.is_valid_component(m))
    return ()


def _expand_models_with_hik_aux(scene, child_models, sdk=None):
    expanded = []
    seen = set()
    for model in child_models:
        if not ops.is_valid_component(model):
            continue
        if id(model) not in seen:
            seen.add(id(model))
            expanded.append(model)
        info = _safe(
            lambda m=model: ops.resolve_hik_effector_info(sdk, scene, m), None
        )
        if info is not None and not info.get("is_aux"):
            aux_eff = info.get("aux_effector")
            if ops.is_valid_component(aux_eff) and id(aux_eff) not in seen:
                seen.add(id(aux_eff))
                expanded.append(aux_eff)
    return tuple(expanded)


def _collect_constraint_properties(scene, child_models, sdk=None):
    """Collect deduplicated (constraint_name, offset_props, weight_props) entries."""
    offset_entries = []
    weight_entries = []
    seen_offset_props = set()
    seen_weight_props = set()
    seen_constraints = set()
    child_count = 0

    for model in _expand_models_with_hik_aux(scene, child_models, sdk=sdk):
        constraints = ops.constraints_for_child(scene, model)
        if constraints:
            child_count += 1
        for constraint in constraints:
            cid = id(constraint)
            cname = ops.component_name(constraint)
            parents = ops.constraint_parents(constraint)
            if not parents:
                parents = (None,)
            for parent in parents:
                if parent is not None:
                    prop_t, prop_r = ops.offset_properties(constraint, parent)
                else:
                    prop_t, prop_r = _fallback_offset_properties(constraint)
                for prop, axis_kind in ((prop_t, "t"), (prop_r, "r")):
                    if prop is not None and id(prop) not in seen_offset_props:
                        seen_offset_props.add(id(prop))
                        offset_entries.append((cname, axis_kind, prop))
                if parent is not None:
                    pweight = ops.parent_weight_property(constraint, parent)
                    if pweight is not None and id(pweight) not in seen_weight_props:
                        seen_weight_props.add(id(pweight))
                        weight_entries.append((cname, pweight))
            if cid not in seen_constraints:
                seen_constraints.add(cid)
                cweight = ops.find_property(constraint, "Weight")
                if cweight is not None and id(cweight) not in seen_weight_props:
                    seen_weight_props.add(id(cweight))
                    weight_entries.append((cname, cweight))

    return child_count, tuple(offset_entries), tuple(weight_entries)


def _fallback_offset_properties(constraint):
    prop_t = None
    prop_r = None
    for prop in _safe(lambda: tuple(getattr(constraint, "PropertyList", ()) or ()), ()):
        pname = str(getattr(prop, "Name", "") or "")
        if prop_t is None and pname.endswith(".Offset T"):
            prop_t = prop
        elif prop_r is None and pname.endswith(".Offset R"):
            prop_r = prop
    return prop_t, prop_r


def collect_offset_key_snapshot(context, sdk=None, models=None):
    """Read Parent/Child offset & weight keys into immutable primitive tuples.

    Returns a dict:
        {
            "child_count": int,
            "offset_keys": ((frame, ticks, has_t, has_r, constraint_names), ...),
            "weight_keys": ((frame, ticks, constraint_names), ...),
        }
    """
    resolved_sdk = sdk or ops._sdk(context)
    scene = getattr(context, "scene", None)
    if scene is None:
        scene = _safe(lambda: resolved_sdk.FBSystem().Scene, None)
    take = getattr(context, "take", None)
    if take is None:
        take = _safe(lambda: resolved_sdk.FBSystem().CurrentTake, None)
    layer_index = _current_layer_index(take)
    selected = _selected_models(context, models=models, sdk=resolved_sdk)
    if scene is None or not selected:
        return {"child_count": 0, "offset_keys": (), "weight_keys": ()}

    child_count, offset_entries, weight_entries = _collect_constraint_properties(
        scene, selected, sdk=resolved_sdk
    )
    if not offset_entries and not weight_entries:
        return {"child_count": child_count, "offset_keys": (), "weight_keys": ()}

    transport_mode = _transport_mode(resolved_sdk)
    tpf = _ticks_per_frame(resolved_sdk, transport_mode)

    offset_by_frame = {}
    for cname, axis_kind, prop in offset_entries:
        for curve in _curves_for_property(prop, layer_index, take=take):
            for key in _safe(lambda curve=curve: tuple(getattr(curve, "Keys", ()) or ()), ()):
                key_time = getattr(key, "Time", None)
                ticks = _time_ticks(key_time)
                frame = _frame_from_time(key_time, tpf)
                if ticks is None or frame is None:
                    continue
                bucket = offset_by_frame.get(frame)
                if bucket is None:
                    bucket = {
                        "ticks": ticks,
                        "has_t": False,
                        "has_r": False,
                        "names": set(),
                    }
                    offset_by_frame[frame] = bucket
                if axis_kind == "t":
                    bucket["has_t"] = True
                else:
                    bucket["has_r"] = True
                bucket["names"].add(cname)

    weight_by_frame = {}
    for cname, prop in weight_entries:
        for curve in _curves_for_property(prop, layer_index, take=take):
            for key in _safe(lambda curve=curve: tuple(getattr(curve, "Keys", ()) or ()), ()):
                key_time = getattr(key, "Time", None)
                ticks = _time_ticks(key_time)
                frame = _frame_from_time(key_time, tpf)
                if ticks is None or frame is None:
                    continue
                bucket = weight_by_frame.get(frame)
                if bucket is None:
                    bucket = {"ticks": ticks, "names": set()}
                    weight_by_frame[frame] = bucket
                bucket["names"].add(cname)

    offset_keys = tuple(
        (
            int(frame),
            int(data["ticks"]),
            bool(data["has_t"]),
            bool(data["has_r"]),
            tuple(sorted(data["names"])),
        )
        for frame, data in sorted(offset_by_frame.items(), key=lambda item: item[1]["ticks"])
    )
    weight_keys = tuple(
        (int(frame), int(data["ticks"]), tuple(sorted(data["names"])))
        for frame, data in sorted(weight_by_frame.items(), key=lambda item: item[1]["ticks"])
    )
    return {
        "child_count": int(child_count),
        "offset_keys": offset_keys,
        "weight_keys": weight_keys,
    }


def _begin_curve_edit(curve):
    for name in ("EditBegin", "KeyModifyBegin"):
        method = getattr(curve, name, None)
        if callable(method):
            _safe(method, None)
            return name
    return None


def _end_curve_edit(curve, mode):
    if mode == "EditBegin":
        method = getattr(curve, "EditEnd", None)
        if callable(method):
            _safe(method, None)
    elif mode == "KeyModifyBegin":
        method = getattr(curve, "KeyModifyEnd", None)
        if callable(method):
            _safe(method, None)


def _delete_curve_key(curve, index):
    for name in ("KeyDeleteByIndexRange", "KeyDelete"):
        method = getattr(curve, name, None)
        if callable(method):
            try:
                method(int(index), int(index))
                return True
            except TypeError:
                pass
            except Exception:
                return False
    remove_fn = getattr(curve, "KeyRemove", None)
    if callable(remove_fn):
        try:
            remove_fn(int(index))
            return True
        except Exception:
            return False
    return False


def _set_curve_key_time(curve, index, time_obj):
    setter = getattr(curve, "KeySetTime", None)
    if callable(setter):
        try:
            setter(int(index), time_obj)
            return True
        except Exception:
            pass
    try:
        curve.Keys[int(index)].Time = time_obj
        return True
    except Exception:
        return False


def _curve_key_frames(curve, tpf):
    keys = _safe(lambda: tuple(getattr(curve, "Keys", ()) or ()), ())
    entries = []
    for index, key in enumerate(keys):
        key_time = getattr(key, "Time", None)
        ticks = _time_ticks(key_time)
        frame = _frame_from_time(key_time, tpf)
        if ticks is not None and frame is not None:
            entries.append((index, frame, ticks))
    return entries


def move_offset_keys_frames(
    context,
    selected_frames,
    delta_frames,
    sdk=None,
    models=None,
):
    """Shift Offset T/R keys at ``selected_frames`` by ``delta_frames`` with Undo."""
    frame_set = set(int(frame) for frame in (selected_frames or ()))
    delta = int(delta_frames or 0)
    if not frame_set or delta == 0:
        return {
            "moved_keys": 0,
            "overwritten_keys": 0,
            "curves_edited": 0,
            "new_frames": tuple(sorted(frame_set)),
        }

    resolved_sdk = sdk or ops._sdk(context)
    scene = getattr(context, "scene", None) or _safe(
        lambda: resolved_sdk.FBSystem().Scene, None
    )
    take = getattr(context, "take", None) or _safe(
        lambda: resolved_sdk.FBSystem().CurrentTake, None
    )
    layer_index = _current_layer_index(take)
    selected = _selected_models(context, models=models, sdk=resolved_sdk)
    if scene is None or not selected:
        return {
            "moved_keys": 0,
            "overwritten_keys": 0,
            "curves_edited": 0,
            "new_frames": tuple(sorted(frame_set)),
        }

    _child_count, offset_entries, _weight_entries = _collect_constraint_properties(
        scene, selected, sdk=resolved_sdk
    )
    if not offset_entries:
        return {
            "moved_keys": 0,
            "overwritten_keys": 0,
            "curves_edited": 0,
            "new_frames": tuple(sorted(frame_set)),
        }

    transport_mode = _transport_mode(resolved_sdk)
    tpf = _ticks_per_frame(resolved_sdk, transport_mode)
    destination_frames = set(frame + delta for frame in frame_set)

    moved_keys = 0
    overwritten_keys = 0
    curves_edited = 0
    moved_destination_frames = set()

    with ops.undo_scope(context, "Move Parent/Child Offset Keys") as scope:
        for _cname, _axis_kind, prop in offset_entries:
            curves = _curves_for_property(prop, layer_index)
            if not curves:
                continue
            if scope is not None:
                _safe(lambda prop=prop: scope.add_property(prop), None)
            for curve in curves:
                entries = _curve_key_frames(curve, tpf)
                moving_entries = [item for item in entries if item[1] in frame_set]
                if not moving_entries:
                    continue
                target_map = dict(
                    (item[1], item[1] + delta) for item in moving_entries
                )
                occupied_targets = set(target_map.values())
                overwrite_indices = sorted(
                    (
                        item[0]
                        for item in entries
                        if item[1] in occupied_targets and item[1] not in frame_set
                    ),
                    reverse=True,
                )
                edit_mode = _begin_curve_edit(curve)
                curve_changed = False
                try:
                    for idx in overwrite_indices:
                        if _delete_curve_key(curve, idx):
                            overwritten_keys += 1
                            curve_changed = True
                    if overwrite_indices:
                        entries = _curve_key_frames(curve, tpf)
                        moving_entries = [
                            item for item in entries if item[1] in frame_set
                        ]
                    # Directional ordering preserves remaining unshifted indices
                    # when KeySetTime re-sorts the curve.
                    ordered = sorted(
                        moving_entries,
                        key=lambda item: (item[2], item[0]),
                        reverse=(delta > 0),
                    )
                    for idx, frame, _ticks in ordered:
                        new_frame = frame + delta
                        new_time = _time_for_frame(
                            resolved_sdk, new_frame, tpf, transport_mode
                        )
                        if new_time is not None and _set_curve_key_time(
                            curve, idx, new_time
                        ):
                            moved_keys += 1
                            curve_changed = True
                            moved_destination_frames.add(int(new_frame))
                finally:
                    _end_curve_edit(curve, edit_mode)
                if curve_changed:
                    curves_edited += 1

    if curves_edited:
        ops.evaluate_scene(context, sdk=resolved_sdk)

    return {
        "moved_keys": int(moved_keys),
        "overwritten_keys": int(overwritten_keys),
        "curves_edited": int(curves_edited),
        "new_frames": tuple(sorted(moved_destination_frames)),
    }


def delete_offset_keys_frames(context, selected_frames, sdk=None, models=None):
    """Delete Offset T/R keys at ``selected_frames`` with Undo."""
    frame_set = set(int(frame) for frame in (selected_frames or ()))
    if not frame_set:
        return {"deleted_keys": 0, "curves_edited": 0}

    resolved_sdk = sdk or ops._sdk(context)
    scene = getattr(context, "scene", None) or _safe(
        lambda: resolved_sdk.FBSystem().Scene, None
    )
    take = getattr(context, "take", None) or _safe(
        lambda: resolved_sdk.FBSystem().CurrentTake, None
    )
    layer_index = _current_layer_index(take)
    selected = _selected_models(context, models=models, sdk=resolved_sdk)
    if scene is None or not selected:
        return {"deleted_keys": 0, "curves_edited": 0}

    _child_count, offset_entries, _weight_entries = _collect_constraint_properties(
        scene, selected, sdk=resolved_sdk
    )
    if not offset_entries:
        return {"deleted_keys": 0, "curves_edited": 0}

    transport_mode = _transport_mode(resolved_sdk)
    tpf = _ticks_per_frame(resolved_sdk, transport_mode)
    deleted_keys = 0
    curves_edited = 0

    with ops.undo_scope(context, "Delete Parent/Child Offset Keys") as scope:
        for _cname, _axis_kind, prop in offset_entries:
            curves = _curves_for_property(prop, layer_index)
            if not curves:
                continue
            if scope is not None:
                _safe(lambda prop=prop: scope.add_property(prop), None)
            for curve in curves:
                entries = _curve_key_frames(curve, tpf)
                delete_indices = sorted(
                    (item[0] for item in entries if item[1] in frame_set),
                    reverse=True,
                )
                if not delete_indices:
                    continue
                edit_mode = _begin_curve_edit(curve)
                curve_changed = False
                try:
                    for idx in delete_indices:
                        if _delete_curve_key(curve, idx):
                            deleted_keys += 1
                            curve_changed = True
                finally:
                    _end_curve_edit(curve, edit_mode)
                if curve_changed:
                    curves_edited += 1

    if curves_edited:
        ops.evaluate_scene(context, sdk=resolved_sdk)

    return {
        "deleted_keys": int(deleted_keys),
        "curves_edited": int(curves_edited),
    }
