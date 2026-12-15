"""Per-user settings with invalid-JSON recovery and atomic writes."""

from __future__ import absolute_import

import importlib
import json
import os
import shutil
import tempfile
import time


def _identity_dict(value=None):
    return dict(value) if isinstance(value, dict) else {}


def _load_optional_settings(module_name, defaults_attr="DEFAULTS", validator_attr=None):
    """Import subpackage settings gracefully so partial bundles never fail on missing modules."""
    try:
        module = importlib.import_module("." + module_name, package=__package__)
    except ImportError:
        return {}, _identity_dict
    defaults = getattr(module, defaults_attr, {})
    validator = (
        getattr(module, validator_attr, _identity_dict)
        if validator_attr
        else _identity_dict
    )
    if not callable(validator):
        validator = _identity_dict
    return defaults, validator


FCURVES_DEFAULTS, validate_fcurves_settings = _load_optional_settings(
    "fcurves.settings", "DEFAULTS", "validate_fcurves_settings"
)
INTERACTION_DEFAULTS, _validate_interaction_unused = _load_optional_settings(
    "interactions.policy", "DEFAULTS", None
)
MOTION_PATH_DEFAULTS, validate_motion_path_settings = _load_optional_settings(
    "motion_path.settings", "DEFAULTS", "validate_motion_path_settings"
)
MOTION_PATH_TIME_OFFSET_DEFAULTS, validate_motion_path_time_offset_settings = (
    _load_optional_settings(
        "motion_paths.timing_math",
        "DEFAULTS",
        "validate_motion_path_time_offset_settings",
    )
)
QUICK_FAVORITES_DEFAULTS, validate_quick_favorites_settings = (
    _load_optional_settings(
        "quick_favorites.settings", "DEFAULTS", "validate_quick_favorites_settings"
    )
)
ROTATION_PATH_DEFAULTS, validate_rotation_path_settings = _load_optional_settings(
    "rotation_path.settings", "DEFAULTS", "validate_rotation_path_settings"
)
STORY_DEFAULTS, _validate_story_unused = _load_optional_settings(
    "story.settings", "DEFAULTS", None
)


SETTINGS_VERSION = 4


class SettingsStore(object):
    def __init__(self, directory, filename="settings.json"):
        self.directory = os.path.abspath(directory)
        self.path = os.path.join(self.directory, filename)
        self.data = self.defaults()
        self.recovery_path = None

    @staticmethod
    def defaults():
        return {
            "version": SETTINGS_VERSION,
            "initialized": False,
            "features": {},
            "bindings": {},
            "allocated_slots": {},
            "active_profile": "",
            "interaction": dict(INTERACTION_DEFAULTS),
            "story": dict(STORY_DEFAULTS),
            "fcurves": validate_fcurves_settings(FCURVES_DEFAULTS),
            "motion_path": validate_motion_path_settings(MOTION_PATH_DEFAULTS),
            "motion_path_time_offset": validate_motion_path_time_offset_settings(
                MOTION_PATH_TIME_OFFSET_DEFAULTS
            ),
            "rotation_path": validate_rotation_path_settings(
                ROTATION_PATH_DEFAULTS
            ),
            "quick_favorites": validate_quick_favorites_settings(
                QUICK_FAVORITES_DEFAULTS
            ),
        }

    def load(self):
        if not os.path.isfile(self.path):
            self.data = self.defaults()
            return self.data
        try:
            with open(self.path, "r", encoding="utf-8-sig") as stream:
                incoming = json.load(stream)
            if not isinstance(incoming, dict):
                raise ValueError("settings root must be an object")
            merged = self.defaults()
            merged.update(incoming)
            merged["version"] = SETTINGS_VERSION
            if not isinstance(merged.get("features"), dict):
                merged["features"] = {}
            if not isinstance(merged.get("bindings"), dict):
                merged["bindings"] = {}
            if not isinstance(merged.get("allocated_slots"), dict):
                merged["allocated_slots"] = {}
            interaction = dict(INTERACTION_DEFAULTS)
            if isinstance(merged.get("interaction"), dict):
                interaction.update(merged["interaction"])
            merged["interaction"] = interaction
            story = dict(STORY_DEFAULTS)
            if isinstance(merged.get("story"), dict):
                story.update(merged["story"])
            merged["story"] = story
            try:
                merged["fcurves"] = validate_fcurves_settings(
                    merged.get("fcurves")
                )
            except Exception:
                merged["fcurves"] = validate_fcurves_settings(FCURVES_DEFAULTS)
            try:
                merged["motion_path"] = validate_motion_path_settings(
                    merged.get("motion_path")
                )
            except Exception:
                merged["motion_path"] = validate_motion_path_settings(
                    MOTION_PATH_DEFAULTS
                )
            try:
                merged["motion_path_time_offset"] = (
                    validate_motion_path_time_offset_settings(
                        merged.get("motion_path_time_offset")
                    )
                )
            except Exception:
                merged["motion_path_time_offset"] = (
                    validate_motion_path_time_offset_settings(
                        MOTION_PATH_TIME_OFFSET_DEFAULTS
                    )
                )
            try:
                merged["rotation_path"] = validate_rotation_path_settings(
                    merged.get("rotation_path")
                )
            except Exception:
                merged["rotation_path"] = validate_rotation_path_settings(
                    ROTATION_PATH_DEFAULTS
                )
            merged["quick_favorites"] = validate_quick_favorites_settings(
                merged.get("quick_favorites")
            )
            self.data = merged
        except Exception:
            stamp = time.strftime("%Y%m%d-%H%M%S")
            self.recovery_path = self.path + ".invalid-" + stamp
            os.makedirs(self.directory, exist_ok=True)
            shutil.copy2(self.path, self.recovery_path)
            self.data = self.defaults()
        return self.data

    def save(self):
        os.makedirs(self.directory, exist_ok=True)
        descriptor, temporary = tempfile.mkstemp(
            prefix="settings-", suffix=".tmp", dir=self.directory
        )
        try:
            with os.fdopen(descriptor, "w", encoding="utf-8") as stream:
                json.dump(self.data, stream, indent=2, sort_keys=True)
                stream.flush()
                try:
                    os.fsync(stream.fileno())
                except Exception:
                    pass
            os.replace(temporary, self.path)
        finally:
            if os.path.exists(temporary):
                os.unlink(temporary)
        return self.path

    def enabled(self, feature_id, default=True):
        feature = self.data.get("features", {}).get(feature_id, {})
        return bool(feature.get("enabled", default))

    def set_enabled(self, feature_id, enabled):
        feature = self.data.setdefault("features", {}).setdefault(feature_id, {})
        feature["enabled"] = bool(enabled)

    def profile_bindings(self, profile_name):
        return self.data.setdefault("bindings", {}).setdefault(profile_name, {})

    def binding(self, profile_name, feature_id, default=""):
        return self.profile_bindings(profile_name).get(feature_id, default)

    def set_binding(self, profile_name, feature_id, value):
        self.profile_bindings(profile_name)[feature_id] = value

    def allocated_slot(self, feature_id):
        slots = self.data.get("allocated_slots")
        if not isinstance(slots, dict):
            return None
        value = slots.get(feature_id)
        try:
            return int(value) if value is not None else None
        except (TypeError, ValueError):
            return None

    def set_allocated_slot(self, feature_id, slot):
        slots = self.data.setdefault("allocated_slots", {})
        if slot is None:
            slots.pop(feature_id, None)
        else:
            slots[feature_id] = int(slot)
