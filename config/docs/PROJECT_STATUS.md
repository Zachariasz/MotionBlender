# Project Status

Snapshot date: **2026-12-15**

This file is a dated orientation aid. Code, the live catalog, and tests remain
the source of truth.

## Current implementation

- Primary package: `Scripts/mobu_tools_manager`.
- Active startup: `PythonStartup/000_MobuToolsManagerBootstrap.py`.
- Catalog: 86 features.
- Audited external/legacy/startup paths represented by the catalog: 56.
- Manager-native catalog features: 63.
- Legacy-adapted catalog features: 23.
- Package Python files excluding `__pycache__`: 197.
- Generated ActionScript wrappers within that count: 47.
- Non-generated package Python modules: 150.
- Offline `test_*.py` modules: 69.
- Automated live integration suite: `Scripts/tests/run_live_mobu_tests.py` + `Scripts/tests/live_integration_suite.py`.
- Active Codex Bridge: manager-native, on-demand, local file queue.
- Active Antigravity Bridge: manager-native, main-thread execution queue and viewport capture.

Current counts are asserted or derived from `catalog.py`, `test_catalog.py`, and
the package filesystem. Update this section when any of those change.

## Manager-native feature set

- `transform.reset_translation`
- `transform.reset_rotation`
- `transform.reset_scale`
- `transform.move_camera_plane`
- `transform.rotate_mouse_orbit`
- `transform.precision`
- `transform.scale_mouse_distance`
- `fcurves.add_key`
- `fcurves.sync_loop_tangents`
- `fcurves.feather_neighbors`
- `fcurves.smooth_keys`
- `fcurves.brush`
- `fcurves.smooth_brush`
- `fcurves.grab_brush`
- `fcurves.flatten_keys`
- `fcurves.warp_curve`
- `fcurves.contact_lock`
- `fcurves.knee_pop_soften`
- `fcurves.limb_pop_sculpt`
- `objects.find_in_hierarchy`
- `objects.parent_child_constraint`
- `objects.parent_child_manage`
- `objects.parent_child_timeline_keys`
- `ui.quick_favorites`
- `story.reset_selected_clips`
- `story.move_selected_clips_to_zero`
- `story.insert_current_take`
- `animation.render_side_front`
- `scene.export_fbx`
- `animation.timeline_go_to_next_take`
- `animation.timeline_go_to_previous_take`
- `animation.timeline_step_forward_10_frames`
- `animation.timeline_step_backward_10_frames`
- `animation.timeline_go_to_take_start`
- `animation.timeline_go_to_take_end`
- `animation.timeline_step_forward_fps`
- `animation.timeline_step_backward_fps`
- `animation.timeline_next_marker`
- `animation.timeline_previous_marker`
- `animation.timeline_add_local_marker`
- `input.timeline_navigation_hotkeys`
- `ui.save_options_templates`
- `input.alt_wheel_preview_speed`
- `input.ctrl_wheel_frame_scrub`
- `input.ctrl_rmb_drag_scrub`
- `input.block_alt_menu_focus`
- `input.character_keying_hotkeys`
- `animation.timeline_marker_labels`
- `animation.timeline_toggle_alt_range`
- `selection.deselect_all`
- `viewer.toggle_global_local_reference`
- `viewer.display_mode_menu`
- `viewer.motion_path_brush`
- `viewer.foot_pin`
- `viewer.rotation_motion_path`
- `animation.playback_frame_mode_menu`
- `ui.motion_blender_topbar_menu`
- `scene.grid_axis_lines`
- `developer.codex_bridge`
- `developer.antigravity_bridge`

All other catalog features currently use the legacy compatibility adapter.

## Active architecture

- One reload-safe manager singleton.
- One manager application-exit callback.
- One runtime Qt application event filter.
- Shared selection, scene, FCurve, UI, evaluation, input, overlay, undo,
  interaction, graph-transform, and HIK services.
- Timeline Navigation Hotkeys uses the shared input router as the live shortcut
  path; its ActionScript wrappers remain catalog-compatible fallbacks.
- Viewer Reference Mode uses the shared input router for a Viewer-only `X`
  binding and sends the existing native F5/F6 shortcuts directly; it does not
  modify or rescan the active keyboard profile.
- Stable feature-ID dispatch through native or legacy adapters.
- The full-body picker's Window-menu, startup, and scene auto-open paths
  dispatch the legacy-backed `pickers.full_body` feature through the manager.
- Manager-owned Story and Viewer UI controllers.
- Per-user atomic settings and backed-up shortcut edits.
- Feature-row context actions with Run/Stop, Enable/Disable, Reload, and
  shortcut editing/reset; running state preserves the enabled preference.
- Trusted local file-queue bridge running payloads on the main UI thread.

## Documentation status

- Package README: current project overview.
- Root `docs/`: current routed documentation created for context continuity.
- `MOBU_TOOLS_MANAGER_GUIDE.md`: current detailed lifecycle reference.
- `MOBU_TRANSFORM_FCURVE_MIGRATION_STANDARD.md`: current normative interaction
  reference.
- `MOBU_SCRIPT_AUDIT.md`: historical 2026-07-29 migration inventory; its feature
  list and slot ranges do not describe all current native additions.
- Older `docs/PROJECT_MAP.md`: obsolete and superseded by
  `docs/PROJECT_STRUCTURE.md`.

## Known verification gaps

No dedicated focused offline behavior test currently covers:

- Quick Favorites popup/input lifecycle;
- Quick Favorites editor UI behavior;
- Save Options Templates UI/menu lifecycle;
- Story context-menu popup lifecycle (toolbar attachment, closed-panel no-scan guard, and host fast-path are covered offline in `tests/test_story_toolbar.py`);
- native TimeBar internal C++ marquee/range selection state (public SDK limitation in `selection.deselect_all`).

These areas require live checks and should receive focused tests when modified.

## Workspace state observed during this documentation pass

- Both the workspace root (`w:\Repo\MotionBlender`) and `config/Scripts` have
  Git repositories.
- A standalone `python` command maps to the Microsoft Store alias in PowerShell
  on this machine; Python 3.12 is invoked via `py`, and PySide-dependent tests
  use MotionBuilder's `mobupy.exe`.
- On 2026-08-24, the focused Viewer Display Menu test passed (8 tests),
  including native-action declarations and hide-before-trigger ordering. The
  full offline suite completed with 4 failures and 30 errors: the sandbox has
  no writable temporary directory, and catalog/action-script inconsistencies
  plus unrelated existing test regressions remain. Live MotionBuilder checks
  were not run.
- On 2026-08-26, the focused full-body picker suite passed (12 tests), including
  RMB critical-path, coalesced slider-evaluation, and selection-fallback
  regressions. The full suite ran 288 tests with 4 failures and 31 errors; all
  picker tests passed. The remaining
  results reproduce unrelated catalog/input/FCurve regressions and sandbox
  temporary-directory failures. Live picker responsiveness was not run because
  MotionBuilder was not running and the Codex Bridge heartbeat was stale.
- On 2026-08-27, multi-layer mute toggling was implemented for
  `custom/ToggleCurrentAnimationLayerMute.py` (`animation.toggle_layer_mute`).
  The focused offline test suite `tests/test_toggle_animation_layer_mute.py`
  passed (7 tests) covering multi-selection, active-layer fallback, toggle states,
  and error handling. Live execution was verified on an active MotionBuilder
  2026 instance via the Antigravity Bridge with multiple selected animation
  layers.
- On 2026-08-31, the manager-native Timeline alternate-range command and
  Timeline Quick Favorites entry were added, including a checked-state indicator
  for the alternate range. The focused range suite passed (6 tests), along
  with the existing Timeline-navigation (15 tests) and marker-label (8 tests)
  suites. Catalog structural validation passed with 69 features. Live Timeline
  Quick Favorites, undo, and save/reopen FBX verification remain outstanding.
- On 2026-10-13, catalog integrity cleanup was performed: removed 4 non-existent
  MoveKeys/MoveValues legacy feature records (slots 18-21) and purged 8 dead
  `PythonStartup/*` references from `catalog.py`. Catalog structural validation
  now passes with 0 errors across 65 features (36 native, 29 legacy) and 56
  represented physical files. All 4 `test_catalog.py` tests pass cleanly.
- On 2026-10-13 (P1), Ctrl+Wheel Frame Scrub and Block Alt Menu Focus were
  migrated to manager-native services on the shared wheel hook and Qt filter
  (no second WH_MOUSE_LL hook, 15 ms poll timer, extra app event filter, or
  builtins singleton). New suite test_native_input_services.py: 11 tests
  pass offline with a fake PySide6; live MotionBuilder checks not run.
- On 2026-10-16 (P1 complete), `scene.grid_axis_lines` (`features/grid_axis_lines.py`)
  and `transform.reset_translation` / `transform.reset_rotation` / `transform.reset_scale`
  (`features/transform_reset.py`) were migrated to manager-native modules, and
  legacy scripts (`CtrlWheelFrameScrub.py`, `BlockAltMenuFocus.py`,
  `GridAxisLinesAutoStart.py`, `ResetLocal*.py`, and their startup launchers)
  were converted into thin compatibility launchers that delegate to the manager.
  New offline test suite `tests/test_p1_grid_and_reset.py` (8 tests) passes;
  live MotionBuilder verification remains outstanding.
- Audit & cleanup pass (2026-11-14): restored `stop()` in Antigravity Bridge,
  updated stale launchers (`MotionBlenderTopBarMenu.py`, `BlockAltMenuFocus.py`,
  `CtrlWheelFrameScrubStartupLauncher.py`, `ResetLocalRotation.py`), removed
  orphaned `test_bionic_bridge.py`, `test_camera_cycle.py`, and
  `generated_actions/Script32.py`, synchronized offline/PySide test suites
  (`py` + `mobupy.exe`), and aligned documentation counts and active/archive
  task handoffs.
- Coverage & Live Suite pass (2026-11-14): fixed `PySide6`/`pyfbsdk` fake-module
  compatibility so `mobupy.exe -m unittest discover -s tests` runs the full
  offline suite cleanly; added `test_alt_wheel_preview_speed.py`,
  `test_story_reset_clips.py`, `ManagerWindowQtTests`, `story_move_clips_to_zero`
  subtrack/rollback tests, and `transform_precision` entrypoint test; fixed
  `antigravity_mobu_client.py` (`-suspendMessages`) and
  `AntigravityMotionBuilderBridge.py` re-enable flow; added automated live suite
  `Scripts/tests/live_integration_suite.py` + `Scripts/tests/run_live_mobu_tests.py`.
- Walk-In-Place Override-layer & batch-watchdog pass (2026-11-14): fixed
  `CustomFullBodyBonePicker.py` and `CharacterControlsWalkInPlaceStandalone.py`
  so unkeyed `Override`/`OverridePassthrough` layers never allocate `(0, 0, 0)`
  override FCurves via `.KeyCount`/`.FCurve`/`.IsKey()` (using Layer-0 key probing
  and `layer.Mute` diffing instead); added `Scripts/tests/run_mobu_batch.ps1`
  20 s watchdog wrapper and documented both rules in `AGENTS.md`,
  `config/AGENTS.md`, and `docs/TESTING.md`.
- Walk-In-Place UI & Picker performance optimization pass (2026-11-15): scoped
  `CharacterControlsWalkInPlaceController` event filtering and row discovery to
  the Character Controls host with a 45 ms debounce, unattached scan cooldown,
  geometry/state no-op guards, and cached `_WALK_IN_PLACE_ACTIVE_CACHE` active-state
  checks across both `CustomFullBodyBonePicker.py` and standalone
  `CharacterControlsWalkInPlaceStandalone.py`; cached the Character Controls panel
  in `read_keying_mode_from_ui()`, gated `FullBodyPickerWidget.on_refresh_timer()`
  on visibility and visual signatures, and added offline regression coverage in
  `tests/test_full_body_picker.py` (28 tests passing).
- Constraint creation (`Shift+A`) & Qt teardown crash fix pass (2026-11-27):
  blocked widget-tree traversal (`classify`/`parentWidget`/`findChildren`) and
  observer forwarding during `QEvent::Destroy`, `ChildRemoved`, `ChildAdded`,
  and `Create` in `runtime.py` (`UIContextService`) and removed
  `ChildAdded`/`ChildRemoved` from `CharacterControlsWalkInPlaceController` in
  `CustomFullBodyBonePicker.py` to prevent PySide6 `std::bad_typeid` (`0xc0000409`)
  crashes during panel/dialog teardown; hardened `SceneIndex` against retaining
  or comparing unbound `pyfbsdk` wrappers; hardened `custom/AddAssetDropdown.py`
  (`Shift+A`) to clear selection only on models/constraints (preserving
  `FBAnimationLayer` and internal components), preserve native deduplicated
  constraint names, wrap creation in an Undo transaction, validate Qt pointers
  via Shiboken, close submenus before deferred creation, and use the shared UI
  observer; tightened `is_parent_child_constraint()` in
  `constraints/parent_child_ops.py`, guarded Override-layer `.FCurve` reads in
  `constraints/offset_keys.py`, and paused timeline-key overlay refreshes during
  text-input/modal dialogs in `features/parent_child_timeline_keys.py`. Verified
  with 496/496 `py` tests, 67/67 `mobupy.exe` PySide6 tests (including new
  regressions in `tests/test_runtime_services.py`), and live MotionBuilder 2026
  `Shift+A` + rename + plot + undo + `FileNew` verification.
- Toolbar & `UIContextService` lag-fix pass (2026-12-13): scoped
  `ViewerToolbarController` (`viewer/toolbar.py`), `FCurvesToolbarController`
  (`fcurves/toolbar.py`), and `StoryToolbarController` (`story/toolbar.py`)
  event handling to related hosts with 45 ms debouncing, 0.5 s unattached scan
  cooldowns, known-host fast-path scanning, layout/state memoization, and a
  closed-panel Story right-click/key-release no-scan guard (eliminating ~70-85 ms
  `topLevelWidgets()` scans per controller on unrelated UI events); updated
  `UIContextService` (`runtime.py`) to avoid duplicate `classify()`/`_canonical_surface()`
  calls on `MouseMove`, prune deleted `QWidget` wrappers from `_mouse_tracking`
  and `_surface_cache`, add a 0.2 s `_canonical_surface` miss cooldown, and cache
  `_ignored_types_fast` in `EventFilter`. Added `tests/test_story_toolbar.py`
  and regression tests in `tests/test_viewer_toolbar.py`,
  `tests/test_fcurve_toolbar.py`, and `tests/test_runtime_services.py`.
  Verified via `compileall`, 652/652 `py` tests (32 PySide-only skipped), and
  40/40 targeted PySide6 tests in `mobupy.exe` (live MotionBuilder verification
  pending application restart).
- FCurve `G` (`transform.move_camera_plane`) stability fix (2026-12-13): fixed
  `FCurveMutationService` (`fcurves/mutation.py`) so key resolution tolerates
  MotionBuilder's 32-bit float `FBFCurve` quantization and `FBFCurveKey ==`
  wrapper inequality during `crossed` retimes, reads back stored `KeyGetValue`
  values after `KeySetValue`, and schedules mixed-direction/swap time edits
  without intermediate key collisions; updated `FCurveMoveStrategy`
  (`fcurves/move.py`) to capture overlay geometry before `widget.grab()` and
  reacquire invalidated FCurve surface wrappers; added `find_visible_fcurve_surface`
  fallback in `features/transform_move.py`. Added regression tests in
  `tests/test_fcurve_mutation.py` and `tests/test_transform_runtime.py`.
  Verified via `compileall`, 669/669 `py` offline tests (34 skipped), 76/76
  targeted PySide6 tests in `mobupy.exe`, and standalone `FBFCurve()` + feature
  reload in live MotionBuilder 2026.
- Rotation Motion Path / 3D Motion Path `Ctrl+Wheel` sync fix (2026-12-14):
  added a shared `RuntimeServices` / `CommandContext` transport time-change
  observer channel (`add_time_change_observer`, `remove_time_change_observer`,
  `notify_time_changed`, cleared on `RuntimeServices.stop()`) so native
  `WH_MOUSE_LL` `Ctrl+Wheel` stepping (`features/ctrl_wheel_frame_scrub.py`),
  keyboard timeline jumps (`features/timeline_navigation.py`), and `Ctrl+RMB`
  scrubbing (`features/ctrl_rmb_drag_scrub.py`) notify `RotationPathController`
  and `MotionPathBrushBase` immediately without waiting for subsequent Qt
  events. Added unit tests in `tests/test_runtime_services.py`,
  `tests/test_native_input_services.py`, `tests/test_rotation_path.py`, and
  `tests/test_motion_path_brush.py`. Verified via `compileall`, 707/707 `py`
  offline tests (34 skipped), and live MotionBuilder 2026 reload + native
  `Ctrl+Wheel` reprojection check via Antigravity Bridge.
- Loop-aware 3D Viewport brushes (2026-12-14): added shared `fcurve_loop_mode`
  (`Repetition` and `RelativeRepetition`, Pre/Post with non-zero count) and
  `sync_cyclic_boundary_tangents` in `fcurves/loop.py`, plus wrap-around seam
  smoothing/grabbing, session-default pinned endpoints (`P` toggle across
  Motion Path Smooth, Motion Path Grab, and Rotation Motion Path, moving
  Rotation Path bone pin to `Shift+P`), periodic Time Window wrapping, and
  cyclic boundary tangent sync across `motion_path/*` and `rotation_path/*`.
  Added unit tests in `tests/test_fcurve_loop_sync.py`,
  `tests/test_motion_path_brush.py`, and `tests/test_rotation_path.py`.
  Verified via `compileall`, 717/717 `py` offline tests (34 skipped), and
  non-destructive live MotionBuilder 2026 `FBFCurve` + PySide control-bar
  checks via Antigravity Bridge.
- Modular Bundle Builder, Maya hotkey sync & multi-wave runtime smoothness pass
  (2026-12-15): added selective ZIP bundle distribution (`bundle.py`,
  `bundler.py`, `installer_template.py`, `build_bundle.py` CLI/`--gui` with
  custom preset saving, `Build_Bundle_GUI.bat`, `bundle_presets.json`,
  `ADDONS_CATALOG.md`, and `tests/test_bundle_builder.py`) with AST dependency
  closure, foreign `ActionScript.txt`/keyboard-profile protection, dynamic topbar
  / Quick Favorites filtering, and runtime `Maya` interaction-mode detection
  (`Shift+Q` default for Quick Favorites); optimized FCurve OCR (`bytes(bits)`
  + integer bitmasks + `bisect` grid hypotheses + axis-strip digest cache in
  `fcurves/view_transform.py`), multi-layer FCurve world-space evaluation in
  `motion_path/trajectory.py`, `rotation_path/sampling.py` (`PreRotation` +
  `PostRotation`), and `fcurves/contact_lock.py`, ~30 Hz trailing-coalesced
  `EvaluationScheduler` + `O(1)` same-widget `MouseMove` fast-path in
  `runtime.py`, lazy stroke/pin tangent snapshots, differential `FootPinTarget`
  preview restore, outside-viewport Timeline pass-through, cached floating
  toolbars (`FloatingToolControlBar`, `FootPinControlBar`,
  `RotationPathControlBar`), `QPolygonF` + `< 3.5 px` key-dot decimation in
  `interactions/cursor_overlay.py`, and window-culled 2D ribbon projection in
  `rotation_path/controller.py`. Verified via `compileall`, 746/746 offline
  tests (37 skipped), 158/158 `mobupy.exe` PySide6/`pyfbsdk` tests, and live
  MotionBuilder 2026 benchmarks via Antigravity Bridge.
- Local documentation links must be verified after all edits.

Do not infer that code tests passed from this documentation pass.

## Next maintenance triggers

Update this status when:

- catalog/native feature counts change;
- generated wrapper or test-module counts change;
- the bridge protocol changes;
- a known test gap is closed;
- the workspace gains a canonical Git root or test interpreter;
- a long-form reference becomes historical or is replaced.
