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
    begin = getattr(undo, "begin", None)
    if callable(begin):
        tx = begin(label)
        try:
            yield tx
        except Exception:
            cancel = getattr(tx, "cancel", None)
            if callable(cancel):
                cancel()
            raise
        else:
            commit = getattr(tx, "commit", None)
            if callable(commit):
                commit()
        return
    yield None


def _scope_add_object_create(scope, obj):
    if scope is None or obj is None:
        return
    fn = getattr(scope, "add_object_create", None)
    if callable(fn):
        fn(obj)


def _scope_add_object_destroy(scope, obj):
    if scope is None or obj is None:
        return
    fn = getattr(scope, "add_object_destroy", None)
    if callable(fn):
        fn(obj)


def _scope_add_constraint_state(scope, constraint):
    if scope is None or constraint is None:
        return
    for prop_name in ("Active", "Lock", "Weight"):
        prop = find_property(constraint, prop_name)
        if prop is not None:
            scope.add_property(prop)


@contextmanager
def _base_animation_layer_scope(sdk):
    take = None
    orig_layer = None
    try:
        take = getattr(sdk.FBSystem(), "CurrentTake", None)
        get_layer = (
            getattr(take, "GetCurrentLayer", None)
            if take is not None
            else None
        )
        set_layer = (
            getattr(take, "SetCurrentLayer", None)
            if take is not None
            else None
        )
        if callable(get_layer) and callable(set_layer):
            layer_idx = int(get_layer())
            if layer_idx > 0:
                set_layer(0)
                orig_layer = layer_idx
    except Exception:
        orig_layer = None
    try:
        yield
    finally:
        if orig_layer is not None and take is not None:
            try:
                take.SetCurrentLayer(orig_layer)
            except Exception:
                pass


def evaluate_scene(context, sdk=None):
    evaluation = getattr(context, "evaluation", None) if context else None
    if evaluation is not None:
        for method_name in ("evaluate", "flush_now", "flush"):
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


def parent_weight_property(constraint, parent_model):
    """Return the per-source ``<Parent>.Weight`` property on ``constraint``."""
    if constraint is None or parent_model is None:
        return None
    for attr in ("LongName", "Name"):
        try:
            value = str(getattr(parent_model, attr) or "").strip()
        except Exception:
            value = ""
        if value:
            prop = find_property(constraint, value + ".Weight")
            if prop is not None:
                return prop
    return None


def offset_properties(constraint, parent_model):
    """Return ``(offset_t_prop, offset_r_prop)`` for ``parent_model``."""
    candidates = []
    for attr in ("LongName", "Name"):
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

    # Fallback when a single parent was renamed after constraint creation.
    if len(constraint_parents(constraint)) > 1:
        return None, None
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


def active_parent_of_constraint(constraint):
    """Return the unique active parent model driving ``constraint``, or ``None``."""
    if not is_valid_component(constraint) or not bool(
        getattr(constraint, "Active", False)
    ):
        return None
    weight_prop = find_property(constraint, "Weight")
    if weight_prop is not None and _numeric_prop(weight_prop, 100.0) <= 0.0:
        return None
    parents = constraint_parents(constraint)
    if not parents:
        return None
    weighted_parents = []
    for parent in parents:
        pweight = parent_weight_property(constraint, parent)
        if pweight is None or _numeric_prop(pweight, 100.0) > 0.0:
            weighted_parents.append(parent)
    if len(weighted_parents) != 1:
        return None
    return weighted_parents[0]


def active_parent_child_binding(scene, child_model):
    """Return active single-parent ConstraintOffsetBinding for ``child_model``."""
    active_candidates = []
    for constraint in constraints_for_child(scene, child_model):
        parent_model = active_parent_of_constraint(constraint)
        if parent_model is None:
            continue
        weight_prop = find_property(constraint, "Weight")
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
    vec_cls = getattr(sdk, "FBVector3d", None)
    trans_type = getattr(sdk, "FBModelTransformationType", None)
    if (
        callable(vec_cls)
        and trans_type is not None
        and hasattr(model, "GetVector")
    ):
        t_vec = vec_cls()
        r_vec = vec_cls()
        try:
            model.GetVector(t_vec, trans_type.kModelTranslation, True)
            model.GetVector(r_vec, trans_type.kModelRotation, True)
            return _vec3(t_vec), _vec3(r_vec)
        except Exception:
            pass
    return (
        _vec3(getattr(model, "Translation", (0.0, 0.0, 0.0))),
        _vec3(getattr(model, "Rotation", (0.0, 0.0, 0.0))),
    )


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


def _set_model_world_matrix_rows(sdk, model, world_rows):
    if model is None or world_rows is None:
        return False
    fb_matrix_cls = getattr(sdk, "FBMatrix", None)
    if fb_matrix_cls is not None and hasattr(model, "SetMatrix"):
        try:
            matrix = _rows_to_fbmatrix(sdk, world_rows)
            model.SetMatrix(
                matrix,
                sdk.FBModelTransformationType.kModelTransformation,
                True,
            )
            return True
        except Exception:
            pass
    wt = [world_rows[0][3], world_rows[1][3], world_rows[2][3]]
    wr = _matrix3_to_euler_xyz([row[:3] for row in world_rows[:3]])
    set_vec = getattr(model, "SetVector", None)
    if callable(set_vec):
        try:
            set_vec(
                sdk.FBVector3d(*wt),
                sdk.FBModelTransformationType.kModelTranslation,
                True,
            )
            set_vec(
                sdk.FBVector3d(*wr),
                sdk.FBModelTransformationType.kModelRotation,
                True,
            )
            return True
        except Exception:
            pass
    try:
        model.Translation = sdk.FBVector3d(*wt)
        model.Rotation = sdk.FBVector3d(*wr)
        return True
    except Exception:
        return False


def _hik_aux1_set_id(sdk):
    set_enum = getattr(sdk, "FBEffectorSetID", None)
    if set_enum is None:
        return None
    direct = getattr(set_enum, "kFBEffectorSetAux1", None)
    if direct is not None:
        return direct
    values = getattr(set_enum, "values", None)
    if isinstance(values, dict) and 1 in values:
        return values[1]
    for attr in dir(set_enum):
        if "Aux1" in attr:
            return getattr(set_enum, attr)
    return None


def _hik_effector_ids(sdk):
    eff_enum = getattr(sdk, "FBEffectorId", None)
    if eff_enum is None:
        return ()
    ids = []
    seen = set()
    for attr in dir(eff_enum):
        if not attr.startswith("kFB"):
            continue
        if "Invalid" in attr or "Last" in attr:
            continue
        val = getattr(eff_enum, attr, None)
        if val is None:
            continue
        key = repr(val)
        if key not in seen:
            seen.add(key)
            ids.append(val)
    return tuple(ids)


def resolve_hik_effector_info(sdk, scene, model):
    """Return HIK effector metadata if ``model`` is a Control Rig effector or Aux1."""
    if scene is None or not is_valid_component(model):
        return None
    characters = tuple(getattr(scene, "Characters", ()) or ())
    if not characters:
        return None
    if sdk is None:
        try:
            sdk = _sdk()
        except Exception:
            return None
    eff_ids = _hik_effector_ids(sdk)
    if not eff_ids:
        return None
    aux1_set = _hik_aux1_set_id(sdk)

    for character in characters:
        if not is_valid_component(character):
            continue
        get_eff = getattr(character, "GetEffectorModel", None)
        if not callable(get_eff):
            continue
        for eff_id in eff_ids:
            try:
                main_eff = get_eff(eff_id)
            except Exception:
                main_eff = None
            aux_eff = None
            if aux1_set is not None:
                try:
                    aux_eff = get_eff(eff_id, aux1_set)
                except Exception:
                    aux_eff = None
            if main_eff is not None and _same_component(model, main_eff):
                return {
                    "character": character,
                    "effector_id": eff_id,
                    "main_effector": main_eff,
                    "aux_effector": aux_eff,
                    "is_aux": False,
                }
            if aux_eff is not None and _same_component(model, aux_eff):
                return {
                    "character": character,
                    "effector_id": eff_id,
                    "main_effector": main_eff,
                    "aux_effector": aux_eff,
                    "is_aux": True,
                }
    return None


def get_or_create_hik_aux(sdk, character, effector_id):
    """Return ``Aux1`` effector for ``(character, effector_id)``, creating it once."""
    aux1_set = _hik_aux1_set_id(sdk)
    if aux1_set is None:
        raise RuntimeError("FBEffectorSetID Aux1 is unavailable in this SDK.")
    aux = None
    try:
        aux = character.GetEffectorModel(effector_id, aux1_set)
    except Exception:
        aux = None
    if not is_valid_component(aux):
        create_aux = getattr(character, "CreateAuxiliary", None)
        if not callable(create_aux):
            raise RuntimeError(
                "Character '%s' does not support CreateAuxiliary."
                % component_name(character)
            )
        create_aux(effector_id, False)
        try:
            aux = character.GetEffectorModel(effector_id, aux1_set)
        except Exception:
            aux = None
    if not is_valid_component(aux):
        raise RuntimeError(
            "Failed to resolve Aux1 effector for '%s'."
            % component_name(character)
        )
    return aux


def hik_aux_reach_props(aux_model):
    if aux_model is None:
        return None, None
    return (
        find_property(aux_model, "IK Reach Translation"),
        find_property(aux_model, "IK Reach Rotation"),
    )


def hik_aux_is_active(aux_model):
    rt, rr = hik_aux_reach_props(aux_model)
    return _numeric_prop(rt, 0.0) > 0.0 or _numeric_prop(rr, 0.0) > 0.0


def resolve_effective_constraint_target(context, model):
    """Resolve ``(target_child, constraints, hik_info)`` routing HIK effectors to ``Aux1``."""
    sdk = _sdk(context)
    scene = getattr(context, "scene", None)
    if scene is None:
        try:
            scene = sdk.FBSystem().Scene
        except Exception:
            scene = None
    hik_info = resolve_hik_effector_info(sdk, scene, model)
    direct = constraints_for_child(scene, model)
    if hik_info is not None and not hik_info["is_aux"] and not direct:
        aux_eff = hik_info.get("aux_effector")
        if is_valid_component(aux_eff):
            aux_constraints = constraints_for_child(scene, aux_eff)
            if aux_constraints:
                return aux_eff, aux_constraints, hik_info
    return model, direct, hik_info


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


def _weight_had_active_segment_after(weight_prop, now_time):
    if weight_prop is None or not _property_has_any_keys(weight_prop):
        return False
    try:
        node = weight_prop.GetAnimationNode()
        fcurve = getattr(node, "FCurve", None) if node is not None else None
        if fcurve is None:
            return False
        now_ticks = _time_ticks(now_time)
        for key in getattr(fcurve, "Keys", ()) or ():
            if _time_ticks(key.Time) > now_ticks and float(key.Value) > 0.0:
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


def _earliest_key_at_or_after(prop, target_time):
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
    earliest = None
    earliest_ticks = None
    try:
        for key in getattr(fcurve, "Keys", ()) or ():
            ticks = _time_ticks(key.Time)
            if ticks >= target_ticks and (
                earliest_ticks is None or ticks < earliest_ticks
            ):
                earliest = key
                earliest_ticks = ticks
    except Exception:
        return None
    return earliest


def _delete_scalar_keys_at_or_before(prop, cutoff_time):
    if prop is None:
        return 0
    is_animated = getattr(prop, "IsAnimated", None)
    if callable(is_animated) and not is_animated():
        return 0
    get_node = getattr(prop, "GetAnimationNode", None)
    if not callable(get_node):
        return 0
    try:
        node = get_node()
    except Exception:
        return 0
    if node is None:
        return 0
    fcurve = getattr(node, "FCurve", None)
    if fcurve is None:
        return 0
    cutoff_ticks = _time_ticks(cutoff_time)
    try:
        keys = tuple(getattr(fcurve, "Keys", ()) or ())
    except Exception:
        return 0
    indices = [
        idx
        for idx, key in enumerate(keys)
        if _time_ticks(key.Time) <= cutoff_ticks
    ]
    if not indices:
        return 0
    edit_begin = getattr(fcurve, "EditBegin", None)
    edit_end = getattr(fcurve, "EditEnd", None)
    if callable(edit_begin):
        try:
            edit_begin()
        except Exception:
            pass
    deleted = 0
    try:
        for idx in sorted(indices, reverse=True):
            removed = False
            for method_name in ("KeyDeleteByIndexRange", "KeyDelete"):
                method = getattr(fcurve, method_name, None)
                if callable(method):
                    try:
                        method(int(idx), int(idx))
                        removed = True
                        break
                    except TypeError:
                        pass
                    except Exception:
                        pass
            if not removed:
                remove_fn = getattr(fcurve, "KeyRemove", None)
                if callable(remove_fn):
                    try:
                        remove_fn(int(idx))
                        removed = True
                    except Exception:
                        pass
            if not removed:
                try:
                    del fcurve.Keys[int(idx)]
                    removed = True
                except Exception:
                    pass
            if removed:
                deleted += 1
    finally:
        if callable(edit_end):
            try:
                edit_end()
            except Exception:
                pass
    return deleted


def _set_before_current_stepped_transition(
    sdk, prop, now_time, next_time, before_val, after_val
):
    """Hold ``before_val`` for ``<= now_time`` and ``after_val`` from ``next_time``."""
    if prop is None:
        return False
    _delete_scalar_keys_at_or_before(prop, now_time)
    set_stepped_scalar_key(sdk, prop, now_time, before_val)
    earliest = _earliest_key_at_or_after(prop, next_time)
    next_ticks = _time_ticks(next_time)
    handled_next = False
    if earliest is not None and _time_ticks(earliest.Time) == next_ticks:
        try:
            if abs(float(earliest.Value) - float(after_val)) <= 1e-4:
                _apply_constant_normal_mode(sdk, earliest)
                handled_next = True
        except Exception:
            handled_next = False
    if not handled_next:
        set_stepped_scalar_key(sdk, prop, next_time, after_val)
    prop.Data = float(before_val)
    return True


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


def key_vector3_prop_at_current_time(sdk, prop, values=None):
    """Key a Vector3d property at current time using layer-aware ``prop.Key()``.

    Falls back to ``set_vector3_key`` for offline test fakes without ``Key()``.
    """
    if prop is None:
        return False
    desired = (
        [float(values[0]), float(values[1]), float(values[2])]
        if values is not None
        else read_vector3_prop(prop)
    )
    key_fn = getattr(prop, "Key", None)
    if callable(key_fn):
        set_anim = getattr(prop, "SetAnimated", None)
        if callable(set_anim):
            set_anim(True)
        write_vector3_prop(sdk, prop, desired)
        key_fn()
        return True
    return set_vector3_key(prop, _current_time(sdk), desired, sdk=sdk)


def key_model_tr_at_time(sdk, model, time_obj, local_t, local_r):
    t_prop = find_property(model, "Lcl Translation") or getattr(
        model, "Translation", None
    )
    r_prop = find_property(model, "Lcl Rotation") or getattr(
        model, "Rotation", None
    )
    use_layer_key = False
    try:
        take = getattr(sdk.FBSystem(), "CurrentTake", None)
        get_layer = (
            getattr(take, "GetCurrentLayer", None)
            if take is not None
            else None
        )
        if (
            callable(get_layer)
            and int(get_layer()) > 0
            and _time_ticks(time_obj) == _time_ticks(_current_time(sdk))
        ):
            use_layer_key = True
    except Exception:
        use_layer_key = False

    t_keyed = False
    r_keyed = False
    if use_layer_key and callable(getattr(t_prop, "Key", None)):
        t_keyed = key_vector3_prop_at_current_time(sdk, t_prop, local_t)
    elif hasattr(t_prop, "GetAnimationNode"):
        t_keyed = set_vector3_key(
            t_prop, time_obj, local_t, sdk=sdk, flat_tangents=True
        )
    elif hasattr(model, "Translation") and hasattr(
        model.Translation, "GetAnimationNode"
    ):
        t_keyed = set_vector3_key(
            model.Translation, time_obj, local_t, sdk=sdk, flat_tangents=True
        )
    if use_layer_key and callable(getattr(r_prop, "Key", None)):
        r_keyed = key_vector3_prop_at_current_time(sdk, r_prop, local_r)
    elif hasattr(r_prop, "GetAnimationNode"):
        r_keyed = set_vector3_key(
            r_prop, time_obj, local_r, sdk=sdk, flat_tangents=True
        )
    elif hasattr(model, "Rotation") and hasattr(
        model.Rotation, "GetAnimationNode"
    ):
        r_keyed = set_vector3_key(
            model.Rotation, time_obj, local_r, sdk=sdk, flat_tangents=True
        )
    vec_cls = getattr(sdk, "FBVector3d", None)
    t_val = (
        vec_cls(*[float(v) for v in local_t])
        if callable(vec_cls)
        else [float(v) for v in local_t]
    )
    r_val = (
        vec_cls(*[float(v) for v in local_r])
        if callable(vec_cls)
        else [float(v) for v in local_r]
    )
    if t_prop is not None and hasattr(t_prop, "Data"):
        try:
            t_prop.Data = t_val
        except Exception:
            pass
    if r_prop is not None and hasattr(r_prop, "Data"):
        try:
            r_prop.Data = r_val
        except Exception:
            pass
    try:
        model.Translation = t_val
    except Exception:
        pass
    try:
        model.Rotation = r_val
    except Exception:
        pass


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


def _key_hik_reach_1f(sdk, reach_props, now, prev, from_val, to_val, keyed):
    for prop in reach_props:
        if prop is None:
            continue
        if keyed:
            _ensure_previous_stepped_value(sdk, prop, now, prev, from_val)
            set_stepped_scalar_key(sdk, prop, now, to_val)
        prop.Data = float(to_val)


def _limb_models(sdk, scene, model, hik_info=None):
    models = []
    seen = set()

    def add_item(item):
        if not is_valid_component(item):
            return
        ident = id(item)
        if ident not in seen:
            seen.add(ident)
            models.append(item)

    add_item(model)
    info = hik_info if hik_info is not None else resolve_hik_effector_info(sdk, scene, model)
    if info is not None:
        add_item(info.get("main_effector"))
        add_item(info.get("aux_effector"))
    return tuple(models)


def _break_dependency_cycles(context, parent_model, target_child, hik_info=None):
    """Auto-release active reverse links on ``parent_model`` that would cycle with ``target_child``."""
    sdk = _sdk(context)
    scene = getattr(context, "scene", None) or sdk.FBSystem().Scene
    target_set = set(id(m) for m in _limb_models(sdk, scene, target_child, hik_info))
    broken = []
    queue = list(_limb_models(sdk, scene, parent_model))
    visited = set()

    while queue:
        cur = queue.pop(0)
        if not is_valid_component(cur) or id(cur) in visited:
            continue
        visited.add(id(cur))

        for con in constraints_for_child(scene, cur):
            act_parent = active_parent_of_constraint(con)
            if act_parent is None:
                continue
            parent_limbs = _limb_models(sdk, scene, act_parent)
            if any(id(m) in target_set for m in parent_limbs):
                unparent_at_current_frame(context, cur, constraint=con)
                broken.append(
                    (component_name(cur), component_name(act_parent))
                )
            else:
                for limb in parent_limbs:
                    if id(limb) not in visited:
                        queue.append(limb)

        try:
            hier_parent = getattr(cur, "Parent", None)
        except Exception:
            hier_parent = None
        if is_valid_component(hier_parent) and id(hier_parent) not in visited:
            queue.append(hier_parent)

    return tuple(broken)


def create_or_attach_constraint(
    context, parent_model, child_model, keyed=False, use_hik_aux=True
):
    """Create, re-attach, or switch Parent/Child constraint (with HIK Aux1 & multi-parent)."""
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

    hik_info = (
        resolve_hik_effector_info(sdk, scene, child_model)
        if use_hik_aux
        else None
    )
    hik_mode = False
    aux_existed = False
    aux_was_active = False
    target_child = child_model
    main_eff = None
    main_reach_props = ()
    if hik_info is not None:
        aux_existing = hik_info.get("aux_effector")
        aux_existed = is_valid_component(aux_existing)
        aux_was_active = aux_existed and hik_aux_is_active(aux_existing)
        main_eff = hik_info.get("main_effector")
        main_reach_props = (
            hik_aux_reach_props(main_eff)
            if is_valid_component(main_eff)
            else ()
        )
        # Capture desired world pose BEFORE creating Aux1 or calling evaluate_scene(),
        # using Aux1 when it actively drives the limb, or main_eff otherwise.
        if (hik_info["is_aux"] or aux_was_active) and aux_existed:
            desired_world_rows = _model_world_matrix_rows(sdk, aux_existing)
        elif is_valid_component(main_eff):
            desired_world_rows = _model_world_matrix_rows(sdk, main_eff)
        else:
            desired_world_rows = _model_world_matrix_rows(sdk, child_model)
        if aux_existed and _same_component(parent_model, aux_existing):
            raise ValueError("Parent and child objects must be distinct models.")
        if aux_existed:
            target_child = aux_existing
        hik_mode = True
    else:
        desired_world_rows = _model_world_matrix_rows(sdk, child_model)

    desired_t = [
        desired_world_rows[0][3],
        desired_world_rows[1][3],
        desired_world_rows[2][3],
    ]
    desired_r_mat = [row[:3] for row in desired_world_rows[:3]]

    constraint = None
    created_new = False
    added_new_source = False
    broken_cycles = ()
    is_multi_parent = False

    with undo_scope(context, "Create Parent/Child Constraint") as scope:
        try:
            if hik_mode:
                aux = (
                    hik_info["aux_effector"]
                    if aux_existed
                    else get_or_create_hik_aux(
                        sdk, hik_info["character"], hik_info["effector_id"]
                    )
                )
                if not aux_existed:
                    _scope_add_object_create(scope, aux)
                    evaluate_scene(context, sdk)
                if not aux_was_active:
                    if scope is not None:
                        scope.add_model_trs(aux)
                    _set_model_world_matrix_rows(sdk, aux, desired_world_rows)
                target_child = aux
                if _same_component(parent_model, target_child):
                    raise ValueError(
                        "Parent and child objects must be distinct models."
                    )

            broken_cycles = _break_dependency_cycles(
                context, parent_model, target_child, hik_info=hik_info
            )

            child_name = component_name(target_child, "Name")
            existing_pair = find_constraint_pair(
                scene, parent_model, target_child
            )
            existing_list = constraints_for_child(scene, target_child)
            if existing_pair is not None:
                constraint = existing_pair
                created_new = False
                added_new_source = False
            elif existing_list:
                constraint = existing_list[0]
                created_new = False
                added_new_source = True
                keyed = True
            else:
                constraint = None
                created_new = True
                added_new_source = True

            if constraint is None:
                constraint = _create_parent_child_instance(sdk)
                _scope_add_object_create(scope, constraint)
                constraint.Name = "Parent/Child (%s -> %s)" % (
                    parent_name,
                    child_name,
                )
                constrained_idx, source_idx = resolve_reference_groups(
                    constraint
                )
                if not constraint.ReferenceAdd(constrained_idx, target_child):
                    raise RuntimeError(
                        "Could not attach '%s' as Child (Constrained object)."
                        % child_name
                    )
                if not constraint.ReferenceAdd(source_idx, parent_model):
                    raise RuntimeError(
                        "Could not attach '%s' as Parent (Source)."
                        % parent_name
                    )
            else:
                _scope_add_constraint_state(scope, constraint)
                if scope is not None:
                    for existing_p in constraint_parents(constraint):
                        pw = parent_weight_property(constraint, existing_p)
                        if pw is not None:
                            scope.add_property(pw)
                        ot, orot = offset_properties(constraint, existing_p)
                        if ot is not None:
                            scope.add_property(ot)
                        if orot is not None:
                            scope.add_property(orot)
                if added_new_source:
                    _constrained_idx, source_idx = resolve_reference_groups(
                        constraint
                    )
                    if not constraint.ReferenceAdd(source_idx, parent_model):
                        raise RuntimeError(
                            "Could not add '%s' as Parent (Source)."
                            % parent_name
                        )
                    constraint.Name = "Parent/Child (Multi -> %s)" % child_name
                    new_added_w = parent_weight_property(
                        constraint, parent_model
                    )
                    if new_added_w is not None:
                        # Initialize added source weight to 0 before undo registration
                        # so Undo restores zero influence even if ReferenceAdd persists.
                        new_added_w.Data = 0.0
                        if scope is not None:
                            scope.add_property(new_added_w)

            all_parents = constraint_parents(constraint)
            is_multi_parent = len(all_parents) > 1
            if is_multi_parent:
                keyed = True

            offset_t_prop, offset_r_prop = offset_properties(
                constraint, parent_model
            )
            weight_prop = find_property(constraint, "Weight")
            reach_props = hik_aux_reach_props(target_child) if hik_mode else ()

            if scope is not None:
                if hik_mode:
                    scope.add_model_trs(target_child)
                if is_valid_component(main_eff):
                    scope.add_model_trs(main_eff)
                for prop in (offset_t_prop, offset_r_prop, weight_prop):
                    if prop is not None:
                        scope.add_property(prop)
                for p_item in all_parents:
                    pw = parent_weight_property(constraint, p_item)
                    if pw is not None:
                        scope.add_property(pw)
                    ot, orot = offset_properties(constraint, p_item)
                    if ot is not None:
                        scope.add_property(ot)
                    if orot is not None:
                        scope.add_property(orot)
                for rprop in reach_props:
                    if rprop is not None:
                        scope.add_property(rprop)
                for mrprop in main_reach_props:
                    if mrprop is not None:
                        scope.add_property(mrprop)

            now = _current_time(sdk) if keyed else None
            prev = _stepped_frame_time(sdk, now, -1) if keyed else None

            with _base_animation_layer_scope(sdk):
                if keyed:
                    offset_t, offset_r = world_matrix_to_parent_local_tr(
                        sdk,
                        parent_model,
                        desired_t,
                        world_rotation_matrix3=desired_r_mat,
                    )
                    if hasattr(constraint, "Lock"):
                        constraint.Lock = False
                    child_t_prop, child_r_prop = _model_tr_props(target_child)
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

                    if not is_multi_parent:
                        weight_has_keys = _property_has_any_keys(weight_prop)
                        was_already_active = (
                            (not created_new)
                            and (weight_has_keys or (hik_mode and aux_was_active))
                            and bool(getattr(constraint, "Active", False))
                            and (
                                weight_prop is None
                                or _numeric_prop(weight_prop, 100.0) > 0.0
                            )
                        )
                        had_prior_active = (not created_new) and (
                            _weight_had_active_segment_before(weight_prop, now)
                            or (not weight_has_keys and was_already_active)
                        )
                        has_future_active = (
                            not created_new
                        ) and _weight_had_active_segment_after(weight_prop, now)
                        if not was_already_active:
                            if scope is not None:
                                scope.add_model_trs(target_child)
                            _preserve_vector3_before_time(
                                child_t_prop,
                                prev,
                                now,
                                seed_values=_vec3(target_child.Translation),
                                sdk=sdk,
                            )
                            _preserve_vector3_before_time(
                                child_r_prop,
                                prev,
                                now,
                                seed_values=_vec3(target_child.Rotation),
                                sdk=sdk,
                            )
                            if weight_prop is not None:
                                _ensure_previous_stepped_value(
                                    sdk, weight_prop, now, prev, 0.0
                                )
                                set_stepped_scalar_key(
                                    sdk, weight_prop, now, 100.0
                                )
                                weight_prop.Data = 100.0
                        elif weight_prop is not None:
                            _ensure_previous_stepped_value(
                                sdk, weight_prop, now, prev, 100.0
                            )
                            set_stepped_scalar_key(sdk, weight_prop, now, 100.0)
                            weight_prop.Data = 100.0
                    else:
                        global_was_off = (
                            not getattr(constraint, "Active", False)
                        ) or (
                            weight_prop is not None
                            and _numeric_prop(weight_prop, 100.0) <= 0.0
                        )
                        if global_was_off:
                            if scope is not None:
                                scope.add_model_trs(target_child)
                            _preserve_vector3_before_time(
                                child_t_prop,
                                prev,
                                now,
                                seed_values=_vec3(target_child.Translation),
                                sdk=sdk,
                            )
                            _preserve_vector3_before_time(
                                child_r_prop,
                                prev,
                                now,
                                seed_values=_vec3(target_child.Rotation),
                                sdk=sdk,
                            )
                            if weight_prop is not None:
                                _ensure_previous_stepped_value(
                                    sdk, weight_prop, now, prev, 0.0
                                )
                                set_stepped_scalar_key(
                                    sdk, weight_prop, now, 100.0
                                )
                                weight_prop.Data = 100.0

                        for other_p in all_parents:
                            if _same_component(other_p, parent_model):
                                continue
                            other_w = parent_weight_property(
                                constraint, other_p
                            )
                            if other_w is None:
                                continue
                            if _numeric_prop(other_w, 0.0) > 0.0 or (
                                not _property_has_any_keys(other_w)
                                and not global_was_off
                            ):
                                _ensure_previous_stepped_value(
                                    sdk, other_w, now, prev, 100.0
                                )
                                set_stepped_scalar_key(sdk, other_w, now, 0.0)
                            else:
                                set_stepped_scalar_key(sdk, other_w, now, 0.0)
                            other_w.Data = 0.0

                        new_w = parent_weight_property(constraint, parent_model)
                        new_w_was_on = (
                            (not added_new_source)
                            and (not global_was_off)
                            and (new_w is None or _numeric_prop(new_w, 0.0) > 0.0)
                        )
                        had_prior_active = (not added_new_source) and (
                            _weight_had_active_segment_before(new_w, now)
                            or (
                                not _property_has_any_keys(new_w)
                                and (
                                    new_w_was_on
                                    or _weight_had_active_segment_before(
                                        weight_prop, now
                                    )
                                )
                            )
                        )
                        has_future_active = (not added_new_source) and (
                            _weight_had_active_segment_after(new_w, now)
                            or (
                                not _property_has_any_keys(new_w)
                                and _weight_had_active_segment_after(
                                    weight_prop, now
                                )
                            )
                        )
                        if new_w is not None:
                            if added_new_source or _numeric_prop(new_w, 0.0) <= 0.0:
                                _ensure_previous_stepped_value(
                                    sdk, new_w, now, prev, 0.0
                                )
                            set_stepped_scalar_key(sdk, new_w, now, 100.0)
                            new_w.Data = 100.0

                    next_time = _stepped_frame_time(sdk, now, 1)
                    for offset_prop, prev_val, new_val in (
                        (offset_t_prop, prev_offset_t, offset_t),
                        (offset_r_prop, prev_offset_r, offset_r),
                    ):
                        if offset_prop is None:
                            continue
                        needs_offset_key = _property_has_any_keys(
                            offset_prop
                        ) or (
                            (had_prior_active or has_future_active)
                            and _vectors_differ(prev_val, new_val)
                        )
                        if needs_offset_key:
                            if had_prior_active or _property_has_any_keys(
                                offset_prop
                            ):
                                _preserve_vector3_before_time(
                                    offset_prop,
                                    prev,
                                    now,
                                    seed_values=prev_val,
                                    sdk=sdk,
                                )
                            if (
                                has_future_active
                                and not _property_has_any_keys(offset_prop)
                                and prev_val is not None
                            ):
                                set_vector3_key(
                                    offset_prop,
                                    next_time,
                                    prev_val,
                                    sdk=sdk,
                                    flat_tangents=True,
                                )
                                _preserve_vector3_before_time(
                                    offset_prop,
                                    next_time,
                                    _stepped_frame_time(sdk, next_time, 1),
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
                            if has_future_active:
                                _preserve_vector3_before_time(
                                    offset_prop,
                                    now,
                                    next_time,
                                    seed_values=new_val,
                                    sdk=sdk,
                                )
                        else:
                            write_vector3_prop(sdk, offset_prop, new_val)

                    if not getattr(constraint, "Active", False):
                        constraint.Active = True
                else:
                    if hasattr(constraint, "Lock"):
                        constraint.Lock = False
                    if (
                        (not created_new or hik_mode)
                        and offset_t_prop is not None
                        and offset_r_prop is not None
                    ):
                        offset_t, offset_r = world_matrix_to_parent_local_tr(
                            sdk,
                            parent_model,
                            desired_t,
                            world_rotation_matrix3=desired_r_mat,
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

                if hasattr(constraint, "Lock"):
                    constraint.Lock = True

                if hik_mode:
                    _key_hik_reach_1f(
                        sdk,
                        reach_props,
                        now,
                        prev,
                        100.0 if aux_was_active else 0.0,
                        100.0,
                        keyed=keyed,
                    )
                    for mprop in main_reach_props:
                        if mprop is None:
                            continue
                        cur_val = _numeric_prop(mprop, 0.0)
                        if cur_val > 0.0 or _property_has_any_keys(mprop):
                            _key_hik_reach_1f(
                                sdk,
                                (mprop,),
                                now,
                                prev,
                                cur_val if cur_val > 0.0 else 100.0,
                                0.0,
                                keyed=keyed,
                            )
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
        "target_child": target_child,
        "hik_aux": target_child if hik_mode else None,
        "multi_parent": is_multi_parent,
        "broken_cycles": broken_cycles,
    }


def unparent_at_current_frame(context, child_model, constraint=None):
    """Key Weight -> 0 (1f stepped) at current frame while keeping world pose."""
    if not is_valid_component(child_model):
        raise RuntimeError("Selected child object is no longer valid.")

    sdk = _sdk(context)
    scene = getattr(context, "scene", None) or sdk.FBSystem().Scene
    hik_info = resolve_hik_effector_info(sdk, scene, child_model)

    if constraint is None:
        target_child, resolved_cons, hik_info = resolve_effective_constraint_target(
            context, child_model
        )
        binding = active_parent_child_binding(scene, target_child)
        if binding is not None:
            constraint = binding.constraint
        else:
            candidates = [
                item
                for item in resolved_cons
                if bool(getattr(item, "Active", False))
            ]
            if not candidates:
                raise RuntimeError(
                    "No active Parent/Child constraint found on '%s'."
                    % component_name(child_model)
                )
            constraint = candidates[0]
    else:
        target_child = child_model
        if (
            hik_info is not None
            and not hik_info["is_aux"]
            and is_valid_component(hik_info.get("aux_effector"))
        ):
            aux_eff = hik_info["aux_effector"]
            if constraint in constraints_for_child(scene, aux_eff):
                target_child = aux_eff

    # Sample target child's world matrix BEFORE dropping Weight / HIK Reach to 0.
    world_rows = _model_world_matrix_rows(sdk, target_child)
    world_t = [world_rows[0][3], world_rows[1][3], world_rows[2][3]]
    world_r_mat = [row[:3] for row in world_rows[:3]]
    try:
        hier_parent = target_child.Parent
    except Exception:
        hier_parent = None
    local_t, local_r = world_matrix_to_parent_local_tr(
        sdk, hier_parent, world_t, world_rotation_matrix3=world_r_mat
    )

    is_hik_aux_target = (
        hik_info is not None
        and is_valid_component(hik_info.get("aux_effector"))
        and _same_component(target_child, hik_info["aux_effector"])
    )
    main_eff = hik_info.get("main_effector") if is_hik_aux_target else None
    reach_props = hik_aux_reach_props(target_child) if is_hik_aux_target else ()
    main_reach_props = (
        hik_aux_reach_props(main_eff)
        if is_hik_aux_target and is_valid_component(main_eff)
        else ()
    )

    weight_prop = find_property(constraint, "Weight")
    now = _current_time(sdk)
    prev = _stepped_frame_time(sdk, now, -1)

    with undo_scope(context, "Unparent at Current Frame") as scope:
        if scope is not None:
            _scope_add_constraint_state(scope, constraint)
            scope.add_model_trs(target_child)
            if weight_prop is not None:
                scope.add_property(weight_prop)
            for rprop in reach_props:
                if rprop is not None:
                    scope.add_property(rprop)
            for mrprop in main_reach_props:
                if mrprop is not None:
                    scope.add_property(mrprop)
            if is_valid_component(main_eff):
                scope.add_model_trs(main_eff)

        with _base_animation_layer_scope(sdk):
            if weight_prop is not None:
                _ensure_previous_stepped_value(
                    sdk, weight_prop, now, prev, 100.0
                )
                set_stepped_scalar_key(sdk, weight_prop, now, 0.0)
                weight_prop.Data = 0.0
            else:
                constraint.Active = False

            if hasattr(constraint, "Lock"):
                constraint.Lock = True

            if is_hik_aux_target:
                _key_hik_reach_1f(
                    sdk, reach_props, now, prev, 100.0, 0.0, keyed=True
                )
                if is_valid_component(main_eff):
                    main_t_prop, main_r_prop = _model_tr_props(main_eff)
                    _preserve_vector3_before_time(
                        main_t_prop,
                        prev,
                        now,
                        seed_values=_vec3(main_eff.Translation),
                        sdk=sdk,
                    )
                    _preserve_vector3_before_time(
                        main_r_prop,
                        prev,
                        now,
                        seed_values=_vec3(main_eff.Rotation),
                        sdk=sdk,
                    )
                    _key_hik_reach_1f(
                        sdk, main_reach_props, now, prev, 0.0, 100.0, keyed=True
                    )

        if is_hik_aux_target:
            if is_valid_component(main_eff):
                try:
                    main_parent = main_eff.Parent
                except Exception:
                    main_parent = None
                main_lt, main_lr = world_matrix_to_parent_local_tr(
                    sdk, main_parent, world_t, world_rotation_matrix3=world_r_mat
                )
                key_model_tr_at_time(sdk, main_eff, now, main_lt, main_lr)
        else:
            key_model_tr_at_time(sdk, target_child, now, local_t, local_r)

    evaluate_scene(context, sdk)
    _notify_timeline_keys_overlay()
    return {
        "unparented": True,
        "constraint": constraint,
        "child": target_child,
        "local_t": local_t,
        "local_r": local_r,
        "hik_released": bool(is_hik_aux_target),
    }


def unparent_before_current_frame(context, child_model, constraint=None):
    """Hold unparented (Weight 0) for ``<= now`` and parented (Weight 100) from ``now + 1f``."""
    if not is_valid_component(child_model):
        raise RuntimeError("Selected child object is no longer valid.")

    sdk = _sdk(context)
    scene = getattr(context, "scene", None) or sdk.FBSystem().Scene
    hik_info = resolve_hik_effector_info(sdk, scene, child_model)

    if constraint is None:
        target_child, resolved_cons, hik_info = resolve_effective_constraint_target(
            context, child_model
        )
        binding = active_parent_child_binding(scene, target_child)
        if binding is not None:
            constraint = binding.constraint
        else:
            candidates = [
                item
                for item in resolved_cons
                if bool(getattr(item, "Active", False))
            ]
            if candidates:
                constraint = candidates[0]
            elif resolved_cons:
                constraint = resolved_cons[0]
            else:
                raise RuntimeError(
                    "No Parent/Child constraint found on '%s'."
                    % component_name(child_model)
                )
    else:
        target_child = child_model
        if (
            hik_info is not None
            and not hik_info["is_aux"]
            and is_valid_component(hik_info.get("aux_effector"))
        ):
            aux_eff = hik_info["aux_effector"]
            if constraint in constraints_for_child(scene, aux_eff):
                target_child = aux_eff

    is_hik_aux_target = (
        hik_info is not None
        and is_valid_component(hik_info.get("aux_effector"))
        and _same_component(target_child, hik_info["aux_effector"])
    )
    main_eff = hik_info.get("main_effector") if is_hik_aux_target else None
    reach_props = hik_aux_reach_props(target_child) if is_hik_aux_target else ()
    main_reach_props = (
        hik_aux_reach_props(main_eff)
        if is_hik_aux_target and is_valid_component(main_eff)
        else ()
    )

    # Sample world pose at `now` BEFORE modifying Weight / HIK Reach.
    pose_source = target_child
    if is_hik_aux_target and not hik_aux_is_active(target_child) and is_valid_component(main_eff):
        pose_source = main_eff
    world_rows = _model_world_matrix_rows(sdk, pose_source)
    world_t = [world_rows[0][3], world_rows[1][3], world_rows[2][3]]
    world_r_mat = [row[:3] for row in world_rows[:3]]
    try:
        hier_parent = target_child.Parent
    except Exception:
        hier_parent = None
    local_t, local_r = world_matrix_to_parent_local_tr(
        sdk, hier_parent, world_t, world_rotation_matrix3=world_r_mat
    )
    main_lt = local_t
    main_lr = local_r
    if is_hik_aux_target and is_valid_component(main_eff):
        try:
            main_parent = main_eff.Parent
        except Exception:
            main_parent = None
        main_lt, main_lr = world_matrix_to_parent_local_tr(
            sdk, main_parent, world_t, world_rotation_matrix3=world_r_mat
        )

    weight_prop = find_property(constraint, "Weight")
    now = _current_time(sdk)
    next_time = _stepped_frame_time(sdk, now, 1)

    with undo_scope(context, "Unparent Before Current Frame") as scope:
        if scope is not None:
            _scope_add_constraint_state(scope, constraint)
            scope.add_model_trs(target_child)
            if weight_prop is not None:
                scope.add_property(weight_prop)
            for rprop in reach_props:
                if rprop is not None:
                    scope.add_property(rprop)
            for mrprop in main_reach_props:
                if mrprop is not None:
                    scope.add_property(mrprop)
            if is_valid_component(main_eff):
                scope.add_model_trs(main_eff)

        with _base_animation_layer_scope(sdk):
            if weight_prop is not None:
                _set_before_current_stepped_transition(
                    sdk, weight_prop, now, next_time, 0.0, 100.0
                )
                if not getattr(constraint, "Active", False):
                    constraint.Active = True
            else:
                constraint.Active = False

            if hasattr(constraint, "Lock"):
                constraint.Lock = True

            if is_hik_aux_target:
                for rprop in reach_props:
                    _set_before_current_stepped_transition(
                        sdk, rprop, now, next_time, 0.0, 100.0
                    )
                if is_valid_component(main_eff):
                    for mrprop in main_reach_props:
                        _set_before_current_stepped_transition(
                            sdk, mrprop, now, next_time, 100.0, 0.0
                        )

        if is_hik_aux_target:
            if is_valid_component(main_eff):
                key_model_tr_at_time(sdk, main_eff, now, main_lt, main_lr)
        else:
            key_model_tr_at_time(sdk, target_child, now, local_t, local_r)

    evaluate_scene(context, sdk)
    _notify_timeline_keys_overlay()
    return {
        "unparented_before": True,
        "constraint": constraint,
        "child": target_child,
        "local_t": local_t,
        "local_r": local_r,
        "hik_released": bool(is_hik_aux_target),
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

    offset_t = read_vector3_prop(binding.offset_t_prop)
    offset_r = read_vector3_prop(binding.offset_r_prop)

    with undo_scope(context, "Key Parent/Child Offset") as scope:
        if scope is not None:
            scope.add_property(binding.offset_t_prop)
            scope.add_property(binding.offset_r_prop)
        key_vector3_prop_at_current_time(sdk, binding.offset_t_prop, offset_t)
        key_vector3_prop_at_current_time(sdk, binding.offset_r_prop, offset_r)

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
            _scope_add_constraint_state(scope, constraint)
            _scope_add_object_destroy(scope, constraint)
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
