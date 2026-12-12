"""Contextual Shift+M Motion Path Keyframe Time Offset service & tool."""

from __future__ import absolute_import

import builtins

from ..motion_paths.controller import (
    active_motion_path_tool,
    find_visible_viewer_surface,
    stop_active_motion_path_tool,
    toggle_motion_path_time_offset,
)


FEATURE_ID = "viewer.motion_path_time_offset"

_SERVICE = None


def execute(context, invocation=None):
    """Toggle the interactive Motion Path Time Offset tool over the 3D Viewer."""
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
        if classification != "viewer" or surface is None:
            fallback = find_visible_viewer_surface(context)
            if fallback is not None:
                surface = fallback
                classification = "viewer"

    if surface is None:
        surface = find_visible_viewer_surface(context)
    if classification != "viewer" or surface is None:
        return None

    manager = getattr(builtins, "_motionbuilder_tools_manager", None)
    return toggle_motion_path_time_offset(context, surface, manager=manager)


def show(context, invocation=None):
    return execute(context, invocation=invocation)


def close():
    stop_active_motion_path_tool(commit=False)


def quick_favorite_checked(context=None):
    del context
    tool = active_motion_path_tool()
    return bool(tool is not None and tool.active)


class MotionPathHotkeyService(object):
    """Own the Viewer-only Shift+M binding on the shared InputRouter."""

    def __init__(self, context):
        self.context = context
        self._callback = self.handle_key
        self.running = False
        self.last_error = None

    def start(self):
        if self.running:
            return self
        input_service = getattr(self.context, "input", None)
        configure = getattr(
            input_service,
            "configure_motion_path_launcher",
            None,
        )
        if callable(configure):
            configure(self._callback)
        self.running = True
        return self

    def execute(self):
        return execute(self.context)

    def handle_key(self, payload=None):
        if not self.running:
            return False
        ui_context = dict(getattr(self.context, "ui_context", None) or {})
        hovered = str(ui_context.get("hovered") or "").lower()
        if hovered != "viewer":
            return False

        surface = ui_context.get("surface") or find_visible_viewer_surface(
            self.context
        )
        payload_dict = dict(payload or {})
        invocation = {
            "domain": "viewer",
            "ui_context": "viewer",
            "surface": surface,
            "surface_generation": ui_context.get("surface_generation", 0),
            "focus_widget": (
                ui_context.get("hovered_widget")
                or surface
                or ui_context.get("active_widget")
            ),
            "launcher_key": "M",
            "launch_cursor": payload_dict.get("cursor"),
            "launch_payload": payload_dict,
        }
        try:
            execute(self.context, invocation)
            self.last_error = None
        except Exception as error:
            self.last_error = str(error)
        return True

    def stop(self):
        if self.context is not None:
            input_service = getattr(self.context, "input", None)
            clear = getattr(
                input_service,
                "clear_motion_path_launcher",
                None,
            )
            if callable(clear):
                try:
                    clear(self._callback)
                except Exception:
                    pass
        stop_active_motion_path_tool(commit=False)
        self.running = False

    def status(self):
        return {
            "running": self.running,
            "binding": "Shift+M",
            "context": "viewer",
            "active_session": bool(quick_favorite_checked()),
            "last_error": self.last_error,
        }


def start(context):
    """Register the resident Viewer-only Shift+M launcher on InputRouter."""
    global _SERVICE
    if _SERVICE is not None:
        if _SERVICE.context is context:
            return _SERVICE.start()
        _SERVICE.stop()
    _SERVICE = MotionPathHotkeyService(context)
    return _SERVICE.start()


def stop():
    """Unregister the Shift+M launcher and close any active session."""
    global _SERVICE
    service, _SERVICE = _SERVICE, None
    if service is not None:
        service.stop()
    else:
        stop_active_motion_path_tool(commit=False)


def status():
    if _SERVICE is None:
        return {"running": False}
    return _SERVICE.status()
