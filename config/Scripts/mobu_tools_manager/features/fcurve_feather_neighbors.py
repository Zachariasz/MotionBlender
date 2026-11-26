"""Manager-native entrypoint for interactive FCurve neighbor feathering."""

from __future__ import absolute_import

from ..fcurves.discovery import find_visible_fcurve_surface
from ..fcurves.feather_interaction import FCurveFeatherStrategy


FEATURE_ID = "fcurves.feather_neighbors"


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
        values = {
            "surface_generation": ui_context.get("surface_generation", 0),
            "focus_widget": (
                ui_context.get("hovered_widget")
                or ui_context.get("surface")
                or surface
            ),
        }

    if classification != "fcurve" or surface is None:
        return None

    strategy = FCurveFeatherStrategy(context, surface)
    values.update(
        {
            "operation": "feather",
            "domain": "fcurve",
            "ui_context": "fcurve",
            "surface": surface,
            "activate_immediately": True,
        }
    )
    return context.interactions.start(
        FEATURE_ID,
        strategy,
        values,
    )
