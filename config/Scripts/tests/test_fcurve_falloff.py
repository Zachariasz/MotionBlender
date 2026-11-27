import math
import sys
import types
import unittest
from unittest import mock

from mobu_tools_manager.fcurves.discovery import CurveRecord
from mobu_tools_manager.fcurves.falloff import (
    adjust_falloff_radius,
    build_falloff_overlay_zones,
    capture_falloff_keys,
    cosine_falloff,
    ocr_falloff_image,
)
from mobu_tools_manager.fcurves.move import FCurveMoveStrategy
from mobu_tools_manager.fcurves.rotate_tangents import FCurveTangentRotateStrategy
from mobu_tools_manager.fcurves.scale import FCurveScaleStrategy
from mobu_tools_manager.fcurves.settings import validate_fcurves_settings
from mobu_tools_manager.fcurves.view_transform import FCurveViewTransform
from mobu_tools_manager.interactions.session import InteractionSession


class _FakeTime(object):
    def __init__(self, ticks):
        self._ticks = int(ticks)

    def Get(self):
        return self._ticks


class _FakeKey(object):
    def __init__(self, ticks, value, selected=False):
        self.Time = _FakeTime(ticks)
        self.Value = float(value)
        self.Selected = bool(selected)
        self.interpolation = 2  # Cubic
        self.tangent_mode = 0  # Auto
        self.tangent_break = False
        self.weight_mode = 0
        self.left_derivative = 0.0
        self.right_derivative = 0.0
        self.left_weight = 0.3333
        self.right_weight = 0.3333


class _FakeCurve(object):
    def __init__(self, keys):
        self.Keys = list(keys)
        self.edit_depth = 0

    def _resort(self):
        self.Keys.sort(key=lambda k: int(k.Time.Get()))

    def EditBegin(self):
        self.edit_depth += 1

    def EditEnd(self):
        self.edit_depth = max(0, self.edit_depth - 1)
        self._resort()

    def KeyGetSelected(self, index):
        return bool(self.Keys[index].Selected)

    def KeySetSelected(self, index, value):
        self.Keys[index].Selected = bool(value)

    def KeyGetTime(self, index):
        return self.Keys[index].Time

    def KeySetTime(self, index, value):
        self.Keys[index].Time = _FakeTime(value.Get())

    def KeyGetValue(self, index):
        return float(self.Keys[index].Value)

    def KeySetValue(self, index, value):
        self.Keys[index].Value = float(value)

    def KeyGetInterpolation(self, index):
        return self.Keys[index].interpolation

    def KeyGetTangentMode(self, index):
        return self.Keys[index].tangent_mode

    def KeySetTangentMode(self, index, mode):
        self.Keys[index].tangent_mode = mode

    def KeyGetTangentBreak(self, index):
        return self.Keys[index].tangent_break

    def KeySetTangentBreak(self, index, broken):
        self.Keys[index].tangent_break = bool(broken)

    def KeyGetTangentWeightMode(self, index):
        return self.Keys[index].weight_mode

    def KeySetTangentWeightMode(self, index, mode):
        self.Keys[index].weight_mode = mode

    def KeyGetLeftDerivative(self, index):
        return self.Keys[index].left_derivative

    def KeySetLeftDerivative(self, index, value):
        self.Keys[index].left_derivative = float(value)

    def KeyGetRightDerivative(self, index):
        return self.Keys[index].right_derivative

    def KeySetRightDerivative(self, index, value):
        self.Keys[index].right_derivative = float(value)

    def KeyGetLeftTangentWeight(self, index):
        return self.Keys[index].left_weight

    def KeySetLeftTangentWeight(self, index, value):
        self.Keys[index].left_weight = float(value)

    def KeyGetRightTangentWeight(self, index):
        return self.Keys[index].right_weight

    def KeySetRightTangentWeight(self, index, value):
        self.Keys[index].right_weight = float(value)


class _FakeRect(object):
    def rect(self):
        return self

    def topLeft(self):
        return self

    def x(self):
        return 0

    def y(self):
        return 0

    def width(self):
        return 600

    def height(self):
        return 400

    def mapToGlobal(self, pt):
        return pt

    def update(self):
        pass


def _install_fake_pyfbsdk():
    fb = types.ModuleType("pyfbsdk")

    class FBTime(object):
        OneSecond = _FakeTime(1000)

        def __init__(self, *args):
            if len(args) == 1:
                self._v = int(args[0])
            elif len(args) >= 4:
                self._v = int(args[3]) * 100
            else:
                self._v = 0

        def Get(self):
            return self._v

    fb.FBTime = FBTime
    fb.FBInterpolation = types.SimpleNamespace(kFBInterpolationCubic=2)
    fb.FBTangentMode = types.SimpleNamespace(
        kFBTangentModeAuto=0,
        kFBTangentModeUser=1,
        kFBTangentModeBreak=2,
    )
    fb.FBTangentWeightMode = types.SimpleNamespace(
        kFBTangentWeightModeNone=0,
        kFBTangentWeightModeRight=1,
        kFBTangentWeightModeNextLeft=2,
        kFBTangentWeightModeBoth=3,
    )
    fb.FBConfigFile = lambda *_a: types.SimpleNamespace(
        Get=lambda *_g: None,
        Set=lambda *_s: None,
    )
    saved = sys.modules.get("pyfbsdk")
    sys.modules["pyfbsdk"] = fb
    return saved


def _restore_pyfbsdk(saved):
    if saved is None:
        sys.modules.pop("pyfbsdk", None)
    else:
        sys.modules["pyfbsdk"] = saved


def _make_session(cursor=(100.0, 100.0), precision=1.0, snap=False, numeric=None):
    return types.SimpleNamespace(
        segment_anchor=cursor,
        precision_active=(precision != 1.0),
        precision_multiplier=float(precision),
        snap_active=bool(snap),
        numeric=types.SimpleNamespace(value=numeric, text="" if numeric is None else str(numeric)),
        policy=types.SimpleNamespace(
            fcurve_value_snap=1.0,
            rotation_snap=10.0,
            scale_snap=0.1,
            tangent_side_cycle_key="T",
        ),
        context=types.SimpleNamespace(
            input=types.SimpleNamespace(cursor_position=lambda: cursor),
        ),
    )


def _make_context(records, falloff_radius=0.0):
    prop = records[0].property
    prop.GetAnimationNode = lambda: None
    return types.SimpleNamespace(
        fcurves=types.SimpleNamespace(
            selected_properties=lambda: [prop],
            displayed_time_span=lambda _w: types.SimpleNamespace(
                GetStart=lambda: _FakeTime(0),
                GetStop=lambda: _FakeTime(6000),
            ),
        ),
        player_control=types.SimpleNamespace(GetTransportFps=lambda: 0),
        evaluation=types.SimpleNamespace(
            request=mock.Mock(),
            request_fcurve=mock.Mock(),
        ),
        fcurves_settings={"falloff_radius": float(falloff_radius)},
        animation_layer=None,
        input=types.SimpleNamespace(cursor_position=lambda: (100.0, 100.0)),
    )


class FCurveFalloffTests(unittest.TestCase):
    def test_cosine_falloff_boundaries_and_midpoint(self):
        self.assertEqual(0.0, cosine_falloff(5.0, 0.0))
        self.assertEqual(1.0, cosine_falloff(0.0, 10.0))
        self.assertAlmostEqual(0.5, cosine_falloff(5.0, 10.0), places=6)
        self.assertEqual(0.0, cosine_falloff(10.0, 10.0))
        self.assertEqual(0.0, cosine_falloff(15.0, 10.0))

    def test_adjust_falloff_radius_steps_and_clamps(self):
        val, rem, changed = adjust_falloff_radius(0.0, 60, 0.0)
        self.assertFalse(changed)
        self.assertEqual(60.0, rem)

        val, rem, changed = adjust_falloff_radius(val, 60, rem)
        self.assertTrue(changed)
        self.assertEqual(1.0, val)
        self.assertEqual(0.0, rem)

        val, _rem, changed = adjust_falloff_radius(val, 120, 0.0, control=True)
        self.assertTrue(changed)
        self.assertEqual(6.0, val)

        val, _rem, changed = adjust_falloff_radius(val, -120, 0.0, shift=True)
        self.assertTrue(changed)
        self.assertEqual(5.75, val)

        val, _rem, _changed = adjust_falloff_radius(0.1, -120, 0.0)
        self.assertEqual(0.0, val)

    def test_settings_validation_accepts_and_clamps_falloff_radius(self):
        validated = validate_fcurves_settings({"falloff_radius": 12.5})
        self.assertEqual(12.5, validated["falloff_radius"])
        with self.assertRaises(ValueError):
            validate_fcurves_settings({"falloff_radius": -1.0})

    def test_timeline_move_does_not_handle_wheel(self):
        strategy = FCurveMoveStrategy(None, _FakeRect(), timeline=True)
        session = InteractionSession(
            None,
            "transform.move_camera_plane",
            strategy,
            None,
            {"launch_cursor": (0.0, 0.0)},
        )
        self.assertFalse(strategy.handles_wheel)
        self.assertFalse(session.handles_wheel)

    def test_fcurve_move_applies_falloff_and_wheel_resize_losslessly(self):
        saved_fb = _install_fake_pyfbsdk()
        try:
            prop = types.SimpleNamespace(Name="TX")
            # Frame ticks = 100. Keys at frames 10, 20 (selected), 25 (d=5f), 35 (d=15f)
            k10 = _FakeKey(1000, 0.0, selected=False)
            k20 = _FakeKey(2000, 10.0, selected=True)
            k25 = _FakeKey(2500, 2.0, selected=False)
            k35 = _FakeKey(3500, 4.0, selected=False)
            curve = _FakeCurve([k10, k20, k25, k35])
            record = CurveRecord(prop, None, curve)
            ctx = _make_context([record], falloff_radius=10.0)
            widget = _FakeRect()
            strategy = FCurveMoveStrategy(ctx, widget, timeline=False)
            transform = FCurveViewTransform(
                ticks_per_pixel=10.0,
                value_per_pixel=1.0,
                frame_ticks=100,
                plot_rect=(50.0, 10.0, 550.0, 360.0),
                signature=("test",),
                time_span=(0, 5000),
                value_at_y_zero=300.0,
            )

            session = _make_session(cursor=(100.0, 100.0))
            with mock.patch(
                "mobu_tools_manager.fcurves.move.displayed_curve_records",
                return_value=(record,),
            ), mock.patch(
                "mobu_tools_manager.fcurves.move.FCurveViewTransform.capture",
                return_value=transform,
            ), mock.patch(
                "mobu_tools_manager.fcurves.falloff.find_falloff_radius_widget",
                return_value=None,
            ):
                self.assertTrue(strategy.capture(session))

            # Move cursor +20px X (+200 ticks = +2 frames), -10px Y (+10 value)
            payload = {"cursor": (120.0, 90.0)}
            strategy.preview(session, payload)

            self.assertEqual(2200, int(k20.Time.Get()))
            self.assertAlmostEqual(20.0, k20.Value, places=5)
            # k25 at d=5f with R=10f -> weight 0.5 -> +100 ticks, +5.0 value
            self.assertEqual(2600, int(k25.Time.Get()))
            self.assertAlmostEqual(7.0, k25.Value, places=5)
            # k10 at d=10f and k35 at d=15f -> untouched
            self.assertEqual(1000, int(k10.Time.Get()))
            self.assertAlmostEqual(0.0, k10.Value, places=5)
            self.assertEqual(3500, int(k35.Time.Get()))
            self.assertAlmostEqual(4.0, k35.Value, places=5)

            # Scroll wheel up +10 frames (Ctrl * 2 = +10f -> R = 20.0f)
            self.assertTrue(
                strategy.handle_wheel(
                    session,
                    {"wheel_delta": 240, "control": True},
                )
            )
            self.assertEqual(20.0, strategy.falloff_radius)
            strategy.preview(session, payload)

            # Now k35 (d=15f < 20f) enters falloff!
            expected_w35 = cosine_falloff(15.0, 20.0)
            self.assertAlmostEqual(4.0 + (expected_w35 * 10.0), k35.Value, places=5)
            self.assertTrue(len(strategy.status(session)["falloff_zones"]) >= 1)

            # Scroll wheel down back to 0.0f -> all unselected keys restore cleanly!
            self.assertTrue(
                strategy.handle_wheel(
                    session,
                    {"wheel_delta": -480, "control": True},
                )
            )
            self.assertEqual(0.0, strategy.falloff_radius)
            strategy.preview(session, payload)
            self.assertEqual(2500, int(k25.Time.Get()))
            self.assertAlmostEqual(2.0, k25.Value, places=5)
            self.assertEqual(3500, int(k35.Time.Get()))
            self.assertAlmostEqual(4.0, k35.Value, places=5)
            # Selected key still keeps its move!
            self.assertEqual(2200, int(k20.Time.Get()))
            self.assertAlmostEqual(20.0, k20.Value, places=5)

            # Cancel restores everything including initial falloff_radius
            strategy.cancel(session)
            self.assertEqual(2000, int(k20.Time.Get()))
            self.assertAlmostEqual(10.0, k20.Value, places=5)
            self.assertEqual(10.0, strategy.falloff_radius)
        finally:
            _restore_pyfbsdk(saved_fb)

    def test_fcurve_scale_applies_falloff_to_keys_and_tangents(self):
        saved_fb = _install_fake_pyfbsdk()
        try:
            prop = types.SimpleNamespace(Name="TX")
            # Selected keys at frames 10 and 20 -> median pivot t=1500, v=10.0
            # Unselected neighbor at frame 25 (d=5f from frame 20)
            k10 = _FakeKey(1000, 0.0, selected=True)
            k20 = _FakeKey(2000, 20.0, selected=True)
            k25 = _FakeKey(2500, 14.0, selected=False)
            k40 = _FakeKey(4000, 30.0, selected=False)
            curve = _FakeCurve([k10, k20, k25, k40])
            record = CurveRecord(prop, None, curve)
            ctx = _make_context([record], falloff_radius=10.0)
            widget = _FakeRect()
            strategy = FCurveScaleStrategy(ctx, widget)
            transform = FCurveViewTransform(
                ticks_per_pixel=10.0,
                value_per_pixel=1.0,
                frame_ticks=100,
                plot_rect=(50.0, 10.0, 550.0, 360.0),
                signature=("test",),
                time_span=(0, 5000),
                value_at_y_zero=300.0,
            )

            session = _make_session(cursor=(100.0, 100.0), numeric=2.0)
            with mock.patch(
                "mobu_tools_manager.fcurves.scale.displayed_curve_records",
                return_value=(record,),
            ), mock.patch(
                "mobu_tools_manager.fcurves.scale.FCurveViewTransform.capture",
                return_value=transform,
            ), mock.patch(
                "mobu_tools_manager.fcurves.falloff.find_falloff_radius_widget",
                return_value=None,
            ):
                self.assertTrue(strategy.capture(session))

            self.assertEqual((1500.0, 10.0), (strategy.pivot_time, strategy.pivot_value))
            strategy.preview(session, {"cursor": (100.0, 100.0)})

            # Selected keys scale 2.0x from (1500, 10.0)
            self.assertEqual(500, int(k10.Time.Get()))
            self.assertAlmostEqual(-10.0, k10.Value, places=5)
            self.assertEqual(2500, int(k20.Time.Get()))
            self.assertAlmostEqual(30.0, k20.Value, places=5)
            # k25 (w=0.5) scales by eff = 1 + 0.5*(2-1) = 1.5x -> (1500 + 1000*1.5=3000, 10 + 4*1.5=16)
            self.assertEqual(3000, int(k25.Time.Get()))
            self.assertAlmostEqual(16.0, k25.Value, places=5)
            self.assertAlmostEqual(0.3333 * 1.5, k25.left_weight, places=4)
            # k40 (d=20f >= 10f) untouched
            self.assertEqual(4000, int(k40.Time.Get()))
            self.assertAlmostEqual(30.0, k40.Value, places=5)
        finally:
            _restore_pyfbsdk(saved_fb)

    def test_fcurve_rotate_applies_falloff_and_restores_mode_when_zeroed(self):
        saved_fb = _install_fake_pyfbsdk()
        try:
            prop = types.SimpleNamespace(Name="TX")
            k10 = _FakeKey(1000, 0.0, selected=True)
            k15 = _FakeKey(1500, 5.0, selected=False)
            k30 = _FakeKey(3000, 10.0, selected=False)
            curve = _FakeCurve([k10, k15, k30])
            record = CurveRecord(prop, None, curve)
            ctx = _make_context([record], falloff_radius=10.0)
            widget = _FakeRect()
            strategy = FCurveTangentRotateStrategy(ctx, widget)
            transform = FCurveViewTransform(
                ticks_per_pixel=10.0,
                value_per_pixel=1.0,
                frame_ticks=100,
                plot_rect=(50.0, 10.0, 550.0, 360.0),
                signature=("test",),
                time_span=(0, 5000),
                value_at_y_zero=300.0,
                derivative_scale=1.0,
            )

            session = _make_session(cursor=(100.0, 100.0), numeric=45.0)
            with mock.patch(
                "mobu_tools_manager.fcurves.rotate_tangents.displayed_curve_records",
                return_value=(record,),
            ), mock.patch(
                "mobu_tools_manager.fcurves.rotate_tangents.FCurveViewTransform.capture",
                return_value=transform,
            ), mock.patch(
                "mobu_tools_manager.fcurves.falloff.find_falloff_radius_widget",
                return_value=None,
            ):
                self.assertTrue(strategy.capture(session))

            strategy.derivative_scale = 1.0
            strategy.preview(session, {"cursor": (100.0, 100.0)})

            # Selected k10 rotates 45 deg -> tan(45) = 1.0
            self.assertAlmostEqual(1.0, k10.left_derivative, places=5)
            self.assertEqual(1, k10.tangent_mode)
            # Neighbor k15 (d=5f, R=10f -> w=0.5) rotates 22.5 deg -> tan(22.5)
            self.assertAlmostEqual(math.tan(math.radians(22.5)), k15.left_derivative, places=5)
            self.assertEqual(1, k15.tangent_mode)
            # Distant k30 untouched
            self.assertAlmostEqual(0.0, k30.left_derivative, places=6)
            self.assertEqual(0, k30.tangent_mode)

            # Scroll wheel down to 0.0 -> k15 restores exact Auto mode (0) and 0.0 derivative!
            strategy.handle_wheel(session, {"wheel_delta": -240, "control": True})
            self.assertEqual(0.0, strategy.falloff_radius)
            strategy.preview(session, {"cursor": (100.0, 100.0)})
            self.assertAlmostEqual(0.0, k15.left_derivative, places=6)
            self.assertEqual(0, k15.tangent_mode)
            self.assertFalse(k15.tangent_break)
            # Selected key k10 still stays rotated!
            self.assertAlmostEqual(1.0, k10.left_derivative, places=5)
        finally:
            _restore_pyfbsdk(saved_fb)

    def test_overlay_zones_merge_and_clamp_to_plot_rect(self):
        transform = FCurveViewTransform(
            ticks_per_pixel=10.0,
            value_per_pixel=1.0,
            frame_ticks=100,
            plot_rect=(50.0, 10.0, 550.0, 360.0),
            signature=("test",),
            time_span=(0, 5000),
            value_at_y_zero=300.0,
        )
        # Keys at 1000 and 1500 with radius 5 frames (500 ticks) overlap into [500, 2000]
        zones = build_falloff_overlay_zones(
            transform,
            (1000, 1500, 4000),
            5.0,
            100,
        )
        self.assertEqual(2, len(zones))
        self.assertAlmostEqual(100.0, zones[0][0], places=3)  # 50 + (500/5000)*500
        self.assertAlmostEqual(150.0, zones[0][2], places=3)  # span 1500 ticks -> 150 px

    def test_ocr_falloff_image_reads_rendered_numbers(self):
        try:
            from PySide6 import QtCore, QtGui, QtWidgets
        except ImportError:
            self.skipTest("PySide6 not available in this interpreter")
        app = QtWidgets.QApplication.instance()
        if app is None:
            app = QtWidgets.QApplication([])

        font = QtGui.QFont("Segoe UI", 8)
        for text, expected in (("0.00", 0.0), ("12.50", 12.5), ("150", 150.0)):
            image = QtGui.QImage(60, 18, QtGui.QImage.Format.Format_RGBA8888)
            image.fill(QtGui.QColor(92, 92, 92))
            painter = QtGui.QPainter(image)
            painter.setPen(QtGui.QColor(75, 75, 75))
            painter.drawRect(0, 0, 59, 17)
            painter.setFont(font)
            painter.setPen(QtGui.QColor(210, 210, 210))
            painter.drawText(
                QtCore.QRect(2, 1, 56, 16),
                QtCore.Qt.AlignmentFlag.AlignCenter,
                text,
            )
            painter.end()
            parsed = ocr_falloff_image(image, font)
            self.assertAlmostEqual(expected, parsed, places=2)


if __name__ == "__main__":
    unittest.main()
