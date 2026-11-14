"""Compatibility launcher for the manager-owned Antigravity bridge service."""

from mobu_tools_manager import dispatch, enable, get_manager


manager = get_manager()
if not manager.is_enabled("developer.antigravity_bridge"):
    enable("developer.antigravity_bridge")
dispatch("developer.antigravity_bridge")
