import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from google import genai  # noqa: E402
from google.genai import types  # noqa: E402

import gemini_models  # noqa: E402
import racefiles  # noqa: E402

# Prompt folder -> the race file holding what that step wrote last time
PREVIOUS_OUTPUT = {"Commentary": "08_commentary.txt", "Refined Filtering": "06_events_spiced.txt"}
PREVIOUS_RACES = 2
PREVIOUS_MAX_CHARS = 20000


def previous_broadcasts(prompt_file, project_path):
    """The commentary (or storylines) of the last few races, for the AI to avoid repeating. '' if none."""
    folder = os.path.basename(os.path.dirname(os.path.abspath(prompt_file)))
    name = PREVIOUS_OUTPUT.get(folder)
    if not name or not project_path:
        return ""
    races_dir = os.path.dirname(os.path.abspath(project_path))
    here = os.path.normcase(os.path.abspath(project_path))
    found = []
    try:
        for d in os.listdir(races_dir):
            path = os.path.join(races_dir, d, name)
            if os.path.normcase(os.path.join(races_dir, d)) != here and os.path.isfile(path):
                found.append(path)
    except OSError:
        return ""
    found.sort(key=os.path.getmtime, reverse=True)
    parts = []
    for path in found[:PREVIOUS_RACES]:
        try:
            with open(path, "r", encoding="utf-8") as f:
                text = f.read()
        except OSError:
            continue
        if folder == "Refined Filtering":
            # Only the talking points, not the race events around them
            text = "\n".join(l for l in text.splitlines() if "[COMMENTARY]" in l)
        else:
            # Without the voice markers: a booth whose prompt has none would start copying them
            text = racefiles.strip_moods(text)
        parts.append(f"--- {os.path.basename(os.path.dirname(path))} ---\n{text[:PREVIOUS_MAX_CHARS]}")
    if not parts:
        return ""
    print(f"Loaded {len(parts)} previous race(s) to avoid repeating them.")
    return ("\n\nPREVIOUS BROADCASTS (already aired to the same viewers - do NOT reuse any of their jokes, puns, "
            "storylines, revelations, running gags, metaphors or distinctive phrases; find new ones):\n"
            + "\n\n".join(parts))


# Lines a prompt can start with to switch on extras (taken out before the prompt is sent)
DIRECTIVES = ("@web_search", "@entry_list")
TIMING_FILE = "01_race_log_timing.jsonl"


def prompt_directives(prompt_text):
    """(prompt without its directive lines, {directive, ...})."""
    found, kept = set(), []
    for line in prompt_text.splitlines():
        if line.strip().lower() in DIRECTIVES:
            found.add(line.strip().lower())
        else:
            kept.append(line)
    return "\n".join(kept), found


def championship_notes(folders):
    """(notes, championship name) of the race's championship (racefiles), or ('', '')."""
    app_dir = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    if app_dir not in sys.path:
        sys.path.insert(0, app_dir)
    try:
        import racefiles
    except ImportError:
        return "", ""
    for folder in folders:
        champ = racefiles.race_championship(folder)
        if champ:
            path = racefiles.championship_notes_path(champ)
            return (racefiles.notes_text(path) if path else ""), champ
    return "", ""


def entry_list(folders):
    """Every driver's car, number and livery team as the sim recorded them (RaceRoom's timing file), or ''."""
    import json
    for folder in folders:
        path = os.path.join(folder, TIMING_FILE)
        if not os.path.isfile(path):
            continue
        lines = {}
        with open(path, "r", encoding="utf-8", errors="replace") as f:
            for line in f:
                if '"entry"' not in line:
                    continue
                try:
                    rec = json.loads(line)
                except ValueError:
                    continue
                if rec.get("type") != "entry" or not rec.get("name"):
                    continue
                car = " ".join(x for x in (f"#{rec['num']}" if rec.get("num") else "", rec.get("car") or "") if x)
                lines[rec["name"]] = f"{rec['name']}: " + ", ".join(x for x in (car, rec.get("team") or "") if x)
        if lines:
            return "\n\nENTRY LIST (driver: number and car, team on the livery):\n" + "\n".join(lines.values())
    return ""


def run_ai_step():
    # 1. Read API Key
    api_key = os.environ.get("GEMINI_API_KEY")
    if not api_key:
        try:
            with open('API_Key.txt', 'r', encoding='utf-8') as f:
                api_key = f.read().strip()
        except FileNotFoundError:
            print("Error: API_Key.txt not found and GEMINI_API_KEY environment variable not set.")
            return

    # 2. Get Filename
    if len(sys.argv) > 1:
        data_filename = sys.argv[1]
        print(f"Loading file: {data_filename}")
    else:
        data_filename = input("Enter the input filename: ").strip()

    if not os.path.exists(data_filename):
        print(f"Error: {data_filename} not found.")
        return

    # 3. Read The Prompt
    prompt_file = os.environ.get("GEMINI_PROMPT_FILE", "default.txt")
    try:
        with open(prompt_file, 'r', encoding='utf-8') as f:
            prompt_text = f.read()
    except FileNotFoundError:
        print(f"Error: Prompt file '{prompt_file}' not found.")
        return
    prompt_text, directives = prompt_directives(prompt_text)

    # 4. Read the Data File
    try:
        with open(data_filename, 'r', encoding='utf-8') as f:
            data_content = f.read()
    except Exception as e:
        print(f"Error reading data file: {e}")
        return

    # 4b. Optional: the race notes (race_notes.txt; older projects call it project_notes.txt)
    project_path = os.environ.get("R3E_PROJECT_PATH")
    project_notes_path = None

    folders = [project_path] if project_path else []
    folders.append(os.path.dirname(os.path.abspath(data_filename)))
    if os.environ.get("SKIP_RACE_NOTES") == "1":  # the event picker doesn't need them
        folders = []
    for folder in folders:
        for name in ("race_notes.txt", "project_notes.txt"):
            possible_path = os.path.join(folder, name)
            if not project_notes_path and os.path.exists(possible_path):
                project_notes_path = possible_path

    extra_context = ""
    # The championship's notes come first (carried over from race to race); the race's own notes follow and win
    champ_notes, champ = championship_notes(folders)
    if champ_notes:
        extra_context += f"\n\nChampionship Notes ({champ}, carried over from race to race):\n{champ_notes}"
        print(f"Loaded the championship notes for {champ}")
    if project_notes_path:
        try:
            with open(project_notes_path, 'r', encoding='utf-8') as f:
                notes = "\n".join(l for l in f.read().splitlines() if not l.lstrip().startswith("#")).strip()
            if notes:
                extra_context += f"\n\nProject Specific Instructions:\n{notes}"
                print(f"Loaded race notes from: {project_notes_path}")
        except Exception as e:
            print(f"Found {os.path.basename(project_notes_path)} but failed to read it: {e}")

    # 4c. What aired in the last races, so the writers and the booth don't recycle jokes and storylines
    extra_context += previous_broadcasts(prompt_file, project_path)

    # 4d. The entry list (cars, numbers, livery teams), for prompts that ask for it
    if "@entry_list" in directives:
        entries = entry_list(([project_path] if project_path else []) +
                             [os.path.dirname(os.path.abspath(data_filename))])
        if entries:
            extra_context += entries
            print(f"Added the entry list ({entries.count(chr(10)) - 2} drivers).")
        else:
            print("The prompt asks for the entry list, but this race has no timing file with entries.")

    # 5. Construct the Input for the Model
    full_prompt = f"{prompt_text}{extra_context}\n\n{data_content}"

    # 6. Call the Model using the google-genai SDK
    client = genai.Client(api_key=api_key)
    model_name = os.environ.get('GEMINI_MODEL_NAME', gemini_models.DEFAULT_MODEL)
    
    # Thinking and answer together; high enough that a long race isn't cut off
    max_output_tokens = gemini_models.output_tokens(model_name, os.environ.get("GEMINI_MAX_OUTPUT_TOKENS"))

    # Resolve Thinking Config (Gemini 3 and later take a thinking level)
    thinking_config = None
    thinking_level = gemini_models.thinking_level(model_name, os.environ.get("GEMINI_THINKING_LEVEL"))
    if thinking_level:
        thinking_config = types.ThinkingConfig(
            include_thoughts=True, 
            thinking_level=thinking_level
        )

    print(f"Using model: {model_name} (Thinking: {thinking_level or 'model default'}, Max Output Tokens: {max_output_tokens:,})")
    print(f"Using prompt: {os.path.basename(prompt_file)}")
    print("Generating...\n")

    try:
        # Google Search for prompts that research before they write (e.g. real teams behind the liveries)
        tools = [types.Tool(google_search=types.GoogleSearch())] if "@web_search" in directives else None
        if tools:
            print("Web search: on")
        config = types.GenerateContentConfig(
            max_output_tokens=max_output_tokens,
            thinking_config=thinking_config,
            tools=tools
        )

        response_stream = client.models.generate_content_stream(
            model=model_name,
            contents=full_prompt,
            config=config
        )
        
        full_content = []
        finish_reason = None
        usage_metadata = None
        
        for chunk in response_stream:
            if chunk.usage_metadata:
                usage_metadata = chunk.usage_metadata
            if not chunk.candidates:
                continue
            cand = chunk.candidates[0]
            if cand.finish_reason:
                finish_reason = cand.finish_reason
            if cand.content and cand.content.parts:
                for part in cand.content.parts:
                    if part.thought:
                        print(f"\033[90m{part.text}\033[0m", end="", flush=True)
                    elif part.text:
                        print(part.text, end="", flush=True)
                        full_content.append(part.text)
        
        print("\n")

        if usage_metadata:
            thoughts_tokens = getattr(usage_metadata, 'thoughts_token_count', 0) or 0
            cand_tokens = getattr(usage_metadata, 'candidates_token_count', 0) or 0
            prompt_tokens = getattr(usage_metadata, 'prompt_token_count', 0) or 0
            total_tokens = getattr(usage_metadata, 'total_token_count', 0) or 0
            print(f"Tokens: Prompt={prompt_tokens:,} | Thoughts={thoughts_tokens:,} | Output={cand_tokens:,} | Total={total_tokens:,} (Max: {max_output_tokens:,})")

        if finish_reason and "MAX_TOKENS" in str(finish_reason):
            print(f"\n[WARNING] Output generation stopped early because it hit the token limit (finish_reason={finish_reason})!")
            print(f"[WARNING] Raise Max output tokens in the launcher's Settings, or shorten the race log.\n")

        final_text = "".join(full_content)
        
        # 7. Save the Output
        base_name = os.path.splitext(os.path.basename(data_filename))[0]
        prefix = os.environ.get("GEMINI_OUTPUT_PREFIX", "")
        suffix = os.environ.get("GEMINI_OUTPUT_SUFFIX", ".txt")
        
        # handle overlapping prefixes
        if prefix and base_name.startswith(prefix):
            out_name = f"{base_name}{suffix}"
        else:
            out_name = f"{prefix}{base_name}{suffix}"
        
        if os.environ.get("BADAI_OUTPUT"):
            output_filename = os.environ["BADAI_OUTPUT"]
        elif project_path:
            output_filename = os.path.join(project_path, out_name)
        else:
            output_filename = out_name

        with open(output_filename, 'w', encoding='utf-8') as f:
            f.write(final_text)
            
        print(f"Success! Saved to: {output_filename}")

    except Exception as e:
        print(f"An error occurred during generation: {e}")

if __name__ == "__main__":
    run_ai_step()