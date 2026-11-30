"""First run: paste an API key and start (docs/designs/terminal.md, "First run").

The key is read with echo off, checked with one call to its own provider, saved with
store.set_key (keys.dat) and nowhere else. Nothing here prints, logs or keeps the key: errors
name the provider and the fix, never the request."""
from __future__ import annotations

import os
import re
import sys
from dataclasses import dataclass
from pathlib import Path

CHECK_SECONDS = 10.0
TRIES = 3
NO_KEY_LINE = "cuse: no API key is set. Run `cuse` with no arguments in a terminal to paste one."
LEAVE_LINE = "No key saved. Run `cuse` again (or `cuse key`) when you have one."

# name: what the person reads, the address, the check, the default model, where credit is added.
PROVIDERS = {
    "deepseek": {"label": "DeepSeek", "url": "https://api.deepseek.com", "check": "/models",
                 "model": "deepseek-flash", "env": "DEEPSEEK_API_KEY", "credit": "platform.deepseek.com",
                 "extra": {"effort_style": "thinking"}},
    "openai": {"label": "OpenAI", "url": "https://api.openai.com/v1", "check": "/models",
               "model": "gpt-4.1", "env": "OPENAI_API_KEY", "credit": "platform.openai.com/settings/organization/billing"},
    "openrouter": {"label": "OpenRouter", "url": "https://openrouter.ai/api/v1", "check": "/auth/key",
                   "model": "anthropic/claude-sonnet-4.5", "env": "OPENROUTER_API_KEY", "credit": "openrouter.ai/credits"},
    "anthropic": {"label": "Anthropic", "url": "https://api.anthropic.com/v1", "check": "/models",
                  "model": "claude-sonnet-5-5", "env": "ANTHROPIC_API_KEY", "credit": "console.anthropic.com"},
}
CHOICE = ("deepseek", "openai", "openrouter", "anthropic")        # the numbered list, in this order
ROLES = ("driver", "strong", "helper", "checker", "vision")


def detect(key: str) -> str | None:
    """The provider a key's shape names, only where no other provider's key looks the same."""
    k = (key or "").strip()
    if k.startswith("sk-ant-"):
        return "anthropic"
    if k.startswith("sk-or-"):
        return "openrouter"
    if k.startswith(("sk-proj-", "sk-svcacct-", "sk-admin-")) or re.fullmatch(r"sk-[A-Za-z0-9]{48}", k):
        return "openai"
    if re.fullmatch(r"sk-[0-9a-f]{32}", k):
        return "deepseek"
    return None


def clean(text: str | None) -> str:
    """What was pasted, without the spaces, quotes or line ends a paste brings."""
    return (text or "").strip().strip("\"'`").strip()


# ---- is a key needed ---------------------------------------------------------------------------

def usable(cfg, spec: str, ollama: bool | None = None) -> bool:
    """Can the model `provider:model` be called now: its provider has a key (or needs none and,
    for Ollama, answers)?"""
    from ..app import store
    name = spec.split(":", 1)[0]
    p = cfg.providers.get(name)
    if p is None:
        return False
    if p.get("key_env"):
        return store.provider_has_key(name, p, cfg.root)
    if p.get("kind") == "ollama" or ":11434" in str(p.get("url", "")):
        if ollama is None:
            from ..app.server import _ollama_answers
            ollama = _ollama_answers(p)
        return ollama
    return True


def needs_key(cfg) -> bool:
    """True when nothing the driver may call is usable: no key, and no Ollama answering."""
    chain = cfg.chain("driver")
    return not any(usable(cfg, spec) for spec in chain)


# ---- the check ---------------------------------------------------------------------------------

@dataclass
class Check:
    status: str          # ok | wrong | network | quota | other
    code: int = 0


def _get(url: str, headers: dict, timeout: float):
    import requests
    return requests.get(url, headers=headers, timeout=timeout)


def check_key(provider: str, key: str, url: str | None = None) -> Check:
    """One cheap request to the provider's own address; the key is sent to nowhere else."""
    spec = PROVIDERS[provider]
    base = (url or spec["url"]).rstrip("/")
    headers = {"Authorization": f"Bearer {key}"}
    if provider == "anthropic":
        headers.update({"x-api-key": key, "anthropic-version": "2023-06-01"})
    try:
        r = _get(base + spec["check"], headers, CHECK_SECONDS)
    except Exception:                                   # no detail: it could name the request
        return Check("network")
    code = int(getattr(r, "status_code", 0) or 0)
    if 200 <= code < 300:
        return Check("ok", code)
    if code in (401, 403):
        return Check("wrong", code)
    if code in (402, 429):
        return Check("quota", code)
    return Check("other", code)


# ---- saving ------------------------------------------------------------------------------------

def save(cfg, provider: str, key: str, *, change_driver: bool = True) -> str | None:
    """Store the key; add the provider to cuse.toml when the home lacks it; point the roles that
    have nothing usable at the provider's default model. Returns the driver model it set, if any."""
    from .. import config as config_module
    from ..app import store
    store.ensure_home(cfg.root)
    store.set_key(provider, key, cfg.root)
    spec = PROVIDERS.get(provider)
    path = Path(cfg.root) / "cuse.toml"
    text = path.read_text(encoding="utf-8")
    written = config_module._load_home(path)             # what the file says now (a new home has the defaults)
    if not cfg.models:
        cfg.models = {r: list(c) for r, c in written.models.items()}
    if spec and provider not in written.providers:
        entry = {"kind": "openai", "url": spec["url"], "key_env": spec["env"], "timeout": 120, **spec.get("extra", {})}
        for k, v in entry.items():
            text = store.set_value(text, f"providers.{provider}", k, v)
    for name, p in written.providers.items():
        cfg.providers.setdefault(name, p)
    if spec and provider not in cfg.providers:
        cfg.providers[provider] = {"kind": "openai", "url": spec["url"], "key_env": spec["env"], "timeout": 120}
    changed = None
    if spec and change_driver:
        ollama = False
        for role in ROLES:
            chain = cfg.models.get(role) or []
            if role != "driver" and not chain:
                continue
            if any(usable(cfg, m, ollama) for m in chain):
                continue
            new = [f"{provider}:{spec['model']}"]
            cfg.models[role] = new
            text = store.set_value(text, f"models.{role}", "chain", new)
            if role == "driver":
                changed = new[0]
    store._save_toml(path, text)
    return changed


# ---- the screens -------------------------------------------------------------------------------

def read_secret(label: str, pt_input=None, pt_output=None) -> str | None:
    """A line with echo off (stars); None when the person pressed Esc, Ctrl+C or Ctrl+D."""
    if pt_input is None and not sys.stdin.isatty():
        import getpass
        try:
            return getpass.getpass(label)
        except (EOFError, KeyboardInterrupt):
            return None
    from prompt_toolkit import PromptSession
    from prompt_toolkit.key_binding import KeyBindings
    kb = KeyBindings()

    @kb.add("escape", eager=True)
    def _(event):
        event.app.exit(exception=KeyboardInterrupt)

    session = PromptSession(is_password=True, key_bindings=kb, input=pt_input, output=pt_output,
                            enable_history_search=False)
    try:
        return session.prompt(label)
    except (KeyboardInterrupt, EOFError):
        return None


def read_line(label: str, pt_input=None, pt_output=None) -> str | None:
    from prompt_toolkit import PromptSession
    from prompt_toolkit.key_binding import KeyBindings
    kb = KeyBindings()

    @kb.add("escape", eager=True)
    def _(event):
        event.app.exit(exception=KeyboardInterrupt)

    try:
        return PromptSession(key_bindings=kb, input=pt_input, output=pt_output).prompt(label)
    except (KeyboardInterrupt, EOFError):
        return None


def flow(conv, *, forced: str | None = None, replace: bool = False, change_driver: bool = True,
         secret=None, line=None, checker=None) -> bool:
    """Ask for a key, check it, save it. True when a key was saved. `conv` is the Conversation
    (its console, theme, config and prompt streams); `secret`, `line` and `checker` are the
    reading and checking functions, replaceable for tests."""
    cfg = conv.cfg
    secret = secret or (lambda label: read_secret(label, conv.pt_input, conv.pt_output))
    line = line or (lambda label: read_line(label, conv.pt_input, conv.pt_output))
    checker = checker or check_key
    say = conv.say
    labels = ", ".join(PROVIDERS[p]["label"] for p in CHOICE[:-1]) + " or " + PROVIDERS[CHOICE[-1]]["label"]
    if replace:
        say("Paste a new key to add or replace one.", "label")
    else:
        say("Welcome to cuse.", "label")
        say(f"Paste an API key to start: {labels}.")
    say("It is kept encrypted on this PC and sent only to that provider.")
    conv.console.print()
    tries = 0
    while tries < TRIES:
        raw = secret("  Key (hidden): ")
        if raw is None:
            say(LEAVE_LINE)
            return False
        key = clean(raw)
        if not key:
            continue
        if any(c.isspace() for c in key):
            say("That is more than one word, so it is not a key. Paste only the key.", "warn")
            tries += 1
            continue
        provider = forced or detect(key)
        if provider is None:
            provider = _choose(say, line)
            if provider is None:
                say(LEAVE_LINE)
                return False
        label = PROVIDERS[provider]["label"] if provider in PROVIDERS else provider
        say(f"Got it: {label} key, {len(key)} characters. Checking...")
        result = checker(provider, key, (cfg.providers.get(provider) or {}).get("url")) \
            if provider in PROVIDERS else Check("ok")
        if result.status == "wrong":
            say(f"{label} did not accept that key. Check it was copied whole, then paste it again.", "warn")
            tries += 1
            continue
        note = ""
        if result.status in ("network", "other"):
            why = "Could not reach" if result.status == "network" else "Could not get a clear answer from"
            say(f"{why} {label} (no connection?).", "warn")
            answer = line("  Save the key anyway? (y/N) ")
            if answer is None:
                say(LEAVE_LINE)
                return False
            if answer.strip().lower() not in ("y", "yes"):
                tries += 1
                continue
            note = "saved, not checked"
        try:
            model = save(cfg, provider, key, change_driver=change_driver)
        except (OSError, ValueError) as e:
            say(f"The key could not be saved: {str(e)[:160]}", "fail")
            return False
        if result.status == "quota":
            credit = PROVIDERS.get(provider, {}).get("credit")
            say(f"The key is real, but {label} says the account has no credit or is over its limit. Saved."
                + (f" Add credit at {credit}." if credit else ""), "warn")
        else:
            driver = (cfg.models.get("driver") or [""])[0]
            tail = f" Driver model: {model}." if model else (f" Driver model: {driver}." if driver and not replace else "")
            say(f"{conv.theme.marks['done']} {label} key {'saved' if note else 'works'}"
                f"{' (' + note + ')' if note else ''}.{tail}", "ok")
        conv.console.print()
        return True
    say("That is three tries. " + LEAVE_LINE)
    return False


def _choose(say, line) -> str | None:
    say("I cannot tell which provider that key is for. Which one?")
    for i, p in enumerate(CHOICE, 1):
        say(f"  {i}  {PROVIDERS[p]['label']}", "")
    for _ in range(TRIES):
        answer = line("  Number: ")
        if answer is None:
            return None
        a = answer.strip()
        if a.isdigit() and 1 <= int(a) <= len(CHOICE):
            return CHOICE[int(a) - 1]
        say(f"Type a number from 1 to {len(CHOICE)}.", "warn")
    return None
