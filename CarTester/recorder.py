"""Records everything AMS2's shared memory says about the car being driven, for a new-season car test.

One recording per car and track. Each one is a folder under CarTester/Recordings with:
  car_report.json  the summary to hand to Claude: the car, every value that never changed, per-lap
                   min/mean/max/start/end of every value that did, gears, state changes, the other cars,
                   the enum tables and the header's own description (units, ranges) of every field
  telemetry.csv    every sample of every value that changed, for a closer look
"""
import csv
import ctypes
import datetime
import json
import math
import os
import re
import threading
import time
from ctypes import wintypes

import ams2_layout

SHARED_MEMORY_NAME = "$pcars2$"
RECORDINGS_DIR = os.path.join(ams2_layout.HERE, "Recordings")
TOOL_VERSION = 1

GAME_PLAYING = 2
PIT_MODE_IN_GARAGE = 4

# Values left out of the samples: the read counter, and controller buttons
SKIP = {"mSequenceNumber", "mJoyPad0", "mDPad"}
# Values that change too often to be worth listing every change of
NOT_STATE_CHANGES = {"mGear", "mLastOpponentCollisionIndex", "mViewedParticipantIndex", "mAntiLockActive",
                     "mBoostActive", "mClutchSlipping", "mLapInvalidated", "mNumParticipants"}
NOT_STATE_PREFIXES = ("mTerrain.", "mTyreFlags.", "mCrashState")
# The values summarised lap by lap in car_report.json (lap_stats.csv has all of them)
KEY_LAP_CHANNELS = ("mRpm", "mGear", "mFuelLevel", "mTyreTemp.", "mTyreWear.", "mAirPressure.", "mBrakeTempCelsius.",
                    "mRideHeight.", "mOilTempCelsius", "mWaterTempCelsius", "mOilPressureKPa", "mBoostAmount",
                    "mTurboBoostPressure", "mErsDeploymentMode", "mEngineTorque", "mBrakeBias", "mClutchTemp",
                    "mClutchWear", "mLocalAcceleration.", "mTyreTreadTemp.", "mTyreCarcassTemp.",
                    "mTyreInternalAirTemp.", "mEngineDamage", "mAeroDamage", "mSuspensionDamage.", "mBrakeDamage.")
MAX_CHANGES_PER_FIELD = 150
MAX_CHANGES = 4000

README = (
    "Recorded by the BAD AI car tester from Automobilista 2's shared memory (Reiza's SharedMemory.h). "
    "'car' identifies the car and the systems it showed. 'constant_fields' holds every value that stayed the same "
    "the whole time the car was on track (capacities, limits, settings). 'channels' describes every value that "
    "changed, with the header's own note on its units and range, and its min/mean/max over the recording. "
    "'laps' gives each lap's time, validity, sector splits, fuel used and, for the key channels (revs, tyres, brakes, "
    "engine, fuel, boost, ERS, ride height, g-forces), min/mean/max/start/end on that lap (start/end show wear, fuel "
    "and temperatures building); lap_stats.csv has the same for every changing value. 'gears' gives the speed and revs reached in each gear "
    "and the revs at each upshift. 'state_changes' lists when discrete values (DRS, ERS mode, pit mode, flags, "
    "compound, ABS/TC settings and so on) changed. 'other_cars' lists every other car in the session with its best "
    "lap. 'enums' decodes the numbered states; values marked bit_flags are bit masks. Speeds in the raw fields are "
    "metres per second (speed_kph is added for convenience); tyre temperatures in the Tread/Layer/Carcass/Rim/"
    "InternalAir fields are Kelvin, the others Celsius. The 'notes' and 'markers' are the tester's own words. "
    "Sector splits are the lap time when the car entered each new sector. "
    "telemetry.csv, next to this file, holds every sample of every changing value against time (t, seconds), lap "
    "and lap distance (metres)."
)


# ---------------------------------------------------------------------- the shared memory

class SharedMemory:
    """Read-only view of AMS2's mapping. Opens it rather than creating it, so running this before the game
    never leaves a wrong-sized mapping behind for the game to reuse."""
    FILE_MAP_READ = 0x0004

    class MBI(ctypes.Structure):
        _fields_ = [("BaseAddress", ctypes.c_void_p), ("AllocationBase", ctypes.c_void_p),
                    ("AllocationProtect", wintypes.DWORD), ("PartitionId", wintypes.WORD),
                    ("RegionSize", ctypes.c_size_t), ("State", wintypes.DWORD), ("Protect", wintypes.DWORD),
                    ("Type", wintypes.DWORD)]

    def __init__(self, layout):
        self.layout = layout
        k = ctypes.WinDLL("kernel32", use_last_error=True)
        k.OpenFileMappingW.restype = wintypes.HANDLE
        k.OpenFileMappingW.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.LPCWSTR]
        k.MapViewOfFile.restype = ctypes.c_void_p
        k.MapViewOfFile.argtypes = [wintypes.HANDLE, wintypes.DWORD, wintypes.DWORD, wintypes.DWORD, ctypes.c_size_t]
        k.UnmapViewOfFile.argtypes = [ctypes.c_void_p]
        k.CloseHandle.argtypes = [wintypes.HANDLE]
        k.VirtualQuery.argtypes = [ctypes.c_void_p, ctypes.c_void_p, ctypes.c_size_t]
        k.VirtualQuery.restype = ctypes.c_size_t
        self.k = k
        self.handle = self.view = None
        self.mapped = 0
        self.seq_offset = layout.by_name["mSequenceNumber"].offset if "mSequenceNumber" in layout.by_name else None

    def open(self):
        if self.view:
            return True
        handle = self.k.OpenFileMappingW(self.FILE_MAP_READ, False, SHARED_MEMORY_NAME)
        if not handle:
            return False
        view = self.k.MapViewOfFile(handle, self.FILE_MAP_READ, 0, 0, 0)
        if not view:
            self.k.CloseHandle(handle)
            return False
        mbi = self.MBI()
        self.mapped = mbi.RegionSize if self.k.VirtualQuery(view, ctypes.byref(mbi), ctypes.sizeof(mbi)) else 0
        if self.mapped and self.mapped < self.layout.size:
            self.k.UnmapViewOfFile(view)
            self.k.CloseHandle(handle)
            raise RuntimeError(f"AMS2's shared memory is {self.mapped} bytes but the header describes "
                               f"{self.layout.size}: the header does not match this version of the game.")
        self.handle, self.view = handle, view
        return True

    def close(self):
        if self.view:
            self.k.UnmapViewOfFile(self.view)
        if self.handle:
            self.k.CloseHandle(self.handle)
        self.handle = self.view = None

    def read(self):
        """A consistent copy of the layout's bytes (AMS2 makes the sequence number odd while it writes)."""
        size = self.layout.size
        for _ in range(8):
            before = self._seq()
            raw = ctypes.string_at(self.view, size)
            if before is None or (before % 2 == 0 and before == self._seq()):
                return raw
            time.sleep(0.001)
        return raw

    def tail(self):
        """The bytes the game maps past the end of the header's layout (normally all zero)."""
        if not self.view or self.mapped <= self.layout.size:
            return b""
        return ctypes.string_at(self.view + self.layout.size, self.mapped - self.layout.size)

    def _seq(self):
        if self.seq_offset is None:
            return None
        return ctypes.c_uint.from_address(self.view + self.seq_offset).value


# ---------------------------------------------------------------------- helpers

def tidy(value, digits=5):
    """A number short enough for JSON/CSV: floats to a few significant figures, NaN/inf dropped."""
    if isinstance(value, bool):
        return int(value)
    if isinstance(value, float):
        if math.isnan(value) or math.isinf(value):
            return None
        if value == 0:
            return 0
        return float(f"{value:.{digits}g}")
    return value


def safe_name(text):
    text = re.sub(r"[^\w\- ]+", "", text or "").strip().replace(" ", "_")
    return text[:60] or "car"


def lap_time_text(seconds):
    if not seconds or seconds <= 0:
        return None
    m, s = divmod(seconds, 60)
    return f"{int(m)}:{s:06.3f}"


class Stats:
    """Running min / max / mean / first / last of one value."""
    __slots__ = ("lo", "hi", "total", "n", "first", "last")

    def __init__(self):
        self.lo = self.hi = self.first = self.last = None
        self.total, self.n = 0.0, 0

    def add(self, v):
        if self.n == 0:
            self.lo = self.hi = self.first = v
        elif v < self.lo:
            self.lo = v
        elif v > self.hi:
            self.hi = v
        self.total += v
        self.n += 1
        self.last = v

    def report(self):
        if not self.n:
            return None
        return {"min": tidy(self.lo), "mean": tidy(self.total / self.n), "max": tidy(self.hi),
                "start": tidy(self.first), "end": tidy(self.last)}


# ---------------------------------------------------------------------- one recording

class Recording:
    """Everything recorded about one car on one track."""

    def __init__(self, recorder, values, participant):
        self.rec = recorder
        layout = recorder.layout
        self.started = datetime.datetime.now()
        self.t0 = time.monotonic()
        self.car = values["mCarName"]
        self.car_class = values["mCarClassName"]
        self.track = values["mTrackLocation"]
        self.layout_name = values["mTrackVariation"]
        self.folder = os.path.join(RECORDINGS_DIR, f"{self.started:%Y-%m-%d_%H%M%S}_{safe_name(self.car)}_"
                                                   f"{safe_name(self.track)}")
        os.makedirs(self.folder, exist_ok=True)
        self.names = recorder.channel_names
        self.numeric = [not layout.by_name[n].string for n in self.names]
        self.first_values = [values[n] for n in self.names]
        self.changed = [False] * len(self.names)
        self.total = [Stats() if num else None for num in self.numeric]
        self.extra = ["speed_kph"]
        self.extra_total = [Stats()]
        # Samples go to a scratch file holding every column; the constant ones are dropped at the end
        self.raw_path = os.path.join(self.folder, "telemetry_all_columns.tmp.csv")
        self.raw_file = open(self.raw_path, "w", newline="", encoding="utf-8")
        self.writer = csv.writer(self.raw_file)
        self.writer.writerow(["t", "lap", "lap_dist", "sector", "position"] + self.extra + self.names)
        self.samples = 0
        self.laps = []
        self.lap = None
        self.pending_lap = None
        self.gears = {}           # gear -> {"max_kph", "max_rpm", "upshift_rpm": [...]}
        self.last_gear = None
        self.last_rpm = None
        self.changes = []
        self.change_counts = {}
        self.last_state = {}
        self.markers = []
        self.other_cars = {}
        self.weather_start = {k: tidy(values.get(k)) for k in ("mAmbientTemperature", "mTrackTemperature",
                                                                "mRainDensity", "mWindSpeed")}
        self.session_state = layout.enum_name("Type#2", values["mSessionState"])
        self._start_lap(values, participant)

    # ------------------------------------------------------------------ samples

    def add(self, values, participant, t):
        self.samples += 1
        row = []
        for i, name in enumerate(self.names):
            v = values[name]
            if not self.changed[i] and v != self.first_values[i]:
                self.changed[i] = True
            if self.numeric[i]:
                fv = float(v)
                if not math.isnan(fv):
                    self.total[i].add(fv)
                    self.lap["stats"][i].add(fv)
            row.append(tidy(v))
        speed_kph = values["mSpeed"] * 3.6
        self.extra_total[0].add(speed_kph)
        self.lap["extra"][0].add(speed_kph)
        self.writer.writerow([round(t, 3), participant["mCurrentLap"], tidy(participant["mCurrentLapDistance"]),
                              participant["mCurrentSector"], participant["mRacePosition"], tidy(speed_kph)] + row)
        self._track_lap(values, participant, t)
        self._track_gears(values, speed_kph)
        self._track_states(values, t, participant["mCurrentLap"])

    def _start_lap(self, values, participant, t=0.0):
        self.lap = {"lap": participant["mCurrentLap"], "t_start": t, "start_dist": participant["mCurrentLapDistance"],
                    "invalid": False, "pit": False, "sector": participant["mCurrentSector"], "splits": [],
                    "fuel_start": values["mFuelLevel"] * values["mFuelCapacity"],
                    "stats": [Stats() if num else None for num in self.numeric], "extra": [Stats()],
                    "last_lap_before": values["mLastLapTime"]}

    def _track_lap(self, values, participant, t):
        lap = self.lap
        if values["mLapInvalidated"] and t - lap["t_start"] > 1.0:  # the flag of the lap just ended can linger
            lap["invalid"] = True
        if values["mPitMode"] != 0:
            lap["pit"] = True
        if participant["mCurrentSector"] != lap["sector"]:
            lap["sector"] = participant["mCurrentSector"]
            if participant["mCurrentLap"] == lap["lap"] and values["mCurrentTime"] > 0:
                lap["splits"].append(tidy(values["mCurrentTime"], 6))
        if self.pending_lap and values["mLastLapTime"] != self.pending_lap["last_lap_before"]:
            self.pending_lap["time"] = values["mLastLapTime"]
            self.pending_lap = None
        elif self.pending_lap and t - self.pending_lap["ended_at"] > 5:
            self.pending_lap = None
        if participant["mCurrentLap"] != lap["lap"]:
            fuel_end = values["mFuelLevel"] * values["mFuelCapacity"]
            done = self._finish_lap(lap, fuel_end, values)
            done["ended_at"] = t
            if done["time"] is None:
                self.pending_lap = done
            self._start_lap(values, participant, t)

    def _finish_lap(self, lap, fuel_end, values):
        complete = lap["start_dist"] < 50
        last = values["mLastLapTime"]
        entry = {"lap": lap["lap"], "time": last if last > 0 and last != lap["last_lap_before"] else None,
                 "valid": not lap["invalid"], "pit_lane_used": lap["pit"], "complete": complete,
                 "sector_splits": lap["splits"], "fuel_used_l": tidy(lap["fuel_start"] - fuel_end, 4),
                 "last_lap_before": lap["last_lap_before"], "stats": lap["stats"], "extra": lap["extra"]}
        self.laps.append(entry)
        return entry

    def _track_gears(self, values, speed_kph):
        gear, rpm = values["mGear"], values["mRpm"]
        g = self.gears.setdefault(gear, {"max_kph": 0.0, "max_rpm": 0.0, "upshift_rpm": []})
        g["max_kph"] = max(g["max_kph"], speed_kph)
        g["max_rpm"] = max(g["max_rpm"], rpm)
        if self.last_gear is not None and gear == self.last_gear + 1 and self.last_gear > 0:
            self.gears[self.last_gear]["upshift_rpm"].append(self.last_rpm)
        self.last_gear, self.last_rpm = gear, rpm

    def _track_states(self, values, t, lap):
        for name in self.rec.state_names:
            v = values[name]
            old = self.last_state.get(name)
            if name in self.last_state and v != old:
                n = self.change_counts.get(name, 0)
                if n < MAX_CHANGES_PER_FIELD and len(self.changes) < MAX_CHANGES:
                    leaf = self.rec.layout.by_name[name]
                    entry = {"t": round(t, 2), "lap": lap, "field": name, "from": tidy(old), "to": tidy(v)}
                    if leaf.enum:
                        entry["from_name"] = self.rec.layout.enum_name(leaf.enum, old)
                        entry["to_name"] = self.rec.layout.enum_name(leaf.enum, v)
                    self.changes.append(entry)
                self.change_counts[name] = n + 1
            self.last_state[name] = v

    def note_other_cars(self, everything, viewed):
        for i in range(max(0, min(everything["mNumParticipants"], ams2_layout_participants(self.rec.layout)))):
            p = f"mParticipantInfo[{i}]."
            if not everything[p + "mIsActive"] or i == viewed:
                continue
            name = everything[p + "mName"]
            car = self.other_cars.setdefault(name, {"name": name, "top_speed_kph": 0.0})
            car["car"] = everything[f"mCarNames[{i}]"]
            car["class"] = everything[f"mCarClassNames[{i}]"]
            best = everything[f"mFastestLapTimes[{i}]"]
            if best > 0:
                car["best_lap"] = tidy(best, 6)
                car["best_lap_text"] = lap_time_text(best)
            car["laps_completed"] = everything[p + "mLapsCompleted"]
            car["top_speed_kph"] = max(car["top_speed_kph"], everything[f"mSpeeds[{i}]"] * 3.6)
            car["position"] = everything[p + "mRacePosition"]

    def mark(self, text, t, lap):
        self.markers.append({"t": round(t, 2), "lap": lap, "note": text})

    # ------------------------------------------------------------------ finishing

    def finish(self, values, notes):
        """Writes car_report.json and telemetry.csv. Returns the folder."""
        layout = self.rec.layout
        if self.pending_lap and values and values["mLastLapTime"] != self.pending_lap["last_lap_before"]:
            self.pending_lap["time"] = values["mLastLapTime"]
        self.raw_file.close()
        keep = [i for i, c in enumerate(self.changed) if c]
        self._write_csv(keep)

        def doc(name):
            return layout.by_name[name].doc or None

        channels = {}
        for i in keep:
            name = self.names[i]
            leaf = layout.by_name[name]
            entry = {"doc": doc(name)}
            if leaf.enum:
                entry["enum"] = leaf.enum
            if self.numeric[i] and self.total[i].report():
                r = self.total[i].report()
                entry.update(min=r["min"], mean=r["mean"], max=r["max"])
            channels[name] = entry
        channels["speed_kph"] = dict({"doc": "mSpeed in km/h (added by the tester)"},
                                     **{k: v for k, v in self.extra_total[0].report().items()
                                        if k in ("min", "mean", "max")})
        constants = {}
        for i, name in enumerate(self.names):
            if not self.changed[i]:
                leaf = layout.by_name[name]
                value = tidy(self.first_values[i])
                if leaf.enum:
                    constants[name] = {"value": value, "meaning": layout.enum_name(leaf.enum, self.first_values[i]),
                                       "doc": leaf.doc or None}
                else:
                    constants[name] = {"value": value, "doc": leaf.doc or None}

        if self.lap and self.lap["extra"][0].n:  # the lap under way when the recording stopped
            self._finish_lap(self.lap, values["mFuelLevel"] * values["mFuelCapacity"] if values else
                             self.lap["fuel_start"], values or {"mLastLapTime": self.lap["last_lap_before"]})
            self.laps[-1].update(time=None, unfinished=True)
        self._write_lap_stats(keep)
        laps = []
        for lap in self.laps:
            stats = {self.names[i]: lap["stats"][i].report() for i in keep
                     if self.numeric[i] and lap["stats"][i] and lap["stats"][i].n
                     and self.names[i].startswith(KEY_LAP_CHANNELS)}
            stats["speed_kph"] = lap["extra"][0].report()
            laps.append({"lap": lap["lap"], "time": tidy(lap["time"], 6) if lap["time"] else None,
                         "time_text": lap_time_text(lap["time"]), "valid": lap["valid"],
                         "complete_lap_recorded": lap["complete"] and not lap.get("unfinished"),
                         "pit_lane_used": lap["pit_lane_used"],
                         "unfinished_when_recording_stopped": lap.get("unfinished", False),
                         "sector_splits": lap["sector_splits"], "fuel_used_l": lap["fuel_used_l"],
                         "key_stats": stats})
        timed = [lap for lap in laps if lap["time"] and lap["valid"] and lap["complete_lap_recorded"]
                 and not lap["pit_lane_used"]]
        best = min(timed, key=lambda lap: lap["time"]) if timed else None

        gears = {}
        for gear in sorted(self.gears):
            g = self.gears[gear]
            ups = sorted(g["upshift_rpm"])
            gears[str(gear)] = {"max_speed_kph": tidy(g["max_kph"], 4), "max_rpm": tidy(g["max_rpm"], 5),
                                "upshifts": len(ups), "upshift_rpm_median": tidy(ups[len(ups) // 2], 5) if ups else None,
                                "upshift_rpm_range": [tidy(ups[0], 5), tidy(ups[-1], 5)] if ups else None}

        ended = datetime.datetime.now()
        report = {
            "readme": README,
            "recording": {"sim": "Automobilista 2", "tool": "BAD AI car tester", "tool_version": TOOL_VERSION,
                          "started": self.started.isoformat(timespec="seconds"),
                          "ended": ended.isoformat(timespec="seconds"),
                          "seconds_on_track": round(time.monotonic() - self.t0 - self.rec.paused_for(self), 1),
                          "sample_rate_hz": self.rec.rate_hz, "samples": self.samples,
                          "session": self.session_state, "notes": notes or None, "markers": self.markers},
            "shared_memory": self.rec.memory_report(),
            "car": self._car_summary(constants, channels),
            "track": {"location": self.track, "variation": self.layout_name,
                      "name": (values or {}).get("mTranslatedTrackLocation") or None,
                      "length_m": tidy((values or {}).get("mTrackLength")),
                      "sectors": (values or {}).get("mNumSectors"),
                      "weather_at_start": self.weather_start,
                      "weather_at_end": {k: tidy((values or {}).get(k)) for k in self.weather_start}},
            "best_lap": {"lap": best["lap"], "time": best["time"], "time_text": best["time_text"]} if best else None,
            "laps": laps,
            "gears": gears,
            "constant_fields": constants,
            "channels": channels,
            "state_changes": self.changes,
            "state_changes_total": self.change_counts,
            "other_cars": sorted(({k: tidy(v, 6) if isinstance(v, float) else v for k, v in car.items()}
                                  for car in self.other_cars.values()),
                                 key=lambda c: c.get("best_lap") or 1e9),
            "enums": layout.enums_for_report(),
        }
        with open(os.path.join(self.folder, "car_report.json"), "w", encoding="utf-8") as f:
            json.dump(report, f, indent=1, ensure_ascii=False)
        with open(os.path.join(self.folder, "ask_claude.txt"), "w", encoding="utf-8") as f:
            f.write(claude_prompt(self.car, self.car_class, self.track, self.layout_name))
        return self.folder

    def _write_lap_stats(self, keep):
        """lap_stats.csv: min/mean/max/start/end of every changing value on every lap."""
        with open(os.path.join(self.folder, "lap_stats.csv"), "w", newline="", encoding="utf-8") as f:
            out = csv.writer(f)
            out.writerow(["lap", "lap_time", "valid", "pit_lane_used", "complete_lap_recorded", "channel",
                          "min", "mean", "max", "start", "end"])
            for lap in self.laps:
                head = [lap["lap"], tidy(lap["time"], 6) if lap["time"] else "", int(lap["valid"]),
                        int(lap["pit_lane_used"]), int(lap["complete"] and not lap.get("unfinished"))]
                rows = [(self.names[i], lap["stats"][i]) for i in keep if self.numeric[i] and lap["stats"][i].n]
                rows.append(("speed_kph", lap["extra"][0]))
                for name, st in rows:
                    r = st.report()
                    out.writerow(head + [name, r["min"], r["mean"], r["max"], r["start"], r["end"]])

    def _car_summary(self, constants, channels):
        def seen(name):
            if name in constants:
                return [constants[name]["value"]]
            ch = channels.get(name)
            return [ch.get("min"), ch.get("max")] if ch else None
        drs = self.last_state.get("mDrsState", 0) | self._ever_or("mDrsState")
        compounds = sorted({c for w in ("front_left", "front_right", "rear_left", "rear_right")
                            for c in self._values_seen(f"mTyreCompound.{w}") if c})
        return {
            "name": self.car, "class": self.car_class,
            "max_rpm": seen("mMaxRPM"), "fuel_capacity_l": seen("mFuelCapacity"), "gears": seen("mNumGears"),
            "tyre_compounds_seen": compounds,
            "has_drs": bool(drs & 1),
            "has_ers": any(v not in (0, None) for v in self._values_seen("mErsDeploymentMode")),
            "has_launch_control": any(v not in (-1, None) for v in self._values_seen("mLaunchStage")),
            "abs_settings_seen": self._values_seen("mAntiLockSetting"),
            "tc_settings_seen": self._values_seen("mTractionControlSetting"),
            "ers_modes_seen": [self.rec.layout.enum_name("Type#15", v) for v in self._values_seen("mErsDeploymentMode")],
            "brake_bias": seen("mBrakeBias"),
            "boost_amount": seen("mBoostAmount"),
            "turbo_boost_pressure": seen("mTurboBoostPressure"),
        }

    def _values_seen(self, name):
        if name not in self.rec.layout.by_name:
            return []
        i = self.names.index(name) if name in self.names else None
        out = {self.first_values[i]} if i is not None else set()
        out |= {c["to"] for c in self.changes if c["field"] == name}
        return sorted(out, key=lambda v: (str(type(v)), v))

    def _ever_or(self, name):
        out = 0
        for v in self._values_seen(name):
            out |= int(v or 0)
        return out

    def _write_csv(self, keep):
        path = os.path.join(self.folder, "telemetry.csv")
        fixed = 6  # t, lap, lap_dist, sector, position, speed_kph
        cols = list(range(fixed)) + [fixed + i for i in keep]
        with open(self.raw_path, newline="", encoding="utf-8") as src, \
                open(path, "w", newline="", encoding="utf-8") as dst:
            out = csv.writer(dst)
            for row in csv.reader(src):
                out.writerow([row[c] for c in cols])
        os.remove(self.raw_path)


def claude_prompt(car, car_class, track, variation):
    return (
        f"Attached is car_report.json, recorded from Automobilista 2's shared memory while I drove the {car} "
        f"({car_class}) at {track} {variation}. It is a car we are adding for the new season. lap_stats.csv (every "
        f"value, per lap) and telemetry.csv (every sample) are attached too if they fit.\n\n"
        "Read the readme field first, then tell me:\n"
        "1. What the car is and what it has: gears, rev limit and shift points, fuel capacity, DRS, ERS, boost, "
        "launch control, ABS and traction control settings, tyre compounds.\n"
        "2. Its pace: best lap and sector splits, top speed, the speed reached in each gear, and how it compares "
        "with the other cars in the session.\n"
        "3. How the tyres, brakes and engine behave over the laps: temperatures, pressures and wear, and fuel used "
        "per lap with how many laps a full tank lasts.\n"
        "4. Anything unusual, or anything that looks like a data problem.\n"
        "5. Which shared memory values stay unset or zero for this car, so I know what the commentary and the race "
        "engineer can and cannot rely on for it.\n"
    )


def ams2_layout_participants(layout):
    return layout.constants.get("STORED_PARTICIPANTS_MAX", 64)


# ---------------------------------------------------------------------- the recorder

class Recorder:
    """Reads the game in a thread while recording. status() tells the window what is going on."""

    def __init__(self, rate_hz=20, notes=lambda: ""):
        self.layout, self.header_note = ams2_layout.load()
        self.rate_hz = rate_hz
        self.notes = notes
        self.memory = SharedMemory(self.layout)
        own = [l for l in self.layout.leaves if l.participant is None and l.field not in SKIP]
        self.own_leaves = own
        self.channel_names = [l.name for l in own]
        self.state_names = [l.name for l in own
                            if (l.string or l.fmt in "?iIbBhH") and l.field not in NOT_STATE_CHANGES
                            and not l.name.startswith(NOT_STATE_PREFIXES)]
        self.read_own = _reader(self.layout, own)
        self.read_all = _reader(self.layout, self.layout.leaves)
        self.thread = None
        self.stop_event = threading.Event()
        self.lock = threading.Lock()
        self.recording = None
        self.finished = []         # folders written this run
        self.game = {}
        self.state = "Stopped"
        self.error = None
        self.tail_note = None
        self._paused = {}          # recording -> seconds spent off track
        self._pause_start = None
        self._participant_readers = {}

    # ------------------------------------------------------------------ control

    def start(self):
        if self.busy():
            return
        self.stop_event.clear()
        self.error = None
        self.thread = threading.Thread(target=self._run, daemon=True)
        self.thread.start()

    def stop(self):
        """Asks the reading thread to stop; it writes the files on its way out (see busy())."""
        self.stop_event.set()

    def busy(self):
        return bool(self.thread and self.thread.is_alive())

    def mark(self, text):
        with self.lock:
            rec = self.recording
            if rec:
                rec.mark(text, time.monotonic() - rec.t0, self.game.get("lap"))
                return True
        return False

    def status(self):
        with self.lock:
            rec = self.recording
            info = dict(self.game)
            info.update(state=self.state, error=self.error, finished=list(self.finished))
            if rec:
                info.update(folder=rec.folder, samples=rec.samples, laps=len(rec.laps),
                            seconds=time.monotonic() - rec.t0,
                            best=min((l["time"] for l in rec.laps if l.get("time") and l["valid"] and l["complete"]
                                      and not l["pit_lane_used"]), default=None),
                            last=next((l["time"] for l in reversed(rec.laps) if l.get("time")), None))
            return info

    def paused_for(self, rec):
        return self._paused.get(id(rec), 0.0)

    def memory_report(self):
        values = self.game.get("_raw_header", {})
        report = {"header_file": self.layout.path, "header_source": self.header_note,
                  "header_version": self.layout.version, "game_version": values.get("mVersion"),
                  "game_build": values.get("mBuildVersionNumber"),
                  "layout_bytes": self.layout.size, "mapped_bytes": self.memory.mapped,
                  "fields_recorded": len(self.channel_names)}
        warnings = []
        if values.get("mVersion") not in (None, self.layout.version):
            warnings.append(f"The game reports shared memory version {values.get('mVersion')} but the header is "
                            f"version {self.layout.version}: some values may be wrong.")
        if self.tail_note:
            warnings.append(self.tail_note)
        report["warnings"] = warnings
        return report

    # ------------------------------------------------------------------ the loop

    def _run(self):
        period = 1.0 / self.rate_hz
        next_tick = time.monotonic()
        last_others = 0.0
        values = None
        try:
            while not self.stop_event.is_set():
                now = time.monotonic()
                if now < next_tick:
                    time.sleep(min(next_tick - now, 0.05))
                    continue
                next_tick = max(next_tick + period, now - period)
                if not self.memory.open():
                    self._set_state("Waiting for AMS2 - start the game and get in the car")
                    time.sleep(1)
                    continue
                raw = self.memory.read()
                values = self.read_own(raw)
                self._check_tail_once(values)
                viewed = struct_int(raw, self.layout, "mViewedParticipantIndex")
                driving = values["mGameState"] == GAME_PLAYING and values["mPitMode"] != PIT_MODE_IN_GARAGE \
                    and 0 <= viewed < ams2_layout_participants(self.layout) and values["mCarName"]
                participant = self._participant(raw, viewed) if driving else None
                self._note_game(values, participant)
                if not driving:
                    self._off_track(values)
                    continue
                self._on_track()
                with self.lock:
                    rec = self.recording
                    if rec and (rec.car != values["mCarName"] or rec.track != values["mTrackLocation"]):
                        self._finish_current(values)
                        rec = None
                    if rec is None:
                        rec = self.recording = Recording(self, values, participant)
                        self._paused[id(rec)] = 0.0
                    t = now - rec.t0
                    rec.add(values, participant, t)
                    if now - last_others >= 1.0:
                        rec.note_other_cars(self.read_all(raw), viewed)
                        last_others = now
                    self.state = "Recording"
        except Exception as e:
            self.error = f"{type(e).__name__}: {e}"
        finally:
            with self.lock:
                try:
                    self._finish_current(values)
                except Exception as e:
                    self.error = f"Could not write the recording: {type(e).__name__}: {e}"
                self.state = "Stopped"
            self.memory.close()

    def _participant(self, raw, index):
        """The viewed car's own entry in mParticipantInfo (lap, lap distance, sector, position)."""
        if index not in self._participant_readers:
            prefix = f"mParticipantInfo[{index}]."
            leaves = [l for l in self.layout.leaves if l.name.startswith(prefix)]
            self._participant_readers[index] = (_reader(self.layout, leaves), len(prefix))
        reader, cut = self._participant_readers[index]
        return {k[cut:]: v for k, v in reader(raw).items()}

    def _note_game(self, values, participant):
        with self.lock:
            self.game = {"car": values["mCarName"], "class": values["mCarClassName"],
                         "track": values["mTrackLocation"], "variation": values["mTrackVariation"],
                         "game_state": self.layout.enum_name("Type#1", values["mGameState"]),
                         "session": self.layout.enum_name("Type#2", values["mSessionState"]),
                         "speed_kph": values["mSpeed"] * 3.6, "gear": values["mGear"], "rpm": values["mRpm"],
                         "lap": participant["mCurrentLap"] if participant else None,
                         "_raw_header": {"mVersion": values["mVersion"],
                                         "mBuildVersionNumber": values["mBuildVersionNumber"]}}

    def _off_track(self, values):
        state = values["mGameState"]
        if state == GAME_PLAYING and values["mPitMode"] == PIT_MODE_IN_GARAGE:
            text = "In the garage - recording resumes when you drive out"
        else:
            text = f"Waiting - the game is {self.layout.enum_name('Type#1', state) or state}"
        self._set_state(text)
        if self._pause_start is None:
            self._pause_start = time.monotonic()

    def _on_track(self):
        if self._pause_start is not None and self.recording:
            self._paused[id(self.recording)] = self._paused.get(id(self.recording), 0.0) + \
                time.monotonic() - self._pause_start
        self._pause_start = None

    def _set_state(self, text):
        with self.lock:
            self.state = text

    def _finish_current(self, values):
        rec = self.recording
        if rec is None:
            return
        self.recording = None
        if rec.samples < self.rate_hz * 3:  # a few seconds at most: nothing worth keeping
            rec.raw_file.close()
            try:
                os.remove(rec.raw_path)
                os.rmdir(rec.folder)
            except OSError:
                pass
            return
        self.finished.append(rec.finish(values, self.notes()))

    def _check_tail_once(self, values):
        if self.tail_note is not None:
            return
        tail = self.memory.tail()
        used = tail.rstrip(b"\0")
        if used:
            self.tail_note = (f"The game writes {len(used)} bytes past the end of the header's layout "
                              f"({self.layout.size} bytes): the game may have added fields the header does not "
                              f"describe yet. First bytes: {used[:64].hex(' ')}")
        else:
            self.tail_note = ""


def struct_int(raw, layout, name):
    leaf = layout.by_name[name]
    return int.from_bytes(raw[leaf.offset:leaf.offset + 4], "little", signed=leaf.fmt == "i")


def _reader(layout, leaves):
    """A function raw -> {name: value} for just these leaves."""
    import struct
    order = sorted(leaves, key=lambda l: l.offset)
    fmt, pos = ["<"], 0
    for leaf in order:
        if leaf.offset > pos:
            fmt.append(f"{leaf.offset - pos}x")
        fmt.append(leaf.fmt)
        pos = leaf.offset + leaf.size
    packer = struct.Struct("".join(fmt))
    names = [l.name for l in order]
    strings = {l.name for l in order if l.string}

    def read(raw):
        out = dict(zip(names, packer.unpack_from(raw)))
        for n in strings:
            out[n] = out[n].split(b"\0", 1)[0].decode("utf-8", errors="replace").strip()
        return out
    return read
