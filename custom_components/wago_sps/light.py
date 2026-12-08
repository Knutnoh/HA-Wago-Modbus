"""Lights: on/off bit, optionally a brightness word 0..100 % (Eltako FB version 2: -1 / 0xFFFF = unknown).

Write order (as the Eltako block expects): brightness word first, then the bit.
"""
from __future__ import annotations

from typing import Any

from homeassistant.components.light import ATTR_BRIGHTNESS, ColorMode, LightEntity
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from . import WagoConfigEntry
from .entity import WagoEntity, devices_for


def pct_to_brightness(pct: int) -> int:
    return max(1, min(255, round(pct * 255 / 100)))


def brightness_to_pct(brightness: int) -> int:
    # never write 0 for "on with brightness": 0 % means off for the block
    return max(1, min(100, round(brightness * 100 / 255)))


async def async_setup_entry(hass: HomeAssistant, entry: WagoConfigEntry, async_add_entities: AddEntitiesCallback) -> None:
    coordinator = entry.runtime_data
    async_add_entities(WagoLight(coordinator, d) for d in devices_for(coordinator, "light"))


class WagoLight(WagoEntity, LightEntity):
    def __init__(self, coordinator, spec) -> None:
        super().__init__(coordinator, spec)
        self._dimmable = "brightness" in self.pts
        mode = ColorMode.BRIGHTNESS if self._dimmable else ColorMode.ONOFF
        self._attr_color_mode = mode
        self._attr_supported_color_modes = {mode}
        self._last_brightness: int | None = None
        self._update_brightness()

    def _update_brightness(self) -> None:
        if not self._dimmable:
            return
        pct = self.value("brightness")
        if isinstance(pct, int) and 1 <= pct <= 100:
            self._last_brightness = pct_to_brightness(pct)

    @callback
    def _handle_coordinator_update(self) -> None:
        self._update_brightness()
        super()._handle_coordinator_update()

    @property
    def is_on(self) -> bool | None:
        v = self.value("state")
        return None if v is None else bool(v)

    @property
    def brightness(self) -> int | None:
        return self._last_brightness if self._dimmable else None

    async def async_turn_on(self, **kwargs: Any) -> None:
        items = []
        if self._dimmable and ATTR_BRIGHTNESS in kwargs:
            items.append((self.pts["brightness"], brightness_to_pct(kwargs[ATTR_BRIGHTNESS])))
            self._last_brightness = kwargs[ATTR_BRIGHTNESS]
        items.append((self.pts["state"], True))
        await self.coordinator.async_write(items)

    async def async_turn_off(self, **kwargs: Any) -> None:
        await self.coordinator.async_write([(self.pts["state"], False)])
