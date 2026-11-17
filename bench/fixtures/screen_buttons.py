"""Bench fixture: a window drawn on one canvas (no controls UI Automation can see).
Three colour buttons and Apply. Usage: python screen_buttons.py --out state.json"""
import argparse
import json
import os
import tkinter as tk

ap = argparse.ArgumentParser()
ap.add_argument("--out", required=True)
OUT = ap.parse_args().out

state = {"chosen": None, "applied": None, "clicks": []}


def save():
    tmp = OUT + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(state, f)
    os.replace(tmp, OUT)


root = tk.Tk()
root.title("Palette (bench fixture)")
root.geometry("900x650+60+60")
root.attributes("-topmost", True)
root.after(1000, lambda: root.attributes("-topmost", False))
canvas = tk.Canvas(root, width=900, height=650, bg="#f6f4ef", highlightthickness=0)
canvas.pack()

FONT = ("Segoe UI", 24)
BUTTONS = {"Crimson": (60, 150, 300, 250), "Emerald": (330, 150, 570, 250), "Cobalt": (600, 150, 840, 250),
           "Apply": (330, 360, 570, 450)}
FILL = {"Crimson": "#f2c4c4", "Emerald": "#c4ecd0", "Cobalt": "#c4d4f2", "Apply": "#e6e0c8"}

canvas.create_text(450, 70, text="Pick a colour, then press Apply", font=("Segoe UI", 28), fill="#202020")
for name, (x1, y1, x2, y2) in BUTTONS.items():
    canvas.create_rectangle(x1, y1, x2, y2, fill=FILL[name], outline="#404040", width=3)
    canvas.create_text((x1 + x2) // 2, (y1 + y2) // 2, text=name, font=FONT, fill="#101010")
status = canvas.create_text(450, 550, text="Chosen: none", font=FONT, fill="#101010")


def show():
    text = f"Chosen: {state['chosen'] or 'none'}"
    if state["applied"]:
        text += f"    Applied: {state['applied']}"
    canvas.itemconfigure(status, text=text)


def click(event):
    state["clicks"].append([event.x, event.y])
    for name, (x1, y1, x2, y2) in BUTTONS.items():
        if x1 <= event.x <= x2 and y1 <= event.y <= y2:
            if name == "Apply":
                state["applied"] = state["chosen"]
            else:
                state["chosen"] = name
    show()
    save()


canvas.bind("<Button-1>", click)
save()
root.mainloop()
