"""The race's major incidents, worked out from the race log and its timing file, for the camera to cut to.

The AI camera director plans one pass over hundreds of log lines and mostly follows the front, so crashes
further down the field were never on screen (and the event filter only keeps what is on screen). This finds
them in code instead:

- a car stopped on track (the logger's "slow/stopped on track" alerts),
- a car losing MAJOR_PLACES or more places in PLACES_WINDOW seconds without stopping (a spin or an off it
  drove away from), or
- a car caught out at the start: crawling while the field gets away and losing START_PLACES or more places.
  The log can't show these: the logger has no stop alerts in the first 20 seconds, and the opening scramble
  never holds one order long enough to log an overtake, so the timing file's track positions are used.

Each incident is anchored to when it started going wrong, not when the logger noticed: a car only counts as
stopped once it is below 2 m/s, a few seconds after the spin began. The cut comes CUT_LEAD seconds before
that, so the shot looks like a broadcast reacting to it.

Stops close together in time and on track are one pile-up. The camera follows the car that was highest
placed when it started, as that's usually where the contact came from. It stays until the car has come to
rest (or is moving again), not for as long as it sits there: the viewers have seen it stop.

protect_overtakes() also moves the plan's cuts out of the few seconds around an overtake by or on a car
being shown, so the camera has settled before the move and doesn't change in the middle of it.

Run it on a race to see what it finds:  python incidents.py "Races/<race>/01_race_log.txt"
"""
import json
import os
import re
import sys

MAJOR_PLACES = 5       # places lost in PLACES_WINDOW (without stopping) that count as a major incident
PLACES_WINDOW = 20.0   # seconds
ONSET_LOOKBACK = 10.0  # how far before a stop alert to look for the car starting to lose places
STOP_LAG = 3.0         # seconds from a spin starting to the stop alert, when the log shows nothing earlier
CUT_LEAD = 2.0         # the cut comes this long before the incident starts
MIN_HOLD = 8.0         # seconds the camera stays on an incident
MAX_HOLD = 15.0
PILEUP_MAX_HOLD = 20.0
AT_REST_HOLD = 4.0     # seconds on a car after it has come to rest (the stop alert): enough to see it stop
# A stop is only major (worth a cut) if it cost this many places, the car retired, or it was running in the
# top few. Cheaper ones (a lone spin at the back) are minor: a word from the commentators, no cut.
MAJOR_STOP_PLACES = 2
COST_WINDOW = 40.0     # seconds after a stop that its cost in places is measured over
TOP_PLACES = 3
RETIRE_WITHIN = 150.0  # a retirement this soon after a stop makes the stop major
REPEAT_STOP = 60.0     # a car stopping again this soon after its last stop is the same incident
FINISH_BEFORE = 15.0   # no incident cuts from this long before the winner takes the flag ...
FINISH_AFTER = 10.0    # ... to this long after
MIN_RESUME = 10.0      # don't go back to the planned shot if the plan's next shot starts within this
                       # (that shot starts as soon as the incident shot ends instead)
PILEUP_TIME = 8.0      # incidents starting this close together ...
PILEUP_METRES = 250.0  # ... and this close on track are one pile-up
START_WINDOW = 30.0    # seconds after the green flag that a car falling behind counts as caught out at the start
START_SLOW = 0.4       # ... going slower than this share of the field's median speed ...
START_PACE = 0.7       # ... (back up to this share is back on the pace) ...
START_PLACES = 3       # ... and losing this many places from the grid by the end of the window
START_MAJOR_PLACES = 6 # a start incident is major (a cut) if a car lost this many, or started in the top few
START_SEEN = 12.0      # seconds after it fell off the pace by which a car has been seen crawling away
START_CUT_LEAD = 5.0   # a cut to trouble from the lights comes this long before (on the grid, settled when it happens)
# Overtakes (protect_overtakes): no cut on a car from OVERTAKE_BEFORE seconds before it passes or is passed
# to OVERTAKE_AFTER seconds after. The logged time is when the new order settled, so the move itself (the
# dive under braking, side by side) is the few seconds before it, and a new camera needs a moment to settle.
OVERTAKE_BEFORE = 8.0
OVERTAKE_AFTER = 8.0
OVERTAKE_MAX_CARS = 2  # passing more cars at once is the start scramble or cars going past a stopped one
MIN_SHOT = 6.0         # a moved cut still leaves every shot at least this long ...
MAX_SHIFT = 12.0       # ... and moves at most this far from where the plan put it
# Fights (show_fights_outside): an inside camera only sees the back of the car ahead, so a pass or a side by side
# is shown from outside, from this long before it to this long after
FIGHT_BEFORE = 8.0
FIGHT_AFTER = 6.0
SIDE_BY_SIDE_BEFORE = 3.0
MIN_INSIDE = 8.0       # what is left of an inside shot next to a fight is only kept if it is this long
# Long shots (vary_long_shots): no camera stays up much longer than this without a change
MAX_OUTSIDE = 20.0
MAX_INSIDE = 15.0
VARY_OUTSIDE = 12.0    # an outside shot is broken up after about this long ...
VARY_INSIDE = 9.0      # ... by an inside one this long, and the other way round for a long inside shot
VARY_MIN = 7.0         # every piece is at least this long
FINISH_PHASE = 30.0    # from this long before the winner's flag, cuts only move earlier (never miss a finish)

TIME_RE = re.compile(r"^(\d+):(\d{2}):(\d{2}) - \[(\w+)\] (.*)$")
OVERTAKE_RE = re.compile(r"^(.+?) overtook (.+?) for P(\d+)")
SIDE_BY_SIDE_RE = re.compile(r"^Side by side(?: again)?! (.+?) \(P\d+\) (?:pulls alongside|is alongside|is fighting|and) (.+?) \(P\d+\)")
STOP_RE = re.compile(r"Alert: (.+?) \(P(\d+).*?slow/stopped on track(?: at ([^!]+))?!")
MOVING_RE = re.compile(r"Notice: (.+?) is back on the move")


def _seconds(h, m, s):
    return int(h) * 3600 + int(m) * 60 + int(s)


def read_log(path):
    """[(seconds, category, message)] from a race log or combined log (RaceRoom or AMS2)."""
    events = []
    with open(path, encoding="utf-8") as f:
        for line in f:
            m = TIME_RE.match(line.strip())
            if not m:
                continue
            cat, msg = m.group(4), m.group(5)
            # The clock restarts with a new session or an AMS2 race restart: only the last race counts
            if cat == "SESSION" and (msg.startswith("Session Changed") or msg == "Race restarted."):
                events = [e for e in events if e[1] == "TRACK"]
            events.append((_seconds(*m.group(1, 2, 3)), cat, msg))
    return events


def read_timing(log_path):
    """[(log time, {name: (place, laps + lap fraction)})] for the race (the last session in the file)."""
    path = os.path.splitext(log_path)[0] + "_timing.jsonl"
    if not os.path.exists(path):
        return []
    snapshots = []
    with open(path, encoding="utf-8") as f:
        for line in f:
            record = json.loads(line)
            if record["type"] == "session":
                snapshots = []
            elif record["type"] == "timing":
                snapshots.append((record["t"], {r[0]: (r[1], r[3] + (r[4] or 0.0)) for r in record["rows"]}))
    return snapshots


def _snapshot_at(timing, t, after=False):
    """The timing snapshot at or before t (or the first one at or after t)."""
    if after:
        return next((rows for st, rows in timing if st >= t), None)
    rows = None
    for st, snap in timing:
        if st > t:
            break
        rows = snap
    return rows


def _track_length(events):
    for _, cat, msg in events:
        m = re.match(r"Track Length: ([\d.]+)", msg)
        if cat == "TRACK" and m:
            return float(m.group(1))
    return 4000.0


def _green_flag(events):
    return next((t for t, cat, msg in events if cat == "SESSION" and msg.startswith("Green Flag")), None)


def _start_incidents(events, timing):
    """Cars caught out at the start, from the timing file's track positions:
    [{"driver", "start", "back", "lost", "at_lights"}] (start: when it fell off the pace, back: when it was back
    on it, at_lights: it was slow from the lights)."""
    green = _green_flag(events)
    if green is None:
        return []
    # The order on the grid. AMS2's log clock starts at the green flag, so its first snapshot comes just after
    grid, grid_time = _snapshot_at(timing, green), green
    if not grid:
        grid_time = next((t for t, _ in timing if green < t <= green + 5.0), None)
        grid = _snapshot_at(timing, grid_time) if grid_time is not None else None
    if not grid:
        return []
    snaps = [(grid_time, grid)] + [(t, rows) for t, rows in timing if grid_time < t <= green + START_WINDOW]
    if len(snaps) < 3:
        return []
    # Each car's speed (laps per second) between snapshots, and the field's median. The grid sits just
    # before the line, so the lap fraction wraps back to 0 as the cars cross it.
    speeds = []
    for (t0, rows0), (t1, rows1) in zip(snaps, snaps[1:]):
        gone = {}
        for name, (_, p1) in rows1.items():
            if name in rows0:
                d = p1 - rows0[name][1]
                gone[name] = (d + 1.0 if d < -0.5 else d) / (t1 - t0)
        ordered = sorted(gone.values())
        speeds.append((t0, gone, ordered[len(ordered) // 2] if ordered else 0.0))

    found = []
    end = snaps[-1][1]
    for name, (place, _) in grid.items():
        lost = end[name][0] - place if name in end else 0
        if lost < START_PLACES:
            continue
        slow = [t0 for t0, gone, median in speeds if median > 0 and gone.get(name, median) < START_SLOW * median]
        if not slow:
            continue  # Lost places to cars driving past it, not by being stuck: racing, not an incident
        back = next((t0 for t0, gone, median in speeds
                     if t0 > slow[0] and gone.get(name, 0.0) >= START_PACE * median), None)
        found.append({"driver": name, "start": slow[0], "back": back, "lost": lost, "at_lights": slow[0] == grid_time})
    return found


def find_incidents(log_path):
    """Incidents, earliest first. Each one:
    {"major", "start", "cut", "hold_until", "driver", "position", "drivers", "kind", "corner", "summary"}
    Only major ones get a cut; minor ones are for the commentators to mention.
    """
    events = read_log(log_path)
    timing = read_timing(log_path)
    track_length = _track_length(events)

    # Every time a car was passed: name -> [log time], and every time it passed someone: name -> [(time, count)]
    passed, passing = {}, {}
    for t, cat, msg in events:
        m = OVERTAKE_RE.match(msg) if cat == "OVERTAKE" else None
        if m:
            victims = [v.strip() for v in m.group(2).split(",")]
            passing.setdefault(m.group(1), []).append((t, len(victims)))
            for v in victims:
                passed.setdefault(v, []).append(t)

    def net_lost(name, t0, t1):
        lost = sum(1 for t in passed.get(name, []) if t0 <= t <= t1)
        return lost - sum(n for t, n in passing.get(name, []) if t0 <= t <= t1)

    def place_before(name, t):
        rows = _snapshot_at(timing, t - 1.0)
        return rows[name][0] if rows and name in rows else None

    def timing_lost(name, t0, t1):
        """Places lost from just before t0 to the worst place by t1, from the game's own order (None without timing)."""
        before = place_before(name, t0)
        places = [rows[name][0] for st, rows in timing if t0 <= st <= t1 + 5.0 and name in rows]
        if before is None or not places:
            return None
        return max(places) - before

    def track_spot(name, t):
        """Metres round the lap where the car was, from the first snapshot after t."""
        rows = _snapshot_at(timing, t, after=True)
        if not rows or name not in rows:
            return None
        return (rows[name][1] % 1.0) * track_length

    found = []

    # Stopped on track
    back_moving = {}
    for t, cat, msg in events:
        m = MOVING_RE.search(msg) if cat == "ACCIDENT" else None
        if m:
            back_moving.setdefault(m.group(1), []).append(t)
    for t, cat, msg in events:
        m = STOP_RE.search(msg) if cat == "ACCIDENT" else None
        if not m:
            continue
        name = m.group(1)
        early = [pt for pt in passed.get(name, []) if t - ONSET_LOOKBACK <= pt <= t]
        start = min(early) if early else t - STOP_LAG
        moving = next((mt for mt in back_moving.get(name, []) if mt >= t), None)
        # Seen enough once it has come to rest (or driven off again)
        seen = min(t + AT_REST_HOLD, moving + 2.0) if moving else t + AT_REST_HOLD
        found.append({"start": start, "driver": name, "kind": "stopped", "corner": (m.group(3) or "").strip(),
                      "moving_again": moving, "spot": track_spot(name, t), "seen": seen})

    # Caught out at the start (the log has no stop alerts or overtakes for these)
    for s in _start_incidents(events, timing):
        if any(f["driver"] == s["driver"] and f["start"] <= s["start"] + START_WINDOW for f in found):
            continue  # It also stopped: the stop covers it
        back = s["back"]
        found.append({"start": s["start"], "driver": s["driver"], "kind": "caught out", "corner": "the start",
                      "moving_again": back, "spot": track_spot(s["driver"], s["start"]), "lost": s["lost"],
                      "at_lights": s["at_lights"],
                      "seen": min(back + 2.0, s["start"] + START_SEEN) if back else s["start"] + START_SEEN})

    # Retired cars: name -> log time (their places lost afterwards aren't an incident)
    retired = {}
    for t, cat, msg in events:
        m = re.match(r"(.+?) (?:has not moved in 2 minutes|has retired|is DNF)", msg) if cat == "SESSION" else None
        if m:
            retired.setdefault(m.group(1), t)

    def while_stopped(name, t):
        """A stopped car losing places is already covered by its stop (until it moves again, or for good)."""
        if name in retired and t >= retired[name] - 125.0:
            return True
        return any(f["driver"] == name and f["start"] - ONSET_LOOKBACK <= t
                   <= max(f["start"], f["moving_again"] or f["start"]) + PLACES_WINDOW for f in found)

    # Big position losses without a stop
    for name, times in passed.items():
        last_end = -1e9
        for i, t0 in enumerate(times):
            if t0 <= last_end or while_stopped(name, t0):
                continue
            lost = net_lost(name, t0, t0 + PLACES_WINDOW)
            if lost < MAJOR_PLACES:
                continue
            confirmed = timing_lost(name, t0, t0 + PLACES_WINDOW)
            if confirmed is not None:
                if confirmed < MAJOR_PLACES:
                    continue
                lost = confirmed
            in_window = [t for t in times[i:] if t <= t0 + PLACES_WINDOW]
            last_end = in_window[-1]
            found.append({"start": t0, "driver": name, "kind": f"lost {lost} places", "corner": "",
                          "moving_again": None, "spot": track_spot(name, t0), "seen": t0 + MIN_HOLD})

    # A car stopping again soon after its last stop (stuck, or limping) is the same incident: no new cut
    found.sort(key=lambda f: f["start"])
    last_stop, kept = {}, []
    for f in found:
        prev = last_stop.get(f["driver"]) if f["kind"] == "stopped" else None
        if f["kind"] == "stopped":
            last_stop[f["driver"]] = f["start"]
        if prev is None or f["start"] - prev > REPEAT_STOP:
            kept.append(f)
    found = kept

    for f in found:
        f["position"] = place_before(f["driver"], f["start"])
        # Retiring only makes the car's last stop before it major, not every stop on the way
        later = any(o["driver"] == f["driver"] and f["start"] < o["start"] for o in found)
        f["retired"] = (f["driver"] in retired and not later
                        and retired[f["driver"]] - f["start"] <= RETIRE_WITHIN)
        if f["kind"] == "stopped":
            f["cost"] = timing_lost(f["driver"], f["start"], f["start"] + COST_WINDOW)
            if f["cost"] is None:
                f["cost"] = net_lost(f["driver"], f["start"], f["start"] + COST_WINDOW)
        elif "lost" in f:
            f["cost"] = f["lost"]
        else:
            f["cost"] = MAJOR_PLACES

    # Group into pile-ups: close in time and on track
    found.sort(key=lambda f: f["start"])
    groups = []
    for f in found:
        g = groups[-1] if groups else None
        # Cars arriving at a scene while an earlier car is still stopped there are part of the same pile-up
        still_stopped = g and f["start"] <= max(x["moving_again"] or x["start"] for x in g)
        if g and (f["start"] - g[-1]["start"] <= PILEUP_TIME or still_stopped) and _near(g, f, track_length):
            g.append(f)
        else:
            groups.append([f])

    incidents = []
    for g in groups:
        start = min(f["start"] for f in g)
        lead = min(g, key=lambda f: (f["position"] or 99, f["start"]))
        names = list(dict.fromkeys(f["driver"] for f in sorted(g, key=lambda f: f["position"] or 99)))
        longest = PILEUP_MAX_HOLD if len(names) > 1 else MAX_HOLD
        # Long enough to see the cars caught up in it come to rest (not ones arriving at the scene later)
        seen = [f["seen"] for f in g if f["start"] <= start + PILEUP_TIME]
        hold_until = min(max([start + MIN_HOLD] + seen), start + longest)
        # At the start, be on the car before the lights go out, so the camera has settled when it happens
        lead_time = START_CUT_LEAD if any(f.get("at_lights") for f in g) else CUT_LEAD
        corner = next((f["corner"] for f in g if f["corner"]), "")
        what = "pile-up" if len(names) > 1 else lead["kind"]
        where = f" at {corner}" if corner else ""
        # At the start a slow getaway costs a few places: only a car stuck or crashed (or one from the front)
        # is worth taking the camera off the leaders
        major = any(f["cost"] >= (START_MAJOR_PLACES if f["kind"] == "caught out" else MAJOR_STOP_PLACES)
                    or f["retired"] or (f["position"] or 99) <= TOP_PLACES for f in g)
        incidents.append({
            "major": major,
            "start": start,
            "cut": max(0.0, start - lead_time),
            "hold_until": hold_until,
            "driver": lead["driver"],
            "position": lead["position"],
            "drivers": names,
            "kind": what,
            "corner": corner,
            "summary": f"{what}{where}: {', '.join(names)}",
        })

    # The camera can only be in one place: when two major incidents overlap, keep the one further up the order
    shown = None
    for inc in incidents:
        if not inc["major"]:
            continue
        if shown and inc["cut"] < shown["hold_until"]:
            if (inc["position"] or 99) < (shown["position"] or 99):
                shown["major"], shown = False, inc
            else:
                inc["major"] = False
        else:
            shown = inc
    return incidents


def _near(group, f, track_length):
    if f["spot"] is None:
        return True
    for other in group:
        if other["spot"] is None:
            continue
        d = abs(other["spot"] - f["spot"])
        if min(d, track_length - d) <= PILEUP_METRES:
            return True
    return False


def clock(t):
    t = int(round(t))
    return f"{t // 3600:02d}:{t % 3600 // 60:02d}:{t % 60:02d}"


def _timecode_seconds(tc):
    h, m, s = map(int, tc.split(":"))
    return h * 3600 + m * 60 + s


def _place_at(timing, name, t, fallback):
    rows = _snapshot_at(timing, t) or _snapshot_at(timing, t, after=True)
    return rows[name][0] if rows and name in rows else fallback


def add_incident_cuts(sequence, log_path, camera=None, pileup_camera=None):
    """Adds a cut to every major incident to an AI camera plan, then goes back to what the plan was showing.

    camera: the camera for the incident shot (an outside one, e.g. "TV"), or None for a sim whose plan
    has no cameras (AMS2). pileup_camera: the camera for a pile-up instead (e.g. RaceRoom's fixed trackside
    "Static", which holds the whole scene), or None to use `camera`. The controller's own camera rules still
    run afterwards.
    Returns the new sequence and a list of the changes made.
    """
    try:
        incidents = [i for i in find_incidents(log_path) if i["major"]]
    except (OSError, ValueError) as e:
        return sequence, [f"Incident cuts skipped: {e}"]
    timing = read_timing(log_path)
    winner = next((t for t, cat, msg in read_log(log_path) if cat == "FINISH" and "took P1" in msg), None)

    seq = sorted((dict(item) for item in sequence), key=lambda item: _timecode_seconds(item["timecode"]))
    changes = []
    for inc in incidents:
        cut, end = int(round(inc["cut"])), int(round(inc["hold_until"]))
        # Never cut away from the winner taking the flag
        if winner is not None and cut < winner + FINISH_AFTER and end > winner - FINISH_BEFORE:
            changes.append(f"{clock(cut)}: {inc['summary']} -> no cut, the winner is finishing")
            continue
        times = [_timecode_seconds(item["timecode"]) for item in seq]
        before = [item for item, t in zip(seq, times) if t <= cut]
        inside = [item for item, t in zip(seq, times) if cut < t < end]
        after = [item for item, t in zip(seq, times) if t >= end]
        showing = before[-1] if before else None
        if showing and showing.get("driver") == inc["driver"] and not inside:
            continue # The plan is already on that car

        shot = {"timecode": clock(cut), "driver": inc["driver"],
                "position": _place_at(timing, inc["driver"], cut, inc["position"]), "incident": inc["summary"]}
        if camera:
            shot["camera"] = pileup_camera if pileup_camera and len(inc["drivers"]) > 1 else camera
        if before and _timecode_seconds(before[-1]["timecode"]) == cut:
            before.pop()

        # Back to whatever the plan would be showing by now, unless its next shot is about to start anyway:
        # then that shot starts as soon as the incident shot ends (not stay on a stopped car until it)
        resume = (inside or ([showing] if showing else []))[-1:]
        back = []
        next_start = _timecode_seconds(after[0]["timecode"]) if after else None
        early = ""
        if resume and resume[0].get("driver") != inc["driver"]:
            if next_start is None or next_start - end >= MIN_RESUME:
                back = [dict(resume[0], timecode=clock(end),
                             position=_place_at(timing, resume[0].get("driver"), end, resume[0].get("position")))]
                back[0].pop("incident", None)
            elif next_start > end and not after[0].get("incident"):
                after[0] = dict(after[0], timecode=clock(end),
                                position=_place_at(timing, after[0].get("driver"), end, after[0].get("position")))
                early = f", next shot brought forward {next_start - end}s"
        seq = before + [shot] + back + after
        dropped = f", {len(inside)} planned shot(s) replaced" if inside else ""
        changes.append(f"{clock(cut)}-{clock(end)}: cut to {inc['driver']} for {inc['summary']}{dropped}{early}")
    return seq, changes


def _pass_cost(c, passes, planned):
    """How badly a cut at c clashes with passes [(time, "in" | "out" | "both")] on the cars it cuts between.

    A car coming on screen needs OVERTAKE_BEFORE seconds to be settled before its pass: the cost is the time
    short of that, or worse if the cut only comes after the pass. A car going off screen should be watched
    until OVERTAKE_AFTER seconds after its pass: the cost is the time short of that, or worse if the cut
    leaves before the pass. A camera change on one car can go either side of the pass.
    A pass the planned cut (at `planned`) would show is never moved off screen: the plan cut to that car
    before its pass, or stayed on it until after.
    """
    missed = OVERTAKE_BEFORE + OVERTAKE_AFTER
    cost = 0.0
    for t, role in passes:
        if (role == "in" and planned <= t < c) or (role == "out" and c < t <= planned):
            cost += missed
            continue
        if not t - OVERTAKE_BEFORE < c < t + OVERTAKE_AFTER:
            continue
        coming = c - (t - OVERTAKE_BEFORE) if c <= t else OVERTAKE_BEFORE + c - t
        going = t + OVERTAKE_AFTER - c if c >= t else OVERTAKE_AFTER + t - c
        cost += {"in": coming, "out": going}.get(role, min(coming, going))
    return cost


def protect_overtakes(sequence, log_path):
    """Moves the plan's cuts out of the moments around an overtake by or on the car going off or coming on
    screen: from OVERTAKE_BEFORE seconds before the logged pass to OVERTAKE_AFTER seconds after.

    A cut to a car in the move comes earlier, so the camera has settled before it; a cut away from one comes
    later, so the move is seen to the end; a camera change on one car goes whichever way is nearer. A cut
    moves at most MAX_SHIFT seconds and every shot stays at least MIN_SHOT long. Cuts into and out of an
    incident shot stay where they are (timed to the incident), and in the finish phase cuts only come earlier.
    Returns the new sequence and a list of the changes made.
    """
    try:
        events = read_log(log_path)
    except OSError as e:
        return sequence, [f"Overtake check skipped: {e}"]
    timing = read_timing(log_path)
    moves = {}  # name -> [log time of each pass it made or suffered]
    for t, cat, msg in events:
        m = OVERTAKE_RE.match(msg) if cat == "OVERTAKE" else None
        if not m:
            continue
        victims = [v.strip() for v in m.group(2).split(",")]
        if len(victims) > OVERTAKE_MAX_CARS:
            continue
        for name in [m.group(1)] + victims:
            moves.setdefault(name, []).append(t)
    winner = next((t for t, cat, msg in events if cat == "FINISH" and "took P1" in msg), None)
    finish_from = winner - FINISH_PHASE if winner is not None else None

    seq = sorted((dict(item) for item in sequence), key=lambda item: _timecode_seconds(item["timecode"]))
    times = [_timecode_seconds(item["timecode"]) for item in seq]
    changes = []
    for i in range(1, len(seq)):
        item = seq[i]
        if item.get("incident") or seq[i - 1].get("incident"):
            continue
        out_d, in_d = seq[i - 1].get("driver"), item.get("driver")
        if out_d == in_d:
            passes = [(t, "both") for t in moves.get(in_d, [])]
        else:
            passes = [(t, "out") for t in moves.get(out_d, [])] + [(t, "in") for t in moves.get(in_d, [])]
        original = times[i]
        now = _pass_cost(original, passes, original)
        if not now:
            continue
        lo = max(times[i - 1] + MIN_SHOT, original - MAX_SHIFT)
        hi = min(times[i + 1] - MIN_SHOT if i + 1 < len(seq) else float("inf"), original + MAX_SHIFT)
        if finish_from is not None and original >= finish_from:
            hi = original
        # The cut can go just clear of any of the passes: pick the cleanest spot, then the nearest
        spots = {int(t - OVERTAKE_BEFORE) for t, _ in passes} | {int(t + OVERTAKE_AFTER) for t, _ in passes}
        spots = [c for c in spots if lo <= c <= hi]
        best = min(spots, key=lambda c: (_pass_cost(c, passes, original), abs(c - original)), default=None)
        t_near = min((t for t, _ in passes), key=lambda t: abs(t - original))
        who = in_d if any(t == t_near for t in moves.get(in_d, [])) else out_d
        if best is None or _pass_cost(best, passes, original) >= now:
            changes.append(f"{item['timecode']}: cut lands on a pass by or on {who} at {clock(t_near)} -> no room to move it")
            continue
        times[i] = best
        seq[i] = dict(item, timecode=clock(best))
        if "position" in item:
            seq[i]["position"] = _place_at(timing, in_d, best, item["position"])
        clean = "" if not _pass_cost(best, passes, original) else " (as far as it can)"
        changes.append(f"{item['timecode']} -> {clock(best)}: kept clear of the pass by or on {who} at {clock(t_near)}{clean}")
    return seq, changes


def fight_moments(log_path):
    """{driver: [(from, moment, to)]} of every pass and side by side a driver is in, in log seconds."""
    fights = {}
    for t, cat, msg in read_log(log_path):
        if cat == "OVERTAKE":
            m = OVERTAKE_RE.match(msg)
            names = [m.group(1)] + [v.strip() for v in m.group(2).split(",")] if m else []
            if len(names) > OVERTAKE_MAX_CARS + 1:
                continue
            before = FIGHT_BEFORE
        else:
            m = SIDE_BY_SIDE_RE.match(msg) if cat == "BATTLE" else None
            names = list(m.groups()) if m else []
            before = SIDE_BY_SIDE_BEFORE
        for name in names:
            fights.setdefault(name, []).append((t - before, t, t + FIGHT_AFTER))
    return fights


def _shot_ends(seq, log_path):
    """When each shot of a sorted sequence ends (the last one: the end of the log)."""
    times = [_timecode_seconds(item["timecode"]) for item in seq]
    log = read_log(log_path)
    return times[1:] + [max(times[-1], log[-1][0] if log else 0)] if times else []


def show_fights_outside(sequence, log_path, is_inside, outside_camera):
    """Opens an inside shot out to outside_camera for every pass and side by side its driver is in, so the viewers
    see both cars. It goes back inside afterwards when there is time (MIN_INSIDE). Run it before the controller's
    own camera rules. Returns the new sequence and a list of the changes made."""
    try:
        fights = fight_moments(log_path)
        seq = sorted((dict(item) for item in sequence), key=lambda item: _timecode_seconds(item["timecode"]))
        ends = _shot_ends(seq, log_path)
        timing = read_timing(log_path)
    except (OSError, ValueError) as e:
        return sequence, [f"Fight check skipped: {e}"]
    out, changes = [], []
    for item, end in zip(seq, ends):
        start, driver, camera = _timecode_seconds(item["timecode"]), item.get("driver"), item.get("camera")
        windows = []
        if camera and is_inside(camera):
            for lo, t, hi in sorted(fights.get(driver, [])):
                if not start - 2 <= t <= end:
                    continue
                lo, hi = max(start, int(lo)), min(end, int(hi))
                if windows and lo - windows[-1][1] < MIN_INSIDE:
                    windows[-1][1] = max(windows[-1][1], hi)
                else:
                    windows.append([lo, hi])
        if not windows:
            out.append(item)
            continue
        if windows[0][0] - start < MIN_INSIDE:
            windows[0][0] = start
        if end - windows[-1][1] < MIN_INSIDE:
            windows[-1][1] = end
        cursor = start
        for lo, hi in windows:
            if lo > cursor:
                out.append(dict(item, timecode=clock(cursor)))
            out.append(dict(item, timecode=clock(lo), camera=outside_camera))
            changes.append(f"{clock(lo)}-{clock(hi)}: {driver} is in a fight, {camera} -> {outside_camera}")
            cursor = hi
        if cursor < end:
            out.append(dict(item, timecode=clock(cursor)))
    for item in out:
        if "position" in item:
            item["position"] = _place_at(timing, item.get("driver"), _timecode_seconds(item["timecode"]),
                                         item["position"])
    return out, changes


def vary_long_shots(sequence, log_path, is_inside, inside_cameras, outside_camera, opening=0.0):
    """Breaks up shots that stay on one camera too long: an outside shot gets a few seconds inside the car, an
    inside one a few seconds outside. A shot always ends on the camera it began with, so the cut to the next one
    still follows the controller's camera rules (run this after them).

    Never goes inside during a pass, side by side or major incident of the driver, in the first `opening` seconds
    of the race, or from FINISH_PHASE before the winner's flag. Returns the new sequence and the changes made."""
    try:
        fights = fight_moments(log_path)
        crashes = [i for i in find_incidents(log_path) if i["major"]]
        seq = sorted((dict(item) for item in sequence), key=lambda item: _timecode_seconds(item["timecode"]))
        ends = _shot_ends(seq, log_path)
        timing = read_timing(log_path)
        winner = next((t for t, cat, msg in read_log(log_path) if cat == "FINISH" and "took P1" in msg), None)
    except (OSError, ValueError) as e:
        return sequence, [f"Long shot check skipped: {e}"]
    uses = {c: sum(item.get("camera") == c for item in seq) for c in inside_cameras}
    first = _timecode_seconds(seq[0]["timecode"]) if seq else 0
    out, changes = [], []
    for item, end in zip(seq, ends):
        out.append(item)
        start, driver, camera = _timecode_seconds(item["timecode"]), item.get("driver"), item.get("camera")
        if not camera or item.get("incident"):
            continue
        inside = is_inside(camera)
        if not inside and not inside_cameras:
            continue
        longest, piece = (MAX_INSIDE, VARY_INSIDE) if inside else (MAX_OUTSIDE, VARY_OUTSIDE)
        length = VARY_INSIDE
        # Stretches the shot can't go inside in
        blocked = [] if inside else (
            [(lo, hi) for lo, _, hi in fights.get(driver, [])] +
            [(i["cut"], i["hold_until"]) for i in crashes if driver == i["driver"] or driver in i["drivers"]] +
            [(first, first + opening)] + ([(winner - FINISH_PHASE, float("inf"))] if winner is not None else []))
        cursor = start
        while end - cursor > longest:
            # A shot just over the limit is shared out evenly instead of leaving a scrap at the end
            at = int(cursor + min(piece, max(VARY_MIN, (end - cursor - length) / 2)))
            clash = True
            while clash and at + length <= end - VARY_MIN:
                clash = next(((lo, hi) for lo, hi in blocked if lo < at + length and at < hi), None)
                if clash:
                    at = int(min(clash[1], end)) + 1
            if clash or at + length > end - VARY_MIN:
                break
            other = outside_camera if inside else min(uses, key=uses.get)
            uses[other] = uses.get(other, 0) + 1
            for when, cam in ((at, other), (int(at + length), camera)):
                piece_item = dict(item, timecode=clock(when), camera=cam)
                if "position" in item:
                    piece_item["position"] = _place_at(timing, driver, when, item["position"])
                piece_item.pop("keep", None)
                out.append(piece_item)
            changes.append(f"{clock(at)}: {driver} was on {camera} for {end - cursor:.0f}s -> {other} for {length:.0f}s")
            uses.pop(outside_camera, None)
            cursor = int(at + length)
    return out, changes


if __name__ == "__main__":
    for inc in find_incidents(sys.argv[1]):
        pos = f"P{inc['position']}" if inc["position"] else "P?"
        if inc["major"]:
            print(f"MAJOR cut {clock(inc['cut'])} -> {clock(inc['hold_until'])}  follow {inc['driver']} ({pos})  {inc['summary']}")
        else:
            print(f"minor     {clock(inc['start'])}              {inc['driver']} ({pos})  {inc['summary']}")
