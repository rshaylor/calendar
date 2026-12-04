# Copy this file to config.py, fill it in, and copy both main.py and
# config.py onto the Presto (e.g. with Thonny).

WIFI_SSID = "your-wifi-name"
WIFI_PASSWORD = "your-wifi-password"

# Where the Family Hub add-on's device port is. Home Assistant's IP address
# is the most reliable option (Settings -> System -> Network in HA).
# "homeassistant.local" also works if your network resolves .local names.
HUB_URL = "http://homeassistant.local:8099"

# Shown in Family Hub -> Settings -> Devices until you rename it there.
DEVICE_NAME = "Presto"

# Screen brightness (0.0 - 1.0) while in use, and after IDLE_SECONDS untouched.
BRIGHTNESS = 0.8
IDLE_BRIGHTNESS = 0.25
IDLE_SECONDS = 120
