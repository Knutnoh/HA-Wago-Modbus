"""Temperatures and other measured values / counters (read only), scaled by the device's factor."""
from __future__ import annotations

from homeassistant.components.sensor import SensorDeviceClass, SensorEntity, SensorStateClass
from homeassistant.const import UnitOfTemperature
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from . import WagoConfigEntry
from .entity import WagoEntity, devices_for
from .wago_core.devices import T_TEMPERATUR


async def async_setup_entry(hass: HomeAssistant, entry: WagoConfigEntry, async_add_entities: AddEntitiesCallback) -> None:
    coordinator = entry.runtime_data
    async_add_entities(WagoSensor(coordinator, d) for d in devices_for(coordinator, "sensor"))


class WagoSensor(WagoEntity, SensorEntity):
    _attr_state_class = SensorStateClass.MEASUREMENT

    def __init__(self, coordinator, spec) -> None:
        super().__init__(coordinator, spec)
        if spec.type == T_TEMPERATUR:
            self._attr_device_class = SensorDeviceClass.TEMPERATURE
            self._attr_native_unit_of_measurement = UnitOfTemperature.CELSIUS
            self._attr_suggested_display_precision = 1
        else:
            self._attr_native_unit_of_measurement = spec.opt("einheit") or None
            if self.pts.get("value") is not None and self.pts["value"].dtype == "REAL":
                self._attr_suggested_display_precision = 2

    @property
    def native_value(self):
        return self.scaled("value")
