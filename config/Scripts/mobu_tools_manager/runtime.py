"""Shared, event-driven MotionBuilder runtime services.

The services are intentionally conservative in this compatibility release:
legacy scripts do not use them yet, but migrated features receive the same
``CommandContext`` and avoid rebuilding scene/UI state independently.
"""

from __future__ import absolute_import

import builtins
import os
import threading
import time
from contextlib import contextmanager


def _qt_modules():
    try:
        from PySide6 import QtCore, QtWidgets
    except ImportError:
        from PySide2 import QtCore, QtWidgets
    return QtCore, QtWidgets


_SHIBOKEN_IS_VALID = False


def _get_shiboken_is_valid():
    global _SHIBOKEN_IS_VALID
    fn = _SHIBOKEN_IS_VALID
    if fn is False:
        try:
            import shiboken6 as _shib

            fn = _shib.isValid
        except ImportError:
            try:
                import shiboken2 as _shib

                fn = _shib.isValid
            except ImportError:
                fn = None
        _SHIBOKEN_IS_VALID = fn
    return fn


class SelectionCache(object):
    def __init__(self, sdk):
        self.sdk = sdk
        self.generation = 0
        self._built_generation = -1
        self._models = ()

    def invalidate(self):
        self.generation += 1

    def snapshot(self):
        if self._built_generation != self.generation:
            try:
                models = self.sdk.FBModelList()
                self.sdk.FBGetSelectedModels(models)
                self._models = tuple(models)
                self._built_generation = self.generation
            except Exception:
                self.invalidate()
                self._models = ()
                raise
        return self._models


class SceneIndex(object):
    def __init__(self, scene):
        self.scene = scene
        self.generation = 0
        self._components = ()
        self._by_name = {}
        self._dirty = True

    @staticmethod
    def _is_alive(component):
        if component is None:
            return False
        is_valid = getattr(component, "IsValid", None)
        if callable(is_valid):
            try:
                return bool(is_valid())
            except Exception:
                return False
        try:
            _ = getattr(component, "Name")
            return True
        except Exception:
            return False

    @classmethod
    def _same_component(cls, left, right):
        if left is right:
            return True
        if left is None or right is None:
            return False
        try:
            return bool(left == right)
        except Exception:
            return False

    def invalidate(self):
        self.generation += 1
        self._dirty = True
        self._components = ()
        self._by_name = {}

    def reset(self, scene):
        self.scene = scene
        self.invalidate()

    def add(self, component):
        self.generation += 1
        if self._dirty or not self._is_alive(component):
            return
        retained = []
        already_present = False
        for existing in self._components:
            if not self._is_alive(existing):
                continue
            retained.append(existing)
            if not already_present and self._same_component(existing, component):
                already_present = True
        if not already_present:
            retained.append(component)
            for attribute in ("LongName", "Name"):
                try:
                    name = getattr(component, attribute)
                except Exception:
                    continue
                if name:
                    bucket = self._by_name.setdefault(str(name), [])
                    if not any(
                        self._same_component(existing, component)
                        for existing in bucket
                    ):
                        bucket.append(component)
        self._components = tuple(retained)

    def remove(self, component):
        self.generation += 1
        if self._dirty or component is None:
            self._components = ()
            self._by_name = {}
            return
        removed = False
        retained_components = []
        for candidate in self._components:
            if not self._is_alive(candidate) or self._same_component(
                candidate, component
            ):
                removed = True
                continue
            retained_components.append(candidate)
        if not removed:
            self.invalidate()
            return
        self._components = tuple(retained_components)
        for name, candidates in list(self._by_name.items()):
            retained = [
                candidate
                for candidate in candidates
                if self._is_alive(candidate)
                and not self._same_component(candidate, component)
            ]
            if retained:
                self._by_name[name] = retained
            else:
                self._by_name.pop(name, None)

    def _rebuild(self):
        components = tuple(self.scene.Components)
        by_name = {}
        for component in components:
            for attribute in ("LongName", "Name"):
                try:
                    name = getattr(component, attribute)
                except Exception:
                    continue
                if name:
                    bucket = by_name.setdefault(str(name), [])
                    if all(existing is not component for existing in bucket):
                        bucket.append(component)
        self._components = components
        self._by_name = by_name
        self._dirty = False

    def components(self):
        if self._dirty:
            self._rebuild()
        return self._components

    def named(self, name):
        if self._dirty:
            self._rebuild()
        return tuple(self._by_name.get(str(name), ()))


class FCurveService(object):
    def __init__(self, sdk, scene_index):
        self.sdk = sdk
        self.scene_index = scene_index
        self._utility = None
        self._properties_generation = -1
        self._displayed_properties = ()

    def invalidate(self):
        self._properties_generation = -1
        self._displayed_properties = ()
        self._utility = None

    def _editor_utility(self):
        if self._utility is None:
            self._utility = self.sdk.FBFCurveEditorUtility()
        return self._utility

    def _query_properties(self, selected_only):
        properties = []
        error = None
        arguments_to_try = [
            (properties, bool(selected_only), None),
            (properties, bool(selected_only)),
        ]
        if not selected_only:
            arguments_to_try.append((properties,))
        for arguments in arguments_to_try:
            try:
                self._editor_utility().GetProperties(*arguments)
                return tuple(properties)
            except TypeError as exception:
                error = exception
        if error is not None:
            raise error
        return ()

    def displayed_properties(self, refresh=False):
        generation = self.scene_index.generation
        if refresh or self._properties_generation != generation:
            self._displayed_properties = self._query_properties(False)
            self._properties_generation = generation
        return self._displayed_properties

    def selected_properties(self):
        """Return freshly selected properties from the active FCurve editor."""
        return self._query_properties(True)

    def displayed_fcurves(self, take=None, layer=None):
        """Resolve curves for displayed properties without caching key state."""
        if take is None:
            try:
                take = self.sdk.FBSystem().CurrentTake
            except Exception:
                take = None
        if layer is None and take is not None:
            try:
                layer = take.GetCurrentLayer()
            except Exception:
                layer = None
        curves = []
        seen = set()
        for prop in self.displayed_properties():
            node = None
            try:
                node = prop.GetAnimationNode()
            except Exception:
                pass
            if node is None:
                continue
            for candidate in self._walk_animation_nodes(node):
                fcurve = None
                if layer is not None:
                    try:
                        fcurve = candidate.GetFCurve(layer)
                    except Exception:
                        pass
                if fcurve is None:
                    fcurve = getattr(candidate, "FCurve", None)
                if fcurve is not None and id(fcurve) not in seen:
                    seen.add(id(fcurve))
                    curves.append(fcurve)
        return tuple(curves)

    def _walk_animation_nodes(self, node):
        yield node
        try:
            children = tuple(node.Nodes)
        except Exception:
            children = ()
        for child in children:
            for descendant in self._walk_animation_nodes(child):
                yield descendant

    @staticmethod
    def selected_keys(fcurve):
        """Key selection and values are deliberately read fresh every call."""
        selected = []
        for index in range(len(fcurve.Keys)):
            try:
                if fcurve.Keys[index].Selected:
                    selected.append((index, fcurve.Keys[index]))
            except Exception:
                continue
        return tuple(selected)

    def whole_scene_fcurve_records(self):
        """Explicit lazy fallback retaining owners for undo registration."""
        records = []
        seen = set()
        try:
            take = self.sdk.FBSystem().CurrentTake
            layer = take.GetCurrentLayer() if take is not None else None
        except Exception:
            layer = None

        def add_curve(prop, node, curve):
            if curve is not None and id(curve) not in seen:
                seen.add(id(curve))
                records.append((prop, node, curve))

        for component in self.scene_index.components():
            try:
                if isinstance(component, self.sdk.FBFCurve):
                    add_curve(None, None, component)
            except Exception:
                pass
            try:
                properties = tuple(component.PropertyList)
            except Exception:
                properties = ()
            for prop in properties:
                try:
                    if not prop.IsAnimatable():
                        continue
                    root = prop.GetAnimationNode()
                except Exception:
                    continue
                for node in self._walk_animation_nodes(root):
                    curve = None
                    if layer is not None:
                        try:
                            curve = node.GetFCurve(layer)
                        except Exception:
                            pass
                    try:
                        if curve is None:
                            curve = node.FCurve
                    except Exception:
                        pass
                    add_curve(prop, node, curve)
            try:
                nodes = component.AnimationNode
            except Exception:
                nodes = None
            if nodes is None:
                continue
            for node in self._walk_animation_nodes(nodes):
                curve = None
                if layer is not None:
                    try:
                        curve = node.GetFCurve(layer)
                    except Exception:
                        pass
                if curve is None:
                    curve = getattr(node, "FCurve", None)
                add_curve(None, node, curve)
        return tuple(records)

    def whole_scene_fcurves(self):
        return tuple(
            record[2] for record in self.whole_scene_fcurve_records()
        )

    def displayed_time_span(self, editor=None):
        try:
            return self._editor_utility().GetTimeSpan(editor)
        except Exception:
            return self._editor_utility().GetTimeSpan()

    def frame_editor(self, selected_only=False, editor=None):
        utility = self._editor_utility()
        try:
            if editor is not None:
                return bool(utility.Frame(bool(selected_only), editor))
        except Exception:
            pass
        try:
            return bool(utility.Frame(bool(selected_only)))
        except Exception:
            try:
                return bool(utility.Frame(bool(selected_only), None))
            except Exception:
                return False

    def set_displayed_time_span(self, start_ticks, stop_ticks, editor=None):
        try:
            span = self.sdk.FBTimeSpan(
                self.sdk.FBTime(int(start_ticks)),
                self.sdk.FBTime(int(stop_ticks)),
            )
        except Exception:
            return False
        utility = self._editor_utility()
        try:
            if editor is not None:
                return bool(utility.SetTimeSpan(span, editor))
        except Exception:
            pass
        try:
            return bool(utility.SetTimeSpan(span))
        except Exception:
            try:
                return bool(utility.SetTimeSpan(span, None))
            except Exception:
                return False


class UIContextService(object):
    WINDOW_CLASSES = (
        ("fcurve", ("fcurve", "curve editor")),
        ("timeline", ("timeline", "transport")),
        ("navigator", ("navigator",)),
        ("story", ("story",)),
        ("character_controls", ("character controls", "charactercontrols")),
        ("viewer", ("viewer", "render window", "viewport")),
    )
    SURFACE_NAMES = {
        "fcurve": ("fcurve",),
        "timeline": ("timecursor",),
        "viewer": ("viewerwithrightbar",),
    }

    def __init__(self, input_router=None):
        QtCore, QtWidgets = _qt_modules()
        self.QtCore = QtCore
        self.QtWidgets = QtWidgets
        self.input_router = input_router
        self.app = QtWidgets.QApplication.instance()
        self.active_widget = None
        self.active_surface = None
        self.hovered_widget = None
        self.hovered_surface = None
        self.active_classification = "other"
        self.hovered_classification = "other"
        self._surface_cache = {}
        self._surface_miss_times = {}
        self._surface_generations = {}
        self._surface_geometry = {}
        self._mouse_tracking = {}
        self._event_observers = []
        self.invalidation_callback = None
        self.activation_callback = None
        self.surface_enter_callback = None
        self.installed = False
        self._event_constants_cache = None
        self._ignored_types_fast = None
        self._activation_cleanup_pending = False
        outer = self

        class EventFilter(QtCore.QObject):
            def eventFilter(self, watched, event):
                try:
                    ignored_types = outer._ignored_types_fast
                    if ignored_types is None:
                        constants = outer._event_constants()
                        if constants:
                            ignored_types = constants["ignored_types"]
                            outer._ignored_types_fast = ignored_types
                    if ignored_types is not None and event.type() in ignored_types:
                        return False
                except Exception:
                    pass
                consumed = False
                try:
                    consumed = bool(outer._observe(watched, event))
                except Exception:
                    pass
                if consumed:
                    return True
                if outer.input_router is not None:
                    try:
                        return bool(
                            outer.input_router.handle_qt_event(
                                watched,
                                event,
                            )
                        )
                    except Exception:
                        pass
                return False

        self.filter = EventFilter()

    @staticmethod
    def _description(widget):
        parts = []
        for name in ("objectName", "windowTitle", "accessibleName"):
            try:
                value = getattr(widget, name)()
            except Exception:
                value = ""
            if value:
                parts.append(str(value))
        try:
            parts.append(widget.metaObject().className())
        except Exception:
            parts.append(type(widget).__name__)
        return " ".join(parts).lower()

    def classify(self, widget):
        current = widget
        while current is not None:
            text = self._description(current)
            for classification, needles in self.WINDOW_CLASSES:
                if any(needle in text for needle in needles):
                    return classification
            try:
                current = current.parentWidget()
            except Exception:
                current = None
        return "other"

    @staticmethod
    def _accessible_name(widget):
        try:
            return str(widget.accessibleName() or "").strip().lower()
        except Exception:
            return ""

    @staticmethod
    def _valid_widget(widget):
        """Reject stale PySide wrappers left by MotionBuilder UI rebuilds."""
        if widget is None:
            return False
        is_valid = _get_shiboken_is_valid()
        if is_valid is not None:
            try:
                return bool(is_valid(widget))
            except Exception:
                pass
        try:
            widget.metaObject()
            return True
        except (AttributeError, RuntimeError, ReferenceError):
            return False

    @staticmethod
    def _root_widget(widget):
        current = widget
        root = widget
        while current is not None:
            root = current
            try:
                current = current.parentWidget()
            except Exception:
                current = None
        return root

    @staticmethod
    def _contains_global(widget, cursor):
        try:
            top_left = widget.mapToGlobal(widget.rect().topLeft())
            x = float(top_left.x())
            y = float(top_left.y())
            width = float(widget.width())
            height = float(widget.height())
            return (
                widget.isVisible()
                and width > 20.0
                and height > 10.0
                and x <= cursor[0] <= x + width
                and y <= cursor[1] <= y + height
            )
        except Exception:
            return False

    def _cursor_position(self):
        try:
            from PySide6 import QtGui
        except ImportError:
            from PySide2 import QtGui
        point = QtGui.QCursor.pos()
        return float(point.x()), float(point.y())

    def _prune_dead_widget_caches(self):
        self._mouse_tracking = {
            key: value
            for key, value in self._mouse_tracking.items()
            if self._valid_widget(value[0])
        }
        self._surface_cache = {
            key: value
            for key, value in self._surface_cache.items()
            if self._valid_widget(value)
        }
        if len(self._surface_generations) > 512:
            keep_ids = set(id(surface) for surface in self._surface_cache.values())
            for surface in (self.active_surface, self.hovered_surface):
                if surface is not None and self._valid_widget(surface):
                    keep_ids.add(id(surface))
            self._surface_generations = {
                key: gen
                for key, gen in self._surface_generations.items()
                if key in keep_ids
            }

    def _enable_mouse_tracking(self, widget):
        if (
            widget is None
            or id(widget) in self._mouse_tracking
            or not self._valid_widget(widget)
        ):
            return
        if len(self._mouse_tracking) >= 256:
            self._prune_dead_widget_caches()
        try:
            original = bool(widget.hasMouseTracking())
            self._mouse_tracking[id(widget)] = (widget, original)
            if not original:
                widget.setMouseTracking(True)
        except Exception:
            pass

    def _canonical_surface(self, widget, classification, cursor=None):
        exact_names = self.SURFACE_NAMES.get(classification, ())
        if widget is None or not exact_names or not self._valid_widget(widget):
            return None
        cursor = cursor or self._cursor_position()
        current = widget
        while current is not None:
            if (
                self._accessible_name(current) in exact_names
                and self._contains_global(current, cursor)
            ):
                self._enable_mouse_tracking(current)
                self._enable_mouse_tracking(widget)
                return current
            try:
                current = current.parentWidget()
            except Exception:
                current = None

        root = self._root_widget(widget)
        cache_key = (classification, id(root))
        cached = self._surface_cache.get(cache_key)
        if cached is not None:
            if not self._valid_widget(cached):
                self._surface_cache.pop(cache_key, None)
            elif (
                self._accessible_name(cached) in exact_names
                and self._contains_global(cached, cursor)
            ):
                self._enable_mouse_tracking(cached)
                self._enable_mouse_tracking(widget)
                return cached

        miss_times = getattr(self, "_surface_miss_times", None)
        if miss_times is None:
            miss_times = {}
            self._surface_miss_times = miss_times
        now = time.monotonic()
        last_miss = miss_times.get(cache_key)
        if last_miss is not None and (now - last_miss) < 0.2:
            return None

        try:
            candidates = root.findChildren(self.QtWidgets.QWidget)
        except Exception:
            candidates = ()
        matches = []
        for candidate in candidates:
            if self._accessible_name(candidate) not in exact_names:
                continue
            if not self._contains_global(candidate, cursor):
                continue
            try:
                area = int(candidate.width()) * int(candidate.height())
            except Exception:
                area = 0
            matches.append((area, candidate))
        if not matches:
            self._surface_cache.pop(cache_key, None)
            miss_times[cache_key] = now
            if len(miss_times) > 64:
                miss_times.clear()
                miss_times[cache_key] = now
            return None
        matches.sort(key=lambda item: item[0])
        surface = matches[0][1]
        miss_times.pop(cache_key, None)
        self._surface_cache[cache_key] = surface
        self._enable_mouse_tracking(surface)
        self._enable_mouse_tracking(widget)
        return surface

    def surface_generation(self, surface):
        return int(self._surface_generations.get(id(surface), 0))

    def _remember_surface_geometry(self, surface, classification=None):
        if not self._valid_widget(surface):
            return None
        classification = str(
            classification or self.classify(surface) or ""
        ).strip().lower()
        if classification not in self.SURFACE_NAMES:
            return None
        try:
            rect = surface.rect()
            top_left = surface.mapToGlobal(rect.topLeft())
            geometry = (
                int(top_left.x()),
                int(top_left.y()),
                int(rect.width()),
                int(rect.height()),
            )
            if geometry[2] <= 20 or geometry[3] <= 10:
                return None
        except Exception:
            return None
        if not hasattr(self, "_surface_geometry"):
            self._surface_geometry = {}
        self._surface_geometry[classification] = geometry
        return geometry

    def current_surface_geometry(self, classification):
        """Return the latest observer-owned primitive surface rectangle."""
        classification = str(classification or "").strip().lower()
        geometry = getattr(self, "_surface_geometry", {}).get(
            classification
        )
        return tuple(geometry) if geometry is not None else None

    def find_surface_geometry(self, classification):
        """Return immutable global geometry without leaking a native Qt wrapper.

        MotionBuilder rebuilds QOpenGL-backed editor surfaces during operations
        such as naming a Timeline marker.  A resident service must therefore not
        retain the borrowed PySide wrapper returned by ``allWidgets()``.
        """
        classification = str(classification or "").strip().lower()
        exact_names = self.SURFACE_NAMES.get(classification, ())
        if self.app is None or not exact_names:
            return None
        try:
            widgets = tuple(self.app.allWidgets())
        except Exception:
            return None

        matches = []
        for candidate in widgets:
            if not self._valid_widget(candidate):
                continue
            if self._accessible_name(candidate) not in exact_names:
                continue
            if self.classify(candidate) != classification:
                continue
            try:
                if not candidate.isVisible():
                    continue
                width = int(candidate.width())
                height = int(candidate.height())
                if width <= 20 or height <= 10:
                    continue
                top_left = candidate.mapToGlobal(candidate.rect().topLeft())
                geometry = (
                    int(top_left.x()),
                    int(top_left.y()),
                    width,
                    height,
                )
            except Exception:
                continue
            matches.append((width * height, geometry))
        if not matches:
            return None
        matches.sort(key=lambda item: item[0], reverse=True)
        geometry = matches[0][1]
        if not hasattr(self, "_surface_geometry"):
            self._surface_geometry = {}
        self._surface_geometry[classification] = geometry
        return geometry

    def find_surface_attachment(self, classification):
        """Return a stable parent pane and pane-local surface geometry.

        The native editor surface remains a borrowed, volatile wrapper. The
        returned parent is only for immediately parenting a manager-owned
        child. The child then owns the durable link to its stable pane.
        """
        classification = str(classification or "").strip().lower()
        exact_names = self.SURFACE_NAMES.get(classification, ())
        if self.app is None or not exact_names:
            return None
        try:
            widgets = tuple(self.app.allWidgets())
        except Exception:
            return None

        matches = []
        for candidate in widgets:
            if not self._valid_widget(candidate):
                continue
            if self._accessible_name(candidate) not in exact_names:
                continue
            if self.classify(candidate) != classification:
                continue
            try:
                if not candidate.isVisible():
                    continue
                host = candidate.parentWidget()
                if not self._valid_widget(host):
                    continue
                surface_geometry = candidate.geometry()
                geometry = (
                    int(surface_geometry.x()),
                    int(surface_geometry.y()),
                    int(surface_geometry.width()),
                    int(surface_geometry.height()),
                )
                if geometry[2] <= 20 or geometry[3] <= 10:
                    continue
            except RuntimeError:
                continue
            matches.append((geometry[2] * geometry[3], host, geometry))
        if not matches:
            return None
        matches.sort(key=lambda item: item[0], reverse=True)
        _area, host, geometry = matches[0]
        return host, geometry

    def _bump_surface_generation(self, surface):
        if surface is None:
            return
        key = id(surface)
        self._surface_generations[key] = (
            self._surface_generations.get(key, 0) + 1
        )

    def invalidate(self):
        for widget, original in tuple(self._mouse_tracking.values()):
            try:
                widget.setMouseTracking(original)
            except Exception:
                pass
        self._mouse_tracking = {}
        self._surface_cache = {}
        self._surface_miss_times = {}
        self._surface_generations = {}
        self._surface_geometry = {}
        self.active_widget = None
        self.active_surface = None
        self.hovered_widget = None
        self.hovered_surface = None

    def _event_constants(self):
        qt_core = getattr(self, "QtCore", None)
        cache = getattr(self, "_event_constants_cache", None)
        if cache is not None and cache[0] is qt_core:
            return cache[1]
        if qt_core is None:
            return None
        qevent = qt_core.QEvent
        qevent_type = getattr(qevent, "Type", qevent)

        def event_value(name):
            value = getattr(qevent, name, None)
            if value is None:
                value = getattr(qevent_type, name, None)
            return value

        ignored_types = frozenset(
            value
            for value in (
                event_value("Timer"),
                event_value("ZeroTimerEvent"),
                event_value("Paint"),
                event_value("UpdateRequest"),
                event_value("UpdateLater"),
                event_value("MetaCall"),
                event_value("DeferredDelete"),
                event_value("ThreadChange"),
                event_value("PolishRequest"),
                event_value("ChildPolished"),
                event_value("ChildAdded"),
                event_value("ChildRemoved"),
                event_value("Create"),
                event_value("HoverMove"),
            )
            if value is not None
        )
        focus_types = frozenset(
            value
            for value in (
                event_value("FocusIn"),
                event_value("WindowActivate"),
            )
            if value is not None
        )
        hover_types = frozenset(
            value
            for value in (
                event_value("Enter"),
                event_value("MouseMove"),
            )
            if value is not None
        )
        generation_types = frozenset(
            value
            for value in (
                event_value("Wheel"),
                event_value("Resize"),
                event_value("DevicePixelRatioChange"),
            )
            if value is not None
        )
        qt_ns = getattr(qt_core, "Qt", None)
        middle_button = None
        if qt_ns is not None:
            try:
                middle_button = getattr(
                    getattr(qt_ns, "MouseButton", qt_ns),
                    "MiddleButton",
                )
            except Exception:
                middle_button = None
        constants = {
            "ignored_types": ignored_types,
            "focus_types": focus_types,
            "hover_types": hover_types,
            "generation_types": generation_types,
            "window_activate": event_value("WindowActivate"),
            "enter": event_value("Enter"),
            "mouse_move": event_value("MouseMove"),
            "destroy": event_value("Destroy"),
            "middle_button": middle_button,
        }
        self._event_constants_cache = (qt_core, constants)
        self._ignored_types_fast = constants["ignored_types"]
        return constants

    def _is_ignored_event(self, event):
        constants = self._event_constants()
        if not constants:
            return False
        return event.type() in constants["ignored_types"]

    def _observe(self, watched, event):
        constants = self._event_constants()
        event_type = event.type()
        if constants is None or event_type in constants["ignored_types"]:
            return False
        focus_types = constants["focus_types"]
        hover_types = constants["hover_types"]
        window_activate = constants["window_activate"]
        enter_type = constants["enter"]
        mouse_move = constants["mouse_move"]
        destroy_type = constants["destroy"]
        generation_types = constants["generation_types"]
        if event_type in focus_types:
            self.active_widget = watched
            self.active_classification = self.classify(watched)
            self.active_surface = self._canonical_surface(
                watched,
                self.active_classification,
            )
            self._remember_surface_geometry(
                self.active_surface,
                self.active_classification,
            )
            if (
                event_type == window_activate
                and callable(self.activation_callback)
            ):
                activation_callback = self.activation_callback
                if self.active_surface is not None:
                    activation_callback(self.active_surface)

                if not getattr(self, "_activation_cleanup_pending", False):
                    self._activation_cleanup_pending = True

                    def post_activation_cleanup(expected=activation_callback):
                        self._activation_cleanup_pending = False
                        if self.activation_callback is expected:
                            expected(None)

                    try:
                        self.QtCore.QTimer.singleShot(
                            0,
                            post_activation_cleanup,
                        )
                    except Exception:
                        self._activation_cleanup_pending = False
        if event_type in hover_types:
            previous_surface = self.hovered_surface
            prev_widget = getattr(self, "hovered_widget", None)
            prev_cls = getattr(self, "hovered_classification", "other")
            if (
                event_type == mouse_move
                and watched is not None
                and watched is prev_widget
                and (
                    prev_cls == "other"
                    or (
                        previous_surface is not None
                        and (
                            watched is previous_surface
                            or self._is_within_surface(watched, previous_surface)
                        )
                        and self._valid_widget(previous_surface)
                    )
                )
            ):
                pass
            else:
                self.hovered_widget = watched
                self.hovered_classification = self.classify(watched)
                self.hovered_surface = self._canonical_surface(
                    watched,
                    self.hovered_classification,
                )
                self._remember_surface_geometry(
                    self.hovered_surface,
                    self.hovered_classification,
                )
                if (
                    self.hovered_surface is not None
                    and (
                        event_type == enter_type
                        or self.hovered_surface is not previous_surface
                    )
                    and callable(self.surface_enter_callback)
                ):
                    self.surface_enter_callback(self.hovered_surface)

        if event_type == destroy_type:
            # Never call Qt hierarchy/RTTI methods (classify, parentWidget,
            # findChildren) during QEvent::Destroy: ancestor QWidgets may
            # already be inside ~QWidget(), where PySide6 getTypeForQObject()
            # triggers std::bad_typeid -> abort() (0xc0000409).
            if watched is self.active_widget or watched is self.active_surface:
                self.active_widget = None
                self.active_surface = None
            if watched is self.hovered_widget or watched is self.hovered_surface:
                self.hovered_widget = None
                self.hovered_surface = None
            self._bump_surface_generation(watched)
            if callable(self.invalidation_callback):
                try:
                    self.invalidation_callback(watched)
                except Exception:
                    pass
            miss_times = getattr(self, "_surface_miss_times", None)
            if isinstance(miss_times, dict):
                miss_times.clear()
            self._surface_cache = dict(
                (key, value)
                for key, value in self._surface_cache.items()
                if value is not watched
            )
            self._mouse_tracking = dict(
                (key, value)
                for key, value in self._mouse_tracking.items()
                if value[0] is not watched
            )
            return False

        surface = self.hovered_surface if event_type == mouse_move else None
        if event_type in generation_types:
            miss_times = getattr(self, "_surface_miss_times", None)
            if isinstance(miss_times, dict):
                miss_times.clear()
            classification = self.classify(watched)
            surface = self._canonical_surface(
                watched,
                classification,
            )
            self._remember_surface_geometry(surface, classification)
            self._bump_surface_generation(surface)
        if event_type == mouse_move and surface is not None:
            try:
                middle = constants["middle_button"]
                if middle is not None and (event.buttons() & middle):
                    self._bump_surface_generation(surface)
            except Exception:
                pass
        consumed = False
        for observer in tuple(self._event_observers):
            try:
                consumed = bool(observer(watched, event)) or consumed
            except Exception:
                pass
        return consumed

    def add_event_observer(self, callback):
        if callback not in self._event_observers:
            self._event_observers.append(callback)

    def remove_event_observer(self, callback):
        try:
            self._event_observers.remove(callback)
        except ValueError:
            pass

    def start(self):
        if not self.installed and self.app is not None:
            self.app.installEventFilter(self.filter)
            self.installed = True

    def stop(self):
        if self.installed and self.app is not None:
            try:
                self.app.removeEventFilter(self.filter)
            except Exception:
                pass
        self.installed = False
        self._event_constants_cache = None
        self._ignored_types_fast = None
        self._activation_cleanup_pending = False
        self.invalidate()

    def snapshot(self):
        hovered_widget = self.hovered_widget
        hovered_classification = self.hovered_classification
        hovered_surface = self.hovered_surface
        if self.app is not None:
            try:
                from PySide6 import QtGui
            except ImportError:
                try:
                    from PySide2 import QtGui
                except ImportError:
                    QtGui = None
            if QtGui is not None:
                try:
                    point = QtGui.QCursor.pos()
                    cursor_pos = (float(point.x()), float(point.y()))
                    candidate = self.app.widgetAt(point)
                    if candidate is not None:
                        hovered_widget = candidate
                        hovered_classification = self.classify(candidate)
                        if hovered_classification == "other":
                            for domain in ("viewer", "fcurve", "timeline"):
                                geo = self.find_surface_geometry(domain)
                                if geo is not None:
                                    gx, gy, gw, gh = geo
                                    if gx <= cursor_pos[0] <= gx + gw and gy <= cursor_pos[1] <= gy + gh:
                                        hovered_classification = domain
                                        break
                        hovered_surface = self._canonical_surface(
                            candidate,
                            hovered_classification,
                            cursor_pos,
                        )
                        self.hovered_widget = candidate
                        self.hovered_classification = hovered_classification
                        self.hovered_surface = hovered_surface
                        self._remember_surface_geometry(
                            hovered_surface,
                            hovered_classification,
                        )
                    else:
                        # Fallback for native viewports where widgetAt() returns None
                        hovered_widget = None
                        hovered_surface = None
                        hovered_classification = "other"
                        for domain in ("viewer", "fcurve", "timeline"):
                            geo = self.find_surface_geometry(domain)
                            if geo is not None:
                                gx, gy, gw, gh = geo
                                if gx <= cursor_pos[0] <= gx + gw and gy <= cursor_pos[1] <= gy + gh:
                                    hovered_classification = domain
                                    break
                        self.hovered_widget = None
                        self.hovered_classification = hovered_classification
                        self.hovered_surface = None
                except Exception:
                    pass
        active_w = self.active_widget if self._valid_widget(self.active_widget) else None
        active_s = self.active_surface if self._valid_widget(self.active_surface) else None
        hovered_w = hovered_widget if self._valid_widget(hovered_widget) else None
        hovered_s = hovered_surface if self._valid_widget(hovered_surface) else None
        return {
            "active_widget": active_w,
            "active": self.active_classification,
            "active_surface": active_s,
            "hovered_widget": hovered_w,
            "hovered": hovered_classification,
            "surface": hovered_s,
            "surface_geometry": self.current_surface_geometry(
                hovered_classification
            ),
            "surface_generation": (
                self.surface_generation(hovered_s)
                if hovered_s is not None
                else 0
            ),
        }

    @staticmethod
    def _is_within_surface(widget, surface):
        if widget is None or surface is None:
            return False
        current = widget
        while current is not None:
            if current is surface:
                return True
            try:
                current = current.parentWidget()
            except Exception:
                return False
        return False

    def restore_focus(self, surface, preferred_widget=None):
        if self.app is None or surface is None:
            return False
        target = (
            preferred_widget
            if self._is_within_surface(preferred_widget, surface)
            else surface
        )

        def apply_focus():
            try:
                if self.app.activeModalWidget() is not None:
                    return
            except Exception:
                pass
            try:
                state_container = getattr(
                    self.QtCore.Qt,
                    "ApplicationState",
                    self.QtCore.Qt,
                )
                active_state = getattr(
                    state_container,
                    "ApplicationActive",
                )
                if self.app.applicationState() != active_state:
                    return
            except Exception:
                pass
            try:
                window = target.window()
                if window is not None:
                    window.activateWindow()
            except Exception:
                pass
            try:
                reason_container = getattr(
                    self.QtCore.Qt,
                    "FocusReason",
                    self.QtCore.Qt,
                )
                target.setFocus(
                    getattr(reason_container, "OtherFocusReason")
                )
            except Exception:
                try:
                    target.setFocus()
                except Exception:
                    pass

        apply_focus()
        return True


class EvaluationScheduler(object):
    DEFAULT_FCURVE_INTERVAL_SEC = 0.033

    def __init__(self, scene, min_fcurve_interval_sec=None):
        self.scene = scene
        self.pending = False
        self.fcurve_refresh_pending = False
        self.error_callback = None
        self.min_fcurve_interval_sec = (
            self.DEFAULT_FCURVE_INTERVAL_SEC
            if min_fcurve_interval_sec is None
            else max(0.0, float(min_fcurve_interval_sec))
        )
        self._last_fcurve_refresh_time = 0.0
        self._schedule_token = 0
        self._scheduled_delay_ms = 0

    def _compute_fcurve_delay_ms(self):
        interval = float(getattr(self, "min_fcurve_interval_sec", 0.0) or 0.0)
        if interval <= 0.0:
            return 0
        last_ts = float(getattr(self, "_last_fcurve_refresh_time", 0.0) or 0.0)
        if last_ts <= 0.0:
            return 0
        remaining = interval - (time.perf_counter() - last_ts)
        if remaining <= 0.0:
            return 0
        return max(1, int(remaining * 1000.0 + 0.5))

    def _schedule_flush(self, delay_ms):
        self.pending = True
        self._scheduled_delay_ms = int(delay_ms)
        token = int(getattr(self, "_schedule_token", 0)) + 1
        self._schedule_token = token

        def _on_timer(expected=token):
            if getattr(self, "_schedule_token", 0) != expected:
                return
            self.flush()

        try:
            QtCore, _QtWidgets = _qt_modules()
            QtCore.QTimer.singleShot(int(delay_ms), _on_timer)
        except Exception:
            self.flush()

    def request(self):
        if self.pending:
            return
        delay_ms = (
            self._compute_fcurve_delay_ms()
            if self.fcurve_refresh_pending
            else 0
        )
        self._schedule_flush(delay_ms)

    def request_fcurve(self):
        self.fcurve_refresh_pending = True
        if self.pending:
            delay_ms = self._compute_fcurve_delay_ms()
            if delay_ms > int(getattr(self, "_scheduled_delay_ms", 0)):
                self._schedule_flush(delay_ms)
            return
        self._schedule_flush(self._compute_fcurve_delay_ms())

    @staticmethod
    def _refresh_fcurve_animation():
        from pyfbsdk import FBPlayerControl, FBSystem, FBTime

        system = FBSystem()
        player = FBPlayerControl()
        current_time = FBTime(system.LocalTime.Get())
        current_ticks = int(current_time.Get())
        try:
            mode = player.GetTransportFps()
            frame_ticks = abs(
                int(FBTime(0, 0, 0, 1, 0, mode).Get())
            )
        except Exception:
            frame_ticks = abs(int(FBTime(0, 0, 0, 1).Get()))
        frame_ticks = max(1, frame_ticks)
        refresh_ticks = current_ticks + frame_ticks
        try:
            take = system.CurrentTake
            time_span = take.LocalTimeSpan if take is not None else None
            start_ticks = int(time_span.GetStart().Get())
            stop_ticks = int(time_span.GetStop().Get())
            if (
                refresh_ticks > stop_ticks
                and current_ticks - frame_ticks >= start_ticks
            ):
                refresh_ticks = current_ticks - frame_ticks
        except Exception:
            pass
        refresh_succeeded = bool(player.Goto(FBTime(refresh_ticks)))
        restore_succeeded = bool(player.Goto(current_time))
        return refresh_succeeded and restore_succeeded

    def _evaluate(self, fcurve_refresh):
        if fcurve_refresh:
            self._last_fcurve_refresh_time = time.perf_counter()
            try:
                if self._refresh_fcurve_animation():
                    return True
            except Exception:
                pass
        return self.scene.Evaluate()

    def flush(self):
        if not self.pending:
            return
        self._schedule_token = int(getattr(self, "_schedule_token", 0)) + 1
        self._scheduled_delay_ms = 0
        self.pending = False
        fcurve_refresh = self.fcurve_refresh_pending
        self.fcurve_refresh_pending = False
        try:
            self._evaluate(fcurve_refresh)
        except Exception:
            callback = self.error_callback
            if callable(callback):
                callback()

    def flush_now(self):
        self._schedule_token = int(getattr(self, "_schedule_token", 0)) + 1
        self._scheduled_delay_ms = 0
        self.pending = False
        fcurve_refresh = self.fcurve_refresh_pending
        self.fcurve_refresh_pending = False
        try:
            return self._evaluate(fcurve_refresh)
        except Exception:
            callback = self.error_callback
            if callable(callback):
                callback()
            return None

    def cancel_pending(self):
        self._schedule_token = int(getattr(self, "_schedule_token", 0)) + 1
        self._scheduled_delay_ms = 0
        self.pending = False
        self.fcurve_refresh_pending = False

    def stop(self):
        self._schedule_token = int(getattr(self, "_schedule_token", 0)) + 1
        self._scheduled_delay_ms = 0
        self.pending = False
        self.fcurve_refresh_pending = False


class _WindowsWheelCapture(object):
    """Capture Win32 wheel messages without touching SDK or Qt wrappers."""

    WH_MOUSE_LL = 14
    WM_MOUSEWHEEL = 0x020A
    HC_ACTION = 0
    GA_ROOT = 2

    def __init__(self, callback):
        self.callback = callback
        self.user32 = None
        self.hook = None
        self.hook_callback = None
        self.mouse_hook_struct = None
        self.error = None

    def install(self):
        if os.name != "nt":
            self.error = "not Windows"
            return False
        if self.hook:
            return True
        try:
            import ctypes
            from ctypes import wintypes

            class Point(ctypes.Structure):
                _fields_ = [("x", wintypes.LONG), ("y", wintypes.LONG)]

            class MouseHookStruct(ctypes.Structure):
                _fields_ = [
                    ("pt", Point),
                    ("mouseData", wintypes.DWORD),
                    ("flags", wintypes.DWORD),
                    ("time", wintypes.DWORD),
                    ("dwExtraInfo", ctypes.c_void_p),
                ]

            hook_proc_type = ctypes.WINFUNCTYPE(
                ctypes.c_ssize_t,
                ctypes.c_int,
                wintypes.WPARAM,
                wintypes.LPARAM,
            )
            self.mouse_hook_struct = MouseHookStruct
            self.hook_callback = hook_proc_type(self._mouse_proc)
            self.user32 = ctypes.WinDLL("user32", use_last_error=True)
            self.user32.SetWindowsHookExW.argtypes = [
                ctypes.c_int,
                hook_proc_type,
                wintypes.HINSTANCE,
                wintypes.DWORD,
            ]
            self.user32.SetWindowsHookExW.restype = wintypes.HANDLE
            self.user32.CallNextHookEx.argtypes = [
                wintypes.HANDLE,
                ctypes.c_int,
                wintypes.WPARAM,
                wintypes.LPARAM,
            ]
            self.user32.CallNextHookEx.restype = ctypes.c_ssize_t
            self.user32.UnhookWindowsHookEx.argtypes = [wintypes.HANDLE]
            self.user32.UnhookWindowsHookEx.restype = wintypes.BOOL
            self.user32.GetForegroundWindow.restype = wintypes.HWND
            self.user32.GetWindowThreadProcessId.argtypes = [
                wintypes.HWND,
                ctypes.POINTER(wintypes.DWORD),
            ]
            self.user32.GetWindowThreadProcessId.restype = wintypes.DWORD
            self.user32.WindowFromPoint.argtypes = [Point]
            self.user32.WindowFromPoint.restype = wintypes.HWND
            self.user32.GetAncestor.argtypes = [
                wintypes.HWND,
                wintypes.UINT,
            ]
            self.user32.GetAncestor.restype = wintypes.HWND
            self.hook = self.user32.SetWindowsHookExW(
                self.WH_MOUSE_LL,
                self.hook_callback,
                None,
                0,
            )
            if not self.hook:
                self.error = "SetWindowsHookExW failed: %s" % (
                    ctypes.get_last_error(),
                )
                return False
            self.error = None
            return True
        except Exception as error:
            self.error = "%s: %s" % (type(error).__name__, error)
            self.uninstall()
            return False

    def uninstall(self):
        if self.user32 is not None and self.hook:
            try:
                self.user32.UnhookWindowsHookEx(self.hook)
            except Exception:
                pass
        self.hook = None
        self.hook_callback = None

    def _foreground_is_this_process(self):
        try:
            import ctypes
            from ctypes import wintypes

            window = self.user32.GetForegroundWindow()
            if not window:
                return False
            process_id = wintypes.DWORD()
            self.user32.GetWindowThreadProcessId(
                window,
                ctypes.byref(process_id),
            )
            return int(process_id.value) == int(os.getpid())
        except Exception:
            return False

    def _mouse_proc(self, code, message, data):
        try:
            if (
                code == self.HC_ACTION
                and int(message) == self.WM_MOUSEWHEEL
                and self._foreground_is_this_process()
            ):
                import ctypes

                event = ctypes.cast(
                    data,
                    ctypes.POINTER(self.mouse_hook_struct),
                ).contents
                delta = ctypes.c_short(
                    (int(event.mouseData) >> 16) & 0xFFFF
                ).value
                if delta:
                    cursor_pt = (int(event.pt.x), int(event.pt.y))
                    cursor_root_hwnd = 0
                    try:
                        hwnd = self.user32.WindowFromPoint(event.pt)
                        if hwnd:
                            root_hwnd = self.user32.GetAncestor(
                                hwnd,
                                self.GA_ROOT,
                            )
                            cursor_root_hwnd = int(root_hwnd or hwnd)
                    except Exception:
                        cursor_root_hwnd = 0
                    try:
                        handled = bool(
                            self.callback(
                                int(delta),
                                cursor_pt,
                                cursor_root_hwnd,
                            )
                        )
                    except TypeError:
                        handled = bool(self.callback(int(delta)))
                    if handled:
                        return 1
        except Exception:
            pass
        return self.user32.CallNextHookEx(
            self.hook,
            code,
            message,
            data,
        )


class InputRouter(object):
    """Single Qt input boundary for all manager-owned interactions."""

    KEY_NAMES = {
        0x01000000: "ESCAPE",
        0x01000001: "TAB",
        0x01000002: "BACKTAB",
        0x01000003: "BACKSPACE",
        0x01000004: "RETURN",
        0x01000005: "ENTER",
        0x01000012: "LEFT",
        0x01000013: "UP",
        0x01000014: "RIGHT",
        0x01000015: "DOWN",
        0x01000020: "SHIFT",
        0x01000021: "CONTROL",
        0x01000022: "ALT",
        0x00000060: "`",  # Qt.Key_QuoteLeft / the backtick key.
    }
    VIRTUAL_KEYS = {
        "G": 0x47,
        "R": 0x52,
        "S": 0x53,
        "V": 0x56,
        "SHIFT": 0x10,
        "CONTROL": 0x11,
        "ALT": 0x12,
        "LEFT": 0x01,
        "RIGHT": 0x02,
        "MIDDLE": 0x04,
    }

    def __init__(
        self,
        native_capture_releaser=None,
        native_wheel_capture_factory=None,
    ):
        QtCore, QtWidgets = _qt_modules()
        self.QtCore = QtCore
        self.QtWidgets = QtWidgets
        try:
            from PySide6 import QtGui
        except ImportError:
            try:
                from PySide2 import QtGui
            except ImportError:
                QtGui = None
        self.QtGui = QtGui
        self.owner = None
        self.callback = None
        self.cancel_callback = None
        self.transform_launcher = None
        self.bundle_shortcut_launcher = None
        self.character_keying_launcher = None
        self.timeline_navigation_launcher = None
        self.reference_mode_launcher = None
        self.viewer_display_menu_launcher = None
        self.playback_frame_mode_launcher = None
        self.deselect_all_launcher = None
        self.parent_child_constraint_launcher = None
        self.parent_child_manage_launcher = None
        self.parent_child_key_offset_launcher = None
        self.fcurve_flatten_launcher = None
        self.fcurve_warp_launcher = None
        self.motion_path_launcher = None
        self.surface = None
        self._queue = []
        self._drain_scheduled = False
        self._guard_context_menu_until = 0.0
        self._last_mouse_cursor = None
        self._native_capture_releaser = native_capture_releaser
        self._native_wheel_capture_factory = native_wheel_capture_factory
        self._initialize_native_wheel_state()

    def _initialize_native_wheel_state(self):
        self._native_wheel_lock = threading.RLock()
        self._native_wheel_observers = {}
        self._native_wheel_queue = []
        self._native_wheel_next_token = 1
        self._native_wheel_capture = None
        self._native_wheel_timer = None
        self._native_wheel_started = False
        self._owner_wheel_mode = None
        self._owner_wheel_exclusive = False
        self._owner_wheel_rects = None
        self._owner_wheel_logical_rects = None
        self._owner_wheel_root_hwnd = 0
        self._last_owner_native_wheel_time = 0.0

    def start(self):
        if self._native_wheel_started:
            return
        self._native_wheel_started = True
        self._ensure_native_wheel_capture()

    def add_native_wheel_observer(self, callback, virtual_keys):
        """Deliver captured wheel deltas on the Qt main thread."""
        if not callable(callback):
            raise TypeError("native wheel observer must be callable")
        keys = tuple(dict.fromkeys(int(key) for key in virtual_keys))
        if not keys:
            raise ValueError("native wheel observer requires a modifier key")
        with self._native_wheel_lock:
            token = self._native_wheel_next_token
            self._native_wheel_next_token += 1
            self._native_wheel_observers[token] = (callback, keys)
        self._ensure_native_wheel_capture()
        return token

    def remove_native_wheel_observer(self, token):
        with self._native_wheel_lock:
            removed = self._native_wheel_observers.pop(token, None) is not None
            has_observers = bool(self._native_wheel_observers)
        if not has_observers:
            self._stop_native_wheel_capture()
        return removed

    def _ensure_native_wheel_capture(self):
        with self._native_wheel_lock:
            should_start = (
                self._native_wheel_started
                and (
                    bool(self._native_wheel_observers)
                    or self._owner_wheel_mode is not None
                )
            )
        if not should_start:
            return False
        capture = self._native_wheel_capture
        if capture is not None:
            return bool(capture.hook)
        factory = self._native_wheel_capture_factory
        if factory is None:
            factory = _WindowsWheelCapture
        capture = factory(self._capture_native_wheel)
        self._native_wheel_capture = capture
        if not capture.install():
            return False
        try:
            application = self.QtWidgets.QApplication.instance()
        except Exception:
            application = None
        timer = self.QtCore.QTimer(application)
        timer.timeout.connect(self._drain_native_wheel_queue)
        try:
            timer_type = getattr(
                getattr(self.QtCore.Qt, "TimerType", self.QtCore.Qt),
                "PreciseTimer",
            )
            timer.setTimerType(timer_type)
        except Exception:
            pass
        timer.start(15)
        self._native_wheel_timer = timer
        return True

    def _stop_native_wheel_capture(self, clear_observers=False):
        timer = self._native_wheel_timer
        self._native_wheel_timer = None
        if timer is not None:
            try:
                timer.stop()
            except Exception:
                pass
            try:
                timer.timeout.disconnect(self._drain_native_wheel_queue)
            except Exception:
                pass
            try:
                timer.deleteLater()
            except Exception:
                pass
        capture = self._native_wheel_capture
        self._native_wheel_capture = None
        if capture is not None:
            capture.uninstall()
        with self._native_wheel_lock:
            self._native_wheel_queue = []
            if clear_observers:
                self._native_wheel_observers = {}

    def _capture_native_wheel(self, delta, cursor_pt=None, cursor_root_hwnd=None):
        """Run inside the Win32 hook; enqueue primitive values only."""
        delta = int(delta)
        if not delta:
            return False
        with self._native_wheel_lock:
            registrations = tuple(
                (token, record[1])
                for token, record in self._native_wheel_observers.items()
            )
            owner_mode = self._owner_wheel_mode
            owner_exclusive = bool(getattr(self, "_owner_wheel_exclusive", False))
            owner_rects = getattr(self, "_owner_wheel_rects", None)
            owner_root_hwnd = int(getattr(self, "_owner_wheel_root_hwnd", 0) or 0)
        shift_down = bool(self.virtual_keys_are_down((0x10, 0xA0, 0xA1)))
        ctrl_down = bool(self.virtual_keys_are_down((0x11, 0xA2, 0xA3)))
        alt_down = bool(self.virtual_keys_are_down((0x12, 0xA4, 0xA5)))
        owner_in_scope = True
        if owner_rects is not None:
            if len(owner_rects) == 0:
                owner_in_scope = False
            elif cursor_pt is not None:
                px = float(cursor_pt[0])
                py = float(cursor_pt[1])
                owner_in_scope = any(
                    x0 <= px <= x1 and y0 <= py <= y1
                    for (x0, y0, x1, y1) in owner_rects
                )
                if owner_in_scope and owner_root_hwnd and cursor_root_hwnd:
                    owner_in_scope = int(cursor_root_hwnd) == owner_root_hwnd
        matched = []
        if not owner_exclusive:
            for token, virtual_keys in registrations:
                if self.virtual_keys_are_down(virtual_keys):
                    matched.append(int(token))
        owner_matched = False
        if owner_in_scope:
            if owner_mode == "all":
                owner_matched = True
            elif owner_mode == "shift" and shift_down:
                owner_matched = True
        if not owner_exclusive and not owner_matched and not matched:
            return False
        if owner_exclusive and not owner_matched:
            for token, virtual_keys in registrations:
                if self.virtual_keys_are_down(virtual_keys):
                    matched.append(int(token))
        if not matched and not owner_matched:
            return False
        with self._native_wheel_lock:
            if not (owner_matched and owner_exclusive):
                for token in matched:
                    if token in self._native_wheel_observers:
                        self._native_wheel_queue.append((token, delta))
            if owner_matched and self._owner_wheel_mode is not None:
                self._last_owner_native_wheel_time = time.perf_counter()
                self._native_wheel_queue.append(
                    ("_owner", delta, (shift_down, ctrl_down, alt_down))
                )
        return True

    def _owner_wheel_payload(self, delta, captured_mods=None):
        if captured_mods is not None:
            shift = bool(captured_mods[0])
            control = bool(captured_mods[1])
            alt = bool(captured_mods[2])
            meta = False
            keypad = False
        else:
            try:
                app_cls = self.QtWidgets.QApplication
                query = getattr(app_cls, "queryKeyboardModifiers", None)
                modifiers = query() if callable(query) else app_cls.keyboardModifiers()
                shift = self._modifier_down(modifiers, "ShiftModifier")
                control = self._modifier_down(modifiers, "ControlModifier")
                alt = self._modifier_down(modifiers, "AltModifier")
                meta = self._modifier_down(modifiers, "MetaModifier")
                keypad = self._modifier_down(modifiers, "KeypadModifier")
            except Exception:
                shift = False
                control = False
                alt = False
                meta = False
                keypad = False
            shift = bool(shift or self.virtual_keys_are_down((0x10, 0xA0, 0xA1)))
            control = bool(control or self.virtual_keys_are_down((0x11, 0xA2, 0xA3)))
            alt = bool(alt or self.virtual_keys_are_down((0x12, 0xA4, 0xA5)))
        try:
            cursor = self.cursor_position()
        except Exception:
            cursor = (0.0, 0.0)
        return {
            "type": "wheel",
            "cursor": cursor,
            "shift": shift,
            "control": control,
            "alt": alt,
            "meta": meta,
            "keypad": keypad,
            "key": None,
            "text": "",
            "button": None,
            "auto_repeat": False,
            "wheel_delta": int(delta),
        }

    def _drain_native_wheel_queue(self):
        with self._native_wheel_lock:
            queue, self._native_wheel_queue = self._native_wheel_queue, []
        for item in queue:
            if len(item) >= 3:
                token, delta, captured_mods = item[0], item[1], item[2]
            else:
                token, delta = item[0], item[1]
                captured_mods = None
            if token == "_owner":
                callback = self.callback
                if callable(callback) and self._owner_wheel_mode is not None:
                    self._last_owner_native_wheel_time = time.perf_counter()
                    payload = self._owner_wheel_payload(
                        delta, captured_mods=captured_mods
                    )
                    try:
                        pass_through = getattr(
                            self.owner,
                            "should_pass_through",
                            None,
                        )
                        if not (callable(pass_through) and pass_through(payload)):
                            callback(payload)
                    except Exception:
                        cancel = self.cancel_callback
                        if callable(cancel):
                            try:
                                cancel()
                            except Exception:
                                pass
                continue
            with self._native_wheel_lock:
                record = self._native_wheel_observers.get(token)
            callback = record[0] if record is not None else None
            if callable(callback):
                try:
                    callback(int(delta))
                except Exception:
                    pass

    def native_wheel_capture_status(self):
        capture = self._native_wheel_capture
        with self._native_wheel_lock:
            observer_count = len(self._native_wheel_observers)
            queued_event_count = len(self._native_wheel_queue)
        return {
            "running": bool(self._native_wheel_started),
            "observer_count": observer_count,
            "queued_event_count": queued_event_count,
            "hook_installed": bool(capture is not None and capture.hook),
            "hook_error": getattr(capture, "error", None),
        }

    def configure_transform_launcher(self, callback):
        self.transform_launcher = callback

    def configure_bundle_shortcut_launcher(self, callback):
        self.bundle_shortcut_launcher = callback

    def clear_bundle_shortcut_launcher(self, callback=None):
        if callback is None or self.bundle_shortcut_launcher is callback:
            self.bundle_shortcut_launcher = None

    def configure_character_keying_launcher(self, callback):
        self.character_keying_launcher = callback

    def clear_character_keying_launcher(self, callback=None):
        current = getattr(self, "character_keying_launcher", None)
        if callback is None or current is callback:
            self.character_keying_launcher = None

    def configure_timeline_navigation_launcher(self, callback):
        self.timeline_navigation_launcher = callback

    def clear_timeline_navigation_launcher(self, callback=None):
        current = getattr(self, "timeline_navigation_launcher", None)
        if callback is None or current is callback:
            self.timeline_navigation_launcher = None

    def configure_reference_mode_launcher(self, callback):
        self.reference_mode_launcher = callback

    def clear_reference_mode_launcher(self, callback=None):
        current = getattr(self, "reference_mode_launcher", None)
        if callback is None or current is callback:
            self.reference_mode_launcher = None

    def configure_viewer_display_menu_launcher(self, callback):
        self.viewer_display_menu_launcher = callback

    def clear_viewer_display_menu_launcher(self, callback=None):
        current = getattr(self, "viewer_display_menu_launcher", None)
        if callback is None or current is callback:
            self.viewer_display_menu_launcher = None

    def configure_playback_frame_mode_launcher(self, callback):
        self.playback_frame_mode_launcher = callback

    def clear_playback_frame_mode_launcher(self, callback=None):
        current = getattr(self, "playback_frame_mode_launcher", None)
        if callback is None or current is callback:
            self.playback_frame_mode_launcher = None

    def configure_deselect_all_launcher(self, callback):
        self.deselect_all_launcher = callback

    def clear_deselect_all_launcher(self, callback=None):
        current = getattr(self, "deselect_all_launcher", None)
        if callback is None or current is callback:
            self.deselect_all_launcher = None

    def configure_parent_child_constraint_launcher(self, callback):
        self.parent_child_constraint_launcher = callback

    def clear_parent_child_constraint_launcher(self, callback=None):
        current = getattr(self, "parent_child_constraint_launcher", None)
        if callback is None or current is callback:
            self.parent_child_constraint_launcher = None

    def configure_parent_child_manage_launcher(self, callback):
        self.parent_child_manage_launcher = callback

    def clear_parent_child_manage_launcher(self, callback=None):
        current = getattr(self, "parent_child_manage_launcher", None)
        if callback is None or current is callback:
            self.parent_child_manage_launcher = None

    def configure_parent_child_key_offset_launcher(self, callback):
        self.parent_child_key_offset_launcher = callback

    def clear_parent_child_key_offset_launcher(self, callback=None):
        current = getattr(self, "parent_child_key_offset_launcher", None)
        if callback is None or current is callback:
            self.parent_child_key_offset_launcher = None

    def configure_fcurve_flatten_launcher(self, callback):
        self.fcurve_flatten_launcher = callback

    def clear_fcurve_flatten_launcher(self, callback=None):
        current = getattr(self, "fcurve_flatten_launcher", None)
        if callback is None or current is callback:
            self.fcurve_flatten_launcher = None

    def configure_fcurve_warp_launcher(self, callback):
        self.fcurve_warp_launcher = callback

    def clear_fcurve_warp_launcher(self, callback=None):
        current = getattr(self, "fcurve_warp_launcher", None)
        if callback is None or current is callback:
            self.fcurve_warp_launcher = None

    def configure_motion_path_launcher(self, callback):
        self.motion_path_launcher = callback

    def clear_motion_path_launcher(self, callback=None):
        current = getattr(self, "motion_path_launcher", None)
        if callback is None or current is callback:
            self.motion_path_launcher = None

    @staticmethod
    def _surface_win32_mapping(surface):
        """Return (root_hwnd, win32_client_rect, qt_client_rect) without calling winId().

        IMPORTANT: Never call QWidget.winId() on an alien child widget (especially
        MotionBuilder's QOpenGLWidget panes like ViewerWithRightBar). Doing so forces
        Qt to promote the widget and its ancestors to native Win32 child windows
        (WA_NativeWindow), which permanently breaks sibling QOpenGLWidget overlay/marquee
        rendering (e.g. the FCurves selection box) for the lifetime of Mainboard.
        Read-only internalWinId() on the already-native top-level window is safe.
        """
        if surface is None or os.name != "nt":
            return 0, None, None
        window_fn = getattr(surface, "window", None)
        top_win = None
        if callable(window_fn):
            try:
                top_win = window_fn()
            except Exception:
                top_win = None
        if top_win is None:
            return 0, None, None
        internal_id_fn = getattr(top_win, "internalWinId", None)
        if not callable(internal_id_fn):
            return 0, None, None
        try:
            root_hwnd = int(internal_id_fn())
        except Exception:
            return 0, None, None
        if not root_hwnd:
            return 0, None, None
        try:
            import ctypes
            from ctypes import wintypes

            user32 = ctypes.windll.user32
            client_rect = wintypes.RECT()
            origin = wintypes.POINT(0, 0)
            has_client = bool(
                user32.GetClientRect(
                    wintypes.HWND(root_hwnd),
                    ctypes.byref(client_rect),
                )
            )
            has_origin = bool(
                user32.ClientToScreen(
                    wintypes.HWND(root_hwnd),
                    ctypes.byref(origin),
                )
            )
            if not (has_client and has_origin):
                return root_hwnd, None, None
            win32_rect = (
                float(origin.x + client_rect.left),
                float(origin.y + client_rect.top),
                float(origin.x + client_rect.right),
                float(origin.y + client_rect.bottom),
            )
            qt_rect = None
            try:
                qrect = top_win.rect()
                top_left = top_win.mapToGlobal(qrect.topLeft())
                qw = float(qrect.width())
                qh = float(qrect.height())
                if qw > 0.0 and qh > 0.0:
                    qt_rect = (
                        float(top_left.x()),
                        float(top_left.y()),
                        qw,
                        qh,
                    )
            except Exception:
                qt_rect = None
            return root_hwnd, win32_rect, qt_rect
        except Exception:
            return root_hwnd, None, None

    def _resolve_owner_wheel_scope(self):
        if self.owner is None:
            return None, None, 0
        scope_fn = getattr(self.owner, "native_wheel_scope_rects", None)
        if not callable(scope_fn):
            return None, None, 0
        try:
            raw_rects = scope_fn()
        except Exception:
            return None, None, 0
        if raw_rects is None:
            return None, None, 0
        logical_bounds = []
        for item in raw_rects:
            if item is None or len(item) < 4:
                continue
            rx, ry, rw, rh = (
                float(item[0]),
                float(item[1]),
                float(item[2]),
                float(item[3]),
            )
            if rw <= 0.0 or rh <= 0.0:
                continue
            logical_bounds.append((rx, ry, rx + rw, ry + rh))
        if not logical_bounds:
            return (), (), 0
        root_hwnd, win32_rect, qt_rect = self._surface_win32_mapping(self.surface)
        if win32_rect is not None and qt_rect is not None:
            wx0, wy0, wx1, wy1 = win32_rect
            qx0, qy0, qw, qh = qt_rect
            sx = (wx1 - wx0) / qw if qw > 0.0 else 1.0
            sy = (wy1 - wy0) / qh if qh > 0.0 else 1.0
            phys_bounds = tuple(
                (
                    wx0 + (x0 - qx0) * sx,
                    wy0 + (y0 - qy0) * sy,
                    wx0 + (x1 - qx0) * sx,
                    wy0 + (y1 - qy0) * sy,
                )
                for (x0, y0, x1, y1) in logical_bounds
            )
        else:
            phys_bounds = tuple(logical_bounds)
        return phys_bounds, tuple(logical_bounds), int(root_hwnd)

    def _update_owner_wheel_mode(self):
        lock = getattr(self, "_native_wheel_lock", None)
        if lock is None:
            return
        handles_wheel = bool(getattr(self.owner, "handles_wheel", False))
        requires_shift = bool(
            getattr(self.owner, "wheel_requires_shift", False)
        )
        new_mode = None
        if handles_wheel:
            new_mode = "shift" if requires_shift else "all"
        exclusive = bool(handles_wheel and getattr(self.owner, "wheel_exclusive", False))
        if new_mode is not None:
            phys_rects, logical_rects, root_hwnd = self._resolve_owner_wheel_scope()
        else:
            phys_rects, logical_rects, root_hwnd = None, None, 0
        with lock:
            self._owner_wheel_mode = new_mode
            self._owner_wheel_exclusive = exclusive
            self._owner_wheel_rects = phys_rects
            self._owner_wheel_logical_rects = logical_rects
            self._owner_wheel_root_hwnd = root_hwnd
            has_observers = bool(self._native_wheel_observers)
        if new_mode is not None:
            self._ensure_native_wheel_capture()
        elif not has_observers:
            self._stop_native_wheel_capture()

    def refresh_owner_wheel_mode(self, owner):
        if self.owner is owner:
            self._update_owner_wheel_mode()

    def owner_claims_exclusive_wheel(self, cursor_pt=None):
        if self.owner is None or not getattr(self, "_owner_wheel_exclusive", False):
            return False
        logical_rects = getattr(self, "_owner_wheel_logical_rects", None)
        if logical_rects is None:
            return True
        if len(logical_rects) == 0:
            return False
        pt = cursor_pt
        if pt is None:
            try:
                pt = self.cursor_position()
            except Exception:
                pt = None
        if pt is None:
            return True
        px, py = float(pt[0]), float(pt[1])
        return any(
            x0 <= px <= x1 and y0 <= py <= y1
            for (x0, y0, x1, y1) in logical_rects
        )

    def has_active_owner(self):
        return bool(self.owner is not None and self.callback is not None)

    def claim(self, owner, callback, cancel_callback, surface=None):
        if self.owner is not None and self.owner is not owner:
            previous_cancel = self.cancel_callback
            if callable(previous_cancel):
                previous_cancel()
        self.owner = owner
        self.callback = callback
        self.cancel_callback = cancel_callback
        self.surface = surface
        self._update_owner_wheel_mode()

    def rebind_surface(self, owner, surface):
        if self.owner is owner and surface is not None:
            self.surface = surface
            self._update_owner_wheel_mode()
            return True
        return False

    def release(self, owner):
        if self.owner is not owner:
            return
        surface = self.surface
        self.owner = None
        self.callback = None
        self.cancel_callback = None
        self.surface = None
        self._queue = []
        self._drain_scheduled = False
        self._update_owner_wheel_mode()
        self.release_captures(surface)

    @staticmethod
    def _release_widget_grab(widget, method_name):
        if widget is None:
            return False
        method = getattr(widget, method_name, None)
        if not callable(method):
            return False
        try:
            method()
            return True
        except Exception:
            return False

    def _grabber(self, method_name):
        application = getattr(self.QtWidgets, "QApplication", None)
        method = getattr(application, method_name, None)
        if callable(method):
            try:
                return method()
            except Exception:
                pass
        try:
            instance = application.instance()
        except Exception:
            instance = None
        method = getattr(instance, method_name, None)
        if callable(method):
            try:
                return method()
            except Exception:
                pass
        widget_class = getattr(self.QtWidgets, "QWidget", None)
        method = getattr(widget_class, method_name, None)
        if callable(method):
            try:
                return method()
            except Exception:
                pass
        return None

    def _release_native_capture(self):
        callback = getattr(self, "_native_capture_releaser", None)
        if callable(callback):
            try:
                callback()
                return True
            except Exception:
                return False
        try:
            import ctypes

            ctypes.windll.user32.ReleaseCapture()
            return True
        except Exception:
            return False

    def release_captures(self, surface=None):
        mouse_grabber = self._grabber("mouseGrabber")
        keyboard_grabber = self._grabber("keyboardGrabber")
        self._release_widget_grab(mouse_grabber, "releaseMouse")
        self._release_widget_grab(keyboard_grabber, "releaseKeyboard")

        # Qt can lose track of a native Win32 capture owned by MotionBuilder's
        # viewport. Releasing it is what makes the next camera gesture native.
        self._release_native_capture()

    def force_release(self):
        surface = self.surface
        self.owner = None
        self.callback = None
        self.cancel_callback = None
        self.surface = None
        self._queue = []
        self._drain_scheduled = False
        self._update_owner_wheel_mode()
        self.release_captures(surface)

    def arm_terminal_guard(self, button):
        if str(button).lower() != "right":
            return
        self._guard_context_menu_until = time.perf_counter() + 0.25
        expected = self._guard_context_menu_until

        def clear():
            if self._guard_context_menu_until == expected:
                self._guard_context_menu_until = 0.0

        self.QtCore.QTimer.singleShot(250, clear)

    def cursor_position(self):
        position = self.QtGui.QCursor.pos()
        return float(position.x()), float(position.y())

    @staticmethod
    def _enum(container, nested_name, name):
        nested = getattr(container, nested_name, container)
        return getattr(nested, name, None)

    def _modifier_down(self, modifiers, name):
        value = self._enum(
            self.QtCore.Qt,
            "KeyboardModifier",
            name,
        )
        return bool(value is not None and modifiers & value)

    def _button_name(self, button):
        left = self._enum(self.QtCore.Qt, "MouseButton", "LeftButton")
        right = self._enum(self.QtCore.Qt, "MouseButton", "RightButton")
        middle = self._enum(self.QtCore.Qt, "MouseButton", "MiddleButton")
        if button == left:
            return "left"
        if button == right:
            return "right"
        if middle is not None and button == middle:
            return "middle"
        return "other"

    def _key_name(self, event):
        try:
            key_value = int(event.key())
        except Exception:
            key_value = 0
        if key_value in self.KEY_NAMES:
            return self.KEY_NAMES[key_value]
        if 0x20 <= key_value <= 0x7E:
            char = chr(key_value).upper()
            if char == ".":
                return "PERIOD"
            if char == "-":
                return "MINUS"
            return char
        try:
            text = str(event.text() or "")
        except Exception:
            text = ""
        if len(text) == 1 and text.isprintable():
            if text == ".":
                return "PERIOD"
            if text == "-":
                return "MINUS"
            return text.upper()
        return str(key_value)

    def _payload(self, event_type, event):
        modifiers = None
        if event_type == "wheel":
            ev_mods = getattr(event, "modifiers", None)
            if callable(ev_mods):
                try:
                    modifiers = ev_mods()
                except Exception:
                    modifiers = None
        if modifiers is None:
            modifiers = self.QtWidgets.QApplication.keyboardModifiers()
        payload = {
            "type": event_type,
            "cursor": self.cursor_position(),
            "shift": self._modifier_down(modifiers, "ShiftModifier"),
            "control": self._modifier_down(
                modifiers,
                "ControlModifier",
            ),
            "alt": self._modifier_down(modifiers, "AltModifier"),
            "meta": self._modifier_down(modifiers, "MetaModifier"),
            "keypad": self._modifier_down(modifiers, "KeypadModifier"),
            "key": None,
            "text": "",
            "button": None,
            "auto_repeat": False,
        }
        if event_type.startswith("key_"):
            payload["key"] = self._key_name(event)
            try:
                payload["text"] = str(event.text() or "")
            except Exception:
                pass
            try:
                payload["auto_repeat"] = bool(event.isAutoRepeat())
            except Exception:
                pass
        elif event_type.startswith("mouse_"):
            try:
                payload["button"] = self._button_name(event.button())
            except Exception:
                payload["button"] = "other"
            if event_type == "mouse_move":
                try:
                    no_btn = self._enum(self.QtCore.Qt, "MouseButton", "NoButton")
                    buttons = event.buttons()
                    if no_btn is not None:
                        payload["any_button_down"] = bool(buttons != no_btn)
                except Exception:
                    pass
        elif event_type == "wheel":
            try:
                angle_delta = event.angleDelta()
                payload["wheel_delta"] = int(
                    angle_delta.y() or angle_delta.x()
                )
            except Exception:
                try:
                    payload["wheel_delta"] = int(event.delta())
                except Exception:
                    payload["wheel_delta"] = 0
        return payload

    def _shortcut_focus_is_blocked(self):
        application = getattr(self.QtWidgets, "QApplication", None)
        instance = None
        try:
            instance = application.instance()
        except Exception:
            pass

        for owner in (application, instance):
            if owner is None:
                continue
            for method_name in ("activeModalWidget", "activePopupWidget"):
                method = getattr(owner, method_name, None)
                if not callable(method):
                    continue
                try:
                    if method() is not None:
                        return True
                except Exception:
                    pass

        focus_widget = None
        for owner in (application, instance):
            method = getattr(owner, "focusWidget", None)
            if not callable(method):
                continue
            try:
                focus_widget = method()
            except Exception:
                focus_widget = None
            if focus_widget is not None:
                break
        if focus_widget is None:
            return False

        for class_name in (
            "QLineEdit",
            "QTextEdit",
            "QPlainTextEdit",
            "QAbstractSpinBox",
            "QComboBox",
            "QKeySequenceEdit",
        ):
            widget_class = getattr(self.QtWidgets, class_name, None)
            if widget_class is None:
                continue
            try:
                if isinstance(focus_widget, widget_class):
                    return True
            except Exception:
                pass
        return False

    def _try_character_keying_launcher(self, event):
        callback = getattr(self, "character_keying_launcher", None)
        if not callable(callback):
            return False
        payload = self._payload("key_press", event)
        if (
            payload.get("auto_repeat")
            or payload.get("shift")
            or payload.get("control")
            or payload.get("alt")
            or payload.get("meta")
            or payload.get("keypad")
            or payload.get("key") not in ("1", "2", "3")
            or self._shortcut_focus_is_blocked()
        ):
            return False
        try:
            result = callback(payload["key"], payload)
        except Exception:
            return False
        return result is not None and result is not False

    def _try_timeline_navigation_launcher(self, event):
        callback = getattr(self, "timeline_navigation_launcher", None)
        if not callable(callback):
            return False
        payload = self._payload("key_press", event)
        is_shift_or_control_arrow = (
            not payload.get("alt")
            and (payload.get("shift") or payload.get("control"))
            and not (payload.get("shift") and payload.get("control"))
        )
        is_alt_take_switch = (
            payload.get("alt")
            and not payload.get("shift")
            and not payload.get("control")
            and payload.get("key") in ("UP", "DOWN")
        )
        if (
            payload.get("auto_repeat")
            or payload.get("meta")
            or payload.get("keypad")
            or payload.get("key") not in ("UP", "DOWN", "LEFT", "RIGHT", "M")
            or not (is_shift_or_control_arrow or is_alt_take_switch)
            or self._shortcut_focus_is_blocked()
        ):
            return False
        try:
            result = callback(payload)
        except Exception:
            return False
        return result is not None and result is not False

    def _try_reference_mode_launcher(self, event):
        callback = getattr(self, "reference_mode_launcher", None)
        if not callable(callback):
            return False
        payload = self._payload("key_press", event)
        if (
            payload.get("auto_repeat")
            or payload.get("shift")
            or payload.get("control")
            or payload.get("alt")
            or payload.get("meta")
            or payload.get("keypad")
            or payload.get("key") != "X"
            or self._shortcut_focus_is_blocked()
        ):
            return False
        try:
            result = callback(payload)
        except Exception:
            return False
        return result is not None and result is not False

    def _try_playback_frame_mode_launcher(self, event):
        callback = getattr(self, "playback_frame_mode_launcher", None)
        if not callable(callback):
            return False
        payload = self._payload("key_press", event)
        if (
            payload.get("auto_repeat")
            or payload.get("shift")
            or payload.get("control")
            or payload.get("alt")
            or payload.get("meta")
            or payload.get("keypad")
            or payload.get("key") != "`"
            or self._shortcut_focus_is_blocked()
        ):
            return False
        try:
            result = callback(payload)
        except Exception:
            return False
        return result is not None and result is not False

    def _try_viewer_display_menu_launcher(self, event):
        callback = getattr(self, "viewer_display_menu_launcher", None)
        if not callable(callback):
            return False
        payload = self._payload("key_press", event)
        if (
            payload.get("auto_repeat")
            or payload.get("shift")
            or payload.get("control")
            or payload.get("alt")
            or payload.get("meta")
            or payload.get("keypad")
            or payload.get("key") != "Z"
            or self._shortcut_focus_is_blocked()
        ):
            return False
        try:
            result = callback(payload)
        except Exception:
            return False
        return result is not None and result is not False

    def _try_deselect_all_launcher(self, event):
        callback = getattr(self, "deselect_all_launcher", None)
        if not callable(callback):
            return False
        payload = self._payload("key_press", event)
        binding = "A"
        try:
            from .features.deselect_all import FEATURE_ID
            manager = getattr(getattr(self, "_context", None), "manager", None)
            if manager is None:
                manager = getattr(getattr(self, "_context", None), "_manager", None)
            if manager is not None and hasattr(manager, "binding"):
                configured = manager.binding(FEATURE_ID)
                if configured:
                    binding = str(configured).strip()
        except Exception:
            binding = "A"

        key = str(payload.get("key") or "")
        if (
            payload.get("auto_repeat")
            or payload.get("shift")
            or payload.get("control")
            or payload.get("alt")
            or payload.get("meta")
            or payload.get("keypad")
            or key.upper() != binding.upper()
            or self._shortcut_focus_is_blocked()
        ):
            return False
        try:
            hovered = getattr(getattr(self, "_context", None), "ui_context", {}).get("hovered_widget")
            if hovered is None:
                runtime_obj = getattr(getattr(self, "_context", None), "_runtime", None)
                if runtime_obj is not None and hasattr(runtime_obj, "ui"):
                    hovered = getattr(runtime_obj.ui, "hovered_widget", None)
            if hovered is not None and hasattr(hovered, "setFocus"):
                hovered.setFocus()
        except Exception:
            pass

        try:
            result = callback(payload)
        except Exception:
            return False

        return result is not None and result is not False

    @staticmethod
    def _matches_mobu_binding(payload, binding_text):
        """Return True if a key_press payload matches a MotionBuilder binding."""
        if not binding_text:
            return False
        key = str(payload.get("key") or "").upper()
        if not key:
            return False
        ctrl = bool(payload.get("control"))
        shift = bool(payload.get("shift"))
        alt = bool(payload.get("alt"))
        modifier_map = {
            "NONE": (False, False, False),
            "CTRL": (True, False, False),
            "SHFT": (False, True, False),
            "ALT": (False, False, True),
            "CTSH": (True, True, False),
            "ALSH": (False, True, True),
            "CTAL": (True, False, True),
        }
        for part in str(binding_text).split("|"):
            token = part.strip().upper()
            if not (token.startswith("{") and token.endswith("}")):
                continue
            body = token[1:-1]
            if ":" not in body:
                continue
            mod_part, key_part = body.split(":", 1)
            expected_mods = modifier_map.get(mod_part.strip())
            if expected_mods is None:
                continue
            if "*" in key_part:
                bind_key, edge = key_part.split("*", 1)
                if edge.strip() != "DN":
                    continue
            else:
                bind_key = key_part
            if bind_key.strip() == key and (ctrl, shift, alt) == expected_mods:
                return True
        return False

    def _try_binding_launcher(self, attr_name, feature_id, default_binding, event):
        callback = getattr(self, attr_name, None)
        if not callable(callback):
            return False
        payload = self._payload("key_press", event)
        if (
            payload.get("auto_repeat")
            or payload.get("meta")
            or payload.get("keypad")
            or self._shortcut_focus_is_blocked()
        ):
            return False
        binding = default_binding
        try:
            manager = getattr(builtins, "_motionbuilder_tools_manager", None)
            if manager is not None and hasattr(manager, "binding"):
                configured = manager.binding(feature_id)
                if configured is not None:
                    binding = str(configured).strip()
        except Exception:
            binding = default_binding
        if not self._matches_mobu_binding(payload, binding):
            return False
        try:
            result = callback(payload)
        except Exception:
            return False
        return result is not None and result is not False

    def _try_parent_child_constraint_launcher(self, event):
        return self._try_binding_launcher(
            "parent_child_constraint_launcher",
            "objects.parent_child_constraint",
            "{CTRL:P*DN}",
            event,
        )

    def _try_parent_child_manage_launcher(self, event):
        return self._try_binding_launcher(
            "parent_child_manage_launcher",
            "objects.parent_child_manage",
            "{ALT:P*DN}",
            event,
        )

    def _try_parent_child_key_offset_launcher(self, event):
        callback = getattr(self, "parent_child_key_offset_launcher", None)
        if not callable(callback):
            return False
        payload = self._payload("key_release", event)
        if (
            payload.get("auto_repeat")
            or payload.get("control")
            or payload.get("shift")
            or payload.get("alt")
            or payload.get("meta")
            or payload.get("keypad")
            or str(payload.get("key") or "").upper() not in ("I", "TAB")
            or self._shortcut_focus_is_blocked()
        ):
            return False
        try:
            manager = getattr(builtins, "_motionbuilder_tools_manager", None)
            runtime_obj = getattr(manager, "runtime", None) if manager is not None else None
            ui_service = getattr(runtime_obj, "ui", None) if runtime_obj is not None else None
            if ui_service is not None and hasattr(ui_service, "snapshot"):
                hovered = str(ui_service.snapshot().get("hovered") or "").lower()
                if hovered == "fcurve":
                    return False
        except Exception:
            pass
        try:
            return bool(callback(payload))
        except Exception:
            return False

    @staticmethod
    def _event_global_cursor(event):
        for method_name in ("globalPosition", "globalPos"):
            method = getattr(event, method_name, None)
            if not callable(method):
                continue
            try:
                point = method()
                return float(point.x()), float(point.y())
            except Exception:
                pass
        return None

    def _remember_mouse_cursor(self, event):
        cursor = self._event_global_cursor(event)
        if cursor is not None:
            self._last_mouse_cursor = cursor

    def _try_fcurve_flatten_launcher(self, event):
        callback = getattr(self, "fcurve_flatten_launcher", None)
        if not callable(callback):
            return False
        payload = self._payload("key_press", event)
        launch_cursor = getattr(self, "_last_mouse_cursor", None)
        if launch_cursor is not None:
            payload["cursor"] = launch_cursor
        if (
            payload.get("auto_repeat")
            or not payload.get("shift")
            or payload.get("control")
            or payload.get("alt")
            or payload.get("meta")
            or payload.get("keypad")
            or str(payload.get("key") or "").upper() != "V"
            or self._shortcut_focus_is_blocked()
        ):
            return False
        try:
            result = callback(payload)
        except Exception:
            return False
        return result is not None and result is not False

    def _try_fcurve_warp_launcher(self, event):
        callback = getattr(self, "fcurve_warp_launcher", None)
        if not callable(callback):
            return False
        payload = self._payload("key_press", event)
        launch_cursor = getattr(self, "_last_mouse_cursor", None)
        if launch_cursor is not None:
            payload["cursor"] = launch_cursor
        if (
            payload.get("auto_repeat")
            or not payload.get("shift")
            or payload.get("control")
            or payload.get("alt")
            or payload.get("meta")
            or payload.get("keypad")
            or str(payload.get("key") or "").upper() != "W"
            or self._shortcut_focus_is_blocked()
        ):
            return False
        try:
            result = callback(payload)
        except Exception:
            return False
        return result is not None and result is not False

    def _try_motion_path_launcher(self, event):
        callback = getattr(self, "motion_path_launcher", None)
        if not callable(callback):
            return False
        payload = self._payload("key_press", event)
        launch_cursor = getattr(self, "_last_mouse_cursor", None)
        if launch_cursor is not None:
            payload["cursor"] = launch_cursor
        if (
            payload.get("auto_repeat")
            or not payload.get("shift")
            or payload.get("control")
            or payload.get("alt")
            or payload.get("meta")
            or payload.get("keypad")
            or str(payload.get("key") or "").upper() != "M"
            or self._shortcut_focus_is_blocked()
        ):
            return False
        try:
            result = callback(payload)
        except Exception:
            return False
        return result is not None and result is not False

    def _try_bundle_shortcut_launcher(self, event):
        callback = getattr(self, "bundle_shortcut_launcher", None)
        if not callable(callback):
            return False
        payload = self._payload("key_press", event)
        if (
            payload.get("auto_repeat")
            or payload.get("meta")
            or payload.get("keypad")
            or self._shortcut_focus_is_blocked()
        ):
            return False
        try:
            result = callback(payload)
        except Exception:
            return False
        return result is not None and result is not False

    def _try_transform_launcher(self, event):
        callback = getattr(self, "transform_launcher", None)
        if not callable(callback):
            return False
        payload = self._payload("key_press", event)
        launch_cursor = getattr(self, "_last_mouse_cursor", None)
        if launch_cursor is not None:
            payload["cursor"] = launch_cursor
        if (
            payload.get("auto_repeat")
            or payload.get("shift")
            or payload.get("control")
            or payload.get("alt")
            or payload.get("key") not in ("G", "R", "S")
        ):
            return False
        try:
            result = callback(payload["key"], payload)
        except Exception:
            return False
        return result is not None and result is not False

    def _qt_event_mapping(self):
        qt_core = getattr(self, "QtCore", None)
        cache = getattr(self, "_qt_event_mapping_cache", None)
        if cache is not None and cache[0] is qt_core:
            return cache[1]
        if qt_core is None:
            return {}
        qevent = qt_core.QEvent
        qevent_type = getattr(qevent, "Type", qevent)

        def event_value(name):
            return getattr(qevent_type, name, getattr(qevent, name, None))

        mapping = {}
        for qt_name, action_name in (
            ("MouseMove", "mouse_move"),
            ("MouseButtonPress", "mouse_press"),
            ("MouseButtonDblClick", "mouse_press"),
            ("MouseButtonRelease", "mouse_release"),
            ("KeyPress", "key_press"),
            ("KeyRelease", "key_release"),
            ("ContextMenu", "context_menu"),
            ("Wheel", "wheel"),
        ):
            value = event_value(qt_name)
            if value is not None:
                mapping[value] = action_name
        self._qt_event_mapping_cache = (qt_core, mapping)
        return mapping

    def _popup_or_modal_active(self):
        application = getattr(self.QtWidgets, "QApplication", None)
        if application is None:
            return False
        instance = None
        try:
            instance = application.instance()
        except Exception:
            pass
        for owner in (application, instance):
            if owner is None:
                continue
            for method_name in ("activeModalWidget", "activePopupWidget"):
                method = getattr(owner, method_name, None)
                if not callable(method):
                    continue
                try:
                    if method() is not None:
                        return True
                except Exception:
                    pass
        return False

    def _is_outside_surface_window(self, watched):
        if watched is None or self.surface is None:
            return False
        try:
            watched_win = watched.window()
            surface_win = self.surface.window()
            if watched_win is None or surface_win is None:
                return False
            return watched_win is not surface_win
        except Exception:
            return False

    def _enrich_owner_payload(self, payload, event_type, watched):
        payload["popup_or_modal"] = self._popup_or_modal_active()
        payload["outside_surface_window"] = self._is_outside_surface_window(watched)
        if event_type in ("key_press", "key_release"):
            payload["focus_blocked"] = self._shortcut_focus_is_blocked()
        else:
            payload["focus_blocked"] = False
        return payload

    def handle_qt_event(self, watched, event):
        event_type = self._qt_event_mapping().get(event.type())
        if event_type is None:
            return False
        if (
            event_type == "context_menu"
            and time.perf_counter() < self._guard_context_menu_until
        ):
            return True
        if event_type.startswith("mouse_"):
            self._remember_mouse_cursor(event)
        if self.callback is None:
            if event_type not in ("key_press", "key_release"):
                return False
            if (
                event_type == "key_press"
                and self._try_character_keying_launcher(event)
            ):
                return True
            if (
                event_type == "key_press"
                and self._try_timeline_navigation_launcher(event)
            ):
                return True
            if (
                event_type == "key_press"
                and self._try_reference_mode_launcher(event)
            ):
                return True
            if (
                event_type == "key_press"
                and self._try_playback_frame_mode_launcher(event)
            ):
                return True
            if (
                event_type == "key_press"
                and self._try_viewer_display_menu_launcher(event)
            ):
                return True
            if (
                event_type == "key_press"
                and self._try_deselect_all_launcher(event)
            ):
                return True
            if (
                event_type == "key_press"
                and self._try_parent_child_constraint_launcher(event)
            ):
                return True
            if (
                event_type == "key_press"
                and self._try_parent_child_manage_launcher(event)
            ):
                return True
            if (
                event_type == "key_press"
                and self._try_fcurve_flatten_launcher(event)
            ):
                return True
            if (
                event_type == "key_press"
                and self._try_fcurve_warp_launcher(event)
            ):
                return True
            if (
                event_type == "key_press"
                and self._try_motion_path_launcher(event)
            ):
                return True
            if (
                event_type == "key_press"
                and self._try_transform_launcher(event)
            ):
                return True
            if (
                event_type == "key_press"
                and self._try_bundle_shortcut_launcher(event)
            ):
                return True
            if (
                event_type == "key_release"
                and self._try_parent_child_key_offset_launcher(event)
            ):
                return True
            return False
        payload = self._enrich_owner_payload(
            self._payload(event_type, event),
            event_type,
            watched,
        )
        if event_type == "wheel" and not getattr(
            self.owner,
            "handles_wheel",
            False,
        ):
            return False
        pass_through = getattr(self.owner, "should_pass_through", None)
        if callable(pass_through) and pass_through(payload):
            return False
        if (
            event_type == "wheel"
            and getattr(self, "_owner_wheel_mode", None) is not None
            and (
                time.perf_counter()
                - getattr(self, "_last_owner_native_wheel_time", 0.0)
            ) < 0.08
        ):
            return True
        if event_type == "mouse_move" and self._queue:
            if self._queue[-1].get("type") == "mouse_move":
                self._queue[-1] = payload
            else:
                self._queue.append(payload)
        else:
            self._queue.append(payload)
        self._schedule_drain()
        if event_type == "key_release":
            invocation = dict(
                getattr(self.owner, "invocation", {}) or {}
            )
            launcher_key = str(
                invocation.get("launcher_key") or ""
            ).upper()
            released_key = str(payload.get("key") or "").upper()
            if (
                (launcher_key and released_key == launcher_key)
                or released_key in (
                    "SHIFT",
                    "CONTROL",
                    "CTRL",
                    "ALT",
                    "META",
                    "D",
                    "G",
                    "R",
                    "S",
                    "X",
                    "Y",
                    "Z",
                )
            ):
                return False
        return True

    def _schedule_drain(self):
        if self._drain_scheduled:
            return
        self._drain_scheduled = True
        self.QtCore.QTimer.singleShot(0, self.drain)

    def drain(self):
        self._drain_scheduled = False
        queue, self._queue = self._queue, []
        callback = self.callback
        for payload in queue:
            if callback is None or callback is not self.callback:
                break
            try:
                callback(payload)
            except Exception:
                cancel = self.cancel_callback
                if callable(cancel):
                    try:
                        cancel()
                    except Exception:
                        pass
                break

    def is_key_down(self, key_name):
        virtual_key = self.VIRTUAL_KEYS.get(str(key_name).upper())
        if virtual_key is None:
            return False
        try:
            import ctypes

            return bool(
                ctypes.windll.user32.GetAsyncKeyState(virtual_key) & 0x8000
            )
        except Exception:
            return False

    @staticmethod
    def pressed_virtual_keys():
        """Return physical keyboard keys currently down, excluding mice."""
        try:
            import ctypes

            user32 = ctypes.windll.user32
            mouse_keys = {0x01, 0x02, 0x04, 0x05, 0x06}
            return tuple(
                virtual_key
                for virtual_key in range(0x08, 0xFF)
                if virtual_key not in mouse_keys
                and user32.GetAsyncKeyState(virtual_key) & 0x8000
            )
        except Exception:
            return ()

    @staticmethod
    def virtual_keys_are_down(virtual_keys):
        try:
            import ctypes

            user32 = ctypes.windll.user32
            return any(
                user32.GetAsyncKeyState(int(virtual_key)) & 0x8000
                for virtual_key in virtual_keys
            )
        except Exception:
            return False

    def mouse_button_down(self, button):
        return self.is_key_down(str(button).upper())

    def stop(self):
        if callable(self.cancel_callback):
            try:
                self.cancel_callback()
            except Exception:
                pass
        self.force_release()
        self._native_wheel_started = False
        self._stop_native_wheel_capture(clear_observers=True)
        self._guard_context_menu_until = 0.0
        self.character_keying_launcher = None
        self.timeline_navigation_launcher = None
        self.reference_mode_launcher = None
        self.viewer_display_menu_launcher = None
        self.playback_frame_mode_launcher = None
        self.parent_child_constraint_launcher = None
        self.parent_child_manage_launcher = None
        self.parent_child_key_offset_launcher = None
        self.fcurve_flatten_launcher = None
        self.fcurve_warp_launcher = None


        self.motion_path_launcher = None


class OverlayCoordinator(object):
    CURSOR_OVERRIDE_SCAN_LIMIT = 64

    def __init__(
        self,
        diagnostics=None,
        overlay=None,
        cursor=None,
        qt_core=None,
        qt_widgets=None,
        blank_cursor=None,
        slider_cursor=None,
    ):
        try:
            from .interactions.cursor_overlay import (
                InteractionOverlay,
                load_blank_cursor,
                load_move_cursor,
            )
        except ImportError:
            InteractionOverlay = None
            load_blank_cursor = None
            load_move_cursor = None

        if qt_core is None or qt_widgets is None:
            default_core, default_widgets = _qt_modules()
            qt_core = qt_core or default_core
            qt_widgets = qt_widgets or default_widgets
        self.QtCore = qt_core
        self.QtWidgets = qt_widgets
        self.diagnostics = diagnostics
        self.owner = None
        if overlay is not None:
            self.overlay = overlay
        elif InteractionOverlay is not None:
            self.overlay = InteractionOverlay()
        else:
            self.overlay = None
        if cursor is not None:
            self.default_cursor = cursor
        elif load_move_cursor is not None:
            self.default_cursor = load_move_cursor()
        else:
            self.default_cursor = None
        self.cursor = self.default_cursor
        self.cursor_style = None
        if blank_cursor is not None:
            self._blank_cursor = blank_cursor
        elif load_blank_cursor is not None:
            self._blank_cursor = load_blank_cursor()
        else:
            self._blank_cursor = None
        self.cursor_owner = None
        self._slider_cursor = slider_cursor
        self.cursor_surface = None
        self.surface_previous_cursor = None
        self.surface_had_explicit_cursor = None
        self.override_active = False
        self.override_baseline = ()
        self.override_baseline_captured = False
        self.cursor_cleanup_generation = 0

    def _get_slider_cursor(self):
        if self._slider_cursor is None:
            from .interactions.cursor_overlay import load_slider_cursor

            try:
                self._slider_cursor = load_slider_cursor()
            except Exception:
                return self.default_cursor
        return self._slider_cursor

    def _cursor_for_style(self, style):
        normalized = str(style or "").lower()
        if normalized == "slider":
            return self._get_slider_cursor()
        if normalized not in ("rotate", "scale", "brush"):
            return self.default_cursor
        return self._blank_cursor

    def _set_overlay_cursor_style(self, style):
        callback = getattr(self.overlay, "set_cursor_style", None)
        if callable(callback):
            callback(style)

    def _record(self, event, owner=None, **data):
        if self.diagnostics is None:
            return
        self.diagnostics.record(
            event,
            getattr(owner, "feature_id", None),
            **data
        )

    @staticmethod
    def _cursor_signature(cursor):
        if cursor is None:
            return None
        try:
            pixmap = cursor.pixmap()
            if pixmap is not None and not pixmap.isNull():
                hotspot = cursor.hotSpot()
                return (
                    "pixmap",
                    int(pixmap.cacheKey()),
                    int(pixmap.width()),
                    int(pixmap.height()),
                    int(hotspot.x()),
                    int(hotspot.y()),
                )
        except Exception:
            pass
        try:
            shape = cursor.shape()
            try:
                value = int(shape)
            except (TypeError, ValueError):
                value = int(shape.value)
            return ("shape", value)
        except Exception:
            return ("object", id(cursor))

    def _cursor_matches(self, actual):
        return self._cursors_equivalent(actual, self.cursor)

    def _cursors_equivalent(self, actual, expected):
        actual_signature = self._cursor_signature(actual)
        expected_signature = self._cursor_signature(expected)
        if actual_signature == expected_signature:
            return actual_signature is not None
        if actual is None or expected is None:
            return False
        try:
            actual_pixmap = actual.pixmap()
            expected_pixmap = expected.pixmap()
            if (
                actual_pixmap is None
                or expected_pixmap is None
                or actual_pixmap.isNull()
                or expected_pixmap.isNull()
                or actual_pixmap.width() != expected_pixmap.width()
                or actual_pixmap.height() != expected_pixmap.height()
                or actual.hotSpot() != expected.hotSpot()
            ):
                return False
            return actual_pixmap.toImage() == expected_pixmap.toImage()
        except Exception:
            return False

    def _is_manager_cursor(self, cursor):
        return any(
            self._cursors_equivalent(cursor, candidate)
            for candidate in (
                self.default_cursor,
                self._blank_cursor,
                self._slider_cursor,
            )
            if candidate is not None
        )

    def _surface_cursor_matches(self, surface):
        if surface is None:
            return False
        try:
            return self._cursor_matches(surface.cursor())
        except Exception:
            return False

    def _application(self):
        return self.QtWidgets.QApplication.instance()

    def _active_override_cursor(self):
        try:
            return self.QtWidgets.QApplication.overrideCursor()
        except Exception:
            return None

    def _surface_has_explicit_cursor(self, surface):
        if surface is None:
            return None
        try:
            attributes = getattr(
                self.QtCore.Qt,
                "WidgetAttribute",
                self.QtCore.Qt,
            )
            attribute = getattr(attributes, "WA_SetCursor")
            return bool(surface.testAttribute(attribute))
        except Exception:
            return None

    def _restore_surface_cursor(self):
        surface = self.cursor_surface
        if surface is None:
            return
        try:
            if self.surface_had_explicit_cursor is False:
                surface.unsetCursor()
            elif self.surface_previous_cursor is not None:
                surface.setCursor(self.surface_previous_cursor)
            else:
                surface.unsetCursor()
        except Exception:
            pass
        self.cursor_surface = None
        self.surface_previous_cursor = None
        self.surface_had_explicit_cursor = None

    def _set_surface_cursor(self, surface):
        if surface is None:
            return False
        if surface is not self.cursor_surface:
            self._restore_surface_cursor()
            try:
                self.surface_previous_cursor = surface.cursor()
            except Exception:
                self.surface_previous_cursor = None
            self.surface_had_explicit_cursor = (
                self._surface_has_explicit_cursor(surface)
            )
            if (
                self.surface_had_explicit_cursor is True
                and self._is_manager_cursor(self.surface_previous_cursor)
            ):
                # A cursor left by an older manager instance has a different
                # Qt cache key even though it contains the same pixels.  Never
                # retain that stale cursor as MotionBuilder's baseline.
                try:
                    surface.unsetCursor()
                    self.surface_previous_cursor = surface.cursor()
                    self.surface_had_explicit_cursor = False
                    self._record(
                        "transform_stale_surface_cursor_cleared",
                        None,
                    )
                except Exception:
                    pass
            self.cursor_surface = surface
        try:
            surface.setCursor(self.cursor)
            return self._cursor_matches(surface.cursor())
        except Exception:
            return False

    def _flush_cursor_change(self):
        app = self._application()
        if app is None:
            return
        try:
            process_flags = getattr(
                self.QtCore.QEventLoop,
                "ProcessEventsFlag",
                self.QtCore.QEventLoop,
            )
            exclude_input = getattr(
                process_flags,
                "ExcludeUserInputEvents",
            )
            app.processEvents(exclude_input)
        except Exception:
            pass

    def _set_application_cursor(self):
        app = self._application()
        if app is None:
            return False
        try:
            active = self._active_override_cursor()
            if not self._cursor_matches(active):
                # MotionBuilder can push its own override above ours while an
                # interaction is active.  Never replace that entry: doing so
                # leaves the manager's older cursor buried in Qt's stack.
                self.QtWidgets.QApplication.setOverrideCursor(self.cursor)
            self.override_active = True
            active = self._active_override_cursor()
            return self._cursor_matches(active)
        except Exception:
            return False

    @staticmethod
    def _copy_override_cursor(cursor):
        try:
            try:
                from PySide6 import QtGui
            except ImportError:
                from PySide2 import QtGui
            return QtGui.QCursor(cursor)
        except Exception:
            return cursor

    def _is_transient_busy_cursor(self, cursor):
        try:
            shape_value = cursor.shape()
            try:
                shape = int(shape_value)
            except (TypeError, ValueError):
                shape = int(shape_value.value)
        except Exception:
            return False
        shapes = getattr(
            self.QtCore.Qt,
            "CursorShape",
            self.QtCore.Qt,
        )
        values = []
        for name in ("WaitCursor", "BusyCursor"):
            try:
                value = getattr(shapes, name)
                try:
                    values.append(int(value))
                except (TypeError, ValueError):
                    values.append(int(value.value))
            except Exception:
                pass
        return shape in values

    def _take_application_override_stack(self):
        """Return the Qt override stack in bottom-to-top order."""
        popped = []
        scanned = 0
        for _index in range(self.CURSOR_OVERRIDE_SCAN_LIMIT):
            active = self._active_override_cursor()
            if active is None:
                break
            scanned += 1
            saved_cursor = self._copy_override_cursor(active)
            try:
                self.QtWidgets.QApplication.restoreOverrideCursor()
            except Exception:
                break
            popped.append(saved_cursor)
        return tuple(reversed(popped)), scanned

    def _restore_application_override_stack(self, cursors):
        restored = 0
        for cursor in cursors:
            try:
                self.QtWidgets.QApplication.setOverrideCursor(cursor)
                restored += 1
            except Exception:
                break
        return restored

    def _capture_application_cursor_baseline(self):
        stack, scanned = self._take_application_override_stack()
        # A matching cursor can only be a stale manager layer from an earlier
        # failed/reloaded interaction.  It is never part of the host baseline.
        baseline = tuple(
            cursor
            for cursor in stack
            if (
                not self._cursor_matches(cursor)
                and not self._is_transient_busy_cursor(cursor)
            )
        )
        restored = self._restore_application_override_stack(baseline)
        self.override_baseline = baseline
        self.override_baseline_captured = True
        return len(stack) - len(baseline), restored, scanned

    def _remove_application_cursors(self):
        """Clear all overrides, matching the proven legacy Rotate cleanup."""
        stack, scanned = self._take_application_override_stack()
        removed = sum(
            1 for cursor in stack if self._cursor_matches(cursor)
        )
        discarded = max(0, len(stack) - removed)
        self.override_active = False
        self.override_baseline = ()
        self.override_baseline_captured = False
        return removed, 0, scanned, discarded

    def _restore_native_arrow_cursor(self):
        if self._active_override_cursor() is not None:
            return False
        try:
            import ctypes

            user32 = ctypes.windll.user32
            user32.LoadCursorW.argtypes = [
                ctypes.c_void_p,
                ctypes.c_void_p,
            ]
            user32.LoadCursorW.restype = ctypes.c_void_p
            user32.SetCursor.argtypes = [ctypes.c_void_p]
            user32.SetCursor.restype = ctypes.c_void_p
            arrow = user32.LoadCursorW(None, ctypes.c_void_p(32512))
            if arrow:
                user32.SetCursor(arrow)
                return True
        except Exception:
            pass
        return False

    def _clear_transient_cursor_overrides(self):
        if self.cursor_owner is not None:
            return 0
        removed = 0
        for _index in range(self.CURSOR_OVERRIDE_SCAN_LIMIT):
            active = self._active_override_cursor()
            if active is None or not self._is_transient_busy_cursor(active):
                break
            try:
                self.QtWidgets.QApplication.restoreOverrideCursor()
            except Exception:
                break
            removed += 1
        if removed:
            self._flush_cursor_change()
            self._restore_native_arrow_cursor()
            self._record(
                "transform_transient_cursor_cleared",
                None,
                removed_overrides=removed,
            )
        return removed

    def finish_cursor_release(self, surface=None):
        """Clear cursor state posted after the interaction's direct cleanup."""
        if self.cursor_owner is not None:
            return False
        self.cursor_cleanup_generation += 1
        generation = self.cursor_cleanup_generation
        self._clear_transient_cursor_overrides()
        self.clear_unowned_cursors(surface)

        def cleanup():
            if (
                generation != self.cursor_cleanup_generation
                or self.cursor_owner is not None
            ):
                return
            self._clear_transient_cursor_overrides()
            self.clear_unowned_cursors(surface)

        try:
            self.QtCore.QTimer.singleShot(0, cleanup)
            self.QtCore.QTimer.singleShot(50, cleanup)
        except Exception:
            pass
        return True

    def clear_unowned_cursors(self, surface=None):
        """Remove manager cursors that survived reload or app activation."""
        if self.owner is not None or self.cursor_owner is not None:
            return False
        if self.default_cursor is None and self._blank_cursor is None:
            return False

        surfaces = []
        if surface is not None:
            surfaces.append(surface)
        else:
            try:
                surfaces.extend(self.QtWidgets.QApplication.allWidgets())
            except Exception:
                pass

        cleared_surfaces = 0
        seen = set()
        for candidate in surfaces:
            identity = id(candidate)
            if identity in seen:
                continue
            seen.add(identity)
            try:
                if (
                    self._surface_has_explicit_cursor(candidate) is True
                    and self._is_manager_cursor(candidate.cursor())
                ):
                    candidate.unsetCursor()
                    cleared_surfaces += 1
            except Exception:
                pass

        cleared_overrides = 0
        for _index in range(self.CURSOR_OVERRIDE_SCAN_LIMIT):
            active = self._active_override_cursor()
            if active is None or not self._is_manager_cursor(active):
                break
            try:
                self.QtWidgets.QApplication.restoreOverrideCursor()
            except Exception:
                break
            cleared_overrides += 1

        if cleared_surfaces or cleared_overrides:
            self._flush_cursor_change()
            self._restore_native_arrow_cursor()
            self._record(
                "transform_unowned_cursor_cleared",
                None,
                cleared_surfaces=cleared_surfaces,
                cleared_overrides=cleared_overrides,
            )
            return True
        return False

    def claim(self, owner, rect):
        if self.owner is not None and self.owner is not owner:
            try:
                self.overlay.hide()
            except Exception:
                pass
        clear_status = getattr(self.overlay, "clear_status", None)
        if callable(clear_status):
            clear_status()
        self.owner = owner
        self.overlay.set_rect(rect)
        return self.overlay

    def release(self, owner):
        if self.owner is owner:
            try:
                clear_status = getattr(self.overlay, "clear_status", None)
                if callable(clear_status):
                    clear_status()
                self.overlay.hide()
            finally:
                self.owner = None

    def claim_cursor(self, owner, surface=None, style=None):
        if self.cursor_owner is not None and self.cursor_owner is not owner:
            self.release_cursor(self.cursor_owner)
        if self.cursor_owner is owner:
            return self.ensure_cursor(owner, surface)

        self.cursor_style = str(style or "").strip().lower() or None
        self.cursor = self._cursor_for_style(self.cursor_style)
        self._set_overlay_cursor_style(self.cursor_style)
        self.cursor_cleanup_generation += 1
        surface_ok = self._set_surface_cursor(surface)
        application_ok = self._set_application_cursor()
        # Cursor setters update Qt state synchronously. Pumping every pending
        # paint here blocks transform startup and can discard early mouse travel.
        application_ok = (
            self._cursor_matches(self._active_override_cursor())
            or application_ok
        )
        surface_ok = self._surface_cursor_matches(surface) or surface_ok
        if not application_ok and not surface_ok:
            self._restore_surface_cursor()
            self._remove_application_cursors()
            self.cursor = self.default_cursor
            self.cursor_style = None
            self._set_overlay_cursor_style(None)
            self._record("transform_cursor_claim_failed", owner)
            return False
        self.cursor_owner = owner
        self._record(
            "transform_cursor_claimed",
            owner,
            application_override=application_ok,
            surface_cursor=surface_ok,
        )
        return True

    def ensure_cursor(self, owner, surface=None):
        if self.cursor_owner is not owner:
            return False
        repaired = False
        if surface is None:
            surface = self.cursor_surface
        if surface is not None and not self._surface_cursor_matches(surface):
            repaired = self._set_surface_cursor(surface) or repaired
        if not self._cursor_matches(self._active_override_cursor()):
            repaired = self._set_application_cursor() or repaired
        if repaired:
            self._flush_cursor_change()
            self._record("transform_cursor_reasserted", owner)
        return (
            self._cursor_matches(self._active_override_cursor())
            or (
                surface is not None
                and self._surface_cursor_matches(surface)
            )
        )

    def release_cursor(self, owner):
        if self.cursor_owner is not owner:
            return False
        surface = self.cursor_surface
        self._restore_surface_cursor()
        removed, restored, scanned, discarded = (
            self._remove_application_cursors()
        )
        self.cursor_owner = None
        self._flush_cursor_change()
        native_arrow = self._restore_native_arrow_cursor()
        self.cursor = self.default_cursor
        self.cursor_style = None
        self._set_overlay_cursor_style(None)
        self._record(
            "transform_cursor_released",
            owner,
            removed_overrides=removed,
            restored_overrides=restored,
            scanned_overrides=scanned,
            discarded_interaction_overrides=discarded,
            native_arrow=native_arrow,
        )
        self.finish_cursor_release(surface)
        return True

    def stop(self):
        if self.owner is not None:
            self.release(self.owner)
        if self.cursor_owner is not None:
            self.release_cursor(self.cursor_owner)
        try:
            self.overlay.deleteLater()
        except Exception:
            pass
        self.overlay = None
        self.cursor = None


class UndoTransaction(object):
    def __init__(self, sdk, label):
        self.sdk = sdk
        self.label = str(label)
        self.manager = None
        self.opened = False
        self.owned = False
        self.closed = False
        self._registered_properties = set()
        self._registered_models = set()
        self._registered_created = set()
        self._registered_destroyed = set()
        self._kept_refs = []
        try:
            self.manager = sdk.FBUndoManager()
            if not self.manager.TransactionIsOpen():
                result = self.manager.TransactionBegin(self.label)
                try:
                    self.opened = bool(self.manager.TransactionIsOpen())
                except Exception:
                    self.opened = bool(result)
                self.owned = self.opened
            else:
                self.opened = True
                self.owned = False
        except Exception:
            self.manager = None

    def add_property(self, prop):
        if prop is None or id(prop) in self._registered_properties:
            return
        self._registered_properties.add(id(prop))
        self._kept_refs.append(prop)
        if self.manager is not None and self.opened:
            try:
                self.manager.TransactionAddProperty(prop)
            except Exception:
                pass

    def add_model_trs(self, model):
        if model is None or id(model) in self._registered_models:
            return
        self._registered_models.add(id(model))
        self._kept_refs.append(model)
        if self.manager is not None and self.opened:
            for method_name in (
                "TransactionAddModelTRS",
                "TransactionAddModel",
            ):
                method = getattr(self.manager, method_name, None)
                if callable(method):
                    try:
                        method(model)
                        break
                    except Exception:
                        pass

    def add_object_create(self, obj):
        if obj is None or id(obj) in self._registered_created:
            return
        self._registered_created.add(id(obj))
        self._kept_refs.append(obj)
        if self.manager is not None and self.opened:
            method = getattr(self.manager, "TransactionAddObjectCreate", None)
            if callable(method):
                try:
                    method(obj)
                except Exception:
                    pass

    def add_object_destroy(self, obj):
        if obj is None or id(obj) in self._registered_destroyed:
            return
        self._registered_destroyed.add(id(obj))
        self._kept_refs.append(obj)
        if self.manager is not None and self.opened:
            method = getattr(self.manager, "TransactionAddObjectDestroy", None)
            if callable(method):
                try:
                    method(obj)
                except Exception:
                    pass

    def _end(self):
        if self.closed:
            return
        self.closed = True
        self._kept_refs = []
        if self.manager is not None and self.opened and self.owned:
            try:
                self.manager.TransactionEnd()
            except Exception:
                pass

    def commit(self):
        self._end()

    def cancel(self):
        self._end()
        if self.manager is not None and self.owned:
            try:
                self.manager.Undo(True)
            except Exception:
                pass


class UndoHelper(object):
    def __init__(self, sdk):
        self.sdk = sdk

    def begin(self, label):
        return UndoTransaction(self.sdk, label)

    @contextmanager
    def transaction(self, label):
        tx = self.begin(label)
        try:
            yield tx
        except Exception:
            tx.cancel()
            raise
        else:
            tx.commit()

    @contextmanager
    def scope(self, label):
        manager = None
        opened = False
        try:
            manager = self.sdk.FBUndoManager()
            if not manager.TransactionIsOpen():
                result = manager.TransactionBegin(label)
                try:
                    opened = bool(manager.TransactionIsOpen())
                except Exception:
                    opened = bool(result)
        except Exception:
            manager = None
        try:
            yield
        except Exception:
            if manager is not None and opened:
                try:
                    manager.TransactionEnd()
                    manager.Undo(True)
                except Exception:
                    pass
            raise
        else:
            if manager is not None and opened:
                try:
                    manager.TransactionEnd()
                except Exception:
                    pass


class CommandContext(object):
    """Lazy public context passed to future native feature modules."""

    def __init__(self, runtime):
        self._runtime = runtime

    @property
    def system(self):
        return self._runtime.system

    @property
    def application(self):
        return self._runtime.application

    @property
    def player_control(self):
        return self._runtime.player_control

    @property
    def action_manager(self):
        return self._runtime.action_manager

    @property
    def scene(self):
        return self._runtime.scene

    @property
    def qt_application(self):
        return self._runtime.ui.app

    @property
    def take(self):
        return self._runtime.current_take()

    @property
    def animation_layer(self):
        take = self.take
        try:
            return take.GetCurrentLayer()
        except Exception:
            return None

    @property
    def selection(self):
        return self._runtime.selection.snapshot()

    @property
    def ui_context(self):
        return self._runtime.ui.snapshot()

    @property
    def fcurves(self):
        return self._runtime.fcurves

    @property
    def scene_index(self):
        return self._runtime.scene_index

    @property
    def evaluation(self):
        return self._runtime.evaluation

    @property
    def input(self):
        return self._runtime.input

    @property
    def overlays(self):
        return self._runtime.overlays

    @property
    def undo(self):
        return self._runtime.undo

    @property
    def policy(self):
        return self._runtime.policy

    @property
    def story_settings(self):
        return dict(self._runtime.story_settings)

    @property
    def fcurves_settings(self):
        return dict(self._runtime.fcurves_settings)

    @property
    def motion_path_settings(self):
        return dict(self._runtime.motion_path_settings)

    @property
    def motion_path_time_offset_settings(self):
        return dict(self._runtime.motion_path_time_offset_settings)

    @property
    def rotation_path_settings(self):
        return dict(self._runtime.rotation_path_settings)

    @property
    def interactions(self):
        return self._runtime.interactions

    @property
    def graph_transforms(self):
        return self._runtime.graph_transforms

    @property
    def hik(self):
        return self._runtime.hik

    @property
    def character_keying_state(self):
        return self._runtime.hik.current_keying_state(
            self,
            self.selection,
        )

    def begin_character_manipulation(self, operation, snapshots):
        return self._runtime.hik.begin_manipulation(
            self,
            operation,
            snapshots,
        )

    @property
    def diagnostics(self):
        return self._runtime.diagnostics

    def surface_generation(self, surface):
        return self._runtime.ui.surface_generation(surface)

    def find_ui_surface_geometry(self, classification):
        """Find immutable editor geometry through the shared UI service."""
        return self._runtime.ui.find_surface_geometry(classification)

    def current_ui_surface_geometry(self, classification):
        """Return the shared observer's latest primitive surface rectangle."""
        return self._runtime.ui.current_surface_geometry(classification)

    def find_ui_surface_attachment(self, classification):
        """Find a stable editor pane and pane-local surface geometry."""
        return self._runtime.ui.find_surface_attachment(classification)

    def retire_legacy_precision_services(self):
        return self._runtime.retire_legacy_precision_services()

    def restore_editor_focus(self, surface, preferred_widget=None):
        return self._runtime.ui.restore_focus(surface, preferred_widget)

    def add_ui_event_observer(self, callback):
        """Observe events through the manager's single application filter."""
        return self._runtime.ui.add_event_observer(callback)

    def remove_ui_event_observer(self, callback):
        return self._runtime.ui.remove_event_observer(callback)

    def add_time_change_observer(self, callback):
        """Observe transport time changes emitted by manager-owned scrubbers."""
        return self._runtime.add_time_change_observer(callback)

    def remove_time_change_observer(self, callback):
        return self._runtime.remove_time_change_observer(callback)

    def notify_time_changed(self, source=None):
        return self._runtime.notify_time_changed(source=source)


class _NullInteractionPolicy(object):
    def __init__(self, settings=None):
        self._data = dict(settings) if isinstance(settings, dict) else {}
        self.precision_modifier = str(self._data.get("precision_modifier", "Shift"))

    def as_dict(self):
        return dict(self._data)


class _NullInteractionManager(object):
    active = None

    def configure_transform_coordinator(self, *_args, **_kwargs):
        return None

    def route_transform_launch(self, *_args, **_kwargs):
        return None

    def cancel_active(self, *_args, **_kwargs):
        return False

    def cancel_owner(self, *_args, **_kwargs):
        return False

    def stop(self):
        return None


class _NullGraphTransformCache(object):
    def clear(self):
        return None

    def invalidate_surface(self, _surface=None):
        return None


class _NullHIKIndex(object):
    def invalidate(self):
        return None

    def current_keying_state(self, *_args, **_kwargs):
        return None

    def begin_manipulation(self, *_args, **_kwargs):
        return None


def _optional_validator(module_path, attr_name):
    import importlib

    try:
        module = importlib.import_module(module_path, package=__package__)
        func = getattr(module, attr_name, None)
        if callable(func):
            return func
    except ImportError:
        pass
    return lambda value=None: dict(value) if isinstance(value, dict) else {}


class RuntimeServices(object):
    LEGACY_PRECISION_SERVICE_ATTRS = (
        "_codex_precision_transform_shift_rmb_service",
        "_codex_precision_transform_hold_shift_service",
    )

    def __init__(
        self,
        diagnostics=None,
        interaction_settings=None,
        story_settings=None,
        fcurves_settings=None,
        motion_path_settings=None,
        motion_path_time_offset_settings=None,
        rotation_path_settings=None,
    ):
        import pyfbsdk as sdk

        validate_fcurves_settings = _optional_validator(
            ".fcurves.settings", "validate_fcurves_settings"
        )
        validate_motion_path_settings = _optional_validator(
            ".motion_path.settings", "validate_motion_path_settings"
        )
        validate_motion_path_time_offset_settings = _optional_validator(
            ".motion_paths.timing_math",
            "validate_motion_path_time_offset_settings",
        )
        validate_rotation_path_settings = _optional_validator(
            ".rotation_path.settings", "validate_rotation_path_settings"
        )
        validate_story_settings = _optional_validator(
            ".story.settings", "validate_story_settings"
        )

        try:
            from .fcurves.view_transform import FCurveViewTransformCache
        except ImportError:
            FCurveViewTransformCache = _NullGraphTransformCache
        try:
            from .interactions.policy import InteractionPolicy
        except ImportError:
            InteractionPolicy = _NullInteractionPolicy
        try:
            from .interactions.session import InteractionManager
        except ImportError:
            InteractionManager = lambda _ctx: _NullInteractionManager()
        try:
            from .object_transforms.hik import HIKIndex
        except ImportError:
            HIKIndex = _NullHIKIndex

        self.sdk = sdk
        self.diagnostics = diagnostics
        self.policy = InteractionPolicy(interaction_settings)
        self.story_settings = validate_story_settings(story_settings)
        self.fcurves_settings = validate_fcurves_settings(fcurves_settings)
        self.motion_path_settings = validate_motion_path_settings(
            motion_path_settings
        )
        self.motion_path_time_offset_settings = (
            validate_motion_path_time_offset_settings(
                motion_path_time_offset_settings
            )
        )
        self.rotation_path_settings = validate_rotation_path_settings(
            rotation_path_settings
        )
        self.system = sdk.FBSystem()
        self.application = sdk.FBApplication()
        self.player_control = sdk.FBPlayerControl()
        self.action_manager = sdk.FBActionManager()
        self.scene = self.system.Scene
        self.selection = SelectionCache(sdk)
        self.scene_index = SceneIndex(self.scene)
        self.fcurves = FCurveService(sdk, self.scene_index)
        self.input = InputRouter()
        self.ui = UIContextService(self.input)
        self.evaluation = EvaluationScheduler(self.scene)
        self.overlays = OverlayCoordinator(diagnostics=diagnostics)
        self.graph_transforms = FCurveViewTransformCache()
        self.hik = HIKIndex()
        self.undo = UndoHelper(sdk)
        self.context = CommandContext(self)
        self.interactions = InteractionManager(self.context)
        self.evaluation.error_callback = self.interactions.cancel_active
        self.ui.invalidation_callback = self._on_surface_invalidated
        self.ui.activation_callback = self.overlays.clear_unowned_cursors
        self.ui.surface_enter_callback = self._on_surface_enter
        self.started = False
        self._scene_callback = self._on_scene_change
        self._take_callback = self._on_take_change
        self._file_open_callback = self._on_file_reset
        self._file_new_callback = self._on_file_reset
        self._take_identity = None
        self._time_change_observers = []

    def add_time_change_observer(self, callback):
        if not callable(callback):
            raise TypeError("time change observer must be callable")
        if callback not in self._time_change_observers:
            self._time_change_observers.append(callback)
        return callback

    def remove_time_change_observer(self, callback):
        try:
            self._time_change_observers.remove(callback)
            return True
        except ValueError:
            return False

    def notify_time_changed(self, source=None):
        notified = 0
        for callback in tuple(self._time_change_observers):
            try:
                callback(source)
                notified += 1
            except Exception:
                pass
        return notified

    def _record(self, event, **data):
        if self.diagnostics:
            self.diagnostics.record(event, **data)

    def retire_legacy_precision_services(self):
        stopped = []
        for attr in self.LEGACY_PRECISION_SERVICE_ATTRS:
            service = getattr(builtins, attr, None)
            if service is None:
                continue
            stop = getattr(service, "stop", None)
            if callable(stop):
                try:
                    stop()
                except Exception:
                    self._record(
                        "legacy_precision_stop_error",
                        resource_attr=attr,
                    )
            try:
                setattr(builtins, attr, None)
            except Exception:
                pass
            stopped.append(attr)
        if stopped:
            self._record(
                "legacy_precision_services_retired",
                resource_attrs=stopped,
            )
        return tuple(stopped)

    def start(self):
        if self.started:
            return
        self.retire_legacy_precision_services()
        try:
            self.scene.OnChange.Add(self._scene_callback)
        except Exception:
            pass
        try:
            self.scene.OnTakeChange.Add(self._take_callback)
        except Exception:
            pass
        try:
            self.application.OnFileOpenCompleted.Add(self._file_open_callback)
        except Exception:
            pass
        try:
            self.application.OnFileNewCompleted.Add(self._file_new_callback)
        except Exception:
            pass
        self.input.start()
        self.ui.start()
        self.overlays.clear_unowned_cursors()
        self._take_identity = self._safe_take_identity()
        self.started = True
        self._record("runtime_started")

    def _change_name(self, event):
        for attr in ("Type", "ChangeType"):
            try:
                return str(getattr(event, attr))
            except Exception:
                pass
        return ""

    def _on_scene_change(self, control, event):
        name = self._change_name(event).lower()
        if any(token in name for token in ("destroy", "removechild", "detach")):
            self.interactions.cancel_active()
            self.selection.invalidate()
            self.scene_index.invalidate()
            self.fcurves.invalidate()
            self.hik.invalidate()
            self.graph_transforms.clear()
            return
        if "select" in name:
            self.selection.invalidate()
        if any(token in name for token in ("addchild", "attach")):
            component = None
            for attribute in ("ChildComponent", "Component"):
                try:
                    component = getattr(event, attribute)
                except Exception:
                    component = None
                if component is not None:
                    break
            self.scene_index.add(component)
            self.fcurves.invalidate()
            self.hik.invalidate()
        elif any(token in name for token in ("rename", "changedname", "changename")):
            self.scene_index.invalidate()
            self.fcurves.invalidate()
            self.hik.invalidate()
        elif any(token in name for token in ("load", "clear")):
            self.invalidate_all("scene_" + name)
        if not name:
            self.selection.invalidate()
            self.scene_index.invalidate()
            self.fcurves.invalidate()
            self.hik.invalidate()
            self.graph_transforms.clear()

    def _on_surface_invalidated(self, surface):
        self.graph_transforms.invalidate_surface(surface)

    def _on_surface_enter(self, surface):
        self.overlays.clear_unowned_cursors(surface)
        session = self.interactions.active
        if session is None or self.ui.classify(surface) != session.domain:
            return
        self.input.rebind_surface(session, surface)
        presentation = getattr(session, "presentation", None)
        rebind = getattr(presentation, "rebind_surface", None)
        if callable(rebind):
            rebind(surface)

    def _on_take_change(self, control, event):
        self._take_identity = self._safe_take_identity()
        self.invalidate_wrappers("take_event")

    def _on_file_reset(self, control, event):
        self._rebind_scene()
        self.invalidate_all("file")

    def _rebind_scene(self):
        previous = self.scene
        current = self.system.Scene
        if current is previous:
            return
        try:
            previous.OnChange.Remove(self._scene_callback)
        except Exception:
            pass
        try:
            previous.OnTakeChange.Remove(self._take_callback)
        except Exception:
            pass
        self.scene = current
        self.scene_index.reset(current)
        self.evaluation.scene = current
        try:
            current.OnChange.Add(self._scene_callback)
        except Exception:
            pass
        try:
            current.OnTakeChange.Add(self._take_callback)
        except Exception:
            pass

    def _safe_take_identity(self):
        try:
            take = self.system.CurrentTake
            if take is None:
                return None
            take_name = str(
                getattr(take, "FullName", None)
                or getattr(take, "Name", "")
            )
            take_index = -1
            try:
                takes = getattr(self.scene, "Takes", None)
                if takes is not None:
                    for index, candidate in enumerate(takes):
                        if candidate == take:
                            take_index = index
                            break
            except Exception:
                pass
            return (take_index, take_name)
        except Exception:
            return None

    def current_take(self):
        identity = self._safe_take_identity()
        if identity != self._take_identity:
            self._take_identity = identity
            self.invalidate_wrappers("take")
        try:
            return self.system.CurrentTake
        except Exception:
            self.invalidate_wrappers("take_access_error")
            return None

    def invalidate_wrappers(self, reason):
        self.interactions.cancel_active()
        self.selection.invalidate()
        self.fcurves.invalidate()
        self.graph_transforms.clear()
        self.hik.invalidate()
        self.ui.invalidate()
        self._record("runtime_wrappers_invalidated", reason=reason)

    def invalidate_all(self, reason):
        self.interactions.cancel_active()
        self.selection.invalidate()
        self.scene_index.invalidate()
        self.fcurves.invalidate()
        self.graph_transforms.clear()
        self.hik.invalidate()
        self.ui.invalidate()
        self._take_identity = self._safe_take_identity()
        self._record("runtime_invalidated", reason=reason)

    def stop(self):
        if not self.started:
            return
        try:
            self.scene.OnChange.Remove(self._scene_callback)
        except Exception:
            pass
        try:
            self.scene.OnTakeChange.Remove(self._take_callback)
        except Exception:
            pass
        try:
            self.application.OnFileOpenCompleted.Remove(self._file_open_callback)
        except Exception:
            pass
        try:
            self.application.OnFileNewCompleted.Remove(self._file_new_callback)
        except Exception:
            pass
        self.ui.stop()
        self.interactions.stop()
        self.evaluation.stop()
        self.input.stop()
        self.overlays.stop()
        self.graph_transforms.clear()
        self.hik.invalidate()
        self._time_change_observers = []
        self.started = False
        self._record("runtime_stopped")
