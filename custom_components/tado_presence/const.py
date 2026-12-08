"""Constants for Tado Presence Sync."""

from datetime import timedelta

DOMAIN = "tado_presence"

CONF_HOME_ID = "home_id"
CONF_REFRESH_TOKEN = "refresh_token"
CONF_TOKEN_TIME = "token_time"
CONF_PERSONS = "persons"
CONF_AWAY_DELAY = "away_delay"
CONF_HOME_DELAY = "home_delay"

DEFAULT_AWAY_DELAY = 10  # minutes
DEFAULT_HOME_DELAY = 0  # minutes

HOME = "HOME"
AWAY = "AWAY"

# Hard cap on our own calls in any rolling 24 hours (tado allows 100 per day).
MAX_CALLS_PER_DAY = 40

# Wait after the 1st, 2nd, ... consecutive failure; the last value repeats.
RETRY_DELAYS = (60, 300, 900, 3600)

# Unused tado refresh tokens expire after 30 days, so renew them well before.
KEEPALIVE_CHECK = timedelta(hours=12)
KEEPALIVE_AGE = timedelta(days=7)
