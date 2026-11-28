import sys
import types
import unittest
from unittest import mock

from mobu_tools_manager.fcurves.discovery import CurveRecord
from mobu_tools_manager.fcurves.flatten import (
    FCurveFlattenStrategy,
    FlattenMutationService,
    HALF_SWEEP_PIXELS,
    eligible_curve_groups,
)
from mobu_tools_manager.features import fcurve_flatten
from mobu_tools_manager.interactions.cursor_overlay import (
    CURSOR_STYLE_BY_OPERATION,
    InteractionOverlay,
)
from mobu_tools_manager.interactions.policy import InteractionPolicy
from mobu_tools_manager.interactions.session import CLOSED, InteractionManager
from mobu_tools_manager.runtime import InputRouter, OverlayCoordinator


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
        self.time_writes = 0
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

    def KeyGetSelected(self, index):
        return self._states[index].selected

    def KeySetSelected(self, index, value):
        self._states[index].selected = bool(value)

    def KeyGetValue(self, index):
        return self._states[index].value

    def KeySetValue(self, index, value):
        self._states[index].value = float(value)

    def KeySetTime(self, index, time_val):
        self.time_writes += 1
        self._states[index].time = int(time_val.Get())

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
        self.fcurve_flatten_launcher = None
        self.terminal_guards = []
        self._queue = []
        self._drain_scheduled = False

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

    def configure_fcurve_flatten_launcher(self, callback):
        self.fcurve_flatten_launcher = callback

    def clear_fcurve_flatten_launcher(self, callback=None):
        if callback is None or self.fcurve_flatten_launcher is callback:
            self.fcurve_flatten_launcher = None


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

    def finish_cursor_release(self, _surface=None):
        pass


class _FakeEvaluation(object):
    def __init__(self):
        self.fcurve_requests = 0
        self.general_requests = 0
        self.pending = False

    def request_fcurve(self):
        self.fcurve_requests += 1

    def request(self):
        self.general_requests += 1

    def cancel_pending(self):
        self.pending = False


class _FakeContext(object):
    def __init__(self, properties, widget=None, hovered="fcurve", cursor=(500.0, 300.0)):
        self.animation_layer = 0
        self.policy = InteractionPolicy()
        self.input = _FakeInput(cursor=cursor)
        self.overlays = _FakeOverlays()
        self.evaluation = _FakeEvaluation()
        self.undo = _FakeUndoHelper()
        self.widget = widget if widget is not None else _FakeWidget()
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
            return (self.widget._x, self.widget._y, self.widget._w, self.widget._h)
        return None

    def restore_editor_focus(self, surface, focus_widget):
        self.restored_focus.append((surface, focus_widget))


def _fake_pyfbsdk_module():
    module = types.ModuleType("pyfbsdk")
    module.FBTangentMode = _FakeTangentMode
    module.FBTangentWeightMode = _FakeTangentWeightMode
    module.FBInterpolation = _FakeInterpolation
    return module


class FlattenMathAndTangentTests(unittest.TestCase):
    def setUp(self):
        self._sdk_patcher = mock.patch.dict(
            sys.modules,
            {"pyfbsdk": _fake_pyfbsdk_module()},
        )
        self._sdk_patcher.start()

    def tearDown(self):
        self._sdk_patcher.stop()

    def test_flatten_mutation_bipolar_values_and_inner_tangents_preserve_outer_handles(self):
        # Curve with unselected outer keys 0 and 4, and contiguous selected keys 1, 2, 3.
        curve = _FakeCurve(
            [
                _KeyState(0, 0.0, selected=False, left_deriv=1.0, right_deriv=1.0),
                _KeyState(
                    10,
                    10.0,
                    selected=True,
                    left_deriv=4.0,
                    right_deriv=4.0,
                    tangent_mode=_FakeTangentMode.kFBTangentModeAuto,
                    tangent_break=False,
                ),
                _KeyState(
                    20,
                    50.0,
                    selected=True,
                    left_deriv=-6.0,
                    right_deriv=8.0,
                    tangent_mode=_FakeTangentMode.kFBTangentModeBreak,
                    tangent_break=True,
                ),
                _KeyState(
                    30,
                    30.0,
                    selected=True,
                    left_deriv=2.0,
                    right_deriv=2.0,
                    tangent_mode=_FakeTangentMode.kFBTangentModeClampProgressive,
                    tangent_break=False,
                ),
                _KeyState(40, 100.0, selected=False, left_deriv=3.0, right_deriv=3.0),
            ]
        )
        curve.clear_selection_on_edit = True
        prop = _FakeProperty("Lcl Translation", [(_FakeAnimNode(curve), True)])
        records = (CurveRecord(prop, _FakeAnimNode(curve), curve),)
        groups = eligible_curve_groups(records)
        self.assertEqual(1, len(groups))

        mutation = FlattenMutationService(groups)

        # +50% -> halfway toward last selected key (30.0), inner tangents halved
        self.assertTrue(mutation.apply(0.5))
        self.assertEqual(0, curve.time_writes)
        self.assertAlmostEqual(20.0, curve._states[1].value, places=5)
        self.assertAlmostEqual(40.0, curve._states[2].value, places=5)
        self.assertAlmostEqual(30.0, curve._states[3].value, places=5)
        # First selected key (idx 1): outer left preserved (4.0), inner right halved (2.0)
        self.assertAlmostEqual(4.0, curve._states[1].left_deriv, places=5)
        self.assertAlmostEqual(2.0, curve._states[1].right_deriv, places=5)
        self.assertTrue(curve._states[1].tangent_break)
        # Middle key (idx 2): both inner handles halved
        self.assertAlmostEqual(-3.0, curve._states[2].left_deriv, places=5)
        self.assertAlmostEqual(4.0, curve._states[2].right_deriv, places=5)
        # Last selected key (idx 3): inner left halved (1.0), outer right preserved (2.0)
        self.assertAlmostEqual(1.0, curve._states[3].left_deriv, places=5)
        self.assertAlmostEqual(2.0, curve._states[3].right_deriv, places=5)
        # Selection restored after EditEnd
        self.assertEqual(
            [False, True, True, True, False],
            [s.selected for s in curve._states],
        )

        # +100% -> completely flat at last selected key (30.0), inner tangents == 0
        self.assertTrue(mutation.apply(1.0))
        self.assertAlmostEqual(30.0, curve._states[1].value, places=5)
        self.assertAlmostEqual(30.0, curve._states[2].value, places=5)
        self.assertAlmostEqual(30.0, curve._states[3].value, places=5)
        self.assertAlmostEqual(4.0, curve._states[1].left_deriv, places=5)
        self.assertAlmostEqual(0.0, curve._states[1].right_deriv, places=5)
        self.assertAlmostEqual(0.0, curve._states[2].left_deriv, places=5)
        self.assertAlmostEqual(0.0, curve._states[2].right_deriv, places=5)
        self.assertAlmostEqual(0.0, curve._states[3].left_deriv, places=5)
        self.assertAlmostEqual(2.0, curve._states[3].right_deriv, places=5)

        # -100% -> completely flat at first selected key (10.0), inner tangents == 0
        self.assertTrue(mutation.apply(-1.0))
        self.assertAlmostEqual(10.0, curve._states[1].value, places=5)
        self.assertAlmostEqual(10.0, curve._states[2].value, places=5)
        self.assertAlmostEqual(10.0, curve._states[3].value, places=5)
        self.assertAlmostEqual(4.0, curve._states[1].left_deriv, places=5)
        self.assertAlmostEqual(0.0, curve._states[1].right_deriv, places=5)
        self.assertAlmostEqual(0.0, curve._states[2].left_deriv, places=5)
        self.assertAlmostEqual(0.0, curve._states[2].right_deriv, places=5)
        self.assertAlmostEqual(0.0, curve._states[3].left_deriv, places=5)
        self.assertAlmostEqual(2.0, curve._states[3].right_deriv, places=5)

        # Return to 0% -> 100% lossless restore including original Auto/Clamp modes
        self.assertTrue(mutation.apply(0.0))
        self.assertAlmostEqual(10.0, curve._states[1].value, places=5)
        self.assertAlmostEqual(50.0, curve._states[2].value, places=5)
        self.assertAlmostEqual(30.0, curve._states[3].value, places=5)
        self.assertEqual(
            _FakeTangentMode.kFBTangentModeAuto,
            curve._states[1].tangent_mode,
        )
        self.assertFalse(curve._states[1].tangent_break)
        self.assertAlmostEqual(4.0, curve._states[1].left_deriv, places=5)
        self.assertAlmostEqual(4.0, curve._states[1].right_deriv, places=5)
        self.assertEqual(
            _FakeTangentMode.kFBTangentModeBreak,
            curve._states[2].tangent_mode,
        )
        self.assertTrue(curve._states[2].tangent_break)
        self.assertAlmostEqual(-6.0, curve._states[2].left_deriv, places=5)
        self.assertAlmostEqual(8.0, curve._states[2].right_deriv, places=5)
        self.assertEqual(
            _FakeTangentMode.kFBTangentModeClampProgressive,
            curve._states[3].tangent_mode,
        )
        self.assertFalse(curve._states[3].tangent_break)
        self.assertAlmostEqual(2.0, curve._states[3].left_deriv, places=5)
        self.assertAlmostEqual(2.0, curve._states[3].right_deriv, places=5)

    def test_flatten_mutation_disconnected_islands_preserve_each_island_outer_handles(self):
        # Selected islands: {1, 2} and {4, 5}, with unselected key 3 in between.
        curve = _FakeCurve(
            [
                _KeyState(0, 0.0, selected=False),
                _KeyState(10, 10.0, selected=True, left_deriv=5.0, right_deriv=5.0),
                _KeyState(20, 20.0, selected=True, left_deriv=6.0, right_deriv=6.0),
                _KeyState(30, 99.0, selected=False, left_deriv=7.0, right_deriv=7.0),
                _KeyState(40, 40.0, selected=True, left_deriv=8.0, right_deriv=8.0),
                _KeyState(50, 50.0, selected=True, left_deriv=9.0, right_deriv=9.0),
            ]
        )
        prop = _FakeProperty("X", [(_FakeAnimNode(curve), True)])
        groups = eligible_curve_groups((CurveRecord(prop, _FakeAnimNode(curve), curve),))
        mutation = FlattenMutationService(groups)

        mutation.apply(1.0)
        # All selected keys flatten to last selected key (50.0); unselected key 3 untouched.
        self.assertAlmostEqual(50.0, curve._states[1].value)
        self.assertAlmostEqual(50.0, curve._states[2].value)
        self.assertAlmostEqual(99.0, curve._states[3].value)
        self.assertAlmostEqual(50.0, curve._states[4].value)
        self.assertAlmostEqual(50.0, curve._states[5].value)
        # Outer handles facing unselected keys stay intact; inner handles flatten to 0.
        self.assertAlmostEqual(5.0, curve._states[1].left_deriv)
        self.assertAlmostEqual(0.0, curve._states[1].right_deriv)
        self.assertAlmostEqual(0.0, curve._states[2].left_deriv)
        self.assertAlmostEqual(6.0, curve._states[2].right_deriv)
        self.assertAlmostEqual(8.0, curve._states[4].left_deriv)
        self.assertAlmostEqual(0.0, curve._states[4].right_deriv)
        self.assertAlmostEqual(0.0, curve._states[5].left_deriv)
        self.assertAlmostEqual(9.0, curve._states[5].right_deriv)

    def test_flatten_mutation_locks_zero_slope_auto_tangent_and_skips_linear_tangents(self):
        curve = _FakeCurve(
            [
                _KeyState(
                    0,
                    10.0,
                    selected=True,
                    left_deriv=0.0,
                    right_deriv=0.0,
                    tangent_mode=_FakeTangentMode.kFBTangentModeAuto,
                ),
                _KeyState(
                    10,
                    25.0,
                    selected=True,
                    left_deriv=3.0,
                    right_deriv=3.0,
                    tangent_mode=_FakeTangentMode.kFBTangentModeAuto,
                    interpolation=_FakeInterpolation.kFBInterpolationLinear,
                ),
            ]
        )
        prop = _FakeProperty("Y", [(_FakeAnimNode(curve), True)])
        groups = eligible_curve_groups((CurveRecord(prop, _FakeAnimNode(curve), curve),))
        mutation = FlattenMutationService(groups)

        mutation.apply(1.0)
        # Cubic Auto key with 0 initial slope is explicitly locked to User 0.0
        self.assertEqual(
            _FakeTangentMode.kFBTangentModeUser,
            curve._states[0].tangent_mode,
        )
        self.assertAlmostEqual(0.0, curve._states[0].right_deriv)
        # Linear key value updates, but its tangent mode/derivatives are never touched
        self.assertAlmostEqual(25.0, curve._states[1].value)
        self.assertEqual(
            _FakeTangentMode.kFBTangentModeAuto,
            curve._states[1].tangent_mode,
        )
        self.assertAlmostEqual(3.0, curve._states[1].left_deriv)

    def test_eligible_curve_groups_handles_multiple_curves_independently_and_skips_hidden_or_single_key(self):
        curve_x = _FakeCurve(
            [
                _KeyState(0, 0.0, selected=True),
                _KeyState(10, 100.0, selected=True),
            ]
        )
        curve_y_hidden = _FakeCurve(
            [
                _KeyState(0, 5.0, selected=True),
                _KeyState(10, 50.0, selected=True),
            ]
        )
        curve_z_single = _FakeCurve(
            [
                _KeyState(0, 20.0, selected=True),
                _KeyState(10, 40.0, selected=False),
            ]
        )
        prop = _FakeProperty(
            "Lcl Translation",
            [
                (_FakeAnimNode(curve_x), True),
                (_FakeAnimNode(curve_y_hidden), False),
                (_FakeAnimNode(curve_z_single), True),
            ],
        )
        context = _FakeContext([prop])
        strategy = FCurveFlattenStrategy(context, context.widget)
        self.assertTrue(strategy.capture(None))
        self.assertEqual(1, len(strategy.groups))
        self.assertIs(curve_x, strategy.groups[0].curve)
        # Hidden Y and single-key Z are completely untouched.
        strategy.mutation.apply(1.0)
        self.assertAlmostEqual(100.0, curve_x._states[0].value)
        self.assertAlmostEqual(5.0, curve_y_hidden._states[0].value)
        self.assertAlmostEqual(20.0, curve_z_single._states[0].value)


class FlattenSessionInteractionTests(unittest.TestCase):
    def setUp(self):
        self._sdk_patcher = mock.patch.dict(
            sys.modules,
            {"pyfbsdk": _fake_pyfbsdk_module()},
        )
        self._sdk_patcher.start()

    def tearDown(self):
        self._sdk_patcher.stop()
        fcurve_flatten.stop()

    def _make_context(self, hovered="fcurve", cursor=(500.0, 300.0)):
        self.curve = _FakeCurve(
            [
                _KeyState(0, 10.0, selected=True, left_deriv=2.0, right_deriv=2.0),
                _KeyState(10, 50.0, selected=True, left_deriv=-4.0, right_deriv=4.0),
                _KeyState(20, 30.0, selected=True, left_deriv=3.0, right_deriv=3.0),
            ]
        )
        self.prop = _FakeProperty("Lcl Translation", [(_FakeAnimNode(self.curve), True)])
        return _FakeContext([self.prop], hovered=hovered, cursor=cursor)

    def test_session_starts_at_zero_slides_bipolar_ignores_initial_shift_and_supports_precision_snap_numeric_tab(self):
        context = self._make_context(cursor=(500.0, 300.0))
        service = fcurve_flatten.start(context)
        self.assertTrue(service.status()["running"])

        # Launch via Shift+V in FCurves (Shift is physically down at launch!)
        consumed = service.handle_key(
            {
                "type": "key_press",
                "key": "V",
                "shift": True,
                "control": False,
                "alt": False,
                "cursor": (500.0, 300.0),
            }
        )
        self.assertTrue(consumed)
        session = context.interactions.active
        self.assertIsNotNone(session)
        self.assertEqual("slider", context.overlays.cursor_styles[-1])
        # Starts at 0% with zero mutation on curve
        self.assertAlmostEqual(0.0, session.strategy.current_factor)
        self.assertAlmostEqual(50.0, self.curve._states[1].value)
        slider = context.overlays.overlay.status["slider"]
        self.assertEqual("0%", slider["percent_text"])
        self.assertFalse(slider["precision"])

        # Moving right while initial launch Shift is STILL held moves at full 1.0x speed
        session.handle_input(
            {
                "type": "mouse_move",
                "cursor": (500.0 + HALF_SWEEP_PIXELS * 0.5, 300.0),
                "shift": True,
                "control": False,
            }
        )
        self.assertAlmostEqual(0.5, session.strategy.current_factor, places=4)
        self.assertFalse(context.overlays.overlay.status["slider"]["precision"])
        self.assertEqual("+50%", context.overlays.overlay.status["slider"]["percent_text"])
        self.assertGreater(context.evaluation.fcurve_requests, 0)
        self.assertGreater(context.widget.update_count, 0)

        # Releasing initial Shift keeps +50% with zero jump
        session.handle_input(
            {
                "type": "key_release",
                "key": "SHIFT",
                "cursor": (500.0 + HALF_SWEEP_PIXELS * 0.5, 300.0),
                "shift": False,
                "control": False,
            }
        )
        self.assertAlmostEqual(0.5, session.strategy.current_factor, places=4)

        # Pressing Shift intentionally now activates 0.1x precision
        session.handle_input(
            {
                "type": "key_press",
                "key": "SHIFT",
                "cursor": (500.0 + HALF_SWEEP_PIXELS * 0.5, 300.0),
                "shift": True,
                "control": False,
            }
        )
        session.handle_input(
            {
                "type": "mouse_move",
                "cursor": (500.0 + HALF_SWEEP_PIXELS * 1.5, 300.0),
                "shift": True,
                "control": False,
            }
        )
        # +1.0 sweep * 0.1x precision = +0.10 -> 0.50 + 0.10 = +0.60
        self.assertAlmostEqual(0.6, session.strategy.current_factor, places=4)
        self.assertTrue(context.overlays.overlay.status["slider"]["precision"])

        # Release Shift, move left across 0% into negative territory (-43%)
        session.handle_input(
            {
                "type": "key_release",
                "key": "SHIFT",
                "cursor": (500.0 + HALF_SWEEP_PIXELS * 1.5, 300.0),
                "shift": False,
                "control": False,
            }
        )
        anchor_x = session.segment_anchor[0]
        session.handle_input(
            {
                "type": "mouse_move",
                "cursor": (anchor_x - HALF_SWEEP_PIXELS * 1.03, 300.0),
                "shift": False,
                "control": False,
            }
        )
        self.assertAlmostEqual(-0.43, session.strategy.current_factor, places=3)
        self.assertEqual(
            "Flatten \u2190 First Key",
            context.overlays.overlay.status["slider"]["title"],
        )

        # Pressing Ctrl snaps immediately to nearest 10% (-40%)
        cur_x = anchor_x - HALF_SWEEP_PIXELS * 1.03
        session.handle_input(
            {
                "type": "key_press",
                "key": "CONTROL",
                "cursor": (cur_x, 300.0),
                "shift": False,
                "control": True,
            }
        )
        self.assertAlmostEqual(-0.4, session.strategy.current_factor, places=4)
        self.assertTrue(context.overlays.overlay.status["slider"]["snap"])

        # Releasing Ctrl keeps snapped -40% as continuous base
        session.handle_input(
            {
                "type": "key_release",
                "key": "CONTROL",
                "cursor": (cur_x, 300.0),
                "shift": False,
                "control": False,
            }
        )
        self.assertAlmostEqual(-0.4, session.strategy.current_factor, places=4)

        # Tab switches between Flatten and Match Edge preserving -40% factor
        # and cleanly restoring outer key values in Match Edge
        session.handle_input(
            {
                "type": "key_press",
                "key": "TAB",
                "cursor": (cur_x, 300.0),
                "shift": False,
                "control": False,
            }
        )
        self.assertEqual("match_edge", session.strategy.mode)
        self.assertAlmostEqual(-0.4, session.strategy.current_factor, places=4)
        self.assertAlmostEqual(10.0, self.curve._states[0].value, places=4)
        self.assertAlmostEqual(30.0, self.curve._states[2].value, places=4)
        # Tab switches back to Flatten cleanly at -40%
        session.handle_input(
            {
                "type": "key_press",
                "key": "TAB",
                "cursor": (cur_x, 300.0),
                "shift": False,
                "control": False,
            }
        )
        self.assertEqual("flatten", session.strategy.mode)
        self.assertAlmostEqual(-0.4, session.strategy.current_factor, places=4)
        self.assertAlmostEqual(22.0, self.curve._states[2].value, places=4)

        # Dead-zone-free clamping past +100%: move way right, then slight move left
        session.handle_input(
            {
                "type": "mouse_move",
                "cursor": (cur_x + HALF_SWEEP_PIXELS * 3.0, 300.0),
                "shift": False,
                "control": False,
            }
        )
        self.assertAlmostEqual(1.0, session.strategy.current_factor, places=4)
        far_x = cur_x + HALF_SWEEP_PIXELS * 3.0
        session.handle_input(
            {
                "type": "mouse_move",
                "cursor": (far_x - HALF_SWEEP_PIXELS * 0.1, 300.0),
                "shift": False,
                "control": False,
            }
        )
        self.assertAlmostEqual(0.9, session.strategy.current_factor, places=4)

        # Numeric input: type "-75" -> -75%
        for key, text in (("MINUS", "-"), ("7", "7"), ("5", "5")):
            session.handle_input(
                {
                    "type": "key_press",
                    "key": key,
                    "text": text,
                    "cursor": (far_x - HALF_SWEEP_PIXELS * 0.1, 300.0),
                    "shift": False,
                    "control": False,
                }
            )
        self.assertAlmostEqual(-0.75, session.strategy.current_factor, places=4)
        self.assertEqual("-75", context.overlays.overlay.status["slider"]["numeric_text"])

        # Commit via Enter -> closes session and commits single Undo transaction
        session.handle_input(
            {
                "type": "key_press",
                "key": "RETURN",
                "cursor": (far_x, 300.0),
                "shift": False,
                "control": False,
            }
        )
        self.assertEqual(CLOSED, session.state)
        self.assertIsNone(context.interactions.active)
        self.assertEqual(1, len(context.undo.transactions))
        self.assertTrue(context.undo.transactions[0].committed)
        self.assertEqual(1, context.overlays.cursor_released_count)
        # Value committed at -75% toward first key (10.0): 50 + 0.75 * (10 - 50) = 20.0
        self.assertAlmostEqual(20.0, self.curve._states[1].value, places=4)

    def test_session_cancel_on_escape_and_rmb_restores_original_state_1_to_1(self):
        context = self._make_context(cursor=(500.0, 300.0))
        session = fcurve_flatten.execute(context)
        self.assertIsNotNone(session)

        session.handle_input(
            {
                "type": "mouse_move",
                "cursor": (500.0 + HALF_SWEEP_PIXELS, 300.0),
                "shift": False,
                "control": False,
            }
        )
        self.assertAlmostEqual(30.0, self.curve._states[1].value, places=4)

        # Cancel with RMB press + release
        session.handle_input({"type": "mouse_press", "button": "right"})
        session.handle_input({"type": "mouse_release", "button": "right"})

        self.assertEqual(CLOSED, session.state)
        self.assertTrue(context.undo.transactions[0].cancelled)
        self.assertIn("right", context.input.terminal_guards)
        self.assertAlmostEqual(10.0, self.curve._states[0].value, places=5)
        self.assertAlmostEqual(50.0, self.curve._states[1].value, places=5)
        self.assertAlmostEqual(30.0, self.curve._states[2].value, places=5)
        self.assertAlmostEqual(-4.0, self.curve._states[1].left_deriv, places=5)
        self.assertAlmostEqual(4.0, self.curve._states[1].right_deriv, places=5)

    def test_hotkey_service_is_fcurve_only_and_stop_cancels_active_session(self):
        viewer_context = self._make_context(hovered="viewer")
        service = fcurve_flatten.start(viewer_context)
        # Outside FCurves, Shift+V MUST return False so pose.paste_selected still runs
        self.assertFalse(
            service.handle_key({"key": "V", "shift": True, "cursor": (100.0, 100.0)})
        )
        self.assertIsNone(viewer_context.interactions.active)

        fcurve_context = self._make_context(hovered="fcurve")
        service = fcurve_flatten.start(fcurve_context)
        self.assertTrue(
            service.handle_key({"key": "V", "shift": True, "cursor": (500.0, 300.0)})
        )
        session = fcurve_context.interactions.active
        self.assertIsNotNone(session)

        # Stop cleanly cancels active session and unregisters launcher
        fcurve_flatten.stop()
        self.assertEqual(CLOSED, session.state)
        self.assertIsNone(fcurve_context.input.fcurve_flatten_launcher)
        self.assertEqual({"running": False}, fcurve_flatten.status())

    def test_execute_with_less_than_two_keys_shows_status_and_starts_no_session(self):
        curve = _FakeCurve([_KeyState(0, 10.0, selected=True)])
        prop = _FakeProperty("X", [(_FakeAnimNode(curve), True)])
        context = _FakeContext([prop], hovered="fcurve")
        session = fcurve_flatten.execute(context)
        self.assertIsNone(session)
        self.assertEqual([fcurve_flatten.NO_SELECTION_MESSAGE], context.status_messages)

    def test_match_edge_right_and_left_preserve_anchors_blend_tangents_and_restore(self):
        curve = _FakeCurve(
            [
                _KeyState(0, 0.0, selected=False, left_deriv=1.0, right_deriv=1.0),
                _KeyState(100, 0.0, selected=False, left_deriv=1.0, right_deriv=1.0),
                _KeyState(200, 0.0, selected=True, left_deriv=1.0, right_deriv=1.0),
                _KeyState(300, 12.0, selected=True, left_deriv=1.0, right_deriv=1.0),
                _KeyState(400, 2.0, selected=True, left_deriv=1.0, right_deriv=1.0),
                _KeyState(500, 15.0, selected=True, left_deriv=1.0, right_deriv=1.0),
                _KeyState(600, 20.0, selected=True, left_deriv=1.0, right_deriv=1.0),
                _KeyState(700, 20.0, selected=False, left_deriv=1.0, right_deriv=1.0),
                _KeyState(800, 20.0, selected=False, left_deriv=1.0, right_deriv=1.0),
            ]
        )
        prop = _FakeProperty("Lcl Translation", [(_FakeAnimNode(curve), True)])
        records = (CurveRecord(prop, _FakeAnimNode(curve), curve),)
        groups = eligible_curve_groups(records)
        mutation = FlattenMutationService(groups, ticks_per_second=100.0)

        # Drag right (+0.4): anchors untouched, near-anchor user tangent preserved
        self.assertTrue(
            mutation.apply(0.4, mode="match_edge", edge_tension=0.5, auto_tangents=True)
        )
        self.assertAlmostEqual(0.0, curve._states[2].value)
        self.assertAlmostEqual(20.0, curve._states[6].value)
        self.assertAlmostEqual(0.0, curve._states[1].value)
        self.assertAlmostEqual(20.0, curve._states[7].value)
        self.assertEqual(_FakeTangentMode.kFBTangentModeUser, curve._states[3].tangent_mode)

        # Drag right (+1.0): full smooth monotone ramp from first to last key + auto tangents
        self.assertTrue(
            mutation.apply(1.0, mode="match_edge", edge_tension=0.65, auto_tangents=True)
        )
        self.assertAlmostEqual(0.0, curve._states[2].value)
        self.assertAlmostEqual(20.0, curve._states[6].value)
        self.assertTrue(
            0.0 <= curve._states[3].value <= curve._states[4].value <= curve._states[5].value <= 20.0
        )
        self.assertEqual(_FakeTangentMode.kFBTangentModeAuto, curve._states[4].tangent_mode)

        # Drag left (-1.0): full smooth ramp easing toward first key while anchors stay fixed
        self.assertTrue(
            mutation.apply(-1.0, mode="match_edge", edge_tension=0.65, auto_tangents=True)
        )
        self.assertAlmostEqual(0.0, curve._states[2].value)
        self.assertAlmostEqual(20.0, curve._states[6].value)
        self.assertTrue(
            0.0 <= curve._states[3].value <= curve._states[4].value <= curve._states[5].value <= 20.0
        )

        # Toggle auto_tangents=False restores original user tangents
        mutation.apply(-1.0, mode="match_edge", edge_tension=0.65, auto_tangents=False)
        for st in curve._states[3:6]:
            self.assertEqual(_FakeTangentMode.kFBTangentModeUser, st.tangent_mode)
            self.assertAlmostEqual(1.0, st.left_deriv)
            self.assertAlmostEqual(1.0, st.right_deriv)

        # 0% / restore returns exact original values & tangents 1:1
        mutation.apply(0.0, mode="match_edge")
        self.assertAlmostEqual(12.0, curve._states[3].value)
        self.assertAlmostEqual(2.0, curve._states[4].value)
        self.assertAlmostEqual(15.0, curve._states[5].value)

    def test_match_edge_two_selected_keys_is_noop_and_shows_subtitle(self):
        curve = _FakeCurve(
            [
                _KeyState(0, 0.0, selected=False),
                _KeyState(100, 5.0, selected=True),
                _KeyState(200, 25.0, selected=True),
                _KeyState(300, 25.0, selected=False),
            ]
        )
        prop = _FakeProperty("Tz", [(_FakeAnimNode(curve), True)])
        context = _FakeContext([prop], hovered="fcurve", cursor=(500.0, 300.0))
        service = fcurve_flatten.start(context)
        service.handle_key({"key": "V", "shift": True, "cursor": (500.0, 300.0)})
        session = context.interactions.active
        self.assertEqual("flatten", session.strategy.mode)

        # Flatten moves both selected keys as usual
        session.handle_input(
            {"type": "mouse_move", "cursor": (500.0 + HALF_SWEEP_PIXELS * 0.5, 300.0)}
        )
        self.assertAlmostEqual(15.0, curve._states[1].value, places=4)

        # Switching via Tab to Match Edge restores both boundary keys & leaves 2-key island untouched
        session.handle_input(
            {
                "type": "key_press",
                "key": "TAB",
                "cursor": (500.0 + HALF_SWEEP_PIXELS * 0.5, 300.0),
            }
        )
        self.assertEqual("match_edge", session.strategy.mode)
        self.assertAlmostEqual(5.0, curve._states[1].value, places=4)
        self.assertAlmostEqual(25.0, curve._states[2].value, places=4)
        self.assertIn(
            "3 contiguous keys",
            context.overlays.overlay.status["slider"]["subtitle"],
        )

    def test_match_edge_wheel_adjusts_tension_and_persists_on_commit_while_flatten_wheel_is_noop(self):
        import builtins

        curve = _FakeCurve(
            [
                _KeyState(0, 0.0, selected=True),
                _KeyState(100, 20.0, selected=True),
                _KeyState(200, 5.0, selected=True),
                _KeyState(300, 30.0, selected=True),
            ]
        )
        prop = _FakeProperty("Ty", [(_FakeAnimNode(curve), True)])
        context = _FakeContext([prop], hovered="fcurve", cursor=(500.0, 300.0))
        context.fcurves_settings = {"flatten_edge_tension": 0.5}
        service = fcurve_flatten.start(context)
        service.handle_key({"key": "V", "shift": True, "cursor": (500.0, 300.0)})
        session = context.interactions.active
        self.assertTrue(session.handles_wheel)

        # Wheel in flatten mode is a clean no-op
        session.handle_input(
            {"type": "wheel", "wheel_delta": 120, "control": False, "cursor": (500.0, 300.0)}
        )
        self.assertAlmostEqual(0.5, session.strategy.edge_tension)

        # Switch to Match Edge via Tab, toggle Tangents via T, adjust tension with Wheel & Ctrl+Wheel
        session.handle_input({"type": "key_press", "key": "TAB", "cursor": (500.0, 300.0)})
        self.assertEqual("match_edge", session.strategy.mode)
        session.handle_input({"type": "key_press", "key": "T", "cursor": (500.0, 300.0)})
        self.assertFalse(session.strategy.auto_tangents)
        session.handle_input(
            {"type": "wheel", "wheel_delta": 120, "control": True, "cursor": (500.0, 300.0)}
        )
        self.assertAlmostEqual(0.65, session.strategy.edge_tension)
        session.handle_input(
            {"type": "wheel", "wheel_delta": -120, "control": False, "cursor": (500.0, 300.0)}
        )
        self.assertAlmostEqual(0.60, session.strategy.edge_tension)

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
        self.assertEqual([{"flatten_edge_tension": 0.6}], persisted)


class FlattenInputRouterAndOverlayTests(unittest.TestCase):
    def test_input_router_dispatches_shift_v_only_without_extra_modifiers_or_focus_block(self):
        router = InputRouter.__new__(InputRouter)
        router.fcurve_flatten_launcher = None
        router._last_mouse_cursor = (320.0, 240.0)
        calls = []

        def callback(payload):
            calls.append(dict(payload))
            return True

        router.configure_fcurve_flatten_launcher(callback)
        router._shortcut_focus_is_blocked = lambda: False

        # Valid Shift+V
        router._payload = lambda _t, _e: {
            "type": "key_press",
            "key": "V",
            "shift": True,
            "control": False,
            "alt": False,
            "meta": False,
            "keypad": False,
            "auto_repeat": False,
        }
        self.assertTrue(router._try_fcurve_flatten_launcher(object()))
        self.assertEqual(1, len(calls))
        self.assertEqual((320.0, 240.0), calls[0]["cursor"])

        # Plain V (no Shift) -> must not trigger (preserves V tangent menu)
        router._payload = lambda _t, _e: {
            "type": "key_press",
            "key": "V",
            "shift": False,
            "control": False,
            "alt": False,
            "meta": False,
            "keypad": False,
            "auto_repeat": False,
        }
        self.assertFalse(router._try_fcurve_flatten_launcher(object()))

        # Ctrl+V -> must not trigger (preserves global Paste)
        router._payload = lambda _t, _e: {
            "type": "key_press",
            "key": "V",
            "shift": False,
            "control": True,
            "alt": False,
            "meta": False,
            "keypad": False,
            "auto_repeat": False,
        }
        self.assertFalse(router._try_fcurve_flatten_launcher(object()))

        # Blocked focus (text field / popup) -> must not trigger
        router._payload = lambda _t, _e: {
            "type": "key_press",
            "key": "V",
            "shift": True,
            "control": False,
            "alt": False,
            "meta": False,
            "keypad": False,
            "auto_repeat": False,
        }
        router._shortcut_focus_is_blocked = lambda: True
        self.assertFalse(router._try_fcurve_flatten_launcher(object()))

        router.clear_fcurve_flatten_launcher(callback)
        self.assertIsNone(router.fcurve_flatten_launcher)

    def test_overlay_coordinator_uses_slider_cursor_for_flatten_style(self):
        self.assertEqual("slider", CURSOR_STYLE_BY_OPERATION["flatten"])
        default_cursor = type("C", (), {"shape": lambda s: 1})()
        blank_cursor = type("C", (), {"shape": lambda s: 2})()
        slider_cursor = type("C", (), {"shape": lambda s: 3})()
        coordinator = OverlayCoordinator(
            overlay=_FakeOverlay(),
            cursor=default_cursor,
            qt_core=object(),
            qt_widgets=object(),
            blank_cursor=blank_cursor,
            slider_cursor=slider_cursor,
        )
        self.assertIs(slider_cursor, coordinator._cursor_for_style("slider"))
        self.assertTrue(coordinator._is_manager_cursor(slider_cursor))

    def test_interaction_overlay_paints_bipolar_slider_without_error_when_qt_available(self):
        try:
            from PySide6 import QtGui, QtWidgets
        except ImportError:
            try:
                from PySide2 import QtGui, QtWidgets
            except ImportError:
                self.skipTest("PySide not installed in offline interpreter")
                return

        app = QtWidgets.QApplication.instance()
        if app is None:
            app = QtWidgets.QApplication([])
        overlay = InteractionOverlay()
        overlay.set_rect((0, 0, 800, 400))
        overlay.update(
            {
                "text": "",
                "slider": {
                    "mode": "bipolar",
                    "title": "Flatten \u2192 Last Key",
                    "factor": 0.64,
                    "percent_text": "+64%",
                    "left_label": "First (-100%)",
                    "center_label": "0%",
                    "right_label": "Last (+100%)",
                    "precision": True,
                    "snap": True,
                    "numeric_text": "",
                    "hint": "LMB/Enter: Confirm  \u2022  RMB/Esc: Cancel",
                },
            }
        )
        image = QtGui.QImage(800, 400, QtGui.QImage.Format_ARGB32_Premultiplied)
        image.fill(0)
        painter = QtGui.QPainter(image)
        try:
            overlay._paint_slider(painter, overlay.widget, overlay.status["slider"])
        finally:
            painter.end()
        overlay.deleteLater()
        # Verify non-empty pixels were drawn in the bottom slider area
        non_transparent = sum(
            1
            for y in range(300, 390, 5)
            for x in range(200, 600, 10)
            if QtGui.QColor.fromRgba(image.pixel(x, y)).alpha() > 0
        )
        self.assertGreater(non_transparent, 50)

        # Also verify Match Edge HUD payload renders with custom accent, badges & subtitle
        overlay.update(
            {
                "text": "",
                "slider": {
                    "mode": "bipolar",
                    "title": "Match Edge \u2192 Last",
                    "subtitle": "Select at least 3 contiguous keys for Match Edge",
                    "factor": 0.45,
                    "percent_text": "+45%",
                    "left_label": "First (-100%)",
                    "center_label": "0%",
                    "right_label": "Last (+100%)",
                    "accent_color": (76, 178, 152),
                    "custom_badges": (
                        ("MATCH EDGE", (76, 178, 152, 235)),
                        ("TENSION 65%", (170, 200, 235, 225)),
                        ("TANGENTS: AUTO", (190, 190, 200, 220)),
                    ),
                    "precision": False,
                    "snap": False,
                    "numeric_text": "",
                    "hint": "LMB/Enter: Confirm  \u2022  RMB/Esc: Cancel  \u2022  Tab: Flatten",
                },
            }
        )
        image2 = QtGui.QImage(800, 400, QtGui.QImage.Format_ARGB32_Premultiplied)
        image2.fill(0)
        painter2 = QtGui.QPainter(image2)
        try:
            overlay._paint_slider(painter2, overlay.widget, overlay.status["slider"])
        finally:
            painter2.end()
        non_transparent2 = sum(
            1
            for y in range(300, 390, 5)
            for x in range(200, 600, 10)
            if QtGui.QColor.fromRgba(image2.pixel(x, y)).alpha() > 0
        )
        self.assertGreater(non_transparent2, 50)


if __name__ == "__main__":
    unittest.main()
