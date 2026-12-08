"""Flag bits (%MX) the user enabled in the options."""
from __future__ import annotations

from typing import Any

from homeassistant.components.switch import SwitchEntity
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from . import WagoConfigEntry
from .entity import WagoEntity, specs_for


async def async_setup_entry(hass: HomeAssistant, entry: WagoConfigEntry, async_add_entities: AddEntitiesCallback) -> None:
    coordinator = entry.runtime_data
    async_add_entities(WagoSwitch(coordinator, s) for s in specs_for(coordinator, "switch"))


class WagoSwitch(WagoEntity, SwitchEntity):
    @property
    def is_on(self) -> bool | None:
        v = self.value()
        return None if v is None else bool(v)

    async def async_turn_on(self, **kwargs: Any) -> None:
        await self.coordinator.async_write([(self.spec.points["value"], True)])

    async def async_turn_off(self, **kwargs: Any) -> None:
        await self.coordinator.async_write([(self.spec.points["value"], False)])
