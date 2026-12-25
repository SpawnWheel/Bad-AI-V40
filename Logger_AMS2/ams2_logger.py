import ctypes
import mmap
import time
import os
import datetime
import sys
import json
import threading

from leaderboard_recorder_ams2 import AMS2LeaderboardRecorder

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import racefiles  # noqa: E402
import replay_finish  # noqa: E402
from battle_vision import START_BATTLE_DELAY, START_REPORT_AT, BattleVision, start_report  # noqa: E402

def sanitize_filename(name):
    name = name.replace(":", "_").replace("/", "_").replace("\\", "_").replace(" ", "_")
    return "".join(c for c in name if c.isalnum() or c in ("_", "-"))

# Constants
STRING_LENGTH_MAX = 64
STORED_PARTICIPANTS_MAX = 64
TYRE_MAX = 4
VEC_MAX = 3
TYRE_COMPOUND_NAME_LENGTH_MAX = 40
SHARED_MEMORY_NAME = "$pcars2$"
GRID_WAIT = 30.0 # Seconds after the green flag to wait for AMS2's race positions before giving up on the grid

# Enums
GAME_STATES = {
    0: "Exited",
    1: "Front End",
    2: "Playing",
    3: "Paused",
    4: "In Menu (Time Ticking)",
    5: "Restarting",
    6: "Replay",
    7: "Front End Replay"
}

SESSION_STATES = {
    0: "Invalid",
    1: "Practice",
    2: "Test",
    3: "Qualify",
    4: "Formation Lap",
    5: "Race",
    6: "Time Attack"
}

RACE_STATES = {
    0: "Invalid",
    1: "Not Started",
    2: "Racing",
    3: "Finished",
    4: "Disqualified",
    5: "Retired",
    6: "DNF"
}

FLAG_COLOURS = {
    0: "None",
    1: "Green",
    2: "Blue",
    3: "White (Slow Car)",
    4: "White (Final Lap)",
    5: "Red",
    6: "Yellow",
    7: "Double Yellow",
    8: "Black and White",
    9: "Black Orange Circle",
    10: "Black",
    11: "Chequered"
}

PIT_MODES = {
    0: "None",
    1: "Driving into Pits",
    2: "In Pit",
    3: "Driving out of Pits",
    4: "In Garage",
    5: "Driving out of Garage"
}

YELLOW_FLAG_STATES = {
    -1: "Invalid",
    0: "None",
    1: "Pending",
    2: "Pits Closed",
    3: "Pit Lead Lap",
    4: "Pits Open",
    5: "Pits Open",
    6: "Last Lap",
    7: "Resume",
    8: "Race Halt"
}

PIT_SCHEDULE_PENALTIES = {
    5: "Drive-Through",
    6: "Stop-Go",
    7: "Drive-Through (Pit Spot Occupied)"
}

class ParticipantInfo(ctypes.Structure):
    _pack_ = 4
    _fields_ = [
        ("mIsActive", ctypes.c_bool),
        ("mName", ctypes.c_char * STRING_LENGTH_MAX),
        ("mWorldPosition", ctypes.c_float * VEC_MAX),
        ("mCurrentLapDistance", ctypes.c_float),
        ("mRacePosition", ctypes.c_uint),
        ("mLapsCompleted", ctypes.c_uint),
        ("mCurrentLap", ctypes.c_uint),
        ("mCurrentSector", ctypes.c_int),
    ]

class SharedMemory(ctypes.Structure):
    _pack_ = 4
    _fields_ = [
        ("mVersion", ctypes.c_uint),
        ("mBuildVersionNumber", ctypes.c_uint),
        ("mGameState", ctypes.c_uint),
        ("mSessionState", ctypes.c_uint),
        ("mRaceState", ctypes.c_uint),
        ("mViewedParticipantIndex", ctypes.c_int),
        ("mNumParticipants", ctypes.c_int),
        ("mParticipantInfo", ParticipantInfo * STORED_PARTICIPANTS_MAX),
        ("mUnfilteredThrottle", ctypes.c_float),
        ("mUnfilteredBrake", ctypes.c_float),
        ("mUnfilteredSteering", ctypes.c_float),
        ("mUnfilteredClutch", ctypes.c_float),
        ("mCarName", ctypes.c_char * STRING_LENGTH_MAX),
        ("mCarClassName", ctypes.c_char * STRING_LENGTH_MAX),
        ("mLapsInEvent", ctypes.c_uint),
        ("mTrackLocation", ctypes.c_char * STRING_LENGTH_MAX),
        ("mTrackVariation", ctypes.c_char * STRING_LENGTH_MAX),
        ("mTrackLength", ctypes.c_float),
        ("mNumSectors", ctypes.c_int),
        ("mLapInvalidated", ctypes.c_bool),
        ("mBestLapTime", ctypes.c_float),
        ("mLastLapTime", ctypes.c_float),
        ("mCurrentTime", ctypes.c_float),
        ("mSplitTimeAhead", ctypes.c_float),
        ("mSplitTimeBehind", ctypes.c_float),
        ("mSplitTime", ctypes.c_float),
        ("mEventTimeRemaining", ctypes.c_float),
        ("mPersonalFastestLapTime", ctypes.c_float),
        ("mWorldFastestLapTime", ctypes.c_float),
        ("mCurrentSector1Time", ctypes.c_float),
        ("mCurrentSector2Time", ctypes.c_float),
        ("mCurrentSector3Time", ctypes.c_float),
        ("mFastestSector1Time", ctypes.c_float),
        ("mFastestSector2Time", ctypes.c_float),
        ("mFastestSector3Time", ctypes.c_float),
        ("mPersonalFastestSector1Time", ctypes.c_float),
        ("mPersonalFastestSector2Time", ctypes.c_float),
        ("mPersonalFastestSector3Time", ctypes.c_float),
        ("mWorldFastestSector1Time", ctypes.c_float),
        ("mWorldFastestSector2Time", ctypes.c_float),
        ("mWorldFastestSector3Time", ctypes.c_float),
        ("mHighestFlagColour", ctypes.c_uint),
        ("mHighestFlagReason", ctypes.c_uint),
        ("mPitMode", ctypes.c_uint),
        ("mPitSchedule", ctypes.c_uint),
        ("mCarFlags", ctypes.c_uint),
        ("mOilTempCelsius", ctypes.c_float),
        ("mOilPressureKPa", ctypes.c_float),
        ("mWaterTempCelsius", ctypes.c_float),
        ("mWaterPressureKPa", ctypes.c_float),
        ("mFuelPressureKPa", ctypes.c_float),
        ("mFuelLevel", ctypes.c_float),
        ("mFuelCapacity", ctypes.c_float),
        ("mSpeed", ctypes.c_float),
        ("mRpm", ctypes.c_float),
        ("mMaxRPM", ctypes.c_float),
        ("mBrake", ctypes.c_float),
        ("mThrottle", ctypes.c_float),
        ("mClutch", ctypes.c_float),
        ("mSteering", ctypes.c_float),
        ("mGear", ctypes.c_int),
        ("mNumGears", ctypes.c_int),
        ("mOdometerKM", ctypes.c_float),
        ("mAntiLockActive", ctypes.c_bool),
        ("mLastOpponentCollisionIndex", ctypes.c_int),
        ("mLastOpponentCollisionMagnitude", ctypes.c_float),
        ("mBoostActive", ctypes.c_bool),
        ("mBoostAmount", ctypes.c_float),
        ("mOrientation", ctypes.c_float * VEC_MAX),
        ("mLocalVelocity", ctypes.c_float * VEC_MAX),
        ("mWorldVelocity", ctypes.c_float * VEC_MAX),
        ("mAngularVelocity", ctypes.c_float * VEC_MAX),
        ("mLocalAcceleration", ctypes.c_float * VEC_MAX),
        ("mWorldAcceleration", ctypes.c_float * VEC_MAX),
        ("mExtentsCentre", ctypes.c_float * VEC_MAX),
        ("mTyreFlags", ctypes.c_uint * TYRE_MAX),
        ("mTerrain", ctypes.c_uint * TYRE_MAX),
        ("mTyreY", ctypes.c_float * TYRE_MAX),
        ("mTyreRPS", ctypes.c_float * TYRE_MAX),
        ("mTyreSlipSpeed", ctypes.c_float * TYRE_MAX),
        ("mTyreTemp", ctypes.c_float * TYRE_MAX),
        ("mTyreGrip", ctypes.c_float * TYRE_MAX),
        ("mTyreHeightAboveGround", ctypes.c_float * TYRE_MAX),
        ("mTyreLateralStiffness", ctypes.c_float * TYRE_MAX),
        ("mTyreWear", ctypes.c_float * TYRE_MAX),
        ("mBrakeDamage", ctypes.c_float * TYRE_MAX),
        ("mSuspensionDamage", ctypes.c_float * TYRE_MAX),
        ("mBrakeTempCelsius", ctypes.c_float * TYRE_MAX),
        ("mTyreTreadTemp", ctypes.c_float * TYRE_MAX),
        ("mTyreLayerTemp", ctypes.c_float * TYRE_MAX),
        ("mTyreCarcassTemp", ctypes.c_float * TYRE_MAX),
        ("mTyreRimTemp", ctypes.c_float * TYRE_MAX),
        ("mTyreInternalAirTemp", ctypes.c_float * TYRE_MAX),
        ("mCrashState", ctypes.c_uint),
        ("mAeroDamage", ctypes.c_float),
        ("mEngineDamage", ctypes.c_float),
        ("mAmbientTemperature", ctypes.c_float),
        ("mTrackTemperature", ctypes.c_float),
        ("mRainDensity", ctypes.c_float),
        ("mWindSpeed", ctypes.c_float),
        ("mWindDirectionX", ctypes.c_float),
        ("mWindDirectionY", ctypes.c_float),
        ("mCloudBrightness", ctypes.c_float),
        ("mSequenceNumber", ctypes.c_uint),
        ("mWheelLocalPositionY", ctypes.c_float * TYRE_MAX),
        ("mSuspensionTravel", ctypes.c_float * TYRE_MAX),
        ("mSuspensionVelocity", ctypes.c_float * TYRE_MAX),
        ("mAirPressure", ctypes.c_float * TYRE_MAX),
        ("mEngineSpeed", ctypes.c_float),
        ("mEngineTorque", ctypes.c_float),
        ("mWings", ctypes.c_float * 2),
        ("mHandBrake", ctypes.c_float),
        ("mCurrentSector1Times", ctypes.c_float * STORED_PARTICIPANTS_MAX),
        ("mCurrentSector2Times", ctypes.c_float * STORED_PARTICIPANTS_MAX),
        ("mCurrentSector3Times", ctypes.c_float * STORED_PARTICIPANTS_MAX),
        ("mFastestSector1Times", ctypes.c_float * STORED_PARTICIPANTS_MAX),
        ("mFastestSector2Times", ctypes.c_float * STORED_PARTICIPANTS_MAX),
        ("mFastestSector3Times", ctypes.c_float * STORED_PARTICIPANTS_MAX),
        ("mFastestLapTimes", ctypes.c_float * STORED_PARTICIPANTS_MAX),
        ("mLastLapTimes", ctypes.c_float * STORED_PARTICIPANTS_MAX),
        ("mLapsInvalidated_PC2", ctypes.c_bool * STORED_PARTICIPANTS_MAX),
        ("mRaceStates", ctypes.c_uint * STORED_PARTICIPANTS_MAX),
        ("mPitModes", ctypes.c_uint * STORED_PARTICIPANTS_MAX),
        ("mOrientations", (ctypes.c_float * VEC_MAX) * STORED_PARTICIPANTS_MAX),
        ("mSpeeds", ctypes.c_float * STORED_PARTICIPANTS_MAX),
        ("mCarNames", (ctypes.c_char * STRING_LENGTH_MAX) * STORED_PARTICIPANTS_MAX),
        ("mCarClassNames", (ctypes.c_char * STRING_LENGTH_MAX) * STORED_PARTICIPANTS_MAX),
        ("mEnforcedPitStopLap", ctypes.c_int),
        ("mTranslatedTrackLocation", ctypes.c_char * STRING_LENGTH_MAX),
        ("mTranslatedTrackVariation", ctypes.c_char * STRING_LENGTH_MAX),
        ("mBrakeBias", ctypes.c_float),
        ("mTurboBoostPressure", ctypes.c_float),
        ("mTyreCompound", (ctypes.c_char * TYRE_COMPOUND_NAME_LENGTH_MAX) * TYRE_MAX),
        ("mPitSchedules", ctypes.c_uint * STORED_PARTICIPANTS_MAX),
        ("mHighestFlagColours", ctypes.c_uint * STORED_PARTICIPANTS_MAX),
        ("mHighestFlagReasons", ctypes.c_uint * STORED_PARTICIPANTS_MAX),
        ("mNationalities", ctypes.c_uint * STORED_PARTICIPANTS_MAX),
        ("mSnowDensity", ctypes.c_float),
        # AMS2 Additions (v10+)
        ("mSessionDuration", ctypes.c_float),
        ("mSessionAdditionalLaps", ctypes.c_int),
        ("mTyreTempLeft", ctypes.c_float * TYRE_MAX),
        ("mTyreTempCenter", ctypes.c_float * TYRE_MAX),
        ("mTyreTempRight", ctypes.c_float * TYRE_MAX),
        ("mDrsState", ctypes.c_uint),
        ("mRideHeight", ctypes.c_float * TYRE_MAX),
        ("mJoyPad0", ctypes.c_uint),
        ("mDPad", ctypes.c_uint),
        ("mAntiLockSetting", ctypes.c_int),
        ("mTractionControlSetting", ctypes.c_int),
        ("mErsDeploymentMode", ctypes.c_int),
        ("mErsAutoModeEnabled", ctypes.c_bool),
        ("mClutchTemp", ctypes.c_float),
        ("mClutchWear", ctypes.c_float),
        ("mClutchOverheated", ctypes.c_bool),
        ("mClutchSlipping", ctypes.c_bool),
        ("mYellowFlagState", ctypes.c_int),
    ]

# Windows Virtual Key Code for F12
VK_F12 = 0x7B

# Fastest lap events are only announced once the leader has completed this many laps; the opening
# lap (standing start, traffic, cold tyres) never counts towards the fastest lap
FASTEST_LAP_MIN_RACE_LAPS = 2

# The game is read every POLL_INTERVAL seconds at normal speed. A fast-forwarded replay runs the
# sim clock faster, so the logger reads that much more often to keep the same detail per sim second.
POLL_INTERVAL = 0.5
MAX_PLAYBACK_SPEED = 20.0  # caps the rate when a replay jumps to another point in the race


def time_past_line(dist, speed, track_length):
    """Seconds since a car that has just started a lap crossed the line, from how far into the lap it is.
    The game is only read every half second, and two cars that close cross between the same two reads."""
    if dist < 0 or dist > track_length / 2:  # lap count turned over before the distance did
        return 0.0
    return dist / max(speed, 1.0)


def finish_places(finishers, finish_laps, running_laps):
    """[(name, place)] for the cars that took the flag in one read of the game.

    The game's own position can't be trusted at that moment: once the winner has the flag AMS2's
    positions wobble, and at Oulton Park it had Neworder P3 and Jaavib P4 although Jaavib crossed 0.2 s
    ahead. Two cars that close also cross between the same two reads. So the place is worked out here:
    a car is behind everyone who finished with at least as many laps (they crossed earlier), and behind
    every car still racing that has already completed as many laps (it will finish a lap further on).
    Cars that crossed in the same read go in the order they crossed, from how far past the line each
    one is.

    finishers: [{"name", "laps", "dist", "speed", "track_length"}]
    finish_laps: {name: laps} of the cars that already took the flag (updated here)
    running_laps: {name: laps completed} of the cars still racing (not finished, not retired)
    """
    def since_line(f):
        return time_past_line(f["dist"], f["speed"], f["track_length"])

    out = []
    for f in sorted(finishers, key=lambda f: (-f["laps"], -since_line(f))):
        ahead = sum(1 for laps in finish_laps.values() if laps >= f["laps"])
        ahead += sum(1 for laps in running_laps.values() if laps >= f["laps"])
        finish_laps[f["name"]] = f["laps"]
        out.append((f["name"], ahead + 1))
    return out


class AMS2EventLogger:
    def __init__(self):
        self.shm = None
        self.data = None
        self.recording = None # The race being logged (practice and qualifying are not recorded)
        self.quali = None # Best laps while in qualifying, for the starting grid of the race that follows
        self.track_header = [] # (category, message) describing the loaded track, repeated at the top of each race log
        self.recorder = None # Live timing for the timing tower graphic (the log only has 4-minute standings)
        self.stop_event = threading.Event()
        self.last_leaderboard_time = None # Track periodic leaderboard updates (sim time)
        self.last_session_state = None
        self.last_race_state = None
        self.last_pit_mode = None
        self.last_flag_colour = None
        self.last_positions = {} # name -> pos
        self.last_lap_distances = {} # name -> distance
        self.last_laps_completed = {} # name -> laps
        self.last_laps = {} # name -> mCurrentLap
        self.participant_cars = {} # name -> car_name
        self.participant_classes = {} # name -> class_name
        self.participant_pit_modes = {} # name -> pit_mode
        self.participant_race_states = {} # name -> race_state
        self.finished_participants = set() # set of names who have finished or retired
        self.assumed_retired_participants = set() # set of names assumed retired due to no movement
        self.last_overtake_time = {} # name -> sim_time of last overtake
        self.accidents = {} # name -> sim_time when accident started
        self.last_movement_time = {} # name -> sim_time of last movement
        self.battles = {} # (name1, name2) -> {"type": str, "time": float (sim_time), "count": int}
        self.vision = BattleVision()  # what each close pair is doing, for the battle lines
        self.green_flag_time = None
        self.start_reported = False
        self.grid_order = []
        self.checkered_flag_shown = False
        self.starting_grid_pending = False
        self.starting_grid_pending_sim_time = None # Sim time when grid became pending
        self.green_flag_fired = False
        self.green_flag_logged = False
        self.manual_timer_expired = False # Set True when F12 is pressed
        self.f12_was_pressed = False # Tracks the previous state of the F12 key
        # A replay never flags the finish, so it is worked out when the recording ends (replay_finish.py)
        self.line_crossings = {} # name -> [(sim_time, laps completed, position, total distance)], one per lap
        self.last_progress = {} # name -> total distance when last seen
        self.race_clock_high = 0.0 # Latest sim time seen this race
        self.lead_laps = 0 # Most laps any car has completed
        self.safety_car_laps = set() # Lap counts the leader completed behind the safety car
        self.finish_lines_logged = 0 # [FINISH] lines written this race
        self.finish_laps = {} # name -> laps completed when the car took the flag
        self.replay_ticks = 0 # Reads of this race taken from a replay ...
        self.live_ticks = 0 # ... and from a live race
        self.signals_key = None # What the game last said about the session (see note_signals)
        self.signals_written = 0
        self.safety_car_active = False # Whether we are currently under safety car
        self.sc_vehicle_on_track = False # Whether the SC vehicle is on track (not in pits)
        self.participant_pit_schedules = {} # name -> pit_schedule (for penalty detection)
        self.distance_history = {} # name -> list of (sim_time, total_distance)
        self.fastest_lap = None # {"name", "time", "lap"} - best valid lap of the race so far
        self.fastest_lap_announced = False # True once the race has reached FASTEST_LAP_MIN_RACE_LAPS
        self.opening_lap_best = {} # name -> best lap AMS2 reported after the opening lap (never counts)
        self.last_track_key = ""
        self.current_track_corners = []
        self.corner_names_dir = self._find_corner_names_dir()
        self.last_clock_sample = None # (wall time, sim time) at the previous read, to measure replay speed
        self.session_clock = 0.0 # Live session time, summed from the lap timer (live mCurrentTime restarts every lap)
        self.clock_sample = None # (mCurrentTime, viewed participant, wall time) at the previous update

    def _find_corner_names_dir(self):
        """Locate the Corner Names folder."""
        base_dir = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        target = os.path.join(base_dir, "Corner Names")
        if os.path.exists(target):
            return target
        if os.path.exists("Corner Names"):
            return os.path.abspath("Corner Names")
        return target

    def load_track_corners(self, track_location, track_variation=""):
        """Load corner definitions for the active track from Corner Names/."""
        self.current_track_corners = []
        if not track_location or not os.path.exists(self.corner_names_dir):
            return

        loc_clean = sanitize_filename(track_location).lower()
        var_clean = sanitize_filename(track_variation).lower() if track_variation else ""

        # Candidates to look for
        matched_file = None
        exact_stem = f"{sanitize_filename(track_location)}_{sanitize_filename(track_variation)}".strip("_")
        loc_candidate = f"{sanitize_filename(track_location)}.json"

        exact_path = os.path.join(self.corner_names_dir, exact_stem + ".json")
        # From September to November 2026 the Corner Mapper named its files with .json twice
        old_exact_path = os.path.join(self.corner_names_dir, exact_stem + ".json.json")
        loc_path = os.path.join(self.corner_names_dir, loc_candidate)

        if os.path.exists(exact_path):
            matched_file = exact_path
        elif os.path.exists(old_exact_path):
            matched_file = old_exact_path
        elif os.path.exists(loc_path):
            matched_file = loc_path
        else:
            # Substring / fuzzy match across files in Corner Names
            for f in os.listdir(self.corner_names_dir):
                if f.endswith(".json") and f not in ("trackLandmarksData.json", "raceroomTrackLandmarksData.json"):
                    f_lower = f.lower()
                    if loc_clean and loc_clean in f_lower:
                        if var_clean and var_clean in f_lower:
                            matched_file = os.path.join(self.corner_names_dir, f)
                            break
                        elif not matched_file:
                            matched_file = os.path.join(self.corner_names_dir, f)

        if matched_file and os.path.exists(matched_file):
            try:
                with open(matched_file, "r", encoding="utf-8") as f:
                    data = json.load(f)
                self.current_track_corners = data.get("corners", [])
                filename = os.path.basename(matched_file)
                self.log("SYSTEM", f"Loaded {len(self.current_track_corners)} corner landmarks for {track_location} ({filename})")
            except Exception as e:
                self.log("SYSTEM", f"Error reading corner file {matched_file}: {e}")
        else:
            self.log("SYSTEM", f"Notice: No corner landmark file found for '{track_location}' in Corner Names/.")

    def get_corner_at_distance(self, distance):
        """Lookup which corner contains the given lap distance (meters)."""
        if not self.current_track_corners or distance is None:
            return None
        for c in self.current_track_corners:
            start = c.get("start", 0.0)
            end = c.get("end", 0.0)
            name = c.get("name", "")
            if start <= end:
                if start <= distance <= end:
                    return name
            else: # Wrap around start/finish line
                if distance >= start or distance <= end:
                    return name
        return None

    def connect(self):
        try:
            shm_size = ctypes.sizeof(SharedMemory)
            self.shm = mmap.mmap(-1, shm_size, SHARED_MEMORY_NAME)
            self.data = SharedMemory.from_buffer(self.shm)
            print(f"Connected to AMS2 Shared Memory ({shm_size} bytes)")
            print(f"Shared Memory Version: {self.data.mVersion}, Build: {self.data.mBuildVersionNumber}")
            return True
        except Exception as e:
            print(f"Could not connect to AMS2: {e}")
            return False

    def track_name(self):
        return f"{self.decode(self.data.mTrackLocation)} - {self.decode(self.data.mTrackVariation)}".strip(" -") or "AMS2"

    def begin_quali(self):
        """A qualifying session started: keep every driver's best lap (racefiles.QualifyingWatch)."""
        self.end_quali()
        self.quali = racefiles.QualifyingWatch("AMS2", self.track_name())

    def end_quali(self):
        if self.quali:
            self.quali.close()
            self.quali = None

    def note_quali_laps(self):
        d = self.data
        laps = []
        for i in range(min(d.mNumParticipants, STORED_PARTICIPANTS_MAX)):
            p = d.mParticipantInfo[i]
            if not p.mIsActive:
                continue
            name = self.decode(p.mName)
            if name and not self.is_safety_car(name, self.decode(d.mCarNames[i]), self.decode(d.mCarClassNames[i])):
                laps.append((name, d.mFastestLapTimes[i]))
        self.quali.update(laps)

    def begin_race(self):
        """A race session started: record it into its own race folder."""
        self.end_race()
        self.recording = racefiles.RaceRecording("AMS2", self.track_name())
        for category, message in self.track_header:
            self.recording.write(f"{datetime.timedelta(seconds=0)} - [{category}] {message}", 0)
        try:
            self.recorder = AMS2LeaderboardRecorder(self.recording.log_path, self)
        except OSError as e:
            print(f"Live timing is not recorded ({e}); the race log is unaffected.")

    def end_race(self):
        if self.recording:
            try:
                self.write_replay_finish()
            except Exception as e:
                print(f"The race end could not be worked out ({e}); the race log is as it was recorded.", flush=True)
        if self.recorder:
            self.recorder.close()
            self.recorder = None
        if self.recording:
            self.recording.finish()
            self.recording = None

    def log_finishers(self, finishers, laps_completed):
        """Writes a [FINISH] line for each car that took the flag in this read, in its finishing place."""
        running = {n: laps for n, laps in laps_completed.items() if n not in self.finished_participants}
        for name, place in finish_places(finishers, self.finish_laps, running):
            if place == 1:
                self.log("FINISH", f"Checkered Flag! {name} took P1!", sim_time=self.get_session_time())
            else:
                self.log("FINISH", f"Checkered Flag! {name} comes past the line to take P{place}.",
                         sim_time=self.get_session_time())
            self.finish_lines_logged += 1

    def write_replay_finish(self):
        """A replay never flags the end of the race, so when the recording of one ends without a finish
        (no F12 either), the finish is worked out from what the cars did and written into the log."""
        if self.finish_lines_logged or self.replay_ticks <= self.live_ticks:
            return
        track_length = self.data.mTrackLength if self.data else 0.0
        result, reason = replay_finish.infer_finish(self.line_crossings, self.last_progress, self.race_clock_high,
                                                    track_length, self.safety_car_laps)
        if not result:
            print(f"No race end written: {reason}. If the race did finish, log the replay again and press F12 "
                  "on the last lap.", flush=True)
            return
        with open(self.recording.log_path, "r", encoding="utf-8") as f:
            lines = f.read().splitlines()
        self.recording.rewrite(replay_finish.apply_to_log(lines, result["finishers"]))
        self.finish_lines_logged = len(result["finishers"])
        stamp = datetime.timedelta(seconds=int(result["time"]))
        print(f"Race end worked out from the replay: {result['winner']} won at {stamp} after {result['lap']} laps, "
              f"{len(result['finishers'])} cars took the chequered flag.", flush=True)

    def note_signals(self, sim_now):
        """Keeps a small record, in the race's debug folder, of what the game itself says about the
        state of the race (and when it changes), to show which finish signals a session gives."""
        if not self.recording or self.signals_written >= 500:
            return
        d = self.data
        finished = sum(1 for i in range(d.mNumParticipants)
                       if d.mParticipantInfo[i].mIsActive and d.mRaceStates[i] == 3)
        key = (d.mGameState, d.mSessionState, d.mRaceState, d.mHighestFlagColour == 11, d.mLapsInEvent,
               d.mEventTimeRemaining > 0, round(d.mSessionDuration, 2), d.mSessionAdditionalLaps,
               d.mYellowFlagState, finished, self.lead_laps)
        if key == self.signals_key:
            return
        self.signals_key = key
        self.signals_written += 1
        line = (f"{datetime.timedelta(seconds=max(0, int(sim_now)))}"
                f" game={GAME_STATES.get(d.mGameState, d.mGameState)}"
                f" session={SESSION_STATES.get(d.mSessionState, d.mSessionState)}"
                f" race={RACE_STATES.get(d.mRaceState, d.mRaceState)}"
                f" flag={FLAG_COLOURS.get(d.mHighestFlagColour, d.mHighestFlagColour)}"
                f" lapsInEvent={d.mLapsInEvent} timeRemaining={d.mEventTimeRemaining:.1f}"
                f" sessionDuration={d.mSessionDuration:.1f} additionalLaps={d.mSessionAdditionalLaps}"
                f" yellowState={d.mYellowFlagState} carsFinished={finished} leaderLaps={self.lead_laps}")
        try:
            folder = os.path.join(self.recording.folder, racefiles.DEBUG_DIR)
            os.makedirs(folder, exist_ok=True)
            path = os.path.join(folder, "recorder_signals.txt")
            new = not os.path.exists(path)
            with open(path, "a", encoding="utf-8") as f:
                if new:
                    f.write("What AMS2 said about the race while it was recorded: one line whenever a value "
                            "changed or the leader completed a lap.\n")
                f.write(line + "\n")
        except OSError:
            self.signals_written = 500

    def log(self, category, message, sim_time=None, print_to_console=True, write_to_file=True):
        if sim_time is not None:
            ts_val = max(0, int(sim_time))
        else:
            # Always use sim time, even for system messages
            ts_val = max(0, int(self.get_session_time()))
        timestamp = str(datetime.timedelta(seconds=ts_val))

        if category == "TRACK" and message.startswith("Track Loaded"):
            self.track_header = []
        if category == "TRACK" or "corner landmarks" in message:
            self.track_header.append((category, message))

        log_line = f"{timestamp} - [{category}] {message}"
        if print_to_console:
            print(log_line, flush=True)
        if write_to_file and self.recording:
            self.recording.write(log_line, ts_val)

    def decode(self, b_arr):
        try:
            return b_arr.value.decode('utf-8', errors='ignore').strip('\x00')
        except AttributeError:
            # If already bytes or something else
            if hasattr(b_arr, 'decode'):
                return b_arr.decode('utf-8', errors='ignore').strip('\x00')
            return str(b_arr)

    def is_safety_car(self, name, car, cls):
        sc_keywords = ["safety car", "pace car"]
        for kw in sc_keywords:
            if kw in name.lower() or kw in car.lower() or kw in cls.lower():
                return True
        return False

    def is_replay(self):
        return self.data is not None and self.data.mGameState in (6, 7)

    def get_session_time(self):
        """Elapsed session time from the sim's own clock, never wall-clock time.
        In a replay mCurrentTime runs for the whole session; live it is the viewed car's lap timer,
        which restarts at every line crossing, so live uses the clock summed in tick_session_clock."""
        if self.is_replay():
            return max(0.0, self.data.mCurrentTime)
        return self.session_clock

    def tick_session_clock(self):
        """Advance the live session clock by how far the lap timer ran since the previous update."""
        current, viewed, wall_now = self.data.mCurrentTime, self.data.mViewedParticipantIndex, time.perf_counter()
        previous, self.clock_sample = self.clock_sample, (current, viewed, wall_now)
        if self.is_replay() or previous is None or current < 0 or previous[0] < 0:
            return
        prev_current, prev_viewed, prev_wall = previous
        if viewed != prev_viewed:
            # The timer now belongs to another car: the wall clock covers this one step
            if self.data.mGameState != 3:  # paused
                self.session_clock += wall_now - prev_wall
        elif current >= prev_current:
            self.session_clock += current - prev_current
        else:
            # A new lap started: the end of the old lap plus the time into the new one
            last_lap = self.data.mLastLapTime
            if prev_current <= last_lap <= prev_current + 5.0:
                self.session_clock += last_lap - prev_current
            self.session_clock += current

    def reset_session_clock(self):
        self.session_clock = 0.0

    def get_playback_speed(self):
        """How fast the sim clock ran since the previous read: about 1 when live or in a normal
        replay, 5 in a 5x fast-forward. AMS2 does not share the replay speed, so it is measured.
        Never below 1, so paused, rewound or normal play keeps the normal reading rate."""
        wall_now, sim_now = time.perf_counter(), self.get_session_time()
        previous, self.last_clock_sample = self.last_clock_sample, (wall_now, sim_now)
        if previous is None or wall_now <= previous[0]:
            return 1.0
        speed = (sim_now - previous[1]) / (wall_now - previous[0])
        if speed < 1.5:  # timer jitter around normal speed
            return 1.0
        return min(speed, MAX_PLAYBACK_SPEED)

    def check_f12_key(self):
        """Check if F12 has been pressed (non-blocking, edge-triggered)."""
        try:
            # GetAsyncKeyState returns a short; if the high bit is set, the key is currently down.
            state = ctypes.windll.user32.GetAsyncKeyState(VK_F12)
            is_pressed = (state & 0x8000) != 0
            if is_pressed and not self.f12_was_pressed:
                self.f12_was_pressed = True
                return True
            elif not is_pressed:
                self.f12_was_pressed = False
            return False
        except Exception:
            return False

    def update(self):
        if not self.data:
            return

        self.tick_session_clock()
        sim_now = self.get_session_time()  # Sim time for ALL event timing — never wall-clock

        # Track Identification & Reporting
        track_loc = self.decode(self.data.mTrackLocation)
        track_var = self.decode(self.data.mTrackVariation)
        track_len = self.data.mTrackLength
        track_key = f"{track_loc}_{track_var}".strip("_")
        if track_loc and track_key != self.last_track_key:
            self.last_track_key = track_key
            track_display = f"{track_loc} - {track_var}".strip(" -")
            self.log("TRACK", f"Track Loaded: {track_display}", sim_time=sim_now)
            if track_len > 0:
                self.log("TRACK", f"Track Length: {track_len:.1f} meters", sim_time=sim_now)
            self.load_track_corners(track_loc, track_var)
            racefiles.emit_status(state="track", track=track_display, corners=len(self.current_track_corners))

        # Session and State
        # A restarted race goes back to "not started" without changing the session: record it afresh
        restarted = (self.data.mSessionState == 5 and self.last_session_state == 5 and self.green_flag_fired
                     and self.data.mRaceState == 1 and self.last_race_state != 1)
        if self.data.mSessionState != self.last_session_state or restarted:
            self.reset_session_clock()
            sim_now = self.get_session_time()
            session_name = SESSION_STATES.get(self.data.mSessionState, "Unknown")
            self.end_quali()
            if self.data.mSessionState == 5:
                self.begin_race()
            else:
                self.end_race()
                if self.data.mSessionState == 3:
                    self.begin_quali()
                racefiles.emit_status(state="waiting", session=session_name)
            self.log("SESSION", "Race restarted." if restarted else f"Session Changed: We are now in {session_name}.",
                     sim_time=sim_now)

            self.last_session_state = self.data.mSessionState
            self.checkered_flag_shown = False
            self.finished_participants.clear()
            # Live, the logger sees qualifying first: cars parked in the garage there were assumed retired
            # and carried into the race, so half the Road Atlanta grid showed DNF on the timing tower
            self.assumed_retired_participants.clear()
            self.last_movement_time.clear()
            self.vision.reset()
            self.green_flag_time = None
            self.start_reported = False
            self.starting_grid_pending = False
            self.starting_grid_pending_sim_time = None
            self.green_flag_fired = False
            self.green_flag_logged = False
            self.manual_timer_expired = False
            self.line_crossings.clear()
            self.last_progress.clear()
            self.race_clock_high = 0.0
            self.lead_laps = 0
            self.safety_car_laps.clear()
            self.finish_lines_logged = 0
            self.finish_laps.clear()
            self.replay_ticks = 0
            self.live_ticks = 0
            self.signals_key = None
            self.signals_written = 0
            self.safety_car_active = False
            self.sc_vehicle_on_track = False
            self.participant_pit_schedules.clear()
            self.distance_history.clear()
            self.fastest_lap = None
            self.fastest_lap_announced = False
            self.opening_lap_best.clear()

        if self.quali and self.data.mSessionState == 3:
            self.note_quali_laps()

        # Phase Updates
        if self.data.mPitMode != self.last_pit_mode:
            if self.data.mPitMode == 4: # In Garage
                self.log("SESSION", "Phase Update: in the Garage", sim_time=sim_now)
            self.last_pit_mode = self.data.mPitMode

        if self.data.mRaceState != self.last_race_state:
            if self.data.mRaceState == 1: # Not Started / Countdown
                self.log("SESSION", "Phase Update: Counting Down", sim_time=sim_now)
                if self.data.mSessionState == 5: # Race
                    if self.data.mLapsInEvent > 0:
                        self.log("SESSION", f"Race Distance: {self.data.mLapsInEvent} laps.", sim_time=sim_now)
                    if self.data.mEventTimeRemaining > 0.0:
                        duration = int(self.data.mEventTimeRemaining / 60)
                        if duration > 0:
                            self.log("SESSION", f"Race Duration: {duration} minutes.", sim_time=sim_now)
            elif self.data.mRaceState == 2: # Racing
                # Fire the green flag exactly once per race session.
                # This works regardless of whether we caught the countdown state or not.
                if not self.green_flag_fired and self.data.mSessionState == 5:
                    self.last_leaderboard_time = sim_now
                    self.green_flag_fired = True
                    # Don't log grid or green flag yet — AMS2 doesn't populate
                    # mRacePosition until shortly after the race state transition.
                    # We'll log both once positions are confirmed valid.
                    self.starting_grid_pending = True
                    self.starting_grid_pending_sim_time = sim_now
            self.last_race_state = self.data.mRaceState

        # Deferred Starting Grid + Green Flag logging.
        # AMS2 reports all-zero mRacePosition at the exact race start transition.
        # We wait until positions are populated, then log the grid followed by
        # the green flag message, both stamped with the moment the race went green
        # (positions took 2 s at Cascavel, which put the start at 0:00:02 instead of 0:00:00).
        if self.starting_grid_pending:
            positions_ready = False
            for i in range(self.data.mNumParticipants):
                p = self.data.mParticipantInfo[i]
                if p.mIsActive and p.mRacePosition > 0:
                    positions_ready = True
                    break
            
            # Proceed once positions are populated (a replay can take 11 s: Oulton Park MINI). Nothing else
            # is logged before then, since overtakes and battles need positions too. After 30 s without
            # any, the green flag goes out with no grid: a grid of all-P0 drivers is the game's own order.
            if positions_ready or (sim_now - self.starting_grid_pending_sim_time >= GRID_WAIT):
                green_at = self.starting_grid_pending_sim_time
                if positions_ready:
                    self.log_starting_grid(sim_time=green_at)
                if not self.green_flag_logged:
                    self.log("SESSION", "Green Flag! The race begins!", sim_time=green_at)
                    self.green_flag_time = green_at
                    self.green_flag_logged = True
                self.starting_grid_pending = False

        # Start report: who has gained and lost the most, plus the standings, shortly after the green flag
        if (self.green_flag_time is not None and not self.start_reported and self.data.mRaceState == 2
                and sim_now - self.green_flag_time >= START_REPORT_AT):
            self.start_reported = True
            positions = {}
            for i in range(self.data.mNumParticipants):
                p = self.data.mParticipantInfo[i]
                if p.mIsActive and p.mRacePosition > 0:
                    positions[self.decode(p.mName)] = p.mRacePosition
            report = start_report(self.grid_order, positions)
            if report:
                self.log("SESSION", report, sim_time=sim_now)
            self.log_periodic_leaderboard()

        # Periodic Leaderboard Updates (every 4 minutes). None once the leader has the chequered flag:
        # the game's positions are scrambled while the rest of the field finishes.
        if (self.data.mRaceState == 2 and self.last_leaderboard_time is not None
                and not self.checkered_flag_shown):
            if sim_now - self.last_leaderboard_time > 240: # 4 minutes of sim time
                self.log_periodic_leaderboard()
                self.last_leaderboard_time = sim_now

        # Pre-scan for safety car vehicle presence on track
        sc_on_track_now = False
        for i in range(self.data.mNumParticipants):
            p = self.data.mParticipantInfo[i]
            if p.mIsActive:
                sc_name = self.decode(p.mName)
                sc_car = self.decode(self.data.mCarNames[i])
                sc_cls = self.decode(self.data.mCarClassNames[i])
                if self.is_safety_car(sc_name, sc_car, sc_cls):
                    sc_pit = self.data.mPitModes[i]
                    if sc_pit == 0:  # On track, not in pits
                        sc_on_track_now = True
                    break  # Only one SC vehicle expected

        # Safety Car Detection: SC vehicle on track + double yellow flag
        if sc_on_track_now and self.data.mHighestFlagColour == 7 and not self.safety_car_active:
            # Safety car deployed
            self.safety_car_active = True
            self.log("SAFETY_CAR", "Safety Car has been deployed!", sim_time=self.get_session_time())
            self.log_safety_car_leaderboard("Safety Car Deployed")
        elif self.safety_car_active and self.sc_vehicle_on_track and not sc_on_track_now:
            # SC vehicle has left the track (entered pits or disappeared)
            self.safety_car_active = False
            self.log("SAFETY_CAR", "Safety Car period is over. Racing resumes!", sim_time=self.get_session_time())
            self.log_safety_car_leaderboard("Safety Car Ending")

        self.sc_vehicle_on_track = sc_on_track_now

        # Flags (suppress Double Yellow and Green-after-yellow when safety car handles it)
        if self.data.mHighestFlagColour != self.last_flag_colour:
            flag_name = FLAG_COLOURS.get(self.data.mHighestFlagColour, "None")
            # A yellow usually clears to no flag at all (0), not green: log the clear whatever it goes to
            if self.last_flag_colour in [6, 7] and self.data.mHighestFlagColour not in [6, 7]:
                if not self.safety_car_active:
                    self.log("FLAG", "Flag: Green again (Yellow cleared).", sim_time=self.get_session_time())
            if self.data.mHighestFlagColour == 1: # Green
                pass # Only news after a yellow, logged above
            elif self.data.mHighestFlagColour == 2: # Blue
                pass # Suppress blue flag messages
            elif self.data.mHighestFlagColour == 7: # Double Yellow
                if not self.safety_car_active:
                    self.log("FLAG", f"Flag: {flag_name}", sim_time=self.get_session_time())
            elif self.data.mHighestFlagColour != 0 and self.data.mHighestFlagColour != 11:
                self.log("FLAG", f"Flag: {flag_name}", sim_time=self.get_session_time())
            self.last_flag_colour = self.data.mHighestFlagColour

        # F12 manual timer trigger
        if self.check_f12_key() and not self.manual_timer_expired:
            self.manual_timer_expired = True
            self.log("SESSION", "Manual race end triggered (F12). Waiting for P1 to cross the line.", sim_time=self.get_session_time())

        # Checkered Flag Trigger. Only once the race is green: a race can load with "Finished" left over from
        # qualifying, which at Gateway gave every car the flag at the end of lap 1
        if not self.checkered_flag_shown and self.data.mSessionState == 5 and self.green_flag_fired: # Race
            if self.data.mRaceState == 3:
                self.checkered_flag_shown = True
            elif self.data.mHighestFlagColour == 11:
                self.checkered_flag_shown = True
            else:
                # 1. Native state transition check
                for i in range(self.data.mNumParticipants):
                    if self.data.mParticipantInfo[i].mIsActive and self.data.mRaceStates[i] == 3:
                        self.checkered_flag_shown = True
                        break
                
                # 2. Fallback: Detect if the leader crossed the line to end the race
                if not self.checkered_flag_shown and self.data.mRaceState == 2:
                    leader_idx = -1
                    for i in range(self.data.mNumParticipants):
                        if self.data.mParticipantInfo[i].mIsActive and self.data.mParticipantInfo[i].mRacePosition == 1:
                            leader_idx = i
                            break
                    
                    if leader_idx != -1:
                        p_leader = self.data.mParticipantInfo[leader_idx]
                        leader_name = self.decode(p_leader.mName)
                        leader_laps = p_leader.mLapsCompleted
                        old_leader_laps = self.last_laps_completed.get(leader_name, leader_laps)
                        leader_lap = p_leader.mCurrentLap
                        old_leader_lap = getattr(self, 'last_laps', {}).get(leader_name, leader_lap)
                        
                        is_time_up = (self.data.mEventTimeRemaining != -1.0 and self.data.mEventTimeRemaining <= 0.0)
                        is_laps_up = (self.data.mLapsInEvent > 0 and leader_laps >= self.data.mLapsInEvent)
                        
                        leader_crossed_line = (leader_laps > old_leader_laps) or (leader_lap > old_leader_lap)
                        
                        if leader_crossed_line:
                            if is_time_up or is_laps_up or self.manual_timer_expired:
                                self.checkered_flag_shown = True

        # Participants
        active_participants = []
        new_positions = {}
        new_lap_distances = {}
        new_laps_completed = {}
        new_laps = {}
        finishers_now = [] # cars that took the flag in this read
        for i in range(self.data.mNumParticipants):
            p = self.data.mParticipantInfo[i]
            if p.mIsActive:
                name = self.decode(p.mName)
                car_name = self.decode(self.data.mCarNames[i])
                class_name = self.decode(self.data.mCarClassNames[i])
                
                if self.is_safety_car(name, car_name, class_name):
                    continue  # SC vehicle tracked separately in pre-scan above
                    
                pos = p.mRacePosition
                dist = p.mCurrentLapDistance
                speed = self.data.mSpeeds[i]
                lap = p.mCurrentLap
                laps_completed = p.mLapsCompleted
                pit_mode = self.data.mPitModes[i]
                race_state = self.data.mRaceStates[i]

                # Record distance history for trajectory interpolation
                track_length = self.data.mTrackLength if (self.data and self.data.mTrackLength > 0) else 4000.0
                total_dist = laps_completed * track_length + dist
                self._record_distance_history(name, sim_now, total_dist)

                # Retirement by lack of movement (2 mins), counted only once the race is green: cars sit
                # still in the garage, on the grid and through the countdown
                if not (self.data.mSessionState == 5 and self.green_flag_fired):
                    self.last_movement_time.pop(name, None)
                    self.assumed_retired_participants.discard(name)
                elif speed < 2.0:
                    if name not in getattr(self, 'last_movement_time', {}):
                        if not hasattr(self, 'last_movement_time'): self.last_movement_time = {}
                        self.last_movement_time[name] = sim_now
                    elif sim_now - self.last_movement_time[name] >= 120.0 and name not in self.finished_participants:
                        self.log("SESSION", f"{name} has not moved in 2 minutes and is assumed retired.", sim_time=self.get_session_time())
                        self.finished_participants.add(name)
                        if not hasattr(self, 'assumed_retired_participants'): self.assumed_retired_participants = set()
                        self.assumed_retired_participants.add(name)
                        if name in self.accidents:
                            del self.accidents[name]
                else:
                    if name in getattr(self, 'last_movement_time', {}):
                        del self.last_movement_time[name]
                        if name in getattr(self, 'assumed_retired_participants', set()):
                            self.assumed_retired_participants.remove(name)
                            if name in self.finished_participants:
                                self.finished_participants.remove(name)
                            self.log("SESSION", f"Notice: {name} was assumed retired but has started moving again!", sim_time=self.get_session_time())

                # Finish Detection
                old_race_state = self.participant_race_states.get(name, race_state)
                old_laps = self.last_laps_completed.get(name, laps_completed)
                old_lap = getattr(self, 'last_laps', {}).get(name, lap)
                
                is_finished = False
                
                crossed_line = (laps_completed > old_laps) or (lap > old_lap)

                # Every completed lap is kept, to work out the finish of a replay (see write_replay_finish).
                # Stamped with when the car crossed, not when it was read: at Oulton Park Jaavib and Neworder
                # crossed 0.2 s apart in one read, tied, and the finish put Neworder ahead.
                if self.recording and self.green_flag_fired and sim_now >= self.race_clock_high:
                    crossings = self.line_crossings.setdefault(name, [])
                    if laps_completed > old_laps and (not crossings or laps_completed > crossings[-1][1]):
                        crossed_at = sim_now - time_past_line(dist, speed, track_length)
                        crossings.append((crossed_at, laps_completed, pos, total_dist))
                        if laps_completed > self.lead_laps:
                            self.lead_laps = laps_completed
                            if sc_on_track_now:
                                self.safety_car_laps.add(laps_completed)
                    self.last_progress[name] = total_dist

                if not is_finished and self.checkered_flag_shown and name not in self.finished_participants:
                    if crossed_line:
                        is_finished = True

                if is_finished and name not in self.finished_participants:
                    # Placed and logged once every car in this read is known (see log_finishers)
                    finishers_now.append({"name": name, "laps": laps_completed, "dist": dist, "speed": speed,
                                          "track_length": track_length})
                    self.finished_participants.add(name)
                
                # Other terminal states
                if race_state != old_race_state and name not in self.finished_participants:
                    if race_state == 4: # Disqualified
                        self.log("SESSION", f"{name} has been disqualified.", sim_time=self.get_session_time())
                        self.finished_participants.add(name)
                    elif race_state == 5: # Retired
                        self.log("SESSION", f"{name} has retired from the race.", sim_time=self.get_session_time())
                        self.finished_participants.add(name)
                    elif race_state == 6: # DNF
                        self.log("SESSION", f"{name} is DNF.", sim_time=self.get_session_time())
                        self.finished_participants.add(name)
                
                self.participant_race_states[name] = race_state
                new_laps_completed[name] = laps_completed
                new_laps[name] = lap

                # Pit Detection (only if not finished)
                if name not in self.finished_participants:
                    old_pit_mode = self.participant_pit_modes.get(name, 0)
                    if pit_mode != old_pit_mode:
                        if pit_mode == 1: # Driving into Pits
                            self.log("PIT", f"{name} has entered the pit lane.", sim_time=self.get_session_time())
                        elif pit_mode == 2: # In Pit Box
                            self.log("PIT", f"{name} has arrived at their pit box.", sim_time=self.get_session_time())
                        elif pit_mode == 3: # Driving out of Pits
                            self.log("PIT", f"{name} is leaving the pits.", sim_time=self.get_session_time())
                
                self.participant_pit_modes[name] = pit_mode

                # Penalty Detection (via mPitSchedules)
                if name not in self.finished_participants:
                    pit_schedule = self.data.mPitSchedules[i]
                    old_pit_schedule = self.participant_pit_schedules.get(name, 0)
                    if pit_schedule != old_pit_schedule:
                        # Penalty issued
                        if pit_schedule in PIT_SCHEDULE_PENALTIES and old_pit_schedule not in PIT_SCHEDULE_PENALTIES:
                            penalty_name = PIT_SCHEDULE_PENALTIES[pit_schedule]
                            self.log("PENALTY", f"{name} (P{pos}) has been given a {penalty_name} penalty!", sim_time=self.get_session_time())
                        # Penalty served (transition from penalty back to non-penalty)
                        elif old_pit_schedule in PIT_SCHEDULE_PENALTIES and pit_schedule not in PIT_SCHEDULE_PENALTIES:
                            self.log("PENALTY", f"{name} has served their penalty.", sim_time=self.get_session_time())
                    self.participant_pit_schedules[name] = pit_schedule
                self.participant_cars[name] = car_name
                self.participant_classes[name] = class_name
                new_positions[name] = pos
                new_lap_distances[name] = dist
                active_participants.append({
                    "name": name, 
                    "pos": pos, 
                    "dist": dist, 
                    "speed": speed, 
                    "class": class_name, 
                    "lap": lap, 
                    "pit": pit_mode
                })

        if finishers_now:
            self.log_finishers(finishers_now, new_laps_completed)

        # Check for disconnected players
        if self.last_positions and self.data.mSessionState == 5: # Only in Race
            disconnected = set(self.last_positions.keys()) - set(new_positions.keys())
            for name in disconnected:
                if name not in self.finished_participants:
                    self.log("SESSION", f"{name} has retired and left the session.", sim_time=self.get_session_time())
                    self.finished_participants.add(name)

        # Overtakes
        if self.last_positions:
            for name, pos in new_positions.items():
                # Ignore events for finished drivers or drivers in pits
                if name in self.finished_participants or self.participant_pit_modes.get(name, 0) != 0:
                    continue
                
                if name in self.last_positions:
                    old_pos = self.last_positions[name]
                    if pos < old_pos and old_pos != 0:
                        # Identify who was overtaken
                        overtaken = []
                        for other_name, other_old_pos in self.last_positions.items():
                            if other_name != name:
                                # Ignore finished drivers or drivers in pits
                                if other_name in self.finished_participants or self.participant_pit_modes.get(other_name, 0) != 0:
                                    continue
                                
                                other_new_pos = new_positions.get(other_name)
                                if other_new_pos and other_old_pos < old_pos and other_new_pos > pos:
                                    overtaken.append(other_name)
                        
                        if overtaken:
                            overtaken_str = ", ".join(overtaken)
                            class_name = self.participant_classes.get(name, "Unknown")
                            dist = new_lap_distances.get(name, 0.0)
                            corner = self.get_corner_at_distance(dist)
                            location_str = f" at {corner}" if corner else ""
                            self.log("OVERTAKE", f"{name} overtook {overtaken_str} for P{pos} in {class_name}{location_str}.", sim_time=self.get_session_time())
                            
                            # Track overtake time for suppression logic
                            self.last_overtake_time[name] = sim_now
                            for o_name in overtaken:
                                self.last_overtake_time[o_name] = sim_now

        # Fastest Lap
        self.check_fastest_lap(new_positions, new_laps_completed, sim_now)

        # Accidents
        # COOLDOWN: No accidents for the first 20 seconds of the race
        green_flag_sim_time = self.starting_grid_pending_sim_time if self.starting_grid_pending_sim_time is not None else 0
        accident_cooldown = self.green_flag_fired and (sim_now - green_flag_sim_time < 20)
        
        for p in active_participants:
            name, pos, dist, speed, class_name, lap, pit = p.values()
            # Ignore accidents for finished drivers or drivers in pits
            if name in self.finished_participants or pit != 0:
                if name in self.accidents:
                    del self.accidents[name]
                continue

            if self.data.mRaceState == 2 and speed < 2.0 and dist > 10 and not accident_cooldown: # Stopped on track
                if name not in self.accidents:
                    self.accidents[name] = sim_now
                    corner = self.get_corner_at_distance(dist)
                    location_str = f" at {corner}" if corner else ""
                    self.log("ACCIDENT", f"Alert: {name} (P{pos} in {class_name}) is slow/stopped on track{location_str}! Potential accident.", sim_time=self.get_session_time())
            elif name in self.accidents:
                if speed > 5.0:
                    del self.accidents[name]
                    self.log("ACCIDENT", f"Notice: {name} is back on the move.", sim_time=self.get_session_time())

        # Battles (suppressed during safety car period)
        if self.safety_car_active:
            # Clear active battles so they don't carry over after SC ends
            self.battles.clear()
        else:
            # Sort by race position for easier battle detection
            sorted_participants = sorted(active_participants, key=lambda x: x["pos"])
            for i in range(len(sorted_participants) - 1):
                p1 = sorted_participants[i]
                p2 = sorted_participants[i+1]
                name1, pos1, dist1, speed1, class1, lap1, pit1 = p1.values()
                name2, pos2, dist2, speed2, class2, lap2, pit2 = p2.values()
                
                # Ignore drivers who have finished
                if name1 in self.finished_participants or name2 in self.finished_participants:
                    continue

                # COOLDOWN: battles from a few seconds after the green flag (the opening lap is the most frantic)
                if self.green_flag_time is None or sim_now - self.green_flag_time < START_BATTLE_DELAY:
                    continue
                
                # Ignore cars in pits
                if pit1 != 0 or pit2 != 0:
                    continue

                # Use lap distance to check proximity
                dist_diff = abs(dist1 - dist2)
                battle_key = tuple(sorted([name1, name2]))
                self.vision.observe(battle_key, sim_now, dist_diff, name2, speed2)
                battle_info = self.battles.get(battle_key)
                
                # Check last overtake times for suppression
                last_ot1 = self.last_overtake_time.get(name1, 0)
                last_ot2 = self.last_overtake_time.get(name2, 0)
                since_ot = min(sim_now - last_ot1, sim_now - last_ot2)

                # Prevent flybys or post-overtake ghost battles
                # 1. Filter out if speed diff is too high (e.g. one has an issue, > 36 km/h diff)
                if abs(speed1 - speed2) > 10.0:
                    continue
                    
                # 2. Apply cooldown after an overtake to ALL battles (prevent battle message right after overtake)
                if since_ot < 20.0:
                    continue

                # Tighten side-by-side threshold to 2.5m (approx one car length/overlap)
                behind, ahead = name2, name1  # sorted by position
                corner = self.get_corner_at_distance(dist2)
                if dist_diff < 2.5:
                    # Use 15s cooldown
                    sbs_cooldown = 15.0
                    # If we were drafting and now side-by-side, we can log immediately (escalation)
                    # But if we were already side-by-side, we must respect the cooldown
                    if not battle_info or battle_info["type"] != "Side by side" or (sim_now - battle_info["time"] > sbs_cooldown):
                        count = battle_info["count"] + 1 if (battle_info and battle_info["type"] == "Side by side") else 1
                        was_drafting = bool(battle_info) and battle_info["type"] == "Drafting"
                        self.log("BATTLE", self.vision.side_by_side(battle_key, sim_now, behind, pos2, ahead, pos1, speed2,
                                                                    corner, was_drafting, count),
                                 sim_time=self.get_session_time())
                        self.battles[battle_key] = {"type": "Side by side", "time": sim_now, "count": count}
                elif dist_diff < 15.0:
                    draft_cooldown = 15.0
                    # Check if we are already in a battle of ANY type within the cooldown
                    if not battle_info or (sim_now - battle_info["time"] > draft_cooldown):
                        count = battle_info["count"] + 1 if (battle_info and battle_info["type"] == "Drafting") else 1
                        # Describe what the pair is actually doing (see battle_vision.py)
                        self.log("BATTLE", self.vision.drafting(battle_key, sim_now, dist_diff, behind, pos2, ahead, pos1,
                                                                speed2, corner, count),
                                 sim_time=self.get_session_time())
                        self.battles[battle_key] = {"type": "Drafting", "time": sim_now, "count": count}
                else:
                    # Do NOT clear the battle immediately if they spread out.
                    # This ensures the cooldown persists even if they "flicker" in and out of 15m.
                    # The battle will eventually be overwritten or time out via the cooldown checks above.
                    pass

        self.last_positions = new_positions
        self.last_lap_distances = new_lap_distances
        self.last_laps_completed = new_laps_completed
        self.last_laps = new_laps

        if self.recording and self.green_flag_fired:
            self.race_clock_high = max(self.race_clock_high, sim_now)
            if self.is_replay():
                self.replay_ticks += 1
            else:
                self.live_ticks += 1
        self.note_signals(sim_now)

        if self.recorder:
            self.recorder.update(sim_now)

    @staticmethod
    def format_lap_time(seconds):
        minutes, secs = divmod(seconds, 60)
        return f"{int(minutes)}:{secs:06.3f}"

    def check_fastest_lap(self, positions, laps_completed, sim_now):
        """Tracks the race's fastest lap and logs it once the leader has done enough laps."""
        if self.data.mSessionState != 5 or not self.green_flag_fired or not laps_completed:
            return

        # Best valid lap of each driver this race (AMS2 reports <= 0 until they have one)
        best = None
        for i in range(self.data.mNumParticipants):
            p = self.data.mParticipantInfo[i]
            if not p.mIsActive:
                continue
            name = self.decode(p.mName)
            if name not in positions:
                continue  # Safety car or not yet tracked
            lap_time = self.data.mFastestLapTimes[i]
            if lap_time <= 10.0:
                continue
            # The opening lap never counts: remember the time it gave and skip it until they beat it
            if laps_completed.get(name, 0) <= 1:
                self.opening_lap_best[name] = lap_time
                continue
            if abs(lap_time - self.opening_lap_best.get(name, -1.0)) < 0.0005:
                continue
            if best is None or lap_time < best[1]:
                best = (name, lap_time)

        if best is None:
            return

        previous = self.fastest_lap
        improved = previous is None or best[1] < previous["time"] - 0.0005
        if improved:
            # The lap that was just completed is the one that set the time
            self.fastest_lap = {"name": best[0], "time": best[1], "lap": laps_completed.get(best[0], 0)}

        leader_laps = max(laps_completed.values())
        if leader_laps < FASTEST_LAP_MIN_RACE_LAPS:
            return

        current = self.fastest_lap
        name = current["name"]
        lap_str = self.format_lap_time(current["time"])
        lap_no = f" on lap {current['lap']}" if current["lap"] > 0 else ""
        pos = positions.get(name, 0)
        if not self.fastest_lap_announced:
            # First announcement: the best lap set during the opening laps
            self.fastest_lap_announced = True
            self.log("FASTEST_LAP", f"{name} (P{pos}) holds the fastest lap of the race: {lap_str}{lap_no}.", sim_time=sim_now)
        elif improved:
            prev_str = ""
            if previous:
                gain = previous["time"] - current["time"]
                prev_holder = "their own" if previous["name"] == name else f"{previous['name']}'s"
                prev_str = f", {gain:.3f}s quicker than {prev_holder} {self.format_lap_time(previous['time'])}"
            self.log("FASTEST_LAP", f"{name} (P{pos}) sets a new fastest lap of the race: {lap_str}{lap_no}{prev_str}.", sim_time=sim_now)

    def _record_distance_history(self, name, sim_time, total_distance):
        if name not in self.distance_history:
            self.distance_history[name] = []
        hist = self.distance_history[name]
        hist.append((sim_time, total_distance))
        cutoff = sim_time - 90.0
        while hist and hist[0][0] < cutoff:
            hist.pop(0)

    def _calculate_time_gap(self, ahead_info, behind_info, sim_now):
        """
        Calculate the time gap between a driver and the driver directly ahead.
        Uses trajectory/distance history interpolation when available,
        falling back to pace-based calculation.
        """
        if behind_info.get("race_state") in [4, 5, 6] or behind_info["name"] in getattr(self, "assumed_retired_participants", set()):
            if behind_info.get("race_state") == 4:
                return "DQ"
            elif behind_info.get("race_state") == 6:
                return "DNF"
            else:
                return "Retired"

        track_length = self.data.mTrackLength if (self.data and self.data.mTrackLength > 0) else 4000.0
        
        dist_ahead = ahead_info["laps"] * track_length + ahead_info["dist"]
        dist_behind = behind_info["laps"] * track_length + behind_info["dist"]
        
        dist_diff = dist_ahead - dist_behind

        # Check for lapped status
        if dist_diff >= track_length:
            laps_behind = int(dist_diff // track_length)
            if laps_behind == 1:
                return "+1 Lap"
            elif laps_behind > 1:
                return f"+{laps_behind} Laps"

        # Try to find exact time gap using distance history of the car ahead
        hist_ahead = self.distance_history.get(ahead_info["name"], [])
        if hist_ahead and len(hist_ahead) >= 2:
            for j in range(len(hist_ahead) - 1):
                t1, d1 = hist_ahead[j]
                t2, d2 = hist_ahead[j + 1]
                if d1 <= dist_behind <= d2 and d2 > d1:
                    fraction = (dist_behind - d1) / (d2 - d1)
                    t_ahead_at_dist = t1 + fraction * (t2 - t1)
                    gap = sim_now - t_ahead_at_dist
                    if gap >= 0.0:
                        return f"+{gap:.3f}s"

        # Fallback: estimate time gap from distance difference and pace
        dist_gap = max(0.0, dist_diff)
        
        speed = 0.0
        if behind_info.get("last_lap_time", 0) > 10.0:
            speed = track_length / behind_info["last_lap_time"]
        elif ahead_info.get("last_lap_time", 0) > 10.0:
            speed = track_length / ahead_info["last_lap_time"]
        elif behind_info.get("fastest_lap_time", 0) > 10.0:
            speed = track_length / behind_info["fastest_lap_time"]
        elif ahead_info.get("fastest_lap_time", 0) > 10.0:
            speed = track_length / ahead_info["fastest_lap_time"]
        elif behind_info.get("speed", 0) > 5.0:
            speed = behind_info["speed"]
        elif ahead_info.get("speed", 0) > 5.0:
            speed = ahead_info["speed"]
        else:
            speed = 40.0

        gap = dist_gap / speed if speed > 0 else 0.0
        return f"+{gap:.3f}s"

    def log_periodic_leaderboard(self):
        sim_now = self.get_session_time()
        grid = []
        for i in range(self.data.mNumParticipants):
            p = self.data.mParticipantInfo[i]
            if p.mIsActive:
                name = self.decode(p.mName)
                car = self.decode(self.data.mCarNames[i])
                cls = self.decode(self.data.mCarClassNames[i])
                
                if self.is_safety_car(name, car, cls):
                    continue
                    
                pos = p.mRacePosition
                grid.append({
                    "pos": pos,
                    "name": name,
                    "car": car,
                    "class": cls,
                    "dist": p.mCurrentLapDistance,
                    "laps": p.mLapsCompleted,
                    "lap": p.mCurrentLap,
                    "speed": self.data.mSpeeds[i],
                    "last_lap_time": self.data.mLastLapTimes[i],
                    "fastest_lap_time": self.data.mFastestLapTimes[i],
                    "race_state": self.data.mRaceStates[i],
                    "idx": i
                })
        
        grid.sort(key=lambda x: x["pos"])
        
        entries = []
        for idx, item in enumerate(grid):
            pos = item["pos"]
            name = item["name"]
            if idx == 0 or pos == 1:
                gap_str = "Leader"
            else:
                ahead_item = grid[idx - 1]
                gap_str = self._calculate_time_gap(ahead_item, item, sim_now)
            
            entries.append(f"P{pos}: {name} ({gap_str})")
        
        leaderboard_str = " | ".join(entries)
        self.log("LEADERBOARD", f"Current Standings: {leaderboard_str}", sim_time=sim_now)

    def log_starting_grid(self, sim_time=None):
        grid = []
        for i in range(self.data.mNumParticipants):
            p = self.data.mParticipantInfo[i]
            if p.mIsActive:
                name = self.decode(p.mName)
                car = self.decode(self.data.mCarNames[i])
                cls = self.decode(self.data.mCarClassNames[i])
                
                if self.is_safety_car(name, car, cls):
                    continue
                    
                pos = p.mRacePosition
                
                grid.append({
                    "pos": pos,
                    "name": name,
                    "car": car
                })
        
        # Sort by mRacePosition. This method is called at green flag time when
        # positions are reliably populated by the game.
        grid.sort(key=lambda x: x["pos"])
            
        grid_str = " | ".join([f"P{item['pos']}: {item['name']} [{item['car']}]" for item in grid])
        self.grid_order = [item['name'] for item in grid]
        self.log("LEADERBOARD", f"Starting Grid Order: {grid_str}", sim_time=sim_time)

    def log_safety_car_leaderboard(self, label):
        """Log the leaderboard at the time of safety car deployment or ending."""
        grid = []
        for i in range(self.data.mNumParticipants):
            p = self.data.mParticipantInfo[i]
            if p.mIsActive:
                name = self.decode(p.mName)
                car = self.decode(self.data.mCarNames[i])
                cls = self.decode(self.data.mCarClassNames[i])
                
                if self.is_safety_car(name, car, cls):
                    continue
                    
                pos = p.mRacePosition
                grid.append((pos, name))
        
        grid.sort(key=lambda x: x[0])
        leaderboard_str = " | ".join([f"P{pos}: {name}" for pos, name in grid])
        self.log("LEADERBOARD", f"{label} Standings: {leaderboard_str}", sim_time=self.get_session_time())

    def run(self):
        if not self.connect():
            return

        racefiles.watch_for_stop(self.stop_event)
        print("Waiting for an AMS2 race... (only race sessions are recorded)", flush=True)
        racefiles.emit_status(state="waiting_sim", sim="AMS2")
        try:
            while not self.stop_event.is_set():
                self.update()
                self.stop_event.wait(POLL_INTERVAL / self.get_playback_speed())
            self.log("SYSTEM", "Logging stopped.")
        except KeyboardInterrupt:
            self.log("SYSTEM", "Logging stopped by user.")
        finally:
            self.end_quali()
            self.end_race()

if __name__ == "__main__":
    logger = AMS2EventLogger()
    logger.run()
