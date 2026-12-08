"""One DataUpdateCoordinator per PLC: block reads of all active points over a single Modbus connection."""
from __future__ import annotations

from datetime import timedelta
import logging
from typing import Any

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed

from .const import DOMAIN
from .wago_core.addressing import ModbusPoint
from .wago_core.discovery import EntitySpec
from .wago_core.modbus_io import WagoConnectionError, WagoModbus

_LOGGER = logging.getLogger(__name__)


class WagoCoordinator(DataUpdateCoordinator[dict[str, Any]]):
    """Polls the PLC; entities read their values by ``ModbusPoint.key``."""

    def __init__(
        self,
        hass: HomeAssistant,
        entry: ConfigEntry,
        client: WagoModbus,
        specs: list[EntitySpec],
        scan_interval: int,
    ) -> None:
        super().__init__(
            hass,
            _LOGGER,
            config_entry=entry,
            name=f"{DOMAIN} {client.host}",
            update_interval=timedelta(seconds=scan_interval),
        )
        self.client = client
        self.specs = specs
        self.points: list[ModbusPoint] = list({p.key: p for s in specs for p in s.points.values()}.values())
        self.device_info_raw: dict[str, Any] = {}
        self.hub_device_id: str | None = None  # device registry id of the PLC (parent of the room devices)

    async def _async_update_data(self) -> dict[str, Any]:
        try:
            return await self.client.read_points(self.points)
        except WagoConnectionError as err:
            raise UpdateFailed(str(err)) from err

    async def async_write(self, items: list[tuple[ModbusPoint, Any]]) -> None:
        """Write in the given order, show the values at once, then re-read on the next poll."""
        try:
            await self.client.write_sequence(items)
        except (WagoConnectionError, ValueError) as err:
            raise HomeAssistantError(f"WAGO: {err}") from err
        data = dict(self.data or {})
        for p, v in items:
            data[p.key] = v
        self.async_set_updated_data(data)
