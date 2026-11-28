import types
import unittest

from mobu_tools_manager.fcurves.discovery import CurveRecord
from mobu_tools_manager.fcurves.feather import (
    FeatherService,
    build_feather_plans,
)
from mobu_tools_manager.fcurves.feather_interaction import FCurveFeatherStrategy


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
        self.tangent_break = False
        self.weight_mode = "none"
        self.left_derivative = 0.0
        self.right_derivative = 0.0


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

    def __iter__(self):
        return iter(KeyProxy(s) for s in self.states)

    def __getitem__(self, index):
        return KeyProxy(self.states[index])


class FakeCurve(object):
    def __init__(self, states):
        self.Keys = KeyCollection(states)
        self.begin_count = 0
        self.end_count = 0

    def EditBegin(self):
        self.begin_count += 1

    def EditEnd(self):
        self.end_count += 1

    def KeyGetTime(self, index):
        return FakeTime(self.Keys.states[index].time)

    def KeyGetValue(self, index):
        return self.Keys.states[index].value

    def KeySetValue(self, index, value):
        self.Keys.states[index].value = float(value)

    def KeyGetSelected(self, index):
        return self.Keys.states[index].selected

    def KeyGetTangentMode(self, index):
        return self.Keys.states[index].tangent_mode

    def KeySetTangentMode(self, index, mode):
        self.Keys.states[index].tangent_mode = mode

    def KeyGetTangentBreak(self, index):
        return self.Keys.states[index].tangent_break

    def KeySetTangentBreak(self, index, broken):
        self.Keys.states[index].tangent_break = bool(broken)

    def KeyGetTangentWeightMode(self, index):
        return self.Keys.states[index].weight_mode

    def KeySetTangentWeightMode(self, index, mode):
        self.Keys.states[index].weight_mode = mode

    def KeyGetLeftDerivative(self, index):
        return self.Keys.states[index].left_derivative

    def KeySetLeftDerivative(self, index, val):
        self.Keys.states[index].left_derivative = float(val)

    def KeyGetRightDerivative(self, index):
        return self.Keys.states[index].right_derivative

    def KeySetRightDerivative(self, index, val):
        self.Keys.states[index].right_derivative = float(val)


def _make_step_curve():
    # Frames 0..14 (100 ticks/frame):
    # Frames 0..5 at ~10.0, flat selected hold at frames 6..8 at 0.0, frames 9..14 at ~10.0.
    states = [
        KeyState(0, 10.0, False),
        KeyState(100, 10.0, False),
        KeyState(200, 10.0, False),
        KeyState(300, 10.0, False),
        KeyState(400, 10.0, False),
        KeyState(500, 10.0, False),
        KeyState(600, 0.0, True),
        KeyState(700, 0.0, True),
        KeyState(800, 0.0, True),
        KeyState(900, 10.0, False),
        KeyState(1000, 10.0, False),
        KeyState(1100, 10.0, False),
        KeyState(1200, 10.0, False),
        KeyState(1300, 10.0, False),
        KeyState(1400, 10.0, False),
    ]
    curve = FakeCurve(states)
    prop = types.SimpleNamespace(Name="TranslationY")
    return CurveRecord(prop, None, curve), states


class FeatherTests(unittest.TestCase):
    def test_feather_bridge_preserves_selected_and_outer_keys(self):
        record, states = _make_step_curve()
        plans = build_feather_plans((record,), max_window_ticks=600)
        service = FeatherService(plans)

        service.apply(strength=1.0, window_ticks=400, mode="bridge", auto_tangents=True)

        # Selected hold keys (indices 6, 7, 8) remain exactly 0.0.
        for idx in (6, 7, 8):
            self.assertAlmostEqual(0.0, states[idx].value)
            self.assertEqual("user", states[idx].tangent_mode)

        # Keys strictly outside window [600-400, 800+400] -> index 0, 1 and 13, 14 remain 10.0.
        for idx in (0, 1, 13, 14):
            self.assertAlmostEqual(10.0, states[idx].value)

        # Neighbor keys directly adjacent to selection smoothly descend toward 0.0.
        self.assertLess(states[5].value, states[4].value)
        self.assertLess(states[4].value, states[3].value)
        self.assertLess(states[3].value, states[2].value)
        self.assertLess(states[2].value, 10.0)
        self.assertGreater(states[5].value, 0.0)

        self.assertLess(states[9].value, states[10].value)
        self.assertLess(states[10].value, states[11].value)
        self.assertLess(states[11].value, states[12].value)
        self.assertLess(states[12].value, 10.0)
        self.assertEqual("auto", states[5].tangent_mode)

    def test_feather_relax_smooths_spike_without_touching_selection(self):
        states = [
            KeyState(0, 10.0, False),
            KeyState(100, 10.0, False),
            KeyState(200, 25.0, False),  # sharp spike before flat hold
            KeyState(300, 10.0, False),
            KeyState(400, 0.0, True),
            KeyState(500, 0.0, True),
            KeyState(600, 10.0, False),
        ]
        curve = FakeCurve(states)
        record = CurveRecord(types.SimpleNamespace(), None, curve)
        plans = build_feather_plans((record,), max_window_ticks=400)
        service = FeatherService(plans)

        service.apply(strength=1.0, window_ticks=300, mode="relax", auto_tangents=False)

        self.assertAlmostEqual(0.0, states[4].value)
        self.assertAlmostEqual(0.0, states[5].value)
        self.assertAlmostEqual(10.0, states[0].value)
        self.assertLess(states[2].value, 25.0)
        self.assertLess(states[3].value, 10.0)

    def test_feather_multiple_islands_isolate_each_other(self):
        states = [
            KeyState(0, 10.0, False),
            KeyState(100, 0.0, True),
            KeyState(200, 10.0, False),
            KeyState(300, 10.0, False),
            KeyState(400, 0.0, True),
            KeyState(500, 10.0, False),
        ]
        curve = FakeCurve(states)
        record = CurveRecord(types.SimpleNamespace(), None, curve)
        plans = build_feather_plans((record,), max_window_ticks=500)
        service = FeatherService(plans)

        service.apply(strength=1.0, window_ticks=300, mode="bridge", auto_tangents=False)

        self.assertAlmostEqual(0.0, states[1].value)
        self.assertAlmostEqual(0.0, states[4].value)
        self.assertLess(states[2].value, 10.0)
        self.assertLess(states[3].value, 10.0)

    def test_feather_restore_reverts_values_and_tangents(self):
        record, states = _make_step_curve()
        states[5].left_derivative = 2.5
        states[5].right_derivative = -1.5
        states[5].tangent_break = True

        plans = build_feather_plans((record,), max_window_ticks=500)
        service = FeatherService(plans)
        service.apply(strength=0.8, window_ticks=400, mode="bridge", auto_tangents=True)
        self.assertNotAlmostEqual(10.0, states[5].value)
        self.assertEqual("auto", states[5].tangent_mode)

        service.restore()
        self.assertAlmostEqual(10.0, states[5].value)
        self.assertEqual("user", states[5].tangent_mode)
        self.assertTrue(states[5].tangent_break)
        self.assertAlmostEqual(2.5, states[5].left_derivative)
        self.assertAlmostEqual(-1.5, states[5].right_derivative)

    def test_feather_strategy_preview_and_cancel_restores_curve(self):
        record, states = _make_step_curve()
        widget = types.SimpleNamespace(
            rect=lambda: types.SimpleNamespace(
                topLeft=lambda: types.SimpleNamespace(x=lambda: 0, y=lambda: 0),
                width=lambda: 600,
                height=lambda: 300,
            ),
            mapToGlobal=lambda pt: pt,
            width=lambda: 600,
            height=lambda: 300,
        )
        prop = record.property

        class FakePropAnim(object):
            def __init__(self, c):
                self._c = c
                self.Nodes = ()

            @property
            def FCurve(self):
                return self._c

        prop.GetAnimationNode = lambda: FakePropAnim(record.curve)
        prop.GetSubMemberCount = lambda: 1

        context = types.SimpleNamespace(
            fcurves_settings={
                "feather_window_frames": 4,
                "feather_mode": "bridge",
                "feather_auto_tangents": True,
            },
            animation_layer=None,
            fcurves=types.SimpleNamespace(selected_properties=lambda: (prop,)),
            player_control=types.SimpleNamespace(GetTransportFps=lambda: None),
            evaluation=types.SimpleNamespace(request_fcurve=lambda: None),
            current_ui_surface_geometry=lambda _c: (0, 0, 600, 300),
            input=types.SimpleNamespace(cursor_position=lambda: (100.0, 100.0)),
        )
        session = types.SimpleNamespace(
            context=context,
            segment_anchor=(100.0, 100.0),
            precision_active=False,
            precision_multiplier=1.0,
            numeric=types.SimpleNamespace(active=False, text="", value=lambda: None),
        )

        strategy = FCurveFeatherStrategy(context, widget)
        strategy.frame_ticks = 100
        orig_capture = strategy.capture(session)
        self.assertTrue(orig_capture)
        strategy.frame_ticks = 100

        strategy.preview(session, {"cursor": (320.0, 100.0)})
        self.assertAlmostEqual(1.0, strategy.strength)
        self.assertLess(states[5].value, 10.0)
        self.assertAlmostEqual(0.0, states[6].value)

        strategy.handle_key_press(session, {"key": "M"})
        self.assertEqual("relax", strategy.mode)
        strategy.handle_key_press(session, {"key": "M"})
        self.assertEqual("bridge", strategy.mode)
        strategy.handle_key_press(session, {"key": "M"})
        self.assertEqual("relax", strategy.mode)
        strategy.handle_key_press(session, {"key": "]"})
        self.assertEqual(5, strategy.window_frames)

        # Mouse wheel dynamically adjusts range (1 frame/notch, 5 frames with Ctrl)
        self.assertTrue(strategy.handle_wheel(session, {"wheel_delta": 120, "control": False}))
        self.assertEqual(6, strategy.window_frames)
        self.assertTrue(strategy.handle_wheel(session, {"wheel_delta": 120, "control": True}))
        self.assertEqual(11, strategy.window_frames)
        self.assertTrue(strategy.handle_wheel(session, {"wheel_delta": -240, "control": False}))
        self.assertEqual(9, strategy.window_frames)

        # Small high-res wheel deltas accumulate smoothly across events
        self.assertFalse(strategy.handle_wheel(session, {"wheel_delta": -60, "control": False}))
        self.assertEqual(9, strategy.window_frames)
        self.assertTrue(strategy.handle_wheel(session, {"wheel_delta": -60, "control": False}))
        self.assertEqual(8, strategy.window_frames)

        strategy.cancel(session)
        self.assertAlmostEqual(10.0, states[5].value)

    def test_feather_wheel_routes_through_interaction_session_and_persists_on_commit(self):
        import builtins
        from mobu_tools_manager.interactions.session import ACTIVE, InteractionSession

        record, states = _make_step_curve()
        prop = record.property

        class FakePropAnim(object):
            def __init__(self, c):
                self._c = c
                self.Nodes = ()

            @property
            def FCurve(self):
                return self._c

        prop.GetAnimationNode = lambda: FakePropAnim(record.curve)
        prop.GetSubMemberCount = lambda: 1

        widget = types.SimpleNamespace(
            rect=lambda: types.SimpleNamespace(
                topLeft=lambda: types.SimpleNamespace(x=lambda: 0, y=lambda: 0),
                width=lambda: 600,
                height=lambda: 300,
            ),
            mapToGlobal=lambda pt: pt,
            width=lambda: 600,
            height=lambda: 300,
        )
        overlay = types.SimpleNamespace(
            set_rect=lambda r: None,
            update=lambda s: None,
            show=lambda: None,
            repaint=lambda: None,
        )
        undo_tx = types.SimpleNamespace(
            add_property=lambda p: None,
            add_model_trs=lambda m: None,
            commit=lambda: None,
            cancel=lambda: None,
        )
        context = types.SimpleNamespace(
            fcurves_settings={
                "feather_window_frames": 4,
                "feather_mode": "bridge",
                "feather_auto_tangents": True,
            },
            animation_layer=None,
            fcurves=types.SimpleNamespace(selected_properties=lambda: (prop,)),
            player_control=types.SimpleNamespace(GetTransportFps=lambda: None),
            evaluation=types.SimpleNamespace(
                request=lambda: None,
                request_fcurve=lambda: None,
            ),
            current_ui_surface_geometry=lambda _c: (0, 0, 600, 300),
            policy=types.SimpleNamespace(
                precision_modifier="Shift",
                precision_multiplier=0.1,
                snap_modifier="Control",
            ),
            undo=types.SimpleNamespace(begin=lambda _l: undo_tx),
            overlays=types.SimpleNamespace(
                claim=lambda o, r: overlay,
                release=lambda o: None,
                claim_cursor=lambda o, s, st=None: False,
                release_cursor=lambda o: None,
            ),
            input=types.SimpleNamespace(
                cursor_position=lambda: (100.0, 100.0),
                claim=lambda o, cb, cancel, s: None,
                release=lambda o: None,
                is_key_down=lambda k: False,
                mouse_button_down=lambda b: False,
            ),
            retire_legacy_precision_services=lambda: (),
            restore_editor_focus=lambda s, w=None: None,
        )
        manager = types.SimpleNamespace(
            finish_session=lambda s, c: None,
            _session_closed=lambda s: None,
        )
        strategy = FCurveFeatherStrategy(context, widget)
        session = InteractionSession(
            manager,
            "fcurves.feather_neighbors",
            strategy,
            context,
            {"surface": widget, "activate_immediately": True, "launch_cursor": (100.0, 100.0)},
        )
        self.assertTrue(session.handles_wheel)
        self.assertTrue(session.start())
        self.assertEqual(ACTIVE, session.state)
        strategy.frame_ticks = 100

        session.handle_input({"type": "mouse_move", "cursor": (320.0, 100.0)})
        session.handle_input({"type": "wheel", "wheel_delta": 240, "control": False, "cursor": (320.0, 100.0)})
        self.assertEqual(6, strategy.window_frames)

        persisted = []
        old_mgr = getattr(builtins, "_motionbuilder_tools_manager", None)
        builtins._motionbuilder_tools_manager = types.SimpleNamespace(
            update_fcurves_settings=lambda vals: persisted.append(vals)
        )
        try:
            session.commit()
        finally:
            if old_mgr is None:
                delattr(builtins, "_motionbuilder_tools_manager")
            else:
                builtins._motionbuilder_tools_manager = old_mgr
        self.assertEqual([{"feather_window_frames": 6}], persisted)


if __name__ == "__main__":
    unittest.main()
