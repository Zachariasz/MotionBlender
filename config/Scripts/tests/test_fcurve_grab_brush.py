import types
import unittest
from unittest import mock

import mobu_tools_manager.fcurves.brush as brush_mod
import mobu_tools_manager.fcurves.grab_brush as grab_mod
from mobu_tools_manager.fcurves.grab_brush import (
    FCurveGrabBrushController,
    apply_curve_grab_targets,
    capture_grab_weights,
    compute_grab_curve_targets,
    compute_grab_falloff,
)


class FakeTransform(object):
    def __init__(self, x_scale=1.0, y_scale=1.0):
        self.ticks_per_pixel = 1.0 / float(x_scale)
        self.value_per_pixel = 1.0 / float(y_scale)
        self.frame_ticks = 100
        self.x_scale = float(x_scale)
        self.y_scale = float(y_scale)
        self.plot_rect = (0.0, 0.0, 600.0, 300.0)
        self.time_span = (0, 600)

    def key_local_point(self, time_ticks, value):
        return (
            float(time_ticks) * self.x_scale,
            150.0 - float(value) * self.y_scale,
        )


class FakeTime(object):
    def __init__(self, ticks):
        self.ticks = int(ticks)

    def Get(self):
        return self.ticks


class KeyState(object):
    def __init__(self, time, value, selected=False):
        self.time = int(time)
        self.value = float(value)
        self.selected = bool(selected)
        self.tangent_mode = "user"


class KeyProxy(object):
    def __init__(self, state):
        self.state = state

    @property
    def Time(self):
        return FakeTime(self.state.time)

    @Time.setter
    def Time(self, val):
        self.state.time = int(val.Get())

    @property
    def Value(self):
        return self.state.value

    @Value.setter
    def Value(self, val):
        self.state.value = float(val)

    @property
    def Selected(self):
        return self.state.selected

    @Selected.setter
    def Selected(self, val):
        self.state.selected = bool(val)


class KeyCollection(object):
    def __init__(self, states):
        self.states = states

    def __len__(self):
        return len(self.states)

    def __getitem__(self, idx):
        return KeyProxy(self.states[idx])


class FakeCurve(object):
    def __init__(self, states, clear_selection_on_retime=False):
        self.Keys = KeyCollection(states)
        self.edit_begins = 0
        self.edit_ends = 0
        self.clear_selection_on_retime = bool(clear_selection_on_retime)
        self.time_write_log = []

    def EditBegin(self):
        self.edit_begins += 1

    def EditEnd(self):
        self.edit_ends += 1

    def KeyGetTime(self, index):
        return FakeTime(self.Keys.states[index].time)

    def KeySetTime(self, index, fb_time):
        new_ticks = int(fb_time.Get())
        self.time_write_log.append((index, new_ticks))
        self.Keys.states[index].time = new_ticks
        if self.clear_selection_on_retime:
            for st in self.Keys.states:
                st.selected = False
        # Assert keys never invert or collide on ANY individual KeySetTime call
        times = [st.time for st in self.Keys.states]
        for k in range(len(times) - 1):
            if times[k] >= times[k + 1]:
                raise AssertionError(
                    "Key collision/inversion during KeySetTime: %s" % (times,)
                )

    def KeyGetValue(self, index):
        return self.Keys.states[index].value

    def KeySetValue(self, index, value):
        self.Keys.states[index].value = float(value)

    def KeyGetSelected(self, index):
        return self.Keys.states[index].selected


class FakeUndoTx(object):
    def __init__(self, log):
        self.log = log
        self.props = []

    def add_property(self, prop):
        self.props.append(prop)

    def commit(self):
        self.log.append("commit")

    def cancel(self):
        self.log.append("cancel")


class FakeOverlay(object):
    def __init__(self):
        self.statuses = []
        self.rect = None
        self.widget = types.SimpleNamespace(isVisible=lambda: True)

    def set_rect(self, rect):
        self.rect = rect

    def update(self, status):
        self.statuses.append(dict(status))

    def show(self):
        pass

    def repaint(self):
        pass


def _make_surface(x=0, y=0, w=600, h=300):
    return types.SimpleNamespace(
        _deleted=False,
        rect=lambda: types.SimpleNamespace(
            topLeft=lambda: types.SimpleNamespace(x=lambda: x, y=lambda: y),
            width=lambda: w,
            height=lambda: h,
        ),
        mapToGlobal=lambda pt: pt,
        width=lambda: w,
        height=lambda: h,
    )


def _make_context(prop, overlay=None, undo_log=None, eval_calls=None, claims=None, releases=None):
    overlay = overlay if overlay is not None else FakeOverlay()
    undo_log = undo_log if undo_log is not None else []
    eval_calls = eval_calls if eval_calls is not None else []
    claims = claims if claims is not None else []
    releases = releases if releases is not None else []
    return types.SimpleNamespace(
        fcurves_settings={
            "grab_brush_radius_px": 50,
            "grab_brush_strength": 1.0,
            "grab_brush_falloff": "smooth",
            "grab_brush_lock_selected": True,
            "grab_brush_mode": "2d",
            "grab_brush_auto_tangents": False,
            "brush_radius_px": 50,
            "brush_strength": 0.5,
            "brush_lock_selected": True,
            "brush_mode": "2d",
        },
        animation_layer=None,
        fcurves=types.SimpleNamespace(
            selected_properties=lambda: (prop,),
            displayed_time_span=lambda _surf: types.SimpleNamespace(
                GetStart=lambda: FakeTime(0),
                GetStop=lambda: FakeTime(600),
            ),
        ),
        evaluation=types.SimpleNamespace(
            request_fcurve=lambda: eval_calls.append("eval")
        ),
        undo=types.SimpleNamespace(
            begin=lambda _label: (undo_log.append("begin") or FakeUndoTx(undo_log))
        ),
        overlays=types.SimpleNamespace(
            claim=lambda owner, rect: overlay,
            release=lambda owner: releases.append("overlay"),
            claim_cursor=lambda owner, surf, style: True,
            release_cursor=lambda owner: releases.append("cursor"),
        ),
        input=types.SimpleNamespace(
            cursor_position=lambda: (120.0, 150.0),
            claim=lambda owner, cb, cancel, surf: claims.append("input"),
            release=lambda owner: releases.append("input"),
            mouse_button_down=lambda _btn: False,
            arm_terminal_guard=lambda btn: releases.append("guard:" + btn),
            rebind_surface=lambda owner, surf: releases.append(("rebind", surf)),
        ),
        graph_transforms=types.SimpleNamespace(
            invalidate_surface=lambda _s: None,
            put=lambda _s, _t: None,
        ),
    )


class GrabBrushMathTests(unittest.TestCase):
    def test_compute_grab_falloff_profiles_and_bounds(self):
        for kind in ("smooth", "sphere", "linear", "sharp"):
            self.assertAlmostEqual(1.0, compute_grab_falloff(0.0, kind))
            self.assertAlmostEqual(0.0, compute_grab_falloff(1.0, kind))
            self.assertAlmostEqual(0.0, compute_grab_falloff(1.5, kind))
        self.assertAlmostEqual((1.0 - 0.25) ** 2, compute_grab_falloff(0.5, "smooth"))
        self.assertAlmostEqual((1.0 - 0.25) ** 0.5, compute_grab_falloff(0.5, "sphere"))
        self.assertAlmostEqual(0.5, compute_grab_falloff(0.5, "linear"))
        self.assertAlmostEqual(0.25, compute_grab_falloff(0.5, "sharp"))

    def test_capture_grab_weights_includes_endpoints_and_respects_lock_and_mode(self):
        transform = FakeTransform(x_scale=1.0, y_scale=1.0)
        # Key 0 is endpoint at (100, 150), key 1 at (120, 150) selected, key 2 endpoint at (140, 20)
        keys = (
            (0, 100, 0.0, False),
            (1, 120, 0.0, True),
            (2, 140, 130.0, False),  # py = 150 - 130 = 20 (far vertically)
        )
        weights_2d, _ = capture_grab_weights(
            keys,
            transform,
            local_cursor=(120.0, 150.0),
            radius_px=40.0,
            strength=1.0,
            falloff="linear",
            lock_selected=True,
            mode="2d",
        )
        self.assertIn(0, weights_2d)
        self.assertAlmostEqual(0.5, weights_2d[0])
        self.assertNotIn(1, weights_2d)
        self.assertNotIn(2, weights_2d)

        weights_1d, _ = capture_grab_weights(
            keys,
            transform,
            local_cursor=(120.0, 150.0),
            radius_px=40.0,
            strength=1.0,
            falloff="linear",
            lock_selected=False,
            mode="1d_time",
        )
        self.assertIn(0, weights_1d)
        self.assertIn(1, weights_1d)
        self.assertIn(2, weights_1d)
        self.assertAlmostEqual(1.0, weights_1d[1])
        self.assertAlmostEqual(0.5, weights_1d[2])

    def test_compute_grab_curve_targets_clamps_dense_keys_monotonically_both_directions(self):
        # 5 dense keys spaced 100 ticks apart; center keys have high weight, outer key 4 is locked barrier
        keys = (
            (0, 100, 0.0, True),
            (1, 200, 0.0, False),
            (2, 300, 0.0, False),
            (3, 400, 0.0, False),
            (4, 500, 0.0, True),
        )
        weights = {1: 0.4, 2: 1.0, 3: 0.3}

        # Strong drag RIGHT (+500 ticks) -> key 2 wants +500 (to 800), key 3 wants +150 (to 550), barrier at 500
        targets_right = compute_grab_curve_targets(
            keys, weights, delta_ticks=500.0, delta_value=25.0, frame_ticks=100
        )
        times_right = [
            keys[0][1],
            targets_right[1][0],
            targets_right[2][0],
            targets_right[3][0],
            keys[4][1],
        ]
        for k in range(len(times_right) - 1):
            self.assertLess(times_right[k], times_right[k + 1])
        self.assertAlmostEqual(25.0, targets_right[2][1])
        self.assertAlmostEqual(10.0, targets_right[1][1])

        # Strong drag LEFT (-500 ticks) -> barrier at key 0 (100)
        targets_left = compute_grab_curve_targets(
            keys, weights, delta_ticks=-500.0, delta_value=-10.0, frame_ticks=100
        )
        times_left = [
            keys[0][1],
            targets_left[1][0],
            targets_left[2][0],
            targets_left[3][0],
            keys[4][1],
        ]
        for k in range(len(times_left) - 1):
            self.assertLess(times_left[k], times_left[k + 1])

    def test_apply_curve_grab_targets_is_collision_free_and_preserves_selection(self):
        states = [
            KeyState(100, 0.0, False),
            KeyState(200, 5.0, True),
            KeyState(300, 10.0, False),
            KeyState(400, 0.0, False),
        ]
        curve = FakeCurve(states, clear_selection_on_retime=True)
        entries = [[i, st.time, st.value, st.selected] for i, st in enumerate(states)]
        targets_right = {
            1: (250, 12.0),
            2: (360, 20.0),
        }
        with mock.patch.object(grab_mod, "_make_fb_time", side_effect=FakeTime):
            changed = apply_curve_grab_targets(curve, entries, targets_right)
        self.assertTrue(changed)
        self.assertEqual([100, 250, 360, 400], [st.time for st in states])
        # KeySetTime for index 2 (360) must happen BEFORE index 1 (250) when moving right
        self.assertEqual([(2, 360), (1, 250)], curve.time_write_log)
        self.assertTrue(states[1].selected)
        self.assertFalse(states[2].selected)


class GrabBrushControllerTests(unittest.TestCase):
    def tearDown(self):
        grab_mod.stop_active_grab_brush()
        brush_mod.stop_active_brush()

    def test_drag_axis_lock_shift_precision_commit_and_cancel_restore(self):
        states = [
            KeyState(100, 0.0, False),
            KeyState(120, 0.0, False),
            KeyState(140, 0.0, True),
            KeyState(160, 0.0, False),
        ]
        curve = FakeCurve(states)
        prop = types.SimpleNamespace(
            Name="Tx",
            GetAnimationNode=lambda: types.SimpleNamespace(Nodes=(), FCurve=curve),
            GetSubMemberCount=lambda: 1,
        )
        overlay = FakeOverlay()
        undo_log = []
        eval_calls = []
        releases = []
        surface = _make_surface()
        context = _make_context(
            prop, overlay=overlay, undo_log=undo_log, eval_calls=eval_calls, releases=releases
        )
        saved_settings = []
        manager = types.SimpleNamespace(
            fcurves_settings=lambda: dict(context.fcurves_settings),
            update_fcurves_settings=lambda val: saved_settings.append(val),
        )

        controller = FCurveGrabBrushController(context, surface, manager=manager)
        controller.transform = FakeTransform(x_scale=1.0, y_scale=1.0)
        controller._ensure_transform = lambda force=False: None

        with mock.patch.object(grab_mod, "_make_fb_time", side_effect=FakeTime):
            self.assertTrue(controller.start())

            # Stroke 1: LMB at (120, 150) -> key 1 is directly under cursor (weight=1.0), key 2 is locked
            controller.handle_input(
                {"type": "mouse_press", "button": "left", "cursor": (120.0, 150.0), "shift": False}
            )
            self.assertTrue(controller.dragging)
            # Move +10px right (time +10) and -20px up (value +20)
            controller.handle_input(
                {"type": "mouse_move", "cursor": (130.0, 130.0), "shift": False}
            )
            self.assertEqual(130, states[1].time)
            self.assertAlmostEqual(20.0, states[1].value)
            self.assertEqual(140, states[2].time)  # Locked selected key stays put
            self.assertAlmostEqual(0.0, states[2].value)

            # Toggle Shift mid-drag -> jump-free 0.25x incremental delta (+8px -> +2px)
            controller.handle_input(
                {"type": "mouse_move", "cursor": (138.0, 130.0), "shift": True}
            )
            self.assertEqual(132, states[1].time)
            self.assertAlmostEqual(20.0, states[1].value)

            # Lock Y mid-drag -> Time restores to 120, Value stays 20.0
            controller.handle_input(
                {"type": "key_press", "key": "Y", "auto_repeat": False, "shift": False}
            )
            self.assertEqual(120, states[1].time)
            self.assertAlmostEqual(20.0, states[1].value)

            # Lock X mid-drag -> Time becomes 132, Value restores to 0.0
            controller.handle_input(
                {"type": "key_press", "key": "X", "auto_repeat": False, "shift": False}
            )
            self.assertEqual(132, states[1].time)
            self.assertAlmostEqual(0.0, states[1].value)

            # Commit stroke
            controller.handle_input(
                {"type": "mouse_release", "button": "left", "cursor": (138.0, 130.0), "shift": False}
            )
            self.assertFalse(controller.dragging)
            self.assertTrue(controller.active)
            self.assertEqual(["begin", "commit"], undo_log)
            self.assertGreaterEqual(len(eval_calls), 1)

            # Stroke 2: start drag then cancel with Esc -> restores to stroke-2 start (132, 0.0) & cancels undo
            controller.handle_input(
                {"type": "mouse_press", "button": "left", "cursor": (132.0, 150.0), "shift": False}
            )
            controller.handle_input(
                {"type": "mouse_move", "cursor": (132.0, 110.0), "shift": False}
            )
            self.assertAlmostEqual(40.0, states[1].value)
            controller.handle_input(
                {"type": "key_press", "key": "ESC", "auto_repeat": False, "shift": False}
            )
            self.assertFalse(controller.dragging)
            self.assertTrue(controller.active)
            self.assertAlmostEqual(0.0, states[1].value)
            self.assertEqual(["begin", "commit", "begin", "cancel"], undo_log)

            # Falloff cycle (F) & Reach toggle (M) & Lock toggle (L) persist settings
            controller.handle_input({"type": "key_press", "key": "F", "auto_repeat": False})
            controller.handle_input({"type": "key_press", "key": "M", "auto_repeat": False})
            controller.handle_input({"type": "key_press", "key": "L", "auto_repeat": False})
            self.assertEqual("sphere", controller.falloff)
            self.assertEqual("1d_time", controller.mode)
            self.assertFalse(controller.lock_selected)
            self.assertTrue(saved_settings)

            # Right-click exits cleanly & arms context menu guard
            controller.handle_input({"type": "mouse_press", "button": "right"})
            controller.handle_input({"type": "mouse_release", "button": "right"})
            self.assertFalse(controller.active)
            self.assertIn("guard:right", releases)

    def test_tab_and_hotkey_handoff_between_grab_and_smooth_brush(self):
        states = [KeyState(100, 0.0, False), KeyState(120, 20.0, False), KeyState(140, 0.0, False)]
        curve = FakeCurve(states)
        prop = types.SimpleNamespace(
            Name="Tx",
            GetAnimationNode=lambda: types.SimpleNamespace(Nodes=(), FCurve=curve),
            GetSubMemberCount=lambda: 1,
        )
        surface = _make_surface()
        context = _make_context(prop)
        manager = types.SimpleNamespace(
            fcurves_settings=lambda: dict(context.fcurves_settings),
            update_fcurves_settings=lambda _val: None,
        )
        tx = FakeTransform(x_scale=1.0, y_scale=1.0)
        with mock.patch.object(grab_mod, "_make_fb_time", side_effect=FakeTime):
            grab = grab_mod.toggle_grab_brush(
                context, surface, manager=manager, initial_transform=tx, initial_cursor=(120.0, 140.0)
            )
            self.assertIsNotNone(grab)
            self.assertIs(grab_mod.active_grab_brush(), grab)
            self.assertIsNone(brush_mod.active_brush())

            # Press Tab inside Grab Brush -> hands off to Smooth Brush reusing transform
            grab.handle_input({"type": "key_press", "key": "TAB", "auto_repeat": False})
            smooth = brush_mod.active_brush()
            self.assertIsNotNone(smooth)
            self.assertTrue(smooth.active)
            self.assertIs(smooth.transform, tx)
            self.assertIsNone(grab_mod.active_grab_brush())

            # Press G inside Smooth Brush -> hands back to Grab Brush reusing transform
            smooth.handle_input({"type": "key_press", "key": "G", "auto_repeat": False})
            grab2 = grab_mod.active_grab_brush()
            self.assertIsNotNone(grab2)
            self.assertTrue(grab2.active)
            self.assertIs(grab2.transform, tx)
            self.assertIsNone(brush_mod.active_brush())

    def test_pass_through_and_surface_reacquisition(self):
        states = [KeyState(100, 0.0, False), KeyState(120, 10.0, False)]
        curve = FakeCurve(states)
        prop = types.SimpleNamespace(
            Name="Tx",
            GetAnimationNode=lambda: types.SimpleNamespace(Nodes=(), FCurve=curve),
            GetSubMemberCount=lambda: 1,
        )
        old_surface = _make_surface()
        new_surface = _make_surface()
        releases = []
        context = _make_context(prop, releases=releases)
        controller = FCurveGrabBrushController(context, old_surface)
        controller.active = True
        controller._overlay_rect = (0, 0, 600, 300)
        controller.transform = FakeTransform()
        controller.transform.plot_rect = (50.0, 4.0, 580.0, 266.0)

        # Idle: Ctrl+LMB, MMB, A, Space, outside plot_rect pass through; F does NOT pass through
        self.assertTrue(controller.should_pass_through({"type": "key_press", "key": "A"}))
        self.assertTrue(controller.should_pass_through({"type": "key_press", "key": " "}))
        self.assertTrue(controller.should_pass_through({"type": "key_release", "key": " "}))
        self.assertFalse(controller.should_pass_through({"type": "key_press", "key": "F"}))
        self.assertTrue(controller.should_pass_through({"type": "mouse_press", "button": "middle"}))
        self.assertTrue(
            controller.should_pass_through(
                {"type": "mouse_press", "button": "left", "control": True, "cursor": (200.0, 150.0)}
            )
        )
        self.assertTrue(
            controller.should_pass_through(
                {"type": "mouse_release", "button": "left", "cursor": (200.0, 150.0)}
            )
        )
        self.assertTrue(
            controller.should_pass_through(
                {"type": "mouse_press", "button": "left", "cursor": (590.0, 150.0)}
            )
        )
        self.assertTrue(
            controller.should_pass_through(
                {"type": "mouse_release", "button": "left", "cursor": (590.0, 150.0)}
            )
        )

        # Surface invalidation during capture reacquires new_surface
        expected_tx = FakeTransform()

        def fake_capture(_ctx, surf, _recs, _snaps):
            surf._deleted = True
            return expected_tx

        with mock.patch(
            "mobu_tools_manager.fcurves.grab_brush._valid_widget",
            side_effect=lambda w: w is not None and not getattr(w, "_deleted", False),
        ), mock.patch(
            "mobu_tools_manager.fcurves.grab_brush.find_visible_fcurve_surface",
            return_value=new_surface,
        ), mock.patch(
            "mobu_tools_manager.fcurves.grab_brush.FCurveViewTransform.capture",
            side_effect=fake_capture,
        ):
            controller._ensure_transform(force=True)

        self.assertIs(controller.transform, expected_tx)
        self.assertIs(controller.surface, new_surface)
        self.assertIn(("rebind", new_surface), releases)

    def test_grab_brush_bisect_pruning_camera_sync_and_eval_throttle(self):
        # 1. Verify bisect pruning matches full scan on dense 1500-key curve
        dense_keys = tuple(
            (i, i * 10, 0.0, False) for i in range(1500)
        )
        dense_times = tuple(k[1] for k in dense_keys)
        tx = FakeTransform(x_scale=0.1, y_scale=1.0)
        tx.local_x_to_time = lambda lx: float(lx) / 0.1
        w_full, hl_full = capture_grab_weights(
            dense_keys, tx, (500.0, 150.0), 40.0, 1.0, lock_selected=False
        )
        w_pruned, hl_pruned = capture_grab_weights(
            dense_keys,
            tx,
            (500.0, 150.0),
            40.0,
            1.0,
            lock_selected=False,
            key_times=dense_times,
        )
        self.assertEqual(w_full, w_pruned)
        self.assertEqual(hl_full, hl_pruned)
        self.assertIn(500, w_pruned)

        # 2. Verify cache invalidation, Auto-Snap, C hotkey, MMB highlight hide, and throttled eval
        states = [
            KeyState(100, 0.0, False),
            KeyState(120, 0.0, False),
            KeyState(140, 0.0, False),
        ]
        curve = FakeCurve(states)
        prop = types.SimpleNamespace(
            Name="Tx",
            GetAnimationNode=lambda: types.SimpleNamespace(Nodes=(), FCurve=curve),
            GetSubMemberCount=lambda: 1,
        )
        overlay = FakeOverlay()
        eval_calls = []
        frame_calls = []
        invalidations = []
        ctx = _make_context(prop, overlay=overlay, eval_calls=eval_calls)
        ctx.fcurves_settings["brush_camera_sync"] = "auto"
        ctx.fcurves.frame_editor = lambda sel=False: frame_calls.append(bool(sel)) or True
        ctx.graph_transforms.invalidate_surface = lambda s: invalidations.append(s)

        surface = _make_surface()
        surface.update = lambda: None
        desync_tx = FakeTransform(x_scale=1.0, y_scale=1.0)
        desync_tx.sdk_time_span = (0, 600)
        desync_tx.is_synced = False
        desync_tx.snapshot_digest = 222

        controller = FCurveGrabBrushController(ctx, surface)
        with mock.patch(
            "mobu_tools_manager.fcurves.grab_brush._valid_widget",
            return_value=True,
        ), mock.patch(
            "mobu_tools_manager.fcurves.grab_brush.FCurveViewTransform.capture",
            return_value=desync_tx,
        ), mock.patch(
            "mobu_tools_manager.fcurves.grab_brush._make_fb_time",
            side_effect=FakeTime,
        ):
            self.assertTrue(controller.start())
            self.assertEqual(1, len(invalidations))
            self.assertEqual([False], frame_calls)

            controller.handle_input(
                {"type": "key_press", "key": "C", "auto_repeat": False, "shift": False}
            )
            self.assertEqual([False, False], frame_calls)

            desync_tx.is_synced = True
            self.assertTrue(
                controller.should_pass_through({"type": "mouse_press", "button": "middle"})
            )
            self.assertEqual((), overlay.statuses[-1]["highlight_points"])

            with mock.patch(
                "mobu_tools_manager.fcurves.grab_brush.time.perf_counter",
                side_effect=[5.000, 5.010],
            ):
                controller.handle_input(
                    {"type": "mouse_press", "button": "left", "cursor": (120.0, 150.0), "shift": False}
                )
                controller.handle_input(
                    {"type": "mouse_move", "cursor": (120.0, 130.0), "shift": False}
                )
                controller.handle_input(
                    {"type": "mouse_move", "cursor": (120.0, 120.0), "shift": False}
                )
                # Second move within 33ms deferred eval until release
                self.assertEqual(1, len(eval_calls))
            controller.handle_input(
                {"type": "mouse_release", "button": "left", "cursor": (120.0, 120.0), "shift": False}
            )
            self.assertEqual(2, len(eval_calls))
            controller.stop()


if __name__ == "__main__":
    unittest.main()
