"""Base entity: one device created in the UI (DeviceSpec), values from the coordinator."""
from __future__ import annotations

from typing import Any

from homeassistant.config_entries import ConfigEntry
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .const import DOMAIN
from .coordinator import WagoCoordinator
from .wago_core.addressing import COILS, ModbusPoint
from .wago_core.devices import DEVICE_TYPES, DeviceSpec

# HA >= 2026.8 links child devices by registry id (``via_device_id``); older versions by identifier tuple
_VIA_BY_ID = "via_device_id" in DeviceInfo.__annotations__


def hub_identifier(entry: ConfigEntry) -> str:
    return entry.unique_id or entry.entry_id


def device_identifier(entry: ConfigEntry, spec: DeviceSpec) -> str:
    return f"{hub_identifier(entry)}_{spec.id}"


def devices_for(coordinator: WagoCoordinator, platform: str) -> list[DeviceSpec]:
    return [d for d in coordinator.devices if d.type in DEVICE_TYPES and DEVICE_TYPES[d.type].platform == platform]


class WagoEntity(CoordinatorEntity[WagoCoordinator]):
    """The main (and only) entity of a device; it carries the device's name."""

    _attr_has_entity_name = True
    _attr_name = None

    def __init__(self, coordinator: WagoCoordinator, spec: DeviceSpec) -> None:
        super().__init__(coordinator)
        entry = coordinator.config_entry
        self.spec = spec
        self.pts: dict[str, ModbusPoint] = spec.points()
        self._attr_unique_id = device_identifier(entry, spec)
        info = DeviceInfo(
            identifiers={(DOMAIN, device_identifier(entry, spec))},
            name=spec.name,
            manufacturer="WAGO SPS",
            model=DEVICE_TYPES[spec.type].label,
        )
        if spec.area_name and not spec.area_id:
            info["suggested_area"] = spec.area_name
        if _VIA_BY_ID:
            if coordinator.hub_device_id:
                info["via_device_id"] = coordinator.hub_device_id
        else:
            info["via_device"] = (DOMAIN, hub_identifier(entry))
        self._attr_device_info = info

    def value(self, role: str) -> Any:
        p = self.pts.get(role)
        if p is None or not self.coordinator.data:
            return None
        return self.coordinator.data.get(p.key)

    def scaled(self, role: str) -> float | None:
        v = self.value(role)
        if v is None:
            return None
        out = v * float(self.spec.opt("faktor") or 1.0)
        return round(out, 6)

    def raw_for(self, role: str, value: float) -> int | float:
        raw = value / float(self.spec.opt("faktor") or 1.0)
        return raw if self.pts[role].dtype == "REAL" else int(round(raw))

    def bit(self, role: str) -> bool | None:
        v = self.value(role)
        if v is None:
            return None
        return (not v) if self.spec.opt("invertieren") else bool(v)

    @property
    def available(self) -> bool:
        if not super().available or self.coordinator.data is None:
            return False
        return all(p.key in self.coordinator.data for p in self.pts.values())

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        return {
            "datenpunkte": {r: ref.split(":")[0] for r, ref in self.spec.roles.items() if ref},
            "modbus": {r: f"{'Coil' if p.table == COILS else 'Register'} {p.address}" for r, p in self.pts.items()},
        }
