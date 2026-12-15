import json
import os
import subprocess
import sys
import tempfile
import unittest
import zipfile

from mobu_tools_manager.bundle import (
    allowed_feature_ids,
    hotkeys_mode,
    is_bundled,
    load_bundle_manifest,
    merge_manifests,
    normalize_manifest,
    toolbar_enabled,
)
from mobu_tools_manager.bundler import (
    build_bundle_zip,
    resolve_bundle_plan,
)
from mobu_tools_manager.catalog import FEATURES
from mobu_tools_manager.features.motion_blender_menu import (
    MotionBlenderMenuController,
)
from mobu_tools_manager.manager import MotionBuilderToolsManager
from mobu_tools_manager.shortcuts import (
    ShortcutConflict,
    action_script_slots,
    detect_resident_shortcut_conflicts,
    ensure_writable_keyboard_profile,
    find_free_action_slot,
    is_managed_action_script_entry,
    keyboard_actions,
    read_text,
)


SCRIPTS_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


class _FakeMenuItem(object):
    def __init__(self, caption, item_id):
        self.Caption = caption
        self.Id = item_id


class _FakeMenu(object):
    def __init__(self, name):
        self.name = name
        self.items = []
        self.callbacks = []

        class _Event(object):
            def Add(_s, cb):
                self.callbacks.append(cb)

            def Remove(_s, cb):
                if cb in self.callbacks:
                    self.callbacks.remove(cb)

        self.OnMenuActivate = _Event()

    def GetItem(self, item_id):
        for item in self.items:
            if item.Id == item_id:
                return item
        return None

    def InsertLast(self, caption, item_id):
        item = _FakeMenuItem(caption, item_id)
        self.items.append(item)
        return item


class _FakeSDK(object):
    def __init__(self, user_config, install_config, profile_name="MotionBuilder"):
        self._user_config = user_config
        self._install_config = install_config
        self._profile_name = profile_name
        self.rescans = []

    def FBSystem(self):
        user_cfg = self._user_config
        install_cfg = self._install_config

        class _Sys(object):
            UserConfigPath = user_cfg
            ConfigPath = install_cfg

        return _Sys()

    def FBActionManager(self):
        profile = self._profile_name
        rescans = self.rescans

        class _Act(object):
            CurrentInteractionMode = profile

            def RescanPythonShortcuts(self):
                rescans.append("action_script")

            def RescanCurrentInteractionModeShortcuts(self):
                rescans.append("keyboard")

        return _Act()


class BundleManifestAndIsolationTests(unittest.TestCase):
    def test_manifest_absent_preserves_full_catalog(self):
        with tempfile.TemporaryDirectory() as tmp:
            self.assertIsNone(load_bundle_manifest(tmp))
            self.assertFalse(is_bundled(None, tmp))
            self.assertIsNone(allowed_feature_ids(None, tmp))
            self.assertTrue(toolbar_enabled("story", None, tmp))
            self.assertTrue(toolbar_enabled("viewer", None, tmp))
            self.assertTrue(toolbar_enabled("fcurves", None, tmp))
            self.assertEqual("enabled", hotkeys_mode(None, tmp))

    def test_manifest_filtering_and_dynamic_topbar_menu(self):
        manifest = normalize_manifest(
            {
                "bundle_name": "FootPinOnly",
                "bundle_version": "1.2.0",
                "menu_title": "Custom Tools",
                "features": [
                    "viewer.foot_pin",
                    "fcurves.contact_lock",
                    "ui.motion_blender_topbar_menu",
                ],
                "toolbars": {"story": False, "viewer": False, "fcurves": False},
            }
        )
        mgr = MotionBuilderToolsManager(
            scripts_root=SCRIPTS_ROOT, bundle_manifest=manifest
        )
        ids = [f.id for f in mgr.catalog_features()]
        self.assertEqual(
            [
                "viewer.foot_pin",
                "fcurves.contact_lock",
                "ui.motion_blender_topbar_menu",
            ],
            ids,
        )
        self.assertTrue(mgr.has_feature("viewer.foot_pin"))
        self.assertFalse(mgr.has_feature("developer.codex_bridge"))
        self.assertFalse(mgr.has_feature("transform.move_camera_plane"))

        # Verify MotionBlenderMenuController builds dynamic bundle menu items only
        menu = _FakeMenu("Custom Tools")
        dispatched = []
        mgr.dispatch = lambda fid, **kw: dispatched.append(fid)
        controller = MotionBlenderMenuController(mgr)
        self.assertEqual("Custom Tools", controller._menu_name())
        controller._ensure_menu_items(menu)
        captions = [item.Caption for item in menu.items]
        self.assertIn("3D Foot Pin", captions)
        self.assertIn("Stabilize Contacts (Foot Lock)", captions)
        self.assertIn("MotionBuilder Tools Manager", captions)
        self.assertNotIn("Start / Stop Codex Bridge", captions)
        self.assertNotIn("Fast Render (Active Take)", captions)

        # Clicking the dynamic Foot Pin item dispatches viewer.foot_pin
        foot_item = [i for i in menu.items if i.Caption == "3D Foot Pin"][0]
        controller._on_menu_activate(None, foot_item)
        self.assertEqual(["viewer.foot_pin"], dispatched)

    def test_foreign_action_script_slots_never_overwritten_or_cleared(self):
        with tempfile.TemporaryDirectory() as tmp:
            user_cfg = os.path.join(tmp, "user_config")
            install_cfg = os.path.join(tmp, "install_config")
            scripts_dir = os.path.join(user_cfg, "Scripts")
            kb_dir = os.path.join(user_cfg, "Keyboard")
            os.makedirs(scripts_dir, exist_ok=True)
            os.makedirs(kb_dir, exist_ok=True)

            # Recipient ALREADY uses Script10 (same slot as transform.reset_translation!)
            action_script_path = os.path.join(scripts_dir, "ActionScript.txt")
            with open(action_script_path, "w", encoding="utf-8") as stream:
                stream.write(
                    "[ScriptFiles]\n"
                    "Script10 = C:\\Studio\\Tools\\StudioRigTool.py\n"
                    "Script11 = \n"
                    "Script12 = \n"
                )
            kb_path = os.path.join(kb_dir, "MotionBuilder.txt")
            with open(kb_path, "w", encoding="utf-8") as stream:
                stream.write(
                    "[Config]\nName = MotionBuilder\n[Actions]\n"
                    "action.global.script10 = {CTRL:J*DN}\n"
                    "action.global.script11 = \n"
                    "action.global.script12 = \n"
                )

            manifest = normalize_manifest(
                {
                    "bundle_name": "ResetPack",
                    "features": ["transform.reset_translation"],
                }
            )
            fake_sdk = _FakeSDK(user_cfg, install_cfg, "MotionBuilder")
            mgr = MotionBuilderToolsManager(
                scripts_root=scripts_dir, bundle_manifest=manifest
            )
            mgr._sdk = lambda: fake_sdk
            mgr._initialize_paths()
            mgr._import_first_run_state()

            # 1. Manager must NOT treat foreign Script10 as owned or read its shortcut
            feature = mgr.feature("transform.reset_translation")
            self.assertFalse(mgr._owns_action_slot(feature))
            self.assertEqual("", mgr.binding("transform.reset_translation"))
            self.assertIn(
                "Studio Rig Tool",
                mgr.shortcut_action_label("action.global.script10"),
            )

            # 2. Disabling/enabling our feature MUST NOT clear recipient's Script10 binding!
            mgr.disable("transform.reset_translation")
            kb_after = keyboard_actions(read_text(kb_path))
            self.assertEqual(
                "{CTRL:J*DN}", kb_after["action.global.script10"]["value"]
            )

            # 3. Editing shortcut must block conflict with foreign {CTRL:J*DN}
            with self.assertRaises(ShortcutConflict):
                mgr.edit_shortcut(
                    "transform.reset_translation", "{CTRL:J*DN}", False
                )

            # 4. Assigning a non-conflicting shortcut allocates FREE slot 11 without touching Script10!
            mgr.edit_shortcut(
                "transform.reset_translation", "{ALT:K*DN}", False
            )
            slots = action_script_slots(read_text(action_script_path))
            self.assertEqual(
                r"C:\Studio\Tools\StudioRigTool.py", slots[10]
            )
            self.assertTrue(
                is_managed_action_script_entry(
                    scripts_dir,
                    slots[11],
                    feature_id="transform.reset_translation",
                )
            )
            kb_final = keyboard_actions(read_text(kb_path))
            self.assertEqual(
                "{CTRL:J*DN}", kb_final["action.global.script10"]["value"]
            )
            self.assertEqual(
                "{ALT:K*DN}", kb_final["action.global.script11"]["value"]
            )

    def test_readonly_install_keyboard_profile_copied_to_user_config_before_edit(self):
        with tempfile.TemporaryDirectory() as tmp:
            user_cfg = os.path.join(tmp, "user_config")
            install_cfg = os.path.join(tmp, "program_files_config")
            install_kb_dir = os.path.join(install_cfg, "Keyboard")
            os.makedirs(user_cfg, exist_ok=True)
            os.makedirs(install_kb_dir, exist_ok=True)

            install_kb = os.path.join(install_kb_dir, "MotionBuilder.txt")
            with open(install_kb, "w", encoding="utf-8") as stream:
                stream.write("[Config]\nName = MotionBuilder\n[Actions]\n")

            writable = ensure_writable_keyboard_profile(install_kb, user_cfg)
            expected = os.path.join(user_cfg, "Keyboard", "MotionBuilder.txt")
            self.assertEqual(os.path.abspath(expected), os.path.abspath(writable))
            self.assertTrue(os.path.isfile(expected))

    def test_resident_hotkey_conflict_detection_and_safe_mode(self):
        with tempfile.TemporaryDirectory() as tmp:
            user_cfg = os.path.join(tmp, "user_config")
            install_cfg = os.path.join(tmp, "install_config")
            scripts_dir = os.path.join(user_cfg, "Scripts")
            kb_dir = os.path.join(user_cfg, "Keyboard")
            os.makedirs(scripts_dir, exist_ok=True)
            os.makedirs(kb_dir, exist_ok=True)

            with open(
                os.path.join(scripts_dir, "ActionScript.txt"),
                "w",
                encoding="utf-8",
            ) as stream:
                stream.write("[ScriptFiles]\nScript12 = MyMirrorPose.py\n")

            kb_path = os.path.join(kb_dir, "MotionBuilder.txt")
            with open(kb_path, "w", encoding="utf-8") as stream:
                stream.write(
                    "[Config]\nName = MotionBuilder\n[Actions]\n"
                    "action.global.script12 = {SHFT:M*DN}\n"
                )

            conflicts = detect_resident_shortcut_conflicts(
                read_text(kb_path),
                {"viewer.motion_path_time_offset": ("{SHFT:M*DN}",)},
                action_script_text=read_text(
                    os.path.join(scripts_dir, "ActionScript.txt")
                ),
                scripts_root=scripts_dir,
            )
            self.assertEqual(1, len(conflicts))
            self.assertEqual("MyMirrorPose.py", conflicts[0]["actions"][0]["script"])

            # In safe mode, first-run disables the conflicting resident hotkey
            manifest = normalize_manifest(
                {
                    "bundle_name": "TimeOffsetPack",
                    "hotkeys_mode": "safe",
                    "features": [
                        "viewer.motion_path_time_offset",
                        "viewer.foot_pin",
                    ],
                }
            )
            fake_sdk = _FakeSDK(user_cfg, install_cfg, "MotionBuilder")
            mgr = MotionBuilderToolsManager(
                scripts_root=scripts_dir, bundle_manifest=manifest
            )
            mgr._sdk = lambda: fake_sdk
            mgr._initialize_paths()
            mgr._import_first_run_state()

            self.assertFalse(mgr.is_enabled("viewer.motion_path_time_offset"))
            self.assertTrue(mgr.is_enabled("viewer.foot_pin"))
            status = mgr.feature_status("viewer.motion_path_time_offset")
            self.assertEqual(1, len(status["hotkey_conflicts"]))


class BundleBuilderAndInstallerTests(unittest.TestCase):
    def test_bundler_builds_minimal_interactive_and_legacy_packs(self):
        with tempfile.TemporaryDirectory() as tmp:
            # 1. Minimal native command (Export FBX) — should NOT drag motion_path/rotation_path/fcurves
            zip_min = os.path.join(tmp, "ExportOnly.zip")
            res_min = build_bundle_zip(
                SCRIPTS_ROOT,
                ["scene.export_fbx"],
                zip_min,
                bundle_name="ExportOnly",
            )
            self.assertTrue(os.path.isfile(zip_min))
            self.assertFalse(
                any(p.startswith("mobu_tools_manager/motion_path/") for p in res_min["files"])
            )
            self.assertFalse(
                any(p.startswith("mobu_tools_manager/rotation_path/") for p in res_min["files"])
            )
            self.assertTrue(res_min["manifest"]["toolbars"]["viewer"])
            self.assertFalse(res_min["manifest"]["toolbars"]["story"])
            self.assertIn("2026", res_min["compatibility"]["supported_mb_versions"])

            # 2. Complex interactive pack (Foot Pin + Contact Lock) — pulls motion_path + fcurves + icons
            zip_complex = os.path.join(tmp, "FootGrounding.zip")
            res_complex = build_bundle_zip(
                SCRIPTS_ROOT,
                ["viewer.foot_pin", "fcurves.contact_lock"],
                zip_complex,
                bundle_name="FootGrounding",
            )
            self.assertTrue(os.path.isfile(zip_complex))
            self.assertIn(
                "mobu_tools_manager/motion_path/foot_pin.py",
                res_complex["files"],
            )
            self.assertIn(
                "mobu_tools_manager/fcurves/contact_lock.py",
                res_complex["files"],
            )
            self.assertIn(
                "mobu_tools_manager/interactions/cursor_overlay.py",
                res_complex["files"],
            )
            self.assertIn("custom/icons/2arrow.png", res_complex["asset_files"])
            self.assertIn("custom/icons/4arrow.png", res_complex["asset_files"])

            # 2b. Transform feature pulls HIK helper
            plan_move = resolve_bundle_plan(
                SCRIPTS_ROOT, ["transform.move_camera_plane"]
            )
            self.assertIn(
                "mobu_tools_manager/object_transforms/hik.py",
                plan_move["files"],
            )

            # 3. Legacy feature (Rename Selected) — pulls custom/RenameSelected.py
            zip_legacy = os.path.join(tmp, "RenamePack.zip")
            res_legacy = build_bundle_zip(
                SCRIPTS_ROOT,
                ["objects.rename_selected"],
                zip_legacy,
                bundle_name="RenamePack",
            )
            self.assertIn("custom/RenameSelected.py", res_legacy["legacy_files"])

    def test_installer_multiversion_install_merge_and_uninstall_preserve_foreign_files(self):
        with tempfile.TemporaryDirectory() as tmp:
            zip_a = os.path.join(tmp, "PackA.zip")
            zip_b = os.path.join(tmp, "PackB.zip")
            build_bundle_zip(
                SCRIPTS_ROOT,
                ["story.insert_current_take"],
                zip_a,
                bundle_name="PackA",
            )
            build_bundle_zip(
                SCRIPTS_ROOT,
                ["scene.export_fbx"],
                zip_b,
                bundle_name="PackB",
            )

            # Simulate recipient with two MB versions + existing foreign scripts & ActionScript.txt
            mb2024_cfg = os.path.join(tmp, "Documents", "MB", "2024-x64", "config")
            mb2026_cfg = os.path.join(tmp, "Documents", "MB", "2026-x64", "config")
            for cfg in (mb2024_cfg, mb2026_cfg):
                os.makedirs(os.path.join(cfg, "PythonStartup"), exist_ok=True)
                os.makedirs(os.path.join(cfg, "Scripts"), exist_ok=True)
                with open(
                    os.path.join(cfg, "PythonStartup", "999_MyStudioInit.py"),
                    "w",
                    encoding="utf-8",
                ) as stream:
                    stream.write("# user studio startup\n")
                with open(
                    os.path.join(cfg, "Scripts", "ActionScript.txt"),
                    "w",
                    encoding="utf-8",
                ) as stream:
                    stream.write("[ScriptFiles]\nScript1 = MyTool.py\n")

            # Extract & install PackA to both MB 2024 and MB 2026
            ext_a = os.path.join(tmp, "extract_a")
            with zipfile.ZipFile(zip_a, "r") as zf:
                zf.extractall(ext_a)
            proc_a = subprocess.run(
                [
                    sys.executable,
                    os.path.join(ext_a, "install_bundle.py"),
                    "--target",
                    mb2024_cfg,
                    "--target",
                    mb2026_cfg,
                    "--yes",
                ],
                capture_output=True,
                text=True,
                timeout=20,
            )
            self.assertEqual(0, proc_a.returncode, proc_a.stderr)

            # Extract & merge PackB into MB 2026
            ext_b = os.path.join(tmp, "extract_b")
            with zipfile.ZipFile(zip_b, "r") as zf:
                zf.extractall(ext_b)
            proc_b = subprocess.run(
                [
                    sys.executable,
                    os.path.join(ext_b, "install_bundle.py"),
                    "--target",
                    mb2026_cfg,
                    "--mode",
                    "merge",
                    "--yes",
                ],
                capture_output=True,
                text=True,
                timeout=20,
            )
            self.assertEqual(0, proc_b.returncode, proc_b.stderr)

            # Verify merged manifest contains BOTH features and BOTH toolbars
            merged = load_bundle_manifest(
                os.path.join(mb2026_cfg, "Scripts", "mobu_tools_manager")
            )
            self.assertIn("story.insert_current_take", merged["features"])
            self.assertIn("scene.export_fbx", merged["features"])
            self.assertTrue(merged["toolbars"]["story"])
            self.assertTrue(merged["toolbars"]["viewer"])

            # Verify foreign files untouched
            self.assertTrue(
                os.path.isfile(
                    os.path.join(mb2026_cfg, "PythonStartup", "999_MyStudioInit.py")
                )
            )
            self.assertEqual(
                "[ScriptFiles]\nScript1 = MyTool.py\n",
                read_text(
                    os.path.join(mb2026_cfg, "Scripts", "ActionScript.txt")
                ).replace("\r\n", "\n"),
            )

            # Uninstall from MB 2026 — foreign startup & ActionScript must survive intact!
            proc_u = subprocess.run(
                [
                    sys.executable,
                    os.path.join(ext_b, "uninstall_bundle.py"),
                    "--target",
                    mb2026_cfg,
                    "--yes",
                ],
                capture_output=True,
                text=True,
                timeout=20,
            )
            self.assertEqual(0, proc_u.returncode, proc_u.stderr)
            self.assertFalse(
                os.path.isfile(
                    os.path.join(
                        mb2026_cfg,
                        "PythonStartup",
                        "000_MobuToolsManagerBootstrap.py",
                    )
                )
            )
            self.assertTrue(
                os.path.isfile(
                    os.path.join(mb2026_cfg, "PythonStartup", "999_MyStudioInit.py")
                )
            )
            self.assertEqual(
                "[ScriptFiles]\nScript1 = MyTool.py\n",
                read_text(
                    os.path.join(mb2026_cfg, "Scripts", "ActionScript.txt")
                ).replace("\r\n", "\n"),
            )

    def test_merge_manifests_unions_features_and_keeps_stricter_policy(self):
        left = normalize_manifest(
            {
                "bundle_name": "Alpha",
                "min_python": "3.9",
                "supported_mb_versions": ["2023", "2024", "2025", "2026"],
                "hotkeys_mode": "safe",
                "features": ["viewer.foot_pin"],
                "toolbars": {"story": True},
            }
        )
        right = normalize_manifest(
            {
                "bundle_name": "Beta",
                "min_python": "3.11",
                "supported_mb_versions": ["2025", "2026", "2027"],
                "hotkeys_mode": "enabled",
                "features": ["scene.export_fbx"],
                "toolbars": {"viewer": True},
            }
        )
        merged = merge_manifests(left, right)
        self.assertEqual(["viewer.foot_pin", "scene.export_fbx"], merged["features"])
        self.assertTrue(merged["toolbars"]["story"])
        self.assertTrue(merged["toolbars"]["viewer"])
        self.assertEqual("3.11", merged["min_python"])
        self.assertEqual(["2025", "2026"], merged["supported_mb_versions"])
        self.assertEqual("safe", merged["hotkeys_mode"])

    def test_find_free_action_slot_skips_occupied_slots(self):
        text = "[ScriptFiles]\nScript1 = A.py\nScript2 = \nScript3 = B.py\n"
        self.assertEqual(2, find_free_action_slot(text, preferred_slot=1))
        self.assertEqual(2, find_free_action_slot(text))

    def test_friendly_shortcut_parsing_and_quick_favorites_bundle_dispatch(self):
        from mobu_tools_manager.quick_favorites.settings import (
            filter_entries_for_bundle,
        )
        from mobu_tools_manager.shortcuts import normalize_binding

        self.assertEqual("{NONE:Q*DN}", normalize_binding("Q"))
        self.assertEqual("{SHFT:Q*DN}", normalize_binding("Shift+Q"))
        self.assertEqual("{CTSH:F5*DN}", normalize_binding("Ctrl+Shift+F5"))
        self.assertEqual("{ALT:G*DN}", normalize_binding("alt+g"))

        with tempfile.TemporaryDirectory() as tmp:
            user_cfg = os.path.join(tmp, "user_config")
            install_cfg = os.path.join(tmp, "install_config")
            scripts_dir = os.path.join(user_cfg, "Scripts")
            kb_dir = os.path.join(install_cfg, "Keyboard")
            os.makedirs(scripts_dir, exist_ok=True)
            os.makedirs(kb_dir, exist_ok=True)

            # Stock MotionBuilder.txt has Q on activate_soft_release (not a user script)
            with open(
                os.path.join(kb_dir, "MotionBuilder.txt"), "w", encoding="utf-8"
            ) as stream:
                stream.write(
                    "[Config]\nName = MotionBuilder\n[Actions]\n"
                    "action.tool.character.activate_soft_release = {NONE:Q*DN}\n"
                )
            # Stock Maya.txt has Q on pick_mode_object (Select Tool)
            with open(
                os.path.join(kb_dir, "Maya.txt"), "w", encoding="utf-8"
            ) as stream:
                stream.write(
                    "[Config]\nName = Maya\n[Actions]\n"
                    "action.viewer.pick_mode_object = {NONE:Q*DN}\n"
                )

            manifest = normalize_manifest(
                {
                    "bundle_name": "QFPack",
                    "hotkeys_mode": "safe",
                    "features": ["ui.quick_favorites", "viewer.foot_pin"],
                }
            )
            # 1. On MotionBuilder profile, Quick Favorites auto-binds to Q
            mgr = MotionBuilderToolsManager(
                scripts_root=scripts_dir, bundle_manifest=manifest
            )
            mgr._sdk = lambda: _FakeSDK(user_cfg, install_cfg, "MotionBuilder")
            mgr._initialize_paths()
            mgr._import_first_run_state()
            self.assertEqual("{NONE:Q*DN}", mgr.binding("ui.quick_favorites"))
            self.assertEqual(
                "{NONE:Q*DN}", mgr.feature_status("ui.quick_favorites")["binding"]
            )

            # 2. User can reassign shortcut using friendly syntax ("Shift+Q") even without ActionScript.txt
            mgr.edit_shortcut("ui.quick_favorites", "Shift+Q", False)
            self.assertEqual("{SHFT:Q*DN}", mgr.binding("ui.quick_favorites"))

            # 3. Bundle shortcut dispatcher triggers Quick Favorites on matching keypress
            dispatched = []
            mgr.dispatch = lambda fid, **kw: dispatched.append(fid)
            from mobu_tools_manager.runtime import InputRouter

            class _FakeRuntime(object):
                input = InputRouter.__new__(InputRouter)

            mgr.runtime = _FakeRuntime()
            handled = mgr._dispatch_bundle_shortcut(
                {
                    "key": "Q",
                    "shift": True,
                    "control": False,
                    "alt": False,
                }
            )
            self.assertTrue(handled)
            self.assertEqual(["ui.quick_favorites"], dispatched)

            # 4. On Maya profile, safe mode preserves Maya's Q Select Tool and uses Shift+Q
            user_cfg_maya = os.path.join(tmp, "user_maya")
            os.makedirs(os.path.join(user_cfg_maya, "Scripts"), exist_ok=True)
            mgr_maya = MotionBuilderToolsManager(
                scripts_root=os.path.join(user_cfg_maya, "Scripts"),
                bundle_manifest=manifest,
            )
            mgr_maya._sdk = lambda: _FakeSDK(user_cfg_maya, install_cfg, "Maya")
            mgr_maya._initialize_paths()
            mgr_maya._import_first_run_state()
            self.assertEqual("{SHFT:Q*DN}", mgr_maya.binding("ui.quick_favorites"))

            # 5. Quick Favorites menu filters out unbundled features cleanly AND stays contextual
            from mobu_tools_manager.quick_favorites.settings import (
                CONTEXT_FCURVES,
                DEFAULT_CONTEXTS,
            )

            fcurves_default_targets = {
                e.get("target") for e in DEFAULT_CONTEXTS[CONTEXT_FCURVES]
            }
            self.assertNotIn("viewer.foot_pin", fcurves_default_targets)
            self.assertNotIn("viewer.rotation_motion_path", fcurves_default_targets)
            self.assertNotIn("viewer.motion_path_brush", fcurves_default_targets)

            raw_entries = [
                {"kind": "feature", "label": "Missing", "target": "fcurves.warp_curve"},
                {"kind": "separator"},
                {"kind": "feature", "label": "3D Foot Pin", "target": "viewer.foot_pin"},
                {"kind": "separator"},
            ]
            filtered = filter_entries_for_bundle(
                mgr, raw_entries, context_name="viewer"
            )
            self.assertEqual(1, len(filtered))
            self.assertEqual("viewer.foot_pin", filtered[0]["target"])

            # In FCurves context, a viewer-only bundle must NOT leak viewer.foot_pin into FCurves!
            fcurves_filtered = filter_entries_for_bundle(
                mgr,
                [{"kind": "feature", "label": "Missing", "target": "fcurves.warp_curve"}],
                context_name=CONTEXT_FCURVES,
            )
            self.assertEqual((), fcurves_filtered)

            # 6. Full mode (bundle_manifest=None) also dispatches Quick Favorites on Q directly
            #    even when stock MotionBuilder.txt has empty action.global.script37 =
            user_cfg_full = os.path.join(tmp, "user_full")
            scripts_full = os.path.join(user_cfg_full, "Scripts")
            os.makedirs(scripts_full, exist_ok=True)
            mgr_full = MotionBuilderToolsManager(
                scripts_root=scripts_full, bundle_manifest=None
            )
            mgr_full.bundle_manifest = None
            mgr_full._allowed_feature_ids = None
            mgr_full._sdk = lambda: _FakeSDK(user_cfg_full, install_cfg, "MotionBuilder")
            mgr_full._initialize_paths()
            mgr_full._import_first_run_state()
            mgr_full.runtime = _FakeRuntime()
            full_dispatched = []
            mgr_full.dispatch = lambda fid, **kw: full_dispatched.append(fid)
            self.assertTrue(
                mgr_full._dispatch_bundle_shortcut(
                    {"key": "Q", "shift": False, "control": False, "alt": False}
                )
            )
            self.assertEqual(["ui.quick_favorites"], full_dispatched)

            # 7. _sync_active_keyboard_profile must short-circuit without re-scanning disk
            import mobu_tools_manager.manager as mgr_mod

            orig_find = mgr_mod.find_keyboard_profile
            scan_calls = []

            def counting_find(*a, **kw):
                scan_calls.append(a)
                return orig_find(*a, **kw)

            mgr_mod.find_keyboard_profile = counting_find
            try:
                mgr_full.binding("ui.quick_favorites")
                mgr_full.binding("ui.quick_favorites")
                self.assertEqual(0, len(scan_calls))
            finally:
                mgr_mod.find_keyboard_profile = orig_find

    def test_build_bundle_custom_presets_save_load_and_delete(self):
        import build_bundle

        with tempfile.TemporaryDirectory() as tmp:
            presets_file = os.path.join(tmp, "bundle_presets.json")
            saved = build_bundle.upsert_preset(
                "my_custom_pack",
                ["ui.quick_favorites", "viewer.foot_pin"],
                bundle_name="MyCustomPack",
                bundle_version="2.0.0",
                hotkeys_mode="safe",
                path=presets_file,
            )
            self.assertIn("my_custom_pack", saved)
            reloaded = build_bundle.load_presets(presets_file)
            self.assertEqual("MyCustomPack", reloaded["my_custom_pack"]["bundle_name"])
            self.assertEqual(
                ["ui.quick_favorites", "viewer.foot_pin"],
                reloaded["my_custom_pack"]["features"],
            )
            removed, after = build_bundle.delete_preset(
                "my_custom_pack", path=presets_file
            )
            self.assertTrue(removed)
            self.assertNotIn("my_custom_pack", after)

    def test_maya_keyboard_mode_runtime_switch_and_stale_empty_quick_favorites_seed(self):
        from mobu_tools_manager.manager import MotionBuilderToolsManager
        from mobu_tools_manager.runtime import InputRouter

        with tempfile.TemporaryDirectory() as tmp:
            user_cfg = os.path.join(tmp, "user_cfg")
            install_cfg = os.path.join(tmp, "install_cfg")
            kb_dir = os.path.join(install_cfg, "Keyboard")
            scripts_dir = os.path.join(user_cfg, "Scripts")
            os.makedirs(kb_dir, exist_ok=True)
            os.makedirs(scripts_dir, exist_ok=True)
            with open(os.path.join(kb_dir, "MotionBuilder.txt"), "w", encoding="utf-8") as f:
                f.write("[KeyBinding]\nName = MotionBuilder\naction.global.script37 = \n")
            with open(os.path.join(kb_dir, "Maya.txt"), "w", encoding="utf-8") as f:
                f.write(
                    "[KeyBinding]\nName = Maya\n"
                    "action.viewer.pick_mode_object = {NONE:Q*DN}\n"
                    "action.global.script37 = \n"
                )

            active_mode = ["MotionBuilder"]

            class _FakeSDK(object):
                def FBSystem(self_inner):
                    return type(
                        "S",
                        (),
                        {"UserConfigPath": user_cfg, "ConfigPath": install_cfg},
                    )()

                def FBActionManager(self_inner):
                    return type("A", (), {"CurrentInteractionMode": active_mode[0]})()

            class _FakeRuntime(object):
                def __init__(self_inner):
                    self_inner.input = type(
                        "I",
                        (),
                        {"_matches_mobu_binding": staticmethod(InputRouter._matches_mobu_binding)},
                    )()

            manifest = {
                "version": 1,
                "bundle_name": "MayaTestPack",
                "bundle_version": "1.0.0",
                "hotkeys_mode": "safe",
                "features": ["ui.quick_favorites"],
                "toolbars": {},
            }
            mgr = MotionBuilderToolsManager(
                scripts_root=scripts_dir, bundle_manifest=manifest
            )
            mgr._sdk = lambda: _FakeSDK()
            mgr._initialize_paths()
            mgr._import_first_run_state()
            mgr.runtime = _FakeRuntime()

            # Simulate stale empty binding left in settings.json for Maya profile
            mgr.settings.set_binding("Maya", "ui.quick_favorites", "")
            mgr.settings.save()

            # 1. Runtime switch from MotionBuilder -> Maya must sync & seed Shift+Q automatically
            active_mode[0] = "Maya"
            dispatched = []
            mgr.dispatch = lambda fid, **kw: dispatched.append(fid)
            self.assertFalse(
                mgr._dispatch_bundle_shortcut(
                    {"key": "Q", "shift": False, "control": False, "alt": False}
                )
            )
            self.assertEqual("Maya", mgr.profile_name)
            self.assertEqual("{SHFT:Q*DN}", mgr.binding("ui.quick_favorites"))
            self.assertTrue(
                mgr._dispatch_bundle_shortcut(
                    {"key": "Q", "shift": True, "control": False, "alt": False}
                )
            )
            self.assertEqual(["ui.quick_favorites"], dispatched)

            # 2. Explicit clear via edit_shortcut must NOT be overwritten by re-seeding
            mgr.edit_shortcut("ui.quick_favorites", "")
            self.assertEqual("", mgr.binding("ui.quick_favorites"))
            mgr._seed_profile_bindings("Maya", mgr.keyboard_path)
            self.assertEqual("", mgr.settings.binding("Maya", "ui.quick_favorites", ""))


if __name__ == "__main__":
    unittest.main()
