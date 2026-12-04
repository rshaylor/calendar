# Family Hub display for the Pimoroni Presto (MicroPython).
#
# Talks to the Family Hub Home Assistant add-on's device port (8099):
#   1. POST /device/register   -> token + pairing code (shown on screen)
#   2. GET  /device/status     -> waits until the code is claimed in
#                                 Family Hub -> Settings -> Devices
#   3. GET  /device/today      -> today's events, tomorrow, chores, stars
#   4. POST /device/chores/<id>/toggle  when a chore is tapped
#
# Drawing uses PicoVector (anti-aliased shapes and fonts) and the
# Roboto + Material Symbols font that ships with Presto's firmware.
#
# The token is kept in token.json on the Presto's flash. Delete that file (or
# unpair the display in Settings -> Devices) to pair again.

import gc
import json
import os
import time

import network
from picovector import ANTIALIAS_BEST, PicoVector, Polygon, Transform
from presto import Presto

try:
    import requests
except ImportError:
    import urequests as requests

import config

TOKEN_FILE = "token.json"
FONT = getattr(config, "FONT", "Roboto-Medium-With-Material-Symbols.af")

# ---------- display setup ----------

presto = Presto(full_res=True)
display = presto.display
touch = presto.touch
WIDTH, HEIGHT = display.get_bounds()

vector = PicoVector(display)
vector.set_antialiasing(ANTIALIAS_BEST)
_transform = Transform()
vector.set_transform(_transform)
vector.set_font(FONT, 20)

# Palette from the web app (index.css), converted from OKLCH.
BG_RGB = (250, 246, 239)
BG = display.create_pen(*BG_RGB)
BG2 = display.create_pen(243, 237, 227)
SURFACE = display.create_pen(255, 254, 251)
INK = display.create_pen(43, 33, 22)
INK2 = display.create_pen(94, 82, 68)
MUTED = display.create_pen(143, 135, 124)
LINE = display.create_pen(230, 223, 211)
LINE_SOFT = display.create_pen(237, 232, 224)
PRIMARY = display.create_pen(194, 65, 45)
PRIMARY_SOFT = display.create_pen(247, 221, 213)
STAR = display.create_pen(233, 169, 42)
WHITE = display.create_pen(255, 255, 255)
DEFAULT_COLOUR = "#86b9f7"

# Material Symbols glyphs available in the firmware font.
ICON_SUN = ""
ICON_CLOUD = ""
ICON_RAIN = ""
ICON_SNOW = ""
ICON_STORM = ""
ICON_CLOCK = ""
ICON_WIFI = ""

_pens = {}


def hex_rgb(value):
    if not value or len(value) != 7 or value[0] != "#":
        value = DEFAULT_COLOUR
    try:
        return int(value[1:3], 16), int(value[3:5], 16), int(value[5:7], 16)
    except ValueError:
        return hex_rgb(DEFAULT_COLOUR)


def pen(value, alpha=1.0, over=(255, 255, 255)):
    """Pen for a #rrggbb colour, optionally tinted (blended onto `over`)."""
    key = (value, alpha, over)
    p = _pens.get(key)
    if p is None:
        r, g, b = hex_rgb(value)
        p = display.create_pen(
            int(r * alpha + over[0] * (1 - alpha)),
            int(g * alpha + over[1] * (1 - alpha)),
            int(b * alpha + over[2] * (1 - alpha)),
        )
        _pens[key] = p
    return p


# ---------- drawing primitives ----------

LEFT, CENTER, RIGHT = 0, 1, 2


def text_width(s, size):
    vector.set_font_size(size)
    return int(vector.measure_text(s)[2])


def fit(s, size, max_w):
    if text_width(s, size) <= max_w:
        return s
    while s and text_width(s + "...", size) > max_w:
        s = s[:-1]
    return s.rstrip() + "..."


def txt(s, x, baseline, size, colour, max_w=None, align=LEFT):
    """Draw text with its baseline at `baseline`."""
    s = str(s)
    if max_w:
        s = fit(s, size, max_w)
    vector.set_font_size(size)
    if align != LEFT:
        w = text_width(s, size)
        x = x - w if align == RIGHT else x - w // 2
    display.set_pen(colour)
    vector.text(s, int(x), int(baseline))


def icon(glyph, cx, cy, size, colour):
    """Material Symbols glyphs are centred on the drawing point, 2 x size wide."""
    vector.set_font_size(size)
    display.set_pen(colour)
    vector.text(glyph, int(cx), int(cy))


def rrect(x, y, w, h, r, colour, stroke=0):
    display.set_pen(colour)
    vector.draw(Polygon().rectangle(int(x), int(y), int(w), int(h), (r, r, r, r), stroke=stroke))


def circle(cx, cy, r, colour, stroke=0):
    display.set_pen(colour)
    vector.draw(Polygon().circle(int(cx), int(cy), r, stroke=stroke))


def star(cx, cy, r, colour):
    display.set_pen(colour)
    vector.draw(Polygon().star(int(cx), int(cy), 5, r * 0.45, r))


def tick(cx, cy, r, colour):
    display.set_pen(colour)
    p = Polygon()
    p.line(cx - r * 0.45, cy, cx - r * 0.1, cy + r * 0.35, max(2, r * 0.2))
    p.line(cx - r * 0.1, cy + r * 0.35, cx + r * 0.5, cy - r * 0.35, max(2, r * 0.2))
    vector.draw(p)


def ring(cx, cy, r, pct, colour, width=6):
    circle(cx, cy, r, pen(colour, 0.25), stroke=width)
    if pct >= 0.999:
        circle(cx, cy, r, pen(colour), stroke=width)
    elif pct > 0:
        display.set_pen(pen(colour))
        vector.draw(Polygon().arc(int(cx), int(cy), r, 0, int(360 * pct), stroke=width))


def avatar(cx, cy, r, member, size):
    colour = member["color"] if member else DEFAULT_COLOUR
    circle(cx, cy, r, WHITE)
    circle(cx, cy, r, pen(colour, 0.45), stroke=1.5)
    initial = (member["name"][:1] if member else "?").upper()
    txt(initial, cx, cy + size * 0.36, size, pen(colour), align=CENTER)


def centred_card(title, lines=(), title_colour=INK):
    display.set_pen(BG)
    display.clear()
    h = 120 + 30 * len(lines)
    y = (HEIGHT - h) // 2
    rrect(30, y, WIDTH - 60, h, 28, SURFACE)
    txt(title, WIDTH // 2, y + 64, 32, title_colour, max_w=WIDTH - 100, align=CENTER)
    for i, line in enumerate(lines):
        txt(line, WIDTH // 2, y + 104 + 30 * i, 18, INK2, max_w=WIDTH - 100, align=CENTER)
    presto.update()


# ---------- network / API ----------

def connect_wifi(show=True):
    wlan = network.WLAN(network.STA_IF)
    wlan.active(True)
    if wlan.isconnected():
        return wlan
    if show:
        centred_card("Connecting...", ["Wi-Fi: " + config.WIFI_SSID])
    wlan.connect(config.WIFI_SSID, config.WIFI_PASSWORD)
    for _ in range(40):
        if wlan.isconnected():
            return wlan
        time.sleep(0.5)
    raise OSError("Wi-Fi connection failed")


class ApiError(Exception):
    def __init__(self, status, body=""):
        super().__init__(status)
        self.status = status
        self.body = body


def api(method, path, token=None, body=None):
    gc.collect()
    headers = {"Content-Type": "application/json"}
    if token:
        headers["Authorization"] = "Bearer " + token
    url = config.HUB_URL.rstrip("/") + path
    data = json.dumps(body) if body is not None else None
    r = requests.request(method, url, data=data, headers=headers)
    try:
        if r.status_code >= 400:
            raise ApiError(r.status_code, r.text)
        return r.json()
    finally:
        r.close()


def load_token():
    try:
        with open(TOKEN_FILE) as f:
            return json.load(f).get("token")
    except (OSError, ValueError):
        return None


def save_token(token):
    with open(TOKEN_FILE, "w") as f:
        json.dump({"token": token}, f)


def forget_token():
    try:
        os.remove(TOKEN_FILE)
    except OSError:
        pass


# ---------- pairing ----------

def pairing_screen(code):
    display.set_pen(BG)
    display.clear()
    rrect(30, 60, WIDTH - 60, 360, 28, SURFACE)
    txt("Pair this display", WIDTH // 2, 130, 32, INK, align=CENTER)
    y = 172
    for line in ("Open Family Hub in Home Assistant,", "go to Settings > Devices", "and enter this code:"):
        txt(line, WIDTH // 2, y, 18, INK2, align=CENTER)
        y += 28
    rrect(70, 268, WIDTH - 140, 96, 24, PRIMARY_SOFT)
    txt(code, WIDTH // 2, 338, 58, PRIMARY, align=CENTER)
    txt("Code expires after 15 minutes", WIDTH // 2, 398, 15, MUTED, align=CENTER)
    presto.update()


def ensure_paired():
    """Return a paired token, registering and waiting for a claim if needed."""
    token = load_token()
    while True:
        if token:
            try:
                st = api("GET", "/device/status", token)
            except ApiError as e:
                if e.status == 401:
                    forget_token()
                    token = None
                    continue
                raise
            if st.get("paired"):
                return token
            pairing_screen(st.get("code", ""))
            time.sleep(3)
            continue
        reg = api("POST", "/device/register", body={"name": config.DEVICE_NAME})
        token = reg["token"]
        save_token(token)


# ---------- app state ----------

TAB_TODAY = 0
TAB_CHORES = 1

PAD = 20
HEADER_BOTTOM = 112
TABBAR_Y = 424
TABBAR_H = 48
CONTENT_BOTTOM = TABBAR_Y - 12

state = {
    "data": None,
    "fetched_ticks": 0,
    "fetched_minutes": 0,  # minutes since midnight at fetch time (from the hub)
    "tab": TAB_TODAY,
    "page": 0,
    "pages": 1,
    "kid": None,  # Chores tab: show only this member's chores
    "error": None,
    "hits": [],  # [(x, y, w, h, action)]
}


def minutes_now():
    elapsed = time.ticks_diff(time.ticks_ms(), state["fetched_ticks"]) // 60000
    return (state["fetched_minutes"] + elapsed) % (24 * 60)


def clock_now():
    m = minutes_now()
    return "%02d:%02d" % (m // 60, m % 60)


def refresh(token):
    data = api("GET", "/device/today?charset=latin", token)
    hh, mm = data["time"].split(":")
    state["data"] = data
    state["fetched_ticks"] = time.ticks_ms()
    state["fetched_minutes"] = int(hh) * 60 + int(mm)
    state["error"] = None


def members_by_id():
    return {m["id"]: m for m in state["data"]["members"]}


def greeting():
    h = minutes_now() // 60
    part = "Late night" if h < 5 else "Good morning" if h < 12 else "Good afternoon" if h < 18 else "Good evening"
    name = (state["data"].get("family") or "").strip()
    if not name or name == "Family Hub":
        subject = "family"
    elif name.lower().endswith("family"):
        subject = name[: -len("family")].strip() + " family"
    else:
        subject = name
    return part + ",", subject


def weather_icon(code):
    if code in (0, 1):
        return ICON_SUN
    if code in (71, 73, 75, 77, 85, 86):
        return ICON_SNOW
    if code in (95, 96, 99):
        return ICON_STORM
    if code in (51, 53, 55, 56, 57, 61, 63, 65, 66, 67, 80, 81, 82):
        return ICON_RAIN
    return ICON_CLOUD


def hit(x, y, w, h, action):
    state["hits"].append((int(x), int(y), int(w), int(h), action))


# ---------- header & tab bar ----------

def draw_header():
    d = state["data"]
    txt(d["date"], PAD, 34, 17, MUTED)
    txt(clock_now(), PAD - 2, 98, 62, INK)
    clock_w = text_width(clock_now(), 62)
    line1, line2 = greeting()
    gx = PAD + clock_w + 18
    txt(line1, gx, 72, 19, INK2, max_w=WIDTH - gx - PAD)
    txt(line2, gx, 97, 22, INK, max_w=WIDTH - gx - PAD)

    # Weather / offline pill, top right.
    if state["error"]:
        label = "Offline"
        w = text_width(label, 16) + 54
        rrect(WIDTH - PAD - w, 12, w, 36, 18, PRIMARY_SOFT)
        icon(ICON_WIFI, WIDTH - PAD - w + 22, 30, 9, PRIMARY)
        txt(label, WIDTH - PAD - 14, 36, 16, PRIMARY, align=RIGHT)
    elif d.get("weather"):
        wx = d["weather"]
        label = "%d°" % wx["temp"]
        w = text_width(label, 19) + 58
        rrect(WIDTH - PAD - w, 12, w, 36, 18, SURFACE)
        icon(weather_icon(wx.get("code", -1)), WIDTH - PAD - w + 24, 30, 10, STAR)
        txt(label, WIDTH - PAD - 14, 37, 19, INK, align=RIGHT)


def draw_tabbar():
    pager = state["pages"] > 1
    w = 280
    x = PAD if pager else (WIDTH - w) // 2
    y = TABBAR_Y
    rrect(x, y, w, TABBAR_H, TABBAR_H // 2, BG2)
    seg = w // 2
    for i, (label, tab) in enumerate((("Today", TAB_TODAY), ("Chores", TAB_CHORES))):
        sx = x + i * seg
        active = state["tab"] == tab
        if active:
            rrect(sx + 4, y + 4, seg - 8, TABBAR_H - 8, (TABBAR_H - 8) // 2, SURFACE)
        txt(label, sx + seg // 2, y + 31, 19, INK if active else MUTED, align=CENTER)
        hit(sx, y - 6, seg, TABBAR_H + 12, ("tab", tab))
    if pager:
        px = x + w + 12
        pw = WIDTH - PAD - px
        rrect(px, y, pw, TABBAR_H, TABBAR_H // 2, SURFACE)
        label = "%d / %d   >" % (state["page"] + 1, state["pages"])
        txt(label, px + pw // 2, y + 31, 18, INK2, align=CENTER)
        hit(px, y - 6, pw, TABBAR_H + 12, ("page",))


def paginate(rows, avail):
    """rows: [(height, ...)] -> rows for the current page, by available height."""
    pages = [[]]
    used = 0
    for i, row in enumerate(rows):
        need = row[0]
        if row[1] == "head" and i + 1 < len(rows):
            need += rows[i + 1][0]  # keep a heading with its first row
        if used + need > avail and pages[-1]:
            pages.append([])
            used = 0
        pages[-1].append(row)
        used += row[0]
    state["pages"] = len(pages)
    if state["page"] >= len(pages):
        state["page"] = 0
    return pages[state["page"]]


# ---------- Today tab ----------

def draw_today():
    d = state["data"]
    mem = members_by_id()
    x, y, w = PAD, HEADER_BOTTOM, WIDTH - 2 * PAD
    h = CONTENT_BOTTOM - y
    rrect(x, y, w, h, 24, SURFACE)

    n = len(d["today"])
    txt("Today", x + 20, y + 40, 26, INK)
    txt("%d event%s" % (n, "" if n == 1 else "s"), x + w - 20, y + 38, 15, MUTED, align=RIGHT)

    rows = [(52, "event", e) for e in d["today"]]
    if not rows:
        rows.append((52, "empty", "Nothing scheduled today."))
    if d["tomorrow"]:
        rows.append((36, "head", "TOMORROW"))
        rows += [(52, "event", e) for e in d["tomorrow"]]

    ry = y + 54
    for height, kind, item in paginate(rows, y + h - 10 - ry):
        if kind == "head":
            txt(item, x + 20, ry + 26, 13, MUTED)
        elif kind == "empty":
            txt(item, x + w // 2, ry + 32, 19, INK2, align=CENTER)
        else:
            draw_event_row(item, mem, x, ry, w)
        ry += height


def draw_event_row(ev, mem, x, y, w):
    m = mem.get(ev["member"])
    colour = (m and m["color"]) or ev["color"] or DEFAULT_COLOUR
    # Time column
    if ev["all_day"]:
        txt("All day", x + 70, y + 31, 14, INK2, align=RIGHT)
    else:
        txt(ev["start"], x + 70, y + 24, 17, INK, align=RIGHT)
        txt(ev["end"], x + 70, y + 41, 13, MUTED, align=RIGHT)
    # Timeline
    lx = x + 88
    display.set_pen(LINE_SOFT)
    display.rectangle(lx - 1, y, 2, 52)
    circle(lx, y + 20, 9, SURFACE)
    circle(lx, y + 20, 7, pen(colour))
    circle(lx, y + 20, 4, SURFACE)
    # Chip
    cx = x + 106
    cw = x + w - 14 - cx
    rrect(cx, y + 4, cw, 44, 14, pen(colour, 0.28 if ev["all_day"] else 0.18))
    tx = cx + 14
    if m:
        avatar(cx + 22, y + 26, 14, m, 15)
        tx = cx + 44
    title = ev["title"]
    if ev.get("location"):
        txt(title, tx, y + 23, 17, INK, max_w=cx + cw - 12 - tx)
        txt(ev["location"], tx, y + 40, 13, INK2, max_w=cx + cw - 12 - tx)
    else:
        txt(title, tx, y + 32, 18, INK, max_w=cx + cw - 12 - tx)


# ---------- Chores tab ----------

_TOD = {"morning": 0, "afternoon": 1, "evening": 2}


def kid_progress(kid_id):
    total = done = 0
    for c in state["data"]["chores"]:
        for who in c["who"]:
            if who["id"] == kid_id:
                total += 1
                done += 1 if who["done"] else 0
    return done, total


def draw_kid_cards(y):
    kids = [m for m in state["data"]["members"] if m["kid"]]
    if not kids:
        return y
    kids = kids[:4]
    gap = 10
    h = 86
    cw = (WIDTH - 2 * PAD - gap * (len(kids) - 1)) // len(kids)
    for i, k in enumerate(kids):
        cx = PAD + i * (cw + gap)
        done, total = kid_progress(k["id"])
        pct = done / total if total else 0
        selected = state["kid"] == k["id"]
        rrect(cx, y, cw, h, 22, pen(k["color"], 0.14) if selected else SURFACE)
        if selected:
            rrect(cx, y, cw, h, 22, pen(k["color"]), stroke=2)
        if cw >= 190:
            # Wide: ring left, name and stats right.
            rx, ry = cx + 46, y + h // 2
            ring(rx, ry, 30, pct, k["color"])
            avatar(rx, ry, 22, k, 22)
            tx = cx + 90
            txt(k["name"], tx, y + 37, 21, INK, max_w=cx + cw - 12 - tx)
            star(tx + 8, y + 59, 8, STAR)
            txt(str(k["stars"]), tx + 21, y + 66, 17, STAR)
            sw = text_width(str(k["stars"]), 17)
            txt("%d/%d done" % (done, total), tx + 34 + sw, y + 66, 15, INK2)
        else:
            # Narrow: ring on top, name and stars underneath.
            rx, ry = cx + cw // 2, y + 28
            ring(rx, ry, 21, pct, k["color"], width=5)
            avatar(rx, ry, 15, k, 16)
            txt(k["name"], rx, y + 66, 15, INK, max_w=cw - 12, align=CENTER)
            label = str(k["stars"])
            lw = text_width(label, 13) + 18
            star(rx - lw // 2 + 6, y + 76, 6, STAR)
            txt(label, rx - lw // 2 + 16, y + 81, 13, STAR)
        hit(cx, y, cw, h, ("kid", k["id"]))
    return y + h + 8


def draw_chores():
    d = state["data"]
    mem = members_by_id()
    y = draw_kid_cards(HEADER_BOTTOM)

    items = []
    for c in d["chores"]:
        for who in c["who"]:
            if state["kid"] is not None and who["id"] != state["kid"]:
                continue
            items.append((c, who))
    # Stable order (time of day), so a ticked row stays where the kid tapped it.
    items.sort(key=lambda cw: _TOD.get(cw[0]["tod"], 3))

    rows = [(50, "chore", it) for it in items]
    if not rows:
        rows = [(50, "empty", "No chores today.")]
    elif all(w["done"] for _, w in items):
        rows.insert(0, (40, "empty", "All done for today!"))

    for height, kind, item in paginate(rows, CONTENT_BOTTOM - y):
        if kind == "empty":
            txt(item, WIDTH // 2, y + 28, 19, INK2, align=CENTER)
        else:
            draw_chore_row(item[0], item[1], mem.get(item[1]["id"]), y)
        y += height


def draw_chore_row(chore, who, m, y):
    colour = m["color"] if m else DEFAULT_COLOUR
    x, w, h = PAD, WIDTH - 2 * PAD, 46
    done = who["done"]
    rrect(x, y, w, h, 16, BG2 if done else pen(colour, 0.16, BG_RGB))
    avatar(x + 24, y + h // 2, 15, m, 16)
    # Check circle on the right, star value next to it.
    kx = x + w - 26
    if done:
        circle(kx, y + h // 2, 14, pen(colour))
        tick(kx, y + h // 2, 14, WHITE)
    else:
        circle(kx, y + h // 2, 14, WHITE)
        circle(kx, y + h // 2, 13, pen(colour), stroke=2.5)
    right = kx - 24
    if chore["stars"]:
        label = str(chore["stars"])
        lw = text_width(label, 16)
        txt(label, right, y + 30, 16, MUTED if done else STAR, align=RIGHT)
        star(right - lw - 11, y + 24, 8, MUTED if done else STAR)
        right -= lw + 26
    tx = x + 50
    name_colour = MUTED if done else INK
    if chore["tod"]:
        txt(chore["name"], tx, y + 22, 18, name_colour, max_w=right - tx)
        txt(chore["tod"].capitalize(), tx, y + 39, 13, MUTED if done else INK2)
    else:
        txt(chore["name"], tx, y + 30, 18, name_colour, max_w=right - tx)
    hit(x, y, w, h, ("chore", chore["id"], who["id"]))


def draw():
    state["hits"] = []
    display.set_pen(BG)
    display.clear()
    draw_header()
    if state["tab"] == TAB_TODAY:
        draw_today()
    else:
        draw_chores()
    draw_tabbar()
    presto.update()


# ---------- input ----------

def handle_tap(x, y, token):
    for hx, hy, hw, hh, action in reversed(state["hits"]):
        if hx <= x < hx + hw and hy <= y < hy + hh:
            kind = action[0]
            if kind == "tab":
                if state["tab"] != action[1]:
                    state["tab"] = action[1]
                    state["page"] = 0
            elif kind == "page":
                state["page"] = (state["page"] + 1) % state["pages"]
            elif kind == "kid":
                state["kid"] = None if state["kid"] == action[1] else action[1]
                state["page"] = 0
            elif kind == "chore":
                toggle_chore(action[1], action[2], token)
            return True
    return False


def _set_done(chore_id, member_id, done=None):
    for c in state["data"]["chores"]:
        if c["id"] == chore_id:
            for who in c["who"]:
                if who["id"] == member_id:
                    who["done"] = (not who["done"]) if done is None else done


def toggle_chore(chore_id, member_id, token):
    # Update the screen straight away, then confirm with the hub.
    _set_done(chore_id, member_id)
    draw()
    try:
        res = api("POST", "/device/chores/%d/toggle" % chore_id, token, {"member_id": member_id})
        _set_done(chore_id, member_id, res["done"])
        for m in state["data"]["members"]:
            if m["id"] == member_id:
                m["stars"] = res["stars"]
    except ApiError as e:
        if e.status in (401, 403):
            raise
        state["error"] = "HTTP %d" % e.status
        refresh_safe(token)
    except Exception as e:
        print("toggle failed:", e)
        state["error"] = str(e)
        refresh_safe(token)


def refresh_safe(token):
    try:
        refresh(token)
        return True
    except ApiError as e:
        if e.status in (401, 403):
            raise  # unpaired: start over
        state["error"] = "HTTP %d" % e.status
    except Exception as e:
        state["error"] = str(e)
    return False


# ---------- main loop ----------

def run():
    presto.set_backlight(config.BRIGHTNESS)
    while True:
        try:
            connect_wifi()
            centred_card("Family Hub", ["Connecting to the hub..."])
            token = ensure_paired()
            refresh(token)
            break
        except Exception as e:
            print("startup error:", e)
            centred_card("Can't reach the hub", [str(e)[:44], "Retrying in 10 seconds"], PRIMARY)
            time.sleep(10)

    draw()
    last_refresh = time.ticks_ms()
    last_touch = time.ticks_ms()
    last_minute = clock_now()
    was_down = False
    dimmed = False

    while True:
        touch.poll()
        if touch.state and not was_down:
            last_touch = time.ticks_ms()
            if dimmed:
                presto.set_backlight(config.BRIGHTNESS)
                dimmed = False
            else:
                try:
                    if handle_tap(touch.x, touch.y, token):
                        draw()
                except ApiError:
                    return  # unpaired mid-session; start over
        was_down = touch.state

        now = time.ticks_ms()
        if not dimmed and time.ticks_diff(now, last_touch) > config.IDLE_SECONDS * 1000:
            presto.set_backlight(config.IDLE_BRIGHTNESS)
            dimmed = True
            # Back to the overview while nobody's looking.
            if state["tab"] != TAB_TODAY or state["kid"] is not None:
                state["tab"], state["page"], state["kid"] = TAB_TODAY, 0, None
                draw()

        refresh_ms = state["data"].get("refresh", 60) * 1000
        if time.ticks_diff(now, last_refresh) > refresh_ms:
            last_refresh = now
            try:
                connect_wifi(show=False)
            except OSError as e:
                state["error"] = str(e)
            try:
                refresh_safe(token)
            except ApiError:
                return
            draw()
            last_minute = clock_now()
        elif clock_now() != last_minute:
            last_minute = clock_now()
            draw()

        time.sleep(0.02)


def main():
    try:
        os.stat(FONT)
    except OSError:
        # Fall back to the bitmap font just to explain what's missing.
        display.set_pen(BG)
        display.clear()
        display.set_pen(INK)
        display.set_font("bitmap8")
        display.text("Font file missing: " + FONT, 20, 200, WIDTH - 40, 2)
        display.text("Copy it from Pimoroni's Presto examples (see README).", 20, 250, WIDTH - 40, 2)
        presto.update()
        return
    while True:
        run()
        # Only returns when the hub says this display is no longer paired.
        forget_token()


main()
