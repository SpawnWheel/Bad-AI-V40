# RaceRoom Camera Controller

Plays back a Gemini camera sequence in a RaceRoom replay: it follows the right driver and switches to the right camera at each timecode, and writes director notes as it goes. It works like the AMS2 Camera Controller, with two extras: camera selection and checked driver switching.

## Driver switching
RaceRoom's Driver Ahead/Behind keys (Numpad + / −) do nothing in replays, so the controller uses the **driver dropdown** (▼ next to the driver name) on the replay bar. For each switch, the controller:

1. shows the replay bar with **H** (Hide UI) if it's hidden,
2. opens the dropdown and clicks the target driver: one clean cut, about 0.3 s,
3. checks which driver is in view, and corrects the row once if it landed on someone else,
4. hides the bar again, if **Hide the replay bar again after switching** is ticked.

The dropdown lists every entrant in surname order (J. Alfonso Fernández, D. Allsopp, T. Arias...), retired cars included, so the order never changes during the race. The controller gets the entrants from the logger's timing file (`*_timing.jsonl` next to the race log).

**Retired cars:** a car that has retired is gone from the replay, and picking it shows the player's car instead. The timing file says when each car retired, so a shot of a driver who has already retired is skipped. The controller stays on the current car and changes only the camera, and the Activity Log says so.

Things to know:
- Some replays never fill in RaceRoom's shared field list. The controller doesn't need it: in a replay, the shared memory's player name is always the driver in view.
- RaceRoom's shared memory turns accented letters into "?" marks (Fern?ndez), so names are compared on their plain letters only.
- The sequence clock has to match the replay (use the time offset). Retirements are judged from the sequence clock.
- The dropdown positions are measured on a 1920×1080 RaceRoom window and scale with the window size.
- Without a timing file, or with more than 31 cars (more rows than fit above the bar), the controller falls back to the **◀ ▶ arrows**. These step through every car in between, so each car flashes on screen for a frame. When it falls back, it learns the arrow order when you press **Play Sequence**: one lap of ▶ while the replay is still paused. **Learn Drivers** does the same by hand.
- **Pause for manual pick** (off by default) pauses the replay instead when a switch fails. Pick the driver yourself, then press Space to carry on.

Before a full run, use **Check Focused Car** and **Go To Driver...** in a replay to confirm switching works.

## Cameras
A camera change on its own switches with RaceRoom's own hotkeys, so it never brings up the replay bar:

| Key | What it does in a replay |
|---|---|
| Page Down | back to the last external camera |
| End | next external camera: TV -> Action -> Aerial -> Static (only while external) |
| Home | back to the last onboard camera; each further press goes to the next one |
| Insert | Hood; each further press goes Hood -> Nose -> Chase -> Cockpit |

RaceRoom never reports which camera is showing, so the controller keeps count. When you press **Play Sequence** it first sets a known state while the replay is still paused: Onboard 1, then TV, picked from the replay bar's camera menu. **Sync Cameras** does the same by hand, which is useful if you change camera yourself.

A count is only right while every press reaches the game. One press that goes to another window (Windows sometimes keeps the focus on a window you just clicked) would leave every camera one step out, for example Static where the plan says TV. So:
- When a shot changes driver, the bar is up anyway, and the camera comes from its menu. That's exact, and it puts the count right again: if the last camera was only counted, it's picked again even when it stays the same.
- Hotkeys are only sent while RaceRoom is really in front. Otherwise that switch uses the menu.

Things to know:
- Some changes step through another camera on the way, for example TV -> Aerial passes Action, and Cockpit is reached via Hood, Nose and Chase. Presses are 14 ms apart (RaceRoom registers them reliably at that speed), so each in-between camera shows for one frame at most at 60 fps.
- Going back down the onboard list (Onboard 2 -> Onboard 1) would mean going all the way round, so that one switch uses the menu instead.
- **Switch with: Replay menu** picks every camera from the menu instead. It never flashes another camera, but the bar shows for about a second each time.

By default the director uses:
- **External:** TV is the default camera. Aerial is an occasional wide shot (about 10% of the race). Action is a low, close trackside shot for a car in clean air. Static is a fixed trackside camera for a scene: the incident cuts use it for pile-ups.
- **Inside:** Onboard 1 and Onboard 2 (both face forwards), and Cockpit.

**Choose Cameras...** changes which cameras Gemini may use.

**Rule:** the director never cuts straight from one inside camera to another, for example Onboard 1 to Onboard 2, or an onboard to Cockpit. It always goes through an external camera, as in Onboard 1 -> TV -> Onboard 2. The prompt tells Gemini this, and the controller also fixes any sequence that breaks the rule when it loads, swapping the offending shot for TV. Each fix is listed in the Activity Log.

## Usage
1. Open the replay in RaceRoom and pick the RaceRoom window (click `R` to refresh).
2. **Generate (Gemini)** from the race log, or **Load JSON**. The **Gemini Thinking** window shows the model's reasoning live as it streams. The model and thinking level are set next to the Generate button (default gemini-helium, HIGH). After Gemini answers, the controller fixes up the plan itself and lists every change in the Activity Log: it cuts to major incidents the plan missed (including cars caught out at the start, from the lights), leaves a stopped car a few seconds after it comes to rest, and moves cuts out of the seconds around an overtake by or on the cars on screen, so the camera has settled before the move. It also shows every overtake and side by side from outside (TV) instead of from in the car, and goes back to TV on the same driver when an inside camera other than Cockpit stays up for more than about 15 seconds. TV and Cockpit can stay up longer.
3. Sync: *Log Green Flag* is filled in from the green flag line in the race log. Scrub the replay to the green flag, type its replay time into *Sim Green Flag* (`1:12`, `0:01:12` or `72`), then scrub back to the start. *Time Offset* follows the two boxes by itself. Play Sequence asks first if *Sim Green Flag* is still empty.
4. **Play Sequence** starts the OBS recording on the chosen scene (with **Record with OBS** ticked), syncs the cameras, then starts the RaceRoom replay and the sequence together and saves the video offset to the race's `02_video_sync.json`. **Stop Sequence** pauses the replay. Space pauses and resumes the replay, the sequence and the recording.
5. **Stop Recording** when the replay ends: it becomes the race's replay video. Set OBS up first: see *Set up OBS recording* in the main README.

Settings are saved in `config_raceroom.json`. `hold_time` there is how long a key is held down; it isn't shown in the window.
