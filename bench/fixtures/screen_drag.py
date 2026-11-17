"""Bench fixture: a drawn desk with cards to drag into boxes (no controls UI Automation can see).
Usage: python screen_drag.py --out state.json"""
import argparse
import json
import os
import tkinter as tk

ap = argparse.ArgumentParser()
ap.add_argument("--out", required=True)
OUT = ap.parse_args().out

state = {"placed": {"Report": None, "Invoice": None, "Letter": None}}


def save():
    tmp = OUT + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(state, f)
    os.replace(tmp, OUT)


root = tk.Tk()
root.title("Desk (bench fixture)")
root.geometry("900x650+60+60")
root.attributes("-topmost", True)
root.after(1000, lambda: root.attributes("-topmost", False))
canvas = tk.Canvas(root, width=900, height=650, bg="#f3f1ea", highlightthickness=0)
canvas.pack()

FONT = ("Segoe UI", 22)
BOXES = {"Archive": (80, 380, 380, 600), "Shred": (520, 380, 820, 600)}
for name, (x1, y1, x2, y2) in BOXES.items():
    canvas.create_rectangle(x1, y1, x2, y2, fill="#dfe8f2", outline="#304050", width=3)
    canvas.create_text((x1 + x2) // 2, y1 + 30, text=name, font=("Segoe UI", 24, "bold"), fill="#101010")

CARDS = {}       # name -> canvas ids (rectangle, text)
for i, name in enumerate(state["placed"]):
    x = 100 + i * 260
    rect = canvas.create_rectangle(x, 100, x + 200, 180, fill="#fff4c2", outline="#404040", width=3)
    text = canvas.create_text(x + 100, 140, text=name, font=FONT, fill="#101010")
    CARDS[name] = (rect, text)

drag = {"name": None, "x": 0, "y": 0}


def press(event):
    for name in reversed(list(CARDS)):
        x1, y1, x2, y2 = canvas.coords(CARDS[name][0])
        if x1 <= event.x <= x2 and y1 <= event.y <= y2:
            drag.update(name=name, x=event.x, y=event.y)
            for item in CARDS[name]:
                canvas.tag_raise(item)
            return


def motion(event):
    if drag["name"]:
        for item in CARDS[drag["name"]]:
            canvas.move(item, event.x - drag["x"], event.y - drag["y"])
        drag.update(x=event.x, y=event.y)


def release(event):
    name = drag["name"]
    if not name:
        return
    x1, y1, x2, y2 = canvas.coords(CARDS[name][0])
    cx, cy = (x1 + x2) / 2, (y1 + y2) / 2
    state["placed"][name] = next((b for b, (bx1, by1, bx2, by2) in BOXES.items()
                                  if bx1 <= cx <= bx2 and by1 <= cy <= by2), None)
    drag["name"] = None
    save()


canvas.bind("<Button-1>", press)
canvas.bind("<B1-Motion>", motion)
canvas.bind("<ButtonRelease-1>", release)
save()
root.mainloop()
