"""Data point catalogue of one PLC (scan + optional CODESYS export), kept in .storage/wago_sps.<id>.

Stored: {"file_name", "imported", "scanned", "layout", "scan": [points], "named": [points],
"suggestions": [devices], "warnings"}. The devices themselves live in the config entry options.
"""
from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

from homeassistant.core import HomeAssistant
from homeassistant.helpers.storage import Store

from .const import DOMAIN, STORE_VERSION
from .wago_core.catalog import CatalogPoint, merge, project_points
from .wago_core.devices import DeviceSpec, suggest
from .wago_core.discovery import discover
from .wago_core.exp_parser import decode_bytes, parse_exp


class ProjectError(Exception):
    """The file is not a usable CODESYS export."""


def analyse_exp(data: bytes) -> tuple[list[CatalogPoint], list[DeviceSpec], list[str]]:
    """(named points, suggested devices, warnings) of an export (runs in the executor)."""
    text = decode_bytes(data)
    if "VAR_GLOBAL" not in text.upper() and "_CFC_BODY" not in text:
        raise ProjectError("keine CODESYS-Exportdatei")
    project = parse_exp(text)
    named = project_points(project)
    if not named:
        raise ProjectError("keine adressierten Variablen gefunden")
    result = discover(project)
    return named, suggest(result, named), result.warnings


def _store(hass: HomeAssistant, project_id: str) -> Store:
    return Store(hass, STORE_VERSION, f"{DOMAIN}.{project_id}")


async def async_load(hass: HomeAssistant, project_id: str) -> dict[str, Any]:
    return await _store(hass, project_id).async_load() or {}


async def async_update(hass: HomeAssistant, project_id: str, **changes: Any) -> dict[str, Any]:
    data = await async_load(hass, project_id)
    data.update(changes)
    await _store(hass, project_id).async_save(data)
    return data


async def async_save_scan(hass: HomeAssistant, project_id: str, layout, points: list[CatalogPoint]) -> dict[str, Any]:
    return await async_update(
        hass, project_id, layout=layout.to_dict(), scan=[p.to_dict() for p in points],
        scanned=datetime.now(UTC).isoformat(),
    )


async def async_save_export(
    hass: HomeAssistant, project_id: str, file_name: str, named: list[CatalogPoint], suggestions: list[DeviceSpec],
    warnings: list[str],
) -> dict[str, Any]:
    return await async_update(
        hass, project_id, file_name=file_name, imported=datetime.now(UTC).isoformat(),
        named=[p.to_dict() for p in named], suggestions=[s.to_dict() for s in suggestions], warnings=warnings,
    )


async def async_remove(hass: HomeAssistant, project_id: str) -> None:
    await _store(hass, project_id).async_remove()


def catalog(data: dict[str, Any]) -> list[CatalogPoint]:
    scanned = [CatalogPoint.from_dict(d) for d in data.get("scan", [])]
    named = [CatalogPoint.from_dict(d) for d in data.get("named", [])]
    return merge(scanned, named)


def suggestions(data: dict[str, Any]) -> list[DeviceSpec]:
    return [DeviceSpec.from_dict(d) for d in data.get("suggestions", [])]
