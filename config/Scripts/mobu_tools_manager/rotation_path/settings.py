"""Validated personal settings for the 3D Rotation Motion Path overlay."""

from __future__ import absolute_import


SUPPORTED_DISPLAY_MODES = ("ribbon", "triads", "xyz_trails", "ribbon_triads")
SUPPORTED_SPACE_MODES = ("world", "pivot", "local")
SUPPORTED_AIM_AXES = ("auto", "x", "y", "z", "-x", "-y", "-z")
SUPPORTED_COLOR_MODES = ("track", "angular_speed", "glitch")
GLITCH_THRESHOLD_PRESETS = (4.0, 8.0, 15.0, 25.0)
SUPPORTED_EDIT_MODES = ("view", "grab", "smooth")
SUPPORTED_GRAB_MODES = ("swing", "twist")
SUPPORTED_FALLOFFS = ("smooth", "sphere", "linear", "sharp")

DISPLAY_MODE_LABELS = {
    "ribbon": "Ribbon",
    "triads": "Triads",
    "xyz_trails": "XYZ Trails",
    "ribbon_triads": "Ribbon+XYZ",
}

SPACE_MODE_LABELS = {
    "world": "World",
    "pivot": "Pivot",
    "local": "Local",
}

AIM_AXIS_LABELS = {
    "auto": "Auto",
    "x": "+X",
    "y": "+Y",
    "z": "+Z",
    "-x": "-X",
    "-y": "-Y",
    "-z": "-Z",
}

COLOR_MODE_LABELS = {
    "track": "Track",
    "angular_speed": "Speed",
    "glitch": "Glitch",
}

EDIT_MODE_LABELS = {
    "view": "View",
    "grab": "Grab",
    "smooth": "Smooth",
}

GRAB_MODE_LABELS = {
    "swing": "Swing",
    "twist": "Twist",
}

FALLOFF_LABELS = {
    "smooth": "Smooth",
    "sphere": "Sphere",
    "linear": "Linear",
    "sharp": "Sharp",
}

DEFAULTS = {
    "display_mode": "ribbon",
    "space_mode": "world",
    "aim_axis": "auto",
    "radius_scale": 1.0,
    "ribbon_width_ratio": 0.22,
    "window_enabled": True,
    "window_frames": 30,
    "triad_step": 4,
    "triads_on_keys_only": False,
    "color_mode": "track",
    "glitch_threshold_deg": 8.0,
    "show_key_markers": True,
    "show_frame_numbers": False,
    "brush_radius_px": 75,
    "smooth_strength": 0.35,
    "grab_falloff": "smooth",
    "grab_mode": "swing",
    "lock_selected": False,
    "auto_tangents": True,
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


def validate_rotation_path_settings(values=None):
    """Validate and normalize 3D Rotation Motion Path visualization settings."""
    incoming = values if isinstance(values, dict) else {}

    display_mode = str(
        incoming.get("display_mode", DEFAULTS["display_mode"]) or ""
    ).strip().lower()
    if display_mode not in SUPPORTED_DISPLAY_MODES:
        raise ValueError(
            "Rotation path display_mode must be one of: %s."
            % ", ".join(SUPPORTED_DISPLAY_MODES)
        )

    space_mode = str(
        incoming.get("space_mode", DEFAULTS["space_mode"]) or ""
    ).strip().lower()
    if space_mode not in SUPPORTED_SPACE_MODES:
        raise ValueError(
            "Rotation path space_mode must be one of: %s."
            % ", ".join(SUPPORTED_SPACE_MODES)
        )

    aim_axis = str(
        incoming.get("aim_axis", DEFAULTS["aim_axis"]) or ""
    ).strip().lower()
    if aim_axis not in SUPPORTED_AIM_AXES:
        raise ValueError(
            "Rotation path aim_axis must be one of: %s."
            % ", ".join(SUPPORTED_AIM_AXES)
        )

    try:
        radius_scale = float(
            incoming.get("radius_scale", DEFAULTS["radius_scale"])
        )
    except (TypeError, ValueError):
        raise ValueError("Rotation path radius_scale must be a number.")
    if radius_scale < 0.25 or radius_scale > 4.0:
        raise ValueError(
            "Rotation path radius_scale must be between 0.25 and 4.0."
        )

    try:
        ribbon_width_ratio = float(
            incoming.get(
                "ribbon_width_ratio", DEFAULTS["ribbon_width_ratio"]
            )
        )
    except (TypeError, ValueError):
        raise ValueError("Rotation path ribbon_width_ratio must be a number.")
    if ribbon_width_ratio < 0.05 or ribbon_width_ratio > 0.6:
        raise ValueError(
            "Rotation path ribbon_width_ratio must be between 0.05 and 0.6."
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
        raise ValueError(
            "Rotation path window_frames must be a whole number of frames."
        )
    if window_frames < 5 or window_frames > 240:
        raise ValueError(
            "Rotation path window_frames must be between 5 and 240 frames."
        )

    try:
        triad_step = int(incoming.get("triad_step", DEFAULTS["triad_step"]))
    except (TypeError, ValueError):
        raise ValueError("Rotation path triad_step must be a whole number.")
    if triad_step < 1 or triad_step > 30:
        raise ValueError("Rotation path triad_step must be between 1 and 30.")

    triads_on_keys_only = _coerce_bool(
        incoming.get("triads_on_keys_only", DEFAULTS["triads_on_keys_only"]),
        DEFAULTS["triads_on_keys_only"],
    )

    color_mode = str(
        incoming.get("color_mode", DEFAULTS["color_mode"]) or ""
    ).strip().lower()
    if color_mode not in SUPPORTED_COLOR_MODES:
        raise ValueError(
            "Rotation path color_mode must be one of: %s."
            % ", ".join(SUPPORTED_COLOR_MODES)
        )

    try:
        glitch_threshold_deg = float(
            incoming.get(
                "glitch_threshold_deg", DEFAULTS["glitch_threshold_deg"]
            )
        )
    except (TypeError, ValueError):
        raise ValueError(
            "Rotation path glitch_threshold_deg must be a number."
        )
    if glitch_threshold_deg < 1.0 or glitch_threshold_deg > 90.0:
        raise ValueError(
            "Rotation path glitch_threshold_deg must be between 1.0 and 90.0."
        )

    show_key_markers = _coerce_bool(
        incoming.get("show_key_markers", DEFAULTS["show_key_markers"]),
        DEFAULTS["show_key_markers"],
    )
    show_frame_numbers = _coerce_bool(
        incoming.get("show_frame_numbers", DEFAULTS["show_frame_numbers"]),
        DEFAULTS["show_frame_numbers"],
    )

    try:
        brush_radius_px = int(
            incoming.get("brush_radius_px", DEFAULTS["brush_radius_px"])
        )
    except (TypeError, ValueError):
        raise ValueError("Rotation path brush_radius_px must be a whole number.")
    if brush_radius_px < 15 or brush_radius_px > 400:
        raise ValueError(
            "Rotation path brush_radius_px must be between 15 and 400 px."
        )

    try:
        smooth_strength = float(
            incoming.get("smooth_strength", DEFAULTS["smooth_strength"])
        )
    except (TypeError, ValueError):
        raise ValueError("Rotation path smooth_strength must be a number.")
    if smooth_strength < 0.05 or smooth_strength > 1.0:
        raise ValueError(
            "Rotation path smooth_strength must be between 0.05 and 1.0."
        )

    grab_falloff = str(
        incoming.get("grab_falloff", DEFAULTS["grab_falloff"]) or ""
    ).strip().lower()
    if grab_falloff not in SUPPORTED_FALLOFFS:
        raise ValueError(
            "Rotation path grab_falloff must be one of: %s."
            % ", ".join(SUPPORTED_FALLOFFS)
        )

    grab_mode = str(
        incoming.get("grab_mode", DEFAULTS["grab_mode"]) or ""
    ).strip().lower()
    if grab_mode not in SUPPORTED_GRAB_MODES:
        raise ValueError(
            "Rotation path grab_mode must be one of: %s."
            % ", ".join(SUPPORTED_GRAB_MODES)
        )

    lock_selected = _coerce_bool(
        incoming.get("lock_selected", DEFAULTS["lock_selected"]),
        DEFAULTS["lock_selected"],
    )
    auto_tangents = _coerce_bool(
        incoming.get("auto_tangents", DEFAULTS["auto_tangents"]),
        DEFAULTS["auto_tangents"],
    )

    return {
        "display_mode": display_mode,
        "space_mode": space_mode,
        "aim_axis": aim_axis,
        "radius_scale": round(radius_scale, 3),
        "ribbon_width_ratio": round(ribbon_width_ratio, 3),
        "window_enabled": window_enabled,
        "window_frames": window_frames,
        "triad_step": triad_step,
        "triads_on_keys_only": triads_on_keys_only,
        "color_mode": color_mode,
        "glitch_threshold_deg": round(glitch_threshold_deg, 2),
        "show_key_markers": show_key_markers,
        "show_frame_numbers": show_frame_numbers,
        "brush_radius_px": brush_radius_px,
        "smooth_strength": round(smooth_strength, 3),
        "grab_falloff": grab_falloff,
        "grab_mode": grab_mode,
        "lock_selected": lock_selected,
        "auto_tangents": auto_tangents,
    }
