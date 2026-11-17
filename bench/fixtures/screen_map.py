"""Bench fixture: a drawn harbour map (no controls UI Automation can see).
Usage: python screen_map.py --out state.json"""
import argparse
import json
import math
import os
import tkinter as tk

ap = argparse.ArgumentParser()
ap.add_argument("--out", required=True)
OUT = ap.parse_args().out

state = {"clicked": [], "clicks": []}


def save():
    tmp = OUT + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(state, f)
    os.replace(tmp, OUT)


root = tk.Tk()
root.title("Harbour map (bench fixture)")
root.geometry("900x650+60+60")
root.attributes("-topmost", True)
root.after(1000, lambda: root.attributes("-topmost", False))
canvas = tk.Canvas(root, width=900, height=650, bg="#bfe0f0", highlightthickness=0)
canvas.pack()

FONT = ("Segoe UI", 20, "bold")
# name -> (kind, geometry, fill, label position)
DISTRICTS = {
    "Lighthouse": ("poly", [60, 90, 300, 90, 340, 230, 100, 260], "#f3e9a8", (200, 170)),
    "Fish Market": ("poly", [380, 90, 640, 80, 660, 240, 400, 250], "#f0c9a0", (520, 165)),
    "Old Town": ("poly", [60, 330, 330, 320, 350, 560, 80, 580], "#d9cdb8", (205, 450)),
    "Shipyard": ("oval", [560, 330, 760, 530], "#d93a3a", (660, 430)),
    "Ferry Pier": ("poly", [420, 600, 520, 420, 620, 600], "#4cbf5c", (520, 560)),
}

canvas.create_text(450, 35, text="Harbour district map", font=("Segoe UI", 24), fill="#102030")
for name, (kind, g, fill, (tx, ty)) in DISTRICTS.items():
    if kind == "poly":
        canvas.create_polygon(*g, fill=fill, outline="#303030", width=3)
    else:
        canvas.create_oval(*g, fill=fill, outline="#303030", width=3)
    canvas.create_text(tx, ty, text=name, font=FONT, fill="#101010")
status = canvas.create_text(450, 630, text="Selected: none", font=("Segoe UI", 16), fill="#102030")


def inside_poly(x, y, pts):
    ps = list(zip(pts[0::2], pts[1::2]))
    hit = False
    for i, (x1, y1) in enumerate(ps):
        x2, y2 = ps[(i + 1) % len(ps)]
        if (y1 > y) != (y2 > y) and x < (x2 - x1) * (y - y1) / (y2 - y1) + x1:
            hit = not hit
    return hit


def inside(event, kind, g):
    if kind == "poly":
        return inside_poly(event.x, event.y, g)
    cx, cy, rx, ry = (g[0] + g[2]) / 2, (g[1] + g[3]) / 2, (g[2] - g[0]) / 2, (g[3] - g[1]) / 2
    return math.hypot((event.x - cx) / rx, (event.y - cy) / ry) <= 1


def click(event):
    state["clicks"].append([event.x, event.y])
    for name, (kind, g, _fill, _pos) in DISTRICTS.items():
        if inside(event, kind, g):
            state["clicked"].append(name)
            canvas.itemconfigure(status, text=f"Selected: {name}")
            break
    save()


canvas.bind("<Button-1>", click)
save()
root.mainloop()
