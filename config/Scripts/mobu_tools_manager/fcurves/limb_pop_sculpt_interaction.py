"""Interactive bipolar modal drag + dual-wheel strategy for Limb Pop Sculpt."""

from __future__ import absolute_import

from .discovery import displayed_curve_records, find_visible_fcurve_surface
from .flatten import _NoAxisConstraint
from .limb_pop_sculpt import (
    DEFAULT_CORE_FRAMES,
    DEFAULT_FALLOFF_FRAMES,
    DEFAULT_MAX_ANGLE_DEG,
    LIMB_TOPOLOGY,
    MAX_CORE_FRAMES,
    MAX_FALLOFF_FRAMES,
    MIN_CORE_FRAMES,
    MIN_FALLOFF_FRAMES,
    SPARSE_MODES,
    TARGET_MODES,
    LimbSculptMutationService,
    _make_fbtime,
    capture_limb_sculpt_target,
)
from .tangents import EPSILON, clamp
from .view_transform import FCurveViewTransform


DRAG_PIXELS_FOR_FULL_SWEEP = 260.0
SNAP_INCREMENT_DEG = 5.0
WHEEL_BASE_STEP = 1
WHEEL_CTRL_STEP = 5

TARGET_MODE_COLORS = {
    "both": (195, 145, 245, 235),
    "distal": (110, 215, 145, 235),
    "proximal": (245, 165, 80, 235),
}

CORE_ZONE_OVERLAY_COLOR = (255, 125, 85, 55)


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


class LimbPopSculptStrategy(object):
    """Modal left-right bipolar drag + Wheel/Shift+Wheel strategy for limb pops."""

    undo_label = "Sculpt Limb Pop"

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

        self.core_frames = DEFAULT_CORE_FRAMES
        self.falloff_frames = DEFAULT_FALLOFF_FRAMES
        self.target_mode = "both"
        self.sparse_mode = "smart"
        self.hips_vertical = False

        self.delta_deg = 0.0
        self.segment_delta_deg = 0.0
        self._wheel_remainder = 0.0
        self._state_generation = 0
        self._last_applied_signature = None
        self._playhead_ticks = None
        self._overlay_geometry = (
            tuple(int(v) for v in overlay_geometry)
            if overlay_geometry is not None
            else None
        )

    def _load_settings(self):
        settings = dict(getattr(self.context, "fcurves_settings", {}) or {})
        try:
            self.core_frames = max(
                MIN_CORE_FRAMES,
                min(
                    MAX_CORE_FRAMES,
                    int(
                        settings.get(
                            "limb_sculpt_core_frames",
                            DEFAULT_CORE_FRAMES,
                        )
                    ),
                ),
            )
        except (TypeError, ValueError):
            self.core_frames = DEFAULT_CORE_FRAMES

        try:
            self.falloff_frames = max(
                MIN_FALLOFF_FRAMES,
                min(
                    MAX_FALLOFF_FRAMES,
                    int(
                        settings.get(
                            "limb_sculpt_falloff_frames",
                            DEFAULT_FALLOFF_FRAMES,
                        )
                    ),
                ),
            )
        except (TypeError, ValueError):
            self.falloff_frames = DEFAULT_FALLOFF_FRAMES

        mode = str(
            settings.get("limb_sculpt_target_mode", "both") or "both"
        ).strip().lower()
        self.target_mode = mode if mode in TARGET_MODES else "both"

        sparse = str(
            settings.get("limb_sculpt_sparse_mode", "smart") or "smart"
        ).strip().lower()
        self.sparse_mode = sparse if sparse in SPARSE_MODES else "smart"

        self.hips_vertical = bool(
            settings.get("limb_sculpt_hips_vertical", False)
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

    def _normalize_target_mode(self):
        if self.target is None:
            return
        has_distal = self.target.distal_bundle is not None
        has_prox = bool(self.target.proximal_bundles)
        if not has_distal and has_prox:
            self.target_mode = "proximal"
        elif has_distal and not has_prox:
            self.target_mode = "distal"

    def capture(self, session):
        self._load_settings()
        init_half = max(self.core_frames + self.falloff_frames + 8, 24)
        self.target = capture_limb_sculpt_target(
            self.context,
            initial_half_window=init_half,
        )
        if self.target is None:
            return False

        self._normalize_target_mode()
        self.mutation = LimbSculptMutationService(self.target)
        self._playhead_ticks = int(self.target.center_time_ticks)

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

        self.delta_deg = 0.0
        self.segment_delta_deg = 0.0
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
            raise RuntimeError("Limb Pop Sculpt overlay geometry was not captured")
        return self._overlay_geometry

    def begin_segment(self, session):
        del session
        self.segment_delta_deg = float(self.delta_deg)

    def rebase(self, session):
        self.begin_segment(session)

    def handles_key(self, session, payload):
        del session
        key = str(payload.get("key") or "").upper()
        return key in (
            "M",
            "TAB",
            "V",
            "K",
            "UP",
            "DOWN",
            "LEFT",
            "RIGHT",
            "[",
            "]",
            "91",
            "93",
        )

    def _cycle_target_mode(self):
        if self.target is not None:
            has_distal = self.target.distal_bundle is not None
            has_prox = bool(self.target.proximal_bundles)
            available = []
            if has_distal and has_prox:
                available.append("both")
            if has_distal:
                available.append("distal")
            if has_prox:
                available.append("proximal")
        else:
            available = list(TARGET_MODES)
        if not available:
            return
        idx = (
            available.index(self.target_mode)
            if self.target_mode in available
            else -1
        )
        self.target_mode = available[(idx + 1) % len(available)]
        self._state_generation += 1

    def _step_playhead(self, frame_delta):
        if self.target is None:
            return False
        player = getattr(self.context, "player_control", None)
        if player is None:
            return False
        base = (
            int(self._playhead_ticks)
            if self._playhead_ticks is not None
            else int(self.target.center_time_ticks)
        )
        next_ticks = base + int(frame_delta) * int(self.target.frame_ticks)
        next_ticks = max(
            int(self.target.take_start),
            min(int(self.target.take_end), next_ticks),
        )
        if next_ticks == base:
            return False
        try:
            player.Goto(_make_fbtime(next_ticks))
        except Exception:
            return False
        self._playhead_ticks = next_ticks
        self._state_generation += 1
        self._refresh_views()
        return True

    def _adjust_core_frames(self, notches, control=False):
        if not notches:
            return False
        step = WHEEL_CTRL_STEP if control else WHEEL_BASE_STEP
        previous = self.core_frames
        updated = max(
            MIN_CORE_FRAMES,
            min(MAX_CORE_FRAMES, int(previous) + int(notches) * step),
        )
        if updated == previous:
            return False
        self.core_frames = updated
        self._state_generation += 1
        return True

    def _adjust_falloff_frames(self, notches, control=False):
        if not notches:
            return False
        step = WHEEL_CTRL_STEP if control else WHEEL_BASE_STEP
        previous = self.falloff_frames
        updated = max(
            MIN_FALLOFF_FRAMES,
            min(MAX_FALLOFF_FRAMES, int(previous) + int(notches) * step),
        )
        if updated == previous:
            return False
        self.falloff_frames = updated
        self._state_generation += 1
        return True

    def handle_key_press(self, session, payload):
        del session
        key = str(payload.get("key") or "").upper()
        shift = bool(payload.get("shift"))
        control = bool(payload.get("control"))
        if key in ("M", "TAB"):
            self._cycle_target_mode()
        elif key == "V":
            if self.target is not None and LIMB_TOPOLOGY.get(
                self.target.limb_kind, {}
            ).get("is_leg"):
                self.hips_vertical = not self.hips_vertical
                self._state_generation += 1
        elif key == "K":
            idx = (
                SPARSE_MODES.index(self.sparse_mode)
                if self.sparse_mode in SPARSE_MODES
                else 0
            )
            self.sparse_mode = SPARSE_MODES[(idx + 1) % len(SPARSE_MODES)]
            self._state_generation += 1
        elif key == "UP":
            if shift:
                self._adjust_falloff_frames(1, control=control)
            else:
                self._adjust_core_frames(1, control=control)
        elif key == "DOWN":
            if shift:
                self._adjust_falloff_frames(-1, control=control)
            else:
                self._adjust_core_frames(-1, control=control)
        elif key in ("]", "93", "RIGHT"):
            self._step_playhead(1)
        elif key in ("[", "91", "LEFT"):
            self._step_playhead(-1)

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
        control = bool(payload.get("control"))
        if bool(payload.get("shift")):
            return self._adjust_falloff_frames(notches, control=control)
        return self._adjust_core_frames(notches, control=control)

    def input_signature(self, session, payload):
        cursor = payload.get("cursor", session.context.input.cursor_position())
        return (
            round(float(cursor[0]), 3),
            bool(session.precision_active),
            bool(session.snap_active),
            session.numeric.text,
            int(self.core_frames),
            int(self.falloff_frames),
            self.target_mode,
            self.sparse_mode,
            bool(self.hips_vertical),
            self._state_generation,
        )

    def _compute_delta_deg(self, session, payload):
        numeric = session.numeric.value
        if numeric is not None:
            return clamp(
                float(numeric),
                -DEFAULT_MAX_ANGLE_DEG,
                DEFAULT_MAX_ANGLE_DEG,
            )

        cursor = payload.get("cursor", session.context.input.cursor_position())
        cursor_x = float(cursor[0])
        anchor_x = float(session.segment_anchor[0])
        delta = (
            (cursor_x - anchor_x) / DRAG_PIXELS_FOR_FULL_SWEEP
        ) * DEFAULT_MAX_ANGLE_DEG * float(session.precision_multiplier)
        raw = float(self.segment_delta_deg) + delta

        if raw > DEFAULT_MAX_ANGLE_DEG:
            raw = DEFAULT_MAX_ANGLE_DEG
            self.segment_delta_deg = DEFAULT_MAX_ANGLE_DEG
            session.segment_anchor = (cursor_x, float(cursor[1]))
        elif raw < -DEFAULT_MAX_ANGLE_DEG:
            raw = -DEFAULT_MAX_ANGLE_DEG
            self.segment_delta_deg = -DEFAULT_MAX_ANGLE_DEG
            session.segment_anchor = (cursor_x, float(cursor[1]))

        val = raw
        if session.snap_active:
            val = clamp(
                round(val / SNAP_INCREMENT_DEG) * SNAP_INCREMENT_DEG,
                -DEFAULT_MAX_ANGLE_DEG,
                DEFAULT_MAX_ANGLE_DEG,
            )
        if abs(val) <= 0.01:
            val = 0.0
        return val

    def preview(self, session, payload):
        if self.mutation is None:
            return False
        self.overlay_rect()
        delta_deg = self._compute_delta_deg(session, payload)
        self.delta_deg = delta_deg

        apply_sig = (
            round(delta_deg, 4),
            int(self.core_frames),
            int(self.falloff_frames),
            self.target_mode,
            self.sparse_mode,
            bool(self.hips_vertical),
        )
        if apply_sig == self._last_applied_signature:
            return False

        changed = self.mutation.apply(
            delta_deg=delta_deg,
            core_frames=self.core_frames,
            falloff_frames=self.falloff_frames,
            target_mode=self.target_mode,
            sparse_mode=self.sparse_mode,
            hips_vertical=self.hips_vertical,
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
        evaluation = getattr(self.context, "evaluation", None)
        if evaluation is None:
            return
        req_fcurve = getattr(evaluation, "request_fcurve", None)
        if callable(req_fcurve):
            req_fcurve()
            return
        req = getattr(evaluation, "request", None)
        if callable(req):
            req()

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
                        "limb_sculpt_core_frames": int(self.core_frames),
                        "limb_sculpt_falloff_frames": int(self.falloff_frames),
                        "limb_sculpt_target_mode": str(self.target_mode),
                        "limb_sculpt_sparse_mode": str(self.sparse_mode),
                        "limb_sculpt_hips_vertical": bool(self.hips_vertical),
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
        if (
            self.target is not None
            and self._playhead_ticks is not None
            and self._playhead_ticks != self.target.center_time_ticks
        ):
            player = getattr(self.context, "player_control", None)
            if player is not None:
                try:
                    player.Goto(_make_fbtime(self.target.center_time_ticks))
                except Exception:
                    pass
        self.delta_deg = 0.0
        self._refresh_views()

    def close(self, session):
        del session

    @staticmethod
    def _format_degrees(delta_deg, precision=False):
        val = float(delta_deg)
        if abs(val) < (0.05 if precision else 0.5):
            return "0\u00b0"
        if precision:
            return "%+.1f\u00b0" % val
        return "%+d\u00b0" % int(round(val))

    def _mode_badge_text(self):
        limb_kind = self.target.limb_kind if self.target is not None else "left_leg"
        spec = LIMB_TOPOLOGY.get(limb_kind, LIMB_TOPOLOGY["left_leg"])
        distal_lbl = spec["distal_label"]
        prox_lbl = spec["proximal_label"]
        if self.target_mode == "distal":
            return "%s ONLY" % distal_lbl
        if self.target_mode == "proximal":
            return "%s ONLY" % prox_lbl
        return "BOTH (%s+%s)" % (distal_lbl, prox_lbl)

    def _fcurve_overlay_elements(self):
        if (
            self.domain != "fcurve"
            or self.transform is None
            or self.target is None
        ):
            return (), (), ()

        plot_left, plot_top, plot_right, plot_bottom = self.transform.plot_rect
        plot_h = float(plot_bottom - plot_top)
        if plot_h <= 0.0:
            return (), (), ()

        c_t = float(self.target.center_time_ticks)
        ft = float(max(1, self.target.frame_ticks))
        core_half = max(0.5 * ft, float(self.core_frames) * ft)
        core_x0 = max(plot_left, self.transform.time_to_local_x(c_t - core_half))
        core_x1 = min(plot_right, self.transform.time_to_local_x(c_t + core_half))

        core_zones = []
        if core_x1 > core_x0:
            core_zones.append(
                (float(core_x0), float(plot_top), float(core_x1 - core_x0), plot_h)
            )

        falloff_zones = []
        if self.falloff_frames > 0:
            total_span = (float(self.core_frames) + float(self.falloff_frames)) * ft
            lw_x0 = max(plot_left, self.transform.time_to_local_x(c_t - total_span))
            lw_x1 = min(plot_right, self.transform.time_to_local_x(c_t - core_half))
            if lw_x1 > lw_x0:
                falloff_zones.append(
                    (float(lw_x0), float(plot_top), float(lw_x1 - lw_x0), plot_h)
                )
            rw_x0 = max(plot_left, self.transform.time_to_local_x(c_t + core_half))
            rw_x1 = min(plot_right, self.transform.time_to_local_x(c_t + total_span))
            if rw_x1 > rw_x0:
                falloff_zones.append(
                    (float(rw_x0), float(plot_top), float(rw_x1 - rw_x0), plot_h)
                )

        pts = []
        if self.mutation is not None:
            for t_ticks, val in self.mutation.active_zone_points():
                px, py = self.transform.key_local_point(t_ticks, val)
                if plot_left <= px <= plot_right and plot_top <= py <= plot_bottom:
                    pts.append((float(px), float(py)))

        return tuple(core_zones), tuple(falloff_zones), tuple(pts)

    def status(self, session):
        precision = bool(getattr(session, "precision_active", False))
        degree_text = self._format_degrees(self.delta_deg, precision=precision)
        factor = clamp(float(self.delta_deg) / DEFAULT_MAX_ANGLE_DEG, -1.0, 1.0)

        limb_kind = self.target.limb_kind if self.target is not None else "left_leg"
        spec = LIMB_TOPOLOGY.get(limb_kind, LIMB_TOPOLOGY["left_leg"])
        is_leg = bool(spec.get("is_leg"))

        accent = TARGET_MODE_COLORS.get(self.target_mode, (195, 145, 245, 235))
        custom_badges = [
            (spec["label"], (170, 185, 215, 225)),
            (self._mode_badge_text(), accent),
            ("RANGE: \u00b1%df" % int(self.core_frames), (95, 200, 235, 225)),
            ("FALLOFF: %df" % int(self.falloff_frames), (255, 195, 95, 225)),
        ]
        if is_leg and self.hips_vertical and self.target_mode in ("both", "proximal"):
            custom_badges.append(("HIPS: Y", (245, 165, 80, 225)))
        if self.sparse_mode == "per_frame":
            custom_badges.append(("PER-FRAME", (180, 180, 195, 220)))
        if self.target is not None and self.target.is_additive:
            custom_badges.append(("ADDITIVE", (140, 220, 175, 225)))
        if self.target is not None and self.target.reach_warning:
            custom_badges.append((self.target.reach_warning, (245, 110, 95, 235)))

        tel = (
            self.mutation.last_telemetry
            if self.mutation is not None
            else {}
        )
        orig_ang = float(tel.get("center_orig_angle_deg", 0.0))
        new_ang = float(tel.get("center_new_angle_deg", 0.0))
        delta_cm = float(tel.get("center_delta_cm", 0.0))
        key_count = (
            int(self.mutation.last_affected_keys)
            if self.mutation is not None
            else 0
        )

        subtitle = (
            "Flex: %.1f\u00b0 \u2192 %.1f\u00b0  \u2022  Chord: %+.2f cm  \u2022  Keys: %d"
            % (orig_ang, new_ang, delta_cm, key_count)
        )
        hint = (
            "Drag: Bend/Extend  \u2022  Wheel: Range  \u2022  Shift+Wheel: Falloff  \u2022  "
            "M: Mode  \u2022  [/]: Scrub"
        )
        if is_leg:
            hint += "  \u2022  V: Hips Y"

        core_zones, falloff_zones, points = self._fcurve_overlay_elements()

        return {
            "text": "",
            "feather_zones": core_zones,
            "falloff_zones": falloff_zones,
            "zone_color": CORE_ZONE_OVERLAY_COLOR,
            "highlight_points": points,
            "slider": {
                "mode": "bipolar",
                "title": "Limb Pop Sculpt",
                "subtitle": subtitle,
                "factor": float(factor),
                "percent_text": degree_text,
                "left_label": "Bend",
                "right_label": "Extend",
                "accent_color": accent,
                "custom_badges": tuple(custom_badges),
                "precision": precision,
                "snap": bool(session.snap_active),
                "numeric_text": str(session.numeric.text or ""),
                "hint": hint,
            },
            "_overlay_rect": self._overlay_geometry,
        }
