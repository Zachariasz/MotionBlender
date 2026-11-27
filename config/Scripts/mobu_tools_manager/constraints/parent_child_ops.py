"""Dynamic Parent/Child constraint operations and parent-space offset math."""

from __future__ import absolute_import

from contextlib import contextmanager
import math


CONSTRAINT_TYPE_NAMES = ("Parent/Child", "Parent-Child", "Parent Child")


class ConstraintOffsetBinding(object):
    """Active single-parent Parent/Child constraint bound to a child model."""

    def __init__(
        self,
        constraint,
        parent_model,
        child_model,
        offset_t_prop,
        offset_r_prop,
        weight_prop=None,
    ):
        self.constraint = constraint
        self.parent_model = parent_model
        self.child_model = child_model
        self.offset_t_prop = offset_t_prop
        self.offset_r_prop = offset_r_prop
        self.weight_prop = weight_prop


def _sdk(context=None):
    sdk = getattr(context, "sdk", None) if context is not None else None
    if sdk is not None:
        return sdk
    import pyfbsdk

    return pyfbsdk


def is_valid_component(component):
    if component is None:
        return False
    is_valid = getattr(component, "IsValid", None)
    if callable(is_valid):
        try:
            return bool(is_valid())
        except Exception:
            return False
    return True


def component_name(component, attribute="Name"):
    try:
        value = str(getattr(component, attribute) or "").strip()
        if value:
            return value
    except Exception:
        pass
    if attribute != "Name":
        try:
            value = str(getattr(component, "Name") or "").strip()
            if value:
                return value
        except Exception:
            pass
    return "<unnamed>"


@contextmanager
def undo_scope(context, label):
    undo = getattr(context, "undo", None)
    transaction = getattr(undo, "transaction", None)
    if callable(transaction):
        with transaction(label) as scope:
            yield scope
        return
    yield None


def evaluate_scene(context, sdk=None):
    evaluation = getattr(context, "evaluation", None) if context else None
    if evaluation is not None:
        for method_name in ("evaluate", "flush"):
            method = getattr(evaluation, method_name, None)
            if callable(method):
                method()
                return
    try:
        (sdk or _sdk(context)).FBSystem().Scene.Evaluate()
    except Exception:
        pass


def _notify_timeline_keys_overlay():
    try:
        from ..features import parent_child_timeline_keys

        parent_child_timeline_keys.refresh()
    except Exception:
        pass


def resolve_reference_groups(constraint):
    constrained_index = None
    source_index = None
    group_count = 0
    try:
        group_count = int(constraint.ReferenceGroupGetCount())
    except Exception:
        group_count = 0

    for index in range(group_count):
        try:
            group_name = str(constraint.ReferenceGroupGetName(index)).casefold()
        except Exception:
            group_name = ""
        if source_index is None and (
            "source" in group_name or "parent" in group_name
        ):
            source_index = index
        if constrained_index is None and (
            "constrained" in group_name
            or "child" in group_name
            or "recipient" in group_name
        ):
            constrained_index = index

    if constrained_index is None:
        constrained_index = 0
    if source_index is None:
        source_index = 1 if group_count > 1 else 0
    if constrained_index == source_index and group_count > 1:
        source_index = 1 if constrained_index == 0 else 0
    return constrained_index, source_index


def _same_component(left, right):
    if left is right:
        return True
    if left is None or right is None:
        return False
    try:
        return bool(left == right)
    except Exception:
        return False


def is_parent_child_constraint(constraint):
    if not is_valid_component(constraint):
        return False
    try:
        group_count = int(constraint.ReferenceGroupGetCount())
    except Exception:
        return False
    if group_count < 2:
        return False
    names = []
    for index in range(group_count):
        try:
            names.append(str(constraint.ReferenceGroupGetName(index)).casefold())
        except Exception:
            names.append("")
    has_child = any("constrained" in name or "child" in name for name in names)
    has_parent = any("source" in name or "parent" in name for name in names)
    if not (has_child and has_parent):
        return False
    prop_list = getattr(constraint, "PropertyList", None)
    if prop_list is not None and hasattr(prop_list, "Find"):
        if prop_list.Find("AffectTranslationX") is not None:
            return True
    desc = str(getattr(constraint, "Description", "") or "").casefold()
    name = str(getattr(constraint, "Name", "") or "").casefold()
    has_parent_child_groups = any("parent" in n for n in names) and any(
        "child" in n for n in names
    )
    return (
        ("parent" in desc and "child" in desc)
        or ("parent" in name and "child" in name)
        or has_parent_child_groups
    )


def _group_models(constraint, group_index):
    models = []
    try:
        count = int(constraint.ReferenceGetCount(group_index))
    except Exception:
        count = 0
    for idx in range(count):
        try:
            item = constraint.ReferenceGet(group_index, idx)
        except Exception:
            item = None
        if is_valid_component(item):
            models.append(item)
    return tuple(models)


def constraints_for_child(scene, child_model):
    """Return all Parent/Child constraints driving ``child_model``."""
    if scene is None or not is_valid_component(child_model):
        return ()
    matches = []
    try:
        constraints = tuple(getattr(scene, "Constraints", ()) or ())
    except Exception:
        constraints = ()
    for constraint in constraints:
        if not is_parent_child_constraint(constraint):
            continue
        constrained_idx, _source_idx = resolve_reference_groups(constraint)
        children = _group_models(constraint, constrained_idx)
        if any(_same_component(candidate, child_model) for candidate in children):
            matches.append(constraint)
    return tuple(matches)


def constraint_parents(constraint):
    if not is_valid_component(constraint):
        return ()
    _constrained_idx, source_idx = resolve_reference_groups(constraint)
    return _group_models(constraint, source_idx)


def find_constraint_pair(scene, parent_model, child_model):
    for constraint in constraints_for_child(scene, child_model):
        parents = constraint_parents(constraint)
        if any(_same_component(candidate, parent_model) for candidate in parents):
            return constraint
    return None


def find_property(component, name):
    prop_list = getattr(component, "PropertyList", None)
    if prop_list is None:
        return None
    finder = getattr(prop_list, "Find", None)
    if callable(finder):
        try:
            prop = finder(name)
            if prop is not None:
                return prop
        except Exception:
            pass
    try:
        for prop in prop_list:
            if getattr(prop, "Name", None) == name:
                return prop
    except Exception:
        pass
    return None


def offset_properties(constraint, parent_model):
    """Return ``(offset_t_prop, offset_r_prop)`` for ``parent_model``."""
    candidates = []
    for attr in ("Name", "LongName"):
        try:
            value = str(getattr(parent_model, attr) or "").strip()
        except Exception:
            value = ""
        if value and value not in candidates:
            candidates.append(value)

    for prefix in candidates:
        prop_t = find_property(constraint, prefix + ".Offset T")
        prop_r = find_property(constraint, prefix + ".Offset R")
        if prop_t is not None and prop_r is not None:
            return prop_t, prop_r

    # Fallback when parent was renamed after constraint creation.
    prop_t = None
    prop_r = None
    try:
        for prop in getattr(constraint, "PropertyList", ()) or ():
            pname = str(getattr(prop, "Name", "") or "")
            if prop_t is None and pname.endswith(".Offset T"):
                prop_t = prop
            elif prop_r is None and pname.endswith(".Offset R"):
                prop_r = prop
    except Exception:
        pass
    return prop_t, prop_r


def _numeric_prop(prop, default=0.0):
    if prop is None:
        return float(default)
    try:
        return float(prop.Data)
    except Exception:
        return float(default)


def active_parent_child_binding(scene, child_model):
    """Return active single-parent ConstraintOffsetBinding for ``child_model``."""
    active_candidates = []
    for constraint in constraints_for_child(scene, child_model):
        if not bool(getattr(constraint, "Active", False)):
            continue
        weight_prop = find_property(constraint, "Weight")
        if weight_prop is not None and _numeric_prop(weight_prop, 100.0) <= 0.0:
            continue
        parents = constraint_parents(constraint)
        if not parents:
            continue
        weighted_parents = []
        for parent in parents:
            pweight = find_property(
                constraint, component_name(parent, "Name") + ".Weight"
            )
            if pweight is None or _numeric_prop(pweight, 100.0) > 0.0:
                weighted_parents.append(parent)
        if len(weighted_parents) != 1:
            continue
        parent_model = weighted_parents[0]
        offset_t, offset_r = offset_properties(constraint, parent_model)
        if offset_t is None or offset_r is None:
            continue
        active_candidates.append(
            ConstraintOffsetBinding(
                constraint=constraint,
                parent_model=parent_model,
                child_model=child_model,
                offset_t_prop=offset_t,
                offset_r_prop=offset_r,
                weight_prop=weight_prop,
            )
        )
    if len(active_candidates) != 1:
        return None
    return active_candidates[0]


def _vec3(values):
    return [float(values[0]), float(values[1]), float(values[2])]


def _euler_xyz_to_matrix3(deg_xyz):
    rx, ry, rz = [math.radians(float(v)) for v in deg_xyz[:3]]
    cx, sx = math.cos(rx), math.sin(rx)
    cy, sy = math.cos(ry), math.sin(ry)
    cz, sz = math.cos(rz), math.sin(rz)
    # R = Rz * Ry * Rx (MotionBuilder XYZ extrinsic / ZYX intrinsic)
    return [
        [cy * cz, cz * sx * sy - cx * sz, cx * cz * sy + sx * sz],
        [cy * sz, cx * cz + sx * sy * sz, cx * sy * sz - cz * sx],
        [-sy, cy * sx, cx * cy],
    ]


def _matrix3_to_euler_xyz(mat):
    sy = max(-1.0, min(1.0, -float(mat[2][0])))
    ry = math.asin(sy)
    if abs(abs(sy) - 1.0) > 1e-6:
        rx = math.atan2(float(mat[2][1]), float(mat[2][2]))
        rz = math.atan2(float(mat[1][0]), float(mat[0][0]))
    else:
        rx = math.atan2(-float(mat[1][2]), float(mat[1][1]))
        rz = 0.0
    return [math.degrees(rx), math.degrees(ry), math.degrees(rz)]


def _mat4_from_tr(translation, rotation_deg):
    r = _euler_xyz_to_matrix3(rotation_deg)
    return [
        [r[0][0], r[0][1], r[0][2], float(translation[0])],
        [r[1][0], r[1][1], r[1][2], float(translation[1])],
        [r[2][0], r[2][1], r[2][2], float(translation[2])],
        [0.0, 0.0, 0.0, 1.0],
    ]


def _mat4_mul(a, b):
    return [
        [sum(a[r][k] * b[k][c] for k in range(4)) for c in range(4)]
        for r in range(4)
    ]


def _mat4_inverse_rigid(m):
    r = [[m[row][col] for col in range(3)] for row in range(3)]
    t = [m[0][3], m[1][3], m[2][3]]
    rt = [[r[col][row] for col in range(3)] for row in range(3)]
    inv_t = [
        -(rt[row][0] * t[0] + rt[row][1] * t[1] + rt[row][2] * t[2])
        for row in range(3)
    ]
    return [
        [rt[0][0], rt[0][1], rt[0][2], inv_t[0]],
        [rt[1][0], rt[1][1], rt[1][2], inv_t[1]],
        [rt[2][0], rt[2][1], rt[2][2], inv_t[2]],
        [0.0, 0.0, 0.0, 1.0],
    ]


def _fbmatrix_to_rows(matrix):
    return [
        [float(matrix[col * 4 + row]) for col in range(4)]
        for row in range(4)
    ]


def _rows_to_fbmatrix(sdk, rows):
    matrix = sdk.FBMatrix()
    for row in range(4):
        for col in range(4):
            matrix[col * 4 + row] = float(rows[row][col])
    return matrix


def model_world_tr(sdk, model):
    """Return ``(world_translation, world_rotation_deg)`` for ``model``."""
    t_vec = sdk.FBVector3d()
    r_vec = sdk.FBVector3d()
    try:
        model.GetVector(
            t_vec, sdk.FBModelTransformationType.kModelTranslation, True
        )
        model.GetVector(
            r_vec, sdk.FBModelTransformationType.kModelRotation, True
        )
        return _vec3(t_vec), _vec3(r_vec)
    except Exception:
        return _vec3(model.Translation), _vec3(model.Rotation)


def _model_world_matrix_rows(sdk, model):
    fb_matrix_cls = getattr(sdk, "FBMatrix", None)
    if fb_matrix_cls is not None and hasattr(model, "GetMatrix"):
        try:
            matrix = fb_matrix_cls()
            model.GetMatrix(
                matrix,
                sdk.FBModelTransformationType.kModelTransformation,
                True,
            )
            return _fbmatrix_to_rows(matrix)
        except Exception:
            pass
    t, r = model_world_tr(sdk, model)
    return _mat4_from_tr(t, r)


def world_matrix_to_parent_local_tr(sdk, parent_model, world_translation, world_rotation_matrix3=None, world_rotation_deg=None):
    """Express a desired world transform in ``parent_model``'s local space."""
    if world_rotation_matrix3 is not None:
        child_rows = [
            [
                float(world_rotation_matrix3[0][0]),
                float(world_rotation_matrix3[0][1]),
                float(world_rotation_matrix3[0][2]),
                float(world_translation[0]),
            ],
            [
                float(world_rotation_matrix3[1][0]),
                float(world_rotation_matrix3[1][1]),
                float(world_rotation_matrix3[1][2]),
                float(world_translation[1]),
            ],
            [
                float(world_rotation_matrix3[2][0]),
                float(world_rotation_matrix3[2][1]),
                float(world_rotation_matrix3[2][2]),
                float(world_translation[2]),
            ],
            [0.0, 0.0, 0.0, 1.0],
        ]
    else:
        child_rows = _mat4_from_tr(
            world_translation,
            world_rotation_deg if world_rotation_deg is not None else [0.0, 0.0, 0.0],
        )

    if parent_model is None:
        rot_deg = (
            list(world_rotation_deg)
            if world_rotation_deg is not None
            else _matrix3_to_euler_xyz([row[:3] for row in child_rows[:3]])
        )
        return _vec3(world_translation), rot_deg

    # Prefer MotionBuilder's native FBMatrix math when available.
    if (
        hasattr(sdk, "FBMatrix")
        and hasattr(sdk, "FBMatrixInverse")
        and hasattr(sdk, "FBMatrixMult")
        and hasattr(sdk, "FBMatrixToTranslation")
        and hasattr(sdk, "FBMatrixToRotation")
        and hasattr(parent_model, "GetMatrix")
    ):
        try:
            parent_mat = sdk.FBMatrix()
            parent_model.GetMatrix(
                parent_mat,
                sdk.FBModelTransformationType.kModelTransformation,
                True,
            )
            inv_parent = sdk.FBMatrix()
            sdk.FBMatrixInverse(inv_parent, parent_mat)
            child_mat = _rows_to_fbmatrix(sdk, child_rows)
            rel_mat = sdk.FBMatrix()
            sdk.FBMatrixMult(rel_mat, inv_parent, child_mat)
            out_t = sdk.FBVector4d() if hasattr(sdk, "FBVector4d") else sdk.FBVector3d()
            out_r = sdk.FBVector3d()
            sdk.FBMatrixToTranslation(out_t, rel_mat)
            sdk.FBMatrixToRotation(out_r, rel_mat)
            return _vec3(out_t), _vec3(out_r)
        except Exception:
            pass

    parent_rows = _model_world_matrix_rows(sdk, parent_model)
    rel_rows = _mat4_mul(_mat4_inverse_rigid(parent_rows), child_rows)
    rel_t = [rel_rows[0][3], rel_rows[1][3], rel_rows[2][3]]
    rel_r = _matrix3_to_euler_xyz([row[:3] for row in rel_rows[:3]])
    return rel_t, rel_r


def compute_parent_relative_offset(sdk, parent_model, child_model):
    """Compute ``(offset_t, offset_r)`` preserving ``child_model``'s world pose."""
    child_rows = _model_world_matrix_rows(sdk, child_model)
    child_t = [child_rows[0][3], child_rows[1][3], child_rows[2][3]]
    child_r_mat = [row[:3] for row in child_rows[:3]]
    return world_matrix_to_parent_local_tr(
        sdk, parent_model, child_t, world_rotation_matrix3=child_r_mat
    )


def read_vector3_prop(prop):
    if prop is None:
        return [0.0, 0.0, 0.0]
    data = getattr(prop, "Data", None)
    if data is None:
        return [0.0, 0.0, 0.0]
    return [float(data[0]), float(data[1]), float(data[2])]


def write_vector3_prop(sdk, prop, values):
    if prop is None:
        return
    vec_cls = getattr(sdk, "FBVector3d", None)
    if callable(vec_cls):
        prop.Data = vec_cls(float(values[0]), float(values[1]), float(values[2]))
    else:
        prop.Data = [float(values[0]), float(values[1]), float(values[2])]


def _current_time(sdk):
    system = sdk.FBSystem()
    local_time = getattr(system, "LocalTime", None)
    if local_time is not None:
        return local_time
    return sdk.FBTime(0, 0, 0, 0)


def _stepped_frame_time(sdk, base_time, frame_delta):
    if frame_delta == 0:
        return base_time
    try:
        base_frame = int(base_time.GetFrame())
    except Exception:
        base_frame = 0
    try:
        transport_mode = sdk.FBPlayerControl().GetTransportFps()
        return sdk.FBTime(0, 0, 0, base_frame + int(frame_delta), 0, transport_mode)
    except Exception:
        try:
            return sdk.FBTime(0, 0, 0, base_frame + int(frame_delta))
        except Exception:
            return base_time


def _time_ticks(time_obj):
    getter = getattr(time_obj, "Get", None)
    if callable(getter):
        return int(getter())
    return int(getattr(time_obj, "ticks", 0))


def _apply_constant_normal_mode(sdk, key):
    interp_enum = getattr(sdk, "FBInterpolation", None)
    constant = (
        getattr(interp_enum, "kFBInterpolationConstant", None)
        if interp_enum is not None
        else None
    )
    if constant is not None:
        try:
            key.Interpolation = constant
        except Exception:
            pass
    const_enum = getattr(sdk, "FBTangentConstantMode", None)
    normal_mode = (
        getattr(const_enum, "kFBTangentConstantModeNormal", None)
        if const_enum is not None
        else None
    )
    if normal_mode is not None:
        try:
            key.TangentConstantMode = normal_mode
        except Exception:
            pass


def _property_has_any_keys(prop):
    if prop is None:
        return False
    is_animated = getattr(prop, "IsAnimated", None)
    if callable(is_animated) and not is_animated():
        return False
    get_node = getattr(prop, "GetAnimationNode", None)
    if not callable(get_node):
        return False
    try:
        node = get_node()
    except Exception:
        return False
    if node is None:
        return False
    sub_nodes = tuple(getattr(node, "Nodes", ()) or ())
    nodes = sub_nodes if sub_nodes else (node,)
    for sub in nodes:
        fcurve = getattr(sub, "FCurve", None)
        if fcurve is None:
            continue
        try:
            if len(getattr(fcurve, "Keys", ()) or ()) > 0:
                return True
        except Exception:
            continue
    return False


def _weight_had_active_segment_before(weight_prop, now_time):
    if weight_prop is None or not _property_has_any_keys(weight_prop):
        return False
    try:
        node = weight_prop.GetAnimationNode()
        fcurve = getattr(node, "FCurve", None) if node is not None else None
        if fcurve is None:
            return False
        now_ticks = _time_ticks(now_time)
        for key in getattr(fcurve, "Keys", ()) or ():
            if _time_ticks(key.Time) < now_ticks and float(key.Value) > 0.0:
                return True
    except Exception:
        return False
    return False


def _vectors_differ(left, right, tol=1e-4):
    if left is None or right is None:
        return True
    return any(abs(float(left[index]) - float(right[index])) > tol for index in range(3))


def _latest_key_before(prop, target_time):
    if prop is None:
        return None
    is_animated = getattr(prop, "IsAnimated", None)
    if callable(is_animated) and not is_animated():
        return None
    get_node = getattr(prop, "GetAnimationNode", None)
    if not callable(get_node):
        return None
    try:
        node = get_node()
    except Exception:
        return None
    if node is None:
        return None
    fcurve = getattr(node, "FCurve", None)
    if fcurve is None:
        return None
    target_ticks = _time_ticks(target_time)
    latest = None
    latest_ticks = None
    try:
        for key in getattr(fcurve, "Keys", ()) or ():
            ticks = _time_ticks(key.Time)
            if ticks < target_ticks and (
                latest_ticks is None or ticks >= latest_ticks
            ):
                latest = key
                latest_ticks = ticks
    except Exception:
        return None
    return latest


def _ensure_previous_stepped_value(sdk, prop, now_time, prev_time, expected):
    """Ensure the segment leading into ``now_time`` holds ``expected``."""
    latest = _latest_key_before(prop, now_time)
    if latest is None:
        set_stepped_scalar_key(sdk, prop, prev_time, expected)
        return
    try:
        latest_val = float(latest.Value)
    except Exception:
        latest_val = None
    if latest_val is not None and abs(latest_val - float(expected)) <= 1e-4:
        _apply_constant_normal_mode(sdk, latest)
        return
    set_stepped_scalar_key(sdk, prop, prev_time, expected)


def _apply_flat_user_tangents(sdk, key):
    tangent_enum = getattr(sdk, "FBTangentMode", None)
    user_mode = (
        getattr(tangent_enum, "kFBTangentModeUser", None)
        if tangent_enum is not None
        else None
    )
    if user_mode is not None:
        try:
            key.TangentMode = user_mode
        except Exception:
            pass
    for attr in ("LeftDerivative", "RightDerivative"):
        try:
            setattr(key, attr, 0.0)
        except Exception:
            pass


def _apply_flat_stepped_key(sdk, key):
    _apply_flat_user_tangents(sdk, key)
    _apply_constant_normal_mode(sdk, key)


def _model_tr_props(model):
    t_prop = find_property(model, "Lcl Translation") or getattr(
        model, "Translation", None
    )
    r_prop = find_property(model, "Lcl Rotation") or getattr(
        model, "Rotation", None
    )
    return t_prop, r_prop


def _preserve_vector3_before_time(
    prop,
    hold_time,
    now_time,
    seed_values=None,
    sdk=None,
    only_if_unkeyed=False,
):
    """Hold existing or initial Vector3d value at ``hold_time`` before a jump."""
    if prop is None:
        return False
    is_animated = getattr(prop, "IsAnimated", None)
    was_animated = bool(is_animated()) if callable(is_animated) else False
    if not was_animated and seed_values is None:
        return False
    if not was_animated and seed_values is not None:
        set_anim = getattr(prop, "SetAnimated", None)
        if callable(set_anim):
            set_anim(True)
    get_node = getattr(prop, "GetAnimationNode", None)
    if not callable(get_node):
        return False
    try:
        node = get_node()
    except Exception:
        return False
    if node is None:
        return False
    sub_nodes = tuple(getattr(node, "Nodes", ()) or ())
    if len(sub_nodes) < 3:
        return False
    now_ticks = _time_ticks(now_time)
    hold_ticks = _time_ticks(hold_time)
    changed = False
    for index in range(3):
        fcurve = getattr(sub_nodes[index], "FCurve", None)
        if fcurve is None:
            continue
        keys = tuple(getattr(fcurve, "Keys", ()) or ())
        prior_keys = [k for k in keys if _time_ticks(k.Time) < now_ticks]
        if not prior_keys:
            if seed_values is None:
                continue
            hold_val = float(seed_values[index])
            key_idx = fcurve.KeyAdd(hold_time, hold_val)
            if sdk is not None and key_idx is not None and int(key_idx) >= 0:
                try:
                    _apply_flat_stepped_key(sdk, fcurve.Keys[int(key_idx)])
                except Exception:
                    pass
            changed = True
            continue
        if only_if_unkeyed:
            continue
        existing_hold = next(
            (k for k in prior_keys if _time_ticks(k.Time) == hold_ticks),
            None,
        )
        if existing_hold is not None:
            if sdk is not None:
                _apply_flat_stepped_key(sdk, existing_hold)
            continue
        eval_fn = getattr(fcurve, "Evaluate", None)
        if callable(eval_fn):
            try:
                hold_val = float(eval_fn(hold_time))
            except Exception:
                hold_val = float(prior_keys[-1].Value)
        else:
            hold_val = float(prior_keys[-1].Value)
        key_idx = fcurve.KeyAdd(hold_time, hold_val)
        if sdk is not None and key_idx is not None and int(key_idx) >= 0:
            try:
                _apply_flat_stepped_key(sdk, fcurve.Keys[int(key_idx)])
            except Exception:
                pass
        changed = True
    return changed


def set_stepped_scalar_key(sdk, prop, time_obj, value):
    """Set a constant-interpolated scalar keyframe holding left value."""
    if prop is None:
        return False
    set_anim = getattr(prop, "SetAnimated", None)
    if callable(set_anim):
        set_anim(True)
    node = prop.GetAnimationNode()
    if node is None:
        return False
    fcurve = getattr(node, "FCurve", None)
    if fcurve is None:
        return False
    key_idx = fcurve.KeyAdd(time_obj, float(value))
    if key_idx is not None and int(key_idx) >= 0:
        try:
            _apply_constant_normal_mode(sdk, fcurve.Keys[int(key_idx)])
        except Exception:
            pass
    return True


def set_vector3_key(
    prop, time_obj, values, sdk=None, flat_tangents=False
):
    """Set XYZ keyframes on a Vector3d property's animation sub-nodes."""
    if prop is None:
        return False
    set_anim = getattr(prop, "SetAnimated", None)
    if callable(set_anim):
        set_anim(True)
    node = prop.GetAnimationNode()
    if node is None:
        return False
    sub_nodes = tuple(getattr(node, "Nodes", ()) or ())
    if len(sub_nodes) < 3:
        return False
    for index in range(3):
        fcurve = getattr(sub_nodes[index], "FCurve", None)
        if fcurve is not None:
            key_idx = fcurve.KeyAdd(time_obj, float(values[index]))
            if (
                flat_tangents
                and sdk is not None
                and key_idx is not None
                and int(key_idx) >= 0
            ):
                try:
                    _apply_flat_user_tangents(sdk, fcurve.Keys[int(key_idx)])
                except Exception:
                    pass
    return True


def key_model_tr_at_time(sdk, model, time_obj, local_t, local_r):
    t_prop = find_property(model, "Lcl Translation") or getattr(
        model, "Translation", None
    )
    r_prop = find_property(model, "Lcl Rotation") or getattr(
        model, "Rotation", None
    )
    t_keyed = False
    r_keyed = False
    if hasattr(t_prop, "GetAnimationNode"):
        t_keyed = set_vector3_key(
            t_prop, time_obj, local_t, sdk=sdk, flat_tangents=True
        )
    elif hasattr(model, "Translation") and hasattr(
        model.Translation, "GetAnimationNode"
    ):
        t_keyed = set_vector3_key(
            model.Translation, time_obj, local_t, sdk=sdk, flat_tangents=True
        )
    if hasattr(r_prop, "GetAnimationNode"):
        r_keyed = set_vector3_key(
            r_prop, time_obj, local_r, sdk=sdk, flat_tangents=True
        )
    elif hasattr(model, "Rotation") and hasattr(
        model.Rotation, "GetAnimationNode"
    ):
        r_keyed = set_vector3_key(
            model.Rotation, time_obj, local_r, sdk=sdk, flat_tangents=True
        )
    if not t_keyed:
        model.Translation = sdk.FBVector3d(*[float(v) for v in local_t])
    if not r_keyed:
        model.Rotation = sdk.FBVector3d(*[float(v) for v in local_r])


def _create_parent_child_instance(sdk):
    manager = sdk.FBConstraintManager()
    normalized_targets = tuple(
        name.replace("/", "").replace("-", "").replace(" ", "").casefold()
        for name in CONSTRAINT_TYPE_NAMES
    )
    fallback_index = None
    for index in range(int(manager.TypeGetCount())):
        try:
            type_name = str(manager.TypeGetName(index))
        except Exception:
            continue
        compact = (
            type_name.replace("/", "")
            .replace("-", "")
            .replace(" ", "")
            .casefold()
        )
        if compact in normalized_targets:
            constraint = manager.TypeCreateConstraint(index)
            if constraint is not None:
                return constraint
        if fallback_index is None and "parent" in compact and "child" in compact:
            fallback_index = index
    if fallback_index is not None:
        constraint = manager.TypeCreateConstraint(fallback_index)
        if constraint is not None:
            return constraint
    for name in CONSTRAINT_TYPE_NAMES:
        try:
            constraint = manager.TypeCreateConstraint(name)
        except Exception:
            constraint = None
        if constraint is not None:
            return constraint
    raise RuntimeError(
        "MotionBuilder could not create a 'Parent/Child' constraint."
    )


def create_or_attach_constraint(context, parent_model, child_model, keyed=False):
    """Create or re-attach a Parent/Child constraint, optionally keyed."""
    if not is_valid_component(parent_model) or not is_valid_component(
        child_model
    ):
        raise RuntimeError(
            "Selected parent or child object is no longer valid in the scene."
        )
    if parent_model is child_model:
        raise ValueError("Parent and child objects must be distinct models.")

    sdk = _sdk(context)
    scene = getattr(context, "scene", None) or sdk.FBSystem().Scene
    parent_name = component_name(parent_model, "Name")
    child_name = component_name(child_model, "Name")

    existing = find_constraint_pair(scene, parent_model, child_model)
    created_new = existing is None
    constraint = existing

    with undo_scope(context, "Create Parent/Child Constraint") as scope:
        try:
            if constraint is None:
                constraint = _create_parent_child_instance(sdk)
                constraint.Name = "Parent/Child (%s -> %s)" % (
                    parent_name,
                    child_name,
                )
                constrained_idx, source_idx = resolve_reference_groups(
                    constraint
                )
                if not constraint.ReferenceAdd(constrained_idx, child_model):
                    raise RuntimeError(
                        "Could not attach '%s' as Child (Constrained object)."
                        % child_name
                    )
                if not constraint.ReferenceAdd(source_idx, parent_model):
                    raise RuntimeError(
                        "Could not attach '%s' as Parent (Source)."
                        % parent_name
                    )
            if hasattr(constraint, "Lock"):
                constraint.Lock = False

            offset_t_prop, offset_r_prop = offset_properties(
                constraint, parent_model
            )
            weight_prop = find_property(constraint, "Weight")
            if scope is not None:
                for prop in (offset_t_prop, offset_r_prop, weight_prop):
                    if prop is not None:
                        scope.add_property(prop)

            if keyed:
                offset_t, offset_r = compute_parent_relative_offset(
                    sdk, parent_model, child_model
                )
                now = _current_time(sdk)
                prev = _stepped_frame_time(sdk, now, -1)
                child_t_prop, child_r_prop = _model_tr_props(child_model)
                if scope is not None:
                    scope.add_model_trs(child_model)
                _preserve_vector3_before_time(
                    child_t_prop,
                    prev,
                    now,
                    seed_values=_vec3(child_model.Translation),
                    sdk=sdk,
                )
                _preserve_vector3_before_time(
                    child_r_prop,
                    prev,
                    now,
                    seed_values=_vec3(child_model.Rotation),
                    sdk=sdk,
                )
                had_prior_active = (
                    not created_new
                ) and _weight_had_active_segment_before(weight_prop, now)
                prev_offset_t = (
                    read_vector3_prop(offset_t_prop)
                    if offset_t_prop is not None
                    else None
                )
                prev_offset_r = (
                    read_vector3_prop(offset_r_prop)
                    if offset_r_prop is not None
                    else None
                )
                if weight_prop is not None:
                    _ensure_previous_stepped_value(
                        sdk, weight_prop, now, prev, 0.0
                    )
                    set_stepped_scalar_key(sdk, weight_prop, now, 100.0)
                    weight_prop.Data = 100.0
                for offset_prop, prev_val, new_val in (
                    (offset_t_prop, prev_offset_t, offset_t),
                    (offset_r_prop, prev_offset_r, offset_r),
                ):
                    if offset_prop is None:
                        continue
                    needs_offset_key = _property_has_any_keys(offset_prop) or (
                        had_prior_active and _vectors_differ(prev_val, new_val)
                    )
                    if needs_offset_key:
                        _preserve_vector3_before_time(
                            offset_prop,
                            prev,
                            now,
                            seed_values=prev_val,
                            sdk=sdk,
                        )
                        write_vector3_prop(sdk, offset_prop, new_val)
                        set_vector3_key(
                            offset_prop,
                            now,
                            new_val,
                            sdk=sdk,
                            flat_tangents=True,
                        )
                    else:
                        write_vector3_prop(sdk, offset_prop, new_val)
                if not getattr(constraint, "Active", False):
                    constraint.Active = True
            else:
                if not created_new and offset_t_prop is not None and offset_r_prop is not None:
                    offset_t, offset_r = compute_parent_relative_offset(
                        sdk, parent_model, child_model
                    )
                    write_vector3_prop(sdk, offset_t_prop, offset_t)
                    write_vector3_prop(sdk, offset_r_prop, offset_r)
                    if weight_prop is not None:
                        weight_prop.Data = 100.0
                    constraint.Active = True
                else:
                    snap = getattr(constraint, "Snap", None)
                    if callable(snap):
                        snap()
                    else:
                        snap_suggested = getattr(
                            constraint, "SnapSuggested", None
                        )
                        if callable(snap_suggested):
                            snap_suggested()
                    if not getattr(constraint, "Active", False):
                        constraint.Active = True
        except Exception:
            if created_new and constraint is not None:
                try:
                    constraint.FBDelete()
                except Exception:
                    pass
            raise

    evaluate_scene(context, sdk)
    _notify_timeline_keys_overlay()
    return {
        "created": True,
        "created_new": created_new,
        "keyed": bool(keyed),
        "constraint": constraint,
        "parent": parent_model,
        "child": child_model,
    }


def unparent_at_current_frame(context, child_model, constraint=None):
    """Key Weight -> 0 (stepped) at current frame while keeping world pose."""
    if not is_valid_component(child_model):
        raise RuntimeError("Selected child object is no longer valid.")

    sdk = _sdk(context)
    scene = getattr(context, "scene", None) or sdk.FBSystem().Scene
    if constraint is None:
        binding = active_parent_child_binding(scene, child_model)
        if binding is not None:
            constraint = binding.constraint
        else:
            candidates = [
                item
                for item in constraints_for_child(scene, child_model)
                if bool(getattr(item, "Active", False))
            ]
            if not candidates:
                raise RuntimeError(
                    "No active Parent/Child constraint found on '%s'."
                    % component_name(child_model)
                )
            constraint = candidates[0]

    # Sample child's world matrix BEFORE dropping Weight to 0.
    world_rows = _model_world_matrix_rows(sdk, child_model)
    world_t = [world_rows[0][3], world_rows[1][3], world_rows[2][3]]
    world_r_mat = [row[:3] for row in world_rows[:3]]
    try:
        hier_parent = child_model.Parent
    except Exception:
        hier_parent = None
    local_t, local_r = world_matrix_to_parent_local_tr(
        sdk, hier_parent, world_t, world_rotation_matrix3=world_r_mat
    )

    weight_prop = find_property(constraint, "Weight")
    now = _current_time(sdk)
    prev = _stepped_frame_time(sdk, now, -1)

    with undo_scope(context, "Unparent at Current Frame") as scope:
        if scope is not None:
            scope.add_model_trs(child_model)
            if weight_prop is not None:
                scope.add_property(weight_prop)
        if weight_prop is not None:
            _ensure_previous_stepped_value(
                sdk, weight_prop, now, prev, 100.0
            )
            set_stepped_scalar_key(sdk, weight_prop, now, 0.0)
            weight_prop.Data = 0.0
        else:
            constraint.Active = False
        key_model_tr_at_time(sdk, child_model, now, local_t, local_r)

    evaluate_scene(context, sdk)
    _notify_timeline_keys_overlay()
    return {
        "unparented": True,
        "constraint": constraint,
        "child": child_model,
        "local_t": local_t,
        "local_r": local_r,
    }


def key_constraint_offset(context, child_model, constraint=None):
    """Key the active Parent/Child constraint's Offset T and Offset R."""
    sdk = _sdk(context)
    scene = getattr(context, "scene", None) or sdk.FBSystem().Scene
    binding = active_parent_child_binding(scene, child_model)
    if binding is None and constraint is not None:
        parents = constraint_parents(constraint)
        if parents:
            ot, orot = offset_properties(constraint, parents[0])
            binding = ConstraintOffsetBinding(
                constraint,
                parents[0],
                child_model,
                ot,
                orot,
                find_property(constraint, "Weight"),
            )
    if binding is None:
        raise RuntimeError(
            "No active single-parent Parent/Child constraint found on '%s'."
            % component_name(child_model)
        )

    now = _current_time(sdk)
    offset_t = read_vector3_prop(binding.offset_t_prop)
    offset_r = read_vector3_prop(binding.offset_r_prop)

    with undo_scope(context, "Key Parent/Child Offset") as scope:
        if scope is not None:
            scope.add_property(binding.offset_t_prop)
            scope.add_property(binding.offset_r_prop)
        set_vector3_key(binding.offset_t_prop, now, offset_t)
        set_vector3_key(binding.offset_r_prop, now, offset_r)

    evaluate_scene(context, sdk)
    _notify_timeline_keys_overlay()
    return {
        "keyed": True,
        "constraint": binding.constraint,
        "offset_t": offset_t,
        "offset_r": offset_r,
    }


def bake_and_delete_constraint(context, child_model, constraint=None):
    """Plot child transform over current take and delete ``constraint``."""
    if not is_valid_component(child_model):
        raise RuntimeError("Selected child object is no longer valid.")

    sdk = _sdk(context)
    system = sdk.FBSystem()
    scene = getattr(context, "scene", None) or system.Scene
    if constraint is None:
        candidates = constraints_for_child(scene, child_model)
        if not candidates:
            raise RuntimeError(
                "No Parent/Child constraint found on '%s'."
                % component_name(child_model)
            )
        constraint = candidates[0]

    with undo_scope(context, "Bake and Remove Parent/Child Constraint") as scope:
        if scope is not None:
            scope.add_model_trs(child_model)

        take = system.CurrentTake
        plotted = False
        if take is not None and hasattr(take, "PlotTakeOnObjects"):
            try:
                options = sdk.FBPlotOptions()
                options.PlotAllTakes = False
                options.PlotOnFrame = True
                try:
                    transport_mode = sdk.FBPlayerControl().GetTransportFps()
                    options.PlotPeriod = sdk.FBTime(
                        0, 0, 0, 1, 0, transport_mode
                    )
                except Exception:
                    options.PlotPeriod = sdk.FBTime(0, 0, 0, 1)
                obj_list = sdk.FBModelList()
                obj_list.append(child_model)
                plotted = bool(take.PlotTakeOnObjects(options, obj_list))
            except Exception:
                plotted = False

        if not plotted:
            # Deterministic per-frame fallback for takes/mocks without PlotTakeOnObjects
            start_time = take.LocalTimeSpan.GetStart()
            stop_time = take.LocalTimeSpan.GetStop()
            start_frame = int(start_time.GetFrame())
            stop_frame = int(stop_time.GetFrame())
            original_time = _current_time(sdk)
            try:
                hier_parent = child_model.Parent
            except Exception:
                hier_parent = None
            sampled = []
            player = sdk.FBPlayerControl()
            try:
                for frame in range(start_frame, stop_frame + 1):
                    t = _stepped_frame_time(
                        sdk, sdk.FBTime(0, 0, 0, 0), frame
                    )
                    if hasattr(player, "Goto"):
                        player.Goto(t)
                    scene.Evaluate()
                    rows = _model_world_matrix_rows(sdk, child_model)
                    wt = [rows[0][3], rows[1][3], rows[2][3]]
                    wr = [row[:3] for row in rows[:3]]
                    lt, lr = world_matrix_to_parent_local_tr(
                        sdk, hier_parent, wt, world_rotation_matrix3=wr
                    )
                    sampled.append((t, lt, lr))
                constraint.Active = False
                for t, lt, lr in sampled:
                    key_model_tr_at_time(sdk, child_model, t, lt, lr)
            finally:
                if hasattr(player, "Goto"):
                    player.Goto(original_time)
        else:
            constraint.Active = False

        constraint.FBDelete()

    evaluate_scene(context, sdk)
    _notify_timeline_keys_overlay()
    return {"baked": True, "deleted": True, "child": child_model}
