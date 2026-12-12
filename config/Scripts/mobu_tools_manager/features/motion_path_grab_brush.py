"""Manager-native entrypoint for the interactive 3D Motion Path Grab Brush tool."""

from __future__ import absolute_import

import builtins

from ..motion_path.grab_brush import (
    active_motion_path_grab_brush,
    stop_active_motion_path_grab_brush,
    toggle_motion_path_grab_brush,
)
from ..motion_path.trajectory import resolve_viewer_surface_and_rect


FEATURE_ID = "viewer.motion_path_grab_brush"
NO_TARGETS_MESSAGE = (
    "Motion Path Grab Brush: select an animated model with Lcl Translation keys."
)


def _update_status(context, message):
    application = getattr(context, "application", None)
    update = getattr(application, "UpdateStatusBar", None)
    if callable(update):
        try:
            update(str(message))
        except Exception:
            pass


def execute(context, invocation=None):
    values = dict(invocation or {})
    was_active = bool(
        active_motion_path_grab_brush() is not None
        and active_motion_path_grab_brush().active
    )
    surface, rect, _camera = resolve_viewer_surface_and_rect(context, values)
    if surface is None and rect is None:
        return None
    manager = getattr(builtins, "_motionbuilder_tools_manager", None)
    controller = toggle_motion_path_grab_brush(
        context,
        surface=surface,
        manager=manager,
    )
    if controller is None and not was_active:
        _update_status(context, NO_TARGETS_MESSAGE)
    return controller


def show(context, invocation=None):
    return execute(context, invocation=invocation)


def close():
    stop_active_motion_path_grab_brush()


def quick_favorite_checked(context=None):
    del context
    brush = active_motion_path_grab_brush()
    return bool(brush is not None and brush.active)
