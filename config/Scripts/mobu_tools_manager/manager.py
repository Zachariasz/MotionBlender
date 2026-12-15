"""Lifecycle, dispatch, shortcut, and diagnostics orchestration."""

from __future__ import absolute_import

import builtins
import os
import re
import time
import traceback

from .bundle import (
    allowed_feature_ids,
    hotkeys_mode,
    load_bundle_manifest,
    resident_bindings_for_feature,
    toolbar_enabled,
)
from .catalog import FEATURES, FEATURE_BY_ID
from .diagnostics import Diagnostics
from .legacy import LegacyAdapter
from .native import NativeAdapter
from .settings import SettingsStore
from .shortcuts import (
    NativeActionDispatcher,
    ShortcutConflict,
    ShortcutManager,
    action_script_slots,
    detect_resident_shortcut_conflicts,
    ensure_user_action_script,
    ensure_writable_keyboard_profile,
    find_conflicts,
    find_free_action_slot,
    find_keyboard_profile,
    is_managed_action_script_entry,
    keyboard_actions,
    normalize_binding,
    parse_profile_name,
    read_text,
    split_bindings,
    write_generated_action_wrapper,
)


class MotionBuilderToolsManager(object):
    _SCRIPT_ACTION_PATTERN = re.compile(r"^action\.global\.script(\d+)$", re.I)
    TRANSFORM_FEATURES = {
        "move": "transform.move_camera_plane",
        "rotate": "transform.rotate_mouse_orbit",
        "scale": "transform.scale_mouse_distance",
    }
    LEGACY_TRANSFORM_CONTROLLERS = {
        "rotate": "_rotate_selected_by_mouse_orbit_active_controller",
        "scale": "_scale_selected_by_mouse_distance_active_controller",
    }

    def __init__(self, scripts_root=None, bundle_manifest=None):
        self.scripts_root = os.path.abspath(
            scripts_root or os.path.dirname(os.path.dirname(__file__))
        )
        self.bundle_manifest = (
            bundle_manifest
            if isinstance(bundle_manifest, dict)
            else load_bundle_manifest()
        )
        self._allowed_feature_ids = allowed_feature_ids(self.bundle_manifest)
        self.user_config_path = ""
        self.install_config_path = ""
        self.diagnostics = Diagnostics()
        self.adapters = {}
        self.resident_adapters = {}
        self._running_features = set()
        self._hotkey_conflicts = {}
        self.runtime = None
        self.settings = None
        self.shortcut_manager = None
        self.native_action_dispatcher = None
        self.started = False
        self.ui = None
        self.story_toolbar = None
        self.viewer_toolbar = None
        self.fcurves_toolbar = None
        self.menu_launcher = None
        self.keyboard_path = None
        self.profile_name = ""
        self._idle_callback = self._on_idle_warmup
        self._warmup_queue = []
        self._idle_event = None
        self._idle_registered = False
        self._idle_remove_error_reported = False
        self._file_exit_callback = self._on_file_exit
        self._file_exit_application = None
        self._file_exit_registered = False
        self._shutting_down = False
        self._last_feature_timings = {}
        self._feature_errors = {}
        self._quick_favorites_last_used = {}

    def _record(self, event, feature_id=None, **data):
        return self.diagnostics.record(event, feature_id, **data)

    def _sdk(self):
        import pyfbsdk

        return pyfbsdk

    def catalog_features(self):
        """Return active catalog features (filtered in bundle mode)."""
        if self._allowed_feature_ids is None:
            return tuple(FEATURES)
        return tuple(
            feature
            for feature in FEATURES
            if feature.id in self._allowed_feature_ids
        )

    def has_feature(self, feature_id):
        fid = str(feature_id)
        if fid not in FEATURE_BY_ID:
            return False
        if self._allowed_feature_ids is None:
            return True
        return fid in self._allowed_feature_ids

    def _effective_action_slot(self, feature):
        if self.settings is not None:
            allocated = self.settings.allocated_slot(feature.id)
            if allocated is not None:
                return allocated
        return feature.action_slot

    def _read_action_script_slots(self):
        path = os.path.join(self.scripts_root, "ActionScript.txt")
        if not os.path.isfile(path):
            return None
        try:
            return action_script_slots(read_text(path))
        except Exception:
            return None

    def _owns_action_slot(self, feature):
        """Return True only when writing/clearing the ActionScript slot is safe.

        Protects any foreign user scripts mapped in ActionScript.txt.
        """
        slot = self._effective_action_slot(feature)
        if slot is None:
            return False
        slots = self._read_action_script_slots()
        if self.bundle_manifest is not None:
            if not slots:
                return False
            entry = slots.get(slot, "")
            return is_managed_action_script_entry(
                self.scripts_root, entry, feature_id=feature.id
            )
        if slots is None:
            return True
        entry = slots.get(slot, "")
        if not entry:
            return True
        return is_managed_action_script_entry(self.scripts_root, entry)

    def _ensure_owned_action_slot(self, feature):
        """Ensure feature owns an ActionScript slot, allocating a free one if needed."""
        if self._owns_action_slot(feature):
            return self._effective_action_slot(feature)
        action_script_path = ensure_user_action_script(
            self.scripts_root, self.install_config_path
        )
        text = read_text(action_script_path)
        preferred = (
            feature.action_slot
            if self.bundle_manifest is None
            else None
        )
        slot = find_free_action_slot(text, preferred_slot=preferred)
        if slot is None:
            raise RuntimeError(
                "No free ActionScript slot is available in ActionScript.txt."
            )
        wrapper_path = write_generated_action_wrapper(
            self.scripts_root, feature.id
        )
        self.shortcut_manager.action_script_path = action_script_path
        self.shortcut_manager.install_wrappers({slot: wrapper_path})
        if self.settings is not None:
            self.settings.set_allocated_slot(feature.id, slot)
        self._record(
            "action_slot_allocated",
            feature.id,
            slot=slot,
            wrapper=wrapper_path,
        )
        return slot

    def _detect_bundle_hotkey_conflicts(self):
        """Inspect active Keyboard profile for resident hotkey collisions."""
        self._hotkey_conflicts = {}
        if (
            self.bundle_manifest is None
            or not self.keyboard_path
            or not os.path.isfile(self.keyboard_path)
        ):
            return {}
        try:
            keyboard_text = read_text(self.keyboard_path)
        except Exception:
            return {}
        action_script_text = ""
        action_script_path = os.path.join(self.scripts_root, "ActionScript.txt")
        if os.path.isfile(action_script_path):
            try:
                action_script_text = read_text(action_script_path)
            except Exception:
                action_script_text = ""
        resident_map = {}
        for feature in self.catalog_features():
            bindings = resident_bindings_for_feature(feature)
            if bindings:
                resident_map[feature.id] = bindings
        found = detect_resident_shortcut_conflicts(
            keyboard_text,
            resident_map,
            action_script_text=action_script_text,
            scripts_root=self.scripts_root,
        )
        grouped = {}
        for item in found:
            grouped.setdefault(item["feature_id"], []).append(item)
        self._hotkey_conflicts = grouped
        if grouped:
            self._record(
                "bundle_hotkey_conflicts_detected",
                count=len(grouped),
                features=sorted(grouped.keys()),
            )
        return grouped

    def _default_bundle_binding(self, feature, actions, mode):
        """Choose a safe initial binding for bundled tools without touching Keyboard files."""
        if mode == "menu_only":
            return ""
        if feature.id != "ui.quick_favorites":
            return ""
        if mode == "enabled":
            return feature.default_shortcut or "{NONE:Q*DN}"
        # Safe mode for Quick Favorites: bind Q unless Q is occupied by a user script
        # or Maya's Select Tool (pick_mode_object); otherwise fall back to Shift+Q if free.
        q_blocked = False
        shft_q_blocked = False
        for action_key, record in (actions or {}).items():
            upper_bindings = tuple(b.upper() for b in record.get("bindings", ()))
            if "{NONE:Q*DN}" in upper_bindings:
                if (
                    action_key.startswith("action.global.script")
                    or action_key == "action.viewer.pick_mode_object"
                ):
                    q_blocked = True
            if "{SHFT:Q*DN}" in upper_bindings:
                shft_q_blocked = True
        if not q_blocked:
            return "{NONE:Q*DN}"
        if not shft_q_blocked:
            return "{SHFT:Q*DN}"
        return ""

    def _dispatch_bundle_shortcut(self, payload):
        """Dispatch direct InputRouter shortcuts (all bundle shortcuts + Quick Favorites in full mode)."""
        if self.settings is None or self.runtime is None:
            return False
        self._sync_active_keyboard_profile()
        if self.bundle_manifest is None:
            # In full repo mode, provide direct InputRouter fallback for Quick Favorites
            # so Q / Shift+Q works on any PC & keyboard profile without Program Files symlinks.
            if self.has_feature("ui.quick_favorites") and self.is_enabled(
                "ui.quick_favorites"
            ):
                qf = self.feature("ui.quick_favorites")
                binding = str(
                    self.settings.binding(
                        self.profile_name, qf.id, qf.default_shortcut
                    )
                    or ""
                ).strip()
                if not binding and not self._is_shortcut_explicitly_cleared(
                    self.profile_name, qf.id
                ):
                    binding = str(qf.default_shortcut or "").strip()
                if binding and self.runtime.input._matches_mobu_binding(
                    payload, binding
                ):
                    self.dispatch(qf.id)
                    return True
            return False
        dedicated_resident_ids = set(self.TRANSFORM_FEATURES.values())
        for feature in self.catalog_features():
            if feature.id in dedicated_resident_ids:
                continue
            if feature.resident and feature.id != "ui.quick_favorites":
                continue
            if not self.is_enabled(feature.id):
                continue
            binding = str(
                self.settings.binding(self.profile_name, feature.id, "") or ""
            ).strip()
            if not binding:
                continue
            if self.runtime.input._matches_mobu_binding(payload, binding):
                self.dispatch(feature.id)
                return True
        return False

    def _initialize_paths(self):
        sdk = self._sdk()
        user_config = os.path.abspath(sdk.FBSystem().UserConfigPath)
        install_config = os.path.abspath(sdk.FBSystem().ConfigPath)
        self.user_config_path = user_config
        self.install_config_path = install_config
        settings_dir = os.path.join(user_config, "MotionBuilderToolsManager")
        self.settings = SettingsStore(settings_dir)
        self.settings.load()
        backup_dir = os.path.join(settings_dir, "backups", "runtime")
        self.shortcut_manager = ShortcutManager(
            os.path.join(self.scripts_root, "ActionScript.txt"),
            backup_dir,
            rescan_callback=self._rescan_shortcuts,
        )

        self.profile_name = self._active_keyboard_profile_name()
        if not self.profile_name:
            self.profile_name = (
                self.settings.data.get("active_profile") or "MotionBuilder"
            )
        self.keyboard_path = find_keyboard_profile(
            user_config,
            install_config,
            self.profile_name,
        )
        self.settings.data["active_profile"] = self.profile_name

    def _active_keyboard_profile_name(self):
        """Return MotionBuilder's current keyboard interaction-mode name."""
        try:
            return str(
                self._sdk().FBActionManager().CurrentInteractionMode
            ).strip()
        except Exception:
            return ""

    def _is_shortcut_explicitly_cleared(self, profile_name, feature_id):
        if self.settings is None:
            return False
        cleared = self.settings.data.get("cleared_bindings")
        if not isinstance(cleared, dict):
            return False
        items = cleared.get(profile_name)
        return isinstance(items, list) and feature_id in items

    def _mark_shortcut_cleared(self, profile_name, feature_id, cleared_flag):
        if self.settings is None:
            return
        cleared = self.settings.data.setdefault("cleared_bindings", {})
        items = list(cleared.get(profile_name) or ())
        if cleared_flag:
            if feature_id not in items:
                items.append(feature_id)
        else:
            items = [item for item in items if item != feature_id]
        cleared[profile_name] = items

    def _seed_profile_bindings(self, profile_name, keyboard_path):
        """Import missing per-profile manager bindings from its keyboard file."""
        bindings = self.settings.profile_bindings(profile_name)
        actions = {}
        if keyboard_path and os.path.isfile(keyboard_path):
            try:
                actions = keyboard_actions(read_text(keyboard_path))
            except Exception:
                actions = {}
        mode = hotkeys_mode(self.bundle_manifest)
        changed = False
        for feature in self.catalog_features():
            existing = bindings.get(feature.id)
            if feature.id in bindings:
                # Repair stale empty Quick Favorites bindings left by older versions
                # unless the user explicitly cleared the shortcut via Manager UI.
                if (
                    feature.id != "ui.quick_favorites"
                    or str(existing or "").strip()
                    or self._is_shortcut_explicitly_cleared(profile_name, feature.id)
                ):
                    continue
            if self.bundle_manifest is not None and not self._owns_action_slot(feature):
                binding = self._default_bundle_binding(feature, actions, mode)
            elif feature.id == "ui.quick_favorites":
                # Respect Maya's Select Tool (Q) by defaulting Quick Favorites to Shift+Q
                # when Q is already bound to pick_mode_object and script37 has no binding.
                binding = self._default_bundle_binding(feature, actions, "safe")
            else:
                binding = feature.default_shortcut
            slot = self._effective_action_slot(feature)
            if slot is not None and self._owns_action_slot(feature):
                action = actions.get(
                    "action.global.script%s" % slot
                )
                if action is not None and action["value"]:
                    binding = action["value"]
            if bindings.get(feature.id) != binding:
                self.settings.set_binding(profile_name, feature.id, binding)
                changed = True
        return changed

    def _sync_active_keyboard_profile(self, force=False):
        """Refresh profile-dependent state after MotionBuilder finishes startup.

        Avoids re-scanning Program Files/Keyboard/*.txt on every keypress or UI
        refresh when the active interaction mode name has not changed.
        """
        if self.settings is None:
            return False
        profile_name = self._active_keyboard_profile_name()
        if not profile_name:
            return False
        dispatcher = self.native_action_dispatcher
        if dispatcher is not None and getattr(dispatcher, "active", False):
            return False
        if (
            not force
            and profile_name == self.profile_name
            and self.keyboard_path
        ):
            return False
        sdk = self._sdk()
        keyboard_path = find_keyboard_profile(
            os.path.abspath(sdk.FBSystem().UserConfigPath),
            os.path.abspath(sdk.FBSystem().ConfigPath),
            profile_name,
        )
        if (
            profile_name == self.profile_name
            and keyboard_path == self.keyboard_path
        ):
            return False

        previous_profile = self.profile_name
        self.profile_name = profile_name
        self.keyboard_path = keyboard_path
        self._seed_profile_bindings(profile_name, keyboard_path)
        self.settings.data["active_profile"] = profile_name
        self.settings.save()
        if dispatcher is not None:
            dispatcher.keyboard_path = keyboard_path
        self._record(
            "keyboard_profile_changed",
            previous_profile=previous_profile,
            profile=profile_name,
            keyboard_path=keyboard_path,
        )
        return True

    def _import_first_run_state(self):
        if self.settings.data.get("initialized"):
            return
        if self.keyboard_path and os.path.isfile(self.keyboard_path):
            parsed_profile = parse_profile_name(
                read_text(self.keyboard_path), self.profile_name
            )
            if parsed_profile:
                self.profile_name = parsed_profile
                self.settings.data["active_profile"] = parsed_profile
        conflicts = self._detect_bundle_hotkey_conflicts()
        mode = hotkeys_mode(self.bundle_manifest)
        for feature in self.catalog_features():
            enabled = feature.default_enabled
            if self.bundle_manifest is not None:
                if (
                    mode == "menu_only"
                    and feature.resident
                    and feature.id != "ui.motion_blender_topbar_menu"
                    and resident_bindings_for_feature(feature)
                ):
                    enabled = False
                elif mode == "safe" and feature.id in conflicts:
                    enabled = False
            self.settings.set_enabled(feature.id, enabled)
        self._seed_profile_bindings(self.profile_name, self.keyboard_path)
        self.settings.data["initialized"] = True
        self.settings.save()
        self._record("first_run_imported", profile=self.profile_name)

    def start(self):
        if self.started:
            return self
        started = time.perf_counter()
        self._initialize_paths()
        self._import_first_run_state()
        if self._seed_profile_bindings(self.profile_name, self.keyboard_path):
            self.settings.save()
        if self.bundle_manifest is not None and not self._hotkey_conflicts:
            self._detect_bundle_hotkey_conflicts()

        from .runtime import RuntimeServices

        self.runtime = RuntimeServices(
            self.diagnostics,
            self.settings.data.get("interaction"),
            self.settings.data.get("story"),
            self.settings.data.get("fcurves"),
            self.settings.data.get("motion_path"),
            self.settings.data.get("motion_path_time_offset"),
            self.settings.data.get("rotation_path"),
        )
        self.runtime.start()
        native_action_backups = os.path.join(
            self.settings.directory,
            "backups",
            "native-actions",
        )
        self.native_action_dispatcher = NativeActionDispatcher(
            self.keyboard_path,
            native_action_backups,
            lambda: self._rescan_shortcuts(False, True),
            self.runtime.input.QtCore,
        )
        self.runtime.interactions.configure_transform_coordinator(
            self._dispatch_transform_mode,
            self._legacy_transform_records,
        )
        if any(
            self.has_feature(fid) for fid in self.TRANSFORM_FEATURES.values()
        ):
            self.runtime.input.configure_transform_launcher(
                self._dispatch_transform_key
            )
        self.runtime.input.configure_bundle_shortcut_launcher(
            self._dispatch_bundle_shortcut
        )
        if toolbar_enabled("story", self.bundle_manifest):
            try:
                from .story.toolbar import StoryToolbarController

                self.story_toolbar = StoryToolbarController(
                    self,
                    self.runtime.ui,
                )
                self.story_toolbar.start()
            except ImportError:
                self.story_toolbar = None
            except Exception:
                self.story_toolbar = None
                self._record(
                    "story_toolbar_start_error",
                    error=traceback.format_exc(),
                )
        if toolbar_enabled("viewer", self.bundle_manifest):
            try:
                from .viewer.toolbar import ViewerToolbarController

                self.viewer_toolbar = ViewerToolbarController(
                    self,
                    self.runtime.ui,
                )
                self.viewer_toolbar.start()
            except Exception:
                self.viewer_toolbar = None
                self._record(
                    "viewer_toolbar_start_error",
                    error=traceback.format_exc(),
                )
        if toolbar_enabled("fcurves", self.bundle_manifest):
            try:
                from .fcurves.toolbar import FCurvesToolbarController

                self.fcurves_toolbar = FCurvesToolbarController(
                    self,
                    self.runtime.ui,
                )
                self.fcurves_toolbar.start()
            except Exception:
                self.fcurves_toolbar = None
                self._record(
                    "fcurves_toolbar_start_error",
                    error=traceback.format_exc(),
                )
        self.started = True
        self._register_file_exit()

        for feature in self.catalog_features():
            if self.is_enabled(feature.id) and feature.resident:
                try:
                    self._start_resident(feature)
                except Exception:
                    self._set_error(feature.id)

        self._schedule_idle_warmup()
        try:
            from .bootstrap import ManagerMenuLauncher

            self.menu_launcher = ManagerMenuLauncher(self)
        except Exception:
            self._record("manager_menu_error", error=traceback.format_exc())
        duration = (time.perf_counter() - started) * 1000.0
        self._record("manager_started", duration_ms=duration)
        return self

    def _register_file_exit(self):
        if self._file_exit_registered:
            return True
        application = (
            self.runtime.application
            if self.runtime is not None
            else self._sdk().FBApplication()
        )
        try:
            application.OnFileExit.Add(self._file_exit_callback)
        except Exception:
            self._record(
                "manager_file_exit_registration_error",
                error=traceback.format_exc(),
            )
            return False
        self._file_exit_application = application
        self._file_exit_registered = True
        self._record("manager_file_exit_registered")
        return True

    def _unregister_file_exit(self):
        application = self._file_exit_application
        if self._file_exit_registered and application is not None:
            try:
                application.OnFileExit.Remove(self._file_exit_callback)
            except Exception:
                self._record(
                    "manager_file_exit_removal_error",
                    error=traceback.format_exc(),
                )
        self._file_exit_application = None
        self._file_exit_registered = False

    def _on_file_exit(self, control, event):
        if self._shutting_down or not self.started:
            return
        self._record("manager_application_exit_requested")
        self.shutdown(application_exit=True)

    def _flush_qt_deferred_deletes(self):
        """Destroy queued Python-owned Qt objects before Qt itself shuts down."""
        try:
            try:
                from PySide6 import QtCore
            except ImportError:
                from PySide2 import QtCore

            application = QtCore.QCoreApplication.instance()
            if application is None:
                return False
            event_container = getattr(
                QtCore.QEvent,
                "Type",
                QtCore.QEvent,
            )
            deferred_delete = getattr(
                event_container,
                "DeferredDelete",
            )
            QtCore.QCoreApplication.sendPostedEvents(
                None,
                deferred_delete,
            )
            self._record("manager_qt_deferred_deletes_flushed")
            return True
        except Exception:
            self._record(
                "manager_qt_deferred_delete_flush_error",
                error=traceback.format_exc(),
            )
            return False

    def is_enabled(self, feature_id):
        feature = self.feature(feature_id)
        if self.settings is None:
            return feature.default_enabled
        return self.settings.enabled(feature_id, feature.default_enabled)

    @staticmethod
    def feature(feature_id):
        try:
            return FEATURE_BY_ID[feature_id]
        except KeyError:
            raise KeyError("unknown MotionBuilder feature: " + str(feature_id))

    def _path(self, relative):
        return os.path.join(self.scripts_root, *relative.split("/"))

    def _adapter(self, feature):
        adapter = self.adapters.get(feature.id)
        if adapter is None:
            if feature.uses_native:
                adapter = NativeAdapter(
                    feature.id,
                    feature.module,
                    entrypoint=feature.entrypoint or "execute",
                    stop_entrypoint=feature.stop_entrypoint,
                    diagnostics=self.diagnostics,
                    dependency_modules=self._implementation_modules(feature),
                )
            else:
                adapter = LegacyAdapter(
                    feature.id,
                    self._path(feature.primary),
                    entrypoint=feature.entrypoint,
                    stop_entrypoint=feature.stop_entrypoint,
                    autorun_on_load=feature.autorun_on_load,
                    reexec=feature.reexec,
                    diagnostics=self.diagnostics,
                )
            self.adapters[feature.id] = adapter
        return adapter

    @staticmethod
    def _implementation_modules(feature):
        modules = []
        for path in feature.implementation_files:
            normalized = path.replace("\\", "/")
            if not normalized.endswith(".py"):
                continue
            module = normalized[:-3].replace("/", ".")
            if module.endswith(".__init__"):
                module = module[: -len(".__init__")]
            if module not in modules:
                modules.append(module)
        if feature.module and feature.module not in modules:
            modules.insert(0, feature.module)
        return tuple(modules)

    def _resident_adapter(self, feature, relative_path):
        key = (feature.id, relative_path)
        adapter = self.resident_adapters.get(key)
        if adapter is None:
            adapter = LegacyAdapter(
                feature.id,
                self._path(relative_path),
                diagnostics=self.diagnostics,
            )
            self.resident_adapters[key] = adapter
        return adapter

    def _start_resident(self, feature):
        for dependency in feature.dependencies:
            if not self.is_enabled(dependency):
                self.enable(dependency)
        resource = None
        if feature.resident_files:
            for relative_path in feature.resident_files:
                self._resident_adapter(feature, relative_path).load()
        else:
            adapter = self._adapter(feature)
            if feature.uses_native:
                resource = adapter.invoke(self.runtime.context)
                adapter.track_resource(resource)
            else:
                adapter.load()
            self._capture_resources(feature, adapter)
        self._running_features.add(feature.id)
        self._record("feature_resident_started", feature.id)
        return resource

    def _transform_invocation(self, operation):
        snapshot = dict(self.runtime.context.ui_context or {})
        domain = str(snapshot.get("hovered") or "other").lower()
        launcher_key = {
            "move": "G",
            "rotate": "R",
            "scale": "S",
        }[str(operation).lower()]
        launch_cursor = self.runtime.context.input.cursor_position()
        return {
            "operation": str(operation).lower(),
            "launcher_key": launcher_key,
            "domain": domain,
            "ui_context": domain,
            "surface": snapshot.get("surface"),
            "focus_widget": (
                snapshot.get("hovered_widget")
                or snapshot.get("surface")
            ),
            "surface_generation": snapshot.get("surface_generation", 0),
            "launch_cursor": launch_cursor,
        }

    def _dispatch_transform_key(self, launcher_key, payload):
        operation = {
            "G": "move",
            "R": "rotate",
            "S": "scale",
        }.get(str(launcher_key).upper())
        if operation is None:
            return None
        invocation = self._transform_invocation(operation)
        launch_cursor = dict(payload or {}).get("cursor")
        if launch_cursor is not None:
            invocation["launch_cursor"] = launch_cursor
        invocation["activate_immediately"] = True
        invocation["launch_payload"] = dict(payload or {})
        return self.runtime.interactions.route_transform_launch(
            operation,
            invocation,
            self._dispatch_transform_mode,
        )

    def _dispatch_transform_mode(self, operation, invocation):
        feature_id = self.TRANSFORM_FEATURES.get(str(operation).lower())
        if feature_id is None:
            return None
        return self.dispatch(
            feature_id,
            invocation=invocation,
            _coordinated=True,
        )

    def _legacy_transform_records(self):
        records = []
        seen = set()
        for operation, attr in self.LEGACY_TRANSFORM_CONTROLLERS.items():
            controller = getattr(builtins, attr, None)
            feature_id = self.TRANSFORM_FEATURES[operation]
            adapter = self.adapters.get(feature_id)
            namespace = adapter.namespace if adapter is not None else None
            if controller is None and namespace:
                callback = namespace.get("_get_active_controller")
                if callable(callback):
                    try:
                        controller = callback()
                    except Exception:
                        controller = None
            if (
                controller is None
                or getattr(controller, "finished", True)
                or id(controller) in seen
            ):
                continue
            seen.add(id(controller))
            invocation = dict(
                getattr(controller, "_manager_invocation", {}) or {}
            )
            if not invocation:
                graph_widget = getattr(controller, "graph_widget", None)
                domain = "fcurve" if graph_widget is not None else "viewer"
                invocation = {
                    "domain": domain,
                    "ui_context": domain,
                    "surface": graph_widget,
                }

            def cancel(owner=controller):
                owner._finish(False)
                return bool(getattr(owner, "finished", False))

            def force_cleanup(
                owner=controller,
                controller_attr=attr,
                script_namespace=namespace,
            ):
                stop = getattr(owner, "_stop_interaction", None)
                if callable(stop):
                    stop()
                try:
                    owner.finished = True
                except Exception:
                    pass
                clear = (
                    script_namespace.get("_clear_active_controller")
                    if script_namespace
                    else None
                )
                if callable(clear):
                    clear(owner)
                elif getattr(builtins, controller_attr, None) is owner:
                    setattr(builtins, controller_attr, None)
                try:
                    owner.setParent(None)
                except Exception:
                    pass

            records.append(
                {
                    "kind": "legacy",
                    "operation": operation,
                    "owner": controller,
                    "invocation": invocation,
                    "cancel": cancel,
                    "force_cleanup": force_cleanup,
                }
            )
        return records

    def dispatch(self, feature_id, invocation=None, _coordinated=False):
        feature = self.feature(feature_id)
        if not self.is_enabled(feature_id):
            self._record("dispatch_disabled", feature_id)
            return None
        operation = next(
            (
                name
                for name, candidate in self.TRANSFORM_FEATURES.items()
                if candidate == feature_id
            ),
            None,
        )
        if operation is not None and not _coordinated:
            launch = invocation or self._transform_invocation(operation)
            return self.runtime.interactions.route_transform_launch(
                operation,
                launch,
                self._dispatch_transform_mode,
            )
        started = time.perf_counter()
        try:
            if feature.run_resource_method:
                if feature.run_resource_attr:
                    resource = getattr(builtins, feature.run_resource_attr, None)
                    if resource is None:
                        self._adapter(feature).load()
                        resource = getattr(
                            builtins,
                            feature.run_resource_attr,
                            None,
                        )
                else:
                    resource = self._feature_resource(feature)
                    if resource is None and feature.resident:
                        self._start_resident(feature)
                        resource = self._feature_resource(feature)
                if resource is None:
                    raise RuntimeError(
                        "feature resource was not created: " + feature.id
                    )
                result = getattr(resource, feature.run_resource_method)()
            elif feature.kind == "service" and feature.resident:
                resource = self._feature_resource(feature)
                if resource is None:
                    self._start_resident(feature)
                    resource = self._feature_resource(feature)
                result = resource
                if resource is not None:
                    for status_name in ("status", "status_payload"):
                        status_callback = getattr(resource, status_name, None)
                        if callable(status_callback):
                            result = status_callback()
                            break
            else:
                adapter = self._adapter(feature)
                self._resume_if_needed(feature, adapter)
                if feature.uses_native:
                    if operation is not None:
                        result = adapter.invoke(
                            self.runtime.context,
                            invocation,
                        )
                    elif invocation is not None:
                        result = adapter.invoke(
                            self.runtime.context,
                            invocation,
                        )
                    else:
                        result = adapter.invoke(self.runtime.context)
                    if feature.kind == "service":
                        adapter.track_resource(result)
                elif operation is not None:
                    result = adapter.invoke(invocation)
                else:
                    result = adapter.invoke()
            self._capture_resources(feature, self._adapter(feature))
            if (
                feature.kind in ("tool", "service")
                or feature.stop_entrypoint
            ):
                self._running_features.add(feature.id)
            elapsed = (time.perf_counter() - started) * 1000.0
            self._last_feature_timings[feature_id] = elapsed
            self._feature_errors.pop(feature_id, None)
            adapter_status = self._adapter(feature).status()
            self._record(
                "dispatch_complete",
                feature_id,
                duration_ms=elapsed,
                adapter_overhead_ms=adapter_status.get(
                    "last_dispatch_overhead_ms"
                ),
                feature_execution_ms=adapter_status.get(
                    "last_execution_ms"
                ),
            )
            self._refresh_ui()
            return result
        except Exception:
            self._set_error(feature_id)
            self._show_error(feature.name, self._feature_errors[feature_id])
            raise

    def enable(self, feature_id):
        self._sync_active_keyboard_profile()
        feature = self.feature(feature_id)
        if self.is_enabled(feature_id):
            return True
        for dependency in feature.dependencies:
            self.enable(dependency)
        old_value = self.settings.enabled(feature_id, feature.default_enabled)
        owns_slot = self._owns_action_slot(feature)
        old_native_binding = (
            self._current_native_binding(feature) if owns_slot else ""
        )
        self.settings.set_enabled(feature_id, True)
        try:
            if owns_slot:
                self._apply_saved_binding(feature)
            if feature.resident:
                self._start_resident(feature)
            self.settings.save()
            self._record("feature_enabled", feature_id)
            self._refresh_ui()
            return True
        except Exception:
            if feature.resident:
                try:
                    self._stop_feature(feature)
                except Exception:
                    pass
            if owns_slot:
                try:
                    self._write_binding(
                        feature,
                        split_bindings(old_native_binding),
                        replace_existing=False,
                    )
                except Exception:
                    pass
            self.settings.set_enabled(feature_id, old_value)
            self._set_error(feature_id)
            raise

    def disable(self, feature_id):
        self._sync_active_keyboard_profile()
        feature = self.feature(feature_id)
        if not self.is_enabled(feature_id):
            return True
        for candidate in self.catalog_features():
            if (
                feature_id in candidate.dependencies
                and self.is_enabled(candidate.id)
            ):
                self.disable(candidate.id)
        old_value = self.settings.enabled(feature_id, feature.default_enabled)
        owns_slot = self._owns_action_slot(feature)
        old_native_binding = (
            self._current_native_binding(feature) if owns_slot else ""
        )
        self.settings.set_enabled(feature_id, False)
        try:
            if owns_slot:
                self._write_binding(feature, (), replace_existing=False)
            self._stop_feature(feature)
            self.settings.save()
            self._record("feature_disabled", feature_id)
            self._refresh_ui()
            return True
        except Exception:
            if owns_slot:
                try:
                    self._write_binding(
                        feature,
                        split_bindings(old_native_binding),
                        replace_existing=False,
                    )
                except Exception:
                    pass
            self.settings.set_enabled(feature_id, old_value)
            self._set_error(feature_id)
            raise

    def stop_feature(self, feature_id):
        feature = self.feature(feature_id)
        self._stop_feature(feature)
        self._refresh_ui()
        return True

    def reload_feature(self, feature_id):
        feature = self.feature(feature_id)
        was_enabled = self.is_enabled(feature_id)
        self._stop_feature(feature)
        if self.runtime is not None and feature.uses_native:
            self.runtime.invalidate_all("feature_reload:" + feature.id)
        adapter = self.adapters.pop(feature_id, None)
        if adapter:
            adapter.unload()
        for key in [key for key in self.resident_adapters if key[0] == feature_id]:
            self.resident_adapters.pop(key).unload()
        if was_enabled and feature.resident:
            self._start_resident(feature)
        self._record("feature_reloaded", feature_id)
        self._refresh_ui()
        return True

    def _stop_feature(self, feature):
        if self.runtime is not None:
            try:
                self.runtime.interactions.cancel_owner(feature.id)
            except Exception:
                pass
        adapter = self.adapters.get(feature.id)
        if adapter is not None:
            try:
                adapter.stop()
            except Exception:
                self._record(
                    "feature_stop_entry_error",
                    feature.id,
                    error=traceback.format_exc(),
                )
            namespace = adapter.namespace
            if namespace:
                self._cleanup_namespace(feature, namespace)
        for key, resident in list(self.resident_adapters.items()):
            if key[0] != feature.id:
                continue
            try:
                resident.stop()
            except Exception:
                pass
            if resident.namespace:
                self._cleanup_namespace(feature, resident.namespace)
        for attr in feature.resource_attrs:
            self._cleanup_builtin_resource(attr)
        if feature.kind == "service" or feature.resident:
            if adapter is not None:
                adapter.unload()
            for key, resident in list(self.resident_adapters.items()):
                if key[0] == feature.id:
                    resident.unload()
        self._running_features.discard(feature.id)
        self._record("feature_stopped", feature.id)

    def _cleanup_namespace(self, feature, namespace):
        for callback_name in ("destroy_existing_picker",):
            callback = namespace.get(callback_name)
            if callable(callback):
                try:
                    callback()
                except Exception:
                    pass

        timer = namespace.get("_STARTUP_TIMER")
        if timer is not None:
            self._cleanup_object(timer)

        application = namespace.get("_APP")
        for callback in tuple(namespace.get("_FILE_CALLBACKS", ())):
            if application is not None:
                try:
                    application.OnFileOpenCompleted.Remove(callback)
                except Exception:
                    pass

        menu_specs = (
            ("MENU_PATH", "MENU_ITEM_ID", "on_menu_activate"),
            (
                "LAYOUT_MENU_PATH",
                "LAYOUT_MENU_ITEM_ID",
                "on_layout_menu_activate",
            ),
        )
        try:
            menu_manager = self._sdk().FBMenuManager()
        except Exception:
            menu_manager = None
        for path_name, id_name, callback_name in menu_specs:
            menu_path = namespace.get(path_name)
            item_id = namespace.get(id_name)
            callback = namespace.get(callback_name)
            if menu_manager is None or menu_path is None:
                continue
            try:
                menu = menu_manager.GetMenu(menu_path)
            except Exception:
                menu = None
            if menu is None:
                continue
            if callable(callback):
                try:
                    menu.OnMenuActivate.Remove(callback)
                except Exception:
                    pass
            if item_id is not None:
                try:
                    item = menu.GetItem(item_id)
                    if item is not None:
                        menu.DeleteItem(item)
                except Exception:
                    pass

        window = namespace.get("_PRECISION_TRANSFORM_GIZMO")
        if window is not None:
            self._cleanup_object(window)

    def _cleanup_builtin_resource(self, attr):
        resource = getattr(builtins, attr, None)
        if resource is None:
            return
        self._cleanup_object(resource)
        try:
            setattr(builtins, attr, None)
        except Exception:
            pass

    def _feature_resource(self, feature):
        for attr in feature.resource_attrs:
            resource = getattr(builtins, attr, None)
            if resource is not None:
                return resource
        adapter = self.adapters.get(feature.id)
        if adapter is not None:
            for resource in adapter.resource_handles:
                if resource is not None:
                    return resource
        return None

    @staticmethod
    def _capture_resources(feature, adapter):
        for attr in feature.resource_attrs:
            adapter.track_resource(getattr(builtins, attr, None))

    @staticmethod
    def _running_status(callback):
        if not callable(callback):
            return None
        try:
            payload = callback()
        except Exception:
            return None
        if isinstance(payload, dict) and "running" in payload:
            return bool(payload["running"])
        return None

    def is_feature_running(self, feature_id):
        feature_id = str(feature_id)
        interactions = getattr(self.runtime, "interactions", None)
        active = getattr(interactions, "active", None)
        if getattr(active, "feature_id", None) == feature_id:
            return True

        reported = None
        adapters = [self.adapters.get(feature_id)]
        adapters.extend(
            adapter
            for (candidate_id, _path), adapter in self.resident_adapters.items()
            if candidate_id == feature_id
        )
        for adapter in adapters:
            if adapter is None:
                continue
            for resource in reversed(getattr(adapter, "resource_handles", ())):
                status = self._running_status(getattr(resource, "status", None))
                if status is True:
                    return True
                if status is False:
                    reported = False
            namespace = getattr(adapter, "namespace", None)
            if isinstance(namespace, dict):
                status = self._running_status(namespace.get("status"))
                if status is True:
                    return True
                if status is False:
                    reported = False
        if reported is not None:
            return reported
        return feature_id in self._running_features

    def _resume_if_needed(self, feature, adapter):
        if (
            not feature.resume_entrypoint
            or not adapter.loaded
            or self._feature_resource(feature) is not None
        ):
            return
        target = adapter.namespace
        parts = feature.resume_entrypoint.split(".")
        for part in parts[:-1]:
            if isinstance(target, dict):
                target = target.get(part)
            else:
                target = getattr(target, part, None)
            if target is None:
                break
        if isinstance(target, dict):
            callback = target.get(parts[-1])
        else:
            callback = getattr(target, parts[-1], None)
        if not callable(callback):
            raise RuntimeError(
                "%s resume entrypoint is unavailable: %s"
                % (feature.id, feature.resume_entrypoint)
            )
        callback()

    @staticmethod
    def _cleanup_object(resource):
        tool = getattr(resource, "tool", None)
        if tool is not None:
            for event_name, callback_name in (
                ("OnPreShow", "on_pre_show"),
                ("OnShow", "on_show"),
            ):
                try:
                    getattr(tool, event_name).Remove(
                        getattr(resource, callback_name)
                    )
                except Exception:
                    pass
            try:
                tool.Visible = False
            except Exception:
                pass
        for method_name in ("stop", "uninstall", "close"):
            method = getattr(resource, method_name, None)
            if callable(method):
                try:
                    method()
                except Exception:
                    pass
        for method_name in ("deleteLater", "FBDelete"):
            method = getattr(resource, method_name, None)
            if callable(method):
                try:
                    method()
                except Exception:
                    pass

    def binding(self, feature_id):
        self._sync_active_keyboard_profile()
        feature = self.feature(feature_id)
        return self.settings.binding(
            self.profile_name, feature_id, feature.default_shortcut
        )

    @staticmethod
    def _script_display_name(path):
        """Return a readable fallback name for an external ActionScript file."""
        filename = os.path.basename(str(path).replace("\\", "/"))
        stem = os.path.splitext(filename)[0]
        spaced = re.sub(r"(?<=[a-z0-9])(?=[A-Z])", " ", stem)
        return spaced.replace("_", " ").replace("-", " ").strip()

    def shortcut_action_label(self, action_name):
        """Describe a keyboard-map action without hiding its canonical name."""
        action_name = str(action_name)
        match = self._SCRIPT_ACTION_PATTERN.match(action_name)
        if match:
            slot = int(match.group(1))
            slots = self._read_action_script_slots()
            script_path = slots.get(slot, "") if slots else ""
            if script_path and not is_managed_action_script_entry(
                self.scripts_root, script_path
            ):
                display_name = self._script_display_name(script_path)
                if display_name:
                    return "%s (%s)" % (display_name, action_name)
            for feature in self.catalog_features():
                if self._effective_action_slot(feature) == slot:
                    return "%s (%s)" % (feature.name, action_name)
            display_name = self._script_display_name(script_path)
            if display_name:
                return "%s (%s)" % (display_name, action_name)

        display_name = action_name.rsplit(".", 1)[-1].replace("_", " ")
        return "%s (%s)" % (display_name.title(), action_name)

    def shortcut_conflict_message(self, conflict):
        """Format a conflict with human-readable action labels."""
        lines = []
        for binding, actions in sorted(conflict.conflicts.items()):
            labels = ", ".join(
                self.shortcut_action_label(action) for action in actions
            )
            lines.append("%s is already assigned to %s." % (binding, labels))
        return "Shortcut conflict:\n" + "\n".join(lines)

    def interaction_settings(self):
        if self.settings is None:
            return {}
        return dict(self.settings.data.get("interaction") or {})

    def update_interaction_settings(self, values):
        if (
            self.runtime is not None
            and self.runtime.interactions.active is not None
        ):
            raise RuntimeError(
                "Finish or cancel the active interaction before changing "
                "interaction settings."
            )
        from .interactions.policy import InteractionPolicy

        policy = InteractionPolicy(values)
        validated = policy.as_dict()
        self.settings.data["interaction"] = validated
        self.settings.save()
        if self.runtime is not None:
            self.runtime.policy = policy
        self._record("interaction_settings_updated", values=validated)
        self._refresh_ui()
        return validated

    def story_settings(self):
        if self.settings is None:
            return {}
        return dict(self.settings.data.get("story") or {})

    def update_story_settings(self, values):
        from .story.settings import validate_story_settings

        validated = validate_story_settings(values)
        self.settings.data["story"] = validated
        self.settings.save()
        if self.runtime is not None:
            self.runtime.story_settings = dict(validated)
        self._record("story_settings_updated", values=validated)
        self._refresh_ui()
        return validated

    def fcurves_settings(self):
        from .fcurves.settings import validate_fcurves_settings

        if self.settings is None:
            return validate_fcurves_settings()
        return validate_fcurves_settings(self.settings.data.get("fcurves"))

    def update_fcurves_settings(self, values):
        from .fcurves.settings import validate_fcurves_settings

        existing = (
            dict(self.settings.data.get("fcurves") or {})
            if self.settings is not None
            else {}
        )
        existing.update(dict(values or {}))
        validated = validate_fcurves_settings(existing)
        if self.settings is not None:
            self.settings.data["fcurves"] = validated
            self.settings.save()
        if self.runtime is not None:
            self.runtime.fcurves_settings = dict(validated)
        self._record("fcurves_settings_updated", values=validated)
        self._refresh_ui()
        return validated

    def motion_path_settings(self):
        from .motion_path.settings import validate_motion_path_settings

        if self.settings is None:
            return validate_motion_path_settings()
        return validate_motion_path_settings(
            self.settings.data.get("motion_path")
        )

    def update_motion_path_settings(self, values):
        from .motion_path.settings import validate_motion_path_settings

        existing = (
            dict(self.settings.data.get("motion_path") or {})
            if self.settings is not None
            else {}
        )
        existing.update(dict(values or {}))
        validated = validate_motion_path_settings(existing)
        if self.settings is not None:
            self.settings.data["motion_path"] = validated
            self.settings.save()
        if self.runtime is not None:
            self.runtime.motion_path_settings = dict(validated)
        self._record("motion_path_settings_updated", values=validated)
        return validated

    def motion_path_time_offset_settings(self):
        from .motion_paths.timing_math import (
            validate_motion_path_time_offset_settings,
        )

        if self.settings is None:
            return validate_motion_path_time_offset_settings()
        return validate_motion_path_time_offset_settings(
            self.settings.data.get("motion_path_time_offset")
        )

    def update_motion_path_time_offset_settings(self, values):
        from .motion_paths.timing_math import (
            validate_motion_path_time_offset_settings,
        )

        existing = (
            dict(self.settings.data.get("motion_path_time_offset") or {})
            if self.settings is not None
            else {}
        )
        existing.update(dict(values or {}))
        validated = validate_motion_path_time_offset_settings(existing)
        if self.settings is not None:
            self.settings.data["motion_path_time_offset"] = validated
            self.settings.save()
        if self.runtime is not None:
            self.runtime.motion_path_time_offset_settings = dict(validated)
        self._record(
            "motion_path_time_offset_settings_updated", values=validated
        )
        return validated

    def rotation_path_settings(self):
        from .rotation_path.settings import validate_rotation_path_settings

        if self.settings is None:
            return validate_rotation_path_settings()
        return validate_rotation_path_settings(
            self.settings.data.get("rotation_path")
        )

    def update_rotation_path_settings(self, values):
        from .rotation_path.settings import validate_rotation_path_settings

        existing = (
            dict(self.settings.data.get("rotation_path") or {})
            if self.settings is not None
            else {}
        )
        existing.update(dict(values or {}))
        validated = validate_rotation_path_settings(existing)
        if self.settings is not None:
            self.settings.data["rotation_path"] = validated
            self.settings.save()
        if self.runtime is not None:
            self.runtime.rotation_path_settings = dict(validated)
        self._record("rotation_path_settings_updated", values=validated)
        return validated

    def quick_favorites_settings(self):
        from .quick_favorites.settings import (
            validate_quick_favorites_settings,
        )

        if self.settings is None:
            return validate_quick_favorites_settings()
        return validate_quick_favorites_settings(
            self.settings.data.get("quick_favorites")
        )

    def update_quick_favorites_settings(self, values):
        from .quick_favorites.settings import (
            validate_quick_favorites_settings,
        )

        incoming = dict(values or {})
        if "version" not in incoming and self.settings is not None:
            existing = self.settings.data.get("quick_favorites", {})
            if isinstance(existing, dict):
                incoming["version"] = existing.get("version")
        validated = validate_quick_favorites_settings(incoming)
        for entries in validated["contexts"].values():
            for entry in entries:
                if entry["kind"] != "feature":
                    continue
                target = entry["target"]
                if target not in FEATURE_BY_ID:
                    raise ValueError(
                        "Unknown managed feature ID: " + target
                    )
        self.settings.data["quick_favorites"] = validated
        self.settings.save()
        self._record("quick_favorites_updated", values=validated)
        self._refresh_ui()
        return validated

    def remember_quick_favorite(self, context, key):
        self._quick_favorites_last_used[str(context)] = str(key)

    def last_quick_favorite(self, context):
        return self._quick_favorites_last_used.get(str(context), "")

    def native_action_exists(self, action_name):
        self._sync_active_keyboard_profile()
        dispatcher = self.native_action_dispatcher
        return bool(
            dispatcher is not None
            and dispatcher.action_exists(action_name)
        )

    def dispatch_native_action(self, action_name):
        self._sync_active_keyboard_profile()
        dispatcher = self.native_action_dispatcher
        if dispatcher is None:
            raise RuntimeError("Native action dispatch is not available.")
        self._record("native_action_dispatch", action=str(action_name))
        return dispatcher.dispatch(action_name)

    def _send_viewer_native_key(self, virtual_key):
        key_name = {
            0x78: "kFBDKeyF9",
            0x79: "kFBDKeyF10",
            0x7A: "kFBDKeyF11",
            0x7B: "kFBDKeyF12",
        }.get(int(virtual_key))
        if not key_name:
            raise RuntimeError(
                "Unsupported temporary Viewer key: " + str(virtual_key)
            )

        # Reacquire every SDK wrapper in the same main-thread callback. The
        # dispatcher retains only this bound method, never Scene/Renderer.
        sdk = self._sdk()
        key = getattr(sdk.FBDeviceKeyboardKey, key_name)
        renderer = sdk.FBSystem().Scene.Renderer
        renderer.KeyboardInput(key, True, True)

    def dispatch_viewer_native_action(self, action_name):
        """Dispatch a keyboard-map action directly through the 3D Renderer."""
        self._sync_active_keyboard_profile()
        dispatcher = self.native_action_dispatcher
        if dispatcher is None:
            raise RuntimeError("Native action dispatch is not available.")
        self._record(
            "viewer_native_action_dispatch",
            action=str(action_name),
            source="renderer_keyboard_input",
        )
        return dispatcher.dispatch(
            action_name,
            key_sender=self._send_viewer_native_key,
        )

    def _validate_interaction_shortcut(self, feature, bindings):
        if feature.id not in self.TRANSFORM_FEATURES.values():
            return
        precision = "SHFT"
        if self.runtime is not None:
            name = self.runtime.policy.precision_modifier.upper()
            precision = {
                "SHIFT": "SHFT",
                "CONTROL": "CTRL",
                "ALT": "ALT",
            }.get(name, name)
        reserved_keys = set("XYZT0123456789")
        reserved_keys.update(("BACKSPACE", "RETURN", "ENTER", "ESC"))
        for binding in bindings:
            value = str(binding).strip().upper().strip("{}")
            chord, _separator, _rest = value.partition(":")
            if _separator and precision in chord.replace("+", " ").split():
                raise ValueError(
                    "A migrated interaction shortcut cannot contain the "
                    "precision modifier."
                )
            launch = (_rest if _separator else chord).split("*", 1)[0]
            launch = launch.strip()
            if launch in reserved_keys:
                raise ValueError(
                    "The launcher key is reserved for active interaction input: "
                    + launch
                )

    def _current_native_binding(self, feature):
        slot = self._effective_action_slot(feature)
        if (
            slot is None
            or not self._owns_action_slot(feature)
            or not self.keyboard_path
            or not os.path.isfile(self.keyboard_path)
        ):
            return ""
        try:
            actions = keyboard_actions(read_text(self.keyboard_path))
            record = actions.get(
                "action.global.script%s" % slot
            )
            return record["value"] if record else ""
        except Exception:
            return ""

    def edit_shortcut(self, feature_id, binding_text, replace_existing=False):
        self._sync_active_keyboard_profile()
        feature = self.feature(feature_id)
        if feature.action_slot is None and self.bundle_manifest is None:
            raise ValueError("feature does not own an ActionScript slot")
        raw_bindings = split_bindings(binding_text)
        bindings = tuple(
            normalize_binding(item) for item in raw_bindings if item.strip()
        )
        self._validate_interaction_shortcut(feature, bindings)
        if self.bundle_manifest is not None:
            self._edit_bundle_shortcut(feature, bindings, replace_existing)
        else:
            self._write_binding(
                feature,
                bindings,
                replace_existing=replace_existing,
                allocate_if_needed=True,
            )
        self.settings.set_binding(
            self.profile_name, feature_id, "|".join(bindings)
        )
        self._mark_shortcut_cleared(
            self.profile_name, feature_id, not bool(bindings)
        )
        self.settings.save()
        self._record(
            "shortcut_edited",
            feature_id,
            binding="|".join(bindings),
            profile=self.profile_name,
        )
        self._refresh_ui()

    def _edit_bundle_shortcut(self, feature, bindings, replace_existing):
        """Conflict-checked shortcut assignment for bundles (works with or without ActionScript)."""
        conflicts = {}
        # 1. Check conflicts against other bundled features in settings
        profile_map = self.settings.profile_bindings(self.profile_name)
        for other in self.catalog_features():
            if other.id == feature.id:
                continue
            other_vals = tuple(
                b.upper() for b in split_bindings(profile_map.get(other.id, ""))
            )
            for b in bindings:
                if b.upper() in other_vals:
                    conflicts.setdefault(b, []).append(other.name)

        # 2. Check conflicts against active MotionBuilder Keyboard file (if available)
        kb_text = None
        if self.keyboard_path and os.path.isfile(self.keyboard_path):
            try:
                kb_text = read_text(self.keyboard_path)
            except Exception:
                kb_text = None
        if kb_text:
            exclude = None
            if self._owns_action_slot(feature):
                exclude = "action.global.script%s" % self._effective_action_slot(feature)
            for b in bindings:
                found = find_conflicts(kb_text, b, exclude_action=exclude)
                if found:
                    conflicts.setdefault(b, []).extend(found)

        if conflicts and not replace_existing:
            raise ShortcutConflict(
                {k: tuple(v) for k, v in conflicts.items()}
            )

        # Clear conflicting bindings from other bundled features if replacing
        if replace_existing and bindings:
            wanted = {b.upper() for b in bindings}
            for other in self.catalog_features():
                if other.id == feature.id:
                    continue
                remaining = [
                    b
                    for b in split_bindings(profile_map.get(other.id, ""))
                    if b.upper() not in wanted
                ]
                if len(remaining) != len(
                    split_bindings(profile_map.get(other.id, ""))
                ):
                    self.settings.set_binding(
                        self.profile_name, other.id, "|".join(remaining)
                    )

        # Optionally sync to a free ActionScript slot when keyboard profile is writable
        # and no native Keyboard overwrite is needed; InputRouter always handles live dispatch.
        if kb_text and not conflicts:
            try:
                self._write_binding(
                    feature,
                    bindings,
                    replace_existing=False,
                    allocate_if_needed=True,
                )
            except Exception:
                # Never block bundle shortcut assignment if ActionScript/Keyboard is unavailable.
                self._record(
                    "bundle_native_shortcut_sync_skipped",
                    feature.id,
                    error=traceback.format_exc(),
                )

    def reset_shortcut(self, feature_id):
        feature = self.feature(feature_id)
        return self.edit_shortcut(feature_id, feature.default_shortcut)

    def _apply_saved_binding(self, feature):
        binding = self.settings.binding(
            self.profile_name, feature.id, feature.default_shortcut
        )
        self._write_binding(feature, split_bindings(binding), False)

    def _write_binding(
        self,
        feature,
        bindings,
        replace_existing,
        allocate_if_needed=False,
    ):
        if not self.keyboard_path:
            raise RuntimeError(
                "active keyboard interaction-mode file was not found: "
                + self.profile_name
            )
        if allocate_if_needed:
            slot = self._ensure_owned_action_slot(feature)
        else:
            if not self._owns_action_slot(feature):
                return {}
            slot = self._effective_action_slot(feature)
        writable_keyboard = ensure_writable_keyboard_profile(
            self.keyboard_path, self.user_config_path
        )
        if writable_keyboard and writable_keyboard != self.keyboard_path:
            self.keyboard_path = writable_keyboard
            if self.native_action_dispatcher is not None:
                self.native_action_dispatcher.keyboard_path = writable_keyboard
        return self.shortcut_manager.edit_binding(
            self.keyboard_path,
            slot,
            bindings,
            replace_existing=replace_existing,
        )

    def _rescan_shortcuts(self, action_script, interaction_mode):
        action_manager = self._sdk().FBActionManager()
        if action_script:
            action_manager.RescanPythonShortcuts()
        if interaction_mode:
            action_manager.RescanCurrentInteractionModeShortcuts()

    def _schedule_idle_warmup(self):
        queue = []
        for feature in self.catalog_features():
            if (
                self.is_enabled(feature.id)
                and feature.warmup == "idle"
                and not feature.resident
            ):
                queue.append(self._adapter(feature))
        self._warmup_queue = queue
        if not queue:
            return
        try:
            idle_event = self.runtime.system.OnUIIdle
            idle_event.Add(self._idle_callback)
            self._idle_event = idle_event
            self._idle_registered = True
            self._idle_remove_error_reported = False
            self._record("idle_warmup_registered", count=len(queue))
        except Exception:
            self._idle_event = None
            self._idle_registered = False

    def _on_idle_warmup(self, control, event):
        if not self._warmup_queue:
            self._remove_idle_warmup()
            return
        adapter = self._warmup_queue.pop(0)
        try:
            adapter.precompile()
        except Exception:
            self._set_error(adapter.feature_id)
        if not self._warmup_queue:
            self._remove_idle_warmup()

    def _remove_idle_warmup(self):
        if not self._idle_registered:
            self._warmup_queue = []
            self._idle_event = None
            return
        try:
            idle_event = self._idle_event or self.runtime.system.OnUIIdle
            idle_event.Remove(self._idle_callback)
        except Exception as exc:
            if not self._idle_remove_error_reported:
                self._record(
                    "idle_warmup_remove_failed",
                    error="{}: {}".format(type(exc).__name__, exc),
                )
                self._idle_remove_error_reported = True
            return
        self._idle_registered = False
        self._idle_event = None
        self._idle_remove_error_reported = False
        self._warmup_queue = []
        self._record("idle_warmup_finished")

    def feature_status(self, feature_id):
        feature = self.feature(feature_id)
        adapter = self.adapters.get(feature_id)
        status = adapter.status() if adapter else {
            "compiled": False,
            "loaded": False,
            "last_execution_ms": None,
            "last_error": None,
        }
        status.update(
            {
                "enabled": self.is_enabled(feature_id),
                "binding": self.binding(feature_id)
                if (
                    self.bundle_manifest is not None
                    or self._effective_action_slot(feature) is not None
                )
                else "",
                "allocated_slot": self._effective_action_slot(feature),
                "hotkey_conflicts": list(
                    self._hotkey_conflicts.get(feature_id, ())
                ),
                "last_total_ms": self._last_feature_timings.get(feature_id),
                "last_error": self._feature_errors.get(feature_id)
                or status.get("last_error"),
            }
        )
        return status

    def export_diagnostics(self, path):
        statuses = dict(
            (feature.id, self.feature_status(feature.id))
            for feature in self.catalog_features()
        )
        return self.diagnostics.export(
            path,
            {
                "manager": {
                    "scripts_root": self.scripts_root,
                    "profile": self.profile_name,
                    "keyboard_path": self.keyboard_path,
                },
                "features": statuses,
            },
        )

    def _set_error(self, feature_id):
        details = traceback.format_exc()
        self._feature_errors[feature_id] = details
        self._record("feature_error", feature_id, error=details)
        self._refresh_ui()

    def _show_error(self, title, details):
        try:
            self._sdk().FBMessageBox(
                "MotionBuilder Tools Manager - " + title,
                details[-2000:],
                "OK",
            )
        except Exception:
            print(details)

    def show_manager(self):
        if self.ui is None:
            from .ui import ManagerWindow

            self.ui = ManagerWindow(self)
        self.ui.refresh()
        self.ui.show()
        self.ui.raise_()
        self.ui.activateWindow()
        return self.ui

    def _refresh_ui(self):
        if self.menu_launcher is not None:
            try:
                self.menu_launcher.sync_bridge_state()
            except Exception:
                pass
        if self.ui is not None:
            try:
                is_visible = getattr(self.ui, "isVisible", None)
                if not callable(is_visible) or is_visible():
                    self.ui.refresh()
            except Exception:
                pass
        if self.viewer_toolbar is not None:
            try:
                self.viewer_toolbar.refresh()
            except Exception:
                pass
        if self.fcurves_toolbar is not None:
            try:
                self.fcurves_toolbar.refresh()
            except Exception:
                pass

    def shutdown(self, application_exit=False):
        if not self.started or self._shutting_down:
            return
        self._shutting_down = True
        self._unregister_file_exit()
        try:
            self._remove_idle_warmup()
            if self.fcurves_toolbar is not None:
                try:
                    self.fcurves_toolbar.stop()
                except Exception:
                    self._record(
                        "fcurves_toolbar_stop_error",
                        error=traceback.format_exc(),
                    )
                self.fcurves_toolbar = None
            if self.viewer_toolbar is not None:
                try:
                    self.viewer_toolbar.stop()
                except Exception:
                    self._record(
                        "viewer_toolbar_stop_error",
                        error=traceback.format_exc(),
                    )
                self.viewer_toolbar = None
            if self.story_toolbar is not None:
                try:
                    self.story_toolbar.stop()
                except Exception:
                    self._record(
                        "story_toolbar_stop_error",
                        error=traceback.format_exc(),
                    )
                self.story_toolbar = None
            if self.ui is not None:
                try:
                    self.ui.close()
                    self.ui.deleteLater()
                except Exception:
                    pass
                self.ui = None
            if self.menu_launcher is not None:
                try:
                    self.menu_launcher.stop()
                except Exception:
                    pass
                self.menu_launcher = None
            if self.native_action_dispatcher is not None:
                try:
                    self.native_action_dispatcher.stop()
                except Exception:
                    self._record(
                        "native_action_restore_error",
                        error=traceback.format_exc(),
                    )
                self.native_action_dispatcher = None
            for feature in reversed(self.catalog_features()):
                if feature.resident or feature.id in self.adapters:
                    try:
                        self._stop_feature(feature)
                    except Exception:
                        self._record(
                            "shutdown_feature_error",
                            feature.id,
                            error=traceback.format_exc(),
                        )
            try:
                from .motion_path import stop_all_motion_path_brushes

                stop_all_motion_path_brushes()
            except Exception:
                pass
            if self.runtime is not None:
                try:
                    self.runtime.stop()
                except Exception:
                    self._record(
                        "shutdown_runtime_error",
                        error=traceback.format_exc(),
                    )
                self.runtime = None
            # All manager-owned top-level widgets and QObject services have
            # queued deleteLater() by this point. Process only DeferredDelete,
            # not arbitrary UI/input events, while MotionBuilder's Qt runtime
            # is still alive.
            self._flush_qt_deferred_deletes()
            self.started = False
            self._record(
                "manager_stopped",
                application_exit=bool(application_exit),
            )
        finally:
            self.started = False
            self._shutting_down = False
