"""Constants for StarPilot."""

DOMAIN = "starpilot"
PORT = 8082
TUNNEL_ORIGIN = "https://galaxy.firestar.link"

CONF_DEVICE = "device"

OPT_ARRIVAL = "arrival_enabled"
OPT_LEAD = "arrival_minutes"
OPT_ARRIVAL_LIGHTS = "arrival_lights"
OPT_ARRIVAL_CLIMATE = "arrival_climate"
OPT_ARRIVAL_TEMPERATURE = "arrival_temperature"
OPT_ARRIVAL_SCENE = "arrival_scene"
OPT_HOME_DISTANCE = "home_distance"
OPT_LEFT_DISTANCE = "left_distance"
OPT_DRIVE_MINUTES = "drive_minutes"
OPT_OFFLOAD_WAIT = "offload_wait"
OPT_GARAGE = "garage_doors"
OPT_LEFT_BEHIND = "left_behind_enabled"
OPT_LEFT_LIGHTS = "left_behind_lights"
OPT_BRIEFING = "briefing_enabled"
OPT_BRIEFING_LEAD = "briefing_minutes"
OPT_LEAVE_TIME = "leave_time"
OPT_WEATHER = "weather"
OPT_TRAVEL_SENSOR = "travel_time_sensor"
OPT_PLUG_SENSOR = "plug_sensor"
OPT_NOTIFY = "notify"
OPT_CONSUMPTION = "consumption"
OPT_CONSUMPTION_UNIT = "consumption_unit"
OPT_ENERGY_PRICE = "energy_price"
OPT_BATTERY_LOW = "battery_low"
OPT_OFFLOAD = "offload_enabled"
OPT_OFFLOAD_FOLDER = "offload_folder"
OPT_OFFLOAD_FULL = "offload_full_logs"
OPT_OFFLOAD_UPDATE = "offload_check_updates"
OPT_OFFLOAD_SCRIPT = "offload_script"

UNIT_L100 = "l_100km"
UNIT_MPG_US = "mpg_us"
UNIT_MPG_UK = "mpg_uk"
UNIT_KWH100 = "kwh_100km"

DEFAULTS = {
    OPT_ARRIVAL: True,
    OPT_LEAD: 5,
    OPT_ARRIVAL_LIGHTS: [],
    OPT_ARRIVAL_CLIMATE: [],
    OPT_ARRIVAL_TEMPERATURE: 21.0,
    OPT_GARAGE: [],
    OPT_LEFT_BEHIND: True,
    OPT_LEFT_LIGHTS: [],
    OPT_BRIEFING: True,
    OPT_BRIEFING_LEAD: 20,
    OPT_NOTIFY: [],
    OPT_CONSUMPTION: 8.0,
    OPT_CONSUMPTION_UNIT: UNIT_L100,
    OPT_BATTERY_LOW: 11.8,
    OPT_DRIVE_MINUTES: 0,
    OPT_OFFLOAD_WAIT: 2,
    OPT_OFFLOAD: False,
    OPT_OFFLOAD_FOLDER: "/media/starpilot",
    OPT_OFFLOAD_FULL: False,
    OPT_OFFLOAD_UPDATE: True,
}

EVENT_ARRIVING = f"{DOMAIN}_arriving"
EVENT_HOME = f"{DOMAIN}_home"
EVENT_LEFT = f"{DOMAIN}_left"
EVENT_DRIVE = f"{DOMAIN}_drive_finished"
EVENT_OFFLOAD = f"{DOMAIN}_offload_finished"

OFFER_SECONDS = 900
