"""Which Gemini model the app uses, and what each model accepts.

A model answers with an error when it is sent a thinking level it doesn't have or an output limit above its own, so
every AI step passes its settings through here first.
"""

DEFAULT_MODEL = "gemini-helium"
MODELS = ["gemini-helium", "gemini-4-neon", "gemini-4-hydrogen", "gemini-3.8-flash"]
THINKING_LEVELS = ["XHIGH", "HIGH", "MEDIUM", "LOW", "MINIMAL"]

# The replay's AI steps, the level each starts with and its name in Settings. "details" is the small jobs: reading
# screenshots, and filling in the drivers in Graphics setup. The camera director and the race engineer keep their own.
STEP_THINKING = {
    "events": ("MEDIUM", "Pick the events"),
    "spice": ("HIGH", "Add in spice"),
    "commentary": ("MEDIUM", "Write the commentary"),
    "graphics_plan": ("MEDIUM", "Plan the pop-up graphics"),
    "details": ("LOW", "Read screenshots and driver details"),
}

# Above this many tokens the answer is written in several parts, which google-genai joins up by itself
SINGLE_ANSWER_TOKENS = 65536
LONG_ANSWER_TOKENS = 1048576
DEFAULT_OUTPUT_TOKENS = 131072


def _name(model):
    return (model or "").strip().lower()


def step_thinking(settings, step):
    """The thinking level chosen in the launcher's Settings for a step (a STEP_THINKING key)."""
    return (settings.get("thinking_levels") or {}).get(step) or STEP_THINKING[step][0]


def thinking_level(model, level):
    """The thinking level to send for this model: the nearest one it has. None = it takes no level (Gemini 1 and 2).
    NONE, from settings saved before MINIMAL was available, means as little thinking as the model allows."""
    name, level = _name(model), str(level or "MEDIUM").strip().upper()
    if name.startswith(("gemini-1", "gemini-2")):
        return None
    if level == "NONE":
        level = "MINIMAL"
    if level == "MINIMAL" and (name.startswith(("gemini-4", "gemini-3.8")) or "-pro" in name):
        return "LOW"
    if level == "XHIGH" and not name.startswith(("gemini-helium", "gemini-4-neon", "gemini-4-hydrogen")):
        return "HIGH"
    return level


def output_tokens(model, tokens):
    """The output limit to send for this model: long answers need Helium or another Gemini 4 model."""
    try:
        tokens = int(tokens or DEFAULT_OUTPUT_TOKENS)
    except ValueError:
        tokens = DEFAULT_OUTPUT_TOKENS
    long_answers = _name(model).startswith(("gemini-helium", "gemini-4"))
    return max(1, min(tokens, LONG_ANSWER_TOKENS if long_answers else SINGLE_ANSWER_TOKENS))
