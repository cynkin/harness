"""The native engine: the web engine's loop over a Windows app's UI Automation tree.

window.py  a Window: one app's top-level windows read as the web engine's state,
           and acted on through UI Automation patterns and posted clicks

The loop, the gates and the profile are the web engine's own (agent/web/engine.py):
a Window answers the same calls a Page does.
"""
