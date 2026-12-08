"""Blinds / roller shutters driven by flag bits of the PLC program.

Mode "impuls": open/close/stop give a short pulse on the up/down/stop bit (blind blocks that react on edges;
without a stop bit, stop pulses the direction that was started last – most blind blocks stop on a second
press). Mode "dauer": the up/down bit stays set while moving, stop resets both.
Optional position word 0..100 % (100 = open; "position_invertieren" when the PLC counts 100 = closed).
"""
from __future__ import annotations

from typing import Any

from homeassistant.components.cover import ATTR_POSITION, CoverDeviceClass, CoverEntity, CoverEntityFeature
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from . import WagoConfigEntry
from .entity import WagoEntity, devices_for


async def async_setup_entry(hass: HomeAssistant, entry: WagoConfigEntry, async_add_entities: AddEntitiesCallback) -> None:
    coordinator = entry.runtime_data
    async_add_entities(WagoCover(coordinator, d) for d in devices_for(coordinator, "cover"))


class WagoCover(WagoEntity, CoverEntity):
    _attr_device_class = CoverDeviceClass.SHUTTER

    def __init__(self, coordinator, spec) -> None:
        super().__init__(coordinator, spec)
        f = CoverEntityFeature.OPEN | CoverEntityFeature.CLOSE | CoverEntityFeature.STOP
        if "position" in self.pts:
            f |= CoverEntityFeature.SET_POSITION
        self._attr_supported_features = f
        self._pulse = spec.opt("modus") != "dauer"
        self._last_dir: str | None = None
        self._attr_assumed_state = "position" not in self.pts and "position_ist" not in self.pts

    def _pos(self) -> int | None:
        role = "position_ist" if "position_ist" in self.pts else "position" if "position" in self.pts else None
        if role is None:
            return None
        v = self.value(role)
        if v is None or not 0 <= v <= 100:
            return None
        return 100 - int(v) if self.spec.opt("position_invertieren") else int(v)

    @property
    def current_cover_position(self) -> int | None:
        return self._pos()

    @property
    def is_closed(self) -> bool | None:
        pos = self._pos()
        return None if pos is None else pos == 0

    @property
    def is_opening(self) -> bool | None:
        return None if self._pulse else bool(self.value("up"))

    @property
    def is_closing(self) -> bool | None:
        return None if self._pulse else bool(self.value("down"))

    async def _move(self, role: str) -> None:
        other = "down" if role == "up" else "up"
        self._last_dir = role
        if self._pulse:
            await self.coordinator.async_pulse(self.pts[role], self.spec.opt("impuls_ms"))
        else:
            await self.coordinator.async_write([(self.pts[other], False), (self.pts[role], True)])

    async def async_open_cover(self, **kwargs: Any) -> None:
        await self._move("up")

    async def async_close_cover(self, **kwargs: Any) -> None:
        await self._move("down")

    async def async_stop_cover(self, **kwargs: Any) -> None:
        ms = self.spec.opt("impuls_ms")
        if not self._pulse:
            await self.coordinator.async_write([(self.pts["up"], False), (self.pts["down"], False)])
            if "stop" in self.pts:
                await self.coordinator.async_pulse(self.pts["stop"], ms)
        elif "stop" in self.pts:
            await self.coordinator.async_pulse(self.pts["stop"], ms)
        elif self._last_dir:
            await self.coordinator.async_pulse(self.pts[self._last_dir], ms)

    async def async_set_cover_position(self, **kwargs: Any) -> None:
        pos = int(kwargs[ATTR_POSITION])
        raw = 100 - pos if self.spec.opt("position_invertieren") else pos
        await self.coordinator.async_write([(self.pts["position"], raw)])
