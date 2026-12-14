import ast
import os
import unittest

from mobu_tools_manager.catalog import FEATURES, FEATURE_BY_ID, validate_catalog


SCRIPTS_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
STARTUP_ROOT = os.path.abspath(
    os.path.join(SCRIPTS_ROOT, os.pardir, "PythonStartup")
)


class CatalogTests(unittest.TestCase):
    def test_expected_coverage_and_unique_ids(self):
        files = [path for feature in FEATURES for path in feature.files]
        self.assertEqual(86, len(FEATURES))
        self.assertEqual(56, len(files))
        self.assertEqual(56, len(set(files)))
        self.assertEqual(38, sum(path.startswith("custom/") for path in files))
        self.assertEqual(16, sum("/" not in path for path in files))
        self.assertEqual(
            0, sum(path.startswith("PythonStartup/") for path in files)
        )
        self.assertEqual(len(FEATURES), len(FEATURE_BY_ID))
        self.assertIn("input.ctrl_rmb_drag_scrub", FEATURE_BY_ID)
        rmb_scrub = FEATURE_BY_ID["input.ctrl_rmb_drag_scrub"]
        self.assertEqual("mobu_tools_manager.features.ctrl_rmb_drag_scrub", rmb_scrub.module)
        self.assertEqual("start", rmb_scrub.entrypoint)
        self.assertEqual("stop", rmb_scrub.stop_entrypoint)
        self.assertIn("developer.antigravity_bridge", FEATURE_BY_ID)
        ag_bridge = FEATURE_BY_ID["developer.antigravity_bridge"]
        self.assertEqual("mobu_tools_manager.features.antigravity_bridge", ag_bridge.module)
        self.assertEqual("start", ag_bridge.entrypoint)
        self.assertEqual("stop", ag_bridge.stop_entrypoint)
        self.assertIn("viewer.motion_path_brush", FEATURE_BY_ID)
        mp_brush = FEATURE_BY_ID["viewer.motion_path_brush"]
        self.assertEqual("mobu_tools_manager.features.motion_path_brush", mp_brush.module)
        self.assertEqual("show", mp_brush.entrypoint)
        self.assertEqual("close", mp_brush.stop_entrypoint)
        self.assertIn("mobu_tools_manager/motion_path/toolbar.py", mp_brush.implementation_files)
        self.assertIn("mobu_tools_manager/interactions/floating_toolbar.py", mp_brush.implementation_files)
        self.assertIn("fcurves.brush", FEATURE_BY_ID)
        fc_brush = FEATURE_BY_ID["fcurves.brush"]
        self.assertEqual("mobu_tools_manager.features.fcurve_brush", fc_brush.module)
        self.assertEqual("show", fc_brush.entrypoint)
        self.assertEqual("close", fc_brush.stop_entrypoint)
        self.assertIn("mobu_tools_manager/fcurves/brush_toolbar.py", fc_brush.implementation_files)
        self.assertIn("mobu_tools_manager/interactions/floating_toolbar.py", fc_brush.implementation_files)
        move = FEATURE_BY_ID["transform.move_camera_plane"]
        self.assertEqual("mobu_tools_manager.features.transform_move", move.module)
        self.assertEqual(
            "mobu_tools_manager/features/transform_move.py",
            move.primary,
        )
        self.assertEqual("execute", move.entrypoint)
        self.assertTrue(move.uses_native)
        self.assertIn(
            "mobu_tools_manager/features/transform_move.py",
            move.implementation_files,
        )
        rotate = FEATURE_BY_ID["transform.rotate_mouse_orbit"]
        self.assertFalse(rotate.autorun_on_load)
        self.assertEqual(
            "mobu_tools_manager.features.transform_rotate",
            rotate.module,
        )
        self.assertEqual(
            "mobu_tools_manager/features/transform_rotate.py",
            rotate.primary,
        )
        self.assertEqual("execute", rotate.entrypoint)
        self.assertTrue(rotate.uses_native)
        self.assertIn(
            "mobu_tools_manager/object_transforms/rotate.py",
            rotate.implementation_files,
        )
        self.assertIn(
            "mobu_tools_manager/fcurves/rotate_tangents.py",
            rotate.implementation_files,
        )
        scale = FEATURE_BY_ID["transform.scale_mouse_distance"]
        self.assertFalse(scale.autorun_on_load)
        self.assertEqual(
            "mobu_tools_manager.features.transform_scale",
            scale.module,
        )
        self.assertEqual(
            "mobu_tools_manager/features/transform_scale.py",
            scale.primary,
        )
        self.assertEqual("execute", scale.entrypoint)
        self.assertTrue(scale.uses_native)
        self.assertIn(
            "mobu_tools_manager/fcurves/tangents.py",
            scale.implementation_files,
        )
        for transform in (move, rotate, scale):
            self.assertIn(
                "mobu_tools_manager/object_transforms/hik.py",
                transform.implementation_files,
            )
        precision = FEATURE_BY_ID["transform.precision"]
        self.assertEqual(
            "mobu_tools_manager.features.transform_precision",
            precision.module,
        )
        self.assertEqual(
            "mobu_tools_manager/features/transform_precision.py",
            precision.primary,
        )
        self.assertEqual("execute", precision.entrypoint)
        self.assertTrue(precision.uses_native)
        story = FEATURE_BY_ID["story.reset_selected_clips"]
        self.assertEqual(
            "mobu_tools_manager.features.story_reset_clips",
            story.module,
        )
        self.assertEqual("execute", story.entrypoint)
        self.assertEqual(41, story.action_slot)
        self.assertTrue(story.uses_native)
        self.assertEqual((), story.files)
        self.assertIn(
            "mobu_tools_manager/story/reset_selected_clips.py",
            story.implementation_files,
        )
        story_zero = FEATURE_BY_ID["story.move_selected_clips_to_zero"]
        self.assertEqual(
            "mobu_tools_manager.features.story_move_clips_to_zero",
            story_zero.module,
        )
        self.assertEqual("execute", story_zero.entrypoint)
        self.assertEqual(42, story_zero.action_slot)
        self.assertTrue(story_zero.uses_native)
        self.assertEqual((), story_zero.files)
        self.assertIn(
            "mobu_tools_manager/story/clip_timing.py",
            story_zero.implementation_files,
        )
        story_insert = FEATURE_BY_ID["story.insert_current_take"]
        self.assertEqual(
            "mobu_tools_manager.features.story_insert_current_take",
            story_insert.module,
        )
        self.assertEqual("execute", story_insert.entrypoint)
        self.assertEqual(43, story_insert.action_slot)
        self.assertTrue(story_insert.uses_native)
        self.assertEqual((), story_insert.files)
        self.assertIn(
            "mobu_tools_manager/story/insert_current_take.py",
            story_insert.implementation_files,
        )
        render_cameras = FEATURE_BY_ID["animation.render_side_front"]
        self.assertEqual("Fast Render", render_cameras.name)
        self.assertEqual(
            "mobu_tools_manager.features.render_two_cameras",
            render_cameras.module,
        )
        self.assertEqual("execute", render_cameras.entrypoint)
        self.assertIsNone(render_cameras.action_slot)
        self.assertTrue(render_cameras.uses_native)
        self.assertEqual((), render_cameras.files)
        self.assertEqual(("ui",), render_cameras.context_requirements)
        self.assertEqual(
            ("mobu_tools_manager/features/render_two_cameras.py",),
            render_cameras.implementation_files,
        )
        export_fbx = FEATURE_BY_ID["scene.export_fbx"]
        self.assertEqual("Export FBX", export_fbx.name)
        self.assertEqual("Objects/Scene", export_fbx.category)
        self.assertEqual("command", export_fbx.kind)
        self.assertEqual(
            "mobu_tools_manager.features.export_fbx",
            export_fbx.module,
        )
        self.assertEqual("execute", export_fbx.entrypoint)
        self.assertIsNone(export_fbx.action_slot)
        self.assertTrue(export_fbx.uses_native)
        self.assertEqual((), export_fbx.files)
        self.assertEqual(("ui",), export_fbx.context_requirements)
        self.assertEqual(
            (
                "mobu_tools_manager/features/export_fbx.py",
                "mobu_tools_manager/exporting/__init__.py",
                "mobu_tools_manager/exporting/fbx.py",
                "mobu_tools_manager/exporting/dialog.py",
                "mobu_tools_manager/viewer/toolbar.py",
            ),
            export_fbx.implementation_files,
        )
        find_in_hierarchy = FEATURE_BY_ID["objects.find_in_hierarchy"]
        self.assertTrue(find_in_hierarchy.uses_native)
        self.assertEqual("command", find_in_hierarchy.kind)
        self.assertEqual("execute", find_in_hierarchy.entrypoint)
        self.assertEqual("close", find_in_hierarchy.stop_entrypoint)
        self.assertEqual(44, find_in_hierarchy.action_slot)
        self.assertEqual(
            ("selection", "ui"),
            find_in_hierarchy.context_requirements,
        )
        self.assertEqual(
            ("custom/FindSelectedInHierarchy.py",),
            find_in_hierarchy.files,
        )
        self.assertEqual(
            ("mobu_tools_manager/features/find_in_hierarchy.py",),
            find_in_hierarchy.implementation_files,
        )
        parent_child = FEATURE_BY_ID["objects.parent_child_constraint"]
        self.assertTrue(parent_child.uses_native)
        self.assertEqual("command", parent_child.kind)
        self.assertEqual("start", parent_child.entrypoint)
        self.assertEqual("stop", parent_child.stop_entrypoint)
        self.assertTrue(parent_child.resident)
        self.assertEqual("execute", parent_child.run_resource_method)
        self.assertEqual(55, parent_child.action_slot)
        self.assertEqual("{CTRL:P*DN}", parent_child.default_shortcut)
        self.assertEqual(
            ("selection", "evaluation", "undo", "ui", "input"),
            parent_child.context_requirements,
        )
        self.assertEqual((), parent_child.files)
        self.assertEqual(
            (
                "mobu_tools_manager/features/parent_child_constraint.py",
                "mobu_tools_manager/constraints/__init__.py",
                "mobu_tools_manager/constraints/parent_child_ops.py",
                "mobu_tools_manager/runtime.py",
            ),
            parent_child.implementation_files,
        )
        parent_child_manage = FEATURE_BY_ID["objects.parent_child_manage"]
        self.assertTrue(parent_child_manage.uses_native)
        self.assertEqual("command", parent_child_manage.kind)
        self.assertEqual("start", parent_child_manage.entrypoint)
        self.assertEqual("stop", parent_child_manage.stop_entrypoint)
        self.assertTrue(parent_child_manage.resident)
        self.assertEqual("execute", parent_child_manage.run_resource_method)
        self.assertEqual(56, parent_child_manage.action_slot)
        self.assertEqual("{ALT:P*DN}", parent_child_manage.default_shortcut)
        timeline_features = (
            (
                "animation.timeline_go_to_next_take",
                "go_to_next_take",
                7,
                "",
            ),
            (
                "animation.timeline_go_to_previous_take",
                "go_to_previous_take",
                8,
                "",
            ),
            (
                "animation.timeline_step_forward_10_frames",
                "jump_forward_10_frames",
                45,
                "{SHFT:UP*DN}",
            ),
            (
                "animation.timeline_step_backward_10_frames",
                "jump_backward_10_frames",
                46,
                "{SHFT:DOWN*DN}",
            ),
            (
                "animation.timeline_go_to_take_start",
                "jump_to_take_start",
                47,
                "{SHFT:LEFT*DN}",
            ),
            (
                "animation.timeline_go_to_take_end",
                "jump_to_take_end",
                48,
                "{SHFT:RGHT*DN}",
            ),
            (
                "animation.timeline_step_forward_fps",
                "jump_forward_transport_second",
                49,
                "{CTRL:UP*DN}",
            ),
            (
                "animation.timeline_step_backward_fps",
                "jump_backward_transport_second",
                50,
                "{CTRL:DOWN*DN}",
            ),
            (
                "animation.timeline_next_marker",
                "jump_to_next_marker",
                51,
                "{CTRL:RGHT*DN}",
            ),
            (
                "animation.timeline_previous_marker",
                "jump_to_previous_marker",
                52,
                "{CTRL:LEFT*DN}",
            ),
            (
                "animation.timeline_add_local_marker",
                "add_local_marker",
                53,
                "{CTRL:M*DN}",
            ),
        )
        for feature_id, entrypoint, slot, shortcut in timeline_features:
            feature = FEATURE_BY_ID[feature_id]
            self.assertTrue(feature.uses_native)
            self.assertEqual("command", feature.kind)
            self.assertEqual(entrypoint, feature.entrypoint)
            self.assertEqual(slot, feature.action_slot)
            self.assertEqual(shortcut, feature.default_shortcut)
            expected_files = {
                "animation.timeline_go_to_next_take": (
                    "Tasks/GoToNextTake.py",
                ),
                "animation.timeline_go_to_previous_take": (
                    "Tasks/GoToPreviousTake.py",
                ),
            }.get(feature_id, ())
            self.assertEqual(expected_files, feature.files)
            self.assertEqual(
                ("mobu_tools_manager/features/timeline_navigation.py",),
                feature.implementation_files,
            )
        alt_range = FEATURE_BY_ID["animation.timeline_toggle_alt_range"]
        self.assertTrue(alt_range.uses_native)
        self.assertEqual("command", alt_range.kind)
        self.assertEqual("start", alt_range.entrypoint)
        self.assertEqual("stop", alt_range.stop_entrypoint)
        self.assertTrue(alt_range.resident)
        self.assertEqual("execute", alt_range.run_resource_method)
        self.assertEqual((), alt_range.files)
        self.assertEqual(
            ("take", "undo", "evaluation", "ui"),
            alt_range.context_requirements,
        )
        self.assertEqual(
            (
                "mobu_tools_manager/features/timeline_alt_range.py",
                "mobu_tools_manager/runtime.py",
            ),
            alt_range.implementation_files,
        )
        timeline_hotkeys = FEATURE_BY_ID["input.timeline_navigation_hotkeys"]
        self.assertEqual("service", timeline_hotkeys.kind)
        self.assertTrue(timeline_hotkeys.resident)
        self.assertEqual("start", timeline_hotkeys.entrypoint)
        self.assertEqual("stop", timeline_hotkeys.stop_entrypoint)
        self.assertTrue(timeline_hotkeys.uses_native)
        self.assertIn(
            "mobu_tools_manager/runtime.py",
            timeline_hotkeys.implementation_files,
        )
        save_templates = FEATURE_BY_ID["ui.save_options_templates"]
        self.assertEqual("service", save_templates.kind)
        self.assertTrue(save_templates.resident)
        self.assertEqual("startup", save_templates.warmup)
        self.assertEqual("start", save_templates.entrypoint)
        self.assertEqual("stop", save_templates.stop_entrypoint)
        self.assertTrue(save_templates.uses_native)
        self.assertEqual((), save_templates.files)
        self.assertEqual(
            (
                "mobu_tools_manager/features/save_options_templates.py",
            ),
            save_templates.implementation_files,
        )
        save_templates_path = os.path.join(
            SCRIPTS_ROOT,
            "mobu_tools_manager",
            "features",
            "save_options_templates.py",
        )
        with open(
            save_templates_path,
            "r",
            encoding="utf-8-sig",
        ) as stream:
            save_templates_source = stream.read()
        self.assertIn(
            'menu_manager.InsertLast("File", PATH_SAVE_MENU_NAME)',
            save_templates_source,
        )
        self.assertIn(
            "item = menu_manager.InsertAfter(",
            save_templates_source,
        )
        save_templates_tree = ast.parse(
            save_templates_source,
            save_templates_path,
        )
        unsafe_file_menu_insertions = [
            node
            for node in ast.walk(save_templates_tree)
            if isinstance(node, ast.Call)
            and isinstance(node.func, ast.Attribute)
            and node.func.attr
            in ("InsertFirst", "InsertLast", "InsertBefore", "InsertAfter")
            and isinstance(node.func.value, ast.Name)
            and node.func.value.id == "file_menu"
        ]
        self.assertEqual([], unsafe_file_menu_insertions)
        keying_hotkeys = FEATURE_BY_ID["input.character_keying_hotkeys"]
        self.assertTrue(keying_hotkeys.resident)
        self.assertTrue(keying_hotkeys.uses_native)
        self.assertEqual("start", keying_hotkeys.entrypoint)
        self.assertEqual("stop", keying_hotkeys.stop_entrypoint)
        self.assertEqual((), keying_hotkeys.files)
        marker_labels = FEATURE_BY_ID["animation.timeline_marker_labels"]
        self.assertEqual("service", marker_labels.kind)
        self.assertTrue(marker_labels.resident)
        self.assertTrue(marker_labels.default_enabled)
        self.assertEqual("startup", marker_labels.warmup)
        self.assertEqual("start", marker_labels.entrypoint)
        self.assertEqual("stop", marker_labels.stop_entrypoint)
        self.assertTrue(marker_labels.uses_native)
        self.assertEqual((), marker_labels.files)
        self.assertIn(
            "mobu_tools_manager/features/timeline_marker_labels.py",
            marker_labels.implementation_files,
        )
        bridge = FEATURE_BY_ID["developer.codex_bridge"]
        self.assertEqual("service", bridge.kind)
        self.assertFalse(bridge.resident)
        self.assertEqual("start", bridge.entrypoint)
        self.assertEqual("stop", bridge.stop_entrypoint)
        self.assertIsNone(bridge.run_resource_method)
        self.assertEqual("never", bridge.warmup)
        self.assertTrue(bridge.uses_native)
        self.assertEqual(
            "mobu_tools_manager.features.codex_bridge",
            bridge.module,
        )
        self.assertIn(
            "mobu_tools_manager/features/codex_bridge.py",
            bridge.implementation_files,
        )
        quick_favorites = FEATURE_BY_ID["ui.quick_favorites"]
        self.assertTrue(quick_favorites.uses_native)
        self.assertEqual("tool", quick_favorites.kind)
        self.assertEqual("show", quick_favorites.entrypoint)
        self.assertEqual("close", quick_favorites.stop_entrypoint)
        self.assertEqual(37, quick_favorites.action_slot)
        self.assertEqual(
            ("custom/QuickFavoritesMenu.py",),
            quick_favorites.files,
        )
        self.assertIn(
            "mobu_tools_manager/features/quick_favorites.py",
            quick_favorites.implementation_files,
        )
        deselect = FEATURE_BY_ID["selection.deselect_all"]
        self.assertTrue(deselect.uses_native)
        self.assertEqual("service", deselect.kind)
        self.assertEqual("start", deselect.entrypoint)
        self.assertEqual("stop", deselect.stop_entrypoint)
        self.assertEqual(54, deselect.action_slot)
        self.assertEqual(("custom/DeselectAll.py",), deselect.files)
        self.assertEqual("{NONE:A*DN}", deselect.default_shortcut)
        self.assertTrue(deselect.resident)
        self.assertEqual(
            ("ui", "input", "selection", "fcurves", "evaluation", "undo"),
            deselect.context_requirements,
        )
        self.assertEqual(
            (
                "mobu_tools_manager/features/deselect_all.py",
                "custom/DeselectAll.py",
            ),
            deselect.implementation_files,
        )
        add_key = FEATURE_BY_ID["fcurves.add_key"]
        self.assertTrue(add_key.uses_native)
        self.assertEqual("command", add_key.kind)
        self.assertEqual("execute", add_key.entrypoint)
        self.assertIsNone(add_key.action_slot)
        self.assertEqual((), add_key.files)
        self.assertEqual(
            ("fcurves", "evaluation", "undo"),
            add_key.context_requirements,
        )
        self.assertIn(
            "mobu_tools_manager/fcurves/add_key.py",
            add_key.implementation_files,
        )
        sync_loop = FEATURE_BY_ID["fcurves.sync_loop_tangents"]
        self.assertTrue(sync_loop.uses_native)
        self.assertEqual("command", sync_loop.kind)
        self.assertEqual("execute", sync_loop.entrypoint)
        self.assertIsNone(sync_loop.action_slot)
        self.assertEqual((), sync_loop.files)
        self.assertEqual(
            ("fcurves", "evaluation", "undo"),
            sync_loop.context_requirements,
        )
        self.assertIn(
            "mobu_tools_manager/fcurves/loop.py",
            sync_loop.implementation_files,
        )
        reference_mode = FEATURE_BY_ID["viewer.toggle_global_local_reference"]
        self.assertTrue(reference_mode.uses_native)
        self.assertEqual("service", reference_mode.kind)
        self.assertTrue(reference_mode.resident)
        self.assertEqual("start", reference_mode.entrypoint)
        self.assertEqual("stop", reference_mode.stop_entrypoint)
        self.assertIsNone(reference_mode.action_slot)
        self.assertEqual("X", reference_mode.default_shortcut)
        self.assertEqual(("ui",), reference_mode.context_requirements)
        self.assertEqual(
            ("mobu_tools_manager/features/reference_mode.py",),
            reference_mode.implementation_files,
        )
        display_menu = FEATURE_BY_ID["viewer.display_mode_menu"]
        self.assertTrue(display_menu.uses_native)
        self.assertEqual("service", display_menu.kind)
        self.assertTrue(display_menu.resident)
        self.assertEqual("start", display_menu.entrypoint)
        self.assertEqual("stop", display_menu.stop_entrypoint)
        self.assertFalse(display_menu.default_enabled)
        self.assertIsNone(display_menu.action_slot)
        self.assertEqual("Z", display_menu.default_shortcut)
        self.assertEqual(("ui", "input"), display_menu.context_requirements)
        self.assertEqual(
            (
                "mobu_tools_manager/features/viewer_display_menu.py",
                "mobu_tools_manager/runtime.py",
            ),
            display_menu.implementation_files,
        )
        playback_mode = FEATURE_BY_ID["animation.playback_frame_mode_menu"]
        self.assertTrue(playback_mode.uses_native)
        self.assertEqual("service", playback_mode.kind)
        self.assertTrue(playback_mode.resident)
        self.assertEqual("start", playback_mode.entrypoint)
        self.assertEqual("stop", playback_mode.stop_entrypoint)
        self.assertIsNone(playback_mode.action_slot)
        self.assertEqual("`", playback_mode.default_shortcut)
        self.assertEqual(("ui", "input"), playback_mode.context_requirements)
        self.assertEqual(
            (
                "mobu_tools_manager/features/playback_frame_mode.py",
                "mobu_tools_manager/runtime.py",
            ),
            playback_mode.implementation_files,
        )
        flatten = FEATURE_BY_ID["fcurves.flatten_keys"]
        self.assertTrue(flatten.uses_native)
        self.assertEqual("command", flatten.kind)
        self.assertEqual("start", flatten.entrypoint)
        self.assertEqual("stop", flatten.stop_entrypoint)
        self.assertTrue(flatten.resident)
        self.assertEqual("execute", flatten.run_resource_method)
        self.assertIsNone(flatten.action_slot)
        self.assertEqual("Shift+V", flatten.default_shortcut)
        self.assertEqual((), flatten.files)
        self.assertEqual(
            ("fcurves", "ui", "input", "evaluation", "undo"),
            flatten.context_requirements,
        )
        self.assertIn(
            "mobu_tools_manager/fcurves/flatten.py",
            flatten.implementation_files,
        )
        warp = FEATURE_BY_ID["fcurves.warp_curve"]
        self.assertTrue(warp.uses_native)
        self.assertEqual("tool", warp.kind)
        self.assertEqual("start", warp.entrypoint)
        self.assertEqual("stop", warp.stop_entrypoint)
        self.assertTrue(warp.resident)
        self.assertEqual("execute", warp.run_resource_method)
        self.assertIsNone(warp.action_slot)
        self.assertEqual("Shift+W", warp.default_shortcut)
        self.assertEqual((), warp.files)
        self.assertEqual(
            ("fcurves", "ui", "input", "evaluation", "undo"),
            warp.context_requirements,
        )
        self.assertIn(
            "mobu_tools_manager/fcurves/warp_curve.py",
            warp.implementation_files,
        )
        self.assertIn(
            "mobu_tools_manager/fcurves/warp_math.py",
            warp.implementation_files,
        )
        contact = FEATURE_BY_ID["fcurves.contact_lock"]
        self.assertTrue(contact.uses_native)
        self.assertEqual("command", contact.kind)
        self.assertEqual("execute", contact.entrypoint)
        self.assertIsNone(contact.action_slot)
        self.assertEqual((), contact.files)
        self.assertIn(
            "mobu_tools_manager/fcurves/contact_lock.py",
            contact.implementation_files,
        )
        self.assertIn(
            "mobu_tools_manager/fcurves/contact_lock_interaction.py",
            contact.implementation_files,
        )
        knee_pop = FEATURE_BY_ID["fcurves.knee_pop_soften"]
        self.assertTrue(knee_pop.uses_native)
        self.assertEqual("command", knee_pop.kind)
        self.assertEqual("execute", knee_pop.entrypoint)
        self.assertIsNone(knee_pop.action_slot)
        self.assertEqual((), knee_pop.files)
        self.assertIn(
            "mobu_tools_manager/fcurves/knee_pop.py",
            knee_pop.implementation_files,
        )
        self.assertIn(
            "mobu_tools_manager/fcurves/knee_pop_interaction.py",
            knee_pop.implementation_files,
        )
        limb_sculpt = FEATURE_BY_ID["fcurves.limb_pop_sculpt"]
        self.assertTrue(limb_sculpt.uses_native)
        self.assertEqual("command", limb_sculpt.kind)
        self.assertEqual("execute", limb_sculpt.entrypoint)
        self.assertEqual(57, limb_sculpt.action_slot)
        self.assertEqual("", limb_sculpt.default_shortcut)
        self.assertEqual((), limb_sculpt.files)
        self.assertIn(
            "mobu_tools_manager/fcurves/limb_pop_sculpt.py",
            limb_sculpt.implementation_files,
        )
        self.assertIn(
            "mobu_tools_manager/fcurves/limb_pop_sculpt_interaction.py",
            limb_sculpt.implementation_files,
        )
        feather = FEATURE_BY_ID["fcurves.feather_neighbors"]
        self.assertTrue(feather.uses_native)
        self.assertEqual("command", feather.kind)
        self.assertEqual("execute", feather.entrypoint)
        self.assertIsNone(feather.action_slot)
        self.assertIn(
            "mobu_tools_manager/fcurves/feather.py",
            feather.implementation_files,
        )
        smooth_keys = FEATURE_BY_ID["fcurves.smooth_keys"]
        self.assertTrue(smooth_keys.uses_native)
        self.assertEqual("command", smooth_keys.kind)
        self.assertEqual("execute", smooth_keys.entrypoint)
        self.assertIsNone(smooth_keys.action_slot)
        self.assertEqual("", smooth_keys.default_shortcut)
        self.assertIn(
            "mobu_tools_manager/fcurves/smooth_keys.py",
            smooth_keys.implementation_files,
        )
        self.assertIn(
            "mobu_tools_manager/fcurves/smooth_keys_interaction.py",
            smooth_keys.implementation_files,
        )
        brush = FEATURE_BY_ID["fcurves.smooth_brush"]
        self.assertTrue(brush.uses_native)
        self.assertEqual("tool", brush.kind)
        self.assertEqual("show", brush.entrypoint)
        self.assertEqual("close", brush.stop_entrypoint)
        self.assertIsNone(brush.action_slot)
        self.assertIn(
            "mobu_tools_manager/fcurves/brush.py",
            brush.implementation_files,
        )
        grab_brush = FEATURE_BY_ID["fcurves.grab_brush"]
        self.assertTrue(grab_brush.uses_native)
        self.assertEqual("tool", grab_brush.kind)
        self.assertEqual("show", grab_brush.entrypoint)
        self.assertEqual("close", grab_brush.stop_entrypoint)
        self.assertIsNone(grab_brush.action_slot)
        self.assertIn(
            "mobu_tools_manager/fcurves/grab_brush.py",
            grab_brush.implementation_files,
        )
        mp_smooth = FEATURE_BY_ID["viewer.motion_path_smooth_brush"]
        self.assertTrue(mp_smooth.uses_native)
        self.assertEqual("Transform", mp_smooth.category)
        self.assertEqual("tool", mp_smooth.kind)
        self.assertEqual("show", mp_smooth.entrypoint)
        self.assertEqual("close", mp_smooth.stop_entrypoint)
        self.assertIsNone(mp_smooth.action_slot)
        self.assertIn(
            "mobu_tools_manager/motion_path/smooth_brush.py",
            mp_smooth.implementation_files,
        )
        mp_grab = FEATURE_BY_ID["viewer.motion_path_grab_brush"]
        self.assertTrue(mp_grab.uses_native)
        self.assertEqual("Transform", mp_grab.category)
        self.assertEqual("tool", mp_grab.kind)
        self.assertEqual("show", mp_grab.entrypoint)
        self.assertEqual("close", mp_grab.stop_entrypoint)
        self.assertIsNone(mp_grab.action_slot)
        self.assertIn(
            "mobu_tools_manager/motion_path/grab_brush.py",
            mp_grab.implementation_files,
        )
        foot_pin = FEATURE_BY_ID["viewer.foot_pin"]
        self.assertTrue(foot_pin.uses_native)
        self.assertEqual("Transform", foot_pin.category)
        self.assertEqual("tool", foot_pin.kind)
        self.assertEqual("show", foot_pin.entrypoint)
        self.assertEqual("close", foot_pin.stop_entrypoint)
        self.assertIsNone(foot_pin.action_slot)
        self.assertIn(
            "mobu_tools_manager/motion_path/foot_pin.py",
            foot_pin.implementation_files,
        )
        self.assertIn(
            "mobu_tools_manager/motion_path/foot_pin_math.py",
            foot_pin.implementation_files,
        )
        rot_path = FEATURE_BY_ID["viewer.rotation_motion_path"]
        self.assertTrue(rot_path.uses_native)
        self.assertEqual("Transform", rot_path.category)
        self.assertEqual("tool", rot_path.kind)
        self.assertEqual("show", rot_path.entrypoint)
        self.assertEqual("close", rot_path.stop_entrypoint)
        self.assertEqual(58, rot_path.action_slot)
        self.assertIn(
            "mobu_tools_manager/rotation_path/controller.py",
            rot_path.implementation_files,
        )
        self.assertIn(
            "mobu_tools_manager/rotation_path/math_ops.py",
            rot_path.implementation_files,
        )
        mp_time_offset = FEATURE_BY_ID["viewer.motion_path_time_offset"]
        self.assertTrue(mp_time_offset.uses_native)
        self.assertEqual("Transform", mp_time_offset.category)
        self.assertEqual("tool", mp_time_offset.kind)
        self.assertTrue(mp_time_offset.resident)
        self.assertEqual("start", mp_time_offset.entrypoint)
        self.assertEqual("stop", mp_time_offset.stop_entrypoint)
        self.assertEqual("execute", mp_time_offset.run_resource_method)
        self.assertEqual("Shift+M", mp_time_offset.default_shortcut)
        self.assertIsNone(mp_time_offset.action_slot)
        self.assertIn(
            "mobu_tools_manager/motion_paths/controller.py",
            mp_time_offset.implementation_files,
        )
        self.assertIn(
            "mobu_tools_manager/motion_paths/timing_math.py",
            mp_time_offset.implementation_files,
        )
        legacy_move_path = os.path.join(
            SCRIPTS_ROOT,
            "custom",
            "MoveSelectedAlongCameraView.py",
        )
        with open(legacy_move_path, "r", encoding="utf-8-sig") as stream:
            legacy_move_source = stream.read()
        self.assertNotIn("SLOW_MULTIPLIER", legacy_move_source)
        self.assertNotIn("FAST_MULTIPLIER", legacy_move_source)

    def test_action_slots_are_unique(self):
        slots = [
            feature.action_slot
            for feature in FEATURES
            if feature.action_slot is not None
        ]
        self.assertEqual(len(slots), len(set(slots)))
        self.assertNotIn(2, slots)
        self.assertNotIn(9, slots)

    def test_declared_primary_entrypoints_exist(self):
        for feature in FEATURES:
            if not feature.entrypoint or feature.reexec:
                continue
            path = os.path.join(SCRIPTS_ROOT, *feature.primary.split("/"))
            with open(path, "r", encoding="utf-8-sig") as stream:
                tree = ast.parse(stream.read(), path)
            functions = set(
                node.name
                for node in ast.walk(tree)
                if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
            )
            self.assertIn(
                feature.entrypoint,
                functions,
                "%s: %s" % (feature.id, feature.entrypoint),
            )

    def test_action_script_uses_wrappers_and_preserves_unmanaged(self):
        path = os.path.join(SCRIPTS_ROOT, "ActionScript.txt")
        with open(path, "r", encoding="utf-8-sig") as stream:
            text = stream.read()
        for feature in FEATURES:
            if feature.action_slot is None:
                continue
            filename = "Script%02d.py" % feature.action_slot
            self.assertIn(
                "Script%s = mobu_tools_manager\\generated_actions\\%s"
                % (feature.action_slot, filename),
                text,
            )
        self.assertIn("Script2 = ", text)
        self.assertIn(
            "Script7 = mobu_tools_manager\\generated_actions\\Script07.py",
            text,
        )
        self.assertIn(
            "Script8 = mobu_tools_manager\\generated_actions\\Script08.py",
            text,
        )
        self.assertIn("Script9 = ", text)

        launchers = (
            (
                "GoToNextTake.py",
                "animation.timeline_go_to_next_take",
            ),
            (
                "GoToPreviousTake.py",
                "animation.timeline_go_to_previous_take",
            ),
        )
        for filename, feature_id in launchers:
            path = os.path.join(SCRIPTS_ROOT, "Tasks", filename)
            with open(path, "r", encoding="utf-8-sig") as stream:
                self.assertIn('dispatch("%s")' % feature_id, stream.read())


if __name__ == "__main__":
    unittest.main()
