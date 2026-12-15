# Testing and Verification

## Test locations

The active offline suite is under:

```text
Scripts/tests/
```

There is no active root `Tests/` suite. Run discovery from `Scripts` so
`mobu_tools_manager` is importable.

Full suite:

```text
python -m unittest discover -s tests -v
```

One test module:

```text
python -m unittest discover -s tests -p "test_catalog.py" -v
```

Syntax-only package check:

```text
python -m compileall mobu_tools_manager
```

Use the Python version shipped with or compatible with the targeted
MotionBuilder release. The tests provide fakes for many SDK/Qt boundaries, but
some imports still depend on how a test prepares its environment.

## Current offline suite

As of 2026-12-15, there are 69 `test_*.py` modules. Most run under standard
Python (`py -m unittest discover -s tests -v`, where PySide-only UI tests skip
cleanly), and PySide-dependent UI tests run under MotionBuilder's Python
(`mobupy.exe -m unittest ...`).

### Core, lifecycle, and persistence

| Test | Primary coverage |
| --- | --- |
| `test_bootstrap_menu.py` | Python Tools action lifecycle: direct manager launch, retirement of the legacy empty `FBTool`, and bridge actions. |
| `test_catalog.py` | 69 feature records, 56 audited paths, native metadata, entrypoints, slots, wrappers, and compatibility launchers. |
| `test_find_in_hierarchy.py` | Scene Browser hierarchy expansion, selected-row centering, namespace matching, and no-selection behavior. |
| `test_parent_child_constraint.py` | `Ctrl+P` Parent/Child constraint selection check, cursor dropdown menu, `Snap()` + activation, undo, and deferred popup cleanup. |
| `test_dynamic_parenting.py` | Dynamic stepped `Weight` keying (`0 <-> 100`), forward and backwards (`<= now` zeroed, `next+` parented) unparenting, multi-parent 1f space switching, Smart HIK `Aux1` grab/release/re-grab reuse, active-`Aux1` pose sampling, non-base animation layer isolation, future-segment offset preservation, automatic dependency-cycle breaking, undo object-creation registration, `Alt+P` management menu, bake/delete, layer-aware native `prop.Key()` offset keying, and `G`/`R` `Offset T/R` editing without auto-keying (explicit `I`/`Tab` or menu keying only). |
| `test_manager_shutdown.py` | Early file-exit registration, keyboard-profile refresh after startup, cleanup ordering, DeferredDelete-only flush, and explicit feature-stop state cleanup. |
| `test_manager_ui.py` | Feature-row double-click shortcut editing and right-click actions: Run/Stop, Enable/Disable, Reload, and shortcut reset. |
| `test_runtime_services.py` | Evaluation coalescing, UI observer, geometry snapshots, selected/displayed FCurve queries, caches, dead-widget cache pruning, single-pass `MouseMove` surface tracking, and `UndoTransaction`/`UndoHelper.transaction()` (nested joining, object create/destroy, transient wrapper retention). |
| `test_native_adapter.py` | Import-once native invocation, context passing, resource tracking/unload, and persistent-service running state. |
| `test_legacy_adapter.py` | Compile-once legacy execution, retained entrypoints, cached-bytecode re-execution. |
| `test_settings.py` | Settings recovery, profile bindings, Story and Quick Favorites validation. |
| `test_shortcuts.py` | Mapping preservation, multiple bindings, conflicts, backup/restore, native actions. |
| `test_bundle_builder.py` | Selective bundle manifest filtering/merging, foreign `ActionScript.txt`/keyboard protection, dynamic slot allocation, `safe` hotkey conflict disabling, `Maya` keyboard mode runtime switch & `Shift+Q` Quick Favorites seeding, AST-closed ZIP building + `python -I` import check, and multi-version install/merge/uninstall. |

### Interaction, Viewer, FCurve, and HIK

| Test | Primary coverage |
| --- | --- |
| `test_interactions.py` | Shared session states, precision/snap transitions, Viewer axis/orbit restarts, handoff, terminal cleanup. |
| `test_cursor_coordinator.py` | Cursor/overlay ownership, key-up passthrough, capture release, camera recovery. |
| `test_transform_runtime.py` | Viewer axis preservation, Scale restart evaluation ordering, frozen guide centering, snapping, target ordering, and FCurve view mapping, including integer-multiple OCR scale rejection, bottom time-ruler X calibration, ruler-tick column filtering, quantized cadence tie-breaking, zero-axis injection, and single-row minor-grid scaling. |
| `test_transform_rotate.py` | Object orbit/trackball behavior and tangent rotation. |
| `test_transform_scale.py` | Object/FCurve scale, tangent-side behavior, and restoration. |
| `test_hik_manipulation.py` | Keying modes, body parts, pins, Reach, FK routing, cleanup. |
| `test_fcurve_mutation.py` | Key identity and explicit collision behavior. |
| `test_fcurve_falloff.py` | Cosine time-falloff for FCurve G/R/S, Mouse Wheel radius adjustment (`1f` / `Ctrl: 5f` / `Shift: 0.25f`), tangent-mode restoration at `0`, overlay zone clamping, Timeline wheel isolation, and `FallOffRadius` glyph OCR. |
| `test_fcurve_visibility.py` | Focused visible-channel scope excludes hidden selected siblings. |
| `test_fcurve_add_key.py` | Selected-curve insertion, existing-key no-op, shared undo/evaluation, rollback. |
| `test_fcurve_loop_sync.py` | Syncing loop boundary key tangents across selected FCurves. |
| `test_fcurve_feather.py` | Anchor-locked neighbor feathering (`Bridge Ease` / `Taubin Relax`), multi-island isolation, tangent restore, `FCurveFeatherStrategy` preview/cancel, dynamic Mouse Wheel range adjustment, and `InteractionSession` wheel routing. |
| `test_fcurve_brush.py` | FCurve Smooth Brush 2D/1D falloff, `Lock Selected` protection, $\Delta t$ weighting, `MiddleButton`/`F`/`A` framing/edge-control zoom pass-through, start cache invalidation, zero mid-stroke recapture on SDK/OCR span rounding diffs, `bisect` key pruning, high-DPI drag/hold throttling, eval flush, camera auto-snap/`C` resync, surface reacquisition on wrapper invalidation, and per-stroke undo. |
| `test_fcurve_grab_brush.py` | FCurve Grab Brush falloff profiles (`Smooth`/`Sphere`/`Linear`/`Sharp`), `bisect`-pruned stroke-start weight capture including endpoints, Free 2D dragging with live `X`/`Y` axis locks, `Shift` `0.25x` precision, two-pass monotonic dense-curve time clamp, collision-free directional `KeySetTime` with selection restore, `Esc`/`RMB` stroke cancel, `Tab`/`G`/`S` Grab↔Smooth handoff, throttled eval flush, camera auto-snap/`C` resync, pass-through, and surface reacquisition. |
| `test_fcurve_toolbar.py` | Manager-owned FCurves `...` toolbar attachment on `FCurvePropertyView`, host-scoped refresh filtering, settings persistence, quick dispatch, and cleanup. |
| `test_fcurve_flatten.py` | Bipolar `Shift+V` FCurve key flattening & `Tab`-switched `Match Edge` mode (`-100%` First Key to `+100%` Last Key), inner-tangent flattening & partial-tangent blending (`T`) with outer-handle preservation, Wheel tension control, lossless `0%`/cancel/switch restore, `InputRouter` context gating, and Blender Breakdown slider overlay rendering. |
| `test_exact_layer_bake.py` | 4-point cubic Hermite derivative solver, stepped/constant detection, Euler unrolling, multi-layer merge/non-destructive bake, and player-state restoration. |
| `test_selected_key_tangents_menu.py` | Selected key tangent/handle type menu UI and dispatch (requires PySide / `mobupy.exe`). |
| `test_reference_mode.py` | Viewer Global/Local action selection, input-router ownership, cache fallback, and cleanup. |
| `test_viewer_display_menu.py` | Viewer-only Z route, native action dispatch, Qt hide/trigger ordering, and service cleanup. |

Viewer transition coverage must distinguish an in-session restart from a
continuous rebase. `test_interactions.py` verifies that every valid X/Y/Z press
starts a new Viewer segment: Move retains only its displacement on the newly
active axis, Rotate only its twist about that axis, and Scale only its scale
factor on that axis. It also verifies that a second Viewer R restores rotations
before switching orbit/trackball and that all six different-mode G/R/S handoffs are full
cancel-then-start transitions. FCurve constraints and Shift/Ctrl changes remain
continuous-rebase cases.

The Scale regression must prove ordering, not only target math: write the local
baseline and retained axis, flush the shared evaluation service, and only then
refresh scale values for the next segment. The live control case starts at
`(1, 1, 1)`, previews `(1.4, 1.4, 1.4)`, locks X, and must read
`(1.4, 1, 1)` both immediately and after the first constrained preview.

FCurve calibration regressions preserve three live failure layouts:

- alternating 42/43-pixel major rows, where labels must be matched by logical
  grid steps before fitting the physical rows;
- equally supported decimal-scale hypotheses, where independent selected-key
  horizontal guides must override cadence and a slightly better OCR mask;
- a four-key selection exposing only top/bottom horizontal bounds, where the
  selected value extrema and bound rows must determine both scale and origin.

The original 200-versus-800 ambiguity remains covered: the valid 1/2/5-cadence
hypothesis must win even when the incorrect label masks have a slightly lower
OCR error. Live verification compares a one-grid-line vertical cursor move
with the displayed value interval and compares the FCurve Scale pivot with the
visible selected-key median for two- and four-key selections after vertical
zoom.

### Native features and UI integrations

| Test | Primary coverage |
| --- | --- |
| `test_character_keying_hotkeys.py` | 1/2/3 modes, pass-through, launcher cleanup. |
| `test_story_clip_timing.py` | Move-to-zero duration, subtrack clip timing, no-selection fallback, and rollback. |
| `test_story_reset_clips.py` | Clip alignment modes (`motion_path_verified`, `rest_pose_verified`, `standard_positive_z`), track state restoration, rollback, and summary formatting. |
| `test_story_insert_current_take.py` | Track/clip creation, selection, rollback, character requirement. |
| `test_toggle_animation_layer_mute.py` | Toggling mute state on active/selected animation layers. |
| `test_timeline_marker_labels.py` | Immutable marker data, placement, shared observer, cleanup. |
| `test_timeline_alt_range.py` | Per-take alternate-range persistence, edit capture, Quick Favorites checked state, undo transaction, and evaluation request. |
| `test_timeline_navigation.py` | Adjacent-take wrapping, bounded frame movement, take boundaries, transport-FPS steps, take-local marker navigation, and shared-router hotkey lifecycle, including `Alt+Up`/`Alt+Down` take switching. |
| `test_playback_frame_mode.py` | Transport snap-mode assignment, backtick menu route, and service cleanup. |
| `test_alt_wheel_preview_speed.py` | Alt+Wheel preview-speed stepping/clamping, native wheel filter, overlay badge placement, and cleanup. |
| `test_ctrl_rmb_drag_scrub.py` | Ctrl+RMB viewport drag frame scrubbing service and pointer cleanup. |
| `test_deselect_all.py` | Scene/component deselection behavior and undo safety. |
| `test_render_two_cameras.py` | Fast Render facade, output, active Viewer, antialiasing restoration, and camera grid visibility. |
| `test_export_fbx.py` | `ExportPreset` Null property reload, legacy persistence migration, exact-model-plus-preset export, take splitting, and selection restoration. |
| `test_save_options_templates.py` | FBX export save-options dialog templates and Qt UI controls (requires PySide / `mobupy.exe`). |
| `test_fast_render_feature.py` | Catalog ID and invocation forwarding. |
| `test_full_body_picker.py` | Current-transport bake period, `Unroll` default rotation filter, `Exact Bake Layers` button and `...` toggles, per-destination plot settings, selected character-extension scope, stable manager dispatch, picker catalog integration, RMB popup critical-path regressions, and coalesced slider evaluation lifecycle. |
| `test_viewer_toolbar.py` | Viewer toolbar placement, host-scoped refresh filtering, delayed creation, rebuild, keyboard-focus safety, dispatch, cleanup. |
| `test_story_toolbar.py` | Story toolbar closed-panel right-click/key-release no-scan guard, host-scoped fast-path refresh, selection state updates, and cleanup. |
| `test_motion_blender_menu.py` | Native top-bar MotionBlender menu registration via `FBMenuManager().InsertBefore(None, "Help", ...)` and cleanup. |
| `test_codex_bridge.py` | Badge lifecycle, command execution/result, status stop, legacy retirement. |
| `test_antigravity_bridge.py` | Antigravity badge lifecycle, main-thread execution, `stop()` command handling, viewport capture, scene introspection helpers, and client SDK integration. |
| `test_native_input_services.py` | Manager-native `input.ctrl_wheel_frame_scrub` and `input.block_alt_menu_focus` lifecycle, shared wheel hook and Qt observer routing, deduplication, and stop cleanup. |
| `test_p1_grid_and_reset.py` | Manager-native `scene.grid_axis_lines` lifecycle, duplicate cleanup, legacy retirement, and `transform.reset_*` undo/evaluation/noop behavior. |

Persistent-UI coverage explicitly verifies marker/bridge child parenting,
visibility through application activation changes, popup-safe stacking, and no
geometry, visibility, parenting, or raise operation while G/R/S owns input.
Manager lifecycle coverage also verifies removal from the exact registered
idle-event wrapper with one finish record.
## Known offline coverage boundaries

The following areas currently have catalog/settings or live-check coverage but
no dedicated focused offline behavior module:

- Quick Favorites popup input/focus/dismiss lifecycle;
- Quick Favorites editor behavior beyond settings normalization;
- Save Options Templates UI attachment, menu lifecycle, and template actions;
- Story context-menu popup lifecycle (Story toolbar attachment, closed-panel guard, and host fast-path are covered offline in `test_story_toolbar.py`).

Do not describe these areas as fully offline-covered. When changing one, add
focused tests or explicitly document why only live verification is possible.

## Live MotionBuilder verification

Offline fakes cannot prove C++ wrapper lifetime, native menu/toolbar rebuilds,
real shortcut rescans, input capture release, HIK solver behavior, Story
selection, rendering, or application-exit safety.

Run automated live integration checks against MotionBuilder 2026 via Antigravity
Bridge:

```powershell
py tests/run_live_mobu_tests.py --stop-after
```

This executes the external bridge checks (auto-launch, `eval`, `probe scene`,
exception capture, `capture_viewport`) and runs
[`Scripts/tests/live_integration_suite.py`](../Scripts/tests/live_integration_suite.py)
on MotionBuilder's main UI thread inside isolated `FBApplication().FileNew()`
scenes and temporary directories. Also use the manual checklist:

[`Scripts/tests/MOTIONBUILDER_INTEGRATION_CHECKLIST.md`](../Scripts/tests/MOTIONBUILDER_INTEGRATION_CHECKLIST.md)

Run live checks in MotionBuilder 2026 unless the task explicitly targets another
supported version. Use an isolated temporary scene and output directory. Never
overwrite the user's production scene or assets.

When invoking `motionbuilder.exe -batch` directly for standalone checks, use the
watchdog wrapper so license checkout prompts or C++ hangs fail fast instead of
blocking the terminal session:

```powershell
powershell -ExecutionPolicy Bypass -File tests/run_mobu_batch.ps1 -File <script.py> -TimeoutSeconds 20
```

### Minimum live gates by subsystem

| Subsystem | Required evidence |
| --- | --- |
| Startup/shutdown | Repeated bootstrap, one manager, one callback set, clean application exit. |
| Native UI | Delayed creation, rebuild, stable-pane reattach, no duplication, complete stop cleanup. |
| G/R/S | Commit/cancel/handoff, key-up passthrough, cursor/overlay/capture cleanup, immediate camera input. |
| HIK | All keying modes, pin/Reach restoration, deformation, exception and invalidation cleanup. |
| Story | Real selected clips/tracks/takes, popup timing, selection and rollback. |
| Shortcuts | Active profile, multiple bindings, conflict replacement, rescan rollback. |
| Fast Render | Active Viewer output, FFmpeg/qtrle, camera AA/time restoration, camera grid visibility evaluation, cleanup. |
| FBX Export | Toolbar split control, FBX-backed settings after save/reopen, exact object selection, one/all-take output, selection restoration, cleanup. |
| Full-body picker | Stable Window-menu dispatch; responsive RMB effector popup with selected and unselected controls; prompt outside-click dismissal after editing every slider; preserved multi-selection/manipulator behavior; active `...` plot-settings entries; skeleton/control-rig bake sampling at 30 and 60 transport fps; and Body Part baking for a selected extension attached to the active character. |
| Bridge | Liveness, one command, result/error archive, badge, stop, no legacy duplicate. |
## Codex Bridge verification

For bridge changes, test in this order:

1. Run `test_codex_bridge.py`.
2. Run `test_bootstrap_menu.py` if Python Tools integration changed.
3. Start the bridge in MotionBuilder and verify fresh status/heartbeat.
4. Submit a read-only probe that returns JSON-friendly data.
5. Submit a command that writes stdout and uses `set_result`.
6. Submit a deliberate exception and verify the error result/archive while the
   service remains responsive.
7. Request stop and verify timer, badge, observer, and status cleanup.

Do not begin bridge verification with scene mutation.

## Antigravity Bridge verification

For Antigravity bridge changes, test in this order:

1. Run offline unit tests:
   ```text
   python -m unittest discover -s tests -p "test_antigravity_bridge.py" -v
   ```
2. Verify Python Tools menu integration via `test_bootstrap_menu.py`.
3. In MotionBuilder, dispatch `developer.antigravity_bridge` or use **Python Tools > Start Antigravity Bridge**.
4. Check connection and heartbeat:
   ```text
   python antigravity_mobu_client.py ping
   ```
5. Test scene introspection:
   ```text
   python antigravity_mobu_client.py probe scene
   ```
6. Test viewport capture:
   ```text
   python antigravity_mobu_client.py capture
   ```
7. Verify deliberate exception capture:
   ```text
   python antigravity_mobu_client.py eval "1 / 0"
   ```
8. Request stop via menu or `python antigravity_mobu_client.py stop` and verify Viewport HUD badge and timer destruction.

## Performance verification

Measure manager overhead separately from feature work.

Targets:

- warm dispatch below 2 ms median;
- warm dispatch below 5 ms p95;
- no source read or compilation after warmup;
- no more than one compilation per idle callback;
- no manager-core repeating idle timer;
- no orphaned callbacks, timers, hooks, widgets, cursors, overlays, or helpers
  after repeated enable/disable/reload.

## Test-result reporting

For every final handoff, report:

- exact command or live procedure;
- passed, failed, blocked, or not run;
- relevant environment/version;
- failure summary and log/result location;
- whether a targeted fix was attempted;
- remaining live verification.

Never convert “not available” or “not run” into a pass.
