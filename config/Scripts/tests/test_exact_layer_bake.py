import math
import unittest

from mobu_tools_manager.fcurves import exact_bake


class _FakeTime(object):
    TICKS_PER_SEC = 141120000
    FRAME_TICKS = 4704000  # 30 fps

    def __init__(self, ticks=0, *_args):
        if len(_args) >= 3:
            # FBTime(h, m, s, f[, ...])
            h, m, s, f = int(ticks), int(_args[0]), int(_args[1]), int(_args[2])
            self._ticks = ((h * 3600 + m * 60 + s) * self.TICKS_PER_SEC) + f * self.FRAME_TICKS
        else:
            self._ticks = int(ticks)

    def Get(self):
        return self._ticks


class _FakeKey(object):
    def __init__(self, ticks, value):
        self.Time = _FakeTime(ticks)
        self.Value = float(value)


class _FakeFCurve(object):
    def __init__(self, keys=()):
        self.Keys = [_FakeKey(t, v) for t, v in keys]
        self.interpolations = {}
        self.tangent_modes = {}
        self.weight_modes = {}
        self.left_derivs = {}
        self.right_derivs = {}
        self.cleared = False

    def EditClear(self):
        self.Keys = []
        self.interpolations.clear()
        self.tangent_modes.clear()
        self.weight_modes.clear()
        self.left_derivs.clear()
        self.right_derivs.clear()
        self.cleared = True

    def KeyAdd(self, fb_time, value):
        self.Keys.append(_FakeKey(fb_time.Get(), value))
        return len(self.Keys) - 1

    def KeySetInterpolation(self, idx, mode):
        self.interpolations[idx] = mode

    def KeySetTangentMode(self, idx, mode):
        self.tangent_modes[idx] = mode

    def KeySetTangentWeightMode(self, idx, mode):
        self.weight_modes[idx] = mode

    def KeySetLeftDerivative(self, idx, deriv):
        self.left_derivs[idx] = float(deriv)

    def KeySetRightDerivative(self, idx, deriv):
        self.right_derivs[idx] = float(deriv)


class _FakeNode(object):
    def __init__(self, curve=None, nodes=()):
        self.FCurve = curve
        self.Nodes = list(nodes)

    @property
    def KeyCount(self):
        return len(self.FCurve.Keys) if self.FCurve is not None else 0


class _FakeProperty(object):
    def __init__(self, name, eval_fn, channel_count=1, animated=True):
        self.Name = name
        self._eval_fn = eval_fn
        self._channel_count = channel_count
        self._animated = animated
        self.Data = (0.0,) * channel_count if channel_count > 1 else 0.0
        if channel_count == 1:
            self._root = _FakeNode(_FakeFCurve())
        else:
            self._root = _FakeNode(
                None,
                [_FakeNode(_FakeFCurve()) for _ in range(channel_count)],
            )

    def IsAnimatable(self):
        return True

    def IsAnimated(self):
        return self._animated

    def SetAnimated(self, value):
        self._animated = bool(value)

    def GetAnimationNode(self):
        return self._root


class _FakeComponent(object):
    def __init__(self, name, props, selected=False):
        self.Name = name
        self.PropertyList = list(props)
        self.Selected = selected


class _FakeLayer(object):
    def __init__(self, name, mode="Additive", mute=False, solo=False):
        self.Name = name
        self.LayerMode = mode
        self.LayerRotationMode = "Euler"
        self.Weight = 100.0
        self.Mute = mute
        self.Solo = solo


class _FakeSpan(object):
    def __init__(self, start_ticks, stop_ticks):
        self._start = _FakeTime(start_ticks)
        self._stop = _FakeTime(stop_ticks)

    def GetStart(self):
        return self._start

    def GetStop(self):
        return self._stop


class _FakeTake(object):
    def __init__(self, start_ticks, stop_ticks, layers):
        self.LocalTimeSpan = _FakeSpan(start_ticks, stop_ticks)
        self._layers = list(layers)
        self._current_layer = 0

    def GetLayerCount(self):
        return len(self._layers)

    def GetLayer(self, idx):
        return self._layers[idx]

    def GetCurrentLayer(self):
        return self._current_layer

    def SetCurrentLayer(self, idx):
        self._current_layer = int(idx)

    def CreateNewLayer(self):
        self._layers.append(_FakeLayer("Layer %d" % len(self._layers)))

    def RemoveLayer(self, idx):
        self._layers.pop(idx)


class _FakeCharacter(object):
    def __init__(self, active_input=True):
        self.ActiveInput = active_input


class _FakeConstraint(object):
    def __init__(self, active=True):
        self.Active = active


class _FakeScene(object):
    def __init__(
        self,
        components,
        takes,
        props_to_update,
        get_ticks_fn,
        characters=(),
        constraints=(),
    ):
        self.Components = list(components)
        self.Takes = list(takes)
        self.Characters = list(characters)
        self.Constraints = list(constraints)
        self._props = list(props_to_update)
        self._get_ticks = get_ticks_fn

    def Evaluate(self):
        t = self._get_ticks()
        for prop in self._props:
            prop.Data = prop._eval_fn(t)


class _FakePlayer(object):
    def __init__(self, system):
        self._system = system
        self.SnapMode = "SnapOnFrames"

    def GetTransportFps(self):
        return "30fps"

    def Goto(self, fb_time):
        self._system.LocalTime = _FakeTime(fb_time.Get())


class _FakeUndoManager(object):
    def __init__(self):
        self.begun = []
        self.ended = 0

    def TransactionBegin(self, label):
        self.begun.append(label)
        return True

    def TransactionEnd(self):
        self.ended += 1


class _FakeSDK(object):
    FBTime = _FakeTime

    class FBInterpolation(object):
        kFBInterpolationCubic = "Cubic"
        kFBInterpolationConstant = "Constant"

    class FBTangentMode(object):
        kFBTangentModeBreak = "Break"

    class FBTangentWeightMode(object):
        kFBTangentWeightModeNone = "None"

    class FBLayerMode(object):
        kFBLayerModeAdditive = "Additive"
        kFBLayerModeOverride = "Override"

    class FBLayerRotationMode(object):
        kFBLayerRotationModeEulerRotation = "Euler"

    class FBTransportSnapMode(object):
        kFBTransportSnapModeNoSnap = "NoSnap"

    def __init__(self, scene, take):
        self._system = self._System(scene, take)
        self._player = _FakePlayer(self._system)
        self._undo = _FakeUndoManager()

    class _System(object):
        def __init__(self, scene, take):
            self.Scene = scene
            self.CurrentTake = take
            self.LocalTime = _FakeTime(0)

    def FBSystem(self):
        return self._system

    def FBPlayerControl(self):
        return self._player

    def FBUndoManager(self):
        return self._undo

    def FBModelList(self):
        return []

    def FBGetSelectedModels(self, out_list):
        for comp in self._system.Scene.Components:
            if getattr(comp, "Selected", False):
                out_list.append(comp)


class ExactBakeMathTests(unittest.TestCase):
    def test_solve_cubic_hermite_recovers_exact_polynomial_derivatives(self):
        # y(u) = 2 + 5*u - 3*u^2 + 4*u^3 on dt = 0.5 s
        dt = 0.5
        poly = lambda u: 2.0 + 5.0 * u - 3.0 * (u ** 2) + 4.0 * (u ** 3)
        y0, y1, y2, y3 = poly(0.0), poly(1.0 / 3.0), poly(2.0 / 3.0), poly(1.0)
        d0, d1 = exact_bake.solve_cubic_hermite_derivatives(y0, y1, y2, y3, dt)
        # dy/dt = (5 - 6*u + 12*u^2) / dt
        self.assertAlmostEqual(5.0 / dt, d0, places=10)
        self.assertAlmostEqual(11.0 / dt, d1, places=10)
        for step in range(11):
            u = step / 10.0
            got = exact_bake.evaluate_cubic_hermite(y0, y3, d0, d1, dt, u)
            self.assertAlmostEqual(poly(u), got, places=10)

    def test_is_constant_segment_detects_stepped_hold_only(self):
        self.assertTrue(exact_bake.is_constant_segment(10.0, 10.0, 10.0, 25.0, 10.0))
        self.assertFalse(exact_bake.is_constant_segment(10.0, 10.0, 10.0, 10.0, 10.0))
        self.assertFalse(exact_bake.is_constant_segment(10.0, 12.0, 18.0, 25.0, 24.9))
        self.assertTrue(exact_bake.is_constant_next_segment(10.0, 25.0, 25.0, 25.0, 25.0))
        self.assertFalse(exact_bake.is_constant_next_segment(10.0, 15.0, 25.0, 25.0, 25.0))

    def test_unwrap_euler_sequence_removes_360_degree_wrap_discontinuities(self):
        seq = [(170.0, 0.0, 0.0), (-175.0, 0.0, 0.0), (-160.0, 0.0, 0.0)]
        unwrapped = exact_bake.unwrap_euler_sequence(seq)
        self.assertAlmostEqual(170.0, unwrapped[0][0], places=6)
        self.assertAlmostEqual(185.0, unwrapped[1][0], places=6)
        self.assertAlmostEqual(200.0, unwrapped[2][0], places=6)

    def test_normalize_exact_bake_settings_parses_strings_and_defaults(self):
        cfg = exact_bake.normalize_exact_bake_settings(
            {"selected_only": "true", "per_frame": "false", "merge_to_base": 0}
        )
        self.assertTrue(cfg["selected_only"])
        self.assertFalse(cfg["per_frame"])
        self.assertFalse(cfg["merge_to_base"])
        self.assertFalse(cfg["all_takes"])


class ExactBakePipelineTests(unittest.TestCase):
    def _build_fake_rig(self, merge_to_base=True):
        frame_ticks = _FakeTime.FRAME_TICKS
        char = _FakeCharacter(active_input=True)
        constraint = _FakeConstraint(active=True)

        # Simulate HIK feedback jitter whenever char.ActiveInput is True!
        def eval_tx(ticks):
            if char.ActiveInput or constraint.Active:
                return (0.05 if (ticks // frame_ticks) % 2 else -0.05, 0.0, 0.0)
            sec = ticks / float(_FakeTime.TICKS_PER_SEC)
            return (10.0 * sec + 25.0 * (sec ** 2) - 12.0 * (sec ** 3), 0.0, 0.0)

        def eval_rot(ticks):
            sec = ticks / float(_FakeTime.TICKS_PER_SEC)
            rx = ((170.0 + 60.0 * sec) + 180.0) % 360.0 - 180.0
            return (rx, 10.0 * math.sin(sec * 2.0), 0.0)

        tx_prop = _FakeProperty("Lcl Translation", eval_tx, channel_count=3)
        rot_prop = _FakeProperty("Lcl Rotation", eval_rot, channel_count=3)
        # Unkeyed HIK FK bone (IsAnimated=True, KeyCount=0) — must NOT be baked!
        unkeyed_fk = _FakeProperty("Lcl Translation", lambda _t: (1.0, 2.0, 3.0), channel_count=3)
        bone = _FakeComponent("Bone", [tx_prop, rot_prop], selected=True)
        fk_bone = _FakeComponent("SpineFK", [unkeyed_fk], selected=False)
        take = _FakeTake(
            0,
            10 * frame_ticks,
            [_FakeLayer("BaseAnimation"), _FakeLayer("Layer 1", mode="Additive")],
        )
        tx_prop.GetAnimationNode().Nodes[0].FCurve.Keys.extend(
            [_FakeKey(0, 0.0), _FakeKey(10 * frame_ticks, 0.0)]
        )
        rot_prop.GetAnimationNode().Nodes[0].FCurve.Keys.extend(
            [_FakeKey(0, 170.0), _FakeKey(10 * frame_ticks, 190.0)]
        )
        state = {"sdk": None}
        scene = _FakeScene(
            [bone, fk_bone],
            [take],
            [tx_prop, rot_prop, unkeyed_fk],
            lambda: state["sdk"].FBSystem().LocalTime.Get(),
            characters=[char],
            constraints=[constraint],
        )
        sdk = _FakeSDK(scene, take)
        state["sdk"] = sdk
        return sdk, take, tx_prop, rot_prop, unkeyed_fk, char, constraint

    def test_bake_take_layers_exact_merges_layers_and_restores_player_state(self):
        sdk, take, tx_prop, rot_prop, unkeyed_fk, char, constraint = self._build_fake_rig()
        player = sdk.FBPlayerControl()
        player.SnapMode = "SnapOnFrames"
        sdk.FBSystem().LocalTime = _FakeTime(2 * _FakeTime.FRAME_TICKS)

        result = exact_bake.bake_take_layers_exact(
            take,
            {"per_frame": True, "merge_to_base": True},
            sdk=sdk,
        )

        self.assertEqual(1, result["baked_takes"])
        self.assertEqual(2, result["baked_properties"])
        self.assertEqual(1, take.GetLayerCount())
        self.assertEqual("SnapOnFrames", player.SnapMode)
        self.assertEqual(2 * _FakeTime.FRAME_TICKS, sdk.FBSystem().LocalTime.Get())
        self.assertTrue(char.ActiveInput)
        self.assertTrue(constraint.Active)
        self.assertEqual(0, len(unkeyed_fk.GetAnimationNode().Nodes[0].FCurve.Keys))
        self.assertEqual(1, len(sdk._undo.begun))
        self.assertEqual(1, sdk._undo.ended)

        tx_curve = tx_prop.GetAnimationNode().Nodes[0].FCurve
        self.assertEqual(11, len(tx_curve.Keys))
        self.assertEqual("Break", tx_curve.tangent_modes[1])
        # Verify HIK feedback jitter was NOT baked (frame 10 is at sec=1/3 -> ~5.67, not +/-0.05)
        self.assertGreater(tx_curve.Keys[-1].Value, 5.0)

        # Verify Euler unroll across 170 -> -175 -> -160 kept monotonic growth
        rx_curve = rot_prop.GetAnimationNode().Nodes[0].FCurve
        rx_vals = [k.Value for k in rx_curve.Keys]
        self.assertTrue(all(rx_vals[i + 1] > rx_vals[i] for i in range(len(rx_vals) - 1)))

    def test_bake_take_layers_exact_non_destructive_mutes_source_and_creates_override(self):
        sdk, take, _tx_prop, _rot_prop, _unkeyed_fk, char, constraint = self._build_fake_rig()
        exact_bake.bake_take_layers_exact(
            take,
            {"per_frame": False, "merge_to_base": False},
            sdk=sdk,
        )
        self.assertEqual(3, take.GetLayerCount())
        self.assertTrue(take.GetLayer(1).Mute)
        self.assertEqual("Exact Baked", take.GetLayer(2).Name)
        self.assertEqual("Override", take.GetLayer(2).LayerMode)
        self.assertFalse(take.GetLayer(2).Mute)
        self.assertTrue(char.ActiveInput)
        self.assertTrue(constraint.Active)

    def test_filter_keyed_targets_detects_override_only_property_via_mute_diff(self):
        frame_ticks = _FakeTime.FRAME_TICKS
        override_layer = _FakeLayer("Override 1", mode="Override", mute=False)
        take = _FakeTake(0, 10 * frame_ticks, [_FakeLayer("BaseAnimation"), override_layer])

        def eval_override_prop(_ticks):
            return (15.0, 0.0, 0.0) if not override_layer.Mute else (0.0, 0.0, 0.0)

        ov_prop = _FakeProperty("Lcl Translation", eval_override_prop, channel_count=3)
        idle_prop = _FakeProperty("Lcl Translation", lambda _t: (0.0, 0.0, 0.0), channel_count=3)
        c1 = _FakeComponent("Overridden", [ov_prop])
        c2 = _FakeComponent("Unkeyed", [idle_prop])
        state = {"sdk": None}
        scene = _FakeScene(
            [c1, c2],
            [take],
            [ov_prop, idle_prop],
            lambda: state["sdk"].FBSystem().LocalTime.Get(),
        )
        sdk = _FakeSDK(scene, take)
        state["sdk"] = sdk

        raw = exact_bake.collect_bake_targets(scene, False, sdk)
        keyed = exact_bake.filter_keyed_targets(
            take,
            raw,
            0,
            10 * frame_ticks,
            sdk.FBPlayerControl(),
            scene,
            frame_ticks,
            sdk=sdk,
        )
        self.assertEqual(1, len(keyed))
        self.assertIs(ov_prop, keyed[0]["property"])
        self.assertFalse(override_layer.Mute)


if __name__ == "__main__":
    unittest.main()
