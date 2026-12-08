"""Heating / room controller: set point word (+ optional actual temperature, enable bit, valve state)."""
from __future__ import annotations

from typing import Any

from homeassistant.components.climate import ClimateEntity, ClimateEntityFeature, HVACAction, HVACMode
from homeassistant.const import ATTR_TEMPERATURE, UnitOfTemperature
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from . import WagoConfigEntry
from .entity import WagoEntity, devices_for


async def async_setup_entry(hass: HomeAssistant, entry: WagoConfigEntry, async_add_entities: AddEntitiesCallback) -> None:
    coordinator = entry.runtime_data
    async_add_entities(WagoClimate(coordinator, d) for d in devices_for(coordinator, "climate"))


class WagoClimate(WagoEntity, ClimateEntity):
    _attr_temperature_unit = UnitOfTemperature.CELSIUS
    _attr_target_temperature_step = 0.5
    _enable_turn_on_off_backwards_compatibility = False

    def __init__(self, coordinator, spec) -> None:
        super().__init__(coordinator, spec)
        self._has_enable = "enable" in self.pts
        self._attr_hvac_modes = [HVACMode.HEAT, HVACMode.OFF] if self._has_enable else [HVACMode.HEAT]
        features = ClimateEntityFeature.TARGET_TEMPERATURE
        if self._has_enable:
            features |= ClimateEntityFeature.TURN_ON | ClimateEntityFeature.TURN_OFF
        self._attr_supported_features = features
        self._attr_min_temp = float(spec.opt("minimum")) if spec.opt("minimum") is not None else 5.0
        self._attr_max_temp = float(spec.opt("maximum")) if spec.opt("maximum") is not None else 30.0

    @property
    def current_temperature(self) -> float | None:
        return self.scaled("current") if "current" in self.pts else None

    @property
    def target_temperature(self) -> float | None:
        return self.scaled("setpoint")

    @property
    def hvac_mode(self) -> HVACMode | None:
        if not self._has_enable:
            return HVACMode.HEAT
        v = self.value("enable")
        return None if v is None else HVACMode.HEAT if v else HVACMode.OFF

    @property
    def hvac_action(self) -> HVACAction | None:
        if self.hvac_mode == HVACMode.OFF:
            return HVACAction.OFF
        if "valve" not in self.pts:
            return None
        v = self.value("valve")
        return None if v is None else HVACAction.HEATING if v else HVACAction.IDLE

    async def async_set_temperature(self, **kwargs: Any) -> None:
        if (t := kwargs.get(ATTR_TEMPERATURE)) is not None:
            await self.coordinator.async_write([(self.pts["setpoint"], self.raw_for("setpoint", float(t)))])

    async def async_set_hvac_mode(self, hvac_mode: HVACMode) -> None:
        if self._has_enable:
            await self.coordinator.async_write([(self.pts["enable"], hvac_mode != HVACMode.OFF)])

    async def async_turn_on(self) -> None:
        await self.async_set_hvac_mode(HVACMode.HEAT)

    async def async_turn_off(self) -> None:
        await self.async_set_hvac_mode(HVACMode.OFF)
