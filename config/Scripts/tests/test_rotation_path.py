"""Offline unit tests for 3D Rotation Motion Path math, settings, sampling, and controller."""

from __future__ import absolute_import

import math
import unittest
from unittest import mock

from mobu_tools_manager.rotation_path.controller import (
    RotationPathController,
    active_rotation_path,
    build_rotation_overlay_payload,
    stop_active_rotation_path,
    toggle_rotation_path,
)
from mobu_tools_manager.rotation_path.editing import RotationEditTarget
from mobu_tools_manager.rotation_path.math_ops import (
    DEFAULT_BONE_LENGTH,
    EULER_ORDERS,
    IDENTITY_MAT3,
    angular_speed_color,
    axis_angle_mat3,
    capture_ribbon_brush_weights,
    compute_rotation_geometry,
    compute_rotation_glitch_scores,
    compute_rotation_smooth_step,
    detect_bone_aim_and_up,
    euler_to_mat3,
    find_glitch_peak_indices,
    find_nearest_sample_index,
    geodesic_angle_deg,
    glitch_severity_color,
    mat3_log_deg,
    mat3_mul,
    mat3_to_euler,
    orthonormalize_mat3,
    slerp_mat3,
    swing_delta_mat3,
    vec_dot,
    vec_len,
)
from mobu_tools_manager.rotation_path.sampling import (
    RotationTrackCache,
    sample_rotation_tracks,
)
from mobu_tools_manager.rotation_path.settings import (
    DEFAULTS,
    validate_rotation_path_settings,
)


def _rot_x(deg):
    rad = math.radians(deg)
    c, s = math.cos(rad), math.sin(rad)
    return (
        (1.0, 0.0, 0.0),
        (0.0, c, -s),
        (0.0, s, c),
    )


def _rot_y(deg):
    rad = math.radians(deg)
    c, s = math.cos(rad), math.sin(rad)
    return (
        (c, 0.0, s),
        (0.0, 1.0, 0.0),
        (-s, 0.0, c),
    )


def _rot_z(deg):
    rad = math.radians(deg)
    c, s = math.cos(rad), math.sin(rad)
    return (
        (c, -s, 0.0),
        (s, c, 0.0),
        (0.0, 0.0, 1.0),
    )


class _FakeTime(object):
    def __init__(self, ticks):
        self._ticks = int(ticks)

    def Get(self):
        return self._ticks


class _FakeModel(object):
    def __init__(self, name, pose_fn, parent=None, children=()):
        self.Name = name
        self.LongName = "Rig:" + name
        self.Parent = parent
        self.Children = list(children)
        self.Translation = (0.0, 0.0, 0.0)
        self.Rotation = None
        self._pose_fn = pose_fn
        self._current_ticks = 0
        self._valid = True

    def IsValid(self):
        return self._valid

    def get_world_mat3_and_pos(self):
        return self._pose_fn(self._current_ticks)


class _FakePlayer(object):
    def __init__(self, start_ticks, stop_ticks, models, system):
        self.LoopStart = _FakeTime(start_ticks)
        self.LoopStop = _FakeTime(stop_ticks)
        self.IsPlaying = False
        self._models = models
        self._system = system

    def Goto(self, fb_time):
        ticks = fb_time.Get() if hasattr(fb_time, "Get") else int(fb_time)
        self._system.LocalTime = _FakeTime(ticks)
        for m in self._models:
            m._current_ticks = ticks


class _FakeScene(object):
    def Evaluate(self):
        return None


class _FakeTake(object):
    def __init__(self, name="Take 001"):
        self.Name = name

    def GetCurrentLayer(self):
        return 0

    def GetLayer(self, idx):
        del idx
        return None


class _FakeSystem(object):
    def __init__(self, initial_ticks=0):
        self.LocalTime = _FakeTime(initial_ticks)
        self.CurrentTake = _FakeTake()


class _FakeSelection(object):
    def __init__(self, models):
        self.models = tuple(models)

    def snapshot(self):
        return self.models


class _FakeUndoTx(object):
    def __init__(self, label):
        self.label = label
        self.props = []
        self.committed = False
        self.cancelled = False

    def add_property(self, prop):
        self.props.append(prop)

    def commit(self):
        self.committed = True

    def cancel(self):
        self.cancelled = True


class _FakeUndo(object):
    def __init__(self):
        self.last_tx = None

    def begin(self, label):
        self.last_tx = _FakeUndoTx(label)
        return self.last_tx


class _FakeEval(object):
    def __init__(self):
        self.calls = 0

    def request(self):
        self.calls += 1

    def request_fcurve(self):
        self.calls += 1


class _FakeInput(object):
    def __init__(self):
        self.owner = None
        self.callback = None
        self.cancel_cb = None
        self.guards = []

    def claim(self, owner, cb, cancel_cb, surface=None):
        del surface
        self.owner = owner
        self.callback = cb
        self.cancel_cb = cancel_cb

    def release(self, owner):
        if self.owner is owner:
            self.owner = None
            self.callback = None
            self.cancel_cb = None

    def arm_terminal_guard(self, button):
        self.guards.append(button)

    def rebind_surface(self, owner, surface):
        del owner, surface
        return True

    def cursor_position(self):
        return (400.0, 300.0)

    def mouse_button_down(self, button):
        del button
        return False


class _FakeOverlays(object):
    def __init__(self):
        self.cursor_owner = None

    def claim_cursor(self, owner, surface, style):
        del surface, style
        self.cursor_owner = owner
        return True

    def release_cursor(self, owner):
        if self.cursor_owner is owner:
            self.cursor_owner = None


class _FakeKey(object):
    def __init__(self, ticks, value):
        self.Time = _FakeTime(ticks)
        self.Value = float(value)
        self.Selected = False
        self.Interpolation = "kFBInterpolationCubic"
        self.TangentMode = "kFBTangentModeAuto"
        self.TangentBreak = False


class _FakeCurve(object):
    def __init__(self, times_values):
        self.Keys = [_FakeKey(t, v) for t, v in times_values]
        self._left_d = [0.0] * len(self.Keys)
        self._right_d = [0.0] * len(self.Keys)
        self.PreExtrapolationMode = None
        self.PostExtrapolationMode = None
        self.PreExtrapolationCount = 0
        self.PostExtrapolationCount = 0

    def KeyGetTime(self, i):
        return self.Keys[i].Time

    def KeyGetValue(self, i):
        return self.Keys[i].Value

    def KeyGetSelected(self, i):
        return self.Keys[i].Selected

    def KeyGetTangentMode(self, i):
        return self.Keys[i].TangentMode

    def KeySetTangentMode(self, i, mode):
        self.Keys[i].TangentMode = mode

    def KeyGetTangentBreak(self, i):
        return self.Keys[i].TangentBreak

    def KeySetTangentBreak(self, i, val):
        self.Keys[i].TangentBreak = bool(val)

    def KeyGetTangentWeightMode(self, i):
        del i
        return None

    def KeyGetLeftDerivative(self, i):
        return self._left_d[i]

    def KeyGetRightDerivative(self, i):
        return self._right_d[i]

    def KeySetLeftDerivative(self, i, val):
        self._left_d[i] = float(val)

    def KeySetRightDerivative(self, i, val):
        self._right_d[i] = float(val)

    def KeyGetLeftTangentWeight(self, i):
        del i
        return 0.0

    def KeyGetRightTangentWeight(self, i):
        del i
        return 0.0

    def Evaluate(self, fb_time):
        t = fb_time.Get() if hasattr(fb_time, "Get") else int(fb_time)
        if not self.Keys:
            return 0.0
        if t <= self.Keys[0].Time.Get():
            return self.Keys[0].Value
        if t >= self.Keys[-1].Time.Get():
            return self.Keys[-1].Value
        for i in range(len(self.Keys) - 1):
            t0 = self.Keys[i].Time.Get()
            t1 = self.Keys[i + 1].Time.Get()
            if t0 <= t <= t1:
                a = float(t - t0) / float(max(1, t1 - t0))
                return self.Keys[i].Value + a * (
                    self.Keys[i + 1].Value - self.Keys[i].Value
                )
        return self.Keys[-1].Value


class _FakeAnimNode(object):
    def __init__(self, name, curve=None, nodes=()):
        self.Name = name
        self.FCurve = curve
        self.Nodes = list(nodes)


class _FakeRotProp(object):
    def __init__(self, owner, x_tv, y_tv, z_tv):
        self._owner = owner
        self._node = _FakeAnimNode(
            "Lcl Rotation",
            nodes=(
                _FakeAnimNode("X", _FakeCurve(x_tv)),
                _FakeAnimNode("Y", _FakeCurve(y_tv)),
                _FakeAnimNode("Z", _FakeCurve(z_tv)),
            ),
        )

    def GetOwner(self):
        return self._owner

    def GetAnimationNode(self):
        return self._node


class _FakeContext(object):
    def __init__(self, models, start_ticks=0, stop_ticks=100, current_ticks=50):
        self.system = _FakeSystem(current_ticks)
        self.current_take = self.system.CurrentTake
        self.scene = _FakeScene()
        self.player_control = _FakePlayer(
            start_ticks, stop_ticks, models, self.system
        )
        self.selection = _FakeSelection(models)
        self.undo = _FakeUndo()
        self.evaluation = _FakeEval()
        self.input = _FakeInput()
        self.overlays = _FakeOverlays()
        self.observers = []
        self.time_observers = []
        self.rotation_path_settings = dict(DEFAULTS)

    def add_ui_event_observer(self, cb):
        self.observers.append(cb)

    def remove_ui_event_observer(self, cb):
        if cb in self.observers:
            self.observers.remove(cb)

    def add_time_change_observer(self, cb):
        if cb not in self.time_observers:
            self.time_observers.append(cb)

    def remove_time_change_observer(self, cb):
        if cb in self.time_observers:
            self.time_observers.remove(cb)

    def notify_time_changed(self, source=None):
        for cb in tuple(self.time_observers):
            cb(source)


class _FakeOverlay(object):
    def __init__(self, parent_window=None):
        self.parent_window = parent_window
        self.rect = None
        self.visible = False
        self.destroyed = False
        self.payload = ()
        self.brush_state = {}

    def set_rect(self, rect):
        self.rect = tuple(rect)

    def update_payload(self, payload, brush_state=None, repaint_immediately=False):
        del repaint_immediately
        self.payload = tuple(payload)
        self.brush_state = dict(brush_state or {})

    def update_brush_state(self, brush_state):
        self.brush_state = dict(brush_state or {})

    def raise_top(self):
        return None

    def show(self):
        self.visible = True

    def hide(self):
        self.visible = False

    def is_visible(self):
        return self.visible

    def destroy(self):
        self.visible = False
        self.destroyed = True


class _FakeControlBar(object):
    def __init__(self, callbacks, parent_window=None):
        self.callbacks = dict(callbacks)
        self.parent_window = parent_window
        self.rect = None
        self.visible = False
        self.destroyed = False
        self.last_state = None
        self.widget = None

    def update_state(
        self,
        settings,
        track_labels=(),
        pinned=False,
        edit_mode="view",
        has_loop=False,
        loop_pin_endpoints=True,
    ):
        self.last_state = (
            dict(settings),
            tuple(track_labels),
            bool(pinned),
            str(edit_mode),
        )
        self.last_loop_state = (bool(has_loop), bool(loop_pin_endpoints))

    def position_in_rect(self, rect):
        self.rect = tuple(rect)

    def update_brush_state(self, brush_state):
        self.brush_state = dict(brush_state or {})

    def raise_top(self):
        return None

    def show(self):
        self.visible = True

    def hide(self):
        self.visible = False

    def destroy(self):
        self.visible = False
        self.destroyed = True


class RotationPathMathTests(unittest.TestCase):
    def test_orthonormalize_mat3_scaled_matrix_recovers_unit_so3(self):
        scaled = (
            (3.0, 0.0, 0.0),
            (0.0, 0.0, -2.5),
            (0.0, 4.0, 0.0),
        )
        r = orthonormalize_mat3(scaled)
        col_x = (r[0][0], r[1][0], r[2][0])
        col_y = (r[0][1], r[1][1], r[2][1])
        col_z = (r[0][2], r[1][2], r[2][2])
        self.assertAlmostEqual(1.0, vec_len(col_x), places=6)
        self.assertAlmostEqual(1.0, vec_len(col_y), places=6)
        self.assertAlmostEqual(1.0, vec_len(col_z), places=6)
        self.assertAlmostEqual(0.0, vec_dot(col_x, col_y), places=6)
        self.assertAlmostEqual(0.0, vec_dot(col_y, col_z), places=6)
        self.assertAlmostEqual(0.0, vec_dot(col_x, col_z), places=6)

    def test_detect_bone_aim_and_up_auto_uses_child_offset_and_orthogonal_up(self):
        aim, up, length = detect_bone_aim_and_up(
            child_local_offset=(0.0, 24.0, 0.0),
            aim_axis="auto",
        )
        self.assertAlmostEqual(0.0, aim[0], places=6)
        self.assertAlmostEqual(1.0, aim[1], places=6)
        self.assertAlmostEqual(0.0, aim[2], places=6)
        self.assertAlmostEqual(24.0, length, places=6)
        self.assertAlmostEqual(0.0, vec_dot(aim, up), places=6)
        self.assertAlmostEqual(1.0, vec_len(up), places=6)

    def test_detect_bone_aim_and_up_manual_axis_falls_back_to_default_length(self):
        aim, up, length = detect_bone_aim_and_up(
            child_local_offset=None,
            aim_axis="-z",
        )
        self.assertEqual((0.0, 0.0, -1.0), aim)
        self.assertAlmostEqual(DEFAULT_BONE_LENGTH, length, places=6)
        self.assertAlmostEqual(0.0, vec_dot(aim, up), places=6)

    def test_geodesic_angle_deg_exact_angles_without_gimbal_wrap(self):
        self.assertAlmostEqual(0.0, geodesic_angle_deg(IDENTITY_MAT3, IDENTITY_MAT3), places=5)
        self.assertAlmostEqual(90.0, geodesic_angle_deg(IDENTITY_MAT3, _rot_y(90.0)), places=5)
        self.assertAlmostEqual(180.0, geodesic_angle_deg(IDENTITY_MAT3, _rot_x(180.0)), places=5)
        # Crossing +/-180 deg boundary (175 -> -175) should measure 10 deg, not 350 deg
        self.assertAlmostEqual(10.0, geodesic_angle_deg(_rot_z(175.0), _rot_z(-175.0)), places=5)

    def test_compute_rotation_geometry_world_vs_pivot_vs_local(self):
        positions = ((0.0, 0.0, 0.0), (10.0, 0.0, 0.0), (20.0, 0.0, 0.0))
        parent_rots = (_rot_y(0.0), _rot_y(45.0), _rot_y(90.0))
        # Bone has ZERO local rotation (matches parent exactly at all frames)
        world_rots = parent_rots

        g_world = compute_rotation_geometry(
            positions, world_rots, parent_rots, space_mode="world", current_index=1, length=10.0
        )
        self.assertAlmostEqual(10.0, g_world["tip_points"][0][0], places=5)
        self.assertAlmostEqual(20.0, g_world["tip_points"][2][0], places=5)
        self.assertAlmostEqual(-10.0, g_world["tip_points"][2][2], places=5)

        g_pivot = compute_rotation_geometry(
            positions, world_rots, parent_rots, space_mode="pivot", current_index=1, length=10.0
        )
        # All anchors stay at positions[1] = (10, 0, 0)
        for anchor in g_pivot["anchors"]:
            self.assertEqual((10.0, 0.0, 0.0), anchor)
        self.assertAlmostEqual(45.0, g_pivot["angular_speeds_deg"][0], places=4)

        g_local = compute_rotation_geometry(
            positions, world_rots, parent_rots, space_mode="local", current_index=1, length=10.0
        )
        # Local rotation is constant identity -> zero angular speed and identical tips
        self.assertAlmostEqual(0.0, g_local["angular_speeds_deg"][0], places=4)
        self.assertAlmostEqual(0.0, g_local["angular_speeds_deg"][1], places=4)
        for c in range(3):
            self.assertAlmostEqual(
                g_local["tip_points"][0][c],
                g_local["tip_points"][2][c],
                places=5,
            )

    def test_compute_rotation_geometry_twist_rotates_ribbon_wings_while_tip_stays_fixed(self):
        positions = ((0.0, 0.0, 0.0), (0.0, 0.0, 0.0))
        # Pure twist around local X aim axis by 90 deg
        rots = (IDENTITY_MAT3, _rot_x(90.0))
        geom = compute_rotation_geometry(
            positions,
            rots,
            space_mode="world",
            current_index=0,
            aim_vec=(1.0, 0.0, 0.0),
            up_vec=(0.0, 1.0, 0.0),
            length=10.0,
            ribbon_width_ratio=0.2,
        )
        # Tip stays at (10, 0, 0)
        self.assertAlmostEqual(10.0, geom["tip_points"][0][0], places=5)
        self.assertAlmostEqual(10.0, geom["tip_points"][1][0], places=5)
        # Wing rotates from +Y to +Z
        self.assertAlmostEqual(2.0, geom["ribbon_left"][0][1], places=5)
        self.assertAlmostEqual(0.0, geom["ribbon_left"][0][2], places=5)
        self.assertAlmostEqual(0.0, geom["ribbon_left"][1][1], places=5)
        self.assertAlmostEqual(2.0, geom["ribbon_left"][1][2], places=5)
        # Geodesic speed still catches pure twist of 90 deg!
        self.assertAlmostEqual(90.0, geom["angular_speeds_deg"][0], places=4)

    def test_angular_speed_color_and_nearest_sample_index(self):
        cool = angular_speed_color(0.0, 20.0)
        hot = angular_speed_color(20.0, 20.0)
        self.assertGreater(cool[2], cool[0])  # bluish
        self.assertGreater(hot[0], hot[2])    # reddish
        self.assertEqual(2, find_nearest_sample_index((0, 10, 20, 30), 18))
        self.assertEqual(0, find_nearest_sample_index((0, 10, 20, 30), -5))
        self.assertEqual(3, find_nearest_sample_index((0, 10, 20, 30), 99))

    def test_euler_mat3_roundtrip_all_orders_and_gimbal_continuity(self):
        sample_deg = (35.0, -24.0, 112.0)
        for order in EULER_ORDERS:
            mat = euler_to_mat3(sample_deg, order=order)
            recovered = mat3_to_euler(mat, order=order, reference_deg=sample_deg)
            for c in range(3):
                self.assertAlmostEqual(sample_deg[c], recovered[c], places=4)

        # Near-gimbal continuity: dragging across Y=90 should choose closest branch
        ref = (158.0, 84.0, -175.0)
        mat_past_90 = euler_to_mat3((160.0, 94.0, -173.0), order="XYZ")
        recovered_cont = mat3_to_euler(mat_past_90, order="XYZ", reference_deg=ref)
        self.assertLess(abs(recovered_cont[0] - ref[0]), 15.0)
        self.assertLess(abs(recovered_cont[1] - ref[1]), 15.0)
        self.assertLess(abs(recovered_cont[2] - ref[2]), 15.0)

    def test_swing_twist_slerp_and_smooth_step_math(self):
        # Swing X -> Y is +90 around Z
        d_swing = swing_delta_mat3((1.0, 0.0, 0.0), (0.0, 1.0, 0.0))
        self.assertAlmostEqual(90.0, geodesic_angle_deg(IDENTITY_MAT3, d_swing), places=4)

        # SLERP halfway between 0 and 90 deg around Y gives 45 deg
        mid = slerp_mat3(IDENTITY_MAT3, _rot_y(90.0), 0.5)
        self.assertAlmostEqual(45.0, geodesic_angle_deg(IDENTITY_MAT3, mid), places=4)

        # Smooth step pulls spiked middle frame toward neighbor midpoint
        rots = [IDENTITY_MAT3, _rot_y(60.0), IDENTITY_MAT3]
        smoothed = compute_rotation_smooth_step(rots, {1: 0.5}, pin_endpoints=True)
        self.assertIn(1, smoothed)
        self.assertAlmostEqual(30.0, geodesic_angle_deg(IDENTITY_MAT3, smoothed[1]), places=4)

        # Brush weights respect radius, time bounds, and endpoints
        tips = ((10.0, 0.0, 0.0), (10.0, 5.0, 0.0), (10.0, 10.0, 0.0))
        screens = ((100.0, 100.0), (110.0, 100.0), (200.0, 100.0))
        weights, hl, cent = capture_ribbon_brush_weights(
            tips, screens, (0, 10, 20), (False, False, False), (105.0, 100.0), 30.0
        )
        self.assertIn(0, weights)
        self.assertIn(1, weights)
        self.assertNotIn(2, weights)
        self.assertEqual(2, len(hl))
        self.assertIsNotNone(cent)

    def test_mat3_log_deg_recovers_axis_angle_across_range(self):
        v0 = mat3_log_deg(IDENTITY_MAT3)
        self.assertAlmostEqual(0.0, vec_len(v0), places=5)

        vy = mat3_log_deg(_rot_y(90.0))
        self.assertAlmostEqual(0.0, vy[0], places=4)
        self.assertAlmostEqual(90.0, vy[1], places=4)
        self.assertAlmostEqual(0.0, vy[2], places=4)

        vx_neg = mat3_log_deg(_rot_x(-45.0))
        self.assertAlmostEqual(-45.0, vx_neg[0], places=4)
        self.assertAlmostEqual(0.0, vx_neg[1], places=4)

        v180 = mat3_log_deg(_rot_z(180.0))
        self.assertAlmostEqual(180.0, vec_len(v180), places=4)

    def test_glitch_scores_smooth_fast_spin_and_ramp_stay_clean(self):
        # Fast constant spin (20 deg/frame) -> zero glitch score
        spin_rots = tuple(_rot_y(i * 20.0) for i in range(10))
        seg_scores, _samp = compute_rotation_glitch_scores(spin_rots)
        self.assertEqual(9, len(seg_scores))
        for s in seg_scores:
            self.assertLess(s, 0.05)

        # Smooth linear acceleration ramp (speeds 0, 2, 4, 6, 8, 10 deg/f)
        angles = [0.0]
        for step in (0.0, 2.0, 4.0, 6.0, 8.0, 10.0):
            angles.append(angles[-1] + step)
        ramp_rots = tuple(_rot_y(a) for a in angles)
        seg_ramp, _ = compute_rotation_glitch_scores(ramp_rots)
        for s in seg_ramp[1:-1]:
            self.assertLess(s, 0.05)
        self.assertLessEqual(max(seg_ramp), 2.05)

    def test_glitch_scores_catches_spike_step_freeze_kink_and_twist_without_leakage(self):
        # 1-frame spike of +24 deg at sample 4 on flat track -> no leakage to flat neighbors
        spike_angles = (0.0, 0.0, 0.0, 0.0, 24.0, 0.0, 0.0, 0.0, 0.0)
        spike_rots = tuple(_rot_y(a) for a in spike_angles)
        seg_s, _ = compute_rotation_glitch_scores(spike_rots)
        self.assertLess(seg_s[0], 0.1)
        self.assertLess(seg_s[1], 0.1)
        self.assertLess(seg_s[2], 0.1)
        self.assertAlmostEqual(24.0, seg_s[3], places=3)
        self.assertAlmostEqual(24.0, seg_s[4], places=3)
        self.assertLess(seg_s[5], 0.1)
        self.assertLess(seg_s[6], 0.1)
        peaks = find_glitch_peak_indices(seg_s, threshold_deg=8.0)
        self.assertEqual(1, len(peaks))
        self.assertEqual(4, peaks[0][0])

        # 1-frame step/snap of +25 deg between sample 3 and 4
        step_rots = tuple(_rot_y(a) for a in (0.0, 0.0, 0.0, 0.0, 25.0, 25.0, 25.0, 25.0))
        seg_step, _ = compute_rotation_glitch_scores(step_rots)
        self.assertAlmostEqual(25.0, seg_step[3], places=3)
        self.assertLess(seg_step[2], 0.1)
        self.assertLess(seg_step[4], 0.1)
        step_peaks = find_glitch_peak_indices(seg_step, threshold_deg=8.0)
        self.assertEqual(((4, seg_step[3]),), step_peaks)

        # 1-frame freeze inside 20 deg/frame spin
        freeze_rots = tuple(_rot_y(a) for a in (0.0, 20.0, 40.0, 60.0, 60.0, 80.0, 100.0, 120.0))
        seg_freeze, _ = compute_rotation_glitch_scores(freeze_rots)
        self.assertAlmostEqual(20.0, seg_freeze[3], places=3)
        self.assertLess(seg_freeze[1], 0.1)
        self.assertLess(seg_freeze[5], 0.1)

        # 90-degree direction kink (15 deg/f around X then 15 deg/f around Z)
        kink_rots = [
            _rot_x(-45.0),
            _rot_x(-30.0),
            _rot_x(-15.0),
            IDENTITY_MAT3,
            _rot_z(15.0),
            _rot_z(30.0),
            _rot_z(45.0),
        ]
        seg_kink, _ = compute_rotation_glitch_scores(kink_rots)
        self.assertGreater(seg_kink[2], 10.0)
        self.assertGreater(seg_kink[3], 10.0)
        self.assertLess(seg_kink[0], 0.1)
        self.assertLess(seg_kink[5], 0.1)

        # Pure twist pop around local X aim axis (+18 deg for 1 frame)
        twist_rots = tuple(_rot_x(a) for a in (0.0, 0.0, 0.0, 18.0, 0.0, 0.0, 0.0))
        seg_twist, _ = compute_rotation_glitch_scores(twist_rots)
        self.assertAlmostEqual(18.0, seg_twist[2], places=3)
        self.assertAlmostEqual(18.0, seg_twist[3], places=3)

    def test_glitch_scores_catches_euler_gimbal_wrap_even_when_so3_unchanged(self):
        # 360-degree Euler wrap at sample 3 -> identical SO(3) matrices, huge Euler jump
        rots = (IDENTITY_MAT3,) * 6
        eulers = (
            (0.0, 0.0, 0.0),
            (0.0, 0.0, 0.0),
            (0.0, 0.0, 0.0),
            (360.0, 0.0, 0.0),
            (360.0, 0.0, 0.0),
            (360.0, 0.0, 0.0),
        )
        seg_s, _ = compute_rotation_glitch_scores(rots, local_eulers=eulers)
        self.assertLess(seg_s[1], 0.1)
        self.assertGreater(seg_s[2], 300.0)
        self.assertLess(seg_s[3], 0.1)

    def test_glitch_severity_color_ramps_cool_to_amber_to_hot_red(self):
        clean = glitch_severity_color(0.0, threshold_deg=8.0)
        warn = glitch_severity_color(8.0, threshold_deg=8.0)
        hot = glitch_severity_color(20.0, threshold_deg=8.0)
        # Clean is cool slate-blue (B > R)
        self.assertGreater(clean[2], clean[0])
        # Threshold hits warm amber (high R and G, low B)
        self.assertEqual(255, warn[0])
        self.assertGreater(warn[1], 170)
        # Hot glitch hits vivid crimson-magenta (R=255, low G)
        self.assertEqual(255, hot[0])
        self.assertLess(hot[1], 60)


class RotationPathSettingsTests(unittest.TestCase):
    def test_settings_defaults_and_validation(self):
        defaults = validate_rotation_path_settings()
        self.assertEqual("ribbon", defaults["display_mode"])
        self.assertEqual("world", defaults["space_mode"])
        self.assertEqual("auto", defaults["aim_axis"])
        self.assertEqual("track", defaults["color_mode"])
        self.assertAlmostEqual(8.0, defaults["glitch_threshold_deg"])
        self.assertTrue(defaults["window_enabled"])
        self.assertEqual(30, defaults["window_frames"])

        custom = validate_rotation_path_settings(
            {
                "display_mode": "xyz_trails",
                "space_mode": "pivot",
                "aim_axis": "-y",
                "radius_scale": 1.75,
                "window_enabled": False,
                "color_mode": "glitch",
                "glitch_threshold_deg": 15.0,
            }
        )
        self.assertEqual("xyz_trails", custom["display_mode"])
        self.assertEqual("pivot", custom["space_mode"])
        self.assertEqual("-y", custom["aim_axis"])
        self.assertAlmostEqual(1.75, custom["radius_scale"])
        self.assertFalse(custom["window_enabled"])
        self.assertEqual("glitch", custom["color_mode"])
        self.assertAlmostEqual(15.0, custom["glitch_threshold_deg"])

        with self.assertRaises(ValueError):
            validate_rotation_path_settings({"display_mode": "bogus"})
        with self.assertRaises(ValueError):
            validate_rotation_path_settings({"space_mode": "camera"})
        with self.assertRaises(ValueError):
            validate_rotation_path_settings({"radius_scale": 10.0})
        with self.assertRaises(ValueError):
            validate_rotation_path_settings({"window_frames": 2})
        with self.assertRaises(ValueError):
            validate_rotation_path_settings({"glitch_threshold_deg": 0.2})
        with self.assertRaises(ValueError):
            validate_rotation_path_settings({"glitch_threshold_deg": 120.0})


class RotationPathSamplingAndControllerTests(unittest.TestCase):
    def tearDown(self):
        stop_active_rotation_path()

    def test_sample_rotation_tracks_sweeps_and_restores_playhead(self):
        child = _FakeModel(
            "Hand",
            lambda t: (_rot_y(t * 0.9), (20.0, 0.0, 0.0)),
        )
        arm = _FakeModel(
            "ForeArm",
            lambda t: (_rot_y(t * 0.9), (0.0, 0.0, 0.0)),
            children=(child,),
        )
        ctx = _FakeContext([arm], start_ticks=0, stop_ticks=100, current_ticks=40)
        with mock.patch(
            "mobu_tools_manager.rotation_path.sampling.frame_ticks_for_context",
            return_value=10,
        ):
            tracks = sample_rotation_tracks(ctx, models=(arm,))
        self.assertEqual(1, len(tracks))
        track = tracks[0]
        self.assertEqual("ForeArm", track.label)
        self.assertEqual(11, len(track.sample_times))
        self.assertEqual(40, ctx.system.LocalTime.Get())  # playhead restored!
        self.assertIsNotNone(track.child_local_offset)
        self.assertAlmostEqual(20.0, vec_len(track.child_local_offset), places=4)

    def test_build_rotation_overlay_payload_generates_ribbon_triads_and_xyz(self):
        track = RotationTrackCache(
            model_key="Rig:ForeArm",
            label="ForeArm",
            color=(80, 215, 255, 235),
            sample_times=(0, 10, 20, 30, 40),
            sample_frames=(0, 1, 2, 3, 4),
            key_times=(0, 20, 40),
            world_positions=((0.0, 0.0, 0.0),) * 5,
            world_rotations=tuple(_rot_y(i * 15.0) for i in range(5)),
            parent_rotations=(IDENTITY_MAT3,) * 5,
            frame_ticks=10,
        )
        # Identity-like orthographic VP (column-major 16 floats) scaling world by 0.02
        vp = [
            0.02, 0.0, 0.0, 0.0,
            0.0, 0.02, 0.0, 0.0,
            0.0, 0.0, 0.02, 0.0,
            0.0, 0.0, 0.0, 1.0,
        ]
        rect = (0, 0, 800, 600)

        for mode in ("ribbon", "triads", "xyz_trails", "ribbon_triads"):
            settings = validate_rotation_path_settings(
                {"display_mode": mode, "window_enabled": False}
            )
            payload = build_rotation_overlay_payload(
                (track,), settings, vp, rect, current_ticks=20
            )
            self.assertEqual(1, len(payload))
            item = payload[0]
            if mode in ("ribbon", "ribbon_triads"):
                self.assertEqual(4, len(item["ribbon_quads"]))
                self.assertEqual(4, len(item["colored_tip_segments"]))
            if mode in ("triads", "ribbon_triads"):
                self.assertGreaterEqual(len(item["triads"]), 2)
            if mode == "xyz_trails":
                self.assertIn("x", item["axis_trail_segments"])
                self.assertIn("y", item["axis_trail_segments"])
                self.assertIn("z", item["axis_trail_segments"])

    def test_build_rotation_overlay_payload_glitch_mode_highlights_segments_and_markers(self):
        # Smooth 5 deg/frame arc with a single +30 deg spike on sample 4
        angles = (0.0, 5.0, 10.0, 15.0, 50.0, 25.0, 30.0, 35.0, 40.0)
        track = RotationTrackCache(
            model_key="Rig:ForeArm",
            label="ForeArm",
            color=(80, 215, 255, 235),
            sample_times=tuple(i * 10 for i in range(len(angles))),
            sample_frames=tuple(range(len(angles))),
            key_times=(0, 40, 80),
            world_positions=((0.0, 0.0, 0.0),) * len(angles),
            world_rotations=tuple(_rot_y(a) for a in angles),
            parent_rotations=(IDENTITY_MAT3,) * len(angles),
            frame_ticks=10,
        )
        vp = [
            0.02, 0.0, 0.0, 0.0,
            0.0, 0.02, 0.0, 0.0,
            0.0, 0.0, 0.02, 0.0,
            0.0, 0.0, 0.0, 1.0,
        ]
        rect = (0, 0, 800, 600)

        settings_ribbon = validate_rotation_path_settings(
            {
                "display_mode": "ribbon",
                "color_mode": "glitch",
                "glitch_threshold_deg": 8.0,
                "window_enabled": False,
            }
        )
        payload = build_rotation_overlay_payload(
            (track,), settings_ribbon, vp, rect, current_ticks=40
        )
        item = payload[0]
        self.assertEqual("glitch", item["color_mode"])
        self.assertEqual((), item["active_tip_polylines"])
        self.assertEqual(len(angles) - 1, len(item["colored_tip_segments"]))
        # Clean segment 0 is cool (B > R) and thin; glitch segment 3 is hot red (R=255) and thick
        _p0, _p1, rgba_clean, w_clean = item["colored_tip_segments"][0]
        _p2, _p3, rgba_hot, w_hot = item["colored_tip_segments"][3]
        self.assertGreater(rgba_clean[2], rgba_clean[0])
        self.assertEqual(255, rgba_hot[0])
        self.assertGreater(w_hot, w_clean)
        # Exactly one peak marker on frame 4
        self.assertEqual(1, len(item["glitch_markers"]))
        self.assertEqual(4, item["glitch_markers"][0][3])

        # XYZ Trails mode also populates axis_glitch_segments & glitch_markers
        settings_xyz = validate_rotation_path_settings(
            {
                "display_mode": "xyz_trails",
                "color_mode": "glitch",
                "glitch_threshold_deg": 8.0,
                "window_enabled": False,
            }
        )
        payload_xyz = build_rotation_overlay_payload(
            (track,), settings_xyz, vp, rect, current_ticks=40
        )
        item_xyz = payload_xyz[0]
        self.assertGreater(len(item_xyz["axis_glitch_segments"]), 0)
        self.assertEqual(1, len(item_xyz["glitch_markers"]))
        self.assertEqual(4, item_xyz["glitch_markers"][0][3])

    def test_controller_toggle_pin_cycle_and_clean_stop(self):
        arm = _FakeModel(
            "ForeArm",
            lambda t: (_rot_y(t * 1.5), (0.0, 0.0, 0.0)),
        )
        ctx = _FakeContext([arm], start_ticks=0, stop_ticks=50, current_ticks=20)
        vp = [
            0.02, 0.0, 0.0, 0.0,
            0.0, 0.02, 0.0, 0.0,
            0.0, 0.0, 0.02, 0.0,
            0.0, 0.0, 0.0, 1.0,
        ]

        with mock.patch(
            "mobu_tools_manager.rotation_path.controller.resolve_viewer_surface_and_rect",
            return_value=(None, (0, 0, 800, 600), None),
        ), mock.patch(
            "mobu_tools_manager.rotation_path.controller.capture_camera_state",
            return_value=(None, (0, 0, 800, 600), vp, None, (0.0, 0.0, -1.0)),
        ), mock.patch(
            "mobu_tools_manager.rotation_path.controller.RotationPathOverlayWidget",
            _FakeOverlay,
        ), mock.patch(
            "mobu_tools_manager.rotation_path.controller.RotationPathControlBar",
            _FakeControlBar,
        ), mock.patch(
            "mobu_tools_manager.rotation_path.sampling.frame_ticks_for_context",
            return_value=10,
        ):
            ctrl = toggle_rotation_path(ctx)
            self.assertIsNotNone(ctrl)
            self.assertTrue(ctrl.active)
            self.assertIs(ctrl, active_rotation_path())
            self.assertEqual(1, len(ctx.observers))
            self.assertEqual(1, len(ctrl.tracks))

            ctrl.cycle_display_mode()
            self.assertEqual("triads", ctrl.settings["display_mode"])
            ctrl.cycle_space_mode()
            self.assertEqual("pivot", ctrl.settings["space_mode"])
            ctrl.toggle_color_mode()
            self.assertEqual("angular_speed", ctrl.settings["color_mode"])
            ctrl.toggle_color_mode()
            self.assertEqual("glitch", ctrl.settings["color_mode"])
            ctrl.cycle_glitch_threshold()
            self.assertAlmostEqual(15.0, ctrl.settings["glitch_threshold_deg"])
            ctrl.cycle_glitch_threshold()
            self.assertAlmostEqual(25.0, ctrl.settings["glitch_threshold_deg"])
            ctrl.cycle_glitch_threshold()
            self.assertAlmostEqual(4.0, ctrl.settings["glitch_threshold_deg"])
            ctrl.cycle_color_mode()
            self.assertEqual("track", ctrl.settings["color_mode"])
            ctrl.toggle_pin()
            self.assertTrue(ctrl.pinned)

            # Toggle again stops cleanly and removes observer & widgets
            res = toggle_rotation_path(ctx)
            self.assertIsNone(res)
            self.assertFalse(ctrl.active)
            self.assertIsNone(active_rotation_path())
            self.assertEqual(0, len(ctx.observers))

    def test_sticky_selection_prevents_disappearing_on_empty_click(self):
        arm = _FakeModel(
            "ForeArm",
            lambda t: (_rot_y(t * 1.5), (0.0, 0.0, 0.0)),
        )
        ctx = _FakeContext([arm], start_ticks=0, stop_ticks=40, current_ticks=20)
        vp = [
            0.02, 0.0, 0.0, 0.0,
            0.0, 0.02, 0.0, 0.0,
            0.0, 0.0, 0.02, 0.0,
            0.0, 0.0, 0.0, 1.0,
        ]
        with mock.patch(
            "mobu_tools_manager.rotation_path.controller.resolve_viewer_surface_and_rect",
            return_value=(None, (0, 0, 800, 600), None),
        ), mock.patch(
            "mobu_tools_manager.rotation_path.controller.capture_camera_state",
            return_value=(None, (0, 0, 800, 600), vp, None, (0.0, 0.0, -1.0)),
        ), mock.patch(
            "mobu_tools_manager.rotation_path.controller.RotationPathOverlayWidget",
            _FakeOverlay,
        ), mock.patch(
            "mobu_tools_manager.rotation_path.controller.RotationPathControlBar",
            _FakeControlBar,
        ), mock.patch(
            "mobu_tools_manager.rotation_path.sampling._live_selected_models",
            side_effect=[[arm], [], []],
        ), mock.patch(
            "mobu_tools_manager.rotation_path.sampling.frame_ticks_for_context",
            return_value=10,
        ):
            ctrl = toggle_rotation_path(ctx)
            self.assertEqual(1, len(ctrl.tracks))
            # User clicks empty space -> live selection becomes []
            ctrl._on_debounced_resample()
            # Tracks MUST stay visible instead of disappearing!
            self.assertEqual(1, len(ctrl.tracks))

    def test_edit_target_and_controller_grab_twist_smooth_and_cancel(self):
        # Build a model with PreRotation=[180,0,0] and PostRotation=[180,0,0]
        # (like LeftWristEffector) and animated Y rotation keys
        pre_mat = euler_to_mat3((180.0, 0.0, 0.0), "XYZ")
        times = (0, 10, 20, 30, 40)
        y_vals = (0.0, 15.0, 60.0, 15.0, 0.0)
        arm = _FakeModel(
            "LeftWristEffector",
            lambda t: (
                mat3_mul(pre_mat, mat3_mul(euler_to_mat3((0.0, y_vals[min(4, max(0, t // 10))], 0.0), "XYZ"), pre_mat)),
                (0.0, 0.0, 0.0),
            ),
        )
        arm.Rotation = _FakeRotProp(
            arm,
            [(t, 0.0) for t in times],
            list(zip(times, y_vals)),
            [(t, 0.0) for t in times],
        )
        arm.RotationOrder = "kFBEulerXYZ"
        ctx = _FakeContext([arm], start_ticks=0, stop_ticks=40, current_ticks=20)
        vp = [
            0.02, 0.0, 0.0, 0.0,
            0.0, 0.02, 0.0, 0.0,
            0.0, 0.0, 0.02, 0.0,
            0.0, 0.0, 0.0, 1.0,
        ]
        with mock.patch(
            "mobu_tools_manager.rotation_path.controller.resolve_viewer_surface_and_rect",
            return_value=(None, (0, 0, 800, 600), None),
        ), mock.patch(
            "mobu_tools_manager.rotation_path.controller.capture_camera_state",
            return_value=(None, (0, 0, 800, 600), vp, None, (0.0, 0.0, -1.0)),
        ), mock.patch(
            "mobu_tools_manager.rotation_path.controller.RotationPathOverlayWidget",
            _FakeOverlay,
        ), mock.patch(
            "mobu_tools_manager.rotation_path.controller.RotationPathControlBar",
            _FakeControlBar,
        ), mock.patch(
            "mobu_tools_manager.rotation_path.sampling._live_selected_models",
            return_value=[arm],
        ), mock.patch(
            "mobu_tools_manager.rotation_path.sampling.frame_ticks_for_context",
            return_value=10,
        ):
            ctrl = toggle_rotation_path(ctx)
            ctrl.tracks[0].pre_rot_mat3 = pre_mat

            # Enter Grab mode (claims input, keeps OS cursor visible!)
            self.assertTrue(ctrl.set_edit_mode("grab"))
            self.assertEqual("grab", ctrl.edit_mode)
            self.assertIs(ctrl, ctx.input.owner)
            self.assertIsNone(ctx.overlays.cursor_owner)

            # Space and arrow keys pass through for live playback preview!
            self.assertTrue(
                ctrl.should_pass_through(
                    {"type": "key_press", "key": " ", "shift": False, "control": False, "alt": False}
                )
            )
            self.assertTrue(
                ctrl.should_pass_through(
                    {"type": "key_press", "key": "RIGHT", "shift": False, "control": False, "alt": False}
                )
            )

            # Verify InputRouter's real 'cursor' key updates brush position on hover
            ctrl.handle_input({"type": "mouse_move", "cursor": (250.0, 175.0), "shift": False})
            self.assertEqual((250.0, 175.0), ctrl._cursor_global)
            self.assertEqual(250.0, ctrl._overlay.brush_state["brush_circle"][0])
            self.assertEqual(175.0, ctrl._overlay.brush_state["brush_circle"][1])

            # Switch to Twist and drag over a projected tip point using real 'cursor' key
            ctrl.toggle_grab_mode()
            self.assertEqual("twist", ctrl.settings["grab_mode"])
            tip_screen = ctrl._cached_tips_screen[ctrl.tracks[0]][2]
            ctrl.handle_input({"type": "mouse_press", "button": "left", "cursor": tip_screen, "shift": False})
            self.assertTrue(ctrl._stroking)
            ctrl.handle_input({"type": "mouse_move", "button": "left", "cursor": (tip_screen[0] + 40.0, tip_screen[1]), "shift": False})
            # Lcl Rotation keys should now be modified around aim axis
            self.assertNotAlmostEqual(0.0, arm.Rotation._node.Nodes[0].FCurve.Keys[2].Value, places=2)

            # Esc mid-stroke cancels losslessly back to exact original values!
            ctrl.handle_input({"type": "key_press", "key": "ESCAPE", "shift": False})
            self.assertFalse(ctrl._stroking)
            self.assertTrue(ctx.undo.last_tx.cancelled)
            self.assertAlmostEqual(0.0, arm.Rotation._node.Nodes[0].FCurve.Keys[2].Value, places=4)
            self.assertAlmostEqual(60.0, arm.Rotation._node.Nodes[1].FCurve.Keys[2].Value, places=4)

            # Tab switches to Smooth mode and paints a committed smooth stroke
            ctrl.handle_input({"type": "key_press", "key": "TAB", "shift": False})
            self.assertEqual("smooth", ctrl.edit_mode)
            ctrl.handle_input({"type": "mouse_press", "button": "left", "cursor": tip_screen, "shift": False})
            ctrl.handle_input({"type": "mouse_release", "button": "left", "cursor": tip_screen, "shift": False})
            self.assertTrue(ctx.undo.last_tx.committed)
            self.assertLess(abs(arm.Rotation._node.Nodes[1].FCurve.Keys[2].Value), 60.0)

            # Esc idle returns from Edit mode back to View mode without closing the ribbon
            ctrl.handle_input({"type": "key_press", "key": "ESCAPE", "shift": False})
            self.assertEqual("view", ctrl.edit_mode)
            self.assertTrue(ctrl.active)
            self.assertIsNone(ctx.input.owner)
            self.assertIsNone(ctx.overlays.cursor_owner)

    def test_edit_hotkeys_parity_wheel_delta_guards_autorepeat_and_undo_passthrough(self):
        arm = _FakeModel(
            "ForeArm",
            lambda t: (_rot_y(t * 1.5), (0.0, 0.0, 0.0)),
        )
        times = (0, 10, 20, 30, 40)
        arm.Rotation = _FakeRotProp(
            arm,
            [(t, 0.0) for t in times],
            [(t, t * 1.5) for t in times],
            [(t, 0.0) for t in times],
        )
        ctx = _FakeContext([arm], start_ticks=0, stop_ticks=40, current_ticks=20)
        vp = [
            0.02, 0.0, 0.0, 0.0,
            0.0, 0.02, 0.0, 0.0,
            0.0, 0.0, 0.02, 0.0,
            0.0, 0.0, 0.0, 1.0,
        ]
        with mock.patch(
            "mobu_tools_manager.rotation_path.controller.resolve_viewer_surface_and_rect",
            return_value=(None, (0, 0, 800, 600), None),
        ), mock.patch(
            "mobu_tools_manager.rotation_path.controller.capture_camera_state",
            return_value=(None, (0, 0, 800, 600), vp, None, (0.0, 0.0, -1.0)),
        ), mock.patch(
            "mobu_tools_manager.rotation_path.controller.RotationPathOverlayWidget",
            _FakeOverlay,
        ), mock.patch(
            "mobu_tools_manager.rotation_path.controller.RotationPathControlBar",
            _FakeControlBar,
        ), mock.patch(
            "mobu_tools_manager.rotation_path.sampling._live_selected_models",
            return_value=[arm],
        ), mock.patch(
            "mobu_tools_manager.rotation_path.sampling.frame_ticks_for_context",
            return_value=10,
        ):
            ctrl = toggle_rotation_path(ctx)
            ctrl.set_edit_mode("grab")

            # Shift+Wheel uses 'wheel_delta' to resize brush
            r0 = ctrl.settings["brush_radius_px"]
            ctrl.handle_input({"type": "wheel", "wheel_delta": 120, "shift": True})
            self.assertGreater(ctrl.settings["brush_radius_px"], r0)

            # Ctrl+Z / Ctrl+Y and Ctrl+Wheel / Alt+Wheel pass through cleanly
            self.assertTrue(
                ctrl.should_pass_through({"type": "key_press", "key": "Z", "control": True, "alt": False, "shift": False})
            )
            self.assertTrue(
                ctrl.should_pass_through({"type": "key_press", "key": "Y", "control": True, "alt": False, "shift": False})
            )
            self.assertTrue(
                ctrl.should_pass_through({"type": "wheel", "wheel_delta": 120, "control": True, "alt": False, "shift": False})
            )
            self.assertTrue(
                ctrl.should_pass_through({"type": "wheel", "wheel_delta": 120, "control": False, "alt": True, "shift": False})
            )

            # G / S direct brush switch & auto_repeat ignored for toggles
            ctrl.handle_input({"type": "key_press", "key": "S", "auto_repeat": True})
            self.assertEqual("grab", ctrl.edit_mode)
            ctrl.handle_input({"type": "key_press", "key": "S", "auto_repeat": False})
            self.assertEqual("smooth", ctrl.edit_mode)
            ctrl.handle_input({"type": "key_press", "key": "G", "auto_repeat": False})
            self.assertEqual("grab", ctrl.edit_mode)

            # Rotation Path specific hotkeys: V, B, N, C, P (loop ends), Shift+P (bone pin), Alt+[/]
            ctrl.handle_input({"type": "key_press", "key": "V", "auto_repeat": False})
            self.assertEqual("triads", ctrl.settings["display_mode"])
            ctrl.handle_input({"type": "key_press", "key": "B", "auto_repeat": False})
            self.assertEqual("pivot", ctrl.settings["space_mode"])
            ctrl.handle_input({"type": "key_press", "key": "N", "auto_repeat": False})
            self.assertEqual("x", ctrl.settings["aim_axis"])
            ctrl.handle_input({"type": "key_press", "key": "C", "auto_repeat": False})
            self.assertEqual("angular_speed", ctrl.settings["color_mode"])
            self.assertTrue(ctrl._loop_pin_endpoints)
            ctrl.handle_input({"type": "key_press", "key": "P", "shift": False, "auto_repeat": False})
            self.assertFalse(ctrl._loop_pin_endpoints)
            self.assertFalse(ctrl.pinned)
            ctrl.handle_input({"type": "key_press", "key": "P", "shift": True, "auto_repeat": False})
            self.assertTrue(ctrl.pinned)
            rad0 = ctrl.settings["radius_scale"]
            ctrl.handle_input({"type": "key_press", "key": "]", "alt": True})
            self.assertGreater(ctrl.settings["radius_scale"], rad0)
            ctrl.handle_input({"type": "key_press", "key": "[", "alt": True})
            self.assertAlmostEqual(rad0, ctrl.settings["radius_scale"], places=4)

            # context_menu consumed & RMB idle arms terminal guard and exits to View
            self.assertTrue(ctrl.handle_input({"type": "context_menu"}))
            ctrl.handle_input({"type": "mouse_press", "button": "right"})
            ctrl.handle_input({"type": "mouse_release", "button": "right"})
            self.assertEqual("view", ctrl.edit_mode)
            self.assertIn("right", ctx.input.guards)

            # Re-enter Grab and exit via Enter
            ctrl.set_edit_mode("grab")
            ctrl.handle_input({"type": "key_press", "key": "ENTER", "auto_repeat": False})
            self.assertEqual("view", ctrl.edit_mode)

    def test_controller_time_change_observer_reprojects_immediately_and_falls_back_when_deferred(self):
        arm = _FakeModel(
            "ForeArm",
            lambda t: (_rot_y(t * 2.0), (0.0, 0.0, 0.0)),
        )
        ctx = _FakeContext([arm], start_ticks=0, stop_ticks=50, current_ticks=10)
        vp = [
            0.02, 0.0, 0.0, 0.0,
            0.0, 0.02, 0.0, 0.0,
            0.0, 0.0, 0.02, 0.0,
            0.0, 0.0, 0.0, 1.0,
        ]
        with mock.patch(
            "mobu_tools_manager.rotation_path.controller.resolve_viewer_surface_and_rect",
            return_value=(None, (0, 0, 800, 600), None),
        ), mock.patch(
            "mobu_tools_manager.rotation_path.controller.capture_camera_state",
            return_value=(None, (0, 0, 800, 600), vp, None, (0.0, 0.0, -1.0)),
        ), mock.patch(
            "mobu_tools_manager.rotation_path.controller.RotationPathOverlayWidget",
            _FakeOverlay,
        ), mock.patch(
            "mobu_tools_manager.rotation_path.controller.RotationPathControlBar",
            _FakeControlBar,
        ), mock.patch(
            "mobu_tools_manager.rotation_path.sampling.frame_ticks_for_context",
            return_value=10,
        ):
            ctrl = toggle_rotation_path(ctx)
            self.assertEqual(1, len(ctx.time_observers))
            tip_before = ctrl._overlay.payload[0]["current_tip"]

            scheduled = []
            with mock.patch.object(
                ctrl,
                "_schedule_tick",
                side_effect=lambda delay_ms=16: scheduled.append(delay_ms),
            ):
                # Case 1: LocalTime updated synchronously (e.g. StepForward/Goto)
                ctx.system.LocalTime = _FakeTime(40)
                ctx.notify_time_changed("ctrl_wheel")
                tip_after = ctrl._overlay.payload[0]["current_tip"]
                self.assertNotEqual(tip_before, tip_after)
                self.assertEqual([], scheduled)

                # Case 2: LocalTime not committed yet -> schedules single 16ms fallback tick
                ctx.notify_time_changed("ctrl_wheel")
                self.assertEqual([16], scheduled)

            toggle_rotation_path(ctx)
            self.assertEqual(0, len(ctx.time_observers))

    def test_rotation_smooth_loop_pinned_and_unpinned_geodesic_c1(self):
        # V-kink on SO(3) loop: 0 deg at seam (0 & 4), +30 deg at 1 & 3, +45 deg at 2
        rots = [_rot_y(0.0), _rot_y(30.0), _rot_y(45.0), _rot_y(30.0), _rot_y(0.0)]
        times = (0, 10, 20, 30, 40)

        # Pinned: 0 & 4 stay fixed at 0 deg while 1 & 3 smooth out the V-kink toward 0 deg
        cur = list(rots)
        weights = {1: 0.5, 2: 0.5, 3: 0.5}
        for _ in range(12):
            upd = compute_rotation_smooth_step(
                cur,
                weights,
                pin_endpoints=True,
                is_looped=True,
                sample_times=times,
            )
            self.assertNotIn(0, upd)
            self.assertNotIn(4, upd)
            for idx, mat in upd.items():
                cur[idx] = mat
        self.assertAlmostEqual(0.0, geodesic_angle_deg(cur[0], _rot_y(0.0)), places=4)
        self.assertAlmostEqual(0.0, geodesic_angle_deg(cur[4], _rot_y(0.0)), places=4)
        self.assertLess(geodesic_angle_deg(cur[1], _rot_y(0.0)), 6.0)
        self.assertLess(geodesic_angle_deg(cur[3], _rot_y(0.0)), 6.0)

        # Unpinned: seam 0 & 4 move synchronously toward midpoint of 3 & 1 (+30 deg)
        rots_spike = [_rot_y(-40.0), _rot_y(0.0), _rot_y(20.0), _rot_y(0.0), _rot_y(-40.0)]
        upd_free = compute_rotation_smooth_step(
            rots_spike,
            {0: 0.5, 4: 0.5},
            pin_endpoints=False,
            is_looped=True,
            sample_times=times,
        )
        self.assertIn(0, upd_free)
        self.assertIn(4, upd_free)
        self.assertAlmostEqual(
            0.0, geodesic_angle_deg(upd_free[0], upd_free[4]), places=4
        )
        self.assertAlmostEqual(
            0.0, geodesic_angle_deg(upd_free[0], _rot_y(-20.0)), places=2
        )

    def test_rotation_grab_loop_pinned_and_unpinned_syncs_endpoints_and_tangents(self):
        times = (0, 10, 20, 30, 40)
        angles = (0.0, 20.0, 30.0, 20.0, 0.0)
        arm = _FakeModel(
            "LoopArm",
            lambda t: (_rot_y(angles[min(4, max(0, int(t // 10)))]), (0.0, 0.0, 0.0)),
        )
        arm.Rotation = _FakeRotProp(
            arm,
            [(t, 0.0) for t in times],
            [(t, a) for t, a in zip(times, angles)],
            [(t, 0.0) for t in times],
        )
        for node in arm.Rotation._node.Nodes:
            node.FCurve.PreExtrapolationMode = "kFCurveExtrapolationRepetition"
            node.FCurve.PostExtrapolationMode = "kFCurveExtrapolationRepetition"
            node.FCurve.PreExtrapolationCount = -1
            node.FCurve.PostExtrapolationCount = -1

        ctx = _FakeContext([arm], start_ticks=0, stop_ticks=40, current_ticks=0)
        vp = [
            0.02, 0.0, 0.0, 0.0,
            0.0, 0.02, 0.0, 0.0,
            0.0, 0.0, 0.02, 0.0,
            0.0, 0.0, 0.0, 1.0,
        ]
        with mock.patch(
            "mobu_tools_manager.rotation_path.controller.resolve_viewer_surface_and_rect",
            return_value=(None, (0, 0, 800, 600), None),
        ), mock.patch(
            "mobu_tools_manager.rotation_path.controller.capture_camera_state",
            return_value=(None, (0, 0, 800, 600), vp, None, (0.0, 0.0, -1.0)),
        ), mock.patch(
            "mobu_tools_manager.rotation_path.controller.RotationPathOverlayWidget",
            _FakeOverlay,
        ), mock.patch(
            "mobu_tools_manager.rotation_path.controller.RotationPathControlBar",
            _FakeControlBar,
        ), mock.patch(
            "mobu_tools_manager.rotation_path.sampling._live_selected_models",
            return_value=[arm],
        ), mock.patch(
            "mobu_tools_manager.rotation_path.sampling.frame_ticks_for_context",
            return_value=10,
        ):
            ctrl = toggle_rotation_path(ctx)
            self.assertTrue(ctrl.tracks[0].is_looped)
            ctrl.set_edit_mode("grab")
            self.assertTrue(ctrl._edit_targets[0].is_looped)
            self.assertTrue(ctrl._loop_pin_endpoints)
            self.assertEqual((True, True), ctrl._control_bar.last_loop_state)
            self.assertIn("Loop:Pin", ctrl._overlay.brush_state["text"])

            # Verify cyclic boundary tangent sync on apply_world_rotations & cancel restore
            target = ctrl._edit_targets[0]
            snap = target.capture_stroke_snapshot()
            fake_tan = type(
                "FakeTan",
                (),
                {"kFBTangentModeAuto": "auto", "kFBTangentModeUser": "user", "kFBTangentModeBreak": "break"},
            )
            with mock.patch(
                "mobu_tools_manager.rotation_path.editing._tangent_mode_enum",
                return_value=fake_tan,
            ):
                target.apply_world_rotations({1: _rot_y(15.0), 3: _rot_y(-15.0)}, auto_tangents=True)
            ry_curve = arm.Rotation._node.Nodes[1].FCurve
            self.assertEqual("user", ry_curve.KeyGetTangentMode(0))
            self.assertEqual("user", ry_curve.KeyGetTangentMode(4))
            self.assertAlmostEqual(
                ry_curve.KeyGetRightDerivative(0),
                ry_curve.KeyGetLeftDerivative(4),
                places=5,
            )
            with mock.patch(
                "mobu_tools_manager.rotation_path.editing._tangent_mode_enum",
                return_value=fake_tan,
            ):
                target.restore_stroke_snapshot(snap)
            self.assertAlmostEqual(20.0, ry_curve.KeyGetValue(1), places=4)

            # Toggle P -> Free, stays Free across Tab -> Smooth, resets to Pin after View -> Grab
            ctrl.handle_input({"type": "key_press", "key": "P", "shift": False, "auto_repeat": False})
            self.assertFalse(ctrl._loop_pin_endpoints)
            self.assertIn("Loop:Free", ctrl._overlay.brush_state["text"])
            ctrl.handle_input({"type": "key_press", "key": "TAB", "shift": False, "auto_repeat": False})
            self.assertEqual("smooth", ctrl.edit_mode)
            self.assertFalse(ctrl._loop_pin_endpoints)
            ctrl.handle_input({"type": "key_press", "key": "ESCAPE", "shift": False, "auto_repeat": False})
            self.assertEqual("view", ctrl.edit_mode)
            ctrl.set_edit_mode("grab")
            self.assertTrue(ctrl._loop_pin_endpoints)
            toggle_rotation_path(ctx)


if __name__ == "__main__":
    unittest.main()
