"""Interactive FCurve and Timeline Move strategy."""

from __future__ import absolute_import

from .discovery import (
    CurveRecord,
    _valid_widget,
    displayed_curve_records,
    find_visible_fcurve_surface,
)
from .falloff import (
    adjust_falloff_radius,
    build_falloff_overlay_zones,
    capture_falloff_keys,
    persist_falloff_radius,
    resolve_initial_falloff_radius,
    sync_native_falloff_radius,
)
from .mutation import FCurveCollision, FCurveMutationService
from .snapshots import capture_selected_keys
from .view_transform import FCurveViewTransform
from ..interactions.constraints import AxisConstraint


def _widget_global_rect(widget):
    rect = widget.rect()
    top_left = widget.mapToGlobal(rect.topLeft())
    return (
        int(top_left.x()),
        int(top_left.y()),
        int(rect.width()),
        int(rect.height()),
    )


def _frame_ticks(context):
    try:
        mode = context.player_control.GetTransportFps()
        from pyfbsdk import FBTime

        return max(1, abs(int(FBTime(0, 0, 0, 1, 0, mode).Get())))
    except Exception:
        return 1


class FCurveMoveStrategy(object):
    undo_label = "Move FCurve Keys"

    def __init__(self, context, widget, timeline=False):
        self.context = context
        self.widget = widget
        self.timeline = bool(timeline)
        self.handles_wheel = not self.timeline
        self.constraint = AxisConstraint(
            graph=not self.timeline,
            timeline=self.timeline,
        )
        self.records = ()
        self.snapshots = ()
        self.selected_snapshots = ()
        self.falloff = None
        self.initial_falloff_radius = 0.0
        self.falloff_radius = 0.0
        self._wheel_remainder = 0.0
        self.mutation = None
        self.transform = None
        self.segment_times = {}
        self.segment_values = {}
        self.segment_time_delta = 0
        self.segment_value_delta = 0.0
        self.last_time_delta = 0
        self.last_value_delta = 0.0
        self.blocked = None
        self._overlay_geometry = None

    def capture(self, session):
        if self.timeline:
            self.records = tuple(
                CurveRecord(prop, node, curve)
                for prop, node, curve
                in self.context.fcurves.whole_scene_fcurve_records()
            )
            snapshots = capture_selected_keys(self.records)
            if any(snapshot.property is None for snapshot in snapshots):
                return False
            self.snapshots = snapshots
            self.selected_snapshots = snapshots
            self.falloff = None
            self.initial_falloff_radius = 0.0
            self.falloff_radius = 0.0
        else:
            self.records = displayed_curve_records(self.context)
            frame_ticks = _frame_ticks(self.context)
            self.falloff = capture_falloff_keys(self.records, frame_ticks)
            self.selected_snapshots = self.falloff.selected_snapshots
            self.snapshots = self.falloff.all_snapshots
            if any(snapshot.property is None for snapshot in self.snapshots):
                return False
            if not self.selected_snapshots:
                return False
            self.initial_falloff_radius = resolve_initial_falloff_radius(
                self.context,
                surface=self.widget,
            )
            self.falloff_radius = self.initial_falloff_radius
        if not self.snapshots:
            return False
        self.mutation = FCurveMutationService(self.snapshots)
        try:
            self._overlay_geometry = _widget_global_rect(self.widget)
        except Exception:
            fallback_geo = getattr(
                self.context,
                "current_ui_surface_geometry",
                lambda _classification: None,
            )("timeline" if self.timeline else "fcurve")
            self._overlay_geometry = (
                tuple(fallback_geo) if fallback_geo is not None else None
            )
        if self.timeline:
            start = int(self.context.player_control.ZoomWindowStart.Get())
            stop = int(self.context.player_control.ZoomWindowStop.Get())
            width = max(1.0, float(self.widget.width()))
            self.transform = type(
                "TimelineTransform",
                (),
                {
                    "ticks_per_pixel": abs(float(stop - start)) / width,
                    "value_per_pixel": 0.0,
                    "frame_ticks": _frame_ticks(self.context),
                },
            )()
        else:
            self.transform = FCurveViewTransform.capture(
                self.context,
                self.widget,
                self.records,
                self.selected_snapshots,
            )
        if self._overlay_geometry is None:
            self._overlay_geometry = _widget_global_rect(self.widget)
        self.begin_segment(session)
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
        current_geometry = getattr(
            self.context,
            "current_ui_surface_geometry",
            lambda classification: None,
        )("timeline" if self.timeline else "fcurve")
        if current_geometry is not None:
            self._overlay_geometry = tuple(current_geometry)
        if self._overlay_geometry is None:
            raise RuntimeError("FCurve overlay geometry was not captured")
        return self._overlay_geometry

    def begin_segment(self, session):
        self.segment_times = dict(
            (snapshot, snapshot.current_time)
            for snapshot in self.snapshots
        )
        self.segment_values = dict(
            (snapshot, snapshot.current_value)
            for snapshot in self.snapshots
        )
        self.segment_time_delta = int(self.last_time_delta)
        self.segment_value_delta = float(self.last_value_delta)

    def rebase(self, session):
        self.begin_segment(session)

    def handle_wheel(self, session, payload):
        del session
        if self.timeline:
            return False
        updated, remainder, changed = adjust_falloff_radius(
            self.falloff_radius,
            payload.get("wheel_delta"),
            self._wheel_remainder,
            control=bool(payload.get("control")),
            shift=bool(payload.get("shift")),
        )
        self._wheel_remainder = remainder
        if changed:
            self.falloff_radius = updated
        return changed

    def restart_for_axis(self, session, payload):
        """Keep only the newly constrained graph component.

        Graph axis changes mirror the Viewer Move restart rule: locking time
        keeps the current time preview and restores values, locking value keeps
        the current value preview and restores time, and unlocking restores
        both components. The session then begins a fresh segment at the
        axis-key cursor.
        """
        axis = self.constraint.axis
        if axis == "x":
            target_times = dict(
                (snapshot, snapshot.current_time)
                for snapshot in self.snapshots
            )
            target_values = dict(
                (snapshot, snapshot.original_value)
                for snapshot in self.snapshots
            )
        elif axis == "y":
            target_times = dict(
                (snapshot, snapshot.original_time)
                for snapshot in self.snapshots
            )
            target_values = dict(
                (snapshot, snapshot.current_value)
                for snapshot in self.snapshots
            )
        else:
            target_times = dict(
                (snapshot, snapshot.original_time)
                for snapshot in self.snapshots
            )
            target_values = dict(
                (snapshot, snapshot.original_value)
                for snapshot in self.snapshots
            )
        try:
            self.mutation.apply(target_times, target_values)
            self.blocked = None
        except FCurveCollision as error:
            self.blocked = str(error)
        if axis == "x":
            self.last_value_delta = 0.0
        elif axis == "y":
            self.last_time_delta = 0
        else:
            self.last_time_delta = 0
            self.last_value_delta = 0.0

    def input_signature(self, session, payload):
        cursor = payload.get("cursor", session.context.input.cursor_position())
        return (
            round(float(cursor[0]), 3),
            round(float(cursor[1]), 3),
            session.precision_active,
            session.snap_active,
            self.constraint.axis,
            session.numeric.text,
            round(float(getattr(self, "falloff_radius", 0.0)), 3),
        )

    @staticmethod
    def _snap(value, increment):
        return round(float(value) / float(increment)) * float(increment)

    def _raw_mouse_deltas(self, session, payload):
        cursor = payload.get("cursor", session.context.input.cursor_position())
        delta_x = float(cursor[0] - session.segment_anchor[0])
        delta_y = float(cursor[1] - session.segment_anchor[1])
        multiplier = session.precision_multiplier
        time_delta = delta_x * self.transform.ticks_per_pixel * multiplier
        value_delta = (
            -delta_y * self.transform.value_per_pixel * multiplier
        )
        return float(time_delta), float(value_delta)

    def _mouse_deltas(self, session, payload):
        time_delta, value_delta = self._raw_mouse_deltas(session, payload)
        if self.timeline:
            time_delta = (
                round(time_delta / self.transform.frame_ticks)
                * self.transform.frame_ticks
            )
        elif session.snap_active:
            time_delta = self._snap(
                time_delta,
                self.transform.frame_ticks,
            )
            value_delta = self._snap(
                value_delta,
                session.policy.fcurve_value_snap,
            )
        return int(round(time_delta)), float(value_delta)

    def _targets(self, session, payload):
        numeric = session.numeric.value
        numeric_from_original = numeric is not None
        if numeric_from_original:
            if self.constraint.axis == "y" and not self.timeline:
                total_time_delta = 0
                total_value_delta = float(numeric)
            else:
                total_time_delta = int(
                    round(float(numeric) * self.transform.frame_ticks)
                )
                total_value_delta = 0.0
        else:
            seg_time_delta, seg_value_delta = self._raw_mouse_deltas(
                session,
                payload,
            )
            total_time_delta = (
                float(getattr(self, "segment_time_delta", 0))
                + seg_time_delta
            )
            total_value_delta = (
                float(getattr(self, "segment_value_delta", 0.0))
                + seg_value_delta
            )
            if self.timeline:
                total_time_delta = (
                    round(total_time_delta / self.transform.frame_ticks)
                    * self.transform.frame_ticks
                )
            elif session.snap_active:
                total_time_delta = self._snap(
                    total_time_delta,
                    self.transform.frame_ticks,
                )
                total_value_delta = self._snap(
                    total_value_delta,
                    session.policy.fcurve_value_snap,
                )
            total_time_delta = int(round(total_time_delta))
            total_value_delta = float(total_value_delta)

        if self.constraint.axis == "x" or self.timeline:
            total_value_delta = 0.0
        elif self.constraint.axis == "y":
            total_time_delta = 0

        falloff = getattr(self, "falloff", None)
        radius = float(getattr(self, "falloff_radius", 0.0))
        target_times = {}
        target_values = {}
        for snapshot in self.snapshots:
            weight = (
                1.0
                if self.timeline or falloff is None
                else falloff.weight_for(snapshot, radius)
            )
            target_times[snapshot] = int(
                round(snapshot.original_time + (weight * total_time_delta))
            )
            target_values[snapshot] = float(
                snapshot.original_value + (weight * total_value_delta)
            )
        return target_times, target_values

    def _reacquire_widget(self):
        if _valid_widget(self.widget):
            return self.widget
        if self.timeline:
            return self.widget
        reacquired = find_visible_fcurve_surface(self.context)
        if _valid_widget(reacquired):
            self.widget = reacquired
        return self.widget

    def _update_widget(self):
        widget = self._reacquire_widget()
        try:
            widget.update()
        except Exception:
            pass

    def preview(self, session, payload):
        target_times, target_values = self._targets(session, payload)
        try:
            self.mutation.apply(target_times, target_values)
            self.blocked = None
        except FCurveCollision as error:
            self.blocked = str(error)
            return
        pool = getattr(self, "selected_snapshots", ()) or self.snapshots
        first = pool[0]
        self.last_time_delta = first.current_time - first.original_time
        self.last_value_delta = first.current_value - first.original_value
        self._update_widget()

    def commit(self, session):
        del session
        if not self.timeline:
            persist_falloff_radius(self.falloff_radius)
            sync_native_falloff_radius(
                self.falloff_radius,
                surface=self._reacquire_widget(),
            )
        return None

    def can_commit(self, session):
        return self.blocked is None

    def cancel(self, session):
        del session
        if self.mutation is not None:
            self.mutation.restore()
        if not self.timeline:
            self.falloff_radius = float(
                getattr(self, "initial_falloff_radius", 0.0)
            )
        self.context.evaluation.request()
        self._update_widget()

    def close(self, session):
        return None

    def status(self, session):
        frame_delta = (
            float(self.last_time_delta)
            / float(max(1, self.transform.frame_ticks))
        )
        if self.timeline:
            text = "Move keys %+d frame%s" % (
                int(round(frame_delta)),
                "" if abs(int(round(frame_delta))) == 1 else "s",
            )
        elif self.constraint.axis == "x":
            text = "Move keys %+.3f frames" % frame_delta
        elif self.constraint.axis == "y":
            text = "Move keys %+.3f value" % self.last_value_delta
        else:
            text = "Move keys %+.3f frames, %+.3f value" % (
                frame_delta,
                self.last_value_delta,
            )
        if not self.timeline:
            radius = float(getattr(self, "falloff_radius", 0.0))
            if radius > 0.0:
                text += " | Falloff %.2ff" % radius
            else:
                text += " | Falloff OFF"
        if self.blocked:
            text += "  [BLOCKED: %s]" % self.blocked

        rect_x, rect_y, rect_width, rect_height = self.overlay_rect()
        axis_line = None
        axis = self.constraint.axis
        if axis == "x":
            local_y = session.segment_anchor[1] - rect_y
            axis_line = ((0.0, local_y), (float(rect_width), local_y))
        elif axis == "y":
            local_x = session.segment_anchor[0] - rect_x
            axis_line = ((local_x, 0.0), (local_x, float(rect_height)))
        falloff_zones = ()
        falloff = getattr(self, "falloff", None)
        if (
            not self.timeline
            and falloff is not None
            and float(getattr(self, "falloff_radius", 0.0)) > 0.0
        ):
            falloff_zones = build_falloff_overlay_zones(
                self.transform,
                falloff.selected_times,
                self.falloff_radius,
                self.transform.frame_ticks,
            )
        return {
            "text": text,
            "axis": axis,
            "axis_line": axis_line,
            "falloff_zones": falloff_zones,
            "_overlay_rect": self._overlay_geometry,
        }
