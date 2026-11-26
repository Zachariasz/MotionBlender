import types
import unittest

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
        self.assertIn("guard:right", releases)
        self.assertIn("input", releases)
        self.assertIn("overlay", releases)
        self.assertIn("cursor", releases)


if __name__ == "__main__":
    unittest.main()
