"""The browser, read and driven through the page itself rather than the screen.

cdp.py      the only code that speaks the Chrome DevTools Protocol
observe.js  one read of the page: its controls, their values, what covers them
page.py     observe / act / settle on one tab
jev.py      the only code that speaks to TypeSafe's Jev
engine.py   the loop: observe -> filter -> decide -> gate -> act -> settle
"""
