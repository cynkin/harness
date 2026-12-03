"""Prints the CSS linear() easing and duration for each spring token (docs/designs/app-v4.md).

Unit mass, from 0 to 1, semi-implicit Euler at 600 Hz, one point every 1/60 s until settled
within 0.1 %. The same maths as the page in dev/reference.html. Paste the output into tokens.css.
"""
import math

SPRINGS = [("snappy", 400, 30), ("smooth", 260, 30), ("bouncy", 300, 20)]


def spring(k, c):
    x = v = t = last = 0.0
    dt, pts = 1 / 600, []
    while t < 2:
        v += (-k * (x - 1) - c * v) * dt
        x += v * dt
        t += dt
        if t - last >= 1 / 60:
            pts.append(x)
            last = t
        if abs(1 - x) < 0.001 and abs(v) < 0.01:
            break
    pts.append(1)
    return "linear(0, " + ", ".join(f"{p:.4f}" for p in pts) + ")", math.floor(t * 1000 + 0.5)


if __name__ == "__main__":
    for name, k, c in SPRINGS:
        easing, ms = spring(k, c)
        print(f"  --spring-{name}: {easing};\n  --dur-{name}: {ms}ms;")
