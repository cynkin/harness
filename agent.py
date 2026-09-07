import re, time, requests, pyautogui
from PIL import ImageChops
from primitives import screenshot, _ask_model, click, wait_until

PLANNER = "qwen3:8b"
OLLAMA  = "http://localhost:11434/api/generate"
pyautogui.FAILSAFE = True

RISKY = re.compile(
    r'\b(send|submit|delete|remove|confirm|purchase|buy|pay|publish|post|'
    r'disable|turn off|deactivate|revoke|reset|overwrite|format|rm|'
    r'2fa|two.factor|password|sign out|log out)\b', re.I)

def _ask_text(prompt):
    r = requests.post(OLLAMA, json={
        "model": PLANNER, "prompt": prompt, "stream": False, "think": False,
        "options": {"temperature": 0.2, "num_predict": 300, "num_ctx": 4096}}, timeout=300)
    r.raise_for_status()
    return re.sub(r'<think>.*?</think>', '', r.json()["response"], flags=re.S).strip()

def perceive():
    return _ask_model(screenshot(),
        "Describe this screen in at most 3 short lines: which application or page is "
        "open, the main interactive elements, and any text typed into input fields. "
        "Be factual. Do not suggest actions.", num_predict=120)

def ask_screen(question):
    return _ask_model(screenshot(),
        f"Answer this question about the screenshot factually and briefly: {question}",
        num_predict=120)

def changed(before, after, threshold=0.002):
    """True if the screen visibly changed between two screenshots."""
    a = before.resize((160, 90)).convert("L")
    b = after.resize((160, 90)).convert("L")
    diff = ImageChops.difference(a, b)
    changed_px = sum(1 for p in diff.getdata() if p > 20)
    return changed_px / (160 * 90) > threshold

SCHEMA = """You plan computer actions. Output EXACTLY ONE line:
look: <question about what is currently on screen>
click: <description of the element to click>
type: <text>
key: <combo, e.g. enter or ctrl+a>
clear: x
scroll: <down|up|bottom|top>
wait: <condition>
ask: <question for the human>
done: <summary>

Notes:
- The screen summary is incomplete. If you need to know whether something exists
  (an icon, a button, page numbers), use `look` first.
- You may click things not mentioned in the summary. Describe them by their
  appearance and location; the vision system will find them.
- Content below the fold is not visible. Use `scroll: bottom` to reach page
  numbers, footers, or buttons at the end of a page.
- One action only. If the goal is achieved, output done.
- The vision system finds elements by appearance and position, NOT by rank.
  It cannot resolve "first", "second", "last", or "top result". Describe the
  target's visual position instead: "the leftmost image in the top row of the
  results grid".
- Complete the goal's steps strictly in the order written. Do not skip ahead.
"""

def plan(goal, screen, history):
    hist = "\n".join(f"- {h}" for h in history[-8:]) or "- (none)"
    out = _ask_text(f"{SCHEMA}\n\nGOAL: {goal}\n\nCURRENT SCREEN:\n{screen}\n\n"
                    f"ALREADY DONE (do not repeat):\n{hist}\n\nNext action:")
    m = re.search(r'\b(look|click|type|key|clear|scroll|wait|ask|done)\s*:\s*(.*)', out, re.I)
    if not m:
        raise ValueError(f"unparseable: {out!r}")
    return m.group(1).lower(), m.group(2).strip()

def approve(verb, arg):
    if not RISKY.search(arg):
        return True
    print(f"\n  !! RISKY: {verb}: {arg}")
    return input("  allow? [y/N] > ").strip().lower() == "y"

def run(goal, max_steps=20, dry=False):
    history = []
    for n in range(max_steps):
        screen = perceive()
        verb, arg = plan(goal, screen, history)
        print(f"[{n}] {verb}: {arg}")

        recent = [h.split(" -> ")[0] for h in history[-5:]]
        if f"{verb}: {arg}" in recent:
            print("  (repeated action — forcing different approach)")
            history.append(
                f"FAILED REPEATEDLY: '{verb}: {arg}' was already tried and did not "
                f"progress. Do NOT try it again. Use a completely different method.")
            continue
        if history and f"{verb}: {arg}" == history[-1]:
            print("  (repeat detected — skipping)")
            history.append(f"REFUSED duplicate {verb}: {arg}"); continue
        if verb == "done":
            print("FINISHED:", arg); return arg
        if verb == "ask":
            ans = input(f"  agent asks: {arg}\n  > ")
            history.append(f"asked '{arg}', human said '{ans}'"); continue
        if verb == "look" and sum(1 for h in history[-3:] if h.startswith("looked")) >= 2:
            history.append("Too many look actions. Take a real action now, not another look.")
            continue
        if verb == "look":
            answer = ask_screen(arg)
            print(f"  -> {answer}")
            history.append(f"looked: '{arg}' -> {answer}"); continue
        if dry:
            history.append(f"{verb}: {arg}"); continue
        if verb in ("click", "type", "key", "clear") and not approve(verb, arg):
            history.append(f"human REFUSED: {verb}: {arg}"); continue

        before = screenshot()
        if verb == "click":
            click(arg)
        elif verb == "type":
            pyautogui.write(arg, interval=0.02)
        elif verb == "key":
            pyautogui.hotkey(*arg.lower().split("+"))
        elif verb == "clear":
            pyautogui.hotkey('ctrl', 'a'); pyautogui.press('delete')
        elif verb == "scroll":
            a = arg.lower()
            if   a.startswith("bottom"): pyautogui.press('end')
            elif a.startswith("top"):    pyautogui.press('home')
            elif a.startswith("up"):     pyautogui.scroll(600)
            else:                        pyautogui.scroll(-600)
        elif verb == "wait":
            try: wait_until(arg, timeout=30)
            except TimeoutError as e:
                history.append(f"wait failed: {e}"); continue
        elif verb == "launch":
            pyautogui.press('win')
            time.sleep(0.6)
            pyautogui.write(arg, interval=0.03)
            time.sleep(1.2)
            pyautogui.press('enter')
            time.sleep(2.5)


        time.sleep(0.5)
        if verb == "click" and not changed(before, screenshot()):
            print("  (screen did not change — click may have missed)")
            history.append(f"{verb}: {arg} — BUT screen did not change, this may have failed")
        else:
            history.append(f"{verb}: {arg}")
    print("hit step cap without finishing")