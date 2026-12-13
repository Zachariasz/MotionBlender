"""Manager-native entrypoint for the passive 3D Rotation Motion Path overlay."""

from __future__ import absolute_import

import builtins

from ..motion_path.trajectory import resolve_viewer_surface_and_rect
from ..rotation_path.controller import (
    active_rotation_path,
    stop_active_rotation_path,
    toggle_rotation_path,
)


FEATURE_ID = "viewer.rotation_motion_path"
NO_VIEWER_MESSAGE = "Rotation Motion Path: could not locate an active 3D Viewer."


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
    active = active_rotation_path()
    was_active = bool(active is not None and active.active)
    surface, rect, _camera = resolve_viewer_surface_and_rect(context, values)
    if surface is None and rect is None and not was_active:
        _update_status(context, NO_VIEWER_MESSAGE)
        return None
    manager = getattr(builtins, "_motionbuilder_tools_manager", None)
    return toggle_rotation_path(
        context,
        surface=surface,
        manager=manager,
    )


def show(context, invocation=None):
    return execute(context, invocation=invocation)


def close():
    stop_active_rotation_path()


def status():
    ctrl = active_rotation_path()
    if ctrl is None or not ctrl.active:
        return {"active": False, "pinned": False, "track_count": 0}
    return ctrl.status()


def quick_favorite_checked(context=None):
    del context
    ctrl = active_rotation_path()
    return bool(ctrl is not None and ctrl.active)
