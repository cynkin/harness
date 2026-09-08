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
```

Start with `--dry`. It runs the full perceive/plan cycle and prints the actions it
would take without sending a single click.

## Safety

- `pyautogui.FAILSAFE` is on: slam the pointer into a screen corner to abort.
- `loop.RISKY` gates anything that reads as destructive (send, delete, pay, password…)
  behind a `[y/N]` prompt.
- `run(..., dry=True)` never sends input events.

## Where the time goes

Each step costs two VLM round trips (one to describe the screen, one to ground a
click) plus one planner call. Screenshots dominate the bytes on the wire, so
`config.IMAGE_FORMAT` defaults to JPEG. The per-step timing printed by the loop is
the number to watch.
