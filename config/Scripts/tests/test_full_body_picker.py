import ast
import os
import sys
import types
import unittest
from unittest import mock

from mobu_tools_manager.catalog import FEATURE_BY_ID


SCRIPTS_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PICKER_PATH = os.path.join(SCRIPTS_ROOT, "CustomFullBodyBonePicker.py")
MENU_PATH = os.path.join(SCRIPTS_ROOT, "CustomFullBodyBonePickerWindowMenu.py")


def _load_defs(path, def_names, namespace):
    with open(path, "r", encoding="utf-8-sig") as stream:
        tree = ast.parse(stream.read(), path)
    wanted = set(def_names)
    nodes = [
        node
        for node in tree.body
        if isinstance(node, (ast.FunctionDef, ast.ClassDef)) and node.name in wanted
    ]
    found = set(node.name for node in nodes)
    if found != wanted:
        raise AssertionError("Missing defs: %s" % sorted(wanted - found))
    module = ast.Module(body=nodes, type_ignores=[])
    ast.fix_missing_locations(module)
    exec(compile(module, path, "exec"), namespace, namespace)
    return namespace


def _load_functions(path, function_names, namespace):
    with open(path, "r", encoding="utf-8-sig") as stream:
        tree = ast.parse(stream.read(), path)
    wanted = set(function_names)
    functions = [
        node
        for node in tree.body
        if isinstance(node, ast.FunctionDef) and node.name in wanted
    ]
    found = set(node.name for node in functions)
    if found != wanted:
        raise AssertionError("Missing functions: %s" % sorted(wanted - found))
    module = ast.Module(body=functions, type_ignores=[])
    ast.fix_missing_locations(module)
    exec(compile(module, path, "exec"), namespace, namespace)
    return namespace


def _class_method_source(path, class_name, method_name):
    with open(path, "r", encoding="utf-8-sig") as stream:
        source = stream.read()
    tree = ast.parse(source, path)
    for node in tree.body:
        if not isinstance(node, ast.ClassDef) or node.name != class_name:
            continue
        for method in node.body:
            if isinstance(method, ast.FunctionDef) and method.name == method_name:
                return ast.get_source_segment(source, method) or ""
    raise AssertionError("Missing %s.%s" % (class_name, method_name))


def _load_class_method(path, class_name, method_name, namespace):
    with open(path, "r", encoding="utf-8-sig") as stream:
        tree = ast.parse(stream.read(), path)
    for node in tree.body:
        if not isinstance(node, ast.ClassDef) or node.name != class_name:
            continue
        for method in node.body:
            if isinstance(method, ast.FunctionDef) and method.name == method_name:
                module = ast.Module(body=[method], type_ignores=[])
                ast.fix_missing_locations(module)
                exec(compile(module, path, "exec"), namespace, namespace)
                return namespace[method_name]
    raise AssertionError("Missing %s.%s" % (class_name, method_name))


class _FakePlotOptions(object):
    pass


class _FakeTime(object):
    def __init__(self, *args):
        self.args = args


class _FakeRotationFilter(object):
    kFBRotationFilterNone = object()
    kFBRotationFilterGimbleKiller = object()
    kFBRotationFilterUnroll = object()


class _FakePlayer(object):
    def __init__(self, time_mode):
        self.time_mode = time_mode

    def GetTransportFps(self):
        return self.time_mode


class _FakeCharacterExtension(object):
    def __init__(self, selected):
        self.selected = selected

    def IsElementSelected(self):
        return self.selected


class _FakeCharacter(object):
    def __init__(self, extensions):
        self.CharacterExtensions = extensions


class _FakeSelectableModel(object):
    def __init__(self):
        self.Transformable = False
        self.hard_select_calls = 0

    def HardSelect(self):
        self.hard_select_calls += 1


class FullBodyPickerTests(unittest.TestCase):
    def test_last_selected_model_avoids_redundant_hard_select(self):
        calls = []
        model = _FakeSelectableModel()
        namespace = {"FBSetLastSelectedModel": lambda candidate: calls.append(candidate)}
        _load_functions(PICKER_PATH, ("make_model_last_selected",), namespace)

        namespace["make_model_last_selected"](model)

        self.assertTrue(model.Transformable)
        self.assertEqual([model], calls)
        self.assertEqual(0, model.hard_select_calls)

    def test_last_selected_model_uses_hard_select_as_fallback(self):
        model = _FakeSelectableModel()

        def fail_last_selected(_candidate):
            raise RuntimeError("unsupported")

        namespace = {"FBSetLastSelectedModel": fail_last_selected}
        _load_functions(PICKER_PATH, ("make_model_last_selected",), namespace)

        namespace["make_model_last_selected"](model)

        self.assertTrue(model.Transformable)
        self.assertEqual(1, model.hard_select_calls)

    def test_refresh_timer_reuses_one_keying_mode_snapshot(self):
        source = _class_method_source(
            PICKER_PATH,
            "FullBodyPickerWidget",
            "on_refresh_timer",
        )

        self.assertEqual(1, source.count("current_character_keying_mode(character)"))
        self.assertIn("self.refresh_bake_ui(character, keying_mode)", source)
        self.assertIn("self.refresh_toolbar_ui(character, keying_mode)", source)

    def test_effector_rmb_does_not_refresh_unrelated_ui_before_paint(self):
        source = _class_method_source(
            PICKER_PATH,
            "FullBodyPickerWidget",
            "mousePressEvent",
        )
        right_button_branch = source.split(
            "if event.button() == QtCore.Qt.RightButton:", 1
        )[1].split(
            "if event.button() != QtCore.Qt.LeftButton", 1
        )[0]
        effector_branch = right_button_branch.split(
            "elif self.point_in_bone_ui(point) and item is None:", 1
        )[0]

        self.assertIn("self.show_effector_slider_popup", effector_branch)
        self.assertNotIn("self.refresh_bake_ui()", effector_branch)
        self.assertNotIn("self.refresh_toolbar_ui()", effector_branch)

    def test_slider_changes_coalesce_evaluation_without_full_ui_refresh(self):
        source = _class_method_source(
            PICKER_PATH,
            "FullBodyPickerWidget",
            "on_slider_value_changed",
        )
        active_change_path = source.split("try:", 1)[1]

        self.assertIn("self.request_slider_evaluation()", active_change_path)
        self.assertIn('controls["value"].setText', active_change_path)
        self.assertNotIn("evaluate_scene()", active_change_path)
        self.assertNotIn("self.refresh_slider_ui()", active_change_path)
        self.assertNotIn("self.update()", active_change_path)

    def test_slider_evaluation_timer_is_owned_bounded_and_cleanup_safe(self):
        init_source = _class_method_source(
            PICKER_PATH,
            "FullBodyPickerWidget",
            "__init__",
        )
        create_source = _class_method_source(
            PICKER_PATH,
            "FullBodyPickerWidget",
            "create_slider_controls",
        )
        request_source = _class_method_source(
            PICKER_PATH,
            "FullBodyPickerWidget",
            "request_slider_evaluation",
        )
        refresh_source = _class_method_source(
            PICKER_PATH,
            "FullBodyPickerWidget",
            "on_refresh_timer",
        )
        close_source = _class_method_source(
            PICKER_PATH,
            "FullBodyPickerWidget",
            "closeEvent",
        )

        self.assertIn("QtCore.QTimer(self)", init_source)
        self.assertIn("setSingleShot(True)", init_source)
        self.assertIn("slider.sliderPressed.connect", create_source)
        self.assertIn("slider.sliderReleased.connect", create_source)
        self.assertIn("if not self.slider_evaluation_timer.isActive()", request_source)
        self.assertIn("SLIDER_EVALUATION_INTERVAL_MS", request_source)
        self.assertIn("if self.slider_edit_active", refresh_source)
        self.assertIn("self.slider_evaluation_timer.stop()", close_source)

    def test_plot_options_use_current_transport_time_mode(self):
        namespace = {
            "FBPlotOptions": _FakePlotOptions,
            "FBTime": _FakeTime,
            "FBRotationFilter": _FakeRotationFilter,
            "DEFAULT_CHARACTER_PLOT_SETTINGS": {
                "plot_all_takes": False,
                "use_constant_key_reducer": False,
                "constant_key_reducer_keep_one_key": True,
                "precise_time_discontinuities": True,
                "plot_locked_properties": True,
                "plot_aux_effectors": True,
                "evaluate_deformation": True,
                "rotation_filter": "gimbal_killer",
            },
            "ROTATION_FILTER_ITEMS": (
                ("none", "None", "kFBRotationFilterNone"),
                ("gimbal_killer", "Gimbal Killer", "kFBRotationFilterGimbleKiller"),
                ("unroll", "Unroll", "kFBRotationFilterUnroll"),
            ),
        }
        _load_functions(
            PICKER_PATH,
            (
                "current_transport_time_mode",
                "normalized_character_plot_settings",
                "rotation_filter_from_setting",
                "create_character_plot_options",
            ),
            namespace,
        )

        for time_mode in ("30fps-mode", "60fps-mode"):
            namespace["FBPlayerControl"] = lambda mode=time_mode: _FakePlayer(mode)
            options = namespace["create_character_plot_options"]()
            self.assertEqual((0, 0, 0, 1, 0, time_mode), options.PlotPeriod.args)
            self.assertTrue(options.PlotOnFrame)
            self.assertFalse(options.PlotTranslationOnRootOnly)

        skeleton_options = namespace["create_character_plot_options"](True)
        self.assertTrue(skeleton_options.PlotTranslationOnRootOnly)
        configured_options = namespace["create_character_plot_options"](
            False,
            {
                "plot_all_takes": True,
                "use_constant_key_reducer": True,
                "rotation_filter": "none",
            },
        )
        self.assertTrue(configured_options.PlotAllTakes)
        self.assertTrue(configured_options.UseConstantKeyReducer)
        self.assertIs(
            _FakeRotationFilter.kFBRotationFilterNone,
            configured_options.RotationFilterToApply,
        )

    def test_window_menu_launch_dispatches_managed_picker(self):
        calls = []
        fake_package = types.ModuleType("mobu_tools_manager")
        fake_package.dispatch = lambda feature_id: calls.append(feature_id) or "opened"
        namespace = {
            "PICKER_FEATURE_ID": "pickers.full_body",
            "destroy_existing_picker": lambda: calls.append("destroyed"),
        }
        _load_functions(MENU_PATH, ("run_picker_script",), namespace)

        with mock.patch.dict(sys.modules, {"mobu_tools_manager": fake_package}):
            result = namespace["run_picker_script"]()

        self.assertEqual("opened", result)
        self.assertEqual(("destroyed", "pickers.full_body"), tuple(calls))

    def test_catalog_registers_full_body_picker_as_managed_tool(self):
        feature = FEATURE_BY_ID["pickers.full_body"]
        self.assertEqual("tool", feature.kind)
        self.assertEqual("CustomFullBodyBonePicker.py", feature.primary)
        self.assertEqual("run_with_error_dialog", feature.entrypoint)
        self.assertTrue(feature.resident)
        self.assertIn(
            "CustomFullBodyBonePickerWindowMenu.py",
            feature.resident_files,
        )

    def test_scoped_bake_accepts_selected_attached_character_extension(self):
        namespace = {"selected_picker_models": lambda character: []}
        _load_functions(
            PICKER_PATH,
            ("selected_character_extensions", "has_selected_bake_scope"),
            namespace,
        )

        character = _FakeCharacter(
            (_FakeCharacterExtension(False), _FakeCharacterExtension(True))
        )
        selected = namespace["selected_character_extensions"](character)

        self.assertEqual(1, len(selected))
        self.assertTrue(namespace["has_selected_bake_scope"](character))
        self.assertFalse(
            namespace["has_selected_bake_scope"](
                _FakeCharacter((_FakeCharacterExtension(False),))
            )
        )

    def test_control_rig_bake_guard_allows_selected_extension_in_body_part_mode(self):
        body_part_mode = object()
        selection_mode = object()
        character = object()
        namespace = {
            "FBCharacterKeyingMode": types.SimpleNamespace(
                kFBCharacterKeyingBodyPart=body_part_mode,
                kFBCharacterKeyingSelection=selection_mode,
            ),
            "current_character_keying_mode": lambda candidate: body_part_mode,
            "character_source_state": lambda candidate: ("control_rig", None),
            "get_current_control_set": lambda candidate: object(),
            "has_selected_bake_scope": lambda candidate: True,
        }
        can_bake = _load_class_method(
            PICKER_PATH,
            "FullBodyPickerWidget",
            "can_bake_to_control_rig",
            namespace,
        )

        self.assertTrue(can_bake(None, character))
        namespace["has_selected_bake_scope"] = lambda candidate: False
        self.assertFalse(can_bake(None, character))

    def test_bake_row_exposes_more_plot_menu(self):
        create_source = _class_method_source(
            PICKER_PATH,
            "FullBodyPickerWidget",
            "create_bake_controls",
        )
        refresh_source = _class_method_source(
            PICKER_PATH,
            "FullBodyPickerWidget",
            "refresh_bake_ui",
        )
        bake_source = _class_method_source(
            PICKER_PATH,
            "FullBodyPickerWidget",
            "run_character_bake",
        )
        position_source = _class_method_source(
            PICKER_PATH,
            "FullBodyPickerWidget",
            "position_bake_controls",
        )
        settings_source = _class_method_source(
            PICKER_PATH,
            "FullBodyPickerWidget",
            "edit_bake_settings",
        )
        control_rig_guard_source = _class_method_source(
            PICKER_PATH,
            "FullBodyPickerWidget",
            "can_bake_to_control_rig",
        )

        self.assertIn('setObjectName("bake_plot_menu")', create_source)
        self.assertIn('setObjectName("exact_bake_layers")', create_source)
        self.assertIn('setText("...")', create_source)
        self.assertIn('self.exact_bake_layers', create_source)
        self.assertIn('EXACT_BAKE_TOGGLE_SPECS', create_source)
        self.assertIn('addAction("Bake (Plot) To Skeleton...")', create_source)
        self.assertIn('addAction("Bake (Plot) To Control Rig...")', create_source)
        self.assertIn('self.bake_to_skeleton_with_settings', create_source)
        self.assertIn('self.bake_to_control_rig_with_settings', create_source)
        self.assertIn('bake_menu.aboutToShow.connect(self.refresh_bake_menu_actions)', create_source)
        self.assertIn('self.bake_plot_menu = bake_menu', create_source)
        self.assertIn('"exact_layers": exact_bake_button', create_source)
        self.assertIn('"menu": bake_menu_button', create_source)
        self.assertIn('self._set_widget_enabled_if_changed(bake_menu_button, True)', refresh_source)
        self.assertIn('self.set_bake_menu_action_enabled("skeleton", has_character)', refresh_source)
        self.assertIn('self.set_bake_menu_action_enabled("control_rig", has_character)', refresh_source)
        self.assertIn('self.bake_buttons["exact_layers"].setGeometry(', position_source)
        self.assertIn('self.bake_buttons["menu"].setGeometry(', position_source)
        self.assertIn("has_selected_bake_scope(character)", control_rig_guard_source)
        self.assertIn('Sampling is one key per frame at the active transport rate', settings_source)
        self.assertIn('"Plot all takes"', settings_source)
        self.assertIn('"Rotation filter"', settings_source)
        self.assertLess(
            bake_source.index("try:"),
            bake_source.index("self.refresh_bake_ui()"),
        )
        with open(PICKER_PATH, "r", encoding="utf-8") as picker_file:
            picker_text = picker_file.read()
        self.assertIn('"rotation_filter": "unroll"', picker_text)
        self.assertIn("return FBRotationFilter.kFBRotationFilterUnroll", picker_text)

    def test_auxiliary_drawing_renders_reach_and_pull_fills(self):
        source = _class_method_source(
            PICKER_PATH,
            "FullBodyPickerWidget",
            "draw_auxiliary",
        )
        self.assertIn('normalized_effector_property_value(model, "IK Reach Translation")', source)
        self.assertIn('normalized_effector_property_value(model, "IK Reach Rotation")', source)
        self.assertIn('normalized_effector_property_value(pull_model, "IK Pull")', source)
        self.assertIn('effector_fill_color(pull_ratio, alpha)', source)
        self.assertIn('self.draw_half_circle_fill(painter, center, radius, translation_ratio, False, fill_color)', source)
        self.assertIn('self.draw_half_circle_fill(painter, center, radius, rotation_ratio, True, fill_color)', source)

    def test_property_accessibility_and_safe_setting(self):
        namespace = {}
        _load_functions(
            PICKER_PATH,
            (
                "is_property_accessible",
                "property_range",
                "clamp",
                "set_property_float",
                "property_float",
            ),
            namespace,
        )

        class AccessibleProp:
            def __init__(self, val=50.0):
                self._val = val

            @property
            def Data(self):
                return self._val

            @Data.setter
            def Data(self, val):
                self._val = val

            def GetMin(self):
                return 0.0

            def GetMax(self):
                return 100.0

        class InaccessibleProp:
            @property
            def Data(self):
                raise NotImplementedError("Unable to access the data for this type of property.")

            @Data.setter
            def Data(self, val):
                raise NotImplementedError("Unable to access the data for this type of property.")

        accessible = AccessibleProp(25.0)
        inaccessible = InaccessibleProp()

        self.assertTrue(namespace["is_property_accessible"](accessible))
        self.assertFalse(namespace["is_property_accessible"](inaccessible))
        self.assertFalse(namespace["is_property_accessible"](None))

        self.assertEqual(25.0, namespace["property_float"](accessible))
        self.assertEqual(0.0, namespace["property_float"](inaccessible))
        self.assertEqual(0.0, namespace["property_float"](None))

        self.assertTrue(namespace["set_property_float"](accessible, 75.0))
        self.assertEqual(75.0, accessible.Data)

        # Setting on inaccessible prop returns False safely without raising NotImplementedError
        self.assertFalse(namespace["set_property_float"](inaccessible, 50.0))
        self.assertFalse(namespace["set_property_float"](None, 50.0))

    def test_auxiliary_effector_delegates_pull_to_base_effector(self):
        source = _class_method_source(
            PICKER_PATH,
            "FullBodyPickerWidget",
            "draw_auxiliary",
        )
        self.assertIn("base_model = get_model_for_item(character, item.get(\"base_item\")) or base_effector_model_for_model(character, model)", source)
        self.assertIn("pull_model = base_model if base_model is not None else model", source)

    def test_select_item_calls_restore_character_controls_keying_mode(self):
        source = _class_method_source(
            PICKER_PATH,
            "FullBodyPickerWidget",
            "mouseReleaseEvent",
        )
        self.assertIn("restore_character_controls_keying_mode(character, keying_mode)", source)

        select_source = ""
        with open(PICKER_PATH, "r", encoding="utf-8-sig") as stream:
            content = stream.read()
        self.assertIn("restore_character_controls_keying_mode(character, keying_mode)", content)

    def test_restore_character_controls_keying_mode_assigns_mode_and_activates_group(self):
        mode_val = "kFBCharacterKeyingFullBody"
        calls = []

        class FakeGroup(object):
            def __init__(self, name):
                self.Name = name
                self.active = False

            def SetActive(self, active):
                self.active = active
                calls.append(("SetActive", self.Name, active))

        class FakeChar(object):
            def __init__(self):
                self.Name = "TestChar"
                self.LongName = "TestChar"
                self.KeyingMode = None

        fake_char = FakeChar()
        fake_group = FakeGroup("TestChar - Full Body")
        namespace = {
            "FBApplication": lambda: types.SimpleNamespace(CurrentCharacter=None),
            "FBSystem": lambda: types.SimpleNamespace(
                Scene=types.SimpleNamespace(KeyingGroups=[fake_group], Components=[])
            ),
            "FBCharacterKeyingMode": types.SimpleNamespace(
                kFBCharacterKeyingFullBody=mode_val,
                kFBCharacterKeyingFullBodyNoPull="kFBCharacterKeyingFullBodyNoPull",
                kFBCharacterKeyingBodyPart="kFBCharacterKeyingBodyPart",
                kFBCharacterKeyingSelection="kFBCharacterKeyingSelection",
            ),
            "remove_custom_selection_keying_groups": lambda: None,
            "_LAST_UI_KEYING_MODE": None,
        }
        _load_functions(
            PICKER_PATH,
            (
                "restore_character_controls_keying_mode",
            ),
            namespace,
        )

        namespace["restore_character_controls_keying_mode"](fake_char, mode_val)

        self.assertEqual(mode_val, fake_char.KeyingMode)
        self.assertEqual(mode_val, namespace["_LAST_UI_KEYING_MODE"])

    def test_toe_fk_body_node_id_mappings(self):
        fake_body_nodes = types.SimpleNamespace(
            kFBLeftFootNodeId="LeftFoot",
            kFBRightFootNodeId="RightFoot",
            kFBLeftFootThumbANodeId="LeftFootThumbA",
            kFBLeftFootIndexBNodeId="LeftFootIndexB",
            kFBRightFootPinkyCNodeId="RightFootPinkyC",
            kFBLeftExtraFootFingerANodeId="LeftExtraFootFingerA",
            kFBRightFootThumbInNodeId="RightFootThumbIn",
            kFBRightFootIndexInNodeId="RightFootIndexIn",
        )
        namespace = {"FBBodyNodeId": fake_body_nodes}
        _load_functions(PICKER_PATH, ("toe_fk_body_node_id",), namespace)

        fn = namespace["toe_fk_body_node_id"]
        self.assertEqual("LeftFoot", fn("Left Toe"))
        self.assertEqual("RightFoot", fn("Right Toe"))
        self.assertEqual("LeftFoot", fn("Left ToeBase"))
        self.assertEqual("LeftFootThumbA", fn("Left BigToe1"))
        self.assertEqual("LeftFootIndexB", fn("Left IndexToe2"))
        self.assertEqual("RightFootPinkyC", fn("Right PinkyToe3"))
        self.assertEqual("LeftExtraFootFingerA", fn("Left ExtraToe1"))
        self.assertEqual("RightFootThumbIn", fn("Right InThumbToe"))
        self.assertEqual("RightFootIndexIn", fn("Right InIndexToe"))

    def test_hand_fk_body_node_id_mappings(self):
        fake_body_nodes = types.SimpleNamespace(
            kFBLeftWristNodeId="LeftWrist",
            kFBRightWristNodeId="RightWrist",
            kFBLeftThumbANodeId="LeftThumbA",
            kFBLeftThumbBNodeId="LeftThumbB",
            kFBLeftThumbCNodeId="LeftThumbC",
            kFBLeftThumbInNodeId="LeftThumbIn",
            kFBLeftIndexANodeId="LeftIndexA",
            kFBRightIndexBNodeId="RightIndexB",
            kFBRightIndexCNodeId="RightIndexC",
            kFBRightIndexInNodeId="RightIndexIn",
            kFBLeftExtraFingerANodeId="LeftExtraFingerA",
            kFBLeftExtraFingerInNodeId="LeftExtraFingerIn",
            kFBRightPinkyDNodeId="RightPinkyD",
        )
        namespace = {"FBBodyNodeId": fake_body_nodes}
        _load_functions(PICKER_PATH, ("hand_fk_body_node_id",), namespace)

        fn = namespace["hand_fk_body_node_id"]
        self.assertEqual("LeftWrist", fn("Left Hand"))
        self.assertEqual("RightWrist", fn("Right Hand"))
        self.assertEqual("LeftThumbA", fn("Left Thumb1"))
        self.assertEqual("LeftThumbB", fn("Left Thumb2"))
        self.assertEqual("LeftThumbC", fn("Left Thumb3"))
        self.assertEqual("LeftThumbIn", fn("Left InThumb"))
        self.assertEqual("LeftIndexA", fn("Left Index1"))
        self.assertEqual("RightIndexB", fn("Right Index2"))
        self.assertEqual("RightIndexC", fn("Right Index3"))
        self.assertEqual("RightIndexIn", fn("Right InIndex"))
        self.assertEqual("LeftExtraFingerA", fn("Left Extra1"))
        self.assertEqual("LeftExtraFingerIn", fn("Left InExtra"))
        self.assertEqual("RightPinkyD", fn("Right Pinky D"))

    def test_get_fk_model_for_item_falls_back_to_get_model(self):
        class FakeCharacterWithModel(object):
            def __init__(self):
                self.calls = []

            def GetCtrlRigModel(self, node_id):
                self.calls.append(("GetCtrlRigModel", node_id))
                return None

            def GetModel(self, node_id):
                self.calls.append(("GetModel", node_id))
                return "skeleton_bone_for_" + str(node_id)

            def GetGoalModel(self, node_id):
                return None

        fake_char = FakeCharacterWithModel()
        fake_body_nodes = types.SimpleNamespace(
            kFBLeftThumbANodeId="node_LeftThumbA",
            kFBLeftFootNodeId="node_LeftFoot",
            kFBNeckNodeId="node_Neck",
        )
        namespace = {
            "FBBodyNodeId": fake_body_nodes,
            "get_current_control_set": lambda char: None,
            "get_control_set_fk_models": lambda cs: {},
            "expected_control_set_fk_names": lambda tt: [],
        }
        _load_functions(
            PICKER_PATH,
            (
                "hand_fk_body_node_id",
                "get_hand_fk_ctrl_rig_model",
                "toe_fk_body_node_id",
                "get_toe_fk_ctrl_rig_model",
                "neck_fk_body_node_id",
                "get_neck_fk_ctrl_rig_model",
                "get_fk_model_for_item",
            ),
            namespace,
        )

        # Finger FK fallback
        model_finger = namespace["get_fk_model_for_item"](
            fake_char, {"kind": "fk", "tooltip": "Left Thumb1"}
        )
        self.assertEqual("skeleton_bone_for_node_LeftThumbA", model_finger)

        # Toe FK fallback
        model_toe = namespace["get_fk_model_for_item"](
            fake_char, {"kind": "fk", "tooltip": "Left Toe"}
        )
        self.assertEqual("skeleton_bone_for_node_LeftFoot", model_toe)

    def test_get_model_for_item_fallback_for_toes_and_fingertips(self):
        class FakeCharacterRig(object):
            def __init__(self):
                pass

            def GetEffectorModel(self, *args):
                # No IK effectors on rig
                return None

            def GetIKEffectorModel(self, *args):
                return None

            def GetCtrlRigModel(self, node_id):
                return "ctrl_rig_model_" + str(node_id)

            def GetModel(self, node_id):
                return "bone_model_" + str(node_id)

            def GetGoalModel(self, node_id):
                return None

        fake_char = FakeCharacterRig()
        fake_body_nodes = types.SimpleNamespace(
            kFBLeftThumbCNodeId="LeftThumbC",
            kFBLeftFootNodeId="LeftFoot",
            kFBRightFootNodeId="RightFoot",
        )
        fake_effector_ids = types.SimpleNamespace(
            values={
                "kFBLeftFootEffectorId": 11,
                "kFBLeftFootIndexEffectorId": 33,
                "kFBLeftHandThumbEffectorId": 20,
            }
        )
        fake_effector_set_id = types.SimpleNamespace(FBEffectorSetDefault=0)
        namespace = {
            "FBBodyNodeId": fake_body_nodes,
            "FBEffectorId": fake_effector_ids,
            "FBEffectorSetID": fake_effector_set_id,
            "get_current_control_set": lambda char: None,
            "get_control_set_fk_models": lambda cs: {},
            "expected_control_set_fk_names": lambda tt: [],
        }
        _load_functions(
            PICKER_PATH,
            (
                "effector_id_from_int",
                "hand_fk_body_node_id",
                "get_hand_fk_ctrl_rig_model",
                "toe_fk_body_node_id",
                "get_toe_fk_ctrl_rig_model",
                "neck_fk_body_node_id",
                "get_neck_fk_ctrl_rig_model",
                "get_fk_model_for_item",
                "get_model_for_item",
            ),
            namespace,
        )

        # Fingertip item 20 with no IK effector falls back to fingertip control model
        model_fingertip = namespace["get_model_for_item"](
            fake_char, {"kind": "ik", "id": 20, "tooltip": "Left Thumb Fingertip"}
        )
        self.assertEqual("ctrl_rig_model_LeftThumbC", model_fingertip)

        # Toe tip item 33 with no IK effector falls back to toe model
        model_toetip = namespace["get_model_for_item"](
            fake_char, {"kind": "ik", "id": 33, "tooltip": "Left Toe Tip"}
        )
        self.assertEqual("ctrl_rig_model_LeftFoot", model_toetip)

        # Toe base item 11 with no IK effector falls back to toe model
        model_toebase = namespace["get_model_for_item"](
            fake_char, {"kind": "ik", "id": 11, "tooltip": "Left Toe Base"}
        )
        self.assertEqual("ctrl_rig_model_LeftFoot", model_toebase)

    def test_read_picker_data_toe_tip_effectors_and_base_position(self):
        namespace = {
            "os": os,
            "ET": __import__("xml.etree.ElementTree", fromlist=["ElementTree"]),
            "CONFIG_NAMES": ("CharacterControlsConfigFull.xml", "CharacterControlsConfig.xml"),
            "CHARACTER_CONTROLS_DIR": r"C:\Program Files\Autodesk\MotionBuilder 2026\bin\system\CharacterControls",
            "VIEW_RESOURCE": "FullBody",
            "FORCE_FULL_SIZE_EFFECTOR_IDS": (0, 9, 16, 17, 18, 19),
            "FK_ENDPOINT_INSET": 6.5,
        }
        _load_functions(
            PICKER_PATH,
            (
                "find_character_controls_config",
                "read_picker_data",
            ),
            namespace,
        )

        data = namespace["read_picker_data"]()
        items = data["items"]

        # Left Toe Tip exists at (190, 370)
        left_toe_tip = next(
            (it for it in items if it.get("kind") == "ik" and it.get("tooltip") == "Left Toe Tip"),
            None,
        )
        self.assertIsNotNone(left_toe_tip)
        self.assertEqual((190.0, 370.0), left_toe_tip["center"])
        self.assertTrue(left_toe_tip.get("small"))

        # Right Toe Tip exists at (62, 370)
        right_toe_tip = next(
            (it for it in items if it.get("kind") == "ik" and it.get("tooltip") == "Right Toe Tip"),
            None,
        )
        self.assertIsNotNone(right_toe_tip)
        self.assertEqual((62.0, 370.0), right_toe_tip["center"])
        self.assertTrue(right_toe_tip.get("small"))

        # Left Toe Base is small and positioned at (173, 367) (not overlapping Ankle at 161, 366)
        left_toe_base = next(
            (it for it in items if it.get("kind") == "ik" and it.get("tooltip") == "Left Toe Base"),
            None,
        )
        self.assertIsNotNone(left_toe_base)
        self.assertEqual((173.0, 367.0), left_toe_base["center"])
        self.assertTrue(left_toe_base.get("small"))

        # Right Toe Base is small and positioned at (77, 367) (not overlapping Ankle at 89, 366)
        right_toe_base = next(
            (it for it in items if it.get("kind") == "ik" and it.get("tooltip") == "Right Toe Base"),
            None,
        )
        self.assertIsNotNone(right_toe_base)
        self.assertEqual((77.0, 367.0), right_toe_base["center"])
        self.assertTrue(right_toe_base.get("small"))

    def test_toolbar_button_specs_places_walk_in_place_after_stance_pose(self):
        with open(PICKER_PATH, "r", encoding="utf-8-sig") as stream:
            tree = ast.parse(stream.read(), PICKER_PATH)
        toolbar_specs = None
        for node in tree.body:
            if isinstance(node, ast.Assign):
                for target in node.targets:
                    if isinstance(target, ast.Name) and target.id == "TOOLBAR_BUTTON_SPECS":
                        toolbar_specs = ast.literal_eval(node.value)
                        break
        self.assertIsNotNone(toolbar_specs)
        names = [entry[0] for entry in toolbar_specs]
        self.assertEqual("stance_pose", names[-2])
        self.assertEqual("walk_in_place", names[-1])
        self.assertTrue(
            os.path.isfile(
                os.path.join(SCRIPTS_ROOT, "custom", "icons", toolbar_specs[-1][1])
            )
        )

    def test_walk_in_place_toggle_losslessly_disables_and_restores_root_motion(self):
        class FakeTimeVal(object):
            def __init__(self, ticks):
                self._ticks = int(ticks)

            def Get(self):
                return self._ticks

        class FakeKey(object):
            def __init__(self, ticks, value, ld=1.25, rd=-0.75):
                self.Time = FakeTimeVal(ticks)
                self.Value = float(value)
                self.Interpolation = 2
                self.TangentMode = 3
                self.TangentClampMode = 1
                self.TangentConstantMode = 0
                self.LeftDerivative = float(ld)
                self.RightDerivative = float(rd)
                self.LeftBezierTangent = 0.3
                self.RightBezierTangent = 0.4
                self.LeftTangentWeight = 0.33
                self.RightTangentWeight = 0.66

        class FakeFCurve(object):
            def __init__(self, keys):
                self.Keys = list(keys)

            def EditBegin(self):
                pass

            def EditEnd(self):
                pass

            def EditClear(self):
                self.Keys = []

            def KeyAdd(self, time_obj, value):
                self.Keys.append(FakeKey(time_obj.Get(), value))

        class FakeSubNode(object):
            def __init__(self, fcurve):
                self.FCurve = fcurve

        class FakeAnimNode(object):
            def __init__(self, sub_nodes):
                self.Nodes = list(sub_nodes)

        class FakeProp(object):
            def __init__(self, anim_node):
                self._anim_node = anim_node
                self.Data = ""

            def GetAnimationNode(self):
                return self._anim_node

        class FakePropList(object):
            def __init__(self, mapping):
                self._mapping = dict(mapping)

            def Find(self, name):
                return self._mapping.get(name)

        class FakeModel(object):
            def __init__(self, name, x_keys, y_keys, z_keys):
                self.LongName = name
                self.Name = name
                self.Parent = None
                self.x_curve = FakeFCurve(x_keys)
                self.y_curve = FakeFCurve(y_keys)
                self.z_curve = FakeFCurve(z_keys)
                anim_node = FakeAnimNode([
                    FakeSubNode(self.x_curve),
                    FakeSubNode(self.y_curve),
                    FakeSubNode(self.z_curve),
                ])
                self.PropertyList = FakePropList({"Lcl Translation": FakeProp(anim_node)})

        class FakeSpan(object):
            def GetStart(self):
                return FakeTimeVal(0)

        class FakeTake(object):
            def __init__(self):
                self.LongName = "Take 001"
                self.Name = "Take 001"
                self.LocalTimeSpan = FakeSpan()
                self.PropertyList = FakePropList({})
                self._layer = 0

            def GetCurrentLayer(self):
                return self._layer

            def GetLayerCount(self):
                return 1

            def SetCurrentLayer(self, idx):
                self._layer = idx

            def PropertyCreate(self, name, *_args):
                prop = FakeProp(None)
                self.PropertyList._mapping[name] = prop
                return prop

        hips_eff = FakeModel(
            "Ctrl:HipsEffector",
            [FakeKey(0, 10.0, 2.5, 2.5), FakeKey(100, 60.0, 3.0, 3.0), FakeKey(200, 110.0, 1.5, 1.5)],
            [FakeKey(0, 90.0, 0.5, 0.5), FakeKey(100, 95.0, -0.5, -0.5), FakeKey(200, 90.0, 0.5, 0.5)],
            [FakeKey(0, -5.0, 1.0, 1.0), FakeKey(100, 15.0, 1.0, 1.0), FakeKey(200, 35.0, 1.0, 1.0)],
        )
        left_foot_eff = FakeModel(
            "Ctrl:LeftAnkleEffector",
            [FakeKey(0, 12.0, 1.0, 1.0), FakeKey(100, 72.0, 2.0, 2.0), FakeKey(200, 112.0, 1.0, 1.0)],
            [FakeKey(0, 0.0), FakeKey(100, 8.0), FakeKey(200, 0.0)],
            [FakeKey(0, -15.0), FakeKey(100, 5.0), FakeKey(200, 25.0)],
        )
        fake_take = FakeTake()

        class FakeChar(object):
            LongName = "Hero"
            Name = "Hero"

            def GetModel(self, _node_id):
                return None

            def GetCtrlRigModel(self, _node_id):
                return None

            def GetEffectorModel(self, eff_id):
                if eff_id == "hips_eff":
                    return hips_eff
                if eff_id == "left_ankle_eff":
                    return left_foot_eff
                return None

        fake_char = FakeChar()
        namespace = {
            "json": __import__("json"),
            "WALK_IN_PLACE_PROPERTY_NAME": "MTM Walk In Place State",
            "WALK_IN_PLACE_STATE_VERSION": 1,
            "_WALK_IN_PLACE_MEMORY_STATE": {},
            "FBTime": FakeTimeVal,
            "FBPropertyType": types.SimpleNamespace(kFBPT_charptr="charptr"),
            "FBBodyNodeId": types.SimpleNamespace(
                kFBReferenceNodeId="ref_node",
                kFBHipsTranslationNodeId="hips_tr_node",
                kFBHipsNodeId="hips_node",
            ),
            "FBEffectorId": types.SimpleNamespace(
                kFBHipsEffectorId="hips_eff",
                kFBReferenceEffectorId="ref_eff",
            ),
            "FBSystem": lambda: types.SimpleNamespace(
                CurrentTake=fake_take,
                Scene=types.SimpleNamespace(
                    TransactionBegin=lambda _name: None,
                    TransactionEnd=lambda: None,
                ),
            ),
            "get_current_character": lambda: fake_char,
            "get_current_control_set": lambda _char: None,
            "picker_effector_ids": lambda _char, _sel=False: ["hips_eff", "left_ankle_eff"],
            "all_auxiliary_models": lambda _char: [],
            "character_source_state": lambda _char: ("control_rig", object()),
            "evaluate_scene": lambda: None,
            "refresh_character_controls_walk_in_place_button": lambda *_a, **_kw: None,
            "find_property": lambda model, name: model.PropertyList.Find(name),
            "unique_models": lambda models: list(dict.fromkeys(models)),
        }
        _load_functions(
            PICKER_PATH,
            (
                "component_name",
                "same_component",
                "delete_all_fcurve_keys",
                "current_take_or_default",
                "walk_in_place_state_property",
                "read_walk_in_place_take_state",
                "write_walk_in_place_take_state",
                "is_walk_in_place_active",
                "translation_sub_nodes",
                "serialize_fcurve_keys",
                "apply_serialized_key_attributes",
                "restore_serialized_fcurve_keys",
                "fcurve_matches_wip_snapshot",
                "evaluate_fcurve_at_ticks",
                "parent_world_rotation_matrix",
                "rotate_vector_by_matrix",
                "rotate_vector_by_transpose",
                "walk_in_place_character_models",
                "model_has_translation_keys",
                "sub_node_fcurve_if_keyed",
                "_read_translation_prop_vector",
                "is_override_animation_layer",
                "_override_probe_sample_ticks",
                "_evaluate_player_at_ticks",
                "probe_override_layer_keyed_axes",
                "model_horizontal_span",
                "choose_driver_model",
                "evaluate_driver_world_xz_delta",
                "interpolate_trajectory_xz",
                "enable_walk_in_place",
                "disable_walk_in_place",
                "toggle_walk_in_place",
            ),
            namespace,
        )

        self.assertFalse(namespace["is_walk_in_place_active"](fake_char, fake_take))

        # Toggle ON -> Walk-In-Place
        active = namespace["toggle_walk_in_place"](fake_char, fake_take)
        self.assertTrue(active)
        self.assertTrue(namespace["is_walk_in_place_active"](fake_char, fake_take))

        # Hips X and Z are locked at frame-0 anchor (10.0, -5.0), while Y bounce (90, 95, 90) is untouched
        self.assertEqual([10.0, 10.0, 10.0], [k.Value for k in hips_eff.x_curve.Keys])
        self.assertEqual([90.0, 95.0, 90.0], [k.Value for k in hips_eff.y_curve.Keys])
        self.assertEqual([-5.0, -5.0, -5.0], [k.Value for k in hips_eff.z_curve.Keys])

        # Foot IK effector preserves its relative horizontal offset to Hips at every keyframe:
        # Frame 0: 12 - 0 = 12, Frame 100: 72 - 50 = 22, Frame 200: 112 - 100 = 12
        self.assertEqual([12.0, 22.0, 12.0], [k.Value for k in left_foot_eff.x_curve.Keys])
        self.assertEqual([0.0, 8.0, 0.0], [k.Value for k in left_foot_eff.y_curve.Keys])
        self.assertEqual([-15.0, -15.0, -15.0], [k.Value for k in left_foot_eff.z_curve.Keys])

        # Toggle OFF -> Losslessly restores original Root Motion values and tangents
        active_after = namespace["toggle_walk_in_place"](fake_char, fake_take)
        self.assertFalse(active_after)
        self.assertFalse(namespace["is_walk_in_place_active"](fake_char, fake_take))
        self.assertEqual([10.0, 60.0, 110.0], [k.Value for k in hips_eff.x_curve.Keys])
        self.assertEqual([2.5, 3.0, 1.5], [k.LeftDerivative for k in hips_eff.x_curve.Keys])
        self.assertEqual([90.0, 95.0, 90.0], [k.Value for k in hips_eff.y_curve.Keys])
        self.assertEqual([-5.0, 15.0, 35.0], [k.Value for k in hips_eff.z_curve.Keys])
        self.assertEqual([12.0, 72.0, 112.0], [k.Value for k in left_foot_eff.x_curve.Keys])
        self.assertEqual([-15.0, 5.0, 25.0], [k.Value for k in left_foot_eff.z_curve.Keys])

        # Simulate an active Override layer (layer 1) where Hips has 0 keys (KeyCount == 0):
        # Accessing .FCurve on an unkeyed Override-Passthrough sub-node must NOT occur or corrupt Hips height!
        class GuardedZeroKeySubNode(object):
            def __init__(self):
                self.KeyCount = 0

            @property
            def FCurve(self):
                raise AssertionError("FCurve must not be accessed when KeyCount == 0 on an Override layer")

        override_anim_node = FakeAnimNode([
            GuardedZeroKeySubNode(),
            GuardedZeroKeySubNode(),
            GuardedZeroKeySubNode(),
        ])
        base_hips_prop = hips_eff.PropertyList.Find("Lcl Translation")
        base_foot_prop = left_foot_eff.PropertyList.Find("Lcl Translation")

        class LayerAwareProp(object):
            def __init__(self, take_ref, base_prop, override_node):
                self._take = take_ref
                self._base_prop = base_prop
                self._override_node = override_node

            def IsAnimated(self):
                return True

            def GetAnimationNode(self):
                return self._base_prop.GetAnimationNode() if self._take.GetCurrentLayer() == 0 else self._override_node

        hips_eff.PropertyList._mapping["Lcl Translation"] = LayerAwareProp(fake_take, base_hips_prop, override_anim_node)
        left_foot_eff.PropertyList._mapping["Lcl Translation"] = LayerAwareProp(fake_take, base_foot_prop, override_anim_node)
        fake_take.GetLayerCount = lambda: 2
        fake_take.SetCurrentLayer(1)

        self.assertTrue(namespace["toggle_walk_in_place"](fake_char, fake_take))
        self.assertEqual(1, fake_take.GetCurrentLayer())
        self.assertEqual([90.0, 95.0, 90.0], [k.Value for k in hips_eff.y_curve.Keys])
        self.assertFalse(namespace["toggle_walk_in_place"](fake_char, fake_take))
        self.assertEqual([10.0, 60.0, 110.0], [k.Value for k in hips_eff.x_curve.Keys])
        self.assertEqual([90.0, 95.0, 90.0], [k.Value for k in hips_eff.y_curve.Keys])

    def test_character_controls_walk_in_place_controller_attaches_and_recovers_from_native_rebuilds(self):
        import builtins

        class FakeSignal(object):
            def __init__(self):
                self._callbacks = []

            def connect(self, callback):
                self._callbacks.append(callback)

            def emit(self, *args):
                for callback in list(self._callbacks):
                    callback(*args)

        class FakeRect(object):
            def __init__(self, x, y, width, height):
                self._x = x
                self._y = y
                self._width = width
                self._height = height

            def x(self):
                return self._x

            def y(self):
                return self._y

            def width(self):
                return self._width

            def height(self):
                return self._height

            def right(self):
                return self._x + self._width - 1

        class FakeQObject(object):
            def __init__(self, parent=None):
                self._parent = parent

            def eventFilter(self, watched, event):
                del watched, event
                return False

        class FakeTimer(FakeQObject):
            def __init__(self, parent=None):
                super().__init__(parent)
                self.single_shot = False
                self.active = False
                self.interval = 0
                self.timeout = FakeSignal()

            def setSingleShot(self, value):
                self.single_shot = bool(value)

            def start(self, interval=0):
                self.interval = int(interval)
                self.active = True

            def stop(self):
                self.active = False

            def isActive(self):
                return self.active

            @staticmethod
            def singleShot(_ms, callback):
                callback()

        class FakeWidget(FakeQObject):
            def __init__(self, parent=None, object_name="", window_title="", accessible="", x=0, y=0, width=300, height=24):
                super().__init__(parent)
                self._parent = None
                self._children = []
                self._object_name = object_name
                self._window_title = window_title
                self._accessible = accessible
                self._text = ""
                self._tool_tip = ""
                self._style_sheet = ""
                self._x = x
                self._y = y
                self._width = width
                self._height = height
                self._visible = True
                self._enabled = True
                self._signals_blocked = False
                self.deleted = False
                self.raised = False
                if parent is not None:
                    self.setParent(parent)

            def _check_alive(self):
                if self.deleted:
                    raise RuntimeError("Internal C++ object already deleted")

            def setParent(self, parent):
                self._check_alive()
                if self._parent is not None and self in self._parent._children:
                    self._parent._children.remove(self)
                self._parent = parent
                if parent is not None:
                    parent._children.append(self)

            def parentWidget(self):
                self._check_alive()
                return self._parent

            def children(self):
                self._check_alive()
                return list(self._children)

            def findChildren(self, widget_type):
                self._check_alive()
                found = []
                for child in list(self._children):
                    if isinstance(child, widget_type):
                        found.append(child)
                    if not getattr(child, "deleted", False):
                        found.extend(child.findChildren(widget_type))
                return found

            def objectName(self):
                self._check_alive()
                return self._object_name

            def setObjectName(self, value):
                self._check_alive()
                self._object_name = str(value)

            def windowTitle(self):
                self._check_alive()
                return self._window_title

            def setWindowTitle(self, value):
                self._check_alive()
                self._window_title = str(value)

            def accessibleName(self):
                self._check_alive()
                return self._accessible

            def setAccessibleName(self, value):
                self._check_alive()
                self._accessible = str(value)

            def text(self):
                self._check_alive()
                return self._text

            def toolTip(self):
                self._check_alive()
                return self._tool_tip

            def setToolTip(self, value):
                self._check_alive()
                self._tool_tip = str(value)

            def styleSheet(self):
                self._check_alive()
                return self._style_sheet

            def setStyleSheet(self, value):
                self._check_alive()
                self._style_sheet = str(value)

            def isVisible(self):
                self._check_alive()
                return self._visible

            def show(self):
                self._check_alive()
                self._visible = True

            def hide(self):
                self._check_alive()
                self._visible = False

            def deleteLater(self):
                self.deleted = True
                if self._parent is not None and self in self._parent._children:
                    self._parent._children.remove(self)
                self._parent = None

            def geometry(self):
                self._check_alive()
                return FakeRect(self._x, self._y, self._width, self._height)

            def width(self):
                self._check_alive()
                return self._width

            def height(self):
                self._check_alive()
                return self._height

            def x(self):
                self._check_alive()
                return self._x

            def y(self):
                self._check_alive()
                return self._y

            def setFixedSize(self, width, height):
                self._check_alive()
                self._width = int(width)
                self._height = int(height)

            def move(self, x, y):
                self._check_alive()
                self._x = int(x)
                self._y = int(y)

            def raise_(self):
                self._check_alive()
                self.raised = True

            def setEnabled(self, value):
                self._check_alive()
                self._enabled = bool(value)

            def isEnabled(self):
                self._check_alive()
                return self._enabled

            def blockSignals(self, value):
                self._check_alive()
                self._signals_blocked = bool(value)

        class FakeTabBar(FakeWidget):
            def __init__(self, parent, tabs, x=0, y=0, width=300, height=23):
                super().__init__(parent=parent, x=x, y=y, width=width, height=height)
                self._tabs = list(tabs)

            def count(self):
                self._check_alive()
                return len(self._tabs)

            def tabText(self, index):
                self._check_alive()
                return self._tabs[index][0]

            def tabRect(self, index):
                self._check_alive()
                _label, rx, rw = self._tabs[index]
                return FakeRect(rx, 0, rw, self._height)

        class FakeTabWidget(FakeWidget):
            """Simulates KtCharacterTab (QTabWidget) which also exposes count() and tabText()."""

            def __init__(self, parent, tabs, x=0, y=118, width=300, height=400):
                super().__init__(parent=parent, accessible="QtTabRegion", x=x, y=y, width=width, height=height)
                self._tabs = list(tabs)
                self._tab_bar = None

            def count(self):
                self._check_alive()
                return len(self._tabs)

            def tabText(self, index):
                self._check_alive()
                return self._tabs[index][0]

            def tabBar(self):
                self._check_alive()
                return self._tab_bar

        class FakeToolButton(FakeWidget):
            def __init__(self, parent=None):
                super().__init__(parent=parent)
                self.clicked = FakeSignal()
                self.checkable = False
                self.checked = False
                self.auto_raise = True
                self.focus_policy = None
                self.icon = None
                self.icon_size = None

            def setCheckable(self, value):
                self.checkable = bool(value)

            def isCheckable(self):
                return self.checkable

            def setChecked(self, value):
                self.checked = bool(value)

            def isChecked(self):
                return self.checked

            def setAutoRaise(self, value):
                self.auto_raise = bool(value)

            def setFocusPolicy(self, policy):
                self.focus_policy = policy

            def setIcon(self, icon):
                self.icon = icon

            def setIconSize(self, size):
                self.icon_size = size

        class FakeHBoxLayout(object):
            def __init__(self, parent=None):
                self.parent = parent
                self.items = []

            def setContentsMargins(self, *_args):
                pass

            def setSpacing(self, _spacing):
                pass

            def addWidget(self, widget):
                self.items.append(widget)

        class FakeApp(object):
            def __init__(self):
                self.top_levels = []

            def topLevelWidgets(self):
                return list(self.top_levels)

        class FakeUIContext(object):
            def __init__(self, app):
                self.app = app
                self.observers = []

            def add_event_observer(self, callback):
                if callback not in self.observers:
                    self.observers.append(callback)

            def remove_event_observer(self, callback):
                if callback in self.observers:
                    self.observers.remove(callback)

        fake_app = FakeApp()
        ui_context = FakeUIContext(fake_app)
        state = {"char": object(), "active": False, "native_refreshed": 0}

        class FakeNativePickerWidget(FakeWidget):
            def refresh_bake_ui(self, *_a):
                state["native_refreshed"] += 1

            def refresh_toolbar_ui(self, *_a):
                state["native_refreshed"] += 1

            def refresh_slider_ui(self):
                state["native_refreshed"] += 1

            def update(self):
                state["native_refreshed"] += 1

        fake_native_picker = FakeNativePickerWidget()

        def fake_toggle(character=None, take=None):
            del character, take
            state["active"] = not state["active"]
            return state["active"]

        fake_qt_core = types.SimpleNamespace(
            QObject=FakeQObject,
            QTimer=FakeTimer,
            QSize=lambda w, h: (w, h),
            QEvent=types.SimpleNamespace(
                Show=1,
                ShowToParent=2,
                Resize=3,
                LayoutRequest=4,
                ChildAdded=5,
                ChildRemoved=6,
                WindowActivate=7,
                FocusIn=8,
                Hide=9,
                MouseButtonRelease=10,
            ),
            Qt=types.SimpleNamespace(NoFocus="NoFocus"),
        )
        fake_qt_widgets = types.SimpleNamespace(
            QWidget=FakeWidget,
            QToolButton=FakeToolButton,
            QHBoxLayout=FakeHBoxLayout,
            QApplication=types.SimpleNamespace(instance=lambda: fake_app),
        )

        namespace = {
            "builtins": builtins,
            "os": os,
            "traceback": __import__("traceback"),
            "QtCore": fake_qt_core,
            "QtWidgets": fake_qt_widgets,
            "isValid": lambda obj: obj is not None and not getattr(obj, "deleted", False),
            "TOOL_NAME": "Custom Full Body Bone Picker",
            "DOCK_OBJECT_NAME": "CustomFullBodyBonePickerDock",
            "CHARACTER_CONTROLS_WIP_CONTAINER_NAME": "mobu_tools_manager_character_controls_wip_container",
            "CHARACTER_CONTROLS_WIP_BUTTON_NAME": "mobu_tools_manager_character_controls_walk_in_place",
            "CHARACTER_CONTROLS_WIP_BUTTON_SIZE": 22,
            "CHARACTER_CONTROLS_WIP_BUTTON_GAP": 6,
            "CHARACTER_CONTROLS_WIP_RIGHT_MARGIN": 4,
            "CHARACTER_CONTROLS_WIP_RETRY_MS": 500,
            "CHARACTER_CONTROLS_WIP_MAX_RETRIES": 10,
            "CHARACTER_CONTROLS_WIP_BUILTIN_ATTR": "_mtm_character_controls_wip_controller",
            "TOOLBAR_BUTTON_STYLE": "QToolButton { background: #333333; }",
            "_PICKER_DATA": None,
            "_NATIVE_WIDGET": fake_native_picker,
            "_CHARACTER_CONTROLS_WIP_CONTROLLER": None,
            "_TOOL": object(),
            "_UNSET": object(),
            "toolbar_icon_for_filename": lambda _res, name: "icon:" + name,
            "get_current_character": lambda: state["char"],
            "is_walk_in_place_active": lambda _c=None, _t=None: state["active"],
            "toggle_walk_in_place": fake_toggle,
            "FBMessageBox": lambda *_a: None,
            "FBDestroyToolByName": lambda *_a: None,
        }
        _load_defs(
            PICKER_PATH,
            (
                "_valid_qt_widget",
                "_visible_qt_widget",
                "_qt_event_value",
                "_normalized_widget_label",
                "_widget_label_candidates",
                "_is_native_character_controls_widget",
                "_tabbar_definition_controls_right",
                "_children_definition_controls_right",
                "_default_ui_context",
                "CharacterControlsWalkInPlaceController",
                "start_character_controls_walk_in_place_controller",
                "stop_character_controls_walk_in_place_controller",
                "refresh_character_controls_walk_in_place_button",
                "destroy_existing_picker",
            ),
            namespace,
        )

        # 1. Start before native Character Controls exists -> schedules bounded retry
        controller = namespace["start_character_controls_walk_in_place_controller"](ui_context=ui_context)
        self.assertIsNone(controller.container)
        self.assertTrue(controller.retry_timer.isActive())
        self.assertEqual(1, len(ui_context.observers))

        # 2. Custom Full Body Bone Picker window with similar tabs must be ignored
        custom_picker_top = FakeWidget(window_title="Custom Full Body Bone Picker", object_name="CustomFullBodyBonePickerDock")
        custom_picker_host = FakeWidget(parent=custom_picker_top, width=300, height=200)
        FakeTabBar(custom_picker_host, [("Definition", 0, 75), ("Controls", 75, 75)], width=300, height=23)
        fake_app.top_levels.append(custom_picker_top)
        controller._on_retry_timeout()
        self.assertIsNone(controller.container)

        # 3. Native Character Controls appears -> attaches container to stable host pane on right side of row
        # KtCharacterTab is a QTabWidget (height=400, y=118) that also has count() and tabText().
        # The controller must match its child QTabBar (height=23, y=0), NOT the 400px QTabWidget!
        cc_top = FakeWidget(window_title="Character Controls", object_name="ToolWindow_2", width=300, height=500)
        cc_content = FakeWidget(parent=cc_top, object_name="Character Controls", width=300, height=500)
        kt_tab_host = FakeTabWidget(
            cc_content,
            [("Definition", 0, 76), ("Controls", 76, 76)],
            x=0,
            y=118,
            width=300,
            height=400,
        )
        native_tab_bar = FakeTabBar(
            kt_tab_host,
            [("Definition", 0, 76), ("Controls", 76, 76)],
            x=0,
            y=0,
            width=300,
            height=23,
        )
        kt_tab_host._tab_bar = native_tab_bar
        fake_app.top_levels.append(cc_top)

        controller._on_retry_timeout()
        self.assertFalse(controller.retry_timer.isActive())
        self.assertIsNotNone(controller.container)
        self.assertIs(controller.container.parentWidget(), kt_tab_host)
        self.assertEqual("mobu_tools_manager_character_controls_wip_container", controller.container.objectName())
        self.assertEqual("mobu_tools_manager_character_controls_walk_in_place", controller.button.objectName())
        self.assertEqual("NoFocus", controller.button.focus_policy)
        self.assertTrue(controller.button.isCheckable())
        self.assertFalse(controller.button.isChecked())
        # Right side of 300px host: 300 - 22 - 4 = 274
        self.assertEqual(274, controller.container.x())
        self.assertEqual(0, controller.container.y())
        self.assertTrue(controller.container.raised)

        # 4. Narrow host clamps button inside host right edge
        kt_tab_host._width = 160
        controller.ensure_button()
        self.assertEqual(134, controller.container.x())
        kt_tab_host._width = 300

        # 5. Native QTabBar is destroyed and rebuilt by MotionBuilder on the same stable host pane
        first_container = controller.container
        native_tab_bar.deleteLater()
        rebuilt_tab_bar = FakeTabBar(
            kt_tab_host,
            [("Definition", 0, 76), ("Controls", 76, 76)],
            x=0,
            y=2,
            width=300,
            height=23,
        )
        self.assertTrue(controller.ensure_button())
        self.assertIs(controller.container, first_container)
        self.assertEqual(274, controller.container.x())

        # 6. Clicking native Character Controls button toggles Walk-In-Place and refreshes picker UI
        controller.button.clicked.emit(True)
        self.assertTrue(state["active"])
        self.assertTrue(controller.button.isChecked())
        self.assertGreater(state["native_refreshed"], 0)

        # 7. Replacing the stable host pane reattaches a new container cleanly
        rebuilt_tab_bar.deleteLater()
        kt_tab_host.deleteLater()
        new_kt_tab_host = FakeTabWidget(
            cc_content,
            [("Definition", 0, 76), ("Controls", 76, 76)],
            x=0,
            y=118,
            width=320,
            height=400,
        )
        new_tab_bar = FakeTabBar(
            new_kt_tab_host,
            [("Definition", 0, 76), ("Controls", 76, 76)],
            x=0,
            y=0,
            width=320,
            height=23,
        )
        new_kt_tab_host._tab_bar = new_tab_bar
        self.assertTrue(controller.ensure_button())
        self.assertIsNot(controller.container, first_container)
        self.assertIs(controller.container.parentWidget(), new_kt_tab_host)
        self.assertEqual(294, controller.container.x())
        self.assertTrue(controller.button.isChecked())

        # 8. destroy_existing_picker stops controller, removes observer, and deletes owned container
        replacement_container = controller.container
        namespace["destroy_existing_picker"]()
        self.assertTrue(replacement_container.deleted)
        self.assertEqual(0, len(ui_context.observers))
        self.assertIsNone(getattr(builtins, "_mtm_character_controls_wip_controller", None))

    def test_override_layer_key_detection_avoids_subnode_keycount_and_uses_safe_probe(self):
        class _FakeLayerMode(object):
            kFBLayerModeAdditive = 0
            kFBLayerModeOverride = 1
            kFBLayerModeOverridePassthrough = 2

        class _FakeKey(object):
            def __init__(self, ticks, value):
                self._time = _FakeTime(ticks)
                self.Value = float(value)

            @property
            def Time(self):
                return self._time

        class _FakeFCurve(object):
            def __init__(self, points):
                self.Keys = [_FakeKey(t, v) for t, v in points]

            def EditBegin(self):
                pass

            def EditEnd(self):
                pass

            def Evaluate(self, t_obj):
                target = int(t_obj.Get())
                if not self.Keys:
                    return 0.0
                if target <= int(self.Keys[0].Time.Get()):
                    return float(self.Keys[0].Value)
                if target >= int(self.Keys[-1].Time.Get()):
                    return float(self.Keys[-1].Value)
                for i in range(len(self.Keys) - 1):
                    t0, v0 = int(self.Keys[i].Time.Get()), float(self.Keys[i].Value)
                    t1, v1 = int(self.Keys[i + 1].Time.Get()), float(self.Keys[i + 1].Value)
                    if t0 <= target <= t1:
                        if t1 == t0:
                            return v0
                        return v0 + (v1 - v0) * float(target - t0) / float(t1 - t0)
                return 0.0

        class _FakeTime(object):
            def __init__(self, ticks=0, *_rest):
                self._ticks = int(ticks)
                if _rest and len(_rest) >= 3:
                    # Handle FBTime(0, 0, 0, frame)
                    self._ticks = int(_rest[-1]) * 1000

            def Get(self):
                return self._ticks

            def Set(self, ticks):
                self._ticks = int(ticks)

        class _FakeAnimLayer(object):
            def __init__(self, mode):
                self.LayerMode = mode
                self.Mute = False
                self.Weight = 100.0

        class _GuardedOverrideSubNode(object):
            def __init__(self, layer_curves, take_ref, allow_override_access=False):
                self._layer_curves = layer_curves
                self._take = take_ref
                self._allow_override_access = allow_override_access

            @property
            def KeyCount(self):
                if self._take.GetCurrentLayer() > 0 and not self._allow_override_access:
                    raise AssertionError("Must not touch KeyCount on unkeyed Override layer")
                fc = self._layer_curves.get(self._take.GetCurrentLayer())
                return len(fc.Keys) if fc is not None else 0

            @property
            def FCurve(self):
                if self._take.GetCurrentLayer() > 0 and not self._allow_override_access:
                    raise AssertionError("Must not touch FCurve on unkeyed Override layer")
                return self._layer_curves.get(self._take.GetCurrentLayer())

        class _FakeAnimNode(object):
            def __init__(self, nodes):
                self.Nodes = nodes

        class _EvaluatedTransProp(object):
            def __init__(self, axis_layer_curves, take_ref, system_ref, allow_override_access=False):
                self._axis_layer_curves = axis_layer_curves
                self._take = take_ref
                self._system = system_ref
                self._allow_override_access = allow_override_access

            def IsAnimated(self):
                return True

            def GetAnimationNode(self):
                return _FakeAnimNode(
                    [
                        _GuardedOverrideSubNode(curves, self._take, self._allow_override_access)
                        for curves in self._axis_layer_curves
                    ]
                )

            @property
            def Data(self):
                t = _FakeTime(self._system.LocalTime.Get())
                vals = []
                l1 = self._take.GetLayer(1)
                use_l1 = (
                    l1.LayerMode in (
                        _FakeLayerMode.kFBLayerModeOverride,
                        _FakeLayerMode.kFBLayerModeOverridePassthrough,
                    )
                    and not l1.Mute
                    and l1.Weight > 0.0
                )
                for axis_curves in self._axis_layer_curves:
                    fc = axis_curves.get(1) if use_l1 else None
                    if fc is None:
                        fc = axis_curves.get(0)
                    vals.append(fc.Evaluate(t) if fc is not None else 0.0)
                return tuple(vals)

        class _FakeLayerTake(object):
            def __init__(self, span_start=0, span_stop=30000):
                self._layer = 0
                self._layers = [
                    _FakeAnimLayer(_FakeLayerMode.kFBLayerModeOverride),
                    _FakeAnimLayer(_FakeLayerMode.kFBLayerModeOverride),
                ]
                self.PropertyList = []
                self.Name = "Take 001"
                self.LocalTimeSpan = types.SimpleNamespace(
                    GetStart=lambda: _FakeTime(span_start),
                    GetStop=lambda: _FakeTime(span_stop),
                )

            def GetCurrentLayer(self):
                return self._layer

            def SetCurrentLayer(self, idx):
                self._layer = int(idx)

            def GetLayerCount(self):
                return len(self._layers)

            def GetLayer(self, idx):
                return self._layers[int(idx)]

        fake_system = types.SimpleNamespace(
            LocalTime=_FakeTime(0),
            Scene=types.SimpleNamespace(Evaluate=lambda: None, TransactionBegin=lambda _n: None, TransactionEnd=lambda: None),
        )

        class _FakePlayer(object):
            def Goto(self, t_obj):
                fake_system.LocalTime = _FakeTime(t_obj.Get())

        fake_take = _FakeLayerTake()
        # HipsEffector: animated on Layer 0 (0 -> 100 in Z, 94 in Y), UNKEYED on Layer 1 Override
        hips_prop = _EvaluatedTransProp(
            [
                {0: _FakeFCurve([(0, 0.0), (30000, 0.0)])},
                {0: _FakeFCurve([(0, 94.0), (30000, 94.0)])},
                {0: _FakeFCurve([(0, 0.0), (30000, 100.0)])},
            ],
            fake_take,
            fake_system,
            allow_override_access=False,
        )
        hips_model = types.SimpleNamespace(
            Name="HipsEffector",
            Parent=None,
            PropertyList=[types.SimpleNamespace(Name="Lcl Translation", **{})],
        )
        hips_model.PropertyList = [
            types.SimpleNamespace(
                Name="Lcl Translation",
                Data=None,
                IsAnimated=hips_prop.IsAnimated,
                GetAnimationNode=hips_prop.GetAnimationNode,
            )
        ]
        # Delegate property Data lookup cleanly via wrapper
        class _PropProxy(object):
            def __init__(self, name, impl):
                self.Name = name
                self._impl = impl
            def GetName(self):
                return self.Name
            def IsAnimated(self):
                return self._impl.IsAnimated()
            def GetAnimationNode(self):
                return self._impl.GetAnimationNode()
            @property
            def Data(self):
                return self._impl.Data

        hips_model.PropertyList = [_PropProxy("Lcl Translation", hips_prop)]

        # LeftAnkleEffector: animated identically on Layer 0 and Layer 1 Override (caught via L0 key nudge!)
        lfoot_prop = _EvaluatedTransProp(
            [
                {0: _FakeFCurve([(0, 10.0), (30000, 10.0)]), 1: _FakeFCurve([(0, 10.0), (30000, 10.0)])},
                {0: _FakeFCurve([(0, 0.0), (30000, 0.0)]), 1: _FakeFCurve([(0, 0.0), (30000, 0.0)])},
                {0: _FakeFCurve([(0, 0.0), (30000, 100.0)]), 1: _FakeFCurve([(0, 0.0), (30000, 100.0)])},
            ],
            fake_take,
            fake_system,
            allow_override_access=True,
        )
        lfoot_model = types.SimpleNamespace(
            Name="LeftAnkleEffector",
            Parent=None,
            PropertyList=[_PropProxy("Lcl Translation", lfoot_prop)],
        )

        # LeftWristEffector: unkeyed on L0, animated on L1 Override (caught via Mute diff!)
        lhand_prop = _EvaluatedTransProp(
            [
                {1: _FakeFCurve([(0, 65.0), (30000, 65.0)])},
                {1: _FakeFCurve([(0, 130.0), (30000, 140.0)])},
                {1: _FakeFCurve([(0, 0.0), (30000, 50.0)])},
            ],
            fake_take,
            fake_system,
            allow_override_access=True,
        )
        lhand_model = types.SimpleNamespace(
            Name="LeftWristEffector",
            Parent=None,
            PropertyList=[_PropProxy("Lcl Translation", lhand_prop)],
        )

        fake_char = types.SimpleNamespace(
            Name="Hero",
            ActiveInput=True,
            GetModel=lambda _id: None,
            GetEffectorModel=lambda eid: {1: hips_model, 2: lfoot_model, 3: lhand_model}.get(eid),
            GetCtrlRigModel=lambda _id: None,
        )
        namespace = {
            "_WALK_IN_PLACE_MEMORY_STATE": {},
            "WALK_IN_PLACE_PROPERTY_NAME": "MTM Walk In Place State",
            "WALK_IN_PLACE_STATE_VERSION": 1,
            "FBSystem": lambda: fake_system,
            "FBPlayerControl": lambda: _FakePlayer(),
            "FBTime": _FakeTime,
            "FBLayerMode": _FakeLayerMode,
            "FBPropertyType": types.SimpleNamespace(kFBPT_charptr="charptr"),
            "FBBodyNodeId": types.SimpleNamespace(kFBReferenceNodeId=0, kFBHipsTranslationNodeId=1, kFBHipsNodeId=2),
            "FBEffectorId": types.SimpleNamespace(kFBHipsEffectorId=1, kFBReferenceEffectorId=99),
            "get_current_character": lambda: fake_char,
            "get_current_control_set": lambda _c: None,
            "picker_effector_ids": lambda _c, _aux=False: (1, 2, 3),
            "all_auxiliary_models": lambda _c: (),
            "character_source_state": lambda _c: ("control_rig", None),
            "evaluate_scene": lambda: None,
            "refresh_character_controls_walk_in_place_button": lambda _c=None: None,
        }
        _load_functions(
            PICKER_PATH,
            (
                "component_name",
                "same_component",
                "model_identity",
                "unique_models",
                "delete_all_fcurve_keys",
                "find_property",
                "current_take_or_default",
                "walk_in_place_state_property",
                "read_walk_in_place_take_state",
                "write_walk_in_place_take_state",
                "is_walk_in_place_active",
                "translation_sub_nodes",
                "serialize_fcurve_keys",
                "apply_serialized_key_attributes",
                "evaluate_fcurve_at_ticks",
                "fcurve_matches_wip_snapshot",
                "restore_serialized_fcurve_keys",
                "parent_world_rotation_matrix",
                "rotate_vector_by_matrix",
                "rotate_vector_by_transpose",
                "walk_in_place_character_models",
                "model_has_translation_keys",
                "sub_node_fcurve_if_keyed",
                "_read_translation_prop_vector",
                "is_override_animation_layer",
                "_override_probe_sample_ticks",
                "_evaluate_player_at_ticks",
                "probe_override_layer_keyed_axes",
                "model_horizontal_span",
                "choose_driver_model",
                "evaluate_driver_world_xz_delta",
                "interpolate_trajectory_xz",
                "enable_walk_in_place",
                "disable_walk_in_place",
                "toggle_walk_in_place",
            ),
            namespace,
        )

        # Must not raise AssertionError from _GuardedOverrideSubNode on HipsEffector (unkeyed on L1)
        self.assertTrue(namespace["enable_walk_in_place"](fake_char, fake_take))
        self.assertTrue(namespace["is_walk_in_place_active"](fake_char, fake_take))
        # Layer 0 HipsEffector Z locked to 0 while Y height (94.0) preserved
        fake_system.LocalTime = _FakeTime(30000)
        fake_take.SetCurrentLayer(0)
        self.assertEqual(94.0, hips_prop._axis_layer_curves[1][0].Keys[0].Value)
        self.assertEqual(0.0, hips_prop._axis_layer_curves[2][0].Keys[1].Value)
        # Toggle off cleanly restores Layer 0 without touching unkeyed Override nodes
        self.assertFalse(namespace["toggle_walk_in_place"](fake_char, fake_take))
        self.assertEqual(100.0, hips_prop._axis_layer_curves[2][0].Keys[1].Value)
        self.assertEqual(94.0, hips_prop._axis_layer_curves[1][0].Keys[0].Value)

    def test_standalone_character_controls_walk_in_place_script_is_self_contained(self):
        standalone_path = os.path.join(SCRIPTS_ROOT, "CharacterControlsWalkInPlaceStandalone.py")
        self.assertTrue(os.path.isfile(standalone_path))
        with open(standalone_path, "r", encoding="utf-8") as stream:
            source = stream.read()
        tree = ast.parse(source, standalone_path)
        imported_modules = set()
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    imported_modules.add(alias.name.split(".")[0])
            elif isinstance(node, ast.ImportFrom) and node.module:
                imported_modules.add(node.module.split(".")[0])
        self.assertNotIn("mobu_tools_manager", imported_modules)
        self.assertNotIn("CustomFullBodyBonePicker", imported_modules)
        self.assertIn("<svg", source)
        self.assertIn("def probe_override_layer_keyed_axes", source)

    def test_walk_in_place_performance_fast_paths_avoid_full_scans_and_json_reparsing(self):
        import json as _real_json

        # Verify cached active-state checks avoid repeated json.loads on unchanged prop.Data
        class _CountingJson(object):
            def __init__(self):
                self.loads_calls = 0

            def loads(self, text):
                self.loads_calls += 1
                return _real_json.loads(text)

            def dumps(self, obj, **kwargs):
                return _real_json.dumps(obj, **kwargs)

        class _SimpleProp(object):
            def __init__(self, data):
                self.Data = data

        class _SimpleTake(object):
            LongName = "Take 001"

        class _SimpleChar(object):
            LongName = "Hero"

        counting_json = _CountingJson()
        prop = _SimpleProp('{"characters":{"Hero":{"active":true}},"version":1}')
        take = _SimpleTake()
        char = _SimpleChar()
        cache = {}
        ns = {
            "json": counting_json,
            "_UNSET": object(),
            "_WALK_IN_PLACE_MEMORY_STATE": {},
            "_WALK_IN_PLACE_ACTIVE_CACHE": cache,
            "component_name": lambda obj: getattr(obj, "LongName", ""),
            "get_current_character": lambda: char,
            "current_take_or_default": lambda t=None: take if t is None else t,
            "walk_in_place_state_property": lambda _t, create=False: prop,
        }
        _load_functions(
            PICKER_PATH,
            ("read_walk_in_place_take_state", "write_walk_in_place_take_state", "is_walk_in_place_active"),
            ns,
        )

        self.assertTrue(ns["is_walk_in_place_active"](char, take))
        self.assertEqual(1, counting_json.loads_calls)
        for _ in range(10):
            self.assertTrue(ns["is_walk_in_place_active"](char, take))
        self.assertEqual(1, counting_json.loads_calls)

        # Updating prop.Data invalidates automatically
        prop.Data = '{"characters":{"Hero":{"active":false}},"version":1}'
        self.assertFalse(ns["is_walk_in_place_active"](char, take))
        self.assertEqual(2, counting_json.loads_calls)

        # Verify attached controller skips unrelated LayoutRequest events and topLevelWidgets() scans
        with open(PICKER_PATH, "r", encoding="utf-8-sig") as stream:
            source = stream.read()
        self.assertIn("def _find_row_within_host", source)
        self.assertIn("def _widget_relates_to_host", source)
        self.assertIn("if not self.isVisible():", _class_method_source(PICKER_PATH, "FullBodyPickerWidget", "on_refresh_timer"))

        standalone_path = os.path.join(SCRIPTS_ROOT, "CharacterControlsWalkInPlaceStandalone.py")
        with open(standalone_path, "r", encoding="utf-8-sig") as stream:
            standalone_source = stream.read()
        self.assertIn("def _find_row_within_host", standalone_source)
        self.assertIn("def _widget_relates_to_host", standalone_source)
        self.assertIn("_WALK_IN_PLACE_ACTIVE_CACHE", standalone_source)

    def test_refresh_toolbar_ui_does_not_toggle_pin_buttons_when_unselected(self):
        class FakeButton(object):
            def __init__(self, enabled=False):
                self._enabled = enabled
                self._checked = False
                self.enable_changes = []

            def isEnabled(self):
                return self._enabled

            def setEnabled(self, value):
                value = bool(value)
                if value != self._enabled:
                    self._enabled = value
                    self.enable_changes.append(value)

            def isChecked(self):
                return self._checked

            def setChecked(self, value):
                self._checked = bool(value)

            def blockSignals(self, _flag):
                pass

        method_src = _class_method_source(PICKER_PATH, "FullBodyPickerWidget", "refresh_toolbar_ui")
        helper_src = _class_method_source(PICKER_PATH, "FullBodyPickerWidget", "_set_widget_enabled_if_changed")
        checked_src = _class_method_source(PICKER_PATH, "FullBodyPickerWidget", "set_toolbar_checked")

        ns = {
            "_UNSET": object(),
            "same_component": lambda a, b: a is b,
            "character_visibility": lambda _c, _m: False,
            "is_walk_in_place_active": lambda _c: False,
            "refresh_character_controls_walk_in_place_button": lambda _c: None,
            "picker_effector_ids": lambda _c, _sel: [],
            "FBCharacterKeyingMode": type(
                "Mode",
                (),
                {
                    "kFBCharacterKeyingFullBody": 0,
                    "kFBCharacterKeyingFullBodyNoPull": 1,
                    "kFBCharacterKeyingBodyPart": 2,
                    "kFBCharacterKeyingSelection": 3,
                },
            ),
        }
        exec(helper_src.strip().replace("    def ", "def "), ns)
        exec(checked_src.strip().replace("    def ", "def "), ns)
        # Load refresh_toolbar_ui body as standalone function
        lines = method_src.splitlines()
        dedented = "\n".join(line[4:] if line.startswith("    ") else line for line in lines)
        exec(dedented, ns)

        button_names = (
            "ik_visibility",
            "fk_visibility",
            "skeleton_visibility",
            "release_all_pins",
            "walk_in_place",
            "key_full_body",
            "key_full_body_no_pull",
            "key_body_part",
            "key_selection",
            "pin_translation",
            "pin_rotation",
        )
        widget = type(
            "FakePicker",
            (),
            {
                "pin_bypass_active": False,
                "pin_bypass_character": None,
                "toolbar_buttons": {name: FakeButton(enabled=False) for name in button_names},
                "slider_pin_buttons": {},
                "_set_widget_enabled_if_changed": staticmethod(ns["_set_widget_enabled_if_changed"]),
                "set_toolbar_checked": lambda self, n, c: ns["set_toolbar_checked"](self, n, c),
            },
        )()
        char = object()
        ns["refresh_toolbar_ui"](widget, char, 0)
        self.assertEqual([], widget.toolbar_buttons["pin_translation"].enable_changes)
        self.assertEqual([], widget.toolbar_buttons["pin_rotation"].enable_changes)
        self.assertEqual([True], widget.toolbar_buttons["ik_visibility"].enable_changes)

    def test_walk_in_place_includes_toe_and_auxiliary_effectors(self):
        class FakeTimeVal(object):
            def __init__(self, ticks):
                self._ticks = int(ticks)

            def Get(self):
                return self._ticks

        class FakeKey(object):
            def __init__(self, ticks, value):
                self.Time = FakeTimeVal(ticks)
                self.Value = float(value)
                self.Interpolation = 2
                self.TangentMode = 3
                self.TangentClampMode = 1
                self.TangentConstantMode = 0
                self.LeftDerivative = 0.0
                self.RightDerivative = 0.0
                self.LeftBezierTangent = 0.0
                self.RightBezierTangent = 0.0
                self.LeftTangentWeight = 0.0
                self.RightTangentWeight = 0.0

        class FakeFCurve(object):
            def __init__(self, keys):
                self.Keys = list(keys)

            def EditBegin(self):
                pass

            def EditEnd(self):
                pass

            def EditClear(self):
                self.Keys = []

            def KeyAdd(self, time_obj, value):
                self.Keys.append(FakeKey(time_obj.Get(), value))

        class FakeSubNode(object):
            def __init__(self, fcurve):
                self.FCurve = fcurve

        class FakeAnimNode(object):
            def __init__(self, sub_nodes):
                self.Nodes = list(sub_nodes)

        class FakeProp(object):
            def __init__(self, anim_node):
                self._anim_node = anim_node
                self.Data = ""

            def GetAnimationNode(self):
                return self._anim_node

        class FakePropList(object):
            def __init__(self, mapping):
                self._mapping = dict(mapping)

            def Find(self, name):
                return self._mapping.get(name)

        class FakeModel(object):
            def __init__(self, name, x_keys, y_keys, z_keys):
                self.LongName = name
                self.Name = name
                self.Parent = None
                self.x_curve = FakeFCurve(x_keys)
                self.y_curve = FakeFCurve(y_keys)
                self.z_curve = FakeFCurve(z_keys)
                anim_node = FakeAnimNode([
                    FakeSubNode(self.x_curve),
                    FakeSubNode(self.y_curve),
                    FakeSubNode(self.z_curve),
                ])
                self.PropertyList = FakePropList({"Lcl Translation": FakeProp(anim_node)})

        class FakeSpan(object):
            def GetStart(self):
                return FakeTimeVal(0)

        class FakeTake(object):
            def __init__(self):
                self.LongName = "Take 001"
                self.Name = "Take 001"
                self.LocalTimeSpan = FakeSpan()
                self.PropertyList = FakePropList({})
                self._layer = 0

            def GetCurrentLayer(self):
                return self._layer

            def GetLayerCount(self):
                return 1

            def SetCurrentLayer(self, idx):
                self._layer = idx

            def PropertyCreate(self, name, *_args):
                prop = FakeProp(None)
                self.PropertyList._mapping[name] = prop
                return prop

        hips_eff = FakeModel(
            "Ctrl:HipsEffector",
            [FakeKey(0, 0.0), FakeKey(100, 0.0)],
            [FakeKey(0, 90.0), FakeKey(100, 90.0)],
            [FakeKey(0, 0.0), FakeKey(100, 80.0)],
        )
        left_toe_base = FakeModel(
            "Ctrl:LeftFootEffector",
            [FakeKey(0, 10.0), FakeKey(100, 10.0)],
            [FakeKey(0, 2.0), FakeKey(100, 2.0)],
            [FakeKey(0, 15.0), FakeKey(100, 95.0)],
        )
        left_thumb_toe = FakeModel(
            "Ctrl:LeftFootThumbEffector",
            [FakeKey(0, 8.0), FakeKey(100, 8.0)],
            [FakeKey(0, 1.0), FakeKey(100, 1.0)],
            [FakeKey(0, 22.0), FakeKey(100, 102.0)],
        )
        right_mid_toe = FakeModel(
            "Ctrl:RightFootMiddleEffector",
            [FakeKey(0, -10.0), FakeKey(100, -10.0)],
            [FakeKey(0, 1.0), FakeKey(100, 1.0)],
            [FakeKey(0, 22.0), FakeKey(100, 102.0)],
        )
        right_extra_toe = FakeModel(
            "Ctrl:RightFootExtraFingerEffector",
            [FakeKey(0, -12.0), FakeKey(100, -12.0)],
            [FakeKey(0, 1.0), FakeKey(100, 1.0)],
            [FakeKey(0, 20.0), FakeKey(100, 100.0)],
        )
        right_toe_aux = FakeModel(
            "RightFootExtraFingerEffectorAux1",
            [FakeKey(0, -12.0), FakeKey(100, -12.0)],
            [FakeKey(0, 1.0), FakeKey(100, 1.0)],
            [FakeKey(0, 20.0), FakeKey(100, 100.0)],
        )

        class FakeEffectorId(int):
            kFBHipsEffectorId = 0
            kFBReferenceEffectorId = 99
            kFBLastEffectorId = 44
            values = {idx: idx for idx in range(-1, 45)}

        class FakeControlSet(object):
            def GetReferenceModel(self):
                return None

            def GetIKEffectorPivotCount(self, eff_id):
                return 2 if int(eff_id) == 43 else 1

            def GetIKEffectorModel(self, eff_id, pivot_idx):
                if int(eff_id) == 43 and int(pivot_idx) == 1:
                    return right_toe_aux
                return None

        fake_control_set = FakeControlSet()

        class FakeChar(object):
            LongName = "Hero"
            Name = "Hero"

            def GetModel(self, _node_id):
                return None

            def GetCtrlRigModel(self, _node_id):
                return None

            def GetEffectorModel(self, eff_id, set_id=0):
                num_id = int(eff_id)
                num_set = int(set_id)
                if num_set == 0:
                    return {
                        0: hips_eff,
                        32: left_thumb_toe,
                        40: right_mid_toe,
                        43: right_extra_toe,
                    }.get(num_id)
                if num_set == 1 and num_id == 43:
                    return right_toe_aux
                return None

        # Simulate a character whose toe base effector (11) is only returned via FBEffectorSetDefault
        class DefaultSetChar(FakeChar):
            def GetEffectorModel(self, eff_id, set_id=None):
                num_id = int(eff_id)
                if set_id is None:
                    return {
                        0: hips_eff,
                        32: left_thumb_toe,
                        40: right_mid_toe,
                        43: right_extra_toe,
                    }.get(num_id)
                if int(set_id) == 0 and num_id == 11:
                    return left_toe_base
                if int(set_id) == 1 and num_id == 43:
                    return right_toe_aux
                return None

        fake_char = DefaultSetChar()
        fake_take = FakeTake()
        fake_set_enum = types.SimpleNamespace(
            FBEffectorSetDefault=0,
            FBLastEffectorSetIndex=15,
            values={0: 0, 1: 1, 15: 15},
        )
        picker_ns = {
            "json": __import__("json"),
            "WALK_IN_PLACE_PROPERTY_NAME": "MTM Walk In Place State",
            "WALK_IN_PLACE_STATE_VERSION": 1,
            "_WALK_IN_PLACE_MEMORY_STATE": {},
            "FBTime": FakeTimeVal,
            "FBPropertyType": types.SimpleNamespace(kFBPT_charptr="charptr"),
            "FBBodyNodeId": types.SimpleNamespace(
                kFBReferenceNodeId=0,
                kFBHipsTranslationNodeId=1,
                kFBHipsNodeId=2,
            ),
            "FBEffectorId": FakeEffectorId,
            "FBEffectorSetID": fake_set_enum,
            "FBSystem": lambda: types.SimpleNamespace(
                CurrentTake=fake_take,
                Scene=types.SimpleNamespace(
                    TransactionBegin=lambda _name: None,
                    TransactionEnd=lambda: None,
                ),
            ),
            "get_current_character": lambda: fake_char,
            "get_current_control_set": lambda _char: fake_control_set,
            # Deliberately omit toe effector IDs from picker_effector_ids / all_auxiliary_models
            "picker_effector_ids": lambda _char, _sel=False: [FakeEffectorId(0)],
            "all_auxiliary_models": lambda _char: [],
            "character_source_state": lambda _char: ("control_rig", fake_control_set),
            "evaluate_scene": lambda: None,
            "refresh_character_controls_walk_in_place_button": lambda *_a, **_kw: None,
            "find_property": lambda model, name: model.PropertyList.Find(name),
            "unique_models": lambda models: list(dict.fromkeys(models)),
        }
        _load_functions(
            PICKER_PATH,
            (
                "component_name",
                "same_component",
                "effector_id_from_int",
                "auxiliary_effector_set_ids",
                "delete_all_fcurve_keys",
                "current_take_or_default",
                "walk_in_place_state_property",
                "read_walk_in_place_take_state",
                "write_walk_in_place_take_state",
                "is_walk_in_place_active",
                "translation_sub_nodes",
                "serialize_fcurve_keys",
                "apply_serialized_key_attributes",
                "restore_serialized_fcurve_keys",
                "fcurve_matches_wip_snapshot",
                "evaluate_fcurve_at_ticks",
                "parent_world_rotation_matrix",
                "rotate_vector_by_matrix",
                "rotate_vector_by_transpose",
                "walk_in_place_character_models",
                "model_has_translation_keys",
                "sub_node_fcurve_if_keyed",
                "model_horizontal_span",
                "choose_driver_model",
                "evaluate_driver_world_xz_delta",
                "interpolate_trajectory_xz",
                "enable_walk_in_place",
                "disable_walk_in_place",
                "toggle_walk_in_place",
            ),
            picker_ns,
        )

        self.assertTrue(picker_ns["toggle_walk_in_place"](fake_char, fake_take))
        self.assertEqual([0.0, 0.0], [k.Value for k in hips_eff.z_curve.Keys])
        self.assertEqual([15.0, 15.0], [k.Value for k in left_toe_base.z_curve.Keys])
        self.assertEqual([22.0, 22.0], [k.Value for k in left_thumb_toe.z_curve.Keys])
        self.assertEqual([22.0, 22.0], [k.Value for k in right_mid_toe.z_curve.Keys])
        self.assertEqual([20.0, 20.0], [k.Value for k in right_extra_toe.z_curve.Keys])
        self.assertEqual([20.0, 20.0], [k.Value for k in right_toe_aux.z_curve.Keys])

        self.assertFalse(picker_ns["toggle_walk_in_place"](fake_char, fake_take))
        self.assertEqual([15.0, 95.0], [k.Value for k in left_toe_base.z_curve.Keys])
        self.assertEqual([22.0, 102.0], [k.Value for k in left_thumb_toe.z_curve.Keys])
        self.assertEqual([22.0, 102.0], [k.Value for k in right_mid_toe.z_curve.Keys])
        self.assertEqual([20.0, 100.0], [k.Value for k in right_extra_toe.z_curve.Keys])
        self.assertEqual([20.0, 100.0], [k.Value for k in right_toe_aux.z_curve.Keys])

        # Also verify standalone CharacterControlsWalkInPlaceStandalone discovers IDs 40..43 & auxiliaries
        standalone_path = os.path.join(SCRIPTS_ROOT, "CharacterControlsWalkInPlaceStandalone.py")
        standalone_ns = {
            "FBEffectorId": FakeEffectorId,
            "FBEffectorSetID": fake_set_enum,
            "get_current_control_set": lambda _char: fake_control_set,
            "unique_models": lambda models: list(dict.fromkeys(models)),
        }
        _load_functions(
            standalone_path,
            ("effector_id_from_int", "auxiliary_effector_set_ids", "all_character_effector_models"),
            standalone_ns,
        )
        discovered = standalone_ns["all_character_effector_models"](fake_char)
        for expected_model in (
            hips_eff,
            left_toe_base,
            left_thumb_toe,
            right_mid_toe,
            right_extra_toe,
            right_toe_aux,
        ):
            self.assertIn(expected_model, discovered)

    def _build_influence_preset_namespace(self, fake_picker_items=None, fake_system=None):
        import json as _json
        import shutil as _shutil
        import tempfile as _tempfile
        import time as _time

        class _FakeEffectorId(int):
            pass

        class _FakeEffectorSetID(object):
            FBEffectorSetDefault = 0

        if fake_picker_items is None:
            fake_picker_items = [
                {"kind": "ik", "id": 0, "tooltip": "Hips"},
                {"kind": "ik", "id": 1, "tooltip": "Left Ankle"},
                {"kind": "ik", "id": 2, "tooltip": "Right Ankle"},
                {"kind": "ik", "id": 3, "tooltip": "Left Wrist"},
                {"kind": "ik", "id": 11, "tooltip": "Left Toe Base"},
                {"kind": "ik", "id": 33, "tooltip": "Left Toe Tip"},
                {"kind": "fk", "id": 50, "tooltip": "Spine"},
            ]

        eval_calls = []
        ns = {
            "os": os,
            "json": _json,
            "shutil": _shutil,
            "tempfile": _tempfile,
            "time": _time,
            "__file__": PICKER_PATH,
            "BACKGROUND_WIDTH": 250,
            "BACKGROUND_HEIGHT": 380,
            "INFLUENCE_PRESETS_FILENAME": "full_body_picker_influence_presets.json",
            "INFLUENCE_PRESETS_FALLBACK_FILENAME": "CustomFullBodyBonePickerInfluencePresets.json",
            "INFLUENCE_PRESETS_VERSION": 1,
            "INFLUENCE_PRESET_DOT_RADIUS": 4.5,
            "INFLUENCE_PRESET_DOT_HIT_RADIUS": 7.5,
            "INFLUENCE_PRESET_DOT_STEP": 16.0,
            "INFLUENCE_PRESET_RIGHT_MARGIN": 13.0,
            "INFLUENCE_PRESET_BOTTOM_MARGIN": 13.0,
            "INFLUENCE_PRESET_MAX_ROWS": 8,
            "INFLUENCE_PRESET_MATCH_EPSILON": 0.5,
            "INFLUENCE_PRESET_FULL_BODY_IDS": (0, 1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 13, 14, 15),
            "FBEffectorId": _FakeEffectorId,
            "FBEffectorSetID": _FakeEffectorSetID,
            "FBSystem": (lambda: fake_system) if fake_system is not None else (lambda: types.SimpleNamespace(UserConfigPath="", Scene=None)),
            "picker_data": lambda: {"items": list(fake_picker_items)},
            "effector_id_from_int": lambda val: _FakeEffectorId(int(val)),
            "model_identity": lambda model: id(model),
            "evaluate_scene": lambda: eval_calls.append(True),
        }
        _load_functions(
            PICKER_PATH,
            (
                "clamp",
                "find_property",
                "is_property_accessible",
                "property_range",
                "property_float",
                "set_property_float",
                "default_effector_influence_presets",
                "normalize_effector_influence_entry",
                "is_default_effector_influence_entry",
                "normalize_effector_influence_preset",
                "effector_influence_presets_path",
                "load_effector_influence_presets",
                "save_effector_influence_presets",
                "next_influence_preset_id",
                "next_influence_preset_name",
                "influence_preset_effector_models",
                "read_effector_influence_snapshot",
                "capture_effector_influence_state",
                "apply_effector_influence_preset",
                "effector_influence_snapshot_matches_preset",
                "match_active_influence_preset_id",
                "influence_preset_dot_positions",
            ),
            ns,
        )
        return ns, eval_calls

    def _make_fake_effector_rig(self):
        class _FakeProp(object):
            def __init__(self, name, value=0.0, accessible=True):
                self._name = name
                self._value = float(value)
                self._accessible = accessible

            def GetName(self):
                return self._name

            def GetMin(self):
                return 0.0

            def GetMax(self):
                return 100.0

            @property
            def Data(self):
                if not self._accessible:
                    raise RuntimeError("Property inaccessible")
                return self._value

            @Data.setter
            def Data(self, value):
                if not self._accessible:
                    raise RuntimeError("Property inaccessible")
                self._value = float(value)

        class _FakePropList(list):
            def Find(self, name):
                for prop in self:
                    if prop.GetName() == name:
                        return prop
                return None

        class _FakeEffectorModel(object):
            def __init__(self, name, reach_t=0.0, reach_r=0.0, pull=0.0, has_pull=True):
                self.Name = name
                props = [
                    _FakeProp("IK Reach Translation", reach_t),
                    _FakeProp("IK Reach Rotation", reach_r),
                ]
                if has_pull:
                    props.append(_FakeProp("IK Pull", pull))
                self.PropertyList = _FakePropList(props)

        class _FakeCharacterRig(object):
            def __init__(self, models_by_id):
                self.models_by_id = dict(models_by_id)
                self.pin_t = {}
                self.pin_r = {}

            def GetEffectorModel(self, effector_id, set_id=0):
                return self.models_by_id.get(int(effector_id))

            def IsTranslationPin(self, effector_id):
                return bool(self.pin_t.get(int(effector_id), False))

            def IsRotationPin(self, effector_id):
                return bool(self.pin_r.get(int(effector_id), False))

            def SetTranslationPin(self, effector_id, value):
                self.pin_t[int(effector_id)] = bool(value)

            def SetRotationPin(self, effector_id, value):
                self.pin_r[int(effector_id)] = bool(value)

        hips = _FakeEffectorModel("Hips", has_pull=False)
        left_ankle = _FakeEffectorModel("LeftAnkle")
        right_ankle = _FakeEffectorModel("RightAnkle")
        left_wrist = _FakeEffectorModel("LeftWrist")
        left_toe_base = _FakeEffectorModel("LeftToeBase")
        # Intentionally share ToeBase model on ToeTip id 33 to test deduplication safety
        rig = _FakeCharacterRig({
            0: hips,
            1: left_ankle,
            2: right_ankle,
            3: left_wrist,
            11: left_toe_base,
            33: left_toe_base,
        })
        return rig, {
            0: hips,
            1: left_ankle,
            2: right_ankle,
            3: left_wrist,
            11: left_toe_base,
        }

    def test_influence_presets_default_load_save_and_corrupt_recovery(self):
        import tempfile

        with tempfile.TemporaryDirectory() as temp_dir:
            fake_system = types.SimpleNamespace(UserConfigPath=temp_dir, Scene=None)
            ns, _ = self._build_influence_preset_namespace(fake_system=fake_system)

            resolved = ns["effector_influence_presets_path"]()
            self.assertEqual(
                resolved,
                os.path.join(os.path.abspath(temp_dir), "MotionBuilderToolsManager", "full_body_picker_influence_presets.json"),
            )

            defaults = ns["load_effector_influence_presets"](resolved)
            self.assertEqual(len(defaults), 3)
            self.assertEqual(defaults[0]["name"], "Feet & Hips")
            self.assertEqual(defaults[0]["effectors"]["0"]["reach_t"], 100.0)
            self.assertEqual(defaults[0]["effectors"]["1"]["reach_r"], 100.0)
            self.assertEqual(defaults[0]["effectors"]["2"]["reach_t"], 100.0)
            self.assertEqual(defaults[2]["effectors"], {})

            custom = list(defaults) + [{
                "id": "preset_4",
                "name": "Pinned Feet",
                "effectors": {
                    "1": {"reach_t": 100.0, "reach_r": 80.0, "pull": 45.5, "pin_t": True, "pin_r": True},
                    "3": {"reach_t": 0.0, "reach_r": 0.0, "pull": 0.0, "pin_t": False, "pin_r": False},
                },
            }]
            saved = ns["save_effector_influence_presets"](custom, resolved)
            self.assertEqual(len(saved), 4)
            # All-zero unpinned entry should be stripped cleanly
            self.assertNotIn("3", saved[3]["effectors"])

            reloaded = ns["load_effector_influence_presets"](resolved)
            self.assertEqual(len(reloaded), 4)
            self.assertEqual(reloaded[3]["effectors"]["1"], {
                "reach_t": 100.0,
                "reach_r": 80.0,
                "pull": 45.5,
                "pin_t": True,
                "pin_r": True,
            })

            # Corrupt JSON should back up and recover to 3 defaults
            with open(resolved, "w", encoding="utf-8") as stream:
                stream.write("{broken json")
            recovered = ns["load_effector_influence_presets"](resolved)
            self.assertEqual(len(recovered), 3)
            backup_files = [
                name for name in os.listdir(os.path.dirname(resolved))
                if ".invalid-" in name
            ]
            self.assertTrue(backup_files)

    def test_influence_preset_capture_and_apply_reach_pull_and_pins(self):
        tx_events = []

        class _FakeScene(object):
            def TransactionBegin(self, label):
                tx_events.append(("begin", label))

            def TransactionEnd(self):
                tx_events.append(("end",))

        fake_system = types.SimpleNamespace(UserConfigPath="", Scene=_FakeScene())
        ns, eval_calls = self._build_influence_preset_namespace(fake_system=fake_system)
        rig, models = self._make_fake_effector_rig()

        # Set custom state including Reach T/R, Pull, Pin T/R and ToeBase
        models[0].PropertyList.Find("IK Reach Translation").Data = 100.0
        models[0].PropertyList.Find("IK Reach Rotation").Data = 100.0
        models[1].PropertyList.Find("IK Reach Translation").Data = 100.0
        models[1].PropertyList.Find("IK Reach Rotation").Data = 75.0
        models[1].PropertyList.Find("IK Pull").Data = 60.0
        rig.SetTranslationPin(1, True)
        rig.SetRotationPin(1, False)
        models[11].PropertyList.Find("IK Reach Translation").Data = 90.0
        rig.SetRotationPin(11, True)

        captured = ns["capture_effector_influence_state"](rig)
        self.assertEqual(captured["0"], {"reach_t": 100.0, "reach_r": 100.0, "pull": 0.0, "pin_t": False, "pin_r": False})
        self.assertEqual(captured["1"], {"reach_t": 100.0, "reach_r": 75.0, "pull": 60.0, "pin_t": True, "pin_r": False})
        self.assertEqual(captured["11"], {"reach_t": 90.0, "reach_r": 0.0, "pull": 0.0, "pin_t": False, "pin_r": True})
        # Alias ID 33 shares ToeBase model and must be deduplicated
        self.assertNotIn("33", captured)
        self.assertNotIn("3", captured)

        # Mutate rig to different values, then apply captured preset
        models[3].PropertyList.Find("IK Reach Translation").Data = 100.0
        models[3].PropertyList.Find("IK Pull").Data = 100.0
        rig.SetTranslationPin(3, True)
        models[1].PropertyList.Find("IK Pull").Data = 0.0
        rig.SetTranslationPin(1, False)
        models[11].PropertyList.Find("IK Reach Translation").Data = 0.0

        preset = {"id": "p1", "name": "Captured", "effectors": captured}
        applied = ns["apply_effector_influence_preset"](rig, preset)
        self.assertTrue(applied)
        self.assertEqual(tx_events, [("begin", "Apply Effector Influence Preset"), ("end",)])
        self.assertEqual(len(eval_calls), 1)

        # Restored values match captured state and unmentioned wrist is zeroed & unpinned
        self.assertEqual(models[1].PropertyList.Find("IK Reach Translation").Data, 100.0)
        self.assertEqual(models[1].PropertyList.Find("IK Reach Rotation").Data, 75.0)
        self.assertEqual(models[1].PropertyList.Find("IK Pull").Data, 60.0)
        self.assertTrue(rig.IsTranslationPin(1))
        self.assertFalse(rig.IsRotationPin(1))
        self.assertEqual(models[11].PropertyList.Find("IK Reach Translation").Data, 90.0)
        self.assertTrue(rig.IsRotationPin(11))
        self.assertEqual(models[3].PropertyList.Find("IK Reach Translation").Data, 0.0)
        self.assertEqual(models[3].PropertyList.Find("IK Pull").Data, 0.0)
        self.assertFalse(rig.IsTranslationPin(3))

    def test_influence_preset_active_matching_and_preferred_tiebreaker(self):
        ns, _ = self._build_influence_preset_namespace()
        rig, models = self._make_fake_effector_rig()
        defaults = ns["default_effector_influence_presets"]()

        # Initially all 0% -> matches preset_3
        self.assertEqual(ns["match_active_influence_preset_id"](rig, defaults), "preset_3")

        # Apply preset_1 (Feet & Hips) -> matches preset_1 even though Hips has no IK Pull property
        self.assertTrue(ns["apply_effector_influence_preset"](rig, defaults[0]))
        self.assertEqual(ns["match_active_influence_preset_id"](rig, defaults), "preset_1")

        # Changing Pull breaks match so active blue ring clears
        models[1].PropertyList.Find("IK Pull").Data = 25.0
        self.assertIsNone(ns["match_active_influence_preset_id"](rig, defaults))

        # Changing back restores match; toggling Pin T breaks match
        models[1].PropertyList.Find("IK Pull").Data = 0.0
        rig.SetTranslationPin(1, True)
        self.assertIsNone(ns["match_active_influence_preset_id"](rig, defaults))
        rig.SetTranslationPin(1, False)

        # Duplicate preset prefers last clicked/saved preset ID
        duplicate = dict(defaults[0], id="preset_dup", name="Copy")
        presets_with_dup = defaults + [duplicate]
        self.assertEqual(
            ns["match_active_influence_preset_id"](rig, presets_with_dup, preferred_id="preset_dup"),
            "preset_dup",
        )

    def test_influence_preset_dot_layout_and_hit_test(self):
        ns, _ = self._build_influence_preset_namespace()
        defaults = ns["default_effector_influence_presets"]()
        positions = ns["influence_preset_dot_positions"](defaults, 0.0, 100.0)

        self.assertEqual(len(positions), 3)
        xs = [pos[0] for _, pos in positions]
        ys = [pos[1] for _, pos in positions]
        self.assertEqual(xs, [237.0, 237.0, 237.0])
        self.assertEqual(ys, [435.0, 451.0, 467.0])

        # More than 8 presets wraps cleanly into a second column to the left
        ten_presets = [{"id": "p_%d" % i, "name": "P %d" % i, "effectors": {}} for i in range(10)]
        wrapped = ns["influence_preset_dot_positions"](ten_presets, 0.0, 0.0)
        self.assertEqual(wrapped[0][1][0], 237.0)
        self.assertEqual(wrapped[7][1], (237.0, 367.0))
        self.assertEqual(wrapped[8][1][0], 221.0)
        self.assertEqual(wrapped[9][1], (221.0, 367.0))

    def test_influence_preset_crud_save_add_delete_guards(self):
        import tempfile

        with tempfile.TemporaryDirectory() as temp_dir:
            preset_file = os.path.join(temp_dir, "presets.json")
            ns, _ = self._build_influence_preset_namespace()
            rig, models = self._make_fake_effector_rig()
            models[2].PropertyList.Find("IK Reach Translation").Data = 50.0
            models[2].PropertyList.Find("IK Pull").Data = 30.0
            rig.SetRotationPin(2, True)

            class _DummyCanvas(object):
                def __init__(self):
                    self.influence_presets = ns["default_effector_influence_presets"]()
                    self.active_influence_preset_id = None
                    self.hover_influence_preset_id = None
                    self.pressed_influence_preset_id = None
                    self.updates = 0

                def find_influence_preset_by_id(self, preset_id):
                    for preset in self.influence_presets:
                        if preset.get("id") == preset_id:
                            return preset
                    return None

                def update(self):
                    self.updates += 1

            method_ns = dict(ns)
            method_ns["get_current_character"] = lambda: rig
            method_ns["save_effector_influence_presets"] = lambda presets: ns["save_effector_influence_presets"](presets, preset_file)
            method_ns["FBMessageBox"] = lambda *args: None

            save_fn = _load_class_method(PICKER_PATH, "FullBodyPickerWidget", "save_current_to_influence_preset", method_ns)
            add_fn = _load_class_method(PICKER_PATH, "FullBodyPickerWidget", "add_influence_preset", method_ns)
            del_fn = _load_class_method(PICKER_PATH, "FullBodyPickerWidget", "delete_influence_preset", method_ns)

            canvas = _DummyCanvas()
            # Save to this one overwrites preset_2 with live rig state
            self.assertTrue(save_fn(canvas, "preset_2"))
            self.assertEqual(canvas.active_influence_preset_id, "preset_2")
            self.assertEqual(canvas.find_influence_preset_by_id("preset_2")["effectors"]["2"]["reach_t"], 50.0)
            self.assertEqual(canvas.find_influence_preset_by_id("preset_2")["effectors"]["2"]["pull"], 30.0)
            self.assertTrue(canvas.find_influence_preset_by_id("preset_2")["effectors"]["2"]["pin_r"])

            # Add creates preset_4 and persists globally
            self.assertTrue(add_fn(canvas))
            self.assertEqual(len(canvas.influence_presets), 4)
            self.assertEqual(len(ns["load_effector_influence_presets"](preset_file)), 4)

            # Delete down to 1 works, deleting the last 1 is blocked
            self.assertTrue(del_fn(canvas, canvas.influence_presets[-1]["id"]))
            self.assertTrue(del_fn(canvas, "preset_3"))
            self.assertTrue(del_fn(canvas, "preset_2"))
            self.assertEqual(len(canvas.influence_presets), 1)
            self.assertFalse(del_fn(canvas, "preset_1"))
            self.assertEqual(len(canvas.influence_presets), 1)

    def _build_foot_toe_toggle_namespace(self, fake_system=None, fake_undo_manager=None):
        eval_calls = []
        selected_calls = []
        last_selected = []
        restored_keying = []

        class _FakeEffectorSetID(object):
            FBEffectorSetDefault = 0

        ns = {
            "FOOT_TOE_TOGGLE_SPECS": (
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
            ),
            "FOOT_TOE_TOGGLE_WIDTH": 16.0,
            "FOOT_TOE_TOGGLE_HEIGHT": 12.0,
            "FOOT_TOE_TOGGLE_HIT_PAD": 2.0,
            "FOOT_TOE_REACH_ACTIVE_THRESHOLD": 0.5,
            "FBEffectorSetID": _FakeEffectorSetID,
            "FBUndoManager": lambda: fake_undo_manager,
            "FBSystem": lambda: fake_system if fake_system is not None else types.SimpleNamespace(Scene=None),
            "effector_id_from_int": lambda v: int(v),
            "same_component": lambda a, b: a is b,
            "unique_models": lambda models: list(dict.fromkeys([m for m in models if m is not None])),
            "get_character_controls_keying_mode": lambda character: "full_body",
            "normalize_keying_mode": lambda mode: mode,
            "read_character_keying_mode": lambda character: "full_body",
            "capture_character_controls_visibility": lambda: False,
            "restore_character_controls_visibility": lambda vis: None,
            "restore_character_controls_keying_mode": lambda character, mode: restored_keying.append(mode),
            "clear_model_selection": lambda: selected_calls.append("clear"),
            "make_model_last_selected": lambda model: last_selected.append(model),
            "evaluate_scene": lambda: eval_calls.append(True),
        }
        _load_functions(
            PICKER_PATH,
            (
                "clamp",
                "find_property",
                "is_property_accessible",
                "property_range",
                "property_float",
                "set_property_float",
                "get_character_toe_effector_model",
                "select_models",
                "foot_toe_toggle_spec_for_side",
                "foot_toe_toggle_rects",
                "resolve_foot_toe_effector_models",
                "_effector_reach_pair",
                "foot_toe_ik_state",
                "next_foot_toe_ik_target",
                "apply_foot_toe_ik_switch",
                "distance_to_segment",
            ),
            ns,
        )
        return ns, eval_calls, selected_calls, last_selected, restored_keying

    def _make_fake_foot_toe_rig(self, include_left_toe_base=True, include_right_toe_base=True, include_toe_tips=True):
        class _FakeProp(object):
            def __init__(self, name, value=0.0):
                self._name = name
                self._value = float(value)

            def GetName(self):
                return self._name

            def GetMin(self):
                return 0.0

            def GetMax(self):
                return 100.0

            @property
            def Data(self):
                return self._value

            @Data.setter
            def Data(self, value):
                self._value = float(value)

        class _FakePropList(list):
            def Find(self, name):
                for prop in self:
                    if prop.GetName() == name:
                        return prop
                return None

        class _FakeEffectorModel(object):
            def __init__(self, name, reach_t=0.0, reach_r=0.0, pull=0.0):
                self.Name = name
                self.Selected = False
                self.Transformable = False
                self.PropertyList = _FakePropList([
                    _FakeProp("IK Reach Translation", reach_t),
                    _FakeProp("IK Reach Rotation", reach_r),
                    _FakeProp("IK Pull", pull),
                ])

        class _FakeCharacterRig(object):
            def __init__(self, models_by_id):
                self.models_by_id = dict(models_by_id)
                self.pin_t = {}
                self.pin_r = {}

            def GetEffectorModel(self, effector_id, set_id=0):
                return self.models_by_id.get(int(effector_id))

            def IsTranslationPin(self, effector_id):
                return bool(self.pin_t.get(int(effector_id), False))

            def IsRotationPin(self, effector_id):
                return bool(self.pin_r.get(int(effector_id), False))

        models = {
            1: _FakeEffectorModel("LeftAnkle", reach_t=100.0, reach_r=100.0, pull=25.0),
            2: _FakeEffectorModel("RightAnkle", reach_t=100.0, reach_r=100.0, pull=40.0),
        }
        if include_left_toe_base:
            models[11] = _FakeEffectorModel("LeftToeBase", reach_t=0.0, reach_r=0.0, pull=10.0)
        if include_right_toe_base:
            models[12] = _FakeEffectorModel("RightToeBase", reach_t=0.0, reach_r=0.0, pull=15.0)
        if include_toe_tips:
            models[33] = _FakeEffectorModel("LeftToeTip", reach_t=0.0, reach_r=0.0, pull=5.0)
            models[39] = _FakeEffectorModel("RightToeTip", reach_t=0.0, reach_r=0.0, pull=5.0)
        rig = _FakeCharacterRig(models)
        rig.pin_t[1] = True
        rig.pin_r[11] = True
        return rig, models

    def test_foot_toe_toggle_switches_ankle_and_toe_reach_and_selects_active(self):
        tx_events = []

        class _FakeUndoManager(object):
            def __init__(self):
                self._open = False

            def TransactionIsOpen(self):
                return self._open

            def TransactionBegin(self, label):
                self._open = True
                tx_events.append(("begin", label))

            def TransactionAddProperty(self, prop):
                tx_events.append(("prop", prop.GetName()))

            def TransactionEnd(self):
                self._open = False
                tx_events.append(("end",))

        ns, eval_calls, selected_calls, last_selected, restored_keying = self._build_foot_toe_toggle_namespace(
            fake_undo_manager=_FakeUndoManager()
        )
        rig, models = self._make_fake_foot_toe_rig()

        # First click on Left: Foot (100/100) -> Toe (100/100)
        res1 = ns["apply_foot_toe_ik_switch"](rig, "left", both_feet=False)
        self.assertTrue(res1["applied"])
        self.assertEqual(res1["target"], "toe")
        self.assertEqual(res1["sides"], ["left"])
        self.assertEqual(
            tx_events,
            [
                ("begin", "Switch Foot / Toe IK"),
                ("prop", "IK Reach Translation"),
                ("prop", "IK Reach Translation"),
                ("prop", "IK Reach Rotation"),
                ("prop", "IK Reach Rotation"),
                ("end",),
            ],
        )
        self.assertEqual(models[1].PropertyList.Find("IK Reach Translation").Data, 0.0)
        self.assertEqual(models[1].PropertyList.Find("IK Reach Rotation").Data, 0.0)
        self.assertEqual(models[11].PropertyList.Find("IK Reach Translation").Data, 100.0)
        self.assertEqual(models[11].PropertyList.Find("IK Reach Rotation").Data, 100.0)
        # Right foot, Pull, and Pins remain untouched
        self.assertEqual(models[2].PropertyList.Find("IK Reach Translation").Data, 100.0)
        self.assertEqual(models[12].PropertyList.Find("IK Reach Translation").Data, 0.0)
        self.assertEqual(models[1].PropertyList.Find("IK Pull").Data, 25.0)
        self.assertEqual(models[11].PropertyList.Find("IK Pull").Data, 10.0)
        self.assertTrue(rig.IsTranslationPin(1))
        self.assertTrue(rig.IsRotationPin(11))
        # Newly active LeftToeBase selected and keying mode restored
        self.assertTrue(models[11].Selected)
        self.assertTrue(models[11].Transformable)
        self.assertEqual(last_selected[-1], models[11])
        self.assertEqual(restored_keying, ["full_body"])
        self.assertEqual(len(eval_calls), 1)
        self.assertEqual(selected_calls, ["clear"])

        # Second click on Left: Toe (100/100) -> Foot (100/100)
        res2 = ns["apply_foot_toe_ik_switch"](rig, "left", both_feet=False)
        self.assertTrue(res2["applied"])
        self.assertEqual(res2["target"], "foot")
        self.assertEqual(models[1].PropertyList.Find("IK Reach Translation").Data, 100.0)
        self.assertEqual(models[1].PropertyList.Find("IK Reach Rotation").Data, 100.0)
        self.assertEqual(models[11].PropertyList.Find("IK Reach Translation").Data, 0.0)
        self.assertEqual(models[11].PropertyList.Find("IK Reach Rotation").Data, 0.0)
        self.assertTrue(models[1].Selected)
        self.assertEqual(last_selected[-1], models[1])

    def test_foot_toe_toggle_shift_click_syncs_both_feet_and_selects_both(self):
        ns, _, _, last_selected, _ = self._build_foot_toe_toggle_namespace()
        rig, models = self._make_fake_foot_toe_rig()

        # Put feet out of sync: Left on Foot IK, Right on Toe IK
        models[2].PropertyList.Find("IK Reach Translation").Data = 0.0
        models[2].PropertyList.Find("IK Reach Rotation").Data = 0.0
        models[12].PropertyList.Find("IK Reach Translation").Data = 100.0
        models[12].PropertyList.Find("IK Reach Rotation").Data = 100.0

        # Shift+Click on Left (Foot active) -> syncs BOTH feet to Toe IK and selects both
        res = ns["apply_foot_toe_ik_switch"](rig, "left", both_feet=True)
        self.assertTrue(res["applied"])
        self.assertEqual(res["target"], "toe")
        self.assertEqual(set(res["sides"]), {"left", "right"})
        for ankle_id, toe_id in ((1, 11), (2, 12)):
            self.assertEqual(models[ankle_id].PropertyList.Find("IK Reach Translation").Data, 0.0)
            self.assertEqual(models[ankle_id].PropertyList.Find("IK Reach Rotation").Data, 0.0)
            self.assertEqual(models[toe_id].PropertyList.Find("IK Reach Translation").Data, 100.0)
            self.assertEqual(models[toe_id].PropertyList.Find("IK Reach Rotation").Data, 100.0)
        self.assertTrue(models[11].Selected)
        self.assertTrue(models[12].Selected)
        # Clicked side (left) becomes last-selected primary manipulator target
        self.assertEqual(last_selected[-1], models[11])

    def test_foot_toe_toggle_falls_back_to_toe_tip_when_toe_base_missing(self):
        ns, _, _, last_selected, _ = self._build_foot_toe_toggle_namespace()
        rig, models = self._make_fake_foot_toe_rig(
            include_left_toe_base=False,
            include_right_toe_base=False,
            include_toe_tips=True,
        )

        res = ns["apply_foot_toe_ik_switch"](rig, "right", both_feet=False)
        self.assertTrue(res["applied"])
        self.assertEqual(res["target"], "toe")
        self.assertEqual(models[2].PropertyList.Find("IK Reach Translation").Data, 0.0)
        self.assertEqual(models[2].PropertyList.Find("IK Reach Rotation").Data, 0.0)
        self.assertEqual(models[39].PropertyList.Find("IK Reach Translation").Data, 100.0)
        self.assertEqual(models[39].PropertyList.Find("IK Reach Rotation").Data, 100.0)
        self.assertEqual(last_selected[-1], models[39])

    def test_foot_toe_toggle_handles_mixed_and_fk_states_deterministically(self):
        ns, _, _, _, _ = self._build_foot_toe_toggle_namespace()
        rig, models = self._make_fake_foot_toe_rig()

        # Both 0% (FK) -> activates Foot IK
        models[1].PropertyList.Find("IK Reach Translation").Data = 0.0
        models[1].PropertyList.Find("IK Reach Rotation").Data = 0.0
        self.assertEqual(ns["foot_toe_ik_state"](models[1], models[11]), "none")
        self.assertEqual(ns["next_foot_toe_ik_target"](models[1], models[11]), "foot")

        # Both 100% -> switches to Toe IK
        models[1].PropertyList.Find("IK Reach Translation").Data = 100.0
        models[11].PropertyList.Find("IK Reach Translation").Data = 100.0
        self.assertEqual(ns["foot_toe_ik_state"](models[1], models[11]), "both")
        self.assertEqual(ns["next_foot_toe_ik_target"](models[1], models[11]), "toe")

        # Both > 0 with Toe stronger -> switches to Foot IK
        models[1].PropertyList.Find("IK Reach Translation").Data = 20.0
        models[1].PropertyList.Find("IK Reach Rotation").Data = 20.0
        models[11].PropertyList.Find("IK Reach Translation").Data = 80.0
        self.assertEqual(ns["next_foot_toe_ik_target"](models[1], models[11]), "foot")

    def test_foot_toe_toggle_unavailable_rig_is_safe_noop(self):
        ns, eval_calls, selected_calls, _, _ = self._build_foot_toe_toggle_namespace()
        rig, _ = self._make_fake_foot_toe_rig(
            include_left_toe_base=False,
            include_right_toe_base=False,
            include_toe_tips=False,
        )

        self.assertFalse(ns["apply_foot_toe_ik_switch"](None, "left")["applied"])
        self.assertFalse(ns["apply_foot_toe_ik_switch"](rig, "left", both_feet=True)["applied"])
        self.assertEqual(eval_calls, [])
        self.assertEqual(selected_calls, [])

    def test_foot_toe_toggle_layout_clears_foot_effectors_and_reference(self):
        ns, _, _, _, _ = self._build_foot_toe_toggle_namespace()
        rects = ns["foot_toe_toggle_rects"](0.0, 0.0)
        self.assertEqual(len(rects), 2)

        reference = (125.0, 360.0)
        ankles = {"left": (152.0, 338.0), "right": (98.0, 338.0)}
        toes = {"left": (173.0, 367.0), "right": (77.0, 367.0)}
        fk_feet = {
            "left": ((152.0, 338.0), (173.0, 367.0)),
            "right": ((98.0, 338.0), (77.0, 367.0)),
        }

        for spec, (left, top, width, height) in rects:
            side = spec["side"]
            cx = left + width * 0.5
            cy = top + height * 0.5
            # Symmetric around x=125 and within canvas bounds
            self.assertGreaterEqual(left, 0.0)
            self.assertLessEqual(left + width, 250.0)
            self.assertLessEqual(top + height, 380.0)
            # Clear of Reference, Ankle, Toe Base, and FK Foot segment
            ref_dist = ((cx - reference[0]) ** 2 + (cy - reference[1]) ** 2) ** 0.5
            ankle_dist = ((cx - ankles[side][0]) ** 2 + (cy - ankles[side][1]) ** 2) ** 0.5
            toe_dist = ((cx - toes[side][0]) ** 2 + (cy - toes[side][1]) ** 2) ** 0.5
            fk_dist = ns["distance_to_segment"](cx, cy, fk_feet[side][0], fk_feet[side][1])
            self.assertGreater(ref_dist, 18.0)
            self.assertGreater(ankle_dist, 24.0)
            self.assertGreater(toe_dist, 24.0)
            self.assertGreater(fk_dist, 16.0)


if __name__ == "__main__":
    unittest.main()


