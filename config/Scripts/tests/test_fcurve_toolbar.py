import importlib
import sys
import types
import unittest


class Signal(object):
    def __init__(self):
        self.callbacks = []

    def connect(self, callback):
        self.callbacks.append(callback)

    def emit(self, *args):
        for cb in tuple(self.callbacks):
            cb(*args)


class Point(object):
    def __init__(self, x_val, y_val):
        self._x = x_val
        self._y = y_val

    def x(self):
        return self._x

    def y(self):
        return self._y


class Rect(object):
    def __init__(self, x_val, y_val, w_val, h_val):
        self._x = x_val
        self._y = y_val
        self._w = w_val
        self._h = h_val

    def x(self):
        return self._x

    def y(self):
        return self._y

    def width(self):
        return self._w

    def height(self):
        return self._h

    def right(self):
        return self._x + self._w - 1


class Widget(object):
    def __init__(
        self,
        parent=None,
        accessible="",
        x=0,
        y=0,
        width=80,
        height=20,
    ):
        self._parent = None
        self._children = []
        self._accessible = accessible
        self._object_name = ""
        self._tool_tip = ""
        self._style_sheet = ""
        self._text = ""
        self._x = x
        self._y = y
        self._width = width
        self._height = height
        self._visible = True
        self.deleted = False
        self.raised = False
        if parent is not None:
            self.setParent(parent)

    def setParent(self, parent):
        if self._parent is not None and self in self._parent._children:
            self._parent._children.remove(self)
        self._parent = parent
        if parent is not None and self not in parent._children:
            parent._children.append(self)

    def parentWidget(self):
        return self._parent

    def children(self):
        return list(self._children)

    def findChildren(self, cls):
        result = []
        for child in self._children:
            if isinstance(child, cls):
                result.append(child)
            result.extend(child.findChildren(cls))
        return result

    def setObjectName(self, name):
        self._object_name = name

    def objectName(self):
        return self._object_name

    def setAccessibleName(self, name):
        self._accessible = name

    def accessibleName(self):
        return self._accessible

    def setText(self, text):
        self._text = text

    def text(self):
        return self._text

    def setToolTip(self, tip):
        self._tool_tip = tip

    def setStyleSheet(self, sheet):
        self._style_sheet = sheet

    def setFocusPolicy(self, policy):
        self.focus_policy = policy

    def setFixedSize(self, w, h):
        self._width = w
        self._height = h

    def setMinimumWidth(self, w):
        self._width = w

    def geometry(self):
        return Rect(self._x, self._y, self._width, self._height)

    def width(self):
        return self._width

    def height(self):
        return self._height

    def move(self, x, y):
        self._x = x
        self._y = y

    def x(self):
        return self._x

    def y(self):
        return self._y

    def isVisible(self):
        return self._visible

    def setVisible(self, vis):
        self._visible = bool(vis)

    def hide(self):
        self._visible = False

    def raise_(self):
        self.raised = True

    def deleteLater(self):
        self.deleted = True


class Layout(object):
    def __init__(self, parent=None):
        self.parent = parent
        self.widgets = []

    def setContentsMargins(self, *args):
        pass

    def setSpacing(self, spacing):
        pass

    def addWidget(self, w):
        self.widgets.append(w)

    def addRow(self, *args):
        for arg in args:
            if isinstance(arg, Widget):
                self.widgets.append(arg)


class ToolButton(Widget):
    InstantPopup = 2

    def __init__(self, parent=None):
        super(ToolButton, self).__init__(parent=parent)
        self.clicked = Signal()
        self.menu = None
        self.popup_mode = None

    def setMenu(self, menu):
        self.menu = menu

    def setPopupMode(self, mode):
        self.popup_mode = mode


class PushButton(Widget):
    def __init__(self, text="", parent=None):
        super(PushButton, self).__init__(parent=parent)
        self._text = text
        self.clicked = Signal()


class Menu(Widget):
    def __init__(self, parent=None):
        super(Menu, self).__init__(parent=parent)
        self.aboutToShow = Signal()
        self.actions_list = []

    def addAction(self, act):
        self.actions_list.append(act)


class WidgetAction(object):
    def __init__(self, parent=None):
        self.default_widget = None

    def setDefaultWidget(self, widget):
        self.default_widget = widget


class SpinBox(Widget):
    def __init__(self, parent=None):
        super(SpinBox, self).__init__(parent=parent)
        self.valueChanged = Signal()
        self._val = 0

    def setRange(self, a, b):
        pass

    def setSingleStep(self, s):
        pass

    def setSuffix(self, s):
        pass

    def setPrefix(self, p):
        pass

    def setDecimals(self, d):
        pass

    def setValue(self, val):
        self._val = val

    def value(self):
        return self._val


class ComboBox(Widget):
    def __init__(self, parent=None):
        super(ComboBox, self).__init__(parent=parent)
        self.currentIndexChanged = Signal()
        self.items = []
        self._idx = 0

    def addItem(self, label, data=None):
        self.items.append((label, data))

    def findData(self, data):
        for i, (_l, d) in enumerate(self.items):
            if d == data:
                return i
        return -1

    def setCurrentIndex(self, idx):
        self._idx = idx

    def currentData(self):
        return self.items[self._idx][1]


class CheckBox(Widget):
    def __init__(self, text="", parent=None):
        super(CheckBox, self).__init__(parent=parent)
        self._text = text
        self.toggled = Signal()
        self._checked = False

    def setChecked(self, val):
        self._checked = bool(val)

    def isChecked(self):
        return self._checked


class Label(Widget):
    def __init__(self, text="", parent=None):
        super(Label, self).__init__(parent=parent)
        self._text = text


class GroupBox(Widget):
    def __init__(self, text="", parent=None):
        super(GroupBox, self).__init__(parent=parent)
        self._text = text


class FakeTimer(object):
    @staticmethod
    def singleShot(_ms, callback):
        callback()

    def __init__(self, parent=None):
        self.timeout = Signal()

    def setSingleShot(self, val):
        pass

    def start(self, ms):
        pass

    def stop(self):
        pass


class FakeQObject(object):
    def __init__(self, parent=None):
        pass


def _install_fake_qt(top_levels):
    qt_core = types.ModuleType("PySide6.QtCore")
    qt_core.QObject = FakeQObject
    qt_core.QTimer = FakeTimer
    qt_core.Qt = types.SimpleNamespace(NoFocus=0)
    qt_core.QEvent = types.SimpleNamespace(
        FocusIn=1,
        WindowActivate=2,
        Show=3,
        Hide=4,
        Resize=5,
        ChildAdded=6,
        ChildRemoved=7,
        LayoutRequest=8,
    )

    qt_widgets = types.ModuleType("PySide6.QtWidgets")
    qt_widgets.QWidget = Widget
    qt_widgets.QHBoxLayout = Layout
    qt_widgets.QVBoxLayout = Layout
    qt_widgets.QFormLayout = Layout
    qt_widgets.QToolButton = ToolButton
    qt_widgets.QPushButton = PushButton
    qt_widgets.QMenu = Menu
    qt_widgets.QWidgetAction = WidgetAction
    qt_widgets.QSpinBox = SpinBox
    qt_widgets.QDoubleSpinBox = SpinBox
    qt_widgets.QComboBox = ComboBox
    qt_widgets.QCheckBox = CheckBox
    qt_widgets.QLabel = Label
    qt_widgets.QGroupBox = GroupBox
    qt_widgets.QApplication = types.SimpleNamespace(
        instance=lambda: types.SimpleNamespace(topLevelWidgets=lambda: list(top_levels))
    )

    pyside6 = types.ModuleType("PySide6")
    pyside6.QtCore = qt_core
    pyside6.QtWidgets = qt_widgets

    shiboken6 = types.ModuleType("shiboken6")
    shiboken6.isValid = lambda obj: obj is not None and not getattr(obj, "deleted", False)

    saved = {}
    for name, mod in (
        ("PySide6", pyside6),
        ("PySide6.QtCore", qt_core),
        ("PySide6.QtWidgets", qt_widgets),
        ("shiboken6", shiboken6),
    ):
        saved[name] = sys.modules.get(name)
        sys.modules[name] = mod
    return saved


def _restore_modules(saved):
    for name, prev in saved.items():
        if prev is None:
            sys.modules.pop(name, None)
        else:
            sys.modules[name] = prev


class FCurvesToolbarTests(unittest.TestCase):
    def test_fcurves_toolbar_attaches_updates_settings_and_cleans_up(self):
        host = Widget(accessible="FCurvePropertyView", x=0, y=0, width=1300, height=400)
        top_panel = Widget(parent=host, accessible="TopPanel", x=209, y=0, width=1091, height=20)
        x_cursor = 1
        for name in (
            "PreviousKey",
            "Key",
            "NextKey",
            "FrameAll",
            "AutoTangent",
            "UnifyTangent",
            "FallOffRadius",
        ):
            Widget(parent=top_panel, accessible=name, x=x_cursor, y=1, width=30, height=18)
            x_cursor += 32

        saved = _install_fake_qt([host])
        try:
            import mobu_tools_manager.fcurves.toolbar as toolbar_mod

            importlib.reload(toolbar_mod)

            state = {
                "feather_window_frames": 6,
                "feather_mode": "bridge",
                "feather_auto_tangents": True,
                "brush_lock_selected": True,
                "brush_radius_px": 45,
                "brush_strength": 0.35,
                "brush_mode": "2d",
            }
            dispatched = []
            observers = []
            manager = types.SimpleNamespace(
                fcurves_settings=lambda: dict(state),
                update_fcurves_settings=lambda values: state.update(values) or dict(state),
                dispatch=lambda fid: dispatched.append(fid),
            )
            ui_context = types.SimpleNamespace(
                app=types.SimpleNamespace(topLevelWidgets=lambda: [host]),
                add_event_observer=lambda cb: observers.append(cb),
                remove_event_observer=lambda cb: observers.remove(cb),
            )

            controller = toolbar_mod.FCurvesToolbarController(manager, ui_context)
            controller.start()

            self.assertIsNotNone(controller.container)
            self.assertIs(host, controller.container.parentWidget())
            self.assertNotIn(controller.container, top_panel.children())
            self.assertEqual("...", controller.settings_button.text())

            # Updating mode combo & unchecking Lock Selected persists settings immediately
            self.assertFalse(hasattr(controller, "feather_window_input"))
            self.assertEqual(2, len(controller.feather_mode_combo.items))
            controller.feather_mode_combo.setCurrentIndex(1)
            controller.feather_mode_combo.currentIndexChanged.emit(1)
            controller.brush_lock_check.setChecked(False)
            controller.brush_lock_check.toggled.emit(False)
            controller.grab_brush_radius_input.setValue(120)
            controller.grab_brush_radius_input.valueChanged.emit(120)
            controller.grab_brush_falloff_combo.setCurrentIndex(1)
            controller.grab_brush_falloff_combo.currentIndexChanged.emit(1)
            controller.limb_sculpt_target_combo.setCurrentIndex(1)
            controller.limb_sculpt_target_combo.currentIndexChanged.emit(1)
            controller.limb_sculpt_core_input.setValue(5)
            controller.limb_sculpt_core_input.valueChanged.emit(5)
            controller.limb_sculpt_falloff_input.setValue(9)
            controller.limb_sculpt_falloff_input.valueChanged.emit(9)
            controller.limb_sculpt_hips_vert_check.setChecked(True)
            controller.limb_sculpt_hips_vert_check.toggled.emit(True)
            self.assertEqual("relax", state["feather_mode"])
            self.assertFalse(state["brush_lock_selected"])
            self.assertEqual(120, state["grab_brush_radius_px"])
            self.assertEqual("sphere", state["grab_brush_falloff"])
            self.assertEqual("distal", state["limb_sculpt_target_mode"])
            self.assertEqual(5, state["limb_sculpt_core_frames"])
            self.assertEqual(9, state["limb_sculpt_falloff_frames"])
            self.assertTrue(state["limb_sculpt_hips_vertical"])

            # Quick run buttons dispatch features
            controller._run_feather()
            controller._run_brush()
            controller._run_grab_brush()
            controller._run_limb_pop_sculpt()
            self.assertEqual(
                [
                    "fcurves.feather_neighbors",
                    "fcurves.smooth_brush",
                    "fcurves.grab_brush",
                    "fcurves.limb_pop_sculpt",
                ],
                dispatched,
            )

            # Stop cleans up observer and container
            container = controller.container
            controller.stop()
            self.assertIsNone(controller.container)
            self.assertEqual([], observers)
            self.assertTrue(container.deleted)
        finally:
            _restore_modules(saved)

    def test_fcurves_toolbar_unrelated_layout_event_skips_refresh_and_uses_host_fast_path(self):
        host = Widget(accessible="FCurvePropertyView", x=0, y=0, width=1300, height=400)
        top_panel = Widget(parent=host, accessible="TopPanel", x=209, y=0, width=1091, height=20)
        x_cursor = 1
        for name in (
            "PreviousKey",
            "Key",
            "NextKey",
            "FrameAll",
            "AutoTangent",
            "UnifyTangent",
        ):
            Widget(parent=top_panel, accessible=name, x=x_cursor, y=1, width=30, height=18)
            x_cursor += 32
        unrelated = Widget(accessible="UnrelatedWindow", width=300, height=200)
        top_calls = []

        saved = _install_fake_qt([host, unrelated])
        try:
            import mobu_tools_manager.fcurves.toolbar as toolbar_mod

            importlib.reload(toolbar_mod)
            state = {}
            manager = types.SimpleNamespace(
                fcurves_settings=lambda: dict(state),
                update_fcurves_settings=lambda values: state.update(values) or dict(state),
                dispatch=lambda _fid: None,
            )

            def top_levels():
                top_calls.append("topLevelWidgets")
                return [host, unrelated]

            ui_context = types.SimpleNamespace(
                app=types.SimpleNamespace(topLevelWidgets=top_levels),
                add_event_observer=lambda _cb: None,
                remove_event_observer=lambda _cb: None,
            )

            controller = toolbar_mod.FCurvesToolbarController(manager, ui_context)
            controller.start()
            self.assertEqual(1, len(top_calls))

            layout_ev = types.SimpleNamespace(type=lambda: 8)
            controller._on_ui_event(unrelated, layout_ev)
            self.assertFalse(controller.refresh_pending)

            controller.refresh()
            self.assertEqual(1, len(top_calls))

            controller._on_ui_event(top_panel, layout_ev)
            self.assertTrue(controller.refresh_pending)
            controller.stop()
        finally:
            _restore_modules(saved)


if __name__ == "__main__":
    unittest.main()
