import base64, io, re, time, requests, pyautogui
from PIL import ImageGrab

VLM = "hf.co/mradermacher/MAI-UI-8B-GGUF:Q4_K_M"
OLLAMA = "http://localhost:11434/api/generate"

def screenshot():
    return ImageGrab.grab().convert("RGB")

def _ask_model(img, prompt, num_predict=64):
    buf = io.BytesIO(); img.save(buf, "PNG")
    b64 = base64.b64encode(buf.getvalue()).decode()
    r = requests.post(OLLAMA, json={
        "model": VLM, "prompt": prompt, "images": [b64], "stream": False,
        "options": {"num_predict": num_predict, "temperature": 0}}, timeout=300)
    r.raise_for_status()
    return r.json()["response"]

def _extract_xy(raw):
    nums = re.findall(r'-?\d+(?:\.\d+)?', raw)
    if len(nums) < 2:
        raise ValueError(f"no coordinates in: {raw!r}")
    return float(nums[0]), float(nums[1])

def locate(description):
    img = screenshot()
    raw = _ask_model(img, f'Return ONLY {{"x":<int>,"y":<int>}} for the pixel center of {description}.')
    xn, yn = _extract_xy(raw)
    return xn / 1000 * img.width, yn / 1000 * img.height

def click(description, settle=0.4):
    x, y = locate(description)
    pyautogui.click(x, y)
    time.sleep(settle)
    return x, y

def wait_until(description, timeout=30, poll=0.8, confirm=2):
    start, streak = time.time(), 0
    img = None
    while time.time() - start < timeout:
        img = screenshot()
        raw = _ask_model(img,
            f'Look at this screenshot. Is this true right now: "{description}"? '
            f'Answer ONLY yes or no.', num_predict=8)
        streak = streak + 1 if raw.strip().lower().startswith("yes") else 0
        if streak >= confirm:
            return True
        time.sleep(poll)
    if img: img.save("timeout_frame.png")
    raise TimeoutError(f'wait_until("{description}") timed out after {timeout}s — see timeout_frame.png')