"""Door openers / push buttons: pressing sets the bit for a short impulse."""
from __future__ import annotations

from homeassistant.components.button import ButtonEntity
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from . import WagoConfigEntry
from .entity import WagoEntity, devices_for


async def async_setup_entry(hass: HomeAssistant, entry: WagoConfigEntry, async_add_entities: AddEntitiesCallback) -> None:
    coordinator = entry.runtime_data
    async_add_entities(WagoButton(coordinator, d) for d in devices_for(coordinator, "button"))


class WagoButton(WagoEntity, ButtonEntity):
    async def async_press(self) -> None:
        await self.coordinator.async_pulse(self.pts["state"], self.spec.opt("impuls_ms"))
