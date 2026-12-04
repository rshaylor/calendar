# Family Hub on a Pimoroni Presto

A small touchscreen client for the Family Hub add-on, styled like the web app: warm cream background, rounded cards, per-person colours.

- **Today**: the clock with a greeting, a weather pill, and a timeline of today's events (then tomorrow's).
- **Chores**: a card per kid with a progress ring and star total, then today's chores in each person's colour. Tap a chore to tick it off (tap again to undo). Tap a kid's card to see only their chores.

The screen dims after two minutes untouched and goes back to Today; tap to wake it.

## What you need

- A Pimoroni Presto with Pimoroni's MicroPython firmware, the **"-with-filesystem"** build it ships with. That build includes the font this app uses, `Roboto-Medium-With-Material-Symbols.af`. If the Presto says the font is missing, copy that file from the `examples` folder of [pimoroni/presto](https://github.com/pimoroni/presto) onto the Presto.
- Family Hub add-on **0.4.0 or later** running in Home Assistant. The add-on's **Network** tab should show port `8099` (on by default).
- Thonny (or `mpremote`) to copy files to the Presto.

## Setup

1. Copy `config.example.py` to `config.py` and fill in:
   - `WIFI_SSID` / `WIFI_PASSWORD`
   - `HUB_URL`: `http://<home-assistant-ip>:8099`. Using the IP address is the most reliable option. `http://homeassistant.local:8099` works if your network resolves `.local` names.
2. Copy `main.py` and `config.py` onto the Presto (in Thonny: open each one, then **File → Save as… → Raspberry Pi Pico**).
3. Reset the Presto. Once it's on Wi-Fi it shows a pairing code like `K7P-4QX`.
4. In Home Assistant, open **Family Hub → Settings → Devices**, type the code and press **Pair display**.

The Presto switches to the Today screen within a few seconds. It refreshes every minute.

## Unpairing

Remove the display in **Settings → Devices**. The Presto notices on its next refresh and shows a new pairing code. You can also delete `token.json` from the Presto to pair it again.

## Troubleshooting

- **"Can't reach hub"**: check `HUB_URL`. From a laptop on the same Wi-Fi, `http://<ip>:8099/health` should return `{"status":"ok"}`. If it doesn't, check the add-on's Network tab has port 8099 set.
- **Emoji**: the Presto's font covers Latin letters (accents included) but not emoji, so the hub leaves emoji out.
- **Code expired**: codes last 15 minutes. The display gets a new one automatically.

## How it talks to the hub

| Call | Purpose |
|---|---|
| `POST /device/register` | Get a device token and a pairing code |
| `GET /device/status` | Paired yet? (Bearer token) |
| `GET /device/today?charset=latin` | Compact JSON for the screens (Bearer token). `charset` is `ascii` (default), `latin` or `full` |
| `POST /device/chores/<id>/toggle` | Tick or untick a chore for a member (Bearer token) |

Only these endpoints are served on port 8099. The full Family Hub app stays behind Home Assistant's login (Ingress).
