"""Validated, JSON-safe Quick Favorites configuration."""

from __future__ import absolute_import

import copy


CONTEXT_VIEWER = "viewer"
CONTEXT_FCURVES = "fcurves"
CONTEXT_TIMELINE = "timeline"
CONTEXT_OTHER = "other"
CONTEXTS = (
    CONTEXT_VIEWER,
    CONTEXT_FCURVES,
    CONTEXT_TIMELINE,
    CONTEXT_OTHER,
)
SUPPORTED_KINDS = ("feature", "native_action", "separator")
QUICK_FAVORITES_FEATURE_ID = "ui.quick_favorites"
FCURVE_ADD_KEY_FEATURE_ID = "fcurves.add_key"
FCURVE_SYNC_LOOP_FEATURE_ID = "fcurves.sync_loop_tangents"
FCURVE_FEATHER_FEATURE_ID = "fcurves.feather_neighbors"
FCURVE_SMOOTH_KEYS_FEATURE_ID = "fcurves.smooth_keys"
FCURVE_UNIFIED_BRUSH_FEATURE_ID = "fcurves.brush"
FCURVE_BRUSH_FEATURE_ID = "fcurves.smooth_brush"
FCURVE_GRAB_BRUSH_FEATURE_ID = "fcurves.grab_brush"
FCURVE_WARP_FEATURE_ID = "fcurves.warp_curve"
FCURVE_CONTACT_LOCK_FEATURE_ID = "fcurves.contact_lock"
FCURVE_KNEE_POP_FEATURE_ID = "fcurves.knee_pop_soften"
FCURVE_LIMB_POP_SCULPT_FEATURE_ID = "fcurves.limb_pop_sculpt"
VIEWER_MOTION_PATH_BRUSH_FEATURE_ID = "viewer.motion_path_brush"
VIEWER_MOTION_PATH_SMOOTH_BRUSH_FEATURE_ID = "viewer.motion_path_smooth_brush"
VIEWER_MOTION_PATH_GRAB_BRUSH_FEATURE_ID = "viewer.motion_path_grab_brush"
VIEWER_MOTION_PATH_TIME_OFFSET_FEATURE_ID = "viewer.motion_path_time_offset"
VIEWER_FOOT_PIN_FEATURE_ID = "viewer.foot_pin"
VIEWER_ROTATION_MOTION_PATH_FEATURE_ID = "viewer.rotation_motion_path"
TIMELINE_MARKER_LABELS_FEATURE_ID = "animation.timeline_marker_labels"
TIMELINE_ALT_RANGE_FEATURE_ID = "animation.timeline_toggle_alt_range"
FIND_IN_HIERARCHY_FEATURE_ID = "objects.find_in_hierarchy"
LEGACY_FCURVE_ADD_KEY_ACTION = "action.fcurve.insert_key"
SETTINGS_VERSION = 15


DEFAULT_CONTEXTS = {
    CONTEXT_VIEWER: [
        {
            "kind": "native_action",
            "label": "Hide Gizmo",
            "target": "action.viewer.pick_mode_object",
        },
        {
            "kind": "feature",
            "label": "Find Selected in Hierarchy",
            "target": FIND_IN_HIERARCHY_FEATURE_ID,
        },
        {"kind": "separator"},
        {
            "kind": "feature",
            "label": "Camera Follow Selected",
            "target": "objects.lock_camera",
        },
        {"kind": "separator"},
        {
            "kind": "feature",
            "label": "Stabilize Contacts",
            "target": FCURVE_CONTACT_LOCK_FEATURE_ID,
        },
        {
            "kind": "feature",
            "label": "Soften Knee Pops",
            "target": FCURVE_KNEE_POP_FEATURE_ID,
        },
        {
            "kind": "feature",
            "label": "Sculpt Limb Pop",
            "target": FCURVE_LIMB_POP_SCULPT_FEATURE_ID,
        },
        {
            "kind": "feature",
            "label": "Motion Path Brush",
            "target": VIEWER_MOTION_PATH_BRUSH_FEATURE_ID,
        },
        {
            "kind": "feature",
            "label": "Motion Path Time Offset",
            "target": VIEWER_MOTION_PATH_TIME_OFFSET_FEATURE_ID,
        },
        {
            "kind": "feature",
            "label": "3D Foot Pin",
            "target": VIEWER_FOOT_PIN_FEATURE_ID,
        },
        {
            "kind": "feature",
            "label": "Rotation Motion Path",
            "target": VIEWER_ROTATION_MOTION_PATH_FEATURE_ID,
        },
    ],
    CONTEXT_FCURVES: [
        {
            "kind": "feature",
            "label": "Select FCurve",
            "target": "fcurves.select_displayed_keys",
        },
        {
            "kind": "feature",
            "label": "Add Key",
            "target": FCURVE_ADD_KEY_FEATURE_ID,
        },
        {"kind": "separator"},
        {
            "kind": "feature",
            "label": "Apply Filter",
            "target": "fcurves.apply_filter",
        },
        {
            "kind": "feature",
            "label": "Set Loop",
            "target": "fcurves.infinite_repetition",
        },
        {
            "kind": "feature",
            "label": "Sync Loop Tangents",
            "target": FCURVE_SYNC_LOOP_FEATURE_ID,
        },
        {"kind": "separator"},
        {
            "kind": "feature",
            "label": "Smooth Selected Keys",
            "target": FCURVE_SMOOTH_KEYS_FEATURE_ID,
        },
        {
            "kind": "feature",
            "label": "Feather Neighbors",
            "target": FCURVE_FEATHER_FEATURE_ID,
        },
        {
            "kind": "feature",
            "label": "Curve Brush",
            "target": FCURVE_UNIFIED_BRUSH_FEATURE_ID,
        },
        {
            "kind": "feature",
            "label": "Virtual Warp Curve",
            "target": FCURVE_WARP_FEATURE_ID,
        },
        {
            "kind": "feature",
            "label": "Stabilize Contacts",
            "target": FCURVE_CONTACT_LOCK_FEATURE_ID,
        },
        {
            "kind": "feature",
            "label": "Soften Knee Pops",
            "target": FCURVE_KNEE_POP_FEATURE_ID,
        },
        {
            "kind": "feature",
            "label": "Sculpt Limb Pop",
            "target": FCURVE_LIMB_POP_SCULPT_FEATURE_ID,
        },
    ],
    CONTEXT_TIMELINE: [
        {
            "kind": "feature",
            "label": "Toggle Marker Names",
            "target": TIMELINE_MARKER_LABELS_FEATURE_ID,
        },
        {
            "kind": "feature",
            "label": "Toggle Alternate Range",
            "target": TIMELINE_ALT_RANGE_FEATURE_ID,
        },
    ],
    CONTEXT_OTHER: [
        {
            "kind": "feature",
            "label": "Duplicate",
            "target": "objects.duplicate",
        },
        {
            "kind": "feature",
            "label": "Rename Selected...",
            "target": "objects.rename_selected",
        },
        {"kind": "separator"},
        {
            "kind": "feature",
            "label": "Set Namespace...",
            "target": "objects.set_namespace",
        },
        {
            "kind": "feature",
            "label": "Remove Namespace...",
            "target": "objects.remove_namespace",
        },
        {"kind": "separator"},
        {
            "kind": "feature",
            "label": "Bake Story Clips to Takes...",
            "target": "story.bake_clips_to_takes",
        },
        {
            "kind": "feature",
            "label": "Export Custom...",
            "target": "objects.export_custom",
        },
    ],
}

DEFAULTS = {"version": SETTINGS_VERSION, "contexts": DEFAULT_CONTEXTS}


def context_for_ui_classification(classification):
    """Map the manager's UI classification to a favorites context."""
    classification = str(classification or "").strip().lower()
    if classification in ("fcurve", CONTEXT_FCURVES):
        return CONTEXT_FCURVES
    if classification == CONTEXT_VIEWER:
        return CONTEXT_VIEWER
    if classification == CONTEXT_TIMELINE:
        return CONTEXT_TIMELINE
    return CONTEXT_OTHER


def favorite_key(entry):
    """Return a stable identity for remembered-row placement."""
    if not isinstance(entry, dict):
        return ""
    kind = str(entry.get("kind") or "").strip().lower()
    if kind == "separator":
        return "separator"
    target = str(entry.get("target") or "").strip()
    return "%s:%s" % (kind, target)


def _normalize_entry(entry):
    if not isinstance(entry, dict):
        raise ValueError("each Quick Favorite must be an object")
    kind = str(entry.get("kind") or "").strip().lower()
    if kind not in SUPPORTED_KINDS:
        raise ValueError("unsupported Quick Favorite kind: " + kind)
    if kind == "separator":
        return {"kind": "separator"}

    label = str(entry.get("label") or "").strip()
    target = str(entry.get("target") or "").strip()
    if not label:
        raise ValueError("Quick Favorite label cannot be empty")
    if not target:
        raise ValueError("Quick Favorite target cannot be empty")
    if kind == "feature" and target == QUICK_FAVORITES_FEATURE_ID:
        raise ValueError("Quick Favorites cannot dispatch itself")
    if (
        kind == "native_action"
        and target.lower() == LEGACY_FCURVE_ADD_KEY_ACTION
    ):
        return {
            "kind": "feature",
            "label": label,
            "target": FCURVE_ADD_KEY_FEATURE_ID,
        }
    if kind == "native_action" and not target.startswith("action."):
        raise ValueError(
            "native action targets must begin with 'action.'"
        )
    return {"kind": kind, "label": label, "target": target}


def _normalize_entries(entries):
    if not isinstance(entries, (list, tuple)):
        raise ValueError("Quick Favorites context entries must be a list")
    normalized = []
    seen = set()
    for incoming in entries:
        entry = _normalize_entry(incoming)
        if entry["kind"] == "separator":
            if not normalized or normalized[-1]["kind"] == "separator":
                continue
            normalized.append(entry)
            continue
        key = (entry["kind"], entry["target"])
        if key in seen:
            continue
        seen.add(key)
        normalized.append(entry)
    while normalized and normalized[-1]["kind"] == "separator":
        normalized.pop()
    return normalized


def _consolidate_feature_pair(entries, old_targets, unified_label, unified_target):
    old_set = set(old_targets)
    has_unified = any(
        entry.get("kind") == "feature" and entry.get("target") == unified_target
        for entry in entries
    )
    out = []
    emitted = has_unified
    for entry in entries:
        if entry.get("kind") == "feature" and entry.get("target") in old_set:
            if not emitted:
                out.append(
                    {
                        "kind": "feature",
                        "label": unified_label,
                        "target": unified_target,
                    }
                )
                emitted = True
            continue
        out.append(entry)
    return out


def _migrate_viewer_entries(entries, incoming_version=0):
    if incoming_version < 3 and not any(
        entry.get("kind") == "feature"
        and entry.get("target") == FIND_IN_HIERARCHY_FEATURE_ID
        for entry in entries
    ):
        inserted = {
            "kind": "feature",
            "label": "Find Selected in Hierarchy",
            "target": FIND_IN_HIERARCHY_FEATURE_ID,
        }
        placed = False
        for index, entry in enumerate(entries):
            if entry.get("kind") == "native_action":
                entries.insert(index + 1, inserted)
                placed = True
                break
        if not placed:
            entries.insert(0, inserted)
    if incoming_version < 6 and not any(
        entry.get("kind") == "feature"
        and entry.get("target") == FCURVE_CONTACT_LOCK_FEATURE_ID
        for entry in entries
    ):
        if entries and entries[-1].get("kind") != "separator":
            entries.append({"kind": "separator"})
        entries.append(
            {
                "kind": "feature",
                "label": "Stabilize Contacts",
                "target": FCURVE_CONTACT_LOCK_FEATURE_ID,
            }
        )
    if incoming_version < 7 and not any(
        entry.get("kind") == "feature"
        and entry.get("target") == FCURVE_KNEE_POP_FEATURE_ID
        for entry in entries
    ):
        entries.append(
            {
                "kind": "feature",
                "label": "Soften Knee Pops",
                "target": FCURVE_KNEE_POP_FEATURE_ID,
            }
        )
    if incoming_version < 10:
        if not any(
            entry.get("kind") == "feature"
            and entry.get("target")
            in (
                VIEWER_MOTION_PATH_BRUSH_FEATURE_ID,
                VIEWER_MOTION_PATH_SMOOTH_BRUSH_FEATURE_ID,
                VIEWER_MOTION_PATH_GRAB_BRUSH_FEATURE_ID,
            )
            for entry in entries
        ):
            entries.append(
                {
                    "kind": "feature",
                    "label": "Motion Path Brush",
                    "target": VIEWER_MOTION_PATH_BRUSH_FEATURE_ID,
                }
            )
    if incoming_version < 11 and not any(
        entry.get("kind") == "feature"
        and entry.get("target") == VIEWER_MOTION_PATH_TIME_OFFSET_FEATURE_ID
        for entry in entries
    ):
        entries.append(
            {
                "kind": "feature",
                "label": "Motion Path Time Offset",
                "target": VIEWER_MOTION_PATH_TIME_OFFSET_FEATURE_ID,
            }
        )
    if incoming_version < 12 and not any(
        entry.get("kind") == "feature"
        and entry.get("target") == FCURVE_LIMB_POP_SCULPT_FEATURE_ID
        for entry in entries
    ):
        entries.append(
            {
                "kind": "feature",
                "label": "Sculpt Limb Pop",
                "target": FCURVE_LIMB_POP_SCULPT_FEATURE_ID,
            }
        )
    if incoming_version < 13 and not any(
        entry.get("kind") == "feature"
        and entry.get("target") == VIEWER_FOOT_PIN_FEATURE_ID
        for entry in entries
    ):
        entries.append(
            {
                "kind": "feature",
                "label": "3D Foot Pin",
                "target": VIEWER_FOOT_PIN_FEATURE_ID,
            }
        )
    if incoming_version < 14 and not any(
        entry.get("kind") == "feature"
        and entry.get("target") == VIEWER_ROTATION_MOTION_PATH_FEATURE_ID
        for entry in entries
    ):
        entries.append(
            {
                "kind": "feature",
                "label": "Rotation Motion Path",
                "target": VIEWER_ROTATION_MOTION_PATH_FEATURE_ID,
            }
        )
    if incoming_version < 15:
        entries = _consolidate_feature_pair(
            entries,
            (
                VIEWER_MOTION_PATH_SMOOTH_BRUSH_FEATURE_ID,
                VIEWER_MOTION_PATH_GRAB_BRUSH_FEATURE_ID,
            ),
            "Motion Path Brush",
            VIEWER_MOTION_PATH_BRUSH_FEATURE_ID,
        )
    return entries


def _migrate_timeline_entries(entries):
    if any(
        entry.get("kind") == "feature"
        and entry.get("target") == TIMELINE_ALT_RANGE_FEATURE_ID
        for entry in entries
    ):
        return entries
    entries.append(
        {
            "kind": "feature",
            "label": "Toggle Alternate Range",
            "target": TIMELINE_ALT_RANGE_FEATURE_ID,
        }
    )
    return entries


def _migrate_fcurves_entries(entries, incoming_version=0):
    existing_targets = {
        entry.get("target")
        for entry in entries
        if entry.get("kind") == "feature"
    }
    additions = []
    if incoming_version < 4:
        if FCURVE_FEATHER_FEATURE_ID not in existing_targets:
            additions.append(
                {
                    "kind": "feature",
                    "label": "Feather Neighbors",
                    "target": FCURVE_FEATHER_FEATURE_ID,
                }
            )
        if not (
            {
                FCURVE_UNIFIED_BRUSH_FEATURE_ID,
                FCURVE_BRUSH_FEATURE_ID,
                FCURVE_GRAB_BRUSH_FEATURE_ID,
            }
            & existing_targets
        ):
            additions.append(
                {
                    "kind": "feature",
                    "label": "Curve Brush",
                    "target": FCURVE_UNIFIED_BRUSH_FEATURE_ID,
                }
            )
            existing_targets.add(FCURVE_UNIFIED_BRUSH_FEATURE_ID)
    if incoming_version < 5:
        if FCURVE_WARP_FEATURE_ID not in existing_targets:
            additions.append(
                {
                    "kind": "feature",
                    "label": "Virtual Warp Curve",
                    "target": FCURVE_WARP_FEATURE_ID,
                }
            )
    if incoming_version < 6:
        if FCURVE_CONTACT_LOCK_FEATURE_ID not in existing_targets:
            additions.append(
                {
                    "kind": "feature",
                    "label": "Stabilize Contacts",
                    "target": FCURVE_CONTACT_LOCK_FEATURE_ID,
                }
            )
    if incoming_version < 7:
        if FCURVE_KNEE_POP_FEATURE_ID not in existing_targets:
            additions.append(
                {
                    "kind": "feature",
                    "label": "Soften Knee Pops",
                    "target": FCURVE_KNEE_POP_FEATURE_ID,
                }
            )
    if incoming_version < 8:
        if not (
            {
                FCURVE_UNIFIED_BRUSH_FEATURE_ID,
                FCURVE_BRUSH_FEATURE_ID,
                FCURVE_GRAB_BRUSH_FEATURE_ID,
            }
            & existing_targets
        ):
            additions.append(
                {
                    "kind": "feature",
                    "label": "Curve Brush",
                    "target": FCURVE_UNIFIED_BRUSH_FEATURE_ID,
                }
            )
            existing_targets.add(FCURVE_UNIFIED_BRUSH_FEATURE_ID)
    if incoming_version < 9:
        if FCURVE_SMOOTH_KEYS_FEATURE_ID not in existing_targets:
            additions.append(
                {
                    "kind": "feature",
                    "label": "Smooth Selected Keys",
                    "target": FCURVE_SMOOTH_KEYS_FEATURE_ID,
                }
            )
    if incoming_version < 12:
        if FCURVE_LIMB_POP_SCULPT_FEATURE_ID not in existing_targets:
            additions.append(
                {
                    "kind": "feature",
                    "label": "Sculpt Limb Pop",
                    "target": FCURVE_LIMB_POP_SCULPT_FEATURE_ID,
                }
            )
    if additions:
        if entries and entries[-1].get("kind") != "separator":
            entries.append({"kind": "separator"})
        entries.extend(additions)
    if incoming_version < 15:
        entries = _consolidate_feature_pair(
            entries,
            (FCURVE_BRUSH_FEATURE_ID, FCURVE_GRAB_BRUSH_FEATURE_ID),
            "Curve Brush",
            FCURVE_UNIFIED_BRUSH_FEATURE_ID,
        )
        entries = _consolidate_feature_pair(
            entries,
            (
                VIEWER_MOTION_PATH_SMOOTH_BRUSH_FEATURE_ID,
                VIEWER_MOTION_PATH_GRAB_BRUSH_FEATURE_ID,
            ),
            "Motion Path Brush",
            VIEWER_MOTION_PATH_BRUSH_FEATURE_ID,
        )
    return entries


def validate_quick_favorites_settings(values=None):
    """Merge partial settings with defaults and return validated data."""
    values = values if isinstance(values, dict) else {}
    incoming_contexts = values.get("contexts")
    if incoming_contexts is None:
        incoming_contexts = {}
    if not isinstance(incoming_contexts, dict):
        raise ValueError("Quick Favorites contexts must be an object")

    incoming_version = values.get("version", 0)
    try:
        incoming_version = int(incoming_version)
    except (TypeError, ValueError):
        incoming_version = 0
    contexts = {}
    for context in CONTEXTS:
        entries = incoming_contexts.get(
            context,
            copy.deepcopy(DEFAULT_CONTEXTS[context]),
        )
        contexts[context] = _normalize_entries(entries)
    if incoming_version < 3:
        contexts[CONTEXT_TIMELINE] = _migrate_timeline_entries(
            contexts[CONTEXT_TIMELINE]
        )
    if incoming_version < SETTINGS_VERSION:
        contexts[CONTEXT_VIEWER] = _migrate_viewer_entries(
            contexts[CONTEXT_VIEWER],
            incoming_version=incoming_version,
        )
        contexts[CONTEXT_FCURVES] = _migrate_fcurves_entries(
            contexts[CONTEXT_FCURVES],
            incoming_version=incoming_version,
        )
    return {"version": SETTINGS_VERSION, "contexts": contexts}

def _feature_matches_qf_context(feature, context_name):
    fid = str(getattr(feature, "id", "") or "")
    cat = str(getattr(feature, "category", "") or "").lower()
    if context_name == CONTEXT_FCURVES:
        return fid.startswith("fcurves.") or cat == "fcurves"
    if context_name == CONTEXT_VIEWER:
        return (
            fid.startswith("viewer.")
            or fid.startswith("transform.")
            or fid.startswith("objects.")
            or fid
            in (
                FCURVE_CONTACT_LOCK_FEATURE_ID,
                FCURVE_KNEE_POP_FEATURE_ID,
                FCURVE_LIMB_POP_SCULPT_FEATURE_ID,
            )
        )
    if context_name == CONTEXT_TIMELINE:
        return fid.startswith("animation.timeline_")
    return True


def filter_entries_for_bundle(manager, entries, context_name=None):
    """Hide unbundled feature entries while strictly preserving Quick Favorites context."""
    if not isinstance(getattr(manager, "bundle_manifest", None), dict):
        return tuple(entries)
    has_feature = getattr(manager, "has_feature", None)
    pair_fallbacks = {
        FCURVE_UNIFIED_BRUSH_FEATURE_ID: (
            ("FCurve Smooth Brush", FCURVE_BRUSH_FEATURE_ID),
            ("FCurve Grab Brush", FCURVE_GRAB_BRUSH_FEATURE_ID),
        ),
        VIEWER_MOTION_PATH_BRUSH_FEATURE_ID: (
            ("Motion Path Smooth Brush", VIEWER_MOTION_PATH_SMOOTH_BRUSH_FEATURE_ID),
            ("Motion Path Grab Brush", VIEWER_MOTION_PATH_GRAB_BRUSH_FEATURE_ID),
        ),
    }
    kept = []
    has_any_feature = False
    for entry in entries:
        kind = entry.get("kind")
        if kind == "separator":
            if kept and kept[-1].get("kind") != "separator":
                kept.append(entry)
            continue
        if kind == "feature":
            target = entry.get("target")
            if callable(has_feature) and not has_feature(target):
                substitutes = pair_fallbacks.get(target)
                if substitutes:
                    for sub_label, sub_id in substitutes:
                        if has_feature(sub_id):
                            kept.append(
                                {
                                    "kind": "feature",
                                    "label": sub_label,
                                    "target": sub_id,
                                }
                            )
                            has_any_feature = True
                continue
            has_any_feature = True
        kept.append(entry)
    while kept and kept[-1].get("kind") == "separator":
        kept.pop()
    if not has_any_feature and context_name is not None:
        catalog_fn = getattr(manager, "catalog_features", None)
        fallback_features = [
            f
            for f in (catalog_fn() if callable(catalog_fn) else ())
            if f.kind in ("command", "tool")
            and f.id not in ("ui.quick_favorites", "ui.motion_blender_topbar_menu")
            and _feature_matches_qf_context(f, context_name)
        ]
        if fallback_features:
            if kept:
                kept.append({"kind": "separator"})
            for f in fallback_features:
                kept.append(
                    {"kind": "feature", "label": f.name, "target": f.id}
                )
    return tuple(kept)
