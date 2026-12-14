import math
import unittest
from unittest import mock

from mobu_tools_manager.features.ctrl_wheel_frame_scrub import (
    CtrlWheelFrameScrubService,
)
from mobu_tools_manager.motion_path.foot_pin import (
    FootPinController,
    FootPinTarget,
    active_foot_pin,
    stop_active_foot_pin,
    toggle_foot_pin,
)
from mobu_tools_manager.motion_path.foot_pin_math import (
    collect_brush_hit_indices,
    compute_brush_pin_plan,
    compute_click_range_pin_plan,
    compute_multi_target_click_xz,
    cosine_falloff,
    group_contiguous_indices,
    mean_unwrapped_euler,
    raycast_floor_plane,
    sample_floor_ring_world,
)
from mobu_tools_manager.motion_path.settings import validate_motion_path_settings
from mobu_tools_manager.runtime import InputRouter


class _FakeTime(object):
    def __init__(self, ticks):
        self.ticks = int(ticks)

    def Get(self):
        return self.ticks


class _KeyState(object):
    def __init__(self, time_ticks, value, selected=False):
        self.time = int(time_ticks)
        self.value = float(value)
        self.selected = bool(selected)
        self.interp = "cubic"
        self.tangent_mode = "auto"
        self.tangent_break = False
        self.left_d = 0.25
        self.right_d = 0.25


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
    def Value(self, val):
        self.state.value = float(val)

    @property
    def Selected(self):
        return self.state.selected

    @Selected.setter
    def Selected(self, val):
        self.state.selected = bool(val)

    @property
    def Interpolation(self):
        return self.state.interp

    @Interpolation.setter
    def Interpolation(self, val):
        self.state.interp = val


class _KeyCollection(object):
    def __init__(self, states):
        self.states = states

    def __len__(self):
        return len(self.states)

    def __getitem__(self, idx):
        return _KeyProxy(self.states[idx])


class _FakeCurve(object):
    def __init__(self, states):
        self.Keys = _KeyCollection(states)
        self.edit_begins = 0
        self.edit_ends = 0

    def EditBegin(self):
        self.edit_begins += 1

    def EditEnd(self):
        self.edit_ends += 1

    def KeyGetTime(self, idx):
        return _FakeTime(self.Keys.states[idx].time)

    def KeyGetValue(self, idx):
        return self.Keys.states[idx].value

    def KeySetValue(self, idx, val):
        self.Keys.states[idx].value = float(val)

    def KeyGetSelected(self, idx):
        return self.Keys.states[idx].selected

    def KeyGetTangentMode(self, idx):
        return self.Keys.states[idx].tangent_mode

    def KeySetTangentMode(self, idx, mode):
        self.Keys.states[idx].tangent_mode = mode

    def KeyGetTangentBreak(self, idx):
        return self.Keys.states[idx].tangent_break

    def KeySetTangentBreak(self, idx, flag):
        self.Keys.states[idx].tangent_break = bool(flag)

    def KeyGetTangentWeightMode(self, idx):
        return "none"

    def KeySetTangentWeightMode(self, idx, mode):
        pass

    def KeyGetLeftDerivative(self, idx):
        return self.Keys.states[idx].left_d

    def KeySetLeftDerivative(self, idx, val):
        self.Keys.states[idx].left_d = float(val)

    def KeyGetRightDerivative(self, idx):
        return self.Keys.states[idx].right_d

    def KeySetRightDerivative(self, idx, val):
        self.Keys.states[idx].right_d = float(val)

    def KeyGetLeftTangentWeight(self, idx):
        return 0.333

    def KeySetLeftTangentWeight(self, idx, val):
        pass

    def KeyGetRightTangentWeight(self, idx):
        return 0.333

    def KeySetRightTangentWeight(self, idx, val):
        pass

    def KeyAdd(self, fb_time, value):
        t = int(fb_time.Get()) if hasattr(fb_time, "Get") else int(fb_time)
        for idx, st in enumerate(self.Keys.states):
            if st.time == t:
                st.value = float(value)
                return idx
        new_state = _KeyState(t, float(value))
        self.Keys.states.append(new_state)
        self.Keys.states.sort(key=lambda s: s.time)
        for idx, st in enumerate(self.Keys.states):
            if st.time == t:
                return idx
        return -1

    def KeyDeleteByIndexRange(self, start_idx, end_idx):
        del self.Keys.states[int(start_idx) : int(end_idx) + 1]

    def Evaluate(self, fb_time):
        t = int(fb_time.Get()) if hasattr(fb_time, "Get") else int(fb_time)
        states = self.Keys.states
        if not states:
            return 0.0
        if t <= states[0].time:
            return states[0].value
        if t >= states[-1].time:
            return states[-1].value
        for i in range(len(states) - 1):
            t0, t1 = states[i].time, states[i + 1].time
            if t0 <= t <= t1:
                if t1 == t0:
                    return states[i].value
                alpha = float(t - t0) / float(t1 - t0)
                return states[i].value + alpha * (states[i + 1].value - states[i].value)
        return states[-1].value


class _FakeSubNode(object):
    def __init__(self, curve):
        self.FCurve = curve

    def GetFCurve(self, layer=None):
        del layer
        return self.FCurve


class _FakeRootNode(object):
    def __init__(self, nodes):
        self.Nodes = tuple(nodes)


class _FakeVectorProp(object):
    def __init__(self, curves, data=(0.0, 0.0, 0.0), animated=True):
        self._nodes = [_FakeSubNode(c) for c in curves]
        self.Data = tuple(data)
        self._animated = bool(animated)

    def IsAnimated(self):
        return self._animated

    def GetAnimationNode(self):
        return _FakeRootNode(self._nodes)


class _FakeModel(object):
    def __init__(self, name, trans_curves, rot_curves=None, floor_offset=0.0):
        self.Name = name
        self.LongName = name
        self.Parent = None
        self.Translation = _FakeVectorProp(trans_curves, animated=True)
        self.Rotation = (
            _FakeVectorProp(rot_curves, animated=True)
            if rot_curves is not None
            else None
        )
        self._world_pos = (0.0, float(floor_offset), 0.0)
        self._world_mat3 = (
            (1.0, 0.0, 0.0),
            (0.0, 1.0, 0.0),
            (0.0, 0.0, 1.0),
        )
        self.character_floor_offset_y = float(floor_offset)

    def get_world_mat3_and_pos(self):
        return self._world_mat3, self._world_pos


class _FakeUndoTx(object):
    def __init__(self, log):
        self.log = log
        self.props = []

    def add_property(self, prop):
        self.props.append(prop)

    def commit(self):
        self.log.append("commit")

    def cancel(self):
        self.log.append("cancel")


class _FakeUndo(object):
    def __init__(self):
        self.log = []

    def begin(self, label):
        self.log.append(("begin", label))
        return _FakeUndoTx(self.log)


class _FakeOverlayWidget(object):
    def __init__(self):
        self.visible = False

    def isVisible(self):
        return self.visible


class _FakeOverlay(object):
    def __init__(self):
        self.widget = _FakeOverlayWidget()
        self.rect = None
        self.statuses = []

    def set_rect(self, rect):
        self.rect = tuple(rect)

    def update(self, status):
        self.statuses.append(dict(status))

    def show(self):
        self.widget.visible = True

    def repaint(self):
        pass


class _FakeOverlays(object):
    def __init__(self):
        self.overlay = _FakeOverlay()
        self.cursor_claims = []
        self.releases = 0

    def claim(self, owner, rect):
        del owner
        self.overlay.set_rect(rect)
        return self.overlay

    def release(self, owner):
        del owner
        self.releases += 1

    def claim_cursor(self, owner, surface, style):
        del owner, surface
        self.cursor_claims.append(style)
        return True

    def release_cursor(self, owner):
        del owner


class _FakeInput(object):
    def __init__(self):
        self.claims = []
        self.releases = 0
        self.refreshes = []
        self.guards = []
        self.owner = None

    def claim(self, owner, cb, cancel_cb, surface=None):
        self.owner = owner
        self.claims.append((owner, cb, cancel_cb, surface))

    def release(self, owner):
        if self.owner is owner:
            self.owner = None
        self.releases += 1

    def refresh_owner_wheel_mode(self, owner):
        self.refreshes.append(
            (
                owner,
                bool(getattr(owner, "handles_wheel", False)),
                bool(getattr(owner, "wheel_requires_shift", False)),
                bool(getattr(owner, "wheel_exclusive", False)),
            )
        )

    def rebind_surface(self, owner, surface):
        del owner, surface

    def cursor_position(self):
        return (100.0, 100.0)

    def mouse_button_down(self, button):
        del button
        return False

    def arm_terminal_guard(self, button):
        self.guards.append(button)


class _FakeEval(object):
    def __init__(self):
        self.requests = 0
        self.fcurve_requests = 0

    def request(self):
        self.requests += 1

    def request_fcurve(self):
        self.fcurve_requests += 1


class _FakePlayer(object):
    def __init__(self, system):
        self.system = system
        self.IsPlaying = False
        self.gotos = []

    def Goto(self, fb_time):
        t = int(fb_time.Get()) if hasattr(fb_time, "Get") else int(fb_time)
        self.system.LocalTime = _FakeTime(t)
        self.gotos.append(t)


class _FakeSystem(object):
    def __init__(self, initial_ticks=200):
        self.LocalTime = _FakeTime(initial_ticks)


class _FakeScene(object):
    def __init__(self):
        self.RootModel = None
        self.Characters = ()
        self.evals = 0

    def Evaluate(self):
        self.evals += 1


class _FakeSurface(object):
    def rect(self):
        return self

    def topLeft(self):
        return self

    def mapToGlobal(self, pt):
        del pt
        return self

    def x(self):
        return 0

    def y(self):
        return 0

    def width(self):
        return 1000

    def height(self):
        return 500


class _FakeUIContext(object):
    def add_event_observer(self, cb):
        del cb

    def remove_event_observer(self, cb):
        del cb


class _FakeContext(object):
    def __init__(self, initial_ticks=200):
        self.system = _FakeSystem(initial_ticks=initial_ticks)
        self.player_control = _FakePlayer(self.system)
        self.scene = _FakeScene()
        self.input = _FakeInput()
        self.overlays = _FakeOverlays()
        self.evaluation = _FakeEval()
        self.undo = _FakeUndo()
        self.ui_context = _FakeUIContext()
        self.animation_layer = None
        self.motion_path_settings = {}


class _FakeManager(object):
    def __init__(self):
        self.saved = {}

    def motion_path_settings(self):
        return dict(self.saved)

    def update_motion_path_settings(self, updates):
        self.saved.update(dict(updates))
        return dict(self.saved)


def _ortho_vp():
    # Maps world x in [-100, 100] -> ndc [-1, 1], y in [-50, 50] -> ndc [-1, 1]
    return [
        0.01, 0.0, 0.0, 0.0,
        0.0, 0.02, 0.0, 0.0,
        0.0, 0.0, -0.001, 0.0,
        0.0, 0.0, 0.0, 1.0,
    ]


def _make_dense_foot_target(frame_ticks=100, floor_offset=0.0):
    # Frames 0..8: XZ slides from 0..80, Y dips to floor around frames 2..5 and rises to 30 at frame 8
    times = [i * frame_ticks for i in range(9)]
    xs = [float(i * 10.0) for i in range(9)]
    ys = [20.0, 8.0, 1.5, -0.5, 0.8, 1.2, 6.0, 18.0, 30.0]
    zs = [float(i * 5.0) for i in range(9)]
    rxs = [0.0, 2.0, 5.0, 7.0, 6.0, 4.0, 2.0, 0.0, 0.0]
    rys = [178.0, 179.0, -179.0, -178.0, -179.0, 179.0, 178.0, 175.0, 172.0]
    rzs = [0.0] * 9

    cx = _FakeCurve([_KeyState(t, v) for t, v in zip(times, xs)])
    cy = _FakeCurve([_KeyState(t, v + floor_offset) for t, v in zip(times, ys)])
    cz = _FakeCurve([_KeyState(t, v) for t, v in zip(times, zs)])
    crx = _FakeCurve([_KeyState(t, v) for t, v in zip(times, rxs)])
    cry = _FakeCurve([_KeyState(t, v) for t, v in zip(times, rys)])
    crz = _FakeCurve([_KeyState(t, v) for t, v in zip(times, rzs)])

    from mobu_tools_manager.fcurves.contact_lock import CapturedAxisCurve

    trans_prop = _FakeVectorProp((cx, cy, cz))
    rot_prop = _FakeVectorProp((crx, cry, crz))
    model = _FakeModel("Foot", (cx, cy, cz), (crx, cry, crz), floor_offset=floor_offset)
    trans_curves = {
        "x": CapturedAxisCurve(trans_prop, trans_prop._nodes[0], cx, "translation", "x"),
        "y": CapturedAxisCurve(trans_prop, trans_prop._nodes[1], cy, "translation", "y"),
        "z": CapturedAxisCurve(trans_prop, trans_prop._nodes[2], cz, "translation", "z"),
    }
    rot_curves = {
        "x": CapturedAxisCurve(rot_prop, rot_prop._nodes[0], crx, "rotation", "x"),
        "y": CapturedAxisCurve(rot_prop, rot_prop._nodes[1], cry, "rotation", "y"),
        "z": CapturedAxisCurve(rot_prop, rot_prop._nodes[2], crz, "rotation", "z"),
    }
    target = FootPinTarget(
        model,
        trans_prop,
        trans_curves,
        times[0],
        times[-1],
        frame_ticks=frame_ticks,
        rotation_prop=rot_prop,
        rotation_curves=rot_curves,
    )
    target.floor_y_offset = float(floor_offset)
    return target


class FootPinMathTests(unittest.TestCase):
    def test_raycast_floor_plane_hits_floor_and_rejects_horizon_or_behind(self):
        rect = (0, 0, 1000, 500)
        with mock.patch(
            "mobu_tools_manager.motion_path.foot_pin_math.screen_ray",
            return_value=([0.0, 50.0, 100.0], [0.2, -0.5, -1.0]),
        ):
            hit = raycast_floor_plane(None, (500, 250), rect, None, floor_y=10.0)
        self.assertIsNotNone(hit)
        self.assertAlmostEqual(10.0, hit[1])
        self.assertAlmostEqual(16.0, hit[0], places=4)
        self.assertAlmostEqual(20.0, hit[2], places=4)

        # Parallel to floor
        with mock.patch(
            "mobu_tools_manager.motion_path.foot_pin_math.screen_ray",
            return_value=([0.0, 50.0, 100.0], [1.0, 0.0, 0.0]),
        ):
            self.assertIsNone(raycast_floor_plane(None, (500, 250), rect, None, 0.0))

        # Behind camera (ray points +Y above floor y=0 from origin y=50)
        with mock.patch(
            "mobu_tools_manager.motion_path.foot_pin_math.screen_ray",
            return_value=([0.0, 50.0, 100.0], [0.0, 1.0, 0.0]),
        ):
            self.assertIsNone(raycast_floor_plane(None, (500, 250), rect, None, 0.0))

    def test_sample_floor_ring_and_group_contiguous(self):
        ring, cx, cz = sample_floor_ring_world((10.0, -5.0), 4.0, radius_world=5.0, segments=8)
        self.assertEqual(9, len(ring))
        self.assertTrue(all(abs(pt[1] - 4.0) < 1e-6 for pt in ring))
        self.assertAlmostEqual(4.0, cx[0][1])
        self.assertAlmostEqual(4.0, cz[1][1])
        self.assertEqual(((1, 3), (6, 8)), group_contiguous_indices([3, 1, 2, 8, 6, 7]))

    def test_compute_brush_pin_plan_averages_xz_snaps_band_y_and_applies_falloff(self):
        times = [0, 100, 200, 300, 400, 500, 600]
        world = [
            [0.0, 25.0, 0.0],
            [10.0, 12.0, 2.0],
            [20.0, 2.0, 4.0],
            [30.0, -1.0, 6.0],
            [40.0, 1.0, 8.0],
            [50.0, 14.0, 10.0],
            [60.0, 28.0, 12.0],
        ]
        # Paint indices 2..4 plus index 5 (which is outside snap_range=5cm from floor_y=0 -> keeps Y=14)
        plan = compute_brush_pin_plan(
            grid_times=times,
            orig_world_positions=world,
            painted_indices=(2, 3, 4, 5),
            floor_y=0.0,
            floor_y_offset=3.0,
            floor_snap_range=5.0,
            falloff_frames=2,
            frame_ticks=100,
        )
        # Mean X across 2..5 = (20+30+40+50)/4 = 35.0; Mean Z = (4+6+8+10)/4 = 7.0
        for t in (200, 300, 400):
            wx, wy, wz = plan.pinned_world_by_time[t]
            self.assertAlmostEqual(35.0, wx)
            self.assertAlmostEqual(3.0, wy)  # 0.0 + offset 3.0
            self.assertAlmostEqual(7.0, wz)
        # Frame 5 (t=500): sole_y = 14 - 3 = 11 > 5cm snap range -> keeps original Y=14.0
        self.assertAlmostEqual(35.0, plan.pinned_world_by_time[500][0])
        self.assertAlmostEqual(14.0, plan.pinned_world_by_time[500][1])
        self.assertAlmostEqual(7.0, plan.pinned_world_by_time[500][2])
        # Falloff at t=100 (u=0.5 -> w=0.5): blends between orig[1]=(10,12,2) and edge delta
        self.assertIn(100, plan.falloff_world_by_time)
        self.assertAlmostEqual(cosine_falloff(0.5), 0.5)
        self.assertIn("right", plan.flat_boundary_sides[200])
        self.assertIn("left", plan.flat_boundary_sides[500])

    def test_compute_brush_pin_plan_unwraps_euler_rotation_seam(self):
        times = [0, 100, 200, 300]
        world = [[0.0, 0.0, 0.0] for _ in times]
        rots = [[0.0, 178.0, 0.0], [0.0, -178.0, 0.0], [0.0, 178.0, 0.0], [0.0, 0.0, 0.0]]
        plan = compute_brush_pin_plan(
            grid_times=times,
            orig_world_positions=world,
            painted_indices=(0, 1, 2),
            floor_y=0.0,
            floor_y_offset=0.0,
            floor_snap_range=10.0,
            falloff_frames=0,
            frame_ticks=100,
            orig_rotations=rots,
            lock_rotation=True,
        )
        mean_r = mean_unwrapped_euler(rots[:3])
        self.assertAlmostEqual(179.333333, mean_r[1], places=4)
        self.assertAlmostEqual(mean_r[1], plan.pinned_rot_by_time[100][1], places=4)

    def test_compute_click_range_sparse_inserts_boundaries_anchors_and_animated_parent_keys(self):
        times = [0, 1000, 2000]  # Sparse keys every 10 frames (frame_ticks=100)
        world = [[0.0, 20.0, 0.0], [10.0, 5.0, 10.0], [20.0, 25.0, 20.0]]

        def _sampler(t):
            alpha = float(t) / 2000.0
            return [20.0 * alpha, 20.0, 20.0 * alpha]

        plan = compute_click_range_pin_plan(
            grid_times=times,
            orig_world_positions=world,
            anchor_ticks=1000,
            bwd_frames=2,
            fwd_frames=3,
            frame_ticks=100,
            target_world_xz=(42.0, -15.0),
            floor_y=0.0,
            floor_y_offset=2.5,
            falloff_frames=4,
            orig_world_sampler=_sampler,
            parent_animated=False,
        )
        # Static parent: only boundary keys + existing key inside [800, 1300]
        self.assertEqual({800, 1000, 1300}, set(plan.pinned_world_by_time.keys()))
        self.assertEqual((400, 1700), plan.anchor_preserve_times)
        self.assertEqual({"right"}, plan.flat_boundary_sides[800])
        self.assertEqual({"left"}, plan.flat_boundary_sides[1300])
        self.assertEqual({"left", "right"}, plan.flat_boundary_sides[1000])

        # Animated parent: fills every integer frame inside [800, 1300]
        plan_anim = compute_click_range_pin_plan(
            grid_times=times,
            orig_world_positions=world,
            anchor_ticks=1000,
            bwd_frames=2,
            fwd_frames=3,
            frame_ticks=100,
            target_world_xz=(42.0, -15.0),
            floor_y=0.0,
            floor_y_offset=2.5,
            falloff_frames=4,
            orig_world_sampler=_sampler,
            parent_animated=True,
        )
        self.assertEqual(
            {800, 900, 1000, 1100, 1200, 1300},
            set(plan_anim.pinned_world_by_time.keys()),
        )

    def test_compute_multi_target_click_xz_preserves_relative_offset(self):
        placed = compute_multi_target_click_xz(
            (100.0, 50.0),
            [[10.0, 8.0, 20.0], [20.0, 3.0, 40.0]],
        )
        # Centroid was (15, 30) -> delta (+85, +20)
        self.assertAlmostEqual(95.0, placed[0][0])
        self.assertAlmostEqual(40.0, placed[0][1])
        self.assertAlmostEqual(105.0, placed[1][0])
        self.assertAlmostEqual(60.0, placed[1][1])


class FootPinTargetTests(unittest.TestCase):
    def test_sparse_apply_shrink_and_cancel_leaves_zero_stray_keys(self):
        from mobu_tools_manager.fcurves.contact_lock import CapturedAxisCurve

        times = [0, 1000, 2000]
        cx = _FakeCurve([_KeyState(t, v) for t, v in zip(times, [0.0, 10.0, 20.0])])
        cy = _FakeCurve([_KeyState(t, v) for t, v in zip(times, [20.0, 12.0, 25.0])])
        cz = _FakeCurve([_KeyState(t, v) for t, v in zip(times, [0.0, 5.0, 10.0])])
        prop = _FakeVectorProp((cx, cy, cz))
        model = _FakeModel("Ankle", (cx, cy, cz), floor_offset=8.5)
        curves = {
            "x": CapturedAxisCurve(prop, prop._nodes[0], cx, "translation", "x"),
            "y": CapturedAxisCurve(prop, prop._nodes[1], cy, "translation", "y"),
            "z": CapturedAxisCurve(prop, prop._nodes[2], cz, "translation", "z"),
        }
        target = FootPinTarget(model, prop, curves, 0, 2000, frame_ticks=100)
        target.floor_y_offset = 8.5
        snap = target.capture_pin_snapshot()

        # Expand to [800, 1400] with falloff=300 -> inserts 500, 800, 1400, 1700
        plan_wide = compute_click_range_pin_plan(
            target.grid_times,
            snap["world_positions"],
            anchor_ticks=1000,
            bwd_frames=2,
            fwd_frames=4,
            frame_ticks=100,
            target_world_xz=(33.0, -12.0),
            floor_y=0.0,
            floor_y_offset=target.floor_y_offset,
            falloff_frames=3,
            orig_world_sampler=lambda t: target.evaluate_world_at(t),
            existing_times=target.existing_translation_times(),
        )
        target.apply_pin_plan(plan_wide, snap)
        self.assertEqual([0, 500, 800, 1000, 1400, 1700, 2000], [k.time for k in cy.Keys.states])
        # Verify sole compensation: floor_y=0 + offset=8.5
        self.assertAlmostEqual(8.5, cy.Evaluate(1000))
        self.assertAlmostEqual(33.0, cx.Evaluate(800))

        # Shrink to [900, 1200]: old 500, 800, 1400, 1700 must be gone!
        plan_narrow = compute_click_range_pin_plan(
            target.grid_times,
            snap["world_positions"],
            anchor_ticks=1000,
            bwd_frames=1,
            fwd_frames=2,
            frame_ticks=100,
            target_world_xz=(33.0, -12.0),
            floor_y=0.0,
            floor_y_offset=target.floor_y_offset,
            falloff_frames=3,
            orig_world_sampler=lambda t: target.evaluate_world_at(t),
            existing_times=target.existing_translation_times(),
        )
        target.apply_pin_plan(plan_narrow, snap)
        self.assertEqual([0, 600, 900, 1000, 1200, 1500, 2000], [k.time for k in cy.Keys.states])

        # Lossless restore removes ALL inserted keys and restores exact original values
        target.restore_pin_snapshot(snap)
        self.assertEqual([0, 1000, 2000], [k.time for k in cy.Keys.states])
        self.assertEqual([20.0, 12.0, 25.0], [k.value for k in cy.Keys.states])


class FootPinWheelAndControllerTests(unittest.TestCase):
    def tearDown(self):
        stop_active_foot_pin()

    def test_input_router_exclusive_wheel_suppresses_background_observers(self):
        fake_qt_core = mock.MagicMock()
        fake_qt_core.QEvent.Type.Wheel = 31
        fake_qt_widgets = mock.MagicMock()
        with mock.patch(
            "mobu_tools_manager.runtime._qt_modules",
            return_value=(fake_qt_core, fake_qt_widgets),
        ), mock.patch(
            "mobu_tools_manager.features.ctrl_wheel_frame_scrub._qt_modules",
            return_value=(fake_qt_core, fake_qt_widgets),
        ):
            router = InputRouter()
            scrub_calls = []
            router.add_native_wheel_observer(lambda d: scrub_calls.append(d), (0x11,))
            owner_calls = []
            owner = type(
                "FakeOwner",
                (),
                {
                    "handles_wheel": True,
                    "wheel_requires_shift": False,
                    "wheel_exclusive": True,
                },
            )()
            router.claim(owner, lambda p: owner_calls.append(p), lambda: None)
            self.assertTrue(router.owner_claims_exclusive_wheel())

            with mock.patch.object(router, "virtual_keys_are_down", return_value=True):
                handled = router._capture_native_wheel(120)
            self.assertTrue(handled)
            self.assertEqual([("_owner", 120, (True, True, True))], router._native_wheel_queue)
            self.assertEqual([], scrub_calls)

            # CtrlWheelFrameScrubService._observe_ui_event also yields when owner claims exclusive wheel
            ctx = _FakeContext()
            ctx.input = router
            svc = CtrlWheelFrameScrubService(ctx)
            svc.running = True
            fake_event = mock.MagicMock()
            fake_event.type.return_value = 31
            self.assertFalse(svc._observe_ui_event(None, fake_event))

    def test_controller_mode1_brush_stage_wheel_falloff_commit_and_cancel(self):
        target = _make_dense_foot_target(frame_ticks=100, floor_offset=4.0)
        ctx = _FakeContext(initial_ticks=200)
        mgr = _FakeManager()
        surface = _FakeSurface()

        with mock.patch(
            "mobu_tools_manager.motion_path._base.resolve_viewer_surface_and_rect",
            return_value=(surface, (0, 0, 1000, 500), None),
        ), mock.patch(
            "mobu_tools_manager.motion_path._base.capture_camera_state",
            return_value=(None, (0, 0, 1000, 500), _ortho_vp(), None, [0.0, 0.0, -1.0]),
        ):
            ctrl = FootPinController(
                ctx,
                surface=surface,
                manager=mgr,
                initial_targets=(target,),
                initial_cursor=(500.0, 250.0),
            )
            self.assertTrue(ctrl.start())
            self.assertEqual("brush", ctrl.mode)
            self.assertFalse(ctrl.wheel_exclusive)

            # Frame 2 (x=20, y=5.5) -> ndc_x=0.2 -> lx=600; Frame 3 (x=30, y=3.5) -> lx=650
            sp2 = ctrl._screen_points[target][2]
            ctrl.handle_input({"type": "mouse_press", "button": "left", "cursor": sp2})
            sp3 = ctrl._screen_points[target][3]
            ctrl.handle_input({"type": "mouse_move", "cursor": sp3})
            ctrl.handle_input({"type": "mouse_release", "button": "left", "cursor": sp3})

            self.assertTrue(ctrl.staged)
            self.assertTrue(ctrl.wheel_exclusive)
            # Bare wheel increases falloff live while staged
            prev_falloff = ctrl.falloff_frames
            ctrl.handle_input({"type": "wheel", "wheel_delta": 120})
            self.assertEqual(prev_falloff + 1, ctrl.falloff_frames)

            # Commit with Enter -> 1 undo commit, leaves staged=False
            ctrl.handle_input({"type": "key_press", "key": "RETURN"})
            self.assertFalse(ctrl.staged)
            self.assertFalse(ctrl.wheel_exclusive)
            self.assertIn("commit", ctx.undo.log)
            # Key at frame 2 & 3 have averaged X=25.0 and snapped Y=4.0 (0 + offset 4.0)
            self.assertAlmostEqual(25.0, target.translation_curves["x"].curve.Evaluate(200))
            self.assertAlmostEqual(4.0, target.translation_curves["y"].curve.Evaluate(200))

            # Second stroke followed by Esc restores cleanly without committing
            sp4 = ctrl._screen_points[target][4]
            orig_x4 = target.translation_curves["x"].curve.Evaluate(400)
            ctrl.handle_input({"type": "mouse_press", "button": "left", "cursor": sp4})
            ctrl.handle_input({"type": "mouse_release", "button": "left", "cursor": sp4})
            self.assertTrue(ctrl.staged)
            ctrl.handle_input({"type": "key_press", "key": "ESCAPE"})
            self.assertFalse(ctrl.staged)
            self.assertIn("cancel", ctx.undo.log)
            self.assertAlmostEqual(orig_x4, target.translation_curves["x"].curve.Evaluate(400))
            ctrl.stop()

    def test_controller_mode2_auto_snap_relative_drag_unpinned_scrub_and_commit(self):
        target = _make_dense_foot_target(frame_ticks=100, floor_offset=0.0)
        ctx = _FakeContext(initial_ticks=300)
        mgr = _FakeManager()
        surface = _FakeSurface()

        ray_hits = iter([[10.0, 0.0, 5.0], [22.0, 0.0, -3.0]])

        with mock.patch(
            "mobu_tools_manager.motion_path._base.resolve_viewer_surface_and_rect",
            return_value=(surface, (0, 0, 1000, 500), None),
        ), mock.patch(
            "mobu_tools_manager.motion_path._base.capture_camera_state",
            return_value=(None, (0, 0, 1000, 500), _ortho_vp(), None, [0.0, 0.0, -1.0]),
        ), mock.patch(
            "mobu_tools_manager.motion_path.foot_pin.raycast_floor_plane",
            side_effect=lambda *a, **kw: next(ray_hits, [22.0, 0.0, -3.0]),
        ), mock.patch(
            "mobu_tools_manager.motion_path.foot_pin.frame_ticks_for_context",
            return_value=100,
        ):
            ctrl = FootPinController(
                ctx,
                surface=surface,
                manager=mgr,
                initial_targets=(target,),
                initial_cursor=(500.0, 250.0),
            )
            ctrl.start()
            # Switch to Mode 2 (click_range) via Tab -> immediately stages & snaps vertically under foot at F0=300!
            # Frame 3 of _make_dense_foot_target has x=30.0, y=-0.5, z=15.0
            ctrl.handle_input({"type": "key_press", "key": "TAB"})
            self.assertEqual("click_range", ctrl.mode)
            self.assertTrue(ctrl.staged)
            self.assertTrue(ctrl.handles_wheel)
            self.assertTrue(ctrl.wheel_exclusive)
            self.assertEqual(300, ctrl._click_anchor_ticks)
            self.assertAlmostEqual(30.0, ctrl._click_world_xz[0])
            self.assertAlmostEqual(15.0, ctrl._click_world_xz[1])
            self.assertAlmostEqual(0.0, target.translation_curves["y"].curve.Evaluate(300))

            # Hold LMB & drag -> relative delta (+12, -8) moves pin to (42.0, 7.0) without click jump
            ctrl.handle_input({"type": "mouse_press", "button": "left", "cursor": (500.0, 250.0)})
            self.assertAlmostEqual(30.0, ctrl._click_world_xz[0])
            self.assertAlmostEqual(15.0, ctrl._click_world_xz[1])
            ctrl.handle_input({"type": "mouse_move", "cursor": (560.0, 210.0)})
            ctrl.handle_input({"type": "mouse_release", "button": "left", "cursor": (560.0, 210.0)})
            self.assertAlmostEqual(42.0, ctrl._click_world_xz[0])
            self.assertAlmostEqual(7.0, ctrl._click_world_xz[1])
            self.assertAlmostEqual(42.0, target.translation_curves["x"].curve.Evaluate(300))

            # Bare Wheel Up -> forward range +1 & playhead moves to 400 while showing UNPINNED animation!
            ctrl.handle_input({"type": "wheel", "wheel_delta": 120})
            self.assertEqual(1, ctrl._fwd_frames)
            self.assertEqual("forward", ctrl._active_range_side)
            self.assertTrue(ctrl._range_unpinned_preview)
            self.assertEqual(400, ctx.system.LocalTime.Get())
            # Original animation at frame 4 (t=400) has x=40.0, y=0.8 (unpinned!)
            self.assertAlmostEqual(40.0, target.translation_curves["x"].curve.Evaluate(400))
            self.assertAlmostEqual(0.8, target.translation_curves["y"].curve.Evaluate(400))

            # Tab flips active side to backward (+ settles forward), bare Wheel Up -> backward +1 at 200
            ctrl.handle_input({"type": "key_press", "key": "TAB"})
            self.assertEqual("backward", ctrl._active_range_side)
            self.assertFalse(ctrl._range_unpinned_preview)
            ctrl.handle_input({"type": "wheel", "wheel_delta": 120})
            self.assertEqual(1, ctrl._bwd_frames)
            self.assertTrue(ctrl._range_unpinned_preview)
            self.assertEqual(200, ctx.system.LocalTime.Get())
            self.assertAlmostEqual(20.0, target.translation_curves["x"].curve.Evaluate(200))

            # Auto-settle immediately applies the pin onto [200..400]!
            self.assertTrue(ctrl._settle_range_preview())
            self.assertFalse(ctrl._range_unpinned_preview)
            self.assertAlmostEqual(42.0, target.translation_curves["x"].curve.Evaluate(200))
            self.assertAlmostEqual(42.0, target.translation_curves["x"].curve.Evaluate(400))
            self.assertAlmostEqual(0.0, target.translation_curves["y"].curve.Evaluate(400))

            # Esc in click_range cancels losslessly, restores playhead back to 300, AND exits immediately
            ctrl.handle_input({"type": "key_press", "key": "ESCAPE"})
            self.assertFalse(ctrl.active)
            self.assertFalse(ctrl.staged)
            self.assertFalse(ctrl.handles_wheel)
            self.assertFalse(ctrl.wheel_exclusive)
            self.assertEqual(300, ctx.system.LocalTime.Get())
            self.assertAlmostEqual(30.0, target.translation_curves["x"].curve.Evaluate(300))

            # Restart in click_range, bare Wheel unpinned, then RETURN commits pin & exits cleanly
            mgr.saved["foot_pin_mode"] = "click_range"
            ctrl2 = FootPinController(
                ctx,
                surface=surface,
                manager=mgr,
                initial_targets=(target,),
                initial_cursor=(500.0, 250.0),
            )
            self.assertTrue(ctrl2.start())
            self.assertTrue(ctrl2.staged)
            ctrl2.handle_input({"type": "wheel", "wheel_delta": 120})
            self.assertTrue(ctrl2._range_unpinned_preview)
            ctrl2.handle_input({"type": "key_press", "key": "RETURN"})
            self.assertFalse(ctrl2.active)
            self.assertAlmostEqual(30.0, target.translation_curves["x"].curve.Evaluate(400))
            self.assertAlmostEqual(0.0, target.translation_curves["y"].curve.Evaluate(400))

    def test_controller_mode2_starts_staged_rmb_exits_and_space_advances_to_idle_next_step(self):
        target = _make_dense_foot_target(frame_ticks=100, floor_offset=2.0)
        ctx = _FakeContext(initial_ticks=200)
        mgr = _FakeManager()
        mgr.saved["foot_pin_mode"] = "click_range"
        surface = _FakeSurface()

        with mock.patch(
            "mobu_tools_manager.motion_path._base.resolve_viewer_surface_and_rect",
            return_value=(surface, (0, 0, 1000, 500), None),
        ), mock.patch(
            "mobu_tools_manager.motion_path._base.capture_camera_state",
            return_value=(None, (0, 0, 1000, 500), _ortho_vp(), None, [0.0, 0.0, -1.0]),
        ), mock.patch(
            "mobu_tools_manager.motion_path.foot_pin.raycast_floor_plane",
            side_effect=lambda cam, cursor, rect, inv, floor_y=0.0: [
                float(cursor[0]) * 0.2,
                float(floor_y),
                float(cursor[1]) * 0.2,
            ],
        ), mock.patch(
            "mobu_tools_manager.motion_path.foot_pin.frame_ticks_for_context",
            return_value=100,
        ):
            ctrl = FootPinController(
                ctx,
                surface=surface,
                manager=mgr,
                initial_targets=(target,),
            )
            self.assertTrue(ctrl.start())
            # Starts directly staged vertically under foot at frame 2 (x=20, z=10, offset=2 -> y=2)
            self.assertTrue(ctrl.staged)
            self.assertAlmostEqual(20.0, ctrl._click_world_xz[0])
            self.assertAlmostEqual(10.0, ctrl._click_world_xz[1])
            self.assertAlmostEqual(2.0, target.translation_curves["y"].curve.Evaluate(200))

            # RMB cancels & exits in one click (no intermediate idle reticle)
            ctrl.handle_input({"type": "mouse_press", "button": "right", "cursor": (500.0, 250.0)})
            ctrl.handle_input({"type": "mouse_release", "button": "right", "cursor": (500.0, 250.0)})
            self.assertFalse(ctrl.active)
            self.assertAlmostEqual(3.5, target.translation_curves["y"].curve.Evaluate(200))

            # Space commits and drops to idle (handles_wheel=False, no floor ring) so user can scrub to next step
            ctrl2 = FootPinController(
                ctx,
                surface=surface,
                manager=mgr,
                initial_targets=(target,),
            )
            self.assertTrue(ctrl2.start())
            ctrl2.handle_input({"type": "key_press", "key": "SPACE"})
            self.assertTrue(ctrl2.active)
            self.assertFalse(ctrl2.staged)
            self.assertFalse(ctrl2.handles_wheel)
            overlay_payload = ctrl2._build_foot_pin_overlay_payload((500.0, 250.0))
            self.assertEqual((), overlay_payload["floor_ring_points"])
            ctrl2.stop()

    def test_controller_floor_y_hotkeys_and_rotation_toggle(self):
        target = _make_dense_foot_target(frame_ticks=100, floor_offset=2.0)
        ctx = _FakeContext(initial_ticks=100)
        mgr = _FakeManager()
        surface = _FakeSurface()

        with mock.patch(
            "mobu_tools_manager.motion_path._base.resolve_viewer_surface_and_rect",
            return_value=(surface, (0, 0, 1000, 500), None),
        ), mock.patch(
            "mobu_tools_manager.motion_path._base.capture_camera_state",
            return_value=(None, (0, 0, 1000, 500), _ortho_vp(), None, [0.0, 0.0, -1.0]),
        ):
            ctrl = FootPinController(
                ctx,
                surface=surface,
                manager=mgr,
                initial_targets=(target,),
            )
            ctrl.start()
            # G picks Floor Y from frame 1 sole height (y=8.0 + 2.0 offset -> sole=8.0)
            ctrl.handle_input({"type": "key_press", "key": "G"})
            self.assertAlmostEqual(8.0, ctrl.floor_y)

            # Up / Shift+Down nudge Floor Y
            ctrl.handle_input({"type": "key_press", "key": "UP"})
            self.assertAlmostEqual(9.0, ctrl.floor_y)
            ctrl.handle_input({"type": "key_press", "key": "DOWN", "shift": True})
            self.assertAlmostEqual(8.9, ctrl.floor_y)

            # 0 resets to 0.0
            ctrl.handle_input({"type": "key_press", "key": "0"})
            self.assertAlmostEqual(0.0, ctrl.floor_y)

            # H is no longer a Floor Y edit key; Y enters interactive global-Y Floor Y mode
            ctrl.handle_input({"type": "key_press", "key": "H"})
            self.assertIsNone(ctrl._axis_move_axis)
            ctrl.handle_input({"type": "key_press", "key": "Y"})
            self.assertEqual("y", ctrl._axis_move_axis)
            for ch in ("2", "4", ".", "5"):
                ctrl.handle_input({"type": "key_press", "key": ch, "text": ch})
            ctrl.handle_input({"type": "key_press", "key": "RETURN"})
            self.assertIsNone(ctrl._axis_move_axis)
            self.assertAlmostEqual(24.5, ctrl.floor_y)
            self.assertAlmostEqual(24.5, mgr.saved.get("foot_pin_floor_y"))

            # R toggles lock_rotation
            self.assertFalse(ctrl.lock_rotation)
            ctrl.handle_input({"type": "key_press", "key": "R"})
            self.assertTrue(ctrl.lock_rotation)
            ctrl.stop()

    def test_settings_validation_foot_pin_defaults_and_bounds(self):
        defaults = validate_motion_path_settings()
        self.assertEqual("brush", defaults["foot_pin_mode"])
        self.assertEqual(55, defaults["foot_pin_radius_px"])
        self.assertAlmostEqual(0.0, defaults["foot_pin_floor_y"])
        self.assertAlmostEqual(15.0, defaults["foot_pin_snap_range"])
        self.assertEqual(4, defaults["foot_pin_falloff_frames"])
        self.assertFalse(defaults["foot_pin_lock_rotation"])
        self.assertTrue(defaults["foot_pin_auto_tangents"])

        with self.assertRaises(ValueError):
            validate_motion_path_settings({"foot_pin_mode": "invalid"})
        with self.assertRaises(ValueError):
            validate_motion_path_settings({"foot_pin_falloff_frames": 99})
        with self.assertRaises(ValueError):
            validate_motion_path_settings({"foot_pin_snap_range": -1.0})

    def test_sparse_falloff_wheel_recompute_preserves_nonzero_edge_delta_from_range_edges(self):
        from mobu_tools_manager.fcurves.contact_lock import CapturedAxisCurve

        times = [0, 1000, 1500, 2000]
        cx = _FakeCurve([_KeyState(t, v) for t, v in zip(times, [0.0, 10.0, 15.0, 20.0])])
        cy = _FakeCurve([_KeyState(t, v) for t, v in zip(times, [20.0, 5.0, 15.0, 25.0])])
        cz = _FakeCurve([_KeyState(t, v) for t, v in zip(times, [0.0, 5.0, 7.5, 10.0])])
        prop = _FakeVectorProp((cx, cy, cz))
        model = _FakeModel("Ankle", (cx, cy, cz), floor_offset=0.0)
        curves = {
            "x": CapturedAxisCurve(prop, prop._nodes[0], cx, "translation", "x"),
            "y": CapturedAxisCurve(prop, prop._nodes[1], cy, "translation", "y"),
            "z": CapturedAxisCurve(prop, prop._nodes[2], cz, "translation", "z"),
        }
        target = FootPinTarget(model, prop, curves, 0, 2000, frame_ticks=100)
        snap = target.capture_pin_snapshot()

        # Semi-sparse math check: interior key at 1500 inside right tail (1200, 1600)
        # must still preserve the outer boundary key right_edge=1600!
        semi_plan = compute_click_range_pin_plan(
            target.grid_times,
            snap["world_positions"],
            anchor_ticks=1000,
            bwd_frames=2,
            fwd_frames=2,
            frame_ticks=100,
            target_world_xz=(10.0, 5.0),
            floor_y=0.0,
            floor_y_offset=0.0,
            falloff_frames=4,
            orig_world_sampler=lambda t: target.evaluate_world_at(t),
            existing_times=target.existing_translation_times(),
        )
        self.assertIn(400, semi_plan.anchor_preserve_times)
        self.assertIn(1600, semi_plan.anchor_preserve_times)

        # Live controller check: growing/shrinking falloff via bare Wheel restores
        # snapshot first so no prior preview keys remain and outer anchors keep
        # exact original pre-pin curve values at the range edges.
        ctx = _FakeContext(initial_ticks=1000)
        mgr = _FakeManager()
        mgr.saved.update(
            {
                "foot_pin_mode": "click_range",
                "foot_pin_floor_y": 0.0,
                "foot_pin_falloff_frames": 4,
            }
        )
        surface = _FakeSurface()
        with mock.patch(
            "mobu_tools_manager.motion_path._base.resolve_viewer_surface_and_rect",
            return_value=(surface, (0, 0, 1000, 500), None),
        ), mock.patch(
            "mobu_tools_manager.motion_path._base.capture_camera_state",
            return_value=(None, (0, 0, 1000, 500), _ortho_vp(), None, [0.0, 0.0, -1.0]),
        ), mock.patch(
            "mobu_tools_manager.motion_path.foot_pin.raycast_floor_plane",
            side_effect=lambda cam, cursor, rect, inv, floor_y=0.0: [
                float(cursor[0]) * 0.2,
                float(floor_y),
                float(cursor[1]) * 0.2,
            ],
        ), mock.patch(
            "mobu_tools_manager.motion_path.foot_pin.frame_ticks_for_context",
            return_value=100,
        ):
            ctrl = FootPinController(
                ctx,
                surface=surface,
                manager=mgr,
                initial_targets=(target,),
            )
            self.assertTrue(ctrl.start())
            # Expand fwd +3 (to 1300) with bare Wheel, Tab to backward, +2 (to 800), then settle
            for _ in range(3):
                ctrl.handle_input({"type": "wheel", "wheel_delta": 120})
            ctrl.handle_input({"type": "key_press", "key": "TAB"})
            for _ in range(2):
                ctrl.handle_input({"type": "wheel", "wheel_delta": 120})
            ctrl._settle_range_preview()
            self.assertEqual((2, 3), (ctrl._bwd_frames, ctrl._fwd_frames))
            self.assertFalse(ctrl._range_unpinned_preview)

            # Shrink falloff 4 -> 2 with Shift+Wheel, then grow 2 -> 5
            ctrl.handle_input({"type": "wheel", "wheel_delta": -120, "shift": True})
            ctrl.handle_input({"type": "wheel", "wheel_delta": -120, "shift": True})
            self.assertEqual(2, ctrl.falloff_frames)
            y_keys_narrow = [k.time for k in cy.Keys.states]
            self.assertEqual([0, 600, 800, 1000, 1300, 1500, 2000], y_keys_narrow)

            for _ in range(3):
                ctrl.handle_input({"type": "wheel", "wheel_delta": 120, "shift": True})
            self.assertEqual(5, ctrl.falloff_frames)
            # Falloff 5 around [800..1300] places outer anchors at 300 and 1800,
            # leaving interior 600 cleared and 1800 at original pre-pin Y (~21.0)
            y_keys_wide = [k.time for k in cy.Keys.states]
            self.assertEqual([0, 300, 800, 1000, 1300, 1500, 1800, 2000], y_keys_wide)
            self.assertAlmostEqual(21.0, cy.Evaluate(1800), places=3)
            ctrl.stop()

    def test_controller_mode2_active_direction_and_badge_and_timeline_overlay(self):
        target = _make_dense_foot_target(frame_ticks=100, floor_offset=2.0)
        ctx = _FakeContext(initial_ticks=200)
        ctx.player_control.ZoomWindowStart = type("_SpanT", (), {"Get": lambda self: 0})()
        ctx.player_control.ZoomWindowStop = type("_SpanT", (), {"Get": lambda self: 1000})()
        mgr = _FakeManager()
        mgr.saved.update(
            {
                "foot_pin_mode": "click_range",
                "foot_pin_floor_y": 0.0,
                "foot_pin_falloff_frames": 2,
            }
        )
        surface = _FakeSurface()

        with mock.patch(
            "mobu_tools_manager.motion_path._base.resolve_viewer_surface_and_rect",
            return_value=(surface, (0, 0, 1000, 500), None),
        ), mock.patch(
            "mobu_tools_manager.motion_path._base.capture_camera_state",
            return_value=(None, (0, 0, 1000, 500), _ortho_vp(), None, [0.0, 0.0, -1.0]),
        ), mock.patch(
            "mobu_tools_manager.motion_path.foot_pin.raycast_floor_plane",
            side_effect=lambda cam, cursor, rect, inv, floor_y=0.0: [
                float(cursor[0]) * 0.2,
                float(floor_y),
                float(cursor[1]) * 0.2,
            ],
        ), mock.patch(
            "mobu_tools_manager.motion_path.foot_pin.frame_ticks_for_context",
            return_value=100,
        ):
            ctrl = FootPinController(
                ctx,
                surface=surface,
                manager=mgr,
                initial_targets=(target,),
            )
            self.assertTrue(ctrl.start())
            self.assertIsNotNone(ctrl._timeline_overlay)
            self.assertEqual("forward", ctrl._active_direction)
            self.assertEqual("PIN F2 | FWD -> +0f", ctrl._timeline_overlay.last_geometry["pill_text"])
            self.assertIsNotNone(ctrl._timeline_overlay.last_geometry["start_handle_rect"])
            self.assertIsNotNone(ctrl._timeline_overlay.last_geometry["end_handle_rect"])

            # Bare Wheel expands forward direction in HUD, badge, and Timeline overlay
            ctrl.handle_input({"type": "wheel", "wheel_delta": 120})
            self.assertEqual("forward", ctrl._active_direction)
            payload_fwd = ctrl._build_foot_pin_overlay_payload((500.0, 250.0))
            self.assertIn("[FWD ->]", payload_fwd["range_badge"][2])
            self.assertIn("(UNPINNED)", payload_fwd["range_badge"][2])
            tl_fwd = ctrl._timeline_overlay.last_geometry
            self.assertEqual("forward", tl_fwd["active_direction"])
            self.assertIn("FWD -> +1f (UNPINNED)", tl_fwd["direction_text"])
            self.assertIsNotNone(tl_fwd["fwd_band"])

            # Tab flips to backward side & settles forward; bare Wheel expands backward
            ctrl.handle_input({"type": "key_press", "key": "TAB"})
            ctrl.handle_input({"type": "wheel", "wheel_delta": 120})
            self.assertEqual("backward", ctrl._active_direction)
            payload_bwd = ctrl._build_foot_pin_overlay_payload((500.0, 250.0))
            self.assertIn("[<- BWD]", payload_bwd["range_badge"][2])
            tl_bwd = ctrl._timeline_overlay.last_geometry
            self.assertEqual("backward", tl_bwd["active_direction"])
            self.assertIn("<- BWD -1f (UNPINNED)", tl_bwd["direction_text"])
            self.assertIsNotNone(tl_bwd["bwd_band"])

            # Auto-settle commits unpinned preview while keeping active side cue
            self.assertTrue(ctrl._settle_range_preview())
            self.assertEqual("backward", ctrl._active_direction)
            self.assertFalse(ctrl._range_unpinned_preview)
            tl_settled = ctrl._timeline_overlay.last_geometry
            self.assertEqual("<- BWD -1f", tl_settled["direction_text"])
            self.assertEqual("PIN F2 | <- BWD -1f", tl_settled["pill_text"])

            # Shift+Wheel adjusts falloff cleanly without dropping active side
            ctrl.handle_input({"type": "wheel", "wheel_delta": 120, "shift": True})
            self.assertEqual(3, ctrl.falloff_frames)
            self.assertEqual("backward", ctrl._active_direction)

            tl_ref = ctrl._timeline_overlay
            ctrl.stop()
            self.assertIsNone(ctrl._timeline_overlay)
            self.assertIsNone(tl_ref.last_geometry)

    def test_timeline_overlay_geometry_mapping_and_direction_pills(self):
        from mobu_tools_manager.motion_path.foot_pin_timeline import (
            compute_timeline_overlay_geometry,
            timeline_time_to_x,
            timeline_track_bounds,
        )

        left, track_w = timeline_track_bounds(836.0)
        self.assertAlmostEqual(28.0, left)
        self.assertAlmostEqual(800.0, track_w)
        self.assertAlmostEqual(428.0, timeline_time_to_x(500, 0, 1000, left, track_w))

        geom = compute_timeline_overlay_geometry(
            width=836.0,
            height=40.0,
            start_ticks=0,
            stop_ticks=1000,
            anchor_ticks=500,
            anchor_frame=5,
            pinned_start_ticks=300,
            pinned_end_ticks=800,
            falloff_left_ticks=200,
            falloff_right_ticks=900,
            bwd_frames=2,
            fwd_frames=3,
            falloff_frames=1,
            active_direction="forward",
            unpinned_preview=False,
            mode="click_range",
            staged=True,
        )
        self.assertAlmostEqual(428.0, geom["anchor_x"])
        self.assertEqual("PIN F5", geom["anchor_label"])
        self.assertEqual((268.0, 428.0), geom["bwd_band"])
        self.assertEqual((428.0, 668.0), geom["fwd_band"])
        self.assertEqual([(188.0, 268.0), (668.0, 748.0)], geom["falloff_bands"])
        self.assertEqual("FWD -> +3f", geom["direction_text"])
        self.assertEqual("PIN F5 | FWD -> +3f", geom["pill_text"])

    def test_controller_mode2_xyz_axis_precision_move_numeric_and_cancel(self):
        target = _make_dense_foot_target(frame_ticks=100, floor_offset=2.0)
        ctx = _FakeContext(initial_ticks=200)
        mgr = _FakeManager()
        mgr.saved.update(
            {
                "foot_pin_mode": "click_range",
                "foot_pin_floor_y": 0.0,
                "foot_pin_falloff_frames": 2,
            }
        )
        surface = _FakeSurface()

        with mock.patch(
            "mobu_tools_manager.motion_path._base.resolve_viewer_surface_and_rect",
            return_value=(surface, (0, 0, 1000, 500), None),
        ), mock.patch(
            "mobu_tools_manager.motion_path._base.capture_camera_state",
            return_value=(None, (0, 0, 1000, 500), _ortho_vp(), None, [0.0, 0.0, -1.0]),
        ), mock.patch(
            "mobu_tools_manager.motion_path.foot_pin.raycast_floor_plane",
            side_effect=lambda cam, cursor, rect, inv, floor_y=0.0: [
                float(cursor[0]) * 0.2,
                float(floor_y),
                float(cursor[1]) * 0.2,
            ],
        ), mock.patch(
            "mobu_tools_manager.motion_path.foot_pin.frame_ticks_for_context",
            return_value=100,
        ):
            ctrl = FootPinController(
                ctx,
                surface=surface,
                manager=mgr,
                initial_targets=(target,),
                initial_cursor=(500.0, 250.0),
            )
            self.assertTrue(ctrl.start())
            self.assertTrue(ctrl.staged)
            start_x, start_z = ctrl._click_world_xz
            self.assertAlmostEqual(20.0, start_x)
            self.assertAlmostEqual(10.0, start_z)

            # X moves only X; Shift scales rate 0.25x jump-free; LMB confirms while staying staged
            ctrl.handle_input({"type": "key_press", "key": "X", "cursor": (500.0, 250.0)})
            self.assertEqual("x", ctrl._axis_move_axis)
            ctrl.handle_input({"type": "mouse_move", "cursor": (540.0, 250.0)})
            moved_normal_x = ctrl._click_world_xz[0]
            self.assertGreater(moved_normal_x, start_x)
            self.assertAlmostEqual(start_z, ctrl._click_world_xz[1])

            ctrl.handle_input({"type": "key_press", "key": "SHIFT", "shift": True, "cursor": (540.0, 250.0)})
            ctrl.handle_input({"type": "mouse_move", "cursor": (580.0, 250.0), "shift": True})
            moved_fine_delta = ctrl._click_world_xz[0] - moved_normal_x
            normal_delta = moved_normal_x - start_x
            self.assertAlmostEqual(normal_delta * 0.25, moved_fine_delta, places=4)

            # Numeric input replaces mouse offset cleanly
            for ch in ("-", "3", ".", "5"):
                ctrl.handle_input({"type": "key_press", "key": ch, "text": ch})
            self.assertAlmostEqual(start_x - 3.5, ctrl._click_world_xz[0], places=4)
            ctrl.handle_input({"type": "mouse_press", "button": "left", "cursor": (580.0, 250.0)})
            ctrl.handle_input({"type": "mouse_release", "button": "left", "cursor": (580.0, 250.0)})
            self.assertIsNone(ctrl._axis_move_axis)
            self.assertTrue(ctrl.staged)
            self.assertAlmostEqual(start_x - 3.5, ctrl._click_world_xz[0], places=4)

            # Z moves only Z; Esc cancels only axis move (keeps tool active + staged!)
            saved_x = ctrl._click_world_xz[0]
            ctrl.handle_input({"type": "key_press", "key": "Z", "cursor": (580.0, 250.0)})
            self.assertEqual("z", ctrl._axis_move_axis)
            ctrl.handle_input({"type": "mouse_move", "cursor": (620.0, 250.0)})
            self.assertAlmostEqual(saved_x, ctrl._click_world_xz[0])
            self.assertNotAlmostEqual(start_z, ctrl._click_world_xz[1])
            ctrl.handle_input({"type": "key_press", "key": "ESCAPE"})
            self.assertIsNone(ctrl._axis_move_axis)
            self.assertTrue(ctrl.active)
            self.assertTrue(ctrl.staged)
            self.assertAlmostEqual(start_z, ctrl._click_world_xz[1])

            # Axis switching X -> Z -> Y resets previous axis delta back to start
            ctrl.handle_input({"type": "key_press", "key": "X", "cursor": (580.0, 250.0)})
            ctrl.handle_input({"type": "mouse_move", "cursor": (620.0, 250.0)})
            self.assertGreater(ctrl._click_world_xz[0], saved_x)
            ctrl.handle_input({"type": "key_press", "key": "Z", "cursor": (620.0, 250.0)})
            self.assertEqual("z", ctrl._axis_move_axis)
            self.assertAlmostEqual(saved_x, ctrl._click_world_xz[0])
            ctrl.handle_input({"type": "mouse_move", "cursor": (660.0, 250.0)})
            self.assertNotAlmostEqual(start_z, ctrl._click_world_xz[1])

            # Switch to Y -> resets Z back to start, adjusts Floor Y + foot Y on curve, Enter confirms & persists
            ctrl.handle_input({"type": "key_press", "key": "Y", "cursor": (660.0, 250.0)})
            self.assertEqual("y", ctrl._axis_move_axis)
            self.assertAlmostEqual(start_z, ctrl._click_world_xz[1])
            ctrl.handle_input({"type": "mouse_move", "cursor": (660.0, 210.0)})
            self.assertGreater(ctrl.floor_y, 0.0)
            ctrl.handle_input({"type": "key_press", "key": "RETURN"})
            self.assertIsNone(ctrl._axis_move_axis)
            self.assertTrue(ctrl.staged)
            expected_floor_y = ctrl.floor_y
            self.assertAlmostEqual(expected_floor_y, mgr.saved.get("foot_pin_floor_y"))
            self.assertAlmostEqual(
                expected_floor_y + 2.0,
                target.translation_curves["y"].curve.Evaluate(200),
                places=3,
            )

            # RMB cancels only active axis move and arms release guard without exiting tool
            ctrl.handle_input({"type": "key_press", "key": "Y", "cursor": (660.0, 210.0)})
            for ch in ("5",):
                ctrl.handle_input({"type": "key_press", "key": ch, "text": ch})
            self.assertAlmostEqual(expected_floor_y + 5.0, ctrl.floor_y, places=3)
            ctrl.handle_input({"type": "mouse_press", "button": "right", "cursor": (660.0, 210.0)})
            ctrl.handle_input({"type": "mouse_release", "button": "right", "cursor": (660.0, 210.0)})
            self.assertTrue(ctrl.active)
            self.assertTrue(ctrl.staged)
            self.assertIsNone(ctrl._axis_move_axis)
            self.assertAlmostEqual(expected_floor_y, ctrl.floor_y, places=3)

            # Mid-LMB-drag X lock clears off-axis Z drift and commits cleanly on LMB release
            pre_drag_x, pre_drag_z = ctrl._click_world_xz
            ctrl.handle_input({"type": "mouse_press", "button": "left", "cursor": (500.0, 250.0)})
            self.assertTrue(ctrl.dragging_click)
            ctrl.handle_input({"type": "mouse_move", "cursor": (540.0, 290.0)})
            self.assertNotAlmostEqual(pre_drag_z, ctrl._click_world_xz[1])
            ctrl.handle_input({"type": "key_press", "key": "X", "cursor": (540.0, 290.0)})
            self.assertEqual("x", ctrl._axis_move_axis)
            self.assertTrue(ctrl._axis_move_from_drag)
            self.assertAlmostEqual(pre_drag_z, ctrl._click_world_xz[1])
            ctrl.handle_input({"type": "mouse_move", "cursor": (580.0, 290.0)})
            self.assertGreater(ctrl._click_world_xz[0], pre_drag_x)
            self.assertAlmostEqual(pre_drag_z, ctrl._click_world_xz[1])
            ctrl.handle_input({"type": "mouse_release", "button": "left", "cursor": (580.0, 290.0)})
            self.assertFalse(ctrl.dragging_click)
            self.assertIsNone(ctrl._axis_move_axis)

            ctrl.stop()

    def test_controller_mode2_wheel_tab_flip_shift_wheel_falloff_and_ctrl_scrub(self):
        target = _make_dense_foot_target(frame_ticks=100, floor_offset=2.0)
        ctx = _FakeContext(initial_ticks=300)
        mgr = _FakeManager()
        mgr.saved.update(
            {
                "foot_pin_mode": "click_range",
                "foot_pin_floor_y": 0.0,
                "foot_pin_falloff_frames": 2,
            }
        )
        surface = _FakeSurface()

        with mock.patch(
            "mobu_tools_manager.motion_path._base.resolve_viewer_surface_and_rect",
            return_value=(surface, (0, 0, 1000, 500), None),
        ), mock.patch(
            "mobu_tools_manager.motion_path._base.capture_camera_state",
            return_value=(None, (0, 0, 1000, 500), _ortho_vp(), None, [0.0, 0.0, -1.0]),
        ), mock.patch(
            "mobu_tools_manager.motion_path.foot_pin.raycast_floor_plane",
            side_effect=lambda cam, cursor, rect, inv, floor_y=0.0: [
                float(cursor[0]) * 0.2,
                float(floor_y),
                float(cursor[1]) * 0.2,
            ],
        ), mock.patch(
            "mobu_tools_manager.motion_path.foot_pin.frame_ticks_for_context",
            return_value=100,
        ):
            ctrl = FootPinController(
                ctx,
                surface=surface,
                manager=mgr,
                initial_targets=(target,),
            )
            self.assertTrue(ctrl.start())
            self.assertEqual("forward", ctrl._active_range_side)

            # Bare Wheel expands forward to frame 5 (unpinned), Tab settles + flips to backward
            ctrl.handle_input({"type": "wheel", "wheel_delta": 120})
            ctrl.handle_input({"type": "wheel", "wheel_delta": 120})
            self.assertEqual(2, ctrl._fwd_frames)
            self.assertEqual(500, ctx.system.LocalTime.Get())
            self.assertTrue(ctrl._range_unpinned_preview)

            ctrl.handle_input({"type": "key_press", "key": "TAB"})
            self.assertFalse(ctrl._range_unpinned_preview)
            self.assertEqual("backward", ctrl._active_range_side)
            self.assertEqual(300, ctx.system.LocalTime.Get())
            self.assertAlmostEqual(2.0, target.translation_curves["y"].curve.Evaluate(500))

            # Bare Wheel now expands backward (+1f -> frame 2)
            ctrl.handle_input({"type": "wheel", "wheel_delta": 120})
            self.assertEqual(1, ctrl._bwd_frames)
            self.assertEqual(200, ctx.system.LocalTime.Get())
            self.assertTrue(ctrl._range_unpinned_preview)

            # Ctrl+Wheel settles unpinned preview and scrubs pinned playhead (+1f -> 300) without changing range
            ctrl.handle_input({"type": "wheel", "wheel_delta": 120, "control": True})
            self.assertFalse(ctrl._range_unpinned_preview)
            self.assertEqual((1, 2), (ctrl._bwd_frames, ctrl._fwd_frames))
            self.assertEqual(300, ctx.system.LocalTime.Get())
            self.assertAlmostEqual(2.0, target.translation_curves["y"].curve.Evaluate(200))

            # Shift+Wheel adjusts falloff frames
            ctrl.handle_input({"type": "wheel", "wheel_delta": 120, "shift": True})
            self.assertEqual(3, ctrl.falloff_frames)

            # B switches Click+Range -> Brush; Tab or Shift+Tab switches Brush -> Click+Range
            ctrl.handle_input({"type": "key_press", "key": "B"})
            self.assertEqual("brush", ctrl.mode)
            ctrl.handle_input({"type": "key_press", "key": "BACKTAB", "shift": True})
            self.assertEqual("click_range", ctrl.mode)
            self.assertTrue(ctrl.staged)
            ctrl.stop()

    def test_timeline_overlay_handle_rects_hit_test_and_drag(self):
        from mobu_tools_manager.motion_path.foot_pin_timeline import (
            compute_handle_rects,
            compute_timeline_overlay_geometry,
            hit_test_timeline_handle,
            timeline_x_to_frame,
        )

        # Zero-span handles sit side-by-side around anchor without overlapping
        s0, e0 = compute_handle_rects(428.0, 428.0, 2.0, 14.0, 28.0, 828.0)
        self.assertIsNotNone(s0)
        self.assertIsNotNone(e0)
        self.assertLessEqual(s0[0] + s0[2], e0[0])

        # Pixels convert back cleanly to frames
        self.assertEqual(5, timeline_x_to_frame(428.0, 0, 1000, 28.0, 800.0, 100))
        self.assertEqual(8, timeline_x_to_frame(668.0, 0, 1000, 28.0, 800.0, 100))

        geom = compute_timeline_overlay_geometry(
            width=836.0,
            height=40.0,
            start_ticks=0,
            stop_ticks=1000,
            anchor_ticks=500,
            anchor_frame=5,
            pinned_start_ticks=300,
            pinned_end_ticks=800,
            falloff_left_ticks=200,
            falloff_right_ticks=900,
            bwd_frames=2,
            fwd_frames=3,
            falloff_frames=1,
            active_direction="forward",
            unpinned_preview=False,
            mode="click_range",
            staged=True,
        )
        self.assertEqual("start", hit_test_timeline_handle(268.0, 8.0, geom))
        self.assertEqual("end", hit_test_timeline_handle(668.0, 8.0, geom))
        self.assertIsNone(hit_test_timeline_handle(450.0, 8.0, geom))

        # Full controller drag test on Timeline [Start] and [End] handles
        target = _make_dense_foot_target(frame_ticks=100, floor_offset=2.0)
        ctx = _FakeContext(initial_ticks=500)
        ctx.player_control.ZoomWindowStart = type("_SpanT", (), {"Get": lambda self: 0})()
        ctx.player_control.ZoomWindowStop = type("_SpanT", (), {"Get": lambda self: 1000})()
        mgr = _FakeManager()
        mgr.saved.update({"foot_pin_mode": "click_range", "foot_pin_floor_y": 0.0, "foot_pin_falloff_frames": 2})
        surface = _FakeSurface()

        with mock.patch(
            "mobu_tools_manager.motion_path._base.resolve_viewer_surface_and_rect",
            return_value=(surface, (0, 0, 1000, 500), None),
        ), mock.patch(
            "mobu_tools_manager.motion_path._base.capture_camera_state",
            return_value=(None, (0, 0, 1000, 500), _ortho_vp(), None, [0.0, 0.0, -1.0]),
        ), mock.patch(
            "mobu_tools_manager.motion_path.foot_pin.frame_ticks_for_context",
            return_value=100,
        ):
            ctrl = FootPinController(
                ctx,
                surface=surface,
                manager=mgr,
                initial_targets=(target,),
            )
            self.assertTrue(ctrl.start())
            # Provide simulated screen-space geometry rect matching width=836 at origin (100, 700)
            ctrl._timeline_overlay._overlay_global_rect = (100.0, 700.0, 836.0, 40.0)
            ctrl._timeline_overlay.update(
                {**ctrl._build_timeline_overlay_state(), "fallback_width": 836.0, "fallback_height": 40.0, "fallback_global_rect": (100.0, 700.0, 836.0, 40.0)}
            )
            end_rect = ctrl._timeline_overlay.last_geometry["end_handle_rect"]
            start_rect = ctrl._timeline_overlay.last_geometry["start_handle_rect"]

            # Clicking Timeline OUTSIDE handles passes through to native scrub; clicking handle captures
            non_handle_pt = (100.0 + 750.0, 700.0 + 10.0)
            self.assertTrue(ctrl.should_pass_through({"type": "mouse_press", "button": "left", "cursor": non_handle_pt}))
            end_pt = (100.0 + end_rect[0] + end_rect[2] * 0.5, 700.0 + end_rect[1] + end_rect[3] * 0.5)
            self.assertFalse(ctrl.should_pass_through({"type": "mouse_press", "button": "left", "cursor": end_pt}))

            # Drag End handle to F8 (x_local = 28 + 0.8 * 800 = 668 -> global 768)
            ctrl.handle_input({"type": "mouse_press", "button": "left", "cursor": end_pt})
            self.assertEqual("end", ctrl._dragging_timeline_handle)
            self.assertTrue(ctrl._range_unpinned_preview)
            ctrl.handle_input({"type": "mouse_move", "cursor": (100.0 + 668.0, 710.0)})
            self.assertEqual(3, ctrl._fwd_frames)
            self.assertEqual(800, ctx.system.LocalTime.Get())
            self.assertTrue(ctrl._range_unpinned_preview)
            ctrl.handle_input({"type": "mouse_release", "button": "left", "cursor": (100.0 + 668.0, 710.0)})
            self.assertIsNone(ctrl._dragging_timeline_handle)
            self.assertFalse(ctrl._range_unpinned_preview)
            self.assertAlmostEqual(2.0, target.translation_curves["y"].curve.Evaluate(800))

            # Drag Start handle to F2 (x_local = 28 + 0.2 * 800 = 188 -> global 288)
            ctrl._timeline_overlay._overlay_global_rect = (100.0, 700.0, 836.0, 40.0)
            start_rect = ctrl._timeline_overlay.last_geometry["start_handle_rect"]
            start_pt = (100.0 + start_rect[0] + start_rect[2] * 0.5, 700.0 + start_rect[1] + start_rect[3] * 0.5)
            ctrl.handle_input({"type": "mouse_press", "button": "left", "cursor": start_pt})
            self.assertEqual("start", ctrl._dragging_timeline_handle)
            ctrl.handle_input({"type": "mouse_move", "cursor": (100.0 + 188.0, 710.0)})
            self.assertEqual(3, ctrl._bwd_frames)
            self.assertEqual(200, ctx.system.LocalTime.Get())
            ctrl.handle_input({"type": "mouse_release", "button": "left", "cursor": (100.0 + 188.0, 710.0)})
            self.assertFalse(ctrl._range_unpinned_preview)
            self.assertAlmostEqual(2.0, target.translation_curves["y"].curve.Evaluate(200))
            ctrl.stop()

    def test_input_router_tab_and_backtab_reach_foot_pin_with_block_alt_menu_focus(self):
        import types
        from mobu_tools_manager.features import block_alt_menu_focus
        from mobu_tools_manager.runtime import InputRouter

        class _FakeKeyEvent(object):
            def __init__(self, event_type, key, modifiers=0):
                self._type = event_type
                self._key = key
                self._modifiers = modifiers
                self.accepted = None

            def type(self):
                return self._type

            def key(self):
                return self._key

            def modifiers(self):
                return self._modifiers

            def text(self):
                return ""

            def isAutoRepeat(self):
                return False

            def accept(self):
                self.accepted = True

            def ignore(self):
                self.accepted = False

        qt_core = types.SimpleNamespace(
            QEvent=types.SimpleNamespace(
                Type=types.SimpleNamespace(
                    KeyPress=6,
                    KeyRelease=7,
                    ShortcutOverride=51,
                    Wheel=31,
                ),
                KeyPress=6,
                KeyRelease=7,
                ShortcutOverride=51,
                Wheel=31,
            ),
            Qt=types.SimpleNamespace(
                Key=types.SimpleNamespace(
                    Key_Alt=0x01000023,
                    Key_Tab=0x01000001,
                    Key_Backtab=0x01000002,
                ),
                KeyboardModifier=types.SimpleNamespace(
                    NoModifier=0,
                    ShiftModifier=0x02000000,
                    ControlModifier=0x04000000,
                    AltModifier=0x08000000,
                    MetaModifier=0x10000000,
                    KeypadModifier=0x20000000,
                ),
            ),
            QTimer=types.SimpleNamespace(singleShot=lambda _ms, fn: fn()),
        )
        modifiers_box = [0]
        qt_widgets = types.SimpleNamespace(
            QApplication=types.SimpleNamespace(
                keyboardModifiers=lambda: modifiers_box[0],
            )
        )

        router = InputRouter.__new__(InputRouter)
        router.QtCore = qt_core
        router.QtWidgets = qt_widgets
        router.QtGui = types.SimpleNamespace(
            QCursor=types.SimpleNamespace(
                pos=lambda: types.SimpleNamespace(x=lambda: 500, y=lambda: 250)
            )
        )
        router.owner = None
        router.callback = None
        router.cancel_callback = None
        router.surface = None
        router._queue = []
        router._drain_scheduled = False
        router._guard_context_menu_until = 0.0
        router._last_mouse_cursor = (500.0, 250.0)
        router._native_capture_releaser = None
        router._native_wheel_capture_factory = None
        router._initialize_native_wheel_state()

        self.assertEqual("TAB", router.KEY_NAMES.get(0x01000001))
        self.assertEqual("BACKTAB", router.KEY_NAMES.get(0x01000002))

        target = _make_dense_foot_target(frame_ticks=100, floor_offset=2.0)
        ctx = _FakeContext(initial_ticks=500)
        ctx.input = router
        observers = []
        ctx.add_ui_event_observer = lambda fn: observers.append(fn)
        ctx.remove_ui_event_observer = lambda fn: observers.remove(fn) if fn in observers else None
        ctx.diagnostics = types.SimpleNamespace(record=lambda *_a, **_kw: None)
        mgr = _FakeManager()
        mgr.saved.update({"foot_pin_mode": "click_range", "foot_pin_floor_y": 0.0})
        surface = _FakeSurface()

        orig_qt_modules = block_alt_menu_focus._qt_modules
        block_alt_menu_focus._qt_modules = lambda: (qt_core, qt_widgets)
        try:
            block_alt_menu_focus.start(ctx)
            observer = observers[0]

            # Without active modal owner, plain Tab is blocked by BlockAltMenuFocusService
            idle_tab = _FakeKeyEvent(6, 0x01000001, 0)
            self.assertTrue(observer(None, idle_tab))
            self.assertEqual(1, block_alt_menu_focus.status()["blocked_tab_count"])

            with mock.patch(
                "mobu_tools_manager.motion_path._base.resolve_viewer_surface_and_rect",
                return_value=(surface, (0, 0, 1000, 500), None),
            ), mock.patch(
                "mobu_tools_manager.motion_path._base.capture_camera_state",
                return_value=(None, (0, 0, 1000, 500), _ortho_vp(), None, [0.0, 0.0, -1.0]),
            ), mock.patch(
                "mobu_tools_manager.motion_path.foot_pin.frame_ticks_for_context",
                return_value=100,
            ):
                ctrl = FootPinController(
                    ctx,
                    surface=surface,
                    manager=mgr,
                    initial_targets=(target,),
                )
                self.assertTrue(ctrl.start())
                self.assertTrue(router.has_active_owner())
                self.assertEqual("click_range", ctrl.mode)
                self.assertEqual("forward", ctrl._active_range_side)

                # Plain Tab passes BlockAltMenuFocusService -> InputRouter -> FootPin flips to backward
                tab_ev = _FakeKeyEvent(6, 0x01000001, 0)
                self.assertFalse(observer(None, tab_ev))
                self.assertTrue(router.handle_qt_event(None, tab_ev))
                self.assertEqual("backward", ctrl._active_range_side)

                # Bare wheel now expands backward
                ctrl.handle_input({"type": "wheel", "wheel_delta": 120})
                self.assertEqual(1, ctrl._bwd_frames)

                # Shift+Tab emits Qt.Key_Backtab (0x01000002) -> switches mode to brush
                modifiers_box[0] = 0x02000000
                backtab_ev = _FakeKeyEvent(6, 0x01000002, 0x02000000)
                self.assertFalse(observer(None, backtab_ev))
                self.assertTrue(router.handle_qt_event(None, backtab_ev))
                self.assertEqual("brush", ctrl.mode)

                ctrl.stop()
                self.assertFalse(router.has_active_owner())
        finally:
            block_alt_menu_focus.stop()
            block_alt_menu_focus._qt_modules = orig_qt_modules

    def test_empty_additive_layer_captures_pins_cancels_and_reenters(self):
        import types
        from mobu_tools_manager.motion_path.foot_pin import (
            capture_foot_pin_targets,
            stop_active_foot_pin,
            toggle_foot_pin,
        )

        class _FakeLayer(object):
            def __init__(self, name, mode="additive", mute=False):
                self.Name = name
                self.LayerMode = mode
                self.Mute = mute

        class _FakeTake(object):
            def __init__(self):
                self._layers = [
                    _FakeLayer("BaseAnimation", mode="additive"),
                    _FakeLayer("AnimLayer1", mode="additive"),
                ]
                self._cur = 1

            def GetCurrentLayer(self):
                return self._cur

            def GetLayerCount(self):
                return len(self._layers)

            def GetLayer(self, idx):
                return self._layers[int(idx)]

        class _FakeNode(object):
            def __init__(self, curve):
                self.FCurve = curve

        class _FakeProp(object):
            def __init__(self, curves, data):
                self._nodes = [_FakeNode(c) for c in curves]
                self.Data = data

            def IsAnimated(self):
                return True

            def GetAnimationNode(self):
                return types.SimpleNamespace(Nodes=self._nodes)

        # Empty Additive layer curves (0 keys on AnimLayer1), while base animation moves Y=8..2..8
        tx, ty, tz = _FakeCurve([]), _FakeCurve([]), _FakeCurve([])
        rx, ry, rz = _FakeCurve([]), _FakeCurve([]), _FakeCurve([])

        class _FakeAnimatedFoot(object):
            def __init__(self):
                self.Name = "RightFootEffector"
                self.Translation = _FakeProp((tx, ty, tz), (10.0, 6.0, 20.0))
                self.Rotation = _FakeProp((rx, ry, rz), (0.0, 0.0, 0.0))
                self.Parent = None

        model = _FakeAnimatedFoot()
        take = _FakeTake()
        ctx = _FakeContext(initial_ticks=500)
        ctx.take = take
        ctx.animation_layer = 1
        ctx.selection = (model,)
        ctx.player_control.LoopStart = type("_T", (), {"Get": lambda self: 0})()
        ctx.player_control.LoopStop = type("_T", (), {"Get": lambda self: 1000})()
        ctx.player_control.ZoomWindowStart = type("_T", (), {"Get": lambda self: 0})()
        ctx.player_control.ZoomWindowStop = type("_T", (), {"Get": lambda self: 1000})()
        mgr = _FakeManager()
        mgr.saved.update({"foot_pin_mode": "click_range", "foot_pin_floor_y": 0.0, "foot_pin_falloff_frames": 2})
        surface = _FakeSurface()

        def _fake_world_reader(m):
            t_ticks = ctx.system.LocalTime.Get()
            # Underlying base motion: X drifts with time, Y hovers at 6.0
            base_x = 10.0 + float(t_ticks) * 0.01
            base_y = 6.0
            base_z = 20.0
            return (
                ((1.0, 0.0, 0.0), (0.0, 1.0, 0.0), (0.0, 0.0, 1.0)),
                (
                    base_x + (tx.Evaluate(t_ticks) if tx.Keys else 0.0),
                    base_y + (ty.Evaluate(t_ticks) if ty.Keys else 0.0),
                    base_z + (tz.Evaluate(t_ticks) if tz.Keys else 0.0),
                ),
            )

        with mock.patch(
            "mobu_tools_manager.motion_path.foot_pin._is_active_override_layer_safe",
            return_value=False,
        ), mock.patch(
            "mobu_tools_manager.motion_path.foot_pin._is_active_override_layer",
            return_value=False,
        ), mock.patch(
            "mobu_tools_manager.motion_path.foot_pin.frame_ticks_for_context",
            return_value=100,
        ), mock.patch(
            "mobu_tools_manager.motion_path.foot_pin._transport_range_ticks",
            return_value=(0, 1000),
        ), mock.patch(
            "mobu_tools_manager.motion_path.trajectory._read_world_mat3_and_pos",
            side_effect=_fake_world_reader,
        ), mock.patch(
            "mobu_tools_manager.motion_path.foot_pin._read_world_mat3_and_pos",
            side_effect=_fake_world_reader,
        ), mock.patch(
            "mobu_tools_manager.motion_path.foot_pin._resolve_character_floor_offset_y",
            return_value=0.0,
        ), mock.patch(
            "mobu_tools_manager.motion_path._base.resolve_viewer_surface_and_rect",
            return_value=(surface, (0, 0, 1000, 500), None),
        ), mock.patch(
            "mobu_tools_manager.motion_path._base.capture_camera_state",
            return_value=(None, (0, 0, 1000, 500), _ortho_vp(), None, [0.0, 0.0, -1.0]),
        ):
            targets = capture_foot_pin_targets(ctx)
            self.assertEqual(1, len(targets))
            tgt = targets[0]
            self.assertTrue(tgt.is_additive_layer)
            self.assertTrue(tgt.parent_animated)
            self.assertEqual((0.0, 0.0, 0.0), tgt.fallback_local)
            self.assertEqual(0, tgt.grid_times[0])
            self.assertEqual(1000, tgt.grid_times[-1])

            # 1st launch on empty Additive layer -> stages pin delta (-6 on Y), Esc cancels cleanly back to 0 keys
            ctrl1 = toggle_foot_pin(ctx, surface=surface, manager=mgr)
            self.assertIsNotNone(ctrl1)
            self.assertTrue(ctrl1.active)
            self.assertTrue(ctrl1.staged)
            # Anchor at t=500 moved from Y=6.0 to Floor Y=0.0 => additive delta -6.0
            self.assertAlmostEqual(-6.0, ty.Evaluate(500), places=3)
            # Falloff anchor keys at 300 and 700 stay at 0.0
            self.assertAlmostEqual(0.0, ty.Evaluate(300), places=3)
            self.assertAlmostEqual(0.0, ty.Evaluate(700), places=3)
            ctrl1.handle_input({"type": "key_press", "key": "ESCAPE"})
            self.assertFalse(ctrl1.active)
            self.assertEqual(0, len(ty.Keys))

            # 2nd launch immediately after cancel -> succeeds again, expand backward + commit via Enter
            ctrl2 = toggle_foot_pin(ctx, surface=surface, manager=mgr)
            self.assertIsNotNone(ctrl2)
            self.assertTrue(ctrl2.active)
            ctrl2.handle_input({"type": "key_press", "key": "TAB"})
            self.assertEqual("backward", ctrl2._active_range_side)
            ctrl2.handle_input({"type": "wheel", "wheel_delta": 120})
            self.assertEqual(1, ctrl2._bwd_frames)
            ctrl2.handle_input({"type": "key_press", "key": "ENTER"})
            self.assertFalse(ctrl2.active)
            self.assertGreater(len(ty.Keys), 0)
            self.assertAlmostEqual(-6.0, ty.Evaluate(400), places=3)
            self.assertAlmostEqual(-6.0, ty.Evaluate(500), places=3)

            # 3rd launch after commit (partial keys on Additive layer) -> still spans full 0..1000 range!
            ctx.system.LocalTime = _FakeTime(900)
            ctrl3 = toggle_foot_pin(ctx, surface=surface, manager=mgr)
            self.assertIsNotNone(ctrl3)
            self.assertEqual(0, ctrl3.targets[0].grid_times[0])
            self.assertEqual(1000, ctrl3.targets[0].grid_times[-1])
            stop_active_foot_pin()

    def test_native_shift_wheel_preserves_hook_time_shift_and_never_alters_pin_range(self):
        import types
        from mobu_tools_manager.runtime import InputRouter

        qt_core = types.SimpleNamespace(
            Qt=types.SimpleNamespace(
                KeyboardModifier=types.SimpleNamespace(
                    NoModifier=0,
                    ShiftModifier=0x02000000,
                    ControlModifier=0x04000000,
                    AltModifier=0x08000000,
                    MetaModifier=0x10000000,
                    KeypadModifier=0x20000000,
                ),
            ),
        )
        # Simulate stale Qt cached modifiers returning NoModifier even when Shift was held at wheel time
        qt_widgets = types.SimpleNamespace(
            QApplication=types.SimpleNamespace(
                keyboardModifiers=lambda: 0,
                queryKeyboardModifiers=lambda: 0,
            )
        )
        router = InputRouter.__new__(InputRouter)
        router.QtCore = qt_core
        router.QtWidgets = qt_widgets
        router.QtGui = types.SimpleNamespace(
            QCursor=types.SimpleNamespace(
                pos=lambda: types.SimpleNamespace(x=lambda: 500, y=lambda: 250)
            )
        )
        router.owner = None
        router.callback = None
        router.cancel_callback = None
        router.surface = None
        router._queue = []
        router._drain_scheduled = False
        router._guard_context_menu_until = 0.0
        router._last_mouse_cursor = (500.0, 250.0)
        router._native_capture_releaser = None
        router._native_wheel_capture_factory = None
        router._initialize_native_wheel_state()

        target = _make_dense_foot_target(frame_ticks=100, floor_offset=2.0)
        ctx = _FakeContext(initial_ticks=500)
        ctx.input = router
        mgr = _FakeManager()
        mgr.saved.update({"foot_pin_mode": "click_range", "foot_pin_floor_y": 0.0, "foot_pin_falloff_frames": 4})
        surface = _FakeSurface()

        with mock.patch(
            "mobu_tools_manager.motion_path._base.resolve_viewer_surface_and_rect",
            return_value=(surface, (0, 0, 1000, 500), None),
        ), mock.patch(
            "mobu_tools_manager.motion_path._base.capture_camera_state",
            return_value=(None, (0, 0, 1000, 500), _ortho_vp(), None, [0.0, 0.0, -1.0]),
        ), mock.patch(
            "mobu_tools_manager.motion_path.foot_pin.frame_ticks_for_context",
            return_value=100,
        ):
            ctrl = FootPinController(
                ctx,
                surface=surface,
                manager=mgr,
                initial_targets=(target,),
            )
            self.assertTrue(ctrl.start())
            # Bare wheel expands forward range to +2
            with mock.patch.object(router, "virtual_keys_are_down", return_value=False):
                router._capture_native_wheel(120)
                router._capture_native_wheel(120)
            router._drain_native_wheel_queue()
            self.assertEqual((0, 2), (ctrl._bwd_frames, ctrl._fwd_frames))
            self.assertEqual(4, ctrl.falloff_frames)

            # Scroll 3 notches with Shift held, then release Shift BEFORE draining queue
            with mock.patch.object(
                router,
                "virtual_keys_are_down",
                side_effect=lambda vks: any(k in (0x10, 0xA0, 0xA1) for k in vks),
            ):
                router._capture_native_wheel(120)
                router._capture_native_wheel(120)
                router._capture_native_wheel(120)

            # Shift is now released and Qt keyboardModifiers() == 0 when drain executes
            with mock.patch.object(router, "virtual_keys_are_down", return_value=False):
                router._drain_native_wheel_queue()

            # Falloff increased by +3 (4 -> 7) while pin range stayed strictly (0, 2)!
            self.assertEqual(7, ctrl.falloff_frames)
            self.assertEqual((0, 2), (ctrl._bwd_frames, ctrl._fwd_frames))
            ctrl.stop()

    def test_foot_pin_does_not_claim_blank_cursor_on_start(self):
        target = _make_dense_foot_target(frame_ticks=100, floor_offset=2.0)
        ctx = _FakeContext(initial_ticks=500)
        mgr = _FakeManager()
        mgr.saved.update({"foot_pin_mode": "click_range"})
        surface = _FakeSurface()

        with mock.patch(
            "mobu_tools_manager.motion_path._base.resolve_viewer_surface_and_rect",
            return_value=(surface, (0, 0, 1000, 500), None),
        ), mock.patch(
            "mobu_tools_manager.motion_path._base.capture_camera_state",
            return_value=(None, (0, 0, 1000, 500), _ortho_vp(), None, [0.0, 0.0, -1.0]),
        ), mock.patch(
            "mobu_tools_manager.motion_path.foot_pin.frame_ticks_for_context",
            return_value=100,
        ):
            ctrl = FootPinController(
                ctx,
                surface=surface,
                manager=mgr,
                initial_targets=(target,),
                initial_cursor=(500.0, 250.0),
            )
            self.assertTrue(ctrl.start())
            self.assertEqual([], ctx.overlays.cursor_claims)
            self.assertFalse(ctrl._cursor_claimed)
            ctrl.stop()

    def test_foot_pin_mouse_and_context_menu_pass_through_outside_viewer_and_track_external_drag(self):
        target = _make_dense_foot_target(frame_ticks=100, floor_offset=2.0)
        ctx = _FakeContext(initial_ticks=500)
        mgr = _FakeManager()
        mgr.saved.update({"foot_pin_mode": "brush"})
        surface = _FakeSurface()

        with mock.patch(
            "mobu_tools_manager.motion_path._base.resolve_viewer_surface_and_rect",
            return_value=(surface, (0, 0, 1000, 500), None),
        ), mock.patch(
            "mobu_tools_manager.motion_path._base.capture_camera_state",
            return_value=(None, (0, 0, 1000, 500), _ortho_vp(), None, [0.0, 0.0, -1.0]),
        ), mock.patch(
            "mobu_tools_manager.motion_path.foot_pin.frame_ticks_for_context",
            return_value=100,
        ):
            ctrl = FootPinController(
                ctx,
                surface=surface,
                manager=mgr,
                initial_targets=(target,),
                initial_cursor=(500.0, 250.0),
            )
            self.assertTrue(ctrl.start())
            # Brush ring is shown when pointer is inside the 3D Viewport
            self.assertIsNotNone(ctx.overlays.overlay.statuses[-1].get("brush_circle"))

            # Inside viewer: mouse press/move/context_menu are owned by Foot Pin
            self.assertFalse(ctrl.should_pass_through({"type": "mouse_press", "button": "left", "cursor": (300.0, 200.0)}))
            self.assertFalse(ctrl.should_pass_through({"type": "context_menu", "cursor": (300.0, 200.0)}))

            # Outside viewer (e.g. FCurves below viewer at y=650): passes through & hides brush circle
            self.assertTrue(ctrl.should_pass_through({"type": "mouse_move", "cursor": (400.0, 650.0)}))
            self.assertIsNone(ctx.overlays.overlay.statuses[-1].get("brush_circle"))
            self.assertTrue(ctrl.should_pass_through({"type": "context_menu", "cursor": (400.0, 650.0)}))

            # Start LMB drag in FCurves and sweep across viewer edge -> stays passed through until release
            self.assertTrue(ctrl.should_pass_through({"type": "mouse_press", "button": "left", "cursor": (400.0, 650.0)}))
            self.assertTrue(ctrl._external_drag_active)
            self.assertTrue(ctrl.should_pass_through({"type": "mouse_move", "cursor": (400.0, 250.0), "any_button_down": True}))
            self.assertTrue(ctrl.should_pass_through({"type": "mouse_release", "button": "left", "cursor": (400.0, 250.0)}))
            self.assertFalse(ctrl._external_drag_active)

            # Next press inside viewer is captured again
            self.assertFalse(ctrl.should_pass_through({"type": "mouse_press", "button": "left", "cursor": (400.0, 250.0)}))
            ctrl.stop()

    def test_foot_pin_floating_window_and_popup_pass_through_even_inside_viewer_rect(self):
        target = _make_dense_foot_target(frame_ticks=100, floor_offset=2.0)
        ctx = _FakeContext(initial_ticks=500)
        mgr = _FakeManager()
        mgr.saved.update({"foot_pin_mode": "click_range"})
        surface = _FakeSurface()

        with mock.patch(
            "mobu_tools_manager.motion_path._base.resolve_viewer_surface_and_rect",
            return_value=(surface, (0, 0, 1000, 500), None),
        ), mock.patch(
            "mobu_tools_manager.motion_path._base.capture_camera_state",
            return_value=(None, (0, 0, 1000, 500), _ortho_vp(), None, [0.0, 0.0, -1.0]),
        ), mock.patch(
            "mobu_tools_manager.motion_path.foot_pin.frame_ticks_for_context",
            return_value=100,
        ):
            ctrl = FootPinController(
                ctx,
                surface=surface,
                manager=mgr,
                initial_targets=(target,),
                initial_cursor=(500.0, 250.0),
            )
            self.assertTrue(ctrl.start())
            # Coordinates are inside (0, 0, 1000, 500), but event targets a floating FCurves window
            self.assertTrue(
                ctrl.should_pass_through(
                    {
                        "type": "mouse_press",
                        "button": "left",
                        "cursor": (500.0, 250.0),
                        "outside_surface_window": True,
                    }
                )
            )
            self.assertTrue(
                ctrl.should_pass_through(
                    {
                        "type": "wheel",
                        "wheel_delta": 120,
                        "cursor": (500.0, 250.0),
                        "outside_surface_window": True,
                    }
                )
            )
            # Open popup menu / modal dialog passes through mouse, wheel, and Enter/Esc
            self.assertTrue(
                ctrl.should_pass_through(
                    {
                        "type": "key_press",
                        "key": "ESCAPE",
                        "cursor": (500.0, 250.0),
                        "popup_or_modal": True,
                    }
                )
            )
            ctrl.stop()

    def test_foot_pin_wheel_scoped_to_viewer_rect_in_native_hook_and_qt_filter(self):
        import types
        from mobu_tools_manager.runtime import InputRouter

        qt_core = types.SimpleNamespace(
            Qt=types.SimpleNamespace(
                KeyboardModifier=types.SimpleNamespace(
                    NoModifier=0,
                    ShiftModifier=0x02000000,
                    ControlModifier=0x04000000,
                    AltModifier=0x08000000,
                    MetaModifier=0x10000000,
                    KeypadModifier=0x20000000,
                ),
            ),
        )
        qt_widgets = types.SimpleNamespace(
            QApplication=types.SimpleNamespace(
                keyboardModifiers=lambda: 0,
                queryKeyboardModifiers=lambda: 0,
            )
        )
        router = InputRouter.__new__(InputRouter)
        router.QtCore = qt_core
        router.QtWidgets = qt_widgets
        router.QtGui = types.SimpleNamespace(
            QCursor=types.SimpleNamespace(
                pos=lambda: types.SimpleNamespace(x=lambda: 500, y=lambda: 250)
            )
        )
        router.owner = None
        router.callback = None
        router.cancel_callback = None
        router.surface = None
        router._queue = []
        router._drain_scheduled = False
        router._guard_context_menu_until = 0.0
        router._last_mouse_cursor = (500.0, 250.0)
        router._native_capture_releaser = None
        router._native_wheel_capture_factory = None
        router._initialize_native_wheel_state()

        bg_scrub = []
        router.add_native_wheel_observer(lambda d: bg_scrub.append(d), (0x11,))

        target = _make_dense_foot_target(frame_ticks=100, floor_offset=2.0)
        ctx = _FakeContext(initial_ticks=500)
        ctx.input = router
        mgr = _FakeManager()
        mgr.saved.update({"foot_pin_mode": "click_range"})
        surface = _FakeSurface()

        with mock.patch(
            "mobu_tools_manager.motion_path._base.resolve_viewer_surface_and_rect",
            return_value=(surface, (0, 0, 1000, 500), None),
        ), mock.patch(
            "mobu_tools_manager.motion_path._base.capture_camera_state",
            return_value=(None, (0, 0, 1000, 500), _ortho_vp(), None, [0.0, 0.0, -1.0]),
        ), mock.patch(
            "mobu_tools_manager.motion_path.foot_pin.frame_ticks_for_context",
            return_value=100,
        ):
            ctrl = FootPinController(
                ctx,
                surface=surface,
                manager=mgr,
                initial_targets=(target,),
                initial_cursor=(500.0, 250.0),
            )
            self.assertTrue(ctrl.start())
            self.assertEqual(((0.0, 0.0, 1000.0, 500.0),), router._owner_wheel_rects)

            # Bare wheel inside Viewer -> captured by Foot Pin
            with mock.patch.object(router, "virtual_keys_are_down", return_value=False):
                self.assertTrue(router._capture_native_wheel(120, cursor_pt=(500, 250)))
                # Bare wheel outside Viewer (e.g. over FCurves at y=700) -> NOT captured (passes to FCurves!)
                self.assertFalse(router._capture_native_wheel(120, cursor_pt=(500, 700)))
            router._drain_native_wheel_queue()
            self.assertEqual(1, ctrl._fwd_frames)

            # Floating window on top of Viewer (different root HWND) -> NOT captured!
            router._owner_wheel_root_hwnd = 1001
            with mock.patch.object(router, "virtual_keys_are_down", return_value=False):
                self.assertFalse(
                    router._capture_native_wheel(
                        120,
                        cursor_pt=(500, 250),
                        cursor_root_hwnd=2002,
                    )
                )
                self.assertTrue(
                    router._capture_native_wheel(
                        120,
                        cursor_pt=(500, 250),
                        cursor_root_hwnd=1001,
                    )
                )
            router._drain_native_wheel_queue()
            self.assertEqual(2, ctrl._fwd_frames)

            # Ctrl+Wheel outside Viewer falls back cleanly to background observer (CtrlWheelFrameScrub)
            with mock.patch.object(
                router,
                "virtual_keys_are_down",
                side_effect=lambda vks: any(k in (0x11, 0xA2, 0xA3) for k in vks),
            ):
                self.assertTrue(router._capture_native_wheel(120, cursor_pt=(500, 700)))
            router._drain_native_wheel_queue()
            self.assertEqual([120], bg_scrub)
            self.assertEqual(2, ctrl._fwd_frames)

            # owner_claims_exclusive_wheel also respects cursor rect
            self.assertTrue(router.owner_claims_exclusive_wheel(cursor_pt=(500.0, 250.0)))
            self.assertFalse(router.owner_claims_exclusive_wheel(cursor_pt=(500.0, 700.0)))

            # Qt wheel event outside Viewer passes through cleanly
            self.assertTrue(ctrl.should_pass_through({"type": "wheel", "wheel_delta": 120, "cursor": (500.0, 700.0)}))
            self.assertFalse(ctrl.should_pass_through({"type": "wheel", "wheel_delta": 120, "cursor": (500.0, 250.0)}))
            ctrl.stop()

    def test_foot_pin_keys_outside_viewer_pass_through_except_commit_cancel_and_respect_focus_block(self):
        target = _make_dense_foot_target(frame_ticks=100, floor_offset=2.0)
        ctx = _FakeContext(initial_ticks=500)
        mgr = _FakeManager()
        mgr.saved.update({"foot_pin_mode": "click_range"})
        surface = _FakeSurface()

        with mock.patch(
            "mobu_tools_manager.motion_path._base.resolve_viewer_surface_and_rect",
            return_value=(surface, (0, 0, 1000, 500), None),
        ), mock.patch(
            "mobu_tools_manager.motion_path._base.capture_camera_state",
            return_value=(None, (0, 0, 1000, 500), _ortho_vp(), None, [0.0, 0.0, -1.0]),
        ), mock.patch(
            "mobu_tools_manager.motion_path.foot_pin.frame_ticks_for_context",
            return_value=100,
        ):
            ctrl = FootPinController(
                ctx,
                surface=surface,
                manager=mgr,
                initial_targets=(target,),
                initial_cursor=(500.0, 250.0),
            )
            self.assertTrue(ctrl.start())

            # Inside viewer: tool hotkeys like R, G, X, Tab are captured by Foot Pin
            for key in ("R", "G", "X", "TAB", "SPACE"):
                self.assertFalse(
                    ctrl.should_pass_through(
                        {"type": "key_press", "key": key, "cursor": (500.0, 250.0)}
                    ),
                    msg="Expected %s inside viewer to be captured" % key,
                )

            # Outside viewer (over FCurves): navigation & general hotkeys pass through
            for key in ("F", "A", "G", "R", "X", "TAB", "SPACE"):
                self.assertTrue(
                    ctrl.should_pass_through(
                        {"type": "key_press", "key": key, "cursor": (500.0, 700.0)}
                    ),
                    msg="Expected %s over FCurves to pass through" % key,
                )

            # Enter and Esc still commit/cancel globally when no text field/popup has focus
            self.assertFalse(
                ctrl.should_pass_through(
                    {"type": "key_press", "key": "ENTER", "cursor": (500.0, 700.0)}
                )
            )
            self.assertFalse(
                ctrl.should_pass_through(
                    {"type": "key_press", "key": "ESCAPE", "cursor": (500.0, 700.0)}
                )
            )

            # When a text box / spinbox has focus, even Enter and Esc pass through!
            self.assertTrue(
                ctrl.should_pass_through(
                    {
                        "type": "key_press",
                        "key": "ENTER",
                        "cursor": (500.0, 700.0),
                        "focus_blocked": True,
                    }
                )
            )
            self.assertTrue(
                ctrl.should_pass_through(
                    {
                        "type": "key_press",
                        "key": "ESCAPE",
                        "cursor": (500.0, 250.0),
                        "focus_blocked": True,
                    }
                )
            )
            ctrl.stop()

    def test_foot_pin_viewer_resize_updates_overlay_and_wheel_scope_rects(self):
        target = _make_dense_foot_target(frame_ticks=100, floor_offset=2.0)
        ctx = _FakeContext(initial_ticks=500)
        mgr = _FakeManager()
        mgr.saved.update({"foot_pin_mode": "click_range"})
        surface = _FakeSurface()

        current_rect = [(0, 0, 1000, 500)]
        with mock.patch(
            "mobu_tools_manager.motion_path._base.resolve_viewer_surface_and_rect",
            side_effect=lambda *_a, **_kw: (surface, current_rect[0], None),
        ), mock.patch(
            "mobu_tools_manager.motion_path._base.capture_camera_state",
            side_effect=lambda *_a, **_kw: (None, current_rect[0], _ortho_vp(), None, [0.0, 0.0, -1.0]),
        ), mock.patch(
            "mobu_tools_manager.motion_path.foot_pin.frame_ticks_for_context",
            return_value=100,
        ):
            ctrl = FootPinController(
                ctx,
                surface=surface,
                manager=mgr,
                initial_targets=(target,),
                initial_cursor=(500.0, 250.0),
            )
            self.assertTrue(ctrl.start())
            self.assertEqual(((0, 0, 1000, 500),), ctrl.native_wheel_scope_rects())

            # Simulate opening a docked FCurves pane at y=300..500, shrinking Viewer height to 300
            refreshes_before = len(ctx.input.refreshes)
            current_rect[0] = (0, 0, 1000, 300)
            ctrl._sync_camera_and_projection(force=True)
            self.assertEqual((0, 0, 1000, 300), ctrl._overlay_rect)
            self.assertEqual(((0, 0, 1000, 300),), ctrl.native_wheel_scope_rects())
            self.assertGreater(len(ctx.input.refreshes), refreshes_before)
            # Point at y=400 is now in FCurves and passes through!
            self.assertTrue(ctrl.should_pass_through({"type": "wheel", "wheel_delta": 120, "cursor": (500.0, 400.0)}))
            self.assertFalse(ctrl.should_pass_through({"type": "wheel", "wheel_delta": 120, "cursor": (500.0, 150.0)}))
            ctrl.stop()

    def test_surface_win32_mapping_never_calls_winId_on_alien_surface(self):
        from mobu_tools_manager.runtime import InputRouter

        class _FakeTopWindow(object):
            def internalWinId(self):
                return 0

            def winId(self):
                raise AssertionError("winId() must never be called")

        class _FakeAlienSurface(object):
            def __init__(self):
                self._win = _FakeTopWindow()

            def window(self):
                return self._win

            def winId(self):
                raise AssertionError("winId() must never be called on alien QOpenGLWidget")

            def internalWinId(self):
                return 0

        root_hwnd, w_rect, q_rect = InputRouter._surface_win32_mapping(_FakeAlienSurface())
        self.assertEqual(0, root_hwnd)
        self.assertIsNone(w_rect)
        self.assertIsNone(q_rect)


if __name__ == "__main__":
    unittest.main()
