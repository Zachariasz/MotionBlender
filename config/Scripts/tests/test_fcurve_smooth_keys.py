import math
import sys
import types
import unittest
from unittest import mock

from mobu_tools_manager.features import fcurve_smooth_keys
from mobu_tools_manager.fcurves.discovery import CurveRecord
from mobu_tools_manager.fcurves.smooth_keys import (
    SmoothKeysMutationService,
    compute_span_values,
    eligible_smooth_groups,
    solve_endpoint_diffusion,
)
from mobu_tools_manager.fcurves.smooth_keys_interaction import (
    FCurveSmoothKeysStrategy,
    HALF_SWEEP_PIXELS,
    SHARPEN_ACCENT_COLOR,
    SMOOTH_ACCENT_COLOR,
)
from mobu_tools_manager.interactions.cursor_overlay import (
    CURSOR_STYLE_BY_OPERATION,
)
from mobu_tools_manager.interactions.policy import InteractionPolicy
from mobu_tools_manager.interactions.session import CLOSED, InteractionManager


class _FakeTime(object):
    def __init__(self, ticks):
        self.ticks = int(ticks)

    def Get(self):
        return self.ticks


class _FakeInterpolation(object):
    kFBInterpolationCubic = "cubic"
    kFBInterpolationLinear = "linear"
    kFBInterpolationConstant = "constant"


class _FakeTangentMode(object):
    kFBTangentModeAuto = "auto"
    kFBTangentModeTCB = "tcb"
    kFBTangentModeUser = "user"
    kFBTangentModeBreak = "break"
    kFBTangentModeClampProgressive = "clamp_progressive"


class _FakeTangentWeightMode(object):
    kFBTangentWeightModeNone = "none"
    kFBTangentWeightModeRight = "right"
    kFBTangentWeightModeNextLeft = "next_left"
    kFBTangentWeightModeBoth = "both"


class _KeyState(object):
    def __init__(
        self,
        time,
        value,
        selected=False,
        left_deriv=0.0,
        right_deriv=0.0,
        tangent_mode=_FakeTangentMode.kFBTangentModeUser,
        tangent_break=False,
        interpolation=_FakeInterpolation.kFBInterpolationCubic,
        left_weight=0.3333,
        right_weight=0.3333,
        weight_mode=_FakeTangentWeightMode.kFBTangentWeightModeNone,
        tcb=(0.0, 0.0, 0.0),
    ):
        self.time = int(time)
        self.value = float(value)
        self.selected = bool(selected)
        self.left_deriv = float(left_deriv)
        self.right_deriv = float(right_deriv)
        self.tangent_mode = tangent_mode
        self.tangent_break = bool(tangent_break)
        self.interpolation = interpolation
        self.left_weight = float(left_weight)
        self.right_weight = float(right_weight)
        self.weight_mode = weight_mode
        self.tcb = list(tcb)


class _KeyProxy(object):
    def __init__(self, state):
        self.state = state

    @property
    def Time(self):
        return _FakeTime(self.state.time)

    @property
    def Value(self):
        return self.state.value

    @Value.setter
    def Value(self, value):
        self.state.value = float(value)

    @property
    def Selected(self):
        return self.state.selected

    @Selected.setter
    def Selected(self, value):
        self.state.selected = bool(value)

    @property
    def Interpolation(self):
        return self.state.interpolation


class _FakeCurve(object):
    def __init__(self, states):
        self._states = list(states)
        self.begin_count = 0
        self.end_count = 0
        self.clear_selection_on_edit = False

    @property
    def Keys(self):
        return [_KeyProxy(state) for state in self._states]

    def EditBegin(self):
        self.begin_count += 1

    def EditEnd(self):
        self.end_count += 1
        if self.clear_selection_on_edit:
            for state in self._states:
                state.selected = False

    def KeyGetTime(self, index):
        return _FakeTime(self._states[index].time)

    def KeyGetSelected(self, index):
        return self._states[index].selected

    def KeySetSelected(self, index, value):
        self._states[index].selected = bool(value)

    def KeyGetValue(self, index):
        return self._states[index].value

    def KeySetValue(self, index, value):
        self._states[index].value = float(value)

    def KeyGetInterpolation(self, index):
        return self._states[index].interpolation

    def KeyGetTangentMode(self, index):
        return self._states[index].tangent_mode

    def KeySetTangentMode(self, index, mode):
        self._states[index].tangent_mode = mode

    def KeyGetTangentBreak(self, index):
        return self._states[index].tangent_break

    def KeySetTangentBreak(self, index, value):
        self._states[index].tangent_break = bool(value)

    def KeyGetTangentWeightMode(self, index):
        return self._states[index].weight_mode

    def KeySetTangentWeightMode(self, index, mode):
        self._states[index].weight_mode = mode

    def KeyGetLeftDerivative(self, index):
        return self._states[index].left_deriv

    def KeySetLeftDerivative(self, index, value):
        self._states[index].left_deriv = float(value)
        if not self._states[index].tangent_break:
            self._states[index].right_deriv = float(value)

    def KeyGetRightDerivative(self, index):
        return self._states[index].right_deriv

    def KeySetRightDerivative(self, index, value):
        self._states[index].right_deriv = float(value)
        if not self._states[index].tangent_break:
            self._states[index].left_deriv = float(value)

    def KeyGetLeftTangentWeight(self, index):
        return self._states[index].left_weight

    def KeyGetRightTangentWeight(self, index):
        return self._states[index].right_weight

    def KeyGetTCBTension(self, index):
        return self._states[index].tcb[0]

    def KeySetTCBTension(self, index, value):
        self._states[index].tcb[0] = float(value)

    def KeyGetTCBContinuity(self, index):
        return self._states[index].tcb[1]

    def KeySetTCBContinuity(self, index, value):
        self._states[index].tcb[1] = float(value)

    def KeyGetTCBBias(self, index):
        return self._states[index].tcb[2]

    def KeySetTCBBias(self, index, value):
        self._states[index].tcb[2] = float(value)


class _FakeProperty(object):
    def __init__(self, name, nodes_and_focus):
        self.Name = name
        self._nodes_and_focus = list(nodes_and_focus)

    def GetSubMemberCount(self):
        return len(self._nodes_and_focus)

    def IsFocusedChild(self, index):
        return bool(self._nodes_and_focus[index][1])

    def GetAnimationNode(self):
        if len(self._nodes_and_focus) == 1:
            return self._nodes_and_focus[0][0]
        return type(
            "RootNode",
            (),
            {"Nodes": [node for node, _focused in self._nodes_and_focus]},
        )()


class _FakeAnimNode(object):
    def __init__(self, curve):
        self.FCurve = curve
        self.Nodes = ()

    def GetFCurve(self, _layer):
        return self.FCurve


class _FakeRect(object):
    def __init__(self, x, y, width, height):
        self._x = int(x)
        self._y = int(y)
        self._w = int(width)
        self._h = int(height)

    def topLeft(self):
        return type("Pt", (), {"x": lambda s: self._x, "y": lambda s: self._y})()

    def width(self):
        return self._w

    def height(self):
        return self._h


class _FakeWidget(object):
    def __init__(self, x=100, y=200, width=800, height=400):
        self._x = x
        self._y = y
        self._w = width
        self._h = height
        self.update_count = 0

    def rect(self):
        return _FakeRect(0, 0, self._w, self._h)

    def mapToGlobal(self, pt):
        return type(
            "Pt",
            (),
            {
                "x": lambda s: self._x + pt.x(),
                "y": lambda s: self._y + pt.y(),
            },
        )()

    def update(self):
        self.update_count += 1


class _FakeUndoTransaction(object):
    def __init__(self, label):
        self.label = label
        self.properties = []
        self.models = []
        self.committed = False
        self.cancelled = False
        self.closed = False

    def add_property(self, prop):
        self.properties.append(prop)

    def add_model_trs(self, model):
        self.models.append(model)

    def commit(self):
        self.committed = True
        self.closed = True

    def cancel(self):
        self.cancelled = True
        self.closed = True


class _FakeUndoHelper(object):
    def __init__(self):
        self.transactions = []

    def begin(self, label):
        tx = _FakeUndoTransaction(label)
        self.transactions.append(tx)
        return tx


class _FakeInput(object):
    def __init__(self, cursor=(500.0, 300.0)):
        self.cursor = tuple(cursor)
        self.owner = None
        self.callback = None
        self.cancel_callback = None
        self.surface = None
        self.terminal_guards = []

    def cursor_position(self):
        return self.cursor

    def claim(self, owner, callback, cancel_callback, surface=None):
        self.owner = owner
        self.callback = callback
        self.cancel_callback = cancel_callback
        self.surface = surface

    def release(self, owner):
        if self.owner is owner:
            self.owner = None
            self.callback = None
            self.cancel_callback = None
            self.surface = None

    def arm_terminal_guard(self, button):
        self.terminal_guards.append(button)

    def is_key_down(self, _key):
        return False

    def mouse_button_down(self, _button):
        return False


class _FakeOverlay(object):
    def __init__(self):
        self.rect = None
        self.status = {}
        self.visible = False
        self.updates = []

    def set_rect(self, rect):
        self.rect = tuple(rect)

    def update(self, status):
        self.status = dict(status)
        self.updates.append(dict(status))

    def show(self):
        self.visible = True

    def repaint(self):
        pass

    def clear_status(self):
        self.status = {}

    def hide(self):
        self.visible = False


class _FakeOverlays(object):
    def __init__(self):
        self.overlay = _FakeOverlay()
        self.owner = None
        self.cursor_owner = None
        self.cursor_styles = []
        self.cursor_released_count = 0

    def claim(self, owner, rect):
        self.owner = owner
        self.overlay.set_rect(rect)
        return self.overlay

    def release(self, owner):
        if self.owner is owner:
            self.overlay.hide()
            self.owner = None

    def claim_cursor(self, owner, surface=None, style=None):
        self.cursor_owner = owner
        self.cursor_styles.append(style)
        return True

    def ensure_cursor(self, _owner, _surface=None):
        return True

    def release_cursor(self, owner):
        if self.cursor_owner is owner:
            self.cursor_owner = None
            self.cursor_released_count += 1
            return True
        return False


class _FakeEvaluation(object):
    def __init__(self):
        self.fcurve_requests = 0
        self.general_requests = 0

    def request_fcurve(self):
        self.fcurve_requests += 1

    def request(self):
        self.general_requests += 1


class _FakeContext(object):
    def __init__(
        self,
        properties,
        widget=None,
        hovered="fcurve",
        cursor=(500.0, 300.0),
        settings=None,
    ):
        self.animation_layer = 0
        self.policy = InteractionPolicy()
        self.input = _FakeInput(cursor=cursor)
        self.overlays = _FakeOverlays()
        self.evaluation = _FakeEvaluation()
        self.undo = _FakeUndoHelper()
        self.widget = widget if widget is not None else _FakeWidget()
        self.fcurves_settings = dict(settings or {})
        self.status_messages = []
        self.restored_focus = []
        self.application = type(
            "App",
            (),
            {"UpdateStatusBar": lambda _s, msg: self.status_messages.append(msg)},
        )()
        self.fcurves = type(
            "FCurves",
            (),
            {"selected_properties": lambda _s: tuple(properties)},
        )()
        self.ui_context = {
            "hovered": hovered,
            "surface": self.widget if hovered == "fcurve" else None,
            "hovered_widget": self.widget if hovered == "fcurve" else None,
            "surface_generation": 1,
        }
        self.interactions = InteractionManager(self)

    def current_ui_surface_geometry(self, classification):
        if classification == "fcurve" and self.widget is not None:
            return (
                self.widget._x,
                self.widget._y,
                self.widget._w,
                self.widget._h,
            )
        return None

    def restore_editor_focus(self, surface, focus_widget):
        self.restored_focus.append((surface, focus_widget))


def _fake_pyfbsdk_module():
    module = types.ModuleType("pyfbsdk")
    module.FBTangentMode = _FakeTangentMode
    module.FBTangentWeightMode = _FakeTangentWeightMode
    module.FBInterpolation = _FakeInterpolation
    return module


def _make_record(curve, name="Lcl Translation.Y"):
    node = _FakeAnimNode(curve)
    prop = _FakeProperty(name, [(node, True)])
    return CurveRecord(prop, node, curve)


class SmoothKeysMathAndMutationTests(unittest.TestCase):
    def setUp(self):
        self._sdk_patcher = mock.patch.dict(
            sys.modules,
            {"pyfbsdk": _fake_pyfbsdk_module()},
        )
        self._sdk_patcher.start()

    def tearDown(self):
        self._sdk_patcher.stop()

    def test_compute_span_values_linear_mode_pins_endpoints_and_converges(self):
        times = [0, 100, 200, 300, 400]
        values = [0.0, 25.0, 5.0, 35.0, 40.0]
        span = (0, 1, 2, 3, 4)

        updates_full = compute_span_values(
            times, values, span, signed_factor=1.0, mode="linear"
        )
        self.assertEqual([1, 2, 3], sorted(updates_full.keys()))
        self.assertAlmostEqual(10.0, updates_full[1], places=5)
        self.assertAlmostEqual(20.0, updates_full[2], places=5)
        self.assertAlmostEqual(30.0, updates_full[3], places=5)

    def test_compute_span_values_bipolar_symmetry_and_sharpen_exaggeration(self):
        times = [0, 100, 200, 300, 400]
        values = [0.0, 22.0, 5.0, 34.0, 40.0]
        span = (0, 1, 2, 3, 4)

        for alpha in (0.25, 0.6, 1.0):
            smoothed = compute_span_values(
                times, values, span, signed_factor=alpha, mode="hermite"
            )
            sharpened = compute_span_values(
                times, values, span, signed_factor=-alpha, mode="hermite"
            )
            for idx in (1, 2, 3):
                self.assertAlmostEqual(
                    2.0 * values[idx],
                    smoothed[idx] + sharpened[idx],
                    places=6,
                )

        # At -100% linear mode, interior deviation from the chord is doubled.
        sharpened_linear = compute_span_values(
            times, values, span, signed_factor=-1.0, mode="linear"
        )
        self.assertAlmostEqual(34.0, sharpened_linear[1], places=5)
        self.assertAlmostEqual(-10.0, sharpened_linear[2], places=5)
        self.assertAlmostEqual(38.0, sharpened_linear[3], places=5)

    def test_hermite_mode_preserves_parabolic_arc_while_linear_straightens(self):
        # Smooth parabola y = 4 * u * (1 - u) * 10 from frame 0..10
        times = [i * 100 for i in range(11)]
        values = [
            40.0 * (i / 10.0) * (1.0 - (i / 10.0)) for i in range(11)
        ]
        # Select interior sub-range 1..9 so outer keys 0 and 10 provide slopes
        span = tuple(range(1, 10))

        hermite_full = compute_span_values(
            times, values, span, signed_factor=1.0, mode="hermite", edge_tension=1.0
        )
        linear_full = compute_span_values(
            times, values, span, signed_factor=1.0, mode="linear", edge_tension=1.0
        )

        # Midpoint key 5 is 10.0 on the parabola; chord at ends 1 & 9 is 3.6.
        self.assertGreater(hermite_full[5], 7.0)
        self.assertAlmostEqual(3.6, linear_full[5], places=4)

        # Tension=0.0 matches linear chord even in hermite mode.
        zero_tension = compute_span_values(
            times, values, span, signed_factor=1.0, mode="hermite", edge_tension=0.0
        )
        self.assertAlmostEqual(linear_full[5], zero_tension[5], places=5)

    def test_diffusion_solver_handles_nonuniform_time_and_attenuates_jitter(self):
        # 41 non-uniform samples on a broad arc with alternating high-frequency noise
        u_coords = []
        for i in range(41):
            t = (i / 40.0) ** 1.25
            u_coords.append(t)
        u_coords[0] = 0.0
        u_coords[-1] = 1.0

        noise = [
            0.0 if i in (0, 40) else ((-1.0) ** i) * 5.0
            for i in range(41)
        ]
        relaxed = solve_endpoint_diffusion(u_coords, noise, strength_abs=0.35)
        self.assertEqual(0.0, relaxed[0])
        self.assertEqual(0.0, relaxed[-1])
        # Maximum principle: no overshoot beyond input extrema
        self.assertLessEqual(max(abs(v) for v in relaxed), 5.0 + 1e-6)
        # High-frequency alternating noise should be strongly attenuated
        avg_abs_in = sum(abs(v) for v in noise[1:-1]) / 39.0
        avg_abs_out = sum(abs(v) for v in relaxed[1:-1]) / 39.0
        self.assertLess(avg_abs_out, avg_abs_in * 0.65)

    def test_eligible_smooth_groups_handles_islands_sparse_fallback_and_short(self):
        # Two contiguous islands (>= 3) on one curve, plus < 3 rejected curve
        curve_multi = _FakeCurve(
            [
                _KeyState(0, 0.0, selected=True),
                _KeyState(100, 5.0, selected=True),
                _KeyState(200, 10.0, selected=True),
                _KeyState(300, 15.0, selected=False),
                _KeyState(400, 20.0, selected=True),
                _KeyState(500, 25.0, selected=True),
                _KeyState(600, 30.0, selected=True),
            ]
        )
        # Sparse non-contiguous selection (>= 3 keys total, no contiguous island >= 3)
        curve_sparse = _FakeCurve(
            [
                _KeyState(0, 0.0, selected=True),
                _KeyState(100, 2.0, selected=False),
                _KeyState(200, 8.0, selected=True),
                _KeyState(300, 3.0, selected=False),
                _KeyState(400, 10.0, selected=True),
            ]
        )
        # Only 2 selected keys -> ignored
        curve_short = _FakeCurve(
            [
                _KeyState(0, 0.0, selected=True),
                _KeyState(100, 5.0, selected=False),
                _KeyState(200, 10.0, selected=True),
            ]
        )
        groups = eligible_smooth_groups(
            (
                _make_record(curve_multi, "Y1"),
                _make_record(curve_sparse, "Y2"),
                _make_record(curve_short, "Y3"),
            )
        )
        self.assertEqual(2, len(groups))
        self.assertEqual(2, len(groups[0].spans))
        self.assertEqual((0, 1, 2), groups[0].spans[0].indices)
        self.assertEqual((4, 5, 6), groups[0].spans[1].indices)
        self.assertEqual(1, len(groups[1].spans))
        self.assertEqual((0, 2, 4), groups[1].spans[0].indices)

    def test_mutation_service_pins_endpoints_respects_interpolation_and_restores_losslessly(self):
        states = [
            _KeyState(0, 0.0, selected=False, left_deriv=0.1, right_deriv=0.1),
            _KeyState(
                100,
                10.0,
                selected=True,
                left_deriv=1.2,
                right_deriv=-0.8,
                tangent_mode=_FakeTangentMode.kFBTangentModeBreak,
                tangent_break=True,
            ),
            _KeyState(
                200,
                30.0,
                selected=True,
                left_deriv=0.4,
                right_deriv=0.9,
                tangent_mode=_FakeTangentMode.kFBTangentModeBreak,
                tangent_break=True,
                tcb=(0.25, 0.5, -0.1),
            ),
            _KeyState(
                300,
                12.0,
                selected=True,
                interpolation=_FakeInterpolation.kFBInterpolationLinear,
                tangent_mode=_FakeTangentMode.kFBTangentModeUser,
                left_deriv=2.5,
                right_deriv=2.5,
            ),
            _KeyState(
                400,
                20.0,
                selected=True,
                left_deriv=-0.6,
                right_deriv=0.7,
                tangent_mode=_FakeTangentMode.kFBTangentModeUser,
            ),
            _KeyState(500, 25.0, selected=False),
        ]
        curve = _FakeCurve(states)
        curve.clear_selection_on_edit = True
        groups = eligible_smooth_groups((_make_record(curve),))
        service = SmoothKeysMutationService(groups)

        # Smooth +50% with auto_tangents=True
        self.assertTrue(service.apply(0.5, mode="linear", auto_tangents=True))
        # First & last selected keys (1 & 4) remain strictly untouched
        self.assertAlmostEqual(10.0, curve._states[1].value, places=6)
        self.assertAlmostEqual(1.2, curve._states[1].left_deriv, places=6)
        self.assertAlmostEqual(-0.8, curve._states[1].right_deriv, places=6)
        self.assertAlmostEqual(20.0, curve._states[4].value, places=6)
        self.assertAlmostEqual(-0.6, curve._states[4].left_deriv, places=6)
        self.assertAlmostEqual(0.7, curve._states[4].right_deriv, places=6)

        # Interior cubic key 2 got auto tangent; interior linear key 3 kept linear mode
        self.assertEqual(_FakeTangentMode.kFBTangentModeAuto, curve._states[2].tangent_mode)
        self.assertFalse(curve._states[2].tangent_break)
        self.assertEqual(_FakeTangentMode.kFBTangentModeUser, curve._states[3].tangent_mode)
        self.assertAlmostEqual(2.5, curve._states[3].left_deriv, places=6)

        # Selection preserved despite EditEnd clearing it
        self.assertTrue(all(curve._states[i].selected for i in (1, 2, 3, 4)))

        # Returning to 0% restores exact original values & tangents
        self.assertTrue(service.apply(0.0))
        self.assertAlmostEqual(30.0, curve._states[2].value, places=6)
        self.assertAlmostEqual(12.0, curve._states[3].value, places=6)
        self.assertEqual(_FakeTangentMode.kFBTangentModeBreak, curve._states[2].tangent_mode)
        self.assertTrue(curve._states[2].tangent_break)
        self.assertAlmostEqual(0.4, curve._states[2].left_deriv, places=6)
        self.assertAlmostEqual(0.9, curve._states[2].right_deriv, places=6)
        self.assertEqual([0.25, 0.5, -0.1], curve._states[2].tcb)


class SmoothKeysInteractionTests(unittest.TestCase):
    def setUp(self):
        self._sdk_patcher = mock.patch.dict(
            sys.modules,
            {"pyfbsdk": _fake_pyfbsdk_module()},
        )
        self._sdk_patcher.start()

    def tearDown(self):
        self._sdk_patcher.stop()

    def _build_session(self, initial_values=(0.0, 28.0, 4.0, 34.0, 40.0), settings=None):
        states = [
            _KeyState(i * 100, val, selected=True)
            for i, val in enumerate(initial_values)
        ]
        curve = _FakeCurve(states)
        prop = _FakeProperty("Lcl Translation", [(_FakeAnimNode(curve), True)])
        ctx = _FakeContext([prop], settings=settings)
        session = fcurve_smooth_keys.execute(ctx)
        return curve, prop, ctx, session

    def test_execute_requires_at_least_three_selected_keys(self):
        curve = _FakeCurve(
            [
                _KeyState(0, 0.0, selected=True),
                _KeyState(100, 10.0, selected=True),
            ]
        )
        prop = _FakeProperty("Lcl Translation", [(_FakeAnimNode(curve), True)])
        ctx = _FakeContext([prop])
        session = fcurve_smooth_keys.execute(ctx)
        self.assertIsNone(session)
        self.assertIn("at least 3 keys", ctx.status_messages[-1])

    def test_left_right_drag_bipolar_hud_modes_and_commit_undo(self):
        curve, _prop, ctx, session = self._build_session()
        self.assertIsNotNone(session)
        self.assertEqual(["slider"], ctx.overlays.cursor_styles)
        self.assertEqual("slider", CURSOR_STYLE_BY_OPERATION["smooth_keys"])

        # Switch to Linear mode via 'M'
        ctx.input.callback({"type": "key_press", "key": "M", "text": "m"})
        self.assertEqual("linear", session.strategy.mode)

        # Drag right by HALF_SWEEP_PIXELS -> +100% smooth (linear chord)
        ctx.input.callback(
            {
                "type": "mouse_move",
                "cursor": (500.0 + HALF_SWEEP_PIXELS, 300.0),
            }
        )
        self.assertAlmostEqual(1.0, session.strategy.current_factor, places=5)
        self.assertAlmostEqual(0.0, curve._states[0].value, places=5)
        self.assertAlmostEqual(10.0, curve._states[1].value, places=4)
        self.assertAlmostEqual(20.0, curve._states[2].value, places=4)
        self.assertAlmostEqual(30.0, curve._states[3].value, places=4)
        self.assertAlmostEqual(40.0, curve._states[4].value, places=5)

        hud_smooth = ctx.overlays.overlay.status["slider"]
        self.assertEqual("bipolar", hud_smooth["mode"])
        self.assertEqual("+100%", hud_smooth["percent_text"])
        self.assertEqual(SMOOTH_ACCENT_COLOR, hud_smooth["accent_color"])

        # Drag far left -> -100% sharpen
        ctx.input.callback(
            {
                "type": "mouse_move",
                "cursor": (500.0 - HALF_SWEEP_PIXELS, 300.0),
            }
        )
        self.assertAlmostEqual(-1.0, session.strategy.current_factor, places=5)
        hud_sharpen = ctx.overlays.overlay.status["slider"]
        self.assertEqual("-100%", hud_sharpen["percent_text"])
        self.assertEqual(SHARPEN_ACCENT_COLOR, hud_sharpen["accent_color"])
        # Sharpened middle key moves further from 20.0 baseline: 2*4 - 20 = -12
        self.assertAlmostEqual(-12.0, curve._states[2].value, places=4)

        # Confirm with Enter -> single committed undo transaction
        ctx.input.callback({"type": "key_press", "key": "RETURN", "text": ""})
        self.assertEqual(CLOSED, session.state)
        self.assertEqual(1, len(ctx.undo.transactions))
        self.assertTrue(ctx.undo.transactions[0].committed)
        self.assertEqual(1, ctx.overlays.cursor_released_count)

    def test_wheel_tension_shift_precision_ctrl_snap_numeric_and_cancel_restore(self):
        curve, _prop, ctx, session = self._build_session()
        orig = [s.value for s in curve._states]

        # Wheel down in Hermite mode reduces edge tension
        self.assertAlmostEqual(1.0, session.strategy.edge_tension, places=4)
        ctx.input.callback({"type": "wheel", "wheel_delta": -120, "control": False})
        self.assertAlmostEqual(0.95, session.strategy.edge_tension, places=4)

        # Toggle tangents with T
        self.assertTrue(session.strategy.auto_tangents)
        ctx.input.callback({"type": "key_press", "key": "T", "text": "t"})
        self.assertFalse(session.strategy.auto_tangents)

        # Ctrl snap + drag -> quantized to 10%
        ctx.input.callback(
            {
                "type": "mouse_move",
                "cursor": (500.0 + (HALF_SWEEP_PIXELS * 0.24), 300.0),
                "control": True,
            }
        )
        self.assertAlmostEqual(0.2, session.strategy.current_factor, places=5)

        # Shift precision slows drag
        ctx.input.callback(
            {
                "type": "mouse_move",
                "cursor": (500.0 + (HALF_SWEEP_PIXELS * 0.24), 300.0),
                "control": False,
                "shift": True,
            }
        )
        before_shift = session.strategy.current_factor
        ctx.input.callback(
            {
                "type": "mouse_move",
                "cursor": (500.0 + (HALF_SWEEP_PIXELS * 0.44), 300.0),
                "control": False,
                "shift": True,
            }
        )
        self.assertLess(abs(session.strategy.current_factor - before_shift), 0.05)

        # Signed numeric input '-50'
        for ch_key, ch_text in (("MINUS", "-"), ("5", "5"), ("0", "0")):
            ctx.input.callback({"type": "key_press", "key": ch_key, "text": ch_text})
        self.assertAlmostEqual(-0.5, session.strategy.current_factor, places=5)

        # Cancel with Esc -> restores all original values & cancels undo
        ctx.input.callback({"type": "key_press", "key": "ESCAPE", "text": ""})
        self.assertEqual(CLOSED, session.state)
        self.assertTrue(ctx.undo.transactions[0].cancelled)
        for idx, val in enumerate(orig):
            self.assertAlmostEqual(val, curve._states[idx].value, places=6)


if __name__ == "__main__":
    unittest.main()
