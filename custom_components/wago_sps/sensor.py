"""REAL flags (%MD, e.g. counters) and physical input/output words (read only)."""
from __future__ import annotations

from homeassistant.components.sensor import SensorEntity, SensorStateClass
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from . import WagoConfigEntry
from .entity import WagoEntity, specs_for


async def async_setup_entry(hass: HomeAssistant, entry: WagoConfigEntry, async_add_entities: AddEntitiesCallback) -> None:
    coordinator = entry.runtime_data
    async_add_entities(WagoSensor(coordinator, s) for s in specs_for(coordinator, "sensor"))


class WagoSensor(WagoEntity, SensorEntity):
    _attr_state_class = SensorStateClass.MEASUREMENT

    def __init__(self, coordinator, spec) -> None:
        super().__init__(coordinator, spec)
        if spec.points["value"].dtype == "REAL":
            self._attr_suggested_display_precision = 2

    @property
    def native_value(self) -> float | int | None:
        return self.value()
