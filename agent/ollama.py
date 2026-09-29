"""The one place that talks HTTP to Ollama."""
import base64, io, re, time, requests
from . import config, timing, usage

# Ollama reports how long it spent loading the model for each call. A warm model
# reports a few milliseconds; anything above this is a reload worth seeing.
LOAD_WORTH_NOTING = 0.05

_HTTP = requests.Session()      # reuse the connection; the host is usually remote


class HostDown(RuntimeError):
    """No Ollama host answers: a text task goes to the text API instead."""


# The host in use, read again after RECHECK seconds or a failed call. Down, a
# call fails at once rather than after REQUEST_TIMEOUT: live, 29 Sept, with
# wdesktop off, every qwen call waited out its timeout before DeepSeek.
RECHECK, PROBE = 60, 2
_host = {"url": None, "at": -1e9}


def base():
    """The URL of the first host of config.HOSTS whose Ollama answers."""
    now = time.monotonic()
    if now - _host["at"] < RECHECK:
        if _host["url"]:
            return _host["url"]
        raise HostDown(f"no Ollama host answers ({', '.join(config.HOSTS)})")
    _host["at"], _host["url"] = now, None
    if not config.HOSTS:
        raise HostDown("HOSTS=none: no Ollama host, the text API does the text tasks")
    for name in config.HOSTS:
        url = f"http://{name}:11434"
        try:
            _HTTP.get(f"{url}/api/tags", timeout=PROBE).raise_for_status()
        except requests.RequestException:
            continue
        if name != config.HOSTS[0]:
            print(f"  .. {config.HOSTS[0]} does not answer; using Ollama on {name}")
        _host["url"] = url
        return url
    print(f"  .. no Ollama host answers ({', '.join(config.HOSTS)}): text tasks go to the text API")
    raise HostDown(f"no Ollama host answers ({', '.join(config.HOSTS)})")


def forget_host():
    """The host failed a call: read the hosts again next time."""
    _host["at"] = -1e9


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
             schema=None, label=None, **options):
    """POST to /api/generate and return the response text.

    Pass `schema` (a JSON Schema dict) to make Ollama constrain decoding to it,
    so the reply is guaranteed-parseable JSON rather than hopefully-parseable prose.

    `label` names the call in the run's time breakdown. Live runs made the same
    eleven vision calls in 7.9s and in 17.9s, and "vision calls" as one line
    could not say which kind was slow or why. Time Ollama reports spending on
    loading the model is taken out and counted on its own line, because a reload
    is a different problem from a slow answer: it is how a context size that
    differed between planner calls cost several seconds a call unnoticed.

    Ollama answers HTTP 200 with an {"error": ...} body for things like an
    unpulled model, so checking the status code alone is not enough.
    """
    # Each model gets its one context size on every call, unless the caller
    # names one. Ollama reloads a model whenever the size changes, and the two
    # models only fit in GPU memory together at the sizes in config.
    ctx = {config.PLANNER: config.PLANNER_CTX, config.VLM: config.VLM_CTX}.get(model)
    if ctx and "num_ctx" not in options:
        options["num_ctx"] = ctx
    payload = {
        "model": model, "prompt": prompt, "stream": False, "think": False,
        "options": {"num_predict": num_predict, "temperature": temperature, **options},
    }
    if schema is not None:
        payload["format"] = schema
    if image is not None:
        payload["images"] = [_encode(image)]

    kind = label or ("planner calls" if model == config.PLANNER else "vision calls")
    base()                      # no host: HostDown now, not after a timeout
    if model != _last[0]:
        ensure(model, options.get("num_ctx"))
        _last[0] = model
    started = time.perf_counter()
    try:
        r = _HTTP.post(f"{base()}/api/generate",
                       json=payload, timeout=config.REQUEST_TIMEOUT)
        r.raise_for_status()
        data = r.json()
    except Exception as e:
        timing.add(kind, time.perf_counter() - started)
        if isinstance(e, requests.ConnectionError):
            forget_host()
        raise
    elapsed = time.perf_counter() - started
    loading = (data.get("load_duration") or 0) / 1e9
    if loading >= LOAD_WORTH_NOTING:
        timing.add("loading a model", loading)
        elapsed -= loading
    timing.add(kind, max(elapsed, 0.0))
    if "error" in data:
        raise RuntimeError(f"ollama ({model}): {data['error']}")
    usage.add(f"ollama:{model}", data)
    reply = data.get("response") or ""
    if not reply.strip() and data.get("thinking"):
        # A thinking model can put its whole answer in `thinking` even when
        # asked not to think. qwen3-vl did: every answer was right, and every
        # `response` was empty, so each click read as "nothing on screen
        # matches" and each check as no — a model swap that failed silently.
        if data.get("done_reason") == "length":
            raise RuntimeError(
                f"ollama ({model}): the model spent its whole reply thinking and gave "
                f"no answer. It is a thinking model and ignores being asked not to "
                f"think; use a variant of it that does not think, or another model.")
        reply = re.sub(r"</?think>", "", data["thinking"]).strip()
    return reply


def running():
    """The models Ollama holds in memory now."""
    r = _HTTP.get(f"{base()}/api/ps", timeout=30)
    r.raise_for_status()
    return [m["name"] for m in r.json().get("models", [])]


def unload(model):
    """Ollama lets go of `model` now, freeing its GPU memory for another."""
    _HTTP.post(f"{base()}/api/generate", json={"model": model, "keep_alive": 0},
               timeout=60).raise_for_status()


# Models that fill the host's GPU alone: loaded, everything else is let go
# first; needed by another model, they are let go. MAI-UI and qwen3:4b fit
# together. Left to Ollama, a screen step after a shell step squeezed MAI-UI
# in beside qwen3:14b, part of it on the CPU, every call slow.
ALONE = {"qwen3:14b"}
_last = [None]                  # the model the last call used: checked only on a change


def ensure(model, num_ctx=None, log=print):
    """`model` loaded before it is used, with room made for it. Anything that
    goes wrong here is left to the call itself, which loads the model anyway."""
    try:
        loaded = running()
        if model in loaded:
            return
        going = [m for m in loaded if model in ALONE or m in ALONE]
        for m in going:
            unload(m)
        log(f"  .. loading {model}" + (f" (let go of {', '.join(going)})" if going else ""))
        started = time.perf_counter()
        _HTTP.post(f"{base()}/api/generate",
                   json={"model": model, "options": {"num_ctx": num_ctx} if num_ctx else {}},
                   timeout=config.REQUEST_TIMEOUT).raise_for_status()
        timing.add("loading a model", time.perf_counter() - started)
    except Exception as e:
        log(f"  .. could not load {model} ahead of its call ({str(e)[:80]})")


def installed_models():
    r = _HTTP.get(f"{base()}/api/tags", timeout=30)
    r.raise_for_status()
    return {m["name"] for m in r.json().get("models", [])}
