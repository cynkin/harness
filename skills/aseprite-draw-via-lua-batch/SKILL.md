---
name: aseprite-draw-via-lua-batch
description: Create/draw/save an Aseprite sprite reliably by running a Lua script in Aseprite batch mode, then verify the result as ASCII art instead of trusting the GUI.
---

## When to use
The user wants a sprite/named art file made in Aseprite ("make a human", "draw X", "save as .aseprite"). Clicking pixels in the Aseprite canvas via UI automation is slow and imprecise; scripting is exact and repeatable.

## Procedure
1. Find the exe: `Get-Process aseprite | Select-Object -ExpandProperty Path` (on this machine: `C:\aseprite\build\bin\aseprite.exe`).
2. Write a Lua script in the working folder. Core API that works (v1.3.x):
   - `local spr = Sprite(W, H, ColorMode.RGB); app.activeSprite = spr`
   - `local layer = spr.layers[1]; layer.name = "..."`
   - `local cel = layer:cel(1); if not cel then cel = spr:newCel(layer,1) end`
   - `cel.image:putPixel(x, y, Color{r=,g=,b=,a=})`, `image:clear(Color{...a=0})` for a transparent bg
   - `spr:saveAs(path)` then `spr:saveCopyAs(path .. ".png")` for a preview
   - `app.refresh()` before saving
3. Define your own helpers in the script — there is no built-in line/fill you can rely on: tapered capsule (limb), filled ellipse, filled rect, ray-cast polygon fill, and `polyOutline` = stroke every polygon edge with a capsule of `w/2` (gives clean outlines).
4. Run: `& '<exe>' -b --script '<script.lua>'` (exit 0, prints from `print()` come back).
5. Verify without needing eyes on the canvas: downsample the exported PNG to ASCII with System.Drawing, mapping alpha<32 -> '.', and luminance to '#/+/o'. The silhouette then reads clearly.

## Pitfalls
- `saveCopyAs` fails with "Cannot save file ... in the given location" if any app (Photos!) still has the PNG open. Close it and re-run.
- `aseprite.exe <file>` does NOT reliably open a new window/tab in an already-running instance; PowerShell `MainWindowTitle` staying "Sprite - Aseprite" means it didn't load. There is no `--new-instance` flag in this build. Don't burn turns on Ctrl+O / OCR menu clicks — the window may be covered by another app.
- `app_click` on Aseprite can report "control N is covered by ..." — that's focus, not a bug in the sprite.
- Draw order = back to front (legs, shoes, hips, arms, torso, neck, head) so each part's outline separates it from the part behind.
- Check the head/torso junction: a chin ellipse that reaches past the shoulder line hides the neck and reads as "no neck". Keep ~8-10px of neck.

## Verification
Read the saved `.aseprite` header directly: magic at offset 4 must be 0xA5E0, width at 8, height at 10, depth at 12 (32 = RGBA). Plus the ASCII silhouette and a `look()` on the PNG in Photos.
