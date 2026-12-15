import builtins
import unittest
from unittest import mock

from mobu_tools_manager.runtime import (
    EvaluationScheduler,
    FCurveService,
    RuntimeServices,
    SceneIndex,
    SelectionCache,
    UIContextService,
    UndoTransaction,
)


class FakeKey(object):
    def __init__(self, selected=False):
        self.Selected = selected


class FakeCurve(object):
    def __init__(self):
        self.Keys = [FakeKey(True), FakeKey(False)]


class FakeNode(object):
    def __init__(self, curve):
        self.curve = curve
        self.FCurve = None
        self.Nodes = []
        self.layers = []

    def GetFCurve(self, layer):
        self.layers.append(layer)
        return self.curve


class FakeProperty(object):
    def __init__(self, node):
        self.node = node

    def GetAnimationNode(self):
        return self.node


class FakeUtility(object):
    def __init__(self, properties):
        self.properties = properties
        self.calls = 0
        self.selected_only_arguments = []

    def GetProperties(self, output, selected_only, editor):
        self.calls += 1
        self.selected_only_arguments.append(bool(selected_only))
        output.extend(self.properties)
        return True

    def GetTimeSpan(self, editor):
        return ("span", editor)


class FakeTake(object):
    def __init__(self, layer):
        self.layer = layer

    def GetCurrentLayer(self):
        return self.layer


class FakeSDK(object):
    def __init__(self, utility, take):
        self.utility = utility
        self.system = type("System", (), {"CurrentTake": take})()
        self.selected = []

    def FBFCurveEditorUtility(self):
        return self.utility

    def FBSystem(self):
        return self.system

    def FBModelList(self):
        return []

    def FBGetSelectedModels(self, output):
        output.extend(self.selected)


class FakeScene(object):
    def __init__(self, components=()):
        self.Components = list(components)


class RuntimeServiceTests(unittest.TestCase):
    def test_fcurve_refresh_promotes_an_existing_evaluation_request(self):
        scene = type(
            "Scene",
            (),
            {
                "calls": 0,
                "Evaluate": lambda self: setattr(
                    self,
                    "calls",
                    self.calls + 1,
                ),
            },
        )()
        scheduler = EvaluationScheduler(scene)
        scheduler.pending = True
        scheduler.request_fcurve()
        with mock.patch.object(
            scheduler,
            "_refresh_fcurve_animation",
            return_value=True,
        ) as refresh:
            scheduler.flush()
        refresh.assert_called_once_with()
        self.assertEqual(0, scene.calls)
        self.assertFalse(scheduler.fcurve_refresh_pending)

    def test_editor_focus_is_restored_after_terminal_event_turn(self):
        class Window(object):
            def __init__(self):
                self.activated = False

            def activateWindow(self):
                self.activated = True

        class Widget(object):
            def __init__(self, parent=None):
                self.parent = parent
                self.focused = False
                self.owner_window = Window()

            def parentWidget(self):
                return self.parent

            def window(self):
                return self.owner_window

            def setFocus(self, reason=None):
                self.focused = True

        class App(object):
            def activeModalWidget(self):
                return None

            def applicationState(self):
                return 1

        class Timer(object):
            @staticmethod
            def singleShot(delay, callback):
                callback()

        qt = type(
            "Qt",
            (),
            {
                "ApplicationState": type(
                    "ApplicationState",
                    (),
                    {"ApplicationActive": 1},
                ),
                "FocusReason": type(
                    "FocusReason",
                    (),
                    {"OtherFocusReason": 2},
                ),
            },
        )
        ui = UIContextService.__new__(UIContextService)
        ui.app = App()
        ui.QtCore = type("QtCore", (), {"Qt": qt, "QTimer": Timer})
        surface = Widget()
        child = Widget(surface)

        self.assertTrue(ui.restore_focus(surface, child))
        self.assertTrue(child.focused)
        self.assertTrue(child.owner_window.activated)

    def test_shared_ui_observer_can_consume_an_event(self):
        event_values = {
            "FocusIn": 1,
            "WindowActivate": 2,
            "Enter": 3,
            "MouseMove": 4,
            "Wheel": 5,
            "Resize": 6,
            "DevicePixelRatioChange": 7,
            "Destroy": 8,
        }
        qevent = type("QEvent", (), event_values)
        qevent.Type = qevent
        ui = UIContextService.__new__(UIContextService)
        ui.QtCore = type("QtCore", (), {"QEvent": qevent})
        ui._event_observers = [lambda _watched, _event: True]
        event = type("Event", (), {"type": lambda self: 999})()
        self.assertTrue(ui._observe(None, event))

    def test_find_surface_geometry_returns_only_immutable_values(self):
        class Widget(object):
            def __init__(self, accessible="", parent=None, description=""):
                self.accessible = accessible
                self.parent = parent
                self.description = description

            def accessibleName(self):
                return self.accessible

            def objectName(self):
                return self.description

            def windowTitle(self):
                return ""

            def metaObject(self):
                return type("Meta", (), {"className": lambda self: "QWidget"})()

            def parentWidget(self):
                return self.parent

            def isVisible(self):
                return True

            def width(self):
                return 1000

            def height(self):
                return 40

            def window(self):
                current = self
                while current.parent is not None:
                    current = current.parent
                return current

            def rect(self):
                return type("Rect", (), {"topLeft": lambda self: object()})()

            def mapToGlobal(self, point):
                del point
                return type(
                    "Point",
                    (),
                    {"x": lambda self: 10, "y": lambda self: 20},
                )()

        owner = Widget(description="Transport Controls")
        surface = Widget(accessible="TimeCursor", parent=owner)

        class App(object):
            def __init__(self):
                self.scans = 0

            def allWidgets(self):
                self.scans += 1
                return [owner, surface]

            def activeWindow(self):
                return owner

        ui = UIContextService.__new__(UIContextService)
        ui.app = App()
        ui._valid_widget = lambda widget: widget is not None

        geometry = ui.find_surface_geometry("timeline")
        self.assertEqual((10, 20, 1000, 40), geometry)
        self.assertTrue(all(isinstance(value, int) for value in geometry))

    def test_legacy_precision_services_are_retired(self):
        class Service(object):
            def __init__(self):
                self.stopped = False

            def stop(self):
                self.stopped = True

        runtime = RuntimeServices.__new__(RuntimeServices)
        runtime.diagnostics = None
        services = []
        try:
            for attr in RuntimeServices.LEGACY_PRECISION_SERVICE_ATTRS:
                service = Service()
                services.append(service)
                setattr(builtins, attr, service)
            stopped = runtime.retire_legacy_precision_services()
            self.assertEqual(
                RuntimeServices.LEGACY_PRECISION_SERVICE_ATTRS,
                stopped,
            )
            self.assertTrue(all(service.stopped for service in services))
            self.assertTrue(
                all(
                    getattr(builtins, attr, None) is None
                    for attr in RuntimeServices.LEGACY_PRECISION_SERVICE_ATTRS
                )
            )
        finally:
            for attr in RuntimeServices.LEGACY_PRECISION_SERVICE_ATTRS:
                try:
                    delattr(builtins, attr)
                except AttributeError:
                    pass

    def test_displayed_curves_use_current_layer_and_fresh_key_selection(self):
        curve = FakeCurve()
        node = FakeNode(curve)
        utility = FakeUtility([FakeProperty(node)])
        layer = object()
        sdk = FakeSDK(utility, FakeTake(layer))
        index = SceneIndex(FakeScene())
        service = FCurveService(sdk, index)

        self.assertEqual((curve,), service.displayed_fcurves())
        self.assertEqual([layer], node.layers)
        self.assertEqual(1, utility.calls)
        self.assertEqual((curve,), service.displayed_fcurves())
        self.assertEqual(1, utility.calls)

        self.assertEqual((0,), tuple(i for i, _key in service.selected_keys(curve)))
        curve.Keys[0].Selected = False
        curve.Keys[1].Selected = True
        self.assertEqual((1,), tuple(i for i, _key in service.selected_keys(curve)))

    def test_selected_properties_are_queried_fresh_with_selected_only(self):
        first = FakeProperty(FakeNode(FakeCurve()))
        second = FakeProperty(FakeNode(FakeCurve()))
        utility = FakeUtility([first])
        service = FCurveService(
            FakeSDK(utility, FakeTake(object())),
            SceneIndex(FakeScene()),
        )

        self.assertEqual((first,), service.selected_properties())
        utility.properties = [second]
        self.assertEqual((second,), service.selected_properties())
        self.assertEqual([True, True], utility.selected_only_arguments)

    def test_scene_index_incremental_add_and_remove(self):
        first = type("Component", (), {"Name": "First", "LongName": "First"})()
        second = type("Component", (), {"Name": "Second", "LongName": "Second"})()
        index = SceneIndex(FakeScene((first,)))
        self.assertEqual((first,), index.components())
        index.add(second)
        self.assertEqual((first, second), index.components())
        self.assertEqual((second,), index.named("Second"))
        index.remove(first)
        self.assertEqual((second,), index.components())

    def test_selection_snapshot_rebuilds_once_per_generation(self):
        sdk = FakeSDK(FakeUtility([]), FakeTake(None))
        sdk.selected = ["A"]
        cache = SelectionCache(sdk)
        self.assertEqual(("A",), cache.snapshot())
        sdk.selected = ["B"]
        self.assertEqual(("A",), cache.snapshot())
        cache.invalidate()
        self.assertEqual(("B",), cache.snapshot())

    def test_owned_cancel_rolls_back_even_when_begin_returns_none(self):
        class Manager(object):
            def __init__(self):
                self.open = False
                self.calls = []

            def TransactionIsOpen(self):
                return self.open

            def TransactionBegin(self, label):
                self.calls.append(("begin", label))
                self.open = True
                return None

            def TransactionAddProperty(self, prop):
                self.calls.append(("property", prop))

            def TransactionEnd(self):
                self.calls.append(("end",))
                self.open = False

            def Undo(self, no_redo):
                self.calls.append(("undo", no_redo))

        manager = Manager()
        sdk = type("SDK", (), {"FBUndoManager": lambda self: manager})()
        transaction = UndoTransaction(sdk, "Move")
        prop = object()
        transaction.add_property(prop)
        transaction.cancel()
        self.assertTrue(transaction.owned)
        self.assertEqual(
            [
                ("begin", "Move"),
                ("property", prop),
                ("end",),
                ("undo", True),
            ],
            manager.calls,
        )

    def test_commit_does_not_undo_owned_transaction(self):
        class Manager(object):
            def __init__(self):
                self.open = False
                self.calls = []

            def TransactionIsOpen(self):
                return self.open

            def TransactionBegin(self, label):
                self.open = True

            def TransactionEnd(self):
                self.calls.append("end")
                self.open = False

            def Undo(self, no_redo):
                self.calls.append("undo")

        manager = Manager()
        sdk = type("SDK", (), {"FBUndoManager": lambda self: manager})()
        transaction = UndoTransaction(sdk, "Move")
        transaction.commit()
        self.assertEqual(["end"], manager.calls)

    def test_nested_transaction_and_undo_helper_transaction_object_lifecycle(self):
        from mobu_tools_manager.runtime import UndoHelper

        class Manager(object):
            def __init__(self):
                self.open = False
                self.calls = []

            def TransactionIsOpen(self):
                return self.open

            def TransactionBegin(self, label):
                self.calls.append(("begin", label))
                self.open = True

            def TransactionAddProperty(self, prop):
                self.calls.append(("property", prop))

            def TransactionAddObjectCreate(self, obj):
                self.calls.append(("create", obj))

            def TransactionAddObjectDestroy(self, obj):
                self.calls.append(("destroy", obj))

            def TransactionEnd(self):
                self.calls.append(("end",))
                self.open = False

            def Undo(self, no_redo):
                self.calls.append(("undo", no_redo))

        manager = Manager()
        sdk = type("SDK", (), {"FBUndoManager": lambda self: manager})()
        helper = UndoHelper(sdk)
        prop_outer = object()
        prop_inner = object()
        obj_c = object()
        obj_d = object()

        with helper.transaction("Outer") as outer:
            outer.add_object_create(obj_c)
            outer.add_property(prop_outer)
            with helper.transaction("Inner") as inner:
                self.assertTrue(inner.opened)
                self.assertFalse(inner.owned)
                inner.add_property(prop_inner)
                inner.add_object_destroy(obj_d)
            # Inner transaction exit must not end the outer transaction prematurely.
            self.assertTrue(manager.open)

        self.assertFalse(manager.open)
        self.assertEqual(
            [
                ("begin", "Outer"),
                ("create", obj_c),
                ("property", prop_outer),
                ("property", prop_inner),
                ("destroy", obj_d),
                ("end",),
            ],
            manager.calls,
        )

    def test_transaction_retains_transient_wrappers_until_end_to_avoid_id_reuse(self):
        class Manager(object):
            def __init__(self):
                self.open = False
                self.calls = []

            def TransactionIsOpen(self):
                return self.open

            def TransactionBegin(self, label):
                self.open = True

            def TransactionAddProperty(self, prop):
                self.calls.append(prop.name)

            def TransactionEnd(self):
                self.open = False

            def Undo(self, _no_redo):
                pass

        class Wrapper(object):
            def __init__(self, name):
                self.name = name

        manager = Manager()
        sdk = type("SDK", (), {"FBUndoManager": lambda self: manager})()
        tx = UndoTransaction(sdk, "KeepRefs")
        for idx in range(5):
            tx.add_property(Wrapper("Prop%d" % idx))
        self.assertEqual(5, len(tx._kept_refs))
        tx.commit()
        self.assertEqual([], tx._kept_refs)
        self.assertEqual(
            ["Prop0", "Prop1", "Prop2", "Prop3", "Prop4"], manager.calls
        )

    def test_ui_context_ignores_high_frequency_events_and_coalesces_window_activate(self):
        event_values = {
            "Timer": 1,
            "ZeroTimerEvent": 25,
            "Paint": 12,
            "HoverMove": 129,
            "FocusIn": 8,
            "WindowActivate": 24,
            "Enter": 10,
            "MouseMove": 5,
            "Wheel": 31,
            "Resize": 14,
            "DevicePixelRatioChange": 215,
            "Destroy": 16,
        }
        qevent = type("QEvent", (), event_values)
        qevent.Type = qevent
        scheduled = []

        class Timer(object):
            @staticmethod
            def singleShot(delay, callback):
                scheduled.append((delay, callback))

        ui = UIContextService.__new__(UIContextService)
        ui.QtCore = type("QtCore", (), {"QEvent": qevent, "QTimer": Timer, "Qt": None})
        ui.classify = lambda _w: "other"
        ui._canonical_surface = lambda _w, _c: None
        ui._remember_surface_geometry = lambda _s, _c: None
        ui._surface_cache = {}
        ui._surface_generations = {}
        ui._surface_geometry = {}
        ui._mouse_tracking = {}
        ui.active_widget = None
        ui.active_surface = None
        ui.hovered_widget = None
        ui.hovered_surface = None
        ui.invalidation_callback = None
        ui.surface_enter_callback = None
        observed_calls = []
        ui._event_observers = [lambda _w, ev: observed_calls.append(ev.type()) or False]
        activation_calls = []
        ui.activation_callback = lambda surface: activation_calls.append(surface)

        for name in ("Timer", "ZeroTimerEvent", "Paint", "HoverMove"):
            ev = type("Event", (), {"type": lambda self, v=event_values[name]: v})()
            self.assertFalse(ui._observe(object(), ev))
        self.assertEqual([], observed_calls)

        for _ in range(5):
            ev = type("Event", (), {"type": lambda self: event_values["WindowActivate"]})()
            ui._observe(object(), ev)
        self.assertEqual(1, len(scheduled))
        self.assertEqual([], activation_calls)
        scheduled[0][1]()
        self.assertEqual([None], activation_calls)

    def test_safe_take_identity_remains_stable_across_distinct_wrappers(self):
        class TakeWrapper(object):
            def __init__(self, key, name):
                self.key = key
                self.Name = name
                self.FullName = "Take::" + name

            def __eq__(self, other):
                return isinstance(other, TakeWrapper) and self.key == other.key

        canonical = TakeWrapper(101, "Idle")
        wrappers = [TakeWrapper(101, "Idle"), TakeWrapper(101, "Idle")]
        runtime = RuntimeServices.__new__(RuntimeServices)
        runtime.scene = type("Scene", (), {"Takes": [TakeWrapper(100, "Take 001"), canonical]})()
        runtime.system = type("System", (), {"CurrentTake": property(lambda _s: wrappers.pop(0) if wrappers else TakeWrapper(101, "Idle"))})()
        runtime._take_identity = runtime._safe_take_identity()
        invalidated = []
        runtime.invalidate_wrappers = lambda reason: invalidated.append(reason)

        take = runtime.current_take()
        self.assertEqual("Idle", take.Name)
        self.assertEqual([], invalidated)
        self.assertEqual((1, "Take::Idle"), runtime._take_identity)

    def test_ui_context_destroy_and_child_lifecycle_events_never_traverse_widget_tree(self):
        event_values = {
            "Timer": 1,
            "ZeroTimerEvent": 2,
            "Paint": 3,
            "UpdateRequest": 4,
            "UpdateLater": 5,
            "MetaCall": 6,
            "DeferredDelete": 7,
            "ThreadChange": 8,
            "PolishRequest": 9,
            "ChildPolished": 10,
            "ChildAdded": 11,
            "ChildRemoved": 12,
            "Create": 13,
            "HoverMove": 14,
            "FocusIn": 15,
            "WindowActivate": 16,
            "Enter": 17,
            "MouseMove": 18,
            "Wheel": 19,
            "Resize": 20,
            "DevicePixelRatioChange": 21,
            "Destroy": 22,
        }
        fake_qevent = type("QEvent", (), event_values)
        fake_qt_core = type(
            "QtCore",
            (),
            {
                "QEvent": fake_qevent,
                "Qt": type("Qt", (), {"MiddleButton": 4}),
            },
        )
        ui = UIContextService.__new__(UIContextService)
        ui.QtCore = fake_qt_core
        ui._event_constants_cache = None

        classify_calls = []
        ui.classify = lambda w: classify_calls.append(w) or "other"
        ui._canonical_surface = lambda _w, _c: classify_calls.append("canon")
        ui._remember_surface_geometry = lambda _s, _c: classify_calls.append("geo")

        dying = object()
        ui._surface_cache = {("viewer", 1): dying}
        ui._surface_generations = {}
        ui._surface_geometry = {}
        ui._mouse_tracking = {1: (dying, False)}
        ui.active_widget = dying
        ui.active_surface = dying
        ui.hovered_widget = dying
        ui.hovered_surface = dying
        invalidated = []
        ui.invalidation_callback = lambda w: invalidated.append(w)
        ui.surface_enter_callback = None
        ui.activation_callback = None
        observed = []
        ui._event_observers = [lambda _w, ev: observed.append(ev.type()) or False]

        for name in ("ChildAdded", "ChildRemoved", "Create", "Destroy"):
            ev = type("Event", (), {"type": lambda self, v=event_values[name]: v})()
            self.assertFalse(ui._observe(dying, ev))

        self.assertEqual([], classify_calls)
        self.assertEqual([], observed)
        self.assertIsNone(ui.active_widget)
        self.assertIsNone(ui.hovered_widget)
        self.assertEqual({}, ui._surface_cache)
        self.assertEqual({}, ui._mouse_tracking)
        self.assertEqual([dying], invalidated)

    def test_scene_index_evicts_distinct_wrappers_and_unbound_components(self):
        class Wrapper(object):
            def __init__(self, key, name, alive=True):
                self.key = key
                self._name = name
                self.alive = alive

            @property
            def Name(self):
                if not self.alive:
                    raise RuntimeError("Python WrapperUnbound: SDK Object has been destroyed.")
                return self._name

            @property
            def LongName(self):
                return self.Name

            def __eq__(self, other):
                if not self.alive or not getattr(other, "alive", True):
                    raise RuntimeError("WrapperUnbound")
                return isinstance(other, Wrapper) and self.key == other.key

        w1 = Wrapper(1, "Keep")
        w2 = Wrapper(2, "Drop")
        index = SceneIndex(FakeScene((w1, w2)))
        self.assertEqual((w1, w2), index.components())

        # Remove via a distinct Python wrapper representing the same C++ object
        index.remove(Wrapper(2, "Drop"))
        self.assertEqual((w1,), index.components())

        # Mark w1 unbound and ensure add() evicts it without crashing
        w1.alive = False
        w3 = Wrapper(3, "New")
        index.add(w3)
        self.assertEqual((w3,), index.components())

        index.invalidate()
        self.assertEqual((), index._components)
        self.assertEqual({}, index._by_name)

    def test_ui_context_mousemove_scans_once_and_prunes_deleted_wrappers(self):
        event_values = {
            "Timer": 1,
            "ZeroTimerEvent": 2,
            "Paint": 3,
            "HoverMove": 4,
            "FocusIn": 5,
            "WindowActivate": 6,
            "Enter": 7,
            "MouseMove": 8,
            "Wheel": 9,
            "Resize": 10,
            "DevicePixelRatioChange": 11,
            "Destroy": 12,
        }
        fake_qevent = type("QEvent", (), event_values)
        fake_qt_core = type(
            "QtCore",
            (),
            {
                "QEvent": fake_qevent,
                "Qt": type("Qt", (), {"MiddleButton": 4}),
            },
        )
        ui = UIContextService.__new__(UIContextService)
        ui.QtCore = fake_qt_core
        ui.QtWidgets = type("QtWidgets", (), {"QWidget": object})
        ui._event_constants_cache = None
        ui._ignored_types_fast = None
        ui._surface_cache = {}
        ui._surface_miss_times = {}
        ui._surface_generations = {}
        ui._surface_geometry = {}
        ui._mouse_tracking = {}
        ui._event_observers = []
        ui.active_widget = None
        ui.active_surface = None
        ui.hovered_widget = None
        ui.hovered_surface = None
        ui.hovered_classification = "other"
        ui.invalidation_callback = None
        ui.activation_callback = None
        ui.surface_enter_callback = None

        canon_calls = []
        ui.classify = lambda _w: "fcurve"
        ui._canonical_surface = lambda w, c: canon_calls.append((w, c)) or None
        ui._remember_surface_geometry = lambda _s, _c: None

        widget = object()
        move_ev = type(
            "MouseEvent",
            (),
            {"type": lambda self: event_values["MouseMove"], "buttons": lambda self: 0},
        )()
        ui._observe(widget, move_ev)
        self.assertEqual(1, len(canon_calls))

        # Prunes dead widgets when _mouse_tracking reaches threshold
        class FakeWidget(object):
            def __init__(self, alive=True):
                self.alive = alive
                self.tracking = False

            def metaObject(self):
                if not self.alive:
                    raise RuntimeError("deleted")
                return object()

            def hasMouseTracking(self):
                return self.tracking

            def setMouseTracking(self, val):
                self.tracking = bool(val)

        ui._valid_widget = lambda w: isinstance(w, FakeWidget) and w.alive
        dead_widgets = [FakeWidget(alive=False) for _ in range(260)]
        ui._mouse_tracking = {id(w): (w, False) for w in dead_widgets}
        live_widget = FakeWidget(alive=True)
        ui._enable_mouse_tracking(live_widget)
        self.assertEqual({id(live_widget): (live_widget, False)}, ui._mouse_tracking)
        self.assertTrue(live_widget.tracking)

    def test_runtime_time_change_observers_dedup_isolate_and_clear_on_stop(self):
        from mobu_tools_manager.runtime import CommandContext, RuntimeServices

        rt = RuntimeServices.__new__(RuntimeServices)
        rt._time_change_observers = []
        rt.started = True
        rt.scene = type("S", (), {"OnChange": type("E", (), {"Remove": lambda self, cb: None})(), "OnTakeChange": type("E", (), {"Remove": lambda self, cb: None})()})()
        rt.application = type("A", (), {"OnFileOpenCompleted": type("E", (), {"Remove": lambda self, cb: None})(), "OnFileNewCompleted": type("E", (), {"Remove": lambda self, cb: None})()})()
        rt._scene_callback = None
        rt._take_callback = None
        rt._file_open_callback = None
        rt._file_new_callback = None
        rt.ui = type("U", (), {"stop": lambda self: None})()
        rt.interactions = type("I", (), {"stop": lambda self: None})()
        rt.evaluation = type("Ev", (), {"stop": lambda self: None})()
        rt.input = type("In", (), {"stop": lambda self: None})()
        rt.overlays = type("O", (), {"stop": lambda self: None})()
        rt.graph_transforms = type("G", (), {"clear": lambda self: None})()
        rt.hik = type("H", (), {"invalidate": lambda self: None})()
        rt.diagnostics = None

        ctx = CommandContext(rt)
        seen = []

        def good_cb(source):
            seen.append(source)

        def bad_cb(_source):
            raise RuntimeError("boom")

        ctx.add_time_change_observer(bad_cb)
        ctx.add_time_change_observer(good_cb)
        ctx.add_time_change_observer(good_cb)  # dedup
        self.assertEqual(2, len(rt._time_change_observers))

        count = ctx.notify_time_changed("ctrl_wheel")
        self.assertEqual(1, count)
        self.assertEqual(["ctrl_wheel"], seen)

        self.assertTrue(ctx.remove_time_change_observer(good_cb))
        self.assertFalse(ctx.remove_time_change_observer(good_cb))
        self.assertEqual(0, ctx.notify_time_changed("ctrl_wheel"))

        ctx.add_time_change_observer(good_cb)
        rt.stop()
        self.assertEqual([], rt._time_change_observers)

    def test_evaluation_scheduler_coalesces_rapid_fcurve_refreshes_and_invalidates_on_flush_now(self):
        import mobu_tools_manager.runtime as rt_mod

        scene = type("Scene", (), {"calls": 0, "Evaluate": lambda self: setattr(self, "calls", self.calls + 1)})()
        scheduler = EvaluationScheduler(scene, min_fcurve_interval_sec=0.04)
        scheduled = []

        class FakeQTimer(object):
            @staticmethod
            def singleShot(delay, cb):
                scheduled.append((int(delay), cb))

        fake_qt_core = type("QtCore", (), {"QTimer": FakeQTimer})
        with mock.patch.object(rt_mod, "_qt_modules", return_value=(fake_qt_core, object())), mock.patch.object(
            scheduler, "_refresh_fcurve_animation", return_value=True
        ) as refresh_mock:
            # First request schedules immediately (0 ms)
            scheduler.request_fcurve()
            self.assertEqual(1, len(scheduled))
            self.assertEqual(0, scheduled[0][0])
            scheduled.pop(0)[1]()
            self.assertEqual(1, refresh_mock.call_count)

            # Immediate follow-up request within interval schedules trailing timer > 0 ms
            scheduler.request_fcurve()
            scheduler.request_fcurve()  # coalesced into existing pending timer
            self.assertEqual(1, len(scheduled))
            self.assertGreater(scheduled[0][0], 0)

            # flush_now() runs immediately and invalidates the in-flight timer token
            stale_cb = scheduled.pop(0)[1]
            scheduler.flush_now()
            self.assertEqual(2, refresh_mock.call_count)
            stale_cb()
            self.assertEqual(2, refresh_mock.call_count)

    def test_ui_context_mousemove_fast_path_skips_reclassification_on_same_widget(self):
        event_values = {
            "FocusIn": 1,
            "WindowActivate": 2,
            "Enter": 3,
            "MouseMove": 4,
            "Wheel": 5,
            "Resize": 6,
            "DevicePixelRatioChange": 7,
            "Destroy": 8,
        }
        qevent = type("QEvent", (), event_values)
        qevent.Type = qevent
        ui = UIContextService.__new__(UIContextService)
        ui.QtCore = type("QtCore", (), {"QEvent": qevent})
        ui._event_observers = []
        ui.active_widget = None
        ui.active_surface = None
        ui.hovered_widget = None
        ui.hovered_surface = None
        ui.active_classification = "other"
        ui.hovered_classification = "other"
        ui._surface_cache = {}
        ui._surface_miss_times = {}
        ui._surface_generations = {}
        ui._surface_geometry = {}
        ui._mouse_tracking = {}
        ui.invalidation_callback = None
        ui.activation_callback = None
        ui.surface_enter_callback = None
        ui._valid_widget = lambda w: w is not None

        surface = type("Surf", (), {"parentWidget": lambda self: None})()
        classify_calls = []
        ui.classify = lambda w: (classify_calls.append(w), "viewer")[1]
        ui._canonical_surface = lambda w, cls, cursor=None: surface
        ui._remember_surface_geometry = lambda s, cls=None: None

        move_evt = type("Evt", (), {"type": lambda self: 4, "buttons": lambda self: 0})()
        ui._observe(surface, move_evt)
        self.assertEqual(1, len(classify_calls))
        # Second and third MouseMove on same widget must hit fast-path without classify()
        ui._observe(surface, move_evt)
        ui._observe(surface, move_evt)
        self.assertEqual(1, len(classify_calls))


if __name__ == "__main__":
    unittest.main()
