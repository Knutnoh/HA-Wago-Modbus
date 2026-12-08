"""Motion detectors, window/door contacts and plain on/off states (read only)."""
from __future__ import annotations

from homeassistant.components.binary_sensor import BinarySensorDeviceClass, BinarySensorEntity
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from . import WagoConfigEntry
from .entity import WagoEntity, devices_for
from .wago_core.devices import T_BWM, T_KONTAKT


async def async_setup_entry(hass: HomeAssistant, entry: WagoConfigEntry, async_add_entities: AddEntitiesCallback) -> None:
    coordinator = entry.runtime_data
    async_add_entities(WagoBinarySensor(coordinator, d) for d in devices_for(coordinator, "binary_sensor"))


class WagoBinarySensor(WagoEntity, BinarySensorEntity):
    def __init__(self, coordinator, spec) -> None:
        super().__init__(coordinator, spec)
        if spec.type == T_BWM:
            self._attr_device_class = BinarySensorDeviceClass.MOTION
        elif spec.type == T_KONTAKT:
            try:
                self._attr_device_class = BinarySensorDeviceClass(spec.opt("geraeteklasse"))
            except ValueError:
                self._attr_device_class = BinarySensorDeviceClass.OPENING

    @property
    def is_on(self) -> bool | None:
        return self.bit("state")
