"""Contextual Shift+W interactive 2D Virtual Warp Curve service & tool."""

from __future__ import absolute_import

import builtins

from ..fcurves.discovery import find_visible_fcurve_surface
from ..fcurves.warp_curve import (
    active_warp_curve,
    stop_active_warp_curve,
    toggle_warp_curve,
)


FEATURE_ID = "fcurves.warp_curve"

_SERVICE = None


def execute(context, invocation=None):
    """Toggle the interactive 2D Virtual Warp Curve tool over FCurves."""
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
        if classification != "fcurve" or surface is None:
            fallback_surface = find_visible_fcurve_surface(context)
            if fallback_surface is not None:
                surface = fallback_surface
                classification = "fcurve"

    if surface is None:
        surface = find_visible_fcurve_surface(context)
    if classification != "fcurve" or surface is None:
        return None

    manager = getattr(builtins, "_motionbuilder_tools_manager", None)
    return toggle_warp_curve(context, surface, manager=manager)


def show(context, invocation=None):
    return execute(context, invocation=invocation)


def close():
    stop_active_warp_curve(commit=False)


def quick_favorite_checked(context=None):
    del context
    warp = active_warp_curve()
    return bool(warp is not None and warp.active)


class FCurveWarpHotkeyService(object):
    """Own the FCurves-only Shift+W binding on the shared InputRouter."""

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
            "configure_fcurve_warp_launcher",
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
        if hovered != "fcurve":
            return False

        surface = ui_context.get("surface") or find_visible_fcurve_surface(
            self.context
        )
        payload_dict = dict(payload or {})
        invocation = {
            "domain": "fcurve",
            "ui_context": "fcurve",
            "surface": surface,
            "surface_generation": ui_context.get("surface_generation", 0),
            "focus_widget": (
                ui_context.get("hovered_widget")
                or surface
                or ui_context.get("active_widget")
            ),
            "launcher_key": "W",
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
                "clear_fcurve_warp_launcher",
                None,
            )
            if callable(clear):
                try:
                    clear(self._callback)
                except Exception:
                    pass
        stop_active_warp_curve(commit=False)
        self.running = False

    def status(self):
        return {
            "running": self.running,
            "binding": "Shift+W",
            "context": "fcurve",
            "active_session": bool(quick_favorite_checked()),
            "last_error": self.last_error,
        }


def start(context):
    """Register the resident FCurves-only Shift+W launcher on InputRouter."""
    global _SERVICE
    if _SERVICE is not None:
        if _SERVICE.context is context:
            return _SERVICE.start()
        _SERVICE.stop()
    _SERVICE = FCurveWarpHotkeyService(context)
    return _SERVICE.start()


def stop():
    """Unregister the Shift+W launcher and close any active warp session."""
    global _SERVICE
    service, _SERVICE = _SERVICE, None
    if service is not None:
        service.stop()
    else:
        stop_active_warp_curve(commit=False)


def status():
    if _SERVICE is None:
        return {"running": False}
    return _SERVICE.status()
