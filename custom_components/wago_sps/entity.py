"""Base entity: one EntitySpec from the project, values from the coordinator."""
from __future__ import annotations

from typing import Any

from homeassistant.config_entries import ConfigEntry
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.const import EntityCategory
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .const import DOMAIN, MANUFACTURER
from .coordinator import WagoCoordinator
from .wago_core.addressing import COILS
from .wago_core.discovery import CAT_INPUT, CAT_OUTPUT, EntitySpec


# HA >= 2026.8 links child devices by registry id (``via_device_id``); older versions by identifier tuple
_VIA_BY_ID = "via_device_id" in DeviceInfo.__annotations__
# HA >= 2026 builds entity IDs and names from area + device + entity. The room is the device's area, so the
# device is just called "Licht" (-> light.esszimmer_licht, "Esszimmer Licht"); older HA: device = room name.
_AREA_IN_NAMES = hasattr(er, "EntityNamePart")


def hub_identifier(entry: ConfigEntry) -> str:
    return entry.unique_id or entry.entry_id


def specs_for(coordinator: WagoCoordinator, platform: str) -> list[EntitySpec]:
    return [s for s in coordinator.specs if s.platform == platform]


class WagoEntity(CoordinatorEntity[WagoCoordinator]):
    _attr_has_entity_name = True

    def __init__(self, coordinator: WagoCoordinator, spec: EntitySpec) -> None:
        super().__init__(coordinator)
        entry = coordinator.config_entry
        hub = hub_identifier(entry)
        self.spec = spec
        self._attr_unique_id = f"{hub}_{spec.key}"
        if spec.room:
            # lights get a device per room, so HA can put it into the matching area
            info = DeviceInfo(
                identifiers={(DOMAIN, f"{hub}_{spec.key}")},
                name="Licht" if _AREA_IN_NAMES else spec.name,
                manufacturer="Eltako",
                model=f"EUD12NPN-UC über {spec.pou or 'SPS'}",
                suggested_area=spec.room,
            )
            if _VIA_BY_ID:
                if coordinator.hub_device_id:
                    info["via_device_id"] = coordinator.hub_device_id
            else:
                info["via_device"] = (DOMAIN, hub)
            self._attr_device_info = info
            self._attr_name = None
        else:
            self._attr_device_info = DeviceInfo(identifiers={(DOMAIN, hub)}, manufacturer=MANUFACTURER)
            self._attr_name = spec.name
        if spec.category in (CAT_INPUT, CAT_OUTPUT):
            self._attr_entity_category = EntityCategory.DIAGNOSTIC

    def value(self, role: str = "value") -> Any:
        p = self.spec.points.get(role)
        if p is None or not self.coordinator.data:
            return None
        return self.coordinator.data.get(p.key)

    @property
    def available(self) -> bool:
        if not super().available or not self.coordinator.data:
            return False
        return all(p.key in self.coordinator.data for p in self.spec.points.values())

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        attrs: dict[str, Any] = {
            "variablen": self.spec.variables,
            "iec_adressen": self.spec.iec,
            "modbus": [f"{'Coil' if p.table == COILS else 'Register'} {p.address}" for p in self.spec.points.values()],
        }
        if self.spec.floor:
            attrs["etage"] = self.spec.floor
        if self.spec.comment:
            attrs["kommentar"] = self.spec.comment
        return attrs
