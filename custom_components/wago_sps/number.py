"""Set values (flag words / PFC IN words) as number entities, scaled by the device's factor."""
from __future__ import annotations

from homeassistant.components.number import NumberEntity, NumberMode
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from . import WagoConfigEntry
from .entity import WagoEntity, devices_for
from .wago_core.addressing import value_range


async def async_setup_entry(hass: HomeAssistant, entry: WagoConfigEntry, async_add_entities: AddEntitiesCallback) -> None:
    coordinator = entry.runtime_data
    async_add_entities(WagoNumber(coordinator, d) for d in devices_for(coordinator, "number"))


class WagoNumber(WagoEntity, NumberEntity):
    _attr_mode = NumberMode.BOX

    def __init__(self, coordinator, spec) -> None:
        super().__init__(coordinator, spec)
        p = self.pts.get("value")
        f = float(spec.opt("faktor") or 1.0)
        lo, hi = value_range(p.dtype if p else "INT")
        lo, hi = sorted((lo * f, hi * f))
        self._attr_native_min_value = float(spec.opt("minimum")) if spec.opt("minimum") is not None else lo
        self._attr_native_max_value = float(spec.opt("maximum")) if spec.opt("maximum") is not None else hi
        self._attr_native_step = 0.01 if (p and p.dtype == "REAL") else abs(f)
        self._attr_native_unit_of_measurement = spec.opt("einheit") or None

    @property
    def native_value(self):
        return self.scaled("value")

    async def async_set_native_value(self, value: float) -> None:
        await self.coordinator.async_write([(self.pts["value"], self.raw_for("value", value))])
