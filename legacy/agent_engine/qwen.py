"""qwen3:4b on the project's own Ollama host: the advisor's cheap first try.

Every text the advisor is asked for (advice, a value, an answer, rows, the
goal's terminal commands) goes to qwen3:4b first, and to DeepSeek only when
qwen fails, has nothing, or its advice did not get the run moving
(advisor._ask): DeepSeek's credits are kept for the hard cases (the owner,
26 Sept). qwen3:4b never makes Jev's decisions, and nothing else does either:
Jev is the only decider (the owner, 28 Sept). qwen is the lightweight text
model; DeepSeek the heavyweight one for what qwen cannot do.

No key, no per-call cost, and nothing leaves the machines.
"""
from agent import ollama

MODEL = "qwen3:4b"
# Kept small: the host also holds MAI-UI, and a bigger context would push it out.
CTX = 8192


def text(prompt, schema, label, num_predict=300):
    """qwen's reply to `prompt`, held by Ollama to the JSON `schema`: asked for
    plain JSON, a 4B model wrote the prompt's shape back instead of answering."""
    return ollama.generate(MODEL, prompt, num_predict=max(num_predict, 400), schema=schema,
                           label=label, num_ctx=CTX)
