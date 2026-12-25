# AMS2 Camera Controller

This tool automates driver and camera switching in Automobilista 2 (AMS2) based on a race event log processed by Gemini.

## Features
- **Automated Driver Switching:** Navigates the in-game leaderboard using Up/Down keys and selects the target driver with Enter.
- **Cameras:** each sequence entry also picks a camera, pressed with AMS2's camera keys: 1 Cockpit, 3 Roof, 4 Bonnet, 5 Bumper, 6 Onboard, 7 Trackside (the TV shot). 8 (All) is a button only, and 2 (Chase) is never used. On a driver change the camera key is pressed straight after Enter, so the new car shows on the old camera for a frame or two at most. The Cameras panel has a button per camera, and ticks for the inside cameras Gemini may use (Trackside is always in use).
- **Camera rules** (as in the RaceRoom controller), applied to every generated or loaded sequence and listed in the Activity Log: the race starts on P1, and the first minute is all on Trackside; a shot on a car during a major incident (from the race log) is on Trackside; never two inside cameras (Cockpit, Roof, Bonnet, Bumper, Onboard) in a row, always through Trackside; every driver change also changes the camera (except in the first minute and onto a crash or a fight); Onboard is never held for more than 15 seconds (a longer hold becomes another inside camera).
- **Gemini Integration:** Generates a camera sequence JSON using your race log and the provided `Prompt.txt`.
- **Director Notes Logging:** Automatically logs every camera change to a timestamped text file.
- **Sync Tools:** Easily synchronize the tool's timer with the simulator's race time.
- **Global Pause:** Press `Space` at any time to pause/resume the sequence.

## Setup
1. Ensure you have a Gemini API Key. You can place it in `API_Key.txt` in the root folder or enter it when prompted.
2. Run `main_ams2.py`.
3. Select the "Automobilista 2" window from the dropdown (click 'R' to refresh).

## Usage
1. **Generate Sequence:** Click "Generate (Gemini)" and select your race log file (e.g., `Race_20260501_150848.txt`). After Gemini answers, the controller fixes up the plan itself and lists every change in the Activity Log: it cuts to major incidents the plan missed (including cars caught out at the start, from the lights), leaves a stopped car a few seconds after it comes to rest, and moves cuts out of the seconds around an overtake by or on the cars on screen, so the camera has settled before the move. It also shows every overtake and side by side from outside (Trackside) instead of from in the car, and goes back to Trackside on the same driver when an inside camera other than Cockpit stays up for more than about 15 seconds. Trackside and Cockpit can stay up longer.
2. **Load Sequence:** If you already have a JSON sequence, click "Load JSON".
3. **Sync Timer:** nothing to do. AMS2 replays have their own race clock, which is 0 when the lights go out. A race log recorded from a replay runs on that clock, so its *Log Green Flag* is 00:00:00, even when the logger noticed the start a little late. For a log recorded live, *Log Green Flag* is read from the green flag line. *Sim Green Flag* starts at 00:00:06: that is the replay lead-in, the few seconds an AMS2 replay plays on the grid before the lights go out. With these two boxes the offset is set as soon as the log loads. Once the replay is past the green flag, the tool follows the replay's race clock from AMS2's shared memory for the rest of the playback, so the 6 s guess no longer matters. Pausing, scrubbing or speeding up the replay is followed too, and logged. Untick *Auto-sync to the AMS2 replay clock* to keep the offset exactly as the two boxes set it (the choice is remembered). To override it by hand, type a different *Sim Green Flag*: *Time Offset* follows the two boxes by itself.
4. **Play:** Click "Play Sequence". The tool will automatically switch drivers at the specified timecodes.
5. **Stuck leaderboard:** AMS2 now and then plays a replay with its leaderboard frozen in the starting order (the lap times still update). Tick *Replay leaderboard is stuck on the starting order*, and drivers are picked by their place on the race log's starting grid instead of by race position. It can be ticked while the sequence plays: the current driver is selected again straight away. It is off again each time the controller opens, because it would pick the wrong cars in a normal replay.
6. **Recording (OBS):** with "Record with OBS" ticked, Play Sequence switches OBS to the chosen scene and starts recording, and the video offset is saved to the race's `02_video_sync.json` (again once the replay clock is read). Space pauses the recording with the sequence. "Stop Recording" stops it and makes it the race's replay video. Set OBS up first: see *Set up OBS recording* in the main README.

## Configuration
- **Max Drivers** (in the window): the number of participants in the race (used to reset the selection to P1).
- `hold_time` and `step_gap` (only in `config_ams2.json`): how long a key is held down, and the delay between key presses.
- `camera_keys` and `camera_delay` (only in `config_ams2.json`): the key for each camera, and the seconds between selecting a new driver and pressing its camera key (0.02). Raise `camera_delay` if AMS2 misses the camera key after a driver change.

## Notes
- The game window must be in focus for keypresses to work, and AMS2's own selection must be on the leaderboard: after clicking a playback button, move the mouse over the leaderboard, or Enter presses that button again.
- Play Sequence selects P1 and presses Trackside before the first entry, so the replay is on the leader in the TV shot before the start. A sequence without cameras (made before this change) only switches drivers, as before.
