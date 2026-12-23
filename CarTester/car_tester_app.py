"""Car Tester window: record everything AMS2 says about a new car, then hand the result to Claude.

    python car_tester_app.py
"""
import os
import subprocess
import sys
import time
import tkinter as tk
from tkinter import messagebox, ttk

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import recorder as rec_mod  # noqa: E402

BG = "#0b1323"
CARD = "#131e33"
BORDER = "#22314f"
TEXT = "#eef2f8"
MUTED = "#a6b2c8"
DIM = "#6f7d98"
ACCENT = "#e0352b"
SUCCESS = "#33c27a"
WARNING = "#f0a63a"
INPUT = "#0e182b"
FONT = "Segoe UI"
MONO = "Consolas"

RATES = [("10 per second (recommended)", 10), ("5 per second (smallest files)", 5), ("20 per second", 20),
         ("50 per second (biggest files)", 50)]


def recordings():
    try:
        names = [n for n in os.listdir(rec_mod.RECORDINGS_DIR)
                 if os.path.isfile(os.path.join(rec_mod.RECORDINGS_DIR, n, "car_report.json"))]
    except OSError:
        return []
    return sorted(names, reverse=True)


def size_text(n):
    for unit in ("bytes", "KB", "MB", "GB"):
        if n < 1024 or unit == "GB":
            return f"{n:.0f} {unit}" if unit == "bytes" else f"{n:.1f} {unit}"
        n /= 1024


def lap_text(t):
    return rec_mod.lap_time_text(t) or "-"


class App:
    def __init__(self, root):
        self.root = root
        root.title("Car Tester - AMS2")
        root.configure(bg=BG)
        root.geometry("980x840")
        root.minsize(900, 680)
        self.recorder = None
        self.notes = ""
        self.closing = False
        self.flash_until = 0.0

        style = ttk.Style(root)
        try:
            style.theme_use("clam")
        except tk.TclError:
            pass
        style.configure("TCombobox", fieldbackground=INPUT, background=CARD, foreground=TEXT, arrowcolor=TEXT,
                        bordercolor=BORDER)
        style.map("TCombobox", fieldbackground=[("readonly", INPUT)], foreground=[("readonly", TEXT)])

        top = tk.Frame(root, bg=BG)
        top.pack(fill="x", padx=20, pady=(16, 6))
        tk.Label(top, text="Car Tester", bg=BG, fg=TEXT, font=(FONT, 20, "bold")).pack(anchor="w")
        tk.Label(top, text="For a new season: press Record, drive the new car in AMS2, then Stop. Everything the "
                           "game's shared memory gives about the car is saved as car_report.json (plus every sample "
                           "in telemetry.csv). Give the report to Claude with the prompt in ask_claude.txt and it "
                           "will tell you what the car has and how it behaves. Changing car or track starts a new "
                           "recording; time in the garage, menus and replays is skipped.",
                 bg=BG, fg=MUTED, font=(FONT, 9), wraplength=930, justify="left").pack(anchor="w")

        # Recording controls
        form = self._card(root)
        row = tk.Frame(form, bg=CARD)
        row.pack(fill="x")
        self.record_btn = self._button(row, "●  Record", self.toggle, primary=True)
        self.record_btn.pack(side="left")
        tk.Label(row, text="Samples", bg=CARD, fg=MUTED, font=(FONT, 9)).pack(side="left", padx=(18, 6))
        self.rate_var = tk.StringVar(value=RATES[0][0])
        self.rate_box = ttk.Combobox(row, textvariable=self.rate_var, state="readonly", width=28,
                                     values=[r[0] for r in RATES])
        self.rate_box.pack(side="left")
        self.state_label = tk.Label(row, text="Not recording", bg=CARD, fg=MUTED, font=(FONT, 10, "bold"))
        self.state_label.pack(side="left", padx=(18, 0))

        tk.Label(form, text="Notes for this test (setup, what you tried, how it felt) - saved in the report",
                 bg=CARD, fg=MUTED, font=(FONT, 9)).pack(anchor="w", pady=(12, 2))
        self.notes_box = tk.Text(form, height=3, bg=INPUT, fg=TEXT, insertbackground=TEXT, relief="flat",
                                 font=(FONT, 10), highlightthickness=1, highlightbackground=BORDER, wrap="word")
        self.notes_box.pack(fill="x")
        self.notes_box.bind("<KeyRelease>", lambda e: self._notes_changed())

        mark = tk.Frame(form, bg=CARD)
        mark.pack(fill="x", pady=(8, 0))
        self.mark_var = tk.StringVar()
        entry = tk.Entry(mark, textvariable=self.mark_var, bg=INPUT, fg=TEXT, insertbackground=TEXT, relief="flat",
                         font=(FONT, 10), highlightthickness=1, highlightbackground=BORDER, width=60)
        entry.pack(side="left", ipady=3)
        entry.bind("<Return>", lambda e: self.add_marker())
        self._button(mark, "Add marker", self.add_marker).pack(side="left", padx=(8, 0))
        tk.Label(mark, text="e.g. \"switched to wet tyres\" - stamped with the time and lap", bg=CARD, fg=DIM,
                 font=(FONT, 9)).pack(side="left", padx=(10, 0))

        # Live view
        live = self._card(root)
        self.live = {}
        grid = tk.Frame(live, bg=CARD)
        grid.pack(fill="x")
        cells = [("car", "Car"), ("track", "Track"), ("session", "Session"), ("lap", "Lap"),
                 ("speed", "Speed"), ("gear", "Gear / RPM"), ("last", "Last lap"), ("best", "Best valid lap"),
                 ("laps", "Laps recorded"), ("samples", "Samples"), ("time", "Time on track"), ("size", "Files so far")]
        for i, (key, title) in enumerate(cells):
            r, c = divmod(i, 4)
            cell = tk.Frame(grid, bg=CARD)
            cell.grid(row=r, column=c, sticky="w", padx=(0, 28), pady=4)
            tk.Label(cell, text=title, bg=CARD, fg=DIM, font=(FONT, 8)).pack(anchor="w")
            lbl = tk.Label(cell, text="-", bg=CARD, fg=TEXT, font=(FONT, 11, "bold"), anchor="w", width=24)
            lbl.pack(anchor="w")
            self.live[key] = lbl
        self.memory_label = tk.Label(live, text="", bg=CARD, fg=DIM, font=(FONT, 8), anchor="w", justify="left",
                                     wraplength=900)
        self.memory_label.pack(anchor="w", pady=(6, 0))

        # Recordings
        lst = self._card(root, expand=True)
        tk.Label(lst, text="Recordings", bg=CARD, fg=TEXT, font=(FONT, 11, "bold")).pack(anchor="w")
        body = tk.Frame(lst, bg=CARD)
        body.pack(fill="both", expand=True, pady=(6, 0))
        self.listbox = tk.Listbox(body, bg=INPUT, fg=TEXT, selectbackground=BORDER, selectforeground=TEXT,
                                  relief="flat", font=(MONO, 10), highlightthickness=1, highlightbackground=BORDER,
                                  activestyle="none")
        self.listbox.pack(side="left", fill="both", expand=True)
        self.listbox.bind("<Double-Button-1>", lambda e: self.open_folder())
        side = tk.Frame(body, bg=CARD)
        side.pack(side="left", fill="y", padx=(10, 0))
        self._button(side, "Open folder", self.open_folder).pack(fill="x")
        self._button(side, "Copy prompt for Claude", self.copy_prompt).pack(fill="x", pady=(6, 0))
        self._button(side, "Open report", self.open_report).pack(fill="x", pady=(6, 0))
        self._button(side, "Refresh", self.refresh_list).pack(fill="x", pady=(6, 0))
        self.list_info = tk.Label(side, text="", bg=CARD, fg=DIM, font=(FONT, 8), justify="left", wraplength=190)
        self.list_info.pack(anchor="w", pady=(10, 0))
        self.listbox.bind("<<ListboxSelect>>", lambda e: self._show_selected())

        self.refresh_list()
        root.protocol("WM_DELETE_WINDOW", self.close)
        self.tick()

    # ------------------------------------------------------------------ widgets

    def _card(self, parent, expand=False):
        f = tk.Frame(parent, bg=CARD, padx=16, pady=12, highlightthickness=1, highlightbackground=BORDER)
        f.pack(fill="both" if expand else "x", expand=expand, padx=20, pady=6)
        return f

    def _button(self, parent, text, cmd, primary=False):
        bg = ACCENT if primary else CARD
        return tk.Button(parent, text=text, command=cmd, bg=bg, fg=TEXT, activebackground=BORDER,
                         activeforeground=TEXT, relief="flat", bd=0, padx=14, pady=5,
                         font=(FONT, 10, "bold" if primary else "normal"), highlightthickness=1,
                         highlightbackground=BORDER, cursor="hand2")

    def _notes_changed(self):
        self.notes = self.notes_box.get("1.0", "end").strip()

    # ------------------------------------------------------------------ recording

    def toggle(self):
        if self.recorder and self.recorder.busy():
            self.recorder.stop()
            self.record_btn.config(text="Saving…", state="disabled")
            return
        rate = dict(RATES)[self.rate_var.get()]
        try:
            self.recorder = rec_mod.Recorder(rate_hz=rate, notes=lambda: self.notes)
        except Exception as e:
            messagebox.showerror("Car Tester", f"Could not read AMS2's shared memory header:\n{e}", parent=self.root)
            return
        self.recorder.start()
        self.record_btn.config(text="■  Stop and save")
        self.rate_box.config(state="disabled")

    def add_marker(self):
        text = self.mark_var.get().strip()
        if not text:
            return
        if self.recorder and self.recorder.mark(text):
            self.mark_var.set("")
            self.flash(f"Marker added: {text}")
        else:
            messagebox.showinfo("Car Tester", "Markers are added while a recording is running and the car is on "
                                              "track.", parent=self.root)

    def tick(self):
        r = self.recorder
        if r:
            st = r.status()
            busy = r.busy()
            colour = SUCCESS if st["state"] == "Recording" else (WARNING if busy else MUTED)
            text = st["state"] if busy else "Not recording"
            if st.get("error"):
                text, colour = st["error"], ACCENT
            if time.monotonic() > self.flash_until:
                self.state_label.config(text=text, fg=colour)
            live = self.live
            live["car"].config(text=f"{st.get('car') or '-'}"[:30])
            live["track"].config(text=f"{st.get('track') or '-'} {st.get('variation') or ''}"[:30])
            live["session"].config(text=(st.get("session") or "-").replace("SESSION_", "").title())
            live["lap"].config(text=str(st.get("lap") or "-"))
            live["speed"].config(text=f"{st['speed_kph']:.0f} km/h" if st.get("speed_kph") is not None else "-")
            live["gear"].config(text=f"{st['gear']}  /  {st['rpm']:.0f}" if st.get("rpm") is not None else "-")
            live["last"].config(text=lap_text(st.get("last")))
            live["best"].config(text=lap_text(st.get("best")))
            live["laps"].config(text=str(st.get("laps", "-")))
            live["samples"].config(text=f"{st.get('samples', 0):,}")
            secs = st.get("seconds")
            live["time"].config(text=f"{int(secs // 60)}:{int(secs % 60):02d}" if secs else "-")
            folder = st.get("folder")
            if folder and os.path.isdir(folder):
                total = sum(os.path.getsize(os.path.join(folder, f)) for f in os.listdir(folder))
                live["size"].config(text=size_text(total))
            m = r.memory_report()
            if m.get("game_version") is not None:
                warn = ("  " + " ".join(m["warnings"])) if m["warnings"] else ""
                self.memory_label.config(
                    text=f"Shared memory: game version {m['game_version']}, build {m['game_build']}; header version "
                         f"{m['header_version']} ({m['header_source']}).{warn}",
                    fg=WARNING if m["warnings"] else DIM)
            if not busy and self.record_btn.cget("text") != "●  Record":
                self.record_btn.config(text="●  Record", state="normal")
                self.rate_box.config(state="readonly")
                self.refresh_list()
                if st["finished"]:
                    names = "\n".join(os.path.basename(f) for f in st["finished"])
                    self.flash(f"Saved {len(st['finished'])} recording(s)")
                    if self.closing:
                        self.root.destroy()
                        return
                    messagebox.showinfo("Car Tester", f"Saved:\n{names}\n\nSelect it below and use Copy prompt for "
                                                      "Claude, then attach car_report.json.", parent=self.root)
                elif self.closing:
                    self.root.destroy()
                    return
                elif not st.get("error"):
                    self.flash("Nothing recorded - the car was never on track")
        self.root.after(250, self.tick)

    # ------------------------------------------------------------------ recordings

    def refresh_list(self):
        self.items = recordings()
        self.listbox.delete(0, "end")
        for name in self.items:
            self.listbox.insert("end", name)
        if self.items:
            self.listbox.selection_set(0)
        self._show_selected()

    def _selected(self):
        sel = self.listbox.curselection()
        if not sel:
            return None
        return os.path.join(rec_mod.RECORDINGS_DIR, self.items[sel[0]])

    def _show_selected(self):
        folder = self._selected()
        if not folder:
            self.list_info.config(text="No recordings yet." if not self.items else "")
            return
        lines = []
        for f in ("car_report.json", "lap_stats.csv", "telemetry.csv"):
            p = os.path.join(folder, f)
            if os.path.isfile(p):
                lines.append(f"{f}: {size_text(os.path.getsize(p))}")
        self.list_info.config(text="\n".join(lines))

    def open_folder(self):
        folder = self._selected() or rec_mod.RECORDINGS_DIR
        os.makedirs(folder, exist_ok=True)
        os.startfile(folder)

    def open_report(self):
        folder = self._selected()
        if folder:
            subprocess.Popen(["notepad.exe", os.path.join(folder, "car_report.json")])

    def copy_prompt(self):
        folder = self._selected()
        if not folder:
            return
        path = os.path.join(folder, "ask_claude.txt")
        try:
            with open(path, encoding="utf-8") as f:
                text = f.read()
        except OSError:
            messagebox.showerror("Car Tester", f"No prompt in {folder}", parent=self.root)
            return
        self.root.clipboard_clear()
        self.root.clipboard_append(text)
        self.flash("Prompt copied - paste it into Claude and attach car_report.json")

    def flash(self, text):
        self.state_label.config(text=text, fg=SUCCESS)
        self.flash_until = time.monotonic() + 3

    def close(self):
        if self.recorder and self.recorder.busy():
            if not messagebox.askyesno("Car Tester", "A recording is running. Stop and save it, then close?",
                                       parent=self.root):
                return
            self.closing = True
            self.recorder.stop()
            self.record_btn.config(text="Saving…", state="disabled")
            return
        self.root.destroy()


def main():
    root = tk.Tk()
    App(root)
    root.mainloop()


if __name__ == "__main__":
    main()
