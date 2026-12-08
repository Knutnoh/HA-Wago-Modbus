"""Constants for the WAGO SPS integration."""
from __future__ import annotations

DOMAIN = "wago_sps"
MANUFACTURER = "WAGO"

CONF_UNIT_ID = "unit_id"
CONF_EXP_FILE = "exp_file"
CONF_EXP_PATH = "exp_path"
CONF_PROJECT_ID = "project_id"  # id of the .storage file with the data point catalogue
CONF_PROJECT_NAME = "project_name"
CONF_MAC = "mac"

OPT_DEVICES = "devices"  # list of DeviceSpec dicts
OPT_SCAN_INTERVAL = "scan_interval"
OPT_WORD_SWAP = "word_swap"
OPT_MARKER_WORDS = "marker_words"
OPT_MARKER_BIT_WORDS = "marker_bit_words"

DEFAULT_PORT = 502
DEFAULT_UNIT_ID = 1
DEFAULT_SCAN_INTERVAL = 5

STORE_VERSION = 1
PLATFORMS = ["light", "switch", "binary_sensor", "sensor", "number", "climate", "cover", "button"]
