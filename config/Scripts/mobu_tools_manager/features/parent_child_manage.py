"""Dynamic Parent/Child constraint management menu (Alt+P)."""

from __future__ import absolute_import

from ..constraints import parent_child_ops as ops
from .parent_child_constraint import (
    _parent_window,
    _qt_modules,
    _show_message,
    _ui_snapshot,
    _update_status,
    selected_models,
)


FEATURE_ID = "objects.parent_child_manage"
TOOL_NAME = "Manage Parent/Child Constraint"

_ACTIVE_MENU = None
_PENDING_POPUP = None
_SERVICE = None


def _enum(container, nested_name, name):
    nested = getattr(container, nested_name, container)
    return getattr(nested, name)


def _scene(context):
    scene = getattr(context, "scene", None)
    if scene is not None:
        return scene
    sdk = getattr(context, "sdk", None)
    if sdk is None:
        import pyfbsdk as sdk
    return sdk.FBSystem().Scene


def _record_diagnostic(context, event, **data):
    diagnostics = getattr(context, "diagnostics", None)
    record = getattr(diagnostics, "record", None)
    if callable(record):
        try:
            record(event, FEATURE_ID, **data)
        except Exception:
            pass


def unparent_selected(context, child_model, constraint):
    result = ops.unparent_at_current_frame(
        context, child_model, constraint=constraint
    )
    target = result.get("child") or child_model
    if result.get("hik_released"):
        msg = "Released HIK Aux1 grab on '%s' (1f)." % ops.component_name(
            target
        )
    else:
        msg = "Unparented '%s' at current frame (Weight -> 0)." % ops.component_name(
            target
        )
    _update_status(context, msg)
    _record_diagnostic(
        context,
        "parent_child_unparented",
        child=ops.component_name(target, "LongName"),
        constraint=ops.component_name(constraint, "Name"),
        hik_released=bool(result.get("hik_released")),
    )
    return result


def unparent_before_selected(context, child_model, constraint):
    result = ops.unparent_before_current_frame(
        context, child_model, constraint=constraint
    )
    target = result.get("child") or child_model
    if result.get("hik_released"):
        msg = "Released HIK Aux1 grab before current frame on '%s' (1f)." % (
            ops.component_name(target)
        )
    else:
        msg = (
            "Unparented '%s' before current frame (Weight 0..now, 100 from next)."
            % ops.component_name(target)
        )
    _update_status(context, msg)
    _record_diagnostic(
        context,
        "parent_child_unparented_before",
        child=ops.component_name(target, "LongName"),
        constraint=ops.component_name(constraint, "Name"),
        hik_released=bool(result.get("hik_released")),
    )
    return result


def reattach_selected(context, parent_model, child_model):
    result = ops.create_or_attach_constraint(
        context, parent_model, child_model, keyed=True
    )
    target = result.get("target_child") or child_model
    msg = "Attached '%s' -> '%s' at current frame (Weight -> 100)." % (
        ops.component_name(parent_model),
        ops.component_name(target),
    )
    broken = result.get("broken_cycles") or ()
    if broken:
        msg += " [Auto-released cycle: %s]" % ", ".join(
            "%s <- %s" % pair for pair in broken
        )
    _update_status(context, msg)
    _record_diagnostic(
        context,
        "parent_child_reattached",
        parent=ops.component_name(parent_model, "LongName"),
        child=ops.component_name(target, "LongName"),
    )
    return result


def select_model_in_scene(context, model):
    if not ops.is_valid_component(model):
        raise RuntimeError("Target object is no longer valid.")
    sdk = getattr(context, "sdk", None)
    if sdk is None:
        import pyfbsdk as sdk
    scene = _scene(context)
    for comp in tuple(getattr(scene, "Components", ()) or ()):
        try:
            if getattr(comp, "Selected", False):
                comp.Selected = False
        except Exception:
            pass
    model.Selected = True
    ops.evaluate_scene(context, sdk)
    msg = "Selected '%s'." % ops.component_name(model)
    _update_status(context, msg)
    return {"selected": model}


def key_offset_selected(context, child_model, constraint):
    result = ops.key_constraint_offset(
        context, child_model, constraint=constraint
    )
    msg = "Keyed Parent/Child Offset T/R on '%s'." % ops.component_name(
        child_model
    )
    _update_status(context, msg)
    _record_diagnostic(
        context,
        "parent_child_offset_keyed",
        child=ops.component_name(child_model, "LongName"),
    )
    return result


def key_selected_constraint_offsets(context):
    """Key Offset T/R for selected models with an active Parent/Child constraint.

    Returns ``all_constrained=True`` only when every selected model is
    actively constrained, allowing InputRouter to consume ``I`` / ``Tab``
    without suppressing normal keying on unconstrained objects in mixed
    selections.
    """
    models = selected_models(context)
    if not models:
        return {"keyed_count": 0, "all_constrained": False}

    sdk = getattr(context, "sdk", None)
    if sdk is None:
        import pyfbsdk as sdk
    scene = _scene(context)
    bindings = []
    unconstrained = []
    for model in models:
        binding = ops.active_parent_child_binding(scene, model)
        if binding is not None:
            bindings.append(binding)
        else:
            unconstrained.append(model)

    if not bindings:
        return {"keyed_count": 0, "all_constrained": False}

    with ops.undo_scope(context, "Key Parent/Child Offset") as scope:
        for binding in bindings:
            if scope is not None:
                scope.add_property(binding.offset_t_prop)
                scope.add_property(binding.offset_r_prop)
            ops.key_vector3_prop_at_current_time(sdk, binding.offset_t_prop)
            ops.key_vector3_prop_at_current_time(sdk, binding.offset_r_prop)

    ops.evaluate_scene(context, sdk)
    ops._notify_timeline_keys_overlay()
    if len(bindings) == 1:
        msg = "Keyed Parent/Child Offset T/R on '%s'." % ops.component_name(
            bindings[0].child_model
        )
    else:
        msg = "Keyed Parent/Child Offset T/R on %d objects." % len(bindings)
    _update_status(context, msg)
    _record_diagnostic(
        context,
        "parent_child_offset_hotkey_keyed",
        keyed_count=len(bindings),
        all_constrained=len(unconstrained) == 0,
    )
    return {
        "keyed_count": len(bindings),
        "all_constrained": len(unconstrained) == 0,
        "message": msg,
    }


def select_constraint_in_scene(context, constraint):
    if not ops.is_valid_component(constraint):
        raise RuntimeError("Constraint is no longer valid.")
    sdk = getattr(context, "sdk", None)
    if sdk is None:
        import pyfbsdk as sdk
    scene = _scene(context)
    for comp in tuple(getattr(scene, "Components", ()) or ()):
        try:
            if getattr(comp, "Selected", False):
                comp.Selected = False
        except Exception:
            pass
    constraint.Selected = True
    ops.evaluate_scene(context, sdk)
    msg = "Selected constraint '%s'." % ops.component_name(constraint)
    _update_status(context, msg)
    return {"selected": constraint}


def bake_and_delete_selected(context, child_model, constraint):
    result = ops.bake_and_delete_constraint(
        context, child_model, constraint=constraint
    )
    msg = "Baked animation and removed constraint from '%s'." % ops.component_name(
        child_model
    )
    _update_status(context, msg)
    _record_diagnostic(
        context,
        "parent_child_baked_deleted",
        child=ops.component_name(child_model, "LongName"),
    )
    return result


class DeferredManagePopup(object):
    """Wait for Alt+P release via shared UI observer before opening menu."""

    def __init__(
        self,
        context,
        child_model,
        constraints,
        global_position,
        pressed_keys,
        target_child=None,
        hik_info=None,
    ):
        QtCore, _QtGui, _QtWidgets = _qt_modules()
        self.QtCore = QtCore
        self.context = context
        self.child_model = child_model
        self.target_child = target_child or child_model
        self.hik_info = hik_info
        self.constraints = tuple(constraints)
        self.global_position = QtCore.QPoint(global_position)
        self.pressed_virtual_keys = tuple(pressed_keys)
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
        _show_menu_now(
            self.context,
            self.child_model,
            self.constraints,
            self.global_position,
            target_child=self.target_child,
            hik_info=self.hik_info,
        )


class ManageConstraintMenu(object):
    """Cursor popup menu for dynamic Parent/Child constraint control."""

    def __init__(
        self,
        context,
        child_model,
        constraints,
        parent=None,
        target_child=None,
        hik_info=None,
    ):
        QtCore, QtGui, QtWidgets = _qt_modules()
        self.QtCore = QtCore
        self.QtGui = QtGui
        self.context = context
        self.child_model = child_model
        self.target_child = target_child or child_model
        self.hik_info = hik_info
        self.constraints = tuple(constraints)
        self.source_surface, self.source_widget = _ui_snapshot(context)
        self._selected = False
        self.menu = QtWidgets.QMenu(parent)
        self.menu.setObjectName("motionbuilder_parent_child_manage_menu")
        self.menu.setWindowTitle(TOOL_NAME)
        self.menu.setTearOffEnabled(False)

        primary = self.constraints[0]
        parents = ops.constraint_parents(primary)
        active_parent = ops.active_parent_of_constraint(primary)
        weight_prop = ops.find_property(primary, "Weight")
        weight_val = (
            float(weight_prop.Data)
            if weight_prop is not None
            else (100.0 if getattr(primary, "Active", False) else 0.0)
        )
        is_hik_aux = (
            self.hik_info is not None
            and ops.is_valid_component(self.hik_info.get("aux_effector"))
            and ops._same_component(
                self.target_child, self.hik_info["aux_effector"]
            )
        )
        constraint_active = bool(getattr(primary, "Active", False)) and weight_val > 0.0
        is_active = (
            constraint_active and ops.hik_aux_is_active(self.target_child)
            if is_hik_aux
            else constraint_active
        )

        if is_hik_aux:
            if is_active and active_parent is not None:
                header_text = "HIK Grab: %s [Aux1] <- %s" % (
                    ops.component_name(self.child_model),
                    ops.component_name(active_parent),
                )
            else:
                header_text = "HIK Grab: %s [Aux1] (Released)" % ops.component_name(
                    self.child_model
                )
        else:
            header_text = "Parent/Child: %s" % ops.component_name(
                self.target_child
            )
            if active_parent is not None:
                header_text += " <- %s (W:%.0f)" % (
                    ops.component_name(active_parent),
                    weight_val,
                )
            elif parents:
                header_text += " (Unparented)"

        header = self.menu.addAction(header_text)
        header.setEnabled(False)
        self.menu.addSeparator()

        unparent_label = (
            "Release Grab at Current Frame (1f)"
            if is_hik_aux
            else "Unparent at Current Frame (Keep World)"
        )
        act_unparent = self.menu.addAction(unparent_label)
        act_unparent.setEnabled(is_active)
        act_unparent.triggered.connect(
            lambda _checked=False: self._run_action(
                lambda: unparent_selected(
                    self.context, self.target_child, primary
                )
            )
        )

        unparent_before_label = (
            "Release Grab Before Current Frame (1f)"
            if is_hik_aux
            else "Unparent Before Current Frame (Keep World)"
        )
        act_unparent_before = self.menu.addAction(unparent_before_label)
        act_unparent_before.triggered.connect(
            lambda _checked=False: self._run_action(
                lambda: unparent_before_selected(
                    self.context, self.target_child, primary
                )
            )
        )

        multi_parent = len(parents) > 1
        for p_model in parents:
            is_cur = (
                is_active
                and active_parent is not None
                and ops._same_component(p_model, active_parent)
            )
            if multi_parent:
                label = "Switch / Re-Snap -> %s (1f)%s" % (
                    ops.component_name(p_model),
                    " [Active]" if is_cur else "",
                )
            elif is_hik_aux:
                label = "Re-Grab / Snap -> %s (1f)" % ops.component_name(
                    p_model
                )
            else:
                label = "Attach / Re-Snap at Current Frame (Key Weight 100)"
            act_attach = self.menu.addAction(label)
            act_attach.triggered.connect(
                lambda _checked=False, pm=p_model: self._run_action(
                    lambda: reattach_selected(
                        self.context, pm, self.child_model
                    )
                )
            )

        act_key_offset = self.menu.addAction(
            "Key Offset T/R at Current Frame"
        )
        act_key_offset.setEnabled(is_active and active_parent is not None)
        act_key_offset.triggered.connect(
            lambda _checked=False: self._run_action(
                lambda: key_offset_selected(
                    self.context, self.target_child, primary
                )
            )
        )

        self.menu.addSeparator()

        if is_hik_aux and not ops._same_component(
            self.target_child, self.child_model
        ):
            act_select_aux = self.menu.addAction(
                "Select Aux1 Effector (%s)"
                % ops.component_name(self.target_child)
            )
            act_select_aux.triggered.connect(
                lambda _checked=False: self._run_action(
                    lambda: select_model_in_scene(
                        self.context, self.target_child
                    )
                )
            )

        act_select = self.menu.addAction("Select Constraint in Scene")
        act_select.triggered.connect(
            lambda _checked=False: self._run_action(
                lambda: select_constraint_in_scene(self.context, primary)
            )
        )

        act_bake = self.menu.addAction("Bake & Delete Constraint")
        act_bake.triggered.connect(
            lambda _checked=False: self._run_action(
                lambda: bake_and_delete_selected(
                    self.context, self.target_child, primary
                )
            )
        )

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
        max_x = max(available.left(), available.right() - size.width() + 1)
        max_y = max(available.top(), available.bottom() - size.height() + 1)
        return self.QtCore.QPoint(
            max(available.left(), min(anchor_point.x(), max_x)),
            max(available.top(), min(anchor_point.y(), max_y)),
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

    def _run_action(self, fn):
        self._selected = True
        self.close_safely()
        try:
            fn()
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


def _show_menu_now(
    context,
    child_model,
    constraints,
    anchor=None,
    target_child=None,
    hik_info=None,
):
    global _ACTIVE_MENU
    close()
    _QtCore, _QtGui, QtWidgets = _qt_modules()
    parent = _parent_window(context, QtWidgets)
    menu = ManageConstraintMenu(
        context,
        child_model,
        constraints,
        parent=parent,
        target_child=target_child,
        hik_info=hik_info,
    )
    _ACTIVE_MENU = menu
    return menu.popup(anchor)


def close():
    global _ACTIVE_MENU, _PENDING_POPUP
    pending, _PENDING_POPUP = _PENDING_POPUP, None
    if pending is not None:
        pending.cancel()
    menu, _ACTIVE_MENU = _ACTIVE_MENU, None
    if menu is not None:
        menu.close_safely()


def execute(context):
    """Open the Parent/Child management menu for the selected child model."""
    global _PENDING_POPUP
    close()

    models = selected_models(context)
    if len(models) != 1:
        msg = (
            "Select 1 object with a Parent/Child constraint "
            "(currently selected: %d)." % len(models)
        )
        _show_message(context, msg)
        return {
            "opened": False,
            "reason": "invalid_selection_count",
            "selected_count": len(models),
            "message": msg,
        }

    child_model = models[0]
    target_child, constraints, hik_info = (
        ops.resolve_effective_constraint_target(context, child_model)
    )
    if not constraints:
        msg = (
            "Selected object '%s' has no Parent/Child constraint."
            % ops.component_name(child_model)
        )
        _show_message(context, msg)
        return {
            "opened": False,
            "reason": "no_constraint",
            "message": msg,
        }

    _QtCore, QtGui, _QtWidgets = _qt_modules()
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
        _PENDING_POPUP = DeferredManagePopup(
            context,
            child_model,
            constraints,
            anchor,
            pressed_keys,
            target_child=target_child,
            hik_info=hik_info,
        ).start()
        return {"opened": False, "pending": True}

    menu = _show_menu_now(
        context,
        child_model,
        constraints,
        anchor,
        target_child=target_child,
        hik_info=hik_info,
    )
    return {"opened": True, "menu": menu}


class ParentChildManageHotkeyService(object):
    """Own the Alt+P Parent/Child management binding on InputRouter."""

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
            input_service, "configure_parent_child_manage_launcher", None
        )
        if callable(configure):
            configure(self._callback)
        configure_key = getattr(
            input_service, "configure_parent_child_key_offset_launcher", None
        )
        if callable(configure_key):
            configure_key(self.handle_key_offset)
        self.running = True
        return self

    def execute(self):
        return execute(self.context)

    def handle_key_offset(self, _payload=None):
        if not self.running:
            return False
        try:
            result = key_selected_constraint_offsets(self.context)
            self.last_error = None
            return bool(result.get("all_constrained"))
        except Exception as error:
            self.last_error = str(error)
            return False

    def handle_key(self, _payload=None):
        if not self.running:
            return False
        self._dispatch_token += 1
        token = self._dispatch_token
        input_service = getattr(self.context, "input", None)
        qt_core = getattr(input_service, "QtCore", None)
        single_shot = getattr(getattr(qt_core, "QTimer", None), "singleShot", None)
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
                input_service, "clear_parent_child_manage_launcher", None
            )
            if callable(clear):
                try:
                    clear(self._callback)
                except Exception:
                    pass
            clear_key = getattr(
                input_service, "clear_parent_child_key_offset_launcher", None
            )
            if callable(clear_key):
                try:
                    clear_key(self.handle_key_offset)
                except Exception:
                    pass
        close()
        self.running = False

    def status(self):
        return {
            "running": self.running,
            "binding": "{ALT:P*DN}",
            "last_error": self.last_error,
        }


def start(context):
    global _SERVICE
    if _SERVICE is not None:
        if _SERVICE.context is context:
            return _SERVICE.start()
        _SERVICE.stop()
    _SERVICE = ParentChildManageHotkeyService(context)
    return _SERVICE.start()


def stop():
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
