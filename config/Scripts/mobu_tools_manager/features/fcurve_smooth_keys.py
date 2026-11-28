"""Manager-native entrypoint for interactive Smooth / Sharpen Selected Keys."""

from __future__ import absolute_import

from ..fcurves.discovery import find_visible_fcurve_surface
from ..fcurves.smooth_keys_interaction import FCurveSmoothKeysStrategy


FEATURE_ID = "fcurves.smooth_keys"
NO_SELECTION_MESSAGE = (
    "Smooth Selected Keys: select at least 3 keys on a visible FCurve."
)


def _update_status(context, message):
    application = getattr(context, "application", None)
    update = getattr(application, "UpdateStatusBar", None)
    if callable(update):
        try:
            update(str(message))
        except Exception:
            pass


def _resolve_fcurve_geometry(context):
    getter = getattr(context, "current_ui_surface_geometry", None)
    if callable(getter):
        try:
            geometry = getter("fcurve")
            if geometry is not None:
                return tuple(int(value) for value in geometry)
        except Exception:
            pass
    runtime_obj = getattr(context, "_runtime", None)
    ui_service = (
        getattr(runtime_obj, "ui", None) if runtime_obj is not None else None
    )
    finder = getattr(ui_service, "find_surface_geometry", None)
    if callable(finder):
        try:
            geometry = finder("fcurve")
            if geometry is not None:
                return tuple(int(value) for value in geometry)
        except Exception:
            pass
    return None


def execute(context, invocation=None):
    """Start the interactive bipolar FCurve Smooth / Sharpen Selected Keys session."""
    values = dict(invocation or {})
    if values:
        classification = str(
            values.get("domain")
            or values.get("ui_context")
            or "other"
        ).lower()
        surface = values.get("surface")
    else:
        ui_context = dict(getattr(context, "ui_context", None) or {})
        classification = str(ui_context.get("hovered") or "other").lower()
        surface = ui_context.get("surface")
        if classification != "fcurve" or surface is None:
            fallback_surface = find_visible_fcurve_surface(context)
            if fallback_surface is not None:
                surface = fallback_surface
                classification = "fcurve"
        values = {
            "surface_generation": ui_context.get("surface_generation", 0),
            "focus_widget": (
                ui_context.get("hovered_widget")
                or ui_context.get("surface")
                or surface
            ),
            "launcher_key": None,
        }

    overlay_geometry = None
    if surface is None:
        surface = find_visible_fcurve_surface(context)
    if surface is None and classification == "fcurve":
        overlay_geometry = _resolve_fcurve_geometry(context)

    if classification != "fcurve" or (
        surface is None and overlay_geometry is None
    ):
        return None

    strategy = FCurveSmoothKeysStrategy(
        context,
        widget=surface,
        overlay_geometry=overlay_geometry,
    )
    values.update(
        {
            "operation": "smooth_keys",
            "domain": "fcurve",
            "ui_context": "fcurve",
            "surface": surface,
            "activate_immediately": True,
        }
    )
    values.setdefault("launcher_key", None)

    session = context.interactions.start(
        FEATURE_ID,
        strategy,
        values,
    )
    if session is None and not strategy.groups:
        _update_status(context, NO_SELECTION_MESSAGE)
    return session
