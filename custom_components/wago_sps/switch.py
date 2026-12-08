"""Switches (socket, pump, any flag bit)."""
from __future__ import annotations

from typing import Any

from homeassistant.components.switch import SwitchEntity
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from . import WagoConfigEntry
from .entity import WagoEntity, devices_for


async def async_setup_entry(hass: HomeAssistant, entry: WagoConfigEntry, async_add_entities: AddEntitiesCallback) -> None:
    coordinator = entry.runtime_data
    async_add_entities(WagoSwitch(coordinator, d) for d in devices_for(coordinator, "switch"))


class WagoSwitch(WagoEntity, SwitchEntity):
    @property
    def is_on(self) -> bool | None:
        return self.bit("state")

    async def _set(self, on: bool) -> None:
        raw = (not on) if self.spec.opt("invertieren") else on
        await self.coordinator.async_write([(self.pts["state"], raw)])

    async def async_turn_on(self, **kwargs: Any) -> None:
        await self._set(True)

    async def async_turn_off(self, **kwargs: Any) -> None:
        await self._set(False)
