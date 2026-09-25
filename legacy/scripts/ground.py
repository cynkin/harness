"""Debug grounding: where does the agent think an element is, and does clicking work?

    python scripts/ground.py "the microphone icon in the search bar"
    python scripts/ground.py "the Images tab" --click
    python scripts/ground.py --marks-only          # just show what UIA exposes

Writes runs/pred.png with the prediction drawn on it. All the logic lives in
agent/vision.py and agent/marks.py — this only visualizes it.
"""
import argparse, time
from PIL import ImageDraw
from agent import config, marks, primitives, vision

p = argparse.ArgumentParser()
p.add_argument("target", nargs="?", help="what to find, in plain English")
p.add_argument("--click", action="store_true", help="actually click it")
p.add_argument("--marks-only", action="store_true", help="enumerate controls and stop")
p.add_argument("--pixels", action="store_true", help="force pixel prediction, skip UIA")
p.add_argument("--delay", type=int, default=5, help="seconds to alt-tab away")
args = p.parse_args()

if not args.target and not args.marks_only:
    p.error("give a target, or use --marks-only")

print(f"host={config.HOST}  model={config.VLM}  grounding={config.GROUNDING}")
print(f"screen={primitives.SCREEN_W}x{primitives.SCREEN_H}  grabbing in...")
for i in range(args.delay, 0, -1):
    print(i, end=" ", flush=True); time.sleep(1)
print()

img = primitives.screenshot()
elements = [] if args.pixels else marks.enumerate_elements(primitives.SCREEN_W, primitives.SCREEN_H)
print(f"UIA exposed {len(elements)} clickable elements")
# The address memory files lessons under (agent/memory.py); "" means no memory here.
print(f"page address: {primitives.page_address() or '(none: memory is off for this window)'}")
if elements:
    print(marks.describe_elements(elements))
    # Where links lead, as the gate on other websites sees them (docs/security.md).
    for e in elements:
        if e.url:
            print(f"  link {e.index} leads to {e.url}   (on {e.page or 'an unreported page'})")
    if any(e.kind == "HyperlinkControl" for e in elements) and not any(e.url for e in elements):
        print("NOTE: the links report no address, so the gate on other websites cannot judge them.")
if 0 < len(elements) < 10:
    print('''NOTE: that is very few. If this is Chrome, Edge or an Electron app,
            it is showing you window chrome only. Restart the browser with
           --force-renderer-accessibility to expose the page itself.''')

if args.marks_only:
    out = config.RUNS_DIR / "pred.png"
    marks.annotate(img, elements).save(out)
    print("saved", out)
    raise SystemExit

t0 = time.time()
if elements:
    index = vision.pick_mark(marks.annotate(img, elements),
                             marks.describe_elements(elements), args.target)
    chosen = next((e for e in elements if e.index == index), None)
    print(f"model picked #{index} -> {chosen}   ({time.time() - t0:.1f}s)")
else:
    chosen = None

marked = marks.annotate(img, elements)
d = ImageDraw.Draw(marked)

if chosen is not None:
    x, y = chosen.center
    source = f"marks #{chosen.index}"
else:
    x, y = vision.locate(img, args.target)
    source = "pixel prediction"
    print(f"fell back to pixel prediction   ({time.time() - t0:.1f}s)")

cx, cy = primitives.to_click_space(x, y, img)
d.ellipse([x - 16, y - 16, x + 16, y + 16], outline="yellow", width=6)
d.text((x + 22, y - 10), f"{args.target} ({source})", fill="yellow")
out = config.RUNS_DIR / "pred.png"
marked.save(out)
print(f"via {source}: image=({x:.0f}, {y:.0f})  click=({cx:.0f}, {cy:.0f})")
print("saved", out)

if args.click:
    primitives.click(args.target, img)
    print("clicked")
