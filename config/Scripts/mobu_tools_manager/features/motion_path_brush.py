"""Unified manager-native entrypoint for 3D Motion Path Brush (Smooth <-> Grab)."""

from __future__ import absolute_import

import builtins

from ..motion_path.grab_brush import (
    active_motion_path_grab_brush,
    stop_active_motion_path_grab_brush,
    toggle_motion_path_grab_brush,
)
from ..motion_path.smooth_brush import (
    active_motion_path_smooth_brush,
    stop_active_motion_path_smooth_brush,
    toggle_motion_path_smooth_brush,
)
from ..motion_path.trajectory import resolve_viewer_surface_and_rect


FEATURE_ID = "viewer.motion_path_brush"
NO_TARGETS_MESSAGE = (
    "Motion Path Brush: select an animated model with Lcl Translation keys."
)


def _update_status(context, message):
    application = getattr(context, "application", None)
    update = getattr(application, "UpdateStatusBar", None)
    if callable(update):
        try:
            update(str(message))
        except Exception:
            pass


def _resolve_last_mode(context, manager):
    settings = None
    if manager is not None and hasattr(manager, "motion_path_settings"):
        try:
            settings = manager.motion_path_settings()
        except Exception:
            settings = None
    if not isinstance(settings, dict):
        settings = getattr(context, "motion_path_settings", None)
    if isinstance(settings, dict):
        mode = str(settings.get("brush_last_mode", "smooth") or "smooth").strip().lower()
        if mode in ("smooth", "grab"):
            return mode
    return "smooth"


def execute(context, invocation=None):
    values = dict(invocation or {})
    active_smooth = active_motion_path_smooth_brush()
    active_grab = active_motion_path_grab_brush()
    if (active_smooth is not None and active_smooth.active) or (
        active_grab is not None and active_grab.active
    ):
        stop_active_motion_path_smooth_brush()
        stop_active_motion_path_grab_brush()
        return None

    surface, rect, _camera = resolve_viewer_surface_and_rect(context, values)
    if surface is None and rect is None:
        return None

    manager = getattr(builtins, "_motionbuilder_tools_manager", None)
    last_mode = _resolve_last_mode(context, manager)
    if last_mode == "grab":
        controller = toggle_motion_path_grab_brush(
            context,
            surface=surface,
            manager=manager,
        )
    else:
        controller = toggle_motion_path_smooth_brush(
            context,
            surface=surface,
            manager=manager,
        )
    if controller is None:
        _update_status(context, NO_TARGETS_MESSAGE)
    return controller


def show(context, invocation=None):
    return execute(context, invocation=invocation)


def close():
    stop_active_motion_path_smooth_brush()
    stop_active_motion_path_grab_brush()


def quick_favorite_checked(context=None):
    del context
    active_smooth = active_motion_path_smooth_brush()
    if active_smooth is not None and active_smooth.active:
        return True
    active_grab = active_motion_path_grab_brush()
    return bool(active_grab is not None and active_grab.active)
