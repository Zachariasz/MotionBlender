"""Standalone Walk-In-Place / Root Motion Toggle for Native Character Controls.

Single-file, zero-dependency script for Autodesk MotionBuilder 2024-2027.
Drop this file into your `PythonStartup` folder (or drag-and-drop it into the
MotionBuilder viewport) on any machine to add a lossless Walk-In-Place / Root
Motion toggle button on the right side of the "Definition" / "Controls" tab row
inside the native Character Controls window.
"""

from pyfbsdk import *
import builtins
import json
import os
import time
import traceback

try:
    from PySide6 import QtCore, QtGui, QtWidgets
    from shiboken6 import isValid
except Exception:
    from PySide2 import QtCore, QtGui, QtWidgets
    from shiboken2 import isValid


TOOL_TITLE = "Walk In Place / Root Motion"
WALK_IN_PLACE_PROPERTY_NAME = "MTM Walk In Place State"
WALK_IN_PLACE_STATE_VERSION = 1

CHARACTER_CONTROLS_WIP_CONTAINER_NAME = "mobu_tools_manager_character_controls_wip_container"
CHARACTER_CONTROLS_WIP_BUTTON_NAME = "mobu_tools_manager_character_controls_walk_in_place"
CHARACTER_CONTROLS_WIP_BUTTON_SIZE = 22
CHARACTER_CONTROLS_WIP_BUTTON_GAP = 6
CHARACTER_CONTROLS_WIP_RIGHT_MARGIN = 4
CHARACTER_CONTROLS_WIP_RETRY_MS = 500
CHARACTER_CONTROLS_WIP_MAX_RETRIES = 60
CHARACTER_CONTROLS_WIP_REFRESH_DEBOUNCE_MS = 45
CHARACTER_CONTROLS_WIP_UNATTACHED_SCAN_COOLDOWN_S = 0.25
CHARACTER_CONTROLS_WIP_BUILTIN_ATTR = "_mtm_character_controls_wip_controller"

TOOLBAR_BUTTON_STYLE = (
    "QToolButton { background: #333333; border: 1px solid #555555; padding: 0px; }"
    "QToolButton:hover { background: #494949; border-color: #8a8a8a; }"
    "QToolButton:pressed { background: #202020; }"
    "QToolButton:checked { background: #3e6683; border-color: #86c9f5; }"
    "QToolButton:disabled { background: #252525; border-color: #3b3b3b; }"
    "QToolButton::menu-indicator { image: none; }"
)

WALK_IN_PLACE_SVG = """<svg width="20" height="20" viewBox="0 0 20 20" fill="none" xmlns="http://www.w3.org/2000/svg">
<path d="M10.0 2.6C11.3807 2.6 12.5 3.71929 12.5 5.1C12.5 6.48071 11.3807 7.6 10.0 7.6C8.61929 7.6 7.5 6.48071 7.5 5.1C7.5 3.71929 8.61929 2.6 10.0 2.6Z" fill="url(#wip_head)" stroke="#2C2C2C" stroke-width="0.65"/>
<path d="M10.0 7.5V11.8" stroke="#E4E401" stroke-width="1.05" stroke-linecap="round"/>
<path d="M6.4 9.6L10.0 8.2L13.6 9.6" stroke="#E4E401" stroke-width="0.95" stroke-linecap="round" stroke-linejoin="round"/>
<path d="M10.0 11.8L7.2 15.6" stroke="#E4E401" stroke-width="1.05" stroke-linecap="round"/>
<path d="M10.0 11.8L12.8 15.6" stroke="#E4E401" stroke-width="1.05" stroke-linecap="round"/>
<circle cx="7.2" cy="15.6" r="1.45" fill="url(#wip_foot_l)" stroke="#2C2C2C" stroke-width="0.6"/>
<circle cx="12.8" cy="15.6" r="1.45" fill="url(#wip_foot_r)" stroke="#2C2C2C" stroke-width="0.6"/>
<path d="M2.5 18.2H17.5" stroke="#46E8F8" stroke-width="1.35" stroke-linecap="round"/>
<path d="M4.6 16.6L2.3 18.2L4.6 19.6" stroke="#46E8F8" stroke-width="1.15" stroke-linecap="round" stroke-linejoin="round"/>
<path d="M15.4 16.6L17.7 18.2L15.4 19.6" stroke="#46E8F8" stroke-width="1.15" stroke-linecap="round" stroke-linejoin="round"/>
<defs>
<radialGradient id="wip_head" cx="0" cy="0" r="1" gradientUnits="userSpaceOnUse" gradientTransform="translate(9.2 4.2) rotate(54) scale(4.2)">
<stop stop-color="white"/>
<stop offset="0.5" stop-color="#E9373F"/>
<stop offset="1" stop-color="#A6252B"/>
</radialGradient>
<radialGradient id="wip_foot_l" cx="0" cy="0" r="1" gradientUnits="userSpaceOnUse" gradientTransform="translate(6.8 15.1) rotate(54) scale(2.4)">
<stop stop-color="white"/>
<stop offset="0.5" stop-color="#E9373F"/>
<stop offset="1" stop-color="#A6252B"/>
</radialGradient>
<radialGradient id="wip_foot_r" cx="0" cy="0" r="1" gradientUnits="userSpaceOnUse" gradientTransform="translate(12.4 15.1) rotate(54) scale(2.4)">
<stop stop-color="white"/>
<stop offset="0.5" stop-color="#E9373F"/>
<stop offset="1" stop-color="#A6252B"/>
</radialGradient>
</defs>
</svg>
"""

_WALK_IN_PLACE_MEMORY_STATE = {}
_WALK_IN_PLACE_ACTIVE_CACHE = {}
_CHARACTER_CONTROLS_WIP_CONTROLLER = None
_UNSET = object()


def create_walk_in_place_icon():
    svg_bytes = WALK_IN_PLACE_SVG.encode("utf-8")
    pixmap = QtGui.QPixmap()
    try:
        if pixmap.loadFromData(svg_bytes, "SVG") and not pixmap.isNull():
            return QtGui.QIcon(pixmap)
    except Exception:
        pass
    try:
        try:
            from PySide6 import QtSvg
        except Exception:
            from PySide2 import QtSvg
        renderer = QtSvg.QSvgRenderer(QtCore.QByteArray(svg_bytes))
        if renderer.isValid():
            canvas = QtGui.QPixmap(20, 20)
            canvas.fill(QtCore.Qt.transparent)
            painter = QtGui.QPainter(canvas)
            renderer.render(painter)
            painter.end()
            return QtGui.QIcon(canvas)
    except Exception:
        pass
    return QtGui.QIcon()


def component_name(component):
    if component is None:
        return ""
    for attr_name in ("LongName", "Name", "LabelName"):
        try:
            value = getattr(component, attr_name)
        except Exception:
            value = ""
        if value:
            return str(value)
    try:
        return str(component)
    except Exception:
        return ""


def same_component(first, second):
    if first is second:
        return True
    if first is None or second is None:
        return False
    try:
        if first == second:
            return True
    except Exception:
        pass
    return component_name(first) == component_name(second) and type(first).__name__ == type(second).__name__


def unique_models(models):
    result = []
    seen = set()
    for model in models:
        if model is None:
            continue
        identity = component_name(model)
        if identity in seen:
            continue
        seen.add(identity)
        result.append(model)
    return result


def evaluate_scene():
    try:
        FBSystem().Scene.Evaluate()
    except Exception:
        pass


def get_current_character():
    app = FBApplication()
    try:
        if app.CurrentCharacter is not None:
            return app.CurrentCharacter
    except Exception:
        pass
    try:
        characters = [character for character in FBSystem().Scene.Characters]
    except Exception:
        characters = []
    if len(characters) == 1:
        return characters[0]
    return None


def get_current_control_set(character):
    if character is None:
        return None
    try:
        control_set = character.GetCurrentControlSet()
    except Exception:
        control_set = None
    if control_set is not None:
        return control_set
    try:
        source_count = int(character.GetSrcCount())
    except Exception:
        source_count = 0
    for index in range(source_count):
        try:
            component = character.GetSrc(index)
        except Exception:
            continue
        try:
            if component is not None and component.ClassName() == "FBControlSet":
                return component
        except Exception:
            if type(component).__name__ == "FBControlSet":
                return component
    return None


def character_source_state(character):
    if character is None:
        return "none", None
    try:
        if not bool(character.ActiveInput):
            return "none", None
    except Exception:
        return "none", None
    try:
        if character.InputCharacter is not None:
            return "character", character.InputCharacter
    except Exception:
        pass
    try:
        if character.InputActor is not None:
            return "actor", character.InputActor
    except Exception:
        pass
    try:
        if character.InputType == FBCharacterInputType.kFBCharacterInputStance:
            return "stance", None
    except Exception:
        pass
    control_set = get_current_control_set(character)
    if control_set is not None:
        return "control_rig", control_set
    return "none", None


def effector_id_from_int(value):
    try:
        return FBEffectorId(value)
    except Exception:
        return value


def auxiliary_effector_set_ids():
    result = []
    try:
        values = list(FBEffectorSetID.values.values())
    except Exception:
        values = []
    for value in values:
        try:
            numeric = int(value)
        except Exception:
            continue
        if numeric <= 0:
            continue
        try:
            if numeric >= int(FBEffectorSetID.FBLastEffectorSetIndex):
                continue
        except Exception:
            if numeric >= 15:
                continue
        result.append((numeric, value))
    return result


def all_character_effector_models(character):
    if character is None:
        return []
    models = []
    fb_eff_enum = globals().get("FBEffectorId")
    try:
        last_eff_id = int(getattr(fb_eff_enum, "kFBLastEffectorId", 44))
    except Exception:
        last_eff_id = 44
    numeric_ids = list(range(max(44, last_eff_id)))
    try:
        for val in fb_eff_enum.values.values():
            num = int(val)
            if num >= 0 and num not in numeric_ids:
                numeric_ids.append(num)
    except Exception:
        pass
    fb_set_enum = globals().get("FBEffectorSetID")
    default_set_id = getattr(fb_set_enum, "FBEffectorSetDefault", None)
    aux_sets = auxiliary_effector_set_ids()
    control_set = get_current_control_set(character)
    for numeric_id in numeric_ids:
        eff_id = effector_id_from_int(numeric_id)
        try:
            model = character.GetEffectorModel(eff_id)
        except Exception:
            model = None
        if model is not None:
            models.append(model)
        if default_set_id is not None:
            try:
                model = character.GetEffectorModel(eff_id, default_set_id)
            except Exception:
                model = None
            if model is not None:
                models.append(model)
        for _numeric_set_id, set_id in aux_sets:
            try:
                aux_model = character.GetEffectorModel(eff_id, set_id)
            except Exception:
                aux_model = None
            if aux_model is not None:
                models.append(aux_model)
        if control_set is not None:
            try:
                pivot_count = int(control_set.GetIKEffectorPivotCount(eff_id))
            except Exception:
                pivot_count = 0
            for pivot_index in range(max(1, pivot_count)):
                try:
                    pivot_model = control_set.GetIKEffectorModel(eff_id, pivot_index)
                except Exception:
                    pivot_model = None
                if pivot_model is not None:
                    models.append(pivot_model)
    return unique_models(models)


def find_property(owner, property_name):
    if owner is None:
        return None
    try:
        prop = owner.PropertyList.Find(property_name)
        if prop is not None:
            return prop
    except Exception:
        pass
    try:
        for prop in owner.PropertyList:
            try:
                if str(prop.GetName()) == property_name:
                    return prop
            except Exception:
                pass
    except Exception:
        pass
    return None


def delete_all_fcurve_keys(fcurve):
    if fcurve is None:
        return 0
    try:
        original_count = len(fcurve.Keys)
    except Exception:
        return 0
    if original_count <= 0:
        return 0
    try:
        fcurve.EditClear()
    except Exception:
        pass
    try:
        if len(fcurve.Keys) == 0:
            return original_count
    except Exception:
        pass
    try:
        fcurve.KeyDelete(0, original_count - 1)
    except Exception:
        pass
    try:
        remaining_count = len(fcurve.Keys)
    except Exception:
        remaining_count = original_count
    if remaining_count:
        for index in reversed(range(remaining_count)):
            try:
                fcurve.KeyDelete(index, index)
            except Exception:
                pass
    try:
        return max(0, original_count - len(fcurve.Keys))
    except Exception:
        return 0


def current_take_or_default(take=None):
    if take is not None:
        return take
    try:
        return FBSystem().CurrentTake
    except Exception:
        return None


def walk_in_place_state_property(take, create=False):
    if take is None:
        return None
    prop = find_property(take, WALK_IN_PLACE_PROPERTY_NAME)
    if prop is not None or not create:
        return prop
    try:
        prop = take.PropertyCreate(
            WALK_IN_PLACE_PROPERTY_NAME,
            FBPropertyType.kFBPT_charptr,
            "String",
            False,
            True,
            None,
        )
    except Exception:
        prop = None
    return prop


def read_walk_in_place_take_state(take):
    if take is None:
        return {"version": WALK_IN_PLACE_STATE_VERSION, "characters": {}}
    prop = walk_in_place_state_property(take, create=False)
    raw_text = ""
    if prop is not None:
        try:
            raw_text = str(prop.Data or "")
        except Exception:
            raw_text = ""
    if not raw_text:
        take_key = component_name(take) or str(id(take))
        cached = _WALK_IN_PLACE_MEMORY_STATE.get(take_key)
        if isinstance(cached, dict):
            return cached
        return {"version": WALK_IN_PLACE_STATE_VERSION, "characters": {}}
    try:
        parsed = json.loads(raw_text)
    except Exception:
        parsed = None
    if not isinstance(parsed, dict) or not isinstance(parsed.get("characters"), dict):
        return {"version": WALK_IN_PLACE_STATE_VERSION, "characters": {}}
    return parsed


def write_walk_in_place_take_state(take, state):
    if take is None or not isinstance(state, dict):
        return False
    take_key = component_name(take) or str(id(take))
    _WALK_IN_PLACE_MEMORY_STATE[take_key] = state
    active_cache = globals().setdefault("_WALK_IN_PLACE_ACTIVE_CACHE", {})
    characters = state.get("characters")
    active_keys = (
        frozenset(
            key for key, cs in characters.items()
            if isinstance(cs, dict) and cs.get("active")
        )
        if isinstance(characters, dict)
        else frozenset()
    )
    prop = walk_in_place_state_property(take, create=True)
    if prop is None:
        active_cache[(id(take), take_key)] = ("", active_keys)
        return True
    try:
        serialized = json.dumps(state, separators=(",", ":"), sort_keys=True)
        prop.Data = serialized
        active_cache[(id(take), take_key)] = (serialized, active_keys)
        return True
    except Exception:
        return True


def is_walk_in_place_active(character=None, take=None):
    character = get_current_character() if character is None else character
    take = current_take_or_default(take)
    if character is None or take is None:
        return False
    char_key = component_name(character)
    if not char_key:
        return False
    take_key = component_name(take) or str(id(take))
    cache_key = (id(take), take_key)
    active_cache = globals().setdefault("_WALK_IN_PLACE_ACTIVE_CACHE", {})
    prop = walk_in_place_state_property(take, create=False)
    raw_text = ""
    if prop is not None:
        try:
            raw_text = str(prop.Data or "")
        except Exception:
            raw_text = ""
    if raw_text:
        cached_entry = active_cache.get(cache_key)
        if cached_entry is not None and cached_entry[0] == raw_text:
            return char_key in cached_entry[1]
        try:
            parsed = json.loads(raw_text)
        except Exception:
            parsed = None
        characters = parsed.get("characters") if isinstance(parsed, dict) else None
        active_keys = (
            frozenset(
                key for key, cs in characters.items()
                if isinstance(cs, dict) and cs.get("active")
            )
            if isinstance(characters, dict)
            else frozenset()
        )
        active_cache[cache_key] = (raw_text, active_keys)
        return char_key in active_keys
    state = read_walk_in_place_take_state(take)
    char_state = state.get("characters", {}).get(char_key)
    return bool(isinstance(char_state, dict) and char_state.get("active"))


def translation_sub_nodes(model):
    prop = find_property(model, "Lcl Translation")
    if prop is None:
        return None
    try:
        anim_node = prop.GetAnimationNode()
    except Exception:
        anim_node = None
    if anim_node is None:
        return None
    try:
        nodes = list(anim_node.Nodes)
    except Exception:
        nodes = []
    if len(nodes) < 3:
        return None
    return nodes[0], nodes[1], nodes[2]


def serialize_fcurve_keys(fcurve):
    if fcurve is None:
        return []
    try:
        keys = list(fcurve.Keys)
    except Exception:
        return []
    serialized = []
    for key in keys:
        try:
            entry = {
                "t": int(key.Time.Get()),
                "v": float(key.Value),
            }
        except Exception:
            continue
        for short_name, attr_name, cast_type in (
            ("interp", "Interpolation", int),
            ("tm", "TangentMode", int),
            ("tcm", "TangentClampMode", int),
            ("tconst", "TangentConstantMode", int),
            ("ld", "LeftDerivative", float),
            ("rd", "RightDerivative", float),
            ("lbt", "LeftBezierTangent", float),
            ("rbt", "RightBezierTangent", float),
            ("ltw", "LeftTangentWeight", float),
            ("rtw", "RightTangentWeight", float),
        ):
            try:
                entry[short_name] = cast_type(getattr(key, attr_name))
            except Exception:
                pass
        serialized.append(entry)
    return serialized


def apply_serialized_key_attributes(key, entry):
    for short_name, attr_name in (
        ("interp", "Interpolation"),
        ("tm", "TangentMode"),
        ("tcm", "TangentClampMode"),
        ("tconst", "TangentConstantMode"),
        ("ld", "LeftDerivative"),
        ("rd", "RightDerivative"),
        ("lbt", "LeftBezierTangent"),
        ("rbt", "RightBezierTangent"),
        ("ltw", "LeftTangentWeight"),
        ("rtw", "RightTangentWeight"),
    ):
        if short_name not in entry:
            continue
        try:
            setattr(key, attr_name, entry[short_name])
        except Exception:
            pass


def restore_serialized_fcurve_keys(fcurve, serialized_keys):
    if fcurve is None or serialized_keys is None:
        return False
    try:
        fcurve.EditBegin()
    except Exception:
        pass
    try:
        try:
            current_keys = list(fcurve.Keys)
            current_times = [int(k.Time.Get()) for k in current_keys]
        except Exception:
            current_keys = []
            current_times = []
        target_times = [int(entry["t"]) for entry in serialized_keys]
        if len(current_keys) != len(serialized_keys) or current_times != target_times:
            delete_all_fcurve_keys(fcurve)
            for entry in serialized_keys:
                try:
                    fcurve.KeyAdd(FBTime(int(entry["t"])), float(entry["v"]))
                except Exception:
                    pass
            try:
                current_keys = list(fcurve.Keys)
            except Exception:
                current_keys = []
        for index, entry in enumerate(serialized_keys):
            if index >= len(current_keys):
                break
            key = current_keys[index]
            try:
                key.Value = float(entry["v"])
            except Exception:
                try:
                    fcurve.KeySetValue(index, float(entry["v"]))
                except Exception:
                    pass
        for index, entry in enumerate(serialized_keys):
            if index >= len(current_keys):
                break
            apply_serialized_key_attributes(current_keys[index], entry)
    finally:
        try:
            fcurve.EditEnd()
        except Exception:
            pass
    return True


def fcurve_matches_wip_snapshot(fcurve, wip_pairs):
    if fcurve is None or not isinstance(wip_pairs, list):
        return False
    try:
        keys = list(fcurve.Keys)
    except Exception:
        return False
    if len(keys) != len(wip_pairs):
        return False
    for key, pair in zip(keys, wip_pairs):
        if not isinstance(pair, (list, tuple)) or len(pair) < 2:
            return False
        try:
            if int(key.Time.Get()) != int(pair[0]):
                return False
            if abs(float(key.Value) - float(pair[1])) > 0.001:
                return False
        except Exception:
            return False
    return True


def evaluate_fcurve_at_ticks(fcurve, ticks, fallback=0.0):
    if fcurve is None:
        return float(fallback)
    try:
        if len(fcurve.Keys) == 0:
            return float(fallback)
    except Exception:
        return float(fallback)
    try:
        return float(fcurve.Evaluate(FBTime(int(ticks))))
    except Exception:
        pass
    try:
        keys = list(fcurve.Keys)
        if not keys:
            return float(fallback)
        target = int(ticks)
        if target <= int(keys[0].Time.Get()):
            return float(keys[0].Value)
        if target >= int(keys[-1].Time.Get()):
            return float(keys[-1].Value)
        for index in range(len(keys) - 1):
            t0 = int(keys[index].Time.Get())
            t1 = int(keys[index + 1].Time.Get())
            if t0 <= target <= t1:
                v0 = float(keys[index].Value)
                v1 = float(keys[index + 1].Value)
                if t1 == t0:
                    return v0
                ratio = float(target - t0) / float(t1 - t0)
                return v0 + (v1 - v0) * ratio
    except Exception:
        pass
    return float(fallback)


def parent_world_rotation_matrix(model):
    identity = ((1.0, 0.0, 0.0), (0.0, 1.0, 0.0), (0.0, 0.0, 1.0))
    if model is None:
        return identity
    try:
        parent = model.Parent
    except Exception:
        parent = None
    if parent is None:
        return identity
    try:
        matrix = FBMatrix()
        parent.GetMatrix(matrix, FBModelTransformationType.kModelRotation, True)
        return (
            (float(matrix[0]), float(matrix[4]), float(matrix[8])),
            (float(matrix[1]), float(matrix[5]), float(matrix[9])),
            (float(matrix[2]), float(matrix[6]), float(matrix[10])),
        )
    except Exception:
        return identity


def rotate_vector_by_matrix(matrix, vector):
    return (
        matrix[0][0] * vector[0] + matrix[0][1] * vector[1] + matrix[0][2] * vector[2],
        matrix[1][0] * vector[0] + matrix[1][1] * vector[1] + matrix[1][2] * vector[2],
        matrix[2][0] * vector[0] + matrix[2][1] * vector[1] + matrix[2][2] * vector[2],
    )


def rotate_vector_by_transpose(matrix, vector):
    return (
        matrix[0][0] * vector[0] + matrix[1][0] * vector[1] + matrix[2][0] * vector[2],
        matrix[0][1] * vector[0] + matrix[1][1] * vector[1] + matrix[2][1] * vector[2],
        matrix[0][2] * vector[0] + matrix[1][2] * vector[1] + matrix[2][2] * vector[2],
    )


def walk_in_place_character_models(character):
    if character is None:
        return [], [], [], {}
    skeleton_roots = []
    for enum_name in ("kFBReferenceNodeId", "kFBHipsTranslationNodeId", "kFBHipsNodeId"):
        try:
            node_id = getattr(FBBodyNodeId, enum_name)
            model = character.GetModel(node_id)
        except Exception:
            model = None
        if model is not None:
            skeleton_roots.append(model)
    skeleton_roots = unique_models(skeleton_roots)

    control_roots = []
    control_set = get_current_control_set(character)
    if control_set is not None:
        try:
            ref_model = control_set.GetReferenceModel()
            if ref_model is not None:
                control_roots.append(ref_model)
        except Exception:
            pass
    for enum_name in ("kFBHipsEffectorId", "kFBReferenceEffectorId"):
        try:
            eff_id = getattr(FBEffectorId, enum_name)
            eff_model = character.GetEffectorModel(eff_id)
        except Exception:
            eff_model = None
        if eff_model is not None:
            control_roots.append(eff_model)
    for enum_name in ("kFBHipsNodeId", "kFBReferenceNodeId"):
        try:
            node_id = getattr(FBBodyNodeId, enum_name)
            fk_model = character.GetCtrlRigModel(node_id)
        except Exception:
            fk_model = None
        if fk_model is not None:
            control_roots.append(fk_model)
    control_roots = unique_models(control_roots)

    control_effectors = [
        eff_model
        for eff_model in all_character_effector_models(character)
        if not any(same_component(eff_model, root) for root in control_roots)
    ]

    by_name = {}
    for model in skeleton_roots + control_roots + control_effectors:
        name = component_name(model)
        if name and name not in by_name:
            by_name[name] = model
    return skeleton_roots, control_roots, control_effectors, by_name


def model_has_translation_keys(model):
    prop = find_property(model, "Lcl Translation")
    if prop is None:
        return False
    is_animated = getattr(prop, "IsAnimated", None)
    if callable(is_animated):
        try:
            if not bool(is_animated()):
                return False
        except Exception:
            return False
    sub_nodes = translation_sub_nodes(model)
    if sub_nodes is None:
        return False
    for node in sub_nodes:
        key_count_attr = getattr(node, "KeyCount", None)
        if key_count_attr is not None:
            try:
                count = int(key_count_attr() if callable(key_count_attr) else key_count_attr)
                if count > 0:
                    return True
                continue
            except Exception:
                pass
        try:
            if node.FCurve is not None and len(node.FCurve.Keys) > 0:
                return True
        except Exception:
            pass
    return False


def sub_node_fcurve_if_keyed(node):
    if node is None:
        return None
    key_count_attr = getattr(node, "KeyCount", None)
    if key_count_attr is not None:
        try:
            count = int(key_count_attr() if callable(key_count_attr) else key_count_attr)
            if count <= 0:
                return None
        except Exception:
            pass
    try:
        fcurve = getattr(node, "FCurve", None)
        if fcurve is not None and len(fcurve.Keys) > 0:
            return fcurve
    except Exception:
        pass
    return None


def _read_translation_prop_vector(prop):
    try:
        data = prop.Data
        return (float(data[0]), float(data[1]), float(data[2]))
    except Exception:
        return None


def is_override_animation_layer(take, layer_index):
    if take is None or int(layer_index) <= 0:
        return False
    get_layer = getattr(take, "GetLayer", None)
    if not callable(get_layer):
        return False
    try:
        layer = get_layer(int(layer_index))
    except Exception:
        return False
    if layer is None:
        return False
    mode = getattr(layer, "LayerMode", None)
    layer_mode_enum = globals().get("FBLayerMode")
    if layer_mode_enum is None or mode is None:
        return False
    override_modes = tuple(
        getattr(layer_mode_enum, attr)
        for attr in ("kFBLayerModeOverride", "kFBLayerModeOverridePassthrough")
        if hasattr(layer_mode_enum, attr)
    )
    return mode in override_modes


def _override_probe_sample_ticks(take, anchor_ticks):
    ticks_list = [int(anchor_ticks)]
    try:
        span = take.LocalTimeSpan
        start_t = int(span.GetStart().Get())
        end_t = int(span.GetStop().Get())
        if end_t > start_t:
            for step in range(5):
                tick = start_t + ((end_t - start_t) * step) // 4
                if tick not in ticks_list:
                    ticks_list.append(int(tick))
        elif start_t not in ticks_list:
            ticks_list.append(int(start_t))
    except Exception:
        pass
    return ticks_list


def _evaluate_player_at_ticks(player, ticks, one_frame_ticks):
    system = FBSystem()
    try:
        cur_t = int(system.LocalTime.Get())
    except Exception:
        cur_t = None
    if cur_t == ticks and one_frame_ticks:
        bump = FBTime()
        if hasattr(bump, "Set"):
            bump.Set(int(ticks + one_frame_ticks))
        player.Goto(bump)
        evaluate_scene()
    target = FBTime()
    if hasattr(target, "Set"):
        target.Set(int(ticks))
    else:
        target = FBTime(int(ticks))
    player.Goto(target)
    evaluate_scene()


def probe_override_layer_keyed_axes(take, layer_index, models, anchor_ticks):
    """Safely detect keyed translation axes on an Override layer without touching its FCurves.

    Accessing .KeyCount / .FCurve on an unkeyed Override-layer FBAnimationNode lazily
    allocates an empty (0, 0, 0) curve in MotionBuilder, overriding BaseAnimation.
    """
    if not is_override_animation_layer(take, layer_index):
        return None
    player_cls = globals().get("FBPlayerControl")
    fb_time_cls = globals().get("FBTime")
    if not callable(player_cls) or fb_time_cls is None:
        return None
    try:
        player = player_cls()
        if not callable(getattr(player, "Goto", None)):
            return None
    except Exception:
        return None

    try:
        layer_count = max(1, int(take.GetLayerCount()))
        layers = [take.GetLayer(idx) for idx in range(layer_count)]
    except Exception:
        return None
    if layer_index >= len(layers) or any(layer is None for layer in layers):
        return None

    model_props = []
    for model in models:
        prop = find_property(model, "Lcl Translation")
        if prop is not None and _read_translation_prop_vector(prop) is not None:
            model_props.append((model, prop))
    if not model_props:
        return {}

    target_layer = layers[layer_index]
    orig_mutes = [bool(getattr(layer, "Mute", False)) for layer in layers]
    orig_weights = [float(getattr(layer, "Weight", 100.0)) for layer in layers]
    try:
        orig_layer = int(take.GetCurrentLayer())
    except Exception:
        orig_layer = 0
    try:
        orig_ticks = int(FBSystem().LocalTime.Get())
    except Exception:
        orig_ticks = None
    try:
        one_frame_ticks = int(FBTime(0, 0, 0, 1).Get())
    except Exception:
        one_frame_ticks = 0

    sample_ticks = _override_probe_sample_ticks(take, anchor_ticks)
    keyed_axes = {id(model): set() for model, _prop in model_props}
    try:
        for idx in range(1, layer_count):
            layers[idx].Mute = True if idx > layer_index else orig_mutes[idx]
        target_layer.Weight = 100.0

        unmuted_samples = []
        target_layer.Mute = False
        for ticks in sample_ticks:
            _evaluate_player_at_ticks(player, ticks, one_frame_ticks)
            unmuted_samples.append([_read_translation_prop_vector(prop) for _m, prop in model_props])

        muted_samples = []
        target_layer.Mute = True
        for ticks in sample_ticks:
            _evaluate_player_at_ticks(player, ticks, one_frame_ticks)
            muted_samples.append([_read_translation_prop_vector(prop) for _m, prop in model_props])

        for sample_u, sample_m in zip(unmuted_samples, muted_samples):
            for idx_m, (model, _prop) in enumerate(model_props):
                vec_u = sample_u[idx_m]
                vec_m = sample_m[idx_m]
                if vec_u is None or vec_m is None:
                    continue
                for ax in range(3):
                    if abs(vec_u[ax] - vec_m[ax]) > 1e-4:
                        keyed_axes[id(model)].add(ax)

        for idx in range(1, layer_count):
            layers[idx].Mute = (idx != layer_index)
        target_layer.Weight = 100.0
        take.SetCurrentLayer(0)

        for model, prop in model_props:
            model_axes = keyed_axes[id(model)]
            if len(model_axes) >= 3:
                continue
            sub_nodes = translation_sub_nodes(model)
            if sub_nodes is None:
                continue
            for ax in range(3):
                if ax in model_axes:
                    continue
                fcurve0 = sub_node_fcurve_if_keyed(sub_nodes[ax])
                if fcurve0 is None:
                    continue
                try:
                    keys0 = list(fcurve0.Keys)
                except Exception:
                    keys0 = []
                if not keys0:
                    continue
                key0 = keys0[0]
                try:
                    t0_ticks = int(key0.Time.Get())
                    old_val = float(key0.Value)
                except Exception:
                    continue
                _evaluate_player_at_ticks(player, t0_ticks, one_frame_ticks)
                base_vec = _read_translation_prop_vector(prop)
                if base_vec is None:
                    continue
                base_ax = base_vec[ax]
                max_delta = 0.0
                nudged = False
                try:
                    for step in (10.0, -10.0):
                        key0.Value = old_val + step
                        if abs(float(key0.Value) - (old_val + step)) > 1e-3:
                            break
                        nudged = True
                        _evaluate_player_at_ticks(player, t0_ticks, one_frame_ticks)
                        cur_vec = _read_translation_prop_vector(prop)
                        if cur_vec is not None:
                            delta = abs(cur_vec[ax] - base_ax)
                            if delta > max_delta:
                                max_delta = delta
                        if max_delta >= 0.05:
                            break
                finally:
                    try:
                        key0.Value = old_val
                        _evaluate_player_at_ticks(player, t0_ticks, one_frame_ticks)
                    except Exception:
                        pass
                if nudged and max_delta < 0.05:
                    model_axes.add(ax)
    finally:
        for idx in range(1, layer_count):
            try:
                layers[idx].Mute = orig_mutes[idx]
                layers[idx].Weight = orig_weights[idx]
            except Exception:
                pass
        try:
            take.SetCurrentLayer(orig_layer)
        except Exception:
            pass
        if orig_ticks is not None:
            try:
                _evaluate_player_at_ticks(player, orig_ticks, one_frame_ticks)
            except Exception:
                pass
    return keyed_axes


def model_horizontal_span(model, anchor_ticks, allowed_axes=None):
    if allowed_axes is None and not model_has_translation_keys(model):
        return 0.0
    if allowed_axes is not None and not allowed_axes:
        return 0.0
    sub_nodes = translation_sub_nodes(model)
    if sub_nodes is None:
        return 0.0
    rot = parent_world_rotation_matrix(model)
    curves = [
        sub_node_fcurve_if_keyed(sub_nodes[i])
        if (allowed_axes is None or i in allowed_axes)
        else None
        for i in range(3)
    ]
    times = set()
    for curve in curves:
        if curve is None:
            continue
        try:
            for key in curve.Keys:
                times.add(int(key.Time.Get()))
        except Exception:
            pass
    if not times:
        return 0.0
    base_local = tuple(evaluate_fcurve_at_ticks(curves[i], anchor_ticks, 0.0) for i in range(3))
    max_dist = 0.0
    for tick in times:
        cur_local = tuple(evaluate_fcurve_at_ticks(curves[i], tick, base_local[i]) for i in range(3))
        delta_local = (
            cur_local[0] - base_local[0],
            cur_local[1] - base_local[1],
            cur_local[2] - base_local[2],
        )
        world_delta = rotate_vector_by_matrix(rot, delta_local)
        dist = (world_delta[0] ** 2 + world_delta[2] ** 2) ** 0.5
        if dist > max_dist:
            max_dist = dist
    return max_dist


def choose_driver_model(candidates, anchor_ticks, layer_keyed_axes=None):
    best_model = None
    best_span = 1e-4
    for model in candidates:
        if layer_keyed_axes is not None:
            axes = layer_keyed_axes.get(id(model))
            if not axes:
                continue
            span = model_horizontal_span(model, anchor_ticks, allowed_axes=axes)
        else:
            if not model_has_translation_keys(model):
                continue
            span = model_horizontal_span(model, anchor_ticks)
        if span > best_span:
            best_span = span
            best_model = model
    return best_model


def evaluate_driver_world_xz_delta(driver_model, driver_rot, driver_base_local, ticks, allowed_axes=None):
    sub_nodes = translation_sub_nodes(driver_model)
    if sub_nodes is None:
        return 0.0, 0.0
    cur_local = tuple(
        evaluate_fcurve_at_ticks(
            sub_node_fcurve_if_keyed(sub_nodes[i])
            if (allowed_axes is None or i in allowed_axes)
            else None,
            ticks,
            driver_base_local[i],
        )
        for i in range(3)
    )
    delta_local = (
        cur_local[0] - driver_base_local[0],
        cur_local[1] - driver_base_local[1],
        cur_local[2] - driver_base_local[2],
    )
    world_delta = rotate_vector_by_matrix(driver_rot, delta_local)
    return float(world_delta[0]), float(world_delta[2])


def interpolate_trajectory_xz(trajectory, ticks):
    if not trajectory:
        return 0.0, 0.0
    target = int(ticks)
    if target <= int(trajectory[0][0]):
        return float(trajectory[0][1]), float(trajectory[0][2])
    if target >= int(trajectory[-1][0]):
        return float(trajectory[-1][1]), float(trajectory[-1][2])
    for index in range(len(trajectory) - 1):
        t0, dx0, dz0 = int(trajectory[index][0]), float(trajectory[index][1]), float(trajectory[index][2])
        t1, dx1, dz1 = int(trajectory[index + 1][0]), float(trajectory[index + 1][1]), float(trajectory[index + 1][2])
        if t0 <= target <= t1:
            if t1 == t0:
                return dx0, dz0
            ratio = float(target - t0) / float(t1 - t0)
            return dx0 + (dx1 - dx0) * ratio, dz0 + (dz1 - dz0) * ratio
    return 0.0, 0.0


def enable_walk_in_place(character=None, take=None):
    character = get_current_character() if character is None else character
    take = current_take_or_default(take)
    if character is None or take is None:
        return False
    char_key = component_name(character)
    if not char_key:
        return False

    try:
        anchor_ticks = int(take.LocalTimeSpan.GetStart().Get())
    except Exception:
        anchor_ticks = 0

    skeleton_roots, control_roots, control_effectors, _by_name = walk_in_place_character_models(character)
    source_kind, _source_comp = character_source_state(character)
    if source_kind == "control_rig":
        primary_groups = [
            (control_roots, control_roots + control_effectors),
            (skeleton_roots, skeleton_roots),
        ]
    else:
        primary_groups = [
            (skeleton_roots, skeleton_roots),
            (control_roots, control_roots + control_effectors),
        ]

    try:
        original_layer = int(take.GetCurrentLayer())
        layer_count = max(1, int(take.GetLayerCount()))
    except Exception:
        original_layer = 0
        layer_count = 1

    layers_snapshot = {}

    scene = getattr(FBSystem(), "Scene", None)
    if scene is not None:
        try:
            scene.TransactionBegin("Enable Walk In Place")
        except Exception:
            pass
    try:
        candidate_models = unique_models(
            [
                model
                for candidates, group_models in primary_groups
                for model in list(candidates) + list(group_models)
            ]
        )
        for layer_index in range(layer_count):
            layer_keyed_axes = None
            if layer_index > 0:
                layer_keyed_axes = probe_override_layer_keyed_axes(
                    take, layer_index, candidate_models, anchor_ticks
                )
                if layer_keyed_axes is not None and not any(layer_keyed_axes.values()):
                    continue

            try:
                take.SetCurrentLayer(layer_index)
            except Exception:
                pass

            layer_entry = {"models": {}, "trajectories": {}}
            for driver_candidates, group_models in primary_groups:
                driver = choose_driver_model(
                    driver_candidates, anchor_ticks, layer_keyed_axes=layer_keyed_axes
                )
                if driver is None:
                    continue
                driver_axes = (
                    layer_keyed_axes.get(id(driver))
                    if layer_keyed_axes is not None
                    else None
                )
                driver_nodes = translation_sub_nodes(driver)
                if driver_nodes is None:
                    continue
                driver_rot = parent_world_rotation_matrix(driver)
                driver_base_local = tuple(
                    evaluate_fcurve_at_ticks(
                        sub_node_fcurve_if_keyed(driver_nodes[i])
                        if (driver_axes is None or i in driver_axes)
                        else None,
                        anchor_ticks,
                        0.0,
                    )
                    for i in range(3)
                )

                all_group_times = set()
                for group_model in [driver] + list(group_models):
                    g_axes = (
                        layer_keyed_axes.get(id(group_model))
                        if layer_keyed_axes is not None
                        else None
                    )
                    if layer_keyed_axes is not None:
                        if not g_axes:
                            continue
                    elif not model_has_translation_keys(group_model):
                        continue
                    g_nodes = translation_sub_nodes(group_model)
                    if g_nodes is None:
                        continue
                    for i in range(3):
                        if g_axes is not None and i not in g_axes:
                            continue
                        fcurve = sub_node_fcurve_if_keyed(g_nodes[i])
                        if fcurve is not None:
                            try:
                                for key in fcurve.Keys:
                                    all_group_times.add(int(key.Time.Get()))
                            except Exception:
                                pass
                if not all_group_times:
                    continue
                sorted_driver_times = sorted(all_group_times)
                trajectory = []
                driver_xz_by_tick = {}
                for tick in sorted_driver_times:
                    dx, dz = evaluate_driver_world_xz_delta(
                        driver, driver_rot, driver_base_local, tick, allowed_axes=driver_axes
                    )
                    trajectory.append([int(tick), float(dx), float(dz)])
                    driver_xz_by_tick[int(tick)] = (float(dx), float(dz))

                for model in group_models:
                    model_name = component_name(model)
                    if not model_name or model_name in layer_entry["models"]:
                        continue
                    model_axes = (
                        layer_keyed_axes.get(id(model))
                        if layer_keyed_axes is not None
                        else None
                    )
                    if layer_keyed_axes is not None:
                        if not model_axes:
                            continue
                    elif not model_has_translation_keys(model):
                        continue
                    sub_nodes = translation_sub_nodes(model)
                    if sub_nodes is None:
                        continue

                    model_rot = parent_world_rotation_matrix(model)
                    axis_names = ("X", "Y", "Z")
                    saved_curves = {}
                    wip_curves = {}
                    for axis_index, axis_name in enumerate(axis_names):
                        fcurve = (
                            sub_node_fcurve_if_keyed(sub_nodes[axis_index])
                            if (model_axes is None or axis_index in model_axes)
                            else None
                        )
                        saved_curves[axis_name] = serialize_fcurve_keys(fcurve)

                    model_times = set()
                    for axis_name in axis_names:
                        for key_dict in saved_curves[axis_name]:
                            model_times.add(int(key_dict["t"]))
                    if not same_component(model, driver):
                        model_times.update(sorted_driver_times)
                    sorted_model_times = sorted(model_times)

                    local_deltas_by_axis = {0: {}, 1: {}, 2: {}}
                    max_abs_delta = [0.0, 0.0, 0.0]
                    for tick in sorted_model_times:
                        dx_w, dz_w = driver_xz_by_tick.get(
                            int(tick),
                            interpolate_trajectory_xz(trajectory, tick),
                        )
                        local_delta = rotate_vector_by_transpose(
                            model_rot, (dx_w, 0.0, dz_w)
                        )
                        for axis_index in range(3):
                            val = float(local_delta[axis_index])
                            local_deltas_by_axis[axis_index][tick] = val
                            if abs(val) > max_abs_delta[axis_index]:
                                max_abs_delta[axis_index] = abs(val)

                    is_primary_driver = same_component(model, driver)
                    for axis_index, axis_name in enumerate(axis_names):
                        fcurve = (
                            sub_node_fcurve_if_keyed(sub_nodes[axis_index])
                            if (model_axes is None or axis_index in model_axes)
                            else None
                        )
                        if fcurve is None:
                            wip_curves[axis_name] = []
                            continue
                        if max_abs_delta[axis_index] <= 1e-6:
                            wip_curves[axis_name] = [
                                [int(k["t"]), float(k["v"])]
                                for k in saved_curves[axis_name]
                            ]
                            continue

                        try:
                            fcurve.EditBegin()
                        except Exception:
                            pass
                        try:
                            existing_keys = list(fcurve.Keys)
                            existing_times = [int(k.Time.Get()) for k in existing_keys]
                            if not is_primary_driver and existing_times != sorted_model_times and existing_keys:
                                sampled_values = [
                                    (
                                        tick,
                                        evaluate_fcurve_at_ticks(fcurve, tick, 0.0)
                                        - local_deltas_by_axis[axis_index].get(tick, 0.0),
                                    )
                                    for tick in sorted_model_times
                                ]
                                delete_all_fcurve_keys(fcurve)
                                for tick, new_val in sampled_values:
                                    try:
                                        fcurve.KeyAdd(FBTime(int(tick)), float(new_val))
                                    except Exception:
                                        pass
                                existing_keys = list(fcurve.Keys)
                            else:
                                for key_index, key in enumerate(existing_keys):
                                    tick = int(key.Time.Get())
                                    new_val = float(key.Value) - local_deltas_by_axis[axis_index].get(tick, 0.0)
                                    try:
                                        key.Value = new_val
                                    except Exception:
                                        try:
                                            fcurve.KeySetValue(key_index, new_val)
                                        except Exception:
                                            pass
                                    if is_primary_driver:
                                        for deriv_attr in ("LeftDerivative", "RightDerivative"):
                                            try:
                                                setattr(key, deriv_attr, 0.0)
                                            except Exception:
                                                pass
                            wip_curves[axis_name] = [
                                [int(k.Time.Get()), float(k.Value)]
                                for k in list(fcurve.Keys)
                            ]
                        finally:
                            try:
                                fcurve.EditEnd()
                            except Exception:
                                pass

                    layer_entry["models"][model_name] = {
                        "curves": saved_curves,
                        "wip_curves": wip_curves,
                        "trajectory": trajectory,
                    }

            if layer_entry["models"]:
                layers_snapshot[str(layer_index)] = layer_entry
    finally:
        try:
            take.SetCurrentLayer(original_layer)
        except Exception:
            pass
        if scene is not None:
            try:
                scene.TransactionEnd()
            except Exception:
                pass

    state = read_walk_in_place_take_state(take)
    state.setdefault("version", WALK_IN_PLACE_STATE_VERSION)
    state.setdefault("characters", {})[char_key] = {
        "active": True,
        "anchor_time": int(anchor_ticks),
        "layers": layers_snapshot,
    }
    write_walk_in_place_take_state(take, state)
    evaluate_scene()
    refresh_character_controls_walk_in_place_button(character)
    return True


def disable_walk_in_place(character=None, take=None):
    character = get_current_character() if character is None else character
    take = current_take_or_default(take)
    if character is None or take is None:
        return False
    char_key = component_name(character)
    if not char_key:
        return False

    state = read_walk_in_place_take_state(take)
    char_state = state.get("characters", {}).get(char_key)
    if not isinstance(char_state, dict) or not char_state.get("active"):
        return False

    _skeleton_roots, _control_roots, _control_effectors, models_by_name = walk_in_place_character_models(character)
    layers_snapshot = char_state.get("layers", {})

    try:
        original_layer = int(take.GetCurrentLayer())
    except Exception:
        original_layer = 0

    scene = getattr(FBSystem(), "Scene", None)
    if scene is not None:
        try:
            scene.TransactionBegin("Disable Walk In Place")
        except Exception:
            pass
    try:
        for layer_key, layer_entry in layers_snapshot.items():
            try:
                layer_index = int(layer_key)
                take.SetCurrentLayer(layer_index)
            except Exception:
                pass
            models_data = layer_entry.get("models", {}) if isinstance(layer_entry, dict) else {}
            for model_name, model_data in models_data.items():
                model = models_by_name.get(model_name)
                if model is None:
                    continue
                sub_nodes = translation_sub_nodes(model)
                if sub_nodes is None:
                    continue
                saved_curves = model_data.get("curves", {})
                wip_curves = model_data.get("wip_curves", {})
                trajectory = model_data.get("trajectory", [])
                model_rot = parent_world_rotation_matrix(model)
                for axis_index, axis_name in enumerate(("X", "Y", "Z")):
                    if axis_name not in saved_curves:
                        continue
                    axis_saved = saved_curves[axis_name]
                    if not axis_saved and layer_index > 0 and is_override_animation_layer(take, layer_index):
                        continue
                    fcurve = (
                        sub_node_fcurve_if_keyed(sub_nodes[axis_index])
                        if not axis_saved
                        else getattr(sub_nodes[axis_index], "FCurve", None)
                    )
                    if fcurve is None:
                        continue
                    if fcurve_matches_wip_snapshot(fcurve, wip_curves.get(axis_name)):
                        restore_serialized_fcurve_keys(fcurve, saved_curves[axis_name])
                    elif trajectory:
                        try:
                            fcurve.EditBegin()
                        except Exception:
                            pass
                        try:
                            for key_index, key in enumerate(list(fcurve.Keys)):
                                tick = int(key.Time.Get())
                                dx_w, dz_w = interpolate_trajectory_xz(trajectory, tick)
                                local_delta = rotate_vector_by_transpose(
                                    model_rot, (dx_w, 0.0, dz_w)
                                )
                                new_val = float(key.Value) + float(local_delta[axis_index])
                                try:
                                    key.Value = new_val
                                except Exception:
                                    try:
                                        fcurve.KeySetValue(key_index, new_val)
                                    except Exception:
                                        pass
                        finally:
                            try:
                                fcurve.EditEnd()
                            except Exception:
                                pass
                    else:
                        restore_serialized_fcurve_keys(fcurve, saved_curves[axis_name])
    finally:
        try:
            take.SetCurrentLayer(original_layer)
        except Exception:
            pass
        if scene is not None:
            try:
                scene.TransactionEnd()
            except Exception:
                pass

    state.get("characters", {}).pop(char_key, None)
    write_walk_in_place_take_state(take, state)
    evaluate_scene()
    refresh_character_controls_walk_in_place_button(character)
    return False


def toggle_walk_in_place(character=None, take=None):
    character = get_current_character() if character is None else character
    take = current_take_or_default(take)
    if character is None or take is None:
        return False
    if is_walk_in_place_active(character, take):
        return disable_walk_in_place(character, take)
    return enable_walk_in_place(character, take)


def _valid_qt_widget(widget):
    if widget is None:
        return False
    try:
        return bool(isValid(widget))
    except Exception:
        try:
            widget.objectName()
            return True
        except Exception:
            return False


def _visible_qt_widget(widget):
    if not _valid_qt_widget(widget):
        return False
    try:
        return bool(widget.isVisible())
    except Exception:
        return False


def _qt_event_value(name):
    value = getattr(QtCore.QEvent, name, None)
    if value is not None:
        return value
    scoped = getattr(QtCore.QEvent, "Type", None)
    return getattr(scoped, name, None)


def _normalized_widget_label(value):
    return " ".join(str(value or "").replace("&", "").strip().lower().split())


def _widget_label_candidates(widget):
    labels = []
    for getter_name in ("text", "accessibleName", "windowTitle", "objectName", "toolTip"):
        try:
            raw_value = getattr(widget, getter_name)()
        except Exception:
            raw_value = ""
        normalized = _normalized_widget_label(raw_value)
        if normalized and normalized not in labels:
            labels.append(normalized)
    return tuple(labels)


def _is_native_character_controls_widget(widget):
    if not _valid_qt_widget(widget):
        return False
    found_character_controls = False
    current = widget
    while _valid_qt_widget(current):
        try:
            class_name = str(current.metaObject().className() or "").lower()
        except Exception:
            class_name = type(current).__name__.lower()
        labels = _widget_label_candidates(current)
        combined = " ".join(labels + (class_name,))
        if (
            "custom full body bone picker" in combined
            or "customfullbodybonepicker" in combined
            or "customfullbodybonepickerdock" in combined
        ):
            return False
        if (
            "character controls" in combined
            or "charactercontrols" in combined
            or "ktcharactertab" in combined
        ):
            found_character_controls = True
        try:
            current = current.parentWidget()
        except Exception:
            break
    return found_character_controls


def _tabbar_definition_controls_right(row_widget):
    if (
        not hasattr(row_widget, "count")
        or not hasattr(row_widget, "tabText")
        or not hasattr(row_widget, "tabRect")
        or hasattr(row_widget, "tabBar")
    ):
        return None
    try:
        tab_count = int(row_widget.count())
    except Exception:
        return None
    if tab_count < 2:
        return None
    tab_names = set()
    tabs_right = 0
    for index in range(tab_count):
        try:
            tab_text = _normalized_widget_label(row_widget.tabText(index))
        except Exception:
            tab_text = ""
        if tab_text:
            tab_names.add(tab_text)
        try:
            rect = row_widget.tabRect(index)
            if int(rect.width()) > 0:
                tabs_right = max(tabs_right, int(rect.right()) + 1)
        except Exception:
            pass
    if not {"definition", "controls"}.issubset(tab_names):
        return None
    if tabs_right <= 0:
        try:
            tabs_right = max(0, int(row_widget.geometry().width()))
        except Exception:
            tabs_right = 0
    return tabs_right


def _children_definition_controls_right(row_widget):
    try:
        if int(row_widget.geometry().height()) > 48:
            return None
        direct_children = [
            child
            for child in row_widget.children()
            if isinstance(child, QtWidgets.QWidget) and _visible_qt_widget(child)
        ]
    except Exception:
        return None
    definition_child = None
    controls_child = None
    for child in direct_children:
        labels = _widget_label_candidates(child)
        if "definition" in labels and definition_child is None:
            definition_child = child
        if "controls" in labels and controls_child is None:
            controls_child = child
    if definition_child is None or controls_child is None:
        return None
    try:
        return max(
            int(definition_child.geometry().right()) + 1,
            int(controls_child.geometry().right()) + 1,
        )
    except Exception:
        return None


class CharacterControlsWalkInPlaceController(QtCore.QObject):
    """Own reload-safe Walk-In-Place toggle button in native Character Controls."""

    HOST_LAYOUT_EVENTS = tuple(
        value
        for value in (
            _qt_event_value("Show"),
            _qt_event_value("ShowToParent"),
            _qt_event_value("Hide"),
            _qt_event_value("Resize"),
            _qt_event_value("ChildAdded"),
            _qt_event_value("ChildRemoved"),
            _qt_event_value("LayoutRequest"),
        )
        if value is not None
    )
    GLOBAL_STATE_EVENTS = tuple(
        value
        for value in (
            _qt_event_value("FocusIn"),
            _qt_event_value("WindowActivate"),
            _qt_event_value("MouseButtonRelease"),
        )
        if value is not None
    )
    REFRESH_EVENTS = HOST_LAYOUT_EVENTS + GLOBAL_STATE_EVENTS

    def __init__(self, ui_context=None):
        QtCore.QObject.__init__(self)
        self.ui_context = ui_context
        self.container = None
        self.button = None
        self.character_controls_host = None
        self.refresh_pending = False
        self._layout_refresh_needed = False
        self.started = False
        self.retry_attempts = 0
        self._installed_app_filter = False
        self._last_unattached_scan_at = 0.0
        self._last_positioned_layout = None
        self._last_button_state = None
        self.retry_timer = QtCore.QTimer(self)
        self.retry_timer.setSingleShot(True)
        self.retry_timer.timeout.connect(self._on_retry_timeout)
        self.refresh_timer = QtCore.QTimer(self)
        self.refresh_timer.setSingleShot(True)
        self.refresh_timer.timeout.connect(self._refresh)

    def _app(self):
        if self.ui_context is not None and hasattr(self.ui_context, "app"):
            try:
                app = self.ui_context.app
                if app is not None:
                    return app
            except Exception:
                pass
        try:
            return QtWidgets.QApplication.instance()
        except Exception:
            return None

    def start(self):
        if self.started:
            return self
        self.started = True
        self.retry_attempts = 0
        self._last_unattached_scan_at = 0.0
        if self.ui_context is not None and hasattr(self.ui_context, "add_event_observer"):
            self.ui_context.add_event_observer(self._on_ui_event)
        else:
            app = self._app()
            if app is not None:
                try:
                    app.installEventFilter(self)
                    self._installed_app_filter = True
                except Exception:
                    self._installed_app_filter = False
        self.ensure_button()
        return self

    def stop(self):
        if not self.started and not _valid_qt_widget(self.container):
            return
        self.started = False
        self.refresh_pending = False
        self._layout_refresh_needed = False
        for timer in (self.retry_timer, getattr(self, "refresh_timer", None)):
            if timer is None:
                continue
            try:
                timer.stop()
            except Exception:
                pass
        if self.ui_context is not None and hasattr(self.ui_context, "remove_event_observer"):
            try:
                self.ui_context.remove_event_observer(self._on_ui_event)
            except Exception:
                pass
        if self._installed_app_filter:
            app = self._app()
            if app is not None:
                try:
                    app.removeEventFilter(self)
                except Exception:
                    pass
            self._installed_app_filter = False
        self._detach_controls()
        self.character_controls_host = None

    def eventFilter(self, watched, event):
        self._on_ui_event(watched, event)
        return QtCore.QObject.eventFilter(self, watched, event)

    @staticmethod
    def _widget_relates_to_host(widget, host):
        if widget is None or host is None:
            return False
        if widget is host:
            return True
        current = widget
        for _ in range(16):
            if current is host:
                return True
            try:
                current = current.parentWidget()
            except Exception:
                current = None
            if current is None:
                break
        current = host
        for _ in range(6):
            try:
                current = current.parentWidget()
            except Exception:
                current = None
            if current is None:
                break
            if current is widget:
                return True
        return False

    def _on_ui_event(self, watched, event):
        try:
            if watched is self.container or watched is self.button:
                return False
            event_type = event.type()
            if event_type in self.HOST_LAYOUT_EVENTS:
                host = self._current_character_controls_host()
                if _valid_qt_widget(self.container) and _valid_qt_widget(host):
                    if not self._widget_relates_to_host(watched, host):
                        return False
                self._schedule_refresh(layout=True)
            elif event_type in self.GLOBAL_STATE_EVENTS:
                host = self._current_character_controls_host()
                if _valid_qt_widget(self.container) and _valid_qt_widget(host):
                    is_host_event = self._widget_relates_to_host(watched, host)
                    self._schedule_refresh(layout=is_host_event)
                else:
                    self._schedule_refresh(layout=True)
        except Exception:
            pass
        return False

    def _schedule_refresh(self, layout=True):
        if not self.started:
            return
        if layout:
            self._layout_refresh_needed = True
        if self.refresh_pending:
            return
        self.refresh_pending = True
        debounce_ms = int(globals().get("CHARACTER_CONTROLS_WIP_REFRESH_DEBOUNCE_MS", 45))
        timer = getattr(self, "refresh_timer", None)
        if timer is not None:
            try:
                timer.start(debounce_ms)
                return
            except Exception:
                pass
        QtCore.QTimer.singleShot(debounce_ms, self._refresh)

    def _schedule_retry(self):
        if not self.started or self.retry_timer.isActive():
            return
        if self.retry_attempts >= CHARACTER_CONTROLS_WIP_MAX_RETRIES:
            return
        self.retry_attempts += 1
        self.retry_timer.start(CHARACTER_CONTROLS_WIP_RETRY_MS)

    def _on_retry_timeout(self):
        if not self._installed_app_filter and self.ui_context is None:
            app = self._app()
            if app is not None:
                try:
                    app.installEventFilter(self)
                    self._installed_app_filter = True
                except Exception:
                    self._installed_app_filter = False
        self.ensure_button()

    def _current_character_controls_host(self):
        if _valid_qt_widget(self.container):
            try:
                host = self.container.parentWidget()
            except Exception:
                host = None
            if _valid_qt_widget(host):
                self.character_controls_host = host
                return host
        if _valid_qt_widget(self.character_controls_host):
            return self.character_controls_host
        self.character_controls_host = None
        return None

    def _extract_row_snapshot(self, row):
        if not _visible_qt_widget(row):
            return None
        try:
            if str(row.objectName() or "") == CHARACTER_CONTROLS_WIP_CONTAINER_NAME:
                return None
        except RuntimeError:
            return None
        if not _is_native_character_controls_widget(row):
            return None
        try:
            tabs_right = _tabbar_definition_controls_right(row)
            if tabs_right is None:
                tabs_right = _children_definition_controls_right(row)
            if tabs_right is None:
                return None
            host = row.parentWidget()
            if not _valid_qt_widget(host):
                return None
            row_geometry = row.geometry()
            row_snapshot = {
                "x": int(row_geometry.x()),
                "y": int(row_geometry.y()),
                "tabs_right": int(tabs_right),
                "row_height": max(1, int(row_geometry.height())),
                "host_width": max(0, int(host.width())),
            }
            current_host = None
            if _valid_qt_widget(self.container):
                try:
                    current_host = self.container.parentWidget()
                except RuntimeError:
                    current_host = None
            if not _valid_qt_widget(self.container) or current_host is not host:
                self._attach_controls(host, row_snapshot["row_height"])
            self.character_controls_host = host
            return row_snapshot
        except RuntimeError:
            self._detach_controls()
            return None

    def _find_row_within_host(self, host):
        if not _visible_qt_widget(host):
            return None
        try:
            direct_children = tuple(
                child for child in host.children() if isinstance(child, QtWidgets.QWidget)
            )
        except Exception:
            direct_children = ()
        for child in direct_children:
            snapshot = self._extract_row_snapshot(child)
            if snapshot is not None:
                return snapshot
        try:
            descendants = tuple(host.findChildren(QtWidgets.QWidget))
        except Exception:
            descendants = ()
        for candidate in (host,) + descendants:
            if candidate in direct_children:
                continue
            snapshot = self._extract_row_snapshot(candidate)
            if snapshot is not None:
                return snapshot
        return None

    def _find_character_controls_row(self):
        known_host = self._current_character_controls_host()
        if known_host is not None:
            snapshot = self._find_row_within_host(known_host)
            if snapshot is not None:
                return snapshot

        app = self._app()
        if app is None:
            return None
        try:
            top_levels = tuple(app.topLevelWidgets())
        except Exception:
            return None
        for top_level in top_levels:
            if not _visible_qt_widget(top_level):
                continue
            try:
                top_labels = " ".join(_widget_label_candidates(top_level))
            except Exception:
                top_labels = ""
            if (
                "custom full body bone picker" in top_labels
                or "customfullbodybonepicker" in top_labels
            ):
                continue
            try:
                descendants = tuple(top_level.findChildren(QtWidgets.QWidget))
            except Exception:
                descendants = ()
            for row in (top_level,) + descendants:
                snapshot = self._extract_row_snapshot(row)
                if snapshot is not None:
                    return snapshot
        return None

    def _detach_controls(self):
        container = self.container
        self.container = None
        self.button = None
        self._last_positioned_layout = None
        self._last_button_state = None
        if not _valid_qt_widget(container):
            return
        try:
            container.hide()
            container.setParent(None)
            container.deleteLater()
        except Exception:
            pass

    def _remove_stale_containers(self, host=None):
        roots = []
        if _valid_qt_widget(host):
            roots.append(host)
        app = self._app()
        if app is not None:
            try:
                for top_level in app.topLevelWidgets():
                    if _valid_qt_widget(top_level) and top_level not in roots:
                        roots.append(top_level)
            except Exception:
                pass
        for root in roots:
            try:
                children = tuple(root.findChildren(QtWidgets.QWidget))
            except Exception:
                children = ()
            for child in children:
                if not _valid_qt_widget(child) or child is self.container:
                    continue
                try:
                    if str(child.objectName() or "") == CHARACTER_CONTROLS_WIP_CONTAINER_NAME:
                        child.hide()
                        child.setParent(None)
                        child.deleteLater()
                except Exception:
                    pass

    def _attach_controls(self, host, row_height):
        self._detach_controls()
        self._remove_stale_containers(host)
        control_height = min(max(int(row_height), 18), 22)
        container = QtWidgets.QWidget(host)
        container.setObjectName(CHARACTER_CONTROLS_WIP_CONTAINER_NAME)
        container.setAccessibleName("Managed Character Controls Walk In Place toggle")
        container.setFixedSize(CHARACTER_CONTROLS_WIP_BUTTON_SIZE, control_height)
        layout = QtWidgets.QHBoxLayout(container)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)

        button = QtWidgets.QToolButton(container)
        button.setObjectName(CHARACTER_CONTROLS_WIP_BUTTON_NAME)
        button.setToolTip("Toggle Walk In Place / Root Motion (lossless)")
        button.setAutoRaise(False)
        button.setCheckable(True)
        focus_policy = getattr(QtCore.Qt, "NoFocus", None)
        if focus_policy is None:
            focus_policy = getattr(getattr(QtCore.Qt, "FocusPolicy", None), "NoFocus", None)
        if focus_policy is not None:
            button.setFocusPolicy(focus_policy)
        button.setFixedSize(CHARACTER_CONTROLS_WIP_BUTTON_SIZE, control_height)
        button.setStyleSheet(TOOLBAR_BUTTON_STYLE)
        button.setIcon(create_walk_in_place_icon())
        button.setIconSize(QtCore.QSize(16, 16))
        button.clicked.connect(self._on_button_clicked)
        layout.addWidget(button)

        self.container = container
        self.button = button
        self._last_positioned_layout = None
        self._last_button_state = None
        self.sync_button_state()
        container.show()
        container.raise_()

    def _position_controls(self, row_snapshot):
        if not _valid_qt_widget(self.container):
            return
        try:
            min_x = (
                int(row_snapshot["x"])
                + int(row_snapshot["tabs_right"])
                + CHARACTER_CONTROLS_WIP_BUTTON_GAP
            )
            host_width = int(row_snapshot["host_width"])
            if host_width > 0:
                max_x = max(
                    0,
                    host_width
                    - int(self.container.width())
                    - CHARACTER_CONTROLS_WIP_RIGHT_MARGIN,
                )
                x_pos = min(max(min_x, max_x), max_x)
            else:
                x_pos = min_x
            y_pos = int(row_snapshot["y"]) + max(
                0,
                (int(row_snapshot["row_height"]) - int(self.container.height())) // 2,
            )
            layout_key = (id(self.container), x_pos, y_pos)
            visible_now = _visible_qt_widget(self.container)
            if self._last_positioned_layout == layout_key and visible_now:
                return
            self.container.move(x_pos, y_pos)
            if not visible_now:
                self.container.show()
            self.container.raise_()
            self._last_positioned_layout = layout_key
        except RuntimeError:
            self._detach_controls()

    def sync_button_state(self, character=_UNSET):
        if not _valid_qt_widget(self.button):
            return
        if character is _UNSET:
            character = get_current_character()
        has_character = character is not None
        active = bool(is_walk_in_place_active(character)) if has_character else False
        desired_state = (id(self.button), bool(has_character), active)
        if self._last_button_state == desired_state:
            return
        try:
            if self.button.isEnabled() != bool(has_character):
                self.button.setEnabled(bool(has_character))
            if bool(self.button.isChecked()) != active:
                self.button.blockSignals(True)
                self.button.setChecked(active)
                self.button.blockSignals(False)
            self._last_button_state = desired_state
        except RuntimeError:
            self._detach_controls()

    def _on_button_clicked(self, checked=False):
        del checked
        character = get_current_character()
        if character is None:
            self.sync_button_state(None)
            return
        try:
            toggle_walk_in_place(character)
        except Exception:
            FBMessageBox(TOOL_TITLE, traceback.format_exc(), "OK")
        self.sync_button_state(character)

    def ensure_button(self):
        if not self.started:
            return False
        self._current_character_controls_host()
        row_snapshot = self._find_character_controls_row()
        if row_snapshot is None:
            self.character_controls_host = None
            self._detach_controls()
            self._schedule_retry()
            return False
        self.retry_attempts = 0
        try:
            self.retry_timer.stop()
        except Exception:
            pass
        self._position_controls(row_snapshot)
        if not _valid_qt_widget(self.container) or not _valid_qt_widget(self.button):
            self._schedule_retry()
            return False
        self.sync_button_state()
        return True

    def _refresh(self):
        self.refresh_pending = False
        layout_needed = self._layout_refresh_needed
        self._layout_refresh_needed = False
        if not self.started:
            return
        if not layout_needed and _valid_qt_widget(self.container) and _valid_qt_widget(self.button):
            host = self._current_character_controls_host()
            if _visible_qt_widget(host):
                self.sync_button_state()
                return
        if not _valid_qt_widget(self.container) and self.retry_attempts >= CHARACTER_CONTROLS_WIP_MAX_RETRIES:
            time_mod = globals().get("time")
            now = time_mod.monotonic() if time_mod is not None else 0.0
            cooldown = float(globals().get("CHARACTER_CONTROLS_WIP_UNATTACHED_SCAN_COOLDOWN_S", 0.25))
            if now and (now - self._last_unattached_scan_at) < cooldown:
                return
            self._last_unattached_scan_at = now
        self.ensure_button()


def start_character_controls_walk_in_place_controller(ui_context=None):
    global _CHARACTER_CONTROLS_WIP_CONTROLLER
    stop_character_controls_walk_in_place_controller()
    controller = CharacterControlsWalkInPlaceController(ui_context=ui_context).start()
    _CHARACTER_CONTROLS_WIP_CONTROLLER = controller
    try:
        setattr(builtins, CHARACTER_CONTROLS_WIP_BUILTIN_ATTR, controller)
    except Exception:
        pass
    return controller


def stop_character_controls_walk_in_place_controller():
    global _CHARACTER_CONTROLS_WIP_CONTROLLER
    seen = []
    for candidate in (
        _CHARACTER_CONTROLS_WIP_CONTROLLER,
        getattr(builtins, CHARACTER_CONTROLS_WIP_BUILTIN_ATTR, None),
    ):
        if candidate is not None and candidate not in seen:
            seen.append(candidate)
    _CHARACTER_CONTROLS_WIP_CONTROLLER = None
    try:
        setattr(builtins, CHARACTER_CONTROLS_WIP_BUILTIN_ATTR, None)
    except Exception:
        pass
    for controller in seen:
        stop_method = getattr(controller, "stop", None)
        if callable(stop_method):
            try:
                stop_method()
            except Exception:
                pass


def refresh_character_controls_walk_in_place_button(character=_UNSET):
    controller = _CHARACTER_CONTROLS_WIP_CONTROLLER or getattr(
        builtins, CHARACTER_CONTROLS_WIP_BUILTIN_ATTR, None
    )
    if controller is None:
        return
    try:
        if not _valid_qt_widget(getattr(controller, "button", None)):
            # Do not force full topLevelWidgets() scans when Character Controls
            # is closed; let bounded retries / Show events attach.
            return
        controller.sync_button_state(character)
    except Exception:
        pass


if __name__ in ("__main__", "__builtin__", "builtins"):
    start_character_controls_walk_in_place_controller()
