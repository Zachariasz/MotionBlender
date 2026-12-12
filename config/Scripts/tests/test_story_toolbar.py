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
    def __init__(self, parent=None, accessible="", x=0, y=0, width=80, height=20):
        self._parent = None
        self._children = []
        self._accessible = accessible
        self._object_name = ""
        self._tool_tip = ""
        self._text = ""
        self._x = x
        self._y = y
        self._width = width
        self._height = height
        self._visible = True
        self.deleted = False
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

    def toolTip(self):
        return self._tool_tip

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

    def isVisible(self):
        return self._visible

    def setVisible(self, vis):
        self._visible = bool(vis)

    def hide(self):
        self._visible = False

    def raise_(self):
        pass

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

    def setAutoRaise(self, _v):
        pass

    def setArrowType(self, _arrow):
        pass

    def setMenu(self, menu):
        self.menu = menu

    def setPopupMode(self, _mode):
        pass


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
        self.editingFinished = Signal()
        self._val = 0.0

    def setRange(self, a, b):
        pass

    def setDecimals(self, d):
        pass

    def setSingleStep(self, s):
        pass

    def setSuffix(self, s):
        pass

    def setKeyboardTracking(self, _v):
        pass

    def setValue(self, val):
        self._val = val


class Label(Widget):
    def __init__(self, text="", parent=None):
        super(Label, self).__init__(parent=parent)
        self._text = text

    def setWordWrap(self, _v):
        pass


class DockWidget(Widget):
    pass


class FakeTimer(object):
    @staticmethod
    def singleShot(_ms, callback):
        callback()

    def __init__(self, parent=None):
        self.timeout = Signal()
        self.active = False

    def setSingleShot(self, val):
        pass

    def start(self, ms):
        self.active = True

    def stop(self):
        self.active = False


class FakeQObject(object):
    def __init__(self, parent=None):
        pass


class FakeApplication(object):
    current = None

    def __init__(self, top_levels, calls):
        self._top_levels = top_levels
        self._calls = calls
        FakeApplication.current = self

    @classmethod
    def instance(cls):
        return cls.current

    def topLevelWidgets(self):
        self._calls.append("topLevelWidgets")
        return list(self._top_levels)


def _install_fake_env(top_levels, top_calls, selected_clips=0):
    qt_core = types.ModuleType("PySide6.QtCore")
    qt_core.QObject = FakeQObject
    qt_core.QTimer = FakeTimer
    qt_core.Qt = types.SimpleNamespace(
        NoFocus=0,
        RightButton=2,
        DownArrow="down",
        MouseButton=types.SimpleNamespace(RightButton=2),
    )
    qt_core.QEvent = types.SimpleNamespace(
        MouseButtonRelease=3,
        KeyRelease=7,
        FocusIn=8,
        WindowActivate=24,
        Show=17,
        Hide=18,
        Resize=14,
        ChildAdded=68,
        ChildRemoved=71,
        LayoutRequest=76,
        ContextMenu=82,
    )

    qt_gui = types.ModuleType("PySide6.QtGui")

    qt_widgets = types.ModuleType("PySide6.QtWidgets")
    qt_widgets.QWidget = Widget
    qt_widgets.QDockWidget = DockWidget
    qt_widgets.QHBoxLayout = Layout
    qt_widgets.QVBoxLayout = Layout
    qt_widgets.QFormLayout = Layout
    qt_widgets.QToolButton = ToolButton
    qt_widgets.QMenu = Menu
    qt_widgets.QWidgetAction = WidgetAction
    qt_widgets.QDoubleSpinBox = SpinBox
    qt_widgets.QLabel = Label
    qt_widgets.QApplication = FakeApplication
    FakeApplication(top_levels, top_calls)

    pyside6 = types.ModuleType("PySide6")
    pyside6.QtCore = qt_core
    pyside6.QtGui = qt_gui
    pyside6.QtWidgets = qt_widgets

    shiboken6 = types.ModuleType("shiboken6")
    shiboken6.isValid = lambda obj: obj is not None and not getattr(obj, "deleted", False)
    shiboken6.getCppPointer = lambda obj: (id(obj),)

    clips = [types.SimpleNamespace(Selected=(i < selected_clips)) for i in range(max(1, selected_clips))]
    track = types.SimpleNamespace(Clips=clips, SubTracks=())
    folder = types.SimpleNamespace(Tracks=[track], Childs=())
    pyfbsdk = types.ModuleType("pyfbsdk")
    pyfbsdk.FBStory = lambda: types.SimpleNamespace(RootFolder=folder)

    saved = {}
    for name, mod in (
        ("PySide6", pyside6),
        ("PySide6.QtCore", qt_core),
        ("PySide6.QtGui", qt_gui),
        ("PySide6.QtWidgets", qt_widgets),
        ("shiboken6", shiboken6),
        ("pyfbsdk", pyfbsdk),
    ):
        saved[name] = sys.modules.get(name)
        sys.modules[name] = mod
    saved["mobu_tools_manager.story.toolbar"] = sys.modules.pop(
        "mobu_tools_manager.story.toolbar", None
    )
    return saved


def _restore_modules(saved):
    for name, prev in saved.items():
        if prev is None:
            sys.modules.pop(name, None)
        else:
            sys.modules[name] = prev


class StoryToolbarTests(unittest.TestCase):
    def test_story_toolbar_closed_does_not_scan_on_right_click_or_key_release(self):
        unrelated = Widget(accessible="Viewer", width=400, height=300)
        top_calls = []
        saved = _install_fake_env([unrelated], top_calls)
        try:
            import mobu_tools_manager.story.toolbar as story_mod

            importlib.reload(story_mod)
            observers = []
            manager = types.SimpleNamespace(
                story_settings=lambda: {"facing_threshold_degrees": 15.0},
                is_enabled=lambda _fid: True,
                dispatch=lambda _fid: None,
            )
            ui_context = types.SimpleNamespace(
                classify=lambda _w: "viewer",
                add_event_observer=lambda cb: observers.append(cb),
                remove_event_observer=lambda cb: observers.remove(cb),
            )

            controller = story_mod.StoryToolbarController(manager, ui_context)
            controller.start()
            self.assertEqual(1, len(top_calls))
            self.assertIsNone(controller.story_host)

            right_rel = types.SimpleNamespace(type=lambda: 3, button=lambda: 2)
            key_rel = types.SimpleNamespace(type=lambda: 7)
            ctx_ev = types.SimpleNamespace(type=lambda: 82)
            layout_ev = types.SimpleNamespace(type=lambda: 76)

            for ev in (right_rel, key_rel, ctx_ev, layout_ev):
                controller._on_ui_event(unrelated, ev)

            self.assertEqual(1, len(top_calls))
            self.assertFalse(controller.refresh_pending)
            self.assertFalse(controller.context_menu_pending)
            controller.stop()
            self.assertEqual([], observers)
        finally:
            _restore_modules(saved)

    def test_story_toolbar_attached_uses_host_fast_path_and_updates_selection(self):
        dock = DockWidget(accessible="StoryDock", width=1000, height=400)
        host = Widget(parent=dock, accessible="StoryPane", width=1000, height=400)
        row = Widget(parent=host, accessible="Toolbar", x=0, y=0, width=900, height=22)
        for idx, label in enumerate(("Story", "Razor", "Summary Clips", "Selection")):
            Widget(parent=row, accessible=label, x=idx * 60, y=1, width=55, height=20)
        unrelated = Widget(accessible="Viewer", width=400, height=300)
        top_calls = []
        saved = _install_fake_env([dock, unrelated], top_calls, selected_clips=2)
        try:
            import mobu_tools_manager.story.toolbar as story_mod

            importlib.reload(story_mod)
            manager = types.SimpleNamespace(
                story_settings=lambda: {"facing_threshold_degrees": 15.0},
                is_enabled=lambda _fid: True,
                dispatch=lambda _fid: None,
            )
            ui_context = types.SimpleNamespace(
                classify=lambda _w: "other",
                add_event_observer=lambda _cb: None,
                remove_event_observer=lambda _cb: None,
            )

            controller = story_mod.StoryToolbarController(manager, ui_context)
            controller.start()
            self.assertEqual(1, len(top_calls))
            self.assertIs(host, controller.story_host)
            self.assertTrue(controller.container.isVisible())

            layout_ev = types.SimpleNamespace(type=lambda: 76)
            controller._on_ui_event(unrelated, layout_ev)
            self.assertFalse(controller.refresh_pending)

            controller._on_ui_event(row, layout_ev)
            self.assertTrue(controller.refresh_pending)
            controller.refresh_timer.timeout.emit()
            self.assertEqual(1, len(top_calls))

            container = controller.container
            controller.stop()
            self.assertTrue(container.deleted)
        finally:
            _restore_modules(saved)


if __name__ == "__main__":
    unittest.main()
