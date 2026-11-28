"""Create a MotionBuilder Parent/Child constraint between two selected models."""

from __future__ import absolute_import

from contextlib import contextmanager

from ..constraints import parent_child_ops as ops


FEATURE_ID = "objects.parent_child_constraint"
TOOL_NAME = "Create Parent/Child Constraint"
CONSTRAINT_TYPE_NAMES = ("Parent/Child", "Parent-Child", "Parent Child")
UNDO_LABEL = "Create Parent/Child Constraint"

_ACTIVE_MENU = None
_PENDING_POPUP = None
_SERVICE = None


def _sdk(context=None):
    sdk = getattr(context, "sdk", None) if context is not None else None
    if sdk is not None:
        return sdk
    import pyfbsdk

    return pyfbsdk


def _qt_modules():
    try:
        from PySide6 import QtCore, QtGui, QtWidgets
    except ImportError:
        from PySide2 import QtCore, QtGui, QtWidgets
    return QtCore, QtGui, QtWidgets


def _enum(container, nested_name, name):
    nested = getattr(container, nested_name, container)
    return getattr(nested, name)


def _is_valid_component(component):
    if component is None:
        return False
    is_valid = getattr(component, "IsValid", None)
    if callable(is_valid):
        try:
            return bool(is_valid())
        except Exception:
            return False
    return True


def _component_name(component, attribute="Name"):
    try:
        value = str(getattr(component, attribute) or "").strip()
        if value:
            return value
    except Exception:
        pass
    if attribute != "Name":
        try:
            value = str(getattr(component, "Name") or "").strip()
            if value:
                return value
        except Exception:
            pass
    return "<unnamed>"


def _update_status(context, message):
    application = getattr(context, "application", None)
    if application is None:
        try:
            application = _sdk(context).FBApplication()
        except Exception:
            application = None
    update = getattr(application, "UpdateStatusBar", None)
    if callable(update):
        try:
            update(str(message))
        except Exception:
            pass


def _show_message(context, message):
    _update_status(context, message)
    try:
        sdk = _sdk(context)
        box = getattr(sdk, "FBMessageBox", None)
        if callable(box):
            box(TOOL_NAME, str(message), "OK")
    except Exception:
        pass


def _record_diagnostic(context, event, **data):
    diagnostics = getattr(context, "diagnostics", None)
    record = getattr(diagnostics, "record", None)
    if callable(record):
        try:
            record(event, FEATURE_ID, **data)
        except Exception:
            pass


def _dedupe_valid_models(candidates):
    unique = []
    seen = set()
    for candidate in candidates or ():
        if not _is_valid_component(candidate):
            continue
        key = id(candidate)
        if key in seen:
            continue
        seen.add(key)
        unique.append(candidate)
    return tuple(unique)


def selected_models(context):
    """Return currently selected valid models, preserving selection order."""
    sdk = _sdk(context)
    fb_model_list = getattr(sdk, "FBModelList", None)
    fb_get_selected = getattr(sdk, "FBGetSelectedModels", None)
    if callable(fb_model_list) and callable(fb_get_selected):
        model_list = fb_model_list()
        fetched = False
        try:
            fb_get_selected(model_list, None, True, True)
            fetched = True
        except TypeError:
            try:
                fb_get_selected(model_list)
                fetched = True
            except Exception:
                fetched = False
        except Exception:
            fetched = False
        if fetched:
            return _dedupe_valid_models(model_list)

    selection = getattr(context, "selection", None)
    if selection is not None:
        snapshot = getattr(selection, "snapshot", None)
        items = snapshot() if callable(snapshot) else selection
        return _dedupe_valid_models(items)
    return ()


def _child_needs_keyed_attach(context, parent_model, child_model):
    del parent_model
    sdk = _sdk(context)
    try:
        _target, existing_constraints, _hik = (
            ops.resolve_effective_constraint_target(context, child_model)
        )
        if existing_constraints:
            return True
    except Exception:
        scene = getattr(context, "scene", None)
        if scene is None:
            try:
                scene = sdk.FBSystem().Scene
            except Exception:
                scene = None
        if scene is not None and ops.constraints_for_child(scene, child_model):
            return True
    try:
        system = sdk.FBSystem()
        take = system.CurrentTake
        if take is not None and ops._time_ticks(system.LocalTime) > ops._time_ticks(
            take.LocalTimeSpan.GetStart()
        ):
            return True
    except Exception:
        pass
    return False


def create_parent_child_constraint(
    context, parent_model, child_model, keyed=False
):
    """Create, snap, and activate a Parent/Child constraint."""
    result = ops.create_or_attach_constraint(
        context, parent_model, child_model, keyed=keyed
    )
    constraint = result["constraint"]
    parent_name = _component_name(parent_model, "Name")
    child_name = _component_name(
        result.get("target_child") or child_model, "Name"
    )
    if result.get("hik_aux") is not None:
        verb = "Grabbed (HIK Aux1)"
    elif result.get("multi_parent") and not result.get("created_new"):
        verb = "Switched Parent"
    else:
        verb = "Attached (Keyed)" if result.get("keyed") else "Created"
    message = "%s Parent/Child constraint: %s (Parent) -> %s (Child)" % (
        verb,
        parent_name,
        child_name,
    )
    broken = result.get("broken_cycles") or ()
    if broken:
        message += " [Auto-released cycle: %s]" % ", ".join(
            "%s <- %s" % pair for pair in broken
        )
    _update_status(context, message)
    _record_diagnostic(
        context,
        "parent_child_constraint_created",
        parent=_component_name(parent_model, "LongName"),
        child=_component_name(child_model, "LongName"),
        target_child=_component_name(
            result.get("target_child") or child_model, "LongName"
        ),
        constraint=_component_name(constraint, "Name"),
        keyed=bool(result.get("keyed")),
        hik_aux=result.get("hik_aux") is not None,
        multi_parent=bool(result.get("multi_parent")),
    )
    result["message"] = message
    return result


def _display_labels(model_a, model_b):
    name_a = _component_name(model_a, "Name")
    name_b = _component_name(model_b, "Name")
    if name_a == name_b:
        return (
            _component_name(model_a, "LongName"),
            _component_name(model_b, "LongName"),
        )
    return name_a, name_b


def _ui_snapshot(context):
    snapshot = dict(getattr(context, "ui_context", {}) or {})
    surface = (
        snapshot.get("surface")
        or snapshot.get("active_surface")
        or snapshot.get("hovered_widget")
        or snapshot.get("active_widget")
    )
    widget = snapshot.get("hovered_widget") or snapshot.get("active_widget")
    return surface, widget


def _parent_window(context, QtWidgets):
    application = getattr(context, "qt_application", None)
    if application is not None:
        try:
            window = application.activeWindow()
            if window is not None:
                return window
        except Exception:
            pass
    try:
        return QtWidgets.QApplication.activeWindow()
    except Exception:
        return None


class DeferredParentPopup(object):
    """Wait for launcher keys to release without adding a global event filter."""

    def __init__(self, context, models, global_position, pressed_virtual_keys):
        QtCore, _QtGui, _QtWidgets = _qt_modules()
        self.QtCore = QtCore
        self.context = context
        self.models = tuple(models)
        self.global_position = QtCore.QPoint(global_position)
        self.pressed_virtual_keys = tuple(pressed_virtual_keys)
        self.cancelled = False
        self.opened = False
        self.timer = QtCore.QTimer(getattr(context, "qt_application", None))
        self.timer.setInterval(10)
        self.timer.timeout.connect(self._poll)

    def start(self):
        add_observer = getattr(self.context, "add_ui_event_observer", None)
        if callable(add_observer):
            add_observer(self._observe_event)
        self.timer.start()
        return self

    def cancel(self):
        global _PENDING_POPUP
        if self.cancelled:
            return
        self.cancelled = True
        self._stop_timer_and_observer()
        if _PENDING_POPUP is self:
            _PENDING_POPUP = None

    def _stop_timer_and_observer(self):
        try:
            self.timer.stop()
        except Exception:
            pass
        try:
            self.timer.deleteLater()
        except Exception:
            pass
        remove_observer = getattr(
            self.context, "remove_ui_event_observer", None
        )
        if callable(remove_observer):
            try:
                remove_observer(self._observe_event)
            except Exception:
                pass

    def _keys_are_down(self):
        input_router = getattr(self.context, "input", None)
        checker = getattr(input_router, "virtual_keys_are_down", None)
        if not callable(checker):
            return False
        try:
            return bool(checker(self.pressed_virtual_keys))
        except Exception:
            return False

    def _observe_event(self, _watched, event):
        key_release = _enum(self.QtCore.QEvent, "Type", "KeyRelease")
        if event.type() == key_release:
            self.QtCore.QTimer.singleShot(0, self._open_if_released)
        return False

    def _poll(self):
        if not self._keys_are_down():
            self.timer.stop()
            self.QtCore.QTimer.singleShot(30, self._open)

    def _open_if_released(self):
        if not self._keys_are_down():
            self._open()

    def _open(self):
        global _PENDING_POPUP
        if self.cancelled or self.opened:
            return
        self.opened = True
        self._stop_timer_and_observer()
        if _PENDING_POPUP is self:
            _PENDING_POPUP = None
        _show_menu_now(self.context, self.models, self.global_position)


class ParentSelectionMenu(object):
    """Transient cursor menu asking which selected model is the Parent."""

    def __init__(self, context, models, parent=None):
        QtCore, QtGui, QtWidgets = _qt_modules()
        self.QtCore = QtCore
        self.QtGui = QtGui
        self.context = context
        self.models = tuple(models)
        self.source_surface, self.source_widget = _ui_snapshot(context)
        self._selected = False
        self.menu = QtWidgets.QMenu(parent)
        self.menu.setObjectName("motionbuilder_parent_child_constraint_menu")
        self.menu.setWindowTitle(TOOL_NAME)
        self.menu.setTearOffEnabled(False)

        header = self.menu.addAction("Select Parent Object:")
        header.setEnabled(False)
        self.menu.addSeparator()

        label_a, label_b = _display_labels(self.models[0], self.models[1])
        entries = (
            (label_a, self.models[0], self.models[1]),
            (label_b, self.models[1], self.models[0]),
        )
        self._actions = []
        sdk = _sdk(context)
        scene = getattr(context, "scene", None)
        if scene is None:
            try:
                scene = sdk.FBSystem().Scene
            except Exception:
                scene = None
        for label, parent_model, child_model in entries:
            is_hik = (
                ops.resolve_hik_effector_info(sdk, scene, child_model)
                is not None
            )
            display = (
                "%s  (Child -> HIK Aux1)" % label if is_hik else label
            )
            action = self.menu.addAction(display)
            tip = "Parent: %s\nChild: %s" % (
                _component_name(parent_model, "LongName"),
                _component_name(child_model, "LongName"),
            )
            if is_hik:
                tip += " [Auto HIK Aux1]"
            action.setToolTip(tip)
            action.triggered.connect(
                lambda _checked=False, p=parent_model, c=child_model: (
                    self._on_parent_chosen(p, c)
                )
            )
            self._actions.append(action)

        self.menu.aboutToHide.connect(self._finish_hide)

    def _constrain_position(self, anchor):
        anchor_point = self.QtCore.QPoint(anchor)
        screen = self.QtGui.QGuiApplication.screenAt(anchor_point)
        if screen is None:
            screen = self.QtGui.QGuiApplication.primaryScreen()
        if screen is None:
            return anchor_point
        self.menu.ensurePolished()
        self.menu.adjustSize()
        size = self.menu.sizeHint().expandedTo(self.menu.size())
        available = screen.availableGeometry()
        maximum_x = max(
            available.left(), available.right() - size.width() + 1
        )
        maximum_y = max(
            available.top(), available.bottom() - size.height() + 1
        )
        return self.QtCore.QPoint(
            max(available.left(), min(anchor_point.x(), maximum_x)),
            max(available.top(), min(anchor_point.y(), maximum_y)),
        )

    def popup(self, anchor=None):
        point = (
            self.QtCore.QPoint(anchor)
            if anchor is not None
            else self.QtGui.QCursor.pos()
        )
        self.menu.popup(self._constrain_position(point))
        return self

    def close_safely(self):
        try:
            self.menu.close()
        except RuntimeError:
            pass

    def _on_parent_chosen(self, parent_model, child_model):
        self._selected = True
        self.close_safely()
        try:
            keyed = _child_needs_keyed_attach(
                self.context, parent_model, child_model
            )
            create_parent_child_constraint(
                self.context, parent_model, child_model, keyed=keyed
            )
        except Exception as error:
            _show_message(self.context, str(error))
        finally:
            self._restore_focus()

    def _restore_focus(self):
        restore = getattr(self.context, "restore_editor_focus", None)
        if callable(restore):
            try:
                restore(self.source_surface, self.source_widget)
            except Exception:
                pass

    def _finish_hide(self):
        global _ACTIVE_MENU
        if _ACTIVE_MENU is self:
            _ACTIVE_MENU = None
        menu = self.menu

        def finish():
            if not self._selected:
                self._restore_focus()
            try:
                menu.deleteLater()
            except RuntimeError:
                pass

        self.QtCore.QTimer.singleShot(0, finish)


def _show_menu_now(context, models, anchor=None):
    global _ACTIVE_MENU
    close()
    _QtCore, _QtGui, QtWidgets = _qt_modules()
    parent = _parent_window(context, QtWidgets)
    menu = ParentSelectionMenu(context, models, parent=parent)
    _ACTIVE_MENU = menu
    return menu.popup(anchor)


def close():
    """Close any open menu or pending key-release popup."""
    global _ACTIVE_MENU, _PENDING_POPUP
    pending, _PENDING_POPUP = _PENDING_POPUP, None
    if pending is not None:
        pending.cancel()
    menu, _ACTIVE_MENU = _ACTIVE_MENU, None
    if menu is not None:
        menu.close_safely()


def execute(context):
    """Prompt for Parent object between two selected models and constrain."""
    global _PENDING_POPUP
    close()

    models = selected_models(context)
    if len(models) != 2:
        message = (
            "Select exactly 2 objects to create a Parent/Child constraint "
            "(currently selected: %d)." % len(models)
        )
        _show_message(context, message)
        return {
            "created": False,
            "reason": "invalid_selection_count",
            "selected_count": len(models),
            "message": message,
        }

    QtCore, QtGui, _QtWidgets = _qt_modules()
    del QtCore
    anchor = QtGui.QCursor.pos()

    pressed_keys = ()
    input_router = getattr(context, "input", None)
    pressed_fn = getattr(input_router, "pressed_virtual_keys", None)
    if callable(pressed_fn):
        try:
            pressed_keys = tuple(pressed_fn())
        except Exception:
            pressed_keys = ()

    if pressed_keys:
        _PENDING_POPUP = DeferredParentPopup(
            context, models, anchor, pressed_keys
        ).start()
        return {
            "created": False,
            "pending": True,
            "selected": tuple(
                _component_name(model, "LongName") for model in models
            ),
        }

    menu = _show_menu_now(context, models, anchor)
    return {
        "created": False,
        "menu": menu,
        "selected": tuple(
            _component_name(model, "LongName") for model in models
        ),
    }


class ParentChildConstraintHotkeyService(object):
    """Own the Ctrl+P Parent/Child constraint binding on InputRouter."""

    def __init__(self, context):
        self.context = context
        self._callback = self.handle_key
        self.running = False
        self.last_error = None
        self._dispatch_token = 0

    def start(self):
        if self.running:
            return self
        input_service = getattr(self.context, "input", None)
        configure = getattr(
            input_service,
            "configure_parent_child_constraint_launcher",
            None,
        )
        if callable(configure):
            configure(self._callback)
        self.running = True
        return self

    def execute(self):
        return execute(self.context)

    def handle_key(self, _payload=None):
        if not self.running:
            return False
        self._dispatch_token += 1
        token = self._dispatch_token
        input_service = getattr(self.context, "input", None)
        qt_core = getattr(input_service, "QtCore", None)
        timer_cls = getattr(qt_core, "QTimer", None)
        single_shot = getattr(timer_cls, "singleShot", None)
        if callable(single_shot):
            single_shot(0, lambda: self._run_from_hotkey(token))
            return True
        return self._run_from_hotkey(token)

    def _run_from_hotkey(self, token):
        if not self.running or token != self._dispatch_token:
            return False
        try:
            execute(self.context)
            self.last_error = None
            return True
        except Exception as error:
            self.last_error = str(error)
            return False

    def stop(self):
        self._dispatch_token += 1
        if self.context is not None:
            input_service = getattr(self.context, "input", None)
            clear = getattr(
                input_service,
                "clear_parent_child_constraint_launcher",
                None,
            )
            if callable(clear):
                try:
                    clear(self._callback)
                except Exception:
                    pass
        close()
        self.running = False

    def status(self):
        return {
            "running": self.running,
            "binding": "{CTRL:P*DN}",
            "last_error": self.last_error,
        }


def start(context):
    """Register the resident Ctrl+P launcher on the shared InputRouter."""
    global _SERVICE
    if _SERVICE is not None:
        if _SERVICE.context is context:
            return _SERVICE.start()
        _SERVICE.stop()
    _SERVICE = ParentChildConstraintHotkeyService(context)
    return _SERVICE.start()


def stop():
    """Unregister the Ctrl+P launcher and close any active dropdown menu."""
    global _SERVICE
    service, _SERVICE = _SERVICE, None
    if service is not None:
        service.stop()
    else:
        close()


def status():
    if _SERVICE is None:
        return {"running": False}
    return _SERVICE.status()
