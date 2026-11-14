"""Scene-persistent settings and exact-model FBX motion export."""

from __future__ import absolute_import

import json
import os
import re


SETTINGS_OBJECT_NAME = "MOBU_TOOLS_MANAGER_EXPORT_SETTINGS"
PRESET_MODEL_NAME = "ExportPreset"
PROPERTY_FOLDER = "MTM Export Folder"
PROPERTY_FILE_NAME = "MTM Export File Name"
PROPERTY_ONE_TAKE = "MTM Export One Take Per File"
PROPERTY_INCLUDE_MESH = "MTM Export Include Mesh"
PROPERTY_INCLUDE_CHARACTER = "MTM Export Include Character"
PROPERTY_INCLUDE_CONTROL_RIG = "MTM Export Include Control Rig"
PROPERTY_INCLUDE_POSES = "MTM Export Include Poses"
PROPERTY_INCLUDE_CONSTRAINTS = "MTM Export Include Constraints"
PROPERTY_INCLUDE_GROUPS = "MTM Export Include Groups"
PROPERTY_INCLUDE_SETS = "MTM Export Include Sets"
PROPERTY_MODELS = "MTM Export Model Long Names"
PROPERTY_MEMBER = "MTM Export Enabled"


class ExportSettings(object):
    def __init__(
        self,
        folder="",
        file_name="export.fbx",
        one_take_per_file=False,
        model_names=(),
        include_mesh=False,
        include_character=False,
        include_control_rig=False,
        include_poses=False,
        include_constraints=False,
        include_groups=False,
        include_sets=False,
    ):
        self.folder = str(folder or "")
        self.file_name = _fbx_file_name(file_name)
        self.one_take_per_file = bool(one_take_per_file)
        self.model_names = tuple(_unique_strings(model_names))
        self.include_mesh = bool(include_mesh)
        self.include_character = bool(include_character)
        self.include_control_rig = bool(include_control_rig)
        self.include_poses = bool(include_poses)
        self.include_constraints = bool(include_constraints)
        self.include_groups = bool(include_groups)
        self.include_sets = bool(include_sets)

    @property
    def output_path(self):
        return os.path.abspath(os.path.join(self.folder, self.file_name))


def _unique_strings(values):
    result = []
    for value in values or ():
        text = str(value or "").strip()
        if text and text not in result:
            result.append(text)
    return result


def _fbx_file_name(value):
    value = os.path.basename(str(value or "").strip()) or "export.fbx"
    if not value.lower().endswith(".fbx"):
        value += ".fbx"
    return value


def _default_folder(system, application):
    scene_path = str(getattr(application, "FBXFileName", "") or "").strip()
    if scene_path:
        return os.path.dirname(os.path.abspath(scene_path))
    return os.path.abspath(
        str(getattr(system, "UserConfigPath", "") or os.getcwd())
    )


def _default_file_name(application):
    scene_path = str(getattr(application, "FBXFileName", "") or "").strip()
    if not scene_path:
        return "export.fbx"
    stem = os.path.splitext(os.path.basename(scene_path))[0]
    return _fbx_file_name((stem or "scene") + "_export")


def model_long_name(model):
    value = str(getattr(model, "LongName", "") or "").strip()
    return value or str(getattr(model, "Name", "") or "").strip()


def iter_model_hierarchy(scene):
    """Yield ``(model, depth)`` without retaining results across invalidation."""
    root = getattr(scene, "RootModel", None)
    children = (
        tuple(getattr(root, "Children", ()) or ()) if root is not None else ()
    )
    pending = [(model, 0) for model in reversed(children)]
    while pending:
        model, depth = pending.pop()
        if str(getattr(model, "Name", "") or "") == PRESET_MODEL_NAME:
            continue
        yield model, depth
        descendants = tuple(getattr(model, "Children", ()) or ())
        pending.extend(
            (child, depth + 1) for child in reversed(descendants)
        )


def _preset_model(scene, sdk, create=False):
    root = getattr(scene, "RootModel", None)
    for model in tuple(getattr(root, "Children", ()) or ()):
        if str(getattr(model, "Name", "") or "") == PRESET_MODEL_NAME:
            return model
    if not create:
        return None
    return sdk.FBModelNull(PRESET_MODEL_NAME)


def _settings_object(scene):
    for item in tuple(getattr(scene, "UserObjects", ()) or ()):
        if str(getattr(item, "Name", "") or "") == SETTINGS_OBJECT_NAME:
            return item
    return None


def _delete_legacy_settings_objects(scene):
    for item in tuple(getattr(scene, "UserObjects", ()) or ()):
        if str(getattr(item, "Name", "") or "") != SETTINGS_OBJECT_NAME:
            continue
        delete = getattr(item, "FBDelete", None)
        if callable(delete):
            delete()


def _property(owner, sdk, name, property_type, data_type):
    prop = owner.PropertyList.Find(name)
    if prop is None:
        prop = owner.PropertyCreate(
            name,
            property_type,
            data_type,
            False,
            True,
            None,
        )
    if prop is None:
        raise RuntimeError("Could not create scene export property: " + name)
    return prop


def _property_data(owner, name, default):
    if owner is None:
        return default
    prop = owner.PropertyList.Find(name)
    return default if prop is None else prop.Data


def _settings_from_marked_models(scene):
    marked_models = []
    stored_values = None
    for model, _depth in iter_model_hierarchy(scene):
        if not bool(_property_data(model, PROPERTY_MEMBER, False)):
            continue
        marked_models.append(model_long_name(model))
        if stored_values is None:
            stored_values = (
                _property_data(model, PROPERTY_FOLDER, ""),
                _property_data(model, PROPERTY_FILE_NAME, "export.fbx"),
                bool(_property_data(model, PROPERTY_ONE_TAKE, False)),
                bool(_property_data(model, PROPERTY_INCLUDE_MESH, False)),
                bool(_property_data(model, PROPERTY_INCLUDE_CHARACTER, False)),
                bool(_property_data(model, PROPERTY_INCLUDE_CONTROL_RIG, False)),
                bool(_property_data(model, PROPERTY_INCLUDE_POSES, False)),
                bool(_property_data(model, PROPERTY_INCLUDE_CONSTRAINTS, False)),
                bool(_property_data(model, PROPERTY_INCLUDE_GROUPS, False)),
                bool(_property_data(model, PROPERTY_INCLUDE_SETS, False)),
            )
    if not marked_models or stored_values is None:
        return None
    return ExportSettings(
        folder=stored_values[0],
        file_name=stored_values[1],
        one_take_per_file=stored_values[2],
        model_names=marked_models,
        include_mesh=stored_values[3],
        include_character=stored_values[4],
        include_control_rig=stored_values[5],
        include_poses=stored_values[6],
        include_constraints=stored_values[7],
        include_groups=stored_values[8],
        include_sets=stored_values[9],
    )


def _settings_from_preset(scene, sdk):
    owner = _preset_model(scene, sdk, create=False)
    if owner is None:
        return None
    raw_models = _property_data(owner, PROPERTY_MODELS, "")
    try:
        decoded_models = json.loads(str(raw_models or "[]"))
        if not isinstance(decoded_models, (list, tuple)):
            return None
    except (TypeError, ValueError):
        return None
    return ExportSettings(
        folder=_property_data(owner, PROPERTY_FOLDER, ""),
        file_name=_property_data(owner, PROPERTY_FILE_NAME, "export.fbx"),
        one_take_per_file=bool(
            _property_data(owner, PROPERTY_ONE_TAKE, False)
        ),
        model_names=tuple(_unique_strings(decoded_models)),
        include_mesh=bool(
            _property_data(owner, PROPERTY_INCLUDE_MESH, False)
        ),
        include_character=bool(
            _property_data(owner, PROPERTY_INCLUDE_CHARACTER, False)
        ),
        include_control_rig=bool(
            _property_data(owner, PROPERTY_INCLUDE_CONTROL_RIG, False)
        ),
        include_poses=bool(
            _property_data(owner, PROPERTY_INCLUDE_POSES, False)
        ),
        include_constraints=bool(
            _property_data(owner, PROPERTY_INCLUDE_CONSTRAINTS, False)
        ),
        include_groups=bool(
            _property_data(owner, PROPERTY_INCLUDE_GROUPS, False)
        ),
        include_sets=bool(
            _property_data(owner, PROPERTY_INCLUDE_SETS, False)
        ),
    )


def read_settings(system, application, sdk):
    scene = system.Scene
    preset_settings = _settings_from_preset(scene, sdk)
    if preset_settings is not None:
        return preset_settings
    model_settings = _settings_from_marked_models(scene)
    if model_settings is not None:
        return model_settings
    owner = _settings_object(scene)
    default_models = tuple(
        model_long_name(model)
        for model, _depth in iter_model_hierarchy(scene)
        if bool(getattr(model, "Selected", False))
    )
    raw_models = _property_data(owner, PROPERTY_MODELS, "")
    try:
        decoded_models = json.loads(str(raw_models or "[]"))
        if not isinstance(decoded_models, (list, tuple)):
            decoded_models = ()
        model_names = tuple(_unique_strings(decoded_models))
    except (TypeError, ValueError):
        model_names = ()
    if owner is None:
        model_names = default_models
    return ExportSettings(
        folder=_property_data(
            owner,
            PROPERTY_FOLDER,
            _default_folder(system, application),
        ),
        file_name=_property_data(
            owner,
            PROPERTY_FILE_NAME,
            _default_file_name(application),
        ),
        one_take_per_file=bool(
            _property_data(owner, PROPERTY_ONE_TAKE, False)
        ),
        model_names=model_names,
        include_mesh=bool(
            _property_data(owner, PROPERTY_INCLUDE_MESH, False)
        ),
        include_character=bool(
            _property_data(owner, PROPERTY_INCLUDE_CHARACTER, False)
        ),
        include_control_rig=bool(
            _property_data(owner, PROPERTY_INCLUDE_CONTROL_RIG, False)
        ),
        include_poses=bool(
            _property_data(owner, PROPERTY_INCLUDE_POSES, False)
        ),
        include_constraints=bool(
            _property_data(owner, PROPERTY_INCLUDE_CONSTRAINTS, False)
        ),
        include_groups=bool(
            _property_data(owner, PROPERTY_INCLUDE_GROUPS, False)
        ),
        include_sets=bool(
            _property_data(owner, PROPERTY_INCLUDE_SETS, False)
        ),
    )


def write_settings(system, sdk, settings):
    all_models, configured_models, missing = resolve_models(
        system.Scene,
        settings.model_names,
    )
    if missing:
        raise RuntimeError(
            "The configured export objects are missing or renamed:\n"
            + "\n".join(missing)
        )
    del configured_models
    property_type = sdk.FBPropertyType
    preset = _preset_model(system.Scene, sdk, create=True)
    _property(
        preset,
        sdk,
        PROPERTY_FOLDER,
        property_type.kFBPT_charptr,
        "String",
    ).Data = str(settings.folder)
    _property(
        preset,
        sdk,
        PROPERTY_FILE_NAME,
        property_type.kFBPT_charptr,
        "String",
    ).Data = _fbx_file_name(settings.file_name)
    _property(
        preset,
        sdk,
        PROPERTY_ONE_TAKE,
        property_type.kFBPT_bool,
        "Bool",
    ).Data = bool(settings.one_take_per_file)
    _property(
        preset,
        sdk,
        PROPERTY_INCLUDE_MESH,
        property_type.kFBPT_bool,
        "Bool",
    ).Data = bool(settings.include_mesh)
    _property(
        preset,
        sdk,
        PROPERTY_INCLUDE_CHARACTER,
        property_type.kFBPT_bool,
        "Bool",
    ).Data = bool(settings.include_character)
    _property(
        preset,
        sdk,
        PROPERTY_INCLUDE_CONTROL_RIG,
        property_type.kFBPT_bool,
        "Bool",
    ).Data = bool(settings.include_control_rig)
    _property(
        preset,
        sdk,
        PROPERTY_INCLUDE_POSES,
        property_type.kFBPT_bool,
        "Bool",
    ).Data = bool(settings.include_poses)
    _property(
        preset,
        sdk,
        PROPERTY_INCLUDE_CONSTRAINTS,
        property_type.kFBPT_bool,
        "Bool",
    ).Data = bool(settings.include_constraints)
    _property(
        preset,
        sdk,
        PROPERTY_INCLUDE_GROUPS,
        property_type.kFBPT_bool,
        "Bool",
    ).Data = bool(settings.include_groups)
    _property(
        preset,
        sdk,
        PROPERTY_INCLUDE_SETS,
        property_type.kFBPT_bool,
        "Bool",
    ).Data = bool(settings.include_sets)
    _property(
        preset,
        sdk,
        PROPERTY_MODELS,
        property_type.kFBPT_charptr,
        "String",
    ).Data = json.dumps(
        list(_unique_strings(settings.model_names)),
        ensure_ascii=False,
        separators=(",", ":"),
    )

    # Remove markers left by the previous persistence implementation. The
    # complete preset now has one deterministic owner that is exported with
    # the selected hierarchy objects.
    managed_properties = (
        PROPERTY_FOLDER,
        PROPERTY_FILE_NAME,
        PROPERTY_ONE_TAKE,
        PROPERTY_INCLUDE_MESH,
        PROPERTY_INCLUDE_CHARACTER,
        PROPERTY_INCLUDE_CONTROL_RIG,
        PROPERTY_INCLUDE_POSES,
        PROPERTY_INCLUDE_CONSTRAINTS,
        PROPERTY_INCLUDE_GROUPS,
        PROPERTY_INCLUDE_SETS,
        PROPERTY_MEMBER,
    )
    for model in all_models:
        for property_name in managed_properties:
            prop = model.PropertyList.Find(property_name)
            if prop is not None:
                model.PropertyRemove(prop)

    _delete_legacy_settings_objects(system.Scene)

    return preset


def resolve_models(scene, model_names):
    requested = set(_unique_strings(model_names))
    resolved = []
    found = set()
    all_models = []
    for model, _depth in iter_model_hierarchy(scene):
        all_models.append(model)
        name = model_long_name(model)
        if name in requested:
            resolved.append(model)
            found.add(name)
    missing = tuple(sorted(requested.difference(found)))
    return tuple(all_models), tuple(resolved), missing


_INVALID_FILENAME_CHARS = re.compile(r'[<>:"/\\|?*\x00-\x1f]+')


def _single_take_output_path(settings, system):
    current_take = getattr(system, "CurrentTake", None)
    if current_take is None:
        raise RuntimeError(
            "No active take is available for single-take export."
        )
    take_name = str(getattr(current_take, "Name", "") or "").strip()
    sanitized = _INVALID_FILENAME_CHARS.sub("_", take_name).strip(" .")
    file_name = _fbx_file_name(sanitized or settings.file_name)
    return os.path.abspath(os.path.join(settings.folder, file_name))


def _select_single_take(options, system):
    current_take = getattr(system, "CurrentTake", None)
    if current_take is None:
        raise RuntimeError("No active take is available for single-take export.")
    current_name = str(getattr(current_take, "Name", "") or "")
    scene = getattr(system, "Scene", None)
    scene_takes = tuple(getattr(scene, "Takes", ()) or ())
    take_count = int(options.GetTakeCount())

    current_index = None
    if len(scene_takes) == take_count:
        for index, take in enumerate(scene_takes):
            if take is current_take or take == current_take:
                current_index = index
                break

    matched = 0
    for index in range(take_count):
        if current_index is not None:
            selected = index == current_index
        else:
            take_name = str(options.GetTakeName(index) or "")
            selected = bool(current_name) and take_name == current_name
        options.SetTakeSelect(index, selected)
        if selected:
            matched += 1

    if take_count > 0 and matched == 0:
        raise RuntimeError(
            "Could not locate the active take for single-take export: "
            + current_name
        )


def export_fbx(system, application, sdk, settings=None, single_take=False):
    """Export configured hierarchy models to FBX for all takes or the active take.

    When ``single_take`` is True, only ``system.CurrentTake`` is selected for
    export and written as ``<take_name>.fbx`` inside ``settings.folder``,
    ignoring ``settings.one_take_per_file``.
    """
    settings = settings or read_settings(system, application, sdk)
    if not settings.folder:
        raise RuntimeError("Set an export folder in Export Settings.")
    if not os.path.isdir(settings.folder):
        raise RuntimeError(
            "The export folder does not exist: " + settings.folder
        )
    if not settings.model_names:
        raise RuntimeError(
            "Select at least one hierarchy object in Export Settings."
        )
    if single_take and getattr(system, "CurrentTake", None) is None:
        raise RuntimeError(
            "No active take is available for single-take export."
        )

    # Store the preset on a scene Null and force that Null into the selected
    # model export so its custom properties travel with the FBX.
    preset = write_settings(system, sdk, settings)
    all_models, export_models, missing = resolve_models(
        system.Scene,
        settings.model_names,
    )
    if missing:
        raise RuntimeError(
            "The configured export objects are missing or renamed:\n"
            + "\n".join(missing)
        )
    if not export_models:
        raise RuntimeError(
            "None of the configured hierarchy objects are available."
        )

    output_path = (
        _single_take_output_path(settings, system)
        if single_take
        else settings.output_path
    )
    additional_components = []
    if settings.include_mesh:
        scene = system.Scene
        if settings.include_character:
            characters = getattr(scene, "Characters", ())
            for char in characters:
                additional_components.append(char)
                if settings.include_control_rig:
                    try:
                        ctrl_set = (
                            char.GetCurrentControlSet(True)
                            if hasattr(char, "GetCurrentControlSet")
                            else None
                        )
                        if ctrl_set is not None:
                            additional_components.append(ctrl_set)
                    except Exception:
                        pass
                    if hasattr(sdk, "FBBodyNodeId"):
                        body_nodes = getattr(sdk.FBBodyNodeId, "values", {})
                        for body_node_id in getattr(body_nodes, "values", lambda: ())():
                            try:
                                ctrl_m = char.GetCtrlRigModel(body_node_id)
                                if ctrl_m is not None:
                                    additional_components.append(ctrl_m)
                            except Exception:
                                pass
                    if hasattr(sdk, "FBEffectorId"):
                        effector_nodes = getattr(sdk.FBEffectorId, "values", {})
                        for eff_id in getattr(effector_nodes, "values", lambda: ())():
                            try:
                                eff_m = char.GetEffectorModel(eff_id)
                                if eff_m is not None:
                                    additional_components.append(eff_m)
                            except Exception:
                                pass
        if settings.include_poses:
            for p in getattr(scene, "Poses", ()):
                additional_components.append(p)
        if settings.include_constraints:
            for c in getattr(scene, "Constraints", ()):
                additional_components.append(c)
        if settings.include_groups:
            for g in getattr(scene, "Groups", ()):
                additional_components.append(g)
        if settings.include_sets:
            for s in getattr(scene, "Sets", ()):
                additional_components.append(s)

    seen_ids = set()
    unique_additional = []
    for comp in additional_components:
        comp_id = id(comp)
        if comp_id not in seen_ids:
            seen_ids.add(comp_id)
            unique_additional.append(comp)
    unique_additional = tuple(unique_additional)
    all_targets = tuple(all_models) + (preset,) + unique_additional
    selection_states = tuple(
        (target, bool(getattr(target, "Selected", False)))
        for target in all_targets
    )
    requested_names = set(settings.model_names)
    previous_file_name = getattr(application, "FBXFileName", "")
    try:
        for model in all_models:
            model.Selected = model_long_name(model) in requested_names
        preset.Selected = True
        for comp in unique_additional:
            if hasattr(comp, "Selected"):
                comp.Selected = True

        if settings.include_mesh:
            options = sdk.FBFbxOptions(False)
            options.SaveSelectedModelsOnly = True
            if hasattr(options, "ShowFileDialog"):
                options.ShowFileDialog = False
            if hasattr(options, "ShowOptionsDialog"):
                options.ShowOptionsDialog = False

            if hasattr(options, "SaveCharacter"):
                options.SaveCharacter = bool(settings.include_character)
            if hasattr(options, "Characters") and hasattr(sdk, "FBElementAction"):
                options.Characters = (
                    sdk.FBElementAction.kFBElementActionSave
                    if settings.include_character
                    else sdk.FBElementAction.kFBElementActionDiscard
                )

            if hasattr(options, "SaveControlSet"):
                options.SaveControlSet = bool(settings.include_control_rig)
            if hasattr(options, "SaveCharacterExtensions"):
                options.SaveCharacterExtensions = bool(settings.include_control_rig)

            if hasattr(options, "Poses") and hasattr(sdk, "FBElementAction"):
                options.Poses = (
                    sdk.FBElementAction.kFBElementActionSave
                    if settings.include_poses
                    else sdk.FBElementAction.kFBElementActionDiscard
                )

            if hasattr(options, "Constraints") and hasattr(sdk, "FBElementAction"):
                options.Constraints = (
                    sdk.FBElementAction.kFBElementActionSave
                    if settings.include_constraints
                    else sdk.FBElementAction.kFBElementActionDiscard
                )
            if hasattr(options, "ConstraintsAnimation"):
                options.ConstraintsAnimation = bool(settings.include_constraints)

            if hasattr(options, "Groups") and hasattr(sdk, "FBElementAction"):
                options.Groups = (
                    sdk.FBElementAction.kFBElementActionSave
                    if settings.include_groups
                    else sdk.FBElementAction.kFBElementActionDiscard
                )

            if hasattr(options, "Sets") and hasattr(sdk, "FBElementAction"):
                options.Sets = (
                    sdk.FBElementAction.kFBElementActionSave
                    if settings.include_sets
                    else sdk.FBElementAction.kFBElementActionDiscard
                )

            if hasattr(options, "SetObjectsToSave"):
                try:
                    selected_objects = [
                        target
                        for target, _ in selection_states
                        if getattr(target, "Selected", False)
                    ]
                    options.SetObjectsToSave(selected_objects)
                except Exception:
                    pass

            if single_take:
                _select_single_take(options, system)

            if not bool(application.FileSave(output_path, options)):
                raise RuntimeError(
                    "MotionBuilder did not complete the FBX save."
                )
            return (output_path,)
        options = sdk.FBMotionFileExportOptions(output_path)
        options.ModelSelection = sdk.FBModelSelection.kFBSelectedModels
        one_take_per_file = False if single_take else bool(settings.one_take_per_file)
        options.OneTakePerFile = one_take_per_file
        options.AddPrefix = one_take_per_file
        options.FileCreation = sdk.FBFileCreation.kFBOverwrite
        if single_take:
            _select_single_take(options, system)
        if not bool(options.IsValid()):
            raise RuntimeError(
                "MotionBuilder rejected the FBX export path or take settings."
            )
        if not bool(application.FileExportWithOptions(options)):
            raise RuntimeError(
                "MotionBuilder did not complete the FBX export."
            )
        if one_take_per_file:
            paths = [
                str(options.GetTakeFilePath(index) or "")
                for index in range(int(options.GetTakeCount()))
                if bool(options.GetTakeSelect(index))
            ]
            return tuple(path for path in paths if path)
        return (output_path,)
    finally:
        if settings.include_mesh and previous_file_name:
            try:
                application.FBXFileName = previous_file_name
            except Exception:
                pass
        for target, selected in selection_states:
            try:
                target.Selected = selected
            except Exception:
                pass
