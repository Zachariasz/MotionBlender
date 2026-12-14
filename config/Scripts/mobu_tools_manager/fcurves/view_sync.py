"""Shared FCurve camera-snap and repaint-settle coordination for brushes."""

from __future__ import absolute_import


SUPPORTED_CAMERA_SYNC_MODES = ("auto", "always_frame", "off")
MAX_SETTLE_RETRIES = 2
DEFAULT_SETTLE_MS = 45
SNAP_SETTLE_MS = 55
WHEEL_SETTLE_MS = 75
RETRY_SETTLE_MS = 100


def _valid_widget(widget):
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


def transform_is_synced(transform):
    """Return True if ``transform`` reports verified alignment (or lacks metadata)."""
    if transform is None:
        return False
    flag = getattr(transform, "is_synced", None)
    if flag is None:
        return True
    return bool(flag)


def transform_sdk_span(transform):
    """Return the SDK time span recorded when ``transform`` was captured."""
    if transform is None:
        return None
    sdk_span = getattr(transform, "sdk_time_span", None)
    if sdk_span is not None:
        return sdk_span
    return getattr(transform, "time_span", None)


def snap_fcurve_camera(context, surface=None, selected_only=False):
    """Snap MotionBuilder's FCurve Editor camera via ``FBFCurveEditorUtility.Frame``."""
    framed = False
    fcurves = getattr(context, "fcurves", None)
    frame_fn = getattr(fcurves, "frame_editor", None) if fcurves is not None else None
    if callable(frame_fn):
        try:
            framed = bool(frame_fn(bool(selected_only)))
        except Exception:
            framed = False
    if not framed:
        try:
            from pyfbsdk import FBFCurveEditorUtility

            utility = FBFCurveEditorUtility()
            try:
                framed = bool(utility.Frame(bool(selected_only)))
            except Exception:
                framed = bool(utility.Frame(bool(selected_only), None))
        except Exception:
            framed = False

    if framed and _valid_widget(surface):
        try:
            surface.update()
        except Exception:
            pass
    return framed


class CameraSyncController(object):
    """Own bounded single-shot settle timers and camera-navigation state."""

    def __init__(self, on_settle):
        self._on_settle = on_settle
        self.navigating = False
        self.syncing = False
        self._last_digest = None
        self._retries = 0
        self._allow_retry = False
        self._timer = None

    @property
    def suppress_highlights(self):
        return bool(self.navigating)

    def _ensure_timer(self):
        if self._timer is not None:
            return self._timer
        try:
            try:
                from PySide6 import QtCore
            except ImportError:
                from PySide2 import QtCore
        except Exception:
            return None
        timer = QtCore.QTimer()
        timer.setSingleShot(True)
        timer.timeout.connect(self._handle_timeout)
        self._timer = timer
        return timer

    def _stop_timer(self):
        timer = self._timer
        if timer is not None:
            try:
                timer.stop()
            except Exception:
                pass

    def begin_navigation(self, previous_digest=None):
        """Suspend highlights while an active pan/zoom drag is underway."""
        if not self.navigating and previous_digest is not None:
            self._last_digest = previous_digest
        self.navigating = True
        self.syncing = True
        self._retries = 0
        self._stop_timer()

    def schedule_settle(
        self,
        delay_ms=DEFAULT_SETTLE_MS,
        previous_digest=None,
        allow_retry=True,
        keep_navigating=False,
    ):
        """Schedule a bounded single-shot recapture after a view change."""
        if previous_digest is not None and self._last_digest is None:
            self._last_digest = previous_digest
        if not keep_navigating:
            self.navigating = False
        self.syncing = True
        self._retries = 0
        self._allow_retry = bool(allow_retry)
        timer = self._ensure_timer()
        if timer is None:
            self.navigating = False
            self.syncing = False
            return False
        try:
            timer.start(max(1, int(delay_ms)))
            return True
        except Exception:
            self.navigating = False
            self.syncing = False
            return False

    def trigger_camera_snap(
        self,
        context,
        surface=None,
        selected_only=False,
        previous_digest=None,
    ):
        """Snap the FCurve camera and schedule a repaint-settle recapture."""
        self._last_digest = previous_digest
        framed = snap_fcurve_camera(
            context,
            surface=surface,
            selected_only=selected_only,
        )
        if not framed:
            return False
        self.navigating = True
        self.syncing = True
        self._retries = 0
        self._allow_retry = True
        timer = self._ensure_timer()
        if timer is None:
            self.navigating = False
            self.syncing = False
            return True
        try:
            timer.start(SNAP_SETTLE_MS)
        except Exception:
            self.navigating = False
            self.syncing = False
        return True

    def finish_or_retry(self, new_digest):
        """Decide whether OpenGL repainted or needs one more bounded settle tick."""
        unchanged = (
            self._allow_retry
            and self._last_digest is not None
            and new_digest is not None
            and new_digest == self._last_digest
            and self._retries < MAX_SETTLE_RETRIES
        )
        if unchanged:
            self._retries += 1
            timer = self._ensure_timer()
            if timer is not None:
                try:
                    timer.start(RETRY_SETTLE_MS)
                    return False
                except Exception:
                    pass
        self.navigating = False
        self.syncing = False
        self._last_digest = new_digest
        self._retries = 0
        self._allow_retry = False
        return True

    def cancel_pending(self):
        """Cancel pending timers (e.g. before synchronous flush on LMB press)."""
        self._stop_timer()
        self.navigating = False
        self.syncing = False
        self._retries = 0
        self._allow_retry = False

    def _handle_timeout(self):
        self.navigating = False
        callback = self._on_settle
        if callable(callback):
            callback()

    def stop(self):
        timer = self._timer
        self._timer = None
        if timer is not None:
            try:
                timer.stop()
                timer.deleteLater()
            except Exception:
                pass
        self.navigating = False
        self.syncing = False
        self._last_digest = None
        self._retries = 0
        self._allow_retry = False
