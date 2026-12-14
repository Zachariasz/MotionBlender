"""Loop boundary key tangent and value synchronization for MotionBuilder FCurves."""

from __future__ import absolute_import

try:
    from pyfbsdk import (
        FBExtrapolationMode,
        FBFCurveEditorUtility,
        FBInterpolation,
        FBMessageBox,
        FBSystem,
        FBTangentMode,
        FBTangentWeightMode,
        FBTime,
        FBUndoManager,
    )
except ImportError:
    pass

from .discovery import (
    _curve_for_node,
    focused_animation_nodes,
    selected_curve_records,
)
from .tangents import (
    MAX_TANGENT_WEIGHT,
    MIN_TANGENT_WEIGHT,
    weight_mode_from_sides,
    weight_mode_sides,
)


TOOL_NAME = "Sync Loop Tangents"
EPSILON = 0.000001
MAX_DERIVATIVE = 1000000.0
DEFAULT_TICKS_PER_SECOND = 46186158000.0


def _classify_extrapolation_mode(mode_value):
    """Classify a MotionBuilder extrapolation mode into ``'repeat'``, ``'relative'``, or ``None``."""
    if mode_value is None:
        return None
    try:
        enum_cls = globals().get("FBExtrapolationMode")
        if enum_cls is None:
            from pyfbsdk import FBExtrapolationMode as enum_cls
        repeat_val = getattr(enum_cls, "kFCurveExtrapolationRepetition", None)
        relative_val = getattr(enum_cls, "kFCurveExtrapolationRelativeRepetition", None)
        if repeat_val is not None and mode_value == repeat_val:
            return "repeat"
        if relative_val is not None and mode_value == relative_val:
            return "relative"
    except Exception:
        pass
    name = str(getattr(mode_value, "name", mode_value) or "").strip().lower()
    if "relativerepetition" in name or name == "relative":
        return "relative"
    if "mirrorrepetition" in name or "mirror" in name:
        return None
    if "repetition" in name or name == "repeat":
        return "repeat"
    return None


def _read_extrapolation_side(fcurve, side):
    """Read one extrapolation side (``'Pre'`` or ``'Post'``) from ``fcurve``."""
    mode = None
    getter = getattr(fcurve, "Get%sExtrapolationMode" % side, None)
    if callable(getter):
        try:
            mode = getter()
        except Exception:
            mode = None
    if mode is None:
        mode = getattr(fcurve, "%sExtrapolationMode" % side, None)

    kind = _classify_extrapolation_mode(mode)
    if kind is None:
        return None

    count = None
    has_count = False
    count_getter = getattr(fcurve, "Get%sExtrapolationCount" % side, None)
    if callable(count_getter):
        try:
            count = count_getter()
            has_count = True
        except Exception:
            count = None
    elif hasattr(fcurve, "%sExtrapolationCount" % side):
        raw_count = getattr(fcurve, "%sExtrapolationCount" % side, None)
        if raw_count is not None:
            count = raw_count
            has_count = True

    if has_count and count is not None:
        try:
            if int(count) == 0:
                return None
        except Exception:
            pass
    return kind


def fcurve_loop_mode(fcurve):
    """Return ``'repeat'``, ``'relative'``, or ``None`` for an FCurve's extrapolation."""
    if fcurve is None:
        return None
    post_kind = _read_extrapolation_side(fcurve, "Post")
    if post_kind is not None:
        return post_kind
    return _read_extrapolation_side(fcurve, "Pre")


def _key_time_ticks_raw(fcurve, index):
    time_obj = None
    try:
        time_obj = fcurve.KeyGetTime(index)
    except Exception:
        try:
            time_obj = fcurve.Keys[index].Time
        except Exception:
            return None
    if time_obj is None:
        return None
    getter = getattr(time_obj, "Get", None)
    if callable(getter):
        try:
            return int(getter())
        except Exception:
            return None
    try:
        return int(time_obj)
    except Exception:
        return None


def _key_value_raw(fcurve, index):
    try:
        return float(fcurve.KeyGetValue(index))
    except Exception:
        try:
            return float(fcurve.Keys[index].Value)
        except Exception:
            return None


def compute_cyclic_boundary_derivative(
    t0,
    v0,
    t1,
    v1,
    t_prev,
    v_prev,
    t_last,
    v_last,
    ticks_per_second=DEFAULT_TICKS_PER_SECOND,
):
    """Compute an overshoot-safe C1 cyclic slope (units/sec) across a loop seam."""
    tps = float(ticks_per_second) if ticks_per_second else DEFAULT_TICKS_PER_SECOND
    if tps <= EPSILON:
        tps = DEFAULT_TICKS_PER_SECOND
    dt_in = float(t_last - t_prev) / tps
    dt_out = float(t1 - t0) / tps
    if dt_in <= 1e-12 or dt_out <= 1e-12:
        return 0.0

    dv_in = float(v_last) - float(v_prev)
    dv_out = float(v1) - float(v0)
    s_in = dv_in / dt_in
    s_out = dv_out / dt_out
    if (s_in * s_out) <= 0.0:
        return 0.0

    slope = (dv_in + dv_out) / (dt_in + dt_out)
    limit = 3.0 * min(abs(s_in), abs(s_out))
    slope = _clamp(slope, -limit, limit)
    return _clamp(slope, -MAX_DERIVATIVE, MAX_DERIVATIVE)


def sync_cyclic_boundary_tangents(
    fcurve,
    ticks_per_second=DEFAULT_TICKS_PER_SECOND,
    already_editing=False,
    tangent_mode_enum=None,
):
    """Sync unbroken User C1 boundary tangents on key ``0`` and ``N-1`` across a loop seam."""
    if fcurve is None:
        return False
    try:
        key_count = len(fcurve.Keys)
    except Exception:
        return False
    if key_count < 3:
        return False

    first_idx = 0
    last_idx = key_count - 1

    t0 = _key_time_ticks_raw(fcurve, first_idx)
    t1 = _key_time_ticks_raw(fcurve, first_idx + 1)
    t_prev = _key_time_ticks_raw(fcurve, last_idx - 1)
    t_last = _key_time_ticks_raw(fcurve, last_idx)
    v0 = _key_value_raw(fcurve, first_idx)
    v1 = _key_value_raw(fcurve, first_idx + 1)
    v_prev = _key_value_raw(fcurve, last_idx - 1)
    v_last = _key_value_raw(fcurve, last_idx)
    if None in (t0, t1, t_prev, t_last, v0, v1, v_prev, v_last):
        return False

    deriv = compute_cyclic_boundary_derivative(
        t0,
        v0,
        t1,
        v1,
        t_prev,
        v_prev,
        t_last,
        v_last,
        ticks_per_second=ticks_per_second,
    )

    if tangent_mode_enum is None:
        tangent_mode_enum = globals().get("FBTangentMode")
        if tangent_mode_enum is None:
            try:
                from pyfbsdk import FBTangentMode as tangent_mode_enum
            except Exception:
                tangent_mode_enum = None
    user_mode = (
        getattr(tangent_mode_enum, "kFBTangentModeUser", 2)
        if tangent_mode_enum is not None
        else 2
    )

    if not already_editing:
        try:
            fcurve.EditBegin()
        except Exception:
            pass
    try:
        for idx in (first_idx, last_idx):
            try:
                fcurve.KeySetTangentMode(idx, user_mode)
                fcurve.KeySetTangentBreak(idx, False)
                fcurve.KeySetLeftDerivative(idx, deriv)
                fcurve.KeySetRightDerivative(idx, deriv)
            except Exception:
                return False
        return True
    finally:
        if not already_editing:
            try:
                fcurve.EditEnd()
            except Exception:
                pass


def key_is_selected(fcurve, index):
    """Check if key at index is selected or marked for manipulation."""
    try:
        if bool(fcurve.KeyGetSelected(index)):
            return True
    except Exception:
        pass
    try:
        if bool(fcurve.Keys[index].Selected):
            return True
    except Exception:
        pass
    try:
        if bool(fcurve.KeyGetMarkedForManipulation(index)):
            return True
    except Exception:
        pass
    try:
        return bool(fcurve.Keys[index].MarkedForManipulation)
    except Exception:
        return False


def fcurve_has_selected_key(fcurve):
    """Return True if any key on the curve is selected."""
    try:
        key_count = len(fcurve.Keys)
    except Exception:
        key_count = 0
    for index in range(key_count):
        if key_is_selected(fcurve, index):
            return True
    return False


def fcurve_is_selected(fcurve):
    """Check if curve itself is selected or has any selected keys."""
    try:
        if fcurve.Selected:
            return True
    except Exception:
        pass
    return fcurve_has_selected_key(fcurve)


def collect_visible_fcurves(system=None):
    """Collect all FCurves visible in the FCurve editor."""
    if system is None:
        system = FBSystem()
    fcurves = set()
    try:
        layer_index = int(system.CurrentTake.GetCurrentLayer())
    except Exception:
        layer_index = None

    properties = []
    try:
        FBFCurveEditorUtility().GetProperties(properties, True)
    except Exception:
        return fcurves

    for prop in properties:
        for node in focused_animation_nodes(prop):
            curve = _curve_for_node(node, layer_index)
            if curve is not None:
                try:
                    if len(curve.Keys) > 0:
                        fcurves.add(curve)
                except Exception:
                    pass
    return fcurves


def _clamp(value, min_val, max_val):
    return max(float(min_val), min(float(max_val), float(value)))


def _balanced_derivative(deriv_a, deriv_b):
    """Compute the clamped linear midpoint slope between two derivatives."""
    avg_derivative = (float(deriv_a) + float(deriv_b)) * 0.5
    return _clamp(avg_derivative, -MAX_DERIVATIVE, MAX_DERIVATIVE)


def _key_time_seconds(fcurve, index):
    """Return key time in seconds, falling back to tick units when needed."""
    time_obj = None
    try:
        time_obj = fcurve.KeyGetTime(index)
    except Exception:
        try:
            time_obj = fcurve.Keys[index].Time
        except Exception:
            return None
    if time_obj is None:
        return None
    try:
        return float(time_obj.GetSecondDouble())
    except Exception:
        try:
            return float(time_obj.Get())
        except Exception:
            return None


def _segment_durations(fcurve, first_idx, last_idx):
    """Return positive time spans of the first and last curve segments."""
    t0 = _key_time_seconds(fcurve, first_idx)
    t1 = _key_time_seconds(fcurve, first_idx + 1)
    t_prev = _key_time_seconds(fcurve, last_idx - 1)
    t_last = _key_time_seconds(fcurve, last_idx)
    dt_first = (t1 - t0) if (t0 is not None and t1 is not None and t1 > t0) else None
    dt_last = (
        (t_last - t_prev)
        if (t_prev is not None and t_last is not None and t_last > t_prev)
        else None
    )
    return dt_first, dt_last


def _scale_weight(source_weight, source_dt, dest_dt):
    """Scale a normalized tangent weight to preserve handle time span."""
    weight = float(source_weight)
    if (
        source_dt is not None
        and dest_dt is not None
        and source_dt > EPSILON
        and dest_dt > EPSILON
    ):
        weight = weight * (source_dt / dest_dt)
    return _clamp(weight, MIN_TANGENT_WEIGHT, MAX_TANGENT_WEIGHT)


def _read_boundary_weight_flags(fcurve, first_idx, last_idx):
    """Read whether the interior boundary handles use explicit tangent weights."""
    try:
        first_right_weighted = weight_mode_sides(
            fcurve.KeyGetTangentWeightMode(first_idx),
            FBTangentWeightMode,
        )[0]
        last_left_weighted = weight_mode_sides(
            fcurve.KeyGetTangentWeightMode(last_idx - 1),
            FBTangentWeightMode,
        )[1]
        return bool(first_right_weighted), bool(last_left_weighted)
    except Exception:
        return False, False


def _resolve_weight_plan(fcurve, first_idx, last_idx, first_sel, last_sel):
    """Compute target weight-mode flags and normalized weights for loop boundaries."""
    first_weighted, last_weighted = _read_boundary_weight_flags(
        fcurve,
        first_idx,
        last_idx,
    )
    try:
        w0 = float(fcurve.KeyGetRightTangentWeight(first_idx))
        w_last = float(fcurve.KeyGetLeftTangentWeight(last_idx))
    except Exception:
        return False, False, None, None

    dt_first, dt_last = _segment_durations(fcurve, first_idx, last_idx)

    if first_sel and not last_sel:
        if not first_weighted:
            return False, False, None, None
        return (
            True,
            True,
            _clamp(w0, MIN_TANGENT_WEIGHT, MAX_TANGENT_WEIGHT),
            _scale_weight(w0, dt_first, dt_last),
        )

    if last_sel and not first_sel:
        if not last_weighted:
            return False, False, None, None
        return (
            True,
            True,
            _scale_weight(w_last, dt_last, dt_first),
            _clamp(w_last, MIN_TANGENT_WEIGHT, MAX_TANGENT_WEIGHT),
        )

    if not first_weighted and not last_weighted:
        return False, False, None, None

    if (
        dt_first is not None
        and dt_last is not None
        and dt_first > EPSILON
        and dt_last > EPSILON
    ):
        target_len = 0.5 * ((w0 * dt_first) + (w_last * dt_last))
        return (
            True,
            True,
            _clamp(target_len / dt_first, MIN_TANGENT_WEIGHT, MAX_TANGENT_WEIGHT),
            _clamp(target_len / dt_last, MIN_TANGENT_WEIGHT, MAX_TANGENT_WEIGHT),
        )

    avg_weight = _clamp(0.5 * (w0 + w_last), MIN_TANGENT_WEIGHT, MAX_TANGENT_WEIGHT)
    return True, True, avg_weight, avg_weight


def _apply_boundary_weights(
    fcurve,
    first_idx,
    last_idx,
    first_weighted,
    last_weighted,
    w_first,
    w_last,
):
    """Apply interior boundary weight modes without corrupting neighbor side flags."""
    try:
        updates = {}
        for idx in (first_idx, last_idx - 1):
            if idx not in updates:
                right_active, next_left_active = weight_mode_sides(
                    fcurve.KeyGetTangentWeightMode(idx),
                    FBTangentWeightMode,
                )
                updates[idx] = [right_active, next_left_active]
        updates[first_idx][0] = bool(first_weighted)
        updates[last_idx - 1][1] = bool(last_weighted)
        for idx, sides in updates.items():
            target_mode = weight_mode_from_sides(
                sides[0],
                sides[1],
                FBTangentWeightMode,
            )
            if fcurve.KeyGetTangentWeightMode(idx) != target_mode:
                fcurve.KeySetTangentWeightMode(idx, target_mode)
    except Exception:
        pass

    try:
        if first_weighted and w_first is not None:
            fcurve.KeySetRightTangentWeight(first_idx, w_first)
        if last_weighted and w_last is not None:
            fcurve.KeySetLeftTangentWeight(last_idx, w_last)
    except Exception:
        pass


def sync_fcurve_loop_tangents(fcurve, match_value=True):
    """Synchronize boundary tangents and optionally values for a single FCurve.

    Identifies key 0 (start) and key N-1 (end):
    - If key 0 is selected and key N-1 is not: propagates key 0 to key N-1.
    - If key N-1 is selected and key 0 is not: propagates key N-1 to key 0.
    - If both or neither are selected: calculates the balanced midpoint slope
      between key 0 right derivative and key N-1 left derivative, and copies
      key 0 value to key N-1.

    Ensures cubic interpolation, sets tangent mode to User, unbreaks tangents,
    and synchronizes weighted handle lengths across segment durations when
    weighted tangents are active.
    """
    try:
        key_count = len(fcurve.Keys)
    except Exception:
        return False

    if key_count < 2:
        return False

    first_idx = 0
    last_idx = key_count - 1

    first_sel = key_is_selected(fcurve, first_idx)
    last_sel = key_is_selected(fcurve, last_idx)

    # Determine master key / source
    if first_sel and not last_sel:
        # Key 0 is master
        target_derivative = _clamp(
            float(fcurve.KeyGetRightDerivative(first_idx)),
            -MAX_DERIVATIVE,
            MAX_DERIVATIVE,
        )
        target_value = float(fcurve.KeyGetValue(first_idx))
        value_dest_idx = last_idx
    elif last_sel and not first_sel:
        # Key N-1 is master
        target_derivative = _clamp(
            float(fcurve.KeyGetLeftDerivative(last_idx)),
            -MAX_DERIVATIVE,
            MAX_DERIVATIVE,
        )
        target_value = float(fcurve.KeyGetValue(last_idx))
        value_dest_idx = first_idx
    else:
        # Both or neither: balanced midpoint slope, start key anchors value
        deriv_0 = float(fcurve.KeyGetRightDerivative(first_idx))
        deriv_last = float(fcurve.KeyGetLeftDerivative(last_idx))
        target_derivative = _balanced_derivative(deriv_0, deriv_last)
        target_value = float(fcurve.KeyGetValue(first_idx))
        value_dest_idx = last_idx

    first_weighted, last_weighted, w_first, w_last = _resolve_weight_plan(
        fcurve,
        first_idx,
        last_idx,
        first_sel,
        last_sel,
    )

    try:
        fcurve.EditBegin()
    except Exception:
        pass

    try:
        # Ensure cubic interpolation so tangent handles exist and drive evaluation
        try:
            cubic_interp = getattr(FBInterpolation, "kFBInterpolationCubic", 2)
            fcurve.KeySetInterpolation(first_idx, cubic_interp)
            fcurve.KeySetInterpolation(last_idx, cubic_interp)
        except Exception:
            pass

        # Match boundary values before finalizing tangents and weights
        if match_value:
            fcurve.KeySetValue(value_dest_idx, target_value)

        # Switch both boundary keys to User mode (manual) to prevent procedural overwrite
        user_mode = getattr(FBTangentMode, "kFBTangentModeUser", 2)
        fcurve.KeySetTangentMode(first_idx, user_mode)
        fcurve.KeySetTangentMode(last_idx, user_mode)

        # Unbreak tangents so handle forms a continuous straight tangent across the key
        fcurve.KeySetTangentBreak(first_idx, False)
        fcurve.KeySetTangentBreak(last_idx, False)

        # Synchronize tangent weight modes and handle durations only when weighted
        _apply_boundary_weights(
            fcurve,
            first_idx,
            last_idx,
            first_weighted,
            last_weighted,
            w_first,
            w_last,
        )

        # Apply synchronized derivatives to both keys
        fcurve.KeySetLeftDerivative(first_idx, target_derivative)
        fcurve.KeySetRightDerivative(first_idx, target_derivative)
        fcurve.KeySetLeftDerivative(last_idx, target_derivative)
        fcurve.KeySetRightDerivative(last_idx, target_derivative)

        return True
    finally:
        try:
            fcurve.EditEnd()
        except Exception:
            pass


def _refresh_fcurves():
    """Trigger scene and Qt FCurve widget updates."""
    try:
        FBSystem().Scene.Evaluate()
    except Exception:
        pass

    try:
        from PySide6 import QtWidgets
    except ImportError:
        try:
            from PySide2 import QtWidgets
        except ImportError:
            return

    app = QtWidgets.QApplication.instance()
    if app is None:
        return
    try:
        widgets = app.allWidgets()
    except Exception:
        widgets = []
    for widget in widgets:
        try:
            if str(widget.accessibleName() or "").strip().lower() == "fcurve":
                widget.update()
        except Exception:
            pass


def sync_selected_fcurves_loop_tangents(match_value=True):
    """Main command entrypoint to synchronize loop tangents on all selected FCurves."""
    undo_mgr = None
    owns_transaction = False
    try:
        undo_mgr = FBUndoManager()
        if not undo_mgr.TransactionIsOpen():
            owns_transaction = bool(undo_mgr.TransactionBegin(TOOL_NAME))
    except Exception:
        undo_mgr = None

    changed_count = 0
    scanned_count = 0

    try:
        curves = collect_visible_fcurves()
        for fcurve in curves:
            scanned_count += 1
            if not fcurve_is_selected(fcurve):
                continue
            if sync_fcurve_loop_tangents(fcurve, match_value=match_value):
                changed_count += 1
    finally:
        if undo_mgr is not None and owns_transaction:
            try:
                undo_mgr.TransactionEnd()
            except Exception:
                pass

    if changed_count > 0:
        _refresh_fcurves()
        print("Success: Synchronized loop tangents on %d FCurve(s)." % changed_count)
    else:
        print("Notice: No selected FCurves with >= 2 keys found. Scanned %d FCurve(s)." % scanned_count)

    return changed_count
