"""Custom Full Body Bone Picker for Autodesk MotionBuilder.

Provides interactive IK/FK selection, auxiliary effector controls, adaptive
rig element resolution (including neck, fingers, toe base, and toe tips),
per-foot Ankle <-> Toe IK Reach T/R toggle buttons (with Shift+Click dual-foot
sync and auto-selection), global effector influence presets (Reach T/R, Pull,
Pin T/R), and a lossless Walk-In-Place / Root Motion toggle synchronized between
the picker toolbar and the native Character Controls window across
MotionBuilder 2024-2027.
"""

from pyfbsdk import *
from pyfbsdk_additions import *
import builtins
import json
import os
import shutil
import tempfile
import time
import traceback
import xml.etree.ElementTree as ET

try:
    from PySide6 import QtCore, QtGui, QtWidgets
    from shiboken6 import getCppPointer, wrapInstance, isValid
except Exception:
    from PySide2 import QtCore, QtGui, QtWidgets
    from shiboken2 import getCppPointer, wrapInstance, isValid


TOOL_NAME = "Custom Full Body Bone Picker"
VIEW_RESOURCE = "FullBody"
CHARACTER_CONTROLS_DIR = r"C:\Program Files\Autodesk\MotionBuilder 2026\bin\system\CharacterControls"
CONFIG_NAMES = ("CharacterControlsConfigFull.xml", "CharacterControlsConfig.xml")

BACKGROUND_LEFT = 0
SELECTOR_ROWS_TOP = 5
SELECTOR_ROW_HEIGHT = 26
BAKE_ROW_TOP = SELECTOR_ROWS_TOP + (SELECTOR_ROW_HEIGHT * 2) + 5
BAKE_ROW_HEIGHT = 23
TOOLBAR_TOP = BAKE_ROW_TOP + BAKE_ROW_HEIGHT + 5
TOOLBAR_HEIGHT = 22
BACKGROUND_TOP = TOOLBAR_TOP + TOOLBAR_HEIGHT + 5
BACKGROUND_WIDTH = 250
BACKGROUND_HEIGHT = 380
MARGIN = 0
TOOL_WIDTH = BACKGROUND_LEFT + BACKGROUND_WIDTH + MARGIN
TOOL_HEIGHT = BACKGROUND_TOP + BACKGROUND_HEIGHT + MARGIN
MIN_TOOL_WIDTH = 96
MIN_TOOL_HEIGHT = 180
PICKER_UI_HORIZONTAL = "horizontal"
PICKER_UI_VERTICAL = "vertical"
VERTICAL_TOOLBAR_WIDTH = 24
VERTICAL_TOOLBAR_GAP = 4
COLLAPSED_SELECTOR_HEIGHT = 14
SELECTOR_CHEVRON_WIDTH = 18
PICKER_UI_SETTINGS_ORGANIZATION = "CustomFullBodyBonePicker"
PICKER_UI_SETTINGS_APPLICATION = "PickerUI"
DOCK_OBJECT_NAME = "CustomFullBodyBonePickerDock"
DOCK_WIDTH = 253
DOCK_LAYOUT_FILENAME = "CustomFullBodyBonePickerDockLayout.json"

TOOLBAR_BUTTON_SPECS = (
    ("ik_visibility", "HIKCharacterToolIK.svg", "IK effector visibility"),
    ("fk_visibility", "HIKCharacterToolFK.svg", "FK effector visibility"),
    ("skeleton_visibility", "HIKCharacterToolSkeleton.svg", "Skeleton visibility"),
    ("key_full_body", "HIKCharacterToolFullBody.svg", "Full Body keying set"),
    ("key_full_body_no_pull", "HIKCharacterToolFullBodyNoPull.svg", "Full Body No Pull Manip keying set"),
    ("key_body_part", "HIKCharacterToolBodyPart.svg", "Body Part keying set"),
    ("key_selection", "HIKCharacterToolSelection.svg", "Selection keying set"),
    ("pin_translation", "HIKCharacterToolPinT.svg", "Pin Translation on selected IK effectors"),
    ("pin_rotation", "HIKCharacterToolPinR.svg", "Pin Rotation on selected IK effectors"),
    ("release_all_pins", "HIKCharacterToolReleaseAll.svg", "Temporarily bypass all pinning"),
    ("pinning_presets", "HIKCharacterToolPinningPreset.svg", "Pinning preset menu"),
    ("stance_pose", "HIKCharacterToolStancePose.svg", "Stance Pose"),
    ("walk_in_place", "HIKCharacterToolWalkInPlace.svg", "Toggle Walk In Place / Root Motion (lossless)"),
)
CUSTOM_PINNING_PRESET_SUFFIX = ".custom_full_body_picker.json"
INFLUENCE_PRESETS_FILENAME = "full_body_picker_influence_presets.json"
INFLUENCE_PRESETS_FALLBACK_FILENAME = "CustomFullBodyBonePickerInfluencePresets.json"
INFLUENCE_PRESETS_VERSION = 1
INFLUENCE_PRESET_DOT_RADIUS = 4.5
INFLUENCE_PRESET_DOT_HIT_RADIUS = 7.5
INFLUENCE_PRESET_DOT_STEP = 16.0
INFLUENCE_PRESET_RIGHT_MARGIN = 13.0
INFLUENCE_PRESET_BOTTOM_MARGIN = 13.0
INFLUENCE_PRESET_MAX_ROWS = 8
INFLUENCE_PRESET_MATCH_EPSILON = 0.5
INFLUENCE_PRESET_FULL_BODY_IDS = (0, 1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 13, 14, 15)
FOOT_TOE_TOGGLE_SPECS = (
    {
        "side": "left",
        "label": "Left",
        "ankle_id": 1,
        "toe_ids": (11, 33, 37, 32),
        "center": (146.0, 366.0),
    },
    {
        "side": "right",
        "label": "Right",
        "ankle_id": 2,
        "toe_ids": (12, 39, 43, 38),
        "center": (104.0, 366.0),
    },
)
FOOT_TOE_TOGGLE_WIDTH = 16.0
FOOT_TOE_TOGGLE_HEIGHT = 12.0
FOOT_TOE_TOGGLE_HIT_PAD = 2.0
FOOT_TOE_REACH_ACTIVE_THRESHOLD = 0.5
WALK_IN_PLACE_PROPERTY_NAME = "MTM Walk In Place State"
WALK_IN_PLACE_STATE_VERSION = 1
CHARACTER_CONTROLS_WIP_CONTAINER_NAME = "mobu_tools_manager_character_controls_wip_container"
CHARACTER_CONTROLS_WIP_BUTTON_NAME = "mobu_tools_manager_character_controls_walk_in_place"
CHARACTER_CONTROLS_WIP_BUTTON_SIZE = 22
CHARACTER_CONTROLS_WIP_BUTTON_GAP = 6
CHARACTER_CONTROLS_WIP_RIGHT_MARGIN = 4
CHARACTER_CONTROLS_WIP_RETRY_MS = 500
CHARACTER_CONTROLS_WIP_MAX_RETRIES = 10
CHARACTER_CONTROLS_WIP_BUILTIN_ATTR = "_mtm_character_controls_wip_controller"
TOOLBAR_BUTTON_STYLE = (
    "QToolButton { background: #333333; border: 1px solid #555555; padding: 0px; }"
    "QToolButton:hover { background: #494949; border-color: #8a8a8a; }"
    "QToolButton:pressed { background: #202020; }"
    "QToolButton:checked { background: #3e6683; border-color: #86c9f5; }"
    "QToolButton#character_control_release_all_pins:checked { background: #9d2525; border-color: #ff6b6b; }"
    "QToolButton:disabled { background: #252525; border-color: #3b3b3b; }"
    "QToolButton::menu-indicator { image: none; }"
)

IK_SIZE = 13.0
IK_SMALL_SIZE = 9.0
AUXILIARY_SIZE = IK_SIZE
AUXILIARY_GAP = 7.0
AUXILIARY_DISTANCE = 28.0
AUXILIARY_COLUMNS = 3
CHEST_AUXILIARY_EFFECTOR_IDS = (9, 10)
FORCE_FULL_SIZE_EFFECTOR_IDS = (0, 9, 16, 17, 18, 19)
FK_ENDPOINT_INSET = IK_SIZE * 0.5
FK_HIT_WIDTH = 8.0
BOX_DRAG_THRESHOLD = 5.0
SLIDER_STEPS = 1000
SLIDER_POPUP_SCALE = 0.5
SLIDER_EVALUATION_INTERVAL_MS = 33
EFFECTOR_SLIDER_SPECS = (
    ("IK Blend T", "IK Reach Translation"),
    ("IK Blend R", "IK Reach Rotation"),
    ("IK Pull", "IK Pull"),
)
SELECTION_KEYING_GROUP_NAMES = (
    "CustomFullBodyPickerSelectionTRS",
    "CustomHandPickerSelectionTRS",
)
FK_MODEL_CACHE_REFRESH_SECONDS = 1.0

DEFAULT_CHARACTER_PLOT_SETTINGS = {
    "plot_all_takes": False,
    "use_constant_key_reducer": False,
    "constant_key_reducer_keep_one_key": True,
    "precise_time_discontinuities": True,
    "plot_locked_properties": True,
    "plot_aux_effectors": True,
    "evaluate_deformation": True,
    "rotation_filter": "unroll",
}
ROTATION_FILTER_ITEMS = (
    ("none", "None", "kFBRotationFilterNone"),
    ("gimbal_killer", "Gimbal Killer", "kFBRotationFilterGimbleKiller"),
    ("unroll", "Unroll", "kFBRotationFilterUnroll"),
)
DEFAULT_EXACT_BAKE_SETTINGS = {
    "selected_only": False,
    "per_frame": True,
    "merge_to_base": True,
    "all_takes": False,
}
EXACT_BAKE_TOGGLE_SPECS = (
    ("selected_only", "Exact Bake: Selected Objects Only"),
    ("per_frame", "Exact Bake: Per-Frame Keys (vs Sparse)"),
    ("merge_to_base", "Exact Bake: Merge to Base (Remove Layers)"),
    ("all_takes", "Exact Bake: All Takes"),
)

_TOOL = None
_PICKER_DATA = None
_LAST_UI_KEYING_MODE = None
_CACHED_CHARACTER_CONTROLS_ROOT = None
_LAST_KEYING_MODE_UI_SCAN_AT = 0.0
_FK_MODEL_CACHE = {"control_set": None, "models": {}, "updated_at": 0.0}
_WALK_IN_PLACE_MEMORY_STATE = {}
_WALK_IN_PLACE_ACTIVE_CACHE = {}
_NATIVE_WIDGET = None
_CHARACTER_CONTROLS_WIP_CONTROLLER = None
_UNSET = object()
CHARACTER_CONTROLS_WIP_REFRESH_DEBOUNCE_MS = 45
CHARACTER_CONTROLS_WIP_UNATTACHED_SCAN_COOLDOWN_S = 0.25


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


def find_character_controls_config():
    candidates = []
    try:
        app_path = str(FBSystem().ApplicationPath)
    except Exception:
        app_path = ""
    if app_path:
        bin_dir = app_path if os.path.basename(app_path).lower() == "bin" else os.path.dirname(app_path)
        cc_dir = os.path.join(bin_dir, "system", "CharacterControls")
        for filename in CONFIG_NAMES:
            candidate = os.path.join(cc_dir, filename)
            if candidate not in candidates:
                candidates.append(candidate)

    for filename in CONFIG_NAMES:
        candidate = os.path.join(CHARACTER_CONTROLS_DIR, filename)
        if candidate not in candidates:
            candidates.append(candidate)

    for candidate in candidates:
        if os.path.isfile(candidate):
            return candidate
    raise RuntimeError("Could not find MotionBuilder Character Controls configuration.")


def read_picker_data():
    config_path = find_character_controls_config()
    full_candidate = os.path.join(os.path.dirname(config_path), "CharacterControlsConfigFull.xml")
    if os.path.isfile(full_candidate):
        config_path = full_candidate
    root = ET.parse(config_path).getroot()
    resource_path = root.find("ResourcePath")
    resource_dir_name = resource_path.get("value", "DefaultImages") if resource_path is not None else "DefaultImages"

    view = None
    for candidate in root.findall("View"):
        if candidate.get("resource") == VIEW_RESOURCE:
            view = candidate
            break
    if view is None:
        raise RuntimeError("The FullBody Character Controls view is missing from:\n" + config_path)

    anchors = {}
    for anchor in view.findall("Anchor"):
        try:
            anchors[anchor.get("name")] = (float(anchor.get("x")), float(anchor.get("y")))
        except Exception:
            pass

    items = []
    for element in list(view):
        tag = element.tag
        if tag not in ("Button", "IK", "FK"):
            continue
        try:
            model_id = int(element.get("id"))
        except Exception:
            continue

        if tag == "FK":
            start = anchors.get(element.get("anchor1"))
            end = anchors.get(element.get("anchor2"))
            if start is None or end is None:
                continue
            item = {
                "kind": "fk",
                "id": model_id,
                "start": start,
                "end": end,
            }
        else:
            center = anchors.get(element.get("anchor"))
            if center is None:
                continue
            resource = element.get("resource", "")
            item = {
                "kind": "reference" if tag == "Button" else "ik",
                "id": model_id,
                "center": center,
                "small": "small" in resource.lower() and not (tag == "IK" and model_id in FORCE_FULL_SIZE_EFFECTOR_IDS),
            }

        item["body_part"] = element.get("body_part", "")
        item["tooltip"] = element.get("tooltip", "%s %s" % (tag, model_id))
        if item["kind"] == "fk" and item["tooltip"] == "Spine":
            start_x, start_y = item["start"]
            end_x, end_y = item["end"]
            spine_names = ("Spine", "Spine1", "Spine2")
            for spine_index, spine_name in enumerate(spine_names):
                start_ratio = float(spine_index) / float(len(spine_names))
                end_ratio = float(spine_index + 1) / float(len(spine_names))
                split_item = dict(item)
                split_item["tooltip"] = spine_name
                split_item["start"] = (
                    start_x + (end_x - start_x) * start_ratio,
                    start_y + (end_y - start_y) * start_ratio,
                )
                split_item["end"] = (
                    start_x + (end_x - start_x) * end_ratio,
                    start_y + (end_y - start_y) * end_ratio,
                )
                split_item["start_inset"] = FK_ENDPOINT_INSET if spine_index == 0 else 1.0
                split_item["end_inset"] = FK_ENDPOINT_INSET if spine_index == len(spine_names) - 1 else 1.0
                items.append(split_item)
        else:
            items.append(item)

    head_anchor = anchors.get("ikHead0")
    if head_anchor is not None:
        items.append({
            "kind": "fk",
            "id": 14,
            "start": head_anchor,
            "end": (head_anchor[0], max(4.0, head_anchor[1] - 24.0)),
            "start_inset": FK_ENDPOINT_INSET,
            "end_inset": 1.0,
            "body_part": "Neck",
            "tooltip": "Head",
        })

    # Adjust Toe Base so it sits cleanly along the foot and doesn't overlap the Ankle effector
    for item in items:
        if item.get("tooltip") == "Left Toe Base" and item.get("kind") == "ik":
            item["center"] = (173.0, 367.0)
            item["small"] = True
        elif item.get("tooltip") == "Right Toe Base" and item.get("kind") == "ik":
            item["center"] = (77.0, 367.0)
            item["small"] = True
        elif item.get("tooltip") == "Left Foot" and item.get("kind") == "fk":
            item["end"] = (173.0, 367.0)
        elif item.get("tooltip") == "Right Foot" and item.get("kind") == "fk":
            item["end"] = (77.0, 367.0)
        elif item.get("tooltip") == "Left Toe" and item.get("kind") == "fk":
            item["start"] = (173.0, 367.0)
            item["end"] = (190.0, 370.0)
        elif item.get("tooltip") == "Right Toe" and item.get("kind") == "fk":
            item["start"] = (77.0, 367.0)
            item["end"] = (62.0, 370.0)

    # Ensure Toe Tip effectors are present at the toe ends
    left_toe_end = anchors.get("ikLToeEnd", (190.0, 370.0))
    right_toe_end = anchors.get("ikRToeEnd", (62.0, 370.0))
    if not any(item.get("kind") == "ik" and item.get("tooltip") == "Left Toe Tip" for item in items):
        items.append({
            "kind": "ik",
            "id": 33,
            "center": left_toe_end,
            "small": True,
            "body_part": "LeftFoot",
            "tooltip": "Left Toe Tip",
        })
    if not any(item.get("kind") == "ik" and item.get("tooltip") == "Right Toe Tip" for item in items):
        items.append({
            "kind": "ik",
            "id": 39,
            "center": right_toe_end,
            "small": True,
            "body_part": "RightFoot",
            "tooltip": "Right Toe Tip",
        })

    background_path = os.path.join(os.path.dirname(config_path), resource_dir_name, VIEW_RESOURCE + ".png")
    return {
        "config_path": config_path,
        "background_path": background_path,
        "items": items,
    }


def picker_data():
    global _PICKER_DATA
    if _PICKER_DATA is None:
        _PICKER_DATA = read_picker_data()
    return _PICKER_DATA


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


def effector_id_from_int(value):
    try:
        return FBEffectorId(value)
    except Exception:
        return value


def effector_set_id_from_int(value):
    try:
        return FBEffectorSetID(value)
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


def auxiliary_model_is_pivot(model):
    if model is None:
        return False
    try:
        ik_sync = model.PropertyList.Find("IKSync", False)
    except Exception:
        ik_sync = None
    try:
        draw_link = model.PropertyList.Find("DrawLink", False)
    except Exception:
        draw_link = None
    try:
        return bool(ik_sync is not None and draw_link is not None and ik_sync.Data and draw_link.Data)
    except Exception:
        return False


def auxiliary_models_for_effector(character, effector_id):
    result = []
    if character is None:
        return result
    for numeric_set_id, set_id in auxiliary_effector_set_ids():
        try:
            model = character.GetEffectorModel(effector_id, set_id)
        except Exception:
            model = None
        if model is not None:
            result.append((numeric_set_id, model, auxiliary_model_is_pivot(model)))
    return result


def all_auxiliary_models(character):
    result = []
    seen = set()
    for item in picker_data()["items"]:
        if item.get("kind") != "ik":
            continue
        try:
            numeric_id = int(item.get("id"))
        except Exception:
            continue
        if numeric_id in seen:
            continue
        seen.add(numeric_id)
        for _set_id, model, _pivot in auxiliary_models_for_effector(
            character, effector_id_from_int(numeric_id)
        ):
            result.append(model)
    return unique_models(result)


def normalized_fk_name(value):
    return "".join(character.lower() for character in str(value or "") if character.isalnum())


def expected_control_set_fk_names(tooltip):
    compact = "".join(str(tooltip or "").split())
    candidates = [compact]
    for side in ("Left", "Right"):
        if not compact.startswith(side):
            continue
        part = compact[len(side):]
        if part in ("Toe", "ToeBase", "Foot", "ToeEnd"):
            candidates.extend([side + "ToeBase", side + "Toe", side + "Foot", side + "ToeEnd"])
        elif part == "Collar":
            candidates.append(side + "Shoulder")
        elif part.startswith(("InHand", "InThumb", "InIndex", "InMiddle", "InRing", "InPinky", "InExtra")):
            finger = part.replace("InHand", "").replace("In", "")
            if finger == "Extra":
                finger = "ExtraFinger"
            candidates.extend([
                side + "InHand" + finger,
                side + "In" + finger,
                side + "HandIn" + finger,
                side + finger + "In",
            ])
        elif part.startswith(("Thumb", "Index", "Middle", "Ring", "Pinky", "Extra")):
            finger = part
            if finger.startswith("Extra"):
                finger = "ExtraFinger" + finger[len("Extra"):]
            candidates.append(side + "Hand" + finger)
            candidates.append(side + finger)
            if finger and finger[-1] in "1234":
                mapped_letter = {"1": "A", "2": "B", "3": "C", "4": "D"}[finger[-1]]
                base_finger = finger[:-1]
                candidates.append(side + "Hand" + base_finger + mapped_letter)
                candidates.append(side + base_finger + mapped_letter)
            elif finger and finger[-1] in "ABCD":
                mapped_num = {"A": "1", "B": "2", "C": "3", "D": "4"}[finger[-1]]
                base_finger = finger[:-1]
                candidates.append(side + "Hand" + base_finger + mapped_num)
                candidates.append(side + base_finger + mapped_num)
        break
    return [normalized_fk_name(candidate) for candidate in candidates]


def hand_fk_body_node_id(tooltip):
    compact = "".join(str(tooltip or "").split())
    side = next((value for value in ("Left", "Right") if compact.startswith(value)), None)
    if side is None:
        return None
    part = compact[len(side):]
    if part in ("Hand", "Wrist"):
        enum_name = "kFB%sWristNodeId" % side
    else:
        in_finger = False
        if part.startswith("InHand"):
            part = part[6:]
            suffix = "In"
            in_finger = True
        elif part.startswith("In") and any(part[2:].startswith(name) for name in ("Thumb", "Index", "Middle", "Ring", "Pinky", "Extra")):
            part = part[2:]
            suffix = "In"
            in_finger = True
        elif part.endswith("In") and any(part.startswith(name) for name in ("Thumb", "Index", "Middle", "Ring", "Pinky", "Extra")):
            part = part[:-2]
            suffix = "In"
            in_finger = True

        if not in_finger:
            if not part:
                return None
            if part.startswith("Hand"):
                part = part[4:]

            finger_name = None
            for name in ("ExtraFinger", "Extra", "Thumb", "Index", "Middle", "Ring", "Pinky"):
                if part.startswith(name):
                    finger_name = name
                    break

            if not finger_name:
                return None

            remainder = part[len(finger_name):]
            if finger_name == "Extra":
                finger_name = "ExtraFinger"
            part = finger_name

            rem_upper = remainder.upper()
            if rem_upper in ("FINGERTIP", "TIP", "3", "C"):
                suffix = "C"
            elif rem_upper in ("4", "D"):
                suffix = "D"
            elif rem_upper in ("2", "B"):
                suffix = "B"
            elif rem_upper in ("1", "A", ""):
                suffix = "A"
            elif rem_upper == "IN":
                suffix = "In"
            else:
                suffix = "A"

        if part.startswith("Hand"):
            part = part[4:]
        if part == "Extra":
            part = "ExtraFinger"
        if part not in ("Thumb", "Index", "Middle", "Ring", "Pinky", "ExtraFinger"):
            return None
        enum_name = "kFB%s%s%sNodeId" % (side, part, suffix)
    try:
        return getattr(FBBodyNodeId, enum_name)
    except Exception:
        return None


def get_hand_fk_ctrl_rig_model(character, item):
    if character is None or item is None or item.get("kind") != "fk":
        return None
    node_id = hand_fk_body_node_id(item.get("tooltip"))
    if node_id is None:
        return None
    for method_name in ("GetCtrlRigModel", "GetModel", "GetGoalModel"):
        try:
            method = getattr(character, method_name)
            model = method(node_id)
            if model is not None:
                return model
        except Exception:
            pass
    return None


def toe_fk_body_node_id(tooltip):
    compact = "".join(str(tooltip or "").split())
    side = next((value for value in ("Left", "Right") if compact.startswith(value)), None)
    if side is None:
        return None
    part = compact[len(side):]
    if part in ("Toe", "ToeBase", "Foot", "Toe1", "ToeA", "ToeEnd", "ToeTip"):
        enum_name = "kFB%sFootNodeId" % side
        try:
            return getattr(FBBodyNodeId, enum_name)
        except Exception:
            return None

    in_toe = False
    if part.startswith("In") and not part.startswith(("Index", "InHand")):
        part = part[2:]
        in_toe = True
    elif part.startswith("FootIn"):
        part = part[6:]
        in_toe = True

    toe_name_map = {
        "BigToe": "Thumb",
        "ThumbToe": "Thumb",
        "IndexToe": "Index",
        "MiddleToe": "Middle",
        "RingToe": "Ring",
        "PinkyToe": "Pinky",
        "ExtraToe": "ExtraFootFinger",
        "Thumb": "Thumb",
        "Index": "Index",
        "Middle": "Middle",
        "Ring": "Ring",
        "Pinky": "Pinky",
        "Extra": "ExtraFootFinger",
    }
    for prefix, target in toe_name_map.items():
        if part.startswith(prefix) or part.startswith("Foot" + prefix):
            sub = part[4:] if part.startswith("Foot") else part
            sub = sub[len(prefix):]
            if in_toe or "In" in sub:
                suffix = "In"
            else:
                last_char = sub[-1].upper() if sub else "A"
                if last_char in "1234ABCD":
                    suffix = {"1": "A", "2": "B", "3": "C", "4": "D", "A": "A", "B": "B", "C": "C", "D": "D"}[last_char]
                else:
                    suffix = "A"
            if target == "ExtraFootFinger":
                enum_name = "kFB%sExtraFootFinger%sNodeId" % (side, suffix)
            else:
                enum_name = "kFB%sFoot%s%sNodeId" % (side, target, suffix)
            try:
                return getattr(FBBodyNodeId, enum_name)
            except Exception:
                pass
    return None


def get_toe_fk_ctrl_rig_model(character, item):
    if character is None or item is None or item.get("kind") != "fk":
        return None
    node_id = toe_fk_body_node_id(item.get("tooltip"))
    if node_id is None:
        return None
    for method_name in ("GetCtrlRigModel", "GetModel", "GetGoalModel"):
        try:
            method = getattr(character, method_name)
            model = method(node_id)
            if model is not None:
                return model
        except Exception:
            pass
    return None


def neck_fk_body_node_id(tooltip):
    if tooltip not in ("Neck", "Neck1", "Neck2"):
        return None
    try:
        return getattr(FBBodyNodeId, "kFB%sNodeId" % tooltip)
    except Exception:
        return None


def get_neck_fk_ctrl_rig_model(character, item):
    if character is None or item is None or item.get("kind") != "fk":
        return None
    node_id = neck_fk_body_node_id(item.get("tooltip"))
    if node_id is None:
        return None
    for method_name in ("GetCtrlRigModel", "GetModel", "GetGoalModel"):
        try:
            method = getattr(character, method_name)
            model = method(node_id)
            if model is not None:
                return model
        except Exception:
            pass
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

    # The Python binding only exposes the active-only GetCurrentControlSet()
    # overload. Native Character Controls can still find an existing inactive
    # rig, so recover it through the persistent FBPlug connection instead.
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

    try:
        control_sets = list(FBSystem().Scene.ControlSets)
    except Exception:
        control_sets = []
    for candidate in control_sets:
        try:
            destination_count = int(candidate.GetDstCount())
        except Exception:
            destination_count = 0
        for index in range(destination_count):
            try:
                destination = candidate.GetDst(index)
            except Exception:
                continue
            if same_component(destination, character):
                return candidate

    # A disconnected rig can still remain in a simple one-character scene.
    try:
        characters = list(FBSystem().Scene.Characters)
    except Exception:
        characters = []
    if len(characters) == 1 and len(control_sets) == 1:
        return control_sets[0]
    return None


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


def scene_characters():
    try:
        return [character for character in FBSystem().Scene.Characters]
    except Exception:
        return []


def scene_actors():
    try:
        return [actor for actor in FBSystem().Scene.Actors]
    except Exception:
        return []


def character_source_state(character):
    if character is None:
        return "none", None
    try:
        if not bool(character.ActiveInput):
            return "none", None
    except Exception:
        return "none", None
    try:
        input_character = character.InputCharacter
    except Exception:
        input_character = None
    if input_character is not None:
        return "character", input_character
    try:
        input_actor = character.InputActor
    except Exception:
        input_actor = None
    if input_actor is not None:
        return "actor", input_actor
    try:
        if character.InputType == FBCharacterInputType.kFBCharacterInputStance:
            return "stance", None
    except Exception:
        pass
    control_set = get_current_control_set(character)
    if control_set is not None:
        return "control_rig", control_set
    return "none", None


def source_options_for_character(character):
    options = [
        ("None", "none", None),
        ("Stance", "stance", None),
    ]
    control_set = get_current_control_set(character)
    if control_set is not None:
        options.append(("Control Rig", "control_rig", control_set))
    for candidate in scene_characters():
        if same_component(candidate, character):
            continue
        options.append((component_name(candidate), "character", candidate))
    for actor in scene_actors():
        options.append((component_name(actor), "actor", actor))
    return options


def apply_character_source(character, source_kind, source_component=None):
    if character is None:
        return
    try:
        FBApplication().CurrentCharacter = character
    except Exception:
        pass
    try:
        character.ActiveInput = False
    except Exception:
        pass

    if source_kind == "none":
        evaluate_scene()
        return

    if source_kind == "character":
        character.InputCharacter = source_component
        character.InputType = FBCharacterInputType.kFBCharacterInputCharacter
    elif source_kind == "actor":
        character.InputActor = source_component
        character.InputType = FBCharacterInputType.kFBCharacterInputActor
    elif source_kind == "stance":
        try:
            character.InputCharacter = None
        except Exception:
            pass
        try:
            character.InputActor = None
        except Exception:
            pass
        character.InputType = FBCharacterInputType.kFBCharacterInputStance
    elif source_kind == "control_rig":
        control_set = source_component or get_current_control_set(character)
        if control_set is None:
            raise RuntimeError("No existing control rig is connected to this character.")
        # Reconnect explicitly: merely enabling ActiveInput does not restore an
        # inactive rig on every MotionBuilder session/configuration.
        character.ConnectControlRig(control_set, False, False)
        try:
            character.InputCharacter = None
        except Exception:
            pass
        try:
            character.InputActor = None
        except Exception:
            pass
        # The native Character Controls source uses Marker Set input while the
        # connected ControlSet supplies the actual rig controls.
        try:
            character.InputType = FBCharacterInputType.kFBCharacterInputMarkerSet
        except Exception:
            pass
    else:
        return

    character.ActiveInput = True
    evaluate_scene()


def get_control_set_fk_models(control_set):
    global _FK_MODEL_CACHE
    if control_set is None:
        return {}
    now = time.monotonic()
    cache_age = now - float(_FK_MODEL_CACHE.get("updated_at", 0.0))
    if (
        _FK_MODEL_CACHE.get("control_set") is control_set
        and cache_age < FK_MODEL_CACHE_REFRESH_SECONDS
    ):
        return _FK_MODEL_CACHE.get("models", {})

    models = {}
    for index in range(256):
        try:
            fk_name = control_set.GetFKName(index)
        except Exception:
            fk_name = ""
        try:
            model = control_set.GetFKModel(index)
        except Exception:
            model = None
        if fk_name and model is not None:
            models[normalized_fk_name(fk_name)] = model

    _FK_MODEL_CACHE = {
        "control_set": control_set,
        "models": models,
        "updated_at": now,
    }
    return models


def get_character_toe_effector_model(character, effector_id_or_int):
    if character is None:
        return None
    eff_id = effector_id_from_int(effector_id_or_int)
    try:
        model = character.GetEffectorModel(eff_id, FBEffectorSetID.FBEffectorSetDefault)
        if model is not None:
            return model
    except Exception:
        pass
    try:
        model = character.GetEffectorModel(eff_id)
        if model is not None:
            return model
    except Exception:
        pass
    for pivot_index in (0, 1, 2):
        try:
            model = character.GetIKEffectorModel(eff_id, pivot_index)
            if model is not None:
                return model
        except Exception:
            pass
    return None


def get_fk_model_for_item(character, item):
    # Hand/finger, toe, and adaptive neck controls can be added to the control rig
    # after the control set object was first cached. Query their FBBodyNodeId
    # directly on every lookup so late-created mapped controls appear at once.
    direct_model = get_hand_fk_ctrl_rig_model(character, item)
    if direct_model is None:
        direct_model = get_toe_fk_ctrl_rig_model(character, item)
    if direct_model is None:
        direct_model = get_neck_fk_ctrl_rig_model(character, item)
    if direct_model is not None:
        return direct_model
    control_set = get_current_control_set(character)
    models = get_control_set_fk_models(control_set)
    for expected_name in expected_control_set_fk_names(item.get("tooltip")):
        model = models.get(expected_name)
        if model is not None:
            return model
    return None


def get_model_for_item(character, item):
    if character is None or item is None:
        return None

    kind = item.get("kind")
    model_id = item.get("id")
    if kind == "reference":
        control_set = get_current_control_set(character)
        if control_set is None:
            return None
        try:
            return control_set.GetReferenceModel()
        except Exception:
            return None

    if kind == "fk":
        return get_fk_model_for_item(character, item)

    if kind in ("aux_effector", "aux_pivot"):
        try:
            effector_id = effector_id_from_int(int(model_id))
            set_id = effector_set_id_from_int(int(item.get("effector_set_id")))
            model = character.GetEffectorModel(effector_id, set_id)
            if model is not None:
                return model
        except Exception:
            pass
        return None

    try:
        numeric_id = int(model_id)
    except Exception:
        numeric_id = -1

    candidate_ids = []
    if numeric_id >= 0:
        candidate_ids.append(numeric_id)

    # Toe tips (33 Left, 39 Right) and Toe base (11 Left, 12 Right)
    if numeric_id in (33, 37, 32):
        candidate_ids.extend([33, 37, 32, 11])
    elif numeric_id in (39, 43, 38):
        candidate_ids.extend([39, 43, 38, 12])
    elif numeric_id == 11:
        candidate_ids.extend([11, 33, 37, 32])
    elif numeric_id == 12:
        candidate_ids.extend([12, 39, 43, 38])

    for cid in candidate_ids:
        eff_id = effector_id_from_int(cid)
        try:
            model = character.GetEffectorModel(eff_id, FBEffectorSetID.FBEffectorSetDefault)
            if model is not None:
                return model
        except Exception:
            pass
        try:
            model = character.GetEffectorModel(eff_id)
            if model is not None:
                return model
        except Exception:
            pass
        for pivot_index in (0, 1, 2):
            try:
                model = character.GetIKEffectorModel(eff_id, pivot_index)
                if model is not None:
                    return model
            except Exception:
                pass

    # Fallback for Toe effectors: if no IK effector exists on rig, check toe bone on character
    if numeric_id in (11, 12, 32, 33, 34, 35, 36, 37, 38, 39, 40, 41, 42, 43) or "toe" in item.get("tooltip", "").lower():
        node_id = toe_fk_body_node_id(item.get("tooltip"))
        if node_id is None:
            side = "Left" if numeric_id in (11, 32, 33, 34, 35, 36, 37) or "left" in item.get("tooltip", "").lower() else "Right"
            try:
                node_id = getattr(FBBodyNodeId, "kFB%sFootNodeId" % side)
            except Exception:
                node_id = None
        if node_id is not None:
            for method_name in ("GetCtrlRigModel", "GetModel", "GetGoalModel"):
                try:
                    model = getattr(character, method_name)(node_id)
                    if model is not None:
                        return model
                except Exception:
                    pass

    # Fallback for Finger tip effectors (20..31): if no IK effector exists on rig,
    # resolve to the fingertip FK/skeleton model so fingertip circles remain visible and selectable
    if 20 <= numeric_id <= 31 or "fingertip" in item.get("tooltip", "").lower():
        node_id = hand_fk_body_node_id(item.get("tooltip"))
        if node_id is not None:
            for method_name in ("GetCtrlRigModel", "GetModel", "GetGoalModel"):
                try:
                    model = getattr(character, method_name)(node_id)
                    if model is not None:
                        return model
                except Exception:
                    pass

    return None


def split_fk_item(item, names):
    start_x, start_y = item["start"]
    end_x, end_y = item["end"]
    result = []
    count = len(names)
    for index, name in enumerate(names):
        start_ratio = float(index) / float(count)
        end_ratio = float(index + 1) / float(count)
        split_item = dict(item)
        split_item["tooltip"] = name
        split_item["start"] = (
            start_x + (end_x - start_x) * start_ratio,
            start_y + (end_y - start_y) * start_ratio,
        )
        split_item["end"] = (
            start_x + (end_x - start_x) * end_ratio,
            start_y + (end_y - start_y) * end_ratio,
        )
        split_item["start_inset"] = FK_ENDPOINT_INSET if index == 0 else 1.0
        split_item["end_inset"] = FK_ENDPOINT_INSET if index == count - 1 else 1.0
        result.append(split_item)
    return result


def picker_items_for_character(character):
    base_items = list(picker_data()["items"])
    if character is None:
        return base_items

    # 1. Neck adaptation
    neck_item = next(
        (
            item for item in base_items
            if item.get("kind") == "fk" and item.get("tooltip") == "Neck"
        ),
        None,
    )
    if neck_item is not None:
        neck_names = ["Neck"]
        for name in ("Neck1", "Neck2"):
            candidate = dict(neck_item)
            candidate["tooltip"] = name
            if get_model_for_item(character, candidate) is not None:
                neck_names.append(name)
        if len(neck_names) > 1:
            split_items = split_fk_item(neck_item, neck_names)
            adapted = []
            for item in base_items:
                if item is neck_item:
                    adapted.extend(split_items)
                else:
                    adapted.append(item)
            base_items = adapted

    # 2. Individual Toe Effectors adaptation (if character has separate toe effectors)
    has_left_multi_toe = (
        get_character_toe_effector_model(character, 34) is not None
        or get_character_toe_effector_model(character, 37) is not None
    )
    if has_left_multi_toe:
        left_specs = (
            (37, (192.0, 363.0), "Left Big Toe Tip"),
            (33, (195.0, 367.0), "Left Index Toe Tip"),
            (34, (193.0, 371.0), "Left Middle Toe Tip"),
            (35, (189.0, 374.0), "Left Ring Toe Tip"),
            (36, (184.0, 376.0), "Left Pinky Toe Tip"),
        )
        adapted = []
        for item in base_items:
            if item.get("kind") == "ik" and item.get("tooltip") == "Left Toe Tip":
                for tid, tpos, ttip in left_specs:
                    adapted.append({
                        "kind": "ik",
                        "id": tid,
                        "center": tpos,
                        "small": True,
                        "body_part": "LeftFoot",
                        "tooltip": ttip,
                    })
            else:
                adapted.append(item)
        base_items = adapted

    has_right_multi_toe = (
        get_character_toe_effector_model(character, 40) is not None
        or get_character_toe_effector_model(character, 43) is not None
    )
    if has_right_multi_toe:
        right_specs = (
            (43, (58.0, 363.0), "Right Big Toe Tip"),
            (39, (55.0, 367.0), "Right Index Toe Tip"),
            (40, (57.0, 371.0), "Right Middle Toe Tip"),
            (41, (61.0, 374.0), "Right Ring Toe Tip"),
            (42, (66.0, 376.0), "Right Pinky Toe Tip"),
        )
        adapted = []
        for item in base_items:
            if item.get("kind") == "ik" and item.get("tooltip") == "Right Toe Tip":
                for tid, tpos, ttip in right_specs:
                    adapted.append({
                        "kind": "ik",
                        "id": tid,
                        "center": tpos,
                        "small": True,
                        "body_part": "RightFoot",
                        "tooltip": ttip,
                    })
            else:
                adapted.append(item)
        base_items = adapted

    return base_items


def is_model_selected(model):
    try:
        return model is not None and bool(model.Selected)
    except Exception:
        return False


def model_identity(model):
    return component_name(model)


def unique_models(models):
    result = []
    seen = set()
    for model in models:
        if model is None:
            continue
        identity = model_identity(model)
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


def character_controls_dock_widgets():
    try:
        widgets = list(QtWidgets.QApplication.instance().allWidgets())
    except Exception:
        return []
    result = []
    for widget in widgets:
        try:
            if not isinstance(widget, QtWidgets.QDockWidget):
                continue
            text = (widget.windowTitle() + " " + widget.objectName()).lower()
            if "character controls" in text or "charactercontrols" in text:
                result.append(widget)
        except Exception:
            pass
    return result


def qobject_identity(obj):
    try:
        return int(getCppPointer(obj)[0])
    except Exception:
        return id(obj)


def capture_character_controls_visibility():
    return {
        qobject_identity(dock): bool(dock.isVisible())
        for dock in character_controls_dock_widgets()
    }


def restore_character_controls_visibility(visibility):
    created_dock = False
    for dock in character_controls_dock_widgets():
        identity = qobject_identity(dock)
        was_visible = bool(visibility.get(identity, False))
        if identity not in visibility:
            created_dock = True
        if was_visible:
            continue
        try:
            dock.hide()
            dock.setVisible(False)
        except Exception:
            pass
    if created_dock:
        # The first SDK selection of a control-rig model creates and shows the
        # native Character Controls dock synchronously.  Re-apply the saved
        # picker docking relation after that newly-created dock is hidden.
        try:
            QtCore.QTimer.singleShot(0, restore_picker_dock_layout)
        except Exception:
            pass


def clear_model_selection():
    models = FBModelList()
    FBGetSelectedModels(models, None, True, False)
    for model in models:
        try:
            model.Selected = False
        except Exception:
            pass


def make_model_last_selected(model):
    if model is None:
        return
    try:
        model.Transformable = True
    except Exception:
        pass
    try:
        FBSetLastSelectedModel(model)
        return
    except Exception:
        pass
    # FBSetLastSelectedModel already selects the model and moves the Viewer
    # manipulator to it. HardSelect is only a compatibility fallback; calling
    # both can make MotionBuilder synchronously refresh Character Controls.
    try:
        model.HardSelect()
    except Exception:
        pass


def component_matches_name(component, target_name):
    name = component_name(component)
    return name == target_name or name.endswith("::" + target_name)


def remove_custom_selection_keying_groups():
    groups = []
    try:
        for component in FBSystem().Scene.Components:
            if any(component_matches_name(component, name) for name in SELECTION_KEYING_GROUP_NAMES):
                groups.append(component)
    except Exception:
        groups = []
    for group in groups:
        try:
            group.SetActive(False)
        except Exception:
            pass
        try:
            group.ClearAllItems()
        except Exception:
            pass
        try:
            group.FBDelete()
        except Exception:
            pass


def keying_mode_candidates():
    result = []
    for name in (
        "kFBCharacterKeyingFullBody",
        "kFBCharacterKeyingFullBodyNoPull",
        "kFBCharacterKeyingBodyPart",
        "kFBCharacterKeyingSelection",
    ):
        try:
            result.append(getattr(FBCharacterKeyingMode, name))
        except Exception:
            pass
    return result


def is_full_body_mode(mode):
    for name in ("kFBCharacterKeyingFullBody", "kFBCharacterKeyingFullBodyNoPull"):
        try:
            if mode == getattr(FBCharacterKeyingMode, name):
                return True
        except Exception:
            pass
    return False


def normalize_keying_mode(mode):
    if is_full_body_mode(mode):
        return mode
    for name in ("kFBCharacterKeyingBodyPart", "kFBCharacterKeyingSelection"):
        try:
            value = getattr(FBCharacterKeyingMode, name)
            if mode == value:
                return value
        except Exception:
            pass
    return None


def qt_key_from_keyboard_token(token):
    token = str(token or "").strip().upper()
    aliases = {
        "INS": "INSERT",
        "DEL": "DELETE",
        "BKSP": "BACKSPACE",
        "ESC": "ESCAPE",
        "PGUP": "PAGEUP",
        "PGDN": "PAGEDOWN",
    }
    token = aliases.get(token, token)
    try:
        return getattr(QtCore.Qt, "Key_" + token)
    except Exception:
        return None


def qt_modifiers_from_keyboard_token(token):
    modifiers = QtCore.Qt.NoModifier
    parts = str(token or "").upper().replace("+", " ").replace("|", " ").split()
    modifier_names = {
        "SHFT": QtCore.Qt.ShiftModifier,
        "SHIFT": QtCore.Qt.ShiftModifier,
        "CTRL": QtCore.Qt.ControlModifier,
        "CONTROL": QtCore.Qt.ControlModifier,
        "ALT": QtCore.Qt.AltModifier,
        "META": QtCore.Qt.MetaModifier,
    }
    for part in parts:
        if part == "NONE":
            continue
        modifier = modifier_names.get(part)
        if modifier is not None:
            modifiers |= modifier
    return modifiers


def configured_character_shortcuts(action_modes, fallback_bindings):
    config_root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    keyboard_dir = os.path.join(config_root, "Keyboard")
    paths = []
    try:
        paths = [
            os.path.join(keyboard_dir, filename)
            for filename in os.listdir(keyboard_dir)
            if filename.lower().endswith(".txt")
        ]
    except Exception:
        paths = []
    paths.sort(key=lambda path: (os.path.basename(path).lower() != "blender.txt", path.lower()))

    bindings = {}
    for path in paths:
        try:
            with open(path, "r", encoding="utf-8-sig") as stream:
                lines = stream.readlines()
        except Exception:
            continue
        for line in lines:
            if "=" not in line:
                continue
            action_name, value = [part.strip() for part in line.split("=", 1)]
            enum_name = action_modes.get(action_name)
            if enum_name is None or "{" not in value or "}" not in value:
                continue
            binding = value.split("{", 1)[1].split("}", 1)[0].strip()
            if ":" not in binding:
                continue
            modifier_token, key_event_token = binding.split(":", 1)
            key_parts = key_event_token.split("*", 1)
            if len(key_parts) > 1 and key_parts[1].strip().upper() != "DN":
                continue
            key = qt_key_from_keyboard_token(key_parts[0])
            if key is None:
                continue
            bindings[(key, qt_modifiers_from_keyboard_token(modifier_token))] = enum_name
        if bindings:
            break

    return bindings or dict(fallback_bindings)


def configured_character_keying_shortcuts():
    return configured_character_shortcuts(
        {
            "action.tool.character.full_body": "kFBCharacterKeyingFullBody",
            "action.tool.character.body_parts": "kFBCharacterKeyingBodyPart",
            "action.tool.character.selection": "kFBCharacterKeyingSelection",
        },
        {
            (QtCore.Qt.Key_1, QtCore.Qt.NoModifier): "kFBCharacterKeyingFullBody",
            (QtCore.Qt.Key_2, QtCore.Qt.NoModifier): "kFBCharacterKeyingBodyPart",
            (QtCore.Qt.Key_3, QtCore.Qt.NoModifier): "kFBCharacterKeyingSelection",
        },
    )


def configured_character_key_insert_shortcuts():
    return configured_character_shortcuts(
        {
            "action.tool.character.full_body_key": "kFBCharacterKeyingFullBody",
            "action.tool.character.body_parts_key": "kFBCharacterKeyingBodyPart",
            "action.tool.character.selection_key": "kFBCharacterKeyingSelection",
        },
        {
            (QtCore.Qt.Key_1, QtCore.Qt.ShiftModifier): "kFBCharacterKeyingFullBody",
            (QtCore.Qt.Key_2, QtCore.Qt.ShiftModifier): "kFBCharacterKeyingBodyPart",
            (QtCore.Qt.Key_3, QtCore.Qt.ShiftModifier): "kFBCharacterKeyingSelection",
        },
    )


def qt_text_parts(obj):
    result = []
    for attr_name in ("text", "toolTip", "statusTip", "whatsThis", "accessibleName", "objectName", "windowTitle"):
        try:
            attr = getattr(obj, attr_name)
            value = attr() if callable(attr) else attr
        except Exception:
            value = None
        if value:
            result.append(str(value))
    return result


def keying_mode_matches_text(text, mode):
    text = text.lower()
    if is_full_body_mode(mode):
        return "full body" in text or "fullbody" in text
    try:
        if mode == FBCharacterKeyingMode.kFBCharacterKeyingBodyPart:
            return "body part" in text or "bodypart" in text
    except Exception:
        pass
    try:
        if mode == FBCharacterKeyingMode.kFBCharacterKeyingSelection:
            return "selection" in text and "selected properties" not in text
    except Exception:
        pass
    return False


def _is_character_controls_panel_widget(widget):
    text = " ".join(qt_text_parts(widget)).lower()
    if "custom full body bone picker" in text or "customfullbodybonepicker" in text:
        return False
    return (
        "character controls" in text
        or "charactercontrols" in text
        or "ktcharactertab" in text
    )


def _find_character_controls_panel(app):
    global _CACHED_CHARACTER_CONTROLS_ROOT, _LAST_KEYING_MODE_UI_SCAN_AT
    cached = _CACHED_CHARACTER_CONTROLS_ROOT
    if _valid_qt_widget(cached):
        try:
            if cached.isVisible() and _is_character_controls_panel_widget(cached):
                return cached
        except Exception:
            pass
        _CACHED_CHARACTER_CONTROLS_ROOT = None

    now = time.monotonic()
    if now - _LAST_KEYING_MODE_UI_SCAN_AT < 1.0:
        return None
    _LAST_KEYING_MODE_UI_SCAN_AT = now

    try:
        top_levels = tuple(app.topLevelWidgets())
    except Exception:
        return None
    for top_level in top_levels:
        if not _valid_qt_widget(top_level):
            continue
        try:
            if not top_level.isVisible():
                continue
        except Exception:
            continue
        if _is_character_controls_panel_widget(top_level):
            _CACHED_CHARACTER_CONTROLS_ROOT = top_level
            return top_level
        try:
            children = tuple(top_level.findChildren(QtWidgets.QWidget))
        except Exception:
            children = ()
        for child in children:
            try:
                if child.isVisible() and _is_character_controls_panel_widget(child):
                    _CACHED_CHARACTER_CONTROLS_ROOT = child
                    return child
            except Exception:
                continue
    return None


def read_keying_mode_from_ui():
    try:
        app = QtWidgets.QApplication.instance()
    except Exception:
        return None
    if app is None:
        return None

    panel = _find_character_controls_panel(app)
    if panel is not None:
        try:
            buttons = tuple(panel.findChildren(QtWidgets.QAbstractButton))
        except Exception:
            buttons = ()
        for widget in buttons:
            try:
                if not widget.isChecked():
                    continue
            except Exception:
                continue
            own_text = " ".join(qt_text_parts(widget)).lower()
            for mode in keying_mode_candidates():
                if keying_mode_matches_text(own_text, mode):
                    return normalize_keying_mode(mode)
        return None

    # Only fall back to allWidgets when topLevelWidgets() is unavailable on mocks.
    if not hasattr(app, "topLevelWidgets"):
        try:
            widgets = list(app.allWidgets())
        except Exception:
            return None
        for widget in widgets:
            try:
                if not isinstance(widget, QtWidgets.QAbstractButton) or not widget.isChecked():
                    continue
            except Exception:
                continue
            own_text = " ".join(qt_text_parts(widget)).lower()
            ancestor_parts = []
            current = widget
            for _index in range(32):
                if current is None:
                    break
                ancestor_parts.extend(qt_text_parts(current))
                try:
                    current = current.parentWidget()
                except Exception:
                    current = None
            ancestor_text = " ".join(ancestor_parts).lower()
            if "character controls" not in ancestor_text and "charactercontrols" not in ancestor_text:
                continue
            for mode in keying_mode_candidates():
                if keying_mode_matches_text(own_text, mode):
                    return normalize_keying_mode(mode)
    return None


def read_global_character_keying_mode():
    try:
        return FBGetCharactersKeyingMode()
    except Exception:
        return None


def read_character_keying_mode(character=None):
    try:
        current_character = FBApplication().CurrentCharacter
    except Exception:
        current_character = None

    for candidate in (current_character, character):
        if candidate is None:
            continue
        try:
            return candidate.KeyingMode
        except Exception:
            pass

    return None


def get_character_controls_keying_mode(character):
    global _LAST_UI_KEYING_MODE
    ui_mode = normalize_keying_mode(read_keying_mode_from_ui())
    if ui_mode is not None:
        _LAST_UI_KEYING_MODE = ui_mode
        return ui_mode

    char_mode = normalize_keying_mode(read_character_keying_mode(character))
    if char_mode is not None:
        _LAST_UI_KEYING_MODE = char_mode
        return char_mode

    global_mode = normalize_keying_mode(read_global_character_keying_mode())
    if global_mode is not None:
        _LAST_UI_KEYING_MODE = global_mode
        return global_mode

    if _LAST_UI_KEYING_MODE is not None:
        return _LAST_UI_KEYING_MODE

    return None


def restore_character_controls_keying_mode(character, mode):
    global _LAST_UI_KEYING_MODE
    if character is None or mode is None:
        return
    remove_custom_selection_keying_groups()
    try:
        FBApplication().CurrentCharacter = character
    except Exception:
        pass
    try:
        current_val = getattr(character, "KeyingMode", None)
        if current_val == mode:
            alt_mode = (
                FBCharacterKeyingMode.kFBCharacterKeyingBodyPart
                if mode == FBCharacterKeyingMode.kFBCharacterKeyingFullBody
                else FBCharacterKeyingMode.kFBCharacterKeyingFullBody
            )
            character.KeyingMode = alt_mode
        character.KeyingMode = mode
        _LAST_UI_KEYING_MODE = mode
    except Exception:
        try:
            character.KeyingMode = mode
            _LAST_UI_KEYING_MODE = mode
        except Exception:
            pass


def select_models(character, models, additive=False):
    if character is None:
        return False
    unique = unique_models(models)
    if not unique:
        return False
    keying_mode = get_character_controls_keying_mode(character)
    if keying_mode is None:
        keying_mode = normalize_keying_mode(read_character_keying_mode(character))
    if keying_mode is None:
        try:
            keying_mode = FBCharacterKeyingMode.kFBCharacterKeyingFullBody
        except Exception:
            pass
    character_controls_visibility = capture_character_controls_visibility()
    try:
        if not additive:
            clear_model_selection()
        for model in unique:
            try:
                model.Transformable = True
            except Exception:
                pass
            try:
                model.Selected = True
            except Exception:
                pass
        make_model_last_selected(unique[-1])
        evaluate_scene()
        restore_character_controls_keying_mode(character, keying_mode)
    finally:
        restore_character_controls_visibility(character_controls_visibility)
    return True


def select_items(items, additive=False):
    character = get_current_character()
    if character is None:
        return
    models = unique_models([get_model_for_item(character, item) for item in items])
    if not models:
        return
    keying_mode = get_character_controls_keying_mode(character)
    if keying_mode is None:
        keying_mode = normalize_keying_mode(read_character_keying_mode(character))
    if keying_mode is None:
        try:
            keying_mode = FBCharacterKeyingMode.kFBCharacterKeyingFullBody
        except Exception:
            pass
    character_controls_visibility = capture_character_controls_visibility()
    try:
        if not additive:
            clear_model_selection()
        for model in models:
            try:
                model.Transformable = True
            except Exception:
                pass
            try:
                model.Selected = True
            except Exception:
                pass
        make_model_last_selected(models[-1])
        evaluate_scene()
        restore_character_controls_keying_mode(character, keying_mode)
    finally:
        restore_character_controls_visibility(character_controls_visibility)


def select_item(item, additive=False):
    character = get_current_character()
    if character is None:
        return
    model = get_model_for_item(character, item)
    if model is None:
        return
    keying_mode = get_character_controls_keying_mode(character)
    if keying_mode is None:
        keying_mode = normalize_keying_mode(read_character_keying_mode(character))
    if keying_mode is None:
        try:
            keying_mode = FBCharacterKeyingMode.kFBCharacterKeyingFullBody
        except Exception:
            pass
    character_controls_visibility = capture_character_controls_visibility()
    try:
        if additive:
            try:
                model.Selected = not bool(model.Selected)
            except Exception:
                return
            if is_model_selected(model):
                make_model_last_selected(model)
        else:
            clear_model_selection()
            try:
                model.Selected = True
            except Exception:
                pass
            make_model_last_selected(model)
        evaluate_scene()
        restore_character_controls_keying_mode(character, keying_mode)
    finally:
        restore_character_controls_visibility(character_controls_visibility)



def distance_to_segment(px, py, start, end):
    x1, y1 = start
    x2, y2 = end
    dx = x2 - x1
    dy = y2 - y1
    length_squared = dx * dx + dy * dy
    if length_squared <= 0.000001:
        return ((px - x1) ** 2 + (py - y1) ** 2) ** 0.5
    t = max(0.0, min(1.0, ((px - x1) * dx + (py - y1) * dy) / length_squared))
    nearest_x = x1 + t * dx
    nearest_y = y1 + t * dy
    return ((px - nearest_x) ** 2 + (py - nearest_y) ** 2) ** 0.5


def shortened_fk_segment(item):
    x1, y1 = item["start"]
    x2, y2 = item["end"]
    dx = x2 - x1
    dy = y2 - y1
    length = (dx * dx + dy * dy) ** 0.5
    if length <= 0.0001:
        return (x1, y1), (x2, y2)
    default_inset = min(FK_ENDPOINT_INSET, length * 0.225)
    start_inset = min(float(item.get("start_inset", default_inset)), length * 0.45)
    end_inset = min(float(item.get("end_inset", default_inset)), length * 0.45)
    unit_x = dx / length
    unit_y = dy / length
    return (
        (x1 + unit_x * start_inset, y1 + unit_y * start_inset),
        (x2 - unit_x * end_inset, y2 - unit_y * end_inset),
    )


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


def is_property_accessible(prop):
    if prop is None:
        return False
    try:
        _val = prop.Data
        return True
    except Exception:
        return False


def base_effector_model_for_model(character, model):
    if character is None or model is None:
        return None
    for item in picker_data().get("items", []):
        if item.get("kind") != "ik":
            continue
        try:
            numeric_id = int(item.get("id"))
        except Exception:
            continue
        eff_id = effector_id_from_int(numeric_id)
        for _numeric_set_id, aux_model, _pivot in auxiliary_models_for_effector(character, eff_id):
            if same_component(aux_model, model):
                return get_model_for_item(character, item)
    return None


def get_effector_slider_properties(model, character=None):
    if character is None:
        character = get_current_character()
    result = {}
    for _label, property_name in EFFECTOR_SLIDER_SPECS:
        prop = find_property(model, property_name)
        if prop is not None and is_property_accessible(prop):
            result[property_name] = prop
        elif property_name == "IK Pull":
            base_model = base_effector_model_for_model(character, model)
            if base_model is not None:
                base_prop = find_property(base_model, property_name)
                if base_prop is not None and is_property_accessible(base_prop):
                    result[property_name] = base_prop
                else:
                    result[property_name] = None
            else:
                result[property_name] = None
        else:
            result[property_name] = None
    return result


def model_has_effector_sliders(model):
    if model is None:
        return False
    props = get_effector_slider_properties(model)
    return any(prop is not None for prop in props.values())


def get_selected_effector_model():
    try:
        last_selected = FBGetLastSelectedModel()
    except Exception:
        last_selected = None
    if model_has_effector_sliders(last_selected):
        return last_selected

    selected_models = FBModelList()
    try:
        FBGetSelectedModels(selected_models, None, True, False)
    except Exception:
        return None
    for model in reversed([item for item in selected_models]):
        if model_has_effector_sliders(model):
            return model
    return None


def selected_effector_slider_models(context_model=None):
    selected_models = FBModelList()
    try:
        FBGetSelectedModels(selected_models, None, True, False)
    except Exception:
        selected_models = []
    models = unique_models(
        model for model in selected_models
        if model_has_effector_sliders(model)
    )
    if (
        context_model is not None
        and is_model_selected(context_model)
        and model_has_effector_sliders(context_model)
        and not any(same_component(context_model, model) for model in models)
    ):
        models.append(context_model)
    return models


def property_float(prop):
    try:
        return float(prop.Data)
    except Exception:
        return 0.0


def set_property_float(prop, value):
    if prop is None:
        return False
    try:
        min_value, max_value = property_range(prop)
        prop.Data = clamp(float(value), min_value, max_value)
        return True
    except Exception:
        return False


def property_range(prop):
    min_value = 0.0
    max_value = 100.0
    try:
        min_value = float(prop.GetMin())
    except Exception:
        pass
    try:
        max_value = float(prop.GetMax())
    except Exception:
        pass
    if max_value <= min_value:
        min_value = 0.0
        max_value = 100.0
    return min_value, max_value


def clamp(value, min_value, max_value):
    return max(min_value, min(max_value, value))


def property_has_key_at_current_time(prop):
    if prop is None:
        return False
    try:
        node = prop.GetAnimationNode()
    except Exception:
        node = None
    if node is None:
        return False
    try:
        if node.IsKey():
            return True
    except Exception:
        pass
    try:
        current_ticks = FBSystem().LocalTime.Get()
        for key in node.FCurve.Keys:
            if key.Time.Get() == current_ticks:
                return True
    except Exception:
        pass
    return False


def delete_fcurve_keys_at_current_time(fcurve, current_time, current_ticks):
    if fcurve is None:
        return False
    indexes = []
    try:
        for index, key in enumerate(fcurve.Keys):
            if key.Time.Get() == current_ticks:
                indexes.append(index)
    except Exception:
        indexes = []
    removed = False
    for index in reversed(indexes):
        try:
            if fcurve.KeyDelete(index, index):
                removed = True
        except Exception:
            pass
    if removed:
        return True
    try:
        return bool(fcurve.KeyDelete(current_time, current_time, True))
    except Exception:
        return False


def remove_animation_node_key_at_current_time(node, current_time, current_ticks):
    if node is None:
        return False
    removed = False
    try:
        node.KeyRemoveAt(current_time)
        removed = True
    except Exception:
        pass
    try:
        fcurve = node.FCurve
    except Exception:
        fcurve = None
    if delete_fcurve_keys_at_current_time(fcurve, current_time, current_ticks):
        removed = True
    try:
        children = node.Nodes
    except Exception:
        children = []
    for child in children:
        if remove_animation_node_key_at_current_time(child, current_time, current_ticks):
            removed = True
    return removed


def remove_property_key_at_current_time(prop):
    if prop is None:
        return False
    try:
        current_time = FBSystem().LocalTime
        current_ticks = current_time.Get()
    except Exception:
        return False
    removed = False
    try:
        prop.KeyRemoveAt(current_time)
        removed = True
    except Exception:
        pass
    try:
        node = prop.GetAnimationNode()
    except Exception:
        node = None
    if remove_animation_node_key_at_current_time(node, current_time, current_ticks):
        removed = True
    return removed


def animation_node_key_count(node):
    if node is None:
        return 0
    count = 0
    try:
        fcurve = node.FCurve
    except Exception:
        fcurve = None
    if fcurve is not None:
        try:
            count += len(fcurve.Keys)
        except Exception:
            pass
    try:
        children = node.Nodes
    except Exception:
        children = []
    for child in children:
        count += animation_node_key_count(child)
    return count


def property_key_count_in_current_take(prop):
    if prop is None:
        return 0
    take = getattr(FBSystem(), "CurrentTake", None)
    if take is None:
        try:
            return animation_node_key_count(prop.GetAnimationNode())
        except Exception:
            return 0
    try:
        original_layer = int(take.GetCurrentLayer())
        layer_count = int(take.GetLayerCount())
    except Exception:
        original_layer = 0
        layer_count = 1
    count = 0
    try:
        for layer_index in range(max(1, layer_count)):
            try:
                take.SetCurrentLayer(layer_index)
                node = prop.GetAnimationNode()
            except Exception:
                node = None
            count += animation_node_key_count(node)
    finally:
        try:
            take.SetCurrentLayer(original_layer)
        except Exception:
            pass
    return count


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


def remove_all_animation_node_keys(node):
    if node is None:
        return 0
    removed_count = 0
    try:
        fcurve = node.FCurve
    except Exception:
        fcurve = None
    removed_count += delete_all_fcurve_keys(fcurve)
    try:
        children = list(node.Nodes)
    except Exception:
        children = []
    for child in children:
        removed_count += remove_all_animation_node_keys(child)
    return removed_count


def remove_all_property_keys_in_current_take(prop):
    if prop is None:
        return 0
    take = getattr(FBSystem(), "CurrentTake", None)
    if take is None:
        try:
            return remove_all_animation_node_keys(prop.GetAnimationNode())
        except Exception:
            return 0
    try:
        original_layer = int(take.GetCurrentLayer())
        layer_count = int(take.GetLayerCount())
    except Exception:
        original_layer = 0
        layer_count = 1
    removed_count = 0
    try:
        for layer_index in range(max(1, layer_count)):
            try:
                take.SetCurrentLayer(layer_index)
                node = prop.GetAnimationNode()
            except Exception:
                node = None
            removed_count += remove_all_animation_node_keys(node)
    finally:
        try:
            take.SetCurrentLayer(original_layer)
        except Exception:
            pass
    return removed_count


def effector_blend_is_active(model):
    if model is None:
        return False
    for prop in get_effector_slider_properties(model).values():
        if prop is None:
            continue
        min_value, _max_value = property_range(prop)
        if property_float(prop) > min_value + 0.001:
            return True
    return False


def normalized_effector_property_value(model, property_name):
    prop = find_property(model, property_name)
    if prop is None:
        return 0.0
    min_value, max_value = property_range(prop)
    return clamp((property_float(prop) - min_value) / (max_value - min_value), 0.0, 1.0)


def effector_fill_color(pull_ratio, alpha=255):
    pull_ratio = clamp(float(pull_ratio), 0.0, 1.0)
    green = (96, 251, 96)
    red = (169, 40, 43)
    return QtGui.QColor(
        int(round(green[0] + (red[0] - green[0]) * pull_ratio)),
        int(round(green[1] + (red[1] - green[1]) * pull_ratio)),
        int(round(green[2] + (red[2] - green[2]) * pull_ratio)),
        int(alpha),
    )


def effector_pin_states(character, item):
    if character is None or item is None or item.get("kind") != "ik":
        return False, False
    try:
        effector_id = FBEffectorId(int(item.get("id")))
    except Exception:
        return False, False
    try:
        translation_pinned = bool(character.IsTranslationPin(effector_id))
    except Exception:
        translation_pinned = False
    try:
        rotation_pinned = bool(character.IsRotationPin(effector_id))
    except Exception:
        rotation_pinned = False
    return translation_pinned, rotation_pinned


def picker_effector_ids(character, selected_only=False):
    result = []
    seen = set()
    for item in picker_data()["items"]:
        if item.get("kind") != "ik":
            continue
        try:
            numeric_id = int(item.get("id"))
        except Exception:
            continue
        if numeric_id in seen:
            continue
        model = get_model_for_item(character, item)
        if model is None or (selected_only and not is_model_selected(model)):
            continue
        seen.add(numeric_id)
        result.append(effector_id_from_int(numeric_id))
    return result


def character_visibility(character, getter_name):
    if character is None:
        return False
    try:
        return bool(getattr(character, getter_name)())
    except Exception:
        return False


def set_character_visibility(character, setter_name, visible):
    if character is None:
        return
    getattr(character, setter_name)(bool(visible))
    evaluate_scene()


def pinning_preset_directory():
    return os.path.normpath(os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "PinningPresets"))


def saved_pinning_preset_names():
    directory = pinning_preset_directory()
    try:
        filenames = os.listdir(directory)
    except Exception:
        return []
    names = []
    seen = set()
    for filename in filenames:
        full_path = os.path.join(directory, filename)
        if not os.path.isfile(full_path):
            continue
        if filename.lower().endswith(CUSTOM_PINNING_PRESET_SUFFIX):
            try:
                with open(full_path, "r", encoding="utf-8") as stream:
                    name = str(json.load(stream).get("name", "")).strip()
            except Exception:
                name = filename[:-len(CUSTOM_PINNING_PRESET_SUFFIX)].strip()
        else:
            name = os.path.splitext(filename)[0].strip()
        normalized = name.lower()
        if name and normalized not in seen:
            seen.add(normalized)
            names.append(name)
    return sorted(names, key=lambda value: value.lower())


def custom_pinning_preset_path(preset_name):
    safe_name = "".join(character if character not in '<>:"/\\|?*' else "_" for character in str(preset_name)).strip(" .")
    if not safe_name:
        safe_name = "PinningPreset"
    return os.path.join(pinning_preset_directory(), safe_name + CUSTOM_PINNING_PRESET_SUFFIX)


def find_custom_pinning_preset_path(preset_name):
    target = str(preset_name).strip().lower()
    directory = pinning_preset_directory()
    try:
        filenames = os.listdir(directory)
    except Exception:
        return None
    for filename in filenames:
        if not filename.lower().endswith(CUSTOM_PINNING_PRESET_SUFFIX):
            continue
        full_path = os.path.join(directory, filename)
        try:
            with open(full_path, "r", encoding="utf-8") as stream:
                stored_name = str(json.load(stream).get("name", "")).strip().lower()
        except Exception:
            stored_name = filename[:-len(CUSTOM_PINNING_PRESET_SUFFIX)].strip().lower()
        if stored_name == target:
            return full_path
    return None


def save_custom_pinning_preset(character, preset_name):
    if character is None:
        return False
    os.makedirs(pinning_preset_directory(), exist_ok=True)
    pins = []
    for effector_id in picker_effector_ids(character):
        pins.append({
            "id": int(effector_id),
            "translation": bool(character.IsTranslationPin(effector_id)),
            "rotation": bool(character.IsRotationPin(effector_id)),
        })
    payload = {"name": str(preset_name), "pins": pins}
    with open(custom_pinning_preset_path(preset_name), "w", encoding="utf-8") as stream:
        json.dump(payload, stream, indent=2, sort_keys=True)
    return True


def load_custom_pinning_preset(character, preset_name):
    path = find_custom_pinning_preset_path(preset_name)
    if character is None or path is None:
        return False
    with open(path, "r", encoding="utf-8") as stream:
        payload = json.load(stream)
    for pin in payload.get("pins", []):
        effector_id = effector_id_from_int(int(pin.get("id")))
        character.SetTranslationPin(effector_id, bool(pin.get("translation", False)))
        character.SetRotationPin(effector_id, bool(pin.get("rotation", False)))
    evaluate_scene()
    return True


def delete_custom_pinning_preset(preset_name):
    path = find_custom_pinning_preset_path(preset_name)
    if path is None:
        return False
    os.remove(path)
    return True


def rename_custom_pinning_preset(old_name, new_name):
    old_path = find_custom_pinning_preset_path(old_name)
    if old_path is None:
        return False
    new_path = custom_pinning_preset_path(new_name)
    with open(old_path, "r", encoding="utf-8") as stream:
        payload = json.load(stream)
    payload["name"] = str(new_name)
    temporary_path = new_path + ".tmp"
    try:
        with open(temporary_path, "w", encoding="utf-8") as stream:
            json.dump(payload, stream, indent=2, sort_keys=True)
        os.replace(temporary_path, new_path)
        if os.path.normcase(os.path.abspath(old_path)) != os.path.normcase(os.path.abspath(new_path)):
            os.remove(old_path)
    finally:
        if os.path.exists(temporary_path):
            os.remove(temporary_path)
    return True


def rename_pinning_preset(character, old_name, new_name):
    if rename_custom_pinning_preset(old_name, new_name):
        return True
    if character is None:
        return False
    effector_ids = picker_effector_ids(character)
    original_pins = [
        (
            effector_id,
            bool(character.IsTranslationPin(effector_id)),
            bool(character.IsRotationPin(effector_id)),
        )
        for effector_id in effector_ids
    ]
    try:
        if not bool(FBLoadCharacterPinningPreset(str(old_name))):
            return False
        if not bool(FBSaveCharacterPinningPreset(str(new_name), True)):
            return False
        if not bool(FBDeleteCharacterPinningPreset(str(old_name))):
            FBDeleteCharacterPinningPreset(str(new_name))
            return False
        return True
    finally:
        for effector_id, translation_pinned, rotation_pinned in original_pins:
            character.SetTranslationPin(effector_id, translation_pinned)
            character.SetRotationPin(effector_id, rotation_pinned)
        evaluate_scene()


def default_effector_influence_presets():
    feet_and_hips = {}
    for effector_id in (0, 1, 2):
        feet_and_hips[str(effector_id)] = {
            "reach_t": 100.0,
            "reach_r": 100.0,
            "pull": 0.0,
            "pin_t": False,
            "pin_r": False,
        }
    full_body = {}
    for effector_id in INFLUENCE_PRESET_FULL_BODY_IDS:
        full_body[str(effector_id)] = {
            "reach_t": 100.0,
            "reach_r": 100.0,
            "pull": 0.0,
            "pin_t": False,
            "pin_r": False,
        }
    return [
        {
            "id": "preset_1",
            "name": "Feet & Hips",
            "effectors": feet_and_hips,
        },
        {
            "id": "preset_2",
            "name": "Full Body IK",
            "effectors": full_body,
        },
        {
            "id": "preset_3",
            "name": "All 0% (FK)",
            "effectors": {},
        },
    ]


def normalize_effector_influence_entry(raw_entry):
    if not isinstance(raw_entry, dict):
        raw_entry = {}

    def _float_field(name):
        try:
            value = float(raw_entry.get(name, 0.0))
        except Exception:
            value = 0.0
        return round(clamp(value, 0.0, 100.0), 1)

    return {
        "reach_t": _float_field("reach_t"),
        "reach_r": _float_field("reach_r"),
        "pull": _float_field("pull"),
        "pin_t": bool(raw_entry.get("pin_t", False)),
        "pin_r": bool(raw_entry.get("pin_r", False)),
    }


def is_default_effector_influence_entry(entry):
    return (
        entry.get("reach_t", 0.0) <= 0.001
        and entry.get("reach_r", 0.0) <= 0.001
        and entry.get("pull", 0.0) <= 0.001
        and not bool(entry.get("pin_t", False))
        and not bool(entry.get("pin_r", False))
    )


def normalize_effector_influence_preset(raw_preset, index, seen_ids=None):
    if seen_ids is None:
        seen_ids = set()
    if not isinstance(raw_preset, dict):
        raw_preset = {}

    preset_id = str(raw_preset.get("id", "")).strip()
    if not preset_id or preset_id in seen_ids:
        counter = index + 1
        while True:
            candidate = "preset_%d" % counter
            if candidate not in seen_ids:
                preset_id = candidate
                break
            counter += 1
    seen_ids.add(preset_id)

    name = str(raw_preset.get("name", "")).strip()
    if not name:
        name = "Preset %d" % (index + 1)

    raw_effectors = raw_preset.get("effectors")
    effectors = {}
    if isinstance(raw_effectors, dict):
        for raw_key, raw_entry in raw_effectors.items():
            try:
                numeric_id = int(raw_key)
            except Exception:
                continue
            if numeric_id < 0:
                continue
            entry = normalize_effector_influence_entry(raw_entry)
            if not is_default_effector_influence_entry(entry):
                effectors[str(numeric_id)] = entry

    return {
        "id": preset_id,
        "name": name,
        "effectors": effectors,
    }


def effector_influence_presets_path():
    try:
        user_config = str(FBSystem().UserConfigPath or "").strip()
    except Exception:
        user_config = ""
    if user_config:
        return os.path.join(
            os.path.abspath(user_config),
            "MotionBuilderToolsManager",
            INFLUENCE_PRESETS_FILENAME,
        )
    return os.path.join(
        os.path.dirname(os.path.abspath(__file__)),
        INFLUENCE_PRESETS_FALLBACK_FILENAME,
    )


def load_effector_influence_presets(path=None):
    target_path = path or effector_influence_presets_path()
    if not os.path.isfile(target_path):
        return default_effector_influence_presets()
    try:
        with open(target_path, "r", encoding="utf-8-sig") as stream:
            payload = json.load(stream)
        if not isinstance(payload, dict) or not isinstance(payload.get("presets"), list):
            raise ValueError("Effector influence presets root must contain a presets list.")
        seen_ids = set()
        normalized = []
        for index, raw_preset in enumerate(payload.get("presets", [])):
            if not isinstance(raw_preset, dict):
                continue
            normalized.append(normalize_effector_influence_preset(raw_preset, index, seen_ids))
        if not normalized:
            raise ValueError("Effector influence presets list must not be empty.")
        return normalized
    except Exception:
        try:
            stamp = time.strftime("%Y%m%d-%H%M%S")
            recovery_path = target_path + ".invalid-" + stamp
            shutil.copy2(target_path, recovery_path)
        except Exception:
            pass
        return default_effector_influence_presets()


def save_effector_influence_presets(presets, path=None):
    target_path = path or effector_influence_presets_path()
    seen_ids = set()
    normalized = []
    for index, raw_preset in enumerate(presets or []):
        if not isinstance(raw_preset, dict):
            continue
        normalized.append(normalize_effector_influence_preset(raw_preset, index, seen_ids))
    if not normalized:
        normalized = default_effector_influence_presets()

    directory = os.path.dirname(os.path.abspath(target_path))
    os.makedirs(directory, exist_ok=True)
    payload = {
        "version": INFLUENCE_PRESETS_VERSION,
        "presets": normalized,
    }
    descriptor, temporary_path = tempfile.mkstemp(
        prefix="influence-presets-", suffix=".tmp", dir=directory
    )
    try:
        with os.fdopen(descriptor, "w", encoding="utf-8") as stream:
            json.dump(payload, stream, indent=2, sort_keys=True)
            stream.flush()
            try:
                os.fsync(stream.fileno())
            except Exception:
                pass
        os.replace(temporary_path, target_path)
    finally:
        if os.path.exists(temporary_path):
            try:
                os.unlink(temporary_path)
            except Exception:
                pass
    return normalized


def next_influence_preset_id(presets):
    existing = set(str(preset.get("id", "")) for preset in (presets or []) if isinstance(preset, dict))
    counter = len(existing) + 1
    while True:
        candidate = "preset_%d" % counter
        if candidate not in existing:
            return candidate
        counter += 1


def next_influence_preset_name(presets):
    existing = set(str(preset.get("name", "")).strip().lower() for preset in (presets or []) if isinstance(preset, dict))
    counter = len(existing) + 1
    while True:
        candidate = "Preset %d" % counter
        if candidate.lower() not in existing:
            return candidate
        counter += 1


def influence_preset_effector_models(character):
    if character is None:
        return []
    result = []
    seen_ids = set()
    seen_models = set()
    for item in picker_data().get("items", []):
        if item.get("kind") != "ik":
            continue
        try:
            numeric_id = int(item.get("id"))
        except Exception:
            continue
        if numeric_id < 0 or numeric_id in seen_ids:
            continue
        seen_ids.add(numeric_id)
        effector_id = effector_id_from_int(numeric_id)
        model = None
        try:
            model = character.GetEffectorModel(effector_id, FBEffectorSetID.FBEffectorSetDefault)
        except Exception:
            model = None
        if model is None:
            try:
                model = character.GetEffectorModel(effector_id)
            except Exception:
                model = None
        if model is None:
            continue
        identity = model_identity(model)
        if identity in seen_models:
            continue
        seen_models.add(identity)
        result.append((numeric_id, effector_id, model))
    return result


def read_effector_influence_snapshot(character):
    snapshot = {}
    for numeric_id, effector_id, model in influence_preset_effector_models(character):
        reach_t_prop = find_property(model, "IK Reach Translation")
        reach_r_prop = find_property(model, "IK Reach Rotation")
        pull_prop = find_property(model, "IK Pull")
        has_reach_t = is_property_accessible(reach_t_prop)
        has_reach_r = is_property_accessible(reach_r_prop)
        has_pull = is_property_accessible(pull_prop)
        try:
            pin_t = bool(character.IsTranslationPin(effector_id))
        except Exception:
            pin_t = False
        try:
            pin_r = bool(character.IsRotationPin(effector_id))
        except Exception:
            pin_r = False
        snapshot[str(numeric_id)] = {
            "reach_t": round(clamp(property_float(reach_t_prop), 0.0, 100.0), 1) if has_reach_t else 0.0,
            "reach_r": round(clamp(property_float(reach_r_prop), 0.0, 100.0), 1) if has_reach_r else 0.0,
            "pull": round(clamp(property_float(pull_prop), 0.0, 100.0), 1) if has_pull else 0.0,
            "pin_t": pin_t,
            "pin_r": pin_r,
            "has_reach_t": has_reach_t,
            "has_reach_r": has_reach_r,
            "has_pull": has_pull,
        }
    return snapshot


def capture_effector_influence_state(character):
    snapshot = read_effector_influence_snapshot(character)
    captured = {}
    for key, live_entry in snapshot.items():
        entry = normalize_effector_influence_entry(live_entry)
        if not is_default_effector_influence_entry(entry):
            captured[key] = entry
    return captured


def apply_effector_influence_preset(character, preset):
    if character is None or not isinstance(preset, dict):
        return False
    targets = influence_preset_effector_models(character)
    if not targets:
        return False

    raw_effectors = preset.get("effectors") if isinstance(preset.get("effectors"), dict) else {}
    scene = None
    transaction_open = False
    try:
        scene = FBSystem().Scene
    except Exception:
        scene = None
    if scene is not None and hasattr(scene, "TransactionBegin") and hasattr(scene, "TransactionEnd"):
        try:
            scene.TransactionBegin("Apply Effector Influence Preset")
            transaction_open = True
        except Exception:
            transaction_open = False

    try:
        for numeric_id, effector_id, model in targets:
            raw_entry = raw_effectors.get(str(numeric_id))
            if raw_entry is None:
                raw_entry = raw_effectors.get(numeric_id)
            entry = normalize_effector_influence_entry(raw_entry)

            for prop_name, field_name in (
                ("IK Reach Translation", "reach_t"),
                ("IK Reach Rotation", "reach_r"),
                ("IK Pull", "pull"),
            ):
                prop = find_property(model, prop_name)
                if is_property_accessible(prop):
                    set_property_float(prop, entry[field_name])

            try:
                character.SetTranslationPin(effector_id, bool(entry["pin_t"]))
            except Exception:
                pass
            try:
                character.SetRotationPin(effector_id, bool(entry["pin_r"]))
            except Exception:
                pass
        evaluate_scene()
    finally:
        if transaction_open:
            try:
                scene.TransactionEnd()
            except Exception:
                pass
    return True


def effector_influence_snapshot_matches_preset(snapshot, preset, epsilon=INFLUENCE_PRESET_MATCH_EPSILON):
    if not snapshot or not isinstance(preset, dict):
        return False
    raw_effectors = preset.get("effectors") if isinstance(preset.get("effectors"), dict) else {}
    for key, live_entry in snapshot.items():
        target = normalize_effector_influence_entry(raw_effectors.get(key))
        if live_entry.get("has_reach_t", True):
            if abs(float(live_entry.get("reach_t", 0.0)) - target["reach_t"]) > epsilon:
                return False
        if live_entry.get("has_reach_r", True):
            if abs(float(live_entry.get("reach_r", 0.0)) - target["reach_r"]) > epsilon:
                return False
        if live_entry.get("has_pull", True):
            if abs(float(live_entry.get("pull", 0.0)) - target["pull"]) > epsilon:
                return False
        if bool(live_entry.get("pin_t", False)) != bool(target["pin_t"]):
            return False
        if bool(live_entry.get("pin_r", False)) != bool(target["pin_r"]):
            return False
    return True


def match_active_influence_preset_id(character, presets, preferred_id=None):
    if character is None or not presets:
        return None
    snapshot = read_effector_influence_snapshot(character)
    if not snapshot:
        return None
    if preferred_id:
        for preset in presets:
            if preset.get("id") == preferred_id and effector_influence_snapshot_matches_preset(snapshot, preset):
                return preferred_id
    for preset in presets:
        if effector_influence_snapshot_matches_preset(snapshot, preset):
            return preset.get("id")
    return None


def influence_preset_dot_positions(presets, background_left, background_top):
    positions = []
    if not presets:
        return positions
    max_rows = max(1, int(INFLUENCE_PRESET_MAX_ROWS))
    total = len(presets)
    col_index = 0
    cursor = 0
    while cursor < total:
        chunk = presets[cursor:cursor + max_rows]
        col_count = len(chunk)
        x = (
            float(background_left)
            + float(BACKGROUND_WIDTH)
            - float(INFLUENCE_PRESET_RIGHT_MARGIN)
            - float(col_index) * float(INFLUENCE_PRESET_DOT_STEP)
        )
        bottom_y = float(background_top) + float(BACKGROUND_HEIGHT) - float(INFLUENCE_PRESET_BOTTOM_MARGIN)
        for row_index, preset in enumerate(chunk):
            y = bottom_y - float(col_count - 1 - row_index) * float(INFLUENCE_PRESET_DOT_STEP)
            positions.append((preset, (x, y)))
        cursor += col_count
        col_index += 1
    return positions


def foot_toe_toggle_spec_for_side(side):
    normalized = str(side or "").strip().lower()
    for spec in FOOT_TOE_TOGGLE_SPECS:
        if spec.get("side") == normalized:
            return spec
    return None


def foot_toe_toggle_rects(background_left, background_top):
    half_w = float(FOOT_TOE_TOGGLE_WIDTH) * 0.5
    half_h = float(FOOT_TOE_TOGGLE_HEIGHT) * 0.5
    rects = []
    for spec in FOOT_TOE_TOGGLE_SPECS:
        cx, cy = spec["center"]
        left = float(background_left) + float(cx) - half_w
        top = float(background_top) + float(cy) - half_h
        rects.append((spec, (left, top, float(FOOT_TOE_TOGGLE_WIDTH), float(FOOT_TOE_TOGGLE_HEIGHT))))
    return rects


def resolve_foot_toe_effector_models(character, side):
    spec = foot_toe_toggle_spec_for_side(side)
    if character is None or spec is None:
        return None, None
    ankle_model = get_character_toe_effector_model(character, spec["ankle_id"])
    toe_model = None
    for toe_id in spec["toe_ids"]:
        candidate = get_character_toe_effector_model(character, toe_id)
        if candidate is None:
            continue
        if ankle_model is not None and same_component(candidate, ankle_model):
            continue
        toe_model = candidate
        break
    return ankle_model, toe_model


def _effector_reach_pair(model):
    if model is None:
        return 0.0, 0.0
    reach_t_prop = find_property(model, "IK Reach Translation")
    reach_r_prop = find_property(model, "IK Reach Rotation")
    reach_t = clamp(property_float(reach_t_prop), 0.0, 100.0) if is_property_accessible(reach_t_prop) else 0.0
    reach_r = clamp(property_float(reach_r_prop), 0.0, 100.0) if is_property_accessible(reach_r_prop) else 0.0
    return reach_t, reach_r


def foot_toe_ik_state(ankle_model, toe_model):
    if ankle_model is None or toe_model is None:
        return "unavailable"
    ankle_t, ankle_r = _effector_reach_pair(ankle_model)
    toe_t, toe_r = _effector_reach_pair(toe_model)
    ankle_active = max(ankle_t, ankle_r) > float(FOOT_TOE_REACH_ACTIVE_THRESHOLD)
    toe_active = max(toe_t, toe_r) > float(FOOT_TOE_REACH_ACTIVE_THRESHOLD)
    if ankle_active and not toe_active:
        return "foot"
    if toe_active and not ankle_active:
        return "toe"
    if ankle_active and toe_active:
        return "both"
    return "none"


def next_foot_toe_ik_target(ankle_model, toe_model):
    state = foot_toe_ik_state(ankle_model, toe_model)
    if state == "unavailable":
        return None
    if state == "foot":
        return "toe"
    if state == "toe":
        return "foot"
    if state == "both":
        ankle_t, ankle_r = _effector_reach_pair(ankle_model)
        toe_t, toe_r = _effector_reach_pair(toe_model)
        if max(toe_t, toe_r) > max(ankle_t, ankle_r):
            return "foot"
        return "toe"
    return "foot"


def apply_foot_toe_ik_switch(character, side, both_feet=False):
    empty_result = {"applied": False, "target": None, "sides": [], "selected_models": []}
    if character is None:
        return empty_result

    clicked_spec = foot_toe_toggle_spec_for_side(side)
    clicked_side = clicked_spec["side"] if clicked_spec is not None else "left"
    ordered_sides = ("left", "right") if both_feet else (clicked_side,)

    resolved = []
    clicked_pair = None
    for side_name in ordered_sides:
        ankle_model, toe_model = resolve_foot_toe_effector_models(character, side_name)
        if ankle_model is None or toe_model is None:
            continue
        pair = (side_name, ankle_model, toe_model)
        resolved.append(pair)
        if side_name == clicked_side:
            clicked_pair = pair

    if not resolved:
        return empty_result

    primary_pair = clicked_pair if clicked_pair is not None else resolved[0]
    target_mode = next_foot_toe_ik_target(primary_pair[1], primary_pair[2])
    if target_mode not in ("foot", "toe"):
        return empty_result

    ankle_value = 0.0 if target_mode == "toe" else 100.0
    toe_value = 100.0 if target_mode == "toe" else 0.0

    undo_manager = None
    undo_transaction_open = False
    try:
        candidate_undo = FBUndoManager()
        if (
            candidate_undo is not None
            and hasattr(candidate_undo, "TransactionBegin")
            and hasattr(candidate_undo, "TransactionEnd")
        ):
            already_open = bool(
                hasattr(candidate_undo, "TransactionIsOpen") and candidate_undo.TransactionIsOpen()
            )
            if not already_open:
                candidate_undo.TransactionBegin("Switch Foot / Toe IK")
                undo_manager = candidate_undo
                undo_transaction_open = True
    except Exception:
        undo_manager = None
        undo_transaction_open = False

    scene = None
    scene_transaction_open = False
    if not undo_transaction_open:
        try:
            scene = FBSystem().Scene
        except Exception:
            scene = None
        if scene is not None and hasattr(scene, "TransactionBegin") and hasattr(scene, "TransactionEnd"):
            try:
                scene.TransactionBegin("Switch Foot / Toe IK")
                scene_transaction_open = True
            except Exception:
                scene_transaction_open = False

    activated_models = []
    applied_sides = []
    try:
        # Order pairs so the clicked side is last and becomes the primary
        # last-selected manipulator target when switching both feet.
        selection_ordered = [pair for pair in resolved if pair[0] != primary_pair[0]] + [primary_pair]
        for side_name, ankle_model, toe_model in selection_ordered:
            for prop_name in ("IK Reach Translation", "IK Reach Rotation"):
                ankle_prop = find_property(ankle_model, prop_name)
                if is_property_accessible(ankle_prop):
                    if undo_manager is not None and hasattr(undo_manager, "TransactionAddProperty"):
                        try:
                            undo_manager.TransactionAddProperty(ankle_prop)
                        except Exception:
                            pass
                    set_property_float(ankle_prop, ankle_value)
                toe_prop = find_property(toe_model, prop_name)
                if is_property_accessible(toe_prop):
                    if undo_manager is not None and hasattr(undo_manager, "TransactionAddProperty"):
                        try:
                            undo_manager.TransactionAddProperty(toe_prop)
                        except Exception:
                            pass
                    set_property_float(toe_prop, toe_value)
            applied_sides.append(side_name)
            activated_models.append(toe_model if target_mode == "toe" else ankle_model)

        if not select_models(character, activated_models, additive=False):
            evaluate_scene()
    finally:
        if undo_transaction_open:
            try:
                undo_manager.TransactionEnd()
            except Exception:
                pass
        if scene_transaction_open:
            try:
                scene.TransactionEnd()
            except Exception:
                pass

    return {
        "applied": True,
        "target": target_mode,
        "sides": applied_sides,
        "selected_models": activated_models,
    }


def selected_picker_models(character):
    models = []
    for item in picker_items_for_character(character):
        model = get_model_for_item(character, item)
        if is_model_selected(model):
            models.append(model)
    for model in all_auxiliary_models(character):
        if is_model_selected(model):
            models.append(model)
    return unique_models(models)


def selected_character_extensions(character):
    """Return attached character extensions that contain a selected member."""
    if character is None:
        return []
    try:
        extensions = list(character.CharacterExtensions)
    except Exception:
        return []
    selected = []
    for extension in extensions:
        try:
            if extension is not None and extension.IsElementSelected():
                selected.append(extension)
        except Exception:
            continue
    return selected


def has_selected_bake_scope(character):
    """Whether scoped plotting has a selected control or character extension."""
    return bool(
        selected_picker_models(character) or selected_character_extensions(character)
    )


def current_character_keying_mode(character):
    if character is None:
        return None
    return get_character_controls_keying_mode(character)


def control_rig_bake_label(character, keying_mode=_UNSET):
    mode = (
        current_character_keying_mode(character)
        if keying_mode is _UNSET
        else keying_mode
    )
    try:
        if mode == FBCharacterKeyingMode.kFBCharacterKeyingBodyPart:
            return "Bake Body Part"
    except Exception:
        pass
    try:
        if mode == FBCharacterKeyingMode.kFBCharacterKeyingSelection:
            return "Bake Selection"
    except Exception:
        pass
    return "Bake Control Rig"


def current_transport_time_mode():
    """Return the frame-rate mode currently selected in MotionBuilder."""
    return FBPlayerControl().GetTransportFps()


def normalized_character_plot_settings(settings=None):
    normalized = dict(DEFAULT_CHARACTER_PLOT_SETTINGS)
    if settings:
        for key in normalized:
            if key in settings:
                normalized[key] = settings[key]
    for key in normalized:
        if key != "rotation_filter":
            normalized[key] = bool(normalized[key])
    valid_rotation_filters = {item[0] for item in ROTATION_FILTER_ITEMS}
    if normalized["rotation_filter"] not in valid_rotation_filters:
        normalized["rotation_filter"] = DEFAULT_CHARACTER_PLOT_SETTINGS["rotation_filter"]
    return normalized


def rotation_filter_from_setting(name):
    for key, _label, enum_name in ROTATION_FILTER_ITEMS:
        if key == name:
            return getattr(FBRotationFilter, enum_name)
    return FBRotationFilter.kFBRotationFilterUnroll


def _import_exact_bake():
    import sys as _sys

    scripts_dir = os.path.dirname(os.path.abspath(__file__))
    if scripts_dir not in _sys.path:
        _sys.path.insert(0, scripts_dir)
    from mobu_tools_manager.fcurves import exact_bake

    return exact_bake


def create_character_plot_options(plot_to_skeleton=False, settings=None):
    settings = normalized_character_plot_settings(settings)
    options = FBPlotOptions()
    options.ConstantKeyReducerKeepOneKey = settings["constant_key_reducer_keep_one_key"]
    options.PlotAllTakes = settings["plot_all_takes"]
    options.PlotOnFrame = True
    options.PlotPeriod = FBTime(
        0, 0, 0, 1, 0, current_transport_time_mode()
    )
    options.PlotTranslationOnRootOnly = bool(plot_to_skeleton)
    options.PreciseTimeDiscontinuities = settings["precise_time_discontinuities"]
    options.RotationFilterToApply = rotation_filter_from_setting(settings["rotation_filter"])
    options.UseConstantKeyReducer = settings["use_constant_key_reducer"]
    for property_name, value in (
        ("PlotLockedProperties", settings["plot_locked_properties"]),
        ("PlotAuxEffectors", settings["plot_aux_effectors"]),
        ("EvaluateDeformation", settings["evaluate_deformation"]),
    ):
        try:
            setattr(options, property_name, value)
        except Exception:
            pass
    return options


def plot_current_character(plot_where, plot_to_skeleton=False, settings=None):
    character = get_current_character()
    if character is None:
        return False
    options = create_character_plot_options(plot_to_skeleton, settings)
    return bool(character.PlotAnimation(plot_where, options))


def toolbar_icon_for_filename(resource_dir, icon_filename):
    candidates = []
    if resource_dir:
        candidates.append(os.path.join(resource_dir, icon_filename))
    script_dir = os.path.dirname(os.path.abspath(__file__))
    candidates.append(os.path.join(script_dir, "custom", "icons", icon_filename))
    for candidate in candidates:
        if os.path.isfile(candidate):
            icon = QtGui.QIcon(candidate)
            if not icon.isNull():
                return icon
    return QtGui.QIcon()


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
    try:
        prop_list = take.PropertyList
        prop = prop_list.Find(WALK_IN_PLACE_PROPERTY_NAME)
    except Exception:
        prop = None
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

    def _is_control_root(model):
        return model is None or any(same_component(model, root) for root in control_roots)

    # Enumerate every FBEffectorId (including Toe Base 11/12 and individual Toe Tip
    # effectors 32..43, not only the default FullBody picker XML items).
    effector_ids = []
    fb_eff_enum = globals().get("FBEffectorId")
    effector_id_fn = globals().get("effector_id_from_int")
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
    for numeric_id in numeric_ids:
        if callable(effector_id_fn):
            eff_id = effector_id_fn(numeric_id)
        elif callable(fb_eff_enum):
            try:
                eff_id = fb_eff_enum(numeric_id)
            except Exception:
                eff_id = numeric_id
        else:
            eff_id = numeric_id
        effector_ids.append(eff_id)

    picker_eff_fn = globals().get("picker_effector_ids")
    if callable(picker_eff_fn):
        try:
            for eff_id in picker_eff_fn(character, False):
                if eff_id not in effector_ids:
                    effector_ids.append(eff_id)
        except Exception:
            pass

    fb_set_enum = globals().get("FBEffectorSetID")
    default_set_id = getattr(fb_set_enum, "FBEffectorSetDefault", None)
    aux_sets_fn = globals().get("auxiliary_effector_set_ids")
    aux_set_ids = []
    if callable(aux_sets_fn):
        try:
            aux_set_ids = [set_id for _num, set_id in aux_sets_fn()]
        except Exception:
            aux_set_ids = []

    control_effectors = []
    for effector_id in effector_ids:
        try:
            eff_model = character.GetEffectorModel(effector_id)
        except Exception:
            eff_model = None
        if not _is_control_root(eff_model):
            control_effectors.append(eff_model)
        if default_set_id is not None:
            try:
                eff_model = character.GetEffectorModel(effector_id, default_set_id)
            except Exception:
                eff_model = None
            if not _is_control_root(eff_model):
                control_effectors.append(eff_model)
        for set_id in aux_set_ids:
            try:
                aux_model = character.GetEffectorModel(effector_id, set_id)
            except Exception:
                aux_model = None
            if not _is_control_root(aux_model):
                control_effectors.append(aux_model)
        if control_set is not None:
            try:
                pivot_count = int(control_set.GetIKEffectorPivotCount(effector_id))
            except Exception:
                pivot_count = 0
            for pivot_index in range(max(1, pivot_count)):
                try:
                    pivot_model = control_set.GetIKEffectorModel(effector_id, pivot_index)
                except Exception:
                    pivot_model = None
                if not _is_control_root(pivot_model):
                    control_effectors.append(pivot_model)

    all_aux_fn = globals().get("all_auxiliary_models")
    if callable(all_aux_fn):
        try:
            for aux_model in all_aux_fn(character):
                if not _is_control_root(aux_model):
                    control_effectors.append(aux_model)
        except Exception:
            pass
    control_effectors = unique_models(control_effectors)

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
    any_modified = False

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

                # Collect all key timestamps across the driver and group models BEFORE mutating any curve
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

                    # Compute local deltas at every key timestamp on this model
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
                            # If secondary effector has fewer keys than the driver trajectory,
                            # ensure keys exist at sorted_model_times so treadmill motion stays locked.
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
                            any_modified = True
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
                        # User edited keys while in Walk-In-Place mode: preserve edits and add trajectory back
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
            or DOCK_OBJECT_NAME.lower() in combined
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


def _default_ui_context():
    try:
        from mobu_tools_manager import get_manager

        manager = get_manager()
        if manager is not None and getattr(manager, "runtime", None) is not None:
            return getattr(manager.runtime, "ui", None)
    except Exception:
        pass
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
        self.ui_context = ui_context if ui_context is not None else _default_ui_context()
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
        # Fast path: scan only the already-located Character Controls host pane
        # (never caching volatile native tab-row wrappers).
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
        dock_name = str(globals().get("DOCK_OBJECT_NAME", "")).lower()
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
                or (dock_name and dock_name in top_labels)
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

        resource_dir = ""
        if isinstance(_PICKER_DATA, dict) and _PICKER_DATA.get("background_path"):
            resource_dir = os.path.dirname(_PICKER_DATA["background_path"])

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
        button.setIcon(toolbar_icon_for_filename(resource_dir, "HIKCharacterToolWalkInPlace.svg"))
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
            FBMessageBox(TOOL_NAME, traceback.format_exc(), "OK")
        self.sync_button_state(character)
        if _valid_qt_widget(_NATIVE_WIDGET):
            try:
                _NATIVE_WIDGET.refresh_bake_ui(character)
                _NATIVE_WIDGET.refresh_toolbar_ui(character)
                _NATIVE_WIDGET.refresh_slider_ui()
                _NATIVE_WIDGET.update()
            except Exception:
                pass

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
            # Do not force full topLevelWidgets() scans every 150 ms when
            # Character Controls is closed; let bounded retries / Show events attach.
            return
        controller.sync_button_state(character)
    except Exception:
        pass


class PickerChevronButton(QtWidgets.QToolButton):
    """Small tail-less chevron used to collapse/expand the selector area."""

    def __init__(self, parent=None):
        QtWidgets.QToolButton.__init__(self, parent)
        self._collapsed = False
        self.setAutoRaise(False)
        self.setCursor(QtCore.Qt.PointingHandCursor)
        self.setStyleSheet(
            "QToolButton { background: transparent; border: none; padding: 0px; }"
            "QToolButton:hover { background: #3f5968; border: 1px solid #7791a0; }"
            "QToolButton:pressed { background: #243844; }"
            "QToolButton::menu-indicator { image: none; }"
        )

    def setCollapsed(self, collapsed):
        collapsed = bool(collapsed)
        if collapsed == self._collapsed:
            return
        self._collapsed = collapsed
        self.update()

    def paintEvent(self, event):
        QtWidgets.QToolButton.paintEvent(self, event)
        painter = QtGui.QPainter(self)
        painter.setRenderHint(QtGui.QPainter.Antialiasing, True)
        pen = QtGui.QPen(QtGui.QColor(218, 218, 218), max(1.2, self.width() / 13.0))
        pen.setCapStyle(QtCore.Qt.RoundCap)
        pen.setJoinStyle(QtCore.Qt.RoundJoin)
        painter.setPen(pen)
        center_x = self.rect().center().x()
        center_y = self.rect().center().y()
        half_width = max(3.0, min(5.0, self.width() * 0.28))
        half_height = max(2.0, min(3.5, self.height() * 0.18))
        if self._collapsed:
            points = (
                QtCore.QPointF(center_x - half_width, center_y - half_height),
                QtCore.QPointF(center_x, center_y + half_height),
                QtCore.QPointF(center_x + half_width, center_y - half_height),
            )
        else:
            points = (
                QtCore.QPointF(center_x - half_width, center_y + half_height),
                QtCore.QPointF(center_x, center_y - half_height),
                QtCore.QPointF(center_x + half_width, center_y + half_height),
            )
        painter.drawPolyline(QtGui.QPolygonF(points))
        painter.end()


class FullBodyPickerWidget(QtWidgets.QWidget):
    def __init__(self, parent=None):
        QtWidgets.QWidget.__init__(self, parent)
        self.setMinimumSize(MIN_TOOL_WIDTH, MIN_TOOL_HEIGHT)
        self.setSizePolicy(QtWidgets.QSizePolicy.Expanding, QtWidgets.QSizePolicy.Expanding)
        self.setMouseTracking(True)
        self.ui_layout_mode = PICKER_UI_HORIZONTAL
        self.selector_area_collapsed = False
        self.load_picker_ui_settings()
        self.character_keying_shortcuts = configured_character_keying_shortcuts()
        self.character_key_insert_shortcuts = configured_character_key_insert_shortcuts()
        self.items = picker_data()["items"]
        self.adaptive_neck_signature = None
        self.auxiliary_items_cache = []
        self.auxiliary_refresh_counter = 0
        self.background_pixmap = QtGui.QPixmap(picker_data()["background_path"])
        resource_dir = os.path.dirname(picker_data()["background_path"])
        self.translation_pin_icon = QtGui.QIcon(os.path.join(resource_dir, "pinT_enabled.svg"))
        self.rotation_pin_icon = QtGui.QIcon(os.path.join(resource_dir, "pinR_enabled.svg"))
        self.hover_item = None
        self.drag_start = None
        self.drag_current = None
        self.drag_press_item = None
        self.box_selecting = False
        self.drag_additive = False
        self.updating_slider_ui = False
        self.updating_selector_ui = False
        self.character_options = []
        self.source_options = []
        self.character_selector_signature = None
        self.source_selector_signature = None
        self.character_label = None
        self.character_combo = None
        self.source_label = None
        self.source_combo = None
        self.selector_toggle_button = None
        self.create_selector_controls()
        self.character_menu_button = None
        self.native_character_root_menu = None
        self.character_menu_actions = {}
        self.character_menu_sections = {}
        self.picker_ui_action_group = None
        self.picker_ui_action_group = None
        self.character_menu_window = None
        self.character_menu_window_position = None
        self.create_character_menu_button(resource_dir)
        self.bake_buttons = {}
        self.bake_plot_menu = None
        self.bake_menu_actions = {}
        self.exact_bake_menu_actions = {}
        self.bake_in_progress = False
        self.create_bake_controls()
        self.toolbar_buttons = {}
        self.keying_button_group = QtWidgets.QButtonGroup(self)
        self.keying_button_group.setExclusive(True)
        self.pinning_preset_menu = None
        self.pin_bypass_active = False
        self.pin_bypass_character = None
        self.pin_bypass_snapshot = []
        self.create_toolbar_controls(resource_dir)
        self.slider_popup_menu = None
        self.slider_popup_widget = None
        self.slider_popup_action = None
        self.slider_context_model = None
        self.slider_context_item = None
        self.slider_context_label = None
        self.slider_controls = {}
        self.slider_pin_buttons = {}
        self.slider_key_context_menu = None
        self.slider_key_context_action = None
        self.slider_key_context_property = None
        self.slider_edit_active = False
        self.slider_evaluation_pending = False
        self.slider_evaluation_timer = QtCore.QTimer(self)
        self.slider_evaluation_timer.setSingleShot(True)
        self.slider_evaluation_timer.timeout.connect(self.flush_slider_evaluation)
        self.create_slider_controls()
        self.auxiliary_menu = None
        self.auxiliary_menu_actions = {}
        self.auxiliary_context_item = None
        self.create_auxiliary_menu()
        self.influence_presets = load_effector_influence_presets()
        self.active_influence_preset_id = None
        self.hover_influence_preset_id = None
        self.pressed_influence_preset_id = None
        self.hover_foot_toe_side = None
        self.pressed_foot_toe_side = None
        self.influence_preset_menu = None
        self.influence_preset_menu_actions = {}
        self.influence_preset_context_id = None
        self.create_influence_preset_menu()
        self.refresh_adaptive_picker_items()
        self.refresh_auxiliary_items()
        QtWidgets.QApplication.instance().installEventFilter(self)
        self.refresh_timer = QtCore.QTimer(self)
        self.refresh_timer.timeout.connect(self.on_refresh_timer)
        self.refresh_timer.start(150)
        self.apply_picker_ui_layout(False)
        self.refresh_selector_ui()
        self.refresh_bake_ui()
        self.refresh_toolbar_ui()
        self.refresh_slider_ui()

    def combo_style(self):
        return (
            "QComboBox { color: #eeeeee; background: #393939; border: 1px solid #666; padding: 2px 6px; }"
            "QComboBox:hover { border-color: #8b8b8b; }"
            "QComboBox:disabled { color: #777; background: #292929; }"
            "QComboBox QAbstractItemView { color: #eeeeee; background: #303030; selection-background-color: #4f7195; }"
        )

    def create_selector_controls(self):
        self.character_label = QtWidgets.QLabel("Character", self)
        self.character_label.setAlignment(QtCore.Qt.AlignRight | QtCore.Qt.AlignVCenter)
        self.character_label.setStyleSheet("color: #dddddd; background: transparent;")
        self.character_combo = QtWidgets.QComboBox(self)
        self.character_combo.setObjectName("character_selector")
        self.character_combo.setStyleSheet(self.combo_style())
        self.character_combo.setMaxVisibleItems(20)
        self.character_combo.currentIndexChanged.connect(self.on_character_combo_changed)

        self.source_label = QtWidgets.QLabel("Source", self)
        self.source_label.setAlignment(QtCore.Qt.AlignRight | QtCore.Qt.AlignVCenter)
        self.source_label.setStyleSheet("color: #dddddd; background: transparent;")
        self.source_combo = QtWidgets.QComboBox(self)
        self.source_combo.setObjectName("source_selector")
        self.source_combo.setStyleSheet(self.combo_style())
        self.source_combo.setMaxVisibleItems(24)
        self.source_combo.currentIndexChanged.connect(self.on_source_combo_changed)

        self.selector_toggle_button = PickerChevronButton(self)
        self.selector_toggle_button.setObjectName("picker_selector_area_toggle")
        self.selector_toggle_button.setToolTip("Hide Character and Source selectors")
        self.selector_toggle_button.setCollapsed(self.selector_area_collapsed)
        self.selector_toggle_button.clicked.connect(self.toggle_selector_area)

    def picker_ui_settings(self):
        return QtCore.QSettings(PICKER_UI_SETTINGS_ORGANIZATION, PICKER_UI_SETTINGS_APPLICATION)

    def load_picker_ui_settings(self):
        try:
            settings = self.picker_ui_settings()
            mode = str(settings.value("layoutMode", PICKER_UI_HORIZONTAL)).lower()
            if mode not in (PICKER_UI_HORIZONTAL, PICKER_UI_VERTICAL):
                mode = PICKER_UI_HORIZONTAL
            collapsed_value = settings.value("selectorAreaCollapsed", False)
            if isinstance(collapsed_value, str):
                collapsed = collapsed_value.strip().lower() in ("1", "true", "yes", "on")
            else:
                collapsed = bool(collapsed_value)
            self.ui_layout_mode = mode
            self.selector_area_collapsed = collapsed
        except Exception:
            self.ui_layout_mode = PICKER_UI_HORIZONTAL
            self.selector_area_collapsed = False

    def save_picker_ui_settings(self):
        try:
            settings = self.picker_ui_settings()
            settings.setValue("layoutMode", self.ui_layout_mode)
            settings.setValue("selectorAreaCollapsed", bool(self.selector_area_collapsed))
            settings.sync()
        except Exception:
            pass

    def picker_ui_is_vertical(self):
        return self.ui_layout_mode == PICKER_UI_VERTICAL

    def logical_tool_width(self):
        if self.picker_ui_is_vertical():
            return BACKGROUND_WIDTH + VERTICAL_TOOLBAR_WIDTH + VERTICAL_TOOLBAR_GAP
        return BACKGROUND_WIDTH

    def logical_bake_row_top(self):
        if self.selector_area_collapsed:
            return COLLAPSED_SELECTOR_HEIGHT + 3
        return BAKE_ROW_TOP

    def logical_toolbar_top(self):
        return self.logical_bake_row_top() + BAKE_ROW_HEIGHT + 5

    def logical_background_left(self):
        if self.picker_ui_is_vertical():
            return VERTICAL_TOOLBAR_WIDTH + VERTICAL_TOOLBAR_GAP
        return 0

    def logical_background_top(self):
        if self.picker_ui_is_vertical():
            return self.logical_bake_row_top() + BAKE_ROW_HEIGHT + 5
        return self.logical_toolbar_top() + TOOLBAR_HEIGHT + 5

    def logical_tool_height(self):
        return self.logical_background_top() + BACKGROUND_HEIGHT

    def sizeHint(self):
        return QtCore.QSize(int(round(self.logical_tool_width())), int(round(self.logical_tool_height())))

    def apply_picker_ui_layout(self, persist=True):
        selector_visible = not self.selector_area_collapsed
        for widget in (
            self.character_menu_button,
            self.character_label,
            self.character_combo,
            self.source_label,
            self.source_combo,
        ):
            if widget is not None:
                widget.setVisible(selector_visible)
        if self.selector_toggle_button is not None:
            self.selector_toggle_button.setCollapsed(self.selector_area_collapsed)
            self.selector_toggle_button.setToolTip(
                "Show Character and Source selectors" if self.selector_area_collapsed
                else "Hide Character and Source selectors"
            )
            self.selector_toggle_button.show()
        self.position_selector_controls()
        self.position_bake_controls()
        self.position_toolbar_controls()
        self.apply_embedded_ui_scale()
        self.updateGeometry()
        self.update()
        if persist:
            self.save_picker_ui_settings()

    def set_picker_ui_layout(self, mode):
        mode = str(mode).lower()
        if mode not in (PICKER_UI_HORIZONTAL, PICKER_UI_VERTICAL):
            return
        self.ui_layout_mode = mode
        self.apply_picker_ui_layout(True)
        self.refresh_independent_character_menu()

    def toggle_selector_area(self):
        self.selector_area_collapsed = not self.selector_area_collapsed
        self.apply_picker_ui_layout(True)

    def create_character_menu_button(self, resource_dir):
        self.character_menu_button = QtWidgets.QToolButton(self)
        self.character_menu_button.setObjectName("character_controls_native_menu")
        self.character_menu_button.setToolTip("Character Controls menu")
        self.character_menu_button.setAutoRaise(False)
        self.character_menu_button.setIcon(QtGui.QIcon(os.path.join(resource_dir, "HIKmenuButton.svg")))
        self.character_menu_button.setStyleSheet(
            "QToolButton { background: transparent; border: none; padding: 0px; }"
            "QToolButton:hover { background: #3f5968; border: 1px solid #7791a0; }"
            "QToolButton:pressed { background: #243844; }"
            "QToolButton::menu-indicator { image: none; }"
        )
        self.character_menu_button.clicked.connect(self.open_native_character_menu)
        self.create_independent_character_menu()

    def character_menu_style(self):
        return (
            "QMenu { color: #eeeeee; background: #303030; border: 1px solid #666666; }"
            "QMenu::item { padding: 4px 24px 4px 8px; }"
            "QMenu::item:selected { background: #4f7195; }"
            "QMenu::item:disabled { color: #777777; }"
            "QMenu::separator { height: 1px; background: #555555; margin: 3px 5px; }"
        )

    def add_character_menu_action(self, menu, key, text, checkable=False, supported=True):
        # As with submenus, create a parented QObject explicitly.  The QAction
        # wrapper returned by QMenu.addAction(str) can outlive its C++ object in
        # MotionBuilder's PySide6 runtime.
        action = QtGui.QAction(str(text), menu)
        menu.addAction(action)
        action.setCheckable(checkable)
        action.setProperty("independent_supported", bool(supported))
        action.setEnabled(bool(supported))
        if not supported:
            action.setToolTip("This native-only command has no safe independent SDK equivalent.")
        else:
            action.triggered.connect(
                lambda checked=False, command_key=key: self.execute_character_menu_command(command_key, checked)
            )
        self.character_menu_actions[key] = action
        return action

    def add_character_submenu(self, parent, key, text):
        # Build the QMenu explicitly with a QObject parent.  MotionBuilder's
        # PySide6 binding can otherwise delete the C++ QMenu created by
        # addMenu(str) while the Python wrapper is still stored here.
        submenu = QtWidgets.QMenu(str(text), parent)
        submenu.setObjectName("independent_character_menu_%s" % key)
        submenu.setStyleSheet(self.character_menu_style())
        parent.addMenu(submenu)
        self.character_menu_sections[key] = submenu
        return submenu

    def create_independent_character_menu(self):
        old_root = self.native_character_root_menu
        if old_root is not None:
            try:
                if isValid(old_root):
                    old_root.hide()
                    old_root.deleteLater()
            except Exception:
                pass

        self.native_character_root_menu = None
        self.character_menu_actions = {}
        self.character_menu_sections = {}

        root = QtWidgets.QMenu(self)
        root.setObjectName("independent_character_controls_menu")
        root.setStyleSheet(self.character_menu_style())

        file_menu = self.add_character_submenu(root, "file", "File")
        self.add_character_menu_action(file_menu, "load_animation", "Load Character Animation...")
        self.add_character_menu_action(file_menu, "save_animation", "Save Character Animation...")

        create_menu = self.add_character_submenu(root, "create", "Create")
        self.add_character_menu_action(create_menu, "create_actor", "Actor")
        self.add_character_menu_action(create_menu, "create_control_rig", "Control Rig")

        define_menu = self.add_character_submenu(root, "define", "Define")
        self.add_character_menu_action(define_menu, "define_skeleton", "Skeleton")

        edit_menu = self.add_character_submenu(root, "edit", "Edit")
        actor_menu = self.add_character_submenu(edit_menu, "edit_actor", "Actor")
        self.add_character_menu_action(actor_menu, "actor_lock", "Lock", True)
        self.add_character_menu_action(actor_menu, "actor_ik_manip", "IK Manip", True)
        self.add_character_menu_action(actor_menu, "actor_symmetry_t", "Symmetry Edit (Translation)", True)
        self.add_character_menu_action(actor_menu, "actor_symmetry_r", "Symmetry Edit (Rotation)", True)
        self.add_character_menu_action(actor_menu, "actor_symmetry_s", "Symmetry Edit (Scaling)", True)
        actor_menu.addSeparator()
        self.add_character_menu_action(actor_menu, "actor_stance", "Stance Pose", supported=False)
        self.add_character_menu_action(actor_menu, "actor_collapse", "Collapse", supported=False)
        self.add_character_menu_action(actor_menu, "actor_reset_size", "Reset Size", supported=False)
        self.add_character_menu_action(actor_menu, "actor_find_size", "Find Size", supported=False)
        self.add_character_menu_action(actor_menu, "actor_reset_pivots", "Reset Pivot Points", supported=False)
        self.add_character_menu_action(actor_menu, "actor_reset_all", "Reset All", supported=False)
        actor_menu.addSeparator()
        self.add_character_menu_action(actor_menu, "actor_edit_properties", "Edit Properties", supported=False)
        actor_menu.addSeparator()
        self.add_character_menu_action(actor_menu, "switch_to_character", "Switch To Character")

        definition_menu = self.add_character_submenu(edit_menu, "edit_definition", "Definition")
        self.add_character_menu_action(definition_menu, "definition_lock", "Lock Definition", True)
        definition_menu.addSeparator()
        self.add_character_menu_action(definition_menu, "definition_rename", "Rename")
        self.add_character_menu_action(definition_menu, "definition_delete", "Delete")
        definition_menu.addSeparator()
        self.add_character_menu_action(definition_menu, "skeleton_lock_sel", "Skeleton Lock Sel", True)
        self.add_character_menu_action(definition_menu, "skeleton_lock_trs", "Skeleton Lock Trs", True)
        definition_menu.addSeparator()
        self.add_character_menu_action(definition_menu, "definition_edit_properties", "Edit Properties", supported=False)
        self.add_character_menu_action(definition_menu, "definition_reset_properties", "Reset Properties")
        definition_menu.addSeparator()
        self.add_character_menu_action(definition_menu, "mirror_matching", "Mirror Matching", True)
        self.add_character_menu_action(definition_menu, "configure_mirror", "Configure Mirror Matching...", supported=False)
        definition_menu.addSeparator()
        self.add_character_menu_action(definition_menu, "load_definition", "Load Skeleton Definition...", supported=False)
        self.add_character_menu_action(definition_menu, "save_definition", "Save Skeleton Definition...", supported=False)
        definition_menu.addSeparator()
        self.add_character_menu_action(definition_menu, "switch_to_actor", "Switch To Actor")

        controls_menu = self.add_character_submenu(edit_menu, "edit_controls", "Controls")
        rig_look_menu = self.add_character_submenu(controls_menu, "rig_look", "Rig Look")
        self.add_character_menu_action(rig_look_menu, "rig_look_wire", "Wire", True, False)
        self.add_character_menu_action(rig_look_menu, "rig_look_stick", "Stick", True, False)
        self.add_character_menu_action(rig_look_menu, "rig_look_box", "Box", True, False)
        self.add_character_menu_action(controls_menu, "controls_stance", "Stance Pose")
        self.add_character_menu_action(controls_menu, "controls_retarget", "Retarget Rig")
        controls_menu.addSeparator()
        self.add_character_menu_action(controls_menu, "controls_rename", "Rename")
        self.add_character_menu_action(controls_menu, "controls_delete", "Delete")
        controls_menu.addSeparator()
        self.add_character_menu_action(controls_menu, "fk_lock_sel", "FK Lock Sel", True)
        self.add_character_menu_action(controls_menu, "fk_lock_trs", "FK Lock Trs", True)
        controls_menu.addSeparator()
        self.add_character_menu_action(controls_menu, "reach_override", "Reach Override", True)
        self.add_character_menu_action(controls_menu, "stiffness_override", "Stiffness Override", True)
        controls_menu.addSeparator()
        reconnect_menu = self.add_character_submenu(controls_menu, "rig_reconnect", "Rig Reconnect")
        self.add_character_menu_action(reconnect_menu, "attach_rig", "Attach Rig", supported=False)
        self.add_character_menu_action(reconnect_menu, "detach_rig", "Detach Rig", supported=False)
        controls_menu.addSeparator()
        self.add_character_menu_action(controls_menu, "load_ui_config", "Load UI Configuration...", supported=False)
        self.add_character_menu_action(controls_menu, "update_ui_config", "Update UI Configuration", supported=False)
        edit_menu.addSeparator()

        bake_menu = self.add_character_submenu(root, "bake", "Bake (Plot)")
        self.add_character_menu_action(bake_menu, "bake_skeleton", "Bake (Plot) To Skeleton...")
        self.add_character_menu_action(bake_menu, "bake_control_rig", "Bake (Plot) To Control Rig...")

        add_menu = self.add_character_submenu(root, "add_selection", "Add to Selection")
        self.add_character_menu_action(add_menu, "select_ik", "IK")
        self.add_character_menu_action(add_menu, "select_fk", "FK")
        self.add_character_menu_action(add_menu, "select_skeleton", "Skeleton")

        show_menu = self.add_character_submenu(root, "show_hide", "Show/Hide")
        self.add_character_menu_action(show_menu, "show_ik", "IK", True)
        self.add_character_menu_action(show_menu, "show_fk", "FK", True)
        self.add_character_menu_action(show_menu, "show_skeleton", "Skeleton", True)
        show_menu.addSeparator()
        self.add_character_menu_action(show_menu, "show_floor_contact", "Floor Contact", True)
        self.add_character_menu_action(show_menu, "show_finger_tips", "Finger Tips", True, False)
        show_menu.addSeparator()
        self.add_character_menu_action(show_menu, "show_actor_all", "Actor (All)", True)
        self.add_character_menu_action(show_menu, "show_actor_body", "Actor Body", True)
        self.add_character_menu_action(show_menu, "show_actor_skeleton", "Actor Skeleton", True)
        self.add_character_menu_action(show_menu, "show_marker_set", "Marker Set", True, False)
        self.add_character_menu_action(show_menu, "show_source_markers", "Source Markers", True, False)
        self.add_character_menu_action(show_menu, "show_pivot_points", "Pivot Points", True)

        root.addSeparator()
        picker_ui_menu = self.add_character_submenu(root, "picker_ui", "Picker UI")
        horizontal_action = self.add_character_menu_action(
            picker_ui_menu, "picker_ui_horizontal", "Horizontal Button Row", True
        )
        vertical_action = self.add_character_menu_action(
            picker_ui_menu, "picker_ui_vertical", "Vertical Buttons on Left", True
        )
        self.picker_ui_action_group = QtGui.QActionGroup(root)
        self.picker_ui_action_group.setExclusive(True)
        self.picker_ui_action_group.addAction(horizontal_action)
        self.picker_ui_action_group.addAction(vertical_action)

        root.aboutToShow.connect(self.refresh_independent_character_menu)
        self.native_character_root_menu = root

    def independent_character_menu_is_valid(self):
        try:
            if self.native_character_root_menu is None or not isValid(self.native_character_root_menu):
                return False
            for submenu in self.character_menu_sections.values():
                if submenu is None or not isValid(submenu):
                    return False
        except Exception:
            return False
        return True

    def open_native_character_menu(self):
        try:
            if not self.independent_character_menu_is_valid():
                self.create_independent_character_menu()
            menu = self.native_character_root_menu
            self.refresh_independent_character_menu()
            self.character_menu_window = self.window()
            self.character_menu_window_position = QtCore.QPoint(self.character_menu_window.pos())
            try:
                menu.aboutToHide.disconnect(self.restore_picker_window_position)
            except Exception:
                pass
            menu.aboutToHide.connect(self.restore_picker_window_position)
            target = self.character_menu_button.mapToGlobal(
                QtCore.QPoint(0, self.character_menu_button.height())
            )
            menu.popup(target)
            menu.move(target)
        except Exception:
            FBMessageBox(TOOL_NAME, traceback.format_exc(), "OK")

    def current_menu_actor(self):
        try:
            return FBApplication().CurrentActor
        except Exception:
            return None

    def component_boolean(self, component, names, default=False):
        if component is None:
            return bool(default)
        for name in names:
            try:
                return bool(getattr(component, name))
            except Exception:
                pass
            try:
                prop = component.PropertyList.Find(name)
                if prop is not None:
                    return bool(prop.Data)
            except Exception:
                pass
        return bool(default)

    def set_component_boolean(self, component, names, value):
        if component is None:
            return False
        for name in names:
            try:
                setattr(component, name, bool(value))
                return True
            except Exception:
                pass
            try:
                prop = component.PropertyList.Find(name)
                if prop is not None:
                    prop.Data = bool(value)
                    return True
            except Exception:
                pass
        return False

    def set_character_menu_checked(self, key, checked):
        action = self.character_menu_actions.get(key)
        if action is None or not action.isCheckable():
            return
        action.blockSignals(True)
        action.setChecked(bool(checked))
        action.blockSignals(False)

    def floor_contact_models(self, character):
        result = []
        if character is None:
            return result
        member_ids = []
        for name in (
            "FBLeftHandMemberIndex", "FBRightHandMemberIndex",
            "FBLeftFootMemberIndex", "FBRightFootMemberIndex",
        ):
            try:
                member_ids.append(getattr(FBFloorContactID, name))
            except Exception:
                pass
        for index in member_ids:
            try:
                model = character.GetFloorContactModel(index)
            except Exception:
                continue
            if model is not None and model not in result:
                result.append(model)
        return result

    def refresh_independent_character_menu(self):
        character = get_current_character()
        actor = self.current_menu_actor()
        control_set = get_current_control_set(character)
        section_states = {
            "file": character is not None,
            "create": True,
            "define": True,
            "edit": character is not None or actor is not None,
            "edit_actor": actor is not None,
            "edit_definition": character is not None,
            "edit_controls": control_set is not None,
            "rig_look": False,
            "rig_reconnect": False,
            "bake": character is not None,
            "add_selection": character is not None,
            "show_hide": character is not None or actor is not None,
            "picker_ui": True,
        }
        for key, menu in self.character_menu_sections.items():
            if key in section_states:
                menu.menuAction().setEnabled(bool(section_states[key]))

        contexts = {
            "load_animation": character is not None,
            "save_animation": character is not None,
            "create_actor": True,
            "create_control_rig": character is not None and control_set is None,
            "define_skeleton": True,
            "switch_to_character": actor is not None,
            "switch_to_actor": character is not None and bool(scene_actors()),
            "bake_skeleton": character is not None,
            "bake_control_rig": character is not None and control_set is not None,
            "select_ik": character is not None,
            "select_fk": character is not None,
            "select_skeleton": character is not None,
            "show_ik": character is not None,
            "show_fk": character is not None,
            "show_skeleton": character is not None,
            "show_floor_contact": character is not None,
            "show_actor_all": actor is not None,
            "show_actor_body": actor is not None,
            "show_actor_skeleton": actor is not None,
            "show_pivot_points": actor is not None,
        }
        for key, action in self.character_menu_actions.items():
            supported = bool(action.property("independent_supported"))
            enabled = contexts.get(key, True)
            if key.startswith("actor_"):
                enabled = actor is not None
            elif key.startswith("definition_") or key in ("skeleton_lock_sel", "skeleton_lock_trs", "mirror_matching"):
                enabled = character is not None
            elif key.startswith("controls_") or key in ("fk_lock_sel", "fk_lock_trs", "reach_override", "stiffness_override"):
                enabled = control_set is not None
            action.setEnabled(supported and bool(enabled))

        self.set_character_menu_checked("show_ik", character_visibility(character, "GetIKVisibility"))
        self.set_character_menu_checked("show_fk", character_visibility(character, "GetFKVisibility"))
        self.set_character_menu_checked("show_skeleton", character_visibility(character, "GetSkeletonVisibility"))
        floor_models = self.floor_contact_models(character)
        self.set_character_menu_checked(
            "show_floor_contact",
            bool(floor_models) and all(self.component_boolean(model, ("Show", "Visibility"), True) for model in floor_models),
        )
        self.set_character_menu_checked("actor_lock", self.component_boolean(actor, ("Lock", "Locked")))
        self.set_character_menu_checked("actor_ik_manip", self.component_boolean(actor, ("IKManip",)))
        self.set_character_menu_checked("actor_symmetry_t", self.component_boolean(actor, ("SymmetryEditTranslation",)))
        self.set_character_menu_checked("actor_symmetry_r", self.component_boolean(actor, ("SymmetryEditRotation",)))
        self.set_character_menu_checked("actor_symmetry_s", self.component_boolean(actor, ("SymmetryEditScaling",)))
        self.set_character_menu_checked("definition_lock", bool(character.GetCharacterize()) if character is not None else False)
        self.set_character_menu_checked("mirror_matching", self.component_boolean(character, ("MirrorMode",)))
        self.set_character_menu_checked("skeleton_lock_sel", self.component_boolean(character, ("Skeleton Lock Sel", "SkeletonLockSel")))
        self.set_character_menu_checked("skeleton_lock_trs", self.component_boolean(character, ("Skeleton Lock Trs", "SkeletonLockTrs")))
        self.set_character_menu_checked("fk_lock_sel", self.component_boolean(control_set, ("FK Lock Sel", "FKLockSel")))
        self.set_character_menu_checked("fk_lock_trs", self.component_boolean(control_set, ("FK Lock Trs", "FKLockTrs")))
        self.set_character_menu_checked("reach_override", self.component_boolean(control_set, ("Reach Override", "ReachOverride")))
        self.set_character_menu_checked("stiffness_override", self.component_boolean(control_set, ("Stiffness Override", "StiffnessOverride")))
        actor_visible = self.component_boolean(actor, ("Visibility",), True)
        actor_skeleton = self.component_boolean(actor, ("SkeletonVisibility",), True)
        self.set_character_menu_checked("show_actor_all", actor_visible and actor_skeleton)
        self.set_character_menu_checked("show_actor_body", actor_visible)
        self.set_character_menu_checked("show_actor_skeleton", actor_skeleton)
        self.set_character_menu_checked("show_pivot_points", self.component_boolean(actor, ("PivotPointsVisibility",)))
        self.set_character_menu_checked("picker_ui_horizontal", not self.picker_ui_is_vertical())
        self.set_character_menu_checked("picker_ui_vertical", self.picker_ui_is_vertical())

    def unique_scene_name(self, base_name, components):
        existing = {component_name(component).lower() for component in components}
        if base_name.lower() not in existing:
            return base_name
        index = 1
        while (base_name + str(index)).lower() in existing:
            index += 1
        return base_name + str(index)

    def rename_component_dialog(self, component, title):
        if component is None:
            return
        name, accepted = QtWidgets.QInputDialog.getText(
            self, title, "Name:", text=component_name(component)
        )
        name = str(name).strip()
        if accepted and name:
            try:
                component.Name = name
            except Exception:
                component.LongName = name

    def confirm_delete(self, label):
        result = QtWidgets.QMessageBox.question(
            self, TOOL_NAME, "Delete %s?" % label,
            QtWidgets.QMessageBox.Yes | QtWidgets.QMessageBox.No,
            QtWidgets.QMessageBox.No,
        )
        return result == QtWidgets.QMessageBox.Yes

    def execute_character_menu_command(self, key, checked=False):
        character = get_current_character()
        actor = self.current_menu_actor()
        control_set = get_current_control_set(character)
        try:
            if key == "picker_ui_horizontal":
                self.set_picker_ui_layout(PICKER_UI_HORIZONTAL)
            elif key == "picker_ui_vertical":
                self.set_picker_ui_layout(PICKER_UI_VERTICAL)
            elif key == "load_animation":
                filename, _filter = QtWidgets.QFileDialog.getOpenFileName(self, "Load Character Animation", "", "FBX Files (*.fbx)")
                if filename:
                    loaded = FBApplication().LoadAnimationOnCharacter(
                        str(filename), character, FBFbxOptions(True), FBPlotOptions()
                    )
                    if not loaded:
                        raise RuntimeError("MotionBuilder could not load the character animation.")
            elif key == "save_animation":
                filename, _filter = QtWidgets.QFileDialog.getSaveFileName(self, "Save Character Animation", "", "FBX Files (*.fbx)")
                if filename:
                    filename = str(filename)
                    if not filename.lower().endswith(".fbx"):
                        filename += ".fbx"
                    options = FBFbxOptions(False)
                    options.SaveCharacter = False
                    options.SaveControlSet = True
                    try:
                        options.SaveCharacterExtensions = True
                    except Exception:
                        pass
                    FBApplication().SaveCharacterRigAndAnimation(filename, character, options)
            elif key == "create_actor":
                actor = FBActor(self.unique_scene_name("Actor", scene_actors()))
                FBApplication().CurrentActor = actor
            elif key == "create_control_rig":
                if not bool(character.CreateControlRig(True)):
                    raise RuntimeError("MotionBuilder could not create the control rig.")
            elif key == "define_skeleton":
                character = FBCharacter(self.unique_scene_name("Character", scene_characters()))
                FBApplication().CurrentCharacter = character
            elif key == "actor_lock":
                self.set_component_boolean(actor, ("Lock", "Locked"), checked)
            elif key == "actor_ik_manip":
                self.set_component_boolean(actor, ("IKManip",), checked)
            elif key == "actor_symmetry_t":
                self.set_component_boolean(actor, ("SymmetryEditTranslation",), checked)
            elif key == "actor_symmetry_r":
                self.set_component_boolean(actor, ("SymmetryEditRotation",), checked)
            elif key == "actor_symmetry_s":
                self.set_component_boolean(actor, ("SymmetryEditScaling",), checked)
            elif key == "switch_to_character":
                target = next((item for item in scene_characters() if same_component(getattr(item, "InputActor", None), actor)), None)
                if target is not None:
                    FBApplication().CurrentCharacter = target
            elif key == "definition_lock":
                if checked:
                    if not bool(character.SetCharacterizeOn(True)):
                        raise RuntimeError(character.GetCharacterizeError())
                else:
                    character.SetCharacterizeOff()
            elif key == "definition_rename":
                self.rename_component_dialog(character, "Rename Character Definition")
            elif key == "definition_delete":
                if self.confirm_delete(component_name(character)):
                    character.FBDelete()
            elif key == "definition_reset_properties":
                character.ResetProperties(FBCharacterResetProperties.kFBCharacterResetPropertiesDefinition)
            elif key == "mirror_matching":
                self.set_component_boolean(character, ("MirrorMode",), checked)
            elif key == "skeleton_lock_sel":
                self.set_component_boolean(character, ("Skeleton Lock Sel", "SkeletonLockSel"), checked)
            elif key == "skeleton_lock_trs":
                self.set_component_boolean(character, ("Skeleton Lock Trs", "SkeletonLockTrs"), checked)
            elif key == "switch_to_actor":
                target = getattr(character, "InputActor", None) or (scene_actors()[0] if scene_actors() else None)
                if target is not None:
                    FBApplication().CurrentActor = target
            elif key == "controls_stance":
                character.GoToStancePose(True, True)
            elif key == "controls_retarget":
                character.Retarget(False)
            elif key == "controls_rename":
                self.rename_component_dialog(control_set, "Rename Control Rig")
            elif key == "controls_delete":
                if self.confirm_delete(component_name(control_set)):
                    character.DisconnectControlRig()
                    try:
                        control_set.FBDelete()
                    except Exception:
                        pass
            elif key == "fk_lock_sel":
                self.set_component_boolean(control_set, ("FK Lock Sel", "FKLockSel"), checked)
            elif key == "fk_lock_trs":
                self.set_component_boolean(control_set, ("FK Lock Trs", "FKLockTrs"), checked)
            elif key == "reach_override":
                self.set_component_boolean(control_set, ("Reach Override", "ReachOverride"), checked)
            elif key == "stiffness_override":
                self.set_component_boolean(control_set, ("Stiffness Override", "StiffnessOverride"), checked)
            elif key == "bake_skeleton":
                self.bake_to_skeleton_with_settings()
            elif key == "bake_control_rig":
                self.bake_to_control_rig_with_settings()
            elif key == "select_ik":
                select_items([item for item in self.items if item.get("kind") == "ik"], True)
            elif key == "select_fk":
                select_items([item for item in self.items if item.get("kind") == "fk"], True)
            elif key == "select_skeleton":
                character.SelectModels(True, True, False, False)
            elif key == "show_ik":
                set_character_visibility(character, "SetIKVisibility", checked)
            elif key == "show_fk":
                set_character_visibility(character, "SetFKVisibility", checked)
            elif key == "show_skeleton":
                set_character_visibility(character, "SetSkeletonVisibility", checked)
            elif key == "show_floor_contact":
                for model in self.floor_contact_models(character):
                    self.set_component_boolean(model, ("Show", "Visibility"), checked)
            elif key == "show_actor_all":
                self.set_component_boolean(actor, ("Visibility",), checked)
                self.set_component_boolean(actor, ("SkeletonVisibility",), checked)
            elif key == "show_actor_body":
                self.set_component_boolean(actor, ("Visibility",), checked)
            elif key == "show_actor_skeleton":
                self.set_component_boolean(actor, ("SkeletonVisibility",), checked)
            elif key == "show_pivot_points":
                self.set_component_boolean(actor, ("PivotPointsVisibility",), checked)
            evaluate_scene()
        except Exception:
            FBMessageBox(TOOL_NAME, traceback.format_exc(), "OK")
        self.refresh_selector_ui()
        self.refresh_bake_ui()
        self.refresh_toolbar_ui()
        self.update()

    def restore_picker_window_position(self):
        window = self.character_menu_window
        position = self.character_menu_window_position
        self.character_menu_window = None
        self.character_menu_window_position = None
        if window is None or position is None:
            return
        try:
            if window.pos() != position:
                window.move(position)
        except Exception:
            pass

    def position_selector_controls(self):
        if self.character_combo is None or self.selector_toggle_button is None:
            return
        tool_width = self.logical_tool_width()
        if self.selector_area_collapsed:
            self.selector_toggle_button.setGeometry(
                self.logical_geometry(tool_width - SELECTOR_CHEVRON_WIDTH, 0, SELECTOR_CHEVRON_WIDTH, COLLAPSED_SELECTOR_HEIGHT)
            )
            return
        menu_width = 44
        right_left = menu_width + 4
        label_left = right_left
        combo_left = right_left + 61
        chevron_left = tool_width - SELECTOR_CHEVRON_WIDTH
        combo_width = max(30, chevron_left - combo_left - 2)
        self.character_menu_button.setGeometry(
            self.logical_geometry(0, SELECTOR_ROWS_TOP, menu_width, SELECTOR_ROW_HEIGHT * 2 - 4)
        )
        icon_size = max(8, int(round(42 * self.logical_scale())))
        self.character_menu_button.setIconSize(QtCore.QSize(icon_size, icon_size))
        self.character_label.setGeometry(self.logical_geometry(label_left, SELECTOR_ROWS_TOP, 58, 22))
        self.character_combo.setGeometry(self.logical_geometry(combo_left, SELECTOR_ROWS_TOP, combo_width, 22))
        source_top = SELECTOR_ROWS_TOP + SELECTOR_ROW_HEIGHT
        self.source_label.setGeometry(self.logical_geometry(label_left, source_top, 58, 22))
        self.source_combo.setGeometry(self.logical_geometry(combo_left, source_top, combo_width, 22))
        self.selector_toggle_button.setGeometry(
            self.logical_geometry(chevron_left, SELECTOR_ROWS_TOP, SELECTOR_CHEVRON_WIDTH, SELECTOR_ROW_HEIGHT * 2 - 4)
        )

    def bake_button_style(self):
        return (
            "QPushButton { color: #eeeeee; background: #3b3b3b; border: 1px solid #666666; padding: 2px 4px; }"
            "QPushButton:hover { background: #4b4b4b; border-color: #8d8d8d; }"
            "QPushButton:pressed { background: #252525; }"
            "QPushButton:disabled { color: #777777; background: #292929; border-color: #414141; }"
        )

    def create_bake_controls(self):
        skeleton_button = QtWidgets.QPushButton("Bake to Skeleton", self)
        skeleton_button.setObjectName("bake_to_skeleton")
        skeleton_button.setToolTip("Bake the current character animation to its skeleton")
        skeleton_button.setStyleSheet(self.bake_button_style())
        skeleton_button.clicked.connect(self.bake_to_skeleton)

        exact_bake_button = QtWidgets.QPushButton("Exact Bake Layers", self)
        exact_bake_button.setObjectName("exact_bake_layers")
        exact_bake_button.setToolTip(self.exact_bake_tooltip())
        exact_bake_button.setStyleSheet(self.bake_button_style())
        exact_bake_button.clicked.connect(self.exact_bake_layers)

        bake_menu_button = QtWidgets.QToolButton(self)
        bake_menu_button.setObjectName("bake_plot_menu")
        bake_menu_button.setText("...")
        bake_menu_button.setToolTip("Exact Bake Layers toggles and Character Bake (Plot) settings")
        bake_menu_button.setPopupMode(QtWidgets.QToolButton.InstantPopup)
        bake_menu_button.setStyleSheet(self.bake_button_style())
        bake_menu = QtWidgets.QMenu(bake_menu_button)
        bake_menu.setStyleSheet(self.character_menu_style())

        exact_settings = self.load_exact_bake_settings()
        exact_toggle_actions = {}
        for option_key, option_label in EXACT_BAKE_TOGGLE_SPECS:
            toggle_action = bake_menu.addAction(option_label)
            toggle_action.setCheckable(True)
            toggle_action.setChecked(bool(exact_settings.get(option_key, False)))
            toggle_action.toggled.connect(
                lambda checked, key=option_key: self.set_exact_bake_option(key, checked)
            )
            exact_toggle_actions[option_key] = toggle_action

        bake_menu.addSeparator()
        skeleton_action = bake_menu.addAction("Bake (Plot) To Skeleton...")
        skeleton_action.triggered.connect(self.bake_to_skeleton_with_settings)
        control_rig_action = bake_menu.addAction("Bake (Plot) To Control Rig...")
        control_rig_action.triggered.connect(self.bake_to_control_rig_with_settings)
        bake_menu.aboutToShow.connect(self.refresh_bake_menu_actions)
        bake_menu_button.setMenu(bake_menu)

        # Retain the QMenu wrapper.  MotionBuilder's PySide binding can destroy
        # C++ children of an unreferenced menu even when the tool button owns it.
        self.bake_plot_menu = bake_menu
        self.bake_buttons = {
            "skeleton": skeleton_button,
            "exact_layers": exact_bake_button,
            "menu": bake_menu_button,
        }
        self.exact_bake_menu_actions = exact_toggle_actions
        self.bake_menu_actions = {
            "skeleton": skeleton_action,
            "control_rig": control_rig_action,
        }

    def set_bake_menu_action_enabled(self, key, enabled):
        action = self.bake_menu_actions.get(key)
        try:
            if action is not None:
                action.setEnabled(bool(enabled))
        except Exception:
            # A native Qt menu can disappear during a host UI rebuild.  Its
            # state is cosmetic and must never interrupt an active bake.
            pass

    def exact_bake_settings_prefix(self):
        return "exactBakeSettings/"

    def load_exact_bake_settings(self):
        values = dict(DEFAULT_EXACT_BAKE_SETTINGS)
        prefix = self.exact_bake_settings_prefix()
        try:
            settings = self.picker_ui_settings()
            for key, default in DEFAULT_EXACT_BAKE_SETTINGS.items():
                value = settings.value(prefix + key, default)
                values[key] = self.bake_setting_bool(value, default)
        except Exception:
            pass
        return values

    def save_exact_bake_settings(self, values):
        normalized = dict(DEFAULT_EXACT_BAKE_SETTINGS)
        if values:
            for key, default in DEFAULT_EXACT_BAKE_SETTINGS.items():
                if key in values:
                    normalized[key] = self.bake_setting_bool(values[key], default)
        prefix = self.exact_bake_settings_prefix()
        try:
            settings = self.picker_ui_settings()
            for key, value in normalized.items():
                settings.setValue(prefix + key, bool(value))
            settings.sync()
        except Exception:
            pass
        return normalized

    def set_exact_bake_option(self, key, checked):
        if key not in DEFAULT_EXACT_BAKE_SETTINGS:
            return
        values = self.load_exact_bake_settings()
        values[key] = bool(checked)
        self.save_exact_bake_settings(values)
        exact_button = self.bake_buttons.get("exact_layers")
        if exact_button is not None:
            self._set_widget_tooltip_if_changed(
                exact_button,
                self.exact_bake_tooltip(values),
            )

    def exact_bake_tooltip(self, settings=None):
        cfg = self.load_exact_bake_settings() if settings is None else settings
        scope_label = "Selected" if cfg.get("selected_only") else "All Animated"
        density_label = "Per-Frame" if cfg.get("per_frame", True) else "Sparse + Adaptive"
        layer_label = "Merge to Base" if cfg.get("merge_to_base", True) else "New Layer + Mute"
        take_label = "All Takes" if cfg.get("all_takes") else "Current Take"
        return (
            "Bake all active animation layers into one layer with exact Hermite tangents "
            "(%s | %s | %s | %s)" % (scope_label, density_label, layer_label, take_label)
        )

    def refresh_bake_menu_actions(self):
        has_character = get_current_character() is not None
        self.set_bake_menu_action_enabled("skeleton", has_character)
        self.set_bake_menu_action_enabled("control_rig", has_character)
        exact_settings = self.load_exact_bake_settings()
        for key, action in self.exact_bake_menu_actions.items():
            try:
                if action is None:
                    continue
                target = bool(exact_settings.get(key, False))
                if action.isChecked() != target:
                    was_blocked = action.blockSignals(True)
                    try:
                        action.setChecked(target)
                    finally:
                        action.blockSignals(was_blocked)
            except Exception:
                pass

    def bake_settings_prefix(self, plot_to_skeleton):
        return "bakeSettings/skeleton/" if plot_to_skeleton else "bakeSettings/controlRig/"

    def bake_setting_bool(self, value, default):
        if isinstance(value, str):
            return value.strip().lower() in ("1", "true", "yes", "on")
        if value is None:
            return bool(default)
        return bool(value)

    def load_bake_settings(self, plot_to_skeleton):
        values = dict(DEFAULT_CHARACTER_PLOT_SETTINGS)
        prefix = self.bake_settings_prefix(plot_to_skeleton)
        try:
            settings = self.picker_ui_settings()
            for key, default in DEFAULT_CHARACTER_PLOT_SETTINGS.items():
                value = settings.value(prefix + key, default)
                values[key] = value if key == "rotation_filter" else self.bake_setting_bool(value, default)
        except Exception:
            pass
        return normalized_character_plot_settings(values)

    def save_bake_settings(self, plot_to_skeleton, values):
        values = normalized_character_plot_settings(values)
        prefix = self.bake_settings_prefix(plot_to_skeleton)
        try:
            settings = self.picker_ui_settings()
            for key, value in values.items():
                settings.setValue(prefix + key, value)
            settings.sync()
        except Exception:
            pass
        return values

    def transport_fps_label(self):
        try:
            player = FBPlayerControl()
            value = float(player.GetTransportFpsValue(player.GetTransportFps()))
            return "%.3g" % value
        except Exception:
            return "current transport"

    def edit_bake_settings(self, plot_to_skeleton):
        values = self.load_bake_settings(plot_to_skeleton)
        destination = "Skeleton" if plot_to_skeleton else "Control Rig"
        dialog = QtWidgets.QDialog(self)
        dialog.setObjectName("bake_plot_settings_dialog")
        dialog.setWindowTitle("Bake (Plot) To " + destination)
        dialog.setModal(True)
        dialog.setMinimumWidth(320)
        layout = QtWidgets.QVBoxLayout(dialog)
        summary = QtWidgets.QLabel(
            "Sampling is one key per frame at the active transport rate: %s fps."
            % self.transport_fps_label(),
            dialog,
        )
        summary.setWordWrap(True)
        layout.addWidget(summary)
        destination_note = QtWidgets.QLabel(
            "Skeleton bake plots translation on the root only."
            if plot_to_skeleton else "Control Rig bake plots translations on all controls.",
            dialog,
        )
        destination_note.setWordWrap(True)
        destination_note.setStyleSheet("color: #bbbbbb;")
        layout.addWidget(destination_note)

        options_layout = QtWidgets.QFormLayout()
        plot_all_takes = QtWidgets.QCheckBox("Plot all takes", dialog)
        plot_all_takes.setChecked(values["plot_all_takes"])
        use_key_reducer = QtWidgets.QCheckBox("Use constant key reducer", dialog)
        use_key_reducer.setChecked(values["use_constant_key_reducer"])
        keep_one_key = QtWidgets.QCheckBox("Keep one key after reduction", dialog)
        keep_one_key.setChecked(values["constant_key_reducer_keep_one_key"])
        precise_discontinuities = QtWidgets.QCheckBox("Precise time discontinuities", dialog)
        precise_discontinuities.setChecked(values["precise_time_discontinuities"])
        locked_properties = QtWidgets.QCheckBox("Plot locked properties", dialog)
        locked_properties.setChecked(values["plot_locked_properties"])
        aux_effectors = QtWidgets.QCheckBox("Plot auxiliary effectors", dialog)
        aux_effectors.setChecked(values["plot_aux_effectors"])
        evaluate_deformation = QtWidgets.QCheckBox("Evaluate deformation", dialog)
        evaluate_deformation.setChecked(values["evaluate_deformation"])
        rotation_filter = QtWidgets.QComboBox(dialog)
        for key, label, _enum_name in ROTATION_FILTER_ITEMS:
            rotation_filter.addItem(label, key)
        rotation_filter.setCurrentIndex(max(0, rotation_filter.findData(values["rotation_filter"])))
        use_key_reducer.toggled.connect(keep_one_key.setEnabled)
        keep_one_key.setEnabled(use_key_reducer.isChecked())
        options_layout.addRow(plot_all_takes)
        options_layout.addRow(use_key_reducer)
        options_layout.addRow(keep_one_key)
        options_layout.addRow(precise_discontinuities)
        options_layout.addRow(locked_properties)
        options_layout.addRow(aux_effectors)
        options_layout.addRow(evaluate_deformation)
        options_layout.addRow("Rotation filter", rotation_filter)
        layout.addLayout(options_layout)

        buttons_layout = QtWidgets.QHBoxLayout()
        buttons_layout.addStretch(1)
        cancel_button = QtWidgets.QPushButton("Cancel", dialog)
        bake_button = QtWidgets.QPushButton("Bake", dialog)
        cancel_button.clicked.connect(dialog.reject)
        bake_button.clicked.connect(dialog.accept)
        buttons_layout.addWidget(cancel_button)
        buttons_layout.addWidget(bake_button)
        layout.addLayout(buttons_layout)
        try:
            accepted = dialog.exec() == QtWidgets.QDialog.Accepted
        except AttributeError:
            accepted = dialog.exec_() == QtWidgets.QDialog.Accepted
        if not accepted:
            return None
        return self.save_bake_settings(
            plot_to_skeleton,
            {
                "plot_all_takes": plot_all_takes.isChecked(),
                "use_constant_key_reducer": use_key_reducer.isChecked(),
                "constant_key_reducer_keep_one_key": keep_one_key.isChecked(),
                "precise_time_discontinuities": precise_discontinuities.isChecked(),
                "plot_locked_properties": locked_properties.isChecked(),
                "plot_aux_effectors": aux_effectors.isChecked(),
                "evaluate_deformation": evaluate_deformation.isChecked(),
                "rotation_filter": rotation_filter.currentData(),
            },
        )

    def position_bake_controls(self):
        if not self.bake_buttons:
            return
        gap = 4
        menu_width = 24
        tool_width = self.logical_tool_width()
        bake_top = self.logical_bake_row_top()
        button_width = (tool_width - menu_width - gap * 2) * 0.5
        self.bake_buttons["skeleton"].setGeometry(
            self.logical_geometry(0, bake_top, button_width, BAKE_ROW_HEIGHT)
        )
        self.bake_buttons["exact_layers"].setGeometry(
            self.logical_geometry(button_width + gap, bake_top, button_width, BAKE_ROW_HEIGHT)
        )
        self.bake_buttons["menu"].setGeometry(
            self.logical_geometry(button_width * 2 + gap * 2, bake_top, menu_width, BAKE_ROW_HEIGHT)
        )

    @staticmethod
    def _set_widget_enabled_if_changed(widget, enabled):
        target = bool(enabled)
        try:
            if widget.isEnabled() != target:
                widget.setEnabled(target)
        except Exception:
            widget.setEnabled(target)

    @staticmethod
    def _set_widget_text_if_changed(widget, text):
        try:
            if widget.text() != text:
                widget.setText(text)
        except Exception:
            widget.setText(text)

    @staticmethod
    def _set_widget_tooltip_if_changed(widget, tooltip):
        try:
            if widget.toolTip() != tooltip:
                widget.setToolTip(tooltip)
        except Exception:
            widget.setToolTip(tooltip)

    def refresh_bake_ui(self, character=_UNSET, keying_mode=_UNSET):
        if character is _UNSET:
            character = get_current_character()
        del keying_mode
        skeleton_button = self.bake_buttons["skeleton"]
        exact_bake_button = self.bake_buttons["exact_layers"]
        bake_menu_button = self.bake_buttons["menu"]
        if self.bake_in_progress:
            self._set_widget_enabled_if_changed(skeleton_button, False)
            self._set_widget_enabled_if_changed(exact_bake_button, False)
            self._set_widget_enabled_if_changed(bake_menu_button, False)
            self.set_bake_menu_action_enabled("skeleton", False)
            self.set_bake_menu_action_enabled("control_rig", False)
            return

        has_character = character is not None
        has_take = current_take_or_default() is not None
        self._set_widget_enabled_if_changed(skeleton_button, has_character)
        self.set_bake_menu_action_enabled("skeleton", has_character)
        self.set_bake_menu_action_enabled("control_rig", has_character)
        self._set_widget_enabled_if_changed(exact_bake_button, has_take)
        self._set_widget_enabled_if_changed(bake_menu_button, True)
        self._set_widget_tooltip_if_changed(
            exact_bake_button,
            self.exact_bake_tooltip(),
        )

    def exact_bake_layers(self, settings=None):
        take = current_take_or_default()
        if take is None:
            return
        cfg = self.load_exact_bake_settings() if settings is None else settings
        self.bake_in_progress = True
        try:
            self.refresh_bake_ui()
            QtWidgets.QApplication.processEvents()
            exact_bake = _import_exact_bake()
            result = exact_bake.bake_take_layers_exact(take, cfg)
            if not result or int(result.get("baked_properties", 0)) == 0:
                FBMessageBox(TOOL_NAME, "No animated properties found to bake.", "OK")
        except Exception:
            FBMessageBox(TOOL_NAME, traceback.format_exc(), "OK")
        finally:
            self.bake_in_progress = False
            evaluate_scene()
            self.refresh_selector_ui()
            self.refresh_bake_ui()
            self.refresh_toolbar_ui()
            self.refresh_slider_ui()
            self.update()

    def run_character_bake(self, plot_where, plot_to_skeleton=False, settings=None):
        global _LAST_UI_KEYING_MODE
        character = get_current_character()
        if character is None:
            return
        original_mode = current_character_keying_mode(character)
        self.bake_in_progress = True
        try:
            self.refresh_bake_ui()
            QtWidgets.QApplication.processEvents()
            baked = plot_current_character(plot_where, plot_to_skeleton, settings)
            if not baked:
                FBMessageBox(TOOL_NAME, "MotionBuilder could not complete the bake.", "OK")
        except Exception:
            FBMessageBox(TOOL_NAME, traceback.format_exc(), "OK")
        finally:
            if original_mode is not None:
                try:
                    character.KeyingMode = original_mode
                    _LAST_UI_KEYING_MODE = original_mode
                except Exception:
                    pass
            self.bake_in_progress = False
            evaluate_scene()
            self.refresh_selector_ui()
            self.refresh_bake_ui()
            self.refresh_toolbar_ui()
            self.refresh_slider_ui()
            self.update()

    def bake_to_skeleton(self):
        self.run_character_bake(FBCharacterPlotWhere.kFBCharacterPlotOnSkeleton, True)

    def bake_to_skeleton_with_settings(self):
        settings = self.edit_bake_settings(True)
        if settings is not None:
            self.run_character_bake(
                FBCharacterPlotWhere.kFBCharacterPlotOnSkeleton,
                True,
                settings,
            )

    def can_bake_to_control_rig(self, character):
        if character is None:
            return False
        mode = current_character_keying_mode(character)
        try:
            scoped_mode = mode in (
                FBCharacterKeyingMode.kFBCharacterKeyingBodyPart,
                FBCharacterKeyingMode.kFBCharacterKeyingSelection,
            )
        except Exception:
            scoped_mode = False
        source_kind, _source_component = character_source_state(character)
        return (
            get_current_control_set(character) is not None
            and (not scoped_mode or (
                source_kind == "control_rig" and has_selected_bake_scope(character)
            ))
        )

    def bake_to_control_rig(self, settings=None):
        character = get_current_character()
        if not self.can_bake_to_control_rig(character):
            self.refresh_bake_ui()
            return
        self.run_character_bake(
            FBCharacterPlotWhere.kFBCharacterPlotOnControlRig,
            False,
            settings,
        )

    def bake_to_control_rig_with_settings(self):
        settings = self.edit_bake_settings(False)
        if settings is not None:
            self.bake_to_control_rig(settings)

    def toolbar_button_style(self):
        return TOOLBAR_BUTTON_STYLE

    def create_toolbar_controls(self, resource_dir):
        checkable_names = {
            "ik_visibility", "fk_visibility", "skeleton_visibility",
            "key_full_body", "key_full_body_no_pull", "key_body_part", "key_selection",
            "pin_translation", "pin_rotation", "release_all_pins", "walk_in_place",
        }
        keying_names = {
            "key_full_body", "key_full_body_no_pull", "key_body_part", "key_selection",
        }
        for name, icon_filename, tooltip in TOOLBAR_BUTTON_SPECS:
            button = QtWidgets.QToolButton(self)
            button.setObjectName("character_control_" + name)
            button.setToolTip(tooltip)
            button.setAutoRaise(False)
            button.setCheckable(name in checkable_names)
            button.setStyleSheet(self.toolbar_button_style())
            button.setIcon(toolbar_icon_for_filename(resource_dir, icon_filename))
            if name in keying_names:
                self.keying_button_group.addButton(button)
            self.toolbar_buttons[name] = button

        self.toolbar_buttons["ik_visibility"].clicked.connect(
            lambda checked=False: self.on_visibility_clicked("SetIKVisibility", checked)
        )
        self.toolbar_buttons["fk_visibility"].clicked.connect(
            lambda checked=False: self.on_visibility_clicked("SetFKVisibility", checked)
        )
        self.toolbar_buttons["skeleton_visibility"].clicked.connect(
            lambda checked=False: self.on_visibility_clicked("SetSkeletonVisibility", checked)
        )
        self.toolbar_buttons["key_full_body"].clicked.connect(
            lambda checked=False: self.on_keying_mode_clicked("kFBCharacterKeyingFullBody")
        )
        self.toolbar_buttons["key_full_body_no_pull"].clicked.connect(
            lambda checked=False: self.on_keying_mode_clicked("kFBCharacterKeyingFullBodyNoPull")
        )
        self.toolbar_buttons["key_body_part"].clicked.connect(
            lambda checked=False: self.on_keying_mode_clicked("kFBCharacterKeyingBodyPart")
        )
        self.toolbar_buttons["key_selection"].clicked.connect(
            lambda checked=False: self.on_keying_mode_clicked("kFBCharacterKeyingSelection")
        )
        self.toolbar_buttons["pin_translation"].clicked.connect(
            lambda checked=False: self.on_pin_clicked(True)
        )
        self.toolbar_buttons["pin_rotation"].clicked.connect(
            lambda checked=False: self.on_pin_clicked(False)
        )
        self.toolbar_buttons["release_all_pins"].toggled.connect(self.on_pin_bypass_toggled)
        self.toolbar_buttons["stance_pose"].clicked.connect(self.go_to_stance_pose)
        self.toolbar_buttons["walk_in_place"].toggled.connect(self.on_walk_in_place_toggled)

        self.pinning_preset_menu = QtWidgets.QMenu(self)
        self.pinning_preset_menu.setStyleSheet(
            "QMenu { color: #eeeeee; background: #303030; border: 1px solid #666; }"
            "QMenu::item:selected { background: #4f7195; }"
            "QMenu::item:disabled { color: #777777; }"
        )
        self.pinning_preset_menu.aboutToShow.connect(self.rebuild_pinning_preset_menu)
        preset_button = self.toolbar_buttons["pinning_presets"]
        preset_button.setMenu(self.pinning_preset_menu)
        preset_button.setPopupMode(QtWidgets.QToolButton.InstantPopup)

    def position_toolbar_controls(self):
        vertical = self.picker_ui_is_vertical()
        count = max(1, len(TOOLBAR_BUTTON_SPECS))
        background_top = self.logical_background_top()
        button_width = 18.0 if count > 12 else 19.0
        horizontal_step = (
            float(BACKGROUND_WIDTH - button_width) / float(max(1, count - 1))
            if count > 1
            else 0.0
        )
        for index, (name, _icon_filename, _tooltip) in enumerate(TOOLBAR_BUTTON_SPECS):
            button = self.toolbar_buttons.get(name)
            if button is None:
                continue
            if vertical:
                button_size = 22.0
                slot_height = float(BACKGROUND_HEIGHT) / float(count)
                left = (VERTICAL_TOOLBAR_WIDTH - button_size) * 0.5
                top = background_top + slot_height * (index + 0.5) - button_size * 0.5
                button.setGeometry(self.logical_geometry(left, top, button_size, button_size))
                logical_icon_size = 18
            else:
                left = index * horizontal_step
                button.setGeometry(
                    self.logical_geometry(left, self.logical_toolbar_top(), button_width, TOOLBAR_HEIGHT)
                )
                logical_icon_size = 16 if count > 12 else 17
            icon_size = max(6, int(round(logical_icon_size * self.logical_scale())))
            button.setIconSize(QtCore.QSize(icon_size, icon_size))

    def set_toolbar_checked(self, name, checked):
        button = self.toolbar_buttons[name]
        target = bool(checked)
        if bool(button.isChecked()) == target:
            return
        button.blockSignals(True)
        button.setChecked(target)
        button.blockSignals(False)

    def refresh_toolbar_ui(self, character=_UNSET, keying_mode=_UNSET):
        if character is _UNSET:
            character = get_current_character()
        if keying_mode is _UNSET:
            keying_mode = current_character_keying_mode(character)
        if self.pin_bypass_active and not same_component(character, self.pin_bypass_character):
            self.restore_pin_bypass()
        has_character = character is not None
        for button_name, button in self.toolbar_buttons.items():
            if button_name in ("pin_translation", "pin_rotation"):
                continue
            self._set_widget_enabled_if_changed(button, has_character)

        self.set_toolbar_checked("ik_visibility", character_visibility(character, "GetIKVisibility"))
        self.set_toolbar_checked("fk_visibility", character_visibility(character, "GetFKVisibility"))
        self.set_toolbar_checked("skeleton_visibility", character_visibility(character, "GetSkeletonVisibility"))
        bypassing_current_character = self.pin_bypass_active and same_component(character, self.pin_bypass_character)
        self.set_toolbar_checked("release_all_pins", bypassing_current_character)
        self.set_toolbar_checked(
            "walk_in_place",
            is_walk_in_place_active(character) if has_character else False,
        )
        refresh_character_controls_walk_in_place_button(character)

        mode = keying_mode
        if mode is None and character is not None:
            try:
                # Display MotionBuilder's normal initial state without calling
                # the native keying-mode getter, which initializes Character
                # Controls.  This is presentation-only; it does not write the
                # character until the user clicks a keying-mode button.
                mode = FBCharacterKeyingMode.kFBCharacterKeyingFullBody
            except Exception:
                pass
        mode_names = (
            ("key_full_body", "kFBCharacterKeyingFullBody"),
            ("key_full_body_no_pull", "kFBCharacterKeyingFullBodyNoPull"),
            ("key_body_part", "kFBCharacterKeyingBodyPart"),
            ("key_selection", "kFBCharacterKeyingSelection"),
        )
        for button_name, enum_name in mode_names:
            try:
                checked = mode == getattr(FBCharacterKeyingMode, enum_name)
            except Exception:
                checked = False
            self.set_toolbar_checked(button_name, checked)

        selected_ids = picker_effector_ids(character, True) if has_character else []
        for button_name, state_method in (
            ("pin_translation", "IsTranslationPin"),
            ("pin_rotation", "IsRotationPin"),
        ):
            button = self.toolbar_buttons[button_name]
            pin_enabled = bool(selected_ids) and not bypassing_current_character
            self._set_widget_enabled_if_changed(button, pin_enabled)
            states = []
            for effector_id in selected_ids:
                try:
                    states.append(bool(getattr(character, state_method)(effector_id)))
                except Exception:
                    states.append(False)
            checked = bool(states) and all(states)
            self.set_toolbar_checked(button_name, checked)
            slider_pin_button = self.slider_pin_buttons.get(button_name)
            if slider_pin_button is not None:
                self._set_widget_enabled_if_changed(slider_pin_button, pin_enabled)
                if bool(slider_pin_button.isChecked()) != checked:
                    slider_pin_button.blockSignals(True)
                    slider_pin_button.setChecked(checked)
                    slider_pin_button.blockSignals(False)

    def on_visibility_clicked(self, setter_name, checked):
        try:
            set_character_visibility(get_current_character(), setter_name, checked)
        except Exception:
            FBMessageBox(TOOL_NAME, traceback.format_exc(), "OK")
        self.refresh_bake_ui()
        self.refresh_toolbar_ui()
        self.update()

    def on_keying_mode_clicked(self, enum_name):
        global _LAST_UI_KEYING_MODE
        character = get_current_character()
        if character is None:
            return
        try:
            mode = getattr(FBCharacterKeyingMode, enum_name)
            character.KeyingMode = mode
            _LAST_UI_KEYING_MODE = mode
            evaluate_scene()
        except Exception:
            FBMessageBox(TOOL_NAME, traceback.format_exc(), "OK")
        self.refresh_bake_ui()
        self.refresh_toolbar_ui()
        self.update()

    def on_pin_clicked(self, translation):
        character = get_current_character()
        effector_ids = picker_effector_ids(character, True)
        if character is None or not effector_ids:
            return
        state_method = "IsTranslationPin" if translation else "IsRotationPin"
        set_method = "SetTranslationPin" if translation else "SetRotationPin"
        try:
            current_states = [bool(getattr(character, state_method)(effector_id)) for effector_id in effector_ids]
            new_state = not all(current_states)
            for effector_id in effector_ids:
                getattr(character, set_method)(effector_id, new_state)
            evaluate_scene()
        except Exception:
            FBMessageBox(TOOL_NAME, traceback.format_exc(), "OK")
        self.refresh_toolbar_ui()
        self.update()

    def set_character_pinning_enabled(self, character, enabled):
        if character is None:
            return
        for effector_id in picker_effector_ids(character):
            character.SetTranslationPin(effector_id, bool(enabled))
            character.SetRotationPin(effector_id, bool(enabled))

    def restore_pin_bypass(self):
        if not self.pin_bypass_active:
            return
        character = self.pin_bypass_character
        snapshot = list(self.pin_bypass_snapshot)
        self.pin_bypass_active = False
        self.pin_bypass_character = None
        self.pin_bypass_snapshot = []
        try:
            if character is not None:
                for effector_id, translation_pinned, rotation_pinned in snapshot:
                    character.SetTranslationPin(effector_id, translation_pinned)
                    character.SetRotationPin(effector_id, rotation_pinned)
                evaluate_scene()
        except Exception:
            FBMessageBox(TOOL_NAME, traceback.format_exc(), "OK")

    def discard_pin_bypass(self):
        self.pin_bypass_active = False
        self.pin_bypass_character = None
        self.pin_bypass_snapshot = []
        if "release_all_pins" in self.toolbar_buttons:
            self.set_toolbar_checked("release_all_pins", False)

    def on_pin_bypass_toggled(self, checked):
        character = get_current_character()
        if checked and character is None:
            self.set_toolbar_checked("release_all_pins", False)
            return
        try:
            if checked:
                if self.pin_bypass_active:
                    self.restore_pin_bypass()
                snapshot = []
                for effector_id in picker_effector_ids(character):
                    snapshot.append((
                        effector_id,
                        bool(character.IsTranslationPin(effector_id)),
                        bool(character.IsRotationPin(effector_id)),
                    ))
                self.pin_bypass_character = character
                self.pin_bypass_snapshot = snapshot
                self.pin_bypass_active = True
                self.set_character_pinning_enabled(character, False)
            else:
                self.restore_pin_bypass()
            evaluate_scene()
        except Exception:
            self.restore_pin_bypass()
            FBMessageBox(TOOL_NAME, traceback.format_exc(), "OK")
        self.refresh_toolbar_ui()
        self.update()

    def permanently_release_all_pinning(self):
        character = get_current_character()
        if character is None:
            return
        try:
            if self.pin_bypass_active:
                if same_component(character, self.pin_bypass_character):
                    self.discard_pin_bypass()
                else:
                    self.restore_pin_bypass()
            self.set_character_pinning_enabled(character, False)
            evaluate_scene()
        except Exception:
            FBMessageBox(TOOL_NAME, traceback.format_exc(), "OK")
        self.refresh_toolbar_ui()
        self.update()

    def go_to_stance_pose(self):
        character = get_current_character()
        if character is None:
            return
        try:
            character.GoToStancePose(True, True)
            evaluate_scene()
        except Exception:
            FBMessageBox(TOOL_NAME, traceback.format_exc(), "OK")
        self.update()

    def on_walk_in_place_toggled(self, checked):
        character = get_current_character()
        if character is None:
            self.set_toolbar_checked("walk_in_place", False)
            return
        try:
            if checked:
                enable_walk_in_place(character)
            else:
                disable_walk_in_place(character)
        except Exception:
            FBMessageBox(TOOL_NAME, traceback.format_exc(), "OK")
        self.refresh_toolbar_ui()
        self.update()

    def rebuild_pinning_preset_menu(self):
        self.pinning_preset_menu.clear()
        names = saved_pinning_preset_names()
        if names:
            for name in names:
                action = self.pinning_preset_menu.addAction(name)
                action.triggered.connect(lambda checked=False, preset_name=name: self.load_pinning_preset(preset_name))
        else:
            empty_action = self.pinning_preset_menu.addAction("No saved presets")
            empty_action.setEnabled(False)
        self.pinning_preset_menu.addSeparator()
        self.pinning_preset_menu.addAction("Create Preset...").triggered.connect(self.create_pinning_preset)
        rename_action = self.pinning_preset_menu.addAction("Rename Preset...")
        rename_action.setEnabled(bool(names))
        rename_action.triggered.connect(self.rename_pinning_preset)
        delete_action = self.pinning_preset_menu.addAction("Delete Preset...")
        delete_action.setEnabled(bool(names))
        delete_action.triggered.connect(self.delete_pinning_preset)
        self.pinning_preset_menu.addSeparator()
        self.pinning_preset_menu.addAction("Release All Pinning").triggered.connect(
            self.permanently_release_all_pinning
        )

    def load_pinning_preset(self, preset_name):
        try:
            loaded = load_custom_pinning_preset(get_current_character(), preset_name)
            if not loaded:
                loaded = bool(FBLoadCharacterPinningPreset(str(preset_name)))
            if not loaded:
                raise RuntimeError("MotionBuilder could not load pinning preset: " + str(preset_name))
            evaluate_scene()
        except Exception:
            FBMessageBox(TOOL_NAME, traceback.format_exc(), "OK")
        self.refresh_toolbar_ui()
        self.update()

    def create_pinning_preset(self):
        name, accepted = QtWidgets.QInputDialog.getText(self, "Create Pinning Preset", "Preset name:")
        name = str(name).strip()
        if not accepted or not name:
            return
        try:
            saved = bool(FBSaveCharacterPinningPreset(name, True))
            if not saved:
                saved = save_custom_pinning_preset(get_current_character(), name)
            if not saved:
                raise RuntimeError("MotionBuilder could not save the pinning preset.")
        except Exception:
            FBMessageBox(TOOL_NAME, traceback.format_exc(), "OK")

    def rename_pinning_preset(self):
        names = saved_pinning_preset_names()
        if not names:
            return
        old_name, accepted = QtWidgets.QInputDialog.getItem(
            self, "Rename Pinning Preset", "Preset:", names, 0, False
        )
        if not accepted:
            return
        old_name = str(old_name)
        new_name, accepted = QtWidgets.QInputDialog.getText(
            self, "Rename Pinning Preset", "New name:", text=old_name
        )
        new_name = str(new_name).strip()
        if not accepted or not new_name or new_name == old_name:
            return
        if any(name.lower() == new_name.lower() for name in names):
            FBMessageBox(TOOL_NAME, "A pinning preset named '%s' already exists." % new_name, "OK")
            return
        try:
            renamed = rename_pinning_preset(get_current_character(), old_name, new_name)
            if not renamed:
                raise RuntimeError("MotionBuilder could not rename pinning preset: " + old_name)
        except Exception:
            FBMessageBox(TOOL_NAME, traceback.format_exc(), "OK")

    def delete_pinning_preset(self):
        names = saved_pinning_preset_names()
        if not names:
            return
        name, accepted = QtWidgets.QInputDialog.getItem(
            self, "Delete Pinning Preset", "Preset:", names, 0, False
        )
        if not accepted:
            return
        try:
            deleted = delete_custom_pinning_preset(str(name))
            if not deleted:
                deleted = bool(FBDeleteCharacterPinningPreset(str(name)))
            if not deleted:
                raise RuntimeError("MotionBuilder could not delete pinning preset: " + str(name))
        except Exception:
            FBMessageBox(TOOL_NAME, traceback.format_exc(), "OK")

    def refresh_selector_ui(self):
        if self.updating_selector_ui:
            return
        self.updating_selector_ui = True
        try:
            current_character = get_current_character()
            character_options = scene_characters()
            current_index = -1
            for index, character in enumerate(character_options):
                if same_component(character, current_character):
                    current_index = index
            character_signature = (
                tuple(component_name(character) for character in character_options),
                component_name(current_character),
            )
            self.character_options = character_options
            if character_signature != self.character_selector_signature:
                self.character_selector_signature = character_signature
                self.character_combo.blockSignals(True)
                self.character_combo.clear()
                for character in self.character_options:
                    self.character_combo.addItem(component_name(character))
                if not self.character_options:
                    self.character_combo.addItem("No Character")
                    self.character_combo.setCurrentIndex(0)
                    self.character_combo.setEnabled(False)
                else:
                    self.character_combo.setEnabled(True)
                    self.character_combo.setCurrentIndex(max(0, current_index))
                self.character_combo.blockSignals(False)

            source_options = source_options_for_character(current_character) if current_character is not None else []
            source_kind, source_component = character_source_state(current_character)
            source_index = -1
            for index, (label, option_kind, option_component) in enumerate(source_options):
                if option_kind == source_kind and (
                    option_kind in ("none", "control_rig") or same_component(option_component, source_component)
                ):
                    source_index = index
            source_signature = (
                tuple((label, kind, component_name(component)) for label, kind, component in source_options),
                source_kind,
                component_name(source_component),
            )
            self.source_options = source_options
            if source_signature != self.source_selector_signature:
                self.source_selector_signature = source_signature
                self.source_combo.blockSignals(True)
                self.source_combo.clear()
                for label, _option_kind, _option_component in self.source_options:
                    self.source_combo.addItem(label)
                if not self.source_options:
                    self.source_combo.addItem("None")
                    self.source_combo.setCurrentIndex(0)
                    self.source_combo.setEnabled(False)
                else:
                    self.source_combo.setEnabled(True)
                    self.source_combo.setCurrentIndex(max(0, source_index))
                self.source_combo.blockSignals(False)
        finally:
            self.updating_selector_ui = False

    def on_character_combo_changed(self, index):
        global _FK_MODEL_CACHE
        if self.updating_selector_ui or index < 0 or index >= len(self.character_options):
            return
        try:
            self.restore_pin_bypass()
            FBApplication().CurrentCharacter = self.character_options[index]
            _FK_MODEL_CACHE = {"control_set": None, "models": {}, "updated_at": 0.0}
            evaluate_scene()
            self.refresh_selector_ui()
            self.refresh_bake_ui()
            self.refresh_toolbar_ui()
            self.refresh_slider_ui()
            self.update()
        except Exception:
            FBMessageBox(TOOL_NAME, traceback.format_exc(), "OK")

    def on_source_combo_changed(self, index):
        global _FK_MODEL_CACHE
        if self.updating_selector_ui or index < 0 or index >= len(self.source_options):
            return
        try:
            _label, source_kind, source_component = self.source_options[index]
            apply_character_source(get_current_character(), source_kind, source_component)
            _FK_MODEL_CACHE = {"control_set": None, "models": {}, "updated_at": 0.0}
            self.refresh_selector_ui()
            self.refresh_bake_ui()
            self.refresh_toolbar_ui()
            self.refresh_slider_ui()
            self.update()
        except Exception:
            FBMessageBox(TOOL_NAME, traceback.format_exc(), "OK")

    def create_slider_controls(self):
        popup_scale = SLIDER_POPUP_SCALE
        scaled = lambda value: max(1, int(round(float(value) * popup_scale)))
        popup_flags = QtCore.Qt.Tool | QtCore.Qt.FramelessWindowHint
        self.slider_popup_menu = QtWidgets.QFrame(self, popup_flags)
        self.slider_popup_menu.setObjectName("ik_effector_slider_menu")
        self.slider_popup_menu.setStyleSheet(
            "QFrame#ik_effector_slider_menu { color: #eeeeee; background: #2b2b2b; border: 1px solid #666666; }"
        )
        self.slider_popup_menu.setAttribute(QtCore.Qt.WA_ShowWithoutActivating, True)

        self.slider_popup_widget = QtWidgets.QWidget(self.slider_popup_menu)
        self.slider_popup_widget.setObjectName("ik_effector_slider_widget")
        self.slider_popup_widget.setStyleSheet("background: #2b2b2b;")
        self.slider_key_context_menu = QtWidgets.QMenu(self)
        self.slider_key_context_menu.setObjectName("slider_key_context_menu")
        self.slider_key_context_menu.setStyleSheet(self.character_menu_style())
        self.slider_key_context_action = QtGui.QAction(
            "Remove All Keys in This Take", self.slider_key_context_menu
        )
        self.slider_key_context_menu.addAction(self.slider_key_context_action)
        self.slider_key_context_action.triggered.connect(self.remove_all_slider_property_keys)
        frame_layout = QtWidgets.QVBoxLayout(self.slider_popup_menu)
        frame_layout.setContentsMargins(0, 0, 0, 0)
        popup_layout = QtWidgets.QVBoxLayout(self.slider_popup_widget)
        popup_layout.setContentsMargins(scaled(8), scaled(6), scaled(8), scaled(7))
        popup_layout.setSpacing(scaled(4))
        frame_layout.addWidget(self.slider_popup_widget)

        pin_row_widget = QtWidgets.QWidget(self.slider_popup_widget)
        pin_row_widget.setObjectName("effector_slider_pin_row")
        pin_row_widget.setStyleSheet("background: transparent;")
        pin_row_layout = QtWidgets.QHBoxLayout(pin_row_widget)
        pin_row_layout.setContentsMargins(0, 0, 0, 0)
        pin_row_layout.setSpacing(scaled(4))
        pin_row_layout.addStretch(1)
        for button_name, tooltip, translation in (
            ("pin_translation", "Pin Translation on selected IK effectors", True),
            ("pin_rotation", "Pin Rotation on selected IK effectors", False),
        ):
            pin_button = QtWidgets.QToolButton(pin_row_widget)
            pin_button.setObjectName("effector_slider_" + button_name)
            pin_button.setToolTip(tooltip)
            pin_button.setAutoRaise(False)
            pin_button.setCheckable(True)
            pin_button.setStyleSheet(self.toolbar_button_style())
            pin_button.setIcon(self.toolbar_buttons[button_name].icon())
            pin_button.setFixedSize(scaled(30), scaled(22))
            pin_button.setIconSize(QtCore.QSize(scaled(18), scaled(18)))
            pin_button.clicked.connect(
                lambda checked=False, is_translation=translation: self.on_pin_clicked(is_translation)
            )
            pin_row_layout.addWidget(pin_button)
            self.slider_pin_buttons[button_name] = pin_button
        pin_row_layout.addStretch(1)
        popup_layout.addWidget(pin_row_widget)

        self.slider_context_label = QtWidgets.QLabel("IK Effector", self.slider_popup_widget)
        self.slider_context_label.setAlignment(QtCore.Qt.AlignCenter)
        self.slider_context_label.setStyleSheet(
            "color: #d9d9d9; background: transparent; font-size: %dpx;" % scaled(12)
        )
        self.slider_context_label.setMinimumHeight(scaled(18))
        popup_layout.addWidget(self.slider_context_label)

        for display_name, property_name in EFFECTOR_SLIDER_SPECS:
            row_widget = QtWidgets.QWidget(self.slider_popup_widget)
            row_widget.setStyleSheet("background: transparent;")
            row_layout = QtWidgets.QHBoxLayout(row_widget)
            row_layout.setContentsMargins(0, 0, 0, 0)
            row_layout.setSpacing(scaled(5))

            label = QtWidgets.QLabel(display_name, row_widget)
            label.setAlignment(QtCore.Qt.AlignRight | QtCore.Qt.AlignVCenter)
            label.setStyleSheet(
                "color: #dddddd; background: transparent; font-size: %dpx;" % scaled(12)
            )
            label.setFixedWidth(scaled(70))

            slider = QtWidgets.QSlider(QtCore.Qt.Horizontal, row_widget)
            slider.setRange(0, SLIDER_STEPS)
            slider.setMinimumWidth(scaled(118))
            slider.setObjectName("effector_slider_" + property_name.replace(" ", "_"))
            slider.setToolTip(property_name + " for this IK effector")
            slider.setStyleSheet(
                "QSlider::groove:horizontal { height: %dpx; background: #343434; border: 1px solid #555; }"
                "QSlider::sub-page:horizontal { background: #518a58; }"
                "QSlider::handle:horizontal { width: %dpx; margin: -%dpx 0; border-radius: %dpx; "
                "background: #d7d7d7; border: 1px solid #111; }"
                "QSlider:disabled { color: #555; }"
                % (scaled(5), scaled(11), scaled(4), scaled(5))
            )
            slider.valueChanged.connect(lambda value, prop_name=property_name: self.on_slider_value_changed(prop_name, value))
            slider.sliderPressed.connect(self.on_slider_interaction_started)
            slider.sliderReleased.connect(self.on_slider_interaction_finished)

            value_label = QtWidgets.QLabel("--", row_widget)
            value_label.setAlignment(QtCore.Qt.AlignRight | QtCore.Qt.AlignVCenter)
            value_label.setStyleSheet(
                "color: #cccccc; background: transparent; font-size: %dpx;" % scaled(12)
            )
            value_label.setFixedWidth(scaled(40))

            key_button = QtWidgets.QPushButton("K", row_widget)
            key_button.setFixedSize(scaled(28), scaled(22))
            key_button.setStyleSheet("font-size: %dpx; padding: 0px;" % scaled(12))
            key_button.setObjectName("effector_key_" + property_name.replace(" ", "_"))
            key_button.setToolTip(
                "LMB: toggle a keyframe at the current frame\n"
                "RMB: remove all keys from " + property_name + " in this take"
            )
            key_button.clicked.connect(lambda checked=False, prop_name=property_name: self.key_slider_property(prop_name))
            key_button.setContextMenuPolicy(QtCore.Qt.CustomContextMenu)
            key_button.customContextMenuRequested.connect(
                lambda point, prop_name=property_name, button=key_button:
                    self.show_slider_key_context_menu(prop_name, button, point)
            )

            row_layout.addWidget(label)
            row_layout.addWidget(slider, 1)
            row_layout.addWidget(value_label)
            row_layout.addWidget(key_button)
            popup_layout.addWidget(row_widget)

            self.slider_controls[property_name] = {
                "label": label,
                "slider": slider,
                "value": value_label,
                "key": key_button,
            }

        self.slider_popup_widget.setFixedWidth(scaled(300))
        # QWidget.adjustSize() imposes a 200 px minimum on expanding top-level
        # windows.  Pin the frame too so the half-sized popup has no blank area.
        self.slider_popup_menu.setFixedWidth(scaled(304))
        self.slider_popup_menu.adjustSize()
        self.slider_popup_menu.hide()

    def refresh_adaptive_picker_items(self):
        desired_items = picker_items_for_character(get_current_character())
        signature = tuple(
            item.get("tooltip") for item in desired_items
            if (item.get("kind") == "fk" and item.get("tooltip") in ("Neck", "Neck1", "Neck2"))
            or (item.get("kind") == "ik" and "toe" in item.get("tooltip", "").lower())
        )
        if signature == self.adaptive_neck_signature:
            return False
        self.items = desired_items
        self.adaptive_neck_signature = signature
        if self.hover_item is not None and (
            self.hover_item.get("tooltip") in ("Neck", "Neck1", "Neck2")
            or "toe" in self.hover_item.get("tooltip", "").lower()
        ):
            self.hover_item = None
        if self.drag_press_item is not None and (
            self.drag_press_item.get("tooltip") in ("Neck", "Neck1", "Neck2")
            or "toe" in self.drag_press_item.get("tooltip", "").lower()
        ):
            self.drag_press_item = None
        return True

    def auxiliary_marker_center(self, base_item, slot_index):
        base_x, base_y = base_item.get("center")
        try:
            numeric_id = int(base_item.get("id"))
        except Exception:
            numeric_id = -1
        first_offset = AUXILIARY_DISTANCE
        radius = AUXILIARY_SIZE * 0.5
        column_step = AUXILIARY_SIZE + AUXILIARY_GAP
        if numeric_id in CHEST_AUXILIARY_EFFECTOR_IDS:
            # Chest/Spine auxiliaries sit diagonally above-right so they clear
            # the spine, shoulders, and the main chest effector.
            direction_x = 2.0 ** -0.5
            direction_y = -(2.0 ** -0.5)
            available_columns = AUXILIARY_COLUMNS
        else:
            preferred_direction = -1.0 if base_x < BACKGROUND_WIDTH * 0.5 else 1.0
            preferred_space = base_x if preferred_direction < 0.0 else BACKGROUND_WIDTH - base_x
            opposite_space = BACKGROUND_WIDTH - base_x if preferred_direction < 0.0 else base_x
            direction_x = preferred_direction
            direction_y = 0.0
            minimum_space = first_offset + radius + 1.0
            if preferred_space < minimum_space and opposite_space > preferred_space:
                direction_x *= -1.0
                preferred_space = opposite_space
            extra_space = max(0.0, preferred_space - minimum_space)
            available_columns = min(AUXILIARY_COLUMNS, 1 + int(extra_space // column_step))

        available_columns = max(1, available_columns)
        column = slot_index % available_columns
        row = slot_index // available_columns
        primary_offset = first_offset + column * column_step
        if row == 0:
            perpendicular_offset = 0.0
        else:
            magnitude = (row + 1) // 2
            perpendicular_offset = magnitude * column_step
            if row % 2:
                perpendicular_offset *= -1.0

        perpendicular_x = -direction_y
        perpendicular_y = direction_x
        x = base_x + direction_x * primary_offset + perpendicular_x * perpendicular_offset
        y = base_y + direction_y * primary_offset + perpendicular_y * perpendicular_offset
        x = clamp(x, radius + 1.0, BACKGROUND_WIDTH - radius - 1.0)
        y = clamp(y, radius + 1.0, BACKGROUND_HEIGHT - radius - 1.0)
        return (x, y)

    def refresh_auxiliary_items(self):
        character = get_current_character()
        items = []
        seen = set()
        for base_item in self.items:
            if base_item.get("kind") != "ik":
                continue
            try:
                numeric_id = int(base_item.get("id"))
            except Exception:
                continue
            if numeric_id in seen:
                continue
            seen.add(numeric_id)
            models = auxiliary_models_for_effector(character, effector_id_from_int(numeric_id))
            for slot_index, (numeric_set_id, model, pivot) in enumerate(models):
                kind = "aux_pivot" if pivot else "aux_effector"
                label = "AUX Pivot" if pivot else "AUX Effector"
                items.append({
                    "kind": kind,
                    "id": numeric_id,
                    "effector_set_id": numeric_set_id,
                    "center": self.auxiliary_marker_center(base_item, slot_index),
                    "tooltip": "%s %s %d" % (base_item.get("tooltip", "IK"), label, numeric_set_id),
                    "base_item": base_item,
                    "model_name": component_name(model),
                })
        self.auxiliary_items_cache = items

    def all_picker_items(self, character=None):
        return list(self.items) + list(self.auxiliary_items_cache)

    def create_auxiliary_menu(self):
        self.auxiliary_menu = QtWidgets.QMenu(self)
        self.auxiliary_menu.setObjectName("ik_effector_auxiliary_menu")
        self.auxiliary_menu.setStyleSheet(self.character_menu_style())
        for key, text, pivot in (
            ("pivot", "Create AUX Pivot", True),
            ("effector", "Create AUX Effector", False),
        ):
            action = QtGui.QAction(text, self.auxiliary_menu)
            action.setObjectName("ik_effector_create_aux_" + key)
            action.triggered.connect(
                lambda checked=False, create_pivot=pivot: self.create_auxiliary_from_context(create_pivot)
            )
            self.auxiliary_menu.addAction(action)
            self.auxiliary_menu_actions[key] = action

    def show_auxiliary_menu(self, item, global_point):
        character = get_current_character()
        model = get_model_for_item(character, item)
        if character is None or model is None or item.get("kind") != "ik":
            return
        self.close_effector_slider_popup()
        if self.auxiliary_menu.isVisible():
            self.auxiliary_menu.hide()
        self.auxiliary_context_item = item
        enabled = callable(getattr(character, "CreateAuxiliary", None))
        for action in self.auxiliary_menu_actions.values():
            action.setEnabled(enabled)
        self.auxiliary_menu.popup(global_point)

    def create_auxiliary_from_context(self, pivot):
        item = self.auxiliary_context_item
        character = get_current_character()
        if character is None or item is None or item.get("kind") != "ik":
            return
        try:
            effector_id = effector_id_from_int(int(item.get("id")))
        except Exception:
            return
        character_controls_visibility = capture_character_controls_visibility()
        try:
            created = bool(character.CreateAuxiliary(effector_id, bool(pivot)))
        except Exception:
            FBMessageBox(TOOL_NAME, traceback.format_exc(), "OK")
            return
        finally:
            restore_character_controls_visibility(character_controls_visibility)
        if not created:
            label = "AUX Pivot" if pivot else "AUX Effector"
            FBMessageBox(TOOL_NAME, "MotionBuilder could not create the " + label + ".", "OK")
            return
        evaluate_scene()
        self.refresh_auxiliary_items()
        self.refresh_bake_ui()
        self.refresh_toolbar_ui()
        self.refresh_slider_ui()
        self.update()

    def slider_popup_global_point(self, event):
        try:
            return event.globalPosition().toPoint()
        except Exception:
            try:
                return event.globalPos()
            except Exception:
                return self.mapToGlobal(event.pos())

    def show_effector_slider_popup(self, item, global_point):
        character = get_current_character()
        model = get_model_for_item(character, item)
        if model is None or item.get("kind") not in ("ik", "aux_effector", "aux_pivot"):
            return
        if self.auxiliary_menu is not None and self.auxiliary_menu.isVisible():
            self.auxiliary_menu.hide()
        if self.slider_key_context_menu is not None and self.slider_key_context_menu.isVisible():
            self.slider_key_context_menu.hide()
        self.slider_key_context_property = None
        if self.slider_popup_menu.isVisible():
            self.slider_popup_menu.hide()
        # RMB on one member of an existing IK selection must preserve the rest
        # of that selection so slider changes can fan out to every effector.
        if not is_model_selected(model):
            select_item(item, False)
        self.slider_context_item = item
        self.slider_context_model = model
        self.refresh_slider_ui()
        self.slider_popup_menu.adjustSize()
        self.slider_popup_menu.move(self.screen_safe_slider_popup_position(global_point))
        self.slider_popup_menu.show()
        self.slider_popup_menu.raise_()

    def screen_safe_slider_popup_position(self, cursor_point):
        try:
            screen = QtGui.QGuiApplication.screenAt(cursor_point)
        except Exception:
            screen = None
        if screen is None:
            screen = QtGui.QGuiApplication.primaryScreen()

        available = screen.availableGeometry()
        popup_size = self.slider_popup_menu.sizeHint().expandedTo(self.slider_popup_menu.minimumSizeHint())
        popup_width = max(1, popup_size.width())
        popup_height = max(1, popup_size.height())

        x = cursor_point.x()
        y = cursor_point.y()
        if x + popup_width > available.right() + 1:
            x = cursor_point.x() - popup_width
        x = max(available.left(), min(x, available.right() - popup_width + 1))
        y = max(available.top(), min(y, available.bottom() - popup_height + 1))
        return QtCore.QPoint(int(x), int(y))

    def close_effector_slider_popup(self):
        self.slider_edit_active = False
        if self.slider_key_context_menu is not None and self.slider_key_context_menu.isVisible():
            self.slider_key_context_menu.hide()
        if self.slider_popup_menu is not None and self.slider_popup_menu.isVisible():
            self.slider_popup_menu.hide()
        self.slider_key_context_property = None
        self.slider_context_model = None
        self.slider_context_item = None

    def focus_widget_accepts_typed_input(self):
        focus_widget = QtWidgets.QApplication.focusWidget()
        if isinstance(
            focus_widget,
            (QtWidgets.QLineEdit, QtWidgets.QTextEdit, QtWidgets.QPlainTextEdit, QtWidgets.QAbstractSpinBox),
        ):
            return True
        return isinstance(focus_widget, QtWidgets.QComboBox) and focus_widget.isEditable()

    def apply_character_keying_shortcut(self, enum_name):
        global _LAST_UI_KEYING_MODE
        character = get_current_character()
        if character is None:
            return
        try:
            mode = normalize_keying_mode(getattr(FBCharacterKeyingMode, enum_name))
        except Exception:
            mode = None
        if mode is None:
            return
        # MotionBuilder has already handled the shortcut by the time this
        # zero-delay callback runs.  Cache the matching mode without reading
        # character.KeyingMode, whose passive getter initializes Character
        # Controls in a fresh session.
        _LAST_UI_KEYING_MODE = mode
        self.refresh_bake_ui()
        self.refresh_toolbar_ui()
        self.update()

    def insert_character_key_shortcut(self, enum_name):
        global _LAST_UI_KEYING_MODE
        character = get_current_character()
        if character is None:
            return
        try:
            mode = normalize_keying_mode(getattr(FBCharacterKeyingMode, enum_name))
        except Exception:
            mode = None
        if mode is None:
            return

        previous_mode = normalize_keying_mode(_LAST_UI_KEYING_MODE)
        try:
            character.KeyingMode = mode
            _LAST_UI_KEYING_MODE = mode
            evaluate_scene()
            FBPlayerControl().Key()
            evaluate_scene()
        except Exception:
            FBMessageBox(TOOL_NAME, traceback.format_exc(), "OK")
        finally:
            if previous_mode is not None and previous_mode != mode:
                try:
                    character.KeyingMode = previous_mode
                    _LAST_UI_KEYING_MODE = previous_mode
                    evaluate_scene()
                except Exception:
                    pass
        self.refresh_bake_ui()
        self.refresh_toolbar_ui()
        self.refresh_slider_ui()
        self.update()

    def key_event_matches_shortcut(self, event, key, modifiers):
        if event.modifiers() & (
            QtCore.Qt.ShiftModifier
            | QtCore.Qt.ControlModifier
            | QtCore.Qt.AltModifier
            | QtCore.Qt.MetaModifier
            | QtCore.Qt.KeypadModifier
        ) != modifiers:
            return False
        if event.key() == key:
            return True
        # Shifted number keys can arrive as punctuation on some keyboard
        # layouts. The native virtual key remains the physical digit.
        try:
            return int(event.nativeVirtualKey()) == int(key)
        except Exception:
            return False

    def detect_character_keying_shortcut(self, event):
        if self.focus_widget_accepts_typed_input():
            return False
        try:
            if event.isAutoRepeat():
                return False
        except Exception:
            pass

        for (key, modifiers), enum_name in self.character_key_insert_shortcuts.items():
            if self.key_event_matches_shortcut(event, key, modifiers):
                QtCore.QTimer.singleShot(
                    0, lambda mode_name=enum_name: self.insert_character_key_shortcut(mode_name)
                )
                return True

        for (key, modifiers), enum_name in self.character_keying_shortcuts.items():
            if self.key_event_matches_shortcut(event, key, modifiers):
                QtCore.QTimer.singleShot(
                    0, lambda mode_name=enum_name: self.apply_character_keying_shortcut(mode_name)
                )
                return False
        return False

    def eventFilter(self, watched, event):
        try:
            event_type = event.type()
            if event_type == QtCore.QEvent.KeyPress:
                if self.detect_character_keying_shortcut(event):
                    return True
            elif event_type != QtCore.QEvent.MouseButtonPress:
                return False
            if (
                event_type == QtCore.QEvent.MouseButtonPress
                and self.slider_popup_menu is not None
                and self.slider_popup_menu.isVisible()
                and event.button() in (QtCore.Qt.LeftButton, QtCore.Qt.RightButton)
            ):
                target = watched if isinstance(watched, QtWidgets.QWidget) else None
                if target is None:
                    target = QtWidgets.QApplication.widgetAt(QtGui.QCursor.pos())
                inside_popup = target is self.slider_popup_menu or (
                    target is not None and self.slider_popup_menu.isAncestorOf(target)
                )
                inside_key_context = target is self.slider_key_context_menu or (
                    target is not None
                    and self.slider_key_context_menu is not None
                    and self.slider_key_context_menu.isAncestorOf(target)
                )
                inside_picker = target is self or (
                    target is not None and self.isAncestorOf(target)
                )
                if not inside_popup and not inside_key_context and not inside_picker:
                    self.close_effector_slider_popup()
        except Exception:
            pass
        return QtWidgets.QWidget.eventFilter(self, watched, event)

    def logical_geometry(self, left, top, width, height):
        scale = self.logical_scale()
        origin_x, origin_y = self.logical_origin()
        return QtCore.QRect(
            int(round(origin_x + left * scale)),
            int(round(origin_y + top * scale)),
            max(1, int(round(width * scale))),
            max(1, int(round(height * scale))),
        )

    def apply_embedded_ui_scale(self):
        scale = self.logical_scale()
        pixel_size = max(6, int(round(11.0 * scale)))
        text_widgets = [
            self.character_label,
            self.character_combo,
            self.source_label,
            self.source_combo,
        ] + list(self.bake_buttons.values())
        for widget in text_widgets:
            if widget is None:
                continue
            font = widget.font()
            font.setPixelSize(pixel_size)
            widget.setFont(font)
        for combo in (self.character_combo, self.source_combo):
            if combo is None:
                continue
            try:
                combo.view().setFont(combo.font())
            except Exception:
                pass

    def resizeEvent(self, event):
        self.position_selector_controls()
        self.position_bake_controls()
        self.position_toolbar_controls()
        self.apply_embedded_ui_scale()
        QtWidgets.QWidget.resizeEvent(self, event)

    def closeEvent(self, event):
        self.restore_pin_bypass()
        self.close_effector_slider_popup()
        if self.influence_preset_menu is not None:
            try:
                self.influence_preset_menu.hide()
                self.influence_preset_menu.deleteLater()
            except Exception:
                pass
            self.influence_preset_menu = None
        self.slider_evaluation_pending = False
        try:
            self.slider_evaluation_timer.stop()
        except Exception:
            pass
        try:
            self.refresh_timer.stop()
        except Exception:
            pass
        try:
            QtWidgets.QApplication.instance().removeEventFilter(self)
        except Exception:
            pass
        QtWidgets.QWidget.closeEvent(self, event)

    def _canvas_visual_signature(self, character):
        char_key = component_name(character)
        item_states = []
        for item in self.items:
            model = get_model_for_item(character, item)
            selected = is_model_selected(model)
            if item.get("kind") == "ik" and model is not None:
                pin_t, pin_r = effector_pin_states(character, item)
                item_states.append((
                    True,
                    selected,
                    normalized_effector_property_value(model, "IK Reach Translation"),
                    normalized_effector_property_value(model, "IK Reach Rotation"),
                    normalized_effector_property_value(model, "IK Pull"),
                    bool(pin_t),
                    bool(pin_r),
                ))
            else:
                item_states.append((model is not None, selected))
        aux_states = tuple(
            (item.get("model_name"), is_model_selected(get_model_for_item(character, item)))
            for item in self.auxiliary_items_cache
        )
        active_preset_id = self.current_active_influence_preset_id(character)
        preset_ids = tuple(str(preset.get("id", "")) for preset in self.influence_presets)
        return (
            char_key,
            self.adaptive_neck_signature,
            tuple(item_states),
            aux_states,
            active_preset_id,
            preset_ids,
        )

    def on_refresh_timer(self):
        if self.slider_edit_active:
            return
        if not self.isVisible():
            return
        character = get_current_character()
        keying_mode = current_character_keying_mode(character)
        adaptive_items_changed = self.refresh_adaptive_picker_items()
        self.auxiliary_refresh_counter = (self.auxiliary_refresh_counter + 1) % 3
        prev_aux_len = len(self.auxiliary_items_cache)
        if adaptive_items_changed or self.auxiliary_refresh_counter == 0:
            self.refresh_auxiliary_items()
        self.refresh_selector_ui()
        # read_keying_mode_from_ui uses cached Character Controls panel and
        # shares one snapshot across bake and toolbar refreshes per tick.
        self.refresh_bake_ui(character, keying_mode)
        self.refresh_toolbar_ui(character, keying_mode)
        self.refresh_slider_ui()
        visual_signature = self._canvas_visual_signature(character)
        if (
            adaptive_items_changed
            or len(self.auxiliary_items_cache) != prev_aux_len
            or getattr(self, "_last_canvas_visual_signature", None) != visual_signature
        ):
            self._last_canvas_visual_signature = visual_signature
            self.update()

    def slider_position_from_value(self, prop, value):
        min_value, max_value = property_range(prop)
        normalized = (clamp(value, min_value, max_value) - min_value) / (max_value - min_value)
        return int(round(normalized * SLIDER_STEPS))

    def property_value_from_slider(self, prop, slider_position):
        min_value, max_value = property_range(prop)
        normalized = float(slider_position) / float(SLIDER_STEPS)
        return min_value + normalized * (max_value - min_value)

    def on_slider_interaction_started(self):
        self.slider_edit_active = True

    def on_slider_interaction_finished(self):
        self.slider_edit_active = False

    def request_slider_evaluation(self):
        self.slider_evaluation_pending = True
        if not self.slider_evaluation_timer.isActive():
            self.slider_evaluation_timer.start(SLIDER_EVALUATION_INTERVAL_MS)

    def flush_slider_evaluation(self):
        if not self.slider_evaluation_pending:
            return
        self.slider_evaluation_pending = False
        evaluate_scene()
        self.update()

    def set_key_button_state(self, button, keyed, enabled):
        self._set_widget_enabled_if_changed(button, enabled)
        target_state = (bool(keyed) and bool(enabled), bool(enabled))
        if getattr(button, "_mtm_key_button_state", None) == target_state:
            return
        button._mtm_key_button_state = target_state
        if target_state[0]:
            button.setStyleSheet("QPushButton { color: white; background: #b52a2a; border: 1px solid #ff9b9b; font-weight: bold; }")
        else:
            button.setStyleSheet("QPushButton { color: #eeeeee; background: #414141; border: 1px solid #666; font-weight: bold; } QPushButton:disabled { color: #777; background: #292929; }")

    def current_slider_context_model(self):
        model = self.slider_context_model
        item = self.slider_context_item
        character = get_current_character()
        if model is None or item is None or character is None:
            return None
        resolved_model = get_model_for_item(character, item)
        if not same_component(model, resolved_model) or not is_model_selected(model):
            return None
        return model

    def refresh_slider_ui(self):
        model = self.current_slider_context_model()
        if self.slider_context_model is not None and model is None:
            self.close_effector_slider_popup()
        props = get_effector_slider_properties(model)
        if model is None:
            context_text = "IK Effector"
        else:
            context_text = component_name(model).split(":")[-1]
        self._set_widget_text_if_changed(self.slider_context_label, context_text)

        self.updating_slider_ui = True
        try:
            for _display_name, property_name in EFFECTOR_SLIDER_SPECS:
                controls = self.slider_controls[property_name]
                prop = props.get(property_name)
                enabled = prop is not None
                self._set_widget_enabled_if_changed(controls["label"], enabled)
                self._set_widget_enabled_if_changed(controls["slider"], enabled)
                self._set_widget_enabled_if_changed(controls["value"], enabled)
                if enabled:
                    value = property_float(prop)
                    target_pos = self.slider_position_from_value(prop, value)
                    if controls["slider"].value() != target_pos:
                        controls["slider"].blockSignals(True)
                        controls["slider"].setValue(target_pos)
                        controls["slider"].blockSignals(False)
                    self._set_widget_text_if_changed(controls["value"], "%0.1f" % value)
                    self.set_key_button_state(controls["key"], property_has_key_at_current_time(prop), True)
                else:
                    if controls["slider"].value() != 0:
                        controls["slider"].blockSignals(True)
                        controls["slider"].setValue(0)
                        controls["slider"].blockSignals(False)
                    self._set_widget_text_if_changed(controls["value"], "--")
                    self.set_key_button_state(controls["key"], False, False)
        finally:
            self.updating_slider_ui = False

    def on_slider_value_changed(self, property_name, slider_position):
        if self.updating_slider_ui:
            return
        context_model = self.current_slider_context_model()
        context_prop = get_effector_slider_properties(context_model).get(property_name)
        if context_prop is None:
            self.refresh_slider_ui()
            return
        try:
            value = self.property_value_from_slider(context_prop, slider_position)
            target_models = selected_effector_slider_models(context_model)
            if not target_models and context_model is not None:
                target_models = [context_model]
            for target_model in target_models:
                target_prop = get_effector_slider_properties(target_model).get(property_name)
                if target_prop is None:
                    continue
                set_property_float(target_prop, value)
            controls = self.slider_controls.get(property_name)
            if controls is not None:
                controls["value"].setText("%0.1f" % value)
            self.request_slider_evaluation()
        except Exception:
            FBMessageBox(TOOL_NAME, traceback.format_exc(), "OK")

    def key_slider_property(self, property_name):
        model = self.current_slider_context_model()
        prop = get_effector_slider_properties(model).get(property_name)
        if prop is None:
            return
        try:
            if property_has_key_at_current_time(prop):
                remove_property_key_at_current_time(prop)
            else:
                prop.Key()
            evaluate_scene()
        except Exception:
            FBMessageBox(TOOL_NAME, traceback.format_exc(), "OK")
        self.refresh_slider_ui()
        self.update()

    def show_slider_key_context_menu(self, property_name, button, local_point):
        model = self.current_slider_context_model()
        prop = get_effector_slider_properties(model).get(property_name)
        if prop is None or self.slider_key_context_menu is None:
            return
        if self.slider_key_context_menu.isVisible():
            self.slider_key_context_menu.hide()
        self.slider_key_context_property = property_name
        self.slider_key_context_action.setEnabled(property_key_count_in_current_take(prop) > 0)
        self.slider_key_context_menu.popup(button.mapToGlobal(local_point))

    def remove_all_slider_property_keys(self, checked=False):
        property_name = self.slider_key_context_property
        model = self.current_slider_context_model()
        prop = get_effector_slider_properties(model).get(property_name)
        if prop is None:
            return
        try:
            remove_all_property_keys_in_current_take(prop)
            evaluate_scene()
        except Exception:
            FBMessageBox(TOOL_NAME, traceback.format_exc(), "OK")
        self.refresh_slider_ui()
        self.update()

    def logical_scale(self):
        return max(
            0.01,
            min(
                float(self.width()) / float(self.logical_tool_width()),
                float(self.height()) / float(self.logical_tool_height()),
            ),
        )

    def logical_scale_x(self):
        return self.logical_scale()

    def logical_scale_y(self):
        return self.logical_scale()

    def logical_origin(self):
        scale = self.logical_scale()
        return (
            (self.width() - self.logical_tool_width() * scale) * 0.5,
            (self.height() - self.logical_tool_height() * scale) * 0.5,
        )

    def event_point(self, event):
        try:
            point = event.position()
        except Exception:
            point = event.localPos() if hasattr(event, "localPos") else QtCore.QPointF(event.x(), event.y())
        scale = self.logical_scale()
        origin_x, origin_y = self.logical_origin()
        return QtCore.QPointF((point.x() - origin_x) / scale, (point.y() - origin_y) / scale)

    def paintEvent(self, event):
        painter = QtGui.QPainter(self)
        painter.setRenderHint(QtGui.QPainter.Antialiasing, True)
        painter.fillRect(self.rect(), QtGui.QColor(18, 18, 18))
        origin_x, origin_y = self.logical_origin()
        painter.translate(origin_x, origin_y)
        painter.scale(self.logical_scale(), self.logical_scale())
        self.draw_selector_panel(painter)
        self.draw_bake_panel(painter)
        self.draw_toolbar_panel(painter)
        target = QtCore.QRectF(
            self.logical_background_left(), self.logical_background_top(), BACKGROUND_WIDTH, BACKGROUND_HEIGHT
        )
        if self.background_pixmap.isNull():
            painter.fillRect(target, QtGui.QColor(8, 8, 8))
        else:
            painter.drawPixmap(target.toRect(), self.background_pixmap)
        self.draw_items(painter)
        self.draw_foot_toe_toggles(painter)
        self.draw_influence_presets(painter)
        self.draw_box_selection(painter)
        painter.end()

    def draw_selector_panel(self, painter):
        if self.selector_area_collapsed:
            return
        panel_top = SELECTOR_ROWS_TOP - 3
        panel_height = SELECTOR_ROW_HEIGHT * 2 + 3
        panel_rect = QtCore.QRectF(0, panel_top, self.logical_tool_width(), panel_height)
        painter.fillRect(panel_rect, QtGui.QColor(27, 27, 27))
        painter.setPen(QtGui.QPen(QtGui.QColor(62, 62, 62), 1.0))
        painter.drawRect(panel_rect)

    def draw_bake_panel(self, painter):
        panel_rect = QtCore.QRectF(
            0, self.logical_bake_row_top() - 2, self.logical_tool_width(), BAKE_ROW_HEIGHT + 4
        )
        painter.fillRect(panel_rect, QtGui.QColor(27, 27, 27))
        painter.setPen(QtGui.QPen(QtGui.QColor(62, 62, 62), 1.0))
        painter.drawRect(panel_rect)

    def draw_toolbar_panel(self, painter):
        if self.picker_ui_is_vertical():
            panel_rect = QtCore.QRectF(0, self.logical_background_top(), VERTICAL_TOOLBAR_WIDTH, BACKGROUND_HEIGHT)
        else:
            panel_rect = QtCore.QRectF(0, self.logical_toolbar_top() - 2, BACKGROUND_WIDTH, TOOLBAR_HEIGHT + 4)
        painter.fillRect(panel_rect, QtGui.QColor(27, 27, 27))
        painter.setPen(QtGui.QPen(QtGui.QColor(62, 62, 62), 1.0))
        painter.drawRect(panel_rect)

    def draw_items(self, painter):
        character = get_current_character()
        for item in self.items:
            if item["kind"] == "fk":
                self.draw_fk(painter, item, character)
        for item in self.items:
            if item["kind"] != "fk":
                self.draw_ik(painter, item, character)
        for item in self.auxiliary_items_cache:
            self.draw_auxiliary(painter, item, character)

    def item_state(self, item, character):
        model = get_model_for_item(character, item)
        selected = is_model_selected(model)
        hovered = self.hover_item is item or self.item_in_box(item)
        return model, selected, hovered

    def draw_fk(self, painter, item, character):
        model, selected, hovered = self.item_state(item, character)
        shortened_start, shortened_end = shortened_fk_segment(item)
        background_left = self.logical_background_left()
        background_top = self.logical_background_top()
        start = QtCore.QPointF(background_left + shortened_start[0], background_top + shortened_start[1])
        end = QtCore.QPointF(background_left + shortened_end[0], background_top + shortened_end[1])
        alpha = 255 if model is not None else 70
        painter.setPen(QtGui.QPen(QtGui.QColor(5, 5, 5, alpha), 7.0, QtCore.Qt.SolidLine, QtCore.Qt.RoundCap))
        painter.drawLine(start, end)
        painter.setPen(QtGui.QPen(QtGui.QColor(105, 105, 105, alpha), 5.5, QtCore.Qt.SolidLine, QtCore.Qt.RoundCap))
        painter.drawLine(start, end)
        center_color = QtGui.QColor(70, 232, 248) if selected or hovered else QtGui.QColor(225, 225, 225, alpha)
        painter.setPen(QtGui.QPen(center_color, 2.0, QtCore.Qt.SolidLine, QtCore.Qt.RoundCap))
        painter.drawLine(start, end)

    def draw_ik(self, painter, item, character):
        model, selected, hovered = self.item_state(item, character)
        center = QtCore.QPointF(
            self.logical_background_left() + item["center"][0],
            self.logical_background_top() + item["center"][1],
        )
        diameter = IK_SMALL_SIZE if item.get("small") else IK_SIZE
        radius = diameter * 0.5
        alpha = 255 if model is not None else 70
        if item["kind"] == "reference":
            painter.setBrush(QtGui.QColor(80, 72, 112, alpha))
        else:
            gradient = QtGui.QRadialGradient(center.x() - 2, center.y() - 2, radius * 1.6)
            gradient.setColorAt(0.0, QtGui.QColor(250, 250, 250, alpha))
            gradient.setColorAt(0.65, QtGui.QColor(82, 82, 82, alpha))
            gradient.setColorAt(1.0, QtGui.QColor(155, 155, 155, alpha))
            painter.setBrush(gradient)
        painter.setPen(QtGui.QPen(QtGui.QColor(0, 0, 0, alpha), 1.0))
        painter.drawEllipse(center, radius, radius)
        if item["kind"] == "ik" and model is not None:
            translation_ratio = normalized_effector_property_value(model, "IK Reach Translation")
            rotation_ratio = normalized_effector_property_value(model, "IK Reach Rotation")
            pull_ratio = normalized_effector_property_value(model, "IK Pull")
            fill_color = effector_fill_color(pull_ratio, alpha)
            self.draw_half_circle_fill(painter, center, radius, translation_ratio, False, fill_color)
            self.draw_half_circle_fill(painter, center, radius, rotation_ratio, True, fill_color)
            if translation_ratio > 0.0 or rotation_ratio > 0.0:
                painter.setPen(QtGui.QPen(QtGui.QColor(25, 25, 25, alpha), 0.65))
                painter.drawLine(QtCore.QPointF(center.x(), center.y() - radius + 0.8), QtCore.QPointF(center.x(), center.y() + radius - 0.8))
        if selected or hovered:
            painter.setBrush(QtCore.Qt.NoBrush)
            painter.setPen(QtGui.QPen(QtGui.QColor(70, 232, 248), 2.0))
            painter.drawEllipse(center, max(1.0, radius - 1.0), max(1.0, radius - 1.0))
        if item["kind"] == "ik" and model is not None:
            translation_pinned, rotation_pinned = effector_pin_states(character, item)
            self.draw_effector_pin_markers(painter, center, radius, translation_pinned, rotation_pinned)

    def draw_auxiliary(self, painter, item, character):
        model, selected, hovered = self.item_state(item, character)
        x, y = item.get("center")
        background_left = self.logical_background_left()
        background_top = self.logical_background_top()
        center = QtCore.QPointF(background_left + x, background_top + y)
        base_item = item.get("base_item") or {}
        base_x, base_y = base_item.get("center", (x, y))
        base_center = QtCore.QPointF(background_left + base_x, background_top + base_y)
        radius = AUXILIARY_SIZE * 0.5
        alpha = 255 if model is not None else 70

        painter.setBrush(QtCore.Qt.NoBrush)
        painter.setPen(QtGui.QPen(QtGui.QColor(95, 95, 95, alpha), 1.0))
        dx = center.x() - base_center.x()
        dy = center.y() - base_center.y()
        distance = max(0.001, (dx * dx + dy * dy) ** 0.5)
        base_radius = (IK_SMALL_SIZE if base_item.get("small") else IK_SIZE) * 0.5
        line_start = QtCore.QPointF(
            base_center.x() + dx / distance * base_radius,
            base_center.y() + dy / distance * base_radius,
        )
        line_end = QtCore.QPointF(
            center.x() - dx / distance * radius,
            center.y() - dy / distance * radius,
        )
        painter.drawLine(line_start, line_end)

        if item.get("kind") == "aux_pivot":
            fill = QtGui.QColor(247, 171, 54, alpha)
        else:
            fill = QtGui.QColor(73, 187, 245, alpha)
        painter.setBrush(fill)
        painter.setPen(QtGui.QPen(QtGui.QColor(5, 5, 5, alpha), 1.0))
        painter.drawEllipse(center, radius, radius)

        if model is not None:
            translation_ratio = normalized_effector_property_value(model, "IK Reach Translation")
            rotation_ratio = normalized_effector_property_value(model, "IK Reach Rotation")
            base_model = get_model_for_item(character, item.get("base_item")) or base_effector_model_for_model(character, model)
            pull_model = base_model if base_model is not None else model
            pull_ratio = normalized_effector_property_value(pull_model, "IK Pull")
            fill_color = effector_fill_color(pull_ratio, alpha)
            self.draw_half_circle_fill(painter, center, radius, translation_ratio, False, fill_color)
            self.draw_half_circle_fill(painter, center, radius, rotation_ratio, True, fill_color)
            if translation_ratio > 0.0 or rotation_ratio > 0.0:
                painter.setPen(QtGui.QPen(QtGui.QColor(25, 25, 25, alpha), 0.65))
                painter.drawLine(QtCore.QPointF(center.x(), center.y() - radius + 0.8), QtCore.QPointF(center.x(), center.y() + radius - 0.8))

        if item.get("kind") == "aux_pivot":
            painter.setPen(QtGui.QPen(QtGui.QColor(30, 30, 30, alpha), 0.9))
            arm = max(1.0, radius - 1.2)
            painter.drawLine(QtCore.QPointF(center.x() - arm, center.y()), QtCore.QPointF(center.x() + arm, center.y()))
            painter.drawLine(QtCore.QPointF(center.x(), center.y() - arm), QtCore.QPointF(center.x(), center.y() + arm))

        if selected or hovered:
            painter.setBrush(QtCore.Qt.NoBrush)
            painter.setPen(QtGui.QPen(QtGui.QColor(70, 232, 248), 1.5))
            painter.drawEllipse(center, max(1.0, radius - 0.5), max(1.0, radius - 0.5))

    def draw_effector_pin_markers(self, painter, center, radius, translation_pinned, rotation_pinned):
        if not translation_pinned and not rotation_pinned:
            return
        marker_width = max(15.0, radius * 2.8)
        marker_height = marker_width * (23.0 / 24.0)
        target = QtCore.QRectF(
            center.x() - marker_width * 0.5,
            center.y() - marker_height * 0.5,
            marker_width,
            marker_height,
        )
        if translation_pinned:
            self.draw_pin_icon(painter, self.translation_pin_icon, target, False)
        if rotation_pinned:
            self.draw_pin_icon(painter, self.rotation_pin_icon, target, True)

    def draw_pin_icon(self, painter, icon, target, right_side):
        if icon is not None and not icon.isNull():
            pixmap = icon.pixmap(48, 46)
            painter.drawPixmap(target.toRect(), pixmap)
            return
        marker_center_x = target.right() - 3.0 if right_side else target.left() + 3.0
        marker_center_y = target.top() + 3.0
        painter.setBrush(QtGui.QColor(70, 225, 82))
        painter.setPen(QtGui.QPen(QtGui.QColor(20, 70, 24), 0.8))
        painter.drawEllipse(QtCore.QPointF(marker_center_x, marker_center_y), 2.1, 2.1)
        direction = -1.0 if right_side else 1.0
        painter.drawLine(
            QtCore.QPointF(marker_center_x, marker_center_y + 1.6),
            QtCore.QPointF(marker_center_x + direction * 3.5, marker_center_y + 5.2),
        )

    def draw_half_circle_fill(self, painter, center, radius, ratio, right_half, color):
        ratio = clamp(float(ratio), 0.0, 1.0)
        if ratio <= 0.0001:
            return
        circle_path = QtGui.QPainterPath()
        circle_path.addEllipse(center, radius - 0.7, radius - 0.7)
        if right_half:
            half_rect = QtCore.QRectF(center.x(), center.y() - radius, radius, radius * 2.0)
        else:
            half_rect = QtCore.QRectF(center.x() - radius, center.y() - radius, radius, radius * 2.0)
        half_path = QtGui.QPainterPath()
        half_path.addRect(half_rect)

        fill_height = radius * 2.0 * ratio
        fill_rect = QtCore.QRectF(
            half_rect.left(),
            center.y() + radius - fill_height,
            half_rect.width(),
            fill_height,
        )
        fill_path = QtGui.QPainterPath()
        fill_path.addRect(fill_rect)
        visible_path = circle_path.intersected(half_path).intersected(fill_path)
        painter.fillPath(visible_path, color)

    def current_box(self):
        if self.drag_start is None or self.drag_current is None:
            return None
        return QtCore.QRectF(self.drag_start, self.drag_current).normalized()

    def draw_box_selection(self, painter):
        rect = self.current_box()
        if not self.box_selecting or rect is None:
            return
        painter.setBrush(QtGui.QColor(70, 232, 248, 34))
        painter.setPen(QtGui.QPen(QtGui.QColor(70, 232, 248), 1.2, QtCore.Qt.DashLine))
        painter.drawRect(rect)

    def item_rect(self, item):
        background_left = self.logical_background_left()
        background_top = self.logical_background_top()
        if item["kind"] == "fk":
            (x1, y1), (x2, y2) = shortened_fk_segment(item)
            return QtCore.QRectF(
                QtCore.QPointF(background_left + x1, background_top + y1),
                QtCore.QPointF(background_left + x2, background_top + y2),
            ).normalized().adjusted(-4, -4, 4, 4)
        x, y = item["center"]
        if item.get("kind") in ("aux_effector", "aux_pivot"):
            radius = AUXILIARY_SIZE * 0.8
        else:
            radius = (IK_SMALL_SIZE if item.get("small") else IK_SIZE) * 0.7
        return QtCore.QRectF(background_left + x - radius, background_top + y - radius, radius * 2, radius * 2)

    def item_in_box(self, item):
        rect = self.current_box()
        return bool(self.box_selecting and rect is not None and rect.intersects(self.item_rect(item)))

    def hit_test(self, point):
        character = get_current_character()
        image_x = point.x() - self.logical_background_left()
        image_y = point.y() - self.logical_background_top()

        best_auxiliary = None
        best_auxiliary_distance = 99999.0
        for item in reversed(self.auxiliary_items_cache):
            if get_model_for_item(character, item) is None:
                continue
            x, y = item["center"]
            distance = ((image_x - x) ** 2 + (image_y - y) ** 2) ** 0.5
            threshold = AUXILIARY_SIZE * 0.9
            if distance <= threshold and distance < best_auxiliary_distance:
                best_auxiliary = item
                best_auxiliary_distance = distance
        if best_auxiliary is not None:
            return best_auxiliary

        best_ik = None
        best_ik_distance = 99999.0
        for item in reversed(self.items):
            if item["kind"] == "fk" or get_model_for_item(character, item) is None:
                continue
            x, y = item["center"]
            distance = ((image_x - x) ** 2 + (image_y - y) ** 2) ** 0.5
            threshold = (IK_SMALL_SIZE if item.get("small") else IK_SIZE) * 0.8
            if distance <= threshold and distance < best_ik_distance:
                best_ik = item
                best_ik_distance = distance
        if best_ik is not None:
            return best_ik

        best = None
        best_distance = 99999.0
        for item in reversed(self.items):
            if get_model_for_item(character, item) is None:
                continue
            if item["kind"] == "fk":
                shortened_start, shortened_end = shortened_fk_segment(item)
                distance = distance_to_segment(image_x, image_y, shortened_start, shortened_end)
                threshold = FK_HIT_WIDTH
            else:
                continue
            if distance <= threshold and distance < best_distance:
                best = item
                best_distance = distance
        return best

    def create_influence_preset_menu(self):
        self.influence_preset_menu = QtWidgets.QMenu(self)
        self.influence_preset_menu.setObjectName("effector_influence_preset_menu")
        self.influence_preset_menu.setStyleSheet(self.character_menu_style())

        save_action = QtGui.QAction("Save to this one", self.influence_preset_menu)
        save_action.setObjectName("influence_preset_save_to_this")
        save_action.triggered.connect(
            lambda checked=False: self.save_current_to_influence_preset(self.influence_preset_context_id)
        )
        self.influence_preset_menu.addAction(save_action)
        self.influence_preset_menu_actions["save"] = save_action

        add_action = QtGui.QAction("Add Preset", self.influence_preset_menu)
        add_action.setObjectName("influence_preset_add")
        add_action.triggered.connect(lambda checked=False: self.add_influence_preset())
        self.influence_preset_menu.addAction(add_action)
        self.influence_preset_menu_actions["add"] = add_action

        rename_action = QtGui.QAction("Rename...", self.influence_preset_menu)
        rename_action.setObjectName("influence_preset_rename")
        rename_action.triggered.connect(
            lambda checked=False: self.rename_influence_preset(self.influence_preset_context_id)
        )
        self.influence_preset_menu.addAction(rename_action)
        self.influence_preset_menu_actions["rename"] = rename_action

        self.influence_preset_menu.addSeparator()

        delete_action = QtGui.QAction("Delete", self.influence_preset_menu)
        delete_action.setObjectName("influence_preset_delete")
        delete_action.triggered.connect(
            lambda checked=False: self.delete_influence_preset(self.influence_preset_context_id)
        )
        self.influence_preset_menu.addAction(delete_action)
        self.influence_preset_menu_actions["delete"] = delete_action

    def find_influence_preset_by_id(self, preset_id):
        for preset in self.influence_presets:
            if preset.get("id") == preset_id:
                return preset
        return None

    def current_active_influence_preset_id(self, character=None):
        if character is None:
            character = get_current_character()
        return match_active_influence_preset_id(
            character, self.influence_presets, self.active_influence_preset_id
        )

    def influence_preset_dot_centers(self):
        return influence_preset_dot_positions(
            self.influence_presets,
            self.logical_background_left(),
            self.logical_background_top(),
        )

    def influence_preset_hit_test(self, point):
        best_preset = None
        best_distance = 99999.0
        for preset, (cx, cy) in self.influence_preset_dot_centers():
            distance = ((point.x() - cx) ** 2 + (point.y() - cy) ** 2) ** 0.5
            if distance <= INFLUENCE_PRESET_DOT_HIT_RADIUS and distance < best_distance:
                best_preset = preset
                best_distance = distance
        return best_preset

    def show_influence_preset_context_menu(self, preset, global_point):
        if preset is None or self.influence_preset_menu is None:
            return
        self.close_effector_slider_popup()
        if self.auxiliary_menu is not None and self.auxiliary_menu.isVisible():
            self.auxiliary_menu.hide()
        if self.influence_preset_menu.isVisible():
            self.influence_preset_menu.hide()
        self.influence_preset_context_id = preset.get("id")
        has_character = bool(influence_preset_effector_models(get_current_character()))
        save_action = self.influence_preset_menu_actions.get("save")
        if save_action is not None:
            save_action.setEnabled(has_character)
        delete_action = self.influence_preset_menu_actions.get("delete")
        if delete_action is not None:
            delete_action.setEnabled(len(self.influence_presets) > 1)
        self.influence_preset_menu.popup(global_point)

    def apply_influence_preset_by_id(self, preset_id):
        preset = self.find_influence_preset_by_id(preset_id)
        character = get_current_character()
        if preset is None or character is None:
            return False
        try:
            if self.pin_bypass_active:
                if same_component(character, self.pin_bypass_character):
                    self.discard_pin_bypass()
                else:
                    self.restore_pin_bypass()
            applied = apply_effector_influence_preset(character, preset)
            if applied:
                self.active_influence_preset_id = preset.get("id")
        except Exception:
            FBMessageBox(TOOL_NAME, traceback.format_exc(), "OK")
            return False
        self.refresh_toolbar_ui()
        self.refresh_slider_ui()
        self.update()
        return applied

    def save_current_to_influence_preset(self, preset_id):
        preset = self.find_influence_preset_by_id(preset_id)
        character = get_current_character()
        if preset is None or character is None:
            return False
        if not influence_preset_effector_models(character):
            return False
        try:
            preset["effectors"] = capture_effector_influence_state(character)
            self.influence_presets = save_effector_influence_presets(self.influence_presets)
            self.active_influence_preset_id = preset.get("id")
        except Exception:
            FBMessageBox(TOOL_NAME, traceback.format_exc(), "OK")
            return False
        self.update()
        return True

    def add_influence_preset(self):
        character = get_current_character()
        effectors = capture_effector_influence_state(character) if character is not None else {}
        new_preset = {
            "id": next_influence_preset_id(self.influence_presets),
            "name": next_influence_preset_name(self.influence_presets),
            "effectors": effectors,
        }
        try:
            updated = list(self.influence_presets) + [new_preset]
            self.influence_presets = save_effector_influence_presets(updated)
            self.active_influence_preset_id = new_preset["id"]
        except Exception:
            FBMessageBox(TOOL_NAME, traceback.format_exc(), "OK")
            return False
        self.update()
        return True

    def rename_influence_preset(self, preset_id):
        preset = self.find_influence_preset_by_id(preset_id)
        if preset is None:
            return False
        current_name = str(preset.get("name", ""))
        new_name, accepted = QtWidgets.QInputDialog.getText(
            self, "Rename Influence Preset", "Preset name:", text=current_name
        )
        new_name = str(new_name).strip()
        if not accepted or not new_name or new_name == current_name:
            return False
        try:
            preset["name"] = new_name
            self.influence_presets = save_effector_influence_presets(self.influence_presets)
        except Exception:
            FBMessageBox(TOOL_NAME, traceback.format_exc(), "OK")
            return False
        self.update()
        return True

    def delete_influence_preset(self, preset_id):
        if len(self.influence_presets) <= 1:
            return False
        remaining = [preset for preset in self.influence_presets if preset.get("id") != preset_id]
        if len(remaining) == len(self.influence_presets) or not remaining:
            return False
        try:
            self.influence_presets = save_effector_influence_presets(remaining)
            if self.active_influence_preset_id == preset_id:
                self.active_influence_preset_id = None
            if self.hover_influence_preset_id == preset_id:
                self.hover_influence_preset_id = None
            if self.pressed_influence_preset_id == preset_id:
                self.pressed_influence_preset_id = None
        except Exception:
            FBMessageBox(TOOL_NAME, traceback.format_exc(), "OK")
            return False
        self.update()
        return True

    def draw_influence_presets(self, painter):
        character = get_current_character()
        active_id = self.current_active_influence_preset_id(character)
        radius = INFLUENCE_PRESET_DOT_RADIUS
        for preset, (cx, cy) in self.influence_preset_dot_centers():
            preset_id = preset.get("id")
            is_active = active_id is not None and preset_id == active_id
            is_hovered = preset_id == self.hover_influence_preset_id
            center = QtCore.QPointF(cx, cy)

            if is_active:
                painter.setBrush(QtCore.Qt.NoBrush)
                painter.setPen(QtGui.QPen(QtGui.QColor(56, 156, 255), 1.8))
                painter.drawEllipse(center, radius + 2.2, radius + 2.2)
                painter.setBrush(QtGui.QColor(148, 206, 255) if not is_hovered else QtGui.QColor(180, 224, 255))
                painter.setPen(QtGui.QPen(QtGui.QColor(18, 42, 68), 0.9))
            elif is_hovered:
                painter.setBrush(QtGui.QColor(156, 156, 156))
                painter.setPen(QtGui.QPen(QtGui.QColor(212, 212, 212), 1.0))
            else:
                painter.setBrush(QtGui.QColor(102, 102, 102))
                painter.setPen(QtGui.QPen(QtGui.QColor(24, 24, 24), 1.0))
            painter.drawEllipse(center, radius, radius)

    def foot_toe_toggle_button_rects(self):
        return foot_toe_toggle_rects(
            self.logical_background_left(),
            self.logical_background_top(),
        )

    def foot_toe_toggle_hit_test(self, point):
        pad = float(FOOT_TOE_TOGGLE_HIT_PAD)
        for spec, (left, top, width, height) in self.foot_toe_toggle_button_rects():
            rect = QtCore.QRectF(left - pad, top - pad, width + pad * 2.0, height + pad * 2.0)
            if rect.contains(point):
                return spec
        return None

    def foot_toe_toggle_tooltip(self, spec, character=None):
        if spec is None:
            return ""
        if character is None:
            character = get_current_character()
        label = spec.get("label", "")
        ankle_model, toe_model = resolve_foot_toe_effector_models(character, spec.get("side"))
        state = foot_toe_ik_state(ankle_model, toe_model)
        if state == "unavailable":
            return "%s Foot / Toe IK toggle (unavailable on current rig)" % label
        target = next_foot_toe_ik_target(ankle_model, toe_model)
        target_label = "Toe IK" if target == "toe" else "Foot IK"
        state_labels = {
            "foot": "Foot IK active",
            "toe": "Toe IK active",
            "both": "Foot + Toe IK active",
            "none": "Foot & Toe IK off",
        }
        return "%s %s -> Switch to %s (Shift+Click: Both)" % (
            label,
            state_labels.get(state, "Foot / Toe IK"),
            target_label,
        )

    def toggle_foot_toe_ik(self, side, both_feet=False):
        character = get_current_character()
        if character is None:
            return False
        try:
            result = apply_foot_toe_ik_switch(character, side, both_feet=both_feet)
            applied = bool(result.get("applied"))
        except Exception:
            FBMessageBox(TOOL_NAME, traceback.format_exc(), "OK")
            return False
        self.refresh_bake_ui()
        self.refresh_toolbar_ui()
        self.refresh_slider_ui()
        self.update()
        return applied

    def draw_foot_toe_toggles(self, painter):
        character = get_current_character()
        for spec, (left, top, width, height) in self.foot_toe_toggle_button_rects():
            side = spec.get("side")
            ankle_model, toe_model = resolve_foot_toe_effector_models(character, side)
            state = foot_toe_ik_state(ankle_model, toe_model)
            available = state != "unavailable"
            is_hovered = available and side == self.hover_foot_toe_side
            is_pressed = available and side == self.pressed_foot_toe_side
            rect = QtCore.QRectF(left, top, width, height)

            if not available:
                fill_color = QtGui.QColor(32, 32, 32, 70)
                border_color = QtGui.QColor(72, 72, 72, 70)
                arrow_color = QtGui.QColor(135, 135, 135, 70)
                border_width = 0.9
            elif is_pressed:
                fill_color = QtGui.QColor(26, 46, 68)
                border_color = QtGui.QColor(70, 232, 248)
                arrow_color = QtGui.QColor(235, 248, 255)
                border_width = 1.3
            elif state == "toe":
                fill_color = QtGui.QColor(38, 70, 102)
                border_color = QtGui.QColor(70, 232, 248) if is_hovered else QtGui.QColor(56, 156, 255)
                arrow_color = QtGui.QColor(245, 252, 255) if is_hovered else QtGui.QColor(180, 224, 255)
                border_width = 1.4 if is_hovered else 1.25
            elif state == "foot":
                fill_color = QtGui.QColor(52, 60, 68) if is_hovered else QtGui.QColor(44, 50, 56)
                border_color = QtGui.QColor(70, 232, 248) if is_hovered else QtGui.QColor(132, 146, 160)
                arrow_color = QtGui.QColor(245, 252, 255) if is_hovered else QtGui.QColor(222, 226, 232)
                border_width = 1.4 if is_hovered else 1.0
            else:
                fill_color = QtGui.QColor(48, 48, 48) if is_hovered else QtGui.QColor(36, 36, 36)
                border_color = QtGui.QColor(70, 232, 248) if is_hovered else QtGui.QColor(88, 88, 88)
                arrow_color = QtGui.QColor(235, 245, 250) if is_hovered else QtGui.QColor(160, 160, 160)
                border_width = 1.3 if is_hovered else 0.95

            painter.setBrush(fill_color)
            painter.setPen(QtGui.QPen(border_color, border_width))
            painter.drawRoundedRect(rect, 3.5, 3.5)

            cx = rect.center().x()
            cy = rect.center().y()
            arrow_pen = QtGui.QPen(arrow_color, 1.15, QtCore.Qt.SolidLine, QtCore.Qt.RoundCap, QtCore.Qt.RoundJoin)
            painter.setPen(arrow_pen)
            painter.setBrush(QtCore.Qt.NoBrush)

            # Top right-pointing arrow (Foot -> Toe)
            y_top = cy - 2.1
            painter.drawLine(QtCore.QPointF(cx - 4.0, y_top), QtCore.QPointF(cx + 3.8, y_top))
            painter.drawLine(QtCore.QPointF(cx + 1.8, y_top - 1.7), QtCore.QPointF(cx + 3.8, y_top))
            painter.drawLine(QtCore.QPointF(cx + 1.8, y_top + 1.7), QtCore.QPointF(cx + 3.8, y_top))

            # Bottom left-pointing arrow (Toe -> Foot)
            y_bot = cy + 2.1
            painter.drawLine(QtCore.QPointF(cx + 4.0, y_bot), QtCore.QPointF(cx - 3.8, y_bot))
            painter.drawLine(QtCore.QPointF(cx - 1.8, y_bot - 1.7), QtCore.QPointF(cx - 3.8, y_bot))
            painter.drawLine(QtCore.QPointF(cx - 1.8, y_bot + 1.7), QtCore.QPointF(cx - 3.8, y_bot))

    def shift_pressed(self, event=None):
        try:
            if event is not None and event.modifiers() & QtCore.Qt.ShiftModifier:
                return True
        except Exception:
            pass
        try:
            return bool(QtWidgets.QApplication.keyboardModifiers() & QtCore.Qt.ShiftModifier)
        except Exception:
            return False

    def point_in_bone_ui(self, point):
        return QtCore.QRectF(
            self.logical_background_left(), self.logical_background_top(), BACKGROUND_WIDTH, BACKGROUND_HEIGHT
        ).contains(point)

    def mouseMoveEvent(self, event):
        point = self.event_point(event)
        if self.drag_start is not None:
            try:
                left_down = bool(event.buttons() & QtCore.Qt.LeftButton)
            except Exception:
                left_down = False
            if left_down:
                self.drag_current = point
                dx = point.x() - self.drag_start.x()
                dy = point.y() - self.drag_start.y()
                if (dx * dx + dy * dy) ** 0.5 >= BOX_DRAG_THRESHOLD:
                    self.box_selecting = True
                    self.hover_item = None
                    self.hover_influence_preset_id = None
                    self.hover_foot_toe_side = None
                self.update()
                return
        in_bone_ui = self.point_in_bone_ui(point)
        preset = self.influence_preset_hit_test(point) if in_bone_ui else None
        if preset is not None:
            preset_id = preset.get("id")
            if (
                self.hover_influence_preset_id != preset_id
                or self.hover_foot_toe_side is not None
                or self.hover_item is not None
            ):
                self.hover_influence_preset_id = preset_id
                self.hover_foot_toe_side = None
                self.hover_item = None
                self.update()
            try:
                QtWidgets.QToolTip.showText(
                    self.slider_popup_global_point(event),
                    str(preset.get("name", "")),
                    self,
                )
            except Exception:
                pass
            return
        foot_toe_spec = self.foot_toe_toggle_hit_test(point) if in_bone_ui else None
        if foot_toe_spec is not None:
            side = foot_toe_spec.get("side")
            if (
                self.hover_foot_toe_side != side
                or self.hover_influence_preset_id is not None
                or self.hover_item is not None
            ):
                self.hover_foot_toe_side = side
                self.hover_influence_preset_id = None
                self.hover_item = None
                self.update()
            try:
                QtWidgets.QToolTip.showText(
                    self.slider_popup_global_point(event),
                    self.foot_toe_toggle_tooltip(foot_toe_spec),
                    self,
                )
            except Exception:
                pass
            return
        changed = False
        if self.hover_influence_preset_id is not None or self.hover_foot_toe_side is not None:
            self.hover_influence_preset_id = None
            self.hover_foot_toe_side = None
            changed = True
            try:
                QtWidgets.QToolTip.hideText()
            except Exception:
                pass
        item = self.hit_test(point)
        if item is not self.hover_item:
            self.hover_item = item
            changed = True
        if changed:
            self.update()

    def leaveEvent(self, event):
        self.hover_item = None
        if self.hover_influence_preset_id is not None or self.hover_foot_toe_side is not None:
            self.hover_influence_preset_id = None
            self.hover_foot_toe_side = None
            try:
                QtWidgets.QToolTip.hideText()
            except Exception:
                pass
        self.update()

    def mousePressEvent(self, event):
        point = self.event_point(event)
        if event.button() == QtCore.Qt.MiddleButton:
            if self.point_in_bone_ui(point) and self.foot_toe_toggle_hit_test(point) is not None:
                event.accept()
                return
            item = self.hit_test(point) if self.point_in_bone_ui(point) else None
            if item is not None and item.get("kind") == "ik":
                try:
                    self.show_auxiliary_menu(item, self.slider_popup_global_point(event))
                    event.accept()
                except Exception:
                    FBMessageBox(TOOL_NAME, traceback.format_exc(), "OK")
            elif self.auxiliary_menu is not None and self.auxiliary_menu.isVisible():
                self.auxiliary_menu.hide()
            return
        if event.button() == QtCore.Qt.RightButton:
            preset = self.influence_preset_hit_test(point) if self.point_in_bone_ui(point) else None
            if preset is not None:
                try:
                    self.show_influence_preset_context_menu(preset, self.slider_popup_global_point(event))
                    event.accept()
                except Exception:
                    FBMessageBox(TOOL_NAME, traceback.format_exc(), "OK")
                return
            if self.point_in_bone_ui(point) and self.foot_toe_toggle_hit_test(point) is not None:
                event.accept()
                return
            item = self.hit_test(point) if self.point_in_bone_ui(point) else None
            if item is not None and item.get("kind") in ("ik", "aux_effector", "aux_pivot"):
                try:
                    self.show_effector_slider_popup(item, self.slider_popup_global_point(event))
                    # The popup has already refreshed the controls it owns.
                    # Bake and toolbar state are unrelated and the regular UI
                    # timer will refresh them without delaying popup painting.
                    self.update()
                    event.accept()
                except Exception:
                    FBMessageBox(TOOL_NAME, traceback.format_exc(), "OK")
            elif self.point_in_bone_ui(point) and item is None:
                try:
                    self.close_effector_slider_popup()
                    select_items(self.all_picker_items(), False)
                    self.refresh_toolbar_ui()
                    self.refresh_slider_ui()
                    self.update()
                    event.accept()
                except Exception:
                    FBMessageBox(TOOL_NAME, traceback.format_exc(), "OK")
            return
        if event.button() != QtCore.Qt.LeftButton or not self.point_in_bone_ui(point):
            return
        preset = self.influence_preset_hit_test(point)
        if preset is not None:
            self.close_effector_slider_popup()
            if self.influence_preset_menu is not None and self.influence_preset_menu.isVisible():
                self.influence_preset_menu.hide()
            self.pressed_influence_preset_id = preset.get("id")
            event.accept()
            return
        foot_toe_spec = self.foot_toe_toggle_hit_test(point)
        if foot_toe_spec is not None:
            self.close_effector_slider_popup()
            if self.influence_preset_menu is not None and self.influence_preset_menu.isVisible():
                self.influence_preset_menu.hide()
            self.pressed_foot_toe_side = foot_toe_spec.get("side")
            self.update()
            event.accept()
            return
        press_item = self.hit_test(point)
        if press_item is None:
            self.close_effector_slider_popup()
        self.drag_start = point
        self.drag_current = point
        self.drag_press_item = press_item
        self.drag_additive = self.shift_pressed(event)
        self.box_selecting = False

    def mouseReleaseEvent(self, event):
        if event.button() == QtCore.Qt.LeftButton and self.pressed_influence_preset_id is not None:
            pressed_id = self.pressed_influence_preset_id
            self.pressed_influence_preset_id = None
            released_preset = self.influence_preset_hit_test(self.event_point(event))
            if released_preset is not None and released_preset.get("id") == pressed_id:
                self.apply_influence_preset_by_id(pressed_id)
            event.accept()
            return
        if event.button() == QtCore.Qt.LeftButton and self.pressed_foot_toe_side is not None:
            pressed_side = self.pressed_foot_toe_side
            self.pressed_foot_toe_side = None
            released_spec = self.foot_toe_toggle_hit_test(self.event_point(event))
            if released_spec is not None and released_spec.get("side") == pressed_side:
                self.toggle_foot_toe_ik(pressed_side, both_feet=self.shift_pressed(event))
            else:
                self.update()
            event.accept()
            return
        if event.button() != QtCore.Qt.LeftButton or self.drag_start is None:
            return
        point = self.event_point(event)
        self.drag_current = point
        try:
            if self.box_selecting:
                rect = self.current_box()
                character = get_current_character()
                items = [
                    item for item in self.all_picker_items(character)
                    if rect.intersects(self.item_rect(item)) and get_model_for_item(character, item) is not None
                ]
                select_items(items, self.drag_additive)
            else:
                item = self.hit_test(point) or self.drag_press_item
                if item is not None:
                    select_item(item, self.drag_additive)
                elif self.point_in_bone_ui(point):
                    character = get_current_character()
                    keying_mode = get_character_controls_keying_mode(character) if character is not None else None
                    if keying_mode is None and character is not None:
                        keying_mode = normalize_keying_mode(read_character_keying_mode(character))
                    clear_model_selection()
                    if character is not None and keying_mode is not None:
                        restore_character_controls_keying_mode(character, keying_mode)
                    evaluate_scene()
        except Exception:
            FBMessageBox(TOOL_NAME, traceback.format_exc(), "OK")
        self.drag_start = None
        self.drag_current = None
        self.drag_press_item = None
        self.box_selecting = False
        self.refresh_bake_ui()
        self.refresh_toolbar_ui()
        self.refresh_slider_ui()
        self.update()


class FullBodyPickerWidgetHolder(FBWidgetHolder):
    def WidgetCreate(self, pWidgetParent):
        global _NATIVE_WIDGET
        parent = wrapInstance(pWidgetParent, QtWidgets.QWidget)
        self.native_widget = FullBodyPickerWidget(parent)
        _NATIVE_WIDGET = self.native_widget
        return getCppPointer(self.native_widget)[0]


def add_fill_region(tool, region_name, control):
    x = FBAddRegionParam(0, FBAttachType.kFBAttachLeft, "")
    y = FBAddRegionParam(0, FBAttachType.kFBAttachTop, "")
    w = FBAddRegionParam(0, FBAttachType.kFBAttachRight, "")
    h = FBAddRegionParam(0, FBAttachType.kFBAttachBottom, "")
    tool.AddRegion(region_name, region_name, x, y, w, h)
    tool.SetControl(region_name, control)


def dock_picker_at_viewer_right():
    widget = _NATIVE_WIDGET
    if widget is None:
        return False
    dock = widget.parentWidget()
    while dock is not None and not isinstance(dock, QtWidgets.QDockWidget):
        dock = dock.parentWidget()
    if dock is None:
        return False
    main_window = dock.parentWidget()
    while main_window is not None and not isinstance(main_window, QtWidgets.QMainWindow):
        main_window = main_window.parentWidget()
    if main_window is None:
        return False

    dock.setObjectName(DOCK_OBJECT_NAME)
    viewer_dock = None
    for candidate in main_window.findChildren(QtWidgets.QDockWidget):
        if candidate is not dock and candidate.windowTitle().strip().lower() == "viewer":
            viewer_dock = candidate
            break

    correctly_aligned = False
    if viewer_dock is not None and not dock.isFloating():
        viewer_rect = viewer_dock.geometry()
        dock_rect = dock.geometry()
        correctly_aligned = (
            dock_rect.x() >= viewer_rect.x() + viewer_rect.width() - 2
            and abs(dock_rect.y() - viewer_rect.y()) <= 3
            and abs(dock_rect.height() - viewer_rect.height()) <= 3
        )

    if not correctly_aligned:
        dock.setFloating(False)
        main_window.addDockWidget(QtCore.Qt.RightDockWidgetArea, dock)
        if viewer_dock is not None:
            main_window.splitDockWidget(viewer_dock, dock, QtCore.Qt.Horizontal)

    if abs(dock.width() - DOCK_WIDTH) > 2:
        try:
            main_window.resizeDocks([dock], [DOCK_WIDTH + 1], QtCore.Qt.Horizontal)
        except Exception:
            pass
    dock.show()
    return True


def picker_dock_context():
    widget = _NATIVE_WIDGET
    if widget is None:
        return None, None
    dock = widget.parentWidget()
    while dock is not None and not isinstance(dock, QtWidgets.QDockWidget):
        dock = dock.parentWidget()
    if dock is None:
        return None, None
    main_window = dock.parentWidget()
    while main_window is not None and not isinstance(main_window, QtWidgets.QMainWindow):
        main_window = main_window.parentWidget()
    return dock, main_window


def dock_layout_path():
    return os.path.join(os.path.dirname(os.path.abspath(__file__)), DOCK_LAYOUT_FILENAME)


def dock_reference_identity(dock):
    return {
        "object_name": str(dock.objectName() or ""),
        "title": str(dock.windowTitle() or ""),
    }


def adjacent_dock_reference(main_window, picker_dock):
    picker_rect = picker_dock.geometry()
    best = None
    for candidate in main_window.findChildren(QtWidgets.QDockWidget):
        if candidate is picker_dock or not candidate.isVisible() or candidate.isFloating():
            continue
        candidate_rect = candidate.geometry()
        vertical_overlap = max(
            0,
            min(picker_rect.bottom(), candidate_rect.bottom()) - max(picker_rect.top(), candidate_rect.top()) + 1,
        )
        horizontal_overlap = max(
            0,
            min(picker_rect.right(), candidate_rect.right()) - max(picker_rect.left(), candidate_rect.left()) + 1,
        )
        relations = []
        if vertical_overlap > 0:
            if picker_rect.left() >= candidate_rect.right():
                relations.append((picker_rect.left() - candidate_rect.right(), -vertical_overlap, "right"))
            if candidate_rect.left() >= picker_rect.right():
                relations.append((candidate_rect.left() - picker_rect.right(), -vertical_overlap, "left"))
        if horizontal_overlap > 0:
            if picker_rect.top() >= candidate_rect.bottom():
                relations.append((picker_rect.top() - candidate_rect.bottom(), -horizontal_overlap, "bottom"))
            if candidate_rect.top() >= picker_rect.bottom():
                relations.append((candidate_rect.top() - picker_rect.bottom(), -horizontal_overlap, "top"))
        for gap, negative_overlap, relation in relations:
            score = (gap, negative_overlap)
            if best is None or score < best[0]:
                best = (score, candidate, relation)
    if best is None:
        return None, None
    return best[1], best[2]


def save_current_picker_dock_layout():
    picker_dock, main_window = picker_dock_context()
    if picker_dock is None or main_window is None:
        raise RuntimeError("The full-body picker is not open.")
    if picker_dock.isFloating():
        raise RuntimeError("Dock the full-body picker before saving its position.")

    reference = None
    relation = None
    tabified = main_window.tabifiedDockWidgets(picker_dock)
    if tabified:
        reference = tabified[0]
        relation = "tab"
    else:
        reference, relation = adjacent_dock_reference(main_window, picker_dock)
    if reference is None or relation is None:
        raise RuntimeError("Could not determine the picker's dock relationship.")

    payload = {
        "version": 1,
        "reference": dock_reference_identity(reference),
        "relation": relation,
        "width": int(picker_dock.width()),
        "height": int(picker_dock.height()),
    }
    path = dock_layout_path()
    temporary_path = path + ".tmp"
    try:
        with open(temporary_path, "w", encoding="utf-8") as stream:
            json.dump(payload, stream, indent=2, sort_keys=True)
        os.replace(temporary_path, path)
    finally:
        if os.path.exists(temporary_path):
            os.remove(temporary_path)
    return path


def load_picker_dock_layout():
    path = dock_layout_path()
    if not os.path.isfile(path):
        return None
    try:
        with open(path, "r", encoding="utf-8") as stream:
            payload = json.load(stream)
        if int(payload.get("version", 0)) != 1:
            return None
        return payload
    except Exception:
        return None


def find_saved_reference_dock(main_window, identity):
    object_name = str((identity or {}).get("object_name", ""))
    title = str((identity or {}).get("title", ""))
    candidates = main_window.findChildren(QtWidgets.QDockWidget)
    if object_name:
        for candidate in candidates:
            if candidate.objectName() == object_name:
                return candidate
    if title:
        for candidate in candidates:
            if candidate.windowTitle() == title:
                return candidate
    return None


def dock_relation_matches(picker_dock, reference, relation):
    if picker_dock.isFloating():
        return False
    picker_rect = picker_dock.geometry()
    reference_rect = reference.geometry()
    if relation == "right":
        return picker_rect.left() >= reference_rect.right() and abs(picker_rect.top() - reference_rect.top()) <= 3
    if relation == "left":
        return reference_rect.left() >= picker_rect.right() and abs(picker_rect.top() - reference_rect.top()) <= 3
    if relation == "bottom":
        return picker_rect.top() >= reference_rect.bottom() and abs(picker_rect.left() - reference_rect.left()) <= 3
    if relation == "top":
        return reference_rect.top() >= picker_rect.bottom() and abs(picker_rect.left() - reference_rect.left()) <= 3
    return False


def restore_picker_dock_layout():
    layout = load_picker_dock_layout()
    if not layout:
        return dock_picker_at_viewer_right()
    picker_dock, main_window = picker_dock_context()
    if picker_dock is None or main_window is None:
        return False
    reference = find_saved_reference_dock(main_window, layout.get("reference"))
    relation = str(layout.get("relation", ""))
    if reference is None or relation not in ("left", "right", "top", "bottom", "tab"):
        return dock_picker_at_viewer_right()

    picker_dock.setObjectName(DOCK_OBJECT_NAME)
    picker_dock.setFloating(False)
    if relation == "tab":
        if picker_dock not in main_window.tabifiedDockWidgets(reference):
            main_window.addDockWidget(QtCore.Qt.RightDockWidgetArea, picker_dock)
            main_window.tabifyDockWidget(reference, picker_dock)
        picker_dock.raise_()
    elif not dock_relation_matches(picker_dock, reference, relation):
        main_window.addDockWidget(QtCore.Qt.RightDockWidgetArea, picker_dock)
        orientation = QtCore.Qt.Horizontal if relation in ("left", "right") else QtCore.Qt.Vertical
        if relation in ("right", "bottom"):
            main_window.splitDockWidget(reference, picker_dock, orientation)
        else:
            main_window.splitDockWidget(picker_dock, reference, orientation)

    target = int(layout.get("width", DOCK_WIDTH)) if relation in ("left", "right", "tab") else int(layout.get("height", 519))
    orientation = QtCore.Qt.Horizontal if relation in ("left", "right", "tab") else QtCore.Qt.Vertical
    try:
        main_window.resizeDocks([picker_dock], [max(50, target + 1)], orientation)
    except Exception:
        pass
    picker_dock.show()
    return True


def destroy_existing_picker():
    global _TOOL, _NATIVE_WIDGET
    stop_character_controls_walk_in_place_controller()
    _NATIVE_WIDGET = None
    _TOOL = None
    try:
        FBDestroyToolByName(TOOL_NAME)
    except Exception:
        pass


def create_tool():
    global _TOOL
    picker_data()
    remove_custom_selection_keying_groups()
    start_character_controls_walk_in_place_controller()
    _TOOL = FBCreateUniqueTool(TOOL_NAME)
    _TOOL.StartSizeX = 297
    _TOOL.StartSizeY = 590
    holder = FullBodyPickerWidgetHolder()
    add_fill_region(_TOOL, "main", holder)
    ShowTool(_TOOL)
    restore_picker_dock_layout()
    QtCore.QTimer.singleShot(0, restore_picker_dock_layout)
    QtCore.QTimer.singleShot(250, restore_picker_dock_layout)
    QtCore.QTimer.singleShot(1000, restore_picker_dock_layout)


def run_with_error_dialog():
    try:
        create_tool()
    except Exception:
        FBMessageBox(TOOL_NAME, traceback.format_exc(), "OK")


run_with_error_dialog()
