# AMS2 Camera Controller

This tool automates driver switching in Automobilista 2 (AMS2) based on a race event log processed by Gemini.

## Features
- **Automated Driver Switching:** Navigates the in-game leaderboard using Up/Down keys and selects the target driver with Enter.
- **Gemini Integration:** Generates a camera sequence JSON using your race log and the provided `Prompt.txt`.
- **Director Notes Logging:** Automatically logs every camera change to a timestamped text file.
- **Sync Tools:** Easily synchronize the tool's timer with the simulator's race time.
- **Global Pause:** Press `Space` at any time to pause/resume the sequence.

## Setup
1. Ensure you have a Gemini API Key. You can place it in `API_Key.txt` in the root folder or enter it when prompted.
2. Run `main_ams2.py`.
3. Select the "Automobilista 2" window from the dropdown (click 'R' to refresh).

## Usage
1. **Generate Sequence:** Click "Generate (Gemini)" and select your race log file (e.g., `Race_20260501_150848.txt`). After Gemini answers, the controller fixes up the plan itself and lists every change in the Activity Log: it cuts to major incidents the plan missed (including cars caught out at the start, from the lights), leaves a stopped car a few seconds after it comes to rest, and moves cuts out of the seconds around an overtake by or on the cars on screen, so the camera has settled before the move.
2. **Load Sequence:** If you already have a JSON sequence, click "Load JSON".
3. **Sync Timer:** nothing to do. AMS2 replays have their own race clock, which is 0 when the lights go out. A race log recorded from a replay runs on that clock, so its *Log Green Flag* is 00:00:00, even when the logger noticed the start a little late. For a log recorded live, *Log Green Flag* is read from the green flag line. *Sim Green Flag* starts at 00:00:06: that is the replay lead-in, the few seconds an AMS2 replay plays on the grid before the lights go out. With these two boxes the offset is set as soon as the log loads. Once the replay is past the green flag, the tool follows the replay's race clock from AMS2's shared memory for the rest of the playback, so the 6 s guess no longer matters. Pausing, scrubbing or speeding up the replay is followed too, and logged. Untick *Auto-sync to the AMS2 replay clock* to keep the offset exactly as the two boxes set it (the choice is remembered). To override it by hand, type a different *Sim Green Flag*: *Time Offset* follows the two boxes by itself.
4. **Play:** Click "Play Sequence". The tool will automatically switch drivers at the specified timecodes.
5. **Recording (OBS):** with "Record with OBS" ticked, Play Sequence switches OBS to the chosen scene and starts recording, and the video offset is saved to the race's `02_video_sync.json` (again once the replay clock is read). Space pauses the recording with the sequence. "Stop Recording" stops it and makes it the race's replay video. Set OBS up first: see *Set up OBS recording* in the main README.

## Configuration
- **Max Drivers** (in the window): the number of participants in the race (used to reset the selection to P1).
- `hold_time` and `step_gap` (only in `config_ams2.json`): how long a key is held down, and the delay between key presses.

## Notes
- The game window must be in focus for keypresses to work.
- It is recommended to manually set the camera to "TV" or "Trackside" once before starting the sequence.
