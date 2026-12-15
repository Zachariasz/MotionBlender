"""Dedicated NoFocus floating corner control bar for FCurve 2D Smooth & Grab Brushes."""

from __future__ import absolute_import

from ..interactions.floating_toolbar import (
    FloatingToolControlBar,
    sweep_stale_toolbars,
    valid_widget,
)


FCURVE_BRUSH_BAR_OBJECT_NAME = "MobuFCurveBrushControlBar"

FALLOFF_LABELS = {
    "smooth": "Smooth",
    "sphere": "Sphere",
    "linear": "Linear",
    "sharp": "Sharp",
}

AXIS_LOCK_LABELS = {
    None: "Free",
    "x": "X:Time",
    "y": "Y:Val",
}


def sweep_stale_fcurve_brush_toolbars(exclude_widgets=()):
    """Destroy any orphaned FCurve Brush control bars."""
    return sweep_stale_toolbars(
        (FCURVE_BRUSH_BAR_OBJECT_NAME,),
        exclude_widgets=exclude_widgets,
    )


class FCurveBrushControlBar(FloatingToolControlBar):
    """Compact NoFocus floating control bar pinned to the FCurve canvas corner."""

    OBJECT_NAME = FCURVE_BRUSH_BAR_OBJECT_NAME
    BORDER_RGBA = "rgba(95, 190, 245, 145)"
    DEFAULT_MARGIN_X = 12
    DEFAULT_MARGIN_Y = 8

    def __init__(self, callbacks=None, parent_window=None):
        super(FCurveBrushControlBar, self).__init__(
            callbacks=callbacks,
            parent_window=parent_window,
            title="CurveBrush",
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
            "R:45",
            "Cycle brush radius preset (25 / 45 / 80 / 130 px; [ / ] or Shift+Wheel)",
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
            "Cycle Grab axis lock: Free / X (Time) / Y (Value) (X / Y)",
            cb_key="cycle_axis",
        )
        self.btn_shape = self.make_button(
            "2D",
            "Toggle brush reach: 2D Circle vs 1D Time Band (X in Smooth / M in Grab)",
            cb_key="toggle_shape",
        )
        self.btn_lock = self.make_button(
            "Lock",
            "Lock selected keys as anchors (L)",
            cb_key="toggle_lock",
        )
        self.btn_sync = self.make_button(
            "Sync",
            "Snap / resync FCurve view transform (C)",
            cb_key="sync_view",
        )
        self.btn_close = self.make_button(
            "x",
            "Exit FCurve Brush (Esc / Enter / RMB)",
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
            self.btn_shape,
            self.btn_lock,
            self.btn_sync,
            self.btn_close,
        ):
            self.layout.addWidget(btn)

        self.widget.adjustSize()

    def update_state(
        self,
        tool_mode="smooth",
        radius_px=45,
        strength=0.35,
        falloff="smooth",
        axis_lock=None,
        reach_mode="2d",
        lock_selected=True,
        desynced=False,
        shift_down=False,
    ):
        if not valid_widget(self.widget):
            return
        state_key = (
            str(tool_mode or "smooth").lower(),
            int(radius_px),
            round(float(strength), 4),
            str(falloff).lower(),
            axis_lock if axis_lock in ("x", "y") else None,
            str(reach_mode or "2d").lower(),
            bool(lock_selected),
            bool(desynced),
            bool(shift_down),
        )
        if getattr(self, "_last_state", None) == state_key:
            return
        self._last_state = state_key
        is_grab = str(tool_mode or "smooth").lower() == "grab"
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
        self.btn_axis.setVisible(is_grab)
        if is_grab:
            self.btn_falloff.setText(
                FALLOFF_LABELS.get(str(falloff).lower(), str(falloff).title())
            )
            ax_key = axis_lock if axis_lock in ("x", "y") else None
            self.btn_axis.setText(AXIS_LOCK_LABELS.get(ax_key, "Free"))
            self.set_active_prop(self.btn_axis, ax_key is not None)

        is_1d = str(reach_mode or "2d").lower() == "1d_time"
        self.btn_shape.setText("1D" if is_1d else "2D")
        self.set_active_prop(self.btn_shape, is_1d)

        self.set_active_prop(self.btn_lock, bool(lock_selected))
        self.set_dynamic_prop(self.btn_sync, "warn", bool(desynced))

        self.widget.adjustSize()
