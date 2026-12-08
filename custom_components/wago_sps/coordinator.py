"""One DataUpdateCoordinator per PLC: block reads of all device data points over a single Modbus connection."""
from __future__ import annotations

import asyncio
from datetime import timedelta
import logging
from typing import Any

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed

from .const import DOMAIN
from .wago_core.addressing import ModbusPoint
from .wago_core.devices import DeviceSpec
from .wago_core.modbus_io import WagoConnectionError, WagoModbus

_LOGGER = logging.getLogger(__name__)


class WagoCoordinator(DataUpdateCoordinator[dict[str, Any]]):
    """Polls the PLC; entities read their values by ``ModbusPoint.key``."""

    def __init__(
        self,
        hass: HomeAssistant,
        entry: ConfigEntry,
        client: WagoModbus,
        devices: list[DeviceSpec],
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
        self.devices = devices
        self.points: list[ModbusPoint] = list({p.key: p for d in devices for p in d.points().values()}.values())
        self.device_info_raw: dict[str, Any] = {}
        self.hub_device_id: str | None = None  # device registry id of the PLC (parent of all devices)

    async def _async_update_data(self) -> dict[str, Any]:
        if not self.points:
            return {}
        try:
            return await self.client.read_points(self.points)
        except WagoConnectionError as err:
            raise UpdateFailed(str(err)) from err

    async def async_write(self, items: list[tuple[ModbusPoint, Any]]) -> None:
        """Write in the given order and show the values at once (the next poll re-reads them)."""
        try:
            await self.client.write_sequence(items)
        except (WagoConnectionError, ValueError) as err:
            raise HomeAssistantError(f"WAGO: {err}") from err
        data = dict(self.data or {})
        for p, v in items:
            data[p.key] = v
        self.async_set_updated_data(data)

    async def async_pulse(self, point: ModbusPoint, ms: int) -> None:
        """Set a bit, wait, reset it (push button / door opener / blind impulse)."""
        await self.async_write([(point, True)])
        try:
            await asyncio.sleep(max(50, int(ms)) / 1000)
        finally:
            await self.async_write([(point, False)])
