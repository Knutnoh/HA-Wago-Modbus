"""WAGO 750-881 (CODESYS 2.3) over Modbus TCP: devices created in the UI from scanned and/or named data points."""
from __future__ import annotations

import logging

from homeassistant.config_entries import ConfigEntry
from homeassistant.const import CONF_HOST, CONF_PORT
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ConfigEntryNotReady
from homeassistant.helpers import device_registry as dr, issue_registry as ir

from .const import (
    CONF_MAC,
    CONF_PROJECT_ID,
    CONF_UNIT_ID,
    DEFAULT_SCAN_INTERVAL,
    DEFAULT_UNIT_ID,
    DOMAIN,
    MANUFACTURER,
    OPT_DEVICES,
    OPT_SCAN_INTERVAL,
    OPT_WORD_SWAP,
    PLATFORMS,
)
from .coordinator import WagoCoordinator
from .entity import device_identifier, hub_identifier
from .project import async_load, async_remove, async_update
from .wago_core.catalog import SRC_PROJECT, CatalogPoint
from .wago_core.devices import DEVICE_TYPES, DeviceSpec, T_BINAER, T_LICHT, T_SCHALTER, T_SENSOR, T_WERT
from .wago_core.modbus_io import WagoConnectionError, WagoModbus

_LOGGER = logging.getLogger(__name__)

type WagoConfigEntry = ConfigEntry[WagoCoordinator]


def entry_devices(entry: ConfigEntry) -> list[DeviceSpec]:
    out = []
    for d in entry.options.get(OPT_DEVICES, []):
        spec = DeviceSpec.from_dict(d)
        if spec.type in DEVICE_TYPES:
            out.append(spec)
    return out


async def async_setup_entry(hass: HomeAssistant, entry: WagoConfigEntry) -> bool:
    client = WagoModbus(
        entry.data[CONF_HOST],
        entry.data[CONF_PORT],
        entry.data.get(CONF_UNIT_ID, DEFAULT_UNIT_ID),
        word_swap=entry.options.get(OPT_WORD_SWAP, False),
    )
    devices = entry_devices(entry)
    coordinator = WagoCoordinator(
        hass, entry, client, devices, entry.options.get(OPT_SCAN_INTERVAL, DEFAULT_SCAN_INTERVAL)
    )
    try:
        coordinator.device_info_raw = await client.device_info()
    except WagoConnectionError as err:
        await client.close()
        raise ConfigEntryNotReady(str(err)) from err
    try:
        await coordinator.async_config_entry_first_refresh()
    except Exception:
        await client.close()
        raise
    entry.runtime_data = coordinator

    info = coordinator.device_info_raw
    registry = dr.async_get(hass)
    hub_device = registry.async_get_or_create(
        config_entry_id=entry.entry_id,
        identifiers={(DOMAIN, hub_identifier(entry))},
        connections={(dr.CONNECTION_NETWORK_MAC, entry.data[CONF_MAC])} if entry.data.get(CONF_MAC) else set(),
        manufacturer=MANUFACTURER,
        model=f"{info.get('series', 750)}-{info.get('item', 881)}",
        name=entry.title,
        sw_version=f"FW {info['firmware']}" if "firmware" in info else None,
        configuration_url=f"http://{entry.data[CONF_HOST]}",
    )
    coordinator.hub_device_id = hub_device.id

    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    _sync_devices(hass, entry, devices)
    entry.async_on_unload(entry.add_update_listener(_async_reload))
    return True


def _sync_devices(hass: HomeAssistant, entry: ConfigEntry, devices: list[DeviceSpec]) -> None:
    """Put new devices into the chosen area; drop devices the user deleted in the options."""
    registry = dr.async_get(hass)
    wanted = {device_identifier(entry, d): d for d in devices}
    hub = hub_identifier(entry)
    for device in dr.async_entries_for_config_entry(registry, entry.entry_id):
        ids = {i for (dom, i) in device.identifiers if dom == DOMAIN}
        if hub in ids:
            continue
        spec = next((wanted[i] for i in ids if i in wanted), None)
        if spec is None:
            if hasattr(registry, "async_remove_device"):  # a device belongs to exactly one entry (HA 2026)
                registry.async_remove_device(device.id)
            else:  # pragma: no cover - older HA
                registry.async_update_device(device.id, remove_config_entry_id=entry.entry_id)
        elif spec.area_id and device.area_id is None:
            registry.async_update_device(device.id, area_id=spec.area_id)


async def _async_reload(hass: HomeAssistant, entry: ConfigEntry) -> None:
    await hass.config_entries.async_reload(entry.entry_id)


async def async_unload_entry(hass: HomeAssistant, entry: WagoConfigEntry) -> bool:
    ok = await hass.config_entries.async_unload_platforms(entry, PLATFORMS)
    if ok:
        await entry.runtime_data.client.close()
    return ok


async def async_remove_entry(hass: HomeAssistant, entry: ConfigEntry) -> None:
    await async_remove(hass, entry.data[CONF_PROJECT_ID])
    ir.async_delete_issue(hass, DOMAIN, f"removed_variables_{entry.entry_id}")


# ------------------------------------------------------------------------------------------- migration

_V1_TYPES = {"light": T_LICHT, "switch": T_SCHALTER, "number": T_WERT, "sensor": T_SENSOR, "binary_sensor": T_BINAER}


async def async_migrate_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    """Version 1 (entities chosen per category) -> 2 (devices). Unique IDs of the old entities are kept."""
    if entry.version > 2:
        return False
    if entry.version == 1:
        pid = entry.data[CONF_PROJECT_ID]
        old = await async_load(hass, pid)
        enabled = set(entry.options.get("enabled", []))
        disabled = set(entry.options.get("disabled_auto", []))
        devices: list[dict] = []
        named: list[dict] = []
        for e in old.get("entities", []):
            points = list(e.get("points", {}).items())
            for i, (_role, p) in enumerate(points):
                if i < len(e.get("iec", [])):
                    named.append(CatalogPoint(
                        address=e["iec"][i].upper(), dtype=p["dtype"],
                        name=e["variables"][i] if i < len(e.get("variables") or []) else "",
                        comment=e["name"] if e["platform"] != "light" else "", source=SRC_PROJECT,
                        used=e.get("used", False),
                    ).to_dict())
            active = (e.get("auto") and e["key"] not in disabled) or e["key"] in enabled
            if not active or e["platform"] not in _V1_TYPES or not e.get("iec"):
                continue
            t = _V1_TYPES[e["platform"]]
            role_names = [r.key for r in DEVICE_TYPES[t].roles]
            roles = {}
            for i, (role, p) in enumerate(points):
                new_role = role if role in role_names else role_names[0]
                roles[new_role] = f"{e['iec'][i]}:{p['dtype']}"
            devices.append(DeviceSpec(
                id=e["key"], type=t, name="Licht" if t == T_LICHT else e["name"], roles=roles,
                area_name=e.get("room"),
            ).to_dict())
        if old:
            await async_update(hass, pid, named=named, suggestions=[], entities=None)
        options = {
            OPT_DEVICES: devices,
            OPT_SCAN_INTERVAL: entry.options.get(OPT_SCAN_INTERVAL, DEFAULT_SCAN_INTERVAL),
            OPT_WORD_SWAP: entry.options.get(OPT_WORD_SWAP, False),
        }
        ir.async_delete_issue(hass, DOMAIN, f"removed_variables_{entry.entry_id}")
        hass.config_entries.async_update_entry(entry, options=options, version=2)
        _LOGGER.info("WAGO SPS: %d Entitäten in Geräte übernommen", len(devices))
    return True
