# Exact points in windows worked by sight (9 Dec)

Follows `vision-click.md` and `bridge.md` 1.

## What was missing

A window worked by sight (Aseprite's canvas, any drawn surface) could only be clicked on a target
the screen tools found: words, a mark, or a grounded point. A canvas is one mark, so every click
landed at its centre, and `app_click_at` is refused there (`vision-click.md`: guessed points
missed). Drawing, picking a cell of a grid or a colour in a swatch strip could not be done
(site demo run `20261209-233612-004436-3b05`: 117 steps, nothing drawn).

## The contract

1. A screen target may be a point: `@x,y`, in pixels of the window as the last `screen_find` saw
   it (the same coordinates its marks list). It needs a look first; it is checked to lie inside
   that picture, carried to the screen by `sight.to_screen` (a moved window is refused: look
   again), and the window under it is checked as for any click (`_covered`). Then the click is
   sent and the window looked at again, exactly as a click on a mark.
2. Marks are listed with their size (`at x,y, WxH`), so a point inside a canvas can be worked out
   from its mark (a 32-pixel sprite at 800% is 8 window pixels a cell).
3. `screen_drag` takes `points`: a list of `@x,y` (2 to 400), for a stroke. Every point is
   checked as in 1 before anything is sent; the button goes down at the first, the pointer moves
   through each, it goes up at the last. `from`/`to` keep working.
4. The gate sees a point as it sees a click: the window's app and title, and the OCR words next to
   the point (`target_facts`, `drag_facts`); nothing is looser than a click on a mark there.
5. `app_click_at` on a window worked by sight still refuses, and names `screen_click("@x,y")`.
6. No rule names an app.
7. While cuse sends real mouse or keyboard input, the screen edges glow (`cuse/takeover.py`: the
   panel's `Edge`, on while `own.busy()`, off 2 s after the last input). Click-through, never
   activated, left out of captures unless `[screen] glow_in_captures = true` (demo recordings);
   `[screen] takeover_glow = false` turns it off. Started by a top-level run with the screen or
   app tools.

## Done when

- Tests in `tests/harness/test_screen_tools.py`: a point is parsed, clicked at the window origin
  plus the point, refused outside the picture and with no look, refused when another window is
  there; a drag path sends every point and refuses on one bad point with nothing sent.
- The glow seen on a live screenshot while input is sent, gone 2 s after (done 10 Dec).
- A live run draws a sprite in a canvas app by points and ends done (the site demo).
