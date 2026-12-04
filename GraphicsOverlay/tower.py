"""Full timing tower, drawn from recorded live timing (RaceRoom and AMS2).

WEC-style: logo and race clock on top, an accent title bar, one row per car (position, team/make
logo, car number in the driver's colour, the flag behind the name, name and interval/gap), class bars in multi-class races and a flag/event footer.
The value column cycles through the configured modes, and cars that change places slide
past each other. The tower is only as wide as its names need (up to the configured width), and
turns yellow while a yellow flag is out.
"""
import bisect
import colorsys
import hashlib
import os

from PIL import Image, ImageChops, ImageDraw

from . import config as gcfg
from .drawing import (add_shadow, ease_in, ease_out, ellipsize, fit_font, fit_image, font, h_gradient,
                      load_image, race_number_font, rgba, round_outline, round_rect, text_vcenter, text_w)
from .race_data import norm_key
from .templates import FASTEST_PURPLE, FLAG_COLORS, contrast_text
from .timing import FINISH_FINISHED, row_value

SWAP_DUR = 0.8     # seconds for two rows to trade places
FLASH_DUR = 3.0    # a car that gained/lost places stays tinted this long
FLASH_STEPS = 10
HEADER_H = 92
TITLE_H = 28
FOOTER_H = 30
CLASS_H = 26
GAP = 2            # space between rows
MIN_W = 250
SEE_THROUGH = 0.78  # the rows' panel without a game leaderboard to cover (RaceRoom): dark enough for the names
NAME_STYLE = 'bold'  # full-width Bahnschrift: condensed letters blur together at tower sizes
NAME_SHADOW = (0, 0, 0, 170)
OUTLIER_RATIO = 1.4  # a name this much wider than the next longest doesn't set the tower's width
                     # (real long surnames like NIRRENGARTEN run ~1.3x the next one, so they still set it)
MODE_LABELS = {'interval': 'INTERVAL', 'gap': 'LEADER', 'name': ''}  # 'team' in older configs is skipped
MAKE_DIR = os.path.join(gcfg.GRAPHICS_DIR, 'Manufacturers')
YELLOW = rgba('#FFD200')
YELLOW_DARK = rgba('#C99A00')
# Recognisable chip colours for common makes; anything else gets a stable colour from its name
MAKE_COLORS = gcfg.MAKE_COLORS
CLASS_COLORS = ['#E10600', '#19C463', '#2D7FF9', '#FFC400', '#A239FF', '#FF7A00']
NUMBER_SIZE = 0.88   # car numbers: this share of the name's font size
NUMBER_LEAN = 0.2    # ... leaned forward like a number on a car door
NUMBER_OUTLINE = (8, 10, 14, 235)
FLAG_ROW_W = 5.5     # the flag behind a name is this many row heights long
FLAG_ALPHA = 0.55    # ... this strong at the start, fading out to nothing
FLAG_HOLD = 0.1      # ... and starts fading after this share of its length
FLAG_DARKEN = 0.15


def stable_color(text):
    h = int(hashlib.md5(text.encode('utf-8')).hexdigest()[:6], 16)
    r, g, b = colorsys.hls_to_rgb((h % 360) / 360.0, 0.42, 0.65)
    return '#%02X%02X%02X' % (int(r * 255), int(g * 255), int(b * 255))


def _names_width(widths):
    """Width the name column is sized to: the longest name, unless it (or a few) stand far out from the rest, in
    which case the next longest. One driver with a huge surname then gets cut short (…) instead of stretching the
    whole tower for everyone."""
    ws = sorted(widths or [80], reverse=True)
    drops = max(1, len(ws) // 10)
    while drops and len(ws) > 1 and ws[0] > ws[1] * OUTLIER_RATIO:
        ws.pop(0)
        drops -= 1
    return ws[0]


def initials(make):
    words = [w for w in make.replace('-', ' ').split() if w]
    if len(words) > 1:
        return ''.join(w[0] for w in words[:3]).upper()
    return make[:3].upper()


class TimingTower:
    def __init__(self, tpl):
        self.tpl = tpl
        self.cfg = tpl.cfg
        self.race = tpl.race
        self.timing = self.race.timing
        self.th = tpl.th
        self.lay = self.cfg['layout']['tower']
        modes = [m.strip().lower() for m in str(self.lay.get('cycle') or 'interval').split(',')]
        # Gaps to the leader need recorded timing; the race log's standings only have intervals
        self.modes = [m for m in modes if m in MODE_LABELS and (m != 'gap' or self.timing.recorded)] or ['interval']
        self.cycle_sec = max(3.0, float(self.lay.get('cycle_sec') or 15))
        self._cache = {}
        self._make_logos = {}
        self._numbers = {}       # (number, colour, size) -> leaned number image
        self._flag_strips = {}   # (country, w, h) -> faded flag strip behind a name
        self._make_files = gcfg.list_images(MAKE_DIR)
        self.fps = 30.0
        # AMS2 must be recorded with its own leaderboard up, so there the tower is fully opaque and grows to
        # cover the in-game board (the Leaderboard region in Graphics Setup marks where it is)
        self.cover = self._hud_rect() if self.race.has_hud else None
        self.opaque = self.cover is not None
        if self.opaque:
            self.panel = self.th.panel_solid
            self.row_bg = self.th.panel_hi[:3] + (255,)
        else:
            # RaceRoom: one see-through panel behind the rows (F1 style) and only a faint lift on each row, so the
            # race shows through and the team logos stand out instead of sitting on a dark plate
            self.panel = self.th.panel_solid[:3] + (int(255 * SEE_THROUGH),)
            self.row_bg = (255, 255, 255, 12)
        self.x, self.y = self.lay['x'], self.lay['y']
        if self.cover:
            self.x, self.y = min(self.x, self.cover[0]), min(self.y, self.cover[1])
        self.geom = self._geometry()
        self.w = self.geom['w']
        # Who holds the fastest lap when (a purple stopwatch on their row)
        self._fl = self.race.fastest_laps_video()
        self._fl_times = [t for t, _ in self._fl]

    # ------------------------------------------------------------------ layout
    def _hud_rect(self):
        """(x0, y0, x1, y1) of the game's own leaderboard, with a few pixels to spare."""
        lb = self.cfg['layout']['leaderboard']
        rows = lb.get('rows') or max(1, len(self.race.drivers))
        m = 4
        return (lb['x'] - m, lb['y'] - m, lb['x'] + lb['w'] + m, lb['y'] + rows * lb['row_h'] + lb['pad'] + m)

    def _class_color(self, cls):
        custom = (self.lay.get('class_colors') or {}).get(cls)
        if custom:
            return rgba(custom)
        idx = self.timing.classes.index(cls) if cls in self.timing.classes else 0
        return rgba(CLASS_COLORS[idx % len(CLASS_COLORS)])

    def _visible(self, rows):
        """Rows to show, grouped by class when multi-class: [(class or None, [row, ...])]."""
        limit = int(self.lay.get('rows') or 0)
        if not self.timing.multiclass:
            return [(None, rows[:limit] if limit else rows)]
        groups = []
        for cls in self.timing.classes:
            members = [r for r in rows if self.timing.driver_class(r['name']) == cls]
            if members:
                groups.append((cls, members))
        if limit:
            per = max(1, limit // max(1, len(groups)))
            groups = [(c, m[:per]) for c, m in groups]
        return groups

    def _geometry(self):
        """Row height that fits every visible row above the tower's bottom limit."""
        names = self.timing.order_names() or self.race.drivers
        rows = [{'name': n} for n in names]
        groups = self._visible(rows)
        n = sum(len(m) for _, m in groups)
        bars = len(groups) if self.timing.multiclass else 0
        top = self.y
        avail = self.lay.get('bottom', 1000) - top - HEADER_H - TITLE_H - FOOTER_H - bars * (CLASS_H + GAP) - 8
        row_h = int(min(self.lay.get('row_h', 34), max(20, avail / max(1, n))))
        fixed_h = HEADER_H + TITLE_H + 6 + 4 + FOOTER_H + bars * (CLASS_H + GAP)
        if self.cover and top + fixed_h + n * row_h < self.cover[3]:
            # Taller rows until the tower reaches below the in-game board
            row_h = int(-(-(self.cover[3] - top - fixed_h) // max(1, n)))
        body_h = n * row_h + bars * (CLASS_H + GAP)
        cols = self._columns(row_h - GAP)
        # Only as wide as the longest short name and the value column need
        f = font(cols['fs'], NAME_STYLE)
        names_w = _names_width([text_w(f, (self.tpl.meta(nm).get('short') or nm).upper()) for nm in names])
        need = cols['name_x'] + names_w + 10 + cols['val_w'] + 4
        w = int(max(MIN_W, min(self.lay.get('w', 400), need)))
        if self.cover:
            w = max(w, int(self.cover[2] - self.x))
        return {'row_h': row_h, 'body_h': body_h, 'w': w,
                'h': HEADER_H + TITLE_H + 6 + body_h + 4 + FOOTER_H}

    def _columns(self, h):
        """Column offsets for a row of height h."""
        # As big as the row allows, so the names still read on a small screen
        fs = max(12, int(h * 0.8))
        # Kept tight so the names start close to the left: the position, the logo and only as wide as the
        # widest car number in the field
        pos_w = int(h * 1.05)
        # Still wide enough for wordmark logos (VOLVO, PING) to read, not just badges
        tile_w = int(h * 1.7)
        num_w = self._number_col_w(h, fs)
        x_tile = 4 + pos_w
        x_num = x_tile + tile_w + 4
        fv = font(fs - 3, 'semibold_cond')
        val_w = 0
        if any(m in ('interval', 'gap') for m in self.modes):
            val_w = int(max(text_w(fv, v) for v in ('+00.000', '+2 LAPS', 'INTERVAL', 'LEADER')) + 18)
        return {'fs': fs, 'pos_w': pos_w, 'tile_w': tile_w, 'x_tile': x_tile, 'num_w': num_w, 'x_num': x_num,
                'name_x': x_num + num_w + 6, 'val_w': val_w}

    def _number_col_w(self, h, fs):
        """Width of the car number column: the widest number in the field as drawn (see _number_img)."""
        key = ('col', h)
        if key not in self._numbers:
            names = self.timing.order_names() or self.race.drivers
            nums = {str(self.tpl.meta(n).get('number') or self.timing.entry(n).get('num') or '') for n in names}
            widths = [self._number_img(n, (255, 255, 255, 255), fs * NUMBER_SIZE, 999).width for n in nums if n]
            self._numbers[key] = int(max(widths + [h * 0.7]))
        return self._numbers[key]

    def _yellow(self, idx, flag):
        """'yellow' / 'double yellow' while a yellow is out (flag events, or the recorded sector yellows)."""
        if flag in ('yellow', 'double yellow'):
            return flag
        st = self.timing.state(idx)
        if st and st.get('yel') and flag not in (None, 'chequered'):
            return 'yellow'
        return None

    def fastest_at(self, t):
        """The driver holding the race's fastest lap at video time t, or None."""
        i = bisect.bisect_right(self._fl_times, t)
        return self._fl[i - 1][1] if i else None

    def mode_at(self, t):
        return int(max(0.0, t) // self.cycle_sec) % len(self.modes)

    # ------------------------------------------------------------------ animation state
    def _swap(self, idx, t):
        """(previous state index, progress 0..1) while an order change plays out, else (None, 1)."""
        st = self.timing.state(idx)
        prev = self.timing.state(idx - 1)
        if not st or not prev:
            return None, 1.0
        if [r['name'] for r in st['rows']] == [r['name'] for r in prev['rows']]:
            return None, 1.0
        local = self.race.to_log(t) - st['t']
        if local >= max(SWAP_DUR, FLASH_DUR):
            return None, 1.0
        return idx - 1, local

    def _flash_source(self, idx, t):
        """Most recent order change still flashing: (previous index, seconds since)."""
        for back in range(0, 4):
            i = idx - back
            prev_i, local = self._swap(i, t)
            if prev_i is not None:
                return prev_i, i, local
        return None, idx, None

    def key(self, t):
        idx = self.timing.index_at(t)
        prev_i, cur_i, local = self._flash_source(idx, t)
        anim = flash = None
        if prev_i is not None:
            steps = max(1, int(SWAP_DUR * self.fps))
            anim = min(steps, int(local / SWAP_DUR * steps))
            flash = min(FLASH_STEPS, int(local / FLASH_DUR * FLASH_STEPS))
        return (idx, self.mode_at(t), prev_i, anim, flash, self.timing.clock_text(idx, t),
                self.race.flag_state_at(t), self.timing.lap_text(idx, t), self.fastest_at(t))

    # ------------------------------------------------------------------ drawing
    def draw(self, frame, t):
        k = self.key(t)
        idx, mode_i, prev_i, anim, flash, clock, flag, lap, fastest = k
        body_key = k[:5] + (flag, fastest)
        if body_key not in self._cache:
            if len(self._cache) > 400:
                self._cache.clear()
            steps = max(1, int(SWAP_DUR * self.fps))
            p_move = 1.0 if anim is None else anim / steps
            p_flash = None if flash is None else flash / FLASH_STEPS
            self._cache[body_key] = add_shadow(self._body(idx, self.modes[mode_i], prev_i, p_move, p_flash, flag,
                                                          fastest))
        img, margin = self._cache[body_key]
        x, y = self.x, self.y
        frame.alpha_composite(img, (int(x - margin), int(y - margin)))
        # Clock under the logo, drawn per frame (it ticks every second), with the lap beside it
        f = font(30, 'bold')
        if lap:
            text_vcenter(frame, x + 16, y + HEADER_H - 22, clock, fit_font(clock, self.w * 0.58, 30, 'bold'),
                         self.th.text)
            text_vcenter(frame, x + self.w - 16, y + HEADER_H - 22, lap, font(26, 'bold_cond'), self.th.accent2, 'r')
        else:
            text_vcenter(frame, x + self.w / 2, y + HEADER_H - 22, clock, f, self.th.text, 'm')

    def _rows_for(self, idx):
        st = self.timing.state(idx)
        if st:
            return st['rows']
        return [{'name': n, 'pos': i + 1, 'pos_class': i + 1} for i, n in enumerate(self.race.grid)]

    def _slots(self, rows):
        """name -> y of the row (relative to the body top), plus [(class, y)] for the class bars."""
        groups = self._visible(rows)
        rh = self.geom['row_h']
        y = 0
        slots, bars = {}, []
        for cls, members in groups:
            if cls is not None:
                bars.append((cls, y))
                y += CLASS_H + GAP
            for r in members:
                slots[r['name']] = y
                y += rh
        return slots, bars, groups

    def _body(self, idx, mode, prev_i, p_move, p_flash, flag, fastest=None):
        th = self.th
        w = self.w
        geom = self.geom
        yellow = self._yellow(idx, flag)
        img = Image.new('RGBA', (w, geom['h']), (0, 0, 0, 0))
        if self.opaque:
            # Solid all the way through, so nothing of the game's board shows between the bands
            round_rect(img, (0, 0, w, geom['h']), 8, th.panel_solid)
        self._header(img, w, yellow)
        body_top = HEADER_H + TITLE_H + 6
        rows = self._rows_for(idx)
        slots, bars, groups = self._slots(rows)
        prev_slots, prev_pos = {}, {}
        if prev_i is not None:
            prev_rows = self._rows_for(prev_i)
            prev_slots = self._slots(prev_rows)[0]
            prev_pos = {r['name']: r['pos'] for r in prev_rows}
        e = ease_out(p_move) if p_move < 1 else 1.0
        # Panel behind the rows
        round_rect(img, (0, body_top - 3, w, body_top + geom['body_h'] + 3), 0, self.panel)
        for cls, by in bars:
            self._class_bar(img, body_top + by, w, cls)
        values = self._values(groups, mode)
        drawn = []
        for _, members in groups:
            for r in members:
                name = r['name']
                y_new = slots[name]
                y_old = prev_slots.get(name, y_new)
                y = y_old + (y_new - y_old) * e
                change = 0
                if p_flash is not None and name in prev_pos:
                    change = prev_pos[name] - r['pos']
                drawn.append((change, y, r))
        # Cars moving up are drawn last so they slide over the cars they pass
        for change, y, r in sorted(drawn, key=lambda d: d[0]):
            self._row(img, body_top + y, w, r, mode, values.get(r['name']), change, p_flash, r['name'] == fastest)
        self._footer(img, w, geom['h'] - FOOTER_H, flag, yellow, idx)
        if yellow:
            round_outline(img, (0, 0, w, geom['h']), 8, YELLOW[:3] + (230,), 3)
        return img

    def _values(self, groups, mode):
        """name -> value text for the interval/gap modes, measured within each class."""
        out = {}
        if mode not in ('interval', 'gap'):
            return out
        for _, members in groups:
            lead = members[0] if members else None
            prev = None
            for r in members:
                if r is lead:
                    out[r['name']] = None
                    prev = r
                    continue
                if mode == 'gap':
                    secs = _diff(r.get('gap'), lead.get('gap'))
                    down = (r.get('laps_down') or 0) - (lead.get('laps_down') or 0)
                else:
                    secs = r.get('interval') if not self.timing.multiclass else _diff(r.get('gap'), prev.get('gap'))
                    down = (r.get('laps_down') or 0) - (prev.get('laps_down') or 0) if secs is None else 0
                out[r['name']] = row_value(r, secs, max(0, down))
                prev = r
        return out

    def _header(self, img, w, yellow=None):
        th = self.th
        tpl = self.tpl
        round_rect(img, (0, 0, w, HEADER_H), 8, th.panel_solid, corners=(True, True, False, False))
        # With a timing sponsor the top row splits in two: the championship logo centred on the left half,
        # the sponsor's logo on its own panel filling the right half
        plate = tpl.sponsor_plate('timing', w / 2 - 14, 46) if tpl.sponsor('timing') else None
        left_w = w / 2 if plate else w
        if plate:
            img.alpha_composite(plate, (int(w / 2 + 4), 7))
        if tpl.logo:
            lg = fit_image(tpl.logo, left_w - (28 if plate else 60), 40)
            img.alpha_composite(lg, (int(left_w / 2 - lg.width / 2), int(30 - lg.height / 2)))
        else:
            champ = self.cfg['championship']
            title = (champ.get('short_name') or champ.get('name') or 'LIVE TIMING').upper()
            text_vcenter(img, left_w / 2, 28, title, fit_font(title, left_w - 40, 30, 'bold'), th.text, 'm')
        # Title bar
        y = HEADER_H
        if yellow:
            bar, darker = YELLOW, YELLOW_DARK
        else:
            bar, darker = th.accent, tuple(int(c * 0.62) for c in th.accent[:3]) + (255,)
        img.alpha_composite(h_gradient(w, TITLE_H, bar, darker), (0, y))
        label = 'RACE'
        if len(self.timing.classes) == 1 and self.timing.classes[0] and self.timing.recorded:
            label = self.timing.classes[0].upper()
        f = fit_font(label, w - 40, 20, 'bold_cond')
        text_vcenter(img, w / 2, y + TITLE_H / 2 + 1, label, f,
                     th.dark_text if yellow else (255, 255, 255, 255), 'm')

    def _class_bar(self, img, y, w, cls):
        col = self._class_color(cls)
        darker = tuple(int(c * 0.6) for c in col[:3]) + (255,)
        img.alpha_composite(h_gradient(w - 8, CLASS_H, col, darker), (4, int(y)))
        label = (cls or 'CLASS').upper()
        f = fit_font(label, w - 30, 18, 'bold_cond')
        text_vcenter(img, w / 2, y + CLASS_H / 2 + 1, label, f, contrast_text(col), 'm')

    def _make(self, name):
        meta = self.tpl.meta(name)
        return meta.get('make') or self.timing.entry(name).get('mfr') or ''

    def _logo_path(self, name, make):
        """The driver's team/make logo from the Drivers tab (unless that image is a car preview), or its compact
        version beside it when there is one ('volvo_badge.png' next to 'volvo.png': a wordmark is too thin to
        read in a tower row), else Graphics/Manufacturers/<make>.png."""
        path = self.tpl.logo_path(name)
        if path:
            stem = os.path.splitext(path)[0]
            for ext in gcfg.IMAGE_EXTS:
                if os.path.exists(stem + '_badge' + ext):
                    return stem + '_badge' + ext
            return path
        mk = norm_key(make)
        for f in self._make_files:
            if mk and norm_key(os.path.splitext(f)[0]) == mk:
                return os.path.join(MAKE_DIR, f)
        return None

    def _tile(self, name, make, w, h):
        """Logo fitted to w x h straight on the row, or None."""
        path = self._logo_path(name, make)
        key = (path, w, h)
        if key not in self._make_logos:
            tile = None
            logo = load_image(path) if path else None
            if logo:
                tile = Image.new('RGBA', (w, h), (0, 0, 0, 0))
                lg = fit_image(logo, w - 4, h - 4)
                tile.alpha_composite(lg, (int((w - lg.width) / 2), int((h - lg.height) / 2)))
            self._make_logos[key] = tile
        return self._make_logos[key]

    def _number_img(self, num, color, size, max_w):
        """The car number in a race-number font, in the driver's colour with a thin dark outline, leaned forward.
        At most max_w wide."""
        key = (num, color, size, max_w)
        if key not in self._numbers:
            f = race_number_font(size)
            stroke = 2
            w = int(f.getlength(num)) + 4 * stroke + 12
            h = int(size * 1.4) + 2 * stroke
            img = Image.new('RGBA', (w, h), (0, 0, 0, 0))
            ImageDraw.Draw(img).text((w / 2, h / 2), num, font=f, fill=color, anchor='mm', stroke_width=stroke,
                                     stroke_fill=NUMBER_OUTLINE)
            img = img.transform(img.size, Image.AFFINE, (1, NUMBER_LEAN, -NUMBER_LEAN * h / 2, 0, 1, 0),
                                Image.BICUBIC)
            box = img.getbbox()
            if box:
                img = img.crop(box)
            if img.width > max_w:
                k = max_w / img.width
                img = img.resize((max(1, int(img.width * k)), max(1, int(img.height * k))), Image.LANCZOS)
            self._numbers[key] = img
        return self._numbers[key]

    def _flag_strip(self, country, w, h):
        """The country's flag filling w x h, darkened a little and fading out to the right, to sit behind the
        name; None without a flag."""
        key = (country, w, h)
        if key not in self._flag_strips:
            strip = None
            flag = self.tpl.flag_img(country, h * 2) if country else None
            if flag is not None:
                k = max(w / flag.width, h / flag.height)
                flag = flag.convert('RGBA').resize((max(1, int(flag.width * k + 0.5)), max(1, int(flag.height * k + 0.5))),
                                                   Image.LANCZOS)
                left, top = (flag.width - w) // 2, (flag.height - h) // 2
                strip = flag.crop((left, top, left + w, top + h))
                strip.alpha_composite(Image.new('RGBA', (w, h), (0, 0, 0, int(255 * FLAG_DARKEN))))
                ramp = Image.new('L', (w, 1))
                for x in range(w):
                    p = max(0.0, (x / max(1, w - 1) - FLAG_HOLD) / (1 - FLAG_HOLD))
                    p = p * p * (3 - 2 * p)
                    ramp.putpixel((x, 0), int(255 * FLAG_ALPHA * (1 - p)))
                strip.putalpha(ImageChops.multiply(strip.getchannel('A'), ramp.resize((w, h))))
            self._flag_strips[key] = strip
        return self._flag_strips[key]

    def _chip_color(self, name, make):
        c = self.tpl.meta(name).get('color')
        if c:
            return rgba(c)
        brand = gcfg.make_color(make)
        return rgba(brand) if brand else rgba(stable_color(make or name))

    def _row(self, img, y, w, r, mode, value, change, p_flash, fastest=False):
        th = self.th
        rh = self.geom['row_h']
        h = rh - GAP
        y = int(round(y))
        name = r['name']
        meta = self.tpl.meta(name)
        # Row background, tinted for a car that just gained (green) or lost (red) places
        bg = self.row_bg
        if change and p_flash is not None:
            tint = th.green if change > 0 else th.red
            a = (1 - ease_in(p_flash)) * 0.55
            # (the see-through rows have almost no plate of their own, so the tint brings its own)
            bg = tuple(int(bg[i] * (1 - a) + tint[i] * a) for i in range(3)) + (max(bg[3], int(255 * a * 1.4)),)
        round_rect(img, (4, y, w - 4, y + h), 3, bg)
        cy = y + h / 2
        cols = self._columns(h)
        fs = cols['fs']
        # Position
        pos = r.get('pos_class') if self.timing.multiclass else r.get('pos')
        text_vcenter(img, 4 + cols['pos_w'] / 2, cy + 1, str(pos or ''), font(fs, 'bold'), th.text, 'm')
        # Team/make logo on a light plate, else a coloured chip with the make's initials
        make = self._make(name)
        x, tw = cols['x_tile'], cols['tile_w']
        tile = self._tile(name, make, tw, h - 2)
        if tile:
            img.alpha_composite(tile, (x, y + 1))
        elif make:
            chip = self._chip_color(name, make)
            round_rect(img, (x, y + 1, x + tw, y + h - 1), 3, chip)
            ini = initials(make)
            text_vcenter(img, x + tw / 2, cy + 1, ini, fit_font(ini, tw - 4, int(h * 0.5), 'bold_cond', 8),
                         contrast_text(chip), 'm')
        # The driver's flag behind the start of the name, fading out to the right
        strip = self._flag_strip(meta.get('country'), int(h * FLAG_ROW_W), h - 2)
        if strip is not None:
            img.alpha_composite(strip, (cols['name_x'] - 6, y + 1))
        # Car number in the driver's colour, leaned like a race number
        x, num_w = cols['x_num'], cols['num_w']
        num = str(meta.get('number') or self.timing.entry(name).get('num') or '')
        if num:
            nimg = self._number_img(num, self.tpl._bright(self.tpl.driver_color(name)), fs * NUMBER_SIZE, num_w)
            img.alpha_composite(nimg, (int(x + num_w / 2 - nimg.width / 2), int(cy + 1 - nimg.height / 2)))
        x = cols['name_x']
        # Name / team, and the value box
        val_w = cols['val_w'] if mode in ('interval', 'gap') else 0
        text_right = w - 4 - val_w - 6
        finished = r.get('finish') == FINISH_FINISHED
        # Room at the end of the name for the chequered flag and the fastest lap stopwatch
        icon = max(14, int(h * 0.72))
        marks_x = text_right
        if finished:
            text_right -= 20
        if fastest:
            text_right -= icon + 6
        # Pit stops made so far, on a tag after the name (not while he's in the pit lane: the value says PIT)
        stops = r.get('stops') or 0
        stop_tag = None
        if stops and not r.get('pit'):
            stop_tag = f"{stops} STOP" if stops == 1 else f"{stops} STOPS"
            f_stop = font(max(9, fs - 6), 'bold_cond')
            stop_w = int(text_w(f_stop, stop_tag)) + 10
            text_right -= stop_w + 6
        if mode == 'name':
            label = meta.get('display', name)
        else:
            label = meta.get('short') or name
        label = label.upper()
        # Full names shrink a little before they are cut short
        f = fit_font(label, text_right - x, fs, NAME_STYLE, max(10, fs - 3))
        label = ellipsize(label, f, text_right - x)
        # A soft drop shadow keeps the name crisp over bright scenery showing through the panel
        text_vcenter(img, x + 1, cy + 2, label, f, NAME_SHADOW)
        text_vcenter(img, x, cy + 1, label, f, th.text)
        if val_w:
            vx = w - 4 - val_w
            round_rect(img, (vx, y, w - 4, y + h), 2, (255, 255, 255, 34))
            if value is None:
                value = MODE_LABELS.get(mode, '') if (r.get('pos_class') if self.timing.multiclass
                                                      else r.get('pos')) == 1 else ''
            col = th.text
            if value in ('PIT', 'DNF', 'DSQ', 'DNS'):
                col = th.accent2 if value == 'PIT' else th.red
            fv = fit_font(value, val_w - 14, fs - 3, 'semibold_cond', 9)
            text_vcenter(img, w - 12, cy + 1, value, fv, col, 'r')
        # The stop tag always sits right against the value box, so the tags line up down the tower; the
        # chequered flag and the fastest lap stopwatch go to the left of it
        if stop_tag:
            th_h = max(12, int(h * 0.56))
            box = (marks_x - stop_w, cy - th_h / 2, marks_x, cy + th_h / 2)
            round_rect(img, box, 3, th.accent2)
            text_vcenter(img, (box[0] + box[2]) / 2, cy + 1, stop_tag, f_stop, contrast_text(th.accent2), 'm')
            marks_x -= stop_w + 6
        if finished:
            marks_x -= 16
            self.tpl._checker(img, marks_x, int(cy - 6), 14, 12, 3)
            marks_x -= 4
        if fastest:
            self._stopwatch(img, marks_x - icon, cy, icon)

    @staticmethod
    def _stopwatch(img, x, cy, size):
        """Small purple stopwatch for the fastest lap holder."""
        s = 4  # drawn large and scaled down for smooth edges
        big = Image.new('RGBA', (size * s, size * s), (0, 0, 0, 0))
        d = ImageDraw.Draw(big)
        n = size * s
        purple = rgba(FASTEST_PURPLE)
        crown = int(n * 0.16)
        d.rounded_rectangle((n * 0.40, 0, n * 0.60, crown), radius=n * 0.04, fill=purple)
        d.ellipse((n * 0.04, crown * 0.8, n * 0.96, n), fill=purple)
        cx, cyy, r = n / 2, (crown * 0.8 + n) / 2, (n - crown * 0.8) / 2
        d.ellipse((cx - r * 0.72, cyy - r * 0.72, cx + r * 0.72, cyy + r * 0.72), outline=(255, 255, 255, 255),
                  width=max(2, int(n * 0.07)))
        d.line((cx, cyy, cx + r * 0.32, cyy - r * 0.42), fill=(255, 255, 255, 255), width=max(2, int(n * 0.08)))
        img.alpha_composite(big.resize((size, size), Image.LANCZOS), (int(x), int(cy - size / 2)))

    def _footer(self, img, w, y, flag_state, yellow=None, idx=None):
        """The flag band under the rows: the yellow flag (with its sectors), FORMATION before the start and
        FINISH at the end. Under green there is nothing to say, so the tower just closes off. The track is on
        screen already, so it is never repeated here."""
        th = self.th
        state = flag_state or 'pre-race'
        if not yellow and state == 'green':
            round_rect(img, (0, y, w, y + 8), 8, th.panel_solid, corners=(False, False, True, True))
            return
        if yellow:
            # Yellow band: YELLOW FLAG and the sectors when recorded
            shape = Image.new('RGBA', (w, FOOTER_H), (0, 0, 0, 0))
            round_rect(shape, (0, 0, w, FOOTER_H), 8, (255, 255, 255, 255), corners=(False, False, True, True))
            band = h_gradient(w, FOOTER_H, YELLOW, YELLOW_DARK)
            band.putalpha(shape.getchannel('A'))
            img.alpha_composite(band, (0, y))
            label = 'DOUBLE YELLOW' if yellow == 'double yellow' else 'YELLOW FLAG'
            sectors = (self.timing.state(idx) or {}).get('yel') or []
            if sectors:
                label += '  ·  ' + ('SECTOR ' if len(sectors) == 1 else 'SECTORS ') + ' & '.join(map(str, sectors))
            f = fit_font(label, w - 24, 16, 'bold_cond')
            text_vcenter(img, 12, y + 16, label, f, th.dark_text)
            return
        round_rect(img, (0, y, w, y + FOOTER_H), 8, th.panel_solid, corners=(False, False, True, True))
        col = rgba(FLAG_COLORS.get(state, '#9AA3B2'))
        stripe = col if state not in ('chequered', 'pre-race') else th.accent
        round_rect(img, (0, y, w, y + 3), 0, stripe)
        if state == 'chequered':
            self.tpl._checker(img, 12, y + 10, 22, 14, 4)
        else:
            round_rect(img, (12, y + 10, 34, y + 24), 3, col)
        label = {'pre-race': 'FORMATION', 'green': 'GREEN', 'yellow': 'YELLOW', 'double yellow': 'YELLOW',
                 'chequered': 'FINISH'}.get(state, state.upper())
        f = font(16, 'bold_cond')
        text_vcenter(img, 42, y + 17, label, f, col if state not in ('chequered', 'pre-race') else th.text)


def _diff(a, b):
    if a is None:
        return None
    return round(a - (b or 0.0), 3)
