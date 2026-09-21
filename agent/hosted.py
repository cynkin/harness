"""A hosted Claude model for the rare text roles: decomposing, reflecting, judging a value.

Off by default (config.DECOMPOSE_MODEL and friends are "local"). docs/designs/
hosted-roles.md: the action planner stays local (fifteen calls a run, and the
engine's checks make its mistakes safe); these three roles are one to three calls
a run and a bad answer from them wastes the whole run.

The privacy line is the signature: there is no `image` parameter, so a
screenshot cannot leave the machine through here. What does leave is the goal,
the profile block the goal already implies, and for reflection the screen
description and history, page text already through strip_addressed.

The SDK is imported when a call is made, so the project runs, and its tests
pass, without it installed or a key set.
"""
import json
import time

from . import config, timing


class Failed(Exception):
    """The hosted call did not give an answer: no SDK, no key, the network, a refusal."""


def cost(model, input_tokens, output_tokens):
    """Dollars for one call, from config.HOSTED_PRICES (per million tokens)."""
    price_in, price_out = config.HOSTED_PRICES.get(model, (0.0, 0.0))
    return (input_tokens * price_in + output_tokens * price_out) / 1_000_000


def _client():
    try:
        import anthropic
    except ImportError as e:
        raise Failed("ImportError") from e
    return anthropic.Anthropic()


def generate(prompt, schema=None, num_predict=400, temperature=0.2, label=None):
    """The model's reply text, like ollama.generate without `model` and `image`.

    `schema` constrains the reply to JSON through structured outputs, so it
    parses as the Ollama reply does. `num_predict` and `temperature` are kept
    for the same call shape; the current models choose their own sampling, and
    thinking needs room, so neither is sent as is. Raises Failed on anything
    that is not an answer; the caller falls back to the local model.
    """
    model = config.HOSTED_MODEL
    request = {"model": model, "max_tokens": max(num_predict * 8, 4000),
               "messages": [{"role": "user", "content": prompt}]}
    output = {}
    if schema is not None:
        output["format"] = {"type": "json_schema", "schema": schema}
    if not model.startswith("claude-haiku"):
        output["effort"] = "low"            # short, well-specified prompts
    if output:
        request["output_config"] = output
    kind = f"hosted: {label or 'text'}"
    started = time.perf_counter()
    try:
        client = _client()
        reply = client.messages.create(**request)
    except Failed:
        raise
    except Exception as e:                  # a key, the network, a bad request
        raise Failed(type(e).__name__) from e
    finally:
        timing.add(kind, time.perf_counter() - started)
    if reply.stop_reason == "refusal":
        raise Failed("refusal")
    usage = reply.usage
    timing.add_hosted(cost(model, usage.input_tokens, usage.output_tokens))
    text = next((b.text for b in reply.content if b.type == "text"), "")
    if schema is not None:
        try:
            json.loads(text)                # structured outputs promise this; say so if not
        except ValueError as e:
            raise Failed("unparseable reply") from e
    return text
