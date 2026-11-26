"""Validated personal settings for managed FCurves tools."""

from __future__ import absolute_import


SUPPORTED_FEATHER_MODES = ("bridge", "relax")
SUPPORTED_BRUSH_MODES = ("2d", "1d_time")

DEFAULTS = {
    "feather_window_frames": 6,
    "feather_mode": "bridge",
    "feather_auto_tangents": True,
    "brush_radius_px": 45,
    "brush_strength": 0.35,
    "brush_lock_selected": True,
    "brush_mode": "2d",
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


def validate_fcurves_settings(values=None):
    """Validate and normalize FCurves tool settings."""
    incoming = values if isinstance(values, dict) else {}

    try:
        window_frames = int(
            incoming.get(
                "feather_window_frames",
                DEFAULTS["feather_window_frames"],
            )
        )
    except (TypeError, ValueError):
        raise ValueError("Feather window frames must be a whole number.")
    if window_frames < 1 or window_frames > 240:
        raise ValueError("Feather window frames must be between 1 and 240.")

    feather_mode = str(
        incoming.get("feather_mode", DEFAULTS["feather_mode"]) or ""
    ).strip().lower()
    if feather_mode not in SUPPORTED_FEATHER_MODES:
        raise ValueError(
            "Feather mode must be 'bridge' or 'relax'."
        )

    feather_auto_tangents = _coerce_bool(
        incoming.get(
            "feather_auto_tangents",
            DEFAULTS["feather_auto_tangents"],
        ),
        DEFAULTS["feather_auto_tangents"],
    )

    try:
        brush_radius_px = int(
            incoming.get(
                "brush_radius_px",
                DEFAULTS["brush_radius_px"],
            )
        )
    except (TypeError, ValueError):
        raise ValueError("Brush radius must be a whole number of pixels.")
    if brush_radius_px < 10 or brush_radius_px > 250:
        raise ValueError("Brush radius must be between 10 and 250 px.")

    try:
        brush_strength = float(
            incoming.get(
                "brush_strength",
                DEFAULTS["brush_strength"],
            )
        )
    except (TypeError, ValueError):
        raise ValueError("Brush strength must be a number.")
    if brush_strength < 0.05 or brush_strength > 1.0:
        raise ValueError("Brush strength must be between 0.05 and 1.0.")

    brush_lock_selected = _coerce_bool(
        incoming.get(
            "brush_lock_selected",
            DEFAULTS["brush_lock_selected"],
        ),
        DEFAULTS["brush_lock_selected"],
    )

    brush_mode = str(
        incoming.get("brush_mode", DEFAULTS["brush_mode"]) or ""
    ).strip().lower()
    if brush_mode not in SUPPORTED_BRUSH_MODES:
        raise ValueError("Brush mode must be '2d' or '1d_time'.")

    return {
        "feather_window_frames": window_frames,
        "feather_mode": feather_mode,
        "feather_auto_tangents": feather_auto_tangents,
        "brush_radius_px": brush_radius_px,
        "brush_strength": round(brush_strength, 4),
        "brush_lock_selected": brush_lock_selected,
        "brush_mode": brush_mode,
    }
