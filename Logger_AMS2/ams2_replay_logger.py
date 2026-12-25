"""Race recorder for AMS2 replays whose leaderboard is broken. The normal recorder is ams2_logger.py.

AMS2 sometimes plays a replay without its race data: every car is in position 0, the race state never leaves
"Not Started" and the session clock is empty, so the normal recorder waits for a green flag that never comes
(Gateway, December 2026). The cars themselves are still shared: laps completed, distance round the lap, speed,
place in the world, last lap time and pit mode. This recorder works the missing things out from those:

- Running order: laps completed x track length + distance round the lap. AMS2 holds that distance at 0 until a car
  first crosses the line, so on the grid the order comes from where the cars stand, along the way they face.
- Green flag: the cars pull away from the grid (or, in a rolling start, the first one crosses the line).
- Clock: the time since the green flag, from how far the cars moved at the speed they were doing, so a paused
  or fast-forwarded replay keeps the race's own time.
- Time remaining and finish: from the race length given in BADAI_RACE_LENGTH ("15+1" is 15 minutes plus a lap,
  see racefiles.parse_race_length). Without it the finish is worked out from the cars afterwards (replay_finish.py).

They are written into a private copy of the shared memory, never into the game's, and the normal recorder's own
code then runs on that copy. The race log, timing file and finish are therefore the same as for any other race.
What the game says about the race state is not trusted: at Gateway a "Finished" left over from qualifying made the
normal recorder give every car the chequered flag at the end of lap 1.
"""
import ctypes
import math
import os
import statistics
import time

from ams2_logger import AMS2EventLogger, SharedMemory, STORED_PARTICIPANTS_MAX

import racefiles

SESSION_RACE = 5
GAME_REPLAY = 7
STATE_NOT_STARTED, STATE_RACING, STATE_FINISHED = 1, 2, 3
OUT_OF_RACE_STATES = (4, 5, 6)    # disqualified, retired, DNF
GARAGE_MODES = (4, 5)             # in / leaving the garage: the car was moved there and its distance starts again
FLAG_CHEQUERED = 11

MOVING = 1.5            # m/s; slower is standing on the grid
CLOCK_MIN_SPEED = 8.0   # m/s; slower cars say little about how fast the replay runs
SWAP_MARGIN = 2.0       # metres a car must be ahead to take the place, or side-by-side cars swap on every read
LINE_GLITCH = 3.0       # seconds the lap count and the distance may disagree at the line
JUMP_SECONDS = 5.0      # race time skipped in one read, at over JUMP_RATE times real speed: the replay was moved
JUMP_RATE = 40.0
HISTORY_STEP = 0.5      # seconds between the reads kept to find the time again after a rewind
BEHIND_LINE = 100000.0  # puts every car that has yet to cross the line behind every car that has


class RaceTracker:
    """Works out the running order, the race clock and the green flag. repair(data, wall_now) fills them into a
    copy of the shared memory. It never reads a clock itself, so a recorded replay can be run through it."""

    def __init__(self, is_safety_car, length=None):
        self.is_safety_car = is_safety_car  # (name, car, class) -> bool
        self.length = length or {}          # {"minutes", "extra_laps"} or {"laps"}, {} when not known
        self.reset()

    def reset(self):
        self.started = False
        self.joined_late = False     # the recorder was started after the cars had left the grid
        self.grid = None             # names in grid order, while no car has crossed the line
        self.standing = False        # the cars were seen standing on the grid (never so in a rolling start)
        self.finish_lap = None       # laps completed that win a timed race, known once the time is up
        self.flag_out = False        # the winner has crossed the line
        self.order = []              # names in running order
        self.clock = 0.0             # race seconds since the green flag
        self.clock_high = 0.0        # latest race time seen; lower means the replay was rewound
        self.jumped = False          # the replay skipped forward in this read
        self.heading = None          # the way the grid faces (x, z)
        self.last_wall = None
        self.cars = {}               # name -> the car's previous read
        self.glitch_since = {}       # name -> race time its lap count and distance first disagreed
        self.history_times = []      # race time of each kept read, and ...
        self.history = []            # ... every car's distance then
        self.stale_finished = set()  # cars the game already called finished at the green flag
        self.stale_session = False

    # ------------------------------------------------------------------ reading

    def _read(self, data):
        track_length = data.mTrackLength if data.mTrackLength > 0 else 4000.0
        cars = {}
        for i in range(min(max(data.mNumParticipants, 0), STORED_PARTICIPANTS_MAX)):
            p = data.mParticipantInfo[i]
            name = p.mName.decode("utf-8", errors="ignore")
            if not p.mIsActive or not name:
                continue
            if self.is_safety_car(name, data.mCarNames[i].value.decode("utf-8", errors="ignore"),
                                  data.mCarClassNames[i].value.decode("utf-8", errors="ignore")):
                p.mRacePosition = 0
                continue
            yaw = data.mOrientations[i][1]
            dist = max(0.0, p.mCurrentLapDistance)
            cars[name] = {"i": i, "laps": p.mLapsCompleted, "dist": dist, "raw": p.mLapsCompleted * track_length + dist,
                          "speed": data.mSpeeds[i], "x": p.mWorldPosition[0], "z": p.mWorldPosition[2],
                          "face": (-math.sin(yaw), -math.cos(yaw)), "pit": data.mPitModes[i],
                          "last_lap": data.mLastLapTimes[i]}
        return cars, track_length

    # ------------------------------------------------------------------ the clock

    def _elapsed(self, cars, wall):
        """Race seconds since the previous read: the time the cars needed for the distance they moved."""
        times = []
        for name, c in cars.items():
            prev = self.cars.get(name)
            if prev and c["pit"] not in GARAGE_MODES:
                speed = (c["speed"] + prev["speed"]) / 2
                if speed >= CLOCK_MIN_SPEED:
                    times.append(math.hypot(c["x"] - prev["x"], c["z"] - prev["z"]) / speed)
        if len(times) < 2:
            return wall  # hardly a car moving: normal speed is all there is to go by
        moved = statistics.median(times)
        if 0.85 * wall < moved < 1.15 * wall:
            return wall  # normal speed, where the computer's clock is the more exact one
        return moved

    def _skipped(self, cars, track_length, wall):
        """Race seconds the replay was moved by since the previous read, 0 when it just played on."""
        steps = [(c["raw"] - self.cars[n]["raw"], c, self.cars[n]) for n, c in cars.items()
                 if n in self.cars and c["pit"] not in GARAGE_MODES and self.cars[n]["pit"] not in GARAGE_MODES]
        if len(steps) < 2:
            return 0.0
        seconds = statistics.median(
            step / (track_length / c["last_lap"] if c["last_lap"] > 10.0 else max(c["speed"], prev["speed"], 20.0))
            for step, c, prev in steps)
        if seconds < -1.0 or (seconds > JUMP_SECONDS and seconds > JUMP_RATE * wall):
            return seconds
        return 0.0

    def _time_seen(self, cars):
        """When the cars were last where they are now, for a replay that was rewound."""
        times = []
        for name, c in cars.items():
            if c["pit"] in GARAGE_MODES or c["raw"] <= 0:
                continue
            for k in range(len(self.history) - 1, 0, -1):
                before, after = self.history[k - 1].get(name), self.history[k].get(name)
                if before is not None and after is not None and before <= c["raw"] <= after and after > before:
                    share = (c["raw"] - before) / (after - before)
                    times.append(self.history_times[k - 1] + share * (self.history_times[k] - self.history_times[k - 1]))
                    break
        return statistics.median(times) if times else 0.0

    # ------------------------------------------------------------------ distance and order

    def _set_distances(self, cars, track_length, moved):
        """Each car's race distance ("total"), with the slips in the game's data taken out."""
        for name, c in cars.items():
            prev = self.cars.get(name)
            total = c["raw"]
            if prev and not moved:
                if c["pit"] in GARAGE_MODES:
                    total = max(prev["total"], total)  # sent to the garage: it keeps the distance it raced
                elif prev["pit"] not in GARAGE_MODES and abs(total - prev["total"]) > track_length / 2:
                    # The lap count and the distance turn over in different reads: a car a lap out for a moment
                    since = self.glitch_since.setdefault(name, self.clock)
                    whole_lap = track_length if total < prev["total"] else -track_length
                    if self.clock - since <= LINE_GLITCH and abs(total + whole_lap - prev["total"]) < track_length / 4:
                        total += whole_lap
                else:
                    self.glitch_since.pop(name, None)
            c["total"] = total

    def _rank(self, cars, moved):
        """Updates the running order. A car only takes a place once it is clearly ahead."""
        for c in cars.values():
            c["key"] = c["total"]
            if c["total"] <= 0 and self.heading:
                c["key"] = c["x"] * self.heading[0] + c["z"] * self.heading[1] - BEHIND_LINE
        if moved or not self.order:
            self.order = sorted(cars, key=lambda n: -cars[n]["key"])
            return
        order = [n for n in self.order if n in cars]
        order += sorted((n for n in cars if n not in self.order), key=lambda n: -cars[n]["key"])
        for i in range(1, len(order)):
            k = i
            while k > 0 and cars[order[k]]["key"] > cars[order[k - 1]]["key"] + SWAP_MARGIN:
                order[k - 1], order[k] = order[k], order[k - 1]
                k -= 1
        self.order = order

    def _watch_grid(self, cars, data):
        """Before the green flag: notes the grid order, and spots the start."""
        behind_line = all(c["raw"] <= 0 for c in cars.values())
        moving = sum(c["speed"] > MOVING for c in cars.values())
        if behind_line:
            if self.grid is None or moving == 0:
                fx, fz = sum(c["face"][0] for c in cars.values()), sum(c["face"][1] for c in cars.values())
                size = math.hypot(fx, fz)
                if size > 0:
                    self.heading = (fx / size, fz / size)
            for c in cars.values():
                c["total"] = 0.0
            if moving == 0 or self.grid is None or not self.standing:
                self.order = []
                self._rank(cars, True)
                self.grid = list(self.order)
                self.standing = moving == 0
            go = self.standing and moving >= min(2, len(cars))
        else:
            go = moving > 0
            self.joined_late = self.grid is None
        if not go:
            return
        self.started = True
        self.clock = self.clock_high = 0.0
        self.stale_session = data.mRaceState == STATE_FINISHED
        self.stale_finished = {n for n, c in cars.items() if data.mRaceStates[c["i"]] == STATE_FINISHED}
        self._set_distances(cars, 1.0, True)
        if self.joined_late:
            self._rank(cars, True)
        else:
            self.order = [n for n in self.grid if n in cars]  # the first standings are the grid itself

    def _watch_finish(self, cars, track_length):
        """A timed race ends when the leader completes the lap it was on when the time ran out, plus the extra laps."""
        if not self.length.get("minutes") or self.clock < self.length["minutes"] * 60:
            return
        lead_laps = max(int(c["total"] // track_length) for c in cars.values())
        if self.finish_lap is None:
            self.finish_lap = lead_laps + 1 + self.length.get("extra_laps", 0)
        self.flag_out = lead_laps >= self.finish_lap

    # ------------------------------------------------------------------ one read

    def repair(self, data, wall_now):
        """Fills the order, clock and race state into data. Returns False when there is nothing to record in
        this read: no cars, or a rewound replay showing what was already recorded."""
        self.jumped = False
        if data.mSessionState != SESSION_RACE:
            if self.started or self.grid:
                self.reset()
            return True
        cars, track_length = self._read(data)
        if not cars:
            return False
        wall = max(0.0, wall_now - self.last_wall) if self.last_wall is not None else 0.0
        self.last_wall = wall_now

        if self.started and self.clock > 5.0 and all(c["raw"] <= 0 and c["speed"] < MOVING for c in cars.values()):
            self.reset()  # back on the grid: the replay was started again, and is recorded afresh
            self.last_wall = wall_now
        if not self.started:
            self._watch_grid(cars, data)
        else:
            skipped = self._skipped(cars, track_length, wall)
            if skipped < 0:
                self.clock = min(self.clock, self._time_seen(cars))
            elif skipped > 0:
                self.clock += skipped
                self.jumped = self.clock > self.clock_high
            else:
                self.clock += self._elapsed(cars, wall)
            self._set_distances(cars, track_length, bool(skipped))
            self._rank(cars, bool(skipped))
            self._watch_finish(cars, track_length)

        seen_before = self.clock < self.clock_high - 0.01
        self.clock_high = max(self.clock_high, self.clock)
        if self.started and not seen_before and (not self.history_times
                                                 or self.clock - self.history_times[-1] >= HISTORY_STEP):
            self.history_times.append(self.clock)
            self.history.append({n: c["raw"] for n, c in cars.items()})
        self._write(data, cars, track_length)
        self.cars = cars
        return not seen_before

    def _write(self, data, cars, track_length):
        data.mGameState = GAME_REPLAY  # the recorder then takes mCurrentTime as the race clock
        data.mCurrentTime = self.clock
        if self.length.get("laps"):
            data.mLapsInEvent = self.length["laps"]
        elif self.length.get("minutes"):
            remaining = self.length["minutes"] * 60 - self.clock
            data.mEventTimeRemaining = remaining if remaining > 0 else -1.0  # as the game does when it runs out
            data.mSessionDuration = self.length["minutes"] * 60
            data.mSessionAdditionalLaps = self.length.get("extra_laps", 0)
        if not self.started:
            data.mRaceState = STATE_NOT_STARTED
        elif data.mRaceState != STATE_FINISHED or self.stale_session:
            self.stale_session = self.stale_session and data.mRaceState == STATE_FINISHED
            data.mRaceState = STATE_RACING
        if data.mHighestFlagColour == FLAG_CHEQUERED and (not self.started or self.clock < 30.0):
            data.mHighestFlagColour = 0
        for name, c in cars.items():
            i, p = c["i"], data.mParticipantInfo[c["i"]]
            p.mRacePosition = self.order.index(name) + 1 if self.order else 0
            state = data.mRaceStates[i]
            if not self.started:
                data.mRaceStates[i] = STATE_NOT_STARTED
            elif state == STATE_FINISHED and name not in self.stale_finished:
                pass
            elif state not in OUT_OF_RACE_STATES:
                if state != STATE_FINISHED:
                    self.stale_finished.discard(name)
                data.mRaceStates[i] = STATE_RACING
            if self.started and abs(c["total"] - c["raw"]) > 0.01:
                p.mLapsCompleted = int(c["total"] // track_length)
                p.mCurrentLapDistance = c["total"] % track_length
                p.mCurrentLap = p.mLapsCompleted + 1


class AMS2ReplayLogger(AMS2EventLogger):
    """The normal recorder, reading a repaired copy of the shared memory."""

    def __init__(self):
        super().__init__()
        self.game = None  # the game's shared memory; self.data is the repaired copy
        self.length = racefiles.parse_race_length(os.environ.get("BADAI_RACE_LENGTH", "")) or {}
        self.tracker = RaceTracker(self.is_safety_car, self.length)
        self.rewound = False
        self.wall = time.perf_counter

    def connect(self):
        if not super().connect():
            return False
        self.game, self.data = self.data, SharedMemory()
        print("Replay recorder: positions, gaps and the clock are worked out from where the cars are on track.\n"
              "Start the replay from the beginning with this running, so the starting grid is recorded.", flush=True)
        return True

    def read_game(self):
        """Copies the game's memory. The game counts mSequenceNumber up before and after it writes (odd means
        it is writing), so a copy taken halfway is taken again."""
        for _ in range(20):
            before = self.game.mSequenceNumber
            ctypes.memmove(ctypes.addressof(self.data), ctypes.addressof(self.game), ctypes.sizeof(SharedMemory))
            if before % 2 == 0 and self.game.mSequenceNumber == before:
                return
            time.sleep(0.001)

    def update(self):
        self.read_game()
        was_started = self.tracker.started
        record = self.tracker.repair(self.data, self.wall())
        if self.tracker.started and not was_started and self.tracker.joined_late:
            print("The cars had already left the grid, so this race has no starting grid and its clock starts now. "
                  "For the whole race, start the replay again from the beginning.", flush=True)
        if self.tracker.jumped:
            print("The replay skipped forward: what happened in between is not in the log.", flush=True)
            # Places that changed meanwhile are not overtakes, and laps not line crossings
            for seen in (self.last_positions, self.last_laps_completed, self.last_laps, self.distance_history):
                seen.clear()
        rewound = self.tracker.started and self.tracker.clock < self.tracker.clock_high - 0.01
        if rewound != self.rewound:
            self.rewound = rewound
            print("The replay was rewound: nothing is logged until it is back where it was." if rewound
                  else "Back where the replay was rewound: logging again.", flush=True)
        if record:
            if self.tracker.flag_out:
                self.checkered_flag_shown = True
            super().update()

    def begin_race(self):
        super().begin_race()
        # A replay started again must not be compared with where its previous run left off
        for seen in (self.last_positions, self.last_laps_completed, self.last_laps, self.last_overtake_time,
                     self.battles, self.accidents, self.participant_pit_modes, self.participant_race_states):
            seen.clear()

    def write_replay_finish(self):
        if self.tracker.clock_high < self.length.get("minutes", 0) * 60:
            print("No race end written: the recording stopped before the race time was up.", flush=True)
            return
        super().write_replay_finish()

    def log_starting_grid(self, sim_time=None):
        if self.tracker.joined_late:
            self.grid_order = []
            self.log_periodic_leaderboard()  # the order when it was joined is not the grid
        else:
            super().log_starting_grid(sim_time)


if __name__ == "__main__":
    AMS2ReplayLogger().run()
