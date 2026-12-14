"""Interactive 2D Virtual Warp Curve controller for MotionBuilder FCurves.

Projects a lightweight, overshoot-free virtual control spline directly over
MotionBuilder's native FCurve canvas.  Users can auto-seed extrema, add/remove
control points without popping, and drag handles in both Value (Y) and Time (X)
to deform dense animation curves live with zero key reducing.

Supports hybrid commit:
- **Direct mode** (default ``Enter``): commits the live deformation in one
  balanced MotionBuilder undo transaction.
- **Additive Layer mode** (``Shift+Enter`` or toolbar setting): restores the
  original base curve untouched and writes the warp delta onto a native
  ``Additive`` animation layer.
"""

from __future__ import absolute_import

import math
import time

from .discovery import displayed_curve_records, find_visible_fcurve_surface
from .snapshots import _key_selected, _key_value
from .view_transform import FCurveViewTransform
from .warp_math import (
    EPSILON,
    SUPPORTED_INTERPOLATIONS,
    WarpControlNode,
    build_warp_evaluators,
    clamp_node_time_target,
    compute_visual_backbone,
    compute_warped_keys,
    evaluate_polyline,
    insert_node_preserving_shape,
    sample_virtual_curve,
    seed_extrema_nodes,
    seed_uniform_nodes,
)


NODE_HIT_RADIUS_PX = 12.0
CURVE_HIT_RADIUS_PX = 14.0
DOUBLE_CLICK_INTERVAL_S = 0.35
DOUBLE_CLICK_DISTANCE_PX = 8.0
MIN_UPDATE_INTERVAL_S = 0.016
DEFAULT_TICKS_PER_SECOND = 46186158000.0

CHANNEL_COLORS = {
    "x": (255, 118, 118),
    "y": (106, 232, 142),
    "z": (102, 194, 255),
}
DEFAULT_CHANNEL_COLOR = (88, 224, 245)

_ACTIVE_WARP = None


def _valid_widget(widget):
    if widget is None:
        return False
    try:
        try:
            from shiboken6 import isValid
        except ImportError:
            from shiboken2 import isValid
        return bool(isValid(widget))
    except Exception:
        try:
            widget.rect()
            return True
        except Exception:
            return False


def _widget_global_rect(widget):
    rect = widget.rect()
    top_left = widget.mapToGlobal(rect.topLeft())
    return (
        int(top_left.x()),
        int(top_left.y()),
        int(rect.width()),
        int(rect.height()),
    )


def _local_cursor_in_rect(global_cursor, rect):
    gx, gy, _w, _h = rect
    return float(global_cursor[0]) - float(gx), float(global_cursor[1]) - float(gy)


def _ticks_per_second(context):
    try:
        from pyfbsdk import FBTime

        return float(FBTime(0, 0, 1, 0).Get())
    except Exception:
        pass
    try:
        fps = float(context.player_control.GetTransportFpsValue())
        if fps > 0:
            return DEFAULT_TICKS_PER_SECOND
    except Exception:
        pass
    return DEFAULT_TICKS_PER_SECOND


def _frame_ticks(context):
    try:
        from pyfbsdk import FBTime

        mode = context.player_control.GetTransportFps()
        return max(1, abs(int(FBTime(0, 0, 0, 1, 0, mode).Get())))
    except Exception:
        return int(round(DEFAULT_TICKS_PER_SECOND / 30.0))


def _key_time_ticks(curve, index):
    try:
        return int(curve.KeyGetTime(index).Get())
    except Exception:
        pass
    try:
        return int(curve.Keys[index].Time.Get())
    except Exception:
        return 0


def _key_derivative(curve, index, side):
    attr_name = "LeftDerivative" if side == "left" else "RightDerivative"
    getter_name = (
        "KeyGetLeftDerivative" if side == "left" else "KeyGetRightDerivative"
    )
    try:
        getter = getattr(curve, getter_name, None)
        if callable(getter):
            return float(getter(index))
    except Exception:
        pass
    try:
        return float(getattr(curve.Keys[index], attr_name, 0.0))
    except Exception:
        return 0.0


def _key_interpolation(curve, index):
    try:
        getter = getattr(curve, "KeyGetInterpolation", None)
        if callable(getter):
            return getter(index)
    except Exception:
        pass
    try:
        return getattr(curve.Keys[index], "Interpolation", None)
    except Exception:
        return None


def _key_tangent_mode(curve, index):
    try:
        getter = getattr(curve, "KeyGetTangentMode", None)
        if callable(getter):
            return getter(index)
    except Exception:
        pass
    try:
        return getattr(curve.Keys[index], "TangentMode", None)
    except Exception:
        return None


def _key_tangent_break(curve, index):
    try:
        getter = getattr(curve, "KeyGetTangentBreak", None)
        if callable(getter):
            return bool(getter(index))
    except Exception:
        pass
    try:
        return bool(getattr(curve.Keys[index], "TangentBreak", False))
    except Exception:
        return False


def _is_constant_interpolation(interp):
    if interp is None:
        return False
    try:
        from pyfbsdk import FBInterpolation

        if interp == FBInterpolation.kFBInterpolationConstant:
            return True
    except Exception:
        pass
    return "constant" in str(interp).lower()


def _is_auto_tangent(tangent_mode):
    if tangent_mode is None:
        return False
    try:
        from pyfbsdk import FBTangentMode

        if tangent_mode == FBTangentMode.kFBTangentModeAuto:
            return True
    except Exception:
        pass
    return "auto" in str(tangent_mode).lower()


def _begin_curve_edit(curve):
    try:
        curve.EditBegin()
        return "edit"
    except Exception:
        try:
            curve.KeyModifyBegin()
            return "modify"
        except Exception:
            return None


def _end_curve_edit(curve, token):
    if token == "edit":
        try:
            curve.EditEnd()
        except Exception:
            pass
    elif token == "modify":
        try:
            curve.KeyModifyEnd()
        except Exception:
            pass


def _channel_label_and_color(record):
    prop_name = str(getattr(record.property, "Name", "") or "Curve")
    node_name = str(getattr(record.node, "Name", "") or "")
    axis = node_name.strip().lower()
    if axis in CHANNEL_COLORS:
        return "%s.%s" % (prop_name, axis.upper()), CHANNEL_COLORS[axis]
    if node_name and node_name.lower() != prop_name.lower():
        return "%s.%s" % (prop_name, node_name), DEFAULT_CHANNEL_COLOR
    return prop_name, DEFAULT_CHANNEL_COLOR


class _KeySnapshot(object):
    """Immutable original state + live tracked time for one FCurve key."""

    __slots__ = (
        "index",
        "orig_time",
        "orig_value",
        "orig_ld",
        "orig_rd",
        "orig_interp",
        "orig_tangent_mode",
        "orig_tangent_break",
        "orig_selected",
        "is_constant",
        "is_auto",
        "current_time",
        "current_value",
    )

    def __init__(
        self,
        index,
        orig_time,
        orig_value,
        orig_ld,
        orig_rd,
        orig_interp,
        orig_tangent_mode,
        orig_tangent_break,
        orig_selected,
    ):
        self.index = int(index)
        self.orig_time = int(orig_time)
        self.orig_value = float(orig_value)
        self.orig_ld = float(orig_ld)
        self.orig_rd = float(orig_rd)
        self.orig_interp = orig_interp
        self.orig_tangent_mode = orig_tangent_mode
        self.orig_tangent_break = bool(orig_tangent_break)
        self.orig_selected = bool(orig_selected)
        self.is_constant = _is_constant_interpolation(orig_interp)
        self.is_auto = _is_auto_tangent(orig_tangent_mode)
        self.current_time = int(orig_time)
        self.current_value = float(orig_value)


class WarpCurveChannel(object):
    """Per-FCurve warp state: immutable key snapshot, backbone, and nodes."""

    def __init__(
        self,
        record,
        all_keys,
        active_indices,
        subrange,
        nodes,
        backbone,
        label,
        color,
    ):
        self.record = record
        self.curve = record.curve
        self.all_keys = tuple(all_keys)
        self.active_indices = tuple(active_indices)
        self.subrange = bool(subrange)
        self.nodes = list(nodes)
        self.backbone = tuple(backbone)
        self.label = str(label)
        self.color = tuple(color)

        self.active_keys = tuple(self.all_keys[i] for i in self.active_indices)
        self._base_tuples = tuple(
            (
                item.orig_time,
                item.orig_value,
                item.orig_ld,
                item.orig_rd,
                item.is_constant,
            )
            for item in self.active_keys
        )
        first_idx = self.active_indices[0]
        last_idx = self.active_indices[-1]
        self.min_bound_tick = (
            self.all_keys[first_idx - 1].orig_time + 1
            if first_idx > 0
            else None
        )
        self.max_bound_tick = (
            self.all_keys[last_idx + 1].orig_time - 1
            if last_idx < (len(self.all_keys) - 1)
            else None
        )
        self.has_left_outside = first_idx > 0
        self.has_right_outside = last_idx < (len(self.all_keys) - 1)

    def has_deformation(self):
        return any(
            abs(node.delta_value) > EPSILON or node.delta_time != 0
            for node in self.nodes
        )

    def has_time_warp(self):
        return any(node.delta_time != 0 for node in self.nodes)

    def reset_nodes(self):
        for node in self.nodes:
            node.delta_value = 0.0
            node.time_ticks = node.initial_time

    def compute_targets(self, mode, ticks_per_second):
        return compute_warped_keys(
            self._base_tuples,
            self.nodes,
            mode=mode,
            ticks_per_second=ticks_per_second,
            clamp_left_delta_slope=self.has_left_outside,
            clamp_right_delta_slope=self.has_right_outside,
            min_tick=self.min_bound_tick,
            max_tick=self.max_bound_tick,
        )


def _apply_targets_to_curve(channel, targets, restoring=False):
    """Write ``(time, value, ld, rd)`` targets with collision-safe ordering.

    Proof of index invariance:
    Because both ``current_time`` and ``target_time`` are strictly increasing,
    processing all left-moving keys in ascending order and all right-moving keys
    in descending order guarantees no key ever crosses a neighbor, keeping
    curve indices stable for the entire batched edit.
    """
    curve = channel.curve
    active_keys = channel.active_keys
    if len(active_keys) != len(targets):
        return False

    try:
        from pyfbsdk import FBTime
    except Exception:
        FBTime = None

    any_changed = False
    for pos, snap in enumerate(active_keys):
        new_t, new_v, _ld, _rd = targets[pos]
        if (
            int(new_t) != int(snap.current_time)
            or abs(float(new_v) - float(snap.current_value)) > 1e-7
            or restoring
        ):
            any_changed = True
            break
    if not any_changed:
        return False

    left_moves = []
    right_moves = []
    for pos, snap in enumerate(active_keys):
        new_t = int(targets[pos][0])
        if new_t < snap.current_time:
            left_moves.append(pos)
        elif new_t > snap.current_time:
            right_moves.append(pos)
    right_moves.reverse()

    token = _begin_curve_edit(curve)
    try:
        # 1. Partition-safe retiming (indices never cross or reorder)
        for pos in left_moves + right_moves:
            snap = active_keys[pos]
            idx = snap.index
            new_t = int(targets[pos][0])
            t_obj = FBTime(new_t) if FBTime is not None else new_t
            try:
                curve.KeySetTime(idx, t_obj)
            except Exception:
                curve.Keys[idx].Time = t_obj
            snap.current_time = new_t

        # 2. Values and analytical derivatives
        for pos, snap in enumerate(active_keys):
            idx = snap.index
            _new_t, new_v, new_ld, new_rd = targets[pos]
            try:
                curve.KeySetValue(idx, float(new_v))
            except Exception:
                curve.Keys[idx].Value = float(new_v)
            snap.current_value = float(new_v)

            if restoring:
                if snap.orig_tangent_mode is not None:
                    try:
                        curve.KeySetTangentMode(idx, snap.orig_tangent_mode)
                    except Exception:
                        try:
                            curve.Keys[idx].TangentMode = snap.orig_tangent_mode
                        except Exception:
                            pass
                try:
                    curve.KeySetTangentBreak(idx, snap.orig_tangent_break)
                except Exception:
                    pass
                if not snap.is_constant and not snap.is_auto:
                    _set_derivatives(curve, idx, snap.orig_ld, snap.orig_rd)
            elif not snap.is_constant and not snap.is_auto:
                _set_derivatives(curve, idx, new_ld, new_rd)
    finally:
        _end_curve_edit(curve, token)

    # Restore original key selection so MotionBuilder doesn't clear it after retime
    for snap in active_keys:
        try:
            if bool(curve.Keys[snap.index].Selected) != snap.orig_selected:
                curve.Keys[snap.index].Selected = snap.orig_selected
        except Exception:
            try:
                curve.KeySetSelected(snap.index, snap.orig_selected)
            except Exception:
                pass
    return True


def _set_derivatives(curve, index, left_deriv, right_deriv):
    try:
        setter_l = getattr(curve, "KeySetLeftDerivative", None)
        setter_r = getattr(curve, "KeySetRightDerivative", None)
        if callable(setter_l) and callable(setter_r):
            setter_l(index, float(left_deriv))
            setter_r(index, float(right_deriv))
            return
    except Exception:
        pass
    try:
        key = curve.Keys[index]
        key.LeftDerivative = float(left_deriv)
        key.RightDerivative = float(right_deriv)
    except Exception:
        pass


def _restore_channel(channel):
    targets = [
        (snap.orig_time, snap.orig_value, snap.orig_ld, snap.orig_rd)
        for snap in channel.active_keys
    ]
    _apply_targets_to_curve(channel, targets, restoring=True)


def _resolve_submember_index(record):
    prop = getattr(record, "property", None)
    node = getattr(record, "node", None)
    if prop is None or node is None:
        return None
    try:
        root = prop.GetAnimationNode()
    except Exception:
        return None
    if root is None:
        return None
    if root is node or root == node:
        return None
    try:
        children = tuple(root.Nodes)
    except Exception:
        children = ()
    node_name = str(getattr(node, "Name", "") or "")
    for idx, child in enumerate(children):
        if child is node or child == node:
            return idx
    if node_name:
        for idx, child in enumerate(children):
            if str(getattr(child, "Name", "") or "") == node_name:
                return idx
    return None


def _resolve_layer_curve(record, submember_index, layer=None):
    """Acquire the FCurve belonging to the currently active animation layer."""
    prop = getattr(record, "property", None)
    node = getattr(record, "node", None)
    if prop is not None and callable(getattr(prop, "GetAnimationNode", None)):
        try:
            root = prop.GetAnimationNode()
            if root is not None:
                target_node = root
                if submember_index is not None:
                    children = tuple(getattr(root, "Nodes", ()) or ())
                    if 0 <= submember_index < len(children):
                        target_node = children[submember_index]
                curve = getattr(target_node, "FCurve", None)
                if curve is not None:
                    return curve
        except Exception:
            pass
    if node is not None:
        if layer is not None:
            try:
                curve = node.GetFCurve(layer)
                if curve is not None:
                    return curve
            except Exception:
                pass
        try:
            return node.FCurve
        except Exception:
            pass
    return None


def _commit_channels_to_additive_layer(
    context,
    channels,
    mode,
    ticks_per_second,
):
    """Restore base curves and write warp deltas onto a new Additive layer.

    - Pure Y-warp channels receive sparse control-point keys with exact
      analytical derivatives.
    - 2D Time+Value warped channels receive exact residual keys at every base
      frame time so ``Base + Additive`` reproduces the exact warped trajectory
      while leaving ``BaseAnimation`` 100% untouched.
    """
    try:
        import pyfbsdk as sdk
    except Exception:
        return False

    take = getattr(context, "take", None) or getattr(context, "current_take", None)
    if take is None:
        try:
            take = sdk.FBSystem().CurrentTake
        except Exception:
            take = None
    if take is None:
        return False

    deformed = [ch for ch in channels if ch.has_deformation()]
    if not deformed:
        return True

    submember_by_channel = {
        ch: _resolve_submember_index(ch.record)
        for ch in deformed
    }

    # Pre-sample warped values BEFORE restoring base curves if any channel used
    # time warping so we can compute exact residuals ``warped(t) - base(t)``.
    residuals_by_channel = {}
    for ch in deformed:
        if ch.has_time_warp():
            samples = []
            for snap in ch.active_keys:
                t_ticks = snap.orig_time
                try:
                    warped_val = float(ch.curve.Evaluate(sdk.FBTime(t_ticks)))
                except Exception:
                    warped_val = float(snap.current_value)
                samples.append((t_ticks, warped_val - float(snap.orig_value)))
            residuals_by_channel[ch] = samples

    # Restore base layer to exact original snapshot first
    for ch in channels:
        _restore_channel(ch)

    orig_layer_idx = 0
    try:
        orig_layer_idx = int(take.GetCurrentLayer())
    except Exception:
        orig_layer_idx = 0

    try:
        take.CreateNewLayer()
        new_idx = int(take.GetLayerCount()) - 1
        new_layer = take.GetLayer(new_idx)
        if new_layer is not None:
            try:
                new_layer.Name = "WarpCurve"
            except Exception:
                pass
            additive_mode = getattr(
                getattr(sdk, "FBLayerMode", None),
                "kFBLayerModeAdditive",
                None,
            )
            if additive_mode is not None:
                try:
                    new_layer.LayerMode = additive_mode
                except Exception:
                    pass
        take.SetCurrentLayer(new_idx)

        interp_cubic = getattr(
            getattr(sdk, "FBInterpolation", None),
            "kFBInterpolationCubic",
            None,
        )
        interp_linear = getattr(
            getattr(sdk, "FBInterpolation", None),
            "kFBInterpolationLinear",
            None,
        )
        tan_user = getattr(
            getattr(sdk, "FBTangentMode", None),
            "kFBTangentModeUser",
            None,
        )
        tan_auto = getattr(
            getattr(sdk, "FBTangentMode", None),
            "kFBTangentModeAuto",
            None,
        )

        for ch in deformed:
            target_curve = _resolve_layer_curve(
                ch.record,
                submember_by_channel.get(ch),
                layer=new_layer,
            )
            if target_curve is None:
                continue

            token = _begin_curve_edit(target_curve)
            try:
                if ch in residuals_by_channel:
                    # 2D time+value warp: exact per-base-key residual curve
                    for t_ticks, residual_v in residuals_by_channel[ch]:
                        idx = target_curve.KeyAdd(
                            sdk.FBTime(int(t_ticks)),
                            float(residual_v),
                        )
                        if idx is not None and idx >= 0:
                            if interp_cubic is not None:
                                try:
                                    target_curve.KeySetInterpolation(
                                        idx,
                                        interp_cubic,
                                    )
                                except Exception:
                                    pass
                            if tan_auto is not None:
                                try:
                                    target_curve.KeySetTangentMode(
                                        idx,
                                        tan_auto,
                                    )
                                except Exception:
                                    pass
                else:
                    # Pure Y warp: sparse exact delta keys with analytical slopes
                    ordered = sorted(ch.nodes, key=lambda n: n.initial_time)
                    _et, eval_delta = build_warp_evaluators(
                        ordered,
                        mode=mode,
                        clamp_left_delta_slope=ch.has_left_outside,
                        clamp_right_delta_slope=ch.has_right_outside,
                    )
                    use_linear = str(mode or "pchip").lower() == "linear"
                    for ctrl in ordered:
                        delta_v, deriv_per_tick = eval_delta(ctrl.initial_time)
                        deriv_per_sec = float(deriv_per_tick) * float(
                            ticks_per_second
                        )
                        idx = target_curve.KeyAdd(
                            sdk.FBTime(int(ctrl.initial_time)),
                            float(delta_v),
                        )
                        if idx is None or idx < 0:
                            continue
                        if use_linear and interp_linear is not None:
                            try:
                                target_curve.KeySetInterpolation(
                                    idx,
                                    interp_linear,
                                )
                            except Exception:
                                pass
                        else:
                            if interp_cubic is not None:
                                try:
                                    target_curve.KeySetInterpolation(
                                        idx,
                                        interp_cubic,
                                    )
                                except Exception:
                                    pass
                            if tan_user is not None:
                                try:
                                    target_curve.KeySetTangentMode(idx, tan_user)
                                except Exception:
                                    pass
                            _set_derivatives(
                                target_curve,
                                idx,
                                deriv_per_sec,
                                deriv_per_sec,
                            )
            finally:
                _end_curve_edit(target_curve, token)
    finally:
        try:
            take.SetCurrentLayer(orig_layer_idx)
        except Exception:
            pass

    return True


def _point_to_segment_distance_sq(px, py, x0, y0, x1, y1):
    dx = x1 - x0
    dy = y1 - y0
    denom = (dx * dx) + (dy * dy)
    if denom <= 1e-9:
        return ((px - x0) ** 2) + ((py - y0) ** 2)
    t = max(0.0, min(1.0, (((px - x0) * dx) + ((py - y0) * dy)) / denom))
    proj_x = x0 + (t * dx)
    proj_y = y0 + (t * dy)
    return ((px - proj_x) ** 2) + ((py - proj_y) ** 2)


class FCurveWarpCurveController(object):
    """Interactive 2D Virtual Warp Curve session over MotionBuilder FCurves."""

    handles_wheel = True

    def __init__(self, context, surface, manager=None):
        self.context = context
        self.surface = surface
        self.manager = manager
        self.invocation = {
            "operation": "warp_curve",
            "domain": "fcurve",
            "ui_context": "fcurve",
            "surface": surface,
        }
        self.active = False
        self.interpolation = "pchip"
        self.commit_mode = "direct"
        self.seed_mode = "extrema"
        self.max_extrema_nodes = 9
        self.show_ghost = True

        self.records = ()
        self.channels = []
        self.active_channel_index = 0
        self.hovered_target = None  # (channel_idx, node_idx) or None
        self.selected_node = None  # (channel_idx, node_idx) or None

        self.dragging = False
        self._drag_channel_idx = None
        self._drag_node_idx = None
        self._drag_start_cursor = None
        self._drag_start_time = 0
        self._drag_start_delta = 0.0
        self._drag_axis_lock = None  # None | "x" | "y"
        self._shift_down = False
        self._ctrl_down = False
        self._alt_down = False
        self._last_click_time = 0.0
        self._last_click_pos = None
        self._last_apply_time = 0.0
        self._status_notice = ""

        self.transform = None
        self._transform_dirty = False
        self._overlay_rect = None
        self._overlay = None
        self._cursor_claimed = False
        self._cursor_global = (0.0, 0.0)
        self._ticks_per_sec = DEFAULT_TICKS_PER_SECOND
        self._frame_ticks = 1

    def _load_settings(self):
        settings = {}
        if self.manager is not None and hasattr(self.manager, "fcurves_settings"):
            settings = dict(self.manager.fcurves_settings() or {})
        else:
            settings = dict(getattr(self.context, "fcurves_settings", {}) or {})
        interp = str(
            settings.get("warp_interpolation", "pchip") or "pchip"
        ).strip().lower()
        self.interpolation = (
            interp if interp in SUPPORTED_INTERPOLATIONS else "pchip"
        )
        commit_mode = str(
            settings.get("warp_commit_mode", "direct") or "direct"
        ).strip().lower()
        self.commit_mode = (
            commit_mode
            if commit_mode in ("direct", "additive_layer")
            else "direct"
        )
        seed_mode = str(
            settings.get("warp_seed_mode", "extrema") or "extrema"
        ).strip().lower()
        self.seed_mode = (
            seed_mode if seed_mode in ("extrema", "uniform") else "extrema"
        )
        try:
            self.max_extrema_nodes = max(
                2, min(25, int(settings.get("warp_max_nodes", 9)))
            )
        except Exception:
            self.max_extrema_nodes = 9
        self.show_ghost = bool(settings.get("warp_show_ghost", True))

    def _save_settings(self):
        if self.manager is not None and hasattr(
            self.manager, "update_fcurves_settings"
        ):
            try:
                self.manager.update_fcurves_settings(
                    {
                        "warp_interpolation": str(self.interpolation),
                        "warp_commit_mode": str(self.commit_mode),
                        "warp_seed_mode": str(self.seed_mode),
                        "warp_max_nodes": int(self.max_extrema_nodes),
                        "warp_show_ghost": bool(self.show_ghost),
                    }
                )
            except Exception:
                pass

    def _ensure_surface(self):
        if _valid_widget(self.surface):
            return self.surface
        reacquired = find_visible_fcurve_surface(self.context)
        if _valid_widget(reacquired):
            self.surface = reacquired
            self.invocation["surface"] = reacquired
            try:
                self.context.input.rebind_surface(self, reacquired)
            except Exception:
                pass
            return reacquired
        return None

    def _capture_channels(self):
        self.records = displayed_curve_records(self.context)
        channels = []
        for record in self.records:
            curve = record.curve
            try:
                key_count = len(curve.Keys)
            except Exception:
                continue
            if key_count < 2:
                continue
            all_keys = []
            selected_indices = []
            for idx in range(key_count):
                t_ticks = _key_time_ticks(curve, idx)
                val = _key_value(curve, idx)
                ld = _key_derivative(curve, idx, "left")
                rd = _key_derivative(curve, idx, "right")
                interp = _key_interpolation(curve, idx)
                t_mode = _key_tangent_mode(curve, idx)
                t_break = _key_tangent_break(curve, idx)
                sel = _key_selected(curve, idx)
                all_keys.append(
                    _KeySnapshot(
                        idx,
                        t_ticks,
                        val,
                        ld,
                        rd,
                        interp,
                        t_mode,
                        t_break,
                        sel,
                    )
                )
                if sel:
                    selected_indices.append(idx)

            if len(selected_indices) >= 2:
                start_idx = selected_indices[0]
                end_idx = selected_indices[-1]
                active_indices = list(range(start_idx, end_idx + 1))
                subrange = (start_idx > 0) or (end_idx < key_count - 1)
            else:
                active_indices = list(range(key_count))
                subrange = False

            active_pairs = [
                (all_keys[i].orig_time, all_keys[i].orig_value)
                for i in active_indices
            ]
            backbone = compute_visual_backbone(active_pairs)
            if self.seed_mode == "uniform":
                nodes = seed_uniform_nodes(
                    active_pairs,
                    node_count=min(self.max_extrema_nodes, max(2, len(active_pairs))),
                    subrange=subrange,
                )
            else:
                nodes = seed_extrema_nodes(
                    active_pairs,
                    subrange=subrange,
                    max_nodes=self.max_extrema_nodes,
                    frame_ticks=self._frame_ticks,
                )
            label, color = _channel_label_and_color(record)
            channels.append(
                WarpCurveChannel(
                    record=record,
                    all_keys=all_keys,
                    active_indices=active_indices,
                    subrange=subrange,
                    nodes=nodes,
                    backbone=backbone,
                    label=label,
                    color=color,
                )
            )
        self.channels = channels
        self.active_channel_index = 0
        self.hovered_target = None
        self.selected_node = None
        return bool(self.channels)

    def _ensure_transform(self, force=False):
        if self._ensure_surface() is None:
            self.transform = None
            return
        if self._transform_dirty or self.transform is None or force:
            if self._transform_dirty or force:
                try:
                    self.context.graph_transforms.invalidate_surface(
                        self.surface
                    )
                except Exception:
                    pass
                self._transform_dirty = False
            try:
                self._overlay_rect = _widget_global_rect(self.surface)
                if self._overlay is not None:
                    self._overlay.set_rect(self._overlay_rect)
            except Exception:
                pass
            try:
                self.transform = FCurveViewTransform.capture(
                    self.context,
                    self.surface,
                    self.records,
                    (),
                )
            except Exception:
                self.transform = None

    def start(self):
        if self.active:
            return True
        if self._ensure_surface() is None:
            return False
        self._load_settings()
        self._ticks_per_sec = _ticks_per_second(self.context)
        self._frame_ticks = _frame_ticks(self.context)
        if not self._capture_channels():
            self._notify_status(
                "Virtual Warp Curve: focus at least one FCurve with 2+ keys."
            )
            return False

        self._overlay_rect = _widget_global_rect(self.surface)
        self._cursor_global = self.context.input.cursor_position()
        self._ensure_transform(force=True)
        self._overlay = self.context.overlays.claim(self, self._overlay_rect)
        try:
            self._cursor_claimed = bool(
                self.context.overlays.claim_cursor(
                    self,
                    self.surface,
                    None,
                )
            )
        except Exception:
            self._cursor_claimed = False
        self.context.input.claim(
            self,
            self.handle_input,
            self.cancel,
            self.surface,
        )
        self.active = True
        self._status_notice = ""
        self._update_overlay(repaint_immediately=True)
        return True

    def _release_resources(self):
        global _ACTIVE_WARP
        self.active = False
        self.dragging = False
        self._drag_channel_idx = None
        self._drag_node_idx = None
        self._drag_axis_lock = None
        try:
            self.context.input.release(self)
        except Exception:
            pass
        try:
            self.context.overlays.release(self)
        except Exception:
            pass
        if self._cursor_claimed:
            try:
                self.context.overlays.release_cursor(self)
            except Exception:
                pass
            self._cursor_claimed = False
        self._overlay = None
        if _ACTIVE_WARP is self:
            _ACTIVE_WARP = None

    def cancel(self):
        """Abort session and restore every curve to its exact starting state."""
        if not self.active:
            self._release_resources()
            return
        for ch in self.channels:
            try:
                _restore_channel(ch)
            except Exception:
                pass
        self._request_evaluation()
        self._release_resources()

    def commit(self, use_additive_layer=None):
        """Finalize warp either directly (1 undo) or onto an Additive layer."""
        if not self.active:
            self._release_resources()
            return False

        if use_additive_layer is None:
            additive = self.commit_mode == "additive_layer"
        else:
            additive = bool(use_additive_layer)

        deformed = [ch for ch in self.channels if ch.has_deformation()]
        if not deformed:
            self._release_resources()
            return True

        # Ensure final targets are cleanly written before committing
        self._apply_all_channels(force=True)

        if additive:
            undo_tx = self.context.undo.begin("FCurve Virtual Warp (Additive)")
            for ch in deformed:
                if ch.record.property is not None:
                    undo_tx.add_property(ch.record.property)
            try:
                ok = _commit_channels_to_additive_layer(
                    self.context,
                    self.channels,
                    self.interpolation,
                    self._ticks_per_sec,
                )
                if ok:
                    undo_tx.commit()
                    self._notify_status(
                        "Virtual Warp Curve committed to Additive layer 'WarpCurve'."
                    )
                else:
                    undo_tx.cancel()
            except Exception:
                undo_tx.cancel()
                for ch in self.channels:
                    try:
                        _restore_channel(ch)
                    except Exception:
                        pass
                self._release_resources()
                return False
        else:
            # Direct mode: restore original, open ONE clean undo transaction,
            # reapply final warped state so Ctrl+Z undoes the whole warp in 1 step.
            final_targets = [
                (ch, ch.compute_targets(self.interpolation, self._ticks_per_sec))
                for ch in deformed
            ]
            for ch in deformed:
                _restore_channel(ch)

            undo_tx = self.context.undo.begin("FCurve Virtual Warp")
            for ch in deformed:
                if ch.record.property is not None:
                    undo_tx.add_property(ch.record.property)
            try:
                for ch, targets in final_targets:
                    _apply_targets_to_curve(ch, targets, restoring=False)
                undo_tx.commit()
                self._notify_status("Virtual Warp Curve applied.")
            except Exception:
                undo_tx.cancel()
                for ch in deformed:
                    try:
                        _restore_channel(ch)
                    except Exception:
                        pass
                self._release_resources()
                return False

        self._request_evaluation()
        self._release_resources()
        return True

    def stop(self):
        """Deterministic shutdown path (used on reload / tool toggle / exit)."""
        self.cancel()

    def _notify_status(self, message):
        application = getattr(self.context, "application", None)
        update = getattr(application, "UpdateStatusBar", None)
        if callable(update):
            try:
                update(str(message))
            except Exception:
                pass

    def _request_evaluation(self):
        try:
            self.context.evaluation.request(self.context.scene)
        except Exception:
            pass

    def should_pass_through(self, payload):
        event_type = payload.get("type")
        button = payload.get("button")
        if event_type in ("mouse_press", "mouse_move", "mouse_release"):
            if button == "middle" or self.context.input.mouse_button_down("middle"):
                self._transform_dirty = True
                return True
        if event_type == "wheel":
            self._transform_dirty = True
            return True
        return False

    def _hit_test_node(self, local_x, local_y):
        if self.transform is None:
            return None
        best = None
        best_dist_sq = NODE_HIT_RADIUS_PX * NODE_HIT_RADIUS_PX
        # Prioritize active channel on tie
        order = list(range(len(self.channels)))
        if 0 <= self.active_channel_index < len(order):
            order.remove(self.active_channel_index)
            order.insert(0, self.active_channel_index)
        for ch_idx in order:
            ch = self.channels[ch_idx]
            for node_idx, node in enumerate(ch.nodes):
                nx, ny = self.transform.key_local_point(
                    node.time_ticks,
                    node.value,
                )
                dist_sq = ((nx - local_x) ** 2) + ((ny - local_y) ** 2)
                if dist_sq <= best_dist_sq:
                    best_dist_sq = dist_sq
                    best = (ch_idx, node_idx)
        return best

    def _hit_test_curve(self, local_x, local_y):
        if self.transform is None:
            return None
        best_ch = None
        best_dist_sq = CURVE_HIT_RADIUS_PX * CURVE_HIT_RADIUS_PX
        for ch_idx, ch in enumerate(self.channels):
            _ghost, warped = sample_virtual_curve(
                ch.nodes,
                ch.backbone,
                mode=self.interpolation,
                clamp_left_delta_slope=ch.has_left_outside,
                clamp_right_delta_slope=ch.has_right_outside,
                samples=64,
            )
            pts = [
                self.transform.key_local_point(t, v)
                for t, v in warped
            ]
            for i in range(len(pts) - 1):
                d2 = _point_to_segment_distance_sq(
                    local_x,
                    local_y,
                    pts[i][0],
                    pts[i][1],
                    pts[i + 1][0],
                    pts[i + 1][1],
                )
                if d2 <= best_dist_sq:
                    best_dist_sq = d2
                    best_ch = ch_idx
        return best_ch

    def _apply_channel(self, channel):
        targets = channel.compute_targets(
            self.interpolation,
            self._ticks_per_sec,
        )
        changed = _apply_targets_to_curve(channel, targets, restoring=False)
        if changed:
            self._request_evaluation()
        return changed

    def _apply_all_channels(self, force=False):
        now = time.perf_counter()
        if not force and (now - self._last_apply_time) < MIN_UPDATE_INTERVAL_S:
            return False
        self._last_apply_time = now
        any_changed = False
        for ch in self.channels:
            if self._apply_channel(ch):
                any_changed = True
        return any_changed

    def _insert_node_at_local(self, local_x, local_y):
        if self.transform is None or not self.channels:
            return False
        ch_idx = self._hit_test_curve(local_x, local_y)
        if ch_idx is None:
            ch_idx = max(
                0,
                min(len(self.channels) - 1, self.active_channel_index),
            )
        ch = self.channels[ch_idx]
        target_ticks = self.transform.local_x_to_time(local_x)
        new_nodes, inserted_idx = insert_node_preserving_shape(
            ch.nodes,
            ch.backbone,
            target_ticks,
            mode=self.interpolation,
            clamp_left_delta_slope=ch.has_left_outside,
            clamp_right_delta_slope=ch.has_right_outside,
            min_gap_ticks=max(1, self._frame_ticks // 2),
        )
        if inserted_idx is None:
            self._status_notice = "Click inside the curve span away from existing points."
            return False
        ch.nodes = new_nodes
        self.active_channel_index = ch_idx
        self.selected_node = (ch_idx, inserted_idx)
        self.hovered_target = (ch_idx, inserted_idx)
        self._status_notice = "Inserted control point (zero jump)."
        self._apply_channel(ch)
        return True

    def _delete_node(self, ch_idx, node_idx):
        if ch_idx < 0 or ch_idx >= len(self.channels):
            return False
        ch = self.channels[ch_idx]
        if len(ch.nodes) <= 2:
            self._status_notice = "Cannot delete: minimum 2 boundary points required."
            return False
        if node_idx <= 0 or node_idx >= len(ch.nodes) - 1:
            self._status_notice = "Boundary anchor points cannot be deleted."
            return False
        ch.nodes.pop(node_idx)
        self.selected_node = None
        self.hovered_target = None
        self._status_notice = "Deleted control point."
        self._apply_channel(ch)
        return True

    def _toggle_pin(self, ch_idx, node_idx):
        if ch_idx < 0 or ch_idx >= len(self.channels):
            return False
        ch = self.channels[ch_idx]
        if node_idx < 0 or node_idx >= len(ch.nodes):
            return False
        node = ch.nodes[node_idx]
        node.pinned = not node.pinned
        self._status_notice = (
            "Node pinned." if node.pinned else "Node unpinned."
        )
        return True

    def _begin_drag(self, ch_idx, node_idx, global_cursor):
        ch = self.channels[ch_idx]
        node = ch.nodes[node_idx]
        self.active_channel_index = ch_idx
        self.selected_node = (ch_idx, node_idx)
        if node.pinned:
            self._status_notice = "Pinned anchor (press P to unpin)."
            return False
        self.dragging = True
        self._drag_channel_idx = ch_idx
        self._drag_node_idx = node_idx
        self._drag_start_cursor = (
            float(global_cursor[0]),
            float(global_cursor[1]),
        )
        self._drag_start_time = int(node.time_ticks)
        self._drag_start_delta = float(node.delta_value)
        self._drag_axis_lock = None
        self._status_notice = ""
        return True

    def _update_drag(self, global_cursor):
        if not self.dragging or self.transform is None:
            return False
        ch = self.channels[self._drag_channel_idx]
        node = ch.nodes[self._drag_node_idx]
        dx_px = float(global_cursor[0]) - float(self._drag_start_cursor[0])
        dy_px = float(global_cursor[1]) - float(self._drag_start_cursor[1])
        scale = 0.1 if self._shift_down else 1.0

        # Vertical value delta (screen Y increases downward -> negate dy)
        if self._drag_axis_lock != "x":
            delta_v = (
                self._drag_start_delta
                - (dy_px * scale * float(self.transform.value_per_pixel))
            )
            node.delta_value = float(delta_v)
        else:
            node.delta_value = float(self._drag_start_delta)

        # Horizontal time warp (X)
        if self._drag_axis_lock != "y":
            raw_time = (
                float(self._drag_start_time)
                + (dx_px * scale * float(self.transform.ticks_per_pixel))
            )
            if self._ctrl_down and self._frame_ticks > 1:
                raw_time = (
                    round(raw_time / float(self._frame_ticks))
                    * float(self._frame_ticks)
                )
            node.time_ticks = clamp_node_time_target(
                ch.nodes,
                self._drag_node_idx,
                raw_time,
                min_gap_ticks=max(1, self._frame_ticks),
                min_bound_ticks=ch.min_bound_tick,
                max_bound_ticks=ch.max_bound_tick,
            )
        else:
            node.time_ticks = int(self._drag_start_time)

        now = time.perf_counter()
        if (now - self._last_apply_time) >= MIN_UPDATE_INTERVAL_S:
            self._last_apply_time = now
            self._apply_channel(ch)
        return True

    def _finish_drag(self, revert=False):
        if not self.dragging:
            return
        ch = self.channels[self._drag_channel_idx]
        node = ch.nodes[self._drag_node_idx]
        if revert:
            node.time_ticks = int(self._drag_start_time)
            node.delta_value = float(self._drag_start_delta)
        self.dragging = False
        self._drag_channel_idx = None
        self._drag_node_idx = None
        self._drag_axis_lock = None
        self._apply_channel(ch)

    def _build_overlay_state(self):
        if self.transform is None or self._overlay_rect is None:
            return {}
        curves_payload = []
        for ch_idx, ch in enumerate(self.channels):
            is_active = ch_idx == self.active_channel_index
            ghost_pts, warped_pts = sample_virtual_curve(
                ch.nodes,
                ch.backbone,
                mode=self.interpolation,
                clamp_left_delta_slope=ch.has_left_outside,
                clamp_right_delta_slope=ch.has_right_outside,
                samples=110,
            )
            ghost_px = (
                tuple(
                    self.transform.key_local_point(t, v)
                    for t, v in ghost_pts
                )
                if self.show_ghost
                else ()
            )
            warped_px = tuple(
                self.transform.key_local_point(t, v)
                for t, v in warped_pts
            )
            node_items = []
            for node_idx, node in enumerate(ch.nodes):
                nx, ny = self.transform.key_local_point(
                    node.time_ticks,
                    node.value,
                )
                ox, oy = self.transform.key_local_point(
                    node.initial_time,
                    node.base_value,
                )
                node_items.append(
                    {
                        "x": float(nx),
                        "y": float(ny),
                        "orig_x": float(ox),
                        "orig_y": float(oy),
                        "pinned": bool(node.pinned),
                        "extremum": bool(node.is_extremum),
                        "hovered": self.hovered_target == (ch_idx, node_idx),
                        "selected": self.selected_node == (ch_idx, node_idx),
                        "dragging": (
                            self.dragging
                            and self._drag_channel_idx == ch_idx
                            and self._drag_node_idx == node_idx
                        ),
                    }
                )
            curves_payload.append(
                {
                    "active": is_active,
                    "color": ch.color,
                    "ghost": ghost_px,
                    "warped": warped_px,
                    "nodes": tuple(node_items),
                }
            )

        active_ch = (
            self.channels[self.active_channel_index]
            if 0 <= self.active_channel_index < len(self.channels)
            else None
        )
        title = "Virtual Warp Curve"
        if active_ch is not None:
            title = "Warp: %s (%d pts | %s)" % (
                active_ch.label,
                len(active_ch.nodes),
                self.interpolation.upper(),
            )

        commit_label = (
            "Additive Layer"
            if self.commit_mode == "additive_layer"
            else "Direct"
        )
        alt_label = (
            "Direct"
            if self.commit_mode == "additive_layer"
            else "Additive Layer"
        )
        axis_tag = ""
        if self.dragging and self._drag_axis_lock:
            axis_tag = " [Lock %s]" % self._drag_axis_lock.upper()

        info_text = (
            self._status_notice
            if self._status_notice
            else "Mode: %s (Shift+Enter: %s)%s"
            % (commit_label, alt_label, axis_tag)
        )
        hint = (
            "LMB: Warp X/Y  Ctrl+LMB/DblClick: Add  Del: Remove  "
            "P: Pin  X/Y: Axis  I: Spline  R: Reset  Enter: Apply  Esc: Cancel"
        )

        return {
            "warp_curve": {
                "curves": tuple(curves_payload),
                "title": title,
                "info": info_text,
                "hint": hint,
            }
        }

    def _update_overlay(self, repaint_immediately=False):
        if self._overlay is None or not self.active:
            return
        self._ensure_transform()
        if self.transform is None or self._overlay_rect is None:
            return
        self._overlay.set_rect(self._overlay_rect)
        self._overlay.update(self._build_overlay_state())
        self._overlay.show()
        if repaint_immediately:
            repaint = getattr(self._overlay, "repaint", None)
            if callable(repaint):
                repaint()

    def handle_input(self, payload):
        if not self.active:
            return False
        if self.should_pass_through(payload):
            return False

        event_type = payload.get("type")
        cursor = payload.get("cursor")
        if cursor is not None:
            self._cursor_global = (float(cursor[0]), float(cursor[1]))
        if "shift" in payload:
            self._shift_down = bool(payload.get("shift"))
        if "control" in payload:
            self._ctrl_down = bool(payload.get("control"))
        if "alt" in payload:
            self._alt_down = bool(payload.get("alt"))

        if event_type == "key_press":
            key = str(payload.get("key") or "").upper()
            if key in ("ESCAPE", "ESC"):
                if self.dragging:
                    self._finish_drag(revert=True)
                    self._update_overlay(repaint_immediately=True)
                else:
                    self.cancel()
                return True
            if key in ("RETURN", "ENTER"):
                if self.dragging:
                    self._finish_drag(revert=False)
                shift_alt = bool(payload.get("shift"))
                use_additive = (
                    (self.commit_mode != "additive_layer")
                    if shift_alt
                    else (self.commit_mode == "additive_layer")
                )
                self.commit(use_additive_layer=use_additive)
                return True
            if key == "TAB":
                if len(self.channels) > 1 and not self.dragging:
                    self.active_channel_index = (
                        self.active_channel_index + 1
                    ) % len(self.channels)
                    self.selected_node = None
                    self._status_notice = ""
                    self._update_overlay(repaint_immediately=True)
                return True
            if key == "I":
                idx = SUPPORTED_INTERPOLATIONS.index(self.interpolation)
                self.interpolation = SUPPORTED_INTERPOLATIONS[
                    (idx + 1) % len(SUPPORTED_INTERPOLATIONS)
                ]
                self._status_notice = "Interpolation: %s" % self.interpolation.upper()
                self._save_settings()
                self._apply_all_channels(force=True)
                self._update_overlay(repaint_immediately=True)
                return True
            if key == "G":
                self.show_ghost = not self.show_ghost
                self._save_settings()
                self._update_overlay(repaint_immediately=True)
                return True
            if key == "R":
                if self.dragging:
                    self._finish_drag(revert=True)
                if 0 <= self.active_channel_index < len(self.channels):
                    ch = self.channels[self.active_channel_index]
                    ch.reset_nodes()
                    self._apply_channel(ch)
                    self._status_notice = "Reset active warp curve to 0."
                    self._update_overlay(repaint_immediately=True)
                return True
            if key == "P":
                target = self.hovered_target or self.selected_node
                if target is not None:
                    self._toggle_pin(target[0], target[1])
                    self._update_overlay(repaint_immediately=True)
                return True
            if key in ("DELETE", "BACKSPACE"):
                target = self.hovered_target or self.selected_node
                if target is not None and not self.dragging:
                    self._delete_node(target[0], target[1])
                    self._update_overlay(repaint_immediately=True)
                return True
            if key == "X":
                if self.dragging:
                    self._drag_axis_lock = (
                        None if self._drag_axis_lock == "x" else "x"
                    )
                    self._update_drag(self._cursor_global)
                    self._update_overlay(repaint_immediately=True)
                else:
                    target = self.hovered_target or self.selected_node
                    if target is not None:
                        self._delete_node(target[0], target[1])
                        self._update_overlay(repaint_immediately=True)
                return True
            if key == "Y" and self.dragging:
                self._drag_axis_lock = (
                    None if self._drag_axis_lock == "y" else "y"
                )
                self._update_drag(self._cursor_global)
                self._update_overlay(repaint_immediately=True)
                return True
            if key == "W" and bool(payload.get("shift")):
                self.cancel()
                return True
            return True

        if event_type == "key_release":
            return True

        if event_type == "mouse_press":
            button = payload.get("button")
            self._ensure_transform()
            if self._overlay_rect is None:
                return True
            lx, ly = _local_cursor_in_rect(
                self._cursor_global,
                self._overlay_rect,
            )

            if button == "right":
                if self.dragging:
                    self._finish_drag(revert=True)
                    self._update_overlay(repaint_immediately=True)
                    return True
                hit = self._hit_test_node(lx, ly)
                if hit is not None and self._alt_down:
                    self._delete_node(hit[0], hit[1])
                    self._update_overlay(repaint_immediately=True)
                    return True
                self.cancel()
                return True

            if button == "left":
                now = time.perf_counter()
                is_double_click = (
                    self._last_click_pos is not None
                    and (now - self._last_click_time) <= DOUBLE_CLICK_INTERVAL_S
                    and math.hypot(
                        lx - self._last_click_pos[0],
                        ly - self._last_click_pos[1],
                    )
                    <= DOUBLE_CLICK_DISTANCE_PX
                )
                self._last_click_time = now
                self._last_click_pos = (lx, ly)

                hit = self._hit_test_node(lx, ly)
                if self._ctrl_down and hit is None:
                    if self._insert_node_at_local(lx, ly) and self.selected_node:
                        self._begin_drag(
                            self.selected_node[0],
                            self.selected_node[1],
                            self._cursor_global,
                        )
                    self._update_overlay(repaint_immediately=True)
                    return True

                if hit is not None:
                    self._begin_drag(hit[0], hit[1], self._cursor_global)
                    self._update_overlay(repaint_immediately=True)
                    return True

                if is_double_click:
                    self._insert_node_at_local(lx, ly)
                    self._update_overlay(repaint_immediately=True)
                    return True

                # Click on another curve selects that curve as active
                hit_ch = self._hit_test_curve(lx, ly)
                if hit_ch is not None and hit_ch != self.active_channel_index:
                    self.active_channel_index = hit_ch
                    self.selected_node = None
                    self._status_notice = ""
                    self._update_overlay(repaint_immediately=True)
                return True

        if event_type == "mouse_move":
            self._ensure_transform()
            if self._overlay_rect is None:
                return True
            if self.dragging:
                self._update_drag(self._cursor_global)
                self._update_overlay()
                return True
            lx, ly = _local_cursor_in_rect(
                self._cursor_global,
                self._overlay_rect,
            )
            hit = self._hit_test_node(lx, ly)
            if hit != self.hovered_target:
                self.hovered_target = hit
                self._update_overlay()
            return True

        if event_type == "mouse_release":
            if payload.get("button") == "left" and self.dragging:
                self._finish_drag(revert=False)
                self._update_overlay(repaint_immediately=True)
            return True

        return False


def active_warp_curve():
    return _ACTIVE_WARP


def stop_active_warp_curve(commit=False):
    global _ACTIVE_WARP
    controller = _ACTIVE_WARP
    _ACTIVE_WARP = None
    if controller is not None:
        if commit:
            controller.commit()
        else:
            controller.cancel()


def toggle_warp_curve(context, surface, manager=None):
    global _ACTIVE_WARP
    if _ACTIVE_WARP is not None and _ACTIVE_WARP.active:
        stop_active_warp_curve(commit=False)
        return None
    controller = FCurveWarpCurveController(context, surface, manager=manager)
    if controller.start():
        _ACTIVE_WARP = controller
        return controller
    return None
