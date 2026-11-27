"""Interactive modal strategy for Stabilize Contacts (Foot Lock)."""

from __future__ import absolute_import

from .contact_lock import (
    ContactAxisConstraint,
    ContactLockMutationService,
    DEFAULT_SENSITIVITY,
    DETECTION_MODES,
    MAX_SENSITIVITY,
    MIN_SENSITIVITY,
    Y_TARGETS,
    capture_contact_targets,
)
from .discovery import displayed_curve_records, find_visible_fcurve_surface
from .feather import frame_ticks_for_context
from .tangents import EPSILON, clamp
from .view_transform import FCurveViewTransform


DRAG_PIXELS_FOR_FULL_STRENGTH = 240.0
SNAP_INCREMENT = 0.10
WHEEL_BASE_FACTOR = 1.20
WHEEL_CTRL_FACTOR = 1.50
WHEEL_SHIFT_FACTOR = 1.05

Y_TARGET_LABELS = {
    "floor_zero": "FLOOR",
    "zone_min": "MIN Y",
    "zone_median": "MEDIAN",
    "first_key": "FIRST",
}

DETECTION_MODE_LABELS = {
    "auto": "AUTO",
    "3d": "3D",
    "per_axis": "AXIS",
}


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


def _format_sensitivity(value):
    val = float(value)
    if val >= 10.0:
        return "%.1f" % val
    if val >= 1.0:
        return "%.2f" % val
    return "%.2f" % val


def _format_floor_y(value):
    val = float(value)
    if abs(val) < 1e-4:
        return "0"
    if abs(val - round(val)) < 1e-4:
        return "%d" % int(round(val))
    return "%.1f" % val


class ContactLockStrategy(object):
    """Modal drag + mouse-wheel strategy for stabilizing contact plateaus."""

    undo_label = "Stabilize Contacts (Foot Lock)"

    def __init__(
        self,
        context,
        domain="viewer",
        widget=None,
        overlay_geometry=None,
    ):
        self.context = context
        self.domain = str(domain or "viewer").lower()
        self.widget = widget
        self.constraint = ContactAxisConstraint()
        self.targets = ()
        self.mutation = None
        self.transform = None
        self.frame_ticks = 1

        self.sensitivity = DEFAULT_SENSITIVITY
        self.y_target = "floor_zero"
        self.floor_y = 0.0
        self.xz_target = "zone_median"
        self.detection_mode = "auto"
        self.min_frames = 3
        self.edge_feather_frames = 2
        self.include_rotation = False

        self.strength = 0.0
        self.segment_strength = 0.0
        self._wheel_remainder = 0.0
        self._state_generation = 0
        self._last_applied_signature = None
        self._overlay_geometry = (
            tuple(int(v) for v in overlay_geometry)
            if overlay_geometry is not None
            else None
        )

    def _load_settings(self):
        settings = dict(getattr(self.context, "fcurves_settings", {}) or {})
        self.sensitivity = clamp(
            float(settings.get("contact_sensitivity", DEFAULT_SENSITIVITY)),
            MIN_SENSITIVITY,
            MAX_SENSITIVITY,
        )
        y_target = str(
            settings.get("contact_y_target", "floor_zero") or "floor_zero"
        ).strip().lower()
        self.y_target = y_target if y_target in Y_TARGETS else "floor_zero"
        try:
            self.floor_y = float(settings.get("contact_floor_y", 0.0))
        except (TypeError, ValueError):
            self.floor_y = 0.0
        xz_target = str(
            settings.get("contact_xz_target", "zone_median") or "zone_median"
        ).strip().lower()
        self.xz_target = (
            xz_target
            if xz_target in ("zone_median", "zone_mean", "first_key")
            else "zone_median"
        )
        detection_mode = str(
            settings.get("contact_detection_mode", "auto") or "auto"
        ).strip().lower()
        self.detection_mode = (
            detection_mode if detection_mode in DETECTION_MODES else "auto"
        )
        self.min_frames = max(
            2,
            min(60, int(settings.get("contact_min_frames", 3))),
        )
        self.edge_feather_frames = max(
            0,
            min(20, int(settings.get("contact_edge_feather_frames", 2))),
        )
        self.include_rotation = bool(
            settings.get("contact_include_rotation", False)
        )

    def _resolve_surface_geometry(self):
        if self._overlay_geometry is None and _valid_widget(self.widget):
            try:
                self._overlay_geometry = _widget_global_rect(self.widget)
            except Exception:
                self._overlay_geometry = None
        for domain in (self.domain, "viewer", "fcurve"):
            if self._overlay_geometry is not None:
                break
            getter = getattr(self.context, "current_ui_surface_geometry", None)
            if callable(getter):
                try:
                    geom = getter(domain)
                    if geom is not None:
                        self._overlay_geometry = tuple(int(v) for v in geom)
                        break
                except Exception:
                    pass
            finder = getattr(self.context, "find_ui_surface_geometry", None)
            if callable(finder):
                try:
                    geom = finder(domain)
                    if geom is not None:
                        self._overlay_geometry = tuple(int(v) for v in geom)
                        break
                except Exception:
                    pass
        return self._overlay_geometry

    def capture(self, session):
        self._load_settings()
        self.targets = capture_contact_targets(self.context)
        if not self.targets:
            return False

        self.frame_ticks = frame_ticks_for_context(self.context)
        self.mutation = ContactLockMutationService(
            self.targets,
            self.frame_ticks,
        )
        self.mutation.detect(
            active_axes=self.constraint.active_axes,
            sensitivity=self.sensitivity,
            detection_mode=self.detection_mode,
            min_frames=self.min_frames,
        )

        if self.domain == "fcurve":
            if not _valid_widget(self.widget):
                reacquired = find_visible_fcurve_surface(self.context)
                if _valid_widget(reacquired):
                    self.widget = reacquired
            if _valid_widget(self.widget):
                try:
                    self._overlay_geometry = _widget_global_rect(self.widget)
                except Exception:
                    pass
                try:
                    records = displayed_curve_records(self.context)
                    self.transform = FCurveViewTransform.capture(
                        self.context,
                        self.widget,
                        records,
                        (),
                    )
                except Exception:
                    self.transform = None
                if not _valid_widget(self.widget):
                    reacquired = find_visible_fcurve_surface(self.context)
                    if _valid_widget(reacquired):
                        self.widget = reacquired
                        self._overlay_geometry = _widget_global_rect(reacquired)
                        if hasattr(session, "invocation") and isinstance(
                            session.invocation, dict
                        ):
                            session.invocation["surface"] = reacquired

        if self._resolve_surface_geometry() is None:
            return False

        self.strength = 0.0
        self.segment_strength = 0.0
        self._last_applied_signature = None
        return True

    def undo_properties(self):
        unique = {}
        for target in self.targets:
            for cap in target.all_captured_curves():
                if cap.property is not None:
                    unique[id(cap.property)] = cap.property
        return tuple(unique.values())

    def undo_models(self):
        unique = {}
        for target in self.targets:
            if target.model is not None:
                unique[id(target.model)] = target.model
        return tuple(unique.values())

    def overlay_rect(self):
        getter = getattr(self.context, "current_ui_surface_geometry", None)
        if callable(getter):
            try:
                current = getter(self.domain)
                if current is not None:
                    self._overlay_geometry = tuple(int(v) for v in current)
            except Exception:
                pass
        if self._overlay_geometry is None and _valid_widget(self.widget):
            self._overlay_geometry = _widget_global_rect(self.widget)
        if self._overlay_geometry is None:
            raise RuntimeError("Contact Lock overlay geometry was not captured")
        return self._overlay_geometry

    def begin_segment(self, session):
        del session
        self.segment_strength = float(self.strength)

    def rebase(self, session):
        self.begin_segment(session)

    def restart_for_axis(self, session, payload):
        del session
        axis = str(payload.get("key") or "").lower()
        if payload.get("shift"):
            self.constraint.apply_shift_override(axis)
        self._state_generation += 1

    def handles_key(self, session, payload):
        del session
        key = str(payload.get("key") or "").upper()
        return key in ("R", "F", "D", "UP", "DOWN", "[", "]", "91", "93")

    def handle_key_press(self, session, payload):
        del session
        key = str(payload.get("key") or "").upper()
        if key == "R":
            self.include_rotation = not self.include_rotation
            self._state_generation += 1
        elif key == "F":
            idx = Y_TARGETS.index(self.y_target) if self.y_target in Y_TARGETS else 0
            self.y_target = Y_TARGETS[(idx + 1) % len(Y_TARGETS)]
            self._state_generation += 1
        elif key == "D":
            idx = (
                DETECTION_MODES.index(self.detection_mode)
                if self.detection_mode in DETECTION_MODES
                else 0
            )
            self.detection_mode = DETECTION_MODES[
                (idx + 1) % len(DETECTION_MODES)
            ]
            self._state_generation += 1
        elif key in ("UP", "]", "93"):
            self._adjust_sensitivity(
                1,
                control=bool(payload.get("control")),
                shift=bool(payload.get("shift")),
            )
        elif key in ("DOWN", "[", "91"):
            self._adjust_sensitivity(
                -1,
                control=bool(payload.get("control")),
                shift=bool(payload.get("shift")),
            )

    def _adjust_sensitivity(self, notches, control=False, shift=False):
        if not notches:
            return False
        if control:
            factor = WHEEL_CTRL_FACTOR
        elif shift:
            factor = WHEEL_SHIFT_FACTOR
        else:
            factor = WHEEL_BASE_FACTOR
        previous = self.sensitivity
        updated = previous * (factor ** float(notches))
        updated = round(clamp(updated, MIN_SENSITIVITY, MAX_SENSITIVITY), 3)
        if abs(updated - previous) < 1e-4:
            if notches > 0 and previous < MAX_SENSITIVITY:
                updated = min(MAX_SENSITIVITY, round(previous + 0.01, 3))
            elif notches < 0 and previous > MIN_SENSITIVITY:
                updated = max(MIN_SENSITIVITY, round(previous - 0.01, 3))
        if abs(updated - previous) < 1e-6:
            return False
        self.sensitivity = updated
        self._state_generation += 1
        return True

    def handle_wheel(self, session, payload):
        del session
        delta = int(payload.get("wheel_delta") or 0)
        if not delta:
            return False
        self._wheel_remainder += float(delta)
        notches = int(self._wheel_remainder / 120.0)
        if not notches:
            return False
        self._wheel_remainder -= float(notches * 120)
        return self._adjust_sensitivity(
            notches,
            control=bool(payload.get("control")),
            shift=bool(payload.get("shift")),
        )

    def input_signature(self, session, payload):
        cursor = payload.get("cursor", session.context.input.cursor_position())
        return (
            round(float(cursor[0]), 3),
            bool(session.precision_active),
            bool(session.snap_active),
            session.numeric.text,
            self.constraint.ordered_axes,
            round(self.sensitivity, 4),
            self.y_target,
            self.detection_mode,
            bool(self.include_rotation),
            self._state_generation,
        )

    def _compute_strength(self, session, payload):
        numeric = session.numeric.value
        if numeric is not None:
            val = float(numeric)
            if val > 1.0 or (abs(val) > 0.0 and "." not in session.numeric.text):
                val *= 0.01
            return clamp(val, 0.0, 1.0)

        cursor = payload.get("cursor", session.context.input.cursor_position())
        cursor_x = float(cursor[0])
        anchor_x = float(session.segment_anchor[0])
        delta = (
            (cursor_x - anchor_x) / DRAG_PIXELS_FOR_FULL_STRENGTH
        ) * float(session.precision_multiplier)
        raw = float(self.segment_strength) + delta

        # Dead-zone-free clamping at 0% and 100%
        if raw > 1.0:
            raw = 1.0
            self.segment_strength = 1.0
            session.segment_anchor = (cursor_x, float(cursor[1]))
        elif raw < 0.0:
            raw = 0.0
            self.segment_strength = 0.0
            session.segment_anchor = (cursor_x, float(cursor[1]))

        strength = raw
        if session.snap_active:
            strength = clamp(
                round(strength / SNAP_INCREMENT) * SNAP_INCREMENT,
                0.0,
                1.0,
            )
        if abs(strength) <= 0.0001:
            strength = 0.0
        return strength

    def preview(self, session, payload):
        if self.mutation is None:
            return False
        self.overlay_rect()
        strength = self._compute_strength(session, payload)
        self.strength = strength

        apply_sig = (
            round(strength, 5),
            self.constraint.ordered_axes,
            round(self.sensitivity, 4),
            self.y_target,
            round(self.floor_y, 4),
            self.xz_target,
            self.detection_mode,
            self.min_frames,
            self.edge_feather_frames,
            bool(self.include_rotation),
        )
        if apply_sig == self._last_applied_signature:
            return False

        changed = self.mutation.apply(
            strength=strength,
            active_axes=self.constraint.active_axes,
            sensitivity=self.sensitivity,
            y_target=self.y_target,
            floor_y=self.floor_y,
            xz_target=self.xz_target,
            detection_mode=self.detection_mode,
            min_frames=self.min_frames,
            edge_feather_frames=self.edge_feather_frames,
            include_rotation=self.include_rotation,
        )
        self._last_applied_signature = apply_sig
        if changed:
            self._refresh_views()
        return False

    def _refresh_views(self):
        if _valid_widget(self.widget):
            try:
                self.widget.update()
            except Exception:
                pass
        # Request full coalesced scene evaluation so 3D Viewer & FCurves update together
        self.context.evaluation.request()

    def commit(self, session):
        del session
        if self.mutation is not None and self.strength > EPSILON:
            self.mutation.select_flattened_keys()
        try:
            import builtins

            manager = getattr(
                builtins,
                "_motionbuilder_tools_manager",
                None,
            )
            updater = getattr(manager, "update_fcurves_settings", None)
            if callable(updater):
                updater(
                    {"contact_sensitivity": round(float(self.sensitivity), 3)}
                )
        except Exception:
            pass
        self._refresh_views()

    def can_commit(self, session):
        del session
        return True

    def cancel(self, session):
        del session
        if self.mutation is not None:
            self.mutation.restore()
            self._last_applied_signature = None
        self.strength = 0.0
        self._refresh_views()

    def close(self, session):
        del session

    @staticmethod
    def _format_percent(strength, precision=False):
        percent = float(strength) * 100.0
        if percent < (0.05 if precision else 0.5):
            return "0%"
        if precision:
            return "%.1f%%" % percent
        return "%d%%" % int(round(percent))

    def _fcurve_overlay_elements(self):
        if (
            self.domain != "fcurve"
            or self.transform is None
            or self.mutation is None
        ):
            return (), ()
        plot_left, plot_top, plot_right, plot_bottom = self.transform.plot_rect
        zones = []
        for t0, t1 in self.mutation.active_zone_time_spans():
            x0 = max(plot_left, self.transform.time_to_local_x(t0))
            x1 = min(plot_right, self.transform.time_to_local_x(t1))
            if x1 > x0:
                zones.append(
                    (
                        float(x0),
                        float(plot_top),
                        float(x1 - x0),
                        float(plot_bottom - plot_top),
                    )
                )
        pts = []
        for t_ticks, val in self.mutation.active_zone_points(
            self.constraint.active_axes,
            include_rotation=self.include_rotation,
        ):
            px, py = self.transform.key_local_point(t_ticks, val)
            if plot_left <= px <= plot_right and plot_top <= py <= plot_bottom:
                pts.append((float(px), float(py)))
        return tuple(zones), tuple(pts)

    def status(self, session):
        precision = bool(getattr(session, "precision_active", False))
        percent_text = self._format_percent(self.strength, precision=precision)
        zone_count = (
            int(self.mutation.last_zone_count)
            if self.mutation is not None
            else 0
        )
        key_count = (
            int(self.mutation.last_affected_keys)
            if self.mutation is not None
            else 0
        )

        if self.y_target == "floor_zero":
            y_badge = "Y: GLOBAL %s" % _format_floor_y(self.floor_y)
        else:
            y_badge = "Y: %s" % Y_TARGET_LABELS.get(self.y_target, "MEDIAN")

        custom_badges = [
            (self.constraint.label, self.constraint.badge_color),
        ]
        if self.include_rotation:
            custom_badges.append(("ROT ON", (245, 165, 80, 235)))
        if "y" in self.constraint.active_axes:
            custom_badges.append((y_badge, (110, 210, 145, 225)))
        custom_badges.append(
            (
                "DETECT: %s"
                % DETECTION_MODE_LABELS.get(self.detection_mode, "AUTO"),
                (155, 175, 215, 220),
            )
        )

        subtitle = (
            "Sensitivity: %s cm/f  \u2022  Zones: %d  \u2022  Keys: %d"
            % (
                _format_sensitivity(self.sensitivity),
                zone_count,
                key_count,
            )
        )
        zones, points = self._fcurve_overlay_elements()

        return {
            "text": "",
            "feather_zones": zones,
            "zone_color": self.constraint.zone_color,
            "highlight_points": points,
            "slider": {
                "mode": "unipolar",
                "title": "Stabilize Contacts",
                "subtitle": subtitle,
                "factor": float(self.strength),
                "percent_text": percent_text,
                "left_label": "0%",
                "right_label": "100%",
                "accent_color": self.constraint.badge_color,
                "custom_badges": tuple(custom_badges),
                "precision": precision,
                "snap": bool(session.snap_active),
                "numeric_text": str(session.numeric.text or ""),
                "hint": (
                    "Drag: Strength  \u2022  Wheel: Sensitivity  \u2022  "
                    "X/Y/Z (Shift): Axis  \u2022  R: Rot  \u2022  F: Y-Target  \u2022  D: Detect"
                ),
            },
            "_overlay_rect": self._overlay_geometry,
        }
