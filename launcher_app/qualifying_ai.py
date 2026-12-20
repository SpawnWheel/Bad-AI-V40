"""Reads qualifying results from a screenshot with Gemini (the results screen, a league site, a Discord post).

The AI only copies what it sees: each driver's name, best lap and gap. Its answer goes through the same name
matching as pasted text (racefiles.parse_pasted_qualifying), so both end up the same.
"""
import io
import json

import gemini_models
import racefiles

MAX_SIDE = 2400  # larger screenshots are scaled down before sending
MAX_TOKENS = 32768  # thinking and answer together, so there is room to think on a high level

PROMPT = """This image shows the drivers of a sim race: qualifying results, or the entry list or leaderboard at the \
start of the race (a game screen, a league website, a spreadsheet or a chat post).

List every driver in it, with their best lap time when the image shows one. Copy the times exactly as written; never \
work any out. When the image shows only a gap to pole for a driver (like +0.214), give the gap instead. Leave the \
time empty for a driver without one (no time, DNS, DNQ), and leave every time empty when the image shows no lap times \
at all (a grid set before the session, a leaderboard of positions only).

When a driver has a small country flag next to their name, give that country in "country" as one of these codes: \
{flags}. Use the code for the flag you actually see (England, Scotland and Wales have their own: ENG, SCO, WAL). \
Leave "country" empty when there is no flag or you can't tell which one it is; never guess it from the name.

These are the drivers in the race, as the game logged them. For each driver in the image, put the matching name from \
this list in "driver", exactly as written here, when you are sure it is them (the image may show a display name, a \
nickname, an initial and surname or the name without its team tag); otherwise leave "driver" empty:
{roster}

Reply with JSON only:
{{"results": [{{"position": 1, "name_in_image": "...", "driver": "...", "best_lap": "1:42.315", "gap": "", \
"country": "GBR"}}]}}"""


def list_schema(key, **fields):
    """The JSON the AI must answer with: {key: [{field: value, ...}]}, every field always present."""
    return {"type": "object", "required": [key], "properties": {key: {"type": "array", "items": {
        "type": "object", "properties": {f: {"type": kind} for f, kind in fields.items()}, "required": list(fields)}}}}


RESULTS_SCHEMA = list_schema("results", position="integer", name_in_image="string", driver="string",
                             best_lap="string", gap="string", country="string")

# The codes the AI may answer with: the sporting codes on motorsport graphics, where Graphics/Flags has them
PREFERRED_FLAGS = ("GBR", "ENG", "SCO", "WAL", "NIR", "IRL", "GER", "FRA", "ESP", "POR", "ITA", "NED", "BEL", "LUX",
                   "SUI", "AUT", "DEN", "NOR", "SWE", "FIN", "ISL", "POL", "CZE", "SVK", "HUN", "SLO", "CRO", "SRB",
                   "ROU", "BUL", "GRE", "TUR", "UKR", "RUS", "EST", "LAT", "LTU", "USA", "CAN", "MEX", "BRA", "ARG",
                   "CHI", "COL", "URU", "AUS", "NZL", "JPN", "CHN", "KOR", "IND", "RSA", "MAR", "UAE", "KSA", "ISR")


def flag_list():
    """The codes to offer the AI: the preferred sporting codes that have a flag file, then any other flag files."""
    have = set(flag_files())
    preferred = [c for c in PREFERRED_FLAGS if c in have]
    return preferred + sorted(have - set(preferred) - {"GB", "UK"})


def flag_files():
    import os
    folder = os.path.join(racefiles.APP_DIR, "Graphics", "Flags")
    try:
        return [os.path.splitext(f)[0].upper() for f in os.listdir(folder) if f.lower().endswith((".png", ".jpg"))]
    except OSError:
        return []


def roster_text(aliases):
    lines = []
    for name, names in aliases.items():
        other = [a for a in dict.fromkeys(n for n in names if n) if a != name]
        lines.append(f"- {name}" + (f" (shown as {', '.join(other)})" if other else ""))
    return "\n".join(lines)


def image_bytes(image):
    """PNG bytes of a PIL image, scaled down when it is huge."""
    image = image.convert("RGB")
    if max(image.size) > MAX_SIDE:
        scale = MAX_SIDE / max(image.size)
        image = image.resize((int(image.width * scale), int(image.height * scale)))
    buf = io.BytesIO()
    image.save(buf, "PNG")
    return buf.getvalue()


def read_screenshot(image, aliases, api_key, model, thinking_level="LOW"):
    """(rows, unmatched lines, what the AI read as text, {log name: country code}) from a PIL image of qualifying
    results or the race's entry list. Rows are empty when the image has no lap times. Raises on an API error or
    an answer that isn't JSON."""
    from google import genai
    from google.genai import types

    client = genai.Client(api_key=api_key)
    level = gemini_models.thinking_level(model, thinking_level)
    thinking = types.ThinkingConfig(thinking_level=level) if level else None
    resp = client.models.generate_content(
        model=model,
        contents=[types.Part.from_bytes(data=image_bytes(image), mime_type="image/png"),
                  PROMPT.format(roster=roster_text(aliases), flags=", ".join(flag_list()))],
        config=types.GenerateContentConfig(max_output_tokens=MAX_TOKENS, thinking_config=thinking,
                                           response_mime_type="application/json",
                                           response_json_schema=RESULTS_SCHEMA))
    data = json.loads(resp.text or "{}")
    results = data.get("results", []) if isinstance(data, dict) else data
    # As text lines, so the matching (and gap handling) is the same as for pasted results
    lines = []
    countries = {}
    flags = set(flag_files())
    for r in results:
        name = (r.get("driver") or "").strip()
        code = (r.get("country") or "").strip().upper()
        if name in aliases and code in flags:
            countries[name] = code
        if name not in aliases:
            name = (r.get("name_in_image") or "").strip()
        lap, gap = (r.get("best_lap") or "").strip(), (r.get("gap") or "").strip()
        if gap and not gap.startswith("+"):
            gap = "+" + gap
        if name and (lap or gap):
            lines.append(f"{name}\t{lap}\t{gap}")
    text = "\n".join(lines)
    rows, unmatched = racefiles.parse_pasted_qualifying(text, aliases)
    return rows, unmatched, text, countries


FLAGS_PROMPT = """These {count} image(s) show the drivers of a sim race with a small country flag next to each name \
(a game screen, a league website, a spreadsheet or a chat post). The list may be split over several images, and \
the same driver may appear in more than one.

For every driver you can see a flag for, give that country as one of these codes: {flags}. Use the code for the flag \
you actually see (England, Scotland and Wales have their own: ENG, SCO, WAL). Skip a driver with no flag or one you \
can't make out; never guess it from the name.

These are the drivers in the race, as the game logged them. For each driver in the images, put the matching name from \
this list in "driver", exactly as written here, when you are sure it is them (the image may show a display name, a \
nickname, an initial and surname or the name without its team tag); otherwise leave "driver" empty:
{roster}

Reply with JSON only:
{{"drivers": [{{"name_in_image": "...", "driver": "...", "country": "GBR"}}]}}"""

FLAGS_SCHEMA = list_schema("drivers", name_in_image="string", driver="string", country="string")


def read_flags(images, aliases, api_key, model, thinking_level="LOW"):
    """{log name: country code} from the flags next to the names in one or more PIL images (a driver list split
    over several screenshots). Only drivers the AI matched to the roster with a flag it could see. Raises on an
    API error or an answer that isn't JSON."""
    from google import genai
    from google.genai import types

    client = genai.Client(api_key=api_key)
    level = gemini_models.thinking_level(model, thinking_level)
    thinking = types.ThinkingConfig(thinking_level=level) if level else None
    parts = [types.Part.from_bytes(data=image_bytes(im), mime_type="image/png") for im in images]
    parts.append(FLAGS_PROMPT.format(count=len(images), roster=roster_text(aliases),
                                     flags=", ".join(flag_list())))
    resp = client.models.generate_content(
        model=model, contents=parts,
        config=types.GenerateContentConfig(max_output_tokens=MAX_TOKENS, thinking_config=thinking,
                                           response_mime_type="application/json",
                                           response_json_schema=FLAGS_SCHEMA))
    data = json.loads(resp.text or "{}")
    found = data.get("drivers", []) if isinstance(data, dict) else data
    flags = set(flag_files())
    countries = {}
    for r in found if isinstance(found, list) else []:
        if not isinstance(r, dict):
            continue
        name = (r.get("driver") or "").strip()
        code = (r.get("country") or "").strip().upper()
        if name in aliases and code in flags:
            countries[name] = code
    return countries
