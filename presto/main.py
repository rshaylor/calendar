# Family Hub display for the Pimoroni Presto (MicroPython).
#
# Talks to the Family Hub Home Assistant add-on's device port (8099):
#   1. POST /device/register   -> token + pairing code (shown on screen)
#   2. GET  /device/status     -> waits until the code is claimed in
#                                 Family Hub -> Settings -> Devices
#   3. GET  /device/today      -> today's events, tomorrow, chores, stars
#   4. POST /device/chores/<id>/toggle  when a chore dot is tapped
#
# The token is kept in token.json on the Presto's flash. Delete that file (or
# unpair the display in Settings -> Devices) to pair again.

import gc
import json
import time

import network
from presto import Presto

try:
    import requests
except ImportError:
    import urequests as requests

import config

TOKEN_FILE = "token.json"

# ---------- display setup ----------

presto = Presto(full_res=True)
display = presto.display
touch = presto.touch
WIDTH, HEIGHT = display.get_bounds()

display.set_font("bitmap8")

BG = display.create_pen(250, 247, 242)
SURFACE = display.create_pen(255, 255, 255)
INK = display.create_pen(40, 36, 32)
MUTED = display.create_pen(130, 124, 116)
LINE = display.create_pen(225, 219, 210)
PRIMARY = display.create_pen(222, 110, 75)
DONE = display.create_pen(90, 175, 120)
WHITE = display.create_pen(255, 255, 255)

_pen_cache = {}


def pen_hex(value, fallback=MUTED):
    if not value or len(value) != 7 or value[0] != "#":
        return fallback
    p = _pen_cache.get(value)
    if p is None:
        try:
            p = display.create_pen(int(value[1:3], 16), int(value[3:5], 16), int(value[5:7], 16))
        except ValueError:
            p = fallback
        _pen_cache[value] = p
    return p


def text(s, x, y, scale=2, pen=INK, max_w=None):
    """Draw single-line text, trimming with '..' if it's wider than max_w."""
    s = str(s)
    if max_w is not None and display.measure_text(s, scale) > max_w:
        while s and display.measure_text(s + "..", scale) > max_w:
            s = s[:-1]
        s = s + ".."
    display.set_pen(pen)
    display.text(s, x, y, WIDTH, scale)


def text_w(s, scale=2):
    return display.measure_text(str(s), scale)


def message_screen(title, lines=(), title_pen=INK):
    display.set_pen(BG)
    display.clear()
    y = 150
    text(title, (WIDTH - text_w(title, 4)) // 2, y, 4, title_pen)
    y += 60
    for line in lines:
        text(line, (WIDTH - text_w(line, 2)) // 2, y, 2, MUTED)
        y += 28
    presto.update()


# ---------- network / API ----------

def connect_wifi():
    wlan = network.WLAN(network.STA_IF)
    wlan.active(True)
    if wlan.isconnected():
        return wlan
    message_screen("Connecting", ["Wi-Fi: " + config.WIFI_SSID])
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
        import os
        os.remove(TOKEN_FILE)
    except OSError:
        pass


# ---------- pairing ----------

def pairing_screen(code):
    display.set_pen(BG)
    display.clear()
    text("Pair this display", (WIDTH - text_w("Pair this display", 3)) // 2, 70, 3)
    lines = ["Open Family Hub in Home Assistant,", "go to Settings > Devices", "and enter this code:"]
    y = 130
    for line in lines:
        text(line, (WIDTH - text_w(line, 2)) // 2, y, 2, MUTED)
        y += 26
    display.set_pen(SURFACE)
    display.rectangle(50, 230, WIDTH - 100, 110)
    text(code, (WIDTH - text_w(code, 8)) // 2, 255, 8, PRIMARY)
    hint = "Code expires after 15 minutes"
    text(hint, (WIDTH - text_w(hint, 2)) // 2, 380, 2, MUTED)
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

HEADER_H = 86
TABBAR_H = 64
CONTENT_TOP = HEADER_H + 8
CONTENT_BOTTOM = HEIGHT - TABBAR_H - 4
ROW_H = 52

state = {
    "data": None,
    "fetched_ticks": 0,
    "fetched_minutes": 0,  # minutes since midnight at fetch time (from the hub)
    "tab": TAB_TODAY,
    "page": 0,
    "pages": 1,
    "error": None,
    "hits": [],  # [(x, y, w, h, action)]
}


def clock_now():
    """Current HH:MM, ticking locally from the hub's last-reported time."""
    elapsed_min = time.ticks_diff(time.ticks_ms(), state["fetched_ticks"]) // 60000
    m = (state["fetched_minutes"] + elapsed_min) % (24 * 60)
    return "%02d:%02d" % (m // 60, m % 60)


def refresh(token):
    data = api("GET", "/device/today", token)
    hh, mm = data["time"].split(":")
    state["data"] = data
    state["fetched_ticks"] = time.ticks_ms()
    state["fetched_minutes"] = int(hh) * 60 + int(mm)
    state["error"] = None


def members_by_id():
    return {m["id"]: m for m in state["data"]["members"]}


# ---------- drawing ----------

def draw_header():
    d = state["data"]
    display.set_pen(SURFACE)
    display.rectangle(0, 0, WIDTH, HEADER_H)
    display.set_pen(LINE)
    display.rectangle(0, HEADER_H - 1, WIDTH, 1)
    text(clock_now(), 20, 14, 6)
    text(d["date"], 20, 64, 2, MUTED)
    w = d.get("weather")
    if w:
        t = "%dC" % w["temp"]
        text(t, WIDTH - 20 - text_w(t, 4), 14, 4)
        text(w["label"], WIDTH - 20 - text_w(w["label"], 2), 56, 2, MUTED)
    if state["error"]:
        text("offline", WIDTH - 20 - text_w("offline", 2), 70, 2, PRIMARY)


def draw_tabbar():
    y = HEIGHT - TABBAR_H
    display.set_pen(SURFACE)
    display.rectangle(0, y, WIDTH, TABBAR_H)
    display.set_pen(LINE)
    display.rectangle(0, y, WIDTH, 1)
    tabs = [("Today", TAB_TODAY), ("Chores", TAB_CHORES)]
    show_more = state["pages"] > 1
    n = len(tabs) + (1 if show_more else 0)
    w = WIDTH // n
    for i, (label, tab) in enumerate(tabs):
        active = state["tab"] == tab
        x = i * w
        if active:
            display.set_pen(PRIMARY)
            display.rectangle(x + 20, y + 6, w - 40, 4)
        text(label, x + (w - text_w(label, 3)) // 2, y + 22, 3, INK if active else MUTED)
        state["hits"].append((x, y, w, TABBAR_H, ("tab", tab)))
    if show_more:
        label = "%d/%d >" % (state["page"] + 1, state["pages"])
        x = (n - 1) * w
        text(label, x + (w - text_w(label, 3)) // 2, y + 22, 3, INK)
        state["hits"].append((x, y, w, TABBAR_H, ("page",)))


def paginate(rows):
    per_page = max(1, (CONTENT_BOTTOM - CONTENT_TOP) // ROW_H)
    state["pages"] = max(1, (len(rows) + per_page - 1) // per_page)
    if state["page"] >= state["pages"]:
        state["page"] = 0
    start = state["page"] * per_page
    return rows[start:start + per_page]


def draw_today():
    d = state["data"]
    mem = members_by_id()
    rows = [("head", "Today")]
    rows += [("event", e) for e in d["today"]] or [("empty", "Nothing on today")]
    if d["tomorrow"]:
        rows.append(("head", "Tomorrow"))
        rows += [("event", e) for e in d["tomorrow"]]
    y = CONTENT_TOP
    for kind, item in paginate(rows):
        if kind == "head":
            text(item.upper(), 20, y + 24, 2, MUTED)
        elif kind == "empty":
            text(item, 20, y + 14, 3, MUTED)
        else:
            m = mem.get(item["member"])
            colour = pen_hex(item["color"] or (m and m["color"]))
            display.set_pen(colour)
            display.rectangle(20, y + 8, 6, ROW_H - 16)
            when = "All day" if item["all_day"] else item["start"]
            text(when, 38, y + 16, 2, MUTED)
            text(item["title"], 130, y + 12, 3, INK, max_w=WIDTH - 150)
        y += ROW_H


def draw_chores():
    d = state["data"]
    mem = members_by_id()
    # Star totals for kids across the top of the list.
    rows = []
    kids = [m for m in d["members"] if m["kid"]]
    if kids:
        rows.append(("stars", kids))
    rows += [("chore", c) for c in d["chores"]] or [("empty", "No chores today")]
    y = CONTENT_TOP
    for kind, item in paginate(rows):
        if kind == "stars":
            x = 20
            for k in item:
                label = "%s %d*" % (k["name"], k["stars"])
                display.set_pen(pen_hex(k["color"]))
                display.circle(x + 8, y + 26, 8)
                text(label, x + 22, y + 18, 2, INK)
                x += text_w(label, 2) + 48
                if x > WIDTH - 60:
                    break
        elif kind == "empty":
            text(item, 20, y + 14, 3, MUTED)
        else:
            # Tap targets (one per assignee) on the right, name on the left.
            dot_w = 52
            dots_x = WIDTH - 12 - dot_w * len(item["who"])
            name = item["name"]
            if item["stars"]:
                name += "  +%d" % item["stars"]
            text(name, 20, y + 14, 3, INK, max_w=dots_x - 30)
            for i, who in enumerate(item["who"]):
                m = mem.get(who["id"])
                colour = pen_hex(m["color"] if m else None)
                cx = dots_x + i * dot_w + dot_w // 2
                cy = y + ROW_H // 2
                display.set_pen(colour)
                display.circle(cx, cy, 20)
                if not who["done"]:
                    display.set_pen(BG)
                    display.circle(cx, cy, 16)
                    if m:
                        initial = m["name"][:1]
                        text(initial, cx - text_w(initial, 3) // 2, cy - 11, 3, colour)
                else:
                    text("v", cx - text_w("v", 3) // 2, cy - 12, 3, WHITE)
                state["hits"].append(
                    (cx - dot_w // 2, y, dot_w, ROW_H, ("chore", item["id"], who["id"]))
                )
            display.set_pen(LINE)
            display.rectangle(20, y + ROW_H - 1, WIDTH - 40, 1)
        y += ROW_H


def draw():
    state["hits"] = []
    display.set_pen(BG)
    display.clear()
    if state["tab"] == TAB_TODAY:
        draw_today()
    else:
        draw_chores()
    draw_header()
    draw_tabbar()
    presto.update()


# ---------- input ----------

def handle_tap(x, y, token):
    for hx, hy, hw, hh, action in state["hits"]:
        if hx <= x < hx + hw and hy <= y < hy + hh:
            if action[0] == "tab":
                if state["tab"] != action[1]:
                    state["tab"] = action[1]
                    state["page"] = 0
            elif action[0] == "page":
                state["page"] = (state["page"] + 1) % state["pages"]
            elif action[0] == "chore":
                toggle_chore(action[1], action[2], token)
            return True
    return False


def toggle_chore(chore_id, member_id, token):
    # Update the screen straight away, then confirm with the hub.
    for c in state["data"]["chores"]:
        if c["id"] == chore_id:
            for who in c["who"]:
                if who["id"] == member_id:
                    who["done"] = not who["done"]
    draw()
    try:
        res = api("POST", "/device/chores/%d/toggle" % chore_id, token, {"member_id": member_id})
        for m in state["data"]["members"]:
            if m["id"] == member_id:
                m["stars"] = res["stars"]
        for c in state["data"]["chores"]:
            if c["id"] == chore_id:
                for who in c["who"]:
                    if who["id"] == member_id:
                        who["done"] = res["done"]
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
            message_screen("Family Hub", ["Connecting to " + config.HUB_URL])
            token = ensure_paired()
            refresh(token)
            break
        except Exception as e:
            print("startup error:", e)
            message_screen("Can't reach hub", [str(e)[:40], "Retrying in 10 seconds"], PRIMARY)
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
                    return  # unpaired mid-session; main() restarts us
        was_down = touch.state

        now = time.ticks_ms()
        if not dimmed and time.ticks_diff(now, last_touch) > config.IDLE_SECONDS * 1000:
            presto.set_backlight(config.IDLE_BRIGHTNESS)
            dimmed = True

        refresh_ms = state["data"].get("refresh", 60) * 1000
        if time.ticks_diff(now, last_refresh) > refresh_ms:
            last_refresh = now
            try:
                connect_wifi()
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


while True:
    run()
    # Only returns when the hub says this display is no longer paired.
    forget_token()
