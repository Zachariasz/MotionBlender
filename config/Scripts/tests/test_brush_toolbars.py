"""Unit and PySide widget tests for dedicated Brush & Foot Pin floating toolbars and unified launchers."""

from __future__ import absolute_import

import builtins
import types
import unittest
from unittest import mock

from mobu_tools_manager.fcurves.brush import (
    FCurveSmoothBrushController,
    stop_active_brush,
)
from mobu_tools_manager.fcurves.grab_brush import (
    FCurveGrabBrushController,
    stop_active_grab_brush,
)
from mobu_tools_manager.fcurves.settings import validate_fcurves_settings
from mobu_tools_manager.features import fcurve_brush as fcurve_brush_feature
from mobu_tools_manager.features import motion_path_brush as mp_brush_feature
from mobu_tools_manager.motion_path.foot_pin import (
    FootPinController,
    stop_active_foot_pin,
)
from mobu_tools_manager.motion_path.grab_brush import (
    MotionPathGrabBrushController,
    stop_active_motion_path_grab_brush,
)
from mobu_tools_manager.motion_path.settings import validate_motion_path_settings
from mobu_tools_manager.motion_path.smooth_brush import (
    MotionPathSmoothBrushController,
    stop_active_motion_path_smooth_brush,
)
from mobu_tools_manager.motion_path.trajectory import capture_motion_path_targets

from tests.test_foot_pin import (
    _FakeContext as _FootPinFakeContext,
    _FakeManager as _FootPinFakeManager,
    _make_dense_foot_target,
)
from tests.test_motion_path_brush import (
    _FakeContext as _MPFakeContext,
    _FakeManager as _MPFakeManager,
    _make_noisy_target as _make_mp_target,
)


def _try_qt():
    for pkg in ("PySide6", "PySide2"):
        try:
            mod = __import__(pkg, fromlist=["QtCore", "QtWidgets"])
            return mod.QtCore, mod.QtWidgets
        except Exception:
            continue
    return None, None


class _FakeControlBar(object):
    def __init__(self, rect=(800, 34, 400, 28)):
        self.rect = rect
        self.visible = True
        self.destroyed = False
        self.states = []
        self.positions = []

    def contains_global_point(self, global_pos):
        if not self.visible or self.destroyed or global_pos is None:
            return False
        x, y, w, h = self.rect
        gx, gy = float(global_pos[0]), float(global_pos[1])
        return x <= gx <= (x + w) and y <= gy <= (y + h)

    def update_state(self, **kwargs):
        self.states.append(dict(kwargs))

    def position_in_rect(self, rect):
        self.positions.append(tuple(rect))

    def show(self):
        self.visible = True

    def hide(self):
        self.visible = False

    def destroy(self):
        self.destroyed = True
        self.visible = False


class BrushSettingsLastModeTests(unittest.TestCase):
    def test_motion_path_settings_validates_brush_last_mode(self):
        defaults = validate_motion_path_settings()
        self.assertEqual("smooth", defaults["brush_last_mode"])
        self.assertEqual(
            "grab",
            validate_motion_path_settings({"brush_last_mode": "GRAB"})["brush_last_mode"],
        )
        with self.assertRaises(ValueError):
            validate_motion_path_settings({"brush_last_mode": "pinch"})

    def test_fcurves_settings_validates_brush_last_mode(self):
        defaults = validate_fcurves_settings()
        self.assertEqual("smooth", defaults["brush_last_mode"])
        self.assertEqual(
            "grab",
            validate_fcurves_settings({"brush_last_mode": "grab"})["brush_last_mode"],
        )
        with self.assertRaises(ValueError):
            validate_fcurves_settings({"brush_last_mode": "invalid"})


class UnifiedLauncherAndControllerToolbarTests(unittest.TestCase):
    def tearDown(self):
        stop_active_motion_path_smooth_brush()
        stop_active_motion_path_grab_brush()
        stop_active_foot_pin()
        stop_active_brush()
        stop_active_grab_brush()

    def test_motion_path_brush_persists_last_mode_and_unified_launcher_restores_it(self):
        model, _curves = _make_mp_target()
        ctx = _MPFakeContext([model])
        mgr = _MPFakeManager()
        targets = capture_motion_path_targets(ctx)

        orig_mgr = getattr(builtins, "_motionbuilder_tools_manager", None)
        builtins._motionbuilder_tools_manager = mgr
        try:
            with mock.patch(
                "mobu_tools_manager.features.motion_path_brush.resolve_viewer_surface_and_rect",
                return_value=(None, (0, 0, 1280, 720), None),
            ), mock.patch(
                "mobu_tools_manager.motion_path._base.resolve_viewer_surface_and_rect",
                return_value=(None, (0, 0, 1280, 720), None),
            ), mock.patch(
                "mobu_tools_manager.motion_path._base.capture_motion_path_targets",
                return_value=targets,
            ), mock.patch(
                "mobu_tools_manager.motion_path._base.capture_camera_state",
                return_value=(None, (0, 0, 1280, 720), None, None, [0.0, 0.0, -1.0]),
            ):
                # Default launch opens Smooth Brush
                ctrl1 = mp_brush_feature.execute(ctx)
                self.assertIsInstance(ctrl1, MotionPathSmoothBrushController)
                self.assertTrue(mp_brush_feature.quick_favorite_checked(ctx))
                self.assertEqual("smooth", mgr.motion_path_settings()["brush_last_mode"])

                # Switching via Tab opens Grab Brush and persists brush_last_mode='grab'
                ctrl1.handle_input({"type": "key_press", "key": "TAB", "auto_repeat": False})
                self.assertFalse(ctrl1.active)
                self.assertTrue(mp_brush_feature.quick_favorite_checked(ctx))
                self.assertEqual("grab", mgr.motion_path_settings()["brush_last_mode"])

                # Calling unified feature again toggles OFF
                res_off = mp_brush_feature.execute(ctx)
                self.assertIsNone(res_off)
                self.assertFalse(mp_brush_feature.quick_favorite_checked(ctx))

                # Calling unified feature again restores Grab Brush!
                ctrl2 = mp_brush_feature.execute(ctx)
                self.assertIsInstance(ctrl2, MotionPathGrabBrushController)
                self.assertTrue(mp_brush_feature.quick_favorite_checked(ctx))
                mp_brush_feature.close()
                self.assertFalse(mp_brush_feature.quick_favorite_checked(ctx))
        finally:
            if orig_mgr is None:
                try:
                    delattr(builtins, "_motionbuilder_tools_manager")
                except Exception:
                    pass
            else:
                builtins._motionbuilder_tools_manager = orig_mgr

    def test_motion_path_brush_toolbar_callbacks_and_pass_through(self):
        model, _curves = _make_mp_target()
        ctx = _MPFakeContext([model])
        mgr = _MPFakeManager()
        targets = capture_motion_path_targets(ctx)

        with mock.patch(
            "mobu_tools_manager.motion_path._base.resolve_viewer_surface_and_rect",
            return_value=(None, (0, 0, 1280, 720), None),
        ), mock.patch(
            "mobu_tools_manager.motion_path._base.capture_camera_state",
            return_value=(None, (0, 0, 1280, 720), None, None, [0.0, 0.0, -1.0]),
        ):
            ctrl = MotionPathSmoothBrushController(
                ctx, manager=mgr, initial_targets=targets
            )
            self.assertTrue(ctrl.start())
            self.assertFalse(ctrl._cursor_claimed)
            fake_bar = _FakeControlBar(rect=(800, 34, 420, 28))
            ctrl._control_bar = fake_bar

            # Hovering/clicking over control bar passes through to Qt
            self.assertTrue(
                ctrl.should_pass_through(
                    {"type": "mouse_press", "button": "left", "cursor": (850.0, 44.0)}
                )
            )
            self.assertFalse(
                ctrl.should_pass_through(
                    {"type": "mouse_press", "button": "left", "cursor": (200.0, 200.0)}
                )
            )

            # Hovering over bar omits brush_circle in overlay status
            ctrl._cursor_global = (850.0, 44.0)
            ctrl._update_overlay()
            self.assertNotIn("brush_circle", ctx.overlays.overlay.statuses[-1])

            # Toolbar callbacks mutate settings & state identically to hotkeys
            start_r = ctrl.radius_px
            ctrl._toolbar_radius_up()
            self.assertEqual(start_r + 5, ctrl.radius_px)
            ctrl._toolbar_radius_down()
            self.assertEqual(start_r, ctrl.radius_px)
            ctrl._toolbar_cycle_radius()
            self.assertEqual(90, ctrl.radius_px)

            ctrl._toolbar_strength_up()
            self.assertAlmostEqual(0.40, ctrl.strength, places=2)
            ctrl._toolbar_cycle_strength()
            self.assertAlmostEqual(0.60, ctrl.strength, places=2)

            ctrl._cycle_axis_preset()
            self.assertEqual("AXIS X", ctrl.axis_constraint.label)
            ctrl._cycle_window_preset()
            self.assertTrue(ctrl.window_enabled)
            self.assertEqual(15, ctrl.window_frames)
            ctrl._toggle_lock_selected()
            self.assertTrue(ctrl.lock_selected)
            ctrl._toggle_auto_tangents()
            self.assertFalse(ctrl.auto_tangents)
            ctrl._toggle_loop_pin()
            self.assertFalse(ctrl.loop_pin_endpoints)

            ctrl.stop()
            self.assertTrue(fake_bar.destroyed)

    def test_foot_pin_toolbar_callbacks_and_pass_through(self):
        target = _make_dense_foot_target(frame_ticks=100, floor_offset=2.0)
        ctx = _FootPinFakeContext(initial_ticks=500)
        mgr = _FootPinFakeManager()
        with mock.patch(
            "mobu_tools_manager.motion_path._base.resolve_viewer_surface_and_rect",
            return_value=(None, (0, 0, 1280, 720), None),
        ), mock.patch(
            "mobu_tools_manager.motion_path._base.capture_camera_state",
            return_value=(None, (0, 0, 1280, 720), None, None, [0.0, 0.0, -1.0]),
        ):
            ctrl = FootPinController(ctx, manager=mgr, initial_targets=(target,))
            self.assertTrue(ctrl.start())
            fake_bar = _FakeControlBar(rect=(700, 34, 520, 28))
            ctrl._control_bar = fake_bar

            # Pass-through over toolbar even though point is inside Viewer rect!
            self.assertTrue(
                ctrl.should_pass_through(
                    {"type": "mouse_press", "button": "left", "cursor": (750.0, 45.0)}
                )
            )
            self.assertFalse(
                ctrl.should_pass_through(
                    {"type": "mouse_press", "button": "left", "cursor": (200.0, 200.0)}
                )
            )

            # Brush controls
            ctrl._toolbar_radius_up()
            self.assertEqual(60, ctrl.radius_px)
            ctrl._toolbar_snap_up()
            self.assertAlmostEqual(16.0, ctrl.floor_snap_range, places=2)
            ctrl._toolbar_falloff_up()
            self.assertEqual(5, ctrl.falloff_frames)
            ctrl._toolbar_toggle_rotation()
            self.assertTrue(ctrl.lock_rotation)
            ctrl._toolbar_toggle_tangents()
            self.assertFalse(ctrl.auto_tangents)
            ctrl._toolbar_floor_up()
            self.assertAlmostEqual(1.0, ctrl.floor_y, places=2)
            ctrl._toolbar_floor_zero()
            self.assertAlmostEqual(0.0, ctrl.floor_y, places=2)

            # Switch to Click+Range mode via toolbar
            ctrl._toolbar_toggle_mode()
            self.assertEqual("click_range", ctrl.mode)
            self.assertTrue(ctrl.staged)

            # Adjust range & flip side via toolbar
            ctrl._toolbar_range_up()
            self.assertEqual(1, ctrl._fwd_frames)
            ctrl._toolbar_flip_side()
            self.assertEqual("backward", ctrl._active_range_side)
            ctrl._toolbar_range_up()
            self.assertEqual(1, ctrl._bwd_frames)

            # Axis precision toggle via toolbar
            ctrl._toolbar_axis_x()
            self.assertEqual("x", ctrl._axis_move_axis)
            ctrl._toolbar_axis_z()
            self.assertEqual("z", ctrl._axis_move_axis)
            ctrl._toolbar_axis_z()
            self.assertIsNone(ctrl._axis_move_axis)

            # Discard staged then re-snap via toolbar
            ctrl._toolbar_cancel_staged()
            self.assertFalse(ctrl.staged)
            ctrl._toolbar_snap_under_foot()
            self.assertTrue(ctrl.staged)
            ctrl._toolbar_apply_staged()
            self.assertFalse(ctrl.staged)

            ctrl.stop()
            self.assertTrue(fake_bar.destroyed)

    def test_fcurve_unified_brush_launcher_and_strength_hotkeys(self):
        from tests.test_fcurve_grab_brush import (
            FakeCurve,
            KeyState,
            _make_context,
            _make_surface,
        )

        states = [KeyState(100, 0.0, False), KeyState(200, 10.0, False), KeyState(300, 0.0, False)]
        curve = FakeCurve(states)
        prop = types.SimpleNamespace(
            Name="Tx",
            GetAnimationNode=lambda: types.SimpleNamespace(Nodes=(), FCurve=curve),
            GetSubMemberCount=lambda: 1,
        )
        surface = _make_surface()
        ctx = _make_context(prop)
        saved_store = dict(validate_fcurves_settings())
        mgr = types.SimpleNamespace(
            fcurves_settings=lambda: dict(saved_store),
            update_fcurves_settings=lambda u: saved_store.update(u),
        )
        orig_mgr = getattr(builtins, "_motionbuilder_tools_manager", None)
        builtins._motionbuilder_tools_manager = mgr
        try:
            fake_transform = types.SimpleNamespace(
                plot_rect=(40.0, 20.0, 760.0, 460.0),
                ticks_per_pixel=1.0,
                value_per_pixel=0.1,
                frame_ticks=100,
                snapshot_digest="d1",
                sdk_time_span=(0, 400),
                time_to_local_x=lambda t: 100.0 + float(t),
                value_to_local_y=lambda v: 200.0 - float(v),
                local_x_to_time=lambda x: float(x) - 100.0,
            )
            with mock.patch(
                "mobu_tools_manager.fcurves.brush.FCurveViewTransform.capture",
                return_value=fake_transform,
            ), mock.patch(
                "mobu_tools_manager.fcurves.grab_brush.FCurveViewTransform.capture",
                return_value=fake_transform,
            ), mock.patch(
                "mobu_tools_manager.fcurves.brush.displayed_curve_records",
                return_value=(),
            ), mock.patch(
                "mobu_tools_manager.fcurves.grab_brush.displayed_curve_records",
                return_value=(),
            ):
                inv = {"domain": "fcurve", "surface": surface}
                ctrl1 = fcurve_brush_feature.execute(ctx, invocation=inv)
                self.assertIsInstance(ctrl1, FCurveSmoothBrushController)
                self.assertTrue(fcurve_brush_feature.quick_favorite_checked(ctx))
                self.assertEqual("smooth", saved_store["brush_last_mode"])

                # Strength hotkey +/- works on FCurve Smooth Brush
                ctrl1.handle_input({"type": "key_press", "key": "=", "auto_repeat": False})
                self.assertAlmostEqual(0.40, ctrl1.strength, places=2)
                ctrl1.handle_input({"type": "key_press", "key": "-", "auto_repeat": False})
                self.assertAlmostEqual(0.35, ctrl1.strength, places=2)

                # Switch via Tab to Grab Brush -> persists 'grab'
                ctrl1.handle_input({"type": "key_press", "key": "TAB", "auto_repeat": False})
                self.assertEqual("grab", saved_store["brush_last_mode"])
                self.assertTrue(fcurve_brush_feature.quick_favorite_checked(ctx))

                # Toggle OFF via unified launcher
                self.assertIsNone(fcurve_brush_feature.execute(ctx, invocation=inv))
                self.assertFalse(fcurve_brush_feature.quick_favorite_checked(ctx))

                # Relaunch restores Grab Brush!
                ctrl2 = fcurve_brush_feature.execute(ctx, invocation=inv)
                self.assertIsInstance(ctrl2, FCurveGrabBrushController)
                self.assertFalse(ctrl2._cursor_claimed)
                fake_bar = _FakeControlBar(rect=(500, 8, 280, 28))
                ctrl2._control_bar = fake_bar
                self.assertTrue(
                    ctrl2.should_pass_through(
                        {"type": "mouse_press", "button": "left", "cursor": (550.0, 20.0)}
                    )
                )
                fcurve_brush_feature.close()
                self.assertTrue(fake_bar.destroyed)
        finally:
            if orig_mgr is None:
                try:
                    delattr(builtins, "_motionbuilder_tools_manager")
                except Exception:
                    pass
            else:
                builtins._motionbuilder_tools_manager = orig_mgr


QtCore, QtWidgets = _try_qt()


@unittest.skipIf(QtWidgets is None, "PySide6/PySide2 unavailable in plain Python")
class PySideFloatingToolbarWidgetTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls._app = QtWidgets.QApplication.instance()
        if cls._app is None:
            cls._app = QtWidgets.QApplication([])

    def _no_focus_value(self):
        fp = getattr(QtCore.Qt, "FocusPolicy", QtCore.Qt)
        return getattr(fp, "NoFocus")

    def test_motion_path_brush_control_bar_nofocus_states_and_callbacks(self):
        from mobu_tools_manager.motion_path.toolbar import (
            MotionPathBrushControlBar,
            sweep_stale_motion_path_toolbars,
        )

        called = []
        bar = MotionPathBrushControlBar(
            callbacks={
                "switch_mode": lambda: called.append("switch_mode"),
                "radius_up": lambda: called.append("radius_up"),
                "cycle_falloff": lambda: called.append("cycle_falloff"),
                "cycle_axis": lambda: called.append("cycle_axis"),
                "cycle_window": lambda: called.append("cycle_window"),
                "toggle_lock": lambda: called.append("toggle_lock"),
                "toggle_tangents": lambda: called.append("toggle_tangents"),
                "toggle_loop_pin": lambda: called.append("toggle_loop_pin"),
                "close": lambda: called.append("close"),
            }
        )
        try:
            no_focus = self._no_focus_value()
            self.assertEqual(no_focus, bar.widget.focusPolicy())
            for btn in bar.widget.findChildren(QtWidgets.QPushButton):
                self.assertEqual(no_focus, btn.focusPolicy())

            bar.update_state(
                mode="smooth",
                target_labels=("LeftFootEffector",),
                radius_px=65,
                strength=0.45,
                axis_label="XZ",
                window_enabled=True,
                window_frames=30,
                lock_selected=True,
                locked_count=4,
                auto_tangents=True,
                has_loop=True,
                loop_pin_endpoints=True,
            )
            self.assertEqual("Smooth", bar.btn_mode.text())
            self.assertEqual("R:65", bar.btn_radius.text())
            self.assertEqual("Str:45%", bar.btn_strength.text())
            self.assertFalse(bar.btn_strength.isHidden())
            self.assertTrue(bar.btn_falloff.isHidden())
            self.assertFalse(bar.btn_loop_pin.isHidden())
            self.assertEqual("Lock(4)", bar.btn_lock.text())
            self.assertEqual("±30f", bar.btn_window.text())

            bar.update_state(mode="grab", falloff="sphere", axis_label="ALL XYZ", has_loop=False)
            self.assertEqual("Grab", bar.btn_mode.text())
            self.assertEqual("Free", bar.btn_axis.text())
            self.assertEqual("false", bar.btn_axis.property("active"))
            self.assertTrue(bar.btn_strength.isHidden())
            self.assertFalse(bar.btn_falloff.isHidden())
            self.assertEqual("Sphere", bar.btn_falloff.text())
            self.assertTrue(bar.btn_loop_pin.isHidden())

            bar.btn_mode.click()
            bar.btn_radius_up.click()
            bar.btn_falloff.click()
            bar.btn_close.click()
            self.assertEqual(
                ["switch_mode", "radius_up", "cycle_falloff", "close"],
                called,
            )

            bar.position_in_rect((100, 50, 1000, 600))
            bar.show()
            geom = bar.widget.geometry()
            self.assertGreaterEqual(geom.x(), 108)
            self.assertLessEqual(geom.x() + geom.width(), 1100)
            self.assertTrue(
                bar.contains_global_point((geom.x() + 10, geom.y() + 10))
            )
            self.assertFalse(
                bar.contains_global_point((geom.x() - 20, geom.y() - 20))
            )
        finally:
            bar.destroy()
            self.assertIsNone(bar.widget)
            sweep_stale_motion_path_toolbars()

    def test_foot_pin_control_bar_modes_staged_visibility_and_nofocus(self):
        from mobu_tools_manager.motion_path.toolbar import FootPinControlBar

        called = []
        bar = FootPinControlBar(
            callbacks={
                "toggle_mode": lambda: called.append("toggle_mode"),
                "snap_under_foot": lambda: called.append("snap_under_foot"),
                "flip_side": lambda: called.append("flip_side"),
                "floor_pick": lambda: called.append("floor_pick"),
                "apply_staged": lambda: called.append("apply_staged"),
                "close": lambda: called.append("close"),
            }
        )
        try:
            no_focus = self._no_focus_value()
            for btn in bar.widget.findChildren(QtWidgets.QPushButton):
                self.assertEqual(no_focus, btn.focusPolicy())

            bar.update_state(mode="brush", staged=False, radius_px=75, floor_y=-0.0, floor_snap_range=20.0)
            self.assertEqual("Y:0.0", bar.btn_floor_y.text())
            self.assertFalse(bar.btn_radius.isHidden())
            self.assertFalse(bar.btn_snap.isHidden())
            self.assertTrue(bar.btn_side.isHidden())
            self.assertTrue(bar.btn_apply.isHidden())

            bar.update_state(mode="click_range", staged=False)
            self.assertTrue(bar.btn_radius.isHidden())
            self.assertFalse(bar.btn_snap_foot.isHidden())
            self.assertTrue(bar.btn_side.isHidden())

            bar.update_state(
                mode="click_range",
                staged=True,
                bwd_frames=3,
                fwd_frames=9,
                active_range_side="backward",
                axis_move_axis="z",
                floor_y=2.5,
                falloff_frames=6,
                lock_rotation=True,
            )
            self.assertTrue(bar.btn_snap_foot.isHidden())
            self.assertFalse(bar.btn_side.isHidden())
            self.assertEqual("<- BWD", bar.btn_side.text())
            self.assertEqual("-3..+9f", bar.btn_range.text())
            self.assertEqual("Y:2.5", bar.btn_floor_y.text())
            self.assertEqual("Fall:6f", bar.btn_falloff.text())
            self.assertFalse(bar.btn_apply.isHidden())
            self.assertEqual("true", bar.btn_axis_z.property("active"))

            bar.btn_mode.click()
            bar.btn_floor_pick.click()
            bar.btn_apply.click()
            self.assertEqual(["toggle_mode", "floor_pick", "apply_staged"], called)
        finally:
            bar.destroy()

    def test_fcurve_brush_control_bar_modes_and_nofocus(self):
        from mobu_tools_manager.fcurves.brush_toolbar import FCurveBrushControlBar

        called = []
        bar = FCurveBrushControlBar(
            callbacks={
                "switch_mode": lambda: called.append("switch_mode"),
                "cycle_axis": lambda: called.append("cycle_axis"),
                "toggle_shape": lambda: called.append("toggle_shape"),
                "sync_view": lambda: called.append("sync_view"),
            }
        )
        try:
            no_focus = self._no_focus_value()
            for btn in bar.widget.findChildren(QtWidgets.QPushButton):
                self.assertEqual(no_focus, btn.focusPolicy())

            bar.update_state(tool_mode="smooth", reach_mode="1d_time", desynced=True)
            self.assertEqual("Smooth", bar.btn_mode.text())
            self.assertFalse(bar.btn_strength.isHidden())
            self.assertTrue(bar.btn_axis.isHidden())
            self.assertEqual("1D", bar.btn_shape.text())
            self.assertEqual("true", bar.btn_sync.property("warn"))

            bar.update_state(tool_mode="grab", falloff="linear", axis_lock="y")
            self.assertEqual("Grab", bar.btn_mode.text())
            self.assertTrue(bar.btn_strength.isHidden())
            self.assertFalse(bar.btn_axis.isHidden())
            self.assertEqual("Y:Val", bar.btn_axis.text())

            bar.btn_mode.click()
            bar.btn_axis.click()
            bar.btn_shape.click()
            bar.btn_sync.click()
            self.assertEqual(
                ["switch_mode", "cycle_axis", "toggle_shape", "sync_view"],
                called,
            )
        finally:
            bar.destroy()


if __name__ == "__main__":
    unittest.main()
