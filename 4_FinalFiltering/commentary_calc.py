import os
import re
from datetime import datetime, timedelta

def parse_time(line):
    """Extracts timestamp from the start of the line."""
    match = re.search(r'^(\d{2}:\d{2}:\d{2})', line)
    if match:
        return datetime.strptime(match.group(1), '%H:%M:%S')
    return None

import sys

# Words per second of gap. The voices speak a little faster than this (about 2.8 words a second), which leaves
# room for the short pauses the audio combiner puts between lines. Raise it for more talk, lower it for more air.
WORDS_PER_SEC = 2.5
MAX_WORDS = 90
# A share of the gap is the right amount of air for a short gap, but on a long one it adds up: a 20 second gap
# ended on 5 to 8 seconds of silence. From about 11 seconds up, the budget instead fills the gap up to a fixed pause.
# Measured over a race: the voices speak about 2.9 words a second and the AI writes about 85% of the words asked for.
# A shorter pause fills more, but lines start running into the next event (at 2.5 the odd clip had to be cut short).
PAUSE_SEC = 3.0
VOICE_WORDS_PER_SEC = 2.9
WRITTEN_SHARE = 0.85
# The start is shouted and rushed: events in the first seconds after the green flag get more words
START_WORDS_PER_SEC = 2.8
START_SECONDS = 25
# The winner's moment: lines in the seconds after the winner crosses the line (the cars behind finishing, a pass
# for a minor place) are folded into the winner's line, so the booth has the whole time to celebrate the win instead
# of announcing him in one breath and reading out the cars behind. Podium finishers inside the hold are folded too:
# at Cascavel P3 crossed 11 s after the winner, which left the booth 3 words around his radio celebration.
WINNER_HOLD_SEC = 20
WINNER_RE = re.compile(r'\[FINISH\].*?took P1!')
# The booth's own words on the winner's line, on top of his radio celebration (the radio is voiced too)
WINNER_BOOTH_WORDS = 45
WINNER_RADIO_RE = re.compile(r'\(Radio\)(.*?)(?:While the winner celebrates:|$)')
QUOTE_RE = re.compile(r'"([^"]*)"')
RADIO_TAIL_RE = re.compile(r'\s*\(Radio\).*$')
STAMP_RE = re.compile(r'^\d{2}:\d{2}:\d{2}\s*-\s*')


def fold_winner_moment(parsed_data):
    """Folds the lines in the WINNER_HOLD_SEC after the winner's finish line into it (see WINNER_HOLD_SEC)."""
    win = next((i for i, p in enumerate(parsed_data)
                if p['timestamp'] is not None and WINNER_RE.search(p['original_text'])), None)
    if win is None:
        return parsed_data
    win_t = parsed_data[win]['timestamp']
    folded, keep = [], parsed_data[:win + 1]
    rest = parsed_data[win + 1:]
    for n, p in enumerate(rest):
        if p['timestamp'] is None:
            keep.append(p)
            continue
        if (p['timestamp'] - win_t).total_seconds() > WINNER_HOLD_SEC:
            keep.extend(rest[n:])
            break
        # Radio from a minor place would talk over the winner: dropped
        folded.append(RADIO_TAIL_RE.sub('', STAMP_RE.sub('', p['original_text'])).strip())
    if folded:
        line = parsed_data[win]
        keep[win] = dict(line, original_text=f"{line['original_text']} While the winner celebrates: {' '.join(folded)}")
        print(f"Folded {len(folded)} line(s) after the winner into the winner's moment.")
    return keep


# One event can hold both "X is slow/stopped" and "X is back on the move" (events within a few seconds are merged),
# and the booth read it out as it came: "He's rolling again—no, he's stopped again!"
STOPPED_RE = re.compile(r'Alert: ((?:(?!Alert: |Notice: ).)+?) \((P\d+[^()]*)\) is slow/stopped on track( at [^!]+?)?! '
                        r'Potential accident\.')
MOVING_RE = re.compile(r'Notice: ((?:(?!Alert: |Notice: ).)+?) is back on the move\.')


def settle_stops(text):
    """For a car an event says both stopped and got going, says both as one sentence ("stopped, but is moving again"). The lists of a pile-up (several
    cars in one alert) stay as they are."""
    marks = [(m.start(), m.group(1), 'stopped', m) for m in STOPPED_RE.finditer(text)]
    marks += [(m.start(), m.group(1), 'moving', m) for m in MOVING_RE.finditer(text)]
    marks.sort(key=lambda x: x[0])
    edits = []
    for name in dict.fromkeys(n for _, n, _, _ in marks):
        mine = [x for x in marks if x[1] == name]
        if len({kind for _, _, kind, _ in mine}) < 2:
            continue
        stop = [m for _, _, kind, m in mine if kind == 'stopped'][-1]
        where = f"{name} ({stop.group(2)})"
        at = stop.group(3) or ''
        if mine[-1][2] == 'moving':
            said = f"{where} came to a stop on track{at}, but is moving again."
        else:
            said = f"{where} got moving again, but has stopped on track again{at}."
        edits += [(m.start(), m.end(), said if m is stop else '') for _, _, _, m in mine]
    for start, end, said in sorted(edits, reverse=True):
        text = text[:start] + said + text[end:]
    return re.sub(r'  +(?!\(AI\))', ' ', text).strip() if edits else text


# "A overtook B for P8 in GT3 at Turn 1." with one car on each side (a pass of several cars is no duel)
PASS_RE = re.compile(r'(?:(?<=^)|(?<=[.!?\]] ))(?P<a>(?:(?! overtook |[.!?\]] |, | and ).)+?) overtook '
                     r'(?P<b>(?:(?! overtook |[.!?] |, | and ).)+?) for (?P<pos>P\d+)(?P<tail>(?: in | at )[^.!?,]+?)?\.(?= |$)')


def settle_passes(text):
    """Two cars passing and re-passing each other for the same place in one event are one moment: "A went for a move
    on B, but B held them off", instead of two passes the booth called one after the other."""
    duels = {}
    for m in PASS_RE.finditer(text):
        duels.setdefault((frozenset((m['a'], m['b'])), m['pos']), []).append(m)
    edits = []
    for (_, pos), moves in duels.items():
        if len({m['a'] for m in moves}) < 2:
            continue
        first, last = moves[0], moves[-1]
        tail = last['tail'] or ''
        if last['a'] == first['a']:
            said = (f"{first['a']} and {first['b']} swapped {pos} back and forth{tail}, and {first['a']} came out "
                    f"ahead.")
        else:
            # Each half keeps its own corner: the move at one, the answer at the next
            answer = re.search(r' at (.+)$', tail)
            back = f"fought back at {answer.group(1)} and kept {pos}" if answer else "held them off"
            said = f"{first['a']} went for a move on {first['b']} for {pos}{first['tail'] or ''}, but {first['b']} {back}."
        edits += [(m.start(), m.end(), said if m is last else '') for m in moves]
    for start, end, said in sorted(edits, reverse=True):
        text = text[:start] + said + text[end:]
    return re.sub(r'  +(?!\(AI\))', ' ', text).strip() if edits else text


def radio_words(text):
    """Words of the quoted radio on a line (the lines folded in after "While the winner celebrates:" have none)."""
    m = WINNER_RADIO_RE.search(text)
    return sum(len(q.split()) for q in QUOTE_RE.findall(m.group(1))) if m else 0


APP_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if APP_DIR not in sys.path:
    sys.path.insert(0, APP_DIR)
import racefiles  # noqa: E402

# The logger's grid list on the green flag line: up to the next event tag ("[OVERTAKE] ..."; a team tag in a
# name, like "[RCV]Dom", has no space after it)
GRID_LIST_RE = re.compile(r'\s*\[LEADERBOARD\]\s*Starting Grid Order:\s*(.*?)(?=\s\[[A-Z_]+\]\s|$)')
GRID_ENTRY_RE = re.compile(r'P(\d+):\s*(.+?)(?:\s\[([^\]]*)\])?\s*$')
# The last grid entry ends at its car ("P26: Bydo Empire [Honda Accord]"); a team tag ("[RCV]Dom") runs into
# the name, so it is no car
LAST_ENTRY_CAR_RE = re.compile(r'^(P\d+:\s*.+?\s\[[^\]]*\])(?=[^\w|]|$)')
LAST_ENTRY_PLAIN_RE = re.compile(r'^(P\d+:\s*.+?)(?=\.\s+[A-Z])')


def split_grid_list(text):
    """(grid list, what follows it). The event review can merge the next log line into the green flag line
    without its tag ("...[Honda Accord]. Teams: ... Green Flag! The race begins!"), so the list ends with its
    last entry, not at the end of the line."""
    parts = text.split(' | ')
    for i, part in enumerate(parts):
        m = LAST_ENTRY_CAR_RE.match(part) or LAST_ENTRY_PLAIN_RE.match(part)
        if m and part[m.end():].strip():
            # Text after this entry: the list ends here (what follows may use ' | ' too, like the teams list)
            return ' | '.join(parts[:i] + [m.group(1)]), ' | '.join([part[m.end():]] + parts[i + 1:])
    return text, ''


def driver_details(project_path):
    """{log name: 'Display name, #12, Team, GBR'} from the graphics driver list (this race's, else the
    championship's), or {} when there is none yet."""
    try:
        from GraphicsOverlay import config as gcfg
        drivers = gcfg.load_config(project_path).get('drivers') or {}
        # A roster saved for another championship can put a driver in the wrong car (their Mini livery in a
        # BMW race): what the race log recorded wins
        entries = gcfg.recorded_entries(project_path)
    except Exception:
        return {}
    out = {}
    for name, d in drivers.items():
        if gcfg.reconcile_car(d, entries.get(name)):
            print(f"Starting grid: {name} raced a {d['make']}, not the car saved in the graphics drivers.")
        bits = []
        if d.get('display') and d['display'] != name:
            bits.append(d['display'])
        if d.get('number'):
            bits.append(f"#{d['number']}")
        bits += [d[k] for k in ('team', 'country') if d.get(k)]
        if bits:
            out[name] = ', '.join(bits)
    return out


def grid_text(grid_list, details, quali=None):
    """The grid for the commentators, with each driver's details and qualifying lap (pole's time, then gaps)."""
    quali = quali or {}
    pole = min(quali.values()) if quali else None
    entries = []
    parsed = [m for m in (GRID_ENTRY_RE.match(p.strip()) for p in grid_list.split('|')) if m]
    # Each driver's car, as the logger saw it, when the grid has more than one model
    multi_car = len({(m.group(3) or '').strip() for m in parsed}) > 1
    for m in parsed:
        pos, name = m.group(1), m.group(2).strip()
        car = (m.group(3) or '').strip() if multi_car else ''
        extra = ', '.join(x for x in (car, details.get(name)) if x)
        entry = f"P{pos}: {name} ({extra})" if extra else f"P{pos}: {name}"
        if name in quali:
            lap = quali[name]
            entry += (f", qualified {racefiles.format_lap_time(lap)}" if abs(lap - pole) < 1e-6
                      else f", qualified {racefiles.format_lap_time(lap)} (+{lap - pole:.3f})")
        entries.append(entry)
    return ' | '.join(entries)


def add_grid_intro(parsed_data, project_path):
    """Adds the [GRID] event before the green flag when the race has the starting grid intro switched on
    (see racefiles.GRID_TAG). The grid list moves from the green flag line into it."""
    if not project_path:
        return parsed_data
    settings = racefiles.grid_intro_settings(project_path)
    if not settings['enabled']:
        return parsed_data
    gi = next((i for i, p in enumerate(parsed_data)
               if p['timestamp'] is not None and racefiles.is_green_flag_line(p['original_text'])), None)
    if gi is None:
        print("Starting grid: no green flag in the events, so no grid intro.")
        return parsed_data
    green = parsed_data[gi]['timestamp']
    zero = datetime.strptime('00:00:00', '%H:%M:%S')
    seconds = settings['seconds']
    if (green - zero).total_seconds() < seconds:
        seconds = int((green - zero).total_seconds())
        print(f"Starting grid: the video starts only {seconds}s before the green flag, so the grid intro is "
              f"{seconds}s long.")
    if seconds < 3:
        return parsed_data
    start = green - timedelta(seconds=seconds)

    line = parsed_data[gi]['original_text']
    found = GRID_LIST_RE.search(line)
    grid = ''
    if found:
        quali = racefiles.qualifying_times(project_path)
        if quali:
            print(f"Starting grid: qualifying times for {len(quali)} drivers.")
        grid_list, tail = split_grid_list(found.group(1))
        grid = grid_text(grid_list, driver_details(project_path), quali)
        # Whatever followed the list stays on the green flag line (it holds the green flag itself)
        rest = (tail.strip().lstrip('.').strip() + ' ' + line[found.end():].strip()).strip()
        parsed_data[gi] = dict(parsed_data[gi], original_text=(line[:found.start()].rstrip() +
                                                                (' ' + rest if rest else '')))
    text = (f"{start:%H:%M:%S} - {racefiles.GRID_TAG} Before the start: the starting grid fills the screen while "
            "the cars wait on the grid. Welcome the viewers to the race, set the scene and talk through the front of "
            "the grid and the storylines to watch. The race has not started yet, so don't call the start or any "
            "racing.")
    if grid:
        text += f" Starting grid: {grid}"
    # Before any earlier event at or after its time (normally there are none before the green flag)
    at = next((i for i, p in enumerate(parsed_data) if p['timestamp'] is not None and p['timestamp'] >= start), gi)
    parsed_data.insert(at, {'timestamp': start, 'original_text': text})
    print(f"Starting grid: {seconds}s of commentary over the grid from {start:%H:%M:%S}.")
    return parsed_data


def main():
    print("--- Race Event Word Count Calculator ---")
    
    # 1. Check CLI Arg
    if len(sys.argv) > 1:
        file_path = sys.argv[1]
        print(f"Loading file from arguments: {file_path}")
    else:
        file_path = input("Enter the file name to load (e.g., events.txt): ").strip()
    
    # Remove quotes if the user pasted the path as "path/to/file"
    if file_path.startswith('"') and file_path.endswith('"'):
        file_path = file_path[1:-1]

    if not os.path.exists(file_path):
        print(f"Error: File '{file_path}' not found.")
        # Only pause if interactive (no args)
        if len(sys.argv) <= 1:
            input("Press Enter to exit...")
        return

    try:
        with open(file_path, 'r', encoding='utf-8') as f:
            lines = f.readlines()
    except Exception as e:
        print(f"Error reading file: {e}")
        return

    parsed_data = []
    
    # Parse lines
    for line in lines:
        timestamp = parse_time(line)
        parsed_data.append({
            'timestamp': timestamp,
            'original_text': line.strip()
        })

    settled = 0
    for p in parsed_data:
        if p['timestamp'] is not None:
            text = settle_passes(settle_stops(p['original_text']))
            settled += text != p['original_text']
            p['original_text'] = text
    if settled:
        print(f"Joined up {settled} event(s) that had a pass and re-pass, or a car both stopped and moving.")

    parsed_data = fold_winner_moment(parsed_data)
    parsed_data = add_grid_intro(parsed_data, os.environ.get("R3E_PROJECT_PATH"))

    # The green flag: the event that says so, else the first event
    green_flag = next((p['timestamp'] for p in parsed_data
                       if p['timestamp'] is not None and racefiles.is_green_flag_line(p['original_text'])),
                      next((p['timestamp'] for p in parsed_data if p['timestamp'] is not None), None))

    output_lines = []
    default_last_duration = 15.0  # Seconds to assume for the final event

    for i in range(len(parsed_data)):
        current_item = parsed_data[i]
        timestamp = current_item['timestamp']
        
        if timestamp is None:
            # If no timestamp found, preserve the line as is
            output_lines.append(current_item['original_text'])
            continue

        duration = default_last_duration

        # Look ahead for the next valid timestamp
        for j in range(i + 1, len(parsed_data)):
            if parsed_data[j]['timestamp'] is not None:
                diff = parsed_data[j]['timestamp'] - timestamp
                # Handle cases where time might wrap around or be out of order (though unlikely in a log)
                total_seconds = diff.total_seconds()
                if total_seconds >= 0:
                    duration = total_seconds
                break

        at_start = green_flag is not None and 0 <= (timestamp - green_flag).total_seconds() < START_SECONDS
        rate = START_WORDS_PER_SEC if at_start else WORDS_PER_SEC
        words = max(duration * rate, (duration - PAUSE_SEC) * VOICE_WORDS_PER_SEC / WRITTEN_SHARE)
        word_count = max(3, min(int(round(words)), MAX_WORDS))
        if WINNER_RE.search(current_item['original_text']):
            word_count = max(word_count, radio_words(current_item['original_text']) + WINNER_BOOTH_WORDS)
        
        # formatting message
        new_line = f"{current_item['original_text']} Commentate in {word_count} words"
        output_lines.append(new_line)

    # Construct output filename
    base_name, ext = os.path.splitext(os.path.basename(file_path))
    
    project_path = os.environ.get("R3E_PROJECT_PATH")
    if os.environ.get("BADAI_OUTPUT"):
        output_path = os.environ["BADAI_OUTPUT"]
    elif project_path:
        output_path = os.path.join(project_path, f"{base_name}_forCommentary{ext}")
    else:
        output_path = f"{base_name}_forCommentary{ext}"

    try:
        with open(output_path, 'w', encoding='utf-8') as f:
            f.write('\n'.join(output_lines))
        print(f"\nSuccess! Processed {len(lines)} lines.")
        print(f"Saved to: {output_path}")
    except Exception as e:
        print(f"Error writing output file: {e}")

    if len(sys.argv) <= 1:
        input("\nPress Enter to close...")

if __name__ == "__main__":
    main()
