"""Constants for the WAGO SPS integration."""
from __future__ import annotations

DOMAIN = "wago_sps"
MANUFACTURER = "WAGO"

CONF_UNIT_ID = "unit_id"
CONF_EXP_FILE = "exp_file"
CONF_EXP_PATH = "exp_path"
CONF_PROJECT_ID = "project_id"
CONF_PROJECT_NAME = "project_name"
CONF_MAC = "mac"

OPT_ENABLED = "enabled"  # opt-in entity keys the user switched on
OPT_DISABLED_AUTO = "disabled_auto"  # automatic entity keys the user switched off
OPT_SCAN_INTERVAL = "scan_interval"
OPT_WORD_SWAP = "word_swap"

DEFAULT_PORT = 502
DEFAULT_UNIT_ID = 1
DEFAULT_SCAN_INTERVAL = 5

STORE_VERSION = 1
PLATFORMS = ["light", "switch", "number", "sensor", "binary_sensor"]

ISSUE_REMOVED = "removed_variables"
