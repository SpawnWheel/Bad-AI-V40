"""Camera focus cards: who the camera is on.

Each camera cut in the Camera Director's notes ("Watching NAME (P5)") gets a lower-third card a moment after
the cut: the position, the driver's name, flag, team, car and a short caption ("CHASING *PIASTRI* FOR 4TH").
The graphics step's AI writes the captions (at most FOCUS_MAX_WORDS words); without one, a caption is made
from the race data. Words between asterisks are drawn in the highlight colour.
"""
import re

from . import config as gcfg
from .race_data import fmt_clock, parse_clock

FOCUS_MAX_WORDS = 6
FOCUS_LEAD = 1.5        # the card comes up this long after the camera cut
FOCUS_DUR = 6.0         # ... and stays up this long (less when the shot is shorter)
FOCUS_MIN_DUR = 4.0     # a shot too short to show a card this long gets none
FOCUS_END_GAP = 0.5     # the card is off this long before the camera moves to another car
FOCUS_AFTER_GREEN = 5.0  # cuts from this long after the green flag (the start itself has the title card)
FOCUS_REPEAT = 30.0     # the same driver gets no second card this soon after the last
FOCUS_MAX_SHIFT = 20.0  # a card waits at most this long for a planned pop-up to clear (if the shot lasts)
CLOSE_AHEAD = 1.2       # within this many seconds of the car ahead counts as chasing it
CLOSE_BEHIND = 1.0      # ... and of the car behind as under pressure


def ordinal(n):
    n = int(n)
    return f"{n}{'TH' if 10 <= n % 100 <= 20 else {1: 'ST', 2: 'ND', 3: 'RD'}.get(n % 10, 'TH')}"


def camera_shots(race):
    """[{'id', 'cut', 'end', 'driver'}] for each camera cut in the race (video times), from just after the green
    flag until the winner finishes. 'end' is when the camera moves to another car."""
    gf, lf = race.green_flag_video, race.leader_finish_video
    if gf is None:
        return []
    cuts = [(race.to_video(t), name) for t, name in race.camera if name]
    shots = []
    for i, (t, name) in enumerate(cuts):
        end = cuts[i + 1][0] if i + 1 < len(cuts) else (lf + 10.0 if lf is not None else t + 60.0)
        if end <= gf + FOCUS_AFTER_GREEN:
            continue  # over before the race is under way
        if lf is not None and t > lf - 3:
            break
        shots.append({'cut': max(t, gf + FOCUS_AFTER_GREEN - FOCUS_LEAD), 'end': end, 'driver': name})
    # A camera that stayed on one car across several cuts is one shot, from the first of them
    merged = []
    for s in shots:
        if merged and merged[-1]['driver'] == s['driver'] and s['cut'] <= merged[-1]['end'] + 0.01:
            merged[-1]['end'] = s['end']
        else:
            merged.append(s)
    for i, s in enumerate(merged):
        s['id'] = f"S{i + 1}"
    return merged


def _gap(value):
    try:
        v = float(str(value).strip().rstrip('s').lstrip('+'))
    except (TypeError, ValueError):
        return None
    return v if v >= 0 else None


def shot_facts(race, name, t):
    """What the data says about a driver at video time t: position (in class in multiclass races), the cars just
    ahead and behind with the gaps to them, grid slot, places gained, stops and whether they are in the pits."""
    tm = race.timing
    st = tm.state(tm.index_at(t)) if tm.recorded else None
    me = next((r for r in st['rows'] if r['name'] == name), None) if st else None
    f = {'driver': name, 'pos': None, 'ahead': None, 'gap_ahead': None, 'behind': None, 'gap_behind': None,
         'grid': race.grid_position(name), 'gained': None, 'stops': len(race.pit_stops_for(name, t)),
         'in_pit': any(race.to_video(s['enter']) <= t and (s.get('leave') is None or t < race.to_video(s['leave']))
                       for s in race.pit_stops_for(name, t)),
         'laps_down': 0, 'multiclass': bool(tm.multiclass)}
    if me:
        peers = st['rows']
        if tm.multiclass:
            cls = tm.driver_class(name)
            peers = [r for r in peers if tm.driver_class(r['name']) == cls]
        i = peers.index(me)
        f['pos'] = me.get('pos_class') if tm.multiclass else me.get('pos')
        f['laps_down'] = me.get('laps_down') or 0
        f['in_pit'] = f['in_pit'] or bool(me.get('pit'))
        if me.get('stops') is not None:
            f['stops'] = me['stops']

        def between(a, b):
            """Seconds from car a back to car b (b behind), or None when one is lapped or a gap is missing."""
            if (a.get('laps_down') or 0) != (b.get('laps_down') or 0):
                return None
            if not tm.multiclass and peers.index(b) == peers.index(a) + 1 and _gap(b.get('interval')) is not None:
                return _gap(b.get('interval'))
            ga, gb = (0.0 if a.get('pos') == 1 else _gap(a.get('gap'))), _gap(b.get('gap'))
            return gb - ga if ga is not None and gb is not None and gb >= ga else None

        if i > 0:
            f['ahead'] = peers[i - 1]['name']
            f['gap_ahead'] = between(peers[i - 1], me)
        if i + 1 < len(peers):
            f['behind'] = peers[i + 1]['name']
            f['gap_behind'] = between(me, peers[i + 1])
    else:
        order = race.order_at(t)
        if name in order:
            i = order.index(name)
            f['pos'] = i + 1
            if i > 0:
                f['ahead'] = order[i - 1]
                f['gap_ahead'] = _gap(race.interval_between(order[i - 1], name, t))
            if i + 1 < len(order):
                f['behind'] = order[i + 1]
                f['gap_behind'] = _gap(race.interval_between(name, order[i + 1], t))
    if f['pos'] and f['grid'] and not tm.multiclass:
        f['gained'] = f['grid'] - f['pos']
    return f


def data_caption(facts, short):
    """A short caption straight from the data (used when the AI wrote none). short(name) -> TV name."""
    pos = facts['pos']
    if facts['in_pit']:
        return 'IN THE PIT LANE'
    if pos == 1:
        gb = facts['gap_behind']
        if gb is not None and facts['behind'] and gb <= CLOSE_BEHIND:
            return f"LEADING, *{short(facts['behind'])}* RIGHT BEHIND"
        if gb is not None:
            return f"LEADING BY {gb:.1f} SECONDS"
        return 'LEADING THE RACE'
    ga = facts['gap_ahead']
    if pos and facts['ahead'] and ga is not None and ga <= CLOSE_AHEAD:
        return f"CHASING *{short(facts['ahead'])}* FOR {ordinal(pos - 1)}"
    gb = facts['gap_behind']
    if facts['behind'] and gb is not None and gb <= CLOSE_BEHIND:
        return f"UNDER PRESSURE FROM *{short(facts['behind'])}*"
    gained = facts['gained']
    if gained is not None and gained >= 3:
        return f"UP {gained} PLACES FROM THE GRID"
    if gained is not None and gained <= -3:
        return f"DOWN {-gained} PLACES FROM THE GRID"
    if facts['grid'] and not facts['multiclass']:
        return f"STARTED {ordinal(facts['grid'])} ON THE GRID"
    return ''


def words(text):
    """The caption's words, without the highlight asterisks."""
    return [w for w in re.sub(r'\*', ' ', text or '').split() if re.search(r'\w', w)]


def clean_caption(text):
    """The AI's caption tidied up (one line, no quotes or end punctuation, uppercase), or None when it is empty
    or longer than FOCUS_MAX_WORDS words."""
    text = ' '.join(str(text or '').split()).strip(' "\'“”‘’')
    text = re.sub(r'[.!;:,]+$', '', text).strip()
    if text.count('*') % 2:
        text = text.replace('*', '')
    text = re.sub(r'\*\s*([^*]*?)\s*\*', r'*\1*', text).upper()
    n = len(words(text))
    if n == 0 or n > FOCUS_MAX_WORDS:
        return None
    return text


def brief_lines(race, cfg):
    """The camera shots for the AI brief, each with what the data says at that moment."""
    short = lambda n: gcfg.driver_meta(cfg, n)['short'].upper()
    lines = []
    for s in camera_shots(race):
        t = s['cut'] + FOCUS_LEAD
        f = shot_facts(race, s['driver'], t)
        bits = [s['id'], fmt_clock(s['cut']), f"driver: {s['driver']}",
                f"P{f['pos']}{' in class' if f['multiclass'] else ''}" if f['pos'] else 'position unknown']
        if f['ahead']:
            gap = f" +{f['gap_ahead']:.1f}s" if f['gap_ahead'] is not None else ''
            bits.append(f"ahead: {short(f['ahead'])}{gap}")
        if f['behind']:
            gap = f" +{f['gap_behind']:.1f}s" if f['gap_behind'] is not None else ''
            bits.append(f"behind: {short(f['behind'])}{gap}")
        if f['grid']:
            bits.append(f"grid P{f['grid']}")
        if f['stops']:
            bits.append(f"{f['stops']} stop{'s' if f['stops'] > 1 else ''}")
        if f['in_pit']:
            bits.append('IN THE PITS')
        if f['laps_down']:
            bits.append(f"{f['laps_down']} lap{'s' if f['laps_down'] > 1 else ''} down")
        bits.append(f"shot lasts {s['end'] - s['cut']:.0f}s")
        lines.append(' | '.join(bits))
    return lines


def resolve_captions(raw, race, resolve):
    """The AI's captions ([{'shot': 'S3', 'text': ...}] or with 'time' and 'driver'), matched to the camera
    shots and checked: [{'time', 'at', 'driver', 'text'}] for the plan. Captions that are too long or match no
    shot are left out (the card then gets one from the data)."""
    shots = camera_shots(race)
    by_id = {s['id']: s for s in shots}
    out, used = [], set()
    for c in raw or []:
        if not isinstance(c, dict):
            continue
        shot = by_id.get(str(c.get('shot') or '').strip().upper())
        if shot is None and c.get('time') is not None:
            driver = resolve(c.get('driver'))
            try:
                t = parse_clock(c.get('time'))
            except (TypeError, ValueError):
                t = None
            if t is not None:
                near = [s for s in shots if abs(s['cut'] - t) <= 4 and (driver is None or s['driver'] == driver)]
                shot = min(near, key=lambda s: abs(s['cut'] - t)) if near else None
        if shot is None or shot['id'] in used:
            continue
        text = clean_caption(c.get('text'))
        if text is None:
            print(f"  - focus caption for {shot['id']} left out (empty or over {FOCUS_MAX_WORDS} words): "
                  f"{c.get('text')!r}")
            continue
        used.add(shot['id'])
        out.append({'time': round(shot['cut'], 2), 'at': fmt_clock(shot['cut']), 'driver': shot['driver'],
                    'text': text})
    return sorted(out, key=lambda c: c['time'])


def caption_for(captions, shot):
    """The planned caption for a shot (same driver, cut within 2 seconds), or None."""
    for c in captions or []:
        if c.get('driver') == shot['driver'] and abs(float(c.get('time', -99)) - shot['cut']) <= 2.0:
            return c.get('text')
    return None
