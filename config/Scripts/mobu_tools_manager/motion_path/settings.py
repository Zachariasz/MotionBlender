"""Validated personal settings for 3D Motion Path brush tools."""

from __future__ import absolute_import


SUPPORTED_GRAB_FALLOFFS = ("smooth", "sphere", "linear", "sharp")
SUPPORTED_FOOT_PIN_MODES = ("brush", "click_range")
SUPPORTED_BRUSH_LAST_MODES = ("smooth", "grab")

DEFAULTS = {
    "brush_last_mode": "smooth",
    "smooth_radius_px": 55,
    "smooth_strength": 0.35,
    "smooth_lock_selected": False,
    "smooth_auto_tangents": True,
    "grab_radius_px": 70,
    "grab_strength": 1.0,
    "grab_falloff": "smooth",
    "grab_lock_selected": False,
    "grab_auto_tangents": False,
    "window_enabled": False,
    "window_frames": 30,
    "foot_pin_mode": "brush",
    "foot_pin_radius_px": 55,
    "foot_pin_floor_y": 0.0,
    "foot_pin_snap_range": 15.0,
    "foot_pin_falloff_frames": 4,
    "foot_pin_lock_rotation": False,
    "foot_pin_auto_tangents": True,
}


def _coerce_bool(value, default):
    if value is None:
        return bool(default)
    if isinstance(value, bool):
        return value
    if isinstance(value, str):
        normalized = value.strip().lower()
        if normalized in ("true", "1", "yes", "on"):
            return True
        if normalized in ("false", "0", "no", "off"):
            return False
    return bool(value)


def validate_motion_path_settings(values=None):
    """Validate and normalize 3D Motion Path brush tool settings."""
    incoming = values if isinstance(values, dict) else {}

    brush_last_mode = str(
        incoming.get("brush_last_mode", DEFAULTS["brush_last_mode"]) or ""
    ).strip().lower()
    if brush_last_mode not in SUPPORTED_BRUSH_LAST_MODES:
        raise ValueError(
            "Motion Path brush last mode must be one of: %s."
            % ", ".join(SUPPORTED_BRUSH_LAST_MODES)
        )

    try:
        smooth_radius_px = int(
            incoming.get("smooth_radius_px", DEFAULTS["smooth_radius_px"])
        )
    except (TypeError, ValueError):
        raise ValueError("Motion Path smooth radius must be a whole number of pixels.")
    if smooth_radius_px < 10 or smooth_radius_px > 300:
        raise ValueError("Motion Path smooth radius must be between 10 and 300 px.")

    try:
        smooth_strength = float(
            incoming.get("smooth_strength", DEFAULTS["smooth_strength"])
        )
    except (TypeError, ValueError):
        raise ValueError("Motion Path smooth strength must be a number.")
    if smooth_strength < 0.05 or smooth_strength > 1.0:
        raise ValueError("Motion Path smooth strength must be between 0.05 and 1.0.")

    smooth_lock_selected = _coerce_bool(
        incoming.get("smooth_lock_selected", DEFAULTS["smooth_lock_selected"]),
        DEFAULTS["smooth_lock_selected"],
    )
    smooth_auto_tangents = _coerce_bool(
        incoming.get("smooth_auto_tangents", DEFAULTS["smooth_auto_tangents"]),
        DEFAULTS["smooth_auto_tangents"],
    )

    try:
        grab_radius_px = int(
            incoming.get("grab_radius_px", DEFAULTS["grab_radius_px"])
        )
    except (TypeError, ValueError):
        raise ValueError("Motion Path grab radius must be a whole number of pixels.")
    if grab_radius_px < 10 or grab_radius_px > 400:
        raise ValueError("Motion Path grab radius must be between 10 and 400 px.")

    try:
        grab_strength = float(
            incoming.get("grab_strength", DEFAULTS["grab_strength"])
        )
    except (TypeError, ValueError):
        raise ValueError("Motion Path grab strength must be a number.")
    if grab_strength < 0.05 or grab_strength > 1.0:
        raise ValueError("Motion Path grab strength must be between 0.05 and 1.0.")

    grab_falloff = str(
        incoming.get("grab_falloff", DEFAULTS["grab_falloff"]) or ""
    ).strip().lower()
    if grab_falloff not in SUPPORTED_GRAB_FALLOFFS:
        raise ValueError(
            "Motion Path grab falloff must be one of: %s."
            % ", ".join(SUPPORTED_GRAB_FALLOFFS)
        )

    grab_lock_selected = _coerce_bool(
        incoming.get("grab_lock_selected", DEFAULTS["grab_lock_selected"]),
        DEFAULTS["grab_lock_selected"],
    )
    grab_auto_tangents = _coerce_bool(
        incoming.get("grab_auto_tangents", DEFAULTS["grab_auto_tangents"]),
        DEFAULTS["grab_auto_tangents"],
    )

    window_enabled = _coerce_bool(
        incoming.get("window_enabled", DEFAULTS["window_enabled"]),
        DEFAULTS["window_enabled"],
    )
    try:
        window_frames = int(
            incoming.get("window_frames", DEFAULTS["window_frames"])
        )
    except (TypeError, ValueError):
        raise ValueError("Motion Path window frames must be a whole number.")
    if window_frames < 3 or window_frames > 240:
        raise ValueError("Motion Path window frames must be between 3 and 240.")

    foot_pin_mode = str(
        incoming.get("foot_pin_mode", DEFAULTS["foot_pin_mode"]) or ""
    ).strip().lower()
    if foot_pin_mode not in SUPPORTED_FOOT_PIN_MODES:
        raise ValueError(
            "Foot Pin mode must be one of: %s."
            % ", ".join(SUPPORTED_FOOT_PIN_MODES)
        )

    try:
        foot_pin_radius_px = int(
            incoming.get("foot_pin_radius_px", DEFAULTS["foot_pin_radius_px"])
        )
    except (TypeError, ValueError):
        raise ValueError("Foot Pin radius must be a whole number of pixels.")
    if foot_pin_radius_px < 10 or foot_pin_radius_px > 300:
        raise ValueError("Foot Pin radius must be between 10 and 300 px.")

    try:
        foot_pin_floor_y = float(
            incoming.get("foot_pin_floor_y", DEFAULTS["foot_pin_floor_y"])
        )
    except (TypeError, ValueError):
        raise ValueError("Foot Pin Floor Y must be a number.")
    if foot_pin_floor_y < -100000.0 or foot_pin_floor_y > 100000.0:
        raise ValueError("Foot Pin Floor Y must be between -100000 and 100000.")

    try:
        foot_pin_snap_range = float(
            incoming.get("foot_pin_snap_range", DEFAULTS["foot_pin_snap_range"])
        )
    except (TypeError, ValueError):
        raise ValueError("Foot Pin snap range must be a number.")
    if foot_pin_snap_range < 0.0 or foot_pin_snap_range > 500.0:
        raise ValueError("Foot Pin snap range must be between 0.0 and 500.0.")

    try:
        foot_pin_falloff_frames = int(
            incoming.get(
                "foot_pin_falloff_frames", DEFAULTS["foot_pin_falloff_frames"]
            )
        )
    except (TypeError, ValueError):
        raise ValueError("Foot Pin falloff frames must be a whole number.")
    if foot_pin_falloff_frames < 0 or foot_pin_falloff_frames > 60:
        raise ValueError("Foot Pin falloff frames must be between 0 and 60.")

    foot_pin_lock_rotation = _coerce_bool(
        incoming.get("foot_pin_lock_rotation", DEFAULTS["foot_pin_lock_rotation"]),
        DEFAULTS["foot_pin_lock_rotation"],
    )
    foot_pin_auto_tangents = _coerce_bool(
        incoming.get("foot_pin_auto_tangents", DEFAULTS["foot_pin_auto_tangents"]),
        DEFAULTS["foot_pin_auto_tangents"],
    )

    return {
        "brush_last_mode": str(brush_last_mode),
        "smooth_radius_px": int(smooth_radius_px),
        "smooth_strength": float(smooth_strength),
        "smooth_lock_selected": bool(smooth_lock_selected),
        "smooth_auto_tangents": bool(smooth_auto_tangents),
        "grab_radius_px": int(grab_radius_px),
        "grab_strength": float(grab_strength),
        "grab_falloff": str(grab_falloff),
        "grab_lock_selected": bool(grab_lock_selected),
        "grab_auto_tangents": bool(grab_auto_tangents),
        "window_enabled": bool(window_enabled),
        "window_frames": int(window_frames),
        "foot_pin_mode": str(foot_pin_mode),
        "foot_pin_radius_px": int(foot_pin_radius_px),
        "foot_pin_floor_y": float(foot_pin_floor_y),
        "foot_pin_snap_range": float(foot_pin_snap_range),
        "foot_pin_falloff_frames": int(foot_pin_falloff_frames),
        "foot_pin_lock_rotation": bool(foot_pin_lock_rotation),
        "foot_pin_auto_tangents": bool(foot_pin_auto_tangents),
    }
