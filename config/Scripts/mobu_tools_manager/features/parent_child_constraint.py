"""Create a MotionBuilder Parent/Child constraint between two selected models."""

from __future__ import absolute_import

from contextlib import contextmanager


FEATURE_ID = "objects.parent_child_constraint"
TOOL_NAME = "Create Parent/Child Constraint"
CONSTRAINT_TYPE_NAMES = ("Parent/Child", "Parent-Child", "Parent Child")
UNDO_LABEL = "Create Parent/Child Constraint"

_ACTIVE_MENU = None
_PENDING_POPUP = None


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


def _find_parent_child_constraint_type(manager):
    count = int(manager.TypeGetCount())
    normalized_targets = tuple(
        name.replace("/", "").replace("-", "").replace(" ", "").casefold()
        for name in CONSTRAINT_TYPE_NAMES
    )
    fallback_index = None
    for index in range(count):
        try:
            type_name = str(manager.TypeGetName(index))
        except Exception:
            continue
        compact = (
            type_name.replace("/", "")
            .replace("-", "")
            .replace(" ", "")
            .casefold()
        )
        if compact in normalized_targets:
            return index
        if fallback_index is None and "parent" in compact and "child" in compact:
            fallback_index = index
    return fallback_index


def _create_parent_child_constraint_instance(sdk):
    manager = sdk.FBConstraintManager()
    type_index = _find_parent_child_constraint_type(manager)
    constraint = None
    if type_index is not None:
        constraint = manager.TypeCreateConstraint(type_index)
    if constraint is None:
        for name in CONSTRAINT_TYPE_NAMES:
            try:
                constraint = manager.TypeCreateConstraint(name)
            except Exception:
                constraint = None
            if constraint is not None:
                break
    if constraint is None:
        raise RuntimeError(
            "MotionBuilder could not create a 'Parent/Child' constraint."
        )
    return constraint


def _resolve_reference_groups(constraint):
    constrained_index = None
    source_index = None
    group_count = 0
    try:
        group_count = int(constraint.ReferenceGroupGetCount())
    except Exception:
        group_count = 0

    for index in range(group_count):
        try:
            group_name = str(constraint.ReferenceGroupGetName(index)).casefold()
        except Exception:
            group_name = ""
        if source_index is None and (
            "source" in group_name or "parent" in group_name
        ):
            source_index = index
        if constrained_index is None and (
            "constrained" in group_name
            or "child" in group_name
            or "recipient" in group_name
        ):
            constrained_index = index

    if constrained_index is None:
        constrained_index = 0
    if source_index is None:
        source_index = 1 if group_count > 1 else 0
    if constrained_index == source_index and group_count > 1:
        source_index = 1 if constrained_index == 0 else 0
    return constrained_index, source_index


@contextmanager
def _undo_scope(context, label):
    undo = getattr(context, "undo", None)
    transaction = getattr(undo, "transaction", None)
    if callable(transaction):
        with transaction(label) as scope:
            yield scope
        return
    yield None


def _evaluate_scene(context, sdk):
    evaluation = getattr(context, "evaluation", None)
    if evaluation is not None:
        for method_name in ("evaluate", "flush"):
            method = getattr(evaluation, method_name, None)
            if callable(method):
                method()
                return
    try:
        sdk.FBSystem().Scene.Evaluate()
    except Exception:
        pass


def create_parent_child_constraint(context, parent_model, child_model):
    """Create, snap, and activate a Parent/Child constraint."""
    if not _is_valid_component(parent_model) or not _is_valid_component(
        child_model
    ):
        raise RuntimeError(
            "Selected parent or child object is no longer valid in the scene."
        )
    if parent_model is child_model:
        raise ValueError("Parent and child objects must be distinct models.")

    sdk = _sdk(context)
    parent_name = _component_name(parent_model, "Name")
    child_name = _component_name(child_model, "Name")

    constraint = None
    with _undo_scope(context, UNDO_LABEL):
        try:
            constraint = _create_parent_child_constraint_instance(sdk)
            constraint.Name = "Parent/Child (%s -> %s)" % (
                parent_name,
                child_name,
            )
            constrained_index, source_index = _resolve_reference_groups(
                constraint
            )
            if not constraint.ReferenceAdd(constrained_index, child_model):
                raise RuntimeError(
                    "Could not attach '%s' as Child (Constrained object)."
                    % child_name
                )
            if not constraint.ReferenceAdd(source_index, parent_model):
                raise RuntimeError(
                    "Could not attach '%s' as Parent (Source)." % parent_name
                )
            if hasattr(constraint, "Lock"):
                constraint.Lock = False
            snap = getattr(constraint, "Snap", None)
            if callable(snap):
                snap()
            else:
                snap_suggested = getattr(constraint, "SnapSuggested", None)
                if callable(snap_suggested):
                    snap_suggested()
            if not getattr(constraint, "Active", False):
                constraint.Active = True
        except Exception:
            if constraint is not None:
                try:
                    constraint.FBDelete()
                except Exception:
                    pass
            raise

    _evaluate_scene(context, sdk)
    message = "Created Parent/Child constraint: %s (Parent) -> %s (Child)" % (
        parent_name,
        child_name,
    )
    _update_status(context, message)
    _record_diagnostic(
        context,
        "parent_child_constraint_created",
        parent=_component_name(parent_model, "LongName"),
        child=_component_name(child_model, "LongName"),
        constraint=_component_name(constraint, "Name"),
    )
    return {
        "created": True,
        "constraint": constraint,
        "parent": parent_model,
        "child": child_model,
        "message": message,
    }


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
        for label, parent_model, child_model in entries:
            action = self.menu.addAction(label)
            action.setToolTip(
                "Parent: %s\nChild: %s"
                % (
                    _component_name(parent_model, "LongName"),
                    _component_name(child_model, "LongName"),
                )
            )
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
            create_parent_child_constraint(
                self.context, parent_model, child_model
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
