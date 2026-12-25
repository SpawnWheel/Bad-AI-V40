import tkinter as tk
from tkinter import ttk, messagebox, filedialog, simpledialog
import json
import sys
import os
import threading
import time
from datetime import datetime, timedelta
from pynput.keyboard import Controller, Key, Listener
import pydirectinput
import pygetwindow as gw

APP_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, APP_DIR) # camera_gemini.py
sys.path.insert(0, os.path.join(APP_DIR, "Logger_AMS2")) # The shared memory layout lives with the AMS2 logger
import camera_gemini
import incidents
import racefiles
import obs_sync
import mmap
from ctypes import sizeof as ctypes_size
try:
    from ams2_logger import SharedMemory as AMS2SharedMemory, SHARED_MEMORY_NAME as AMS2_SHM_NAME
except Exception: # The controller still works without it, on the assumed Sim Green Flag
    AMS2SharedMemory = None
import winsound
import wave
import struct
import math
import re

# AMS2 replays play from a few seconds before the start (the replay lead-in); the lights almost always go green
# 6 s in. Used only until the replay's race clock (mCurrentTime, 0 at the green flag) can be read.
DEFAULT_SIM_GF = "00:00:06"
REPLAY_GAME_STATES = (6, 7) # mGameState: replay in the session, replay from the main menu
RACE_STATE_RACING = 2
CLOCK_DRIFT = 0.1 # Seconds the sequence clock may stray from the replay's race clock before it is corrected
CLOCK_JUMP = 1.0 # A bigger move than this is the replay being paused, scrubbed or sped up: logged, video re-marked


def hms(seconds):
    seconds = max(0, int(seconds))
    return f"{seconds//3600:02}:{(seconds%3600)//60:02}:{seconds%60:02}"


# AMS2's replay camera keys (1-8 on the main keyboard). Each key goes straight to its camera, so a change is one
# press, with no cycling through the others. "inside" cameras are on or in the car: Cockpit, Roof, Bonnet and
# Bumper look much alike, and Onboard steps through the onboard views by itself. The director never cuts straight
# from one inside camera to another. Chase (2) is never used.
CAMERAS = {
    "Trackside": "external", # The TV camera
    "Cockpit": "inside",
    "Roof": "inside",
    "Bonnet": "inside",
    "Bumper": "inside",
    "Onboard": "inside",
}
# All (8) is the game's own camera picker: on a driver change it moves to another camera by itself. A button
# for the user, not a shot for the AI.
MANUAL_CAMERAS = ["All"]
DEFAULT_CAMERA_KEYS = {"Cockpit": "1", "Roof": "3", "Bonnet": "4", "Bumper": "5", "Onboard": "6",
                       "Trackside": "7", "All": "8"}
FALLBACK_CAMERA = "Trackside"
ONBOARD_CAMERA = "Onboard"
COCKPIT_CAMERA = "Cockpit" # The view sim racers know: the one inside camera that may stay up for longer
ONBOARD_MAX_HOLD = 15 # Seconds: Onboard keeps moving between views, so it never stays up longer
START_TRACKSIDE = 60 # Seconds from the first shot that stay on Trackside: the opening laps are all TV


def is_inside(camera):
    return CAMERAS.get(camera) == "inside"


def driver_key(name):
    """A driver's name for matching: 'Joao Rosate  (AI)' in the race log may come back as 'Joao Rosate' from Gemini."""
    return " ".join(re.sub(r"\(AI\)", " ", name or "", flags=re.I).split()).lower()


def timecode_seconds(tc):
    h, m, s = map(int, (tc or "0:0:0").split(":"))
    return h * 3600 + m * 60 + s


def enforce_camera_rules(sequence, enabled=None, crashes=None, fights=None):
    """Applies the cutting rules (as the RaceRoom controller does) to a sequence:
    - the race starts on P1, and the opening START_TRACKSIDE seconds are all on Trackside;
    - a crash is shown on Trackside;
    - a camera that isn't ticked (or isn't an AMS2 camera) becomes Trackside;
    - never cut straight from one inside camera to another: go through Trackside;
    - every driver change also changes the camera (Trackside -> Trackside jumps between cars), except in the
      opening minute and onto a crash or a fight, which stay on Trackside;
    - Onboard is never held for more than ONBOARD_MAX_HOLD seconds.
    Entries without a camera (older sequences) only switch driver and get no camera rules.

    crashes: [(start, end, {driver names})] of the race's major incidents: a shot on one of those cars while it
    happens is on Trackside, as is any shot the incident cuts added.
    fights: incidents.fight_moments() of the race: a Trackside shot with a pass or side by side in it stays there.
    Returns the fixed sequence and a list of the changes made.
    """
    allowed = {c for c in (enabled or CAMERAS) if c in CAMERAS} | {FALLBACK_CAMERA}
    inside = [c for c in CAMERAS if c in allowed and is_inside(c)]
    uses = {c: 0 for c in inside}

    def fresh_inside(exclude=None):
        """The inside camera used least so far, to keep the mix varied."""
        pool = [c for c in inside if c != exclude]
        return min(pool, key=lambda c: uses[c]) if pool else None

    seq = sorted((dict(item) for item in sequence), key=lambda item: timecode_seconds(item["timecode"]))
    times = [timecode_seconds(item["timecode"]) for item in seq]
    race_start = times[0] if times else 0
    changes = []

    def crash_shot(i):
        if seq[i].get("incident"):
            return True
        shot_end = times[i + 1] if i + 1 < len(seq) else float("inf")
        return any(seq[i].get("driver") in names and times[i] < until and shot_end > begin
                   for begin, until, names in crashes or [])

    def fight_shot(i):
        shot_end = times[i + 1] if i + 1 < len(seq) else float("inf")
        return any(begin < shot_end and until > times[i]
                   for begin, _, until in (fights or {}).get(seq[i].get("driver"), []))

    # The race starts on the leader (a crash at the lights still gets its cut: playback starts on P1 anyway)
    first = seq[0] if seq else {}
    if first.get("position") is not None and str(first["position"]) != "1" and not first.get("incident"):
        leader = next((item.get("driver") for item, t in zip(seq, times)
                       if str(item.get("position")) == "1" and t < race_start + START_TRACKSIDE), "P1")
        changes.append(f"{first['timecode']}: the race starts on P1 ({leader}), not {first.get('driver')} "
                       f"(P{first['position']})")
        seq[0] = dict(first, driver=leader, position=1)

    fixed = []
    previous, previous_driver = None, None
    for i, item in enumerate(seq):
        camera = item.get("camera")
        driver = item.get("driver")
        tc = item.get("timecode")
        tv_only = None
        if camera:
            if camera not in allowed:
                changes.append(f"{tc}: camera '{camera}' isn't in use -> {FALLBACK_CAMERA}")
                camera = FALLBACK_CAMERA
            if times[i] < race_start + START_TRACKSIDE:
                tv_only = "the opening minute"
            elif crash_shot(i):
                tv_only = "a crash"
            elif camera == FALLBACK_CAMERA and (item.get("keep") or fight_shot(i)):
                tv_only = "a fight"
                item["keep"] = tv_only # So it stays when the saved plan is loaded, which runs these rules again
            if tv_only and camera != FALLBACK_CAMERA:
                changes.append(f"{tc}: {camera} in {tv_only} -> {FALLBACK_CAMERA}")
                camera = FALLBACK_CAMERA
            if camera == previous and driver == previous_driver and not item.get("incident"):
                continue # The same shot again: nothing to change
        if camera and previous and is_inside(previous) and is_inside(camera):
            # On the same car too: staying on the first one made one long inside shot out of two
            changes.append(f"{tc}: {previous} -> {camera} is inside to inside -> {FALLBACK_CAMERA}")
            camera = FALLBACK_CAMERA
        if camera and camera == previous and driver != previous_driver and not is_inside(camera) and not tv_only:
            swap = fresh_inside()
            if swap:
                changes.append(f"{tc}: {camera} -> {camera} on a new driver -> {swap}")
                camera = swap
        if camera:
            item["camera"] = camera
            previous = camera
            if camera in uses:
                uses[camera] += 1
        previous_driver = driver
        fixed.append(item)

    for i, item in enumerate(fixed):
        if item.get("camera") != ONBOARD_CAMERA:
            continue
        end = timecode_seconds(fixed[i + 1]["timecode"]) if i + 1 < len(fixed) else None
        held = None if end is None else end - timecode_seconds(item["timecode"])
        if held is not None and held <= ONBOARD_MAX_HOLD:
            continue
        swap = fresh_inside(exclude=ONBOARD_CAMERA)
        how_long = "to the end" if held is None else f"{held}s"
        if swap:
            changes.append(f"{item['timecode']}: {ONBOARD_CAMERA} held {how_long} (over {ONBOARD_MAX_HOLD}s) -> {swap}")
            item["camera"] = swap
            uses[swap] += 1
        else:
            changes.append(f"{item['timecode']}: {ONBOARD_CAMERA} held {how_long} (over {ONBOARD_MAX_HOLD}s), "
                           "but no other inside camera is ticked")
    return fixed, changes

# Disable pydirectinput's safety pause and failsafe
pydirectinput.PAUSE = 0.01
pydirectinput.FAILSAFE = False

class AMS2CameraController:
    def __init__(self, root):
        self.root = root
        self.root.title("AMS2 Camera Controller")
        self.root.geometry("400x1000")
        self.root.attributes("-topmost", True)
        
        self.keyboard = Controller()
        self.config_file = "config_ams2.json"
        self.data = self.load_config()
        
        self.target_window_name = tk.StringVar()
        self.status_msg = tk.StringVar(value="Ready")
        
        self.sequence_data = None
        self.is_playing_sequence = False
        self.logic_lock = threading.Lock()
        
        # Playback Timing
        self.playback_start_time = datetime.now()
        self.time_offset = tk.DoubleVar(value=0.0)
        self.timer_display = tk.StringVar(value="00:00:00")
        self.next_change = None # (sequence second, description) of the camera change coming up

        self.current_driver = None
        self.current_position = None # The race position current_driver was selected at
        self.current_camera = None # The game never reports it: the last camera key pressed
        self.camera_display = tk.StringVar(value="Camera: (unknown)")
        self.is_paused = False
        self.pause_start_time = None
        
        self.session_log_filename = None
        self.shm = None # AMS2's shared memory, opened when a sequence plays
        
        # Pre-loaded input file from launcher
        self.preloaded_input_file = None
        if len(sys.argv) > 1 and os.path.exists(sys.argv[1]):
            self.preloaded_input_file = sys.argv[1]
        elif os.environ.get("R3E_INPUT_FILE") and os.path.exists(os.environ.get("R3E_INPUT_FILE")):
            self.preloaded_input_file = os.environ.get("R3E_INPUT_FILE")
        
        self.setup_ui()
        self.refresh_windows()
        self._read_log_green_flag()
        
        # Global listener for Space (Pause)
        self.global_listener = Listener(on_press=self._on_global_key)
        self.global_listener.start()
        
        self.root.protocol("WM_DELETE_WINDOW", self.on_closing)

    def _on_global_key(self, key):
        if key == Key.space:
            if self.is_playing_sequence:
                self.root.after(0, self.toggle_pause)

    def toggle_pause(self):
        if not self.is_playing_sequence: return
        
        self.is_paused = not self.is_paused
        if self.is_paused:
            self.pause_start_time = datetime.now()
            self.log_message("Paused")
            self.status_msg.set("PAUSED (Space to Resume)")
            self.recorder.pause() # The video stops too, so the video offset holds after the pause
        else:
            if self.pause_start_time:
                pause_duration = datetime.now() - self.pause_start_time
                self.playback_start_time += pause_duration
            self.log_message("Resumed")
            self.status_msg.set("Running...")
            self.recorder.resume()

    def on_closing(self):
        self.is_playing_sequence = False
        if hasattr(self, 'global_listener'):
            self.global_listener.stop()
        self.recorder.close()
        if self.shm is not None:
            self.shm.close()
        self.root.destroy()

    def load_config(self):
        defaults = {
            "settings": {
                "hold_time": 0.05,
                "step_gap": 0.05,
                "max_participants": 32,
                "auto_sync_replay": True, # Correct the offset from the AMS2 replay clock once past the green
                "camera_keys": dict(DEFAULT_CAMERA_KEYS),
                "camera_delay": 0.02, # Seconds from selecting a new driver to pressing its camera key
                "gemini_model": camera_gemini.DEFAULT_MODEL,
                "gemini_thinking_level": camera_gemini.DEFAULT_THINKING,
                "api_key": ""
            },
            "cameras": {name: True for name in CAMERAS}, # Ticked: offered to Gemini
        }
        cfg = {}
        if os.path.exists(self.config_file):
            try:
                with open(self.config_file, "r", encoding="utf-8") as f:
                    cfg = json.load(f)
            except: pass
        settings = {**defaults["settings"], **cfg.get("settings", {})}
        settings["camera_keys"] = {**DEFAULT_CAMERA_KEYS, **settings.get("camera_keys", {})}
        cameras = {**defaults["cameras"], **cfg.get("cameras", {})}
        cameras[FALLBACK_CAMERA] = True # Always in use: the start, incidents and every way out of an inside camera
        return {"settings": settings, "cameras": {k: v for k, v in cameras.items() if k in CAMERAS}}

    def save_config(self):
        with open(self.config_file, "w", encoding="utf-8") as f:
            json.dump(self.data, f, indent=4)

    def setup_ui(self):
        self.main_frame = ttk.Frame(self.root, padding="5")
        self.main_frame.pack(fill=tk.BOTH, expand=True)

        # Window Selection
        win_f = ttk.Frame(self.main_frame); win_f.pack(fill=tk.X, pady=2)
        ttk.Label(win_f, text="Window:").pack(side=tk.LEFT, padx=2)
        self.win_combo = ttk.Combobox(win_f, textvariable=self.target_window_name, state="readonly")
        self.win_combo.pack(side=tk.LEFT, fill=tk.X, expand=True, padx=2)
        ttk.Button(win_f, text="R", width=2, command=self.refresh_windows).pack(side=tk.RIGHT)

        # Timer Display
        timer_f = ttk.Frame(self.main_frame); timer_f.pack(fill=tk.X, pady=10)
        tk.Label(timer_f, textvariable=self.timer_display, font=("Consolas", 32, "bold"), bg="#111", fg="#0f0").pack(side=tk.LEFT, expand=True, fill=tk.X)
        self._build_countdown()

        # Offset Control
        offset_f = ttk.Frame(self.main_frame); offset_f.pack(fill=tk.X, pady=5)
        ttk.Label(offset_f, text="Time Offset (s):").pack(side=tk.LEFT, padx=2)
        ttk.Entry(offset_f, textvariable=self.time_offset, width=10).pack(side=tk.LEFT, padx=2)
        
        # Settings (simplified)
        set_f = ttk.LabelFrame(self.main_frame, text="Settings")
        set_f.pack(fill=tk.X, pady=5)
        
        # Hold Time and Gap (the key press timing) are only in config_ams2.json
        row2 = ttk.Frame(set_f); row2.pack(fill=tk.X, pady=2)
        ttk.Label(row2, text="Max Drivers:").pack(side=tk.LEFT, padx=2)
        self.max_ent = ttk.Entry(row2, width=8)
        self.max_ent.insert(0, str(self.data["settings"]["max_participants"]))
        self.max_ent.pack(side=tk.LEFT, padx=2)
        ttk.Button(row2, text="Save Settings", command=self.update_settings).pack(side=tk.RIGHT, padx=2)

        # Cameras
        self.cam_f = ttk.LabelFrame(self.main_frame, text="Cameras")
        self.cam_f.pack(fill=tk.X, pady=5)
        self.render_cameras()

        # Quick Sync
        sync_f = ttk.LabelFrame(self.main_frame, text="Sync Tools")
        sync_f.pack(fill=tk.X, pady=5)
        
        self.log_gf_time = tk.StringVar(value="00:00:06")
        self.sim_gf_time = tk.StringVar(value=DEFAULT_SIM_GF)
        
        sf1 = ttk.Frame(sync_f); sf1.pack(fill=tk.X, pady=2)
        ttk.Label(sf1, text="Log Green Flag:").pack(side=tk.LEFT, padx=2)
        ttk.Entry(sf1, textvariable=self.log_gf_time, width=10).pack(side=tk.RIGHT, padx=2)
        
        sf2 = ttk.Frame(sync_f); sf2.pack(fill=tk.X, pady=2)
        ttk.Label(sf2, text="Sim Green Flag:").pack(side=tk.LEFT, padx=2)
        ttk.Entry(sf2, textvariable=self.sim_gf_time, width=10).pack(side=tk.RIGHT, padx=2)

        # Off: the offset stays as the two boxes set it, and the replay clock is never read
        self.auto_sync = tk.BooleanVar(value=self.data["settings"]["auto_sync_replay"])
        ttk.Checkbutton(sync_f, text="Auto-sync to the AMS2 replay clock", variable=self.auto_sync,
                        command=self._auto_sync_toggled).pack(anchor="w", padx=2, pady=2)

        # Time Offset follows the two boxes: no button to press
        self._sync_job = None
        self._clock_writing = False # Set while the director itself writes Sim Green Flag
        for var in (self.log_gf_time, self.sim_gf_time):
            var.trace_add("write", self._green_flag_changed)

        # Race Log Input (pre-loaded from launcher)
        input_f = ttk.LabelFrame(self.main_frame, text="Race Log Input")
        input_f.pack(fill=tk.X, pady=5)
        
        self.input_file_display = tk.StringVar()
        if self.preloaded_input_file:
            self.input_file_display.set(os.path.basename(self.preloaded_input_file))
        else:
            self.input_file_display.set("(no file loaded)")
        
        inp_row = ttk.Frame(input_f); inp_row.pack(fill=tk.X, pady=2)
        input_lbl = tk.Label(inp_row, textvariable=self.input_file_display,
                             font=("Consolas", 9, "bold"),
                             bg="#1a2e1a" if self.preloaded_input_file else "#2e1a1a",
                             fg="#0f0" if self.preloaded_input_file else "#f55",
                             anchor="w", padx=5, pady=3)
        input_lbl.pack(side=tk.LEFT, fill=tk.X, expand=True, padx=2)
        self.input_status_label = input_lbl
        
        ttk.Button(inp_row, text="Change", command=self._browse_input_file).pack(side=tk.RIGHT, padx=2)

        self.recorder = obs_sync.Recorder(self.main_frame, self.root, self.log_message, "AMS2")

        # Sequence Controls
        seq_f = ttk.LabelFrame(self.main_frame, text="Sequence")
        seq_f.pack(fill=tk.X, pady=5)

        camera_gemini.add_model_settings(seq_f, self.data["settings"], self.save_config)

        btn_f = ttk.Frame(seq_f); btn_f.pack(fill=tk.X, pady=2)
        ttk.Button(btn_f, text="Load JSON", command=self.load_sequence_file).pack(side=tk.LEFT, fill=tk.X, expand=True, padx=2)
        ttk.Button(btn_f, text="Generate (Gemini)", command=self.generate_sequence_with_gemini).pack(side=tk.RIGHT, fill=tk.X, expand=True, padx=2)
        
        # AMS2 sometimes plays a replay with its leaderboard frozen in the starting order. Never remembered: it is a
        # fault of one replay, and left on it would pick the wrong cars in the next good one
        self.board_stuck = tk.BooleanVar(value=False)
        ttk.Checkbutton(seq_f, text="Replay leaderboard is stuck on the starting order", variable=self.board_stuck,
                        command=self._board_stuck_toggled).pack(anchor="w", padx=2, pady=2)

        self.play_btn = ttk.Button(seq_f, text="Play Sequence", command=self.start_sequence_playback, state="disabled")
        self.play_btn.pack(fill=tk.X, pady=5, padx=2)

        # Status and Log
        self.status_lbl = tk.Label(self.main_frame, textvariable=self.status_msg, font=("Helvetica", 9), bg="#222", fg="#0f0", anchor="w")
        self.status_lbl.pack(fill=tk.X, pady=2)

        log_f = ttk.LabelFrame(self.main_frame, text="Activity Log")
        log_f.pack(fill=tk.BOTH, expand=True, pady=5)
        self.log_text = tk.Text(log_f, height=10, font=("Consolas", 8), bg="#1e1e1e", fg="#00ff00", state="disabled")
        self.log_text.pack(fill=tk.BOTH, expand=True)

    def _build_countdown(self):
        """Countdown to the next camera change, under the timer."""
        cd_f = tk.Frame(self.main_frame, bg="#111"); cd_f.pack(fill=tk.X)
        self.countdown_lbl = tk.Label(cd_f, text="NEXT CUT  --", font=("Consolas", 20, "bold"), bg="#111", fg="#888")
        self.countdown_lbl.pack(fill=tk.X)
        self.next_lbl = tk.Label(cd_f, text="", font=("Helvetica", 9), bg="#111", fg="#aaa", wraplength=380)
        self.next_lbl.pack(fill=tk.X, pady=(0, 4))

    def _show_countdown(self, curr_sec=0.0):
        """Seconds left until the next camera change: green, then amber inside 10 s, red inside 3 s."""
        if self.next_change is None:
            text, desc, colour = "NEXT CUT  --", "", "#888"
        else:
            target_sec, desc = self.next_change
            left = max(0, math.ceil(target_sec - curr_sec))
            text = f"NEXT CUT  {left // 60}:{left % 60:02}" if left >= 60 else f"NEXT CUT  {left}s"
            colour = "#f33" if left <= 3 else "#fa0" if left <= 10 else "#0f0"
        self.root.after(0, lambda: (self.countdown_lbl.config(text=text, fg=colour), self.next_lbl.config(text=desc)))

    @staticmethod
    def _change_text(item):
        """What the next change cuts to, for the countdown."""
        text = item.get("driver", "Unknown")
        if item.get("position") is not None:
            text += f" (P{item['position']})"
        if item.get("camera"):
            text += f" - {item['camera']}"
        return text

    def update_settings(self):
        try:
            self.data["settings"]["max_participants"] = int(self.max_ent.get())
            self.save_config()
            messagebox.showinfo("Success", "Settings updated")
        except:
            messagebox.showerror("Error", "Invalid numeric values")

    def refresh_windows(self):
        titles = [w.title for w in gw.getAllWindows() if w.title]
        self.win_combo['values'] = sorted(titles)
        for t in titles:
            if "automobilista 2" in t.lower(): self.target_window_name.set(t); break

    def log_message(self, msg):
        now = datetime.now().strftime("%H:%M:%S")
        self.root.after(0, self._append_to_log, f"[{now}] {msg}\n")

    def _append_to_log(self, text):
        self.log_text.config(state="normal")
        self.log_text.insert(tk.END, text)
        self.log_text.see(tk.END)
        self.log_text.config(state="disabled")

    # ------------------------------------------------------------------ camera panel

    def enabled_cameras(self):
        return [name for name in CAMERAS if self.data["cameras"].get(name)]

    def render_cameras(self):
        for w in self.cam_f.winfo_children():
            w.destroy()
        ttk.Label(self.cam_f, textvariable=self.camera_display, font=("Helvetica", 9, "bold")).pack(anchor="w", padx=2)
        keys = self.data["settings"]["camera_keys"]
        ttk.Style().configure("Camera.TButton", padding=(2, 2))
        grid = ttk.Frame(self.cam_f); grid.pack(fill=tk.X, pady=2)
        names = sorted(list(CAMERAS) + MANUAL_CAMERAS, key=lambda n: keys.get(n, "9")) # In key order, 1 to 8
        for i, name in enumerate(names):
            ttk.Button(grid, text=f"{keys.get(name, '?')}  {name}", style="Camera.TButton",
                       command=lambda n=name: self.select_camera(n)).grid(row=i // 4, column=i % 4, sticky="ew", padx=1, pady=1)
        for col in range(4):
            grid.columnconfigure(col, weight=1, uniform="cam")
        ttk.Label(self.cam_f, text="Gemini may use (Trackside always; never two inside cameras in a row):",
                  font=("Helvetica", 8), wraplength=380).pack(anchor="w", padx=2, pady=(4, 0))
        ticks = ttk.Frame(self.cam_f); ticks.pack(fill=tk.X, pady=2)
        for i, name in enumerate(c for c in CAMERAS if is_inside(c)):
            var = tk.BooleanVar(value=self.data["cameras"].get(name, False))
            ttk.Checkbutton(ticks, text=name, variable=var,
                            command=lambda n=name, v=var: self._toggle_camera(n, v.get())).grid(
                row=0, column=i, sticky="w", padx=2)

    def _toggle_camera(self, name, enabled):
        self.data["cameras"][name] = enabled
        self.save_config()

    def select_camera(self, name):
        threading.Thread(target=self._apply_shot, args=(None, name), daemon=True).start()

    def _crash_windows(self):
        """The race's major incidents as (start, hold until, {drivers}), for the camera rules to show on Trackside."""
        if not self.preloaded_input_file:
            return []
        try:
            return [(inc["start"], inc["hold_until"], set(inc["drivers"]) | {inc["driver"]})
                    for inc in incidents.find_incidents(self.preloaded_input_file) if inc["major"]]
        except Exception as e:
            self.log_message(f"Crash check skipped: {e}")
            return []

    def _camera_list_for_prompt(self):
        inside = [c for c in self.enabled_cameras() if is_inside(c)]
        lines = [f'- Outside: "{FALLBACK_CAMERA}"']
        if inside:
            lines.append("- Inside (on or in the car): " + ", ".join(f'"{c}"' for c in inside))
        return "\n".join(lines)

    def load_sequence_file(self):
        path = filedialog.askopenfilename(filetypes=[("JSON files", "*.json")])
        if not path: return
        self._load_sequence_from_path(path)

    def _load_sequence_from_path(self, path):
        try:
            with open(path, "r", encoding="utf-8") as f:
                data = json.load(f)
                if "sequence" in data:
                    self.sequence_data, changes = enforce_camera_rules(data["sequence"], self.enabled_cameras(),
                                                                          self._crash_windows())
                    for change in changes:
                        self.log_message(f"Camera rule: {change}")
                    self.play_btn.config(state="normal")
                    self.status_msg.set(f"Loaded: {os.path.basename(path)}")
                    if (self.sequence_data and racefiles.log_green_flag(self.preloaded_input_file) is None
                            and not racefiles.logged_from_replay(self.preloaded_input_file)):
                        self.log_gf_time.set(self.sequence_data[0]["timecode"]) # No green flag in the log: the first shot
                else:
                    messagebox.showerror("Error", "Invalid sequence file format.")
        except Exception as e:
            messagebox.showerror("Error", f"Failed to load file: {e}")

    def _browse_input_file(self):
        """Let the user change the pre-loaded input file."""
        initial_dir = os.environ.get("R3E_PROJECT_PATH", ".")
        path = filedialog.askopenfilename(
            title="Select Race Data Log",
            initialdir=initial_dir,
            filetypes=[("Text files", "*.txt"), ("All files", "*.*")]
        )
        if path:
            self.preloaded_input_file = path
            self.input_file_display.set(os.path.basename(path))
            self.input_status_label.config(bg="#1a2e1a", fg="#0f0")
            self.log_message(f"Input file changed to: {os.path.basename(path)}")
            self._read_log_green_flag()

    def _read_log_green_flag(self):
        """Fills in Log Green Flag from the green flag line in the race log and applies the sync with the
        assumed Sim Green Flag, so Play Sequence needs no sync steps."""
        seconds = racefiles.log_green_flag(self.preloaded_input_file)
        if racefiles.logged_from_replay(self.preloaded_input_file):
            # The log is on the replay's race clock, which is 0 at the green flag, even if the logger noticed late
            self.log_gf_time.set(hms(0))
            if seconds:
                self.log_message(f"The race log's green flag line is at {hms(seconds)}, but the log was recorded "
                                 "from a replay, so it runs on the race clock: green flag 00:00:00")
            else:
                self.log_message("Log green flag at 00:00:00 (the log runs on the replay's race clock)")
            return
        if seconds is None:
            return
        self.log_gf_time.set(hms(seconds))
        self.log_message(f"Log green flag at {self.log_gf_time.get()} (from the race log)")
        self._calculate_and_set_offset() # Now, not after the typing pause: Play may come straight away

    def generate_sequence_with_gemini(self):
        api_key = self._get_gemini_api_key()
        if not api_key:
            api_key = simpledialog.askstring("API Key", "Enter your Gemini API Key:", show='*')
            if not api_key: return
            api_key_path = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "API_Key.txt")
            with open(api_key_path, "w") as f:
                f.write(api_key.strip())

        # Use pre-loaded input file if available, otherwise ask
        data_path = self.preloaded_input_file
        if data_path and os.path.exists(data_path):
            # Confirm with the user
            if not messagebox.askyesno("Confirm Input", 
                    f"Generate sequence from:\n{os.path.basename(data_path)}\n\nProceed?"):
                # User said no — let them pick a different file
                data_path = filedialog.askopenfilename(
                    title="Select Race Data Log",
                    initialdir=os.environ.get("R3E_PROJECT_PATH", "."),
                    filetypes=[("Text files", "*.txt"), ("All files", "*.*")]
                )
                if not data_path: return
                # Update the preloaded reference
                self.preloaded_input_file = data_path
                self.input_file_display.set(os.path.basename(data_path))
                self.input_status_label.config(bg="#1a2e1a", fg="#0f0")
        else:
            # No pre-loaded file, fall back to file dialog
            data_path = filedialog.askopenfilename(
                title="Select Race Data Log",
                initialdir=os.environ.get("R3E_PROJECT_PATH", "."),
                filetypes=[("Text files", "*.txt"), ("All files", "*.*")]
            )
            if not data_path: return
            self.preloaded_input_file = data_path
            self.input_file_display.set(os.path.basename(data_path))
            self.input_status_label.config(bg="#1a2e1a", fg="#0f0")

        try:
            prompt_file = "Prompt.txt" # Always use root Prompt.txt
            with open(prompt_file, 'r', encoding='utf-8') as f:
                prompt_text = f.read().replace("{CAMERAS}", self._camera_list_for_prompt())
        except Exception as e:
            messagebox.showerror("Error", f"Failed to read Prompt.txt: {e}")
            return

        try:
            with open(data_path, 'r', encoding='utf-8') as f:
                data_content = f.read()
        except Exception as e:
            messagebox.showerror("Error", f"Failed to read data file: {e}")
            return

        # 4b. Optional: the camera notes (the race notes are for the other AI steps, not the camera)
        extra_context = ""
        project_path = os.environ.get("R3E_PROJECT_PATH")
        if not project_path:
            possible_project_path = os.path.dirname(os.path.dirname(os.path.abspath(data_path)))
            if os.path.exists(camera_gemini.notes_file(possible_project_path, "camera_notes", "camera_instructions.txt")):
                project_path = possible_project_path

        if project_path:
            extra_context += self._director_instructions(project_path)

        settings = self.data["settings"]
        model, level = settings["gemini_model"], settings["gemini_thinking_level"]
        self.status_msg.set(f"Generating with {model} (thinking {level})...")
        self.log_message(f"Gemini: {model}, thinking {level}")
        full_prompt = f"{prompt_text}{extra_context}\n\nRace Data:\n{data_content}"
        camera_gemini.generate(self.root, api_key, full_prompt, model, level,
                               os.environ.get("GEMINI_MAX_OUTPUT_TOKENS"),
                               self._on_gemini_answer, self._on_gemini_error)

    def _director_instructions(self, project_path):
        """Camera notes from the launcher (camera_notes.txt); # lines are comments."""
        path = camera_gemini.notes_file(project_path, "camera_notes", "camera_instructions.txt")
        if not os.path.exists(path):
            return ""
        try:
            with open(path, 'r', encoding='utf-8') as f:
                lines = [l.rstrip() for l in f if not l.lstrip().startswith("#")]
        except Exception as e:
            self.log_message(f"Warning: Failed to read director notes: {e}")
            return ""
        text = "\n".join(lines).strip()
        if not text:
            return ""
        self.log_message("Loaded director notes for the camera AI")
        return ("\n\nDirector Instructions (from the user - follow these closely, "
                f"they take priority over the general guidance above):\n{text}")

    def _get_gemini_api_key(self):
        # 0. Check Environment Variable (passed from launcher)
        env_key = os.environ.get("GEMINI_API_KEY")
        if env_key:
            return env_key

        if self.data["settings"].get("api_key"):
            return self.data["settings"]["api_key"]
            
        # Look in various places for API_Key.txt
        for p in ["API_Key.txt", "Raceroom Example/API_Key.txt", "../API_Key.txt"]:
            if os.path.exists(p):
                with open(p, "r") as f: return f.read().strip()
        return None

    def _on_gemini_error(self, e):
        messagebox.showerror("Generation Error", f"An error occurred: {e}")
        self.status_msg.set("Generation failed")

    def _on_gemini_answer(self, result_text):
        try:
            json_data = camera_gemini.extract_json(result_text)
            # Cut to the major incidents the AI's plan missed (on Trackside; the rules below fix any jumps)
            json_data["sequence"], cuts = incidents.add_incident_cuts(
                json_data.get("sequence", []), self.preloaded_input_file, camera=FALLBACK_CAMERA)
            for cut in cuts:
                self.log_message(f"Incident: {cut}")
            # Keep cuts out of the middle of overtakes on the cars on screen
            json_data["sequence"], moved = incidents.protect_overtakes(json_data["sequence"], self.preloaded_input_file)
            for move in moved:
                self.log_message(f"Overtake: {move}")
            # Passes and side by sides are seen from outside, not from in the car
            fights = incidents.fight_moments(self.preloaded_input_file)
            json_data["sequence"], opened = incidents.show_fights_outside(
                json_data["sequence"], self.preloaded_input_file, is_inside, FALLBACK_CAMERA)
            for change in opened:
                self.log_message(f"Fight: {change}")
            json_data["sequence"], changes = enforce_camera_rules(json_data["sequence"], self.enabled_cameras(),
                                                                      self._crash_windows(), fights)
            for change in changes:
                self.log_message(f"Camera rule: {change}")
            # The inside cameras other than Cockpit don't stay up too long
            json_data["sequence"], varied = incidents.vary_long_shots(
                json_data["sequence"], self.preloaded_input_file,
                [c for c in CAMERAS if is_inside(c) and c != COCKPIT_CAMERA], FALLBACK_CAMERA)
            for change in varied:
                self.log_message(f"Long shot: {change}")

            timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
            output_filename = camera_gemini.output_path("camera_sequence", f"camera_sequence_ams2_{timestamp}.json")

            with open(output_filename, 'w', encoding='utf-8') as f:
                json.dump(json_data, f, indent=4)
            self._on_generation_success(output_filename)
        except Exception as e:
            self._on_gemini_error(e)

    @staticmethod
    def _note_text(item):
        text = f"Watching {item.get('driver', 'Unknown')} (P{item.get('position')})"
        if item.get("camera"):
            text += f" - {item['camera']} camera"
        if item.get("incident"):
            text += f" - incident: {item['incident']}"
        return text

    def _generate_director_notes_from_sequence(self, sequence_data, json_filename):
        """Generate the director notes .txt file directly from the sequence data,
        without requiring playback."""
        timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        txt_filename = camera_gemini.output_path("director_notes", f"director_notes_ams2_{timestamp}.txt")

        try:
            with open(txt_filename, "w", encoding="utf-8") as f:
                for item in sequence_data:
                    tc = item.get("timecode", "00:00:00")
                    driver = item.get("driver", "Unknown")
                    pos = item.get("position")
                    if pos is not None:
                        f.write(f"{tc} - [DIRECTOR NOTES] {self._note_text(item)}\n")
            self.log_message(f"Director notes saved: {os.path.basename(txt_filename)}")
            return txt_filename
        except Exception as e:
            self.log_message(f"Warning: Failed to save director notes: {e}")
            return None

    def _update_project_state(self, slot, filepath):
        """Update the project_state.json so the launcher picks up the new file."""
        project_path = os.environ.get("R3E_PROJECT_PATH")
        if not project_path or os.path.exists(os.path.join(project_path, "race.json")):
            return # Race folders use fixed file names, so the launcher needs no state file
        state_path = os.path.join(project_path, "project_state.json")
        try:
            state = {}
            if os.path.exists(state_path):
                with open(state_path, "r", encoding="utf-8") as f:
                    state = json.load(f)
            state[slot] = os.path.abspath(filepath)
            with open(state_path, "w", encoding="utf-8") as f:
                json.dump(state, f, indent=4)
            self.log_message(f"Project state updated: {slot}")
        except Exception as e:
            self.log_message(f"Warning: Could not update project state: {e}")

    def _on_generation_success(self, filename):
        self.status_msg.set(f"Sequence saved: {filename}")
        
        # Generate director notes text file immediately from the JSON
        try:
            with open(filename, "r", encoding="utf-8") as f:
                data = json.load(f)
            sequence = data.get("sequence", [])
            if sequence:
                notes_file = self._generate_director_notes_from_sequence(sequence, filename)
                if notes_file:
                    self._update_project_state("director_notes", notes_file)
        except Exception as e:
            self.log_message(f"Warning: Could not generate director notes: {e}")
        
        if messagebox.askyesno("Success", f"Sequence saved to {filename}\nLoad it now?"):
            self._load_sequence_from_path(filename)

    def _auto_sync_toggled(self):
        self.data["settings"]["auto_sync_replay"] = self.auto_sync.get()
        self.save_config()
        self.log_message("Auto-sync to the replay clock " + ("on" if self.auto_sync.get() else
                         "off: the offset follows the Sim Green Flag box only"))

    def _board_stuck_toggled(self):
        if not self.board_stuck.get():
            self.log_message("Stuck leaderboard off: drivers are picked by race position")
        else:
            grid = racefiles.log_grid_names(self.preloaded_input_file)
            if not grid:
                self.board_stuck.set(False)
                messagebox.showerror("No starting grid", "The race log has no starting grid, so the rows of a stuck "
                                     "leaderboard aren't known. Load the race log of this replay first.")
                return
            self.log_message(f"Stuck leaderboard on: drivers are picked by their place on the grid ({len(grid)} cars)")
        # Mid-sequence the replay may be on the wrong car right now: select the driver again
        if self.is_playing_sequence and self.current_position is not None:
            threading.Thread(target=self._apply_shot, daemon=True,
                             args=(self.current_position, self.current_camera, self.current_driver)).start()

    def _board_row(self, position, driver):
        """The row of the replay's leaderboard to select: the driver's race position, or their place on the
        starting grid while the leaderboard is stuck on it."""
        if not self.board_stuck.get():
            return int(position)
        rows = [driver_key(name) for name in racefiles.log_grid_names(self.preloaded_input_file)]
        if driver_key(driver) in rows:
            return rows.index(driver_key(driver)) + 1
        self.log_message(f"Warning: {driver} isn't on the starting grid - using P{position}, which may be another car")
        return int(position)

    def _green_flag_changed(self, *_):
        """A green flag box changed: re-sync once typing pauses."""
        if self._clock_writing:
            return
        if self._sync_job:
            self.root.after_cancel(self._sync_job)
        self._sync_job = self.root.after(600, self._calculate_and_set_offset)

    def _calculate_and_set_offset(self):
        """Time Offset = Log Green Flag - Sim Green Flag. A box left empty (or half typed) changes nothing."""
        self._sync_job = None
        log_sec = racefiles.parse_clock(self.log_gf_time.get())
        sim_sec = racefiles.parse_clock(self.sim_gf_time.get())
        if log_sec is None or sim_sec is None:
            return
        offset = round(log_sec - sim_sec, 3)
        if offset == self.time_offset.get():
            return
        self.time_offset.set(offset)
        self.log_message(f"Offset synced: {offset:g}s (log green flag {self.log_gf_time.get()} - sim green flag "
                         f"{self.sim_gf_time.get()})")
        self._mark_video()

    def start_sequence_playback(self):
        if self.is_playing_sequence:
            self.is_playing_sequence = False
            self.is_paused = False
            self.play_btn.config(text="Play Sequence")
            return
        
        self.is_playing_sequence = True
        self.is_paused = False
        self.playback_start_time = datetime.now()
        self.current_driver = None # Whatever the replay shows now, the first entry selects its car
        self.current_position = None
        
        # Create session log file
        now = datetime.now()
        self.session_log_filename = camera_gemini.output_path(
            "director_notes", f"director_notes_ams2_{now.strftime('%Y%m%d_%H%M%S')}.txt")
        open(self.session_log_filename, "w", encoding="utf-8").close() # Notes are appended as the sequence plays
        
        self.play_btn.config(text="Stop Sequence")
        threading.Thread(target=self._run_sequence, daemon=True).start()

    def _save_director_note(self, timecode, text):
        if not self.session_log_filename: return
        log_line = f"{timecode} - [DIRECTOR NOTES] {text}\n"
        try:
            with open(self.session_log_filename, "a", encoding="utf-8") as f:
                f.write(log_line)
        except: pass

    def _replay_clock(self):
        """The AMS2 replay's race clock in seconds (0 at the green flag), or None when no replay of a running
        race is showing. The AMS2 logger times replays from this same clock."""
        if AMS2SharedMemory is None:
            return None
        try:
            if self.shm is None:
                self.shm = mmap.mmap(-1, ctypes_size(AMS2SharedMemory), AMS2_SHM_NAME, access=mmap.ACCESS_READ)
            if struct.unpack_from("<I", self.shm, AMS2SharedMemory.mVersion.offset)[0] == 0:
                self.shm.close() # Empty: AMS2 isn't running, so don't hold on to the mapping
                self.shm = None
                return None
            game_state = struct.unpack_from("<I", self.shm, AMS2SharedMemory.mGameState.offset)[0]
            race_state = struct.unpack_from("<I", self.shm, AMS2SharedMemory.mRaceState.offset)[0]
            clock = struct.unpack_from("<f", self.shm, AMS2SharedMemory.mCurrentTime.offset)[0]
        except Exception:
            return None
        if game_state in REPLAY_GAME_STATES and race_state == RACE_STATE_RACING and clock > 0.5:
            return clock
        return None

    def _follow_replay_clock(self):
        """Keeps the sequence on the AMS2 replay's own race clock for the whole playback, so the assumed Sim
        Green Flag only matters until the lights go out, and pauses, scrubbing or fast-forward in the replay
        are followed too. Log time = Log Green Flag + race clock (00:00:00 + race clock for a log recorded
        from a replay). Waits while auto-sync is off."""
        synced = False
        while self.is_playing_sequence:
            clock = None if self.is_paused or not self.auto_sync.get() else self._replay_clock()
            log_gf = racefiles.parse_clock(self.log_gf_time.get())
            if clock is not None and log_gf is not None:
                elapsed = (datetime.now() - self.playback_start_time).total_seconds()
                offset = log_gf + clock - elapsed
                drift = offset - self.time_offset.get()
                if not synced or abs(drift) >= CLOCK_DRIFT:
                    self.time_offset.set(round(offset, 2))
                if not synced:
                    self._clock_writing = True # Shows what was measured, without re-syncing from the rounded box
                    self.sim_gf_time.set(hms(round(elapsed - clock)))
                    self._clock_writing = False
                    self.log_message(f"Following the AMS2 race clock: green flag {self.sim_gf_time.get()} into the "
                                     f"replay, offset {self.time_offset.get()}s")
                    self.recorder.mark(self._log_now)
                    synced = True
                elif abs(drift) >= CLOCK_JUMP:
                    self.log_message(f"The replay clock moved {drift:+.1f}s from the sequence clock (replay paused, "
                                     f"scrubbed or sped up?) - back on the race clock")
                    self.recorder.mark(self._log_now)
            time.sleep(0.2)

    def _run_sequence(self):
        if self.recorder.enabled:
            self.status_msg.set("Starting the OBS recording...")
        if not self.recorder.start():
            self._sequence_cancelled()
            return
        # Before the start: the leader on Trackside, ready for the lights
        leader = next((item.get("driver") for item in self.sequence_data if str(item.get("position")) == "1"), None)
        if self.board_stuck.get(): # Row 1 of the grid, not a car that only leads later
            leader = next(iter(racefiles.log_grid_names(self.preloaded_input_file)), leader)
        cameras = any(item.get("camera") for item in self.sequence_data)
        self._apply_shot(1, FALLBACK_CAMERA if cameras else None, leader)
        self.playback_start_time = datetime.now() # After the recording started, so no replay is missed
        self.recorder.mark(self._log_now)
        self.status_msg.set("Running...")
        self.log_message("Sequence started")
        threading.Thread(target=self._follow_replay_clock, daemon=True).start()
        
        # Timer update loop
        def update_timer():
            while self.is_playing_sequence:
                if not self.is_paused:
                    elapsed = datetime.now() - self.playback_start_time
                    effective_elapsed = elapsed + timedelta(seconds=self.time_offset.get())
                    ts = int(max(0, effective_elapsed.total_seconds()))
                    self.timer_display.set(f"{ts//3600:02}:{(ts%3600)//60:02}:{ts%60:02}")
                    self._show_countdown(effective_elapsed.total_seconds())
                time.sleep(0.2)
        threading.Thread(target=update_timer, daemon=True).start()

        for item in self.sequence_data:
            if not self.is_playing_sequence: break

            tc = item["timecode"]
            parts = list(map(int, tc.split(":")))
            target_sec = parts[0]*3600 + parts[1]*60 + parts[2]
            self.next_change = (target_sec, self._change_text(item))

            while self.is_playing_sequence:
                if self.is_paused:
                    time.sleep(0.5)
                    continue

                elapsed = datetime.now() - self.playback_start_time
                curr_sec = elapsed.total_seconds() + self.time_offset.get()
                
                if curr_sec >= target_sec:
                    self._execute_item(item)
                    break
                time.sleep(0.1)

        self.is_playing_sequence = False
        self.next_change = None
        self._show_countdown()
        self.root.after(0, lambda: self.play_btn.config(text="Play Sequence"))
        self.log_message("Sequence finished" + (" - press Stop Recording when the replay ends" if self.recorder.recording else ""))

    def _sequence_cancelled(self):
        self.is_playing_sequence = False
        self.status_msg.set("Ready")
        self.root.after(0, lambda: self.play_btn.config(text="Play Sequence"))

    def _log_now(self):
        """The sequence clock: where the race log is right now."""
        return (datetime.now() - self.playback_start_time).total_seconds() + self.time_offset.get()

    def _mark_video(self):
        """Saves the video offset again after the sequence clock was re-synced mid-play."""
        if self.is_playing_sequence:
            threading.Thread(target=self.recorder.mark, args=(self._log_now,), daemon=True).start()

    def _execute_item(self, item):
        driver = item.get("driver", "Unknown")
        pos = item.get("position")
        camera = item.get("camera")
        tc = item.get("timecode", "00:00:00")
        self._save_director_note(tc, self._note_text(item))
        # A camera change on the same car stays on it; older sequences without cameras re-select every entry
        new_driver = pos is not None and (not camera or driver != self.current_driver)
        if pos is None and driver != self.current_driver:
            self.log_message(f"Warning: No position for {driver}")
        if not new_driver and (not camera or camera == self.current_camera):
            return
        threading.Thread(target=self._apply_shot, args=(pos if new_driver else None, camera, driver),
                         daemon=True).start()

    def _apply_shot(self, position, camera, driver=None):
        """Selects the driver at `position` (None: stay on this car), then presses the camera key straight
        away, so the new car shows on the old camera for a frame or two at most."""
        with self.logic_lock:
            if not self.focus_target_window():
                self.log_message("Error: AMS2 window not found")
                return
            time.sleep(0.1)
            if position is not None:
                row = self._board_row(position, driver)
                self.log_message(f"Switching to {driver} (P{position}"
                                 + (f", row {row} of the stuck leaderboard)" if row != int(position) else ")"))
                self._switch_driver(row)
                self.current_driver = driver
                self.current_position = position
                if camera:
                    time.sleep(float(self.data["settings"]["camera_delay"]))
            if camera:
                self._press_camera(camera)

    def _press_camera(self, camera):
        key = self.data["settings"]["camera_keys"].get(camera)
        if not key:
            self.log_message(f"No key for the {camera} camera")
            return
        hold = self.data["settings"]["hold_time"]
        pydirectinput.keyDown(key)
        time.sleep(hold)
        pydirectinput.keyUp(key)
        self.current_camera = camera
        self.camera_display.set(f"Camera: {camera}")
        self.log_message(f"Camera: {camera}")

    def _switch_driver(self, row):
        """Walks the replay's driver list to `row` and selects it. The window must already be in front."""
        hold = self.data["settings"]["hold_time"]
        gap = self.data["settings"]["step_gap"]
        max_p = self.data["settings"]["max_participants"]

        # 1. Reset to Top (P1)
        for _ in range(max_p):
            pydirectinput.keyDown('up')
            time.sleep(hold)
            pydirectinput.keyUp('up')
            time.sleep(gap)

        # 2. Move Down to the Row
        moves = int(row) - 1
        if moves > 0:
            for _ in range(moves):
                pydirectinput.keyDown('down')
                time.sleep(hold)
                pydirectinput.keyUp('down')
                time.sleep(gap)

        # 3. Select
        pydirectinput.keyDown('enter')
        time.sleep(hold)
        pydirectinput.keyUp('enter')

        self.log_message(f"Selected row {row}")

    def focus_target_window(self):
        target = self.target_window_name.get()
        if not target: return False
        try:
            wins = gw.getWindowsWithTitle(target)
            if wins:
                win = wins[0]
                if win.isMinimized: win.restore()
                win.activate()
                return True
        except: pass
        return False


if __name__ == "__main__":
    root = tk.Tk()
    style = ttk.Style()
    style.theme_use('clam')
    app = AMS2CameraController(root)
    root.mainloop()
