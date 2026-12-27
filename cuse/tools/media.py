"""media: speech and documents through DeepSeek's tool endpoints (docs/designs/multimodal.md, section 3).

speak (text to a WAV file), transcribe (a WAV or Ogg Opus file to text) and read_document (OCR of a
PDF, Office or image file, page by page). They use the DeepSeek provider of cuse.toml, the one whose
URL host is api.deepseek.com, and its key as llm.Model finds it (the environment variable named by
`key_env`, else the key the app stored), so one lookup serves every use of a key. No tool here reads
the environment itself.

Each result carries the call's price in `data["cost"]` (US dollars); prices are [limits] entries.
"""
from __future__ import annotations

import base64
import json
import math
import re
from pathlib import Path
from urllib.parse import urlparse

import requests

from .. import limits, platform_paths
from ..types import Context, Tool, ToolResult
from .registry import params, register

HOST = "api.deepseek.com"          # the provider whose URL has this host (a test points it elsewhere)
ASR_TYPES = (".wav", ".ogg", ".opus")


def _provider(config) -> str | None:
    """The name of the provider whose URL host is HOST."""
    for name, settings in (getattr(config, "providers", None) or {}).items():
        try:
            if urlparse(str((settings or {}).get("url", ""))).hostname == HOST:
                return name
        except ValueError:
            continue
    return None


def _setup(config) -> tuple[str, str] | None:
    """(base url, key) for the DeepSeek provider, or None when there is none or it has no key."""
    got = _setup_full(config)
    return got[:2] if got else None


def _setup_full(config) -> tuple[str, str, str, str] | None:
    """(base url, key, where the key came from, provider name), or None."""
    name = _provider(config) if config is not None else None
    if not name:
        return None
    try:
        from .. import llm
        key, source = llm.Model(f"{name}:media", config)._key_and_source()
    except Exception:
        return None
    if not key and source != "broker":          # "broker": the key service holds it, no local key
        return None
    base = re.sub(r"/v1$", "", str(config.providers[name].get("url", "")).rstrip("/"))
    return base, key, source, name


def available() -> bool:
    return _setup(limits.current()) is not None


def _clean(text: str, key: str) -> str:
    return text.replace(key, "***") if key else text


def _api_message(r: requests.Response) -> str:
    try:
        body = r.json()
        err = body.get("error", body) if isinstance(body, dict) else body
        msg = err.get("message") if isinstance(err, dict) else err
        return str(msg or err)[:500]
    except ValueError:
        return (r.text or "").strip()[:300] or r.reason or "no message"


def _call(ctx: Context, path: str, what: str, **kw):
    """One POST to the tools API: (response, None), or (None, the ToolResult that says why not)."""
    got = _setup_full(ctx.config)
    if got is None:
        from .. import keybroker
        if ctx.config is not None and _provider(ctx.config) and keybroker.installed():
            return None, ToolResult(f"{what}: the key service is not running (services.msc, cuse-keys)", ok=False)
        return None, ToolResult(f"{what}: no DeepSeek provider with a key is set up.", ok=False)
    base, key, source, provider = got
    from .. import keybroker, keylock, llm
    timeout = limits.get(ctx.config, "media.timeout_seconds")
    if not key:             # the key service makes the request (key-broker.md)
        try:
            r = keybroker.call(provider, base + path, json=kw.get("json"),
                               multipart=(keybroker.multipart_from(kw.get("files"), kw.get("data"))
                                          if kw.get("files") else None),
                               body=(kw.get("data") if isinstance(kw.get("data"), bytes) else None),
                               timeout=(10, timeout))
        except (keybroker.Refused, keybroker.NotGenuine) as e:
            return None, ToolResult(f"{what}: {e}", ok=False)
        except keybroker.Unavailable:
            return None, ToolResult(f"{what}: the key service is not running (services.msc, cuse-keys)", ok=False)
        except requests.RequestException as e:
            return None, ToolResult(f"{what} failed: {type(e).__name__}: {e}", ok=False)
        if r.status_code >= 400:
            return None, ToolResult(f"{what} failed: HTTP {r.status_code}: {_api_message(r)}", ok=False)
        return r, None
    try:                    # a key goes only to its own address (key-lock.md), as a model call's does
        keylock.check(f"{provider}:media", provider, source, base + path)
    except keylock.KeyLocked as e:
        return None, ToolResult(f"{what}: {e}", ok=False)
    locked = {"proxies": {"http": None, "https": None}, "verify": llm._ca_roots(), "allow_redirects": False}
    try:
        r = llm._KEYED.post(base + path, headers={"Authorization": f"Bearer {key}"}, timeout=(10, timeout),
                            **locked, **kw)
    except requests.RequestException as e:
        return None, ToolResult(_clean(f"{what} failed: {type(e).__name__}: {e}", key), ok=False)
    if r.status_code >= 400:
        return None, ToolResult(_clean(f"{what} failed: HTTP {r.status_code}: {_api_message(r)}", key), ok=False)
    return r, None


def _usd(config, key: str, amount: float, per: float) -> float:
    return round(float(limits.get(config, key)) * amount / per, 8)


def _inside(workdir, name: str) -> Path | None:
    root = platform_paths.resolved(workdir)
    p = platform_paths.resolved(root / name)
    try:
        p.relative_to(root)
    except ValueError:
        return None
    return p


def _size(n: int) -> str:
    return f"{n / 1048576:.1f} MiB"


# ---------------------------------------------------------------- speak

def _free_name(root: Path) -> str:
    n = 1
    while (root / f"speech-{n}.wav").exists():
        n += 1
    return f"speech-{n}.wav"


def _audio(r: requests.Response) -> bytes | None:
    """The WAV bytes of a TTS reply: the body itself, or base64 in a JSON body."""
    if r.content[:4] == b"RIFF":
        return r.content
    try:
        body = r.json()
    except ValueError:
        return None
    for k in ("audio", "audio_base64", "data"):
        v = body.get(k) if isinstance(body, dict) else None
        if isinstance(v, str) and v:
            try:
                return base64.b64decode(v)
            except ValueError:
                return None
    return None


def speak(args: dict, ctx: Context) -> ToolResult:
    text = str(args.get("text") or "")
    if not text.strip():
        return ToolResult("speak: the text is empty.", ok=False)
    cap = limits.get(ctx.config, "media.tts_chars")
    if cap and len(text) > cap:
        return ToolResult(f"speak: the text is {len(text)} characters; one call takes at most {cap}. "
                          f"Split it and speak the parts.", ok=False)
    voice = str(args.get("voice") or "stella")
    name = str(args.get("file") or "").strip() or _free_name(Path(ctx.workdir).resolve())
    out = _inside(ctx.workdir, name)
    if out is None:
        return ToolResult(f"speak: {name!r} is outside the working folder; give a file name inside it.", ok=False)
    r, fail = _call(ctx, "/v1/tools/tts", "speak", json={"text": text, "voice_id": voice, "format": "wav"})
    if fail:
        return fail
    audio = _audio(r)
    if not audio:
        return ToolResult("speak: the reply held no audio.", ok=False)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_bytes(audio)
    cost = _usd(ctx.config, "media.tts_usd_per_10000_chars", len(text), 10000)
    shown = out.relative_to(Path(ctx.workdir).resolve())
    return ToolResult(f"Spoke {len(text)} characters in voice {voice}: {shown} ({len(audio)} bytes).",
                      changed=True, data={"path": str(out), "chars": len(text), "cost": cost})


# ---------------------------------------------------------------- transcribe

def _file(args: dict, ctx: Context, what: str) -> tuple[Path | None, ToolResult | None]:
    from .files import resolve
    p = resolve(str(args.get("path") or ""), ctx)
    if not p.is_file():
        return None, ToolResult(f"{what}: {args.get('path')!r} is not a file.", ok=False)
    return p, None


def transcribe(args: dict, ctx: Context) -> ToolResult:
    p, fail = _file(args, ctx, "transcribe")
    if fail:
        return fail
    if p.suffix.lower() not in ASR_TYPES:
        return ToolResult(f"transcribe: {p.suffix or 'this'} files are not taken; use WAV or Ogg Opus "
                          f"({', '.join(ASR_TYPES)}).", ok=False)
    cap, size = limits.get(ctx.config, "media.asr_bytes"), p.stat().st_size
    if cap and size > cap:
        return ToolResult(f"transcribe: the file is {_size(size)}; the limit is {_size(cap)}.", ok=False)
    with p.open("rb") as f:
        r, fail = _call(ctx, "/v1/tools/asr", "transcribe", files={"file": (p.name, f)})
    if fail:
        return fail
    try:
        body = r.json()
    except ValueError:
        return ToolResult("transcribe: the reply was not JSON.", ok=False)
    text = str(body.get("text", "")) if isinstance(body, dict) else ""
    ms = float((body.get("duration_ms") or 0) if isinstance(body, dict) else 0)
    cost = _usd(ctx.config, "media.asr_usd_per_hour", ms, 3_600_000)
    return ToolResult(text or "(no speech found)", data={"cost": cost, "duration_ms": ms})


# ---------------------------------------------------------------- read_document

def _page_text(page) -> str:
    if isinstance(page, str):
        return page
    if isinstance(page, dict):
        for k in ("text", "markdown", "content"):
            if isinstance(page.get(k), str):
                return page[k]
    return ""


def read_document(args: dict, ctx: Context) -> ToolResult:
    p, fail = _file(args, ctx, "read_document")
    if fail:
        return fail
    cap, size = limits.get(ctx.config, "media.ocr_bytes"), p.stat().st_size
    if cap and size > cap:
        return ToolResult(f"read_document: the file is {_size(size)}; the limit is {_size(cap)}.", ok=False)
    purpose = "rich_layout_recognition" if args.get("layout") else "text_recognition"
    with p.open("rb") as f:
        r, fail = _call(ctx, "/v1/tools/ocr", "read_document", files={"file": (p.name, f)},
                        data={"purpose": purpose})
    if fail:
        return fail
    try:
        body = r.json()
    except ValueError:
        return ToolResult("read_document: the reply was not JSON.", ok=False)
    body = body if isinstance(body, dict) else {}
    pages = body.get("pages") or []
    text = "\n".join(f"--- page {i} ---\n{_page_text(pg)}" for i, pg in enumerate(pages, 1))
    count = body.get("page_count")
    count = int(count) if isinstance(count, (int, float)) else len(pages)
    cost = _usd(ctx.config, "media.ocr_usd_per_1000_pages", count, 1000)
    limit, note = limits.get(ctx.config, "media.ocr_chars"), ""
    if limit and len(text) > limit:
        note = f"\n[cut: {len(text) - limit} of {len(text)} characters not shown]"
        text = text[:limit]
    return ToolResult((text or "(no text found)") + note, data={"cost": cost, "pages": count, "purpose": purpose})


# ---------------------------------------------------------------- registration

def _speak_facts(args: dict, ctx: Context) -> dict:
    name = str(args.get("file") or "").strip() or (
        "speech-1.wav" if platform_paths.away(ctx.workdir) else _free_name(Path(ctx.workdir).resolve()))
    p = _inside(ctx.workdir, name) or Path(name)
    facts = {"path": str(p), "exists": platform_paths.exists(p)}
    from .app import _local_driver
    if _local_driver(ctx):
        # multimodal.md 3 (owner, 7 Dec): with a local model driving, a media write asks first.
        facts.update(kind="media_write", why=f"it writes {p.name} (speech), and a local model is driving")
    return facts


def _file_facts(args: dict, ctx: Context) -> dict:
    from .files import file_facts
    return file_facts(args, ctx)


register(Tool(
    name="speak",
    description="Turn text into speech with DeepSeek and save it as a WAV file in the working folder; "
                "returns the file's path. Costs money per character.",
    parameters=params({"text": {"type": "string", "description": "What to say (at most the limit's characters)."},
                       "voice": {"type": "string", "description": "Voice: stella (default) or tide."},
                       "file": {"type": "string", "description": "File name inside the working folder "
                                                                  "(default speech-<n>.wav)."}},
                      optional=("voice", "file")),
    run=speak, toolset="media", effect="act", available=available, facts=_speak_facts))

register(Tool(
    name="transcribe",
    description="Turn a WAV or Ogg Opus recording into text with DeepSeek (the file is sent to DeepSeek).",
    parameters=params({"path": {"type": "string", "description": "The audio file (.wav, .ogg or .opus)."}}),
    run=transcribe, toolset="media", effect="read", available=available, facts=_file_facts))

register(Tool(
    name="read_document",
    description="Read a PDF, Office or image file with DeepSeek's OCR and return its text page by page "
                "(the file is sent to DeepSeek). layout=true keeps tables and layout.",
    parameters=params({"path": {"type": "string", "description": "The document or image file."},
                       "layout": {"type": "boolean", "description": "Rich layout recognition (default false)."}},
                      optional=("layout",)),
    run=read_document, toolset="media", effect="read", available=available, facts=_file_facts))
