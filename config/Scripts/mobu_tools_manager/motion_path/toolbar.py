"""Dedicated NoFocus floating toolbars for 3D Motion Path Brushes and 3D Foot Pin."""

from __future__ import absolute_import

from ..interactions.floating_toolbar import (
    FloatingToolControlBar,
    sweep_stale_toolbars,
    valid_widget,
)
from .math_ops import FALLOFF_LABELS


MOTION_PATH_BRUSH_BAR_OBJECT_NAME = "MobuMotionPathBrushControlBar"
FOOT_PIN_BAR_OBJECT_NAME = "MobuFootPinControlBar"


def sweep_stale_motion_path_toolbars(exclude_widgets=()):
    """Destroy any orphaned 3D Motion Path Brush or 3D Foot Pin control bars."""
    return sweep_stale_toolbars(
        (MOTION_PATH_BRUSH_BAR_OBJECT_NAME, FOOT_PIN_BAR_OBJECT_NAME),
        exclude_widgets=exclude_widgets,
    )


class MotionPathBrushControlBar(FloatingToolControlBar):
    """Compact NoFocus corner control bar for 3D Motion Path Smooth & Grab Brushes."""

    OBJECT_NAME = MOTION_PATH_BRUSH_BAR_OBJECT_NAME
    BORDER_RGBA = "rgba(95, 190, 245, 145)"
    DEFAULT_MARGIN_X = 12
    DEFAULT_MARGIN_Y = 34

    def __init__(self, callbacks=None, parent_window=None):
        super(MotionPathBrushControlBar, self).__init__(
            callbacks=callbacks,
            parent_window=parent_window,
            title="Path",
        )

        self.btn_mode = self.make_button(
            "Smooth",
            "Switch brush mode: Smooth <-> Grab (Tab / G / S)",
            cb_key="switch_mode",
            props={"edit": "true"},
        )
        self.btn_radius_down = self.make_button(
            "-",
            "Decrease brush radius ([ or Shift+Wheel)",
            cb_key="radius_down",
            compact=True,
        )
        self.btn_radius = self.make_button(
            "R:55",
            "Cycle brush radius preset (30 / 55 / 90 / 140 px; [ / ] or Shift+Wheel)",
            cb_key="cycle_radius",
        )
        self.btn_radius_up = self.make_button(
            "+",
            "Increase brush radius (] or Shift+Wheel)",
            cb_key="radius_up",
            compact=True,
        )

        self.btn_strength_down = self.make_button(
            "-",
            "Decrease smooth strength (-)",
            cb_key="strength_down",
            compact=True,
        )
        self.btn_strength = self.make_button(
            "Str:35%",
            "Cycle smooth strength preset (15% / 35% / 60% / 85%; - / =)",
            cb_key="cycle_strength",
        )
        self.btn_strength_up = self.make_button(
            "+",
            "Increase smooth strength (=)",
            cb_key="strength_up",
            compact=True,
        )

        self.btn_falloff = self.make_button(
            "Smooth",
            "Cycle Grab falloff: Smooth / Sphere / Linear / Sharp (F)",
            cb_key="cycle_falloff",
        )
        self.btn_axis = self.make_button(
            "Free",
            "Cycle world axis/plane constraint: Free / X / Y / Z / YZ / XZ / XY (X/Y/Z, Shift+X/Y/Z)",
            cb_key="cycle_axis",
        )
        self.btn_window = self.make_button(
            "Full",
            "Cycle time window: Full / ±15f / ±30f / ±60f (W toggle, ,/. resize)",
            cb_key="cycle_window",
        )
        self.btn_lock = self.make_button(
            "Lock",
            "Lock selected keys as anchors (L)",
            cb_key="toggle_lock",
        )
        self.btn_tan = self.make_button(
            "Tan",
            "Auto-tangent edited keys (T)",
            cb_key="toggle_tangents",
        )
        self.btn_loop_pin = self.make_button(
            "Ends:Pin",
            "Toggle loop start/end key pinning (P)",
            cb_key="toggle_loop_pin",
        )
        self.btn_loop_pin.setVisible(False)
        self.btn_close = self.make_button(
            "x",
            "Exit 3D Motion Path Brush (Esc / Enter / RMB)",
            cb_key="close",
            compact=True,
            object_name="CloseBtn",
        )

        for btn in (
            self.btn_mode,
            self.btn_radius_down,
            self.btn_radius,
            self.btn_radius_up,
            self.btn_strength_down,
            self.btn_strength,
            self.btn_strength_up,
            self.btn_falloff,
            self.btn_axis,
            self.btn_window,
            self.btn_lock,
            self.btn_tan,
            self.btn_loop_pin,
            self.btn_close,
        ):
            self.layout.addWidget(btn)

        self.widget.adjustSize()

    def update_state(
        self,
        mode="smooth",
        target_labels=(),
        radius_px=55,
        strength=0.35,
        falloff="smooth",
        axis_label="Free",
        window_enabled=False,
        window_frames=30,
        lock_selected=False,
        locked_count=0,
        auto_tangents=True,
        has_loop=False,
        loop_pin_endpoints=True,
        shift_down=False,
    ):
        if not valid_widget(self.widget):
            return
        state_key = (
            str(mode or "smooth").lower(),
            tuple(str(lbl) for lbl in (target_labels or ())),
            int(radius_px),
            round(float(strength), 4),
            str(falloff).lower(),
            str(axis_label or "Free").strip(),
            bool(window_enabled),
            int(window_frames),
            bool(lock_selected),
            int(locked_count),
            bool(auto_tangents),
            bool(has_loop),
            bool(loop_pin_endpoints),
            bool(shift_down),
        )
        if getattr(self, "_last_state", None) == state_key:
            return
        self._last_state = state_key
        if not target_labels:
            title = "Path"
        elif len(target_labels) == 1:
            name = str(target_labels[0])
            if len(name) > 14:
                name = name[:12] + ".."
            title = "Path: %s" % name
        else:
            title = "Path: %d objs" % len(target_labels)
        self.title_label.setText(title)

        is_grab = str(mode or "smooth").lower() == "grab"
        self.btn_mode.setText("Grab" if is_grab else "Smooth")
        self.set_dynamic_prop(self.btn_mode, "edit", is_grab)
        self.set_active_prop(self.btn_mode, True)

        self.btn_radius.setText("R:%d" % int(radius_px))

        for w in (self.btn_strength_down, self.btn_strength, self.btn_strength_up):
            w.setVisible(not is_grab)
        if not is_grab:
            eff_pct = int(round(float(strength) * (25.0 if shift_down else 100.0)))
            self.btn_strength.setText("Str:%d%%" % eff_pct)

        self.btn_falloff.setVisible(is_grab)
        if is_grab:
            self.btn_falloff.setText(
                FALLOFF_LABELS.get(str(falloff).lower(), str(falloff).title())
            )

        raw_axis = str(axis_label or "Free").strip()
        upper_axis = raw_axis.upper()
        if upper_axis in ("ALL XYZ", "ALL", "FREE", "FREE 3D") or upper_axis.startswith("FREE"):
            short_axis = "Free"
            axis_active = False
        elif upper_axis.startswith("AXIS "):
            short_axis = raw_axis[5:].strip()
            axis_active = True
        elif upper_axis.startswith("PLANE "):
            short_axis = raw_axis[6:].strip()
            axis_active = True
        else:
            short_axis = raw_axis
            axis_active = upper_axis != "FREE"
        self.btn_axis.setText(short_axis)
        self.set_active_prop(self.btn_axis, axis_active)

        if window_enabled:
            self.btn_window.setText("±%df" % int(window_frames))
        else:
            self.btn_window.setText("Full")
        self.set_active_prop(self.btn_window, bool(window_enabled))

        if lock_selected and int(locked_count) > 0:
            self.btn_lock.setText("Lock(%d)" % int(locked_count))
        else:
            self.btn_lock.setText("Lock")
        self.set_active_prop(self.btn_lock, bool(lock_selected))

        self.set_active_prop(self.btn_tan, bool(auto_tangents))

        self.btn_loop_pin.setVisible(bool(has_loop))
        if has_loop:
            self.btn_loop_pin.setText(
                "Ends:Pin" if loop_pin_endpoints else "Ends:Free"
            )
            self.set_active_prop(self.btn_loop_pin, bool(loop_pin_endpoints))

        self.widget.adjustSize()


class FootPinControlBar(FloatingToolControlBar):
    """Compact NoFocus corner control bar for the 3D Foot Pin viewport tool."""

    OBJECT_NAME = FOOT_PIN_BAR_OBJECT_NAME
    BORDER_RGBA = "rgba(80, 220, 165, 165)"
    DEFAULT_MARGIN_X = 12
    DEFAULT_MARGIN_Y = 34

    def __init__(self, callbacks=None, parent_window=None):
        super(FootPinControlBar, self).__init__(
            callbacks=callbacks,
            parent_window=parent_window,
            title="FootPin",
        )

        self.btn_mode = self.make_button(
            "Brush",
            "Switch mode: Brush <-> Click+Range (Shift+Tab / B)",
            cb_key="toggle_mode",
            props={"edit": "true"},
        )

        # Brush-mode controls
        self.btn_radius_down = self.make_button(
            "-",
            "Decrease brush radius ([ or Shift+Wheel)",
            cb_key="radius_down",
            compact=True,
        )
        self.btn_radius = self.make_button(
            "R:55",
            "Cycle brush radius preset (30 / 55 / 90 / 140 px; [ / ])",
            cb_key="cycle_radius",
        )
        self.btn_radius_up = self.make_button(
            "+",
            "Increase brush radius (] or Shift+Wheel)",
            cb_key="radius_up",
            compact=True,
        )
        self.btn_snap_down = self.make_button(
            "-",
            "Decrease Floor Y snap range (-)",
            cb_key="snap_down",
            compact=True,
        )
        self.btn_snap = self.make_button(
            "Snap:15",
            "Cycle Floor Y snap range (5 / 15 / 30 / 60 cm; - / =)",
            cb_key="cycle_snap",
        )
        self.btn_snap_up = self.make_button(
            "+",
            "Increase Floor Y snap range (=)",
            cb_key="snap_up",
            compact=True,
        )

        # Click+Range controls
        self.btn_snap_foot = self.make_button(
            "Snap Foot",
            "Snap pin vertically under foot at current frame (Space / LMB)",
            cb_key="snap_under_foot",
            props={"confirm": "true"},
        )
        self.btn_side = self.make_button(
            "FWD ->",
            "Flip active range side: FWD -> / <- BWD (Tab)",
            cb_key="flip_side",
        )
        self.btn_range_down = self.make_button(
            "-",
            "Shrink active range side by 1 frame (Wheel down)",
            cb_key="range_down",
            compact=True,
        )
        self.btn_range = self.make_button(
            "-0..+0f",
            "Active pin range (click to flip FWD / BWD; Wheel resizes)",
            cb_key="flip_side",
        )
        self.btn_range_up = self.make_button(
            "+",
            "Expand active range side by 1 frame (Wheel up)",
            cb_key="range_up",
            compact=True,
        )
        self.btn_axis_x = self.make_button(
            "X",
            "Precision move pin along global X (X)",
            cb_key="axis_x",
            compact=True,
            props={"axis": "x"},
        )
        self.btn_axis_z = self.make_button(
            "Z",
            "Precision move pin along global Z (Z)",
            cb_key="axis_z",
            compact=True,
            props={"axis": "z"},
        )

        # Shared Floor Y controls
        self.btn_floor_down = self.make_button(
            "-",
            "Lower Floor Y by 1 cm (Down / Shift+Down)",
            cb_key="floor_down",
            compact=True,
        )
        self.btn_floor_y = self.make_button(
            "Y:0.0",
            "Interactive Floor Y slide along global Y (Y)",
            cb_key="axis_y",
            props={"axis": "y"},
        )
        self.btn_floor_up = self.make_button(
            "+",
            "Raise Floor Y by 1 cm (Up / Shift+Up)",
            cb_key="floor_up",
            compact=True,
        )
        self.btn_floor_pick = self.make_button(
            "Pick",
            "Pick Floor Y from foot sole at current frame (G)",
            cb_key="floor_pick",
        )
        self.btn_floor_zero = self.make_button(
            "0",
            "Reset Floor Y to 0.0 cm (0)",
            cb_key="floor_zero",
            compact=True,
        )

        # Shared Falloff controls
        self.btn_falloff_down = self.make_button(
            "-",
            "Decrease falloff by 1 frame (Wheel in Brush / Shift+Wheel in Click+Range)",
            cb_key="falloff_down",
            compact=True,
        )
        self.btn_falloff = self.make_button(
            "Fall:4f",
            "Cycle falloff preset: 0 / 2 / 4 / 8 / 12 frames",
            cb_key="cycle_falloff",
        )
        self.btn_falloff_up = self.make_button(
            "+",
            "Increase falloff by 1 frame (Wheel in Brush / Shift+Wheel in Click+Range)",
            cb_key="falloff_up",
            compact=True,
        )

        # Shared Toggles
        self.btn_rot = self.make_button(
            "Rot",
            "Lock Lcl Rotation during foot pin (R)",
            cb_key="toggle_rot",
        )
        self.btn_tan = self.make_button(
            "Tan",
            "Auto-tangent falloff boundary keys (T)",
            cb_key="toggle_tan",
        )

        # Staged Commit / Discard + Close
        self.btn_apply = self.make_button(
            "Apply",
            "Commit current pin and stay in Foot Pin for next step (Space)",
            cb_key="apply_staged",
            props={"confirm": "true"},
        )
        self.btn_discard = self.make_button(
            "Undo",
            "Discard staged preview without exiting Foot Pin",
            cb_key="cancel_staged",
        )
        self.btn_close = self.make_button(
            "x",
            "Exit 3D Foot Pin (Esc / Enter / RMB)",
            cb_key="close",
            compact=True,
            object_name="CloseBtn",
        )

        for btn in (
            self.btn_mode,
            self.btn_radius_down,
            self.btn_radius,
            self.btn_radius_up,
            self.btn_snap_down,
            self.btn_snap,
            self.btn_snap_up,
            self.btn_snap_foot,
            self.btn_side,
            self.btn_range_down,
            self.btn_range,
            self.btn_range_up,
            self.btn_axis_x,
            self.btn_axis_z,
            self.btn_floor_down,
            self.btn_floor_y,
            self.btn_floor_up,
            self.btn_floor_pick,
            self.btn_floor_zero,
            self.btn_falloff_down,
            self.btn_falloff,
            self.btn_falloff_up,
            self.btn_rot,
            self.btn_tan,
            self.btn_apply,
            self.btn_discard,
            self.btn_close,
        ):
            self.layout.addWidget(btn)

        self._last_state = None
        self.widget.adjustSize()

    def update_state(
        self,
        mode="brush",
        staged=False,
        radius_px=55,
        floor_y=0.0,
        floor_snap_range=15.0,
        falloff_frames=4,
        lock_rotation=False,
        auto_tangents=True,
        bwd_frames=0,
        fwd_frames=0,
        active_range_side="forward",
        axis_move_axis=None,
    ):
        if not valid_widget(self.widget):
            return
        is_brush = str(mode or "brush").lower() == "brush"
        is_click = not is_brush
        is_staged = bool(staged)
        fy = float(floor_y)
        if abs(fy) < 0.05:
            fy = 0.0
        state_key = (
            is_brush,
            is_staged,
            int(radius_px),
            round(fy, 1),
            round(float(floor_snap_range), 1),
            int(falloff_frames),
            bool(lock_rotation),
            bool(auto_tangents),
            int(bwd_frames),
            int(fwd_frames),
            str(active_range_side or "forward").lower(),
            axis_move_axis,
        )
        if state_key == self._last_state:
            return
        self._last_state = state_key

        self.btn_mode.setText("Brush" if is_brush else "Click+Range")
        self.set_dynamic_prop(self.btn_mode, "edit", is_click)
        self.set_active_prop(self.btn_mode, True)

        # Brush widgets
        for w in (
            self.btn_radius_down,
            self.btn_radius,
            self.btn_radius_up,
            self.btn_snap_down,
            self.btn_snap,
            self.btn_snap_up,
        ):
            w.setVisible(is_brush)
        if is_brush:
            self.btn_radius.setText("R:%d" % int(radius_px))
            self.btn_snap.setText("Snap:%g" % round(float(floor_snap_range), 1))

        # Click+Range widgets
        self.btn_snap_foot.setVisible(is_click and not is_staged)
        for w in (
            self.btn_side,
            self.btn_range_down,
            self.btn_range,
            self.btn_range_up,
            self.btn_axis_x,
            self.btn_axis_z,
        ):
            w.setVisible(is_click and is_staged)
        if is_click and is_staged:
            is_fwd = str(active_range_side or "forward").lower() == "forward"
            self.btn_side.setText("FWD ->" if is_fwd else "<- BWD")
            self.set_active_prop(self.btn_side, True)
            self.btn_range.setText("-%d..+%df" % (int(bwd_frames), int(fwd_frames)))
            self.set_active_prop(self.btn_axis_x, axis_move_axis == "x")
            self.set_active_prop(self.btn_axis_z, axis_move_axis == "z")

        # Shared Floor Y
        self.btn_floor_y.setText("Y:%.1f" % fy)
        self.set_active_prop(self.btn_floor_y, axis_move_axis == "y")

        # Shared Falloff
        self.btn_falloff.setText("Fall:%df" % int(falloff_frames))

        # Toggles
        self.set_active_prop(self.btn_rot, bool(lock_rotation))
        self.set_active_prop(self.btn_tan, bool(auto_tangents))

        # Staged commit / discard
        self.btn_apply.setVisible(is_staged)
        self.btn_discard.setVisible(is_staged)

        self.widget.adjustSize()
