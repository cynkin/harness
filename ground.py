# ground.py — find out where the model actually clicks
import base64, io, re, time, json, requests, pyautogui
from PIL import ImageGrab, ImageDraw

def extract_xy(raw):
    nums = re.findall(r'-?\d+(?:\.\d+)?', raw)
    if len(nums) < 2:
        raise ValueError(f"couldn't find two numbers in: {raw!r}")
    return float(nums[0]), float(nums[1])

print(pyautogui.size())
MODEL = "hf.co/mradermacher/MAI-UI-8B-GGUF:Q4_K_M"
#MODEL = "qwen3-vl:30b"
TARGET = "the microphone icon in search bar"

print("Switch to Chrome now. Grabbing in...")
for i in range(6, 0, -1):
    print(i); time.sleep(1)

img = ImageGrab.grab().convert("RGB")
buf = io.BytesIO(); img.save(buf, "PNG")
b64 = base64.b64encode(buf.getvalue()).decode()

r = requests.post("http://localhost:11434/api/generate", json={
    "model": MODEL,
    "prompt": f'Return ONLY {{"x":<int>,"y":<int>}} for the pixel center of {TARGET}.',
    "images": [b64], "stream": False,
    "options": {"num_predict": 32, "temperature": 0}}, timeout=300)

data = r.json()
print("HTTP:", r.status_code)
print("Ollama response:", data)

if "error" in data:
    raise RuntimeError(data["error"])

raw = data["response"]
print("screen:", img.size, "| model said:", raw.strip())

x, y = extract_xy(raw)
dr = ImageDraw.Draw(img)
for label, (px, py), col in [
        ("raw",  (x, y),                                    "red"),
        ("norm", (x/1000*img.width, y/1000*img.height),     "lime")]:
    dr.ellipse([px-14, py-14, px+14, py+14], outline=col, width=5)
    dr.text((px+18, py-8), label, fill=col)
img.save("pred.png")
print("saved pred.png")