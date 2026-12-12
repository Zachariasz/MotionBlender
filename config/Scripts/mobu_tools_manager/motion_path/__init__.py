"""3D Viewport Motion Path Smooth & Grab brush controllers."""

from __future__ import absolute_import

from .foot_pin import (
    FootPinController,
    active_foot_pin,
    stop_active_foot_pin,
    toggle_foot_pin,
)
from .grab_brush import (
    MotionPathGrabBrushController,
    active_motion_path_grab_brush,
    stop_active_motion_path_grab_brush,
    toggle_motion_path_grab_brush,
)
from .smooth_brush import (
    MotionPathSmoothBrushController,
    active_motion_path_smooth_brush,
    stop_active_motion_path_smooth_brush,
    toggle_motion_path_smooth_brush,
)


def stop_all_motion_path_brushes():
    stop_active_motion_path_smooth_brush()
    stop_active_motion_path_grab_brush()
    stop_active_foot_pin()


__all__ = (
    "FootPinController",
    "MotionPathGrabBrushController",
    "MotionPathSmoothBrushController",
    "active_foot_pin",
    "active_motion_path_grab_brush",
    "active_motion_path_smooth_brush",
    "stop_active_foot_pin",
    "stop_active_motion_path_grab_brush",
    "stop_active_motion_path_smooth_brush",
    "stop_all_motion_path_brushes",
    "toggle_foot_pin",
    "toggle_motion_path_grab_brush",
    "toggle_motion_path_smooth_brush",
)
