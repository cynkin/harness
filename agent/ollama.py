"""The one place that talks HTTP to Ollama."""
import base64, io, requests
from . import config, timing

_HTTP = requests.Session()      # reuse the connection; the host is usually remote


def scale_for(img):
    """How much `img` will be shrunk before sending: sent_width / original_width.

    Pure arithmetic, no resize, so callers that need to map coordinates back out
    of the sent image can ask without paying for the work twice.
    """
    limit = config.MAX_IMAGE_WIDTH
    if not limit or img.width <= limit:
        return 1.0
    return limit / img.width


def _encode(img):
    scale = scale_for(img)
    if scale < 1.0:
        img = img.resize((round(img.width * scale), round(img.height * scale)))

    buf = io.BytesIO()
    if config.IMAGE_FORMAT.upper() == "JPEG":
        img.convert("RGB").save(buf, "JPEG", quality=config.IMAGE_QUALITY)
    else:
        img.save(buf, "PNG")
    return base64.b64encode(buf.getvalue()).decode()


def generate(model, prompt, image=None, num_predict=64, temperature=0.0,
             schema=None, **options):
    """POST to /api/generate and return the response text.

    Pass `schema` (a JSON Schema dict) to make Ollama constrain decoding to it,
    so the reply is guaranteed-parseable JSON rather than hopefully-parseable prose.

    Ollama answers HTTP 200 with an {"error": ...} body for things like an
    unpulled model, so checking the status code alone is not enough.
    """
    payload = {
        "model": model, "prompt": prompt, "stream": False, "think": False,
        "options": {"num_predict": num_predict, "temperature": temperature, **options},
    }
    if schema is not None:
        payload["format"] = schema
    if image is not None:
        payload["images"] = [_encode(image)]

    with timing.timed("planner calls" if model == config.PLANNER else "vision calls"):
        r = _HTTP.post(f"{config.OLLAMA_URL}/api/generate",
                       json=payload, timeout=config.REQUEST_TIMEOUT)
    r.raise_for_status()
    data = r.json()
    if "error" in data:
        raise RuntimeError(f"ollama ({model}): {data['error']}")
    return data["response"]


def installed_models():
    r = _HTTP.get(f"{config.OLLAMA_URL}/api/tags", timeout=30)
    r.raise_for_status()
    return {m["name"] for m in r.json().get("models", [])}
