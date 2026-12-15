"""Shared NoFocus floating corner control-bar base for interactive viewport/FCurve tools."""

from __future__ import absolute_import


def _qt_modules():
    try:
        from PySide6 import QtCore, QtGui, QtWidgets
    except ImportError:
        from PySide2 import QtCore, QtGui, QtWidgets
    return QtCore, QtGui, QtWidgets


def qt_application_instance():
    """Return the active QApplication instance, or None in headless tests."""
    try:
        _QtCore, _QtGui, QtWidgets = _qt_modules()
        return QtWidgets.QApplication.instance()
    except Exception:
        return None


def _enum(container, nested_name, name):
    nested = getattr(container, nested_name, container)
    return getattr(nested, name)


def valid_widget(widget):
    if widget is None:
        return False
    try:
        try:
            from shiboken6 import isValid
        except ImportError:
            from shiboken2 import isValid
        return bool(isValid(widget))
    except Exception:
        try:
            widget.rect()
            return True
        except Exception:
            return False


def parent_window_for_surface(surface):
    """Find the top-level MotionBuilder window without calling QWidget.winId()."""
    if valid_widget(surface):
        try:
            win = surface.window()
            if valid_widget(win):
                return win
        except Exception:
            pass
    try:
        _QtCore, _QtGui, QtWidgets = _qt_modules()
        app = QtWidgets.QApplication.instance()
        if app is not None:
            win = app.activeWindow()
            if valid_widget(win):
                return win
            best = None
            best_area = -1
            for top in app.topLevelWidgets():
                if not valid_widget(top) or not top.isVisible():
                    continue
                if isinstance(top, QtWidgets.QMainWindow):
                    return top
                area = int(top.width()) * int(top.height())
                if area > best_area:
                    best_area = area
                    best = top
            if best is not None:
                return best
    except Exception:
        pass
    return None


def is_application_active():
    """Return True when MotionBuilder is the active foreground application."""
    try:
        QtCore, _QtGui, QtWidgets = _qt_modules()
        app = QtWidgets.QApplication.instance()
        if app is None:
            return True
        state_fn = getattr(app, "applicationState", None)
        if callable(state_fn):
            active_enum = _enum(
                QtCore.Qt, "ApplicationState", "ApplicationActive"
            )
            return state_fn() == active_enum
    except Exception:
        pass
    return True


def sweep_stale_toolbars(object_names, exclude_widgets=()):
    """Hide and destroy orphaned floating control bars matching ``object_names``."""
    app = qt_application_instance()
    if app is None:
        return 0
    if isinstance(object_names, str):
        names = {object_names}
    else:
        names = set(str(n) for n in (object_names or ()))
    if not names:
        return 0
    excluded = {w for w in (exclude_widgets or ()) if w is not None}
    removed = 0
    try:
        candidates = list(app.topLevelWidgets())
    except Exception:
        candidates = []
    for widget in candidates:
        if widget in excluded or not valid_widget(widget):
            continue
        try:
            if str(widget.objectName() or "") in names:
                widget.hide()
                widget.setParent(None)
                widget.deleteLater()
                removed += 1
        except Exception:
            continue
    return removed


def build_control_bar_stylesheet(
    object_name,
    border_rgba="rgba(95, 190, 245, 145)",
):
    """Return a compact dark-glass QFrame stylesheet matching RotationPathControlBar."""
    return (
        "QFrame#%s {"
        "  background-color: rgba(24, 28, 36, 228);"
        "  border: 1px solid %s;"
        "  border-radius: 5px;"
        "}"
        "QLabel {"
        "  color: #DCE7F5;"
        "  font-size: 11px;"
        "  font-weight: 600;"
        "  padding: 0px 4px;"
        "  background: transparent;"
        "}"
        "QLabel#Separator {"
        "  color: rgba(130, 148, 172, 110);"
        "  padding: 0px 1px;"
        "}"
        "QPushButton {"
        "  color: #E5EEF9;"
        "  background-color: rgba(48, 56, 70, 225);"
        "  border: 1px solid rgba(110, 125, 148, 130);"
        "  border-radius: 3px;"
        "  padding: 2px 6px;"
        "  font-size: 11px;"
        "}"
        "QPushButton:hover {"
        "  background-color: rgba(70, 88, 112, 240);"
        "  border-color: rgba(115, 210, 255, 210);"
        "}"
        "QPushButton:disabled {"
        "  color: rgba(165, 178, 196, 120);"
        "  background-color: rgba(38, 44, 54, 175);"
        "  border-color: rgba(85, 96, 112, 95);"
        "}"
        "QPushButton[compact='true'] {"
        "  padding: 2px 4px;"
        "  min-width: 14px;"
        "}"
        "QPushButton[active='true'] {"
        "  background-color: rgba(45, 130, 175, 240);"
        "  border-color: rgba(120, 220, 255, 245);"
        "  color: #FFFFFF;"
        "}"
        "QPushButton[edit='true'][active='true'] {"
        "  background-color: rgba(205, 120, 42, 240);"
        "  border-color: rgba(255, 195, 110, 245);"
        "  color: #FFFFFF;"
        "}"
        "QPushButton[confirm='true'] {"
        "  background-color: rgba(42, 148, 92, 240);"
        "  border-color: rgba(105, 235, 165, 240);"
        "  color: #FFFFFF;"
        "}"
        "QPushButton[confirm='true']:hover {"
        "  background-color: rgba(54, 175, 110, 245);"
        "}"
        "QPushButton[warn='true'] {"
        "  background-color: rgba(195, 125, 32, 240);"
        "  border-color: rgba(255, 200, 95, 245);"
        "  color: #FFFFFF;"
        "}"
        "QPushButton[axis='x'][active='true'] {"
        "  background-color: rgba(195, 58, 58, 240);"
        "  border-color: rgba(255, 130, 130, 245);"
        "  color: #FFFFFF;"
        "}"
        "QPushButton[axis='y'][active='true'] {"
        "  background-color: rgba(46, 156, 78, 240);"
        "  border-color: rgba(115, 235, 145, 245);"
        "  color: #FFFFFF;"
        "}"
        "QPushButton[axis='z'][active='true'] {"
        "  background-color: rgba(56, 112, 205, 240);"
        "  border-color: rgba(130, 185, 255, 245);"
        "  color: #FFFFFF;"
        "}"
        "QPushButton#CloseBtn:hover {"
        "  background-color: rgba(190, 55, 55, 230);"
        "  border-color: rgba(255, 120, 120, 230);"
        "}"
    ) % (object_name, border_rgba)


class FloatingToolControlBar(object):
    """Base class for compact NoFocus floating toolbars pinned to a surface corner."""

    OBJECT_NAME = "MobuFloatingToolControlBar"
    BORDER_RGBA = "rgba(95, 190, 245, 145)"
    DEFAULT_MARGIN_X = 12
    DEFAULT_MARGIN_Y = 34

    def __init__(self, callbacks=None, parent_window=None, title=""):
        QtCore, QtGui, QtWidgets = _qt_modules()
        self.QtCore = QtCore
        self.QtGui = QtGui
        self.QtWidgets = QtWidgets
        self._callbacks = dict(callbacks or {})
        self._no_focus = _enum(QtCore.Qt, "FocusPolicy", "NoFocus")
        self._last_geometry = None
        self._last_state = None

        flags = (
            _enum(QtCore.Qt, "WindowType", "Tool")
            | _enum(QtCore.Qt, "WindowType", "FramelessWindowHint")
            | _enum(QtCore.Qt, "WindowType", "WindowStaysOnTopHint")
        )
        try:
            flags |= _enum(QtCore.Qt, "WindowType", "WindowDoesNotAcceptFocus")
        except AttributeError:
            pass

        parent = parent_window if valid_widget(parent_window) else None
        self.widget = QtWidgets.QFrame(parent)
        self.widget.setObjectName(self.OBJECT_NAME)
        self.widget.setWindowFlags(flags)
        try:
            self.widget.setAttribute(
                _enum(QtCore.Qt, "WidgetAttribute", "WA_ShowWithoutActivating"),
                True,
            )
        except AttributeError:
            pass
        self.widget.setFocusPolicy(self._no_focus)
        self.widget.setStyleSheet(
            build_control_bar_stylesheet(self.OBJECT_NAME, self.BORDER_RGBA)
        )

        self.layout = QtWidgets.QHBoxLayout(self.widget)
        self.layout.setContentsMargins(6, 3, 6, 3)
        self.layout.setSpacing(3)

        self.title_label = QtWidgets.QLabel(str(title or ""), self.widget)
        self.title_label.setFocusPolicy(self._no_focus)
        self.layout.addWidget(self.title_label)

    def make_button(
        self,
        text,
        tooltip,
        cb_key=None,
        callback=None,
        compact=False,
        object_name=None,
        props=None,
    ):
        btn = self.QtWidgets.QPushButton(str(text), self.widget)
        btn.setToolTip(str(tooltip or ""))
        btn.setFocusPolicy(self._no_focus)
        if object_name:
            btn.setObjectName(str(object_name))
        if compact:
            btn.setProperty("compact", "true")
        if props:
            for k, v in dict(props).items():
                btn.setProperty(str(k), str(v))
        target_cb = callback if callable(callback) else self._callbacks.get(cb_key)
        if callable(target_cb):
            btn.clicked.connect(target_cb)
        return btn

    def add_separator(self):
        sep = self.QtWidgets.QLabel("|", self.widget)
        sep.setObjectName("Separator")
        sep.setFocusPolicy(self._no_focus)
        self.layout.addWidget(sep)
        return sep

    @staticmethod
    def set_dynamic_prop(button, prop_name, is_active):
        if button is None:
            return
        prop_key = str(prop_name)
        desired = "true" if is_active else "false"
        try:
            if button.property(prop_key) == desired:
                return
        except Exception:
            pass
        button.setProperty(prop_key, desired)
        try:
            style = button.style()
            if style is not None:
                style.unpolish(button)
                style.polish(button)
        except Exception:
            pass

    @classmethod
    def set_active_prop(cls, button, is_active):
        cls.set_dynamic_prop(button, "active", is_active)

    def contains_global_point(self, global_pos):
        if global_pos is None or not valid_widget(self.widget):
            return False
        try:
            if not self.widget.isVisible():
                return False
            geom = self.widget.geometry()
            gx, gy = float(global_pos[0]), float(global_pos[1])
            return bool(geom.contains(int(round(gx)), int(round(gy))))
        except Exception:
            return False

    def position_in_rect(self, rect, margin_x=None, margin_y=None):
        if not valid_widget(self.widget) or rect is None:
            return
        rx, ry, rw, _rh = (int(v) for v in rect)
        hint = self.widget.sizeHint()
        bw = max(1, int(hint.width())) if hint is not None and hint.isValid() else int(self.widget.width())
        bh = max(1, int(hint.height())) if hint is not None and hint.isValid() else int(self.widget.height())
        mx = self.DEFAULT_MARGIN_X if margin_x is None else int(margin_x)
        my = self.DEFAULT_MARGIN_Y if margin_y is None else int(margin_y)
        x = max(rx + 8, rx + rw - bw - mx)
        y = ry + my
        target_geom = (x, y, bw, bh)
        if self._last_geometry == target_geom:
            try:
                cur = self.widget.geometry()
                if (cur.x(), cur.y(), cur.width(), cur.height()) == target_geom:
                    return
            except Exception:
                pass
        self._last_geometry = target_geom
        self.widget.setGeometry(x, y, bw, bh)

    def raise_top(self):
        if valid_widget(self.widget) and self.widget.isVisible():
            try:
                self.widget.raise_()
            except Exception:
                pass

    def show(self):
        if valid_widget(self.widget):
            self.widget.show()
            try:
                self.widget.raise_()
            except Exception:
                pass

    def hide(self):
        if valid_widget(self.widget):
            self.widget.hide()

    def is_visible(self):
        return bool(valid_widget(self.widget) and self.widget.isVisible())

    def destroy(self):
        if valid_widget(self.widget):
            try:
                self.widget.hide()
                self.widget.setParent(None)
                self.widget.deleteLater()
            except Exception:
                pass
        self.widget = None
