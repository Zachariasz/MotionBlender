import types
import unittest
from unittest import mock

from mobu_tools_manager.fcurves.brush import (
    FCurveSmoothBrushController,
    compute_brush_step_updates,
)
from mobu_tools_manager.fcurves.discovery import CurveRecord


class FakeTransform(object):
    def __init__(self, x_scale=1.0, y_scale=1.0):
        self.x_scale = float(x_scale)
        self.y_scale = float(y_scale)
        self.plot_rect = (0.0, 0.0, 600.0, 300.0)

    def key_local_point(self, time_ticks, value):
        return (float(time_ticks) * self.x_scale, 150.0 - float(value) * self.y_scale)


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

    @property
    def Value(self):
        return self.state.value

    @Value.setter
    def Value(self, val):
        self.state.value = float(val)

    @property
    def Selected(self):
        return self.state.selected


class KeyCollection(object):
    def __init__(self, states):
        self.states = states

    def __len__(self):
        return len(self.states)

    def __getitem__(self, idx):
        return KeyProxy(self.states[idx])


class FakeCurve(object):
    def __init__(self, states):
        self.Keys = KeyCollection(states)
        self.edit_begins = 0
        self.edit_ends = 0

    def EditBegin(self):
        self.edit_begins += 1

    def EditEnd(self):
        self.edit_ends += 1

    def KeyGetTime(self, index):
        return FakeTime(self.Keys.states[index].time)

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


class SmoothBrushTests(unittest.TestCase):
    def test_brush_step_respects_radius_and_lock_selected(self):
        transform = FakeTransform(x_scale=1.0, y_scale=1.0)
        # Keys at x=100, 120, 140, 160; spike at x=120 (y=150-30=120), selected key at x=140
        keys = (
            (0, 100, 0.0, False),
            (1, 120, 30.0, False),
            (2, 140, 0.0, True),
            (3, 160, 0.0, False),
        )
        # Cursor right on key 1 (120, 120) with radius 30 covers key 1 and maybe key 2 (dist ~36 > 30)
        # Use radius 40 so both key 1 and key 2 are inside reach
        updates, _highlights = compute_brush_step_updates(
            keys,
            transform,
            local_cursor=(120.0, 120.0),
            radius_px=40.0,
            strength=0.5,
            lock_selected=True,
            mode="2d",
        )
        self.assertIn(1, updates)
        self.assertNotIn(2, updates)
        self.assertAlmostEqual(15.0, updates[1])

        # With lock_selected=False, key 2 is also relaxed toward average of key 1 (30) and key 3 (0)
        updates_unlocked, _ = compute_brush_step_updates(
            keys,
            transform,
            local_cursor=(130.0, 135.0),
            radius_px=40.0,
            strength=0.5,
            lock_selected=False,
            mode="2d",
        )
        self.assertIn(2, updates_unlocked)
        self.assertGreater(updates_unlocked[2], 0.0)

    def test_brush_step_1d_time_band_ignores_vertical_distance(self):
        transform = FakeTransform(x_scale=1.0, y_scale=1.0)
        keys = (
            (0, 100, 0.0, False),
            (1, 120, 100.0, False),
            (2, 140, 0.0, False),
        )
        # Cursor far away vertically (y=0 vs key y=50), radius=15 -> 2d misses, 1d_time hits!
        updates_2d, _ = compute_brush_step_updates(
            keys,
            transform,
            local_cursor=(120.0, 0.0),
            radius_px=15.0,
            strength=0.5,
            lock_selected=True,
            mode="2d",
        )
        self.assertEqual({}, updates_2d)

        updates_1d, _ = compute_brush_step_updates(
            keys,
            transform,
            local_cursor=(120.0, 0.0),
            radius_px=15.0,
            strength=0.5,
            lock_selected=True,
            mode="1d_time",
        )
        self.assertIn(1, updates_1d)
        self.assertAlmostEqual(50.0, updates_1d[1])

    def test_brush_step_weighted_by_time_intervals(self):
        transform = FakeTransform(x_scale=1.0, y_scale=1.0)
        # Linear ramp (0,0) -> (10,10) -> (30,30); key 1 at t=10 should stay 10.0!
        keys = (
            (0, 0, 0.0, False),
            (1, 10, 10.0, False),
            (2, 30, 30.0, False),
        )
        updates, _ = compute_brush_step_updates(
            keys,
            transform,
            local_cursor=(10.0, 140.0),
            radius_px=30.0,
            strength=1.0,
            lock_selected=False,
            mode="2d",
        )
        self.assertEqual({}, updates)

    def test_brush_controller_passes_through_middle_and_commits_per_stroke(self):
        states = [
            KeyState(100, 0.0, False),
            KeyState(120, 40.0, False),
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
        claims = []
        releases = []
        eval_calls = []

        surface = types.SimpleNamespace(
            rect=lambda: types.SimpleNamespace(
                topLeft=lambda: types.SimpleNamespace(x=lambda: 0, y=lambda: 0),
                width=lambda: 600,
                height=lambda: 300,
            ),
            mapToGlobal=lambda pt: pt,
            width=lambda: 600,
            height=lambda: 300,
        )
        context = types.SimpleNamespace(
            fcurves_settings={
                "brush_radius_px": 50,
                "brush_strength": 0.5,
                "brush_lock_selected": True,
                "brush_mode": "2d",
                "feather_auto_tangents": False,
            },
            animation_layer=None,
            fcurves=types.SimpleNamespace(selected_properties=lambda: (prop,)),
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
                cursor_position=lambda: (120.0, 110.0),
                claim=lambda owner, cb, cancel, surf: claims.append("input"),
                release=lambda owner: releases.append("input"),
                mouse_button_down=lambda _btn: False,
                arm_terminal_guard=lambda btn: releases.append("guard:" + btn),
            ),
            graph_transforms=types.SimpleNamespace(
                invalidate_surface=lambda _s: None
            ),
        )
        saved_settings = []
        manager = types.SimpleNamespace(
            fcurves_settings=lambda: dict(context.fcurves_settings),
            update_fcurves_settings=lambda val: saved_settings.append(val),
        )

        controller = FCurveSmoothBrushController(context, surface, manager=manager)
        controller.transform = FakeTransform(x_scale=1.0, y_scale=1.0)
        controller._ensure_transform = lambda force=False: None
        self.assertTrue(controller.start())
        self.assertEqual(["input"], claims)

        # Middle button passes through for graph pan/zoom
        self.assertTrue(
            controller.should_pass_through({"type": "mouse_press", "button": "middle"})
        )
        self.assertTrue(controller._transform_dirty)
        self.assertFalse(
            controller.should_pass_through({"type": "mouse_press", "button": "left"})
        )

        # Stroke 1: LPM press -> release commits one undo tx and keeps brush active
        controller.handle_input(
            {"type": "mouse_press", "button": "left", "cursor": (120.0, 110.0), "shift": False}
        )
        self.assertLess(states[1].value, 40.0)
        self.assertAlmostEqual(0.0, states[2].value)
        controller.handle_input(
            {"type": "mouse_release", "button": "left", "cursor": (120.0, 110.0), "shift": False}
        )
        self.assertTrue(controller.active)
        self.assertEqual(["begin", "commit"], undo_log)
        self.assertGreaterEqual(len(eval_calls), 1)

        # Hotkey 'L' toggles lock_selected and saves setting
        controller.handle_input(
            {"type": "key_press", "key": "L", "auto_repeat": False, "shift": False}
        )
        self.assertFalse(controller.lock_selected)
        self.assertTrue(saved_settings)

        # Right click cleanly exits brush and arms context menu guard
        controller.handle_input({"type": "mouse_press", "button": "right"})
        controller.handle_input({"type": "mouse_release", "button": "right"})
        self.assertFalse(controller.active)
        self.assertFalse(controller._cursor_claimed)
        self.assertIn("guard:right", releases)
        self.assertIn("input", releases)
        self.assertIn("overlay", releases)
        self.assertNotIn("cursor", releases)

    def test_should_pass_through_allows_zoom_controls_and_modifiers(self):
        states = [KeyState(100, 0.0, False), KeyState(120, 10.0, False)]
        curve = FakeCurve(states)
        prop = types.SimpleNamespace(
            Name="Tx",
            GetAnimationNode=lambda: types.SimpleNamespace(Nodes=(), FCurve=curve),
            GetSubMemberCount=lambda: 1,
        )
        surface = types.SimpleNamespace(
            rect=lambda: types.SimpleNamespace(
                topLeft=lambda: types.SimpleNamespace(x=lambda: 100, y=lambda: 100),
                width=lambda: 300,
                height=lambda: 200,
            ),
            mapToGlobal=lambda pt: pt,
            width=lambda: 300,
            height=lambda: 200,
        )
        controller = FCurveSmoothBrushController(
            types.SimpleNamespace(
                fcurves_settings={},
                animation_layer=None,
                fcurves=types.SimpleNamespace(selected_properties=lambda: (prop,)),
                evaluation=types.SimpleNamespace(request_fcurve=lambda: None),
                undo=types.SimpleNamespace(begin=lambda _l: FakeUndoTx([])),
                overlays=types.SimpleNamespace(
                    claim=lambda o, r: FakeOverlay(),
                    release=lambda o: None,
                    claim_cursor=lambda o, s, st: True,
                    release_cursor=lambda o: None,
                ),
                input=types.SimpleNamespace(
                    cursor_position=lambda: (150.0, 150.0),
                    claim=lambda o, c, k, s: None,
                    release=lambda o: None,
                    mouse_button_down=lambda _b: False,
                ),
                graph_transforms=types.SimpleNamespace(invalidate_surface=lambda _s: None),
            ),
            surface,
        )
        controller.active = True
        controller._overlay_rect = (100, 100, 300, 200)
        controller.transform = types.SimpleNamespace(
            plot_rect=(50.0, 4.0, 280.0, 166.0)
        )

        # Ctrl+LMB drag passes through for zoom/box-pan gestures
        self.assertTrue(
            controller.should_pass_through(
                {"type": "mouse_press", "button": "left", "control": True, "cursor": (200.0, 150.0)}
            )
        )
        self.assertTrue(
            controller.should_pass_through(
                {"type": "mouse_move", "button": "left", "cursor": (210.0, 160.0)}
            )
        )
        self.assertTrue(
            controller.should_pass_through(
                {"type": "mouse_release", "button": "left", "cursor": (210.0, 160.0)}
            )
        )

        # Click outside plot_rect (top-right Zoom icon / scrollbars) passes through
        self.assertTrue(
            controller.should_pass_through(
                {"type": "mouse_press", "button": "left", "cursor": (390.0, 120.0)}
            )
        )
        self.assertTrue(
            controller.should_pass_through(
                {"type": "mouse_release", "button": "left", "cursor": (390.0, 120.0)}
            )
        )

        # Inside plot_rect unmodified LMB stays claimed by Smooth Brush
        self.assertFalse(
            controller.should_pass_through(
                {"type": "mouse_press", "button": "left", "cursor": (220.0, 150.0)}
            )
        )

    def test_ensure_transform_reacquires_surface_when_capture_invalidates_widget(self):
        states = [KeyState(100, 0.0, False), KeyState(120, 10.0, False)]
        curve = FakeCurve(states)
        prop = types.SimpleNamespace(
            Name="Tx",
            GetAnimationNode=lambda: types.SimpleNamespace(Nodes=(), FCurve=curve),
            GetSubMemberCount=lambda: 1,
        )

        def _make_surface():
            return types.SimpleNamespace(
                _deleted=False,
                rect=lambda: types.SimpleNamespace(
                    topLeft=lambda: types.SimpleNamespace(x=lambda: 10, y=lambda: 20),
                    width=lambda: 400,
                    height=lambda: 300,
                ),
                mapToGlobal=lambda pt: pt,
                width=lambda: 400,
                height=lambda: 300,
            )

        old_surface = _make_surface()
        new_surface = _make_surface()
        stored = {}
        rebound = []
        overlay = FakeOverlay()
        context = types.SimpleNamespace(
            fcurves_settings={},
            animation_layer=None,
            fcurves=types.SimpleNamespace(selected_properties=lambda: (prop,)),
            evaluation=types.SimpleNamespace(request_fcurve=lambda: None),
            undo=types.SimpleNamespace(begin=lambda _l: FakeUndoTx([])),
            overlays=types.SimpleNamespace(),
            input=types.SimpleNamespace(
                rebind_surface=lambda owner, surf: rebound.append((owner, surf))
            ),
            graph_transforms=types.SimpleNamespace(
                invalidate_surface=lambda _s: None,
                put=lambda surf, tx: stored.__setitem__(id(surf), tx),
            ),
        )
        controller = FCurveSmoothBrushController(context, old_surface)
        controller._overlay = overlay
        controller.records = ()
        expected_tx = FakeTransform(x_scale=1.0, y_scale=1.0)

        def fake_capture(_ctx, surf, _recs, _snaps):
            surf._deleted = True
            return expected_tx

        with mock.patch(
            "mobu_tools_manager.fcurves.brush._valid_widget",
            side_effect=lambda w: w is not None and not getattr(w, "_deleted", False),
        ), mock.patch(
            "mobu_tools_manager.fcurves.brush.find_visible_fcurve_surface",
            return_value=new_surface,
        ), mock.patch(
            "mobu_tools_manager.fcurves.brush.FCurveViewTransform.capture",
            side_effect=fake_capture,
        ):
            controller._ensure_transform(force=True)

        self.assertIs(controller.transform, expected_tx)
        self.assertIs(controller.surface, new_surface)
        self.assertEqual([(controller, new_surface)], rebound)
        self.assertIs(stored.get(id(new_surface)), expected_tx)

    def test_pass_through_allows_frame_keys_and_recaptures_on_span_change(self):
        states = [KeyState(100, 0.0, False), KeyState(200, 10.0, False)]
        curve = FakeCurve(states)
        prop = types.SimpleNamespace(
            Name="Tx",
            GetAnimationNode=lambda: types.SimpleNamespace(Nodes=(), FCurve=curve),
            GetSubMemberCount=lambda: 1,
        )
        surface = types.SimpleNamespace(
            rect=lambda: types.SimpleNamespace(
                topLeft=lambda: types.SimpleNamespace(x=lambda: 0, y=lambda: 0),
                width=lambda: 400,
                height=lambda: 300,
            ),
            mapToGlobal=lambda pt: pt,
            width=lambda: 400,
            height=lambda: 300,
        )
        current_span = [0, 500]
        fake_span = types.SimpleNamespace(
            GetStart=lambda: types.SimpleNamespace(Get=lambda: current_span[0]),
            GetStop=lambda: types.SimpleNamespace(Get=lambda: current_span[1]),
        )
        captures = []
        context = types.SimpleNamespace(
            fcurves_settings={},
            animation_layer=None,
            fcurves=types.SimpleNamespace(
                selected_properties=lambda: (prop,),
                displayed_time_span=lambda _s=None: fake_span,
            ),
            evaluation=types.SimpleNamespace(request_fcurve=lambda: None),
            undo=types.SimpleNamespace(begin=lambda _l: FakeUndoTx([])),
            overlays=types.SimpleNamespace(),
            input=types.SimpleNamespace(mouse_button_down=lambda _b: False),
            graph_transforms=types.SimpleNamespace(
                invalidate_surface=lambda _s: None,
                put=lambda _s, _t: None,
            ),
        )
        controller = FCurveSmoothBrushController(context, surface)
        controller.active = True
        controller.records = ()
        controller.transform = types.SimpleNamespace(
            plot_rect=(50.0, 4.0, 380.0, 260.0),
            time_span=(0, 500),
        )

        # Unmodified F / A / Space pass through so user can frame or play while brush is active
        self.assertTrue(
            controller.should_pass_through({"type": "key_press", "key": "F", "shift": False, "control": False, "alt": False})
        )
        self.assertTrue(
            controller.should_pass_through({"type": "key_press", "key": "A", "shift": False, "control": False, "alt": False})
        )
        self.assertTrue(
            controller.should_pass_through({"type": "key_press", "key": " ", "shift": False, "control": False, "alt": False})
        )
        self.assertTrue(
            controller.should_pass_through({"type": "key_release", "key": " ", "shift": False, "control": False, "alt": False})
        )

        # Even if _transform_dirty were cleared, span change triggers recapture
        controller._transform_dirty = False
        current_span[0], current_span[1] = 100, 250
        new_tx = types.SimpleNamespace(
            plot_rect=(50.0, 4.0, 380.0, 260.0),
            time_span=(100, 250),
        )
        with mock.patch(
            "mobu_tools_manager.fcurves.brush._valid_widget",
            return_value=True,
        ), mock.patch(
            "mobu_tools_manager.fcurves.brush.FCurveViewTransform.capture",
            side_effect=lambda *_a: captures.append(True) or new_tx,
        ):
            controller._ensure_transform(force=False)

        self.assertEqual([True], captures)
        self.assertIs(controller.transform, new_tx)

    def test_start_invalidates_cache_and_stroke_does_not_recapture_on_ocr_sdk_diff(self):
        states = [
            KeyState(100, 0.0, False),
            KeyState(120, 40.0, False),
            KeyState(140, 0.0, False),
        ]
        curve = FakeCurve(states)
        prop = types.SimpleNamespace(
            Name="Tx",
            GetAnimationNode=lambda: types.SimpleNamespace(Nodes=(), FCurve=curve),
            GetSubMemberCount=lambda: 1,
        )
        overlay = FakeOverlay()
        invalidations = []
        captures = []
        eval_calls = []

        surface = types.SimpleNamespace(
            rect=lambda: types.SimpleNamespace(
                topLeft=lambda: types.SimpleNamespace(x=lambda: 0, y=lambda: 0),
                width=lambda: 600,
                height=lambda: 300,
            ),
            mapToGlobal=lambda pt: pt,
            width=lambda: 600,
            height=lambda: 300,
            update=lambda: None,
        )
        context = types.SimpleNamespace(
            fcurves_settings={
                "brush_radius_px": 50,
                "brush_strength": 0.5,
                "brush_lock_selected": True,
                "brush_mode": "2d",
                "brush_camera_sync": "auto",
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
            undo=types.SimpleNamespace(begin=lambda _label: FakeUndoTx([])),
            overlays=types.SimpleNamespace(
                claim=lambda owner, rect: overlay,
                release=lambda owner: None,
                claim_cursor=lambda owner, surf, style: True,
                release_cursor=lambda owner: None,
            ),
            input=types.SimpleNamespace(
                cursor_position=lambda: (120.0, 110.0),
                claim=lambda owner, cb, cancel, surf: None,
                release=lambda owner: None,
                mouse_button_down=lambda _btn: False,
                arm_terminal_guard=lambda _btn: None,
            ),
            graph_transforms=types.SimpleNamespace(
                invalidate_surface=lambda s: invalidations.append(s),
                put=lambda _s, _t: None,
            ),
        )

        # Simulate OCR time_span differing slightly from SDK time_span (0, 600)
        tx = FakeTransform(x_scale=1.0, y_scale=1.0)
        tx.sdk_time_span = (0, 600)
        tx.time_span = (2, 602)
        tx.is_synced = True
        tx.local_x_to_time = lambda lx: float(lx)

        controller = FCurveSmoothBrushController(context, surface)
        with mock.patch(
            "mobu_tools_manager.fcurves.brush._valid_widget",
            return_value=True,
        ), mock.patch(
            "mobu_tools_manager.fcurves.brush.FCurveViewTransform.capture",
            side_effect=lambda *_a: captures.append(True) or tx,
        ):
            self.assertTrue(controller.start())
            self.assertEqual(1, len(invalidations))
            self.assertEqual(1, len(captures))

            # Pressing LMB and dragging repeatedly must NOT recapture while SDK span is unchanged
            controller.handle_input(
                {"type": "mouse_press", "button": "left", "cursor": (120.0, 110.0), "shift": False}
            )
            with mock.patch(
                "mobu_tools_manager.fcurves.brush.time.perf_counter",
                side_effect=[1.0, 1.02, 1.04, 1.06],
            ):
                for x in (122.0, 124.0, 126.0):
                    controller.handle_input(
                        {"type": "mouse_move", "cursor": (x, 110.0), "shift": False}
                    )
            controller.handle_input(
                {"type": "mouse_release", "button": "left", "cursor": (126.0, 110.0), "shift": False}
            )
            self.assertEqual(1, len(captures))
            controller.stop()

    def test_bisect_pruning_high_dpi_throttle_eval_flush_and_camera_sync(self):
        # 1. Verify bisect pruning matches full scan on a dense 2000-key curve
        dense_keys = tuple(
            (i, i * 10, 50.0 if i == 500 else 0.0, False)
            for i in range(2000)
        )
        dense_times = tuple(k[1] for k in dense_keys)
        tx = FakeTransform(x_scale=0.1, y_scale=1.0)
        tx.local_x_to_time = lambda lx: float(lx) / 0.1

        full_updates, full_hl = compute_brush_step_updates(
            dense_keys, tx, (500.0, 100.0), 40.0, 0.5, lock_selected=False, mode="2d"
        )
        pruned_updates, pruned_hl = compute_brush_step_updates(
            dense_keys,
            tx,
            (500.0, 100.0),
            40.0,
            0.5,
            lock_selected=False,
            mode="2d",
            key_times=dense_times,
        )
        self.assertEqual(full_updates, pruned_updates)
        self.assertEqual(full_hl, pruned_hl)
        self.assertIn(500, pruned_updates)

        # 2. Verify Auto-Snap on desync, hotkey C, MMB highlight suppression, and high-DPI throttle
        states = [
            KeyState(100, 0.0, False),
            KeyState(120, 40.0, False),
            KeyState(140, 0.0, False),
        ]
        curve = FakeCurve(states)
        prop = types.SimpleNamespace(
            Name="Tx",
            GetAnimationNode=lambda: types.SimpleNamespace(Nodes=(), FCurve=curve),
            GetSubMemberCount=lambda: 1,
        )
        overlay = FakeOverlay()
        frame_calls = []
        eval_calls = []
        tangent_calls = []
        surface = types.SimpleNamespace(
            rect=lambda: types.SimpleNamespace(
                topLeft=lambda: types.SimpleNamespace(x=lambda: 0, y=lambda: 0),
                width=lambda: 600,
                height=lambda: 300,
            ),
            mapToGlobal=lambda pt: pt,
            width=lambda: 600,
            height=lambda: 300,
            update=lambda: None,
        )
        context = types.SimpleNamespace(
            fcurves_settings={
                "brush_radius_px": 50,
                "brush_strength": 0.5,
                "brush_lock_selected": False,
                "brush_mode": "2d",
                "brush_camera_sync": "auto",
            },
            animation_layer=None,
            fcurves=types.SimpleNamespace(
                selected_properties=lambda: (prop,),
                displayed_time_span=lambda _surf: types.SimpleNamespace(
                    GetStart=lambda: FakeTime(0),
                    GetStop=lambda: FakeTime(600),
                ),
                frame_editor=lambda sel=False: frame_calls.append(bool(sel)) or True,
            ),
            evaluation=types.SimpleNamespace(
                request_fcurve=lambda: eval_calls.append("eval")
            ),
            undo=types.SimpleNamespace(begin=lambda _label: FakeUndoTx([])),
            overlays=types.SimpleNamespace(
                claim=lambda owner, rect: overlay,
                release=lambda owner: None,
                claim_cursor=lambda owner, surf, style: True,
                release_cursor=lambda owner: None,
            ),
            input=types.SimpleNamespace(
                cursor_position=lambda: (120.0, 110.0),
                claim=lambda owner, cb, cancel, surf: None,
                release=lambda owner: None,
                mouse_button_down=lambda _btn: False,
                arm_terminal_guard=lambda _btn: None,
            ),
            graph_transforms=types.SimpleNamespace(
                invalidate_surface=lambda _s: None,
                put=lambda _s, _t: None,
            ),
        )
        desync_tx = FakeTransform(x_scale=1.0, y_scale=1.0)
        desync_tx.sdk_time_span = (0, 600)
        desync_tx.is_synced = False
        desync_tx.snapshot_digest = 111

        controller = FCurveSmoothBrushController(context, surface)
        with mock.patch(
            "mobu_tools_manager.fcurves.brush._valid_widget",
            return_value=True,
        ), mock.patch(
            "mobu_tools_manager.fcurves.brush.FCurveViewTransform.capture",
            return_value=desync_tx,
        ), mock.patch.object(
            FCurveSmoothBrushController,
            "_set_auto_tangent",
            side_effect=lambda c, idx: tangent_calls.append(idx),
        ):
            self.assertTrue(controller.start())
            # Auto-Snap triggered Frame(False) because desync_tx.is_synced is False
            self.assertEqual([False], frame_calls)
            # Manual hotkey C triggers another snap
            controller.handle_input(
                {"type": "key_press", "key": "C", "auto_repeat": False, "shift": False}
            )
            self.assertEqual([False, False], frame_calls)

            # MMB navigation suppresses highlights while dragging
            desync_tx.is_synced = True
            self.assertTrue(
                controller.should_pass_through({"type": "mouse_press", "button": "middle"})
            )
            self.assertEqual((), overlay.statuses[-1]["highlight_points"])

            # LMB cancels navigation, applies stroke with high-DPI throttling & 1x auto-tangent
            with mock.patch(
                "mobu_tools_manager.fcurves.brush.time.perf_counter",
                side_effect=[10.000, 10.005, 10.020],
            ):
                controller.handle_input(
                    {"type": "mouse_press", "button": "left", "cursor": (120.0, 110.0), "shift": False}
                )
                val_after_press = states[1].value
                # Rapid 5ms move is throttled even though dist >= 2px
                controller.handle_input(
                    {"type": "mouse_move", "cursor": (125.0, 110.0), "shift": False}
                )
                self.assertAlmostEqual(val_after_press, states[1].value)
                # 20ms later with >=2px motion passes step throttle, still within 33ms eval throttle
                controller.handle_input(
                    {"type": "mouse_move", "cursor": (123.0, 110.0), "shift": False}
                )
                self.assertLess(states[1].value, val_after_press)
                self.assertEqual(1, len(eval_calls))
                # Auto-tangent was deduplicated to 1 call for key index 1 in this stroke
                self.assertEqual([1], tangent_calls)

            # Release flushes deferred evaluation
            controller.handle_input(
                {"type": "mouse_release", "button": "left", "cursor": (123.0, 110.0), "shift": False}
            )
            self.assertEqual(2, len(eval_calls))
            controller.stop()


if __name__ == "__main__":
    unittest.main()
