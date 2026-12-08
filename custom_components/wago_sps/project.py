"""Project storage: the entity list discovered from the CODESYS export, kept in .storage/wago_sps.<id>."""
from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

from homeassistant.core import HomeAssistant
from homeassistant.helpers.storage import Store

from .const import DOMAIN, OPT_DISABLED_AUTO, OPT_ENABLED, STORE_VERSION
from .wago_core.discovery import DiscoveryResult, EntitySpec, diff_keys, discover
from .wago_core.exp_parser import decode_bytes, parse_exp


class ProjectError(Exception):
    """The file is not a usable CODESYS export."""


def analyse_exp(data: bytes) -> DiscoveryResult:
    """Parse an export and return the discovered entities (runs in the executor)."""
    text = decode_bytes(data)
    if "VAR_GLOBAL" not in text.upper() and "_CFC_BODY" not in text:
        raise ProjectError("keine CODESYS-Exportdatei")
    result = discover(parse_exp(text))
    if not result.entities:
        raise ProjectError("keine adressierten Variablen gefunden")
    return result


def _store(hass: HomeAssistant, project_id: str) -> Store:
    return Store(hass, STORE_VERSION, f"{DOMAIN}.{project_id}")


async def async_save_project(
    hass: HomeAssistant, project_id: str, result: DiscoveryResult, file_name: str, previous: dict | None = None
) -> dict[str, Any]:
    """Store a (re-)import. Returns {"added": [...], "removed": [...]} relative to ``previous``."""
    keys = [e.key for e in result.entities]
    added: list[str] = []
    removed: list[str] = list(previous.get("removed", [])) if previous else []
    if previous:
        added, newly_removed = diff_keys([e["key"] for e in previous["entities"]], keys)
        removed = sorted((set(removed) | set(newly_removed)) - set(keys))
    data = {
        "file_name": file_name,
        "imported": datetime.now(UTC).isoformat(),
        "entities": [e.to_dict() for e in result.entities],
        "warnings": result.warnings,
        "removed": removed,
    }
    await _store(hass, project_id).async_save(data)
    return {"added": added, "removed": removed, "data": data}


async def async_load_project(hass: HomeAssistant, project_id: str) -> dict[str, Any] | None:
    return await _store(hass, project_id).async_load()


async def async_remove_project(hass: HomeAssistant, project_id: str) -> None:
    await _store(hass, project_id).async_remove()


def specs_of(project: dict[str, Any]) -> list[EntitySpec]:
    return [EntitySpec.from_dict(d) for d in project["entities"]]


def active_specs(project: dict[str, Any], options: dict[str, Any]) -> list[EntitySpec]:
    """Entities to create: automatic ones (unless switched off) plus the ones the user enabled."""
    enabled = set(options.get(OPT_ENABLED, []))
    disabled = set(options.get(OPT_DISABLED_AUTO, []))
    return [s for s in specs_of(project) if (s.auto and s.key not in disabled) or s.key in enabled]
