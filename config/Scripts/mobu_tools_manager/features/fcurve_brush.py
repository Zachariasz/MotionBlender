"""Unified manager-native entrypoint for FCurve 2D Brush (Smooth <-> Grab)."""

from __future__ import absolute_import

import builtins

from ..fcurves.brush import active_brush, stop_active_brush, toggle_brush
from ..fcurves.discovery import find_visible_fcurve_surface
from ..fcurves.grab_brush import (
    active_grab_brush,
    stop_active_grab_brush,
    toggle_grab_brush,
)


FEATURE_ID = "fcurves.brush"


def _resolve_last_mode(context, manager):
    settings = None
    if manager is not None and hasattr(manager, "fcurves_settings"):
        try:
            settings = manager.fcurves_settings()
        except Exception:
            settings = None
    if not isinstance(settings, dict):
        settings = getattr(context, "fcurves_settings", None)
    if isinstance(settings, dict):
        mode = str(settings.get("brush_last_mode", "smooth") or "smooth").strip().lower()
        if mode in ("smooth", "grab"):
            return mode
    return "smooth"


def execute(context, invocation=None):
    active_smooth = active_brush()
    active_grab = active_grab_brush()
    if (active_smooth is not None and active_smooth.active) or (
        active_grab is not None and active_grab.active
    ):
        stop_active_brush()
        stop_active_grab_brush()
        return None

    values = dict(invocation or {})
    if values:
        classification = str(
            values.get("domain")
            or values.get("ui_context")
            or "other"
        ).lower()
        surface = values.get("surface")
    else:
        ui_context = context.ui_context
        classification = ui_context.get("hovered", "other")
        surface = ui_context.get("surface")
        if classification != "fcurve" or surface is None:
            surface = find_visible_fcurve_surface(context)
            if surface is not None:
                classification = "fcurve"

    if classification != "fcurve" or surface is None:
        return None

    manager = getattr(builtins, "_motionbuilder_tools_manager", None)
    last_mode = _resolve_last_mode(context, manager)
    if last_mode == "grab":
        return toggle_grab_brush(context, surface, manager=manager)
    return toggle_brush(context, surface, manager=manager)


def show(context, invocation=None):
    return execute(context, invocation=invocation)


def close():
    stop_active_brush()
    stop_active_grab_brush()


def quick_favorite_checked(context=None):
    del context
    active_smooth = active_brush()
    if active_smooth is not None and active_smooth.active:
        return True
    active_grab = active_grab_brush()
    return bool(active_grab is not None and active_grab.active)
