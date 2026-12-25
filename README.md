# BAD AI — race engineer and commentated replays

BAD AI does two things for **Automobilista 2** and **RaceRoom**:

1. **While you race:** an AI race engineer talks to you over the radio, and every race you drive is recorded in the background.
2. **After you race:** it turns a recorded race into a commentated replay video with AI commentators and broadcast graphics, guiding you through each step.

You click one logo before you race. Afterwards you pick the race from a list and follow the steps.

> **New track?** Run the [Corner Mapper](#map-the-track-first-corner-mapper) on it **before** you race, so the AI knows where on track every overtake and accident happened.

---

## Contents

- [Install](#install)
- [Start the app](#start-the-app)
- [Map the track first (Corner Mapper)](#map-the-track-first-corner-mapper)
- [Set up OBS recording (once)](#set-up-obs-recording-once)
- [Racing](#racing)
- [Making a replay](#making-a-replay)
- [Where everything is saved](#where-everything-is-saved)
- [The Activity panel](#the-activity-panel)
- [Settings](#settings)
- [Graphics in detail](#graphics-in-detail)
- [Troubleshooting](#troubleshooting)
- [Upgrading from the old launcher](#upgrading-from-the-old-launcher)
- [Help and contact](#help-and-contact)

---

## Install

You need Windows, **Python 3.10 to 3.13** and a **Gemini API key** (free from [Google AI Studio](https://aistudio.google.com/)).

Newer Python versions (3.14, 3.15) are not supported yet. Some packages, PyTorch in particular, don't have installers for them, so `pip install` fails.

1. Install Python 3.13 (or any version from 3.10 to 3.13) from [python.org](https://www.python.org/downloads/). Tick **"Add Python to PATH"** during the install.
2. Install the packages. Open a terminal in this folder and run:

   ```bash
   pip install google-genai pillow pyyaml pynput pydirectinput pygetwindow PyQt5 pydub numpy sounddevice pygame-ce
   ```

   On Python 3.13, also run `pip install audioop-lts`. Python 3.13 removed a module that `pydub` needs, and this package puts it back.

3. Install **FFmpeg** (used to cut and export the video) and make sure `ffmpeg` works in a terminal. You can get it from [ffmpeg.org](https://ffmpeg.org/download.html) or with `winget install ffmpeg`.
4. Install the voice generator. It needs an NVIDIA graphics card; see [TTS/TTSFast/README.md](TTS/TTSFast/README.md):

   ```bash
   pip install faster-qwen3-tts gradio soundfile torch
   ```

5. Copy `launcher_config.example.json` to `launcher_config.json`. You can also skip this and enter your API key on the Settings screen later.
6. The race engineer has its own setup (wheel button, persona, voice). See [RaceEngineer/README.md](RaceEngineer/README.md). Run `RaceEngineer\setup_wheel.bat` once to pick your push-to-talk button.

## Start the app

Double-click **`BAD AI.pyw`**. It opens without a console window.

You can also run it from a terminal:

```bash
python launcher.py
```

The app has three screens, shown along the top:

| Screen | What it's for |
| --- | --- |
| **Race** | Pick your sim and go racing. |
| **My races** | Every race you've recorded. Open one to make its replay. |
| **Settings** | Gemini key, where your screen recordings are saved, and the race engineer. |

## Map the track first (Corner Mapper)

> **Important:** map the track with the **Corner Mapper** before you race on it. It must be done **before the race is recorded**, because the recorder writes the corner names into the log as it goes. Without a map, the AI can't tell where overtakes and accidents happened, and the commentary gets vague.

You only need to do this once per track layout. If you start a session on a track that has no map, the live session screen shows a warning with an **Open the Corner Mapper** button, so you can map it before the race you want to keep.

1. Open the Corner Mapper from any of these places:
   - the **Corner Mapper** links under *Ready to race?* on the **Race** screen
   - **Settings** → **Tools**
   - the **Corner Mapper** button on the live session screen
2. Drive a lap and mark each part of the track: not just the corners, but the straights, chicanes and other named sections too (for example *Start/finish straight*, *Back straight*). The more of the lap is named, the better the AI can place what happened.

## Set up OBS recording (once)

The Camera Director can start and stop the OBS recording for you. This is what the **Record with OBS** tick in its **Recording (OBS)** box switches on.

| | Ticked | Not ticked |
| --- | --- | --- |
| **Opening OBS** | You open OBS yourself, before **Play Sequence**. The app never opens it. | You open OBS yourself. |
| **Scene** | **Play Sequence** switches OBS to the scene you picked for this sim. | You pick it in OBS. |
| **Record** | **Play Sequence** presses record in OBS. If OBS is already recording, it carries on with that recording. | You press record in OBS. |
| **Pause** | **Space** pauses the replay, the camera plan and the recording together. | You pause OBS yourself. |
| **Stop** | **Stop Recording** in the Camera Director stops OBS, and the video becomes the race's replay video by itself. | You stop OBS, then pick the video with **Use this** on the race screen. |
| **Lining up the video** | The Camera Director measures where the race sits in the video, so **Review & sync the events** opens already lined up. | You scrub to the green flag in Review & sync. |

The tick changes nothing in the sim: you set up the replay the same way either way (see [1. Film the replay](#1-film-the-replay)). Each sim's Camera Director remembers its own tick and scene.

You need **OBS 28 or newer**, which has the WebSocket server built in (check in OBS under *Help* → *About*). Do this once:

1. **Switch on OBS's WebSocket server** (this is how the app talks to OBS). In OBS, open **Tools** → **WebSocket Server Settings**, tick **Enable WebSocket server**, and click **OK**. Leave everything else as it is.
2. **Check the app can reach OBS.** In the app, open **Settings** → **OBS (recording)** and press **Test connection**. It should say *Connected to OBS…* and list your scenes. If it doesn't, the message says what's wrong.
   - There's no password to copy: with OBS on the same PC, leave **Server port** and **Server password** blank and the app reads them from OBS.
   - Only if OBS runs on a different PC: put that PC's IP address in **Server IP**, and copy the port and password from OBS (**Tools** → **WebSocket Server Settings** → **Show Connect Info**), then press **Save settings**.
3. **Pick a scene for each sim.** If your AMS2 and RaceRoom recordings use different OBS scenes, each Camera Director remembers its own. The choice is saved on this PC only (`obs_scenes.json`, never shared or updated by the app), because everyone's OBS has its own scenes. On a new PC both start on **(current scene)**.
   - Open the **AMS2** Camera Director (on an AMS2 race). In its **Recording (OBS)** box, press **R** to load your OBS scenes, then pick your AMS2 scene from **Scene**.
   - Do the same in the **RaceRoom** Camera Director with your RaceRoom scene.
   - Leave it on **(current scene)** if you'd rather switch scenes in OBS yourself.
4. **Check the recording format.** In OBS under **Settings** → **Output** → **Recording**, record straight to **MP4** (or *Hybrid MP4*), as now. If OBS records MKV and remuxes it to MP4 afterwards, the race is given the MKV, so pick the MP4 yourself with **Use this**.

While filming, don't pause the recording in OBS. Press **Space** to pause and **Stop Recording** in the Camera Director to finish. That keeps the video lined up with the log.

Don't want OBS controlled? Untick **Record with OBS** in the Camera Director. Then you record yourself, as before, and line the video up by hand in Review & sync.

## Racing

1. Mapped this track yet? If not, run the [Corner Mapper](#map-the-track-first-corner-mapper) first.
2. On the **Race** screen, click the **AMS2** or **RaceRoom** logo.
3. The race engineer and the race recorder start in the background, and the screen shows the live session.
4. Start the sim and race as usual. Hold **Caps Lock** (or your wheel button) to talk to your engineer.
5. When you're done, click **Stop session** or just close BAD AI. Both stop cleanly and your races are saved.

What gets recorded:

- **Only race sessions.** Practice and qualifying aren't recorded as races; recording starts by itself when a race session begins. During qualifying the recorder only keeps every driver's best lap, and the next race on the same track (within 6 hours) takes them for its starting grid.
- **Only races that ran at least 5 minutes** from the green flag. Restarts, quick tests and races you quit early are thrown away.
- Every race gets its own folder, named after the date, time, track and car, e.g. `Races\2026-10-27 12.16 Circuit Zolder - Grand Prix - Super Touring`.

> **Tip:** If the end of a live race isn't detected (it sometimes isn't in timed races), press **F12** on the last lap. You don't need to when logging an AMS2 replay (see below).

### Engineer only, or recorder only

Under the logos are two switches, **Race engineer** and **Race recorder** (your choice is remembered). At least one is always on.

| Engineer | Recorder | Use it for |
| --- | --- | --- |
| ON | ON | Racing with the engineer, and keeping the race for a replay (the default). |
| ON | OFF | Just the engineer on the radio. Nothing is recorded; use this if you never make replays. |
| OFF | ON | Just recording, e.g. logging an AMS2 replay to make a new race. |

To make a new race from an **AMS2 replay**:

1. Set the engineer **OFF** (recorder **ON**) and click the **AMS2** logo.
2. In AMS2, open the race replay and play it **from the start**, past the green flag, to the finish. Don't rewind once the race has started — the recorder would take that as a restart.
3. When the replay reaches its end, AMS2 jumps back to the start of the replay and the recorder saves the race by itself. Then click **Stop session**. The race appears in **My races** like any other.

AMS2 doesn't say when a race has finished during a replay, so the recorder works the finish out itself when you stop: the winner is the first car to complete the last lap, and every other car finishes the next time it crosses the line. The **Activity** panel then shows *Race end worked out from the replay* with the winner. Let the replay run to its end (or at least until the cars you care about have crossed the line) before you stop. If you stop while the cars are still racing, no finish is written. Pressing **F12** on the last lap still works and takes priority if you'd rather mark the finish yourself.

**If the replay's leaderboard is stuck** (nobody changes position and every gap stays at 0), the normal recorder has nothing to go on. AMS2 sometimes plays a replay this way. Use the replay recorder instead:

1. On the start screen, click **AMS2 replay with a stuck leaderboard? Use the replay recorder**.
2. Type the race length: `15` for 15 minutes, `15+1` for 15 minutes plus a lap, or `12 laps`. It gives the graphics the time remaining and the recorder the finish. If you leave it blank there is no time remaining, and the finish is worked out from the cars as above. That fails when the replay ends within seconds of the last cars finishing, so press **F12** on the last lap to be sure.
3. Click **Start recording**, then play the replay from the beginning, so the starting grid is recorded.

It works out the positions, gaps and race clock from where the cars are on track, and saves the same race files as the normal recorder. You can pause, fast-forward or rewind: after a rewind it waits until the replay is back where it was. Jumping ahead leaves a hole in the race log.

RaceRoom doesn't share driver data during replays, so RaceRoom races have to be recorded live.

## Making a replay

Go to **My races** and click **Make replay** on a race. The race screen shows the steps on the left. Each step explains what to do, and the next button to press is always the red one.

At a glance:

| Step | What you do |
| --- | --- |
| **Race notes** | Type a few notes about the race (optional). |
| **1. Film the replay** | Open OBS. Camera Director: **Generate (Gemini)**, then **Play Sequence**. It starts the OBS recording on the sim's scene. **Stop Recording** when the replay ends. |
| **2. Build the event list** | **Run** the merge, **Run** the event picker, then check the events in **Review & sync the events**. They open already lined up with the video. |
| **3. Write the commentary** | Starting grid and qualifying times (optional), then **Run** spice, line lengths and commentary. |
| **4. Voice it** | Record the voices in the browser, then **Run** the stitcher. |
| **5. Graphics** | Set up the graphics (optional), then **Run** the pop-up planner. |
| **6. Export** | **Run** and make a coffee. |

The full walkthrough is below.

> **Before you start:** has the track been mapped with the [Corner Mapper](#map-the-track-first-corner-mapper)? It has to be done **before the race is recorded**, otherwise the log can't say where things happened.

### Race notes

Type in anything the AI should know: the championship, storylines, rivalries, nicknames, how to pronounce names. They save automatically.

These notes are sent to the AI models (the spice step, the commentary writer and the graphics). You can leave them blank, but then the AI invents more of the story itself. **Camera notes** are only read by the Camera Director.

### 1. Film the replay

This step makes the pictures for your video: the sim plays the replay, the **Camera Director** switches cameras, and OBS records it. Set up OBS first, once (see [Set up OBS recording](#set-up-obs-recording-once)).

1. On the **Camera Director** step, press **Open**. The Camera Director opens in its own window.
2. Press **Generate (Gemini)**. The race log is sent to Gemini, which plans the camera shots. Wait until it's done (this enables **Play Sequence**).
3. **Open OBS yourself** (the app never opens it) and load the race replay in the sim. In the Camera Director's **Recording (OBS)** box, check that **Record with OBS** is ticked and your scene for this sim is picked.
4. **Sync the log time to the sim time** in the **Sync Tools** box:
   - **Log Green Flag** is filled in for you from the green flag line in the race log.
   - **AMS2:** nothing else to do. The Camera Director assumes the lights go green 6 seconds into the replay, then corrects itself from the replay's own clock once the race is under way (see step 6).
   - **RaceRoom:** in the sim, scrub the replay to the moment the lights go green and read the replay time. Type it into **Sim Green Flag** (for example `1:12`; `0:01:12` and `72` work too). **Time Offset** updates by itself, with no button to press.
5. **Get the sim ready.** Set up anything you want on screen now, such as AMS2's track map: the Camera Director only switches cars and cameras.
   - **AMS2:** go back to the very start of the replay (time zero). Open the replay bar and get the red play button highlighted: press it and quickly pause again. Leave the bar open.
   - **RaceRoom:** go back to the very start of the replay (time zero). The Camera Director presses play in RaceRoom itself.
6. In the Camera Director, press **Play Sequence**:
   - With **Record with OBS** ticked, OBS switches to your scene and starts recording. You don't press record in OBS.
   - **AMS2:** the countdown under the timer counts down about 6 seconds to the first camera cut. That cut presses **Enter** in AMS2, and with the play button highlighted, that **Enter** is what starts the replay. Once the race is under way, the Camera Director reads AMS2's replay clock (the same clock the race log was timed with) and lines the camera plan up with it. The Activity Log then says *Synced to the AMS2 replay clock*. So the countdown doesn't need to be exact.
   - **RaceRoom:** the Camera Director presses play in RaceRoom and starts the camera plan at the same moment.
7. Close the sim's replay bar once the replay is playing (before the green flag) so it isn't in the video. Then leave the sim alone: don't rewind or skip, because the camera plan won't follow. The Camera Director switches cameras for you.
8. Need to pause? Press **Space**. It pauses the replay, the camera plan and the OBS recording together, and **Space** again resumes all three. Don't pause in OBS or in the sim.
9. When the replay ends, press **Stop Recording** in the Camera Director's **Recording (OBS)** box. OBS saves the video, and it becomes this race's **Replay video** by itself.

#### Made a mistake? Start again

If something's wrong once you've pressed **Play Sequence** (the replay bar is still showing, the track map isn't up, the wrong camera), start again. There's no need to stop OBS.

1. Press **Stop Sequence** (the same button). The camera plan stops. RaceRoom's replay pauses; AMS2's keeps playing. The OBS recording keeps going.
2. Fix what was wrong, then go back to the very start of the replay in the sim, as in step 5 (AMS2: play button highlighted again).
3. Press **Play Sequence**. It carries on with the same OBS recording, measures the video again, starts the camera notes afresh (the previous ones are kept in the race's `history` folder), and syncs to the replay clock again.

The false start stays at the beginning of the video, but nothing uses it: the export starts just before the first commentary. If you'd rather have a clean file, also press **Stop Recording** before step 3, and **Play Sequence** starts a new recording.

> **Reset the sim first, then press Play Sequence.** AMS2: the Camera Director syncs to the replay clock once, the first time it sees the race running. If the replay is still sitting mid-race (even paused) when you press **Play Sequence**, it syncs to that point and the cameras are off for the whole run. If that happens, start again.

The Camera Director saves where the race sits in the video as `02_video_sync.json` in the race folder. The next step uses it to line the events up with the video. Its Activity Log shows the measurement, for example *Video offset +14.32s*.

**If you stopped the recording in OBS instead**, or recorded without OBS, tell the app which video you recorded: the **Replay video** box on the race screen suggests your newest recordings (from the folder set in **Settings**). Click **Use this** next to it, or **Choose file…** to pick it yourself.

**If OBS can't be reached** when you press **Play Sequence**, the Camera Director says why and asks whether to play anyway. If you do, record yourself and line the video up by hand in the next step.

### 2. Build the event list

1. **Merge camera notes into the log:** press **Run**. One click.
2. **Pick the events for commentary:** check the **Prompt** list (the latest prompt is chosen for you) and press **Run**. Wait for the AI to return the events.
3. **Review & sync the events:** press **Open**. The main job here is to make sure your video and the log line up.
   - **Recorded through the Camera Director with OBS:** the events open already lined up. The bar at the bottom of the window says *Lined up with the video automatically* and shows the offset. Check it: double-click the time of the green flag row, press play, and the lights should go green right then.
   - **Not lined up** (the bottom bar says there is no video offset, or the check above is off), line it up by hand:
     1. Fast-forward the video to the start of the race (the green flag).
     2. In the list, click the first event. It should be the green flag.
     3. Press **Sync All to Selected Row**. Every event now lines up with the video.

   You can also add events here or describe them better. If the log only says someone was overtaken but you can see they ran wide into the grass, write *XXX runs wide into the grass*. This helps most with wall contact where the car doesn't stop, because then no accident is logged. The app is good at spotting crashes from several positions lost, so you don't need to add every one.

   Press **Save**. It saves into the race; no file name needed.

### 3. Write the commentary

This page starts with two optional extras for the start of the video: the starting grid and the qualifying times. Then three steps write the script.

**Starting grid before the start (optional).** Tick it and the video opens on a full-screen starting grid while the commentators welcome the viewers and talk through the grid, then fades into the replay.

- **Grid shown for:** how many seconds of commentary before the green flag (5–30, default 10). About 15 seconds works well.
- **Replay starts:** how many seconds before the green flag the replay starts moving (default 2). This keeps the sim's menus out of the video: the video holds the frame at that point under the grid. **Check frame** shows it; pick a moment where the replay is already on screen.
- **Music:** **Add track…** copies a song into the `Music` folder. It plays under the grid, ducks under the commentators and fades out as the replay starts. **Quiet / Normal / Loud** sets its level.
- The grid shows each car's position, name, number, flag, team, logo and car, over the blurred race frame. The car comes from `Graphics\CarPreviews`: the Drivers tab car image when it is a car preview, else the file named after the driver, preferring one named after this race's car (`Thommo_Mini.dds` in a Mini race). The logo comes from the Drivers tab **Logo** (or a logo set as the car image).
- Nothing after the start moves: the intro uses the time before the green flag that was cut away before. Switching it on or off, or changing the length, marks **Work out how long each line can be** out of date, so run the commentary, voices and export again. Changing the music or the replay start only needs a new export.
- The recording has to start at least that long before the green flag; if it doesn't, the intro is shortened to fit.

**Qualifying times (optional).** Pole's lap time and everyone else's gap show on the grid, and the commentators get them too.

- If the recorder was on during qualifying, the times are read from the logs automatically.
- If not, use the **Qualifying times** box under the starting grid settings. Paste the results from the results screen, the league site or a spreadsheet, one driver a line with a lap time (`1:42.315`) or gap (`+0.214`), and press **Read pasted results**.
- Or paste a **screenshot** of the results into the box (Ctrl+V), or pick it with **Read screenshot…**. The AI reads the names and times, and also fills in the drivers' country flags. It needs the Gemini key, and the race's championship chosen at the top of the page.
- Pasted times replace recorded ones. A driver without a time (or a race without any) simply shows none. AMS2 replays carry no qualifying, so paste the results for races logged from a replay.

**Then the three automatic steps** (press **Run** on each, or **Run all**):

1. **Add in spice:** builds the subplots of the race from your notes and the AI's own research. Pick the latest prompt, or write your own. Some prompts are deliberately a little unhinged.
2. **Work out how long each line can be:** gives each event a word budget. It packs in more words per second near the start and then levels off, so the first minute or so is exciting with fewer pauses.
3. **Write the commentary:** pick your commentators in the **Prompt** list. A few commentator pairs come with the app, and it's easy to make your own. Press **Run** and wait for the script.

### 4. Voice it

1. **Record the voices:** press **Open**. This opens the voice generator in your browser and loads the voice model (faster-qwen3-tts).
   - It should find the voices the commentary needs and show them with green ticks. If one isn't ticked, find out why before going on: often a typo in the commentator's name returned by the AI, a prompt that made the AI return the wrong name, or a voice that isn't loaded. This is rare.
   - Change **Limit (0 for all)** from 5 to **0** and press **Start Processing**. This takes a while.
   - You can keep or redo clips as they come in, or just leave it to run. The model unloads itself a minute after it finishes.
   - When it's done, press **Stop** on the step and close the browser tab.
2. **Stitch the audio together:** press **Run**. It joins the clips into one commentary track (`10_commentary_audio.wav`).

### 5. Graphics

1. **Graphics setup (optional, but a nice touch):** press **Open** for a preview of your race video where you set up the timing tower, branding, drivers and pop-ups. There's a lot in here; see [Graphics in detail](#graphics-in-detail). Most settings carry over to your next race. Save and close when you're done.
2. **Plan the pop-up graphics:** press **Run**. The AI works out the timings and the extra pop-up boxes to go with your setup. You can go back to Graphics setup to check the plan under **Planned Graphics**, but it's usually right.

### 6. Export

Press **Run** and make a cup of coffee. A 30-minute video takes about 10 minutes to export with FFmpeg. Then press **Watch it**.

### Step badges and prompts

How the step badges work:

- **Done** — the step's file exists.
- **Ready** — everything the step needs is there.
- **Waiting** — something earlier is missing. The card says what.
- **Out of date** — something the step reads changed after it ran (for example, you re-reviewed the events). Run it again.

Every AI step has a **Prompt** list (the app remembers your choice) and a **Copy prompt** button, so you can paste the full prompt into another AI if you prefer.

## Where everything is saved

Each race is one folder in `Races\`, and every file has the same name in every race, so you always know what's what:

| File | Made by |
| --- | --- |
| `race.json` | The app: sim, track, date, length, drivers, chosen video |
| `00_qualifying.json` | Qualifying times: the recorder, or pasted (text or a screenshot) on the commentary step |
| `race_notes.txt`, `camera_notes.txt` | You (Race notes step) |
| `01_race_log.txt` | The race recorder |
| `01_race_log_timing.jsonl` | The race recorder (live timing for the graphics) |
| `02_camera_sequence.json`, `02_director_notes.txt` | Camera Director |
| `02_video_sync.json` | Camera Director: where the race log sits in the OBS recording (video time = log time + offset) |
| `03_combined_log.txt` | Merge camera notes into the log |
| `04_events.txt` | Pick the events for commentary |
| `05_events_reviewed.txt` | Review & sync the events |
| `06_events_spiced.txt` | Add in spice |
| `07_events_timed.txt` | Work out how long each line can be |
| `08_commentary.txt` | Write the commentary |
| `09_audio_clips\` | Record the voices |
| `10_commentary_audio.wav` | Stitch the audio together |
| `11_graphics_setup.json`, `11_graphics_plan.json` | Graphics setup / Plan the pop-up graphics |
| `12_final_video.mp4` | Export the final video |
| `history\` | The previous version of a file, kept whenever a step runs again |
| `debug\` | The graphics AI's prompt and raw reply, and the graphics test clips |

Your screen recording stays where your recorder saved it. The race only remembers its path. Music for the starting grid lives in the `Music` folder next to the app.

**Archive** on a race card moves the race to `Races\_Archive`. Nothing is ever deleted.

## The Activity panel

Nothing opens a console window. Everything the engineer, the recorders and the replay steps print goes to the **Activity** panel. Open it with the **Activity** button at the top right, which also shows how many things are running.

- **Everything** shows all output interleaved. Click a single item to see only its output.
- **Stop selected** stops one item, and **Clear finished** tidies the list.
- When an automatic step runs, the panel opens on it, so you can watch the AI think.

Tools with their own window (Camera Director, Review & Sync, Graphics setup, the voice generator) still open their window. Only the console behind them is gone.

## Settings

- **Gemini (AI):** API key, the model used by the replay steps and max output tokens.
- **Thinking level for each step:** how long Gemini thinks in the camera director (per sim), event picking, spice, commentary, graphics plan, and screenshot and driver detail reading.
- **Replay recordings:** the folder OBS (or your recorder) saves to, so the newest videos can be suggested. Default: your Windows *Videos* folder.
- **OBS (recording):** how the Camera Director reaches OBS's WebSocket server to record for you. With OBS on this PC, leave the port and password blank: they're read from OBS. **Test connection** checks it. See [Set up OBS recording](#set-up-obs-recording-once).
- **Race engineer:** persona, emotion, push-to-talk, models and strategy options. These are saved on top of `RaceEngineer\config.yaml`; anything else is edited in that file.
- **Tools:** the **Corner Mapper** for AMS2 and RaceRoom. Drive a lap to map a track's corners and straights, so the log and commentary can say where things happened. Do it before the race is recorded (see [Map the track first](#map-the-track-first-corner-mapper)).

Settings are saved when you click **Save settings** or leave the screen.

## Graphics in detail

**Graphics setup** opens a preview of your race video:

- **Layout tab:** pick a region (leaderboard, map, logo, pop-ups, ticker, team radio) and drag a box over the video to place it.
- **Branding tab:** championship name, season, round, logo (from `Graphics\Logos`) and colours. Sponsor and manufacturer logos go here too.
- **Drivers tab:** links each name in the race log to a display name, a car image from `Graphics\CarPreviews` and a team logo from `Graphics\Logos`. **AI fill from race notes** reads your notes for numbers, countries and liveries. **Preview starting grid** shows the pre-race grid on the preview.
- **Championships:** the bar under the header shows the championship you're working in. Championships hold the branding, layout and every driver, and live in `Graphics\Championships`. When one is overwritten or deleted, the old version goes to `Graphics\Championships\Backups` (the last 10 are kept).
- **Timing tower:** both sims get a full timing tower drawn from the live timing the recorder saves (`01_race_log_timing.jsonl`). For AMS2, hide the in-game leaderboard when you record. To go back to a frame around the game's own leaderboard, untick **Show timing tower** on the Layout tab.
- **Automatic graphics:** biggest gainer and loser one minute after the start, a Fastest Lap card, and team-radio quotes for every (Radio) line in the reviewed events. Each can be switched off.
- **Who the camera is on:** a moment after every camera cut, a lower third names the car on screen: its position, flag, name, number, team and logo, the car, the timing sponsor, and a caption of up to 6 words (for example *CHASING PAYNE FOR 2ND*). The cuts come from the Camera Director's notes (`02_director_notes.txt`). **Plan the pop-up graphics** has the AI write the captions; a shot without one gets a caption from the race data. The cards use the pop-up slot when it is free and only show while the camera is still on that car.
- **Pit stop times:** the log only records whole seconds, so each stop gets a small random part (34 becomes 33.859 or 34.121). The same stop always gets the same time, on the pit timer and on the quickest stop stat.
- **Render 30s test clip** checks a section before the full export. The clip is saved in the race's `debug\` folder.

Then **Plan the pop-up graphics** lets the AI choose the moments for driver cards, battles, overtakes, race control, pit stops and stats. Every number on screen comes from the race data. You can review the plan in Graphics setup under **Planned Graphics**.

## Troubleshooting

| Problem | What to do |
| --- | --- |
| A step says **Waiting** | The card names what's missing. Usually an earlier step, or the replay video. |
| An automatic step finished but stays **Ready** | It didn't write its file. Open **Activity**, select the step and read the end of its output (often an API key or quota problem). |
| The engineer or recorder **stopped unexpectedly** | The live screen and the Activity panel show its last messages. |
| No race was saved | Only race sessions of 5 minutes or more are kept. Check the recorder's output in **Activity**. |
| RaceRoom replays have no driver data | RaceRoom doesn't share driver data during replays. Record the race live. |
| The video won't open in **Review & sync the events** (or plays without a picture) | Windows is missing the video codecs. Install the free [K-Lite Codec Pack](https://codecguide.com/download_kl.htm) (the **Basic** version is enough), then open the review window again. |
| The Camera Director says **OBS isn't answering** | Open OBS before pressing **Play Sequence**, and check the WebSocket server is switched on (**Tools** → **WebSocket Server Settings** → **Enable WebSocket server**) and the port matches **Settings** → **OBS (recording)**. |
| **OBS turned down the password** | In **Settings** → **OBS (recording)**, clear **Server password** so it's read from OBS, and press **Save settings**. (OBS on another PC: copy it again from **Tools** → **WebSocket Server Settings** → **Show Connect Info**.) |
| OBS records the wrong scene | In the Camera Director's **Recording (OBS)** box, press **R** and pick the scene again. Each sim's Camera Director keeps its own scene. If the saved scene no longer exists in OBS (renamed, or a different PC), it records whatever scene OBS is showing and says so in its Activity Log. |
| **Review & sync** opens with the events not lined up | The video wasn't recorded through the Camera Director, or it's a different video from the one it recorded (the bottom bar says which). Line it up by hand with **Sync All to Selected Row**. |
| Something in the app itself went wrong | Details are written to `launcher_errors.log` in this folder. |

## Upgrading from the old launcher

Projects from the old launcher (`Projects\`) can be brought into **My races**. On **My races**, click **Import old projects**.

- Every race log of 5 minutes or more becomes a race.
- The files the project made are copied under the new names, so you can carry on where you left off.
- The `Projects` folder itself is not changed.

The old **Scan Files** button is gone: every step writes a fixed file name, so the app always knows what's done.

## Help and contact

Stuck, or found a bug? Find me on Discord (**Spawnwheel**), or open an issue in this repository and I'll get in touch.
