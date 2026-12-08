"""Flag bytes/words/double words (%MB/%MW/%MD, integer types) the user enabled in the options."""
from __future__ import annotations

from homeassistant.components.number import NumberEntity, NumberMode
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from . import WagoConfigEntry
from .entity import WagoEntity, specs_for
from .wago_core.addressing import value_range


async def async_setup_entry(hass: HomeAssistant, entry: WagoConfigEntry, async_add_entities: AddEntitiesCallback) -> None:
    coordinator = entry.runtime_data
    async_add_entities(WagoNumber(coordinator, s) for s in specs_for(coordinator, "number"))


class WagoNumber(WagoEntity, NumberEntity):
    _attr_mode = NumberMode.BOX
    _attr_native_step = 1

    def __init__(self, coordinator, spec) -> None:
        super().__init__(coordinator, spec)
        lo, hi = value_range(spec.points["value"].dtype)
        self._attr_native_min_value = lo
        self._attr_native_max_value = hi

    @property
    def native_value(self) -> float | None:
        return self.value()

    async def async_set_native_value(self, value: float) -> None:
        await self.coordinator.async_write([(self.spec.points["value"], int(round(value)))])
