"""Manager-owned render and FBX export controls for the Viewer toolbar."""

from __future__ import absolute_import

import re
import time

try:
    from PySide6 import QtCore, QtWidgets
    from shiboken6 import isValid as _is_valid
except ImportError:
    from PySide2 import QtCore, QtWidgets
    from shiboken2 import isValid as _is_valid


FEATURE_ID = "animation.render_side_front"
EXPORT_FEATURE_ID = "scene.export_fbx"
ROW_ACCESSIBLE_NAME = "ButtonBarWithRightBar"
CONTAINER_OBJECT_NAME = "mobu_tools_manager_fast_render_container"
BUTTON_OBJECT_NAME = "mobu_tools_manager_fast_render"
BUTTON_TEXT = "Fast Render"
BUTTON_WIDTH = 78
BUTTON_GAP = 14
EXPORT_GAP = 25
EXPORT_BUTTON_OBJECT_NAME = "mobu_tools_manager_export_fbx"
EXPORT_SINGLE_BUTTON_OBJECT_NAME = "mobu_tools_manager_export_fbx_single"
EXPORT_SETTINGS_OBJECT_NAME = "mobu_tools_manager_export_fbx_settings"
EXPORT_SINGLE_BUTTON_TEXT = "Export Single"
EXPORT_SINGLE_BUTTON_WIDTH = 88
EXPORT_BUTTON_TEXT = "Export All"
EXPORT_BUTTON_WIDTH = 72
EXPORT_SETTINGS_WIDTH = 20
CONTAINER_WIDTH = (
    BUTTON_WIDTH
    + EXPORT_GAP
    + EXPORT_SINGLE_BUTTON_WIDTH
    + EXPORT_BUTTON_WIDTH
    + EXPORT_SETTINGS_WIDTH
)
RETRY_INTERVAL_MS = 500
REFRESH_DEBOUNCE_MS = 45
UNATTACHED_SCAN_COOLDOWN_S = 0.5
BUTTON_STYLE = (
    "QToolButton {"
    " background-color: #5c5c5c;"
    " border: 1px solid transparent;"
    " }"
    " QToolButton:hover {"
    " border-color: palette(highlight);"
    " }"
)
_SPACE = re.compile(r"\s+")


def _event_value(name):
    qevent = QtCore.QEvent
    scoped = getattr(qevent, "Type", qevent)
    value = getattr(qevent, name, None)
    if value is None:
        value = getattr(scoped, name, None)
    return value


def _qt_value(name, scoped_name):
    value = getattr(QtCore.Qt, name, None)
    if value is not None:
        return value
    scoped = getattr(QtCore.Qt, scoped_name, None)
    return getattr(scoped, name)


def _normalized(value):
    value = str(value or "").replace("&", "").strip().casefold()
    return _SPACE.sub(" ", value).strip(" :")


def _widget_values(widget):
    values = []
    for getter_name in (
        "currentText",
        "text",
        "accessibleName",
        "windowTitle",
        "toolTip",
        "objectName",
    ):
        try:
            value = str(getattr(widget, getter_name)() or "").strip()
        except Exception:
            value = ""
        if value and value not in values:
            values.append(value)
    return tuple(values)


def _has_exact_label(widget, label):
    expected = _normalized(label)
    return any(_normalized(value) == expected for value in _widget_values(widget))


def _valid(widget):
    if widget is None:
        return False
    try:
        return bool(_is_valid(widget))
    except Exception:
        try:
            widget.objectName()
            return True
        except Exception:
            return False


def _visible(widget):
    if not _valid(widget):
        return False
    try:
        return bool(widget.isVisible())
    except Exception:
        return False


def _widgets_below(widget):
    if not _valid(widget):
        return ()
    try:
        return tuple(widget.findChildren(QtWidgets.QWidget))
    except Exception:
        return ()


def _direct_widget_children(widget):
    if not _valid(widget):
        return ()
    try:
        return tuple(
            child
            for child in widget.children()
            if isinstance(child, QtWidgets.QWidget)
        )
    except Exception:
        return ()


def _first_labeled_widget(widgets, label):
    for widget in widgets:
        if _visible(widget) and _has_exact_label(widget, label):
            return widget
    return None


def _widget_relates_to_host(widget, host):
    if widget is None or host is None:
        return False
    if widget is host:
        return True
    current = widget
    for _ in range(16):
        if current is host:
            return True
        try:
            current = current.parentWidget()
        except Exception:
            current = None
        if current is None:
            break
    current = host
    for _ in range(6):
        try:
            current = current.parentWidget()
        except Exception:
            current = None
        if current is None:
            break
        if current is widget:
            return True
    return False


def _camera_aliases(camera_name):
    normalized = _normalized(camera_name)
    aliases = {normalized}
    producer_prefix = "producer "
    if normalized.startswith(producer_prefix):
        aliases.add(normalized[len(producer_prefix):])
    return aliases


def _camera_name_from_viewer(host, camera_names):
    aliases = {}
    for camera_name in camera_names:
        for alias in _camera_aliases(camera_name):
            aliases.setdefault(alias, camera_name)
    matches = []
    for widget in _widgets_below(host):
        if not _visible(widget):
            continue
        for priority, getter_name in enumerate(("currentText", "text", "accessibleName")):
            try:
                value = _normalized(getattr(widget, getter_name)())
            except Exception:
                continue
            camera_name = aliases.get(value)
            if camera_name:
                matches.append((priority, camera_name))
                break
    if not matches:
        return None
    matches.sort(key=lambda item: item[0])
    return matches[0][1]


class ViewerToolbarController(QtCore.QObject):
    """Own reload-safe render/export controls beside native Renderer."""

    HOST_LAYOUT_EVENTS = tuple(
        value
        for value in (
            _event_value("Show"),
            _event_value("Hide"),
            _event_value("Resize"),
            _event_value("ChildAdded"),
            _event_value("ChildRemoved"),
            _event_value("LayoutRequest"),
        )
        if value is not None
    )
    GLOBAL_STATE_EVENTS = tuple(
        value
        for value in (
            _event_value("FocusIn"),
            _event_value("WindowActivate"),
        )
        if value is not None
    )
    REFRESH_EVENTS = HOST_LAYOUT_EVENTS + GLOBAL_STATE_EVENTS

    def __init__(self, manager, ui_context):
        QtCore.QObject.__init__(self)
        self.manager = manager
        self.ui_context = ui_context
        self.container = None
        self.button = None
        self.export_single_button = None
        self.export_button = None
        self.export_settings_button = None
        self.viewer_host = None
        self.refresh_pending = False
        self.started = False
        self._last_positioned_layout = None
        self._last_enabled_state = None
        self._last_unattached_scan_at = 0.0
        self.retry_timer = QtCore.QTimer(self)
        self.retry_timer.setSingleShot(True)
        self.retry_timer.timeout.connect(self._refresh)
        self.refresh_timer = QtCore.QTimer(self)
        self.refresh_timer.setSingleShot(True)
        self.refresh_timer.timeout.connect(self._refresh)

    def start(self):
        if self.started:
            return self
        self.started = True
        self._last_unattached_scan_at = 0.0
        self.ui_context.add_event_observer(self._on_ui_event)
        self._schedule_refresh(immediate=True)
        return self

    def stop(self):
        if not self.started:
            return
        self.started = False
        self.refresh_pending = False
        self._last_positioned_layout = None
        self._last_enabled_state = None
        self._last_unattached_scan_at = 0.0
        self.retry_timer.stop()
        self.refresh_timer.stop()
        self.ui_context.remove_event_observer(self._on_ui_event)
        self._detach_controls()
        self.viewer_host = None

    def refresh(self):
        self._schedule_refresh(immediate=True)

    def _schedule_refresh(self, immediate=False):
        if not self.started:
            return
        if immediate:
            if self.refresh_pending:
                self.refresh_timer.stop()
            self.refresh_pending = True
            QtCore.QTimer.singleShot(0, self._refresh)
            return
        if self.refresh_pending:
            return
        self.refresh_pending = True
        self.refresh_timer.start(REFRESH_DEBOUNCE_MS)

    def _schedule_retry(self):
        if not self.started or self.retry_timer.isActive():
            return
        self.retry_timer.start(RETRY_INTERVAL_MS)

    def _is_own_widget(self, widget):
        return widget is not None and widget in (
            self.container,
            self.button,
            self.export_single_button,
            self.export_button,
            self.export_settings_button,
        )

    def _known_viewer_host(self):
        if _valid(self.container):
            try:
                host = self.container.parentWidget()
            except Exception:
                host = None
            if _valid(host):
                self.viewer_host = host
                return host
        if _valid(self.viewer_host):
            return self.viewer_host
        self.viewer_host = None
        return None

    def _on_ui_event(self, watched, event):
        if self._is_own_widget(watched):
            return False
        try:
            event_type = event.type()
        except Exception:
            return False
        if event_type in self.HOST_LAYOUT_EVENTS:
            host = self._known_viewer_host()
            if _valid(self.container) and host is not None:
                if not _widget_relates_to_host(watched, host):
                    return False
            elif (
                time.monotonic() - self._last_unattached_scan_at
                < UNATTACHED_SCAN_COOLDOWN_S
            ):
                return False
            self._schedule_refresh()
        elif event_type in self.GLOBAL_STATE_EVENTS:
            if (
                not _valid(self.container)
                and (
                    time.monotonic() - self._last_unattached_scan_at
                    < UNATTACHED_SCAN_COOLDOWN_S
                )
            ):
                return False
            self._schedule_refresh()
        return False

    def _extract_toolbar_snapshot(self, row):
        if not _visible(row):
            return None
        if not _has_exact_label(row, ROW_ACCESSIBLE_NAME):
            return None
        children = _direct_widget_children(row)
        view_control = _first_labeled_widget(children, "View")
        display_control = _first_labeled_widget(children, "Display")
        renderer_control = _first_labeled_widget(children, "Renderer")
        if (
            view_control is None
            or display_control is None
            or renderer_control is None
        ):
            return None
        try:
            host = row.parentWidget()
            if not _valid(host):
                return None
            row_geometry = row.geometry()
            renderer_geometry = renderer_control.geometry()
            toolbar_snapshot = {
                "x": int(row_geometry.x()),
                "y": int(row_geometry.y()) + int(renderer_geometry.y()),
                "renderer_right": int(renderer_geometry.right()) + 1,
                "renderer_height": int(renderer_geometry.height()),
                "host_width": int(host.width()),
            }
            current_host = None
            if _valid(self.container):
                try:
                    current_host = self.container.parentWidget()
                except RuntimeError:
                    current_host = None
            if not _valid(self.container) or current_host is not host:
                self._attach_controls(
                    host,
                    toolbar_snapshot["renderer_height"],
                )
            self.viewer_host = host
            return toolbar_snapshot
        except RuntimeError:
            self._detach_controls()
            return None

    def _find_toolbar_within_host(self, host):
        if not _visible(host):
            return None
        direct_children = _direct_widget_children(host)
        for child in direct_children:
            snapshot = self._extract_toolbar_snapshot(child)
            if snapshot is not None:
                return snapshot
        for candidate in (host,) + _widgets_below(host):
            if candidate in direct_children:
                continue
            snapshot = self._extract_toolbar_snapshot(candidate)
            if snapshot is not None:
                return snapshot
        return None

    def _find_viewer_toolbar(self):
        known_host = self._known_viewer_host()
        if known_host is not None:
            snapshot = self._find_toolbar_within_host(known_host)
            if snapshot is not None:
                return snapshot

        app = self.ui_context.app
        if app is None:
            return None
        try:
            top_levels = tuple(app.topLevelWidgets())
        except Exception:
            return None
        for top_level in top_levels:
            if not _visible(top_level):
                continue
            for row in (top_level,) + _widgets_below(top_level):
                snapshot = self._extract_toolbar_snapshot(row)
                if snapshot is not None:
                    return snapshot
        return None

    def _current_viewer_host(self):
        # Reacquire the stable Viewer pane from our owned child. MotionBuilder
        # may replace the native toolbar and invalidate its Python wrapper.
        if _valid(self.container):
            try:
                host = self.container.parentWidget()
            except Exception:
                host = None
            if _valid(host):
                self.viewer_host = host
                return host
        if _valid(self.viewer_host):
            return self.viewer_host
        self.viewer_host = None
        self._find_viewer_toolbar()
        if _valid(self.container):
            try:
                host = self.container.parentWidget()
            except Exception:
                host = None
            if _valid(host):
                self.viewer_host = host
                return host
        return self.viewer_host if _valid(self.viewer_host) else None

    def _detach_controls(self):
        container = self.container
        self.container = None
        self.button = None
        self.export_single_button = None
        self.export_button = None
        self.export_settings_button = None
        self._last_positioned_layout = None
        self._last_enabled_state = None
        if not _valid(container):
            return
        try:
            container.hide()
            container.setParent(None)
            container.deleteLater()
        except Exception:
            pass

    def _attach_controls(self, host, height):
        self._detach_controls()
        control_height = max(20, int(height))
        container = QtWidgets.QWidget(host)
        container.setObjectName(CONTAINER_OBJECT_NAME)
        container.setAccessibleName("Managed Fast Render and FBX Export commands")
        container.setFixedSize(CONTAINER_WIDTH, control_height)
        layout = QtWidgets.QHBoxLayout(container)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)

        button = QtWidgets.QToolButton(container)
        button.setObjectName(BUTTON_OBJECT_NAME)
        button.setAccessibleName(BUTTON_TEXT)
        button.setText(BUTTON_TEXT)
        button.setAutoRaise(True)
        button.setFocusPolicy(_qt_value("NoFocus", "FocusPolicy"))
        button.setFixedSize(BUTTON_WIDTH, control_height)
        button.setStyleSheet(BUTTON_STYLE)
        button.setToolTip(
            "Render the current take from the active Viewer camera to "
            "<take>_<camera>.mov using QuickTime Animation."
        )
        button.clicked.connect(self._run_fast_render)
        layout.addWidget(button)

        layout.addSpacing(EXPORT_GAP)

        export_single_button = QtWidgets.QToolButton(container)
        export_single_button.setObjectName(EXPORT_SINGLE_BUTTON_OBJECT_NAME)
        export_single_button.setAccessibleName(EXPORT_SINGLE_BUTTON_TEXT)
        export_single_button.setText(EXPORT_SINGLE_BUTTON_TEXT)
        export_single_button.setAutoRaise(True)
        export_single_button.setFocusPolicy(_qt_value("NoFocus", "FocusPolicy"))
        export_single_button.setFixedSize(
            EXPORT_SINGLE_BUTTON_WIDTH, control_height
        )
        export_single_button.setStyleSheet(BUTTON_STYLE)
        export_single_button.setToolTip(
            "Export only the current take for the configured hierarchy "
            "objects as <take>.fbx in the saved export folder."
        )
        export_single_button.clicked.connect(self._run_export_single)
        layout.addWidget(export_single_button)

        export_button = QtWidgets.QToolButton(container)
        export_button.setObjectName(EXPORT_BUTTON_OBJECT_NAME)
        export_button.setAccessibleName(EXPORT_BUTTON_TEXT)
        export_button.setText(EXPORT_BUTTON_TEXT)
        export_button.setAutoRaise(True)
        export_button.setFocusPolicy(_qt_value("NoFocus", "FocusPolicy"))
        export_button.setFixedSize(EXPORT_BUTTON_WIDTH, control_height)
        export_button.setStyleSheet(BUTTON_STYLE)
        export_button.setToolTip(
            "Export all takes for the configured hierarchy objects to FBX."
        )
        export_button.clicked.connect(self._run_export)
        layout.addWidget(export_button)

        settings_button = QtWidgets.QToolButton(container)
        settings_button.setObjectName(EXPORT_SETTINGS_OBJECT_NAME)
        settings_button.setAccessibleName("Export Settings")
        settings_button.setAutoRaise(True)
        settings_button.setFocusPolicy(_qt_value("NoFocus", "FocusPolicy"))
        settings_button.setArrowType(_qt_value("DownArrow", "ArrowType"))
        settings_button.setFixedSize(EXPORT_SETTINGS_WIDTH, control_height)
        settings_button.setStyleSheet(BUTTON_STYLE)
        settings_button.setToolTip("Open FBX Export Settings")
        settings_button.clicked.connect(self._open_export_settings)
        layout.addWidget(settings_button)

        self.container = container
        self.button = button
        self.export_single_button = export_single_button
        self.export_button = export_button
        self.export_settings_button = settings_button

    def _position_controls(self, toolbar_snapshot):
        if not _valid(self.container):
            return
        try:
            x_position = (
                int(toolbar_snapshot["x"])
                + int(toolbar_snapshot["renderer_right"])
                + BUTTON_GAP
            )
            maximum_x = max(
                0,
                int(toolbar_snapshot["host_width"])
                - int(self.container.width())
                - 2,
            )
            target_x = min(x_position, maximum_x)
            target_y = int(toolbar_snapshot["y"])
            layout_key = (target_x, target_y)
            if self._last_positioned_layout != layout_key:
                self.container.move(target_x, target_y)
                self.container.raise_()
                self._last_positioned_layout = layout_key
        except Exception:
            pass

    def _refresh(self):
        self.refresh_pending = False
        if not self.started:
            return
        toolbar_snapshot = self._find_viewer_toolbar()
        if toolbar_snapshot is None:
            self._last_unattached_scan_at = time.monotonic()
            self.viewer_host = None
            self._detach_controls()
            self._schedule_retry()
            return
        self.retry_timer.stop()
        self._position_controls(toolbar_snapshot)
        if (
            not _valid(self.container)
            or not _valid(self.button)
            or not _valid(self.export_single_button)
            or not _valid(self.export_button)
            or not _valid(self.export_settings_button)
        ):
            self._schedule_retry()
            return
        try:
            fast_enabled = bool(self.manager.is_enabled(FEATURE_ID))
            export_enabled = bool(self.manager.is_enabled(EXPORT_FEATURE_ID))
            enabled_state = (fast_enabled, export_enabled)
            if self._last_enabled_state != enabled_state:
                self.button.setEnabled(fast_enabled)
                self.export_single_button.setEnabled(export_enabled)
                self.export_button.setEnabled(export_enabled)
                self.export_settings_button.setEnabled(export_enabled)
                self._last_enabled_state = enabled_state
            if not _visible(self.container):
                self.container.show()
                self.container.raise_()
        except RuntimeError:
            self._detach_controls()
            self._schedule_retry()

    def _scene_camera_names(self):
        names = []
        try:
            cameras = self.manager.runtime.scene.Cameras
        except Exception:
            cameras = ()
        for camera in cameras:
            try:
                name = str(camera.Name or "").strip()
            except Exception:
                name = ""
            if name and name not in names:
                names.append(name)
        return tuple(names)

    def _switcher_camera_name(self):
        try:
            renderer = self.manager.runtime.scene.Renderer
            if not bool(renderer.IsCameraSwitcherInPane(0)):
                return None
            camera = self.manager._sdk().FBCameraSwitcher().CurrentCamera
            return str(camera.Name or "").strip() if camera is not None else None
        except Exception:
            return None

    def _active_camera_name(self):
        camera_name = _camera_name_from_viewer(
            self._current_viewer_host(),
            self._scene_camera_names(),
        )
        return camera_name or self._switcher_camera_name()

    def _run_fast_render(self):
        camera_name = self._active_camera_name()
        invocation = {"camera_name": camera_name} if camera_name else {}
        try:
            self.button.setEnabled(False)
        except Exception:
            pass
        try:
            self.manager.dispatch(
                FEATURE_ID,
                invocation=invocation,
            )
        finally:
            self._last_enabled_state = None
            self._schedule_refresh(immediate=True)

    def _dispatch_export(self, button, invocation=None):
        try:
            button.setEnabled(False)
        except Exception:
            pass
        try:
            if invocation is None:
                self.manager.dispatch(EXPORT_FEATURE_ID)
            else:
                self.manager.dispatch(
                    EXPORT_FEATURE_ID,
                    invocation=invocation,
                )
        finally:
            self._last_enabled_state = None
            self._schedule_refresh(immediate=True)

    def _run_export_single(self):
        self._dispatch_export(
            self.export_single_button,
            invocation={"single_take": True},
        )

    def _run_export(self):
        self._dispatch_export(self.export_button)

    def _open_export_settings(self):
        self.manager.dispatch(
            EXPORT_FEATURE_ID,
            invocation={"show_settings": True},
        )
        self._schedule_refresh(immediate=True)
