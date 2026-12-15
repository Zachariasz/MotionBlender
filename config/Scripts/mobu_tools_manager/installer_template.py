"""Self-contained installer and uninstaller script generators for bundles.

Generated scripts are compatible with Python 3.7-3.13, MotionBuilder 2022-2027+,
PySide6 and PySide2, and work both via drag-and-drop into MotionBuilder's
Viewport and standalone from Windows / terminal.
"""

from __future__ import absolute_import

import json


INSTALL_SCRIPT_TEMPLATE = r'''#!/usr/bin/env python
r"""Install MotionBlender Tools Bundle into MotionBuilder user config.

Usage:
  1. Recommended: Drag & drop this file into MotionBuilder's 3D Viewport
     and click "Execute". It installs into the active MotionBuilder version
     and loads immediately without restarting.
  2. Standalone: Run ``py install_bundle.py`` (GUI) or
     ``py install_bundle.py --target <config_dir> --mode merge --yes`` (CLI).

Safety guarantees:
  - Installs ONLY into MotionBuilder's UserConfigPath (Documents\MB\<VER>\config).
  - Never modifies Program Files.
  - Never overwrites or deletes your other scripts in PythonStartup/ or Scripts/.
  - Never modifies your ActionScript.txt or Keyboard/*.txt files during install.
  - Automatically backs up any overwritten manager files before copying.
"""

from __future__ import absolute_import

import argparse
import json
import os
import re
import shutil
import sys
import time


BUNDLE_METADATA = __BUNDLE_METADATA_JSON__

SCRIPT_PATTERN = re.compile(
    r"^[ \t]*Script(\d+)[ \t]*=[ \t]*([^\r\n]*)$"
)
ACTION_PATTERN = re.compile(
    r"^[ \t]*(action\.[^=\s]+)[ \t]*=[ \t]*([^\r\n]*)$",
    re.IGNORECASE,
)


def _bundle_root():
    return os.path.dirname(os.path.abspath(__file__))


def _payload_root():
    return os.path.join(_bundle_root(), "payload")


def _parse_version(text):
    parts = []
    for piece in str(text or "").split("."):
        try:
            parts.append(int(piece))
        except ValueError:
            parts.append(0)
    return tuple(parts or [3, 9])


def _read_text(path):
    with open(path, "r", encoding="utf-8-sig") as stream:
        return stream.read()


def _detect_running_mobu():
    try:
        import pyfbsdk
    except ImportError:
        return None
    try:
        system = pyfbsdk.FBSystem()
        user_config = os.path.abspath(str(system.UserConfigPath))
        install_config = os.path.abspath(str(getattr(system, "ConfigPath", "") or ""))
        profile = ""
        try:
            profile = str(pyfbsdk.FBActionManager().CurrentInteractionMode or "").strip()
        except Exception:
            profile = ""
        version = str(getattr(system, "Version", "") or "")
        return {
            "sdk": pyfbsdk,
            "user_config": user_config,
            "install_config": install_config,
            "profile": profile,
            "version": version,
        }
    except Exception:
        return None


def _windows_documents_dirs():
    candidates = []
    seen = set()

    def add(path):
        if not path:
            return
        expanded = os.path.abspath(os.path.expandvars(os.path.expanduser(path)))
        norm = os.path.normcase(expanded)
        if norm not in seen and os.path.isdir(expanded):
            seen.add(norm)
            candidates.append(expanded)

    if sys.platform == "win32":
        try:
            import winreg

            with winreg.OpenKey(
                winreg.HKEY_CURRENT_USER,
                r"Software\Microsoft\Windows\CurrentVersion\Explorer\User Shell Folders",
            ) as key:
                value, _kind = winreg.QueryValueEx(key, "Personal")
                add(value)
        except Exception:
            pass

    home = os.path.expanduser("~")
    add(os.path.join(home, "Documents"))
    add(os.path.join(home, "OneDrive", "Documents"))
    for env_key in ("OneDrive", "OneDriveCommercial", "OneDriveConsumer"):
        base = os.environ.get(env_key)
        if base:
            add(os.path.join(base, "Documents"))
    return candidates


def discover_mobu_config_dirs(extra_search_roots=None):
    """Discover MotionBuilder user config directories across versions and locations."""
    found = []
    seen = set()

    def register(label, config_dir, source):
        if not config_dir:
            return
        abs_dir = os.path.abspath(config_dir)
        norm = os.path.normcase(abs_dir)
        if norm in seen:
            return
        seen.add(norm)
        found.append(
            {
                "label": label,
                "config_dir": abs_dir,
                "source": source,
            }
        )

    for env_var in ("MB_CONFIG_DIR", "MOTIONBUILDER_USER_CONFIG_PATH"):
        raw = os.environ.get(env_var, "").strip()
        if raw:
            candidate = raw
            if os.path.isdir(os.path.join(raw, "config")):
                candidate = os.path.join(raw, "config")
            register("Env %s (%s)" % (env_var, candidate), candidate, env_var)

    mb_roots = []
    for doc_dir in _windows_documents_dirs():
        mb_dir = os.path.join(doc_dir, "MB")
        if os.path.isdir(mb_dir):
            mb_roots.append(mb_dir)
    for extra in extra_search_roots or ():
        if os.path.isdir(extra):
            mb_roots.append(extra)

    for mb_root in mb_roots:
        try:
            entries = sorted(os.listdir(mb_root), reverse=True)
        except OSError:
            continue
        for entry in entries:
            version_dir = os.path.join(mb_root, entry)
            if not os.path.isdir(version_dir):
                continue
            config_dir = os.path.join(version_dir, "config")
            if os.path.isdir(config_dir) or re.match(r"^20\d{2}", entry):
                register("MotionBuilder %s" % entry, config_dir, mb_root)

    return found


def _parse_action_script_slots(action_script_path):
    if not action_script_path or not os.path.isfile(action_script_path):
        return {}
    slots = {}
    try:
        for line in _read_text(action_script_path).splitlines():
            match = SCRIPT_PATTERN.match(line)
            if match:
                slots[int(match.group(1))] = match.group(2).strip()
    except Exception:
        return {}
    return slots


def _find_keyboard_files(config_dir, install_config="", profile_name=""):
    results = []
    roots = [os.path.join(config_dir, "Keyboard")]
    if install_config:
        roots.append(os.path.join(install_config, "Keyboard"))
    seen = set()
    for root in roots:
        if not os.path.isdir(root):
            continue
        for filename in sorted(os.listdir(root)):
            if not filename.lower().endswith(".txt"):
                continue
            path = os.path.join(root, filename)
            norm = os.path.normcase(os.path.abspath(path))
            if norm in seen:
                continue
            seen.add(norm)
            if profile_name:
                stem = os.path.splitext(filename)[0]
                try:
                    text = _read_text(path)
                except Exception:
                    continue
                if (
                    stem.lower() == profile_name.lower()
                    or ("name = %s" % profile_name.lower()) in text.lower()
                    or ("name=%s" % profile_name.lower()) in text.lower()
                ):
                    return [path]
            results.append(path)
    return results


def preflight_inspect(config_dir, install_config="", profile_name=""):
    """Inspect target config dir for existing manager, foreign scripts, and hotkey conflicts."""
    scripts_dir = os.path.join(config_dir, "Scripts")
    startup_dir = os.path.join(config_dir, "PythonStartup")
    manager_dir = os.path.join(scripts_dir, "mobu_tools_manager")
    existing_manifest_path = os.path.join(manager_dir, "bundle_manifest.json")

    existing_manager = os.path.isdir(manager_dir)
    existing_manifest = None
    if os.path.isfile(existing_manifest_path):
        try:
            existing_manifest = json.loads(_read_text(existing_manifest_path))
        except Exception:
            existing_manifest = None

    foreign_startup = []
    if os.path.isdir(startup_dir):
        for name in sorted(os.listdir(startup_dir)):
            if (
                name.lower().endswith(".py")
                and name != "000_MobuToolsManagerBootstrap.py"
            ):
                foreign_startup.append(name)

    action_script_path = os.path.join(scripts_dir, "ActionScript.txt")
    slots = _parse_action_script_slots(action_script_path)
    foreign_action_scripts = {
        slot: val
        for slot, val in slots.items()
        if val and "mobu_tools_manager/generated_actions/" not in val.replace("\\", "/").lower()
    }

    resident_hotkeys = BUNDLE_METADATA.get("resident_hotkeys") or {}
    hotkey_conflicts = []
    if resident_hotkeys:
        kb_files = _find_keyboard_files(config_dir, install_config, profile_name)
        script_re = re.compile(r"^action\.global\.script(\d+)$", re.IGNORECASE)
        for kb_path in kb_files:
            try:
                text = _read_text(kb_path)
            except Exception:
                continue
            kb_name = os.path.basename(kb_path)
            action_bindings = {}
            for line in text.splitlines():
                match = ACTION_PATTERN.match(line)
                if not match:
                    continue
                action_name = match.group(1)
                vals = [
                    p.strip().upper()
                    for p in match.group(2).split("|")
                    if p.strip()
                ]
                action_bindings[action_name] = vals
            for fid, bindings in sorted(resident_hotkeys.items()):
                for binding in bindings:
                    wanted = str(binding).strip().upper()
                    for action_name, vals in action_bindings.items():
                        if wanted not in vals:
                            continue
                        script_match = script_re.match(action_name)
                        script_val = ""
                        if script_match:
                            slot = int(script_match.group(1))
                            script_val = slots.get(slot, "")
                            if (
                                script_val
                                and "mobu_tools_manager/generated_actions/"
                                in script_val.replace("\\", "/").lower()
                            ):
                                continue
                        hotkey_conflicts.append(
                            {
                                "feature_id": fid,
                                "binding": wanted,
                                "keyboard_file": kb_name,
                                "action": action_name,
                                "script": script_val,
                            }
                        )

    return {
        "config_dir": os.path.abspath(config_dir),
        "existing_manager": existing_manager,
        "existing_manifest": existing_manifest,
        "foreign_startup_scripts": foreign_startup,
        "foreign_action_scripts": foreign_action_scripts,
        "hotkey_conflicts": hotkey_conflicts,
    }


def _merge_manifests_local(existing, incoming):
    features = list(existing.get("features") or [])
    seen = set(features)
    for fid in incoming.get("features") or []:
        if fid not in seen:
            seen.add(fid)
            features.append(fid)
    toolbars = {}
    for key in ("story", "viewer", "fcurves"):
        toolbars[key] = bool(
            (existing.get("toolbars") or {}).get(key, False)
            or (incoming.get("toolbars") or {}).get(key, False)
        )
    merged_names = []
    for name in (
        list(existing.get("merged_bundles") or [existing.get("bundle_name", "")])
        + list(incoming.get("merged_bundles") or [incoming.get("bundle_name", "")])
    ):
        if name and name not in merged_names:
            merged_names.append(name)
    merged = dict(incoming)
    merged["features"] = features
    merged["toolbars"] = toolbars
    merged["merged_bundles"] = merged_names
    return merged


def _copy_payload_file(src, dst, backup_root, rel_path):
    os.makedirs(os.path.dirname(dst), exist_ok=True)
    if os.path.isfile(dst):
        backup_dst = os.path.join(backup_root, rel_path)
        os.makedirs(os.path.dirname(backup_dst), exist_ok=True)
        shutil.copy2(dst, backup_dst)
    shutil.copy2(src, dst)


def install_to_config(config_dir, mode="merge", hotkeys_mode=None):
    """Copy bundle payload safely into ``config_dir`` with backup and optional merge."""
    payload = _payload_root()
    if not os.path.isdir(payload):
        raise RuntimeError("Bundle payload folder not found: " + payload)

    config_dir = os.path.abspath(config_dir)
    os.makedirs(config_dir, exist_ok=True)
    stamp = time.strftime("%Y%m%d-%H%M%S")
    backup_root = os.path.join(
        config_dir,
        "MotionBuilderToolsManager",
        "backups",
        "bundle_install_" + stamp,
    )

    manager_dst = os.path.join(config_dir, "Scripts", "mobu_tools_manager")
    manifest_dst = os.path.join(manager_dst, "bundle_manifest.json")
    existing_manifest = None
    if os.path.isfile(manifest_dst):
        try:
            existing_manifest = json.loads(_read_text(manifest_dst))
        except Exception:
            existing_manifest = None

    if mode == "replace" and os.path.isdir(manager_dst):
        backup_mgr = os.path.join(backup_root, "Scripts", "mobu_tools_manager")
        os.makedirs(os.path.dirname(backup_mgr), exist_ok=True)
        shutil.copytree(manager_dst, backup_mgr)
        shutil.rmtree(manager_dst)

    copied = []
    for root, _dirs, files in os.walk(payload):
        for filename in files:
            src = os.path.join(root, filename)
            rel = os.path.relpath(src, payload)
            dst = os.path.join(config_dir, rel)
            _copy_payload_file(src, dst, backup_root, rel)
            copied.append(rel)

    if os.path.isfile(manifest_dst):
        incoming_manifest = json.loads(_read_text(manifest_dst))
        if mode == "merge" and isinstance(existing_manifest, dict):
            final_manifest = _merge_manifests_local(
                existing_manifest, incoming_manifest
            )
        else:
            final_manifest = incoming_manifest
        if hotkeys_mode in ("safe", "enabled", "menu_only"):
            final_manifest["hotkeys_mode"] = hotkeys_mode
        with open(manifest_dst, "w", encoding="utf-8") as stream:
            json.dump(final_manifest, stream, indent=2, sort_keys=True)

    # Record installed files manifest for clean uninstallation.
    receipt_path = os.path.join(
        config_dir, "MotionBuilderToolsManager", "installed_bundle_files.json"
    )
    os.makedirs(os.path.dirname(receipt_path), exist_ok=True)
    previous_files = []
    if mode == "merge" and os.path.isfile(receipt_path):
        try:
            previous_files = list(
                json.loads(_read_text(receipt_path)).get("files") or []
            )
        except Exception:
            previous_files = []
    all_files = sorted(set(previous_files) | set(copied))
    with open(receipt_path, "w", encoding="utf-8") as stream:
        json.dump(
            {
                "bundle_name": BUNDLE_METADATA.get("bundle_name", ""),
                "bundle_version": BUNDLE_METADATA.get("bundle_version", ""),
                "installed_utc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
                "backup_root": backup_root if os.path.isdir(backup_root) else "",
                "files": all_files,
            },
            stream,
            indent=2,
            sort_keys=True,
        )

    return {
        "config_dir": config_dir,
        "files_copied": len(copied),
        "backup_root": backup_root if os.path.isdir(backup_root) else "",
        "mode": mode,
    }


def _hotload_in_mobu(config_dir):
    scripts_dir = os.path.join(os.path.abspath(config_dir), "Scripts")
    if scripts_dir not in sys.path:
        sys.path.insert(0, scripts_dir)
    # Cleanly shut down any running manager BEFORE purging sys.modules so old
    # Qt event filters, timers, and module-level controllers are fully released.
    try:
        import builtins

        existing = getattr(builtins, "_motionbuilder_tools_manager", None)
        if existing is not None and hasattr(existing, "shutdown"):
            existing.shutdown()
            setattr(builtins, "_motionbuilder_tools_manager", None)
    except Exception:
        pass
    for mod_name in list(sys.modules.keys()):
        if mod_name == "mobu_tools_manager" or mod_name.startswith(
            "mobu_tools_manager."
        ):
            sys.modules.pop(mod_name, None)
    from mobu_tools_manager.bootstrap import bootstrap

    return bootstrap()


def _format_preflight_summary(report):
    lines = [
        "Bundle: %s v%s"
        % (
            BUNDLE_METADATA.get("bundle_name", "Bundle"),
            BUNDLE_METADATA.get("bundle_version", "1.0.0"),
        ),
        "Target: %s" % report["config_dir"],
        "Included tools (%d): %s"
        % (
            len(BUNDLE_METADATA.get("feature_names") or ()),
            ", ".join(BUNDLE_METADATA.get("feature_names") or ()),
        ),
        "",
        "Safety checks:",
        "  - Existing PythonStartup scripts (%d): untouched"
        % len(report["foreign_startup_scripts"]),
        "  - Existing ActionScript.txt user scripts (%d): untouched"
        % len(report["foreign_action_scripts"]),
    ]
    if report["existing_manager"]:
        if isinstance(report["existing_manifest"], dict):
            lines.append(
                "  - Existing bundle detected: %s (Merge recommended)"
                % report["existing_manifest"].get("bundle_name", "unknown")
            )
        else:
            lines.append(
                "  - Existing full MotionBuilder Tools Manager detected (backup will be created)"
            )
    conflicts = report["hotkey_conflicts"]
    if conflicts:
        lines.append("")
        lines.append(
            "Detected %d resident hotkey conflict(s) with your Keyboard profile:"
            % len(conflicts)
        )
        for item in conflicts[:10]:
            extra = " -> %s" % item["script"] if item["script"] else ""
            lines.append(
                "  - %s (%s) conflicts with %s%s [%s]"
                % (
                    item["feature_id"],
                    item["binding"],
                    item["action"],
                    extra,
                    item["keyboard_file"],
                )
            )
        lines.append(
            "In Safe Mode (default), conflicting hotkeys will NOT hijack your keys; "
            "those tools remain available in the Motion Blender menu."
        )
    return "\n".join(lines)


def _run_mobu_gui(mobu_info):
    try:
        from PySide6 import QtWidgets
    except ImportError:
        from PySide2 import QtWidgets

    min_py = BUNDLE_METADATA.get("min_python", "3.9")
    if sys.version_info[:2] < _parse_version(min_py)[:2]:
        QtWidgets.QMessageBox.warning(
            None,
            "MotionBlender Installer - Python Version Warning",
            "This bundle targets Python %s+ (current MotionBuilder uses Python %d.%d).\n"
            "Some tools may not work on this older MotionBuilder release."
            % (min_py, sys.version_info[0], sys.version_info[1]),
        )

    report = preflight_inspect(
        mobu_info["user_config"],
        install_config=mobu_info["install_config"],
        profile_name=mobu_info["profile"],
    )

    dialog = QtWidgets.QDialog()
    dialog.setWindowTitle(
        "Install %s v%s"
        % (
            BUNDLE_METADATA.get("bundle_name", "MotionBlender Bundle"),
            BUNDLE_METADATA.get("bundle_version", "1.0.0"),
        )
    )
    dialog.resize(620, 440)
    layout = QtWidgets.QVBoxLayout(dialog)

    summary = QtWidgets.QPlainTextEdit()
    summary.setReadOnly(True)
    summary.setPlainText(_format_preflight_summary(report))
    layout.addWidget(summary, 1)

    mode_combo = QtWidgets.QComboBox()
    mode_combo.addItem("Merge with existing MotionBlender bundle (Recommended)", "merge")
    mode_combo.addItem("Clean Replace (backs up previous manager folder)", "replace")
    if not report["existing_manager"]:
        mode_combo.setVisible(False)
    layout.addWidget(mode_combo)

    hotkey_combo = QtWidgets.QComboBox()
    hotkey_combo.addItem(
        "Safe Mode: keep your existing shortcuts (Recommended)", "safe"
    )
    hotkey_combo.addItem(
        "Menu-only: disable resident hotkeys, launch from Motion Blender menu",
        "menu_only",
    )
    hotkey_combo.addItem(
        "Enable all bundle hotkeys (overrides in Qt filter, keeps Keyboard file)",
        "enabled",
    )
    default_mode = BUNDLE_METADATA.get("hotkeys_mode", "safe")
    for idx in range(hotkey_combo.count()):
        if hotkey_combo.itemData(idx) == default_mode:
            hotkey_combo.setCurrentIndex(idx)
            break
    layout.addWidget(hotkey_combo)

    load_now_cb = QtWidgets.QCheckBox("Load tools immediately (no restart needed)")
    load_now_cb.setChecked(True)
    layout.addWidget(load_now_cb)

    buttons = QtWidgets.QDialogButtonBox(
        QtWidgets.QDialogButtonBox.Ok | QtWidgets.QDialogButtonBox.Cancel
    )
    buttons.accepted.connect(dialog.accept)
    buttons.rejected.connect(dialog.reject)
    layout.addWidget(buttons)

    exec_fn = getattr(dialog, "exec", None) or dialog.exec_
    if exec_fn() != QtWidgets.QDialog.Accepted:
        return 0

    mode = str(mode_combo.currentData() or "merge")
    hk_mode = str(hotkey_combo.currentData() or "safe")
    result = install_to_config(
        mobu_info["user_config"], mode=mode, hotkeys_mode=hk_mode
    )
    loaded_msg = ""
    if load_now_cb.isChecked():
        try:
            _hotload_in_mobu(mobu_info["user_config"])
            loaded_msg = "\nTools have been loaded live! Check the top menu bar."
        except Exception as exc:
            loaded_msg = (
                "\nInstalled successfully, but live reload reported: %s\n"
                "Restart MotionBuilder to activate." % exc
            )
    QtWidgets.QMessageBox.information(
        None,
        "Installation Complete",
        "Installed %d files into:\n%s%s"
        % (result["files_copied"], result["config_dir"], loaded_msg),
    )
    return 0


def _run_standalone_gui():
    import tkinter as tk
    from tkinter import filedialog, messagebox, ttk

    discovered = discover_mobu_config_dirs()
    root = tk.Tk()
    root.title(
        "Install %s v%s"
        % (
            BUNDLE_METADATA.get("bundle_name", "MotionBlender Bundle"),
            BUNDLE_METADATA.get("bundle_version", "1.0.0"),
        )
    )
    root.geometry("680x500")

    tk.Label(
        root,
        text="Select MotionBuilder version(s) to install %s v%s:"
        % (
            BUNDLE_METADATA.get("bundle_name", "Bundle"),
            BUNDLE_METADATA.get("bundle_version", "1.0.0"),
        ),
        font=("Segoe UI", 10, "bold"),
        anchor="w",
    ).pack(fill="x", padx=12, pady=(10, 4))

    targets_frame = ttk.LabelFrame(root, text="Detected MotionBuilder Config Folders")
    targets_frame.pack(fill="x", padx=12, pady=4)

    target_vars = []
    for item in discovered:
        var = tk.BooleanVar(value=True)
        chk = tk.Checkbutton(
            targets_frame,
            text="%s  —  %s" % (item["label"], item["config_dir"]),
            variable=var,
            anchor="w",
        )
        chk.pack(fill="x", padx=8, pady=2)
        target_vars.append((var, item["config_dir"]))

    if not discovered:
        tk.Label(
            targets_frame,
            text="No MotionBuilder config folders found automatically. Click Browse to choose one.",
            fg="#a04000",
        ).pack(fill="x", padx=8, pady=6)

    custom_paths = []

    def add_custom():
        chosen = filedialog.askdirectory(
            title="Select MotionBuilder config directory (e.g. Documents/MB/2026-x64/config)"
        )
        if not chosen:
            return
        var = tk.BooleanVar(value=True)
        chk = tk.Checkbutton(
            targets_frame,
            text="Custom  —  %s" % chosen,
            variable=var,
            anchor="w",
        )
        chk.pack(fill="x", padx=8, pady=2)
        target_vars.append((var, chosen))
        custom_paths.append(chosen)
        refresh_preview()

    tk.Button(targets_frame, text="Browse other config folder...", command=add_custom).pack(
        anchor="w", padx=8, pady=(4, 6)
    )

    options_frame = ttk.Frame(root)
    options_frame.pack(fill="x", padx=12, pady=4)
    mode_var = tk.StringVar(value="merge")
    tk.Label(options_frame, text="Install mode:").pack(side="left")
    ttk.Combobox(
        options_frame,
        textvariable=mode_var,
        values=("merge", "replace"),
        state="readonly",
        width=12,
    ).pack(side="left", padx=(4, 16))
    hk_var = tk.StringVar(value=BUNDLE_METADATA.get("hotkeys_mode", "safe"))
    tk.Label(options_frame, text="Hotkeys:").pack(side="left")
    ttk.Combobox(
        options_frame,
        textvariable=hk_var,
        values=("safe", "menu_only", "enabled"),
        state="readonly",
        width=12,
    ).pack(side="left", padx=4)

    preview = tk.Text(root, height=12, wrap="word")
    preview.pack(fill="both", expand=True, padx=12, pady=6)

    def refresh_preview():
        preview.config(state="normal")
        preview.delete("1.0", "end")
        selected = [path for var, path in target_vars if var.get()]
        if not selected:
            preview.insert("end", "No target folder selected.")
        else:
            chunks = []
            for path in selected:
                chunks.append(_format_preflight_summary(preflight_inspect(path)))
            preview.insert("end", ("\n" + "-" * 50 + "\n").join(chunks))
        preview.config(state="disabled")

    refresh_preview()

    def do_install():
        selected = [path for var, path in target_vars if var.get()]
        if not selected:
            messagebox.showwarning("No Target", "Select at least one MotionBuilder config folder.")
            return
        results = []
        for path in selected:
            res = install_to_config(
                path, mode=mode_var.get(), hotkeys_mode=hk_var.get()
            )
            results.append("%s (%d files)" % (res["config_dir"], res["files_copied"]))
        messagebox.showinfo(
            "Installation Complete",
            "Installed successfully into:\n"
            + "\n".join(results)
            + "\n\nStart (or restart) MotionBuilder to use the tools.",
        )
        root.destroy()

    btn_row = ttk.Frame(root)
    btn_row.pack(fill="x", padx=12, pady=(0, 10))
    ttk.Button(btn_row, text="Install", command=do_install).pack(side="right", padx=4)
    ttk.Button(btn_row, text="Cancel", command=root.destroy).pack(side="right")

    root.mainloop()
    return 0


def main(argv=None):
    mobu_info = _detect_running_mobu()
    if mobu_info is not None and not argv:
        return _run_mobu_gui(mobu_info)

    parser = argparse.ArgumentParser(
        description="Install MotionBlender bundle into MotionBuilder user config."
    )
    parser.add_argument(
        "--target",
        action="append",
        default=[],
        help="Target MotionBuilder config directory (can be passed multiple times).",
    )
    parser.add_argument(
        "--mode",
        choices=("merge", "replace"),
        default="merge",
        help="Merge with an existing bundle (default) or cleanly replace.",
    )
    parser.add_argument(
        "--hotkeys",
        choices=("safe", "enabled", "menu_only"),
        default=None,
        help="Override bundle hotkey conflict policy.",
    )
    parser.add_argument(
        "--yes",
        action="store_true",
        help="Run non-interactively without GUI prompts.",
    )
    args = parser.parse_args(argv)

    if args.yes or args.target:
        targets = list(args.target)
        if not targets:
            if mobu_info is not None:
                targets = [mobu_info["user_config"]]
            else:
                targets = [item["config_dir"] for item in discover_mobu_config_dirs()]
        if not targets:
            print("ERROR: No MotionBuilder config directory found. Pass --target <path>.")
            return 1
        for target in targets:
            report = preflight_inspect(target)
            print(_format_preflight_summary(report))
            result = install_to_config(
                target, mode=args.mode, hotkeys_mode=args.hotkeys
            )
            print(
                "Installed %d files to %s"
                % (result["files_copied"], result["config_dir"])
            )
            if mobu_info is not None and os.path.normcase(target) == os.path.normcase(
                mobu_info["user_config"]
            ):
                _hotload_in_mobu(target)
        return 0

    return _run_standalone_gui()


if __name__ == "__main__":
    raise SystemExit(main())
else:
    # MotionBuilder drag-and-drop executes scripts with __name__ != "__main__"
    if _detect_running_mobu() is not None:
        main([])
'''


UNINSTALL_SCRIPT_TEMPLATE = r'''#!/usr/bin/env python
"""Cleanly uninstall a MotionBlender bundle from MotionBuilder user config.

Safety guarantees:
  - Removes ONLY files recorded in ``installed_bundle_files.json`` (or our
    manager directory and ``000_MobuToolsManagerBootstrap.py``).
  - Never removes or modifies your other scripts in PythonStartup/ or Scripts/.
  - Never modifies foreign ActionScript.txt slots or Keyboard/*.txt entries.
"""

from __future__ import absolute_import

import argparse
import json
import os
import shutil
import sys


def _detect_running_mobu_config():
    try:
        import pyfbsdk

        return os.path.abspath(str(pyfbsdk.FBSystem().UserConfigPath))
    except Exception:
        return None


def _prune_empty_parents(path, stop_dir):
    stop_norm = os.path.normcase(os.path.abspath(stop_dir))
    current = os.path.dirname(os.path.abspath(path))
    while os.path.normcase(current) != stop_norm and len(current) > len(stop_norm):
        try:
            if not os.listdir(current):
                os.rmdir(current)
            else:
                break
        except OSError:
            break
        current = os.path.dirname(current)


def uninstall_from_config(config_dir):
    config_dir = os.path.abspath(config_dir)
    receipt_path = os.path.join(
        config_dir, "MotionBuilderToolsManager", "installed_bundle_files.json"
    )
    removed = []

    if os.path.isfile(receipt_path):
        try:
            with open(receipt_path, "r", encoding="utf-8-sig") as stream:
                receipt = json.load(stream)
            recorded_files = list(receipt.get("files") or [])
        except Exception:
            recorded_files = []
        for rel in recorded_files:
            candidate = os.path.abspath(os.path.join(config_dir, rel))
            try:
                if os.path.commonpath([candidate, config_dir]) != config_dir:
                    continue
            except ValueError:
                continue
            if os.path.isfile(candidate):
                os.remove(candidate)
                removed.append(rel)
                _prune_empty_parents(candidate, config_dir)
        os.remove(receipt_path)
    else:
        bootstrap_file = os.path.join(
            config_dir, "PythonStartup", "000_MobuToolsManagerBootstrap.py"
        )
        if os.path.isfile(bootstrap_file):
            os.remove(bootstrap_file)
            removed.append("PythonStartup/000_MobuToolsManagerBootstrap.py")
        manager_dir = os.path.join(config_dir, "Scripts", "mobu_tools_manager")
        if os.path.isdir(manager_dir):
            shutil.rmtree(manager_dir)
            removed.append("Scripts/mobu_tools_manager/")

    # Remove leftover __pycache__ inside mobu_tools_manager if directory still exists.
    manager_dir = os.path.join(config_dir, "Scripts", "mobu_tools_manager")
    if os.path.isdir(manager_dir):
        for root, dirs, _files in os.walk(manager_dir, topdown=False):
            for name in dirs:
                if name == "__pycache__":
                    shutil.rmtree(os.path.join(root, name), ignore_errors=True)
            try:
                if not os.listdir(root):
                    os.rmdir(root)
            except OSError:
                pass

    return {"config_dir": config_dir, "removed_count": len(removed)}


def _shutdown_running_manager():
    try:
        import builtins

        manager = getattr(builtins, "_motionbuilder_tools_manager", None)
        if manager is not None and hasattr(manager, "shutdown"):
            manager.shutdown()
            setattr(builtins, "_motionbuilder_tools_manager", None)
    except Exception:
        pass


def main(argv=None):
    mobu_config = _detect_running_mobu_config()
    if mobu_config is not None and not argv:
        try:
            from PySide6 import QtWidgets
        except ImportError:
            from PySide2 import QtWidgets

        choice = QtWidgets.QMessageBox.question(
            None,
            "Uninstall MotionBlender Bundle",
            "Remove installed MotionBlender bundle files from:\n%s\n\n"
            "Your other scripts, ActionScript.txt, and Keyboard files will NOT be touched."
            % mobu_config,
            QtWidgets.QMessageBox.Yes | QtWidgets.QMessageBox.No,
            QtWidgets.QMessageBox.No,
        )
        if choice != QtWidgets.QMessageBox.Yes:
            return 0
        _shutdown_running_manager()
        result = uninstall_from_config(mobu_config)
        QtWidgets.QMessageBox.information(
            None,
            "Uninstall Complete",
            "Removed %d installed bundle file(s) from:\n%s"
            % (result["removed_count"], result["config_dir"]),
        )
        return 0

    parser = argparse.ArgumentParser(
        description="Uninstall MotionBlender bundle from MotionBuilder user config."
    )
    parser.add_argument(
        "--target",
        action="append",
        required=True,
        help="Target MotionBuilder config directory.",
    )
    parser.add_argument(
        "--yes",
        action="store_true",
        help="Confirm non-interactive uninstall.",
    )
    args = parser.parse_args(argv)
    for target in args.target:
        result = uninstall_from_config(target)
        print(
            "Removed %d bundle file(s) from %s"
            % (result["removed_count"], result["config_dir"])
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
else:
    if _detect_running_mobu_config() is not None:
        main([])
'''


def render_install_script(metadata):
    payload_json = json.dumps(metadata, indent=2, sort_keys=True)
    return INSTALL_SCRIPT_TEMPLATE.replace("__BUNDLE_METADATA_JSON__", payload_json)


def render_uninstall_script():
    return UNINSTALL_SCRIPT_TEMPLATE
