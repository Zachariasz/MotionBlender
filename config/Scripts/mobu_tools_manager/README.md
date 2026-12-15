# MotionBuilder Tools Manager

`mobu_tools_manager` is the lifecycle, dispatch, shortcut, UI, and shared-runtime
layer for the managed Python tools in this MotionBuilder configuration. It
starts once with MotionBuilder, exposes features through stable IDs, and owns
the callbacks, Qt resources, input state, settings, and cleanup needed to make
reloads safe.

This README covers this package and its direct integration points only. For the
detailed lifecycle rules and migration contracts, see the
[engineering guide](../MOBU_TOOLS_MANAGER_GUIDE.md).

## Current scope

The catalog currently contains 86 managed features:

- 63 use manager-native modules under `mobu_tools_manager`.
- The remaining 23 entries use the compile-once legacy adapter for scripts that
  have not yet been migrated.
- Features are grouped under Transform, FCurves, Objects/Scene,
  Animation/Story, Input/UI, Pickers, and Developer.

The package targets MotionBuilder 2024-2027 and Python 3.10-3.13. It uses
`pyfbsdk`, `pyfbsdk_additions`, and the Qt binding bundled with MotionBuilder:
PySide6 when available, with a PySide2 fallback. Input capture and some native
UI operations are Windows-specific. Fast Render additionally requires an
`ffmpeg` executable with the `qtrle` encoder available on `PATH`.

## Startup and everyday use

MotionBuilder starts the manager through:

[`../../PythonStartup/000_MobuToolsManagerBootstrap.py`](../../PythonStartup/000_MobuToolsManagerBootstrap.py)

The startup loader adds the sibling `Scripts` directory to `sys.path` and calls
`mobu_tools_manager.bootstrap.bootstrap()`. Bootstrap shuts down any previous
manager before constructing a replacement, so running the loader again must
not duplicate callbacks, filters, timers, menus, tools, or helper resources.

The editable source copy of the startup loader is
[`bootstrap_template.py`](bootstrap_template.py). Keep it identical to the file
in `PythonStartup` when startup behavior changes.

Open the modeless manager window from:

```text
Python Tools > MotionBuilder Tools Manager
```

That entry is a short-lived Qt menu action which opens the modeless manager
window directly. On startup, the manager removes an old native `FBTool` entry
with the same name so it cannot produce a second, empty undocked window.

The window supports search, feature actions, shortcut editing, Quick Favorites
configuration, interaction settings, status/timing inspection, and explicit
diagnostics export. Right-click a feature row for **Run** or **Stop**,
**Enable** or **Disable**, **Reload**, and shortcut actions. Double-click an
ActionScript-backed feature row to edit its shortcut. The lower row contains
only **Quick Favorites...** and **Export Diagnostics**. The Python Tools menu
also receives dynamic **Start / Stop Codex Bridge** and **Start / Stop
Antigravity Bridge** actions while it is visible.

The Viewer toolbar includes **Fast Render** followed by an **Export Single** /
**Export All** split control. **Fast Render** captures the active take from the
current Viewer camera to a QuickTime Animation (`.mov`) movie, matching the
active camera's grid visibility (`ShowGrid`/`ViewShowGrid`). **Export Single**
exports only the active take for the configured hierarchy objects to
`<folder>/<take_name>.fbx` in the saved export folder, while **Export All**
exports all takes according to the configured take settings; the narrow down-arrow opens scene-specific settings
for the destination folder/file, one-take-per-file behavior, and the exact
hierarchy objects to include. These custom toolbar controls do not accept
keyboard focus, so Enter remains available to the active MotionBuilder context
after a toolbar click.

For manual use from MotionBuilder's Python editor:

```python
from mobu_tools_manager import restart_manager, show_manager

restart_manager()
show_manager()
```

## Runtime flow

```mermaid
flowchart TD
    A["PythonStartup loader"] --> B["bootstrap.bootstrap()"]
    B --> C["restart_manager()"]
    C --> D["MotionBuilderToolsManager singleton"]
    D --> E["Settings and shortcut managers"]
    D --> F["Shared RuntimeServices"]
    D --> G["Story and Viewer UI controllers"]
    D --> H["Resident services and warmup"]
    I["Stable feature ID"] --> J["Catalog FeatureSpec"]
    J --> K["NativeAdapter or LegacyAdapter"]
    K --> L["Feature entrypoint"]
    F --> L
```

`builtins._motionbuilder_tools_manager` is the one intentional global owner.
Feature modules must not create competing lifecycle singletons in `builtins`.

## Package map

| Path | Responsibility |
| --- | --- |
| [`__init__.py`](__init__.py) | Small, stable public API and reload-safe singleton access. |
| [`bootstrap.py`](bootstrap.py) | Idempotent startup and Python Tools actions for the manager and bridges. |
| [`manager.py`](manager.py) | Feature dispatch, enable/disable/reload, shortcuts, warmup, diagnostics, and shutdown orchestration. |
| [`catalog.py`](catalog.py) | Declarative `FeatureSpec` catalog, stable IDs, categories, dependencies, entrypoints, slots, and validation. |
| [`runtime.py`](runtime.py) | Shared MotionBuilder/Qt services exposed through `CommandContext`. |
| [`native.py`](native.py) | Import-once adapter for manager-native modules. |
| [`legacy.py`](legacy.py) | Compile-once compatibility adapter for existing standalone scripts. |
| [`settings.py`](settings.py) | Versioned per-user settings, validation, invalid-file recovery, and atomic writes. |
| [`shortcuts.py`](shortcuts.py) | ActionScript and keyboard-profile parsing, conflicts, backups, rescans, and temporary native-action dispatch. |
| [`ui.py`](ui.py) | Modeless manager window. |
| [`diagnostics.py`](diagnostics.py) | Bounded in-memory event history and explicit JSON export. |
| [`bundle.py`](bundle.py) | Optional `bundle_manifest.json` loader, feature/toolbar filtering, and manifest merging. |
| [`bundler.py`](bundler.py) | Modular ZIP bundle packager with AST dependency closure, MB/Python/PySide compatibility audit, and isolated import verification. |
| [`installer_template.py`](installer_template.py) | Self-contained multi-version `install_bundle.py` (MB drag-and-drop + standalone) and `uninstall_bundle.py` templates. |
| [`generated_actions/`](generated_actions/) | Tiny ActionScript wrappers that call `dispatch(stable_feature_id)`. |

### Functional subpackages

| Package | Responsibility |
| --- | --- |
| [`features/`](features/) | Manager-native command, tool, and service entrypoints. |
| [`interactions/`](interactions/) | Shared G/R/S state machine, input policy, constraints, numeric input, cursor, and overlay presentation. |
| [`object_transforms/`](object_transforms/) | Viewer move/rotate/scale strategies, target snapshots, frozen axis guide, and HIK manipulation. |
| [`motion_path/`](motion_path/) | 3D Viewport Motion Path smooth and grab brushes (world-space XYZ relaxation/sculpting, camera projection, time windowing, and axis/plane locks). |
| [`rotation_path/`](rotation_path/) | Passive 3D Rotation Motion Path viewport overlay (Aim Arc + Twist Ribbon, Orientation Mini-Triads, Tri-Axis Orbit Trails, geodesic angular-speed heatmap, SO(3)+Euler glitch outlier mode, and World/Pivot/Local reference spaces). |
| [`fcurves/`](fcurves/) | Focused visible-channel discovery, direct key insertion, loop boundary tangent/value synchronization, exact Hermite multi-layer baking, neighbor feathering, smooth brush, FCurves settings/toolbar (`...`), key snapshots/mutation, view mapping, move/scale, and tangent operations. |
| [`constraints/`](constraints/) | Parent/Child constraint discovery, multi-parent 1f space switching, Smart HIK `Aux1` grab/release, forward/backwards unparenting, layer-aware `Offset T/R` keying, time-shifting, deletion, and timeline visualization helpers. |
| [`story/`](story/) | Story clip operations, settings, native toolbar integration, and native context-menu integration. |
| [`viewer/`](viewer/) | Manager-owned controls positioned beside the native Viewer toolbar. |
| [`quick_favorites/`](quick_favorites/) | Quick Favorites settings validation and editor UI. |
| [`exporting/`](exporting/) | Scene-persistent FBX export settings, hierarchy editor, and exact-model export. |

## Shared runtime services

`RuntimeServices` constructs one shared service graph and passes a lazy
`CommandContext` to native feature entrypoints. The context exposes:

- MotionBuilder system, application, player, action manager, scene, current
  take, and current animation layer.
- Selection and scene indexes with explicit invalidation.
- Focused visible-FCurve discovery and graph-view transforms. Hidden channels
  with selected keys are never action targets.
- One Qt application event filter and UI-context classifier.
- One input router, interaction coordinator, cursor/overlay coordinator,
  transport time-change observer channel (`add_time_change_observer` /
  `notify_time_changed`, keeping 3D Rotation Motion Path and Motion Path
  overlays synchronized immediately during Win32 `Ctrl+Wheel`, `Ctrl+RMB`, and
  hotkey scrubbing), and ~30 Hz trailing-coalesced FCurve evaluation scheduler
  (`EvaluationScheduler` with immediate `flush_now()` invalidation on commit/cancel
  and `O(1)` same-widget `MouseMove` fast-path in `UIContextService`).
- Undo helpers and manager-owned HIK character manipulation.
- Shared Story settings and diagnostics.

Scene destruction, file open/new, take replacement, UI reconstruction, and
wrapper-access errors invalidate the relevant caches. Native features must
reacquire MotionBuilder and native Qt wrappers through the context instead of
retaining them indefinitely.

The shared FCurve graph transform validates competing axis-label OCR scales
against MotionBuilder's 1/2/5 major-grid cadence. This prevents an internally
consistent digit misread from making multi-key G/R/S gestures move at an
integer-multiple value speed. Axis-label hypotheses are matched by logical
major-grid steps before their values are fitted to physical pixel rows, so
integer-rounded 42/43-pixel gaps cannot shift the Scale pivot. Equally
supported hypotheses prefer the closest 1/2/5 cadence before a small OCR mask
score advantage. Strong selected-key horizontal guide rows are used even when
the graph exposes no matching vertical guide, and their multi-key alignment is
the strongest calibration signal. When multiple selected keys expose only the
top and bottom selection bounds, those rows and the captured value extrema
directly determine both vertical scale and origin before OCR is considered.
For the time axis, pixel-level bottom ruler tick and frame-label OCR calibrates
the visible time span directly when MotionBuilder's displayed time span
diverges under zoom/pan, while blue zero-axis row injection, quantized 1/2/5
cadence tie-breaking, and single-row minor-grid scaling keep deep decimal zooms
aligned.

### Interactive transform transitions

Viewer Move, Rotate, and Scale capture one immutable operation-start snapshot.
Every valid X/Y/Z press starts a new segment at the axis-key cursor while
retaining typed numeric input. Move retains only the pre-lock displacement on
the newly active axis, Rotate retains only the angular twist around that axis,
and Scale retains only that axis's current scale factor; all other components
are restored. Cycling any transform to off restores all components.
Scale completes its axis-transition evaluation before capturing the next
segment, preventing stale free-scale values from returning on the other axes.

Changing to a different G/R/S mode fully cancels the current operation before
the replacement captures. Repeating G in Viewer Move and S in Viewer Scale is
a consumed no-op. Repeating R in Viewer Rotate is the exception: it restores
the original rotations, clears the axis, and switches orbit/trackball mode in
the same undo/input session. FCurve Move axis changes retain only the locked
time or value component and restore the other; unlocking restores both.
FCurve tangent/scale constraints and Shift/Ctrl modifier changes keep their
continuous-rebase behavior.

FCurve `G` (Move), `R` (Rotate Tangents), and `S` (Scale) also support
time-based **Falloff Radius** (`falloff_radius`, in frames): on capture they
read MotionBuilder's visible `TopPanel/FallOffRadius` field (falling back to
the `...` FCurves Tools Settings value) and apply smooth cosine falloff to
unselected keys (and cubic tangents) within the radius. Scrolling the **Mouse
Wheel** during FCurve `G`, `R`, or `S` adjusts the Falloff Radius live (`±1f`,
`Ctrl`: `±5f`, `Shift`: `±0.25f`) with translucent falloff-zone guides on the
canvas, persisting on commit and restoring the initial radius on cancel.

All `pyfbsdk` calls must run on MotionBuilder's main UI thread. Native hook or
worker callbacks may enqueue primitive data, but they must not access SDK
objects directly.

## Manager-native features

These catalog entries currently point directly at modules in `features/`:

| Stable ID | Kind | Implementation |
| --- | --- | --- |
| `transform.reset_translation` | command | `features/transform_reset.py` |
| `transform.reset_rotation` | command | `features/transform_reset.py` |
| `transform.reset_scale` | command | `features/transform_reset.py` |
| `transform.move_camera_plane` | command | `features/transform_move.py` |
| `transform.rotate_mouse_orbit` | command | `features/transform_rotate.py` |
| `transform.precision` | tool | `features/transform_precision.py` |
| `transform.scale_mouse_distance` | command | `features/transform_scale.py` |
| `viewer.motion_path_brush` | tool | `features/motion_path_brush.py` |
| `viewer.motion_path_smooth_brush` | tool | `features/motion_path_smooth_brush.py` |
| `viewer.motion_path_grab_brush` | tool | `features/motion_path_grab_brush.py` |
| `viewer.foot_pin` | tool | `features/foot_pin.py` |
| `viewer.rotation_motion_path` | tool | `features/rotation_motion_path.py` |
| `viewer.motion_path_time_offset` | tool (resident hotkey) | `features/motion_path_time_offset.py` |
| `viewer.toggle_global_local_reference` | resident service | `features/reference_mode.py` |
| `viewer.display_mode_menu` | resident service | `features/viewer_display_menu.py` |
| `animation.playback_frame_mode_menu` | resident service | `features/playback_frame_mode.py` |
| `fcurves.add_key` | command | `features/fcurve_add_key.py` |
| `fcurves.sync_loop_tangents` | command | `features/fcurve_sync_loop_tangents.py` |
| `fcurves.feather_neighbors` | command | `features/fcurve_feather_neighbors.py` |
| `fcurves.smooth_keys` | command | `features/fcurve_smooth_keys.py` |
| `fcurves.brush` | tool | `features/fcurve_brush.py` |
| `fcurves.smooth_brush` | tool | `features/fcurve_smooth_brush.py` |
| `fcurves.grab_brush` | tool | `features/fcurve_grab_brush.py` |
| `fcurves.flatten_keys` | command (resident hotkey) | `features/fcurve_flatten.py` |
| `fcurves.warp_curve` | tool (resident hotkey) | `features/fcurve_warp_curve.py` |
| `fcurves.contact_lock` | command | `features/fcurve_contact_lock.py` |
| `fcurves.knee_pop_soften` | command | `features/fcurve_knee_pop.py` |
| `fcurves.limb_pop_sculpt` | command | `features/fcurve_limb_pop_sculpt.py` |
| `objects.find_in_hierarchy` | command | `features/find_in_hierarchy.py` |
| `objects.parent_child_constraint` | command | `features/parent_child_constraint.py` |
| `objects.parent_child_manage` | command | `features/parent_child_manage.py` |
| `objects.parent_child_timeline_keys` | resident service | `features/parent_child_timeline_keys.py` |
| `ui.quick_favorites` | tool | `features/quick_favorites.py` |
| `story.reset_selected_clips` | command | `features/story_reset_clips.py` |
| `story.move_selected_clips_to_zero` | command | `features/story_move_clips_to_zero.py` |
| `story.insert_current_take` | command | `features/story_insert_current_take.py` |
| `animation.render_side_front` | command | `features/render_two_cameras.py` |
| `scene.export_fbx` | command | `features/export_fbx.py` |
| `animation.timeline_go_to_next_take` | command | `features/timeline_navigation.py` |
| `animation.timeline_go_to_previous_take` | command | `features/timeline_navigation.py` |
| `animation.timeline_step_forward_10_frames` | command | `features/timeline_navigation.py` |
| `animation.timeline_step_backward_10_frames` | command | `features/timeline_navigation.py` |
| `animation.timeline_go_to_take_start` | command | `features/timeline_navigation.py` |
| `animation.timeline_go_to_take_end` | command | `features/timeline_navigation.py` |
| `animation.timeline_step_forward_fps` | command | `features/timeline_navigation.py` |
| `animation.timeline_step_backward_fps` | command | `features/timeline_navigation.py` |
| `animation.timeline_next_marker` | command | `features/timeline_navigation.py` |
| `animation.timeline_previous_marker` | command | `features/timeline_navigation.py` |
| `animation.timeline_add_local_marker` | command | `features/timeline_navigation.py` |
| `animation.timeline_toggle_alt_range` | command | `features/timeline_alt_range.py` |
| `input.timeline_navigation_hotkeys` | resident service | `features/timeline_navigation.py` |
| `ui.save_options_templates` | resident service | `features/save_options_templates.py` |
| `input.alt_wheel_preview_speed` | resident service | `features/alt_wheel_preview_speed.py` |
| `input.ctrl_wheel_frame_scrub` | resident service | `features/ctrl_wheel_frame_scrub.py` |
| `input.ctrl_rmb_drag_scrub` | resident service | `features/ctrl_rmb_drag_scrub.py` |
| `input.block_alt_menu_focus` | resident service | `features/block_alt_menu_focus.py` |
| `input.character_keying_hotkeys` | resident service | `features/character_keying_hotkeys.py` |
| `animation.timeline_marker_labels` | resident service | `features/timeline_marker_labels.py` |
| `selection.deselect_all` | resident service | `features/deselect_all.py` |
| `ui.motion_blender_topbar_menu` | resident service | `features/motion_blender_menu.py` |
| `scene.grid_axis_lines` | resident service | `features/grid_axis_lines.py` |
| `developer.codex_bridge` | on-demand service | `features/codex_bridge.py` |
| `developer.antigravity_bridge` | on-demand service | `features/antigravity_bridge.py` |

Every other catalog entry is still represented through `LegacyAdapter`. That
adapter reads and compiles a legacy source file once, retains its namespace when
required, and exposes the declared entrypoint without repeatedly reading the
file. Do not bypass either adapter from new integrations.

## Stable public API

External wrappers should import only from `mobu_tools_manager` and address
features by stable catalog ID:

```python
from mobu_tools_manager import (
    disable,
    dispatch,
    dispatch_native_action,
    enable,
    get_manager,
    reload_feature,
    restart_manager,
    show_manager,
)

dispatch("story.insert_current_take")
```

Do not import a feature implementation directly in new launchers. Existing
compatibility files may do so to preserve an older callable interface, but they
are not the pattern for new code.

## Feature contracts

Manager-native modules have no autorun behavior. Their catalog kind determines
the lifecycle contract.

Command:

```python
def execute(context):
    ...
```

Tool:

```python
def show(context):
    ...

def close():
    ...
```

Service:

```python
def start(context):
    ...

def stop():
    ...

def status():
    return {"running": True}
```

`start()` must be idempotent. `stop()` must completely reverse partial and
complete startup, including callbacks, observers, timers, hooks, helpers,
widgets, cursor state, and retained wrappers. Cleanup must also be safe from the
manager's early `FBApplication.OnFileExit` callback.

## Adding or migrating a feature

1. Choose a permanent, descriptive feature ID. Paths and display names may
   change; the ID must remain stable.
2. Implement the appropriate native contract in `features/` or a focused
   subpackage. Do not execute feature logic at import time.
3. Add a `FeatureSpec` to [`catalog.py`](catalog.py).
4. Use `files` only for represented legacy, launcher, or startup paths. Record
   manager-native modules and shared helpers in `implementation_files`.
5. Declare dependencies, action slot, default shortcut, warmup policy, context
   requirements, resident state, and stop entrypoint explicitly.
6. Dispatch through the package API. Do not add a second global event filter,
   application-exit callback, input router, cursor owner, or evaluation loop.
7. Add offline tests and run catalog validation. Keep a legacy feature active
   until its native replacement passes the required live MotionBuilder checks.

For G/R/S and FCurve migrations, follow the
[transform and FCurve migration standard](../MOBU_TRANSFORM_FCURVE_MIGRATION_STANDARD.md).

## Shortcuts and ActionScript

[`../ActionScript.txt`](../ActionScript.txt) maps manager-owned slots to the
two-line wrappers under [`generated_actions/`](generated_actions/). A wrapper
contains only:

```python
from mobu_tools_manager import dispatch
dispatch("stable.feature_id")
```

The manager preserves unmanaged ActionScript slots. Shortcut edits apply to the
currently active MotionBuilder interaction profile, block conflicts by default,
back up edited files, and request the appropriate MotionBuilder rescan. Because
the manager starts before MotionBuilder finishes applying the user's keyboard
mode, it refreshes the active profile before it displays or changes a shortcut.
Double-click an ActionScript-backed feature in the manager list, or right-click
it and choose **Edit Shortcut**, to open the shortcut editor. The same context
menu also offers **Run** (or **Stop** while the feature is running), the current
**Enable** or **Disable** action, **Reload**, and **Reset Shortcut**.
Conflict warnings show a managed feature or legacy ActionScript filename when it
can be resolved, alongside the canonical MotionBuilder action name. Multiple
bindings use native `|` syntax, for example:

```text
{CTRL:J*DN}|{CTRL:J*UP}
```

No-modifier G, R, and S have an additional resident launch path through the
shared Qt filter for immediate Viewer response. Their ActionScript wrappers
remain the fallback path.

`X` toggles the Viewer reference mode between Global and Local while the pointer
is over the Viewer. The resident service uses the shared input router and sends
MotionBuilder's existing `F5`/`F6` Viewer shortcut pair directly, so it does
not rewrite or rescan the active keyboard map while the application runs.
When MotionBuilder does not expose the current native Viewer action to Qt, the
first press assumes Global and switches to Local; later presses use the
manager's tracked mode.

The backtick key (`` ` ``) opens **Playback Frame Mode**, a transient menu that
sets the transport's native `FBPlayerControl.SnapMode` to **No Snap**, **Snap
on Frames**, **Play on Frames**, or **Snap & Play on Frames**. It is routed by
the manager's shared input service, so it does not modify or rescan the active
keyboard profile.

`Z` opens **Viewer Display** only while the pointer is over a 3D Viewer.  Its
menu dispatches MotionBuilder's declared native actions for **Toggle
Overlays**, **Solid**, **Wire**, and **Toggle X-Ray** after the popup closes.
It uses the manager-owned temporary shortcut/restore boundary shared with
Quick Favorites; it does not call `FBRenderer.SetViewingOptions()` or match
same-named Qt actions from unrelated tools. It is routed through the shared
input service and remains inactive in text fields, dialogs, popups, and
non-Viewer contexts. Like Quick Favorites, the last selected row is centered
under the cursor when the menu next opens; the menu remains within the active
screen. The feature currently defaults to disabled after MotionBuilder 2026
crash investigation; enable it only after the native-action route is verified
in an isolated host session.

`Shift+V` starts **Flatten FCurve Keys** (`fcurves.flatten_keys`) exclusively
while the pointer is over the FCurves editor (leaving `Shift+V` untouched as
`pose.paste_selected` in the 3D Viewer and other windows, and keeping `Ctrl+V`
Paste intact everywhere). It immediately enters a live bipolar interactive
slider starting at `0%` with a Blender Breakdown-style HUD along the bottom of
the FCurves canvas: moving right (`0%` to `+100%`) flattens selected keys on
each visible curve toward that curve's last selected key, moving left (`0%` to
`-100%`) flattens toward its first selected key, and inner cubic tangents
smoothly flatten to `0°` while preserving outer boundary handles. Pressing `Tab`
switches live between **Flatten** and **Match Edge** (preserving the active
slider percentage and restoring boundary keys cleanly): **Match Edge** anchors
the first/last endpoints of each selected island (`>= 3` keys; no-op for `2`
keys) and smoothly eases interior keys toward the right key (`+100%`) or left
key (`-100%`) using monotone-clamped boundary tangents, directional progression
near the anchor, **Mouse Wheel** (or `[`/`]`) curve-tension control (`0%–100%`,
persisted as `flatten_edge_tension`), and proportional partial-tangent
preservation (`T` toggles `Auto` / `Keep`). Returning to `0%` or cancelling
(`RMB`/`Esc`) losslessly restores original values, tangent modes, and
selection; `Shift` (after releasing the launch chord) enables `0.1x` precision,
`Ctrl` snaps in `10%` increments, and numeric entry accepts exact signed
percentages.

`Shift+W` toggles **FCurve Virtual Warp Curve** (`fcurves.warp_curve`, also available in the FCurves Quick Favorites context menu and the `...` FCurves toolbar menu) exclusively while the pointer is over the FCurves editor. It projects a lightweight 2D control spline directly over visible FCurves—auto-seeding salient extrema with `0.0` initial error and zero key reducing—allowing artists to add (`Ctrl+LMB` / double-click), remove (`Del`/`X`), pin (`P`), and drag handles in both Value (Y) and Time (X) with overshoot-free Fritsch–Carlson PCHIP interpolation and analytical chain-rule derivative preservation. `Enter` commits directly in one balanced undo transaction, `Shift+Enter` commits to a non-destructive native `Additive` animation layer (leaving the base curve untouched), and `Esc` restores the exact starting snapshot.

**Stabilize Contacts (Foot Lock)** (`fcurves.contact_lock`, available in both Viewer and FCurves Quick Favorites (`Q`) and in the FCurves `...` settings toolbar) interactively detects low-velocity contact plateaus in world space on selected models' `Lcl Translation` (and optional `Lcl Rotation` via `R`) curves with airborne swing-apex rejection and smooth anti-pop edge blending. Drag left/right to scale flatten strength (`0%–100%`, with `Shift` `0.1x` precision, `Ctrl` `10%` snap, and numeric `%` input), scroll **Mouse Wheel** to adjust detection aggressiveness (`cm/frame`), press `X`/`Y`/`Z` for 2-state single-axis isolation or `Shift+X`/`Shift+Y`/`Shift+Z` for plane exclusion (e.g. `Shift+Y` locks `XZ` sliding without altering vertical `Y`), press `F` to cycle `Y` target (`Global Floor Y=0` default—automatically calibrated in world space and compensated for HumanIK foot/toe/Aux sole heights via `FootBottomToAnkle`/`GetTOffset` so one floor height works for both feet and toes—`Zone Min Y`, `Zone Median`, `First Key`), and press `D` to cycle detection scope (`Auto`, `3D`, `Per-Axis`). `LMB`/`Enter` commits in a single undo transaction and leaves strictly the flattened zone keys selected (excluding edge-feathered neighbors); `RMB`/`Esc` restores all curves, tangents, and selection losslessly.

**Soften Knee Pops** (`fcurves.knee_pop_soften`, available in both Viewer and FCurves Quick Favorites (`Q`) and in the FCurves `...` settings toolbar) detects HumanIK leg hyperextension (`d / (L1 + L2)`) and rapid extension-flexion angular snaps across the selected key range (or active take span) and softens them in real time via a `0%–100%` left/right drag HUD slider (`Shift` `0.1x` precision, `Ctrl` `10%` snap, numeric `%` entry). Scroll **Mouse Wheel** (or `Up`/`Down`) to tune the Soft-IK margin (`0.2%–8.0%`, default `1.5%`), press `M` to cycle correction target (`AUTO` grounded→Hips / airborne→Foot IK, `HIPS`, `FOOT`, `50/50`), press `L` to cycle leg filter (`BOTH`, `LEFT`, `RIGHT`), and press `[` / `]` (or `Left`/`Right`) to jump the playhead between detected pop peaks. Works on both dense (baked) and sparse (hand-keyed) curves, commits in one undo transaction (`LMB`/`Enter`), and restores all keys and tangents losslessly on `RMB`/`Esc`.

**Sculpt Limb Pop** (`fcurves.limb_pop_sculpt`, available in Viewer and FCurves Quick Favorites (`Q`), in the FCurves `...` settings toolbar, and bindable via ActionScript slot 57) lets you park on a frame with a visible limb pop, select any bone or effector of any of the 4 HumanIK limbs (`left_leg`, `right_leg`, `left_arm`, `right_arm` — including `Aux` effectors), and interactively bend (`-`) or extend (`+`) the limb around the playhead with a bipolar left/right drag HUD slider (`±45°`, `Shift` `0.1x` precision, `Ctrl` `5°` snap, numeric degree entry). Press `M` / `Tab` to switch target controllers (`BOTH 50/50`, `HAND`/`FOOT ONLY`, `CHEST`/`HIPS ONLY`), scroll **Mouse Wheel** to adjust the full-strength core key range (`±0–120f`), scroll **`Shift + Mouse Wheel`** to adjust the C1 cosine smoothing falloff wings (`0–120f`), press `V` (legs) to toggle `Along Limb` vs `Vertical Y` Hips motion, press `K` to toggle `Smart Keys` vs `Per-Frame` sparse keying, and press `[` / `]` (or `Left`/`Right`) to scrub preview frames around the anchored pop. Commits in one undo transaction (`LMB`/`Enter`) and restores all keys, tangents, and playhead losslessly on `RMB`/`Esc`.

**Feather FCurve Neighbors** (`fcurves.feather_neighbors`, available in FCurves Quick Favorites (`Q`) and in the `...` FCurves settings toolbar) supports two modes cycled via `M` or chosen in `...`: **Bridge Ease** and **Taubin Relax** lock selected key islands (`±window_frames`, dynamically resized via **Mouse Wheel** `±1f` / `Ctrl+Wheel` `±5f`) and blend neighboring unselected keys smoothly into them cleanly with `LMB`/`Enter` confirm and `RMB`/`Esc` lossless restore.

**Smooth Selected Keys** (`fcurves.smooth_keys`, available in FCurves Quick Favorites (`Q`)) interactively smooths (`0%` to `+100%`, dragging right) or sharpens (`0%` to `-100%`, dragging left) interior selected keys (`>= 3` keys per curve/island) while keeping each span's first and last selected key strictly anchored. Press `M` or `Tab` to toggle **Curve (Hermite)** (adapting to outer incoming/outgoing slopes with **Mouse Wheel** / `[`/`]` edge tension `0%–100%`) vs **Linear** baseline, `T` to toggle `Auto` / `Keep` interior cubic tangents, `Shift` for `0.1x` precision, `Ctrl` for `10%` snapping, or type signed percentages directly; `LMB`/`Enter` commits in a single undo transaction and `RMB`/`Esc` restores original values, tangents, and selection losslessly.

**FCurve Smooth Brush** (`fcurves.smooth_brush`, unified in FCurves Quick Favorites (`Q`) as **Curve Brush** `fcurves.brush` remembering last-used mode, and also directly accessible in `...`) enters a multi-stroke curve relax brush over the active FCurve canvas with a dedicated `NoFocus` floating corner toolbar (`CurveBrush`: `Smooth <-> Grab`, radius `-`/`R`/`+`, strength `-`/`Str`/`+`, `2D`/`1D`, `Lock`, `Sync`, `x`) while keeping the OS cursor visible and all hotkeys active (`-`/`=` strength, `[`/`]` or `Shift+Wheel` radius, `L` lock selected, `X` `2D`/`1D`, `C` resync, `Tab`/`G` Grab, `Esc`/`RMB`/`Enter` exit), including multi-layer additive/base views with pre-grab metric capture, `NoAntialias` 7-digit bottom time-ruler X calibration, beam-searched Y glyph OCR, blue zero-axis pairing, pixel-overlap curve alignment verification, surface reacquisition, configurable **Camera Sync** (`Auto-Snap on Desync` default / `Always Frame on Enter` / `Off`), `bisect` horizontal key pruning, 60 Hz drag / 33 Hz hold pacing, throttled evaluation with stroke-end flush, 1 undo transaction per stroke, `Shift` precision `0.25x`, and pass-through `Space` playback / `MMB` / `F`/`A` / non-Shift `Wheel` / `Ctrl`/`Alt` navigation.

**FCurve Grab Brush** (`fcurves.grab_brush`, unified in FCurves Quick Favorites (`Q`) as **Curve Brush** `fcurves.brush` remembering last-used mode, and also directly accessible in `...`) shares the `NoFocus` floating corner toolbar (`CurveBrush`: `Grab <-> Smooth`, radius `-`/`R`/`+`, falloff, `Free`/`X:Time`/`Y:Val` axis lock, `2D`/`1D`, `Lock`, `Sync`, `x`) and enters a Blender Sculpt Mode–style soft grab brush over the active FCurve canvas with the same pixel-verified **Camera Sync** (`Auto-Snap on Desync` / `Always Frame on Enter` / `Off`), manual **`C`** Snap & Re-Sync hotkey, navigation dot suppression, `bisect` key pruning, and throttled evaluation with commit/cancel flush. At `LMB` press, it captures every eligible key inside the brush reach (including curve endpoints, respecting `Lock Selected Keys` via `L`) with fixed stroke-start falloff weights (`Smooth`, `Sphere`, `Linear`, `Sharp`, cycled via `F`), and smoothly displaces them as you drag in **Free 2D (Time + Value)** with live **`X` (Time)** and **`Y` (Value)** axis locks, jump-free **`Shift` `0.25x` precision**, direction-aware two-pass monotonic time clamping so dense curves never cross or collide, 1 undo transaction per stroke (`Esc`/`RMB` mid-drag cancels and restores losslessly), `[`/`]` or `Shift+Wheel` radius resize (`10–400 px`), `M` to toggle `2D Circle` / `1D Time Band`, `Tab`/`S` to switch straight to Smooth Brush, `Space` playback pass-through, and `Esc`/`RMB`/`Enter` to exit.

**3D Motion Path Smooth & Grab Brushes** (`viewer.motion_path_brush` unified Quick Favorites (`Q`) entry remembering last-used mode, with direct aliases `viewer.motion_path_smooth_brush` and `viewer.motion_path_grab_brush`) render a dedicated `NoFocus` floating corner toolbar (`Path: <name>`: `Smooth <-> Grab`, radius `-`/`R`/`+`, Smooth strength `-`/`Str`/`+`, Grab falloff, `Free`/`X`/`Y`/`Z`/`YZ`/`XZ`/`XY` world axis/plane constraint, `Full`/`±15f`/`±30f`/`±60f` time window, `Lock`, `Tan`, conditional `Ends:Pin`/`Ends:Free` for looped curves, and `x`) while keeping the OS pointer visible and all keyboard/wheel shortcuts active. They draw a lightweight 2D-projected cubic-evaluated (`FBFCurve.Evaluate`) 3D motion-path overlay (with active/dimmed segments, key dots, locked-key pins, current-frame marker, and stroke ghost) directly over the 3D Viewport and edit all 3 `Lcl Translation` FCurves (X, Y, Z) simultaneously in **World Space** (converting back through static, animated, multi-layer, HIK, or constrained parent matrices with residual world offsets without inserting extra keys). When any curve uses `Repetition` or `RelativeRepetition` (Pre or Post) across the full cycle, both brushes automatically enable loop-aware wrap-around editing: start/end keys default to **Pinned** (`P` toggles `Loop: Pin` vs `Loop: Free` per session and carries over across `Tab`), smoothing couples seam neighbors (`1` and `N-2`) for exact C1 velocity continuity even while start/end stay pinned (or moves `0` & `N-1` together as a fused cyclic seam when unlocked while preserving `RelativeRepetition` cycle offsets), Grab keeps `0` & `N-1` synchronized when unlocked, Time Window (`W`) wraps periodically across the seam, and `Auto Tangents` (`T`) syncs cyclic `User` boundary tangents instead of flattening endpoints. Paint smooth strokes or sculpt-grab trajectory arcs with `LMB` (`1` undo transaction per stroke, `Shift` `0.25x` precision, `Esc`/`RMB` mid-stroke lossless cancel), toggle world-space axis isolation (`X`/`Y`/`Z`) or plane exclusion (`Shift+X`/`Shift+Y`/`Shift+Z`, e.g., `Shift+Y` for `XZ`), toggle a playhead-centered time window (`W` for `FULL` vs `±N` frames, `,`/`.` to resize `3–240f`) to avoid self-intersection overlap, toggle `Lock Selected Keys` (`L`, default `OFF`) and `Auto Tangents` (`T`), resize radius with `[`/`]` or `Shift+Wheel`, tune Smooth strength with `-`/`=` or Grab falloff with `F` (`Smooth`, `Sphere`, `Linear`, `Sharp`), switch seamlessly between Smooth and Grab via `Tab`/`G`/`S`, pass through `Shift+MMB` (Orbit), `Shift+RMB` (Pan), `MMB`/`Alt+MMB` (Truck), `Alt+RMB` (Dolly), `Ctrl` gestures, non-Shift `Wheel`, `F`/`A`, and Numpad camera views with live 60Hz reprojection, and exit via `Esc`/`RMB`/`Enter`.

**3D Foot Pin** (`viewer.foot_pin`, available in Viewer Quick Favorites (`Q`)) includes a dedicated `NoFocus` floating corner toolbar (`FootPin`: `Brush <-> Click+Range`, Brush radius & snap range steppers, Click+Range `Snap Foot`, `FWD ->`/`<- BWD`, `-`/`+` range steppers, `X`/`Z` precision axis moves, shared Floor `Y` `-`/`Y`/`+`/`Pick`/`0`, Falloff `-`/`Fall`/`+`, `Rot`, `Tan`, staged `Apply`/`Undo`, and `x`) alongside all existing hotkeys. It pins and grounds feet/toes directly in the 3D Viewport while keeping the OS cursor unlocked and scoping mouse, wheel, and tool-hotkey capture strictly to the 3D Viewport (plus the Timeline `[Start]`/`[End]` grip handles) so you can freely switch tabs, open and zoom/pan/frame FCurves (docked or floating), resize panes, and watch live preview updates while pinning. It offers two `Shift+Tab` / `B`-switchable modes sharing `Floor Y` (`Y` interactive global-Y floor slide with `Shift` precision and numeric cm input, `G` pick from sole, `0` reset, `Up`/`Down` nudge), HumanIK sole-height compensation (`FootBottomToAnkle`/`GetTOffset`), optional `Lcl Rotation` pinning (`R`), sparse boundary keying (plus per-frame counter-keys under animated parents and empty/sparse Additive animation layers), a non-destructive Timeline sibling overlay marking the anchor frame (`PIN F0`), forward/backward range bands, falloff zones, draggable `[Start]` / `[End]` edge handles, and active direction (`FWD ->` / `<- BWD`), and lossless `Esc`/`RMB` cancellation: **Brush** mode paints keys along the 3D Motion Path (`Tab` / `Shift+Tab` / `B` switches to Click & Range), averaging `(X, Z)` across each contiguous island, snapping `Y` to `Floor Y` when within `Snap Range` (`-`/`=`), and adjusting cosine falloff live with `Wheel`; **Click & Range** mode immediately snaps vertically beneath the foot at anchor frame `F0`, lets you hold and drag `LMB` or press `X`/`Y`/`Z` for constrained world-axis precision placement (`Shift` fine precision, direct cm typing, `LMB`/`Enter` to apply, `Esc`/`RMB` to cancel just the axis edit), uses bare `Wheel` (`400 ms` auto-settle) or dragging Timeline `[Start]`/`[End]` handles to expand/shrink the active side (`Tab` flips `FWD ->` ↔ `<- BWD`) while temporarily showing the **unpinned original animation** on the scrubbed playhead edge, adjusts falloff from range edges with `Shift+Wheel`, scrubs the pinned animation with `Ctrl+Wheel`, and commits/exits on `Enter` (or commits and moves to the next footstep on `Space`), in one undo transaction.

**3D Rotation Motion Path** (`viewer.rotation_motion_path`, available in Viewer Quick Favorites (`Q`), the top **Motion Blender** menu, and bindable via ActionScript slot 58) renders a non-modal, click-through 3D orientation overlay directly over the 3D Viewport without adding any helper nodes to the FBX scene. It visualizes bone swing and twist across the transport range in four switchable modes (**Aim Arc + Twist Ribbon**, **Orientation Mini-Triads**, **Tri-Axis Orbit Trails**, and **Ribbon + Triads**), three reference spaces (**World Tip Path**, **Pivot-Anchored Orientation Sphere**, and **Parent-Relative Local**), three color modes cycled via `C` (**Track**, geodesic **Angular Speed Heatmap** `cyan -> gold -> red`, and **Glitch** mode which isolates abrupt SO(3) velocity spikes, kinks, steps, freezes, twist pops, and Euler gimbal wraps in `slate-blue -> amber -> crimson-magenta` with peak warning rings and a conditional `4°/8°/15°/25°` threshold button), automatic bone-length/aim detection toward child joints (or manual `±X/±Y/±Z` + adjustable radius), playhead-centered time windowing (`±15f`/`±30f`/`±60f`/`Full`), `Lcl Rotation` key markers, and a `NoFocus` floating corner control bar with **Pin/Unpin**, sticky tracking across empty viewport clicks, and automatic re-sampling after live FCurve edits. Passive **View** mode leaves `G`/`R`/`S` untouched for native MotionBuilder transforms; switching to **Grab** or **Smooth** captures `LMB` without deselecting the bone and provides full hotkey parity with the Motion Path brushes: `G`/`S`/`Tab` mode switch, `M`/`R` Swing vs Twist, `X`/`Y`/`Z` (`Shift+X/Y/Z`) axis/plane locks, `F` falloff (`Smooth`/`Sphere`/`Linear`/`Sharp`), `[`/`]` or `Shift+Wheel` brush radius, `-`/`=` Smooth strength, `Alt+[`/`Alt+]` arm length, `W` and `,`/`.` time window, `V` display mode, `B` reference space, `N` aim axis, `C` track/speed/glitch color, `P` loop start/end pin toggle (default `Pin` per edit session on `Repetition`/`RelativeRepetition` curves, also clickable via `Ends:Pin` on the control bar, with geodesic SO(3) C1 seam-coupled smoothing when pinned, synchronized seam motion when unlocked, periodic time-window wrapping, and cyclic boundary tangent sync), `Shift+P` bone pin, `L` lock selected keys, `T` auto-tangents, pass-through `Space` playback, arrow-key stepping, `Ctrl+Z`/`Ctrl+Y` undo/redo, `Ctrl+Wheel`/`Alt+Wheel`, single-step `Ctrl+Z` stroke undo, lossless `Esc`/`RMB` stroke cancel (with `RMB` context-menu guard), and `Enter`/`Esc`/`RMB` to return to **View**.

### Dynamic Parent/Child & HIK Aux1 Grab

- **`Ctrl+P` (`objects.parent_child_constraint`)**: Attaches a reusable single `Parent/Child` constraint (`Lock = True`) and switches spaces across multiple parents via 1-frame stepped `<Parent>.Weight` keys (`0 <-> 100`) without creating duplicate constraints. When the target child is an HIK IK effector, it automatically routes the constraint to one reusable `<Effector>Aux1` effector (1-frame `IK Reach T/R` handoff: `Aux1 0 -> 100`, main effector `100 -> 0`) and auto-releases reverse dependency cycles on handoffs.
- **`Alt+P` (`objects.parent_child_manage`)**: Resolves `Aux1` when the main HIK effector is selected and exposes forward **Unparent at Current Frame (Keep World)** / **Release Grab at Current Frame (1f)** (`prev = 100 -> now = 0`), backwards **Unparent Before Current Frame (Keep World)** / **Release Grab Before Current Frame (1f)** (clears prior keys `<= now`, holds `0` through `now` and `100` from `now + 1f`), per-parent **Switch / Re-Snap -> \<Parent\> (1f)**, **Key Offset T/R**, **Select Aux1 Effector**, **Select Constraint in Scene**, and **Bake & Delete Constraint**.
- **Layer-aware `Offset T/R` keying (`I` / `Tab` or `Alt+P`)**: Uses native `prop.Key()` so `Additive` and `OverridePassthrough` animation layers store layer-relative deltas without timeline-scrub jumps; positioning constrained objects via `G`/`R` never inserts automatic offset keyframes. Weight, `IK Reach`, and space-switch segment keys are written cleanly on `Layer 0` (`BaseAnimation`), active `Aux1` switches sample the live `Aux1` world pose without a 1-frame reach drop, and all attach/switch/unparent operations execute inside one atomic `UndoHelper.transaction()` for single-step `Ctrl+Z`.
- **Timeline Keys Overlay (`objects.parent_child_timeline_keys`)**: Collects `Aux1` constraint, weight, and `IK Reach` keys alongside the main HIK effector selection.

### Timeline navigation bindings

Timeline Navigation Hotkeys is a resident service on the manager's shared input
router. It handles the bindings below even when MotionBuilder does not dispatch
its ActionScript slots. Frame movement clamps to the take's inclusive start/end
frames; marker movement uses only the current take's time marks. A one-second
jump uses the rounded current transport FPS (for example, 30 frames at 30 fps).
`Alt+Down` and `Alt+Up` select the next and previous take respectively. The
catalogued commands retain ActionScript slots 7 and 8 without assigning default
shortcuts, while the resident service preserves these Blender-profile bindings
when MotionBuilder does not dispatch an ActionScript slot. They wrap from the
last take to the first, or from the first take to the last.

| Shortcut | Action |
| --- | --- |
| Shift+Up / Shift+Down | Forward / backward 10 frames |
| Shift+Left / Shift+Right | First / last frame of the current take |
| Ctrl+Up / Ctrl+Down | Forward / backward one transport second |
| Ctrl+Left / Ctrl+Right | Previous / next current-take marker |
| Ctrl+M | Add / remove local marker on current frame (toggle) |

### Timeline alternate range

With the Timeline active, choose **Toggle Alternate Range** from Quick
Favorites. It is included by default in the Timeline-specific menu and is added
once when existing Quick Favorites settings are migrated. On first use it
records the active take's current start/end as the main range and enters
alternate mode without changing the visible range. Edit the native Timeline
start/end values normally, then choose the command again to save that alternate
range and restore the main range. Each later use saves any edits to the active
side and swaps to the other side. Both ranges and the active side are JSON data
in the take's `MTM Timeline Alternate Range` custom property, so saving the
source FBX preserves them per take. The Quick Favorites entry is checked while
the alternate range is active and unchecked while the main range is active.
### Context-Aware Deselect All

**Context-Aware Deselect All** (`selection.deselect_all`, implemented in `features/deselect_all.py`) is a resident service mapped to ActionScript slot 54 with default shortcut `{NONE:A*DN}` (`A`). It isolates deselection to the active cursor/hovered editor:

- **3D Viewport (`viewer`)**: Deselects 3D models and bone hierarchies (`model.Selected = False`). FCurve channels and animation keys remain untouched.
- **FCurve Editor (`fcurve`)**: Deselects key points, tangent handles, and manipulator markers on active curves. Preserves 3D model/bone selection and keeps curve channels focused and visible in the FCurves tree.
- **Timeline / Transport (`timeline`)**: Deselects the **whole FCurves** (`curve.Selected = False`, `curve.HardSelect(False)`) and clears property focus (`prop.SetFocus(False)`, `prop.SetFocusChild(i, False)`) from the FCurves tab while keeping 3D models/bones selected.
- **Navigator (`navigator`)**: Deselects scene components in Navigator without touching animation keys or 3D models.
- **Fallback (`other`)**: Safely defaults to 3D Viewport deselection, never performing an application-wide blanket deselect.

#### Known Limitations with Timeline Context Deselection
- **Native Timeline Key Marquee & Track Cache**: MotionBuilder's native timeline control (Transport / Action / TimeBar) renders key ticks and track selection through internal C++ drawing routines that are not exposed to the public `pyfbsdk` Python SDK.
- **Why Timeline Deselection Cannot Clear Keys Without Unfocusing FCurves**: In MotionBuilder, timeline key ticks are automatically projected from the focused channels in the FCurve editor tree. Even when all `FBFCurveKey` objects have `Selected = False`, the timeline widget retains visual key indicators as long as the parent property remains focused in the FCurves tree.
- **Mitigation & Trade-off**: The timeline deselect handler explicitly unfocuses and deselects the entire FCurve from the FCurves tab (`FBProperty.SetFocus(False)`). While this clears the timeline keys and keeps bones selected, any subsequent native viewport selection event can cause MotionBuilder to automatically re-focus primary channels for selected models.

### Full-body picker baking

The legacy-backed full-body picker is registered as `pickers.full_body`. Its
Window-menu, startup, and scene auto-open paths dispatch that stable feature ID
through the manager. The bake row exposes **Bake to Skeleton** and **Exact Bake
Layers** alongside the `...` menu. **Bake to Skeleton** reads the active
MotionBuilder transport time mode when clicked, plots at one key per current
transport frame, and defaults its rotation filter to **Unroll** (instead of
**Gimbal Killer**) to avoid half-frame key injection. **Exact Bake Layers**
(`fcurves/exact_bake.py`) runs immediately without a modal dialog using the
persisted checkable toggles in the `...` menu (**Selected Objects Only**,
**Per-Frame Keys (vs Sparse)**, **Merge to Base (Remove Layers)**, and **All
Takes**), baking active animation layers with 4-point cubic Hermite derivative
matching, continuous Euler unwrapping, and stepped-key preservation. During
sampling it temporarily suspends active scene solvers (character `ActiveInput`,
constraints, and Story) and filters out unkeyed properties (while detecting
`Override`-only targets via non-mutating `Mute` diffing) so HumanIK Control Rig
effectors bake purely from the animation-layer stack without solver feedback or
polluting unkeyed FK/skeleton nodes. The `...`
menu and the Character Controls **Bake (Plot)** menu retain separate **Bake
(Plot) To Skeleton...** and **Bake (Plot) To Control Rig...** settings dialogs;
those settings persist per destination, and both entries remain enabled when a
current character is available. Control Rig eligibility is checked after
clicking **Bake** in its settings dialog, and with **Body Part** or
**Selection** keying a selected member of an attached character extension
enables scoped Control Rig baking.

Right-clicking an IK or auxiliary effector opens its slider popup without first
refreshing the unrelated bake and toolbar controls. Periodic picker updates
share one Character Controls keying-mode snapshot, and normal selection uses
MotionBuilder's last-selected-model API without a redundant hard-selection
pass. Existing multi-effector selection and Viewer manipulator behavior are
preserved. Slider edits update their numeric readout immediately, coalesce scene
evaluation through one owned single-shot timer, and suspend the broad picker
refresh while the handle is down. Clicking outside therefore hides the popup
without running a full refresh for every intermediate slider value.

Auxiliary effectors visually indicate Reach Translation and Reach Rotation
through proportional half-circle fills (left for translation, right for rotation)
with color blending dynamically from green (0% pull) to red (100% pull) matching
IK effectors. Because MotionBuilder evaluates IK Pull on the limb's base effector
rather than auxiliary markers, the auxiliary effector's Pull slider delegates
directly to the connected base effector model. Adjusting Pull on either the base
effector or its auxiliary effector updates the value on the base effector and
synchronizes the green/red visual indicator across both markers simultaneously.
Property queries use exception-safe data access to protect against unsupported
property instances.

The picker toolbar includes a lossless **Walk-In-Place / Root Motion** toggle button located directly after Stance Pose (T-Pose). It compensates horizontal pelvis trajectory (XZ) across the character skeleton and all Control Rig effectors (enumerating every `FBEffectorId` including Toe Base and individual multi-toe effectors `32..43`, default/auxiliary sets, and `FBControlSet` pivots) relative to the take start frame, keeping vertical bounce (Y), rotations, and foot-to-hip treadmill mechanics intact while storing the full-fidelity FCurve translation curves in the take's `MTM Walk In Place State` custom property for lossless restoration. Layer traversal checks `node.KeyCount` before accessing `.FCurve` and ignores static single-key offset layers (`span <= 1e-4`), preventing lazy 0-key `FBFCurve` allocation on Override / Override-Passthrough layers that would otherwise pull unkeyed Hips height toward `(0, 0, 0)`.

The bottom-right corner of the picker canvas renders a minimalist vertical column of global **Effector Influence Preset** dots (3 defaults: **Feet & Hips**, **Full Body IK**, and **All 0% (FK)**), stored across scenes in `<UserConfigPath>/MotionBuilderToolsManager/full_body_picker_influence_presets.json`. Left-clicking a dot applies its `IK Reach Translation`, `IK Reach Rotation`, `IK Pull`, `Pin T`, and `Pin R` values across all default IK effectors inside a single undo transaction and highlights the matching dot with a blue outer ring; right-clicking any dot opens a context menu with **Save to this one**, **Add Preset**, **Rename...**, and **Delete** (guarded so at least one preset remains).

Beside each foot (symmetrically flanking the bottom-center Reference effector), two compact **Foot ↔ Toe IK** toggle buttons switch `IK Reach Translation` and `IK Reach Rotation` (`100% ↔ 0%`) between **Ankle** (`1`/`2`) and **Toe Base** (`11`/`12`, falling back to Toe Tip `33`/`39` when Toe Base is absent) inside a single undo transaction, preserving `IK Pull`, pinning, and the active Character Controls keying mode while automatically selecting the newly activated effector. `Shift+Click` on either button switches and selects both feet simultaneously, synchronizing them to the clicked side's next target state.

### Fast Render (video)

**Fast Render** (`animation.render_side_front`, implemented in `features/render_two_cameras.py`)
is a Viewer toolbar action for creating QuickTime Animation (`.mov`) preview videos:

- Captures frame snapshots across the current take's frame range using `FBVideoGrabber.RenderSnapshot`.
- Encodes the TIFF sequence to `.mov` with FFmpeg using the lossless `qtrle` codec.
- Resolves the active camera (named target, pane camera via `GetCameraInPane(0)`, or `FBCameraSwitcher().CurrentCamera`).
- Evaluates the active camera's grid setting (`ViewShowGrid` / `ShowGrid` / `PropertyList.Find('ShowGrid')`). When the grid is enabled in the active camera, grid lines are rendered in the output video.
- Temporarily enables camera anti-aliasing during capture, restoring all camera anti-aliasing states and the playhead time upon completion.

### Viewer FBX Export (FBX assets)

**Viewer FBX Export** (`scene.export_fbx`, implemented in `features/export_fbx.py` and `exporting/`)
is a Viewer toolbar split control for exporting scene hierarchy objects to FBX files:

- Located 25 px to the right of the Fast Render button as a touching control group: `[Export Single][Export All][▼]`.
- Clicking **Export Single** exports only the active take (`system.CurrentTake`) for the configured objects to `<folder>/<take_name>.fbx` in the saved export folder, ignoring **Save one take per file** (`OneTakePerFile = False`).
- Clicking **Export All** exports all takes for the configured objects to FBX using `FBMotionFileExportOptions` (`kFBSelectedModels`) or `FBFbxOptions` (`FileSave` when **Include mesh** is enabled).
- Clicking the narrow down-arrow opens the scene-specific **Export Settings** dialog to configure the destination folder, FBX file name, one-take-per-file toggle, and exact checked hierarchy models.
- Settings are persisted as custom properties on a root-level `ExportPreset` model Null that is serialized and force-selected into the export set, ensuring configuration travels with the FBX file.
- Preserves and restores the user's pre-export model selection on both success and failure.
- Controls do not take keyboard focus, keeping Enter available for the active MotionBuilder context.

## Motion Blender topbar menu

The `ui.motion_blender_topbar_menu` resident service adds a native top-level
**Motion Blender** menu tab to MotionBuilder's main menu bar, positioned directly
to the left of (before) the **Help** option.

- **Native SDK Implementation**: Uses `FBMenuManager().InsertBefore(None, "Help", "Motion Blender")`
  to register a genuine root-level menu with MotionBuilder's C++ desktop manager
  (`tooldesktop.dll`). Passing `None` as the menu path signals root menubar insertion.
- **Safety**: Never creates or mutates Qt `QMenuBar` directly on MotionBuilder's
  top-level `QMainWindow`. In MotionBuilder, the top menu bar is an Autodesk Win32
  `HMENU` frame; manipulating `QMenuBar` creates a competing Qt layout widget that
  crashes `tooldesktop.dll` with an Access Violation.
- **Contained Actions**:
  - **MotionBuilder Tools Manager**: Opens the modeless manager window.
  - **Quick Favorites...**: Dispatches `ui.quick_favorites`.
  - **Start / Stop Codex Bridge**: Toggles `developer.codex_bridge`.
  - **Start / Stop Antigravity Bridge**: Toggles `developer.antigravity_bridge`.
  - **Fast Render (Active Take)**: Dispatches `animation.render_side_front`.
  - **Motion Path Time Offset** (`viewer.motion_path_time_offset`, `Shift+M` over 3D Viewer, Viewer Quick Favorites `Q`, and **Motion Blender > Motion Path Time Offset**): Animatica Marionette–inspired interactive keyframe time-offset directly on 3D-projected Motion Paths with live neighbor falloff visualization (`Reach` via `Wheel` during drag or `Shift+Wheel` / `[`/`]`), 5 falloff profiles (`F`: `Smooth`, `Linear`, `Sharp`, `Hold`, `Sphere`), dual drag direction (`D`: `Key Time` / `Path Slide`), coupled `T+R+S` / `Translation` / `All Keyed` channel scope (`C`), `Auto` / `Sparse` (`Key.Time` + monotonic collision clamp + tangent scaling) / `Dense` (inverse monotonic Time-Warp resampling) modes (`M`), active/all-selected object scope (`A`), `Window` / `Full Take` span (`T`), integer snap (`S`), full 3D camera navigation pass-through, ghost-vs-live spacing beads, directional arc flow arrows, bottom HUD mini falloff ribbon, lossless `Esc`/`RMB` restore, and single-step `UndoHelper` commit.
- **Export FBX (Single Take)**: Dispatches `scene.export_fbx` with `{"single_take": True}`.
  - **Export FBX (All Takes)**: Dispatches `scene.export_fbx`.
  - **Reload Tools Manager**: Safely restarts the tools manager runtime.
- **Event Handling**: Listens to clicks via `menu.OnMenuActivate.Add(callback)` and
  cleans up deterministically when stopped or reloaded.

## Related scripts outside the package

These files are directly related to the manager but intentionally remain
outside this directory:

| Path | Relationship |
| --- | --- |
| [`../../PythonStartup/000_MobuToolsManagerBootstrap.py`](../../PythonStartup/000_MobuToolsManagerBootstrap.py) | Active MotionBuilder startup loader. |
| [`../ActionScript.txt`](../ActionScript.txt) | Native Python action-slot mapping. |
| [`../CustomFullBodyBonePicker.py`](../CustomFullBodyBonePicker.py) | Legacy-backed implementation for managed tool `pickers.full_body`. |
| [`../CustomFullBodyBonePickerWindowMenu.py`](../CustomFullBodyBonePickerWindowMenu.py) | Resident Window-menu and auto-open integration that dispatches `pickers.full_body`. |
| [`../custom/MotionBlenderTopBarMenu.py`](../custom/MotionBlenderTopBarMenu.py) | Standalone launcher for `ui.motion_blender_topbar_menu`. |
| [`../custom/QuickFavoritesMenu.py`](../custom/QuickFavoritesMenu.py) | Compatibility launcher for `ui.quick_favorites`. |
| [`../custom/ResetSelectedStoryClips.py`](../custom/ResetSelectedStoryClips.py) | Compatibility launcher for `story.reset_selected_clips`. |
| [`../custom/InsertCurrentTakeToStory.py`](../custom/InsertCurrentTakeToStory.py) | Compatibility launcher for `story.insert_current_take`. |
| [`../Tasks/GoToNextTake.py`](../Tasks/GoToNextTake.py) | Compatibility launcher for `animation.timeline_go_to_next_take`. |
| [`../Tasks/GoToPreviousTake.py`](../Tasks/GoToPreviousTake.py) | Compatibility launcher for `animation.timeline_go_to_previous_take`. |
| [`../RenderSideFrontCameras.py`](../RenderSideFrontCameras.py) | Compatibility facade for Fast Render's older callable API. |
| [`../CodexMotionBuilderBridge.py`](../CodexMotionBuilderBridge.py) | Compatibility launcher for `developer.codex_bridge`. |
| [`../CodexMotionBuilderBridgeTool.py`](../CodexMotionBuilderBridgeTool.py) | Compatibility `start_bridge()` entrypoint. |
| [`../build_bundle.py`](../build_bundle.py) | CLI and `--gui` packager for selective, multi-version MotionBuilder script bundles (`MB 2022–2027`) with custom preset saving. |
| [`../Build_Bundle_GUI.bat`](../Build_Bundle_GUI.bat) | Double-click Windows launcher for `build_bundle.py --gui`. |
| [`../bundle_presets.json`](../bundle_presets.json) | Named bundle presets used by `build_bundle.py`. |
| [`../ADDONS_CATALOG.md`](../ADDONS_CATALOG.md) | Categorized reference catalog of managed add-ons for bundle selection. |
| [`../custom/icons/`](../custom/icons/) | Cursor artwork used by the shared transform presentation layer. |
| [`../tests/`](../tests/) | Offline unit tests and MotionBuilder integration checklist. |

Compatibility launchers should stay thin. Feature behavior, state, callbacks,
and UI ownership belong inside the manager package.

## Modular bundle distribution

Selective feature packages can be built from `Scripts/` without shipping the
entire repository:

```powershell
py build_bundle.py --gui
py build_bundle.py --preset <preset_name>
```

- **Non-destructive installation**: Generated ZIP archives include
  `bundle_manifest.json`, `install_bundle.py` (supports drag-and-drop directly
  into a running MotionBuilder viewport for hot-reload or standalone execution
  targeting detected MotionBuilder `2022–2027` user configs, including
  redirected `Documents` / `OneDrive` folders), and `uninstall_bundle.py`.
- **Foreign script & hotkey safety**: Bundles never overwrite foreign
  `ActionScript.txt` slots or user keyboard shortcuts, dynamically allocate
  free slots on user shortcut edits, support `safe` / `enabled` / `menu_only`
  hotkey modes, and automatically seed `Shift+Q` for Quick Favorites in `Maya`
  interaction mode (where `Q` is reserved by native pick mode).

## User data and generated runtime data

The manager stores personal state outside the source package:

```text
<UserConfigPath>/MotionBuilderToolsManager/settings.json
<UserConfigPath>/MotionBuilderToolsManager/save_options_templates.json
<UserConfigPath>/MotionBuilderToolsManager/full_body_picker_influence_presets.json
<UserConfigPath>/MotionBuilderToolsManager/backups/runtime/
<UserConfigPath>/MotionBuilderToolsManager/backups/native-actions/
```

Settings are versioned, validated, and written atomically. Invalid JSON is
preserved as `settings.json.invalid-<timestamp>` before defaults are restored.
Enabled state and shortcuts are stored per stable feature ID and active
interaction profile.

FBX Export settings are scene data on one root-level `ExportPreset` model Null.
Its user custom properties store destination folder/file, take splitting, and
checked model long names. Export force-selects the Null so it is serialized by
the selected-model FBX export, while the settings hierarchy hides it. The
former `MOBU_TOOLS_MANAGER_EXPORT_SETTINGS` `FBUserObject` may be read only as
an in-memory migration source and is removed when settings are rewritten; live
testing confirmed that `FBUserObject` is not serialized into FBX and must never
be used as persistent storage. Older per-model markers are also migration-only.
Saving the source FBX keeps the model-Null settings in the working scene.

The native Codex Bridge uses a generated working area under:

```text
<UserConfigPath>/Scripts/.codex_mobu_bridge/
```

It contains command, running, done, result, status, heartbeat, and log files.
Treat it as runtime state, not source code.

Diagnostics remain in memory until the user explicitly exports a JSON file.
The manager UI proposes the `MotionBuilderToolsManager` settings directory as
the export location.

## Lifecycle rules

- The manager owns exactly one application-exit callback and one shared Qt
  application event filter.
- Multi-step scene mutations require a balanced MotionBuilder undo transaction.
- Structural or transform changes request evaluation through the shared,
  coalescing scheduler; do not evaluate inside tight loops.
- Native MotionBuilder toolbar rows are volatile geometry references, never
  parents for manager-owned controls.
- Manager-owned widgets attach to a stable pane, use bounded startup retries,
  and remove observers, timers, signals, and widgets during shutdown.
- SDK and native Qt wrappers must be reacquired after file, take, scene, or UI
  invalidation.
- Interactive features must release input, cursor, overlay, native capture,
  undo, HIK, callbacks, and focus ownership on commit, cancel, handoff,
  exception, disable, reload, and application exit.
- Do not use repeating idle polling when an SDK or shared UI event can perform
  the same invalidation.

## Verification

Run the offline suite from the `Scripts` directory with a compatible Python 3
environment:

```text
python -m unittest discover -s tests -v
```

Run only catalog checks with:

```text
python -m unittest discover -s tests -p "test_catalog.py" -v
```

Catalog edits must preserve unique IDs and ActionScript slots, valid dependency
references, declared entrypoints, physical-file coverage, and native
implementation-file coverage.

After offline tests, perform scene- and UI-dependent verification inside
MotionBuilder using the
[integration checklist](../tests/MOTIONBUILDER_INTEGRATION_CHECKLIST.md).
Interactive G/R/S changes require real Viewer camera-input regression after
both commit and cancel, not only mocked event-filter tests.

The warm dispatch performance targets are below 2 ms median and below 5 ms p95,
measured separately from feature execution. Warm dispatch must not reread or
recompile source, and the manager core must have no repeating idle timer.

## Further engineering documentation

- [MotionBuilder Tools Manager Guide](../MOBU_TOOLS_MANAGER_GUIDE.md) - detailed
  ownership, migration, cleanup, UI integration, and failure-pattern rules.
- [Transform and FCurve Migration Standard](../MOBU_TRANSFORM_FCURVE_MIGRATION_STANDARD.md) - normative interaction behavior and acceptance gates.
- [MotionBuilder Integration Checklist](../tests/MOTIONBUILDER_INTEGRATION_CHECKLIST.md) - live verification inside MotionBuilder.
