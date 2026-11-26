"""Contextual Shift+V interactive bipolar FCurve key-flattening service."""

from __future__ import absolute_import

from ..fcurves.discovery import find_visible_fcurve_surface
from ..fcurves.flatten import FCurveFlattenStrategy


FEATURE_ID = "fcurves.flatten_keys"
NO_SELECTION_MESSAGE = (
    "Flatten FCurve Keys: select at least 2 keys on a visible FCurve."
)

_SERVICE = None


def _update_status(context, message):
    application = getattr(context, "application", None)
    update = getattr(application, "UpdateStatusBar", None)
    if callable(update):
        try:
            update(str(message))
        except Exception:
            pass


def _resolve_fcurve_geometry(context):
    getter = getattr(context, "current_ui_surface_geometry", None)
    if callable(getter):
        try:
            geometry = getter("fcurve")
            if geometry is not None:
                return tuple(int(value) for value in geometry)
        except Exception:
            pass
    runtime_obj = getattr(context, "_runtime", None)
    ui_service = getattr(runtime_obj, "ui", None) if runtime_obj is not None else None
    finder = getattr(ui_service, "find_surface_geometry", None)
    if callable(finder):
        try:
            geometry = finder("fcurve")
            if geometry is not None:
                return tuple(int(value) for value in geometry)
        except Exception:
            pass
    return None


def execute(context, invocation=None):
    """Start the interactive bipolar FCurve Flatten Keys slider session."""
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
        values = {
            "surface_generation": ui_context.get("surface_generation", 0),
            "focus_widget": (
                ui_context.get("hovered_widget")
                or ui_context.get("surface")
                or surface
            ),
            "launcher_key": None,
        }

    overlay_geometry = None
    if surface is None:
        surface = find_visible_fcurve_surface(context)
    if surface is None and classification == "fcurve":
        overlay_geometry = _resolve_fcurve_geometry(context)

    if classification != "fcurve" or (surface is None and overlay_geometry is None):
        return None

    strategy = FCurveFlattenStrategy(
        context,
        widget=surface,
        overlay_geometry=overlay_geometry,
    )
    values.update(
        {
            "operation": "flatten",
            "domain": "fcurve",
            "ui_context": "fcurve",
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
    if session is None and not strategy.groups:
        _update_status(context, NO_SELECTION_MESSAGE)
    return session


class FCurveFlattenHotkeyService(object):
    """Own the FCurves-only Shift+V binding on the shared InputRouter."""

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
            "configure_fcurve_flatten_launcher",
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
            "launcher_key": "V",
            "launch_cursor": payload_dict.get("cursor"),
            "launch_payload": payload_dict,
            "activate_immediately": True,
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
                "clear_fcurve_flatten_launcher",
                None,
            )
            if callable(clear):
                try:
                    clear(self._callback)
                except Exception:
                    pass
            interactions = getattr(self.context, "interactions", None)
            cancel_owner = getattr(interactions, "cancel_owner", None)
            if callable(cancel_owner):
                try:
                    cancel_owner(FEATURE_ID)
                except Exception:
                    pass
        self.running = False

    def status(self):
        return {
            "running": self.running,
            "binding": "Shift+V",
            "context": "fcurve",
            "last_error": self.last_error,
        }


def start(context):
    """Register the resident FCurves-only Shift+V launcher on InputRouter."""
    global _SERVICE
    if _SERVICE is not None:
        if _SERVICE.context is context:
            return _SERVICE.start()
        _SERVICE.stop()
    _SERVICE = FCurveFlattenHotkeyService(context)
    return _SERVICE.start()


def stop():
    """Unregister the Shift+V launcher and cancel any active flatten session."""
    global _SERVICE
    service, _SERVICE = _SERVICE, None
    if service is not None:
        service.stop()


def status():
    if _SERVICE is None:
        return {"running": False}
    return _SERVICE.status()
