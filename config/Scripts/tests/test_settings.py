import json
import os
import tempfile
import unittest

from mobu_tools_manager.settings import SettingsStore
from mobu_tools_manager.manager import MotionBuilderToolsManager
from mobu_tools_manager.fcurves.settings import validate_fcurves_settings
from mobu_tools_manager.motion_path.settings import validate_motion_path_settings
from mobu_tools_manager.motion_paths.timing_math import (
    validate_motion_path_time_offset_settings,
)
from mobu_tools_manager.quick_favorites.settings import (
    validate_quick_favorites_settings,
)
from mobu_tools_manager.story.settings import validate_story_settings


TEST_ROOT = os.path.dirname(os.path.abspath(__file__))


class SettingsTests(unittest.TestCase):
    def test_round_trip_and_profile_bindings(self):
        with tempfile.TemporaryDirectory() as directory:
            store = SettingsStore(directory)
            store.set_enabled("sample", False)
            store.set_binding("Blender", "sample", "{CTRL:J*DN}")
            store.save()

            loaded = SettingsStore(directory)
            loaded.load()
            self.assertEqual(4, loaded.data["version"])
            self.assertFalse(loaded.enabled("sample", True))
            self.assertEqual(
                "{CTRL:J*DN}", loaded.binding("Blender", "sample")
            )

    def test_invalid_json_is_preserved_for_recovery(self):
        with tempfile.TemporaryDirectory() as directory:
            path = os.path.join(directory, "settings.json")
            with open(path, "w", encoding="utf-8") as stream:
                stream.write("{invalid")
            store = SettingsStore(directory)
            data = store.load()
            self.assertFalse(data["initialized"])
            self.assertTrue(os.path.isfile(store.recovery_path))
            with open(store.recovery_path, "r", encoding="utf-8") as stream:
                self.assertEqual("{invalid", stream.read())

    def test_story_defaults_and_validation(self):
        with tempfile.TemporaryDirectory() as directory:
            store = SettingsStore(directory)
            self.assertEqual(
                50.0,
                store.data["story"]["clip_path_min_distance"],
            )
        self.assertEqual(
            125.5,
            validate_story_settings(
                {"clip_path_min_distance": 125.5}
            )["clip_path_min_distance"],
        )
        with self.assertRaises(ValueError):
            validate_story_settings(
                {"clip_path_min_distance": -1.0}
            )

    def test_fcurves_defaults_and_validation(self):
        with tempfile.TemporaryDirectory() as directory:
            store = SettingsStore(directory)
            self.assertEqual(6, store.data["fcurves"]["feather_window_frames"])
            self.assertEqual("bridge", store.data["fcurves"]["feather_mode"])
            self.assertTrue(store.data["fcurves"]["feather_auto_tangents"])
            self.assertEqual("hermite", store.data["fcurves"]["smooth_keys_mode"])
            self.assertAlmostEqual(1.0, store.data["fcurves"]["smooth_keys_tension"])
            self.assertTrue(store.data["fcurves"]["smooth_keys_auto_tangents"])
            self.assertTrue(store.data["fcurves"]["brush_lock_selected"])
            self.assertEqual(45, store.data["fcurves"]["brush_radius_px"])
            self.assertEqual(60, store.data["fcurves"]["grab_brush_radius_px"])
            self.assertEqual("smooth", store.data["fcurves"]["grab_brush_falloff"])
            self.assertFalse(store.data["fcurves"]["grab_brush_auto_tangents"])
        validated = validate_fcurves_settings(
            {
                "feather_window_frames": 12,
                "feather_mode": "relax",
                "feather_auto_tangents": False,
                "smooth_keys_mode": "linear",
                "smooth_keys_tension": 0.4,
                "smooth_keys_auto_tangents": False,
                "brush_lock_selected": False,
                "brush_radius_px": 80,
                "brush_strength": 0.5,
                "brush_mode": "1d_time",
                "brush_camera_sync": "always_frame",
                "grab_brush_radius_px": 140,
                "grab_brush_strength": 0.75,
                "grab_brush_falloff": "sphere",
                "grab_brush_lock_selected": False,
                "grab_brush_mode": "1d_time",
                "grab_brush_auto_tangents": True,
            }
        )
        self.assertEqual(12, validated["feather_window_frames"])
        self.assertEqual("relax", validated["feather_mode"])
        self.assertFalse(validated["feather_auto_tangents"])
        self.assertEqual("linear", validated["smooth_keys_mode"])
        self.assertAlmostEqual(0.4, validated["smooth_keys_tension"])
        self.assertFalse(validated["smooth_keys_auto_tangents"])
        self.assertFalse(validated["brush_lock_selected"])
        self.assertEqual(80, validated["brush_radius_px"])
        self.assertEqual(0.5, validated["brush_strength"])
        self.assertEqual("1d_time", validated["brush_mode"])
        self.assertEqual("always_frame", validated["brush_camera_sync"])
        self.assertEqual(140, validated["grab_brush_radius_px"])
        self.assertAlmostEqual(0.75, validated["grab_brush_strength"])
        self.assertEqual("sphere", validated["grab_brush_falloff"])
        self.assertFalse(validated["grab_brush_lock_selected"])
        self.assertEqual("1d_time", validated["grab_brush_mode"])
        self.assertTrue(validated["grab_brush_auto_tangents"])
        edge_validated = validate_fcurves_settings(
            {"feather_mode": "match_edge", "feather_edge_tension": 0.85}
        )
        self.assertEqual("bridge", edge_validated["feather_mode"])
        self.assertAlmostEqual(0.85, edge_validated["flatten_edge_tension"])
        with self.assertRaises(ValueError):
            validate_fcurves_settings({"feather_window_frames": 0})
        with self.assertRaises(ValueError):
            validate_fcurves_settings({"flatten_edge_tension": 1.5})
        with self.assertRaises(ValueError):
            validate_fcurves_settings({"brush_radius_px": 5})
        with self.assertRaises(ValueError):
            validate_fcurves_settings({"brush_camera_sync": "invalid"})
        with self.assertRaises(ValueError):
            validate_fcurves_settings({"grab_brush_radius_px": 5})
        with self.assertRaises(ValueError):
            validate_fcurves_settings({"grab_brush_falloff": "invalid"})
        with self.assertRaises(ValueError):
            validate_fcurves_settings({"smooth_keys_mode": "invalid"})
        with self.assertRaises(ValueError):
            validate_fcurves_settings({"smooth_keys_tension": 1.5})

    def test_motion_path_defaults_and_validation(self):
        with tempfile.TemporaryDirectory() as directory:
            store = SettingsStore(directory)
            self.assertEqual(55, store.data["motion_path"]["smooth_radius_px"])
            self.assertAlmostEqual(0.35, store.data["motion_path"]["smooth_strength"])
            self.assertFalse(store.data["motion_path"]["smooth_lock_selected"])
            self.assertEqual(70, store.data["motion_path"]["grab_radius_px"])
            self.assertEqual("smooth", store.data["motion_path"]["grab_falloff"])
            self.assertFalse(store.data["motion_path"]["grab_lock_selected"])
            self.assertFalse(store.data["motion_path"]["window_enabled"])
            self.assertEqual(30, store.data["motion_path"]["window_frames"])
        validated = validate_motion_path_settings(
            {
                "smooth_radius_px": 120,
                "smooth_strength": 0.6,
                "smooth_lock_selected": False,
                "smooth_auto_tangents": False,
                "grab_radius_px": 150,
                "grab_strength": 0.8,
                "grab_falloff": "sphere",
                "grab_lock_selected": False,
                "grab_auto_tangents": True,
                "window_enabled": True,
                "window_frames": 45,
            }
        )
        self.assertEqual(120, validated["smooth_radius_px"])
        self.assertAlmostEqual(0.6, validated["smooth_strength"])
        self.assertFalse(validated["smooth_lock_selected"])
        self.assertFalse(validated["smooth_auto_tangents"])
        self.assertEqual(150, validated["grab_radius_px"])
        self.assertAlmostEqual(0.8, validated["grab_strength"])
        self.assertEqual("sphere", validated["grab_falloff"])
        self.assertFalse(validated["grab_lock_selected"])
        self.assertTrue(validated["grab_auto_tangents"])
        self.assertTrue(validated["window_enabled"])
        self.assertEqual(45, validated["window_frames"])
        with self.assertRaises(ValueError):
            validate_motion_path_settings({"smooth_radius_px": 5})
        with self.assertRaises(ValueError):
            validate_motion_path_settings({"grab_falloff": "invalid"})
        with self.assertRaises(ValueError):
            validate_motion_path_settings({"window_frames": 2})

    def test_motion_path_time_offset_defaults_and_validation(self):
        with tempfile.TemporaryDirectory() as directory:
            store = SettingsStore(directory)
            section = store.data["motion_path_time_offset"]
            self.assertAlmostEqual(10.0, section["falloff_reach"])
            self.assertEqual("smooth", section["falloff_profile"])
            self.assertEqual("key_time", section["drag_mode"])
            self.assertEqual("trs", section["channel_scope"])
            self.assertEqual("auto", section["key_mode"])
        validated = validate_motion_path_time_offset_settings(
            {
                "falloff_reach": 16.5,
                "falloff_profile": "hold",
                "drag_mode": "path_slide",
                "channel_scope": "translation",
                "key_mode": "dense",
                "integer_snap": False,
            }
        )
        self.assertAlmostEqual(16.5, validated["falloff_reach"])
        self.assertEqual("hold", validated["falloff_profile"])
        self.assertEqual("path_slide", validated["drag_mode"])
        self.assertEqual("translation", validated["channel_scope"])
        self.assertEqual("dense", validated["key_mode"])
        self.assertFalse(validated["integer_snap"])
        with self.assertRaises(ValueError):
            validate_motion_path_time_offset_settings({"falloff_reach": -5.0})
        with self.assertRaises(ValueError):
            validate_motion_path_time_offset_settings({"drag_mode": "invalid"})

    def test_quick_favorites_defaults_and_normalization(self):
        with tempfile.TemporaryDirectory() as directory:
            store = SettingsStore(directory)
            self.assertEqual(
                "objects.lock_camera",
                store.data["quick_favorites"]["contexts"]["viewer"][3][
                    "target"
                ],
            )
            self.assertEqual(
                {
                    "kind": "feature",
                    "label": "Add Key",
                    "target": "fcurves.add_key",
                },
                store.data["quick_favorites"]["contexts"]["fcurves"][1],
            )
            self.assertEqual(
                "animation.timeline_toggle_alt_range",
                store.data["quick_favorites"]["contexts"]["timeline"][1][
                    "target"
                ],
            )
        values = validate_quick_favorites_settings(
            {
                "contexts": {
                    "viewer": [
                        {"kind": "separator"},
                        {
                            "kind": "feature",
                            "label": "  Duplicate  ",
                            "target": "objects.duplicate",
                        },
                        {"kind": "separator"},
                        {"kind": "separator"},
                    ]
                }
            }
        )
        self.assertEqual(
            [
                {
                    "kind": "feature",
                    "label": "Find Selected in Hierarchy",
                    "target": "objects.find_in_hierarchy",
                },
                {
                    "kind": "feature",
                    "label": "Duplicate",
                    "target": "objects.duplicate",
                },
                {"kind": "separator"},
                {
                    "kind": "feature",
                    "label": "Stabilize Contacts",
                    "target": "fcurves.contact_lock",
                },
                {
                    "kind": "feature",
                    "label": "Soften Knee Pops",
                    "target": "fcurves.knee_pop_soften",
                },
                {
                    "kind": "feature",
                    "label": "Motion Path Brush",
                    "target": "viewer.motion_path_brush",
                },
                {
                    "kind": "feature",
                    "label": "Motion Path Time Offset",
                    "target": "viewer.motion_path_time_offset",
                },
                {
                    "kind": "feature",
                    "label": "Sculpt Limb Pop",
                    "target": "fcurves.limb_pop_sculpt",
                },
                {
                    "kind": "feature",
                    "label": "3D Foot Pin",
                    "target": "viewer.foot_pin",
                },
                {
                    "kind": "feature",
                    "label": "Rotation Motion Path",
                    "target": "viewer.rotation_motion_path",
                },
            ],
            values["contexts"]["viewer"],
        )
        with self.assertRaises(ValueError):
            validate_quick_favorites_settings(
                {
                    "contexts": {
                        "viewer": [
                            {
                                "kind": "feature",
                                "label": "Recursive",
                                "target": "ui.quick_favorites",
                            }
                        ]
                    }
                }
            )

        migrated = validate_quick_favorites_settings(
            {
                "version": 3,
                "contexts": {
                    "fcurves": [
                        {
                            "kind": "native_action",
                            "label": "My Add Key",
                            "target": "action.fcurve.insert_key",
                        }
                    ]
                },
            }
        )
        self.assertEqual(
            [
                {
                    "kind": "feature",
                    "label": "My Add Key",
                    "target": "fcurves.add_key",
                },
                {"kind": "separator"},
                {
                    "kind": "feature",
                    "label": "Feather Neighbors",
                    "target": "fcurves.feather_neighbors",
                },
                {
                    "kind": "feature",
                    "label": "Curve Brush",
                    "target": "fcurves.brush",
                },
                {
                    "kind": "feature",
                    "label": "Virtual Warp Curve",
                    "target": "fcurves.warp_curve",
                },
                {
                    "kind": "feature",
                    "label": "Stabilize Contacts",
                    "target": "fcurves.contact_lock",
                },
                {
                    "kind": "feature",
                    "label": "Soften Knee Pops",
                    "target": "fcurves.knee_pop_soften",
                },
                {
                    "kind": "feature",
                    "label": "Smooth Selected Keys",
                    "target": "fcurves.smooth_keys",
                },
                {
                    "kind": "feature",
                    "label": "Sculpt Limb Pop",
                    "target": "fcurves.limb_pop_sculpt",
                },
            ],
            migrated["contexts"]["fcurves"],
        )

    def test_quick_favorites_migrates_existing_entries_once(self):
        migrated = validate_quick_favorites_settings(
            {
                "contexts": {
                    "viewer": [
                        {
                            "kind": "native_action",
                            "label": "Hide Gizmo",
                            "target": "action.viewer.pick_mode_object",
                        }
                    ]
                }
            }
        )
        viewer = migrated["contexts"]["viewer"]
        self.assertEqual(15, migrated["version"])
        self.assertEqual("objects.find_in_hierarchy", viewer[1]["target"])
        self.assertIn(
            "fcurves.contact_lock",
            [
                entry["target"]
                for entry in viewer
                if entry["kind"] == "feature"
            ],
        )
        self.assertIn(
            "fcurves.knee_pop_soften",
            [
                entry["target"]
                for entry in viewer
                if entry["kind"] == "feature"
            ],
        )
        self.assertIn(
            "viewer.motion_path_brush",
            [
                entry["target"]
                for entry in viewer
                if entry["kind"] == "feature"
            ],
        )
        self.assertNotIn(
            "viewer.motion_path_smooth_brush",
            [
                entry["target"]
                for entry in viewer
                if entry["kind"] == "feature"
            ],
        )
        self.assertNotIn(
            "viewer.motion_path_grab_brush",
            [
                entry["target"]
                for entry in viewer
                if entry["kind"] == "feature"
            ],
        )
        self.assertIn(
            "viewer.motion_path_time_offset",
            [
                entry["target"]
                for entry in viewer
                if entry["kind"] == "feature"
            ],
        )
        self.assertIn(
            "animation.timeline_toggle_alt_range",
            [
                entry["target"]
                for entry in migrated["contexts"]["timeline"]
                if entry["kind"] == "feature"
            ],
        )
        self.assertIn(
            "fcurves.feather_neighbors",
            [
                entry["target"]
                for entry in migrated["contexts"]["fcurves"]
                if entry["kind"] == "feature"
            ],
        )
        self.assertIn(
            "fcurves.warp_curve",
            [
                entry["target"]
                for entry in migrated["contexts"]["fcurves"]
                if entry["kind"] == "feature"
            ],
        )
        self.assertIn(
            "fcurves.contact_lock",
            [
                entry["target"]
                for entry in migrated["contexts"]["fcurves"]
                if entry["kind"] == "feature"
            ],
        )
        self.assertIn(
            "fcurves.knee_pop_soften",
            [
                entry["target"]
                for entry in migrated["contexts"]["fcurves"]
                if entry["kind"] == "feature"
            ],
        )
        self.assertIn(
            "fcurves.brush",
            [
                entry["target"]
                for entry in migrated["contexts"]["fcurves"]
                if entry["kind"] == "feature"
            ],
        )
        self.assertNotIn(
            "fcurves.smooth_brush",
            [
                entry["target"]
                for entry in migrated["contexts"]["fcurves"]
                if entry["kind"] == "feature"
            ],
        )
        self.assertNotIn(
            "fcurves.grab_brush",
            [
                entry["target"]
                for entry in migrated["contexts"]["fcurves"]
                if entry["kind"] == "feature"
            ],
        )
        self.assertIn(
            "fcurves.smooth_keys",
            [
                entry["target"]
                for entry in migrated["contexts"]["fcurves"]
                if entry["kind"] == "feature"
            ],
        )
        self.assertIn(
            "fcurves.limb_pop_sculpt",
            [
                entry["target"]
                for entry in migrated["contexts"]["fcurves"]
                if entry["kind"] == "feature"
            ],
        )
        self.assertIn(
            "viewer.foot_pin",
            [
                entry["target"]
                for entry in viewer
                if entry["kind"] == "feature"
            ],
        )
        self.assertIn(
            "viewer.rotation_motion_path",
            [
                entry["target"]
                for entry in viewer
                if entry["kind"] == "feature"
            ],
        )

        removed = validate_quick_favorites_settings(
            {
                "version": 15,
                "contexts": {
                    "viewer": viewer[:1],
                    "timeline": [],
                    "fcurves": [],
                },
            }
        )
        self.assertEqual(
            ["action.viewer.pick_mode_object"],
            [entry["target"] for entry in removed["contexts"]["viewer"]],
        )
        self.assertEqual([], removed["contexts"]["timeline"])
        self.assertEqual([], removed["contexts"]["fcurves"])

    def test_quick_favorites_v14_to_v15_consolidates_smooth_and_grab_pairs(self):
        v14 = {
            "version": 14,
            "contexts": {
                "viewer": [
                    {
                        "kind": "feature",
                        "label": "Motion Path Smooth Brush",
                        "target": "viewer.motion_path_smooth_brush",
                    },
                    {
                        "kind": "feature",
                        "label": "Motion Path Grab Brush",
                        "target": "viewer.motion_path_grab_brush",
                    },
                    {
                        "kind": "feature",
                        "label": "3D Foot Pin",
                        "target": "viewer.foot_pin",
                    },
                ],
                "fcurves": [
                    {
                        "kind": "feature",
                        "label": "Smooth Brush",
                        "target": "fcurves.smooth_brush",
                    },
                    {
                        "kind": "feature",
                        "label": "Grab Brush",
                        "target": "fcurves.grab_brush",
                    },
                    {
                        "kind": "feature",
                        "label": "Motion Path Smooth Brush",
                        "target": "viewer.motion_path_smooth_brush",
                    },
                    {
                        "kind": "feature",
                        "label": "Motion Path Grab Brush",
                        "target": "viewer.motion_path_grab_brush",
                    },
                ],
            },
        }
        migrated = validate_quick_favorites_settings(v14)
        self.assertEqual(15, migrated["version"])
        self.assertEqual(
            ["viewer.motion_path_brush", "viewer.foot_pin"],
            [e["target"] for e in migrated["contexts"]["viewer"]],
        )
        self.assertEqual(
            ["fcurves.brush", "viewer.motion_path_brush"],
            [e["target"] for e in migrated["contexts"]["fcurves"]],
        )

    def test_manager_preserves_quick_favorites_migration_version_on_save(self):
        class FakeSettings(object):
            def __init__(self):
                self.data = {
                    "quick_favorites": {
                        "version": 15,
                        "contexts": {"viewer": []},
                    }
                }
                self.saved = False

            def save(self):
                self.saved = True

        manager = MotionBuilderToolsManager()
        manager.settings = FakeSettings()

        updated = manager.update_quick_favorites_settings(
            {"contexts": {"viewer": []}}
        )

        self.assertEqual(15, updated["version"])
        self.assertEqual([], updated["contexts"]["viewer"])
        self.assertTrue(manager.settings.saved)

    def test_quick_favorites_deduplicates_duplicate_entries(self):
        validated = validate_quick_favorites_settings(
            {
                "version": 3,
                "contexts": {
                    "timeline": [
                        {
                            "kind": "feature",
                            "label": "Toggle Marker Names",
                            "target": "animation.timeline_marker_labels",
                        },
                        {
                            "kind": "feature",
                            "label": "Toggle Alternate Range",
                            "target": "animation.timeline_toggle_alt_range",
                        },
                        {
                            "kind": "feature",
                            "label": "Toggle Alternate Range",
                            "target": "animation.timeline_toggle_alt_range",
                        },
                    ]
                },
            }
        )
        timeline_entries = validated["contexts"]["timeline"]
        alt_range_entries = [
            e for e in timeline_entries
            if e.get("target") == "animation.timeline_toggle_alt_range"
        ]
        self.assertEqual(1, len(alt_range_entries))


if __name__ == "__main__":
    unittest.main()
