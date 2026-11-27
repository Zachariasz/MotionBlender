"""Manager-native entrypoint for interactive Stabilize Contacts (Foot Lock)."""

from __future__ import absolute_import

from ..fcurves.contact_lock_interaction import ContactLockStrategy
from ..fcurves.discovery import find_visible_fcurve_surface


FEATURE_ID = "fcurves.contact_lock"
NO_TARGETS_MESSAGE = (
    "Stabilize Contacts: select an animated model or Foot Effector "
    "with Lcl Translation keys."
)


def _update_status(context, message):
    application = getattr(context, "application", None)
    update = getattr(application, "UpdateStatusBar", None)
    if callable(update):
        try:
            update(str(message))
        except Exception:
            pass


def _resolve_surface_geometry(context, domain):
    getter = getattr(context, "current_ui_surface_geometry", None)
    if callable(getter):
        try:
            geom = getter(domain)
            if geom is not None:
                return tuple(int(v) for v in geom)
        except Exception:
            pass
    finder = getattr(context, "find_ui_surface_geometry", None)
    if callable(finder):
        try:
            geom = finder(domain)
            if geom is not None:
                return tuple(int(v) for v in geom)
        except Exception:
            pass
    runtime_obj = getattr(context, "_runtime", None)
    ui_service = (
        getattr(runtime_obj, "ui", None) if runtime_obj is not None else None
    )
    ui_finder = getattr(ui_service, "find_surface_geometry", None)
    if callable(ui_finder):
        try:
            geom = ui_finder(domain)
            if geom is not None:
                return tuple(int(v) for v in geom)
        except Exception:
            pass
    return None


def execute(context, invocation=None):
    """Start the interactive Stabilize Contacts modal session in Viewer or FCurves."""
    values = dict(invocation or {})
    if values:
        classification = str(
            values.get("domain")
            or values.get("ui_context")
            or "viewer"
        ).lower()
        surface = values.get("surface")
    else:
        ui_context = dict(getattr(context, "ui_context", None) or {})
        classification = str(
            ui_context.get("hovered")
            or ui_context.get("active")
            or "other"
        ).lower()
        surface = ui_context.get("surface") or ui_context.get("active_surface")
        values = {
            "surface_generation": ui_context.get("surface_generation", 0),
            "focus_widget": (
                ui_context.get("hovered_widget")
                or ui_context.get("active_widget")
                or surface
            ),
            "launcher_key": None,
        }

    overlay_geometry = None
    if classification == "fcurve":
        if surface is None:
            surface = find_visible_fcurve_surface(context)
        if surface is None:
            overlay_geometry = _resolve_surface_geometry(context, "fcurve")
    elif classification == "viewer":
        overlay_geometry = _resolve_surface_geometry(context, "viewer")
    else:
        # Launched from Manager window or non-editor context: prefer Viewer, else FCurves
        viewer_geo = _resolve_surface_geometry(context, "viewer")
        if viewer_geo is not None:
            classification = "viewer"
            overlay_geometry = viewer_geo
        else:
            fcurve_surface = find_visible_fcurve_surface(context)
            if fcurve_surface is not None:
                classification = "fcurve"
                surface = fcurve_surface
            else:
                fcurve_geo = _resolve_surface_geometry(context, "fcurve")
                if fcurve_geo is not None:
                    classification = "fcurve"
                    overlay_geometry = fcurve_geo

    if classification not in ("viewer", "fcurve"):
        return None
    if surface is None and overlay_geometry is None:
        return None

    strategy = ContactLockStrategy(
        context,
        domain=classification,
        widget=surface,
        overlay_geometry=overlay_geometry,
    )
    values.update(
        {
            "operation": "contact_lock",
            "domain": classification,
            "ui_context": classification,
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
    if session is None and not strategy.targets:
        _update_status(context, NO_TARGETS_MESSAGE)
    return session
