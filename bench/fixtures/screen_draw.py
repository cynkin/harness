"""Bench fixture: a drawn sketch pad (no controls UI Automation can see).
Usage: python screen_draw.py --out state.json"""
import argparse
import json
import math
import os
import tkinter as tk

ap = argparse.ArgumentParser()
ap.add_argument("--out", required=True)
OUT = ap.parse_args().out

START, FINISH = (150, 450), (700, 200)
state = {"strokes": [], "connects": False}
current = []


def save():
    tmp = OUT + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(state, f)
    os.replace(tmp, OUT)


root = tk.Tk()
root.title("Sketch pad (bench fixture)")
root.geometry("900x650+60+60")
root.attributes("-topmost", True)
root.after(1000, lambda: root.attributes("-topmost", False))
canvas = tk.Canvas(root, width=900, height=650, bg="#fbfaf6", highlightthickness=0)
canvas.pack()

canvas.create_text(450, 40, text="Draw a line from Start to Finish", font=("Segoe UI", 24), fill="#202020")
for (x, y), label in ((START, "Start"), (FINISH, "Finish")):
    canvas.create_oval(x - 14, y - 14, x + 14, y + 14, fill="#1a1a1a")
    canvas.create_text(x, y + 40, text=label, font=("Segoe UI", 24, "bold"), fill="#101010")


def near(p, target):
    return math.hypot(p[0] - target[0], p[1] - target[1]) <= 30


def press(event):
    current.clear()
    current.append([event.x, event.y])


def motion(event):
    if current:
        x0, y0 = current[-1]
        canvas.create_line(x0, y0, event.x, event.y, width=4, fill="#c0392b", capstyle="round")
        current.append([event.x, event.y])


def release(event):
    if not current:
        return
    motion(event)
    state["strokes"].append([list(p) for p in current])
    state["connects"] = any(len(s) > 1 and near(s[0], START) and near(s[-1], FINISH) for s in state["strokes"])
    current.clear()
    save()


canvas.bind("<Button-1>", press)
canvas.bind("<B1-Motion>", motion)
canvas.bind("<ButtonRelease-1>", release)
save()
root.mainloop()
