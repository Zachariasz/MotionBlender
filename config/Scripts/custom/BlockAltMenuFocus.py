from __future__ import absolute_import, print_function
import traceback

FEATURE_ID = "input.block_alt_menu_focus"
TOOL_NAME = "Block Alt Menu Focus"

def _show_error(details):
    """Display error details."""
    try:
        from pyfbsdk import FBMessageBox
        FBMessageBox(TOOL_NAME, str(details), "OK")
    except Exception:
        print("[{}] Error:".format(TOOL_NAME))
        print(details)

def start_block_alt_menu_focus():
    """Start the Block Alt Menu Focus feature."""
    from mobu_tools_manager import dispatch, enable
    enable(FEATURE_ID)
    return dispatch(FEATURE_ID)

def stop_existing_controller():
    """Stop any existing controller for this feature."""
    from mobu_tools_manager import disable
    return disable(FEATURE_ID)

def get_block_alt_menu_focus_controller():
    """Retrieve the manager-tracked status for Block Alt Menu Focus."""
    from mobu_tools_manager import get_manager
    return get_manager().feature_status(FEATURE_ID)

def run_with_error_dialog():
    """Run the feature with error handling."""
    try:
        start_block_alt_menu_focus()
    except Exception as e:
        details = traceback.format_exc()
        _show_error(details)

# Auto-run if enabled in globals
if globals().get("BLOCK_ALT_MENU_FOCUS_AUTORUN", True):
    run_with_error_dialog()
