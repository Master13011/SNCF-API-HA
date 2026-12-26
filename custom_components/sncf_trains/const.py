"""Constants for the SNCF trains integration."""

DOMAIN = "sncf_trains"

CONF_API_KEY = "api_key"
CONF_UPDATE_INTERVAL = "update_interval"
CONF_OUTSIDE_INTERVAL = "outside_interval"

MIN_INTERVAL = 1  # minute ; 0 désactiverait le rafraîchissement
MIN_TRAIN_COUNT = 1
MAX_TRAIN_COUNT = 10
DEFAULT_UPDATE_INTERVAL = 2  # minutes
DEFAULT_OUTSIDE_INTERVAL = 60  # minutes
DEFAULT_TRAIN_COUNT = 5
CONF_DELAY_THRESHOLD = "delay_threshold"
DEFAULT_DELAY_THRESHOLD = 5  # minutes
DELAY_CHANGE_STEP = 5  # minutes of variation before a delay is notified again
CONF_DAILY_QUOTA = "daily_quota"
DEFAULT_DAILY_QUOTA = 5000  # requests per day of a free SNCF key
EVENT_ALERT = "sncf_trains_alert"
DEFAULT_TIME_START = "07:00"
DEFAULT_TIME_END = "10:00"

ATTRIBUTION = "Data provided by api.sncf.com"

CONF_ARRIVAL_CITY = "arrival_city"
CONF_ARRIVAL_NAME = "arrival_name"
CONF_ARRIVAL_STATION = "arrival_station"
CONF_DEPARTURE_CITY = "departure_city"
CONF_DEPARTURE_NAME = "departure_name"
CONF_DEPARTURE_STATION = "departure_station"
CONF_FROM = "from"
CONF_TIME_END = "time_end"
CONF_TIME_START = "time_start"
CONF_TO = "to"
CONF_TRAIN_COUNT = "train_count"
