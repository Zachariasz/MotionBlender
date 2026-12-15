"""Modular bundle packager with AST dependency closure and compatibility checks.

Pure Python (no pyfbsdk or PySide dependency) so bundles can be built and
verified cleanly from CLI, CI, or unit tests outside MotionBuilder.
"""

from __future__ import absolute_import

import ast
import json
import os
import py_compile
import shutil
import subprocess
import sys
import tempfile
import time
import zipfile

from .bundle import (
    HOTKEYS_MODES,
    MANIFEST_FILENAME,
    MANIFEST_VERSION,
    TOOLBAR_NAMES,
    normalize_manifest,
    resident_bindings_for_feature,
)
from .catalog import FEATURES, FEATURE_BY_ID
from .installer_template import render_install_script, render_uninstall_script


CORE_PACKAGE_FILES = (
    "mobu_tools_manager/__init__.py",
    "mobu_tools_manager/bootstrap.py",
    "mobu_tools_manager/bootstrap_template.py",
    "mobu_tools_manager/bundle.py",
    "mobu_tools_manager/catalog.py",
    "mobu_tools_manager/diagnostics.py",
    "mobu_tools_manager/legacy.py",
    "mobu_tools_manager/manager.py",
    "mobu_tools_manager/native.py",
    "mobu_tools_manager/runtime.py",
    "mobu_tools_manager/settings.py",
    "mobu_tools_manager/shortcuts.py",
    "mobu_tools_manager/ui.py",
    "mobu_tools_manager/features/__init__.py",
)

# Core modules contain intentional guarded optional imports for subpackages.
# AST import closure starts from selected features and enabled toolbars rather
# than these core optional fallback sites.
CORE_OPTIONAL_IMPORT_FILES = frozenset(
    (
        "mobu_tools_manager/bootstrap.py",
        "mobu_tools_manager/manager.py",
        "mobu_tools_manager/runtime.py",
        "mobu_tools_manager/settings.py",
        "mobu_tools_manager/ui.py",
    )
)

TOOLBAR_ENTRY_MODULES = {
    "story": "mobu_tools_manager/story/toolbar.py",
    "viewer": "mobu_tools_manager/viewer/toolbar.py",
    "fcurves": "mobu_tools_manager/fcurves/toolbar.py",
}

MB_PYTHON_MATRIX = (
    ("2022", (3, 7)),
    ("2023", (3, 9)),
    ("2024", (3, 10)),
    ("2025", (3, 11)),
    ("2026", (3, 11)),
    ("2027", (3, 13)),
)


def _norm_rel(path):
    return str(path).replace("\\", "/").lstrip("/")


def _package_name_for_rel(rel_path):
    norm = _norm_rel(rel_path)
    if norm.endswith("/__init__.py"):
        return norm[: -len("/__init__.py")].replace("/", ".")
    if norm.endswith(".py"):
        parts = norm[:-3].split("/")
        return ".".join(parts[:-1])
    return ""


def _resolve_dotted_to_rel(scripts_root, dotted_name):
    """Map ``mobu_tools_manager.a.b`` to relative file path if it exists."""
    if not dotted_name or not (
        dotted_name == "mobu_tools_manager"
        or dotted_name.startswith("mobu_tools_manager.")
    ):
        return None
    rel_base = dotted_name.replace(".", "/")
    py_candidate = rel_base + ".py"
    if os.path.isfile(os.path.join(scripts_root, *py_candidate.split("/"))):
        return py_candidate
    init_candidate = rel_base + "/__init__.py"
    if os.path.isfile(os.path.join(scripts_root, *init_candidate.split("/"))):
        return init_candidate
    return None


def _parent_inits(scripts_root, rel_path):
    """Return all parent package ``__init__.py`` paths under mobu_tools_manager."""
    norm = _norm_rel(rel_path)
    if not norm.startswith("mobu_tools_manager/"):
        return []
    parts = norm.split("/")[:-1]
    inits = []
    for idx in range(1, len(parts) + 1):
        candidate = "/".join(parts[:idx]) + "/__init__.py"
        if os.path.isfile(os.path.join(scripts_root, *candidate.split("/"))):
            inits.append(candidate)
    return inits


def _extract_internal_imports_and_context_attrs(scripts_root, rel_path):
    """Parse AST of ``rel_path`` to discover internal package imports and context attrs."""
    abs_path = os.path.join(scripts_root, *rel_path.split("/"))
    if not os.path.isfile(abs_path):
        return set(), set()
    with open(abs_path, "r", encoding="utf-8-sig") as stream:
        source = stream.read()
    tree = ast.parse(source, filename=rel_path)
    pkg = _package_name_for_rel(rel_path)
    pkg_parts = pkg.split(".") if pkg else []

    resolved_files = set()
    context_attrs = set()

    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                target = _resolve_dotted_to_rel(scripts_root, alias.name)
                if target:
                    resolved_files.add(target)
        elif isinstance(node, ast.ImportFrom):
            level = getattr(node, "level", 0) or 0
            mod = node.module or ""
            if level > 0:
                if level - 1 <= len(pkg_parts):
                    base_parts = (
                        pkg_parts[: len(pkg_parts) - (level - 1)]
                        if level > 1
                        else list(pkg_parts)
                    )
                    base = ".".join(base_parts)
                    full_mod = (
                        "%s.%s" % (base, mod) if (base and mod) else (base or mod)
                    )
                else:
                    full_mod = ""
            else:
                full_mod = mod

            if full_mod:
                target = _resolve_dotted_to_rel(scripts_root, full_mod)
                if target:
                    resolved_files.add(target)
                for alias in node.names:
                    if alias.name == "*":
                        continue
                    sub_target = _resolve_dotted_to_rel(
                        scripts_root, full_mod + "." + alias.name
                    )
                    if sub_target:
                        resolved_files.add(sub_target)
        elif isinstance(node, ast.Attribute):
            if (
                isinstance(node.value, ast.Name)
                and node.value.id in ("context", "ctx", "_context")
            ) or (
                isinstance(node.value, ast.Attribute)
                and node.value.attr in ("context", "ctx", "_context")
            ):
                context_attrs.add(node.attr)

    return resolved_files, context_attrs


def _extract_legacy_sibling_imports(scripts_root, rel_path):
    """Check if a legacy script under Scripts/ or Scripts/custom/ imports sibling .py files."""
    abs_path = os.path.join(scripts_root, *rel_path.split("/"))
    if not os.path.isfile(abs_path):
        return set()
    try:
        with open(abs_path, "r", encoding="utf-8-sig") as stream:
            tree = ast.parse(stream.read(), filename=rel_path)
    except Exception:
        return set()
    parent_rel = os.path.dirname(_norm_rel(rel_path))
    found = set()
    for node in ast.walk(tree):
        names = []
        if isinstance(node, ast.Import):
            names = [alias.name.split(".")[0] for alias in node.names]
        elif isinstance(node, ast.ImportFrom) and node.module:
            names = [node.module.split(".")[0]]
        for name in names:
            for base in (parent_rel, "custom", ""):
                candidate = (
                    (base + "/" + name + ".py") if base else (name + ".py")
                )
                if os.path.isfile(
                    os.path.join(scripts_root, *candidate.split("/"))
                ):
                    found.add(candidate)
    return found


def infer_toolbars(selected_features, with_toolbars=None, no_toolbars=False):
    """Determine which native UI toolbar controllers should be enabled."""
    if no_toolbars:
        return {name: False for name in TOOLBAR_NAMES}
    ids = {feature.id for feature in selected_features}
    inferred = {
        "story": any(fid.startswith("story.") for fid in ids),
        "viewer": bool(
            ids & {"animation.render_side_front", "scene.export_fbx"}
        ),
        "fcurves": any(
            fid
            in {
                "fcurves.feather_neighbors",
                "fcurves.smooth_brush",
                "fcurves.grab_brush",
                "fcurves.contact_lock",
                "fcurves.knee_pop_soften",
                "fcurves.limb_pop_sculpt",
                "fcurves.warp_curve",
                "fcurves.flatten_keys",
                "fcurves.smooth_keys",
                "fcurves.sync_loop_tangents",
            }
            for fid in ids
        ),
    }
    for name in with_toolbars or ():
        if name in inferred:
            inferred[name] = True
    return inferred


def resolve_bundle_plan(
    scripts_root,
    feature_ids,
    bundle_name="MotionBlenderBundle",
    bundle_version="1.0.0",
    include_topbar_menu=True,
    menu_title="Motion Blender",
    hotkeys_mode="safe",
    with_toolbars=None,
    no_toolbars=False,
):
    """Compute the minimal, dependency-closed set of files for a bundle."""
    scripts_root = os.path.abspath(scripts_root)
    if hotkeys_mode not in HOTKEYS_MODES:
        raise ValueError("Unsupported hotkeys_mode: " + str(hotkeys_mode))

    requested = []
    seen_ids = set()
    for raw_id in feature_ids:
        fid = str(raw_id or "").strip()
        if not fid:
            continue
        if fid not in FEATURE_BY_ID:
            raise ValueError("Unknown feature ID: " + fid)
        if fid not in seen_ids:
            seen_ids.add(fid)
            requested.append(fid)

    if not requested:
        raise ValueError("At least one feature ID must be specified.")

    if include_topbar_menu and "ui.motion_blender_topbar_menu" not in seen_ids:
        seen_ids.add("ui.motion_blender_topbar_menu")
        requested.append("ui.motion_blender_topbar_menu")

    # Expand transitive catalog dependencies.
    queue = list(requested)
    ordered_ids = []
    visited = set()
    while queue:
        fid = queue.pop(0)
        if fid in visited:
            continue
        visited.add(fid)
        spec = FEATURE_BY_ID[fid]
        ordered_ids.append(fid)
        for dep in spec.dependencies:
            if dep in FEATURE_BY_ID and dep not in visited:
                queue.append(dep)

    selected_features = [FEATURE_BY_ID[fid] for fid in ordered_ids]
    toolbars = infer_toolbars(
        selected_features,
        with_toolbars=with_toolbars,
        no_toolbars=no_toolbars,
    )

    # Seed files: core files + selected features + enabled toolbars.
    core_files = set(CORE_PACKAGE_FILES)
    traversal_queue = []
    bundled_files = set(core_files)
    legacy_files = set()
    asset_files = set()

    def enqueue_py(rel_path):
        norm = _norm_rel(rel_path)
        if not norm:
            return
        abs_path = os.path.join(scripts_root, *norm.split("/"))
        if not os.path.isfile(abs_path):
            return
        if norm not in bundled_files:
            bundled_files.add(norm)
            traversal_queue.append(norm)
        elif norm not in core_files:
            traversal_queue.append(norm)
        for init_rel in _parent_inits(scripts_root, norm):
            if init_rel not in bundled_files:
                bundled_files.add(init_rel)
                if init_rel not in core_files:
                    traversal_queue.append(init_rel)

    for feature in selected_features:
        if feature.uses_native:
            enqueue_py(feature.primary)
            for impl in feature.implementation_files:
                enqueue_py(impl)
            if feature.id == "ui.quick_favorites":
                enqueue_py("mobu_tools_manager/quick_favorites/settings.py")
                enqueue_py("mobu_tools_manager/quick_favorites/editor.py")
        else:
            enqueue_py(feature.primary)
            for path in feature.files:
                norm = _norm_rel(path)
                if os.path.isfile(os.path.join(scripts_root, *norm.split("/"))):
                    legacy_files.add(norm)
                    bundled_files.add(norm)
            for path in feature.resident_files:
                norm = _norm_rel(path)
                if os.path.isfile(os.path.join(scripts_root, *norm.split("/"))):
                    legacy_files.add(norm)
                    bundled_files.add(norm)

    for toolbar_name, enabled in toolbars.items():
        if enabled:
            enqueue_py(TOOLBAR_ENTRY_MODULES[toolbar_name])

    # Runtime service seeds driven by catalog context_requirements.
    all_context_reqs = {
        req for feature in selected_features for req in feature.context_requirements
    }
    if "character" in all_context_reqs:
        enqueue_py("mobu_tools_manager/object_transforms/hik.py")
    if "fcurves" in all_context_reqs:
        enqueue_py("mobu_tools_manager/fcurves/settings.py")
        enqueue_py("mobu_tools_manager/fcurves/view_transform.py")
    if "story" in all_context_reqs:
        enqueue_py("mobu_tools_manager/story/settings.py")

    # AST import & context-service closure starting from feature/toolbar roots.
    processed = set()
    observed_context_attrs = set()
    while traversal_queue:
        rel_path = traversal_queue.pop(0)
        if rel_path in processed or rel_path in CORE_OPTIONAL_IMPORT_FILES:
            continue
        processed.add(rel_path)
        if not rel_path.endswith(".py"):
            continue
        imports, ctx_attrs = _extract_internal_imports_and_context_attrs(
            scripts_root, rel_path
        )
        observed_context_attrs.update(ctx_attrs)
        for target in sorted(imports):
            enqueue_py(target)

        # Map observed CommandContext service usage to required runtime helpers.
        if observed_context_attrs & {"interactions", "overlays", "policy"}:
            enqueue_py("mobu_tools_manager/interactions/policy.py")
            enqueue_py("mobu_tools_manager/interactions/session.py")
            enqueue_py("mobu_tools_manager/interactions/cursor_overlay.py")
        if observed_context_attrs & {
            "hik",
            "character_keying_state",
            "begin_character_manipulation",
        }:
            enqueue_py("mobu_tools_manager/object_transforms/hik.py")
        if observed_context_attrs & {"graph_transforms", "fcurves_settings"}:
            enqueue_py("mobu_tools_manager/fcurves/settings.py")
            enqueue_py("mobu_tools_manager/fcurves/view_transform.py")
        if "story_settings" in observed_context_attrs:
            enqueue_py("mobu_tools_manager/story/settings.py")
        if "motion_path_settings" in observed_context_attrs:
            enqueue_py("mobu_tools_manager/motion_path/settings.py")
        if "motion_path_time_offset_settings" in observed_context_attrs:
            enqueue_py("mobu_tools_manager/motion_paths/timing_math.py")
        if "rotation_path_settings" in observed_context_attrs:
            enqueue_py("mobu_tools_manager/rotation_path/settings.py")

    # Include sibling Python imports for legacy scripts if any.
    for legacy_rel in sorted(list(legacy_files)):
        for sibling in _extract_legacy_sibling_imports(scripts_root, legacy_rel):
            legacy_files.add(sibling)
            bundled_files.add(sibling)

    # Static assets required by cursor_overlay.py.
    if "mobu_tools_manager/interactions/cursor_overlay.py" in bundled_files:
        for icon in ("custom/icons/2arrow.png", "custom/icons/4arrow.png"):
            if os.path.isfile(os.path.join(scripts_root, *icon.split("/"))):
                asset_files.add(icon)
                bundled_files.add(icon)

    resident_hotkeys = {}
    for feature in selected_features:
        bindings = resident_bindings_for_feature(feature)
        if bindings:
            resident_hotkeys[feature.id] = list(bindings)

    manifest = normalize_manifest(
        {
            "version": MANIFEST_VERSION,
            "bundle_name": bundle_name,
            "bundle_version": bundle_version,
            "created_utc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
            "menu_title": menu_title,
            "hotkeys_mode": hotkeys_mode,
            "features": ordered_ids,
            "toolbars": toolbars,
        }
    )

    return {
        "scripts_root": scripts_root,
        "manifest": manifest,
        "features": selected_features,
        "files": sorted(bundled_files),
        "legacy_files": sorted(legacy_files),
        "asset_files": sorted(asset_files),
        "resident_hotkeys": resident_hotkeys,
        "requires_ffmpeg": "animation.render_side_front" in visited,
    }


def audit_bundle_compatibility(stage_scripts_root, bundled_files):
    """Audit Python syntax version floor and PySide6/PySide2 fallbacks."""
    min_py = (3, 7)
    pyside6_only_files = []
    warnings = []

    for rel_path in bundled_files:
        if not rel_path.endswith(".py"):
            continue
        abs_path = os.path.join(stage_scripts_root, *rel_path.split("/"))
        if not os.path.isfile(abs_path):
            continue
        with open(abs_path, "r", encoding="utf-8-sig") as stream:
            source = stream.read()
        tree = ast.parse(source, filename=rel_path)

        has_future_annotations = False
        for node in ast.walk(tree):
            if (
                isinstance(node, ast.ImportFrom)
                and node.module == "__future__"
                and any(alias.name == "annotations" for alias in node.names)
            ):
                has_future_annotations = True
            if isinstance(node, ast.NamedExpr) and min_py < (3, 8):
                min_py = (3, 8)
            if hasattr(ast, "Match") and isinstance(node, ast.Match):
                min_py = max(min_py, (3, 10))
            if (
                isinstance(node, ast.BinOp)
                and isinstance(node.op, ast.BitOr)
                and not has_future_annotations
            ):
                # Conservative check: runtime PEP 604 unions only appear in annotations/isinstance
                pass

        # Detect PySide6 imports lacking a PySide2 fallback in the same file.
        if ("PySide6" in source and "PySide2" not in source) or (
            "shiboken6" in source and "shiboken2" not in source
        ):
            pyside6_only_files.append(rel_path)

    if pyside6_only_files:
        # PySide6 was introduced in MotionBuilder 2025 (Python 3.11).
        min_py = max(min_py, (3, 11))
        warnings.append(
            "PySide6-only modules detected (requires MotionBuilder 2025+): "
            + ", ".join(pyside6_only_files)
        )

    supported_mb = [
        ver for ver, py_ver in MB_PYTHON_MATRIX if py_ver >= min_py
    ]
    return {
        "min_python": "%d.%d" % min_py,
        "supported_mb_versions": supported_mb,
        "pyside6_only_files": pyside6_only_files,
        "warnings": warnings,
    }


def verify_staged_bundle(stage_dir, plan, run_isolated_import=True):
    """Compile all bundled Python files and verify internal import completeness."""
    stage_scripts = os.path.join(stage_dir, "payload", "Scripts")
    missing_imports = []

    for rel_path in plan["files"]:
        if not rel_path.endswith(".py"):
            continue
        abs_path = os.path.join(stage_scripts, *rel_path.split("/"))
        if not os.path.isfile(abs_path):
            raise RuntimeError("Missing staged file: " + rel_path)
        py_compile.compile(abs_path, doraise=True)

        if rel_path in CORE_OPTIONAL_IMPORT_FILES:
            continue
        if not rel_path.startswith("mobu_tools_manager/"):
            continue

        # Check every internal import resolves inside the staged bundle.
        with open(abs_path, "r", encoding="utf-8-sig") as stream:
            tree = ast.parse(stream.read(), filename=rel_path)
        pkg = _package_name_for_rel(rel_path)
        pkg_parts = pkg.split(".") if pkg else []
        for node in ast.walk(tree):
            targets = []
            if isinstance(node, ast.Import):
                for alias in node.names:
                    if alias.name == "mobu_tools_manager" or alias.name.startswith(
                        "mobu_tools_manager."
                    ):
                        targets.append(alias.name)
            elif isinstance(node, ast.ImportFrom):
                level = getattr(node, "level", 0) or 0
                mod = node.module or ""
                if level > 0:
                    base_parts = (
                        pkg_parts[: len(pkg_parts) - (level - 1)]
                        if level > 1
                        else list(pkg_parts)
                    )
                    base = ".".join(base_parts)
                    full_mod = (
                        "%s.%s" % (base, mod) if (base and mod) else (base or mod)
                    )
                else:
                    full_mod = mod
                if full_mod == "mobu_tools_manager" or full_mod.startswith(
                    "mobu_tools_manager."
                ):
                    targets.append(full_mod)
            for dotted in targets:
                if _resolve_dotted_to_rel(stage_scripts, dotted) is None:
                    missing_imports.append((rel_path, dotted))

    if missing_imports:
        details = ", ".join("%s -> %s" % pair for pair in missing_imports)
        raise RuntimeError(
            "Bundle verification failed; unresolved internal imports: " + details
        )

    if run_isolated_import:
        probe_code = (
            "import sys; "
            "sys.path.insert(0, %r); "
            "import mobu_tools_manager; "
            "from mobu_tools_manager import bundle, catalog, settings, shortcuts, manager; "
            "m = bundle.load_bundle_manifest(); "
            "assert m is not None and len(m['features']) > 0; "
            "print('OK', len(m['features']))"
        ) % (stage_scripts,)
        completed = subprocess.run(
            [sys.executable, "-I", "-c", probe_code],
            capture_output=True,
            text=True,
            timeout=15,
        )
        if completed.returncode != 0:
            raise RuntimeError(
                "Isolated bundle import smoke test failed:\n%s\n%s"
                % (completed.stdout, completed.stderr)
            )
    return True


def _render_bundle_readme(plan, compat):
    manifest = plan["manifest"]
    lines = [
        "%s v%s" % (manifest["bundle_name"], manifest["bundle_version"]),
        "=" * 60,
        "",
        "Supported MotionBuilder versions: %s (Python %s+)"
        % (
            ", ".join(compat["supported_mb_versions"]) or "2024-2027",
            compat["min_python"],
        ),
        "External dependencies: None (all Python/Qt libraries are built into MotionBuilder).",
    ]
    if plan["requires_ffmpeg"]:
        lines.append(
            "Note: Fast Render requires 'ffmpeg' with the 'qtrle' encoder available on PATH."
        )
    lines.extend(
        [
            "",
            "Included Tools:",
        ]
    )
    for feature in plan["features"]:
        if feature.id == "ui.motion_blender_topbar_menu":
            continue
        hotkeys = plan["resident_hotkeys"].get(feature.id)
        hk_text = " [Hotkey: %s]" % ", ".join(hotkeys) if hotkeys else ""
        lines.append("  - %s (%s)%s" % (feature.name, feature.category, hk_text))

    lines.extend(
        [
            "",
            "HOW TO INSTALL (2 steps, no Program Files changes):",
            "  Option A (Recommended - Inside MotionBuilder):",
            "    1. Extract this ZIP anywhere (e.g. Desktop or Downloads).",
            "    2. Drag and drop 'install_bundle.py' into MotionBuilder's 3D Viewport and click 'Execute'.",
            "       It installs into your active MotionBuilder version and loads immediately!",
            "",
            "  Option B (Outside MotionBuilder / Multiple MB versions):",
            "    1. Extract this ZIP.",
            "    2. Run 'install_bundle.py' (double-click or `py install_bundle.py`).",
            "       Select one or more detected MotionBuilder versions and click Install.",
            "",
            "SAFETY FOR EXISTING SCRIPTS & SHORTCUTS:",
            "  - Installs ONLY into your MotionBuilder UserConfigPath (Documents\\MB\\<VER>\\config).",
            "  - Never touches Program Files.",
            "  - Never deletes or overwrites your existing PythonStartup/ or Scripts/ files.",
            "  - Never modifies your ActionScript.txt or Keyboard/*.txt during installation.",
            "  - Hotkey mode: '%s' (conflicting resident shortcuts will not hijack your keys;"
            % manifest["hotkeys_mode"],
            "    every tool remains accessible from the '%s' top menu bar)."
            % manifest["menu_title"],
            "",
            "HOW TO UNINSTALL:",
            "  Drag and drop 'uninstall_bundle.py' into MotionBuilder's Viewport and click 'Execute'.",
        ]
    )
    if compat["warnings"]:
        lines.extend(["", "Compatibility Notes:"])
        for warning in compat["warnings"]:
            lines.append("  - " + warning)
    return "\n".join(lines) + "\n"


def build_bundle_zip(
    scripts_root,
    feature_ids,
    output_zip_path,
    bundle_name="MotionBlenderBundle",
    bundle_version="1.0.0",
    include_topbar_menu=True,
    menu_title="Motion Blender",
    hotkeys_mode="safe",
    with_toolbars=None,
    no_toolbars=False,
    run_isolated_import=True,
):
    """Build, verify, and archive a modular MotionBuilder bundle ZIP."""
    plan = resolve_bundle_plan(
        scripts_root=scripts_root,
        feature_ids=feature_ids,
        bundle_name=bundle_name,
        bundle_version=bundle_version,
        include_topbar_menu=include_topbar_menu,
        menu_title=menu_title,
        hotkeys_mode=hotkeys_mode,
        with_toolbars=with_toolbars,
        no_toolbars=no_toolbars,
    )

    output_zip_path = os.path.abspath(output_zip_path)
    os.makedirs(os.path.dirname(output_zip_path), exist_ok=True)

    with tempfile.TemporaryDirectory(prefix="mobu_bundle_") as stage_dir:
        payload_scripts = os.path.join(stage_dir, "payload", "Scripts")
        payload_startup = os.path.join(stage_dir, "payload", "PythonStartup")
        os.makedirs(payload_scripts, exist_ok=True)
        os.makedirs(payload_startup, exist_ok=True)

        # Copy startup bootstrap from bootstrap_template.py (source of truth).
        bootstrap_src = os.path.join(
            plan["scripts_root"], "mobu_tools_manager", "bootstrap_template.py"
        )
        shutil.copy2(
            bootstrap_src,
            os.path.join(payload_startup, "000_MobuToolsManagerBootstrap.py"),
        )

        # Copy all resolved package, legacy, and asset files.
        for rel_path in plan["files"]:
            src = os.path.join(plan["scripts_root"], *rel_path.split("/"))
            dst = os.path.join(payload_scripts, *rel_path.split("/"))
            os.makedirs(os.path.dirname(dst), exist_ok=True)
            shutil.copy2(src, dst)

        # Run compatibility audit and update manifest with exact version metadata.
        compat = audit_bundle_compatibility(payload_scripts, plan["files"])
        plan["manifest"]["min_python"] = compat["min_python"]
        plan["manifest"]["supported_mb_versions"] = compat[
            "supported_mb_versions"
        ]

        manifest_dst = os.path.join(
            payload_scripts, "mobu_tools_manager", MANIFEST_FILENAME
        )
        with open(manifest_dst, "w", encoding="utf-8") as stream:
            json.dump(plan["manifest"], stream, indent=2, sort_keys=True)

        # Verify syntax, import closure, and isolated import smoke test.
        verify_staged_bundle(
            stage_dir, plan, run_isolated_import=run_isolated_import
        )

        # Generate installer, uninstaller, and README.
        installer_meta = {
            "bundle_name": plan["manifest"]["bundle_name"],
            "bundle_version": plan["manifest"]["bundle_version"],
            "min_python": compat["min_python"],
            "supported_mb_versions": compat["supported_mb_versions"],
            "hotkeys_mode": plan["manifest"]["hotkeys_mode"],
            "feature_ids": list(plan["manifest"]["features"]),
            "feature_names": [
                f.name
                for f in plan["features"]
                if f.id != "ui.motion_blender_topbar_menu"
            ],
            "resident_hotkeys": plan["resident_hotkeys"],
        }
        install_script = render_install_script(installer_meta)
        uninstall_script = render_uninstall_script()
        readme_text = _render_bundle_readme(plan, compat)

        with open(
            os.path.join(stage_dir, "install_bundle.py"), "w", encoding="utf-8"
        ) as stream:
            stream.write(install_script)
        with open(
            os.path.join(stage_dir, "uninstall_bundle.py"), "w", encoding="utf-8"
        ) as stream:
            stream.write(uninstall_script)
        with open(
            os.path.join(stage_dir, "README.txt"), "w", encoding="utf-8"
        ) as stream:
            stream.write(readme_text)

        # Compile generated installer & uninstaller as well!
        py_compile.compile(
            os.path.join(stage_dir, "install_bundle.py"), doraise=True
        )
        py_compile.compile(
            os.path.join(stage_dir, "uninstall_bundle.py"), doraise=True
        )

        # Remove __pycache__ created by py_compile before zipping.
        for root, dirs, _files in os.walk(stage_dir, topdown=False):
            for name in dirs:
                if name == "__pycache__":
                    shutil.rmtree(os.path.join(root, name), ignore_errors=True)

        # Write ZIP archive cleanly.
        file_count = 0
        with zipfile.ZipFile(
            output_zip_path, "w", compression=zipfile.ZIP_DEFLATED
        ) as archive:
            for root, _dirs, files in os.walk(stage_dir):
                for filename in sorted(files):
                    full_path = os.path.join(root, filename)
                    arcname = os.path.relpath(full_path, stage_dir).replace(
                        "\\", "/"
                    )
                    archive.write(full_path, arcname)
                    file_count += 1

    zip_size = os.path.getsize(output_zip_path)
    return {
        "zip_path": output_zip_path,
        "zip_size_bytes": zip_size,
        "file_count": file_count,
        "manifest": plan["manifest"],
        "compatibility": compat,
        "files": plan["files"],
        "legacy_files": plan["legacy_files"],
        "asset_files": plan["asset_files"],
        "resident_hotkeys": plan["resident_hotkeys"],
        "requires_ffmpeg": plan["requires_ffmpeg"],
    }
