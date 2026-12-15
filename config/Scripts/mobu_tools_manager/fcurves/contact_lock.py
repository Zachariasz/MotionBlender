"""Contact plateau detection and lossless FCurve stabilization for foot/contact lock.

Detects low-velocity contact phases (such as foot-plant frames with micro-bobbing
on Y or micro-sliding on X/Z) on selected models' ``Lcl Translation`` (and
optionally ``Lcl Rotation``) FCurves, then interactively flattens detected zones
with smooth anti-pop edge feathering and lossless cancel/axis-switch restoration.
"""

from __future__ import absolute_import

import bisect
import math

from .discovery import CurveRecord, displayed_curve_records
from .feather import frame_ticks_for_context
from .flatten import (
    _begin_curve_edit,
    _end_curve_edit,
    _is_cubic_key,
    _tangent_mode_enums,
)
from .snapshots import _key_selected, _key_value
from .tangents import EPSILON, TangentSnapshot, clamp


ALL_AXES = frozenset(("x", "y", "z"))
AXIS_ORDER = ("x", "y", "z")
AXIS_INDEX = {"x": 0, "y": 1, "z": 2}

MIN_SENSITIVITY = 0.05
MAX_SENSITIVITY = 20.0
DEFAULT_SENSITIVITY = 0.60

Y_TARGETS = ("floor_zero", "zone_min", "zone_median", "first_key")
XZ_TARGETS = ("zone_median", "zone_mean", "first_key")
DETECTION_MODES = ("auto", "3d", "per_axis")

APEX_MAX_SPAN_FRAMES = 8.0
IDENTITY_MAT3 = (
    (1.0, 0.0, 0.0),
    (0.0, 1.0, 0.0),
    (0.0, 0.0, 1.0),
)


def _mat3_mul_vec(m, v):
    return (
        m[0][0] * v[0] + m[0][1] * v[1] + m[0][2] * v[2],
        m[1][0] * v[0] + m[1][1] * v[1] + m[1][2] * v[2],
        m[2][0] * v[0] + m[2][1] * v[1] + m[2][2] * v[2],
    )


def _mat3_inverse(m):
    a00, a01, a02 = m[0]
    a10, a11, a12 = m[1]
    a20, a21, a22 = m[2]
    c00 = a11 * a22 - a12 * a21
    c01 = -(a10 * a22 - a12 * a20)
    c02 = a10 * a21 - a11 * a20
    det = a00 * c00 + a01 * c01 + a02 * c02
    if abs(det) < 1e-10:
        return IDENTITY_MAT3
    inv_det = 1.0 / det
    c10 = -(a01 * a22 - a02 * a21)
    c11 = a00 * a22 - a02 * a20
    c12 = -(a00 * a21 - a01 * a20)
    c20 = a01 * a12 - a02 * a11
    c21 = -(a00 * a12 - a02 * a10)
    c22 = a00 * a11 - a01 * a10
    return (
        (c00 * inv_det, c10 * inv_det, c20 * inv_det),
        (c01 * inv_det, c11 * inv_det, c21 * inv_det),
        (c02 * inv_det, c12 * inv_det, c22 * inv_det),
    )


def _fbmatrix_to_mat3_and_pos(matrix):
    rows = [
        [float(matrix[col * 4 + row]) for col in range(4)]
        for row in range(4)
    ]
    mat3 = (
        (rows[0][0], rows[0][1], rows[0][2]),
        (rows[1][0], rows[1][1], rows[1][2]),
        (rows[2][0], rows[2][1], rows[2][2]),
    )
    pos = (rows[0][3], rows[1][3], rows[2][3])
    return mat3, pos


def _key_time_ticks(curve, index):
    try:
        return int(curve.KeyGetTime(index).Get())
    except Exception:
        pass
    try:
        return int(curve.Keys[index].Time.Get())
    except Exception:
        return 0


def _median(values):
    ordered = sorted(float(v) for v in values)
    count = len(ordered)
    if count == 0:
        return 0.0
    mid = count // 2
    if count % 2 == 1:
        return ordered[mid]
    return 0.5 * (ordered[mid - 1] + ordered[mid])


def _mean(values):
    if not values:
        return 0.0
    return sum(float(v) for v in values) / float(len(values))


def _cosine_falloff(u):
    u = clamp(u, 0.0, 1.0)
    return 0.5 * (1.0 + math.cos(math.pi * u))


class ContactAxisConstraint(object):
    """2-state single-axis (X/Y/Z) and plane-exclusion (Shift+X/Y/Z) toggle."""

    def __init__(self):
        self.active_axes = ALL_AXES
        self._previous_axes = ALL_AXES
        self.space = "global"

    @property
    def axis(self):
        if len(self.active_axes) == 1:
            return next(iter(self.active_axes))
        return None

    @staticmethod
    def accepts(axis):
        return str(axis or "").lower() in ("x", "y", "z")

    def toggle(self, axis, exclude=False):
        axis = str(axis or "").lower()
        if not self.accepts(axis):
            return False
        self._previous_axes = self.active_axes
        if exclude:
            target = ALL_AXES - frozenset((axis,))
        else:
            target = frozenset((axis,))
        if self.active_axes == target:
            self.active_axes = ALL_AXES
        else:
            self.active_axes = target
        return True

    def press(self, axis):
        """Standard InteractionSession hook (single-axis 2-state toggle)."""
        return self.toggle(axis, exclude=False)

    def apply_shift_override(self, axis):
        """Reinterpret the just-completed press as a Shift plane exclusion."""
        axis = str(axis or "").lower()
        if not self.accepts(axis):
            return False
        self.active_axes = self._previous_axes
        return self.toggle(axis, exclude=True)

    @property
    def ordered_axes(self):
        return tuple(a for a in AXIS_ORDER if a in self.active_axes)

    @property
    def label(self):
        ordered = self.ordered_axes
        if len(ordered) == 3:
            return "ALL XYZ"
        if len(ordered) == 1:
            return "AXIS %s" % ordered[0].upper()
        return "PLANE %s" % "".join(a.upper() for a in ordered)

    @property
    def badge_color(self):
        ordered = self.ordered_axes
        if len(ordered) == 1:
            return {
                "x": (235, 85, 85, 235),
                "y": (65, 215, 105, 235),
                "z": (90, 155, 255, 235),
            }[ordered[0]]
        if len(ordered) == 2:
            return (195, 145, 255, 235)
        return (120, 195, 240, 235)

    @property
    def zone_color(self):
        ordered = self.ordered_axes
        if len(ordered) == 1:
            return {
                "x": (235, 85, 85, 120),
                "y": (65, 215, 105, 120),
                "z": (90, 155, 255, 120),
            }[ordered[0]]
        if len(ordered) == 2:
            return (180, 130, 245, 115)
        return (85, 175, 255, 115)


class ContactKeySnapshot(object):
    """Immutable original key state for one FCurve key."""

    def __init__(self, curve, index, time_ticks, value, selected):
        self.curve = curve
        self.original_index = int(index)
        self.time_ticks = int(time_ticks)
        self.original_value = float(value)
        self.current_value = float(value)
        self.original_selected = bool(selected)


class CapturedAxisCurve(object):
    """Captured immutable snapshot of a single axis FCurve (Translation or Rotation)."""

    def __init__(
        self,
        prop,
        node,
        curve,
        channel_kind,
        axis,
        capture_tangents=True,
    ):
        self.property = prop
        self.node = node
        self.curve = curve
        self.channel_kind = str(channel_kind)  # "translation" | "rotation"
        self.axis = str(axis)  # "x" | "y" | "z"

        keys = []
        times = []
        values = []
        selected_indices = []
        try:
            key_count = len(curve.Keys)
        except Exception:
            key_count = 0

        for idx in range(key_count):
            t_ticks = _key_time_ticks(curve, idx)
            val = _key_value(curve, idx)
            sel = _key_selected(curve, idx)
            keys.append(ContactKeySnapshot(curve, idx, t_ticks, val, sel))
            times.append(t_ticks)
            values.append(val)
            if sel:
                selected_indices.append(idx)

        self.keys = tuple(keys)
        self.times = tuple(times)
        self.values = tuple(values)
        self.selected_indices = tuple(selected_indices)

        self.cubic_flags = {}
        self.tangents = {}
        if not capture_tangents:
            has_interp_getter = callable(getattr(curve, "KeyGetInterpolation", None))
            for idx in range(key_count):
                if has_interp_getter:
                    self.cubic_flags[idx] = _is_cubic_key(curve, idx, None)
                else:
                    try:
                        key_obj = curve.Keys[idx]
                    except Exception:
                        key_obj = None
                    self.cubic_flags[idx] = _is_cubic_key(curve, idx, key_obj)
            self.original_weight_modes = ()
            self.original_curve_tcb = ()
            return

        weight_modes = []
        tcb_states = []
        for idx, snap in enumerate(self.keys):
            try:
                weight_modes.append(curve.KeyGetTangentWeightMode(idx))
            except Exception:
                weight_modes.append(None)
            tcb_vals = []
            for getter_name in (
                "KeyGetTCBTension",
                "KeyGetTCBContinuity",
                "KeyGetTCBBias",
            ):
                try:
                    tcb_vals.append(float(getattr(curve, getter_name)(idx)))
                except Exception:
                    tcb_vals.append(None)
            tcb_states.append(tuple(tcb_vals))

            key_obj = None
            try:
                key_obj = curve.Keys[idx]
            except Exception:
                key_obj = None
            is_cubic = _is_cubic_key(curve, idx, key_obj)
            self.cubic_flags[idx] = is_cubic
            if is_cubic:
                try:
                    self.tangents[idx] = TangentSnapshot(snap, idx)
                except Exception:
                    pass

        self.original_weight_modes = tuple(weight_modes)
        self.original_curve_tcb = tuple(tcb_states)

    def sample_at(self, time_ticks):
        """Piecewise-linear immutable sample of original values at ``time_ticks``."""
        times = self.times
        values = self.values
        if not times:
            return 0.0
        if time_ticks <= times[0]:
            return values[0]
        if time_ticks >= times[-1]:
            return values[-1]
        pos = bisect.bisect_left(times, time_ticks)
        if times[pos] == time_ticks:
            return values[pos]
        t0 = times[pos - 1]
        t1 = times[pos]
        if t1 == t0:
            return values[pos]
        alpha = float(time_ticks - t0) / float(t1 - t0)
        return values[pos - 1] + alpha * (values[pos] - values[pos - 1])

    def key_indices_in_range(self, start_ticks, end_ticks):
        if not self.times:
            return ()
        lo = bisect.bisect_left(self.times, int(start_ticks))
        hi = bisect.bisect_right(self.times, int(end_ticks))
        return tuple(range(lo, hi))


class ContactTargetModel(object):
    """One animated model with captured Translation and optional Rotation curves."""

    def __init__(
        self,
        model,
        translation_curves,
        rotation_curves,
        range_start,
        range_end,
        scoped_to_selection=False,
    ):
        self.model = model
        self.translation_curves = dict(translation_curves)
        self.rotation_curves = dict(rotation_curves)
        self.range_start = int(range_start)
        self.range_end = int(range_end)
        self.scoped_to_selection = bool(scoped_to_selection)

        # Precompute unified time grid over translation curves inside active range
        unified_times = set()
        for captured in self.translation_curves.values():
            for idx in captured.key_indices_in_range(
                self.range_start,
                self.range_end,
            ):
                unified_times.add(captured.times[idx])
        self.grid_times = tuple(sorted(unified_times))
        self.grid_index_by_time = {
            t: idx for idx, t in enumerate(self.grid_times)
        }
        self.local_grid_samples = {
            axis: tuple(
                captured.sample_at(t) for t in self.grid_times
            )
            for axis, captured in self.translation_curves.items()
        }
        # World-space position samples and parent inverse 3x3 matrices (default identity)
        self.grid_samples = dict(self.local_grid_samples)
        self.parent_inv_by_index = None
        self.static_parent_inv = IDENTITY_MAT3
        # Character sole-to-joint vertical offset (e.g. FootBottomToAnkle / ToeBase stance height)
        self.floor_y_offset = 0.0

    def set_world_space_data(
        self,
        world_samples,
        parent_inv_by_index=None,
        static_parent_inv=None,
    ):
        self.grid_samples = {
            axis: tuple(float(v) for v in world_samples[axis])
            for axis in AXIS_ORDER
            if axis in world_samples
        }
        self.parent_inv_by_index = (
            tuple(parent_inv_by_index)
            if parent_inv_by_index is not None
            else None
        )
        self.static_parent_inv = (
            static_parent_inv if static_parent_inv is not None else IDENTITY_MAT3
        )

    def parent_inv_at_index(self, grid_idx):
        if self.parent_inv_by_index is not None and 0 <= grid_idx < len(
            self.parent_inv_by_index
        ):
            return self.parent_inv_by_index[grid_idx]
        return self.static_parent_inv

    def all_captured_curves(self):
        curves = []
        for axis in AXIS_ORDER:
            if axis in self.translation_curves:
                curves.append(self.translation_curves[axis])
        for axis in AXIS_ORDER:
            if axis in self.rotation_curves:
                curves.append(self.rotation_curves[axis])
        return tuple(curves)


class ContactZone(object):
    """One detected low-velocity contact plateau interval."""

    def __init__(self, start_ticks, end_ticks, axes):
        self.start_ticks = int(start_ticks)
        self.end_ticks = int(end_ticks)
        self.axes = frozenset(axes)


def _is_active_override_layer(context):
    """Return True when current layer is an unmuted non-additive layer > 0."""
    try:
        take = getattr(context, "take", None) or getattr(context, "current_take", None)
        if take is None:
            system = getattr(context, "system", None)
            take = getattr(system, "CurrentTake", None) if system is not None else None
        if take is None:
            return False
        layer_idx = int(take.GetCurrentLayer())
        if layer_idx <= 0:
            return False
        raw_layer = getattr(context, "animation_layer", None)
        if isinstance(raw_layer, int) and not isinstance(raw_layer, bool):
            layer = take.GetLayer(int(raw_layer))
        else:
            layer = raw_layer if raw_layer is not None else take.GetLayer(layer_idx)
        if layer is None or bool(getattr(layer, "Mute", False)):
            return False
        try:
            from pyfbsdk import FBLayerMode

            additive_mode = getattr(FBLayerMode, "kFBLayerModeAdditive", None)
        except Exception:
            additive_mode = None
        mode = getattr(layer, "LayerMode", None)
        return additive_mode is None or mode != additive_mode
    except Exception:
        return False


def _property_has_safe_override_keys(context, prop, layer):
    """Verify an Override-layer property actually carries animation without mutating it.

    On MotionBuilder 2024-2027, reading ``subnode.FCurve`` or ``subnode.KeyCount``
    on an unkeyed Override/OverridePassthrough property lazily allocates a blocking
    ``(0, 0, 0)`` curve.  We avoid that by checking FCurve focus first and falling
    back to non-mutating ``layer.Mute`` data diffing.
    """
    try:
        if bool(prop.IsFocused()):
            return True
    except Exception:
        pass
    try:
        member_count = int(prop.GetSubMemberCount())
        for idx in range(member_count):
            if bool(prop.IsFocusedChild(idx)):
                return True
    except Exception:
        pass

    # Fallback: safe Mute-toggle diff on current frame
    try:
        scene = getattr(context, "scene", None)
        val_unmuted = tuple(float(v) for v in prop.Data)
        prev_mute = bool(layer.Mute)
        try:
            layer.Mute = True
            if scene is not None:
                scene.Evaluate()
            val_muted = tuple(float(v) for v in prop.Data)
        finally:
            layer.Mute = prev_mute
            if scene is not None:
                scene.Evaluate()
        return any(
            abs(a - b) > 1e-5 for a, b in zip(val_unmuted, val_muted)
        )
    except Exception:
        return False


def _curve_for_node(node, layer):
    curve = None
    if layer is not None:
        try:
            curve = node.GetFCurve(layer)
        except Exception:
            curve = None
    if curve is None:
        try:
            curve = node.FCurve
        except Exception:
            curve = None
    return curve


def _capture_vector_property(
    context,
    prop,
    channel_kind,
    layer,
    is_override,
    capture_tangents=True,
):
    if prop is None:
        return {}
    try:
        is_animated = getattr(prop, "IsAnimated", None)
        if callable(is_animated) and not bool(is_animated()):
            return {}
    except Exception:
        pass

    if is_override and not _property_has_safe_override_keys(context, prop, layer):
        return {}

    try:
        root = prop.GetAnimationNode()
    except Exception:
        root = None
    if root is None:
        return {}

    try:
        children = tuple(root.Nodes)
    except Exception:
        children = ()
    if not children:
        return {}

    captured = {}
    for axis, idx in (("x", 0), ("y", 1), ("z", 2)):
        if idx >= len(children):
            continue
        subnode = children[idx]
        curve = _curve_for_node(subnode, layer)
        if curve is None:
            continue
        try:
            if len(curve.Keys) < 2:
                continue
        except Exception:
            continue
        captured[axis] = CapturedAxisCurve(
            prop,
            subnode,
            curve,
            channel_kind,
            axis,
            capture_tangents=capture_tangents,
        )
    return captured


def _transport_range_ticks(context):
    player = getattr(context, "player_control", None)
    if player is None:
        return None
    try:
        start = int(player.LoopStart.Get())
        stop = int(player.LoopStop.Get())
        if stop > start:
            return (start, stop)
    except Exception:
        pass
    try:
        zoom_start = int(player.ZoomWindowStart.Get())
        zoom_stop = int(player.ZoomWindowStop.Get())
        if zoom_stop > zoom_start:
            return (zoom_start, zoom_stop)
    except Exception:
        pass
    return None


def _resolve_model_time_range(context, translation_curves, rotation_curves):
    all_curves = list(translation_curves.values()) + list(rotation_curves.values())
    selected_times = []
    all_times = []
    for cap in all_curves:
        if cap.times:
            all_times.append(cap.times[0])
            all_times.append(cap.times[-1])
        for idx in cap.selected_indices:
            selected_times.append(cap.times[idx])

    if len(selected_times) >= 2:
        lo = min(selected_times)
        hi = max(selected_times)
        if hi > lo:
            return (lo, hi, True)

    if not all_times:
        return (0, 0, False)
    full_lo = min(all_times)
    full_hi = max(all_times)

    transport = _transport_range_ticks(context)
    if transport is not None:
        t_lo, t_hi = transport
        # Use transport range if it intersects the curve's key span
        if t_hi >= full_lo and t_lo <= full_hi:
            return (max(full_lo, t_lo), min(full_hi, t_hi), False)
    return (full_lo, full_hi, False)


def _discover_target_models(context):
    models = []
    seen = set()

    def _add_model(candidate):
        if candidate is None or id(candidate) in seen:
            return
        if getattr(candidate, "Translation", None) is None:
            return
        seen.add(id(candidate))
        models.append(candidate)

    selection = getattr(context, "selection", None)
    if selection is not None:
        raw_models = None
        for attr in ("snapshot", "models"):
            getter = getattr(selection, attr, None)
            if callable(getter):
                try:
                    raw_models = tuple(getter() or ())
                    break
                except Exception:
                    raw_models = None
        if raw_models is None:
            try:
                raw_models = tuple(selection)
            except Exception:
                raw_models = ()
        for model in raw_models:
            _add_model(model)

    if not models:
        try:
            from pyfbsdk import FBGetSelectedModels, FBModelList

            mlist = FBModelList()
            FBGetSelectedModels(mlist)
            for model in mlist:
                _add_model(model)
        except Exception:
            pass

    if not models:
        try:
            records = displayed_curve_records(context)
        except Exception:
            records = ()
        for record in records:
            prop = getattr(record, "property", None)
            owner_getter = getattr(prop, "GetOwner", None)
            owner = None
            if callable(owner_getter):
                try:
                    owner = owner_getter()
                except Exception:
                    owner = None
            _add_model(owner)
    return tuple(models)


def _vec3_from_prop(obj, attr_name):
    val = getattr(obj, attr_name, None)
    if val is None:
        return (0.0, 0.0, 0.0)
    data = getattr(val, "Data", val)
    try:
        return (float(data[0]), float(data[1]), float(data[2]))
    except Exception:
        return (0.0, 0.0, 0.0)


def _has_non_zero_pivots(model):
    for attr in (
        "RotationPivot",
        "ScalingPivot",
        "RotationOffset",
        "ScalingOffset",
        "GeometricTranslation",
    ):
        v = _vec3_from_prop(model, attr)
        if abs(v[0]) > 1e-4 or abs(v[1]) > 1e-4 or abs(v[2]) > 1e-4:
            return True
    return False


def _model_parent(model, scene=None):
    parent = getattr(model, "Parent", None)
    if parent is None:
        return None
    root = getattr(scene, "RootModel", None) if scene is not None else None
    if root is not None and parent is root:
        return None
    return parent


def _ancestor_chain(model, scene=None):
    chain = []
    seen = set()
    cur = _model_parent(model, scene)
    while cur is not None and id(cur) not in seen:
        seen.add(id(cur))
        chain.append(cur)
        cur = _model_parent(cur, scene)
    return tuple(chain)


def _model_has_animated_trs(model):
    for attr in ("Translation", "Rotation", "Scaling"):
        prop = getattr(model, attr, None)
        if prop is None:
            continue
        is_anim = getattr(prop, "IsAnimated", None)
        if callable(is_anim):
            try:
                if bool(is_anim()):
                    return True
            except Exception:
                pass
    return False


def _read_world_mat3_and_pos(model):
    """Read global 3x3 linear matrix and world position from SDK or test mock."""
    # Optional test-mock fast hook
    mock_getter = getattr(model, "get_world_mat3_and_pos", None)
    if callable(mock_getter):
        try:
            return mock_getter()
        except Exception:
            pass

    if not hasattr(model, "GetMatrix"):
        return None, None
    try:
        from pyfbsdk import FBMatrix, FBModelTransformationType

        mat = FBMatrix()
        model.GetMatrix(
            mat,
            FBModelTransformationType.kModelTransformation,
            True,
        )
        return _fbmatrix_to_mat3_and_pos(mat)
    except Exception:
        return None, None


def _same_model(candidate, model):
    if candidate is None or model is None:
        return False
    if candidate is model:
        return True
    try:
        if candidate == model:
            return True
    except Exception:
        pass
    try:
        c_name = getattr(candidate, "LongName", None)
        m_name = getattr(model, "LongName", None)
        if c_name and m_name and c_name == m_name:
            return True
    except Exception:
        pass
    return False


def _character_body_node_stance_y(character, sdk, body_node_id):
    vec = sdk.FBVector4d()
    character.GetTOffset(body_node_id, vec)
    return float(vec[1])


def _resolve_character_floor_offset_y(context, model, world_y_samples=None):
    """Return the joint's stance height above the character's floor plane.

    For HumanIK foot/ankle/toe effectors and skeleton/FK bones, this lets a single
    Global Floor Y (default ``0.0``) place the shoe sole of BOTH the ankle/foot
    effector (e.g. ~8.29 cm above sole) and the toe effector (e.g. ~3.37 cm above
    sole) flush on the same global floor height.  Non-character models return ``0.0``.
    """
    scene = getattr(context, "scene", None)
    if scene is None or model is None:
        return 0.0
    characters = getattr(scene, "Characters", None)
    if not characters:
        return 0.0

    # Support optional mock hook in offline unit tests
    mock_offset = getattr(model, "character_floor_offset_y", None)
    if mock_offset is not None:
        try:
            return float(mock_offset)
        except Exception:
            pass

    try:
        import pyfbsdk as sdk
    except Exception:
        return 0.0

    eff_enum = getattr(sdk, "FBEffectorId", None)
    node_enum = getattr(sdk, "FBBodyNodeId", None)
    set_enum = getattr(sdk, "FBEffectorSetID", None)
    if eff_enum is None or node_enum is None:
        return 0.0

    # Map HumanIK foot/ankle/toe effectors -> corresponding BodyNodeId
    eff_to_node = []
    for eff_name, node_name, is_foot_side in (
        ("kFBLeftAnkleEffectorId", "kFBLeftAnkleNodeId", "left"),
        ("kFBRightAnkleEffectorId", "kFBRightAnkleNodeId", "right"),
        ("kFBLeftFootEffectorId", "kFBLeftFootNodeId", "left"),
        ("kFBRightFootEffectorId", "kFBRightFootNodeId", "right"),
        ("kFBLeftFootThumbEffectorId", "kFBLeftFootThumbANodeId", "left"),
        ("kFBLeftFootIndexEffectorId", "kFBLeftFootIndexANodeId", "left"),
        ("kFBLeftFootMiddleEffectorId", "kFBLeftFootMiddleANodeId", "left"),
        ("kFBLeftFootRingEffectorId", "kFBLeftFootRingANodeId", "left"),
        ("kFBLeftFootPinkyEffectorId", "kFBLeftFootPinkyANodeId", "left"),
        ("kFBRightFootThumbEffectorId", "kFBRightFootThumbANodeId", "right"),
        ("kFBRightFootIndexEffectorId", "kFBRightFootIndexANodeId", "right"),
        ("kFBRightFootMiddleEffectorId", "kFBRightFootMiddleANodeId", "right"),
        ("kFBRightFootRingEffectorId", "kFBRightFootRingANodeId", "right"),
        ("kFBRightFootPinkyEffectorId", "kFBRightFootPinkyANodeId", "right"),
    ):
        eid = getattr(eff_enum, eff_name, None)
        nid = getattr(node_enum, node_name, None)
        if eid is not None and nid is not None:
            eff_to_node.append((eid, nid, is_foot_side))

    aux_sets = []
    default_set = None
    if set_enum is not None:
        names_map = getattr(set_enum, "names", None)
        if isinstance(names_map, dict):
            for name, enum_val in names_map.items():
                lower = str(name).lower()
                if "default" in lower:
                    default_set = enum_val
                elif "aux" in lower:
                    aux_sets.append(enum_val)
        else:
            default_set = getattr(
                set_enum,
                "FBEffectorSetDefault",
                getattr(set_enum, "kFBEffectorSetDefault", None),
            )
            for idx in range(1, 15):
                sid = getattr(
                    set_enum,
                    "FBEffectorSetAux%d" % idx,
                    getattr(set_enum, "kFBEffectorSetAux%d" % idx, None),
                )
                if sid is not None:
                    aux_sets.append(sid)
    ref_node_id = getattr(node_enum, "kFBReferenceNodeId", None)

    for character in characters:
        matched_node_id = None
        matched_side = None
        is_aux = False

        for eid, nid, side in eff_to_node:
            try:
                eff_model = (
                    character.GetEffectorModel(eid, default_set)
                    if default_set is not None
                    else character.GetEffectorModel(eid)
                )
            except Exception:
                eff_model = None
            if _same_model(eff_model, model):
                matched_node_id = nid
                matched_side = side
                break

            try:
                skel_model = character.GetModel(nid)
            except Exception:
                skel_model = None
            if _same_model(skel_model, model):
                matched_node_id = nid
                matched_side = side
                break

            try:
                ctrl_model = character.GetCtrlRigModel(nid)
            except Exception:
                ctrl_model = None
            if _same_model(ctrl_model, model):
                matched_node_id = nid
                matched_side = side
                break

            for sid in aux_sets:
                try:
                    aux_model = character.GetEffectorModel(eid, sid)
                except Exception:
                    aux_model = None
                if _same_model(aux_model, model):
                    matched_node_id = nid
                    matched_side = side
                    is_aux = True
                    break
            if matched_node_id is not None:
                break

        if matched_node_id is None:
            continue

        try:
            ref_y = (
                _character_body_node_stance_y(character, sdk, ref_node_id)
                if ref_node_id is not None
                else 0.0
            )
            node_y = (
                _character_body_node_stance_y(character, sdk, matched_node_id)
                - ref_y
            )
            # Calibrate against FootBottomToAnkle if the character's T-pose hovered
            ankle_id = getattr(
                node_enum,
                "kFBLeftAnkleNodeId"
                if matched_side == "left"
                else "kFBRightAnkleNodeId",
                None,
            )
            floor_err = 0.0
            prop_bottom = character.PropertyList.Find("FootBottomToAnkle")
            if prop_bottom is not None and ankle_id is not None:
                bottom_to_ankle = float(prop_bottom.Data)
                if bottom_to_ankle > 1e-4:
                    ankle_y = (
                        _character_body_node_stance_y(character, sdk, ankle_id)
                        - ref_y
                    )
                    floor_err = ankle_y - bottom_to_ankle
            sole_offset = max(0.0, node_y - floor_err)

            if is_aux and world_y_samples:
                # Aux pivots may be placed either at the ankle/toe joint OR right on
                # the sole/heel (Y ~ 0).  Only apply joint sole_offset when the Aux
                # effector's lowest world Y sits near joint height rather than sole 0.
                min_y = min(world_y_samples)
                if abs(min_y) < abs(min_y - sole_offset):
                    return 0.0
            return sole_offset
        except Exception:
            return 0.0

    return 0.0


def _try_populate_contact_target_fast(context, target, parent, chain):
    """Fast O(N) multi-layer FCurve world-space evaluation for ContactTargetModel."""
    try:
        from ..motion_path.trajectory import (
            _chain_has_real_keys_on_layers,
            _choose_probe_index,
            _fb_time_class,
            _is_hik_control_rig_effector,
            _mat3_max_diff,
            _model_or_ancestor_has_active_constraint,
            _resolve_fast_layer_plan,
            _resolve_take_and_layer,
            _scene_has_active_hik_or_story,
            _story_has_active_tracks,
        )
    except Exception:
        return False

    model = target.model
    scene = getattr(context, "scene", None)
    system = getattr(context, "system", None)
    player = getattr(context, "player_control", None)
    if model is None or scene is None or system is None:
        return False
    if _has_non_zero_pivots(model):
        return False
    if _model_or_ancestor_has_active_constraint(scene, model, chain):
        return False

    take, _layer_idx, _layer_obj = _resolve_take_and_layer(context)
    (
        ok_layers,
        _active_idx,
        layers_to_eval,
        use_captured_active,
        needs_probe,
    ) = _resolve_fast_layer_plan(take, target)
    if not ok_layers:
        return False

    story_active = _story_has_active_tracks(scene)
    hik_active = _scene_has_active_hik_or_story(scene)
    if story_active or (hik_active and not _is_hik_control_rig_effector(model)):
        needs_probe = True

    if layers_to_eval and _chain_has_real_keys_on_layers(take, chain, layers_to_eval):
        return False
    if chain and use_captured_active:
        needs_probe = True

    fb_time_cls = _fb_time_class()
    if fb_time_cls is None:
        return False

    if parent is not None:
        parent_mat3, parent_pos = _read_world_mat3_and_pos(parent)
        if parent_mat3 is None:
            return False
        parent_inv = _mat3_inverse(parent_mat3)
    else:
        parent_mat3 = IDENTITY_MAT3
        parent_inv = IDENTITY_MAT3
        parent_pos = (0.0, 0.0, 0.0)

    _m_now, w_now = _read_world_mat3_and_pos(model)
    if w_now is None:
        return False

    try:
        now_ticks = int(system.LocalTime.Get())
    except Exception:
        return False

    union_times = sorted(set(target.grid_times) | {now_ticks})
    time_to_pos = {t: i for i, t in enumerate(union_times)}
    fb_times = [fb_time_cls(int(t)) for t in union_times]
    n_pts = len(union_times)
    total_local = [[0.0, 0.0, 0.0] for _ in range(n_pts)]

    if use_captured_active:
        for ax_i, axis in enumerate(AXIS_ORDER):
            captured = target.translation_curves.get(axis)
            curve = captured.curve if captured is not None else None
            if curve is None:
                continue
            for i, fbt in enumerate(fb_times):
                total_local[i][ax_i] += float(curve.Evaluate(fbt))

    if layers_to_eval:
        saved_layer = int(take.GetCurrentLayer())
        try:
            for li, weight in layers_to_eval:
                if weight == 0.0:
                    continue
                take.SetCurrentLayer(li)
                trans_prop = getattr(model, "Translation", None)
                anode = trans_prop.GetAnimationNode() if trans_prop is not None else None
                if anode is None or len(anode.Nodes) < 3:
                    continue
                for ax in range(3):
                    curve = getattr(anode.Nodes[ax], "FCurve", None)
                    if curve is None or len(curve.Keys) == 0:
                        continue
                    for i, fbt in enumerate(fb_times):
                        total_local[i][ax] += weight * float(curve.Evaluate(fbt))
        except Exception:
            return False
        finally:
            try:
                take.SetCurrentLayer(saved_layer)
            except Exception:
                pass

    now_i = time_to_pos[now_ticks]
    w_pred_vec = _mat3_mul_vec(parent_mat3, total_local[now_i])
    w_pred_now = (
        parent_pos[0] + w_pred_vec[0],
        parent_pos[1] + w_pred_vec[1],
        parent_pos[2] + w_pred_vec[2],
    )
    if max(abs(w_pred_now[k] - w_now[k]) for k in range(3)) > 0.05:
        return False

    if needs_probe:
        probe_i = _choose_probe_index(union_times, now_i, total_local)
        if probe_i is not None:
            if player is None:
                return False
            saved_time = getattr(system, "LocalTime", None)
            probe_ok = False
            try:
                player.Goto(fb_times[probe_i])
                scene.Evaluate()
                _mp, w_probe = _read_world_mat3_and_pos(model)
                if w_probe is not None:
                    parent_still_static = True
                    if parent is not None:
                        p_mat_probe, p_pos_probe = _read_world_mat3_and_pos(parent)
                        if (
                            p_mat_probe is None
                            or p_pos_probe is None
                            or max(abs(p_pos_probe[k] - parent_pos[k]) for k in range(3))
                            > 0.05
                            or _mat3_max_diff(p_mat_probe, parent_mat3) > 1e-3
                        ):
                            parent_still_static = False
                    if parent_still_static:
                        wp_vec = _mat3_mul_vec(parent_mat3, total_local[probe_i])
                        w_pred_probe = (
                            parent_pos[0] + wp_vec[0],
                            parent_pos[1] + wp_vec[1],
                            parent_pos[2] + wp_vec[2],
                        )
                        if max(abs(w_pred_probe[k] - w_probe[k]) for k in range(3)) <= 0.05:
                            probe_ok = True
            except Exception:
                probe_ok = False
            finally:
                if saved_time is not None:
                    try:
                        player.Goto(saved_time)
                        scene.Evaluate()
                    except Exception:
                        pass
            if not probe_ok:
                return False

    wx, wy, wz = [], [], []
    for t_ticks in target.grid_times:
        u_i = time_to_pos[t_ticks]
        w_vec = _mat3_mul_vec(parent_mat3, total_local[u_i])
        wx.append(parent_pos[0] + w_vec[0])
        wy.append(parent_pos[1] + w_vec[1])
        wz.append(parent_pos[2] + w_vec[2])
    target.set_world_space_data(
        {"x": wx, "y": wy, "z": wz},
        parent_inv_by_index=None,
        static_parent_inv=parent_inv,
    )
    return True


def _populate_world_space_for_targets(context, targets):
    """Populate world-space position samples & parent inverse matrices for targets.

    - Root models with zero pivots/offsets use the zero-cost identity fast path.
    - Models under a static parent hierarchy compute exact world positions and
      parent inverse matrices in O(N) without stepping the timeline.
    - Multi-layer stacks and constant-key ancestor hierarchies use fast FCurve
      composition with live verification.
    - Models under an animated parent hierarchy (e.g. LeftToeBase under LeftFoot)
      sample world transforms in one timeline pass and restore LocalTime cleanly.
    """
    if not targets:
        return
    scene = getattr(context, "scene", None)
    try:
        from ..motion_path.trajectory import (
            _has_multiple_unmuted_layers,
            _model_or_ancestor_has_active_constraint,
            _scene_has_active_hik_or_story,
        )

        multi_layer = _has_multiple_unmuted_layers(context)
        hik_or_story = _scene_has_active_hik_or_story(scene) if scene is not None else False
    except Exception:
        _model_or_ancestor_has_active_constraint = None
        multi_layer = False
        hik_or_story = False

    animated_targets = []

    for target in targets:
        model = target.model
        if model is None:
            continue
        parent = _model_parent(model, scene)
        chain = _ancestor_chain(model, scene)
        has_pivots = _has_non_zero_pivots(model)
        parent_animated = any(_model_has_animated_trs(p) for p in chain)
        has_constraint = (
            _model_or_ancestor_has_active_constraint(scene, model, chain)
            if (scene is not None and callable(_model_or_ancestor_has_active_constraint))
            else False
        )
        can_single_layer_static = (
            not multi_layer
            and not hik_or_story
            and not has_constraint
            and not parent_animated
            and not has_pivots
        )

        if can_single_layer_static and parent is None:
            # Verify whether model world pos already equals local pos (root fast path)
            _m, w_now = _read_world_mat3_and_pos(model)
            if w_now is None:
                continue
            l_now = _vec3_from_prop(model, "Translation")
            if (
                abs(w_now[0] - l_now[0]) <= 1e-4
                and abs(w_now[1] - l_now[1]) <= 1e-4
                and abs(w_now[2] - l_now[2]) <= 1e-4
            ):
                continue

        if can_single_layer_static:
            # Static parent (e.g. offset/rotated Ctrl:Reference): O(N) with 0 timeline steps
            if parent is not None:
                parent_mat3, _parent_pos = _read_world_mat3_and_pos(parent)
                if parent_mat3 is None:
                    continue
            else:
                parent_mat3 = IDENTITY_MAT3
            _m, w_now = _read_world_mat3_and_pos(model)
            if w_now is None:
                continue
            l_now = _vec3_from_prop(model, "Translation")
            mapped_now = _mat3_mul_vec(parent_mat3, l_now)
            offset = (
                w_now[0] - mapped_now[0],
                w_now[1] - mapped_now[1],
                w_now[2] - mapped_now[2],
            )
            parent_inv = _mat3_inverse(parent_mat3)
            wx, wy, wz = [], [], []
            lx_arr = target.local_grid_samples.get("x")
            ly_arr = target.local_grid_samples.get("y")
            lz_arr = target.local_grid_samples.get("z")
            for idx in range(len(target.grid_times)):
                l_vec = (
                    lx_arr[idx] if lx_arr is not None else l_now[0],
                    ly_arr[idx] if ly_arr is not None else l_now[1],
                    lz_arr[idx] if lz_arr is not None else l_now[2],
                )
                w_vec = _mat3_mul_vec(parent_mat3, l_vec)
                wx.append(offset[0] + w_vec[0])
                wy.append(offset[1] + w_vec[1])
                wz.append(offset[2] + w_vec[2])
            target.set_world_space_data(
                {"x": wx, "y": wy, "z": wz},
                parent_inv_by_index=None,
                static_parent_inv=parent_inv,
            )
            continue

        if _try_populate_contact_target_fast(context, target, parent, chain):
            continue

        # Animated parent or rotating pivots: needs timeline evaluation pass
        animated_targets.append((target, parent))

    if not animated_targets:
        return

    player = getattr(context, "player_control", None)
    system = getattr(context, "system", None)
    if player is None or scene is None:
        return

    union_times = set()
    for target, _parent in animated_targets:
        union_times.update(target.grid_times)
    sorted_times = sorted(union_times)
    if not sorted_times:
        return

    # Allocate storage per animated target
    sampled_world = {
        t: {"x": [0.0] * len(t.grid_times), "y": [0.0] * len(t.grid_times), "z": [0.0] * len(t.grid_times)}
        for t, _p in animated_targets
    }
    sampled_inv = {
        t: [IDENTITY_MAT3] * len(t.grid_times) for t, _p in animated_targets
    }

    try:
        from pyfbsdk import FBTime
    except Exception:
        FBTime = None

    saved_time = None
    try:
        if system is not None:
            saved_time = getattr(system, "LocalTime", None)
        for t_ticks in sorted_times:
            fb_t = FBTime(int(t_ticks)) if FBTime is not None else int(t_ticks)
            player.Goto(fb_t)
            scene.Evaluate()
            for target, parent in animated_targets:
                g_idx = target.grid_index_by_time.get(t_ticks)
                if g_idx is None:
                    continue
                _m, w_pos = _read_world_mat3_and_pos(target.model)
                if w_pos is None:
                    continue
                if parent is not None:
                    p_mat3, _p_pos = _read_world_mat3_and_pos(parent)
                    p_inv = (
                        _mat3_inverse(p_mat3)
                        if p_mat3 is not None
                        else IDENTITY_MAT3
                    )
                else:
                    p_inv = IDENTITY_MAT3
                sampled_world[target]["x"][g_idx] = w_pos[0]
                sampled_world[target]["y"][g_idx] = w_pos[1]
                sampled_world[target]["z"][g_idx] = w_pos[2]
                sampled_inv[target][g_idx] = p_inv
    finally:
        if saved_time is not None:
            try:
                player.Goto(saved_time)
                scene.Evaluate()
            except Exception:
                pass

    for target, _parent in animated_targets:
        target.set_world_space_data(
            sampled_world[target],
            parent_inv_by_index=sampled_inv[target],
            static_parent_inv=IDENTITY_MAT3,
        )


def capture_contact_targets(context):
    """Capture immutable Translation (+ optional Rotation) targets for selected models."""
    models = _discover_target_models(context)
    if not models:
        return ()

    layer = getattr(context, "animation_layer", None)
    is_override = _is_active_override_layer(context)
    targets = []

    for model in models:
        trans_prop = getattr(model, "Translation", None)
        rot_prop = getattr(model, "Rotation", None)
        translation_curves = _capture_vector_property(
            context,
            trans_prop,
            "translation",
            layer,
            is_override,
        )
        if not translation_curves:
            continue
        rotation_curves = _capture_vector_property(
            context,
            rot_prop,
            "rotation",
            layer,
            is_override,
        )
        range_start, range_end, scoped_sel = _resolve_model_time_range(
            context,
            translation_curves,
            rotation_curves,
        )
        if range_end <= range_start:
            continue
        target = ContactTargetModel(
            model,
            translation_curves,
            rotation_curves,
            range_start,
            range_end,
            scoped_to_selection=scoped_sel,
        )
        if len(target.grid_times) >= 2:
            targets.append(target)

    _populate_world_space_for_targets(context, targets)
    for target in targets:
        target.floor_y_offset = _resolve_character_floor_offset_y(
            context,
            target.model,
            target.grid_samples.get("y"),
        )
    return tuple(targets)


def _median_filter_3(values):
    count = len(values)
    if count <= 2:
        return list(values)
    out = [values[0]]
    for i in range(1, count - 1):
        a, b, c = values[i - 1], values[i], values[i + 1]
        if a <= b <= c or c <= b <= a:
            out.append(b)
        elif b <= a <= c or c <= a <= b:
            out.append(a)
        else:
            out.append(c)
    out.append(values[-1])
    return out


def _detect_runs_for_axes(
    grid_times,
    grid_samples,
    detect_axes,
    frame_ticks,
    sensitivity,
    min_frames,
):
    """Detect low-velocity contact intervals on ``detect_axes``."""
    count = len(grid_times)
    if count < 2:
        return ()
    available_axes = tuple(a for a in detect_axes if a in grid_samples)
    if not available_axes:
        return ()

    frame_ticks_f = max(1.0, float(frame_ticks))
    threshold = max(MIN_SENSITIVITY, float(sensitivity))
    min_span_frames = max(1.0, float(max(2, int(min_frames)) - 1))

    seg_count = count - 1
    seg_dt = []
    seg_speeds = []
    for i in range(seg_count):
        dt_frames = max(
            1e-4,
            float(grid_times[i + 1] - grid_times[i]) / frame_ticks_f,
        )
        seg_dt.append(dt_frames)
        sq_sum = 0.0
        for axis in available_axes:
            vals = grid_samples[axis]
            vel = (vals[i + 1] - vals[i]) / dt_frames
            sq_sum += vel * vel
        seg_speeds.append(math.sqrt(sq_sum))

    # Suppress isolated 1-frame mocap jitter spikes while keeping sharp lift-offs
    filtered = _median_filter_3(seg_speeds) if seg_count >= 5 else seg_speeds
    low = [
        (seg_speeds[i] <= threshold)
        or (filtered[i] <= threshold and seg_speeds[i] <= threshold * 1.5)
        for i in range(seg_count)
    ]

    # Bridge single-segment noise gaps inside a contact plateau
    if seg_count >= 3:
        bridged = list(low)
        for i in range(1, seg_count - 1):
            if (
                not low[i]
                and low[i - 1]
                and low[i + 1]
                and seg_dt[i] <= 1.5
                and seg_speeds[i] <= threshold * 1.5
            ):
                bridged[i] = True
        low = bridged

    zones = []
    i = 0
    y_samples = grid_samples.get("y")
    check_apex = ("y" in available_axes) and (y_samples is not None)
    apex_drop = max(0.25, threshold * 1.25)

    while i < seg_count:
        if not low[i]:
            i += 1
            continue
        start_seg = i
        while i < seg_count and low[i]:
            i += 1
        end_seg = i - 1

        idx_start = start_seg
        idx_end = end_seg + 1
        span_frames = (
            float(grid_times[idx_end] - grid_times[idx_start]) / frame_ticks_f
        )
        if span_frames + 1e-4 < min_span_frames:
            continue

        # Reject brief airborne swing apexes where Y rises to a peak and drops back
        if (
            check_apex
            and span_frames < APEX_MAX_SPAN_FRAMES
            and idx_start > 0
            and idx_end < count - 1
        ):
            before_idx = max(0, idx_start - 2)
            after_idx = min(count - 1, idx_end + 2)
            zone_min_y = min(y_samples[idx_start : idx_end + 1])
            if (
                y_samples[before_idx] < zone_min_y - apex_drop
                and y_samples[after_idx] < zone_min_y - apex_drop
            ):
                continue

        zones.append(
            ContactZone(
                grid_times[idx_start],
                grid_times[idx_end],
                available_axes,
            )
        )
    return tuple(zones)


def detect_contact_zones_for_target(
    target,
    active_axes,
    frame_ticks,
    sensitivity,
    detection_mode="auto",
    min_frames=3,
):
    """Return ``dict[axis -> tuple[ContactZone, ...]]`` for one target model."""
    active_ordered = tuple(a for a in AXIS_ORDER if a in active_axes)
    if not active_ordered:
        return {}

    mode = str(detection_mode or "auto").strip().lower()
    if mode not in DETECTION_MODES:
        mode = "auto"

    if mode == "3d":
        shared_zones = _detect_runs_for_axes(
            target.grid_times,
            target.grid_samples,
            AXIS_ORDER,
            frame_ticks,
            sensitivity,
            min_frames,
        )
        return {axis: shared_zones for axis in active_ordered}

    if mode == "per_axis":
        return {
            axis: _detect_runs_for_axes(
                target.grid_times,
                target.grid_samples,
                (axis,),
                frame_ticks,
                sensitivity,
                min_frames,
            )
            for axis in active_ordered
        }

    # "auto": detect using Euclidean speed over the active axes set
    shared_zones = _detect_runs_for_axes(
        target.grid_times,
        target.grid_samples,
        active_ordered,
        frame_ticks,
        sensitivity,
        min_frames,
    )
    return {axis: shared_zones for axis in active_ordered}


def _zone_target_value(
    values,
    channel_kind,
    axis,
    y_target="floor_zero",
    floor_y=0.0,
    xz_target="zone_median",
):
    if not values:
        return 0.0
    if channel_kind == "translation" and axis == "y":
        mode = str(y_target or "floor_zero").lower()
        if mode == "floor_zero":
            return float(floor_y)
        if mode == "zone_min":
            return min(values)
        if mode == "first_key":
            return float(values[0])
        return _median(values)

    mode = str(xz_target or "zone_median").lower()
    if mode == "zone_mean":
        return _mean(values)
    if mode == "first_key":
        return float(values[0])
    return _median(values)


class ContactLockMutationService(object):
    """Lossless key-value + inner-tangent mutation for Contact Lock."""

    def __init__(self, targets, frame_ticks):
        self.targets = tuple(targets)
        self.frame_ticks = max(1, int(frame_ticks))
        self._dirty_indices_by_curve = {}
        self._zone_indices_by_curve = {}
        self._dirty = False
        self.last_zones_by_target = {}
        self.last_affected_keys = 0
        self.last_zone_count = 0

    @staticmethod
    def _set_value(curve, index, value):
        try:
            curve.KeySetValue(index, float(value))
            return
        except Exception:
            pass
        curve.Keys[index].Value = float(value)

    @staticmethod
    def _restore_selection(captured, indices):
        curve = captured.curve
        for idx in indices:
            expected = captured.keys[idx].original_selected
            try:
                if bool(curve.Keys[idx].Selected) == expected:
                    continue
            except Exception:
                pass
            try:
                curve.Keys[idx].Selected = expected
                continue
            except Exception:
                pass
            try:
                curve.KeySetSelected(idx, expected)
            except Exception:
                pass

    @staticmethod
    def _restore_key_tangent(captured, idx, tangent_mode_enum):
        tangent = captured.tangents.get(idx)
        if tangent is None or tangent_mode_enum is None:
            return
        curve = captured.curve
        try:
            curve.KeySetTangentMode(idx, tangent_mode_enum.kFBTangentModeBreak)
            curve.KeySetTangentBreak(idx, True)
            curve.KeySetLeftDerivative(idx, tangent.original_left_derivative)
            curve.KeySetRightDerivative(idx, tangent.original_right_derivative)
            for setter_name, value in tangent.optional_attributes.values():
                try:
                    getattr(curve, setter_name)(idx, value)
                except Exception:
                    pass
            if idx < len(captured.original_weight_modes):
                w_mode = captured.original_weight_modes[idx]
                if w_mode is not None:
                    try:
                        curve.KeySetTangentWeightMode(idx, w_mode)
                    except Exception:
                        pass
            if idx < len(captured.original_curve_tcb):
                for setter_name, value in zip(
                    (
                        "KeySetTCBTension",
                        "KeySetTCBContinuity",
                        "KeySetTCBBias",
                    ),
                    captured.original_curve_tcb[idx],
                ):
                    if value is not None:
                        try:
                            getattr(curve, setter_name)(idx, value)
                        except Exception:
                            pass
            curve.KeySetTangentBreak(idx, tangent.original_tangent_break)
            curve.KeySetTangentMode(idx, tangent.original_tangent_mode)
            tangent.current_left_derivative = tangent.original_left_derivative
            tangent.current_right_derivative = tangent.original_right_derivative
        except Exception:
            pass

    @staticmethod
    def _flatten_key_tangent(
        captured,
        idx,
        flatten_left,
        flatten_right,
        amount,
        tangent_mode_enum,
    ):
        tangent = captured.tangents.get(idx)
        if tangent is None or tangent_mode_enum is None:
            return
        if not flatten_left and not flatten_right:
            return
        curve = captured.curve
        remaining = 1.0 - float(amount)
        target_left = (
            tangent.original_left_derivative * remaining
            if flatten_left
            else tangent.original_left_derivative
        )
        target_right = (
            tangent.original_right_derivative * remaining
            if flatten_right
            else tangent.original_right_derivative
        )
        if abs(target_left) <= EPSILON:
            target_left = 0.0
        if abs(target_right) <= EPSILON:
            target_right = 0.0

        needs_break = bool(tangent.original_tangent_break) or (
            abs(target_left - target_right) > EPSILON
        )
        mode = (
            tangent_mode_enum.kFBTangentModeBreak
            if needs_break
            else tangent_mode_enum.kFBTangentModeUser
        )
        try:
            curve.KeySetTangentMode(idx, mode)
            curve.KeySetTangentBreak(idx, needs_break)
            curve.KeySetLeftDerivative(idx, target_left)
            curve.KeySetRightDerivative(idx, target_right)
            tangent.current_left_derivative = target_left
            tangent.current_right_derivative = target_right
        except Exception:
            pass

    def _compute_curve_edits(
        self,
        captured,
        zones,
        range_start,
        range_end,
        strength,
        y_target,
        floor_y,
        xz_target,
        edge_feather_frames,
    ):
        """Return ``(value_map, inner_tangent_map, zone_key_set)`` for one captured curve."""
        if not zones or strength <= EPSILON:
            return {}, {}, set()

        value_map = {}
        inner_tangent_map = {}
        zone_key_set = set()
        zone_records = []

        for zone in zones:
            indices = captured.key_indices_in_range(
                zone.start_ticks,
                zone.end_ticks,
            )
            if not indices:
                continue
            orig_vals = [captured.values[idx] for idx in indices]
            target_val = _zone_target_value(
                orig_vals,
                captured.channel_kind,
                captured.axis,
                y_target=y_target,
                floor_y=floor_y,
                xz_target=xz_target,
            )
            idx_set = set(indices)
            zone_key_set.update(idx_set)
            for idx in indices:
                orig = captured.values[idx]
                value_map[idx] = orig + strength * (target_val - orig)
                inner_tangent_map[idx] = (
                    (idx - 1) in idx_set,
                    (idx + 1) in idx_set,
                )
            zone_records.append((zone, indices, target_val))

        feather_frames = max(0, int(edge_feather_frames))
        if feather_frames > 0 and zone_records:
            feather_ticks = feather_frames * self.frame_ticks
            denom = float(feather_ticks + self.frame_ticks)
            feather_accum = {}
            for zone, indices, target_val in zone_records:
                first_idx = indices[0]
                last_idx = indices[-1]
                left_delta = strength * (target_val - captured.values[first_idx])
                right_delta = strength * (target_val - captured.values[last_idx])

                # Left wing outside zone
                if abs(left_delta) > EPSILON:
                    k = first_idx - 1
                    while k >= 0:
                        t_k = captured.times[k]
                        if t_k < range_start:
                            break
                        dist = zone.start_ticks - t_k
                        if dist > feather_ticks:
                            break
                        if k not in zone_key_set and dist > 0:
                            w = _cosine_falloff(float(dist) / denom)
                            num, wsum = feather_accum.get(k, (0.0, 0.0))
                            feather_accum[k] = (num + w * left_delta, wsum + w)
                        k -= 1

                # Right wing outside zone
                if abs(right_delta) > EPSILON:
                    k = last_idx + 1
                    key_total = len(captured.keys)
                    while k < key_total:
                        t_k = captured.times[k]
                        if t_k > range_end:
                            break
                        dist = t_k - zone.end_ticks
                        if dist > feather_ticks:
                            break
                        if k not in zone_key_set and dist > 0:
                            w = _cosine_falloff(float(dist) / denom)
                            num, wsum = feather_accum.get(k, (0.0, 0.0))
                            feather_accum[k] = (num + w * right_delta, wsum + w)
                        k += 1

            for idx, (weighted_delta, weight_sum) in feather_accum.items():
                if idx in zone_key_set:
                    continue
                # Clamp combined weight to 1.0 when two adjacent zones overlap
                if weight_sum > 1.0:
                    delta = weighted_delta / weight_sum
                else:
                    delta = weighted_delta
                value_map[idx] = captured.values[idx] + delta

        return value_map, inner_tangent_map, zone_key_set

    def _compute_world_translation_edits(
        self,
        target,
        per_axis_zones,
        active_axes,
        strength,
        y_target,
        floor_y,
        xz_target,
        edge_feather_frames,
    ):
        """Compute world-space translation stabilization mapped back into local curves.

        Returns ``(value_maps, tangent_maps, zone_index_sets)`` keyed by local axis
        ``'x' | 'y' | 'z'``.  When a model has an offset or rotated parent (e.g.
        ``LeftToeBase`` under ``LeftFoot``), ``Floor Y`` acts on true Global World Y
        and maps the exact displacement back through ``A_parent(t)^-1``.
        """
        value_maps = {axis: {} for axis in target.translation_curves}
        tangent_maps = {axis: {} for axis in target.translation_curves}
        zone_index_sets = {axis: set() for axis in target.translation_curves}
        if strength <= EPSILON or not target.grid_times:
            return value_maps, tangent_maps, zone_index_sets

        grid_times = target.grid_times
        grid_count = len(grid_times)
        feather_frames = max(0, int(edge_feather_frames))
        feather_ticks = feather_frames * self.frame_ticks
        feather_denom = float(feather_ticks + self.frame_ticks)

        # World-space displacement per grid index: [dx, dy, dz]
        world_deltas = {}
        world_zone_axes = {}  # grid_idx -> set of active world axis names in zone

        for axis in AXIS_ORDER:
            if axis not in active_axes:
                continue
            zones = per_axis_zones.get(axis, ())
            world_vals = target.grid_samples.get(axis)
            if not zones or world_vals is None:
                continue
            a_idx = AXIS_INDEX[axis]
            axis_zone_gidxs = set()
            zone_records = []

            for zone in zones:
                lo = bisect.bisect_left(grid_times, int(zone.start_ticks))
                hi = bisect.bisect_right(grid_times, int(zone.end_ticks))
                g_indices = tuple(range(lo, hi))
                if not g_indices:
                    continue
                orig_vals = [world_vals[g] for g in g_indices]
                effective_floor_y = (
                    float(floor_y) + float(getattr(target, "floor_y_offset", 0.0))
                )
                target_val = _zone_target_value(
                    orig_vals,
                    "translation",
                    axis,
                    y_target=y_target,
                    floor_y=effective_floor_y,
                    xz_target=xz_target,
                )
                axis_zone_gidxs.update(g_indices)
                for g in g_indices:
                    delta = strength * (target_val - world_vals[g])
                    vec = world_deltas.get(g)
                    if vec is None:
                        vec = [0.0, 0.0, 0.0]
                        world_deltas[g] = vec
                    vec[a_idx] = delta
                    world_zone_axes.setdefault(g, set()).add(axis)
                zone_records.append((zone, g_indices, target_val))

            if feather_frames > 0 and zone_records:
                feather_accum = {}
                for zone, g_indices, target_val in zone_records:
                    first_g = g_indices[0]
                    last_g = g_indices[-1]
                    left_delta = strength * (target_val - world_vals[first_g])
                    right_delta = strength * (target_val - world_vals[last_g])

                    if abs(left_delta) > EPSILON:
                        g = first_g - 1
                        while g >= 0:
                            dist = zone.start_ticks - grid_times[g]
                            if dist > feather_ticks:
                                break
                            if g not in axis_zone_gidxs and dist > 0:
                                w = _cosine_falloff(float(dist) / feather_denom)
                                num, wsum = feather_accum.get(g, (0.0, 0.0))
                                feather_accum[g] = (
                                    num + w * left_delta,
                                    wsum + w,
                                )
                            g -= 1

                    if abs(right_delta) > EPSILON:
                        g = last_g + 1
                        while g < grid_count:
                            dist = grid_times[g] - zone.end_ticks
                            if dist > feather_ticks:
                                break
                            if g not in axis_zone_gidxs and dist > 0:
                                w = _cosine_falloff(float(dist) / feather_denom)
                                num, wsum = feather_accum.get(g, (0.0, 0.0))
                                feather_accum[g] = (
                                    num + w * right_delta,
                                    wsum + w,
                                )
                            g += 1

                for g, (w_delta, w_sum) in feather_accum.items():
                    if g in axis_zone_gidxs:
                        continue
                    delta = (w_delta / w_sum) if w_sum > 1.0 else w_delta
                    vec = world_deltas.get(g)
                    if vec is None:
                        vec = [0.0, 0.0, 0.0]
                        world_deltas[g] = vec
                    vec[a_idx] = delta

        # Build quick tick->key_index lookup for each local translation curve
        key_index_maps = {
            axis: {t: idx for idx, t in enumerate(cap.times)}
            for axis, cap in target.translation_curves.items()
        }

        all_touched_g = sorted(set(world_deltas.keys()) | set(world_zone_axes.keys()))
        for g in all_touched_g:
            t_ticks = grid_times[g]
            dW = world_deltas.get(g, (0.0, 0.0, 0.0))
            inv_mat = target.parent_inv_at_index(g)
            dL = _mat3_mul_vec(inv_mat, dW)
            z_axes = world_zone_axes.get(g, ())

            for local_axis, cap in target.translation_curves.items():
                key_idx = key_index_maps[local_axis].get(t_ticks)
                if key_idx is None:
                    continue
                c_idx = AXIS_INDEX[local_axis]
                in_zone_for_local = any(
                    abs(inv_mat[c_idx][AXIS_INDEX[wa]]) > 1e-4
                    for wa in z_axes
                )
                if in_zone_for_local:
                    zone_index_sets[local_axis].add(key_idx)
                    value_maps[local_axis][key_idx] = (
                        cap.values[key_idx] + dL[c_idx]
                    )
                elif abs(dL[c_idx]) > EPSILON:
                    value_maps[local_axis][key_idx] = (
                        cap.values[key_idx] + dL[c_idx]
                    )

        # Flatten inner cubic tangents on contiguous zone runs whose local result is flat
        for local_axis, z_set in zone_index_sets.items():
            if not z_set:
                continue
            v_map = value_maps[local_axis]
            ordered = sorted(z_set)
            run_start = 0
            while run_start < len(ordered):
                run_end = run_start
                while (
                    run_end + 1 < len(ordered)
                    and ordered[run_end + 1] == ordered[run_end] + 1
                ):
                    run_end += 1
                run = ordered[run_start : run_end + 1]
                run_vals = [v_map[i] for i in run]
                if len(run) >= 2 and (max(run_vals) - min(run_vals)) <= 1e-3:
                    run_set = set(run)
                    for idx in run:
                        tangent_maps[local_axis][idx] = (
                            (idx - 1) in run_set,
                            (idx + 1) in run_set,
                        )
                run_start = run_end + 1

        return value_maps, tangent_maps, zone_index_sets

    def _apply_curve_edits(
        self,
        captured,
        new_values,
        new_tangents,
        zone_indices,
        strength,
        tangent_mode_enum,
    ):
        prev_dirty = self._dirty_indices_by_curve.get(captured, set())
        new_dirty = set(new_values.keys())
        to_restore = prev_dirty - new_dirty
        if zone_indices:
            self._zone_indices_by_curve[captured] = set(zone_indices)
        else:
            self._zone_indices_by_curve.pop(captured, None)

        if not new_dirty and not to_restore:
            return False, 0

        curve = captured.curve
        token = _begin_curve_edit(curve)
        changed = False
        try:
            for idx in sorted(to_restore):
                snap = captured.keys[idx]
                self._set_value(curve, idx, snap.original_value)
                snap.current_value = snap.original_value
                if captured.cubic_flags.get(idx, False):
                    self._restore_key_tangent(
                        captured,
                        idx,
                        tangent_mode_enum,
                    )
                changed = True

            for idx, val in sorted(new_values.items()):
                snap = captured.keys[idx]
                self._set_value(curve, idx, val)
                snap.current_value = float(val)
                if captured.cubic_flags.get(idx, False):
                    sides = new_tangents.get(idx)
                    if sides is not None:
                        self._flatten_key_tangent(
                            captured,
                            idx,
                            sides[0],
                            sides[1],
                            strength,
                            tangent_mode_enum,
                        )
                    elif idx in prev_dirty:
                        self._restore_key_tangent(
                            captured,
                            idx,
                            tangent_mode_enum,
                        )
                changed = True
        finally:
            _end_curve_edit(curve, token)
            self._restore_selection(captured, prev_dirty | new_dirty)

        if new_dirty:
            self._dirty_indices_by_curve[captured] = new_dirty
        else:
            self._dirty_indices_by_curve.pop(captured, None)
        return changed, len(zone_indices)

    def detect(
        self,
        active_axes,
        sensitivity,
        detection_mode="auto",
        min_frames=3,
    ):
        """Recompute zones for all targets without mutating curves."""
        zones_by_target = {}
        unique_spans = set()
        for target in self.targets:
            per_axis = detect_contact_zones_for_target(
                target,
                active_axes=active_axes,
                frame_ticks=self.frame_ticks,
                sensitivity=sensitivity,
                detection_mode=detection_mode,
                min_frames=min_frames,
            )
            zones_by_target[target] = per_axis
            for zones in per_axis.values():
                for z in zones:
                    unique_spans.add((id(target), z.start_ticks, z.end_ticks))
        self.last_zones_by_target = zones_by_target
        self.last_zone_count = len(unique_spans)
        return zones_by_target

    def apply(
        self,
        strength,
        active_axes,
        sensitivity,
        y_target="floor_zero",
        floor_y=0.0,
        xz_target="zone_median",
        detection_mode="auto",
        min_frames=3,
        edge_feather_frames=2,
        include_rotation=False,
    ):
        """Apply stabilization across active axes and restore inactive/exited keys."""
        strength = clamp(strength, 0.0, 1.0)
        zones_by_target = self.detect(
            active_axes=active_axes,
            sensitivity=sensitivity,
            detection_mode=detection_mode,
            min_frames=min_frames,
        )

        if strength <= EPSILON:
            self._zone_indices_by_curve.clear()
            self.last_affected_keys = self._count_zone_keys(
                zones_by_target,
                include_rotation=include_rotation,
            )
            if not self._dirty:
                return False
            return self.restore()

        tangent_mode_enum = _tangent_mode_enums()
        any_changed = False
        affected_keys = 0

        for target in self.targets:
            per_axis_zones = zones_by_target.get(target) or {}

            # 1. World-space Translation curves mapped into parent-local curves
            t_values, t_tangents, t_zone_sets = (
                self._compute_world_translation_edits(
                    target,
                    per_axis_zones,
                    active_axes=active_axes,
                    strength=strength,
                    y_target=y_target,
                    floor_y=floor_y,
                    xz_target=xz_target,
                    edge_feather_frames=edge_feather_frames,
                )
            )
            for axis in AXIS_ORDER:
                captured = target.translation_curves.get(axis)
                if captured is None:
                    continue
                changed, z_count = self._apply_curve_edits(
                    captured,
                    t_values.get(axis, {}),
                    t_tangents.get(axis, {}),
                    t_zone_sets.get(axis, set()),
                    strength,
                    tangent_mode_enum,
                )
                any_changed = any_changed or changed
                affected_keys += z_count

            # 2. Optional Rotation curves inside detected contact zones
            for axis in AXIS_ORDER:
                captured = target.rotation_curves.get(axis)
                if captured is None:
                    continue
                if not include_rotation or axis not in active_axes:
                    zones = ()
                else:
                    zones = per_axis_zones.get(axis, ())
                    if not zones and per_axis_zones:
                        merged = []
                        seen_spans = set()
                        for z_list in per_axis_zones.values():
                            for z in z_list:
                                span = (z.start_ticks, z.end_ticks)
                                if span not in seen_spans:
                                    seen_spans.add(span)
                                    merged.append(z)
                        zones = tuple(
                            sorted(merged, key=lambda z: z.start_ticks)
                        )
                new_values, new_tangents, z_set = self._compute_curve_edits(
                    captured,
                    zones,
                    target.range_start,
                    target.range_end,
                    strength,
                    y_target=y_target,
                    floor_y=floor_y,
                    xz_target=xz_target,
                    edge_feather_frames=edge_feather_frames,
                )
                changed, z_count = self._apply_curve_edits(
                    captured,
                    new_values,
                    new_tangents,
                    z_set,
                    strength,
                    tangent_mode_enum,
                )
                any_changed = any_changed or changed
                affected_keys += z_count

        self.last_affected_keys = affected_keys
        self._dirty = bool(self._dirty_indices_by_curve)
        return any_changed

    def select_flattened_keys(self):
        """Select strictly the flattened zone keys (excluding edge-feathered neighbors)."""
        if not self._zone_indices_by_curve:
            return False
        for target in self.targets:
            for captured in target.all_captured_curves():
                zone_set = self._zone_indices_by_curve.get(captured, set())
                curve = captured.curve
                token = _begin_curve_edit(curve)
                try:
                    for idx in range(len(captured.keys)):
                        desired = idx in zone_set
                        try:
                            curve.Keys[idx].Selected = desired
                            continue
                        except Exception:
                            pass
                        try:
                            curve.KeySetSelected(idx, desired)
                        except Exception:
                            pass
                finally:
                    _end_curve_edit(curve, token)
        return True

    def _count_zone_keys(self, zones_by_target, include_rotation=False):
        total = 0
        for target, per_axis in zones_by_target.items():
            for axis, zones in per_axis.items():
                cap = target.translation_curves.get(axis)
                if cap is not None:
                    seen = set()
                    for z in zones:
                        seen.update(
                            cap.key_indices_in_range(z.start_ticks, z.end_ticks)
                        )
                    total += len(seen)
                if include_rotation:
                    rcap = target.rotation_curves.get(axis)
                    if rcap is not None:
                        seen = set()
                        for z in zones:
                            seen.update(
                                rcap.key_indices_in_range(
                                    z.start_ticks,
                                    z.end_ticks,
                                )
                            )
                        total += len(seen)
        return total

    def active_zone_time_spans(self):
        """Return deduplicated ``((start_ticks, end_ticks), ...)`` for overlay."""
        spans = set()
        for per_axis in self.last_zones_by_target.values():
            for zones in per_axis.values():
                for zone in zones:
                    spans.add((zone.start_ticks, zone.end_ticks))
        return tuple(sorted(spans))

    def active_zone_points(self, active_axes, include_rotation=False):
        """Return ``((time_ticks, current_value), ...)`` for detected zone keys."""
        points = []
        for target, per_axis in self.last_zones_by_target.items():
            for axis in AXIS_ORDER:
                if axis not in active_axes:
                    continue
                zones = per_axis.get(axis, ())
                if not zones:
                    continue
                curves = []
                if axis in target.translation_curves:
                    curves.append(target.translation_curves[axis])
                if include_rotation and axis in target.rotation_curves:
                    curves.append(target.rotation_curves[axis])
                for cap in curves:
                    seen = set()
                    for zone in zones:
                        for idx in cap.key_indices_in_range(
                            zone.start_ticks,
                            zone.end_ticks,
                        ):
                            if idx not in seen:
                                seen.add(idx)
                                snap = cap.keys[idx]
                                points.append((snap.time_ticks, snap.current_value))
        return tuple(points)

    def restore(self):
        """Losslessly restore every modified curve, tangent, and selection state."""
        if not self._dirty_indices_by_curve:
            self._dirty = False
            return False

        tangent_mode_enum = _tangent_mode_enums()
        for captured, dirty_indices in list(self._dirty_indices_by_curve.items()):
            if not dirty_indices:
                continue
            curve = captured.curve
            token = _begin_curve_edit(curve)
            try:
                for idx in sorted(dirty_indices):
                    snap = captured.keys[idx]
                    self._set_value(curve, idx, snap.original_value)
                    snap.current_value = snap.original_value
                    if captured.cubic_flags.get(idx, False):
                        self._restore_key_tangent(
                            captured,
                            idx,
                            tangent_mode_enum,
                        )
            finally:
                _end_curve_edit(curve, token)
                self._restore_selection(captured, dirty_indices)

        self._dirty_indices_by_curve.clear()
        self._zone_indices_by_curve.clear()
        self._dirty = False
        return True
