"""Per-user settings with invalid-JSON recovery and atomic writes."""

from __future__ import absolute_import

import json
import os
import shutil
import tempfile
import time

from .fcurves.settings import (
    DEFAULTS as FCURVES_DEFAULTS,
    validate_fcurves_settings,
)
from .interactions.policy import DEFAULTS as INTERACTION_DEFAULTS
from .motion_path.settings import (
    DEFAULTS as MOTION_PATH_DEFAULTS,
    validate_motion_path_settings,
)
from .motion_paths.timing_math import (
    DEFAULTS as MOTION_PATH_TIME_OFFSET_DEFAULTS,
    validate_motion_path_time_offset_settings,
)
from .quick_favorites.settings import (
    DEFAULTS as QUICK_FAVORITES_DEFAULTS,
    validate_quick_favorites_settings,
)
from .rotation_path.settings import (
    DEFAULTS as ROTATION_PATH_DEFAULTS,
    validate_rotation_path_settings,
)
from .story.settings import DEFAULTS as STORY_DEFAULTS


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
