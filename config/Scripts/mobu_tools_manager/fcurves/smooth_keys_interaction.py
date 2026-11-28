"""Interactive bipolar FCurve Smooth / Sharpen Selected Keys strategy."""

from __future__ import absolute_import

from .discovery import displayed_curve_records, find_visible_fcurve_surface
from .flatten import _NoAxisConstraint, _widget_global_rect
from .smooth_keys import SmoothKeysMutationService, eligible_smooth_groups
from .tangents import EPSILON, clamp
from .view_transform import FCurveViewTransform


HALF_SWEEP_PIXELS = 240.0
SNAP_INCREMENT = 0.10

SMOOTH_ACCENT_COLOR = (76, 178, 224)
SHARPEN_ACCENT_COLOR = (238, 152, 72)
ZONE_SMOOTH_COLOR = (75, 175, 240)
ZONE_SHARPEN_COLOR = (240, 155, 75)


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


class FCurveSmoothKeysStrategy(object):
    """Bipolar (-100% Sharpen .. 0% Original .. +100% Smooth) slider strategy."""

    undo_label = "Smooth Selected FCurve Keys"

    def __init__(self, context, widget=None, overlay_geometry=None):
        self.context = context
        self.widget = widget
        self.constraint = _NoAxisConstraint()
        self.records = ()
        self.groups = ()
        self.snapshots = ()
        self.mutation = None
        self.transform = None
        self.mode = "hermite"
        self.edge_tension = 1.0
        self.auto_tangents = True
        self.current_factor = 0.0
        self.segment_factor = 0.0
        self._wheel_remainder = 0.0
        self._mode_generation = 0
        self._settings_dirty = False
        self._last_applied_state = None
        self._overlay_geometry = (
            tuple(int(v) for v in overlay_geometry)
            if overlay_geometry is not None
            else None
        )

    def capture(self, session):
        settings = dict(getattr(self.context, "fcurves_settings", {}) or {})
        mode = str(settings.get("smooth_keys_mode", "hermite") or "hermite").strip().lower()
        self.mode = mode if mode in ("hermite", "linear") else "hermite"
        try:
            self.edge_tension = clamp(
                float(settings.get("smooth_keys_tension", 1.0)),
                0.0,
                1.0,
            )
        except (TypeError, ValueError):
            self.edge_tension = 1.0
        self.auto_tangents = bool(settings.get("smooth_keys_auto_tangents", True))

        self.records = displayed_curve_records(self.context)
        self.groups = eligible_smooth_groups(self.records)
        if not self.groups:
            return False
        self.snapshots = tuple(
            snap for group in self.groups for snap in group.interior_snapshots
        )
        if not self.snapshots:
            return False

        self.mutation = SmoothKeysMutationService(self.groups)
        self._wheel_remainder = 0.0
        self._settings_dirty = False

        if not _valid_widget(self.widget) and self._overlay_geometry is None:
            reacquired = find_visible_fcurve_surface(self.context)
            if _valid_widget(reacquired):
                self.widget = reacquired

        if self._overlay_geometry is None and _valid_widget(self.widget):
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

        if _valid_widget(self.widget):
            try:
                self.transform = FCurveViewTransform.capture(
                    self.context,
                    self.widget,
                    self.records,
                    (),
                )
            except Exception:
                self.transform = None
            if not _valid_widget(self.widget):
                reacquired = find_visible_fcurve_surface(self.context)
                if _valid_widget(reacquired):
                    self.widget = reacquired
                    self._overlay_geometry = _widget_global_rect(reacquired)
                    if self.transform is not None:
                        try:
                            self.context.graph_transforms.put(
                                reacquired,
                                self.transform,
                            )
                        except Exception:
                            pass
                    if hasattr(session, "invocation") and isinstance(
                        session.invocation, dict
                    ):
                        session.invocation["surface"] = reacquired

        self.current_factor = 0.0
        self.segment_factor = 0.0
        self._last_applied_state = (
            0.0,
            self.mode,
            round(self.edge_tension, 4),
            bool(self.auto_tangents),
        )
        return True

    def undo_properties(self):
        unique = {}
        for group in self.groups:
            if group.property is not None:
                unique[id(group.property)] = group.property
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
        if self._overlay_geometry is None and _valid_widget(self.widget):
            self._overlay_geometry = _widget_global_rect(self.widget)
        if self._overlay_geometry is None:
            raise RuntimeError("FCurve overlay geometry was not captured")
        return self._overlay_geometry

    def begin_segment(self, session):
        del session
        self.segment_factor = float(self.current_factor)

    def rebase(self, session):
        del session
        self.segment_factor = float(self.current_factor)

    def handles_key(self, session, payload):
        del session
        key = str(payload.get("key") or "").upper()
        if key in ("M", "TAB", "T"):
            return True
        if self.mode == "hermite":
            return key in ("UP", "DOWN", "[", "]", "91", "93")
        return False

    def handle_key_press(self, session, payload):
        del session
        key = str(payload.get("key") or "").upper()
        if key in ("M", "TAB"):
            self.mode = "linear" if self.mode == "hermite" else "hermite"
            self._mode_generation += 1
            self._settings_dirty = True
        elif key == "T":
            self.auto_tangents = not self.auto_tangents
            self._mode_generation += 1
            self._settings_dirty = True
        elif self.mode == "hermite":
            if key in ("UP", "]", "93"):
                self.edge_tension = round(min(1.0, self.edge_tension + 0.05), 4)
                self._settings_dirty = True
            elif key in ("DOWN", "[", "91"):
                self.edge_tension = round(max(0.0, self.edge_tension - 0.05), 4)
                self._settings_dirty = True

    def handle_wheel(self, session, payload):
        del session
        if self.mode != "hermite":
            return False
        delta = int(payload.get("wheel_delta") or 0)
        if not delta:
            return False
        self._wheel_remainder += float(delta)
        notches = int(self._wheel_remainder / 120.0)
        if not notches:
            return False
        self._wheel_remainder -= float(notches * 120)
        step = 0.15 if payload.get("control") else 0.05
        previous = self.edge_tension
        self.edge_tension = round(
            clamp(self.edge_tension + (notches * step), 0.0, 1.0),
            4,
        )
        changed = abs(self.edge_tension - previous) > EPSILON
        if changed:
            self._settings_dirty = True
        return changed

    def input_signature(self, session, payload):
        cursor = payload.get(
            "cursor",
            session.context.input.cursor_position(),
        )
        return (
            round(float(cursor[0]), 3),
            bool(session.precision_active),
            bool(session.snap_active),
            session.numeric.text,
            self.mode,
            round(self.edge_tension, 4),
            bool(self.auto_tangents),
            self._mode_generation,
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
        delta = (
            (cursor_x - anchor_x) / HALF_SWEEP_PIXELS
        ) * float(session.precision_multiplier)
        raw = float(self.segment_factor) + delta

        # Dead-zone-free clamping at +/-100% so direction reversals respond immediately.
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
        if self.mutation is None:
            return False
        self.overlay_rect()
        factor = self._compute_factor(session, payload)
        self.current_factor = factor
        state = (
            round(factor, 6),
            self.mode,
            round(self.edge_tension, 4),
            bool(self.auto_tangents),
        )
        if state == self._last_applied_state:
            return False

        changed = self.mutation.apply(
            factor,
            mode=self.mode,
            edge_tension=self.edge_tension,
            auto_tangents=self.auto_tangents,
        )
        self._last_applied_state = state
        if changed:
            self._refresh_views()
        return False

    def commit(self, session):
        del session
        if self._settings_dirty:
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
                        {
                            "smooth_keys_mode": str(self.mode),
                            "smooth_keys_tension": round(
                                float(self.edge_tension), 4
                            ),
                            "smooth_keys_auto_tangents": bool(
                                self.auto_tangents
                            ),
                        }
                    )
            except Exception:
                pass
        self._refresh_views()
        return None

    def can_commit(self, session):
        del session
        return True

    def cancel(self, session):
        del session
        if self.mutation is not None:
            self.mutation.restore()
            self._last_applied_state = (
                0.0,
                self.mode,
                round(self.edge_tension, 4),
                bool(self.auto_tangents),
            )
        self.current_factor = 0.0
        self._refresh_views()

    def close(self, session):
        del session
        return None

    def _refresh_views(self):
        if _valid_widget(self.widget):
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

    def _overlay_highlights(self):
        if self.transform is None or self.mutation is None:
            return (), ()
        plot_left, plot_top, plot_right, plot_bottom = self.transform.plot_rect
        zones = []
        for t0, t1 in self.mutation.preview_zones():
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
        points = []
        for t_ticks, val in self.mutation.interior_points():
            px, py = self.transform.key_local_point(t_ticks, val)
            if plot_left <= px <= plot_right and plot_top <= py <= plot_bottom:
                points.append((float(px), float(py)))
        return tuple(zones), tuple(points)

    def status(self, session):
        precision = bool(getattr(session, "precision_active", False))
        factor = float(self.current_factor)
        percent_text = self._format_percent(factor, precision=precision)
        if factor < -EPSILON:
            title = "Sharpen Selected Keys"
            accent = SHARPEN_ACCENT_COLOR
            zone_color = ZONE_SHARPEN_COLOR
        elif factor > EPSILON:
            title = "Smooth Selected Keys"
            accent = SMOOTH_ACCENT_COLOR
            zone_color = ZONE_SMOOTH_COLOR
        else:
            title = "Smooth / Sharpen Keys"
            accent = SMOOTH_ACCENT_COLOR
            zone_color = ZONE_SMOOTH_COLOR

        mode_badge = "CURVE (HERMITE)" if self.mode == "hermite" else "LINEAR"
        tangents_text = "AUTO" if self.auto_tangents else "KEEP"
        badges = [(mode_badge, (accent[0], accent[1], accent[2], 230))]
        if self.mode == "hermite":
            tension_pct = int(round(self.edge_tension * 100.0))
            badges.append(("TENSION %d%%" % tension_pct, (170, 200, 235, 225)))
        badges.append(("TANGENTS: %s" % tangents_text, (190, 190, 200, 220)))

        subtitle = "Curves: %d  \u2022  Interior Keys: %d" % (
            len(self.groups),
            len(self.snapshots),
        )
        if self.mode == "hermite":
            hint = (
                "LMB/Enter: Confirm  \u2022  RMB/Esc: Cancel  \u2022  "
                "M/Tab: Mode  \u2022  Wheel: Tension  \u2022  T: Tangents"
            )
        else:
            hint = (
                "LMB/Enter: Confirm  \u2022  RMB/Esc: Cancel  \u2022  "
                "M/Tab: Mode  \u2022  T: Tangents  \u2022  Shift: Precision  \u2022  Ctrl: Snap 10%"
            )

        zones, points = self._overlay_highlights()
        return {
            "text": "",
            "feather_zones": zones,
            "zone_color": zone_color,
            "highlight_points": points,
            "slider": {
                "mode": "bipolar",
                "title": title,
                "subtitle": subtitle,
                "factor": factor,
                "percent_text": percent_text,
                "left_label": "Sharpen (-100%)",
                "center_label": "0%",
                "right_label": "Smooth (+100%)",
                "accent_color": accent,
                "custom_badges": tuple(badges),
                "precision": precision,
                "snap": bool(session.snap_active),
                "numeric_text": str(session.numeric.text or ""),
                "hint": hint,
            },
            "_overlay_rect": self._overlay_geometry,
        }
