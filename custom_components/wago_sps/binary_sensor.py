"""Physical digital inputs and outputs (%IX / %QX), read only."""
from __future__ import annotations

from homeassistant.components.binary_sensor import BinarySensorEntity
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from . import WagoConfigEntry
from .entity import WagoEntity, specs_for


async def async_setup_entry(hass: HomeAssistant, entry: WagoConfigEntry, async_add_entities: AddEntitiesCallback) -> None:
    coordinator = entry.runtime_data
    async_add_entities(WagoBinarySensor(coordinator, s) for s in specs_for(coordinator, "binary_sensor"))


class WagoBinarySensor(WagoEntity, BinarySensorEntity):
    @property
    def is_on(self) -> bool | None:
        v = self.value()
        return None if v is None else bool(v)
