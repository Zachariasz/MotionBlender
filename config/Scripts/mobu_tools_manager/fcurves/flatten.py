"""Interactive bipolar FCurve key-flattening strategy and lossless mutation."""

from __future__ import absolute_import

from .discovery import displayed_curve_records
from .snapshots import capture_selected_keys
from .tangents import EPSILON, TangentSnapshot, clamp


HALF_SWEEP_PIXELS = 260.0
SNAP_INCREMENT = 0.10


def _widget_global_rect(widget):
    rect = widget.rect()
    top_left = widget.mapToGlobal(rect.topLeft())
    return (
        int(top_left.x()),
        int(top_left.y()),
        int(rect.width()),
        int(rect.height()),
    )


def _is_cubic_key(curve, index, key=None):
    """Return False for Linear/Constant keys so their tangents stay untouched."""
    interpolation = None
    try:
        getter = getattr(curve, "KeyGetInterpolation", None)
        if callable(getter):
            interpolation = getter(index)
    except Exception:
        interpolation = None
    if interpolation is None and key is not None:
        try:
            interpolation = getattr(key, "Interpolation", None)
        except Exception:
            interpolation = None
    if interpolation is None:
        return True
    try:
        from pyfbsdk import FBInterpolation

        if interpolation in (
            FBInterpolation.kFBInterpolationLinear,
            FBInterpolation.kFBInterpolationConstant,
        ):
            return False
        if interpolation == FBInterpolation.kFBInterpolationCubic:
            return True
    except Exception:
        pass
    name = str(interpolation).lower()
    if "linear" in name or "constant" in name:
        return False
    return True


def _tangent_mode_enums():
    try:
        from pyfbsdk import FBTangentMode

        return FBTangentMode
    except Exception:
        return None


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


class _NoAxisConstraint(object):
    """No-op constraint so X/Y/Z presses are ignored cleanly by InteractionSession."""

    axis = None

    @staticmethod
    def accepts(_axis):
        return False


class CurveFlattenGroup(object):
    """Selected keys on one visible FCurve ordered by time."""

    def __init__(self, curve, snapshots):
        self.curve = curve
        self.snapshots = tuple(
            sorted(snapshots, key=lambda item: (item.original_time, item.original_index))
        )
        self.first_value = float(self.snapshots[0].original_value)
        self.last_value = float(self.snapshots[-1].original_value)
        selected_indices = set(item.original_index for item in self.snapshots)
        self.inner_sides = {}
        for item in self.snapshots:
            idx = int(item.original_index)
            self.inner_sides[item] = (
                (idx - 1) in selected_indices,
                (idx + 1) in selected_indices,
            )


def eligible_curve_groups(records):
    """Return per-curve groups for visible curves with at least 2 selected keys."""
    snapshots = capture_selected_keys(records)
    by_curve = {}
    curve_order = []
    for snapshot in snapshots:
        if snapshot.property is None:
            continue
        curve = snapshot.curve
        if curve not in by_curve:
            by_curve[curve] = []
            curve_order.append(curve)
        by_curve[curve].append(snapshot)
    groups = []
    for curve in curve_order:
        items = by_curve[curve]
        if len(items) >= 2:
            groups.append(CurveFlattenGroup(curve, items))
    return tuple(groups)


class FlattenMutationService(object):
    """Value-only + inner-tangent mutation with lossless 0% / cancel restore."""

    def __init__(self, groups):
        self.groups = tuple(groups)
        self.snapshots = tuple(
            snapshot for group in self.groups for snapshot in group.snapshots
        )
        self._tangents = {}
        self._cubic_keys = {}
        self._original_weight_modes = {}
        self._original_curve_tcb = {}
        self._dirty = False

        for group in self.groups:
            curve = group.curve
            try:
                key_count = len(curve.Keys)
            except Exception:
                key_count = 0
            weight_modes = []
            tcb_states = []
            for index in range(key_count):
                try:
                    weight_modes.append(curve.KeyGetTangentWeightMode(index))
                except Exception:
                    weight_modes.append(None)
                values = []
                for getter_name in (
                    "KeyGetTCBTension",
                    "KeyGetTCBContinuity",
                    "KeyGetTCBBias",
                ):
                    try:
                        values.append(float(getattr(curve, getter_name)(index)))
                    except Exception:
                        values.append(None)
                tcb_states.append(tuple(values))
            self._original_weight_modes[curve] = tuple(weight_modes)
            self._original_curve_tcb[curve] = tuple(tcb_states)

            for snapshot in group.snapshots:
                is_cubic = _is_cubic_key(
                    curve,
                    snapshot.original_index,
                    snapshot.key,
                )
                self._cubic_keys[snapshot] = is_cubic
                if is_cubic:
                    try:
                        self._tangents[snapshot] = TangentSnapshot(
                            snapshot,
                            snapshot.original_index,
                        )
                    except Exception:
                        pass

    @staticmethod
    def _set_value(curve, index, value):
        try:
            curve.KeySetValue(index, float(value))
            return
        except Exception:
            pass
        curve.Keys[index].Value = float(value)

    @staticmethod
    def _restore_selection(curve, snapshots):
        for snapshot in snapshots:
            index = int(snapshot.original_index)
            expected = bool(snapshot.original_selected)
            try:
                if bool(curve.Keys[index].Selected) == expected:
                    continue
            except Exception:
                pass
            try:
                curve.Keys[index].Selected = expected
                continue
            except Exception:
                pass
            try:
                curve.KeySetSelected(index, expected)
            except Exception:
                pass

    def _apply_tangent_for_factor(
        self,
        curve,
        snapshot,
        flatten_left,
        flatten_right,
        amount,
        tangent_mode_enum,
    ):
        tangent = self._tangents.get(snapshot)
        if tangent is None or tangent_mode_enum is None:
            return
        if not flatten_left and not flatten_right:
            return

        index = int(snapshot.original_index)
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

        # Write independent mode before derivatives when handles differ so a
        # linked write cannot overwrite the opposite handle.
        curve.KeySetTangentMode(index, mode)
        curve.KeySetTangentBreak(index, needs_break)
        curve.KeySetLeftDerivative(index, target_left)
        curve.KeySetRightDerivative(index, target_right)
        tangent.current_left_derivative = target_left
        tangent.current_right_derivative = target_right

    def apply(self, factor):
        """Apply bipolar flatten factor in [-1.0, +1.0].

        factor == 0.0 restores exact original values and tangent modes.
        factor <  0.0 flattens toward each curve's first (left) selected key.
        factor >  0.0 flattens toward each curve's last (right) selected key.
        """
        factor = clamp(factor, -1.0, 1.0)
        amount = abs(factor)
        if amount <= EPSILON:
            if not self._dirty:
                return False
            return self.restore()

        toward_last = factor > 0.0
        tangent_mode_enum = _tangent_mode_enums()
        for group in self.groups:
            curve = group.curve
            target_value = group.last_value if toward_last else group.first_value
            token = _begin_curve_edit(curve)
            try:
                for snapshot in group.snapshots:
                    index = int(snapshot.original_index)
                    new_value = snapshot.original_value + (
                        amount * (target_value - snapshot.original_value)
                    )
                    self._set_value(curve, index, new_value)
                    snapshot.current_value = float(new_value)

                    if self._cubic_keys.get(snapshot, False):
                        flatten_left, flatten_right = group.inner_sides[snapshot]
                        try:
                            self._apply_tangent_for_factor(
                                curve,
                                snapshot,
                                flatten_left,
                                flatten_right,
                                amount,
                                tangent_mode_enum,
                            )
                        except Exception:
                            pass
            finally:
                _end_curve_edit(curve, token)
                self._restore_selection(curve, group.snapshots)

        self._dirty = True
        return True

    def restore(self):
        """Losslessly restore original key values, tangent modes, and selection."""
        tangent_mode_enum = _tangent_mode_enums()
        for group in self.groups:
            curve = group.curve
            token = _begin_curve_edit(curve)
            try:
                for snapshot in group.snapshots:
                    index = int(snapshot.original_index)
                    self._set_value(curve, index, snapshot.original_value)
                    snapshot.current_value = float(snapshot.original_value)

                curve_tangents = [
                    (snapshot, self._tangents[snapshot])
                    for snapshot in group.snapshots
                    if snapshot in self._tangents
                ]
                if curve_tangents and tangent_mode_enum is not None:
                    try:
                        # Break first so writing left/right derivatives never
                        # overwrites the opposite side before mode restore.
                        for snapshot, _tangent in curve_tangents:
                            idx = int(snapshot.original_index)
                            curve.KeySetTangentMode(
                                idx,
                                tangent_mode_enum.kFBTangentModeBreak,
                            )
                            curve.KeySetTangentBreak(idx, True)
                        for snapshot, tangent in curve_tangents:
                            idx = int(snapshot.original_index)
                            curve.KeySetLeftDerivative(
                                idx,
                                tangent.original_left_derivative,
                            )
                            curve.KeySetRightDerivative(
                                idx,
                                tangent.original_right_derivative,
                            )
                            for setter_name, value in tangent.optional_attributes.values():
                                try:
                                    getattr(curve, setter_name)(idx, value)
                                except Exception:
                                    pass
                        for idx, mode in enumerate(
                            self._original_weight_modes.get(curve, ())
                        ):
                            if mode is not None:
                                try:
                                    curve.KeySetTangentWeightMode(idx, mode)
                                except Exception:
                                    pass
                        for idx, values in enumerate(
                            self._original_curve_tcb.get(curve, ())
                        ):
                            for setter_name, value in zip(
                                (
                                    "KeySetTCBTension",
                                    "KeySetTCBContinuity",
                                    "KeySetTCBBias",
                                ),
                                values,
                            ):
                                if value is None:
                                    continue
                                try:
                                    getattr(curve, setter_name)(idx, value)
                                except Exception:
                                    pass
                        for snapshot, tangent in curve_tangents:
                            idx = int(snapshot.original_index)
                            curve.KeySetTangentBreak(
                                idx,
                                tangent.original_tangent_break,
                            )
                            curve.KeySetTangentMode(
                                idx,
                                tangent.original_tangent_mode,
                            )
                            tangent.current_left_derivative = (
                                tangent.original_left_derivative
                            )
                            tangent.current_right_derivative = (
                                tangent.original_right_derivative
                            )
                    except Exception:
                        pass
            finally:
                _end_curve_edit(curve, token)
                self._restore_selection(curve, group.snapshots)

        self._dirty = False
        return True


class FCurveFlattenStrategy(object):
    """Bipolar (-100% First Key .. 0% Original .. +100% Last Key) slider strategy."""

    undo_label = "Flatten FCurve Keys"

    def __init__(self, context, widget=None, overlay_geometry=None):
        self.context = context
        self.widget = widget
        self.constraint = _NoAxisConstraint()
        self.records = ()
        self.groups = ()
        self.snapshots = ()
        self.mutation = None
        self.current_factor = 0.0
        self.segment_factor = 0.0
        self._ignore_initial_precision = False
        self._initial_segment_started = False
        self._flip_generation = 0
        self._last_applied_factor = None
        self._overlay_geometry = (
            tuple(int(v) for v in overlay_geometry)
            if overlay_geometry is not None
            else None
        )

    def capture(self, session):
        self.records = displayed_curve_records(self.context)
        self.groups = eligible_curve_groups(self.records)
        if not self.groups:
            return False
        self.snapshots = tuple(
            snapshot for group in self.groups for snapshot in group.snapshots
        )
        self.mutation = FlattenMutationService(self.groups)
        if self._overlay_geometry is None and self.widget is not None:
            try:
                self._overlay_geometry = _widget_global_rect(self.widget)
            except Exception:
                self._overlay_geometry = None
        if self._overlay_geometry is None:
            getter = getattr(
                self.context,
                "current_ui_surface_geometry",
                None,
            )
            if callable(getter):
                geom = getter("fcurve")
                if geom is not None:
                    self._overlay_geometry = tuple(int(v) for v in geom)
        if self._overlay_geometry is None:
            return False
        self.current_factor = 0.0
        self.segment_factor = 0.0
        self._last_applied_factor = 0.0
        return True

    def undo_properties(self):
        unique = {}
        for snapshot in self.snapshots:
            if snapshot.property is not None:
                unique[id(snapshot.property)] = snapshot.property
        return tuple(unique.values())

    def undo_models(self):
        return ()

    def overlay_rect(self):
        getter = getattr(
            self.context,
            "current_ui_surface_geometry",
            None,
        )
        if callable(getter):
            current_geometry = getter("fcurve")
            if current_geometry is not None:
                self._overlay_geometry = tuple(int(v) for v in current_geometry)
        if self._overlay_geometry is None and self.widget is not None:
            self._overlay_geometry = _widget_global_rect(self.widget)
        if self._overlay_geometry is None:
            raise RuntimeError("FCurve overlay geometry was not captured")
        return self._overlay_geometry

    def begin_segment(self, session):
        self.segment_factor = float(self.current_factor)
        if not self._initial_segment_started:
            self._initial_segment_started = True
            # Shift+V launches while Shift is physically held; suppress
            # Precision mode until that initial Shift press is released.
            self._ignore_initial_precision = bool(
                getattr(session, "precision_active", False)
            )

    def rebase(self, session):
        self.segment_factor = float(self.current_factor)

    def _effective_precision(self, session):
        if not bool(getattr(session, "precision_active", False)):
            self._ignore_initial_precision = False
            return False
        return not self._ignore_initial_precision

    def _precision_multiplier(self, session):
        if self._effective_precision(session):
            return float(session.policy.precision_multiplier)
        return 1.0

    def handles_key(self, session, payload):
        return str(payload.get("key") or "").upper() == "TAB"

    def handle_key_press(self, session, payload):
        if str(payload.get("key") or "").upper() == "TAB":
            self._flip_generation += 1
            if session.numeric.active:
                session.numeric.feed("MINUS", "-")
            else:
                self.current_factor = -float(self.current_factor)
                if abs(self.current_factor) <= EPSILON:
                    self.current_factor = 0.0
                self.segment_factor = float(self.current_factor)

    def input_signature(self, session, payload):
        cursor = payload.get(
            "cursor",
            session.context.input.cursor_position(),
        )
        return (
            round(float(cursor[0]), 3),
            self._effective_precision(session),
            bool(session.snap_active),
            session.numeric.text,
            self._flip_generation,
        )

    def _compute_factor(self, session, payload):
        numeric = session.numeric.value
        if numeric is not None:
            return clamp(float(numeric) / 100.0, -1.0, 1.0)

        cursor = payload.get(
            "cursor",
            session.context.input.cursor_position(),
        )
        cursor_x = float(cursor[0])
        anchor_x = float(session.segment_anchor[0])
        multiplier = self._precision_multiplier(session)
        delta = ((cursor_x - anchor_x) / HALF_SWEEP_PIXELS) * multiplier
        raw = float(self.segment_factor) + delta

        # Dead-zone-free clamping: pulling the anchor at +/-100% ensures an
        # immediate response the instant the user reverses mouse direction.
        if raw > 1.0:
            raw = 1.0
            self.segment_factor = 1.0
            session.segment_anchor = (cursor_x, float(cursor[1]))
        elif raw < -1.0:
            raw = -1.0
            self.segment_factor = -1.0
            session.segment_anchor = (cursor_x, float(cursor[1]))

        factor = raw
        if session.snap_active:
            factor = clamp(
                round(factor / SNAP_INCREMENT) * SNAP_INCREMENT,
                -1.0,
                1.0,
            )
        if abs(factor) <= 0.0001:
            factor = 0.0
        return factor

    def preview(self, session, payload):
        self.overlay_rect()
        factor = self._compute_factor(session, payload)
        self.current_factor = factor

        if (
            self._last_applied_factor is not None
            and abs(factor - self._last_applied_factor) <= EPSILON
        ):
            return False

        changed = self.mutation.apply(factor)
        self._last_applied_factor = factor
        if not changed:
            return False
        self._refresh_views()
        return False

    def commit(self, session):
        return None

    def can_commit(self, session):
        return True

    def cancel(self, session):
        if self.mutation is not None:
            self.mutation.restore()
            self._last_applied_factor = 0.0
        self.current_factor = 0.0
        self._refresh_views()

    def close(self, session):
        return None

    def _refresh_views(self):
        if self.widget is not None:
            try:
                self.widget.update()
            except Exception:
                pass
        callback = getattr(
            self.context.evaluation,
            "request_fcurve",
            None,
        )
        if callable(callback):
            callback()
        else:
            self.context.evaluation.request()

    @staticmethod
    def _format_percent(factor, precision=False):
        percent = float(factor) * 100.0
        if abs(percent) < (0.05 if precision else 0.5):
            return "0%"
        sign = "+" if percent > 0.0 else ""
        if precision:
            return "%s%.1f%%" % (sign, percent)
        return "%s%d%%" % (sign, int(round(percent)))

    def status(self, session):
        precision = self._effective_precision(session)
        factor = float(self.current_factor)
        if factor < -EPSILON:
            title = "Flatten \u2190 First Key"
        elif factor > EPSILON:
            title = "Flatten \u2192 Last Key"
        else:
            title = "Flatten Keys"

        percent_text = self._format_percent(factor, precision=precision)
        return {
            "text": "",
            "slider": {
                "mode": "bipolar",
                "title": title,
                "factor": factor,
                "percent_text": percent_text,
                "left_label": "First (-100%)",
                "center_label": "0%",
                "right_label": "Last (+100%)",
                "precision": precision,
                "snap": bool(session.snap_active),
                "numeric_text": str(session.numeric.text or ""),
                "hint": (
                    "LMB/Enter: Confirm  \u2022  RMB/Esc: Cancel  \u2022  "
                    "Shift: Precision  \u2022  Ctrl: Snap 10%  \u2022  Tab: Flip"
                ),
            },
            "_overlay_rect": self._overlay_geometry,
        }
