# cuse

A local-first computer-use agent. A vision model reads the screen, a text model
decides the next action, and `pyautogui` performs it. Both models run on your own
Ollama box — nothing leaves the LAN.

## Layout

Each layer depends only on the ones below it, so you can reason about (and replace)
one at a time.

```
agent/
  config.py       every knob: host, model names, timeouts, image format
  ollama.py       the only code that speaks HTTP
  vision.py       image in, answer out — describe / ask / locate / is_true
  primitives.py   the only code that touches the OS — screenshot, click, act
  loop.py         the ReAct loop: perceive -> plan -> approve -> act -> check
scripts/          human-driven, they take over your mouse
tests/            automated and safe, they never touch input
```

## Setup

```bash
python -m venv .venv
.venv/Scripts/activate
pip install -e ".[dev]"
echo 'HOST=localhost' > .env      # or the hostname of your Ollama box
```

Pull the two models on the host:

```bash
ollama pull qwen3:8b
ollama pull hf.co/mradermacher/MAI-UI-8B-GGUF:Q4_K_M
```

## Use

```bash
pytest                                          # offline unit tests + host reachability
python scripts/demo.py "search for raft consensus" --dry   # plan only, no input sent
python scripts/demo.py                                     # for real
python scripts/ground.py "the Images tab"       # debug grounding -> runs/pred.png
python scripts/bench.py --reps 3                # success rate per tier
python scripts/payload.py                       # screenshot bytes per format/width
```

Start with `--dry`. It runs the full perceive/plan cycle and prints the actions it
would take without sending a single click.

## Safety

- `pyautogui.FAILSAFE` is on: slam the pointer into a screen corner to abort.
- `loop.RISKY` gates anything that reads as destructive (send, delete, pay, password…)
  behind a `[y/N]` prompt.
- `run(..., dry=True)` never sends input events.

## Where the time goes

A step costs up to two VLM round trips (describe the screen, ground a click) plus
one planner call. The loop prints its own per-step timing, and marks steps that
reused a cached screen description instead of re-describing.

Screenshots dominate the bytes on the wire. Shrinking them (`MAX_IMAGE_WIDTH`)
matters much more than the format does — at full resolution PNG beats JPEG on a
UI capture, and only after downscaling does JPEG pull ahead. Measure your own
screen with `scripts/payload.py`, then check what the setting costs in accuracy
with `scripts/bench.py`.
