"""How many bytes does one screenshot cost, at each format and width?

    python scripts/payload.py

Measures your real screen, since compressibility depends entirely on what is on
it. Pair it with scripts/bench.py: this tells you what a setting costs, that
tells you what it buys.
"""
import time
from agent import config, ollama, primitives

print("Switch to a representative screen. Grabbing in...")
for i in range(5, 0, -1):
    print(i, end=" ", flush=True); time.sleep(1)
print()

img = primitives.screenshot()
original = (config.IMAGE_FORMAT, config.MAX_IMAGE_WIDTH)
print(f"capture: {img.width}x{img.height}\n")

try:
    for fmt in ("PNG", "JPEG"):
        cells = []
        for width in (None, 1600, 1280, 1024):
            config.IMAGE_FORMAT, config.MAX_IMAGE_WIDTH = fmt, width
            kb = len(ollama._encode(img)) / 1024
            cells.append(f"{str(width or img.width):>4}px {kb:6.0f} KB")
        print(f"  {fmt:5} " + "  ".join(cells))
finally:
    config.IMAGE_FORMAT, config.MAX_IMAGE_WIDTH = original

print(f"\ncurrently configured: {original[0]} at {original[1] or 'full'} width")
print("Two VLM calls per step, so a step costs roughly twice the figure above.")
