"""Script generation through the Claude API (Anthropic SDK).

Used by generate_script.py when ``llm.provider`` is ``"claude"`` in
config.json. One chunk of the book goes in, the script entries come out:

* structured outputs (``output_config.format``) guarantee a JSON object with
  an ``entries`` list, so no repair of broken JSON is needed;
* the system prompt is identical for every chunk, so it is prompt-cached:
  after the first chunk it is billed at about 5% of the input price;
* ``effort`` (low / medium / high) controls how much the model thinks, which
  is the main lever between cost and quality; ``low`` is the default;
* refusals are re-run server-side on Anthropic's recommended fallback model.
"""
import json

import anthropic

DEFAULT_MODEL = "claude-opus-5-5"
DEFAULT_EFFORT = "low"
DEFAULT_MAX_TOKENS = 32000  # thinking counts toward this as well as the JSON
FALLBACK_BETA = "server-side-fallback-2026-07-01"

# USD per million tokens: input, output, cache write (5 min), cache read.
PRICES = {
    "claude-opus-5-5": (4.00, 20.00, 5.00, 0.20),
    "claude-sonnet-5-5": (2.00, 10.00, 2.50, 0.10),
    "claude-opus-4-8": (5.00, 25.00, 6.25, 0.50),  # server-side refusal fallback
}

ENTRIES_SCHEMA = {
    "type": "object",
    "properties": {
        "entries": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "speaker": {"type": "string"},
                    "text": {"type": "string"},
                    "instruct": {"type": "string"},
                },
                "required": ["speaker", "text", "instruct"],
                "additionalProperties": False,
            },
        }
    },
    "required": ["entries"],
    "additionalProperties": False,
}

# Structured outputs return an object, while the prompts ask for a bare array.
FORMAT_NOTE = (
    "\n\nDELIVERY FORMAT: return a JSON object with the single key "
    "\"entries\", whose value is the array of script entries described above."
)


def load_claude_config(config):
    """Return the ``claude`` section of config.json with defaults filled in."""
    cfg = dict(config.get("claude") or {})
    cfg.setdefault("model", DEFAULT_MODEL)
    cfg.setdefault("effort", DEFAULT_EFFORT)
    cfg.setdefault("max_tokens", DEFAULT_MAX_TOKENS)
    cfg.setdefault("api_key", "")
    return cfg


def make_client(claude_cfg):
    """Build the client. An empty key falls back to ANTHROPIC_API_KEY or an `ant auth login` profile."""
    api_key = (claude_cfg.get("api_key") or "").strip()
    if api_key:
        return anthropic.Anthropic(api_key=api_key, max_retries=4)
    return anthropic.Anthropic(max_retries=4)


def estimate_cost(model, usage):
    """Cost in USD of one response, from its ``usage`` block (None if the model has no price here)."""
    prices = PRICES.get(model)
    if not prices or usage is None:
        return None
    p_in, p_out, p_write, p_read = prices
    tokens_in = getattr(usage, "input_tokens", 0) or 0
    tokens_out = getattr(usage, "output_tokens", 0) or 0
    written = getattr(usage, "cache_creation_input_tokens", 0) or 0
    read = getattr(usage, "cache_read_input_tokens", 0) or 0
    return (tokens_in * p_in + tokens_out * p_out + written * p_write + read * p_read) / 1_000_000


def generate_chunk(client, claude_cfg, system_prompt, user_prompt):
    """Send one chunk to Claude.

    Returns a dict:
      text           JSON array of entries as a string ("" on refusal)
      finish_reason  "stop" | "length" | "refusal" (same words as the local path)
      usage          short "prompt=... completion=... cache_read=..." string
      cost           estimated USD for this call, or None
      model          model that answered (differs from the requested one after a fallback)
      refusal        refusal category text, when stop_reason is "refusal"
    """
    model = claude_cfg.get("model") or DEFAULT_MODEL
    with client.beta.messages.stream(
        model=model,
        max_tokens=int(claude_cfg.get("max_tokens") or DEFAULT_MAX_TOKENS),
        system=[{
            "type": "text",
            "text": system_prompt + FORMAT_NOTE,
            "cache_control": {"type": "ephemeral"},
        }],
        messages=[{"role": "user", "content": user_prompt}],
        output_config={
            "effort": claude_cfg.get("effort") or DEFAULT_EFFORT,
            "format": {"type": "json_schema", "schema": ENTRIES_SCHEMA},
        },
        betas=[FALLBACK_BETA],
        fallbacks="default",
    ) as stream:
        message = stream.get_final_message()

    usage = message.usage
    result = {
        "model": message.model,
        "cost": estimate_cost(message.model, usage),
        "usage": (
            f"prompt={usage.input_tokens} completion={usage.output_tokens} "
            f"cache_read={getattr(usage, 'cache_read_input_tokens', 0) or 0} "
            f"cache_write={getattr(usage, 'cache_creation_input_tokens', 0) or 0}"
        ),
        "text": "",
        "refusal": "",
    }

    if message.stop_reason == "refusal":
        details = getattr(message, "stop_details", None)
        result["finish_reason"] = "refusal"
        result["refusal"] = getattr(details, "category", None) or "sconosciuta"
        return result

    result["finish_reason"] = "length" if message.stop_reason == "max_tokens" else "stop"
    text = "".join(b.text for b in message.content if b.type == "text")
    try:
        entries = json.loads(text).get("entries", [])
        result["text"] = json.dumps(entries, ensure_ascii=False)
    except (json.JSONDecodeError, AttributeError):
        # Cut off by max_tokens: hand the raw text to the usual JSON salvage.
        result["text"] = text
    return result
