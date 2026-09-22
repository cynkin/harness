"""The browser, read and driven through the page itself rather than the screen.

cdp.py      the only code that speaks the Chrome DevTools Protocol
observe.js  one read of the page: its controls, their values, what covers them
page.py     observe / act / settle on one tab

The loop that drives a Page is agent/engine.py; Jev is agent/jev.py.
"""
