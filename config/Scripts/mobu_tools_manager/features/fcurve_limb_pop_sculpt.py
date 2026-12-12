"""Manager-native entrypoint for interactive 4-limb HumanIK pop sculpting."""

from __future__ import absolute_import

from ..fcurves.discovery import find_visible_fcurve_surface
from ..fcurves.limb_pop_sculpt_interaction import LimbPopSculptStrategy


FEATURE_ID = "fcurves.limb_pop_sculpt"
NO_TARGET_MESSAGE = (
    "Sculpt Limb Pop: select any bone or effector of a HumanIK arm or leg "
    "(with animated Control Rig effectors)."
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
    """Start the interactive Limb Pop Sculpt modal session in Viewer or FCurves."""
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

    strategy = LimbPopSculptStrategy(
        context,
        domain=classification,
        widget=surface,
        overlay_geometry=overlay_geometry,
    )
    values.update(
        {
            "operation": "limb_pop_sculpt",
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
    if session is None and strategy.target is None:
        _update_status(context, NO_TARGET_MESSAGE)
    return session
