"""Interactive modal 0-100% drag strategy for Soften Knee Pops."""

from __future__ import absolute_import

from .discovery import displayed_curve_records, find_visible_fcurve_surface
from .flatten import _NoAxisConstraint
from .knee_pop import (
    DEFAULT_FEATHER_FRAMES,
    DEFAULT_SNAP_THRESHOLD,
    DEFAULT_SOFT_MARGIN,
    MAX_FEATHER_FRAMES,
    MAX_SNAP_THRESHOLD,
    MAX_SOFT_MARGIN,
    MIN_FEATHER_FRAMES,
    MIN_SNAP_THRESHOLD,
    MIN_SOFT_MARGIN,
    SIDE_FILTERS,
    TARGET_MODES,
    KneePopMutationService,
    _make_fbtime,
    capture_knee_pop_target,
)
from .tangents import EPSILON, clamp
from .view_transform import FCurveViewTransform


DRAG_PIXELS_FOR_FULL_STRENGTH = 240.0
SNAP_INCREMENT = 0.10
WHEEL_BASE_STEP = 0.002
WHEEL_CTRL_STEP = 0.006
WHEEL_SHIFT_STEP = 0.001

TARGET_MODE_LABELS = {
    "auto": "AUTO",
    "hips": "HIPS",
    "foot": "FOOT",
    "both": "50/50",
}

TARGET_MODE_COLORS = {
    "auto": (95, 200, 235, 235),
    "hips": (245, 165, 80, 235),
    "foot": (110, 215, 145, 235),
    "both": (195, 145, 245, 235),
}

SIDE_FILTER_LABELS = {
    "both": "BOTH LEGS",
    "left": "LEFT LEG",
    "right": "RIGHT LEG",
}

ZONE_OVERLAY_COLOR = (255, 125, 85, 55)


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


class KneePopStrategy(object):
    """Modal left-right drag + wheel strategy for softening HIK knee pops."""

    undo_label = "Soften Knee Pops"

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
        self.constraint = _NoAxisConstraint()
        self.target = None
        self.mutation = None
        self.transform = None

        self.soft_margin = DEFAULT_SOFT_MARGIN
        self.snap_threshold = DEFAULT_SNAP_THRESHOLD
        self.target_mode = "auto"
        self.side_filter = "both"
        self.feather_frames = DEFAULT_FEATHER_FRAMES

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
        try:
            self.soft_margin = clamp(
                float(settings.get("knee_pop_soft_margin", DEFAULT_SOFT_MARGIN)),
                MIN_SOFT_MARGIN,
                MAX_SOFT_MARGIN,
            )
        except (TypeError, ValueError):
            self.soft_margin = DEFAULT_SOFT_MARGIN

        try:
            self.snap_threshold = clamp(
                float(
                    settings.get(
                        "knee_pop_snap_threshold",
                        DEFAULT_SNAP_THRESHOLD,
                    )
                ),
                MIN_SNAP_THRESHOLD,
                MAX_SNAP_THRESHOLD,
            )
        except (TypeError, ValueError):
            self.snap_threshold = DEFAULT_SNAP_THRESHOLD

        mode = str(
            settings.get("knee_pop_target_mode", "auto") or "auto"
        ).strip().lower()
        self.target_mode = mode if mode in TARGET_MODES else "auto"

        try:
            self.feather_frames = max(
                MIN_FEATHER_FRAMES,
                min(
                    MAX_FEATHER_FRAMES,
                    int(
                        settings.get(
                            "knee_pop_feather_frames",
                            DEFAULT_FEATHER_FRAMES,
                        )
                    ),
                ),
            )
        except (TypeError, ValueError):
            self.feather_frames = DEFAULT_FEATHER_FRAMES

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
        self.target = capture_knee_pop_target(self.context)
        if self.target is None:
            return False

        self.side_filter = (
            self.target.default_side_filter
            if self.target.default_side_filter in SIDE_FILTERS
            else "both"
        )
        self.mutation = KneePopMutationService(self.target)
        self.mutation.detect(
            soft_margin=self.soft_margin,
            snap_threshold=self.snap_threshold,
            feather_frames=self.feather_frames,
            side_filter=self.side_filter,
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
        if self.target is None:
            return ()
        unique = {}
        for cap in self.target.all_captured_curves():
            if cap.property is not None:
                unique[id(cap.property)] = cap.property
        return tuple(unique.values())

    def undo_models(self):
        if self.target is None:
            return ()
        unique = {}
        for bundle in self.target.all_bundles():
            if bundle.model is not None:
                unique[id(bundle.model)] = bundle.model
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
            raise RuntimeError("Knee Pop overlay geometry was not captured")
        return self._overlay_geometry

    def begin_segment(self, session):
        del session
        self.segment_strength = float(self.strength)

    def rebase(self, session):
        self.begin_segment(session)

    def handles_key(self, session, payload):
        del session
        key = str(payload.get("key") or "").upper()
        return key in (
            "M",
            "L",
            "UP",
            "DOWN",
            "LEFT",
            "RIGHT",
            "[",
            "]",
            "91",
            "93",
        )

    def handle_key_press(self, session, payload):
        del session
        key = str(payload.get("key") or "").upper()
        if key == "M":
            idx = (
                TARGET_MODES.index(self.target_mode)
                if self.target_mode in TARGET_MODES
                else 0
            )
            self.target_mode = TARGET_MODES[(idx + 1) % len(TARGET_MODES)]
            self._state_generation += 1
        elif key == "L":
            idx = (
                SIDE_FILTERS.index(self.side_filter)
                if self.side_filter in SIDE_FILTERS
                else 0
            )
            self.side_filter = SIDE_FILTERS[(idx + 1) % len(SIDE_FILTERS)]
            self._state_generation += 1
        elif key == "UP":
            self._adjust_margin(
                1,
                control=bool(payload.get("control")),
                shift=bool(payload.get("shift")),
            )
        elif key == "DOWN":
            self._adjust_margin(
                -1,
                control=bool(payload.get("control")),
                shift=bool(payload.get("shift")),
            )
        elif key in ("]", "93", "RIGHT"):
            self._jump_to_pop(direction=1)
        elif key in ("[", "91", "LEFT"):
            self._jump_to_pop(direction=-1)

    def _jump_to_pop(self, direction=1):
        if self.mutation is None:
            return False
        peaks = self.mutation.pop_peak_times()
        if not peaks:
            return False
        player = getattr(self.context, "player_control", None)
        system = getattr(self.context, "system", None)
        if player is None:
            return False

        cur_ticks = None
        if system is not None:
            try:
                cur_ticks = int(system.LocalTime.Get())
            except Exception:
                cur_ticks = None

        target_ticks = peaks[0]
        if cur_ticks is not None:
            if direction >= 0:
                later = [t for t in peaks if t > cur_ticks]
                target_ticks = later[0] if later else peaks[0]
            else:
                earlier = [t for t in peaks if t < cur_ticks]
                target_ticks = earlier[-1] if earlier else peaks[-1]
        elif direction < 0:
            target_ticks = peaks[-1]

        try:
            player.Goto(_make_fbtime(target_ticks))
        except Exception:
            return False
        self._state_generation += 1
        self._refresh_views()
        return True

    def _adjust_margin(self, notches, control=False, shift=False):
        if not notches:
            return False
        if control:
            step = WHEEL_CTRL_STEP
        elif shift:
            step = WHEEL_SHIFT_STEP
        else:
            step = WHEEL_BASE_STEP
        previous = self.soft_margin
        updated = round(
            clamp(
                previous + float(notches) * step,
                MIN_SOFT_MARGIN,
                MAX_SOFT_MARGIN,
            ),
            4,
        )
        if abs(updated - previous) < 1e-6:
            return False
        self.soft_margin = updated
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
        return self._adjust_margin(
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
            round(self.soft_margin, 5),
            round(self.snap_threshold, 4),
            self.target_mode,
            self.side_filter,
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
            round(self.soft_margin, 5),
            round(self.snap_threshold, 4),
            self.feather_frames,
            self.target_mode,
            self.side_filter,
        )
        if apply_sig == self._last_applied_signature:
            return False

        changed = self.mutation.apply(
            strength=strength,
            soft_margin=self.soft_margin,
            snap_threshold=self.snap_threshold,
            feather_frames=self.feather_frames,
            target_mode=self.target_mode,
            side_filter=self.side_filter,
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
        self.context.evaluation.request()

    def commit(self, session):
        del session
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
                        "knee_pop_soft_margin": round(float(self.soft_margin), 4),
                        "knee_pop_target_mode": str(self.target_mode),
                    }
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
        for t_ticks, val in self.mutation.active_zone_points():
            px, py = self.transform.key_local_point(t_ticks, val)
            if plot_left <= px <= plot_right and plot_top <= py <= plot_bottom:
                pts.append((float(px), float(py)))
        return tuple(zones), tuple(pts)

    def status(self, session):
        precision = bool(getattr(session, "precision_active", False))
        percent_text = self._format_percent(self.strength, precision=precision)
        left_count = (
            len(self.mutation.zones_by_side.get("left", ()))
            if self.mutation is not None
            else 0
        )
        right_count = (
            len(self.mutation.zones_by_side.get("right", ()))
            if self.mutation is not None
            else 0
        )
        zone_count = left_count + right_count
        key_count = (
            int(self.mutation.last_affected_keys)
            if self.mutation is not None
            else 0
        )

        accent = TARGET_MODE_COLORS.get(self.target_mode, (95, 200, 235, 235))
        custom_badges = [
            (
                "MODE: %s" % TARGET_MODE_LABELS.get(self.target_mode, "AUTO"),
                accent,
            ),
            (
                SIDE_FILTER_LABELS.get(self.side_filter, "BOTH LEGS"),
                (170, 185, 215, 225),
            ),
        ]
        if self.target is not None and self.target.scoped_to_selection:
            custom_badges.append(("SELECTED RANGE", (235, 195, 95, 225)))

        margin_pct = self.soft_margin * 100.0
        subtitle = (
            "Soft Margin: %.1f%%  \u2022  Pops: %d (L:%d R:%d)  \u2022  Keys: %d"
            % (margin_pct, zone_count, left_count, right_count, key_count)
        )
        zones, points = self._fcurve_overlay_elements()

        return {
            "text": "",
            "feather_zones": zones,
            "zone_color": ZONE_OVERLAY_COLOR,
            "highlight_points": points,
            "slider": {
                "mode": "unipolar",
                "title": "Soften Knee Pops",
                "subtitle": subtitle,
                "factor": float(self.strength),
                "percent_text": percent_text,
                "left_label": "0%",
                "right_label": "100%",
                "accent_color": accent,
                "custom_badges": tuple(custom_badges),
                "precision": precision,
                "snap": bool(session.snap_active),
                "numeric_text": str(session.numeric.text or ""),
                "hint": (
                    "Drag: Strength  \u2022  Wheel: Margin  \u2022  "
                    "M: Mode  \u2022  L: Leg  \u2022  [/]: Jump Pop"
                ),
            },
            "_overlay_rect": self._overlay_geometry,
        }
