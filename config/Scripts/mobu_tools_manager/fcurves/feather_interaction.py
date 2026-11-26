"""Interactive FCurve Neighbor Feathering strategy for InteractionSession."""

from __future__ import absolute_import

from .discovery import displayed_curve_records
from .feather import (
    MAX_CAPTURE_WINDOW_FRAMES,
    FeatherService,
    build_feather_plans,
    frame_ticks_for_context,
)
from .view_transform import FCurveViewTransform
from ..interactions.constraints import AxisConstraint


DRAG_PIXELS_FOR_FULL_STRENGTH = 220.0


def _widget_global_rect(widget):
    rect = widget.rect()
    top_left = widget.mapToGlobal(rect.topLeft())
    return (
        int(top_left.x()),
        int(top_left.y()),
        int(rect.width()),
        int(rect.height()),
    )


class FCurveFeatherStrategy(object):
    """Modal mouse-drag strategy for blending neighbors of selected keys."""

    undo_label = "Feather FCurve Neighbors"

    def __init__(self, context, widget):
        self.context = context
        self.widget = widget
        self.constraint = AxisConstraint(graph=False, timeline=False)
        self.records = ()
        self.plans = ()
        self.service = None
        self.transform = None
        self.frame_ticks = 1
        self.window_frames = 6
        self.mode = "bridge"
        self.auto_tangents = True
        self.strength = 0.0
        self.segment_strength = 0.0
        self._overlay_geometry = None

    def capture(self, session):
        del session
        settings = dict(getattr(self.context, "fcurves_settings", {}) or {})
        self.window_frames = max(
            1,
            min(
                MAX_CAPTURE_WINDOW_FRAMES,
                int(settings.get("feather_window_frames", 6)),
            ),
        )
        self.mode = str(settings.get("feather_mode", "bridge") or "bridge").lower()
        if self.mode not in ("bridge", "relax"):
            self.mode = "bridge"
        self.auto_tangents = bool(settings.get("feather_auto_tangents", True))

        self.records = displayed_curve_records(self.context)
        if not self.records:
            return False
        self.frame_ticks = frame_ticks_for_context(self.context)
        self.plans = build_feather_plans(
            self.records,
            MAX_CAPTURE_WINDOW_FRAMES * self.frame_ticks,
        )
        if not self.plans:
            return False
        self.service = FeatherService(self.plans)
        try:
            self.transform = FCurveViewTransform.capture(
                self.context,
                self.widget,
                self.records,
                (),
            )
        except Exception:
            self.transform = None
        self._overlay_geometry = _widget_global_rect(self.widget)
        return True

    def undo_properties(self):
        unique = {}
        for plan in self.plans:
            if plan.property is not None:
                unique[id(plan.property)] = plan.property
        return tuple(unique.values())

    def undo_models(self):
        return ()

    def overlay_rect(self):
        current_geometry = getattr(
            self.context,
            "current_ui_surface_geometry",
            lambda classification: None,
        )("fcurve")
        if current_geometry is not None:
            self._overlay_geometry = tuple(current_geometry)
        if self._overlay_geometry is None:
            raise RuntimeError("FCurve overlay geometry was not captured")
        return self._overlay_geometry

    def begin_segment(self, session):
        del session
        self.segment_strength = float(self.strength)

    def rebase(self, session):
        self.begin_segment(session)

    def handles_key(self, session, payload):
        del session
        key = str(payload.get("key") or "").upper()
        return key in ("M", "T", "UP", "DOWN", "[", "]", "91", "93")

    def handle_key_press(self, session, payload):
        del session
        key = str(payload.get("key") or "").upper()
        if key == "M":
            self.mode = "relax" if self.mode == "bridge" else "bridge"
        elif key == "T":
            self.auto_tangents = not self.auto_tangents
        elif key in ("UP", "]", "93"):
            self.window_frames = min(
                MAX_CAPTURE_WINDOW_FRAMES,
                self.window_frames + 1,
            )
        elif key in ("DOWN", "[", "91"):
            self.window_frames = max(1, self.window_frames - 1)

    def input_signature(self, session, payload):
        cursor = payload.get("cursor", session.context.input.cursor_position())
        return (
            round(float(cursor[0]), 3),
            round(float(cursor[1]), 3),
            session.precision_active,
            session.numeric.text,
            self.window_frames,
            self.mode,
            self.auto_tangents,
        )

    def _compute_strength(self, session, payload):
        if session.numeric.active and session.numeric.value() is not None:
            numeric_val = float(session.numeric.value())
            if numeric_val > 1.0:
                numeric_val *= 0.01
            return max(0.0, min(1.0, numeric_val))
        cursor = payload.get("cursor", session.context.input.cursor_position())
        delta_x = float(cursor[0]) - float(session.segment_anchor[0])
        delta_strength = (
            delta_x / DRAG_PIXELS_FOR_FULL_STRENGTH
        ) * session.precision_multiplier
        return max(0.0, min(1.0, self.segment_strength + delta_strength))

    def preview(self, session, payload):
        if self.service is None:
            return False
        self.strength = self._compute_strength(session, payload)
        window_ticks = self.window_frames * self.frame_ticks
        changed = self.service.apply(
            self.strength,
            window_ticks,
            mode=self.mode,
            auto_tangents=self.auto_tangents,
        )
        if changed:
            self.context.evaluation.request_fcurve()
            return False
        return False

    def commit(self, session):
        del session
        self.context.evaluation.request_fcurve()

    def cancel(self, session):
        del session
        if self.service is not None:
            self.service.restore()
            self.context.evaluation.request_fcurve()

    def close(self, session):
        del session

    def status(self, session):
        del session
        window_ticks = self.window_frames * self.frame_ticks
        zones = ()
        points = ()
        neighbor_count = 0
        if self.service is not None:
            active_snaps = self.service.active_neighbor_snapshots(window_ticks)
            neighbor_count = len(active_snaps)
            if self.transform is not None:
                plot_left, plot_top, plot_right, plot_bottom = (
                    self.transform.plot_rect
                )
                zone_rects = []
                for t0, t1 in self.service.preview_zones(window_ticks):
                    x0 = max(plot_left, self.transform.time_to_local_x(t0))
                    x1 = min(plot_right, self.transform.time_to_local_x(t1))
                    if x1 > x0:
                        zone_rects.append(
                            (
                                float(x0),
                                float(plot_top),
                                float(x1 - x0),
                                float(plot_bottom - plot_top),
                            )
                        )
                zones = tuple(zone_rects)
                pts = []
                for snap in active_snaps:
                    px, py = self.transform.key_local_point(
                        snap.time_ticks,
                        snap.current_value,
                    )
                    if (
                        plot_left <= px <= plot_right
                        and plot_top <= py <= plot_bottom
                    ):
                        pts.append((float(px), float(py)))
                points = tuple(pts)

        mode_label = "Bridge" if self.mode == "bridge" else "Relax"
        tangents_label = "Auto" if self.auto_tangents else "Keep"
        return {
            "text": (
                "Feather: %d%% | ±%df | %s | Tangents: %s | Keys: %d"
                "  (M: Mode | T: Tangents | [/]: Win)"
                % (
                    int(round(self.strength * 100.0)),
                    int(self.window_frames),
                    mode_label,
                    tangents_label,
                    int(neighbor_count),
                )
            ),
            "feather_zones": zones,
            "highlight_points": points,
        }
