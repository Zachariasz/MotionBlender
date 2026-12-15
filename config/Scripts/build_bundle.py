#!/usr/bin/env python
"""CLI and visual picker for building modular MotionBlender bundle ZIPs.

Examples:
  py build_bundle.py --list
  py build_bundle.py --name FootPinPack --features viewer.foot_pin fcurves.contact_lock
  py build_bundle.py --preset motion_path_suite
  py build_bundle.py --gui
"""

from __future__ import absolute_import

import argparse
import json
import os
import re
import sys
import tempfile


SCRIPTS_ROOT = os.path.dirname(os.path.abspath(__file__))
if SCRIPTS_ROOT not in sys.path:
    sys.path.insert(0, SCRIPTS_ROOT)

from mobu_tools_manager.bundle import HOTKEYS_MODES, TOOLBAR_NAMES, resident_bindings_for_feature
from mobu_tools_manager.bundler import build_bundle_zip, resolve_bundle_plan
from mobu_tools_manager.catalog import FEATURES


DEFAULT_PRESETS_PATH = os.path.join(SCRIPTS_ROOT, "bundle_presets.json")
DEFAULT_DIST_DIR = os.path.join(SCRIPTS_ROOT, "dist")


def load_presets(path=DEFAULT_PRESETS_PATH):
    if not os.path.isfile(path):
        return {}
    with open(path, "r", encoding="utf-8-sig") as stream:
        data = json.load(stream)
    return data if isinstance(data, dict) else {}


def save_presets(presets, path=DEFAULT_PRESETS_PATH):
    """Atomically write presets dict to ``bundle_presets.json``."""
    target = os.path.abspath(path)
    directory = os.path.dirname(target)
    os.makedirs(directory, exist_ok=True)
    fd, tmp_path = tempfile.mkstemp(
        prefix="presets-", suffix=".tmp", dir=directory
    )
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as stream:
            json.dump(presets, stream, indent=2, ensure_ascii=False)
            stream.write("\n")
            stream.flush()
        os.replace(tmp_path, target)
    finally:
        if os.path.exists(tmp_path):
            os.unlink(tmp_path)
    return target


def upsert_preset(
    preset_key,
    feature_ids,
    bundle_name="",
    bundle_version="1.0.0",
    hotkeys_mode="safe",
    menu_title="Motion Blender",
    include_topbar_menu=True,
    path=DEFAULT_PRESETS_PATH,
):
    key = str(preset_key or "").strip()
    if not key:
        raise ValueError("Preset name cannot be empty.")
    if not feature_ids:
        raise ValueError("Select at least one feature to save a preset.")
    presets = load_presets(path)
    spec = {
        "bundle_name": str(bundle_name or key).strip(),
        "bundle_version": str(bundle_version or "1.0.0").strip(),
        "hotkeys_mode": str(hotkeys_mode or "safe").strip(),
        "menu_title": str(menu_title or "Motion Blender").strip(),
        "include_topbar_menu": bool(include_topbar_menu),
        "features": list(feature_ids),
    }
    presets[key] = spec
    save_presets(presets, path)
    return presets


def delete_preset(preset_key, path=DEFAULT_PRESETS_PATH):
    key = str(preset_key or "").strip()
    presets = load_presets(path)
    if key in presets:
        del presets[key]
        save_presets(presets, path)
        return True, presets
    return False, presets


def print_feature_list():
    by_category = {}
    for feature in FEATURES:
        by_category.setdefault(feature.category, []).append(feature)

    total = len(FEATURES)
    print("MotionBuilder Tools Manager Catalog (%d features):" % total)
    print("=" * 78)
    for category, items in by_category.items():
        print("\n[%s] (%d)" % (category, len(items)))
        for feature in items:
            impl = "native" if feature.uses_native else "legacy"
            res = ", resident" if feature.resident else ""
            hotkeys = resident_bindings_for_feature(feature)
            hk = " | hotkey: %s" % ", ".join(hotkeys) if hotkeys else ""
            print(
                "  %-40s %-28s (%s, %s%s)%s"
                % (feature.id, feature.name, feature.kind, impl, res, hk)
            )


def run_gui(presets_path=DEFAULT_PRESETS_PATH):
    import tkinter as tk
    from tkinter import filedialog, messagebox, simpledialog, ttk

    presets = load_presets(presets_path)
    root = tk.Tk()
    root.title("MotionBlender Bundle Builder")
    root.geometry("920x680")

    top = ttk.Frame(root)
    top.pack(fill="x", padx=10, pady=8)

    ttk.Label(top, text="Bundle Name:").grid(row=0, column=0, sticky="w")
    name_var = tk.StringVar(value="CustomToolsPack")
    ttk.Entry(top, textvariable=name_var, width=28).grid(
        row=0, column=1, sticky="w", padx=(4, 14)
    )

    ttk.Label(top, text="Version:").grid(row=0, column=2, sticky="w")
    ver_var = tk.StringVar(value="1.0.0")
    ttk.Entry(top, textvariable=ver_var, width=10).grid(
        row=0, column=3, sticky="w", padx=(4, 14)
    )

    ttk.Label(top, text="Hotkeys:").grid(row=0, column=4, sticky="w")
    hk_var = tk.StringVar(value="safe")
    ttk.Combobox(
        top,
        textvariable=hk_var,
        values=HOTKEYS_MODES,
        state="readonly",
        width=11,
    ).grid(row=0, column=5, sticky="w", padx=(4, 14))

    topbar_var = tk.BooleanVar(value=True)
    ttk.Checkbutton(
        top, text="Include topbar menu", variable=topbar_var
    ).grid(row=0, column=6, sticky="w")

    preset_row = ttk.Frame(root)
    preset_row.pack(fill="x", padx=10, pady=(0, 6))
    ttk.Label(preset_row, text="Preset:").pack(side="left")
    preset_var = tk.StringVar(value="")
    preset_combo = ttk.Combobox(
        preset_row,
        textvariable=preset_var,
        values=sorted(presets.keys()),
        state="readonly",
        width=26,
    )
    preset_combo.pack(side="left", padx=(4, 8))

    ttk.Label(preset_row, text="Filter:").pack(side="left", padx=(12, 4))
    search_var = tk.StringVar(value="")
    ttk.Entry(preset_row, textvariable=search_var, width=30).pack(
        side="left", padx=(0, 8)
    )

    feature_vars = {}
    for feature in FEATURES:
        feature_vars[feature.id] = tk.BooleanVar(value=False)

    # Scrollable checklist of all features grouped by category.
    list_container = ttk.Frame(root)
    list_container.pack(fill="both", expand=True, padx=10, pady=4)

    canvas = tk.Canvas(list_container, highlightthickness=0)
    scrollbar = ttk.Scrollbar(
        list_container, orient="vertical", command=canvas.yview
    )
    scroll_frame = ttk.Frame(canvas)
    scroll_frame.bind(
        "<Configure>",
        lambda _e: canvas.configure(scrollregion=canvas.bbox("all")),
    )
    canvas.create_window((0, 0), window=scroll_frame, anchor="nw")
    canvas.configure(yscrollcommand=scrollbar.set)
    canvas.pack(side="left", fill="both", expand=True)
    scrollbar.pack(side="right", fill="y")

    def _on_mousewheel(event):
        canvas.yview_scroll(int(-1 * (event.delta / 120)), "units")

    canvas.bind_all("<MouseWheel>", _on_mousewheel)

    preview_var = tk.StringVar(
        value="Select one or more tools to preview dependencies and size."
    )

    def update_preview(*_args):
        chosen = [fid for fid, var in feature_vars.items() if var.get()]
        if not chosen:
            preview_var.set("No tools selected.")
            return
        try:
            plan = resolve_bundle_plan(
                SCRIPTS_ROOT,
                chosen,
                bundle_name=name_var.get().strip() or "Bundle",
                bundle_version=ver_var.get().strip() or "1.0.0",
                include_topbar_menu=topbar_var.get(),
                hotkeys_mode=hk_var.get(),
            )
            tb = [k for k, v in plan["manifest"]["toolbars"].items() if v]
            preview_var.set(
                "Selected: %d feature(s)  |  Files: %d (legacy: %d, assets: %d)  |  Toolbars: %s%s"
                % (
                    len(chosen),
                    len(plan["files"]),
                    len(plan["legacy_files"]),
                    len(plan["asset_files"]),
                    ", ".join(tb) if tb else "none",
                    "  |  Requires ffmpeg!" if plan["requires_ffmpeg"] else "",
                )
            )
        except Exception as exc:
            preview_var.set("Preview error: %s" % exc)

    def populate_list(*_args):
        for child in scroll_frame.winfo_children():
            child.destroy()
        query = search_var.get().strip().lower()
        by_category = {}
        for feature in FEATURES:
            haystack = (
                "%s %s %s" % (feature.id, feature.name, feature.category)
            ).lower()
            if query and query not in haystack:
                continue
            by_category.setdefault(feature.category, []).append(feature)

        for category, items in by_category.items():
            hdr = ttk.Label(
                scroll_frame,
                text="%s (%d)" % (category, len(items)),
                font=("Segoe UI", 9, "bold"),
            )
            hdr.pack(anchor="w", pady=(8, 2))
            for feature in items:
                impl = "native" if feature.uses_native else "legacy"
                hotkeys = resident_bindings_for_feature(feature)
                hk_label = "  [hotkey: %s]" % ", ".join(hotkeys) if hotkeys else ""
                label = "%s  —  %s  (%s, %s)%s" % (
                    feature.name,
                    feature.id,
                    feature.kind,
                    impl,
                    hk_label,
                )
                cb = ttk.Checkbutton(
                    scroll_frame,
                    text=label,
                    variable=feature_vars[feature.id],
                    command=update_preview,
                )
                cb.pack(anchor="w", padx=14)

    def apply_preset(*_args):
        key = preset_var.get()
        spec = presets.get(key)
        if not isinstance(spec, dict):
            return
        for var in feature_vars.values():
            var.set(False)
        for fid in spec.get("features") or ():
            if fid in feature_vars:
                feature_vars[fid].set(True)
        if spec.get("bundle_name"):
            name_var.set(str(spec["bundle_name"]))
        if spec.get("bundle_version"):
            ver_var.set(str(spec["bundle_version"]))
        if spec.get("hotkeys_mode") in HOTKEYS_MODES:
            hk_var.set(str(spec["hotkeys_mode"]))
        if "include_topbar_menu" in spec:
            topbar_var.set(bool(spec["include_topbar_menu"]))
        update_preview()

    def do_save_preset():
        chosen = [fid for fid, var in feature_vars.items() if var.get()]
        if not chosen:
            messagebox.showwarning(
                "No Tools Selected",
                "Zaznacz przynajmniej jeden skrypt przed zapisaniem presetu.",
            )
            return
        suggested = preset_var.get().strip() or re.sub(
            r"[^A-Za-z0-9_-]+", "_", name_var.get().strip() or "my_preset"
        ).strip("_").lower()
        key = simpledialog.askstring(
            "Save Preset",
            "Nazwa presetu (zostanie zapisany w bundle_presets.json):",
            initialvalue=suggested,
            parent=root,
        )
        if not key or not key.strip():
            return
        key = key.strip()
        if key in presets:
            overwrite = messagebox.askyesno(
                "Overwrite Preset",
                "Preset '%s' juz istnieje. Nadpisac?" % key,
                parent=root,
            )
            if not overwrite:
                return
        try:
            updated = upsert_preset(
                key,
                chosen,
                bundle_name=name_var.get().strip() or key,
                bundle_version=ver_var.get().strip() or "1.0.0",
                hotkeys_mode=hk_var.get(),
                include_topbar_menu=topbar_var.get(),
                path=presets_path,
            )
        except Exception as exc:
            messagebox.showerror("Save Preset Error", str(exc), parent=root)
            return
        presets.clear()
        presets.update(updated)
        preset_combo.configure(values=sorted(presets.keys()))
        preset_var.set(key)
        preview_var.set(
            "Saved preset '%s' (%d features) to %s"
            % (key, len(chosen), os.path.basename(presets_path))
        )

    def do_delete_preset():
        key = preset_var.get().strip()
        if not key or key not in presets:
            messagebox.showinfo(
                "Delete Preset",
                "Wybierz istniejacy preset z listy, aby go usunac.",
                parent=root,
            )
            return
        if not messagebox.askyesno(
            "Delete Preset",
            "Usunac preset '%s' z bundle_presets.json?" % key,
            parent=root,
        ):
            return
        removed, updated = delete_preset(key, path=presets_path)
        if removed:
            presets.clear()
            presets.update(updated)
            preset_combo.configure(values=sorted(presets.keys()))
            preset_var.set("")
            preview_var.set("Deleted preset '%s'." % key)

    def clear_all():
        for var in feature_vars.values():
            var.set(False)
        update_preview()

    ttk.Button(preset_row, text="Load", command=apply_preset).pack(
        side="left", padx=2
    )
    ttk.Button(preset_row, text="Save Preset", command=do_save_preset).pack(
        side="left", padx=2
    )
    ttk.Button(preset_row, text="Delete", command=do_delete_preset).pack(
        side="left", padx=2
    )
    ttk.Button(preset_row, text="Clear All", command=clear_all).pack(
        side="right"
    )
    search_var.trace_add("write", populate_list)
    populate_list()

    status_bar = ttk.Label(
        root, textvariable=preview_var, relief="sunken", anchor="w", padding=6
    )
    status_bar.pack(fill="x", padx=10, pady=(2, 6))

    def do_build():
        chosen = [fid for fid, var in feature_vars.items() if var.get()]
        if not chosen:
            messagebox.showwarning("No Tools Selected", "Tick at least one tool first.")
            return
        bundle_name = name_var.get().strip() or "MotionBlenderBundle"
        bundle_version = ver_var.get().strip() or "1.0.0"
        os.makedirs(DEFAULT_DIST_DIR, exist_ok=True)
        default_file = os.path.join(
            DEFAULT_DIST_DIR, "%s_v%s.zip" % (bundle_name, bundle_version)
        )
        out_path = filedialog.asksaveasfilename(
            title="Save Bundle ZIP",
            initialdir=DEFAULT_DIST_DIR,
            initialfile=os.path.basename(default_file),
            defaultextension=".zip",
            filetypes=[("ZIP archive", "*.zip")],
        )
        if not out_path:
            return
        try:
            result = build_bundle_zip(
                SCRIPTS_ROOT,
                chosen,
                out_path,
                bundle_name=bundle_name,
                bundle_version=bundle_version,
                include_topbar_menu=topbar_var.get(),
                hotkeys_mode=hk_var.get(),
            )
            compat = result["compatibility"]
            messagebox.showinfo(
                "Bundle Built",
                "Created: %s\nSize: %.1f KB (%d files)\nSupported MB: %s (Python %s+)"
                % (
                    result["zip_path"],
                    result["zip_size_bytes"] / 1024.0,
                    result["file_count"],
                    ", ".join(compat["supported_mb_versions"]),
                    compat["min_python"],
                ),
            )
        except Exception as exc:
            messagebox.showerror("Build Failed", str(exc))

    btn_row = ttk.Frame(root)
    btn_row.pack(fill="x", padx=10, pady=(0, 10))
    ttk.Button(btn_row, text="Build ZIP...", command=do_build).pack(side="right")
    root.mainloop()
    return 0


def main(argv=None):
    parser = argparse.ArgumentParser(
        description="Build modular MotionBuilder tool bundles as standalone ZIP archives."
    )
    parser.add_argument(
        "--list",
        action="store_true",
        help="List all available catalog feature IDs grouped by category.",
    )
    parser.add_argument(
        "--gui",
        action="store_true",
        help="Open interactive checkbox picker to build a bundle ZIP.",
    )
    parser.add_argument(
        "--preset",
        default="",
        help="Build a named preset from bundle_presets.json.",
    )
    parser.add_argument(
        "--save-preset",
        default="",
        help="Save the specified --features and options as a named preset in bundle_presets.json.",
    )
    parser.add_argument(
        "--presets-file",
        default=DEFAULT_PRESETS_PATH,
        help="Path to presets JSON file.",
    )
    parser.add_argument(
        "--name",
        default="",
        help="Bundle display name (also used for default ZIP filename).",
    )
    parser.add_argument(
        "--version",
        default="1.0.0",
        help="Bundle version string (default: 1.0.0).",
    )
    parser.add_argument(
        "--features",
        nargs="+",
        default=[],
        help="One or more catalog feature IDs to include.",
    )
    parser.add_argument(
        "--out",
        default="",
        help="Output ZIP file path (default: Scripts/dist/<name>_v<version>.zip).",
    )
    parser.add_argument(
        "--menu-title",
        default="Motion Blender",
        help="Topbar menu title inside MotionBuilder (default: 'Motion Blender').",
    )
    parser.add_argument(
        "--no-topbar-menu",
        action="store_true",
        help="Do not auto-include the topbar menu feature.",
    )
    parser.add_argument(
        "--hotkeys-mode",
        choices=HOTKEYS_MODES,
        default="safe",
        help="Resident hotkey policy: safe (default), enabled, or menu_only.",
    )
    parser.add_argument(
        "--with-toolbar",
        action="append",
        choices=TOOLBAR_NAMES,
        default=[],
        help="Explicitly enable a native toolbar controller (story, viewer, fcurves).",
    )
    parser.add_argument(
        "--no-toolbars",
        action="store_true",
        help="Disable all native toolbar controllers in the bundle.",
    )
    args = parser.parse_args(argv)

    if args.list:
        print_feature_list()
        return 0

    if args.gui:
        return run_gui(args.presets_file)

    feature_ids = list(args.features)
    bundle_name = args.name
    bundle_version = args.version
    menu_title = args.menu_title
    hotkeys_mode = args.hotkeys_mode
    include_topbar = not args.no_topbar_menu
    with_toolbars = list(args.with_toolbar)
    no_toolbars = args.no_toolbars

    if args.preset:
        presets = load_presets(args.presets_file)
        if args.preset not in presets:
            print(
                "ERROR: Unknown preset '%s'. Available: %s"
                % (args.preset, ", ".join(sorted(presets.keys())) or "none")
            )
            return 1
        spec = presets[args.preset]
        feature_ids = list(spec.get("features") or []) + feature_ids
        bundle_name = bundle_name or spec.get("bundle_name") or args.preset
        bundle_version = spec.get("bundle_version") or bundle_version
        menu_title = spec.get("menu_title") or menu_title
        hotkeys_mode = spec.get("hotkeys_mode") or hotkeys_mode
        if "include_topbar_menu" in spec and not args.no_topbar_menu:
            include_topbar = bool(spec["include_topbar_menu"])
        if "with_toolbars" in spec:
            with_toolbars.extend(spec["with_toolbars"])
        if "no_toolbars" in spec and not args.no_toolbars:
            no_toolbars = bool(spec["no_toolbars"])

    if not feature_ids:
        parser.print_help()
        return 1

    if args.save_preset:
        upsert_preset(
            args.save_preset,
            feature_ids,
            bundle_name=bundle_name or args.save_preset,
            bundle_version=bundle_version,
            hotkeys_mode=hotkeys_mode,
            menu_title=menu_title,
            include_topbar_menu=include_topbar,
            path=args.presets_file,
        )
        print(
            "Saved preset '%s' (%d features) to %s"
            % (args.save_preset, len(feature_ids), args.presets_file)
        )
        if not args.out and not args.name and not args.preset:
            return 0

    bundle_name = bundle_name or "MotionBlenderBundle"
    out_zip = args.out or os.path.join(
        DEFAULT_DIST_DIR, "%s_v%s.zip" % (bundle_name, bundle_version)
    )

    result = build_bundle_zip(
        SCRIPTS_ROOT,
        feature_ids,
        out_zip,
        bundle_name=bundle_name,
        bundle_version=bundle_version,
        include_topbar_menu=include_topbar,
        menu_title=menu_title,
        hotkeys_mode=hotkeys_mode,
        with_toolbars=with_toolbars,
        no_toolbars=no_toolbars,
    )

    compat = result["compatibility"]
    print("Bundle built successfully!")
    print("  ZIP:           %s" % result["zip_path"])
    print(
        "  Size:          %.1f KB (%d archived files)"
        % (result["zip_size_bytes"] / 1024.0, result["file_count"])
    )
    print(
        "  Features (%d): %s"
        % (
            len(result["manifest"]["features"]),
            ", ".join(result["manifest"]["features"]),
        )
    )
    print(
        "  Toolbars:      %s"
        % ", ".join(
            k for k, v in result["manifest"]["toolbars"].items() if v
        )
        or "none"
    )
    print(
        "  Compatibility: MotionBuilder %s (Python %s+)"
        % (", ".join(compat["supported_mb_versions"]), compat["min_python"])
    )
    if result["requires_ffmpeg"]:
        print("  Note:          Requires ffmpeg on PATH (Fast Render).")
    for warning in compat["warnings"]:
        print("  WARNING:       %s" % warning)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
