"""Manager-owned settings menu button for MotionBuilder's native FCurves UI."""

from __future__ import absolute_import

import time

try:
    from PySide6 import QtCore, QtWidgets
    from shiboken6 import isValid as _is_valid
except ImportError:
    from PySide2 import QtCore, QtWidgets
    from shiboken2 import isValid as _is_valid

from .settings import DEFAULTS


CONTAINER_OBJECT_NAME = "mobu_tools_manager_fcurves_toolbar_container"
SETTINGS_BUTTON_OBJECT_NAME = "mobu_tools_manager_fcurves_settings"
SETTINGS_MENU_OBJECT_NAME = "mobu_tools_manager_fcurves_settings_menu"
FEATHER_FEATURE_ID = "fcurves.feather_neighbors"
BRUSH_FEATURE_ID = "fcurves.smooth_brush"
GRAB_BRUSH_FEATURE_ID = "fcurves.grab_brush"
WARP_FEATURE_ID = "fcurves.warp_curve"
CONTACT_LOCK_FEATURE_ID = "fcurves.contact_lock"
KNEE_POP_FEATURE_ID = "fcurves.knee_pop_soften"
LIMB_POP_SCULPT_FEATURE_ID = "fcurves.limb_pop_sculpt"

HOST_ACCESSIBLE_NAME = "FCurvePropertyView"
ROW_ACCESSIBLE_NAME = "TopPanel"
REQUIRED_ROW_CONTROLS = frozenset(
    (
        "previouskey",
        "key",
        "nextkey",
        "frameall",
        "autotangent",
        "unifytangent",
    )
)
RETRY_INTERVAL_MS = 500
REFRESH_DEBOUNCE_MS = 45
UNATTACHED_SCAN_COOLDOWN_S = 0.5
CONTAINER_WIDTH = 26
BUTTON_STYLE = (
    "QToolButton {"
    " background-color: #5c5c5c;"
    " border: 1px solid #3a3a3a;"
    " border-radius: 2px;"
    " color: #e8e8e8;"
    " font-weight: bold;"
    " padding: 0px 2px;"
    " }"
    " QToolButton:hover {"
    " border-color: palette(highlight);"
    " background-color: #6a6a6a;"
    " }"
    " QToolButton:pressed {"
    " background-color: #484848;"
    " }"
    " QToolButton::menu-indicator {"
    " image: none;"
    " width: 0px;"
    " }"
)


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


def _accessible_name(widget):
    try:
        return str(widget.accessibleName() or "").strip()
    except Exception:
        return ""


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


def _widgets_below(widget):
    if not _valid(widget):
        return ()
    try:
        return tuple(widget.findChildren(QtWidgets.QWidget))
    except Exception:
        return ()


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


class FCurvesToolbarController(QtCore.QObject):
    """Own the extensible '...' FCurves settings button on FCurvePropertyView."""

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
        self.settings_button = None
        self.settings_menu = None
        self.fcurve_host = None
        self.refresh_pending = False
        self.started = False
        self._syncing_ui = False
        self._last_positioned_layout = None
        self._last_unattached_scan_at = 0.0

        self.feather_mode_combo = None
        self.feather_tangents_check = None
        self.brush_lock_check = None
        self.brush_radius_input = None
        self.brush_strength_input = None
        self.brush_mode_combo = None
        self.brush_camera_sync_combo = None
        self.grab_brush_lock_check = None
        self.grab_brush_radius_input = None
        self.grab_brush_strength_input = None
        self.grab_brush_falloff_combo = None
        self.grab_brush_mode_combo = None
        self.grab_brush_auto_tangents_check = None
        self.warp_interp_combo = None
        self.warp_commit_combo = None
        self.warp_seed_combo = None
        self.warp_max_nodes_input = None
        self.warp_ghost_check = None
        self.contact_y_target_combo = None
        self.contact_floor_y_input = None
        self.contact_xz_target_combo = None
        self.contact_detection_combo = None
        self.contact_min_frames_input = None
        self.contact_feather_input = None
        self.contact_rot_check = None
        self.knee_pop_mode_combo = None
        self.knee_pop_margin_input = None
        self.knee_pop_snap_input = None
        self.knee_pop_feather_input = None
        self.limb_sculpt_target_combo = None
        self.limb_sculpt_core_input = None
        self.limb_sculpt_falloff_input = None
        self.limb_sculpt_sparse_combo = None
        self.limb_sculpt_hips_vert_check = None
        self.falloff_radius_input = None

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
        self._last_unattached_scan_at = 0.0
        self.retry_timer.stop()
        self.refresh_timer.stop()
        self.ui_context.remove_event_observer(self._on_ui_event)
        self._detach_controls()
        self.fcurve_host = None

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
            self.settings_button,
            self.settings_menu,
        )

    def _known_fcurve_host(self):
        if _valid(self.container):
            try:
                host = self.container.parentWidget()
            except Exception:
                host = None
            if _valid(host):
                self.fcurve_host = host
                return host
        if _valid(self.fcurve_host):
            return self.fcurve_host
        self.fcurve_host = None
        return None

    def _on_ui_event(self, watched, event):
        if self._is_own_widget(watched):
            return False
        try:
            event_type = event.type()
        except Exception:
            return False
        if event_type in self.HOST_LAYOUT_EVENTS:
            host = self._known_fcurve_host()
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
        if _accessible_name(row).lower() != ROW_ACCESSIBLE_NAME.lower():
            return None
        children = _direct_widget_children(row)
        names = set(_accessible_name(child).lower() for child in children)
        if not REQUIRED_ROW_CONTROLS.issubset(names):
            return None
        try:
            host = row.parentWidget()
            if not _valid(host):
                return None
            if _accessible_name(host).lower() != HOST_ACCESSIBLE_NAME.lower():
                return None
            row_geo = row.geometry()
            native_right = 0
            for child in children:
                if not _visible(child):
                    continue
                child_geo = child.geometry()
                if child_geo.height() > row_geo.height() + 4:
                    continue
                native_right = max(
                    native_right,
                    int(child_geo.right()) + 1,
                )
            snapshot = {
                "x": int(row_geo.x()),
                "y": int(row_geo.y()),
                "width": int(row_geo.width()),
                "height": int(row_geo.height()),
                "native_right": native_right,
                "host_width": int(host.width()),
            }
            current_host = None
            if _valid(self.container):
                try:
                    current_host = self.container.parentWidget()
                except RuntimeError:
                    current_host = None
            if not _valid(self.container) or current_host is not host:
                self._attach_controls(host, snapshot["height"])
            self.fcurve_host = host
            return snapshot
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

    def _find_fcurves_toolbar(self):
        known_host = self._known_fcurve_host()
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

    def _detach_controls(self):
        container = self.container
        self.container = None
        self.settings_button = None
        self.settings_menu = None
        self.feather_mode_combo = None
        self.feather_tangents_check = None
        self.brush_lock_check = None
        self.brush_radius_input = None
        self.brush_strength_input = None
        self.brush_mode_combo = None
        self.brush_camera_sync_combo = None
        self.grab_brush_lock_check = None
        self.grab_brush_radius_input = None
        self.grab_brush_strength_input = None
        self.grab_brush_falloff_combo = None
        self.grab_brush_mode_combo = None
        self.grab_brush_auto_tangents_check = None
        self.warp_interp_combo = None
        self.warp_commit_combo = None
        self.warp_seed_combo = None
        self.warp_max_nodes_input = None
        self.warp_ghost_check = None
        self.contact_y_target_combo = None
        self.contact_floor_y_input = None
        self.contact_xz_target_combo = None
        self.contact_detection_combo = None
        self.contact_min_frames_input = None
        self.contact_feather_input = None
        self.contact_rot_check = None
        self.knee_pop_mode_combo = None
        self.knee_pop_margin_input = None
        self.knee_pop_snap_input = None
        self.knee_pop_feather_input = None
        self.limb_sculpt_target_combo = None
        self.limb_sculpt_core_input = None
        self.limb_sculpt_falloff_input = None
        self.limb_sculpt_sparse_combo = None
        self.limb_sculpt_hips_vert_check = None
        self.falloff_radius_input = None
        self._last_positioned_layout = None
        if not _valid(container):
            return
        try:
            container.hide()
            container.setParent(None)
            container.deleteLater()
        except Exception:
            pass

    def _attach_controls(self, host, row_height):
        self._detach_controls()
        height = max(18, min(22, int(row_height)))
        container = QtWidgets.QWidget(host)
        container.setObjectName(CONTAINER_OBJECT_NAME)
        container.setAccessibleName("Managed FCurves tools settings")
        container.setFixedSize(CONTAINER_WIDTH, height)

        layout = QtWidgets.QHBoxLayout(container)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)

        button = QtWidgets.QToolButton(container)
        button.setObjectName(SETTINGS_BUTTON_OBJECT_NAME)
        button.setAccessibleName("FCurves Tools Settings")
        button.setText("...")
        button.setFixedSize(CONTAINER_WIDTH, height)
        button.setStyleSheet(BUTTON_STYLE)
        button.setFocusPolicy(_qt_value("NoFocus", "FocusPolicy"))
        button.setToolTip(
            "FCurves Tools Settings (Feather window, Smooth Brush Lock Selected, etc.)"
        )

        menu = self._build_settings_menu(button)
        button.setMenu(menu)
        popup_mode = getattr(
            getattr(
                QtWidgets.QToolButton,
                "ToolButtonPopupMode",
                QtWidgets.QToolButton,
            ),
            "InstantPopup",
        )
        button.setPopupMode(popup_mode)
        layout.addWidget(button)

        self.container = container
        self.settings_button = button
        self.settings_menu = menu
        self._sync_inputs_from_settings()

    def _build_settings_menu(self, parent_button):
        menu = QtWidgets.QMenu(parent_button)
        menu.setObjectName(SETTINGS_MENU_OBJECT_NAME)
        panel = QtWidgets.QWidget(menu)
        panel.setMinimumWidth(285)
        root_layout = QtWidgets.QVBoxLayout(panel)
        root_layout.setContentsMargins(10, 8, 10, 8)
        root_layout.setSpacing(8)

        header = QtWidgets.QLabel("FCurves Tools Settings", panel)
        header.setStyleSheet("font-weight: bold;")
        root_layout.addWidget(header)

        # --- Transform Falloff (G / R / S) Section ---
        falloff_group = QtWidgets.QGroupBox("Transform Falloff (G / R / S)", panel)
        falloff_form = QtWidgets.QFormLayout(falloff_group)
        falloff_form.setContentsMargins(8, 10, 8, 8)
        falloff_form.setSpacing(6)

        falloff_spin = QtWidgets.QDoubleSpinBox(falloff_group)
        falloff_spin.setRange(0.0, 10000.0)
        falloff_spin.setSingleStep(1.0)
        falloff_spin.setDecimals(2)
        falloff_spin.setSuffix(" f")
        falloff_spin.setToolTip(
            "Proportional time falloff radius in frames for FCurve G / R / S "
            "(0 = Off). Scroll Mouse Wheel while transforming to adjust."
        )
        falloff_spin.valueChanged.connect(self._commit_settings)
        falloff_form.addRow("Falloff Radius:", falloff_spin)
        root_layout.addWidget(falloff_group)

        # --- Feather Neighbors Section ---
        feather_group = QtWidgets.QGroupBox("Feather Neighbors", panel)
        feather_form = QtWidgets.QFormLayout(feather_group)
        feather_form.setContentsMargins(8, 10, 8, 8)
        feather_form.setSpacing(6)

        range_hint = QtWidgets.QLabel(
            "Mouse Wheel (1f / Ctrl: 5f)",
            feather_group,
        )
        range_hint.setToolTip(
            "Scroll Mouse Wheel while Feather Neighbors is active to resize "
            "the left/right smoothing range dynamically."
        )
        feather_form.addRow("Range:", range_hint)

        mode_combo = QtWidgets.QComboBox(feather_group)
        mode_combo.addItem("Bridge Ease", "bridge")
        mode_combo.addItem("Taubin Relax", "relax")
        mode_combo.currentIndexChanged.connect(self._commit_settings)
        feather_form.addRow("Mode:", mode_combo)

        tangents_check = QtWidgets.QCheckBox(
            "Auto-smooth neighbor tangents",
            feather_group,
        )
        tangents_check.toggled.connect(self._commit_settings)
        feather_form.addRow(tangents_check)

        run_feather_btn = QtWidgets.QPushButton("Run Feather Neighbors", feather_group)
        run_feather_btn.setFocusPolicy(_qt_value("NoFocus", "FocusPolicy"))
        run_feather_btn.clicked.connect(self._run_feather)
        feather_form.addRow(run_feather_btn)

        root_layout.addWidget(feather_group)

        # --- Brushes Row (Smooth Brush + Grab Brush side-by-side) ---
        brushes_row = QtWidgets.QWidget(panel)
        brushes_row_layout = QtWidgets.QHBoxLayout(brushes_row)
        brushes_row_layout.setContentsMargins(0, 0, 0, 0)
        brushes_row_layout.setSpacing(6)

        brush_group = QtWidgets.QGroupBox("Smooth Brush", brushes_row)
        brush_form = QtWidgets.QFormLayout(brush_group)
        brush_form.setContentsMargins(8, 10, 8, 8)
        brush_form.setSpacing(6)

        lock_check = QtWidgets.QCheckBox(
            "Lock Selected Keys",
            brush_group,
        )
        lock_check.setToolTip(
            "When enabled, selected keys act as anchors and are never moved by the brush."
        )
        lock_check.toggled.connect(self._commit_settings)
        brush_form.addRow(lock_check)

        radius_spin = QtWidgets.QSpinBox(brush_group)
        radius_spin.setRange(10, 250)
        radius_spin.setSingleStep(5)
        radius_spin.setSuffix(" px")
        radius_spin.valueChanged.connect(self._commit_settings)
        brush_form.addRow("Radius:", radius_spin)

        strength_spin = QtWidgets.QDoubleSpinBox(brush_group)
        strength_spin.setRange(0.05, 1.0)
        strength_spin.setSingleStep(0.05)
        strength_spin.setDecimals(2)
        strength_spin.valueChanged.connect(self._commit_settings)
        brush_form.addRow("Strength:", strength_spin)

        brush_mode_combo = QtWidgets.QComboBox(brush_group)
        brush_mode_combo.addItem("2D Circle", "2d")
        brush_mode_combo.addItem("1D Time Band", "1d_time")
        brush_mode_combo.currentIndexChanged.connect(self._commit_settings)
        brush_form.addRow("Reach:", brush_mode_combo)

        brush_sync_combo = QtWidgets.QComboBox(brush_group)
        brush_sync_combo.addItem("Auto-Snap on Desync", "auto")
        brush_sync_combo.addItem("Always Frame on Enter", "always_frame")
        brush_sync_combo.addItem("Off", "off")
        brush_sync_combo.setToolTip(
            "Enforce FCurve camera alignment on entering Smooth or Grab Brush "
            "(press C inside either brush to snap/resync manually)."
        )
        brush_sync_combo.currentIndexChanged.connect(self._commit_settings)
        brush_form.addRow("Camera Sync:", brush_sync_combo)

        run_brush_btn = QtWidgets.QPushButton("Toggle Smooth Brush", brush_group)
        run_brush_btn.setFocusPolicy(_qt_value("NoFocus", "FocusPolicy"))
        run_brush_btn.clicked.connect(self._run_brush)
        brush_form.addRow(run_brush_btn)

        brushes_row_layout.addWidget(brush_group)

        grab_group = QtWidgets.QGroupBox("Grab Brush", brushes_row)
        grab_form = QtWidgets.QFormLayout(grab_group)
        grab_form.setContentsMargins(8, 10, 8, 8)
        grab_form.setSpacing(6)

        grab_lock_check = QtWidgets.QCheckBox(
            "Lock Selected Keys",
            grab_group,
        )
        grab_lock_check.setToolTip(
            "When enabled, selected keys act as anchors and are never moved by the Grab Brush."
        )
        grab_lock_check.toggled.connect(self._commit_settings)
        grab_form.addRow(grab_lock_check)

        grab_radius_spin = QtWidgets.QSpinBox(grab_group)
        grab_radius_spin.setRange(10, 400)
        grab_radius_spin.setSingleStep(5)
        grab_radius_spin.setSuffix(" px")
        grab_radius_spin.valueChanged.connect(self._commit_settings)
        grab_form.addRow("Radius:", grab_radius_spin)

        grab_strength_spin = QtWidgets.QDoubleSpinBox(grab_group)
        grab_strength_spin.setRange(0.05, 1.0)
        grab_strength_spin.setSingleStep(0.05)
        grab_strength_spin.setDecimals(2)
        grab_strength_spin.valueChanged.connect(self._commit_settings)
        grab_form.addRow("Strength:", grab_strength_spin)

        grab_falloff_combo = QtWidgets.QComboBox(grab_group)
        grab_falloff_combo.addItem("Smooth", "smooth")
        grab_falloff_combo.addItem("Sphere", "sphere")
        grab_falloff_combo.addItem("Linear", "linear")
        grab_falloff_combo.addItem("Sharp", "sharp")
        grab_falloff_combo.currentIndexChanged.connect(self._commit_settings)
        grab_form.addRow("Falloff:", grab_falloff_combo)

        grab_mode_combo = QtWidgets.QComboBox(grab_group)
        grab_mode_combo.addItem("2D Circle", "2d")
        grab_mode_combo.addItem("1D Time Band", "1d_time")
        grab_mode_combo.currentIndexChanged.connect(self._commit_settings)
        grab_form.addRow("Reach:", grab_mode_combo)

        grab_auto_tangents_check = QtWidgets.QCheckBox(
            "Auto-smooth tangents",
            grab_group,
        )
        grab_auto_tangents_check.toggled.connect(self._commit_settings)
        grab_form.addRow(grab_auto_tangents_check)

        run_grab_btn = QtWidgets.QPushButton("Toggle Grab Brush", grab_group)
        run_grab_btn.setFocusPolicy(_qt_value("NoFocus", "FocusPolicy"))
        run_grab_btn.clicked.connect(self._run_grab_brush)
        grab_form.addRow(run_grab_btn)

        brushes_row_layout.addWidget(grab_group)
        root_layout.addWidget(brushes_row)

        # --- Virtual Warp Curve Section ---
        warp_group = QtWidgets.QGroupBox("Virtual Warp Curve (Shift+W)", panel)
        warp_form = QtWidgets.QFormLayout(warp_group)
        warp_form.setContentsMargins(8, 10, 8, 8)
        warp_form.setSpacing(6)

        warp_interp_combo = QtWidgets.QComboBox(warp_group)
        warp_interp_combo.addItem("PCHIP (No Overshoot)", "pchip")
        warp_interp_combo.addItem("Catmull-Rom (Arc)", "catmull_rom")
        warp_interp_combo.addItem("Linear", "linear")
        warp_interp_combo.currentIndexChanged.connect(self._commit_settings)
        warp_form.addRow("Spline:", warp_interp_combo)

        warp_seed_combo = QtWidgets.QComboBox(warp_group)
        warp_seed_combo.addItem("Auto Extrema", "extrema")
        warp_seed_combo.addItem("Uniform", "uniform")
        warp_seed_combo.currentIndexChanged.connect(self._commit_settings)
        warp_form.addRow("Initial Pts:", warp_seed_combo)

        warp_max_nodes_spin = QtWidgets.QSpinBox(warp_group)
        warp_max_nodes_spin.setRange(2, 25)
        warp_max_nodes_spin.setSingleStep(1)
        warp_max_nodes_spin.valueChanged.connect(self._commit_settings)
        warp_form.addRow("Max Points:", warp_max_nodes_spin)

        warp_commit_combo = QtWidgets.QComboBox(warp_group)
        warp_commit_combo.addItem("Direct (Single Undo)", "direct")
        warp_commit_combo.addItem("Additive Layer", "additive_layer")
        warp_commit_combo.currentIndexChanged.connect(self._commit_settings)
        warp_form.addRow("Commit:", warp_commit_combo)

        warp_ghost_check = QtWidgets.QCheckBox(
            "Show Original Ghost Curve",
            warp_group,
        )
        warp_ghost_check.toggled.connect(self._commit_settings)
        warp_form.addRow(warp_ghost_check)

        run_warp_btn = QtWidgets.QPushButton(
            "Toggle Virtual Warp Curve",
            warp_group,
        )
        run_warp_btn.setFocusPolicy(_qt_value("NoFocus", "FocusPolicy"))
        run_warp_btn.clicked.connect(self._run_warp)
        warp_form.addRow(run_warp_btn)

        root_layout.addWidget(warp_group)

        # --- Stabilize Contacts (Foot Lock) Section ---
        contact_group = QtWidgets.QGroupBox("Stabilize Contacts (Foot Lock)", panel)
        contact_form = QtWidgets.QFormLayout(contact_group)
        contact_form.setContentsMargins(8, 10, 8, 8)
        contact_form.setSpacing(5)

        contact_y_combo = QtWidgets.QComboBox(contact_group)
        contact_y_combo.addItem("Global Floor (World Y)", "floor_zero")
        contact_y_combo.addItem("Zone Min Y", "zone_min")
        contact_y_combo.addItem("Zone Median", "zone_median")
        contact_y_combo.addItem("Contact Entry (First)", "first_key")
        contact_y_combo.currentIndexChanged.connect(self._commit_settings)
        contact_form.addRow("Y Target:", contact_y_combo)

        contact_floor_spin = QtWidgets.QDoubleSpinBox(contact_group)
        contact_floor_spin.setRange(-10000.0, 10000.0)
        contact_floor_spin.setSingleStep(1.0)
        contact_floor_spin.setDecimals(2)
        contact_floor_spin.setToolTip(
            "Global (World-space) Y height used as the floor contact level "
            "across all bones and effectors (feet, toes, etc.)."
        )
        contact_floor_spin.valueChanged.connect(self._commit_settings)
        contact_form.addRow("Global Floor Y:", contact_floor_spin)

        contact_xz_combo = QtWidgets.QComboBox(contact_group)
        contact_xz_combo.addItem("Zone Median", "zone_median")
        contact_xz_combo.addItem("Zone Mean", "zone_mean")
        contact_xz_combo.addItem("Contact Entry (First)", "first_key")
        contact_xz_combo.currentIndexChanged.connect(self._commit_settings)
        contact_form.addRow("X/Z Target:", contact_xz_combo)

        contact_detect_combo = QtWidgets.QComboBox(contact_group)
        contact_detect_combo.addItem("Auto (Active Axes)", "auto")
        contact_detect_combo.addItem("3D Contact Always", "3d")
        contact_detect_combo.addItem("Per-Axis Independent", "per_axis")
        contact_detect_combo.currentIndexChanged.connect(self._commit_settings)
        contact_form.addRow("Detection:", contact_detect_combo)

        contact_min_spin = QtWidgets.QSpinBox(contact_group)
        contact_min_spin.setRange(2, 60)
        contact_min_spin.setSingleStep(1)
        contact_min_spin.setSuffix(" f")
        contact_min_spin.valueChanged.connect(self._commit_settings)
        contact_form.addRow("Min Frames:", contact_min_spin)

        contact_feather_spin = QtWidgets.QSpinBox(contact_group)
        contact_feather_spin.setRange(0, 20)
        contact_feather_spin.setSingleStep(1)
        contact_feather_spin.setSuffix(" f")
        contact_feather_spin.valueChanged.connect(self._commit_settings)
        contact_form.addRow("Edge Blend:", contact_feather_spin)

        contact_rot_check = QtWidgets.QCheckBox(
            "Include Rotation (R toggle)",
            contact_group,
        )
        contact_rot_check.toggled.connect(self._commit_settings)
        contact_form.addRow(contact_rot_check)

        run_contact_btn = QtWidgets.QPushButton(
            "Run Stabilize Contacts",
            contact_group,
        )
        run_contact_btn.setFocusPolicy(_qt_value("NoFocus", "FocusPolicy"))
        run_contact_btn.clicked.connect(self._run_contact_lock)
        contact_form.addRow(run_contact_btn)

        root_layout.addWidget(contact_group)

        # --- Soften Knee Pops Section ---
        knee_group = QtWidgets.QGroupBox("Soften Knee Pops", panel)
        knee_form = QtWidgets.QFormLayout(knee_group)
        knee_form.setContentsMargins(8, 10, 8, 8)
        knee_form.setSpacing(5)

        knee_mode_combo = QtWidgets.QComboBox(knee_group)
        knee_mode_combo.addItem("Auto (Hips on Floor / Foot in Air)", "auto")
        knee_mode_combo.addItem("Hips Only", "hips")
        knee_mode_combo.addItem("Foot IK Only", "foot")
        knee_mode_combo.addItem("Split 50/50", "both")
        knee_mode_combo.currentIndexChanged.connect(self._commit_settings)
        knee_form.addRow("Target:", knee_mode_combo)

        knee_margin_spin = QtWidgets.QDoubleSpinBox(knee_group)
        knee_margin_spin.setRange(0.2, 8.0)
        knee_margin_spin.setSingleStep(0.2)
        knee_margin_spin.setDecimals(1)
        knee_margin_spin.setSuffix(" %")
        knee_margin_spin.valueChanged.connect(self._commit_settings)
        knee_form.addRow("Soft Margin:", knee_margin_spin)

        knee_snap_spin = QtWidgets.QDoubleSpinBox(knee_group)
        knee_snap_spin.setRange(1.0, 25.0)
        knee_snap_spin.setSingleStep(0.5)
        knee_snap_spin.setDecimals(1)
        knee_snap_spin.setSuffix(" deg/f\u00b2")
        knee_snap_spin.valueChanged.connect(self._commit_settings)
        knee_form.addRow("Snap Accel:", knee_snap_spin)

        knee_feather_spin = QtWidgets.QSpinBox(knee_group)
        knee_feather_spin.setRange(0, 20)
        knee_feather_spin.setSingleStep(1)
        knee_feather_spin.setSuffix(" f")
        knee_feather_spin.valueChanged.connect(self._commit_settings)
        knee_form.addRow("Edge Blend:", knee_feather_spin)

        run_knee_btn = QtWidgets.QPushButton(
            "Run Soften Knee Pops",
            knee_group,
        )
        run_knee_btn.setFocusPolicy(_qt_value("NoFocus", "FocusPolicy"))
        run_knee_btn.clicked.connect(self._run_knee_pop)
        knee_form.addRow(run_knee_btn)

        root_layout.addWidget(knee_group)

        limb_group = QtWidgets.QGroupBox("Limb Pop Sculpt", panel)
        limb_form = QtWidgets.QFormLayout(limb_group)
        limb_form.setContentsMargins(6, 8, 6, 6)
        limb_form.setSpacing(4)

        limb_target_combo = QtWidgets.QComboBox(limb_group)
        limb_target_combo.addItem("Both (50/50)", "both")
        limb_target_combo.addItem("Distal Only (Hand / Foot)", "distal")
        limb_target_combo.addItem("Proximal Only (Chest / Hips)", "proximal")
        limb_target_combo.currentIndexChanged.connect(self._commit_settings)
        limb_form.addRow("Target:", limb_target_combo)

        limb_core_spin = QtWidgets.QSpinBox(limb_group)
        limb_core_spin.setRange(0, 120)
        limb_core_spin.setSingleStep(1)
        limb_core_spin.setPrefix("\u00b1")
        limb_core_spin.setSuffix(" f")
        limb_core_spin.valueChanged.connect(self._commit_settings)
        limb_form.addRow("Core Range:", limb_core_spin)

        limb_falloff_spin = QtWidgets.QSpinBox(limb_group)
        limb_falloff_spin.setRange(0, 120)
        limb_falloff_spin.setSingleStep(1)
        limb_falloff_spin.setSuffix(" f")
        limb_falloff_spin.valueChanged.connect(self._commit_settings)
        limb_form.addRow("Falloff:", limb_falloff_spin)

        limb_sparse_combo = QtWidgets.QComboBox(limb_group)
        limb_sparse_combo.addItem("Smart Keys", "smart")
        limb_sparse_combo.addItem("Per-Frame", "per_frame")
        limb_sparse_combo.currentIndexChanged.connect(self._commit_settings)
        limb_form.addRow("Sparse Keys:", limb_sparse_combo)

        limb_hips_vert_check = QtWidgets.QCheckBox(
            "Legs: Vertical Y Hips",
            limb_group,
        )
        limb_hips_vert_check.toggled.connect(self._commit_settings)
        limb_form.addRow("", limb_hips_vert_check)

        run_limb_btn = QtWidgets.QPushButton(
            "Run Sculpt Limb Pop",
            limb_group,
        )
        run_limb_btn.setFocusPolicy(_qt_value("NoFocus", "FocusPolicy"))
        run_limb_btn.clicked.connect(self._run_limb_pop_sculpt)
        limb_form.addRow(run_limb_btn)

        root_layout.addWidget(limb_group)

        widget_action = QtWidgets.QWidgetAction(menu)
        widget_action.setDefaultWidget(panel)
        menu.addAction(widget_action)
        menu.aboutToShow.connect(self._sync_inputs_from_settings)

        self.feather_mode_combo = mode_combo
        self.feather_tangents_check = tangents_check
        self.brush_lock_check = lock_check
        self.brush_radius_input = radius_spin
        self.brush_strength_input = strength_spin
        self.brush_mode_combo = brush_mode_combo
        self.brush_camera_sync_combo = brush_sync_combo
        self.grab_brush_lock_check = grab_lock_check
        self.grab_brush_radius_input = grab_radius_spin
        self.grab_brush_strength_input = grab_strength_spin
        self.grab_brush_falloff_combo = grab_falloff_combo
        self.grab_brush_mode_combo = grab_mode_combo
        self.grab_brush_auto_tangents_check = grab_auto_tangents_check
        self.warp_interp_combo = warp_interp_combo
        self.warp_commit_combo = warp_commit_combo
        self.warp_seed_combo = warp_seed_combo
        self.warp_max_nodes_input = warp_max_nodes_spin
        self.warp_ghost_check = warp_ghost_check
        self.contact_y_target_combo = contact_y_combo
        self.contact_floor_y_input = contact_floor_spin
        self.contact_xz_target_combo = contact_xz_combo
        self.contact_detection_combo = contact_detect_combo
        self.contact_min_frames_input = contact_min_spin
        self.contact_feather_input = contact_feather_spin
        self.contact_rot_check = contact_rot_check
        self.knee_pop_mode_combo = knee_mode_combo
        self.knee_pop_margin_input = knee_margin_spin
        self.knee_pop_snap_input = knee_snap_spin
        self.knee_pop_feather_input = knee_feather_spin
        self.limb_sculpt_target_combo = limb_target_combo
        self.limb_sculpt_core_input = limb_core_spin
        self.limb_sculpt_falloff_input = limb_falloff_spin
        self.limb_sculpt_sparse_combo = limb_sparse_combo
        self.limb_sculpt_hips_vert_check = limb_hips_vert_check
        self.falloff_radius_input = falloff_spin
        return menu

    def _current_settings(self):
        getter = getattr(self.manager, "fcurves_settings", None)
        if callable(getter):
            values = getter() or {}
        else:
            values = {}
        merged = dict(DEFAULTS)
        merged.update(values)
        return merged

    def _sync_inputs_from_settings(self):
        if not _valid(self.feather_mode_combo):
            return
        values = self._current_settings()
        self._syncing_ui = True
        try:
            mode_index = self.feather_mode_combo.findData(
                str(values["feather_mode"])
            )
            if mode_index >= 0:
                self.feather_mode_combo.setCurrentIndex(mode_index)
            self.feather_tangents_check.setChecked(
                bool(values["feather_auto_tangents"])
            )
            self.brush_lock_check.setChecked(
                bool(values["brush_lock_selected"])
            )
            self.brush_radius_input.setValue(int(values["brush_radius_px"]))
            self.brush_strength_input.setValue(float(values["brush_strength"]))
            brush_mode_index = self.brush_mode_combo.findData(
                str(values["brush_mode"])
            )
            if brush_mode_index >= 0:
                self.brush_mode_combo.setCurrentIndex(brush_mode_index)
            if _valid(self.brush_camera_sync_combo):
                sync_index = self.brush_camera_sync_combo.findData(
                    str(values.get("brush_camera_sync", "auto"))
                )
                if sync_index >= 0:
                    self.brush_camera_sync_combo.setCurrentIndex(sync_index)
            if _valid(self.grab_brush_lock_check):
                self.grab_brush_lock_check.setChecked(
                    bool(values["grab_brush_lock_selected"])
                )
            if _valid(self.grab_brush_radius_input):
                self.grab_brush_radius_input.setValue(
                    int(values["grab_brush_radius_px"])
                )
            if _valid(self.grab_brush_strength_input):
                self.grab_brush_strength_input.setValue(
                    float(values["grab_brush_strength"])
                )
            if _valid(self.grab_brush_falloff_combo):
                idx = self.grab_brush_falloff_combo.findData(
                    str(values["grab_brush_falloff"])
                )
                if idx >= 0:
                    self.grab_brush_falloff_combo.setCurrentIndex(idx)
            if _valid(self.grab_brush_mode_combo):
                idx = self.grab_brush_mode_combo.findData(
                    str(values["grab_brush_mode"])
                )
                if idx >= 0:
                    self.grab_brush_mode_combo.setCurrentIndex(idx)
            if _valid(self.grab_brush_auto_tangents_check):
                self.grab_brush_auto_tangents_check.setChecked(
                    bool(values["grab_brush_auto_tangents"])
                )
            if _valid(self.warp_interp_combo):
                idx = self.warp_interp_combo.findData(
                    str(values["warp_interpolation"])
                )
                if idx >= 0:
                    self.warp_interp_combo.setCurrentIndex(idx)
            if _valid(self.warp_seed_combo):
                idx = self.warp_seed_combo.findData(
                    str(values["warp_seed_mode"])
                )
                if idx >= 0:
                    self.warp_seed_combo.setCurrentIndex(idx)
            if _valid(self.warp_max_nodes_input):
                self.warp_max_nodes_input.setValue(
                    int(values["warp_max_nodes"])
                )
            if _valid(self.warp_commit_combo):
                idx = self.warp_commit_combo.findData(
                    str(values["warp_commit_mode"])
                )
                if idx >= 0:
                    self.warp_commit_combo.setCurrentIndex(idx)
            if _valid(self.warp_ghost_check):
                self.warp_ghost_check.setChecked(
                    bool(values["warp_show_ghost"])
                )
            if _valid(self.contact_y_target_combo):
                idx = self.contact_y_target_combo.findData(
                    str(values["contact_y_target"])
                )
                if idx >= 0:
                    self.contact_y_target_combo.setCurrentIndex(idx)
            if _valid(self.contact_floor_y_input):
                self.contact_floor_y_input.setValue(
                    float(values["contact_floor_y"])
                )
                set_enabled = getattr(
                    self.contact_floor_y_input,
                    "setEnabled",
                    None,
                )
                if callable(set_enabled):
                    set_enabled(
                        str(values["contact_y_target"]) == "floor_zero"
                    )
            if _valid(self.contact_xz_target_combo):
                idx = self.contact_xz_target_combo.findData(
                    str(values["contact_xz_target"])
                )
                if idx >= 0:
                    self.contact_xz_target_combo.setCurrentIndex(idx)
            if _valid(self.contact_detection_combo):
                idx = self.contact_detection_combo.findData(
                    str(values["contact_detection_mode"])
                )
                if idx >= 0:
                    self.contact_detection_combo.setCurrentIndex(idx)
            if _valid(self.contact_min_frames_input):
                self.contact_min_frames_input.setValue(
                    int(values["contact_min_frames"])
                )
            if _valid(self.contact_feather_input):
                self.contact_feather_input.setValue(
                    int(values["contact_edge_feather_frames"])
                )
            if _valid(self.contact_rot_check):
                self.contact_rot_check.setChecked(
                    bool(values["contact_include_rotation"])
                )
            if _valid(self.knee_pop_mode_combo):
                idx = self.knee_pop_mode_combo.findData(
                    str(values["knee_pop_target_mode"])
                )
                if idx >= 0:
                    self.knee_pop_mode_combo.setCurrentIndex(idx)
            if _valid(self.knee_pop_margin_input):
                self.knee_pop_margin_input.setValue(
                    float(values["knee_pop_soft_margin"]) * 100.0
                )
            if _valid(self.knee_pop_snap_input):
                self.knee_pop_snap_input.setValue(
                    float(values["knee_pop_snap_threshold"])
                )
            if _valid(self.knee_pop_feather_input):
                self.knee_pop_feather_input.setValue(
                    int(values["knee_pop_feather_frames"])
                )
            if _valid(self.limb_sculpt_target_combo):
                idx = self.limb_sculpt_target_combo.findData(
                    str(values["limb_sculpt_target_mode"])
                )
                if idx >= 0:
                    self.limb_sculpt_target_combo.setCurrentIndex(idx)
            if _valid(self.limb_sculpt_core_input):
                self.limb_sculpt_core_input.setValue(
                    int(values["limb_sculpt_core_frames"])
                )
            if _valid(self.limb_sculpt_falloff_input):
                self.limb_sculpt_falloff_input.setValue(
                    int(values["limb_sculpt_falloff_frames"])
                )
            if _valid(self.limb_sculpt_sparse_combo):
                idx = self.limb_sculpt_sparse_combo.findData(
                    str(values["limb_sculpt_sparse_mode"])
                )
                if idx >= 0:
                    self.limb_sculpt_sparse_combo.setCurrentIndex(idx)
            if _valid(self.limb_sculpt_hips_vert_check):
                self.limb_sculpt_hips_vert_check.setChecked(
                    bool(values["limb_sculpt_hips_vertical"])
                )
            if _valid(self.falloff_radius_input):
                self.falloff_radius_input.setValue(
                    float(values.get("falloff_radius", 0.0))
                )
        finally:
            self._syncing_ui = False

    def _commit_settings(self, *_args):
        if self._syncing_ui or not _valid(self.feather_mode_combo):
            return
        payload = {
            "feather_mode": str(
                self.feather_mode_combo.currentData() or "bridge"
            ),
            "feather_auto_tangents": bool(
                self.feather_tangents_check.isChecked()
            ),
            "brush_lock_selected": bool(self.brush_lock_check.isChecked()),
            "brush_radius_px": int(self.brush_radius_input.value()),
            "brush_strength": float(self.brush_strength_input.value()),
            "brush_mode": str(self.brush_mode_combo.currentData() or "2d"),
        }
        if _valid(self.brush_camera_sync_combo):
            payload["brush_camera_sync"] = str(
                self.brush_camera_sync_combo.currentData() or "auto"
            )
        if _valid(self.grab_brush_lock_check):
            payload["grab_brush_lock_selected"] = bool(
                self.grab_brush_lock_check.isChecked()
            )
        if _valid(self.grab_brush_radius_input):
            payload["grab_brush_radius_px"] = int(
                self.grab_brush_radius_input.value()
            )
        if _valid(self.grab_brush_strength_input):
            payload["grab_brush_strength"] = float(
                self.grab_brush_strength_input.value()
            )
        if _valid(self.grab_brush_falloff_combo):
            payload["grab_brush_falloff"] = str(
                self.grab_brush_falloff_combo.currentData() or "smooth"
            )
        if _valid(self.grab_brush_mode_combo):
            payload["grab_brush_mode"] = str(
                self.grab_brush_mode_combo.currentData() or "2d"
            )
        if _valid(self.grab_brush_auto_tangents_check):
            payload["grab_brush_auto_tangents"] = bool(
                self.grab_brush_auto_tangents_check.isChecked()
            )
        if _valid(self.warp_interp_combo):
            payload["warp_interpolation"] = str(
                self.warp_interp_combo.currentData() or "pchip"
            )
        if _valid(self.warp_seed_combo):
            payload["warp_seed_mode"] = str(
                self.warp_seed_combo.currentData() or "extrema"
            )
        if _valid(self.warp_max_nodes_input):
            payload["warp_max_nodes"] = int(self.warp_max_nodes_input.value())
        if _valid(self.warp_commit_combo):
            payload["warp_commit_mode"] = str(
                self.warp_commit_combo.currentData() or "direct"
            )
        if _valid(self.warp_ghost_check):
            payload["warp_show_ghost"] = bool(
                self.warp_ghost_check.isChecked()
            )
        if _valid(self.contact_y_target_combo):
            y_target = str(
                self.contact_y_target_combo.currentData() or "floor_zero"
            )
            payload["contact_y_target"] = y_target
            if _valid(self.contact_floor_y_input):
                set_enabled = getattr(
                    self.contact_floor_y_input,
                    "setEnabled",
                    None,
                )
                if callable(set_enabled):
                    set_enabled(y_target == "floor_zero")
        if _valid(self.contact_floor_y_input):
            payload["contact_floor_y"] = float(
                self.contact_floor_y_input.value()
            )
        if _valid(self.contact_xz_target_combo):
            payload["contact_xz_target"] = str(
                self.contact_xz_target_combo.currentData() or "zone_median"
            )
        if _valid(self.contact_detection_combo):
            payload["contact_detection_mode"] = str(
                self.contact_detection_combo.currentData() or "auto"
            )
        if _valid(self.contact_min_frames_input):
            payload["contact_min_frames"] = int(
                self.contact_min_frames_input.value()
            )
        if _valid(self.contact_feather_input):
            payload["contact_edge_feather_frames"] = int(
                self.contact_feather_input.value()
            )
        if _valid(self.contact_rot_check):
            payload["contact_include_rotation"] = bool(
                self.contact_rot_check.isChecked()
            )
        if _valid(self.knee_pop_mode_combo):
            payload["knee_pop_target_mode"] = str(
                self.knee_pop_mode_combo.currentData() or "auto"
            )
        if _valid(self.knee_pop_margin_input):
            payload["knee_pop_soft_margin"] = round(
                float(self.knee_pop_margin_input.value()) * 0.01,
                4,
            )
        if _valid(self.knee_pop_snap_input):
            payload["knee_pop_snap_threshold"] = round(
                float(self.knee_pop_snap_input.value()),
                4,
            )
        if _valid(self.knee_pop_feather_input):
            payload["knee_pop_feather_frames"] = int(
                self.knee_pop_feather_input.value()
            )
        if _valid(self.limb_sculpt_target_combo):
            payload["limb_sculpt_target_mode"] = str(
                self.limb_sculpt_target_combo.currentData() or "both"
            )
        if _valid(self.limb_sculpt_core_input):
            payload["limb_sculpt_core_frames"] = int(
                self.limb_sculpt_core_input.value()
            )
        if _valid(self.limb_sculpt_falloff_input):
            payload["limb_sculpt_falloff_frames"] = int(
                self.limb_sculpt_falloff_input.value()
            )
        if _valid(self.limb_sculpt_sparse_combo):
            payload["limb_sculpt_sparse_mode"] = str(
                self.limb_sculpt_sparse_combo.currentData() or "smart"
            )
        if _valid(self.limb_sculpt_hips_vert_check):
            payload["limb_sculpt_hips_vertical"] = bool(
                self.limb_sculpt_hips_vert_check.isChecked()
            )
        if _valid(self.falloff_radius_input):
            payload["falloff_radius"] = round(
                float(self.falloff_radius_input.value()),
                4,
            )
        updater = getattr(self.manager, "update_fcurves_settings", None)
        if callable(updater):
            try:
                updater(payload)
            except Exception:
                self._sync_inputs_from_settings()

    def _run_feather(self):
        if _valid(self.settings_menu):
            self.settings_menu.hide()
        self.manager.dispatch(FEATHER_FEATURE_ID)

    def _run_brush(self):
        if _valid(self.settings_menu):
            self.settings_menu.hide()
        self.manager.dispatch(BRUSH_FEATURE_ID)

    def _run_grab_brush(self):
        if _valid(self.settings_menu):
            self.settings_menu.hide()
        self.manager.dispatch(GRAB_BRUSH_FEATURE_ID)

    def _run_warp(self):
        if _valid(self.settings_menu):
            self.settings_menu.hide()
        self.manager.dispatch(WARP_FEATURE_ID)

    def _run_contact_lock(self):
        if _valid(self.settings_menu):
            self.settings_menu.hide()
        self.manager.dispatch(CONTACT_LOCK_FEATURE_ID)

    def _run_knee_pop(self):
        if _valid(self.settings_menu):
            self.settings_menu.hide()
        self.manager.dispatch(KNEE_POP_FEATURE_ID)

    def _run_limb_pop_sculpt(self):
        if _valid(self.settings_menu):
            self.settings_menu.hide()
        self.manager.dispatch(LIMB_POP_SCULPT_FEATURE_ID)

    def _position_controls(self, snapshot):
        container = self.container
        if not _valid(container):
            return
        try:
            host_width = int(snapshot["host_width"])
            container_width = int(container.width())
            ideal_x = int(snapshot["x"]) + int(snapshot["native_right"]) + 6
            right_edge_x = max(0, host_width - container_width - 2)
            x_position = min(ideal_x, right_edge_x)
            y_position = max(0, int(snapshot["y"]))
            layout_key = (x_position, y_position)
            if self._last_positioned_layout != layout_key:
                container.move(x_position, y_position)
                container.raise_()
                self._last_positioned_layout = layout_key
        except Exception:
            pass

    def _refresh(self):
        self.refresh_pending = False
        if not self.started:
            return
        snapshot = self._find_fcurves_toolbar()
        if snapshot is None:
            self._last_unattached_scan_at = time.monotonic()
            self.fcurve_host = None
            self._detach_controls()
            return
        self._position_controls(snapshot)
        try:
            if not _visible(self.container):
                self.container.setVisible(True)
                self.container.raise_()
        except Exception:
            self._detach_controls()
