"""Constants for the Keepsmile integration."""

DOMAIN = "keepsmile"

CONF_DISCONNECT_DELAY = "disconnect_delay"
CONF_COLOR_SCALE = "color_scale"

# 0 keeps the light connected all the time, so commands land instantly.
# The phone app cannot reach a light while Home Assistant holds it.
DEFAULT_DISCONNECT_DELAY = 0
