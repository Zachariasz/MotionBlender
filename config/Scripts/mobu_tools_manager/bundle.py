"""Bundle manifest loading, filtering, and merge helpers.

When ``bundle_manifest.json`` is absent (the default full repository checkout),
every helper reports full-installation semantics so existing behavior and tests
remain 100% unchanged.
"""

from __future__ import absolute_import

import json
import os


MANIFEST_FILENAME = "bundle_manifest.json"
MANIFEST_VERSION = 1
HOTKEYS_MODES = ("safe", "enabled", "menu_only")
TOOLBAR_NAMES = ("story", "viewer", "fcurves")

# Resident InputRouter shortcuts that intercept keypresses before MotionBuilder's
# Keyboard/*.txt profile. Used for preflight and first-run conflict detection.
RESIDENT_HOTKEY_BINDINGS = {
    "transform.move_camera_plane": ("{NONE:G*DN}",),
    "transform.rotate_mouse_orbit": ("{NONE:R*DN}",),
    "transform.scale_mouse_distance": ("{NONE:S*DN}",),
    "viewer.toggle_global_local_reference": ("{NONE:X*DN}",),
    "viewer.display_mode_menu": ("{NONE:Z*DN}",),
    "animation.playback_frame_mode_menu": ("{NONE:`*DN}",),
    "selection.deselect_all": ("{NONE:A*DN}",),
    "fcurves.flatten_keys": ("{SHFT:V*DN}",),
    "fcurves.warp_curve": ("{SHFT:W*DN}",),
    "viewer.motion_path_time_offset": ("{SHFT:M*DN}",),
    "objects.parent_child_constraint": ("{CTRL:P*DN}",),
    "objects.parent_child_manage": ("{ALT:P*DN}",),
    "input.timeline_navigation_hotkeys": (
        "{SHFT:UP*DN}",
        "{SHFT:DOWN*DN}",
        "{SHFT:LEFT*DN}",
        "{SHFT:RIGHT*DN}",
        "{CTRL:UP*DN}",
        "{CTRL:DOWN*DN}",
        "{CTRL:LEFT*DN}",
        "{CTRL:RIGHT*DN}",
        "{CTRL:M*DN}",
        "{ALT:UP*DN}",
        "{ALT:DOWN*DN}",
    ),
}


def package_root_dir(package_root=None):
    if package_root:
        return os.path.abspath(package_root)
    return os.path.dirname(os.path.abspath(__file__))


def manifest_path(package_root=None):
    return os.path.join(package_root_dir(package_root), MANIFEST_FILENAME)


def load_bundle_manifest(package_root=None):
    """Return parsed ``bundle_manifest.json`` dict, or ``None`` for full installs."""
    path = manifest_path(package_root)
    if not os.path.isfile(path):
        return None
    try:
        with open(path, "r", encoding="utf-8-sig") as stream:
            data = json.load(stream)
    except Exception:
        return None
    if not isinstance(data, dict):
        return None
    return normalize_manifest(data)


def normalize_manifest(data):
    """Return a validated copy of a bundle manifest dictionary."""
    raw = dict(data or {})
    features = []
    seen = set()
    for item in raw.get("features") or ():
        fid = str(item or "").strip()
        if fid and fid not in seen:
            seen.add(fid)
            features.append(fid)

    raw_toolbars = raw.get("toolbars")
    if not isinstance(raw_toolbars, dict):
        raw_toolbars = {}
    toolbars = {}
    for name in TOOLBAR_NAMES:
        toolbars[name] = bool(raw_toolbars.get(name, False))

    mode = str(raw.get("hotkeys_mode") or "safe").strip().lower()
    if mode not in HOTKEYS_MODES:
        mode = "safe"

    menu_title = str(raw.get("menu_title") or "Motion Blender").strip()
    if not menu_title:
        menu_title = "Motion Blender"

    supported_mb = [
        str(ver).strip()
        for ver in (raw.get("supported_mb_versions") or ())
        if str(ver).strip()
    ]
    merged_bundles = [
        str(name).strip()
        for name in (raw.get("merged_bundles") or ())
        if str(name).strip()
    ]

    result = {
        "version": int(raw.get("version") or MANIFEST_VERSION),
        "bundle_name": str(raw.get("bundle_name") or "MotionBlenderBundle").strip(),
        "bundle_version": str(raw.get("bundle_version") or "1.0.0").strip(),
        "created_utc": str(raw.get("created_utc") or "").strip(),
        "min_python": str(raw.get("min_python") or "3.9").strip(),
        "supported_mb_versions": supported_mb,
        "menu_title": menu_title,
        "hotkeys_mode": mode,
        "features": features,
        "toolbars": toolbars,
    }
    if merged_bundles:
        result["merged_bundles"] = merged_bundles
    return result


def is_bundled(manifest=None, package_root=None):
    if manifest is None:
        manifest = load_bundle_manifest(package_root)
    return isinstance(manifest, dict)


def allowed_feature_ids(manifest=None, package_root=None):
    """Return frozenset of bundled feature IDs, or ``None`` for full installs."""
    if manifest is None:
        manifest = load_bundle_manifest(package_root)
    if not isinstance(manifest, dict):
        return None
    return frozenset(manifest.get("features") or ())


def toolbar_enabled(name, manifest=None, package_root=None):
    """Return True if a manager toolbar controller should start."""
    if manifest is None:
        manifest = load_bundle_manifest(package_root)
    if not isinstance(manifest, dict):
        return True
    toolbars = manifest.get("toolbars") or {}
    return bool(toolbars.get(str(name), False))


def hotkeys_mode(manifest=None, package_root=None):
    """Return active hotkey policy ('safe', 'enabled', or 'menu_only')."""
    if manifest is None:
        manifest = load_bundle_manifest(package_root)
    if not isinstance(manifest, dict):
        return "enabled"
    mode = str(manifest.get("hotkeys_mode") or "safe").strip().lower()
    return mode if mode in HOTKEYS_MODES else "safe"


def bundle_menu_title(manifest=None, package_root=None):
    if manifest is None:
        manifest = load_bundle_manifest(package_root)
    if not isinstance(manifest, dict):
        return "Motion Blender"
    return str(manifest.get("menu_title") or "Motion Blender").strip() or "Motion Blender"


def _parse_version_tuple(text):
    parts = []
    for piece in str(text or "").split("."):
        try:
            parts.append(int(piece))
        except ValueError:
            parts.append(0)
    return tuple(parts or [3, 9])


def merge_manifests(existing, incoming):
    """Deterministically merge two bundle manifests (existing + incoming)."""
    left = normalize_manifest(existing)
    right = normalize_manifest(incoming)

    features = list(left["features"])
    seen = set(features)
    for fid in right["features"]:
        if fid not in seen:
            seen.add(fid)
            features.append(fid)

    toolbars = {}
    for name in TOOLBAR_NAMES:
        toolbars[name] = bool(
            left["toolbars"].get(name, False)
            or right["toolbars"].get(name, False)
        )

    min_python = (
        left["min_python"]
        if _parse_version_tuple(left["min_python"])
        >= _parse_version_tuple(right["min_python"])
        else right["min_python"]
    )

    if left["supported_mb_versions"] and right["supported_mb_versions"]:
        right_set = set(right["supported_mb_versions"])
        supported_mb = [
            ver for ver in left["supported_mb_versions"] if ver in right_set
        ]
    else:
        supported_mb = (
            right["supported_mb_versions"] or left["supported_mb_versions"]
        )

    merged_names = []
    for candidate in (
        list(left.get("merged_bundles") or [left["bundle_name"]])
        + list(right.get("merged_bundles") or [right["bundle_name"]])
    ):
        if candidate and candidate not in merged_names:
            merged_names.append(candidate)

    # Preserve safer hotkey mode if either manifest requests safe/menu_only.
    mode_rank = {"menu_only": 2, "safe": 1, "enabled": 0}
    mode = (
        left["hotkeys_mode"]
        if mode_rank.get(left["hotkeys_mode"], 1)
        >= mode_rank.get(right["hotkeys_mode"], 1)
        else right["hotkeys_mode"]
    )

    return normalize_manifest(
        {
            "version": max(left["version"], right["version"]),
            "bundle_name": right["bundle_name"],
            "bundle_version": right["bundle_version"],
            "created_utc": right["created_utc"] or left["created_utc"],
            "min_python": min_python,
            "supported_mb_versions": supported_mb,
            "menu_title": right["menu_title"] or left["menu_title"],
            "hotkeys_mode": mode,
            "features": features,
            "toolbars": toolbars,
            "merged_bundles": merged_names,
        }
    )


def resident_bindings_for_feature(feature):
    """Return tuple of MotionBuilder binding tokens intercepted by a resident feature."""
    fid = getattr(feature, "id", str(feature))
    explicit = RESIDENT_HOTKEY_BINDINGS.get(fid)
    if explicit:
        return tuple(explicit)
    default_shortcut = str(getattr(feature, "default_shortcut", "") or "").strip()
    if default_shortcut and getattr(feature, "resident", False):
        return tuple(
            part.strip()
            for part in default_shortcut.split("|")
            if part.strip()
        )
    return ()
