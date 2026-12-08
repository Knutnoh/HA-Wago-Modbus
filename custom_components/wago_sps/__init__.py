"""WAGO 750-881 (CODESYS 2.3): Home Assistant entities from the CODESYS project export plus Modbus TCP."""
from __future__ import annotations

import logging

from homeassistant.config_entries import ConfigEntry
from homeassistant.const import CONF_HOST, CONF_PORT
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ConfigEntryError, ConfigEntryNotReady
from homeassistant.helpers import device_registry as dr, issue_registry as ir

from .const import (
    CONF_MAC,
    CONF_PROJECT_ID,
    CONF_UNIT_ID,
    DEFAULT_SCAN_INTERVAL,
    DEFAULT_UNIT_ID,
    DOMAIN,
    ISSUE_REMOVED,
    MANUFACTURER,
    OPT_SCAN_INTERVAL,
    OPT_WORD_SWAP,
    PLATFORMS,
)
from .coordinator import WagoCoordinator
from .project import active_specs, async_load_project, async_remove_project
from .wago_core.modbus_io import WagoConnectionError, WagoModbus

_LOGGER = logging.getLogger(__name__)

type WagoConfigEntry = ConfigEntry[WagoCoordinator]


async def async_setup_entry(hass: HomeAssistant, entry: WagoConfigEntry) -> bool:
    project = await async_load_project(hass, entry.data[CONF_PROJECT_ID])
    if project is None:
        raise ConfigEntryError("Projektdaten fehlen – bitte die EXP-Datei in den Optionen neu einlesen")

    client = WagoModbus(
        entry.data[CONF_HOST],
        entry.data[CONF_PORT],
        entry.data.get(CONF_UNIT_ID, DEFAULT_UNIT_ID),
        word_swap=entry.options.get(OPT_WORD_SWAP, False),
    )
    specs = active_specs(project, dict(entry.options))
    coordinator = WagoCoordinator(
        hass, entry, client, specs, entry.options.get(OPT_SCAN_INTERVAL, DEFAULT_SCAN_INTERVAL)
    )
    try:
        coordinator.device_info_raw = await client.device_info()
    except WagoConnectionError as err:
        await client.close()
        raise ConfigEntryNotReady(str(err)) from err
    await coordinator.async_config_entry_first_refresh()
    entry.runtime_data = coordinator

    info = coordinator.device_info_raw
    hub_device = dr.async_get(hass).async_get_or_create(
        config_entry_id=entry.entry_id,
        identifiers={(DOMAIN, hub_id(entry))},
        connections={(dr.CONNECTION_NETWORK_MAC, entry.data[CONF_MAC])} if entry.data.get(CONF_MAC) else set(),
        manufacturer=MANUFACTURER,
        model=f"{info.get('series', 750)}-{info.get('item', 881)}",
        name=entry.title,
        sw_version=f"FW {info['firmware']}" if "firmware" in info else None,
        configuration_url=f"http://{entry.data[CONF_HOST]}",
    )
    coordinator.hub_device_id = hub_device.id

    removed = project.get("removed", [])
    if removed:
        ir.async_create_issue(
            hass,
            DOMAIN,
            f"{ISSUE_REMOVED}_{entry.entry_id}",
            is_fixable=False,
            severity=ir.IssueSeverity.WARNING,
            translation_key=ISSUE_REMOVED,
            translation_placeholders={"count": str(len(removed)), "keys": ", ".join(removed[:20])},
        )
    else:
        ir.async_delete_issue(hass, DOMAIN, f"{ISSUE_REMOVED}_{entry.entry_id}")

    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    entry.async_on_unload(entry.add_update_listener(_async_reload))
    return True


def hub_id(entry: ConfigEntry) -> str:
    return entry.unique_id or entry.entry_id


async def _async_reload(hass: HomeAssistant, entry: ConfigEntry) -> None:
    await hass.config_entries.async_reload(entry.entry_id)


async def async_unload_entry(hass: HomeAssistant, entry: WagoConfigEntry) -> bool:
    ok = await hass.config_entries.async_unload_platforms(entry, PLATFORMS)
    if ok:
        await entry.runtime_data.client.close()
    return ok


async def async_remove_entry(hass: HomeAssistant, entry: ConfigEntry) -> None:
    await async_remove_project(hass, entry.data[CONF_PROJECT_ID])
    ir.async_delete_issue(hass, DOMAIN, f"{ISSUE_REMOVED}_{entry.entry_id}")
