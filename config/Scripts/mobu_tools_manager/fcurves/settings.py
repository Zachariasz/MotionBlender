"""Validated personal settings for managed FCurves tools."""

from __future__ import absolute_import


SUPPORTED_FEATHER_MODES = ("bridge", "relax")
SUPPORTED_SMOOTH_KEYS_MODES = ("hermite", "linear")
SUPPORTED_BRUSH_MODES = ("2d", "1d_time")
SUPPORTED_BRUSH_LAST_MODES = ("smooth", "grab")
SUPPORTED_BRUSH_CAMERA_SYNC_MODES = ("auto", "always_frame", "off")
SUPPORTED_GRAB_FALLOFFS = ("smooth", "sphere", "linear", "sharp")
SUPPORTED_WARP_INTERPOLATIONS = ("pchip", "catmull_rom", "linear")
SUPPORTED_WARP_COMMIT_MODES = ("direct", "additive_layer")
SUPPORTED_WARP_SEED_MODES = ("extrema", "uniform")
SUPPORTED_CONTACT_Y_TARGETS = (
    "floor_zero",
    "zone_min",
    "zone_median",
    "first_key",
)
SUPPORTED_CONTACT_XZ_TARGETS = ("zone_median", "zone_mean", "first_key")
SUPPORTED_CONTACT_DETECTION_MODES = ("auto", "3d", "per_axis")
SUPPORTED_KNEE_POP_TARGET_MODES = ("auto", "hips", "foot", "both")
SUPPORTED_LIMB_SCULPT_TARGET_MODES = ("both", "distal", "proximal")
SUPPORTED_LIMB_SCULPT_SPARSE_MODES = ("smart", "per_frame")

DEFAULTS = {
    "feather_window_frames": 6,
    "feather_mode": "bridge",
    "feather_auto_tangents": True,
    "smooth_keys_mode": "hermite",
    "smooth_keys_tension": 1.0,
    "smooth_keys_auto_tangents": True,
    "flatten_edge_tension": 0.65,
    "brush_last_mode": "smooth",
    "brush_radius_px": 45,
    "brush_strength": 0.35,
    "brush_lock_selected": True,
    "brush_mode": "2d",
    "brush_camera_sync": "auto",
    "grab_brush_radius_px": 60,
    "grab_brush_strength": 1.0,
    "grab_brush_falloff": "smooth",
    "grab_brush_lock_selected": True,
    "grab_brush_mode": "2d",
    "grab_brush_auto_tangents": False,
    "warp_interpolation": "pchip",
    "warp_commit_mode": "direct",
    "warp_seed_mode": "extrema",
    "warp_max_nodes": 9,
    "warp_show_ghost": True,
    "contact_sensitivity": 0.6,
    "contact_y_target": "floor_zero",
    "contact_floor_y": 0.0,
    "contact_xz_target": "zone_median",
    "contact_detection_mode": "auto",
    "contact_min_frames": 3,
    "contact_edge_feather_frames": 2,
    "contact_include_rotation": False,
    "knee_pop_soft_margin": 0.015,
    "knee_pop_snap_threshold": 4.5,
    "knee_pop_target_mode": "auto",
    "knee_pop_feather_frames": 4,
    "limb_sculpt_core_frames": 2,
    "limb_sculpt_falloff_frames": 4,
    "limb_sculpt_target_mode": "both",
    "limb_sculpt_sparse_mode": "smart",
    "limb_sculpt_hips_vertical": False,
    "falloff_radius": 0.0,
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
    if feather_mode == "match_edge":
        feather_mode = DEFAULTS["feather_mode"]
    if feather_mode not in SUPPORTED_FEATHER_MODES:
        raise ValueError("Feather mode must be 'bridge' or 'relax'.")

    feather_auto_tangents = _coerce_bool(
        incoming.get(
            "feather_auto_tangents",
            DEFAULTS["feather_auto_tangents"],
        ),
        DEFAULTS["feather_auto_tangents"],
    )

    smooth_keys_mode = str(
        incoming.get("smooth_keys_mode", DEFAULTS["smooth_keys_mode"]) or ""
    ).strip().lower()
    if smooth_keys_mode not in SUPPORTED_SMOOTH_KEYS_MODES:
        raise ValueError("Smooth keys mode must be 'hermite' or 'linear'.")

    try:
        smooth_keys_tension = float(
            incoming.get(
                "smooth_keys_tension",
                DEFAULTS["smooth_keys_tension"],
            )
        )
    except (TypeError, ValueError):
        raise ValueError("Smooth keys tension must be a number.")
    if smooth_keys_tension < 0.0 or smooth_keys_tension > 1.0:
        raise ValueError("Smooth keys tension must be between 0.0 and 1.0.")

    smooth_keys_auto_tangents = _coerce_bool(
        incoming.get(
            "smooth_keys_auto_tangents",
            DEFAULTS["smooth_keys_auto_tangents"],
        ),
        DEFAULTS["smooth_keys_auto_tangents"],
    )

    try:
        raw_tension = incoming.get("flatten_edge_tension")
        if raw_tension is None:
            raw_tension = incoming.get(
                "feather_edge_tension",
                DEFAULTS["flatten_edge_tension"],
            )
        flatten_edge_tension = float(raw_tension)
    except (TypeError, ValueError):
        raise ValueError("Flatten edge tension must be a number.")
    if flatten_edge_tension < 0.0 or flatten_edge_tension > 1.0:
        raise ValueError("Flatten edge tension must be between 0.0 and 1.0.")

    brush_last_mode = str(
        incoming.get("brush_last_mode", DEFAULTS["brush_last_mode"]) or ""
    ).strip().lower()
    if brush_last_mode not in SUPPORTED_BRUSH_LAST_MODES:
        raise ValueError("Brush last mode must be 'smooth' or 'grab'.")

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

    brush_camera_sync = str(
        incoming.get("brush_camera_sync", DEFAULTS["brush_camera_sync"]) or ""
    ).strip().lower()
    if brush_camera_sync not in SUPPORTED_BRUSH_CAMERA_SYNC_MODES:
        raise ValueError(
            "Brush camera sync must be 'auto', 'always_frame', or 'off'."
        )

    try:
        grab_brush_radius_px = int(
            incoming.get(
                "grab_brush_radius_px",
                DEFAULTS["grab_brush_radius_px"],
            )
        )
    except (TypeError, ValueError):
        raise ValueError("Grab brush radius must be a whole number of pixels.")
    if grab_brush_radius_px < 10 or grab_brush_radius_px > 400:
        raise ValueError("Grab brush radius must be between 10 and 400 px.")

    try:
        grab_brush_strength = float(
            incoming.get(
                "grab_brush_strength",
                DEFAULTS["grab_brush_strength"],
            )
        )
    except (TypeError, ValueError):
        raise ValueError("Grab brush strength must be a number.")
    if grab_brush_strength < 0.05 or grab_brush_strength > 1.0:
        raise ValueError("Grab brush strength must be between 0.05 and 1.0.")

    grab_brush_falloff = str(
        incoming.get("grab_brush_falloff", DEFAULTS["grab_brush_falloff"]) or ""
    ).strip().lower()
    if grab_brush_falloff not in SUPPORTED_GRAB_FALLOFFS:
        raise ValueError(
            "Grab brush falloff must be 'smooth', 'sphere', 'linear', or 'sharp'."
        )

    grab_brush_lock_selected = _coerce_bool(
        incoming.get(
            "grab_brush_lock_selected",
            DEFAULTS["grab_brush_lock_selected"],
        ),
        DEFAULTS["grab_brush_lock_selected"],
    )

    grab_brush_mode = str(
        incoming.get("grab_brush_mode", DEFAULTS["grab_brush_mode"]) or ""
    ).strip().lower()
    if grab_brush_mode not in SUPPORTED_BRUSH_MODES:
        raise ValueError("Grab brush mode must be '2d' or '1d_time'.")

    grab_brush_auto_tangents = _coerce_bool(
        incoming.get(
            "grab_brush_auto_tangents",
            DEFAULTS["grab_brush_auto_tangents"],
        ),
        DEFAULTS["grab_brush_auto_tangents"],
    )

    warp_interpolation = str(
        incoming.get("warp_interpolation", DEFAULTS["warp_interpolation"]) or ""
    ).strip().lower()
    if warp_interpolation not in SUPPORTED_WARP_INTERPOLATIONS:
        raise ValueError(
            "Warp interpolation must be 'pchip', 'catmull_rom', or 'linear'."
        )

    warp_commit_mode = str(
        incoming.get("warp_commit_mode", DEFAULTS["warp_commit_mode"]) or ""
    ).strip().lower()
    if warp_commit_mode not in SUPPORTED_WARP_COMMIT_MODES:
        raise ValueError(
            "Warp commit mode must be 'direct' or 'additive_layer'."
        )

    warp_seed_mode = str(
        incoming.get("warp_seed_mode", DEFAULTS["warp_seed_mode"]) or ""
    ).strip().lower()
    if warp_seed_mode not in SUPPORTED_WARP_SEED_MODES:
        raise ValueError("Warp seed mode must be 'extrema' or 'uniform'.")

    try:
        warp_max_nodes = int(
            incoming.get("warp_max_nodes", DEFAULTS["warp_max_nodes"])
        )
    except (TypeError, ValueError):
        raise ValueError("Warp max nodes must be a whole number.")
    if warp_max_nodes < 2 or warp_max_nodes > 25:
        raise ValueError("Warp max nodes must be between 2 and 25.")

    warp_show_ghost = _coerce_bool(
        incoming.get("warp_show_ghost", DEFAULTS["warp_show_ghost"]),
        DEFAULTS["warp_show_ghost"],
    )

    try:
        contact_sensitivity = float(
            incoming.get(
                "contact_sensitivity",
                DEFAULTS["contact_sensitivity"],
            )
        )
    except (TypeError, ValueError):
        raise ValueError("Contact sensitivity must be a number.")
    if contact_sensitivity < 0.05 or contact_sensitivity > 20.0:
        raise ValueError(
            "Contact sensitivity must be between 0.05 and 20.0 cm/frame."
        )

    contact_y_target = str(
        incoming.get("contact_y_target", DEFAULTS["contact_y_target"]) or ""
    ).strip().lower()
    if contact_y_target not in SUPPORTED_CONTACT_Y_TARGETS:
        raise ValueError(
            "Contact Y target must be 'floor_zero', 'zone_min', 'zone_median', or 'first_key'."
        )

    try:
        contact_floor_y = float(
            incoming.get("contact_floor_y", DEFAULTS["contact_floor_y"])
        )
    except (TypeError, ValueError):
        raise ValueError("Contact floor Y must be a number.")
    if contact_floor_y < -10000.0 or contact_floor_y > 10000.0:
        raise ValueError(
            "Contact floor Y must be between -10000.0 and 10000.0."
        )

    contact_xz_target = str(
        incoming.get("contact_xz_target", DEFAULTS["contact_xz_target"]) or ""
    ).strip().lower()
    if contact_xz_target not in SUPPORTED_CONTACT_XZ_TARGETS:
        raise ValueError(
            "Contact X/Z target must be 'zone_median', 'zone_mean', or 'first_key'."
        )

    contact_detection_mode = str(
        incoming.get(
            "contact_detection_mode",
            DEFAULTS["contact_detection_mode"],
        )
        or ""
    ).strip().lower()
    if contact_detection_mode not in SUPPORTED_CONTACT_DETECTION_MODES:
        raise ValueError(
            "Contact detection mode must be 'auto', '3d', or 'per_axis'."
        )

    try:
        contact_min_frames = int(
            incoming.get("contact_min_frames", DEFAULTS["contact_min_frames"])
        )
    except (TypeError, ValueError):
        raise ValueError("Contact min frames must be a whole number.")
    if contact_min_frames < 2 or contact_min_frames > 60:
        raise ValueError("Contact min frames must be between 2 and 60.")

    try:
        contact_edge_feather_frames = int(
            incoming.get(
                "contact_edge_feather_frames",
                DEFAULTS["contact_edge_feather_frames"],
            )
        )
    except (TypeError, ValueError):
        raise ValueError("Contact edge feather frames must be a whole number.")
    if contact_edge_feather_frames < 0 or contact_edge_feather_frames > 20:
        raise ValueError(
            "Contact edge feather frames must be between 0 and 20."
        )

    contact_include_rotation = _coerce_bool(
        incoming.get(
            "contact_include_rotation",
            DEFAULTS["contact_include_rotation"],
        ),
        DEFAULTS["contact_include_rotation"],
    )

    try:
        knee_pop_soft_margin = float(
            incoming.get(
                "knee_pop_soft_margin",
                DEFAULTS["knee_pop_soft_margin"],
            )
        )
    except (TypeError, ValueError):
        raise ValueError("Knee pop soft margin must be a number.")
    if knee_pop_soft_margin < 0.002 or knee_pop_soft_margin > 0.08:
        raise ValueError(
            "Knee pop soft margin must be between 0.002 and 0.08."
        )

    try:
        knee_pop_snap_threshold = float(
            incoming.get(
                "knee_pop_snap_threshold",
                DEFAULTS["knee_pop_snap_threshold"],
            )
        )
    except (TypeError, ValueError):
        raise ValueError("Knee pop snap threshold must be a number.")
    if knee_pop_snap_threshold < 1.0 or knee_pop_snap_threshold > 25.0:
        raise ValueError(
            "Knee pop snap threshold must be between 1.0 and 25.0."
        )

    knee_pop_target_mode = str(
        incoming.get(
            "knee_pop_target_mode",
            DEFAULTS["knee_pop_target_mode"],
        )
        or ""
    ).strip().lower()
    if knee_pop_target_mode not in SUPPORTED_KNEE_POP_TARGET_MODES:
        raise ValueError(
            "Knee pop target mode must be 'auto', 'hips', 'foot', or 'both'."
        )

    try:
        knee_pop_feather_frames = int(
            incoming.get(
                "knee_pop_feather_frames",
                DEFAULTS["knee_pop_feather_frames"],
            )
        )
    except (TypeError, ValueError):
        raise ValueError("Knee pop feather frames must be a whole number.")
    if knee_pop_feather_frames < 0 or knee_pop_feather_frames > 20:
        raise ValueError(
            "Knee pop feather frames must be between 0 and 20."
        )

    try:
        limb_sculpt_core_frames = int(
            incoming.get(
                "limb_sculpt_core_frames",
                DEFAULTS["limb_sculpt_core_frames"],
            )
        )
    except (TypeError, ValueError):
        raise ValueError("Limb sculpt core frames must be a whole number.")
    if limb_sculpt_core_frames < 0 or limb_sculpt_core_frames > 120:
        raise ValueError(
            "Limb sculpt core frames must be between 0 and 120."
        )

    try:
        limb_sculpt_falloff_frames = int(
            incoming.get(
                "limb_sculpt_falloff_frames",
                DEFAULTS["limb_sculpt_falloff_frames"],
            )
        )
    except (TypeError, ValueError):
        raise ValueError("Limb sculpt falloff frames must be a whole number.")
    if limb_sculpt_falloff_frames < 0 or limb_sculpt_falloff_frames > 120:
        raise ValueError(
            "Limb sculpt falloff frames must be between 0 and 120."
        )

    limb_sculpt_target_mode = str(
        incoming.get(
            "limb_sculpt_target_mode",
            DEFAULTS["limb_sculpt_target_mode"],
        )
        or ""
    ).strip().lower()
    if limb_sculpt_target_mode not in SUPPORTED_LIMB_SCULPT_TARGET_MODES:
        raise ValueError(
            "Limb sculpt target mode must be 'both', 'distal', or 'proximal'."
        )

    limb_sculpt_sparse_mode = str(
        incoming.get(
            "limb_sculpt_sparse_mode",
            DEFAULTS["limb_sculpt_sparse_mode"],
        )
        or ""
    ).strip().lower()
    if limb_sculpt_sparse_mode not in SUPPORTED_LIMB_SCULPT_SPARSE_MODES:
        raise ValueError(
            "Limb sculpt sparse mode must be 'smart' or 'per_frame'."
        )

    limb_sculpt_hips_vertical = _coerce_bool(
        incoming.get(
            "limb_sculpt_hips_vertical",
            DEFAULTS["limb_sculpt_hips_vertical"],
        ),
        DEFAULTS["limb_sculpt_hips_vertical"],
    )

    try:
        falloff_radius = float(
            incoming.get("falloff_radius", DEFAULTS["falloff_radius"])
        )
    except (TypeError, ValueError):
        raise ValueError("Falloff radius must be a number.")
    if falloff_radius < 0.0 or falloff_radius > 10000.0:
        raise ValueError("Falloff radius must be between 0.0 and 10000.0.")

    return {
        "feather_window_frames": window_frames,
        "feather_mode": feather_mode,
        "feather_auto_tangents": feather_auto_tangents,
        "smooth_keys_mode": smooth_keys_mode,
        "smooth_keys_tension": round(smooth_keys_tension, 4),
        "smooth_keys_auto_tangents": smooth_keys_auto_tangents,
        "flatten_edge_tension": round(flatten_edge_tension, 4),
        "brush_last_mode": brush_last_mode,
        "brush_radius_px": brush_radius_px,
        "brush_strength": round(brush_strength, 4),
        "brush_lock_selected": brush_lock_selected,
        "brush_mode": brush_mode,
        "brush_camera_sync": brush_camera_sync,
        "grab_brush_radius_px": grab_brush_radius_px,
        "grab_brush_strength": round(grab_brush_strength, 4),
        "grab_brush_falloff": grab_brush_falloff,
        "grab_brush_lock_selected": grab_brush_lock_selected,
        "grab_brush_mode": grab_brush_mode,
        "grab_brush_auto_tangents": grab_brush_auto_tangents,
        "warp_interpolation": warp_interpolation,
        "warp_commit_mode": warp_commit_mode,
        "warp_seed_mode": warp_seed_mode,
        "warp_max_nodes": warp_max_nodes,
        "warp_show_ghost": warp_show_ghost,
        "contact_sensitivity": round(contact_sensitivity, 4),
        "contact_y_target": contact_y_target,
        "contact_floor_y": round(contact_floor_y, 4),
        "contact_xz_target": contact_xz_target,
        "contact_detection_mode": contact_detection_mode,
        "contact_min_frames": contact_min_frames,
        "contact_edge_feather_frames": contact_edge_feather_frames,
        "contact_include_rotation": contact_include_rotation,
        "knee_pop_soft_margin": round(knee_pop_soft_margin, 4),
        "knee_pop_snap_threshold": round(knee_pop_snap_threshold, 4),
        "knee_pop_target_mode": knee_pop_target_mode,
        "knee_pop_feather_frames": knee_pop_feather_frames,
        "limb_sculpt_core_frames": limb_sculpt_core_frames,
        "limb_sculpt_falloff_frames": limb_sculpt_falloff_frames,
        "limb_sculpt_target_mode": limb_sculpt_target_mode,
        "limb_sculpt_sparse_mode": limb_sculpt_sparse_mode,
        "limb_sculpt_hips_vertical": limb_sculpt_hips_vertical,
        "falloff_radius": round(falloff_radius, 4),
    }
