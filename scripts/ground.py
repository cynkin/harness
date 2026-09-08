"""Debug grounding: where does the VLM think an element is, and does clicking it work?

    python scripts/ground.py "the microphone icon in the search bar"
    python scripts/ground.py "the Images tab" --click

Writes runs/pred.png with the predicted point circled. Everything about *how* to locate
lives in agent/vision.py — this script only visualizes it.
"""
import argparse, time
from PIL import ImageDraw
from agent import config, primitives, vision

p = argparse.ArgumentParser()
p.add_argument("target", help="what to find, in plain English")
p.add_argument("--click", action="store_true", help="actually click it")
p.add_argument("--delay", type=int, default=5, help="seconds to alt-tab away")
args = p.parse_args()

print(f"host={config.HOST} model={config.VLM}")
print(f"screen={primitives.SCREEN_W}x{primitives.SCREEN_H}  grabbing in...")
for i in range(args.delay, 0, -1):
    print(i, end=" ", flush=True); time.sleep(1)
print()

img = primitives.screenshot()
t0 = time.time()
x, y = vision.locate(img, args.target)
cx, cy = primitives.to_click_space(x, y, img)
print(f"image={img.size}  predicted=({x:.0f}, {y:.0f})  click=({cx:.0f}, {cy:.0f})  {time.time()-t0:.1f}s")

dr = ImageDraw.Draw(img)
dr.ellipse([x - 14, y - 14, x + 14, y + 14], outline="lime", width=5)
dr.text((x + 18, y - 8), args.target, fill="lime")
out = config.RUNS_DIR / "pred.png"
img.save(out)
print("saved", out)

if args.click:
    primitives.click(args.target, img)
    print("clicked")
