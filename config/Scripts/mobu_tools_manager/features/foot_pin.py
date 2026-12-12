"""Manager-native entrypoint for the interactive 3D Foot Pin viewport tool."""

from __future__ import absolute_import

import builtins

from ..motion_path.foot_pin import (
    active_foot_pin,
    stop_active_foot_pin,
    toggle_foot_pin,
)
from ..motion_path.trajectory import resolve_viewer_surface_and_rect


FEATURE_ID = "viewer.foot_pin"
NO_TARGETS_MESSAGE = (
    "3D Foot Pin: select an animated foot/toe model or effector with Lcl Translation keys."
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
    active = active_foot_pin()
    was_active = bool(active is not None and active.active)
    surface, rect, _camera = resolve_viewer_surface_and_rect(context, values)
    if surface is None and rect is None:
        return None
    manager = getattr(builtins, "_motionbuilder_tools_manager", None)
    controller = toggle_foot_pin(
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
    stop_active_foot_pin()


def quick_favorite_checked(context=None):
    del context
    ctrl = active_foot_pin()
    return bool(ctrl is not None and ctrl.active)
