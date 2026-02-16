"""Example plugin placeholder.

In later versions, BEE can load plugins from this folder and register:
- custom actions
- custom locator rules
- hooks (before/after step, before/after scenario)
"""
def register(registry):
    registry["actions"]["wait_for_overlay"] = {
        "description": "Wait for overlay to disappear",
        "callable": None
    }
