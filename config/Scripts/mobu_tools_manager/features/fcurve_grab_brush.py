"""Manager-native entrypoint for the interactive FCurve Grab Brush tool."""

from __future__ import absolute_import

import builtins

from ..fcurves.discovery import find_visible_fcurve_surface
from ..fcurves.grab_brush import (
    active_grab_brush,
    stop_active_grab_brush,
    toggle_grab_brush,
)


FEATURE_ID = "fcurves.grab_brush"


def execute(context, invocation=None):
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
    return toggle_grab_brush(context, surface, manager=manager)


def show(context, invocation=None):
    return execute(context, invocation=invocation)


def close():
    stop_active_grab_brush()


def quick_favorite_checked(context=None):
    del context
    brush = active_grab_brush()
    return bool(brush is not None and brush.active)
