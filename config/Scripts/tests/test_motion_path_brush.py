import math
import unittest
from unittest import mock

from mobu_tools_manager.motion_path.grab_brush import (
    MotionPathGrabBrushController,
    active_motion_path_grab_brush,
    stop_active_motion_path_grab_brush,
    toggle_motion_path_grab_brush,
)
from mobu_tools_manager.motion_path.math_ops import (
    ALL_AXES,
    MotionPathAxisConstraint,
    capture_3d_grab_weights,
    compute_3d_grab_world_delta,
    compute_3d_grab_world_targets,
    compute_3d_smooth_step_updates,
    compute_grab_falloff,
    time_window_bounds,
)
from mobu_tools_manager.motion_path.smooth_brush import (
    MotionPathSmoothBrushController,
    active_motion_path_smooth_brush,
    stop_active_motion_path_smooth_brush,
    toggle_motion_path_smooth_brush,
)
from mobu_tools_manager.motion_path.trajectory import (
    TrajectoryTarget,
    _has_multiple_unmuted_layers,
    _is_active_override_layer_safe,
    build_motion_path_overlay_payload,
    capture_motion_path_targets,
)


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
        self.tangent_mode = "auto"
        self.tangent_break = False
        self.left_d = 0.0
        self.right_d = 0.0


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
        self.focused = True
        self._animated = bool(animated)

    def IsAnimated(self):
        return self._animated

    def IsFocused(self):
        return self.focused

    def GetAnimationNode(self):
        return _FakeRootNode(self._nodes)


class _FakeModel(object):
    def __init__(self, name, curves, world_pos=(0.0, 0.0, 0.0), parent=None, world_mat3=None, animated=True):
        self.Name = name
        self.LongName = name
        self.Parent = parent
        self.Translation = _FakeVectorProp(curves, data=world_pos, animated=animated)
        self._world_pos = tuple(world_pos)
        self._world_mat3 = world_mat3 or (
            (1.0, 0.0, 0.0),
            (0.0, 1.0, 0.0),
            (0.0, 0.0, 1.0),
        )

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
        self.begins = []
        self.log = []

    def begin(self, label):
        self.begins.append(label)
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
        self.owner = None
        self.cursor_owner = None

    def claim(self, owner, rect):
        self.owner = owner
        self.overlay.set_rect(rect)
        return self.overlay

    def release(self, owner):
        if self.owner is owner:
            self.owner = None

    def claim_cursor(self, owner, surface, style):
        del surface, style
        self.cursor_owner = owner
        return True

    def release_cursor(self, owner):
        if self.cursor_owner is owner:
            self.cursor_owner = None


class _FakeInput(object):
    def __init__(self):
        self.owner = None
        self.middle_down = False
        self.terminal_guards = []

    def claim(self, owner, handler, stop_cb, surface):
        del handler, stop_cb, surface
        self.owner = owner

    def release(self, owner):
        if self.owner is owner:
            self.owner = None

    def cursor_position(self):
        return (100.0, 100.0)

    def mouse_button_down(self, button):
        return button == "middle" and self.middle_down

    def arm_terminal_guard(self, button):
        self.terminal_guards.append(button)

    def rebind_surface(self, owner, surface):
        pass


class _FakeEval(object):
    def __init__(self):
        self.fcurve_calls = 0
        self.scene_calls = 0

    def request_fcurve(self):
        self.fcurve_calls += 1

    def request(self):
        self.scene_calls += 1


class _FakeUIContext(object):
    def __init__(self):
        self.observers = []

    def add_event_observer(self, cb):
        if cb not in self.observers:
            self.observers.append(cb)

    def remove_event_observer(self, cb):
        if cb in self.observers:
            self.observers.remove(cb)


class _FakeRect(object):
    def __init__(self, x, y, w, h):
        self._x = x
        self._y = y
        self._w = w
        self._h = h

    def topLeft(self):
        return (self._x, self._y)

    def width(self):
        return self._w

    def height(self):
        return self._h


class _FakeSurface(object):
    def rect(self):
        return _FakeRect(0, 0, 800, 600)

    def mapToGlobal(self, pt):
        class _Pt(object):
            def __init__(self, xy):
                self._xy = xy

            def x(self):
                return self._xy[0]

            def y(self):
                return self._xy[1]

        return _Pt(pt)


class _FakeContext(object):
    def __init__(self, models=()):
        self.selection = list(models)
        self.scene = type("Scene", (), {"RootModel": None, "Components": ()})()
        self.system = type("Sys", (), {"LocalTime": _FakeTime(200)})()
        self.player_control = None
        self.animation_layer = None
        self.current_take = None
        self.undo = _FakeUndo()
        self.overlays = _FakeOverlays()
        self.input = _FakeInput()
        self.evaluation = _FakeEval()
        self.ui_context = _FakeUIContext()
        self.interactions = type("IM", (), {"active": None, "cancel": lambda self: None})()
        self.motion_path_settings = {}
        self.time_observers = []

    def add_time_change_observer(self, cb):
        if cb not in self.time_observers:
            self.time_observers.append(cb)

    def remove_time_change_observer(self, cb):
        if cb in self.time_observers:
            self.time_observers.remove(cb)

    def notify_time_changed(self, source=None):
        for cb in tuple(self.time_observers):
            cb(source)


class _FakeManager(object):
    def __init__(self):
        self.saved = {}

    def motion_path_settings(self):
        return dict(self.saved)

    def update_motion_path_settings(self, values):
        self.saved.update(dict(values))
        return dict(self.saved)


def _identity_view_proj():
    # Simple orthographic-style matrix mapping [-10, 10] in X/Y to NDC [-1, 1]
    # Column-major 16 floats: col0, col1, col2, col3
    return [
        0.1, 0.0, 0.0, 0.0,
        0.0, 0.1, 0.0, 0.0,
        0.0, 0.0, -0.01, 0.0,
        0.0, 0.0, 0.0, 1.0,
    ]


def _make_noisy_target(selected_idx=None, parent=None, parent_mat3=None):
    times = [0, 100, 200, 300, 400]
    cx = _FakeCurve(
        [_KeyState(t, v, selected=(i == selected_idx)) for i, (t, v) in enumerate(zip(times, [0.0, 4.0, 1.0, 6.0, 8.0]))]
    )
    cy = _FakeCurve(
        [_KeyState(t, v, selected=(i == selected_idx)) for i, (t, v) in enumerate(zip(times, [0.0, 5.0, -2.0, 7.0, 0.0]))]
    )
    cz = _FakeCurve(
        [_KeyState(t, v, selected=(i == selected_idx)) for i, (t, v) in enumerate(zip(times, [0.0, -3.0, 6.0, 1.0, 10.0]))]
    )
    model = _FakeModel("TestNull", (cx, cy, cz), parent=parent, world_mat3=parent_mat3)
    return model, (cx, cy, cz)


class MotionPathMathTests(unittest.TestCase):
    def test_smooth_step_simultaneous_xyz_reduces_3d_jitter_and_pins_endpoints(self):
        points_world = [
            [0.0, 0.0, 0.0],
            [1.0, 6.0, -4.0],
            [2.0, 0.0, 2.0],
            [3.0, 4.0, 4.0],
        ]
        screen_pts = [(100.0, 100.0), (110.0, 100.0), (120.0, 100.0), (130.0, 100.0)]
        times = [0, 100, 200, 300]

        updates, highlights = compute_3d_smooth_step_updates(
            points_world,
            screen_pts,
            times,
            [False, False, False, False],
            (115.0, 100.0),
            radius_px=60.0,
            strength=0.5,
        )

        self.assertNotIn(0, updates)
        self.assertNotIn(3, updates)
        self.assertIn(1, updates)
        self.assertIn(2, updates)
        self.assertEqual(2, len(highlights))
        # Midpoint between [0,0,0] and [2,0,2] is [1,0,1]; at alpha<0.5 Y moves down and Z moves up
        self.assertLess(updates[1][1], points_world[1][1])
        self.assertGreater(updates[1][2], points_world[1][2])

    def test_smooth_step_respects_axis_and_plane_exclusion_and_locks(self):
        points_world = [
            [0.0, 0.0, 0.0],
            [2.0, 10.0, -6.0],
            [4.0, 0.0, 0.0],
        ]
        screen_pts = [(100.0, 100.0), (110.0, 100.0), (120.0, 100.0)]
        times = [0, 100, 200]

        # Shift+Y excludes Y -> XZ only
        constraint = MotionPathAxisConstraint()
        constraint.toggle("y", exclude=True)
        self.assertEqual("PLANE XZ", constraint.label)

        updates, _ = compute_3d_smooth_step_updates(
            points_world,
            screen_pts,
            times,
            [False, False, False],
            (110.0, 100.0),
            radius_px=50.0,
            strength=1.0,
            active_axes=constraint.active_axes,
        )
        self.assertAlmostEqual(10.0, updates[1][1])
        self.assertAlmostEqual(0.0, updates[1][2])

        # Locked selected key stays untouched
        locked_updates, locked_hl = compute_3d_smooth_step_updates(
            points_world,
            screen_pts,
            times,
            [False, True, False],
            (110.0, 100.0),
            radius_px=50.0,
            strength=1.0,
        )
        self.assertEqual({}, locked_updates)
        self.assertEqual((), locked_hl)

    def test_smooth_step_respects_time_window_and_behind_camera(self):
        points_world = [
            [0.0, 0.0, 0.0],
            [1.0, 8.0, 0.0],
            [2.0, 0.0, 0.0],
            [3.0, 8.0, 0.0],
            [4.0, 0.0, 0.0],
        ]
        screen_pts = [(100.0, 100.0), None, (105.0, 100.0), (110.0, 100.0), (115.0, 100.0)]
        times = [0, 100, 200, 300, 400]
        bounds = time_window_bounds(200, 10, 5)  # 150..250

        updates, _ = compute_3d_smooth_step_updates(
            points_world,
            screen_pts,
            times,
            [False] * 5,
            (105.0, 100.0),
            radius_px=50.0,
            strength=0.5,
            time_bounds=bounds,
        )
        self.assertEqual([2], sorted(updates.keys()))

    def test_grab_weights_include_endpoints_and_falloff_curves(self):
        self.assertAlmostEqual(1.0, compute_grab_falloff(0.0, "smooth"))
        self.assertAlmostEqual(0.0, compute_grab_falloff(1.0, "smooth"))
        self.assertGreater(compute_grab_falloff(0.5, "sphere"), compute_grab_falloff(0.5, "sharp"))

        points_world = [[0.0, 0.0, 0.0], [5.0, 0.0, 0.0], [10.0, 0.0, 0.0]]
        screen_pts = [(100.0, 100.0), (120.0, 100.0), (200.0, 100.0)]
        weights, hl, centroid = capture_3d_grab_weights(
            points_world,
            screen_pts,
            [0, 100, 200],
            [False, False, False],
            (100.0, 100.0),
            radius_px=50.0,
            strength=1.0,
            falloff="linear",
        )
        self.assertIn(0, weights)
        self.assertIn(1, weights)
        self.assertNotIn(2, weights)
        self.assertAlmostEqual(1.0, weights[0])
        self.assertAlmostEqual(0.6, weights[1])
        self.assertEqual(2, len(hl))
        self.assertIsNotNone(centroid)

        targets = compute_3d_grab_world_targets(points_world, weights, [10.0, 0.0, 0.0])
        self.assertAlmostEqual(10.0, targets[0][0])
        self.assertAlmostEqual(11.0, targets[1][0])

    def test_grab_world_delta_maps_camera_plane_and_axis_locks(self):
        vp = _identity_view_proj()
        from mobu_tools_manager.object_transforms.targets import _invert_matrix4

        inv_vp = _invert_matrix4(vp)
        rect = (0, 0, 800, 600)
        anchor = [0.0, 0.0, 0.0]

        delta_free = compute_3d_grab_world_delta(
            None,
            rect,
            inv_vp,
            [0.0, 0.0, -1.0],
            anchor,
            (400.0, 300.0),
            (480.0, 240.0),
            active_axes=ALL_AXES,
        )
        self.assertGreater(delta_free[0], 0.5)
        self.assertGreater(delta_free[1], 0.5)
        self.assertAlmostEqual(0.0, delta_free[2], places=4)

        delta_x = compute_3d_grab_world_delta(
            None,
            rect,
            inv_vp,
            [0.0, 0.0, -1.0],
            anchor,
            (400.0, 300.0),
            (480.0, 240.0),
            active_axes=frozenset(("x",)),
        )
        self.assertGreater(delta_x[0], 0.5)
        self.assertAlmostEqual(0.0, delta_x[1])
        self.assertAlmostEqual(0.0, delta_x[2])


class MotionPathTrajectoryTests(unittest.TestCase):
    def test_rotated_static_parent_world_update_maps_back_to_local_space(self):
        # Parent rotated +90 deg around Y: local X -> world -Z, local Z -> world +X
        rot_y_90 = (
            (0.0, 0.0, 1.0),
            (0.0, 1.0, 0.0),
            (-1.0, 0.0, 0.0),
        )
        parent = _FakeModel(
            "Parent",
            (_FakeCurve([]), _FakeCurve([]), _FakeCurve([])),
            world_mat3=rot_y_90,
            animated=False,
        )
        model, (cx, cy, cz) = _make_noisy_target(parent=parent)
        ctx = _FakeContext([model])

        targets = capture_motion_path_targets(ctx)

        self.assertEqual(1, len(targets))
        target = targets[0]
        old_x = cx.KeyGetValue(1)
        old_z = cz.KeyGetValue(1)

        # Move point 1 by +2.0 in World X -> under +90Y parent, +2.0 World X = +2.0 Local Z!
        cur_w = list(target.world_positions[1])
        target.apply_world_updates({1: [cur_w[0] + 2.0, cur_w[1], cur_w[2]]}, auto_tangents=False)

        self.assertAlmostEqual(old_x, cx.KeyGetValue(1), places=5)
        self.assertAlmostEqual(old_z + 2.0, cz.KeyGetValue(1), places=5)
        self.assertAlmostEqual(cur_w[0] + 2.0, target.world_positions[1][0], places=5)

    def test_staggered_keys_edit_without_inserting_new_keys(self):
        cx = _FakeCurve([_KeyState(0, 0.0), _KeyState(200, 10.0), _KeyState(400, 20.0)])
        cy = _FakeCurve([_KeyState(0, 0.0), _KeyState(100, 10.0), _KeyState(300, 0.0), _KeyState(400, 0.0)])
        cz = _FakeCurve([_KeyState(0, 0.0), _KeyState(400, 0.0)])
        model = _FakeModel("Staggered", (cx, cy, cz))
        ctx = _FakeContext([model])

        targets = capture_motion_path_targets(ctx)
        target = targets[0]
        self.assertEqual((0, 100, 200, 300, 400), target.grid_times)

        # Update grid index 1 (t=100, only Y has a key) -> Y changes, no keys added to X/Z
        w1 = list(target.world_positions[1])
        target.apply_world_updates({1: [w1[0] + 5.0, w1[1] - 4.0, w1[2]]}, auto_tangents=False)
        self.assertEqual(3, len(cx.Keys))
        self.assertEqual(4, len(cy.Keys))
        self.assertEqual(2, len(cz.Keys))
        self.assertAlmostEqual(6.0, cy.KeyGetValue(1), places=5)

    def test_override_layer_unkeyed_property_is_skipped_without_touching_fcurve(self):
        class _Layer(object):
            Mute = False
            LayerMode = "override"

        class _Take(object):
            def GetCurrentLayer(self):
                return 1

        class _GuardProp(object):
            Data = (0.0, 0.0, 0.0)

            def IsAnimated(self):
                return True

            def IsFocused(self):
                return False

            def GetSubMemberCount(self):
                return 3

            def IsFocusedChild(self, idx):
                return False

            def GetAnimationNode(self):
                raise AssertionError("GetAnimationNode/FCurve must not be touched on unkeyed Override layer!")

        model = type("OverrideModel", (), {"Name": "Guard", "Translation": _GuardProp(), "Parent": None})()
        ctx = _FakeContext([model])
        ctx.current_take = _Take()
        ctx.animation_layer = _Layer()

        targets = capture_motion_path_targets(ctx)
        self.assertEqual((), targets)

    def test_animated_parent_sampling_restores_local_time(self):
        parent_curve = _FakeCurve([_KeyState(0, 0.0), _KeyState(400, 10.0)])
        parent = _FakeModel(
            "AnimParent",
            (parent_curve, _FakeCurve([]), _FakeCurve([])),
            animated=True,
        )
        model, _ = _make_noisy_target(parent=parent)
        ctx = _FakeContext([model])
        ctx.system = type("Sys", (), {"LocalTime": _FakeTime(200)})()
        visited = []

        class _Player(object):
            def Goto(self, t):
                val = t.Get() if hasattr(t, "Get") else int(t)
                visited.append(val)
                ctx.system.LocalTime = _FakeTime(val)

        ctx.player_control = _Player()
        ctx.scene = type("Scene", (), {"RootModel": None, "Components": (), "Evaluate": lambda self: None})()

        targets = capture_motion_path_targets(ctx)
        self.assertEqual(1, len(targets))
        self.assertEqual(200, ctx.system.LocalTime.Get())
        self.assertEqual(200, visited[-1])

    def test_overlay_payload_splits_behind_camera_and_time_window(self):
        model, _ = _make_noisy_target(selected_idx=2)
        ctx = _FakeContext([model])
        target = capture_motion_path_targets(ctx)[0]
        screen_pts = [(10.0, 10.0), None, (20.0, 20.0), (30.0, 30.0), (40.0, 40.0)]

        payload = build_motion_path_overlay_payload(
            (target,),
            {target: screen_pts},
            time_bounds=(200, 300),
            lock_selected=True,
            pin_endpoints=True,
            current_ticks=250,
        )
        self.assertEqual(1, len(payload))
        entry = payload[0]
        # Grid 2..3 is in window; grid 1 was None so active_segments has 1 segment (2->3)
        self.assertEqual(1, len(entry["active_segments"]))
        self.assertEqual(((20.0, 20.0), (30.0, 30.0)), entry["active_segments"][0])
        self.assertEqual(((20.0, 20.0),), entry["locked_points"])
        self.assertEqual((25.0, 25.0), entry["current_point"])

    def test_capture_targets_command_context_take_and_int_layer_sweeps_additive(self):
        class _AdditiveMode(object):
            kFBLayerModeAdditive = "additive"

        base_layer = type("Layer", (), {"Mute": False, "LayerMode": "override"})()
        add_layer = type("Layer", (), {"Mute": False, "LayerMode": "additive"})()
        ovr_layer = type("Layer", (), {"Mute": False, "LayerMode": "override"})()

        class _Take(object):
            def __init__(self, layers):
                self._layers = layers

            def GetCurrentLayer(self):
                return 1

            def GetLayerCount(self):
                return len(self._layers)

            def GetLayer(self, idx):
                return self._layers[idx]

        base_curves = (
            _FakeCurve([_KeyState(0, 10.0), _KeyState(400, 10.0)]),
            _FakeCurve([_KeyState(0, 20.0), _KeyState(400, 20.0)]),
            _FakeCurve([_KeyState(0, 0.0), _KeyState(400, 0.0)]),
        )
        add_curves = (
            _FakeCurve([_KeyState(0, 0.0), _KeyState(200, 30.0), _KeyState(400, 0.0)]),
            _FakeCurve([_KeyState(0, 0.0), _KeyState(200, 5.0), _KeyState(400, 0.0)]),
            _FakeCurve([_KeyState(0, 0.0), _KeyState(200, 0.0), _KeyState(400, 0.0)]),
        )

        class _LayeredSubNode(object):
            def __init__(self, c_base, c_add):
                self.FCurve = c_add
                self._by_layer = {base_layer: c_base, add_layer: c_add}

            def GetFCurve(self, layer=None):
                return self._by_layer.get(layer, self.FCurve)

        model = _FakeModel("LayeredModel", add_curves)
        model.Translation._nodes = [
            _LayeredSubNode(base_curves[i], add_curves[i]) for i in range(3)
        ]

        class _RuntimeCtx(object):
            """Mimics real CommandContext: ``.take`` and int ``.animation_layer`` (no ``.current_take``)."""

            def __init__(self):
                self.selection = [model]
                self.take = _Take([base_layer, add_layer])
                self.animation_layer = 1
                self.system = type("Sys", (), {"LocalTime": _FakeTime(0)})()
                self.scene = type("Scene", (), {"RootModel": None, "Components": (), "Evaluate": lambda s: None})()

                class _Player(object):
                    def Goto(pself, t):
                        val = t.Get() if hasattr(t, "Get") else int(t)
                        self.system.LocalTime = _FakeTime(val)
                        # Evaluate Base + Additive into model._world_pos
                        alpha = float(val) / 200.0 if val <= 200 else float(400 - val) / 200.0
                        model._world_pos = (
                            10.0 + 30.0 * alpha,
                            20.0 + 5.0 * alpha,
                            0.0,
                        )

                self.player_control = _Player()

        ctx = _RuntimeCtx()
        with mock.patch.dict("sys.modules", {"pyfbsdk": type("Sdk", (), {"FBLayerMode": _AdditiveMode})()}):
            self.assertTrue(_has_multiple_unmuted_layers(ctx))
            self.assertFalse(_is_active_override_layer_safe(ctx))

            ovr_ctx = _RuntimeCtx()
            ovr_ctx.take = _Take([base_layer, ovr_layer])
            self.assertTrue(_is_active_override_layer_safe(ovr_ctx))

            targets = capture_motion_path_targets(ctx)

        self.assertEqual(1, len(targets))
        target = targets[0]
        self.assertIsNotNone(target.world_residual_by_index)
        # At t=200 (grid index 1): Additive is (30, 5, 0), Base residual is (10, 20, 0) -> World is (40, 25, 0)!
        self.assertAlmostEqual(40.0, target.world_positions[1][0], places=4)
        self.assertAlmostEqual(25.0, target.world_positions[1][1], places=4)
        self.assertAlmostEqual(10.0, target.world_residual_by_index[1][0], places=4)
        self.assertAlmostEqual(20.0, target.world_residual_by_index[1][1], places=4)


class MotionPathBrushControllerTests(unittest.TestCase):
    def tearDown(self):
        stop_active_motion_path_smooth_brush()
        stop_active_motion_path_grab_brush()

    def _start_smooth(self, ctx, manager=None):
        surface = _FakeSurface()
        vp = _identity_view_proj()
        with mock.patch(
            "mobu_tools_manager.motion_path.trajectory.current_camera",
            return_value=None,
        ), mock.patch(
            "mobu_tools_manager.motion_path.trajectory._camera_view_proj_values",
            return_value=vp,
        ), mock.patch(
            "mobu_tools_manager.motion_path.trajectory.inverse_view_proj",
            return_value=None,
        ), mock.patch(
            "mobu_tools_manager.motion_path.trajectory.camera_axes",
            return_value=([1.0, 0.0, 0.0], [0.0, 1.0, 0.0], [0.0, 0.0, -1.0]),
        ):
            ctrl = toggle_motion_path_smooth_brush(ctx, surface=surface, manager=manager)
        return ctrl

    def test_smooth_controller_stroke_undo_and_esc_restore_and_stop_cleanup(self):
        model, (cx, cy, cz) = _make_noisy_target()
        ctx = _FakeContext([model])
        mgr = _FakeManager()

        vp = _identity_view_proj()
        with mock.patch(
            "mobu_tools_manager.motion_path.trajectory.current_camera",
            return_value=None,
        ), mock.patch(
            "mobu_tools_manager.motion_path.trajectory._camera_view_proj_values",
            return_value=vp,
        ), mock.patch(
            "mobu_tools_manager.motion_path.trajectory.inverse_view_proj",
            return_value=None,
        ), mock.patch(
            "mobu_tools_manager.motion_path.trajectory.camera_axes",
            return_value=([1.0, 0.0, 0.0], [0.0, 1.0, 0.0], [0.0, 0.0, -1.0]),
        ):
            ctrl = toggle_motion_path_smooth_brush(ctx, surface=_FakeSurface(), manager=mgr)
            self.assertIsNotNone(ctrl)
            self.assertIs(ctrl, active_motion_path_smooth_brush())
            self.assertEqual(1, len(ctx.ui_context.observers))

            # Project key 1 screen position and paint there
            sp1 = ctrl._screen_points[ctrl.targets[0]][1]
            orig_y = cy.KeyGetValue(1)
            ctrl.handle_input({"type": "mouse_press", "button": "left", "cursor": sp1, "shift": False})
            self.assertTrue(ctrl.painting)
            self.assertNotAlmostEqual(orig_y, cy.KeyGetValue(1))

            # Esc mid-stroke restores exact value and cancels undo
            ctrl.handle_input({"type": "key_press", "key": "ESCAPE", "auto_repeat": False})
            self.assertFalse(ctrl.painting)
            self.assertAlmostEqual(orig_y, cy.KeyGetValue(1), places=6)
            self.assertEqual(["cancel"], ctx.undo.log)

            # Second stroke commits in 1 undo tx
            ctrl.handle_input({"type": "mouse_press", "button": "left", "cursor": sp1, "shift": False})
            ctrl.handle_input({"type": "mouse_release", "button": "left", "cursor": sp1, "shift": False})
            self.assertFalse(ctrl.painting)
            self.assertEqual(["cancel", "commit"], ctx.undo.log)
            self.assertNotAlmostEqual(orig_y, cy.KeyGetValue(1))

            # Esc while idle stops and cleans up all resources
            ctrl.handle_input({"type": "key_press", "key": "ESCAPE", "auto_repeat": False})
            self.assertFalse(ctrl.active)
            self.assertIsNone(active_motion_path_smooth_brush())
            self.assertIsNone(ctx.input.owner)
            self.assertIsNone(ctx.overlays.owner)
            self.assertIsNone(ctx.overlays.cursor_owner)
            self.assertEqual([], ctx.ui_context.observers)

    def test_pass_through_camera_navigation_vs_shift_paint(self):
        model, _ = _make_noisy_target()
        ctx = _FakeContext([model])
        vp = _identity_view_proj()
        with mock.patch(
            "mobu_tools_manager.motion_path.trajectory.current_camera",
            return_value=None,
        ), mock.patch(
            "mobu_tools_manager.motion_path.trajectory._camera_view_proj_values",
            return_value=vp,
        ), mock.patch(
            "mobu_tools_manager.motion_path.trajectory.inverse_view_proj",
            return_value=None,
        ), mock.patch(
            "mobu_tools_manager.motion_path.trajectory.camera_axes",
            return_value=([1.0, 0.0, 0.0], [0.0, 1.0, 0.0], [0.0, 0.0, -1.0]),
        ):
            ctrl = toggle_motion_path_smooth_brush(ctx, surface=_FakeSurface())
            # Modifier keys must pass through so MotionBuilder sees Shift+MMB / Shift+RMB / Alt+RMB
            self.assertTrue(ctrl.should_pass_through({"type": "key_press", "key": "SHIFT"}))
            self.assertTrue(ctrl._shift_down)
            self.assertTrue(ctrl.should_pass_through({"type": "key_release", "key": "SHIFT"}))
            self.assertFalse(ctrl._shift_down)
            self.assertTrue(ctrl.should_pass_through({"type": "key_press", "key": "ALT"}))
            self.assertTrue(ctrl.should_pass_through({"type": "key_press", "key": "CONTROL"}))

            # MMB / Shift+MMB Orbit drag lifecycle passes through
            self.assertTrue(ctrl.should_pass_through({"type": "mouse_press", "button": "middle", "shift": True}))
            self.assertTrue(ctrl._native_drag_active)
            self.assertTrue(ctrl.should_pass_through({"type": "mouse_move", "button": "other", "shift": True}))
            self.assertTrue(ctrl.should_pass_through({"type": "mouse_release", "button": "middle", "shift": True}))
            self.assertFalse(ctrl._native_drag_active)

            # Shift+RMB Pan drag lifecycle passes through when idle (no stroke)
            self.assertTrue(ctrl.should_pass_through({"type": "mouse_press", "button": "right", "shift": True}))
            self.assertTrue(ctrl._native_drag_active)
            self.assertTrue(ctrl.should_pass_through({"type": "mouse_move", "button": "other", "shift": True}))
            self.assertTrue(ctrl.should_pass_through({"type": "mouse_release", "button": "right", "shift": True}))
            self.assertFalse(ctrl._native_drag_active)

            # Alt+LMB / Alt+RMB passes through
            self.assertTrue(ctrl.should_pass_through({"type": "mouse_press", "button": "left", "alt": True}))
            self.assertTrue(ctrl.should_pass_through({"type": "mouse_release", "button": "left", "alt": True}))

            # Non-shift wheel, F/A, Space, and Numpad views pass through
            self.assertTrue(ctrl.should_pass_through({"type": "wheel", "wheel_delta": 120, "shift": False}))
            self.assertTrue(ctrl.should_pass_through({"type": "key_press", "key": "F"}))
            self.assertTrue(ctrl.should_pass_through({"type": "key_press", "key": " "}))
            self.assertTrue(ctrl.should_pass_through({"type": "key_release", "key": " "}))
            self.assertTrue(ctrl.should_pass_through({"type": "key_press", "key": "SPACE", "shift": True}))
            self.assertFalse(ctrl.should_pass_through({"type": "key_press", "key": " ", "control": True}))
            self.assertTrue(ctrl.should_pass_through({"type": "key_press", "key": "1", "keypad": True}))

            # Shift+LMB, Shift+Wheel, and unmodified RMB inside viewport stay captured by the brush
            self.assertFalse(ctrl.should_pass_through({"type": "mouse_press", "button": "left", "shift": True}))
            self.assertFalse(ctrl.should_pass_through({"type": "wheel", "wheel_delta": 120, "shift": True}))
            self.assertFalse(ctrl.should_pass_through({"type": "mouse_press", "button": "right", "shift": False}))

            # Click/drag outside the 3D Viewer rect (e.g. Timeline scrubbing) passes through cleanly
            rx, ry, rw, rh = ctrl._overlay_rect
            outside_pt = (rx + rw * 0.5, ry + rh + 50.0)
            inside_pt = (rx + rw * 0.5, ry + rh * 0.5)
            self.assertFalse(ctrl.should_pass_through({"type": "mouse_press", "button": "left", "cursor": inside_pt}))
            self.assertTrue(ctrl.should_pass_through({"type": "mouse_press", "button": "left", "cursor": outside_pt}))
            self.assertTrue(ctrl.should_pass_through({"type": "mouse_move", "button": "other", "cursor": inside_pt}))
            self.assertTrue(ctrl.should_pass_through({"type": "mouse_release", "button": "left", "cursor": outside_pt}))
            self.assertFalse(ctrl._native_drag_active)

    def test_tab_switches_between_smooth_and_grab_preserving_axis_and_window(self):
        model, (cx, cy, cz) = _make_noisy_target()
        ctx = _FakeContext([model])
        mgr = _FakeManager()
        vp = _identity_view_proj()
        from mobu_tools_manager.object_transforms.targets import _invert_matrix4

        inv_vp = _invert_matrix4(vp)

        with mock.patch(
            "mobu_tools_manager.motion_path.trajectory.current_camera",
            return_value=None,
        ), mock.patch(
            "mobu_tools_manager.motion_path.trajectory._camera_view_proj_values",
            return_value=vp,
        ), mock.patch(
            "mobu_tools_manager.motion_path.trajectory.inverse_view_proj",
            return_value=inv_vp,
        ), mock.patch(
            "mobu_tools_manager.motion_path.trajectory.camera_axes",
            return_value=([1.0, 0.0, 0.0], [0.0, 1.0, 0.0], [0.0, 0.0, -1.0]),
        ):
            smooth = toggle_motion_path_smooth_brush(ctx, surface=_FakeSurface(), manager=mgr)
            smooth.handle_input({"type": "key_press", "key": "Y", "shift": True, "auto_repeat": False})
            smooth.handle_input({"type": "key_press", "key": "W", "shift": False, "auto_repeat": False})
            self.assertEqual("PLANE XZ", smooth.axis_constraint.label)
            self.assertTrue(smooth.window_enabled)

            # Tab -> Grab Brush
            smooth.handle_input({"type": "key_press", "key": "TAB", "auto_repeat": False})
            self.assertIsNone(active_motion_path_smooth_brush())
            grab = active_motion_path_grab_brush()
            self.assertIsNotNone(grab)
            self.assertTrue(grab.active)
            self.assertEqual("PLANE XZ", grab.axis_constraint.label)
            self.assertTrue(grab.window_enabled)

            # Grab drag on point 2
            sp2 = grab._screen_points[grab.targets[0]][2]
            orig_x = cx.KeyGetValue(2)
            orig_y = cy.KeyGetValue(2)
            grab.handle_input({"type": "mouse_press", "button": "left", "cursor": sp2, "shift": False})
            self.assertTrue(grab.dragging)
            grab.handle_input({"type": "mouse_move", "cursor": (sp2[0] + 60.0, sp2[1] - 40.0), "shift": False})
            self.assertGreater(cx.KeyGetValue(2), orig_x)
            # Y excluded by PLANE XZ!
            self.assertAlmostEqual(orig_y, cy.KeyGetValue(2), places=5)
            grab.handle_input({"type": "mouse_release", "button": "left", "cursor": (sp2[0] + 60.0, sp2[1] - 40.0), "shift": False})
            self.assertFalse(grab.dragging)

            # Tab -> back to Smooth Brush
            grab.handle_input({"type": "key_press", "key": "TAB", "auto_repeat": False})
            self.assertIsNone(active_motion_path_grab_brush())
            self.assertIsNotNone(active_motion_path_smooth_brush())

    def test_grab_shift_precision_scales_incremental_drag_without_jumping(self):
        model, (cx, cy, cz) = _make_noisy_target()
        ctx = _FakeContext([model])
        vp = _identity_view_proj()
        from mobu_tools_manager.object_transforms.targets import _invert_matrix4

        inv_vp = _invert_matrix4(vp)
        with mock.patch(
            "mobu_tools_manager.motion_path.trajectory.current_camera",
            return_value=None,
        ), mock.patch(
            "mobu_tools_manager.motion_path.trajectory._camera_view_proj_values",
            return_value=vp,
        ), mock.patch(
            "mobu_tools_manager.motion_path.trajectory.inverse_view_proj",
            return_value=inv_vp,
        ), mock.patch(
            "mobu_tools_manager.motion_path.trajectory.camera_axes",
            return_value=([1.0, 0.0, 0.0], [0.0, 1.0, 0.0], [0.0, 0.0, -1.0]),
        ):
            grab = toggle_motion_path_grab_brush(ctx, surface=_FakeSurface())
            sp2 = grab._screen_points[grab.targets[0]][2]
            grab.handle_input({"type": "mouse_press", "button": "left", "cursor": sp2, "shift": False})
            grab.handle_input({"type": "mouse_move", "cursor": (sp2[0] + 40.0, sp2[1]), "shift": False})
            x_after_normal = cx.KeyGetValue(2)
            # Toggle Shift mid-drag without moving cursor -> no jump!
            grab.handle_input({"type": "key_press", "key": "SHIFT", "shift": True, "auto_repeat": False})
            self.assertAlmostEqual(x_after_normal, cx.KeyGetValue(2), places=6)
            # Move another +40px with Shift held -> 0.25x delta (+10px effective)
            grab.handle_input({"type": "mouse_move", "cursor": (sp2[0] + 80.0, sp2[1]), "shift": True})
            delta_normal = x_after_normal - 1.0
            delta_shift = cx.KeyGetValue(2) - x_after_normal
            self.assertAlmostEqual(delta_normal * 0.25, delta_shift, places=4)

    def test_input_router_virtual_keys_include_middle_and_alt(self):
        from mobu_tools_manager.runtime import InputRouter

        self.assertEqual(0x04, InputRouter.VIRTUAL_KEYS.get("MIDDLE"))
        self.assertEqual(0x12, InputRouter.VIRTUAL_KEYS.get("ALT"))

    def test_minus_and_period_key_names_adjust_strength_and_window(self):
        model, _ = _make_noisy_target()
        ctx = _FakeContext([model])
        vp = _identity_view_proj()
        with mock.patch(
            "mobu_tools_manager.motion_path.trajectory.current_camera",
            return_value=None,
        ), mock.patch(
            "mobu_tools_manager.motion_path.trajectory._camera_view_proj_values",
            return_value=vp,
        ), mock.patch(
            "mobu_tools_manager.motion_path.trajectory.inverse_view_proj",
            return_value=None,
        ), mock.patch(
            "mobu_tools_manager.motion_path.trajectory.camera_axes",
            return_value=([1.0, 0.0, 0.0], [0.0, 1.0, 0.0], [0.0, 0.0, -1.0]),
        ):
            ctrl = toggle_motion_path_smooth_brush(ctx, surface=_FakeSurface())
            orig_strength = ctrl.strength
            orig_frames = ctrl.window_frames
            ctrl.handle_input({"type": "key_press", "key": "MINUS", "auto_repeat": False})
            ctrl.handle_input({"type": "key_press", "key": "PERIOD", "auto_repeat": False})
            self.assertLess(ctrl.strength, orig_strength)
            self.assertTrue(ctrl.window_enabled)
            self.assertEqual(orig_frames + 5, ctrl.window_frames)

    def test_cubic_curve_evaluation_and_additive_residual_and_unbounded_selection(self):
        class _CubicCurve(_FakeCurve):
            def Evaluate(self, time_arg):
                t = time_arg.Get() if hasattr(time_arg, "Get") else int(time_arg)
                u = float(t) / 400.0
                # Parabolic bulge (peaks +10 above linear chord at midpoint)
                return float(self.Keys.states[0].value) + (
                    float(self.Keys.states[-1].value) - float(self.Keys.states[0].value)
                ) * u + (40.0 * u * (1.0 - u))

        # Keys only at t=0, 200, 400 with selected_idx=0 & 1 (would previously crop!)
        cx = _CubicCurve([_KeyState(0, 0.0, True), _KeyState(200, 0.0, True), _KeyState(400, 0.0, False)])
        cy = _CubicCurve([_KeyState(0, 0.0), _KeyState(200, 0.0), _KeyState(400, 0.0)])
        cz = _CubicCurve([_KeyState(0, 0.0), _KeyState(200, 0.0), _KeyState(400, 0.0)])
        model = _FakeModel("CubicNull", (cx, cy, cz))
        ctx = _FakeContext([model])
        # Fake 10-tick frame step so dense display samples include t=100, 200, 300
        with mock.patch(
            "mobu_tools_manager.motion_path.trajectory.frame_ticks_for_context",
            return_value=100,
        ):
            targets = capture_motion_path_targets(ctx)

        self.assertEqual(1, len(targets))
        target = targets[0]
        # Full range (0..400) preserved even though keys 0 and 1 were selected in FCurves
        self.assertEqual((0, 200, 400), target.grid_times)
        self.assertEqual((0, 100, 200, 300, 400), target.display_times)
        idx_100 = target.display_index_by_time[100]
        # Evaluate(100) gives 40 * 0.25 * 0.75 = 7.5 (not 0.0 linear chord!)
        self.assertAlmostEqual(7.5, target.display_world_positions[idx_100][0], places=5)

    def test_auto_tangents_updates_and_restores_boundary_neighbor(self):
        cx = _FakeCurve([_KeyState(0, 0.0), _KeyState(100, 0.0), _KeyState(200, 10.0), _KeyState(300, 0.0)])
        cy = _FakeCurve([_KeyState(0, 0.0), _KeyState(100, 0.0), _KeyState(200, 0.0), _KeyState(300, 0.0)])
        cz = _FakeCurve([_KeyState(0, 0.0), _KeyState(100, 0.0), _KeyState(200, 0.0), _KeyState(300, 0.0)])
        cx.Keys.states[1].tangent_mode = "user_manual"
        cx.Keys.states[1].tangent_break = True
        cx.Keys.states[1].left_d = 12.5
        cx.Keys.states[1].right_d = -7.5
        model = _FakeModel("TanModel", (cx, cy, cz))
        ctx = _FakeContext([model])
        target = capture_motion_path_targets(ctx)[0]
        snap = target.capture_stroke_snapshot()

        fake_enum = type("FakeTan", (), {"kFBTangentModeAuto": "auto_mode", "kFBTangentModeBreak": "break_mode"})
        with mock.patch(
            "mobu_tools_manager.motion_path.trajectory._tangent_mode_enum",
            return_value=fake_enum,
        ):
            # Only grid index 2 moves, index 1 is its immediate neighbor
            target.apply_world_updates({2: [5.0, 0.0, 0.0]}, auto_tangents=True)
            self.assertEqual("auto_mode", cx.Keys.states[1].tangent_mode)
            self.assertFalse(cx.Keys.states[1].tangent_break)

            target.restore_stroke_snapshot(snap)
            self.assertEqual("user_manual", cx.Keys.states[1].tangent_mode)
            self.assertTrue(cx.Keys.states[1].tangent_break)
            self.assertAlmostEqual(12.5, cx.Keys.states[1].left_d)
            self.assertAlmostEqual(-7.5, cx.Keys.states[1].right_d)

    def _patch_qapp_and_shiboken(self, widgets, is_valid_fn=None):
        import contextlib
        import sys
        import types

        fake_app = type("FakeApp", (), {"allWidgets": staticmethod(lambda: list(widgets))})()
        try:
            from PySide6 import QtWidgets  # noqa: F401
            import shiboken6  # noqa: F401
        except ImportError:
            fake_qtwidgets = types.ModuleType("QtWidgets")
            fake_qtwidgets.QApplication = type(
                "FakeQApp", (), {"instance": staticmethod(lambda: fake_app)}
            )
            fake_pyside6 = types.ModuleType("PySide6")
            fake_pyside6.QtWidgets = fake_qtwidgets
            mapping = {"PySide6": fake_pyside6, "PySide6.QtWidgets": fake_qtwidgets}
            if is_valid_fn is not None:
                fake_shiboken6 = types.ModuleType("shiboken6")
                fake_shiboken6.isValid = is_valid_fn
                mapping["shiboken6"] = fake_shiboken6
            return mock.patch.dict(sys.modules, mapping)

        stack = contextlib.ExitStack()

        class _Ctx(object):
            def __enter__(self_ctx):
                stack.__enter__()
                stack.enter_context(
                    mock.patch("PySide6.QtWidgets.QApplication.instance", return_value=fake_app)
                )
                if is_valid_fn is not None:
                    stack.enter_context(
                        mock.patch("shiboken6.isValid", side_effect=is_valid_fn)
                    )
                return self_ctx

            def __exit__(self_ctx, exc_type, exc, tb):
                return stack.__exit__(exc_type, exc, tb)

        return _Ctx()

    def test_reacquire_viewer_surface_ignores_display_button_and_picks_viewer_with_right_bar(self):
        from mobu_tools_manager.motion_path.trajectory import reacquire_viewer_surface

        class _FakeWidget(object):
            def __init__(self, acc_name, w, h, visible=True):
                self._acc = acc_name
                self._w = w
                self._h = h
                self._visible = visible

            def isVisible(self):
                return self._visible

            def accessibleName(self):
                return self._acc

            def width(self):
                return self._w

            def height(self):
                return self._h

            def rect(self):
                return _FakeRect(0, 0, self._w, self._h)

        display_btn = _FakeWidget("Display", 71, 23, visible=True)
        viewer_gl = _FakeWidget("ViewerWithRightBar", 1327, 441, visible=True)

        ctx = _FakeContext([])
        with self._patch_qapp_and_shiboken([display_btn, viewer_gl]):
            found = reacquire_viewer_surface(ctx)
        self.assertIs(found, viewer_gl)

    def test_reacquire_viewer_surface_rejects_tiny_widgets_and_never_uses_display(self):
        from mobu_tools_manager.motion_path.trajectory import reacquire_viewer_surface

        class _FakeWidget(object):
            def __init__(self, acc_name, w, h, visible=True):
                self._acc = acc_name
                self._w = w
                self._h = h
                self._visible = visible

            def isVisible(self):
                return self._visible

            def accessibleName(self):
                return self._acc

            def width(self):
                return self._w

            def height(self):
                return self._h

            def rect(self):
                return _FakeRect(0, 0, self._w, self._h)

        display_btn = _FakeWidget("Display", 71, 23, visible=True)
        tiny_viewer = _FakeWidget("Viewer", 50, 25, visible=True)

        ctx = _FakeContext([])
        with self._patch_qapp_and_shiboken([display_btn, tiny_viewer]):
            found = reacquire_viewer_surface(ctx)
        self.assertIsNone(found)

    def test_capture_camera_state_falls_back_to_ui_surface_geometry_when_surface_invalid(self):
        from mobu_tools_manager.motion_path.trajectory import capture_camera_state

        class _InvalidSurface(object):
            def rect(self):
                raise RuntimeError("Internal C++ object already deleted.")

        ctx = _FakeContext([])
        ctx.find_ui_surface_geometry = lambda domain: (0, 103, 1327, 441) if domain == "viewer" else None
        with mock.patch(
            "mobu_tools_manager.motion_path.trajectory.current_camera",
            return_value=None,
        ), mock.patch(
            "mobu_tools_manager.motion_path.trajectory._camera_view_proj_values",
            return_value=_identity_view_proj(),
        ), mock.patch(
            "mobu_tools_manager.motion_path.trajectory.inverse_view_proj",
            return_value=None,
        ), mock.patch(
            "mobu_tools_manager.motion_path.trajectory.camera_axes",
            return_value=([1.0, 0.0, 0.0], [0.0, 1.0, 0.0], [0.0, 0.0, -1.0]),
        ):
            _cam, rect, _vp, _inv, _depth = capture_camera_state(
                ctx,
                _InvalidSurface(),
                fallback_rect=(0, 103, 1327, 441),
            )
        self.assertEqual((0, 103, 1327, 441), rect)

    def test_smooth_brush_toggling_lock_and_tan_preserves_overlay_rect_when_surface_invalidated(self):
        model, _ = _make_noisy_target()
        ctx = _FakeContext([model])
        mgr = _FakeManager()

        class _ToggleableSurface(_FakeSurface):
            def __init__(self, gx, gy, w, h):
                self._gx = gx
                self._gy = gy
                self._w = w
                self._h = h
                self.alive = True

            def isVisible(self):
                if not self.alive:
                    raise RuntimeError("Internal C++ object already deleted.")
                return True

            def accessibleName(self):
                if not self.alive:
                    raise RuntimeError("Internal C++ object already deleted.")
                return "ViewerWithRightBar"

            def width(self):
                return self._w

            def height(self):
                return self._h

            def rect(self):
                if not self.alive:
                    raise RuntimeError("Internal C++ object already deleted.")
                return _FakeRect(0, 0, self._w, self._h)

            def mapToGlobal(self, pt):
                if not self.alive:
                    raise RuntimeError("Internal C++ object already deleted.")
                return super(_ToggleableSurface, self).mapToGlobal((self._gx + pt[0], self._gy + pt[1]))

        class _DisplayButton(_FakeSurface):
            def isVisible(self):
                return True

            def accessibleName(self):
                return "Display"

            def width(self):
                return 71

            def height(self):
                return 23

            def rect(self):
                return _FakeRect(0, 0, 71, 23)

            def mapToGlobal(self, pt):
                return super(_DisplayButton, self).mapToGlobal((79 + pt[0], 75 + pt[1]))

        orig_surface = _ToggleableSurface(0, 103, 1327, 441)
        replacement_surface = _ToggleableSurface(0, 103, 1327, 441)
        display_btn = _DisplayButton()

        vp = _identity_view_proj()
        with self._patch_qapp_and_shiboken(
            [display_btn, replacement_surface],
            is_valid_fn=lambda widget: getattr(widget, "alive", True),
        ), mock.patch(
            "mobu_tools_manager.motion_path.trajectory.current_camera",
            return_value=None,
        ), mock.patch(
            "mobu_tools_manager.motion_path.trajectory._camera_view_proj_values",
            return_value=vp,
        ), mock.patch(
            "mobu_tools_manager.motion_path.trajectory.inverse_view_proj",
            return_value=None,
        ), mock.patch(
            "mobu_tools_manager.motion_path.trajectory.camera_axes",
            return_value=([1.0, 0.0, 0.0], [0.0, 1.0, 0.0], [0.0, 0.0, -1.0]),
        ):
            ctrl = toggle_motion_path_smooth_brush(ctx, surface=orig_surface, manager=mgr)
            self.assertEqual((0, 103, 1327, 441), ctrl._overlay_rect)
            self.assertEqual((0, 103, 1327, 441), ctx.overlays.overlay.rect)

            # Simulate Shiboken wrapper invalidation triggered during settings save/toolbar refresh
            orig_surface.alive = False
            ctrl.handle_input({"type": "key_press", "key": "T", "auto_repeat": False})
            ctrl.handle_input({"type": "key_press", "key": "L", "auto_repeat": False})
            ctrl.handle_input({"type": "mouse_move", "cursor": (300.0, 250.0), "shift": False})

            self.assertIs(ctrl.surface, replacement_surface)
            self.assertEqual((0, 103, 1327, 441), ctrl._overlay_rect)
            self.assertEqual((0, 103, 1327, 441), ctx.overlays.overlay.rect)
            ctrl.stop()

    def test_space_passes_through_and_playback_refreshes_playhead_in_smooth_and_grab(self):
        model, _ = _make_noisy_target()
        ctx = _FakeContext([model])
        player = type("FakePlayer", (), {"IsPlaying": False})()
        ctx.player_control = player
        vp = _identity_view_proj()

        with mock.patch(
            "mobu_tools_manager.motion_path.trajectory.current_camera",
            return_value=None,
        ), mock.patch(
            "mobu_tools_manager.motion_path.trajectory._camera_view_proj_values",
            return_value=vp,
        ), mock.patch(
            "mobu_tools_manager.motion_path.trajectory.inverse_view_proj",
            return_value=None,
        ), mock.patch(
            "mobu_tools_manager.motion_path.trajectory.camera_axes",
            return_value=([1.0, 0.0, 0.0], [0.0, 1.0, 0.0], [0.0, 0.0, -1.0]),
        ):
            for toggle_fn in (
                toggle_motion_path_smooth_brush,
                toggle_motion_path_grab_brush,
            ):
                ctx.system.LocalTime = _FakeTime(200)
                player.IsPlaying = False
                ctrl = toggle_fn(ctx, surface=_FakeSurface())
                scheduled = []
                with mock.patch.object(
                    ctrl,
                    "_schedule_projection_refresh",
                    side_effect=lambda delay_ms=45, _s=scheduled: _s.append(delay_ms),
                ):
                    self.assertTrue(ctrl.should_pass_through({"type": "key_press", "key": " "}))
                    self.assertTrue(ctrl.should_pass_through({"type": "key_release", "key": " "}))
                    self.assertEqual([33, 33], scheduled)

                    # While stroking/painting, Space is not passed through
                    if hasattr(ctrl, "painting"):
                        ctrl.painting = True
                    else:
                        ctrl.dragging = True
                    self.assertFalse(ctrl.should_pass_through({"type": "key_press", "key": " "}))
                    if hasattr(ctrl, "painting"):
                        ctrl.painting = False
                    else:
                        ctrl.dragging = False

                    # During playback, _on_delayed_refresh updates playhead & reschedules
                    scheduled.clear()
                    player.IsPlaying = True
                    ctx.system.LocalTime = _FakeTime(300)
                    ctrl._on_delayed_refresh()
                    self.assertEqual(300, ctrl._last_local_time)
                    self.assertEqual([33], scheduled)

                    # Once stopped, _on_delayed_refresh does not reschedule
                    scheduled.clear()
                    player.IsPlaying = False
                    ctx.system.LocalTime = _FakeTime(350)
                    ctrl._on_delayed_refresh()
                    self.assertEqual(350, ctrl._last_local_time)
                    self.assertEqual([], scheduled)
                ctrl.stop()

    def test_time_change_observer_syncs_playhead_immediately_and_unregisters_on_stop(self):
        model, _ = _make_noisy_target()
        ctx = _FakeContext([model])
        vp = _identity_view_proj()

        with mock.patch(
            "mobu_tools_manager.motion_path.trajectory.current_camera",
            return_value=None,
        ), mock.patch(
            "mobu_tools_manager.motion_path.trajectory._camera_view_proj_values",
            return_value=vp,
        ), mock.patch(
            "mobu_tools_manager.motion_path.trajectory.inverse_view_proj",
            return_value=None,
        ), mock.patch(
            "mobu_tools_manager.motion_path.trajectory.camera_axes",
            return_value=([1.0, 0.0, 0.0], [0.0, 1.0, 0.0], [0.0, 0.0, -1.0]),
        ):
            ctx.system.LocalTime = _FakeTime(200)
            ctrl = toggle_motion_path_smooth_brush(ctx, surface=_FakeSurface())
            self.assertEqual(1, len(ctx.time_observers))
            scheduled = []
            with mock.patch.object(
                ctrl,
                "_schedule_projection_refresh",
                side_effect=lambda delay_ms=45: scheduled.append(delay_ms),
            ):
                ctx.system.LocalTime = _FakeTime(300)
                ctx.notify_time_changed("ctrl_wheel")
                self.assertEqual(300, ctrl._last_local_time)
                self.assertEqual([], scheduled)

                ctx.notify_time_changed("ctrl_wheel")
                self.assertEqual([16], scheduled)
            ctrl.stop()
            self.assertEqual(0, len(ctx.time_observers))

    def test_smooth_loop_pinned_removes_seam_kink_without_moving_endpoints(self):
        # V-kink right at the loop seam: P0 == P4 == (0,0,0) pinned,
        # P3=(-1,2,0) and P1=(1,2,0) approach and leave from above, while P2=(0,4,0) is peak.
        points = [
            [0.0, 0.0, 0.0],
            [1.0, 2.0, 0.0],
            [0.0, 4.0, 0.0],
            [-1.0, 2.0, 0.0],
            [0.0, 0.0, 0.0],
        ]
        times = (0, 100, 200, 300, 400)
        screen_pts = [(100.0, 100.0)] * 5

        # Repeated strokes with endpoints pinned must flatten the V-kink into a C1 loop
        # without ever moving endpoints 0 or 4.
        cur = [list(p) for p in points]
        for _ in range(12):
            updates, _hl = compute_3d_smooth_step_updates(
                cur,
                screen_pts,
                times,
                None,
                (100.0, 100.0),
                radius_px=80.0,
                strength=0.5,
                active_axes=ALL_AXES,
                loop_axes=ALL_AXES,
                loop_offset_world=(0.0, 0.0, 0.0),
                pin_endpoints=True,
            )
            self.assertNotIn(0, updates)
            self.assertNotIn(4, updates)
            for idx, vec in updates.items():
                cur[idx] = vec

        # Endpoints stayed strictly pinned
        self.assertEqual([0.0, 0.0, 0.0], cur[0])
        self.assertEqual([0.0, 0.0, 0.0], cur[4])
        # Incoming velocity (P4 - P3) matches outgoing velocity (P1 - P0) closely
        v_in_y = cur[4][1] - cur[3][1]
        v_out_y = cur[1][1] - cur[0][1]
        self.assertAlmostEqual(v_in_y, v_out_y, places=2)
        self.assertLess(abs(cur[1][1]), 0.3)
        self.assertLess(abs(cur[3][1]), 0.3)

    def test_smooth_loop_unpinned_moves_endpoints_synchronously_and_closes_seam(self):
        # P0 and P4 have a spike down at y=-4 while neighbors P3 and P1 are at y=0
        points = [
            [0.0, -4.0, 0.0],
            [1.0, 0.0, 0.0],
            [0.0, 2.0, 0.0],
            [-1.0, 0.0, 0.0],
            [0.0, -4.0, 0.0],
        ]
        times = (0, 100, 200, 300, 400)
        screen_pts = [(100.0, 100.0), (120.0, 100.0), (200.0, 100.0), (80.0, 100.0), (100.0, 100.0)]

        updates, hl = compute_3d_smooth_step_updates(
            points,
            screen_pts,
            times,
            None,
            (100.0, 100.0),
            radius_px=60.0,
            strength=0.5,
            active_axes=ALL_AXES,
            loop_axes=ALL_AXES,
            loop_offset_world=(0.0, 0.0, 0.0),
            pin_endpoints=False,
        )
        self.assertIn(0, updates)
        self.assertIn(4, updates)
        self.assertIn((100.0, 100.0), hl)
        # Both endpoints move upward toward y=0 synchronously
        self.assertAlmostEqual(updates[0][1], updates[4][1], places=6)
        self.assertAlmostEqual(-2.0, updates[0][1], places=5)

    def test_smooth_loop_relative_repetition_preserves_stride_offset(self):
        # Constant-velocity forward walk in Z (stride +40) must be a fixed point
        pts_clean = [
            [0.0, 0.0, 0.0],
            [0.0, 0.0, 10.0],
            [0.0, 0.0, 20.0],
            [0.0, 0.0, 30.0],
            [0.0, 0.0, 40.0],
        ]
        times = (0, 100, 200, 300, 400)
        screen_pts = [(100.0 + i * 5.0, 100.0) for i in range(5)]

        updates_clean, _ = compute_3d_smooth_step_updates(
            pts_clean,
            screen_pts,
            times,
            None,
            (110.0, 100.0),
            radius_px=80.0,
            strength=0.5,
            active_axes=ALL_AXES,
            loop_axes=ALL_AXES,
            loop_offset_world=(0.0, 0.0, 40.0),
            pin_endpoints=False,
        )
        self.assertEqual({}, updates_clean)

        # Now add a bump on P0 & P4 (+6 in Y) and brush near P0 only (P4 far on screen)
        pts_bumped = [
            [0.0, 6.0, 0.0],
            [0.0, 0.0, 10.0],
            [0.0, 0.0, 20.0],
            [0.0, 0.0, 30.0],
            [0.0, 6.0, 40.0],
        ]
        screen_spread = [(100.0, 100.0), (140.0, 100.0), (250.0, 100.0), (350.0, 100.0), (400.0, 100.0)]
        updates_bumped, _ = compute_3d_smooth_step_updates(
            pts_bumped,
            screen_spread,
            times,
            None,
            (100.0, 100.0),
            radius_px=50.0,
            strength=0.5,
            active_axes=ALL_AXES,
            loop_axes=ALL_AXES,
            loop_offset_world=(0.0, 0.0, 40.0),
            pin_endpoints=False,
        )
        self.assertIn(0, updates_bumped)
        self.assertIn(4, updates_bumped)
        self.assertAlmostEqual(updates_bumped[0][1], updates_bumped[4][1], places=6)
        # Forward Z stride stays strictly +40
        self.assertAlmostEqual(
            40.0,
            updates_bumped[4][2] - updates_bumped[0][2],
            places=5,
        )

    def test_grab_loop_pinned_protects_endpoints_and_unpinned_syncs_endpoints(self):
        points = [
            [0.0, 0.0, 0.0],
            [1.0, 0.0, 10.0],
            [2.0, 0.0, 20.0],
            [1.0, 0.0, 30.0],
            [0.0, 0.0, 40.0],
        ]
        times = (0, 100, 200, 300, 400)
        screen_pts = [(100.0, 100.0), (150.0, 100.0), (220.0, 100.0), (300.0, 100.0), (360.0, 100.0)]

        # Pinned: endpoints 0 and 4 excluded
        w_pin, _hl, _c = capture_3d_grab_weights(
            points,
            screen_pts,
            times,
            None,
            (100.0, 100.0),
            radius_px=70.0,
            strength=1.0,
            pin_endpoints=True,
            sync_loop_endpoints=True,
            loop_period=400,
        )
        self.assertNotIn(0, w_pin)
        self.assertNotIn(4, w_pin)
        self.assertIn(1, w_pin)

        # Unpinned: grabbing near 0 also gives identical weight to 4
        w_free, _hl, _c = capture_3d_grab_weights(
            points,
            screen_pts,
            times,
            None,
            (100.0, 100.0),
            radius_px=70.0,
            strength=1.0,
            pin_endpoints=False,
            sync_loop_endpoints=True,
            loop_period=400,
        )
        self.assertIn(0, w_free)
        self.assertIn(4, w_free)
        self.assertAlmostEqual(w_free[0], w_free[4], places=6)

    def test_loop_time_window_wraps_periodically_across_seam(self):
        points = [
            [0.0, 0.0, 0.0],
            [1.0, 2.0, 0.0],
            [0.0, 4.0, 0.0],
            [-1.0, 2.0, 0.0],
            [0.0, 0.0, 0.0],
        ]
        times = (0, 100, 200, 300, 400)
        screen_pts = [(100.0, 100.0)] * 5
        # Window centered near t=0: [-120, +120] -> wraps to include t=300 (300 - 400 = -100)
        updates, _hl = compute_3d_smooth_step_updates(
            points,
            screen_pts,
            times,
            None,
            (100.0, 100.0),
            radius_px=80.0,
            strength=0.5,
            active_axes=ALL_AXES,
            time_bounds=(-120, 120),
            loop_axes=ALL_AXES,
            loop_offset_world=(0.0, 0.0, 0.0),
            pin_endpoints=True,
        )
        self.assertIn(1, updates)
        self.assertIn(3, updates)
        self.assertNotIn(2, updates)

    def test_loop_apply_world_updates_syncs_cyclic_tangents_and_p_hotkey_resets(self):
        cx = _FakeCurve([_KeyState(i * 100, float(i)) for i in range(5)])
        cy = _FakeCurve([
            _KeyState(0, 0.0),
            _KeyState(100, 4.0),
            _KeyState(200, 6.0),
            _KeyState(300, 4.0),
            _KeyState(400, 0.0),
        ])
        cz = _FakeCurve([_KeyState(i * 100, 0.0) for i in range(5)])
        for c, mode in ((cx, "kFCurveExtrapolationRelativeRepetition"), (cy, "kFCurveExtrapolationRepetition"), (cz, "kFCurveExtrapolationRepetition")):
            c.PreExtrapolationMode = mode
            c.PostExtrapolationMode = mode
            c.PreExtrapolationCount = -1
            c.PostExtrapolationCount = -1
        model = _FakeModel("LoopCtrl", [cx, cy, cz])
        ctx = _FakeContext([model])
        vp = _identity_view_proj()

        with mock.patch(
            "mobu_tools_manager.motion_path.trajectory.current_camera",
            return_value=None,
        ), mock.patch(
            "mobu_tools_manager.motion_path.trajectory._camera_view_proj_values",
            return_value=vp,
        ), mock.patch(
            "mobu_tools_manager.motion_path.trajectory.inverse_view_proj",
            return_value=None,
        ), mock.patch(
            "mobu_tools_manager.motion_path.trajectory.camera_axes",
            return_value=([1.0, 0.0, 0.0], [0.0, 1.0, 0.0], [0.0, 0.0, -1.0]),
        ):
            ctrl = toggle_motion_path_smooth_brush(ctx, surface=_FakeSurface())
            self.assertIsNotNone(ctrl)
            target = ctrl.targets[0]
            self.assertTrue(target.has_loop)
            self.assertEqual("relative", target.axis_loop_modes["x"])
            self.assertEqual("repeat", target.axis_loop_modes["y"])
            # Defaults to Pinned ON at start
            self.assertTrue(ctrl.loop_pin_endpoints)
            self.assertIn("Loop: Pin", ctx.overlays.overlay.statuses[-1]["text"])

            # Applying an edit near the seam syncs cyclic User tangents instead of Auto on 0 & 4
            snap = target.capture_stroke_snapshot()
            fake_tan_enum = type(
                "FakeTan",
                (),
                {"kFBTangentModeAuto": "auto", "kFBTangentModeUser": "user", "kFBTangentModeBreak": "break"},
            )
            with mock.patch(
                "mobu_tools_manager.motion_path.trajectory._tangent_mode_enum",
                return_value=fake_tan_enum,
            ):
                changed = target.apply_world_updates(
                    {1: [1.0, 2.0, 0.0], 3: [3.0, -2.0, 0.0]},
                    auto_tangents=True,
                )
            self.assertTrue(changed)
            self.assertEqual("user", cy.KeyGetTangentMode(0))
            self.assertEqual("user", cy.KeyGetTangentMode(4))
            self.assertAlmostEqual(
                cy.KeyGetRightDerivative(0),
                cy.KeyGetLeftDerivative(4),
                places=5,
            )
            self.assertGreater(cy.KeyGetRightDerivative(0), 0.0)

            # Lossless restore brings original values & tangents back
            with mock.patch(
                "mobu_tools_manager.motion_path.trajectory._tangent_mode_enum",
                return_value=fake_tan_enum,
            ):
                target.restore_stroke_snapshot(snap)
            self.assertAlmostEqual(4.0, cy.KeyGetValue(1), places=5)
            self.assertEqual("auto", cy.KeyGetTangentMode(0))

            # Pressing P unlocks endpoints and carries over across Tab -> Grab
            ctrl.handle_input({"type": "key_press", "key": "P", "shift": False, "auto_repeat": False})
            self.assertFalse(ctrl.loop_pin_endpoints)
            self.assertIn("Loop: Free", ctx.overlays.overlay.statuses[-1]["text"])

            grab_ctrl = ctrl._switch_to_grab_brush()
            self.assertIsNotNone(grab_ctrl)
            self.assertFalse(grab_ctrl.loop_pin_endpoints)
            grab_ctrl.stop()

            # Fresh launch resets loop_pin_endpoints back to default True
            ctrl2 = toggle_motion_path_smooth_brush(ctx, surface=_FakeSurface())
            self.assertTrue(ctrl2.loop_pin_endpoints)
            ctrl2.stop()


if __name__ == "__main__":
    unittest.main()
