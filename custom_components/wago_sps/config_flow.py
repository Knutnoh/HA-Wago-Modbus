"""Config flow (host, port, unit id, EXP upload), DHCP discovery and options (entity choice, re-import)."""
from __future__ import annotations

from pathlib import Path
import logging
from typing import Any
import uuid

import voluptuous as vol

from homeassistant.config_entries import ConfigEntry, ConfigFlow, ConfigFlowResult, OptionsFlow
from homeassistant.const import CONF_HOST, CONF_PORT
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers import selector
from homeassistant.helpers.device_registry import format_mac

from .const import (
    CONF_EXP_FILE,
    CONF_EXP_PATH,
    CONF_MAC,
    CONF_PROJECT_ID,
    CONF_PROJECT_NAME,
    CONF_UNIT_ID,
    DEFAULT_PORT,
    DEFAULT_SCAN_INTERVAL,
    DEFAULT_UNIT_ID,
    DOMAIN,
    OPT_DISABLED_AUTO,
    OPT_ENABLED,
    OPT_SCAN_INTERVAL,
    OPT_WORD_SWAP,
)
from .project import ProjectError, analyse_exp, async_load_project, async_save_project, specs_of
from .wago_core.discovery import (
    CAT_FLAG_BIT,
    CAT_FLAG_REAL,
    CAT_FLAG_WORD,
    CAT_INPUT,
    CAT_LIGHT,
    CAT_OUTPUT,
    DiscoveryResult,
)
from .wago_core.modbus_io import WagoConnectionError, WagoModbus

try:  # HA >= 2025.1
    from homeassistant.helpers.service_info.dhcp import DhcpServiceInfo
except ImportError:  # pragma: no cover
    from homeassistant.components.dhcp import DhcpServiceInfo

_LOGGER = logging.getLogger(__name__)

EXP_SELECTOR = selector.FileSelector(selector.FileSelectorConfig(accept=".exp,.EXP"))


async def _read_exp(hass: HomeAssistant, user_input: dict[str, Any]) -> tuple[bytes, str]:
    """Bytes and file name of the export: uploaded file, or a path below the HA config directory."""
    if file_id := user_input.get(CONF_EXP_FILE):
        from homeassistant.components.file_upload import process_uploaded_file

        def _read() -> tuple[bytes, str]:
            with process_uploaded_file(hass, file_id) as path:
                return path.read_bytes(), path.name

        return await hass.async_add_executor_job(_read)
    if rel := (user_input.get(CONF_EXP_PATH) or "").strip():
        base = Path(hass.config.config_dir).resolve()
        path = (base / rel).resolve()
        if base not in path.parents:
            raise ProjectError("Pfad muss im HA-Konfigurationsordner liegen")
        if not await hass.async_add_executor_job(path.is_file):
            raise ProjectError("Datei nicht gefunden")
        return await hass.async_add_executor_job(path.read_bytes), path.name
    raise ProjectError("keine Datei")


async def _analyse(hass: HomeAssistant, user_input: dict[str, Any]) -> tuple[DiscoveryResult, str]:
    data, name = await _read_exp(hass, user_input)
    return await hass.async_add_executor_job(analyse_exp, data), name


class WagoConfigFlow(ConfigFlow, domain=DOMAIN):
    VERSION = 1

    def __init__(self) -> None:
        self._host: str | None = None
        self._mac: str | None = None

    @staticmethod
    @callback
    def async_get_options_flow(config_entry: ConfigEntry) -> OptionsFlow:
        return WagoOptionsFlow()

    async def async_step_dhcp(self, discovery_info: DhcpServiceInfo) -> ConfigFlowResult:
        """A device with WAGO's MAC prefix 00:30:DE showed up in DHCP."""
        self._mac = format_mac(discovery_info.macaddress)
        await self.async_set_unique_id(self._mac)
        # do not rewrite the host: the entry may deliberately point to a modbus proxy
        self._abort_if_unique_id_configured()
        self._host = discovery_info.ip
        self.context["title_placeholders"] = {"host": discovery_info.ip}
        return await self.async_step_user()

    async def async_step_user(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        errors: dict[str, str] = {}
        placeholders: dict[str, str] = {"counts": ""}
        if user_input is not None:
            try:
                result, file_name = await _analyse(self.hass, user_input)
            except ProjectError as err:
                _LOGGER.info("EXP nicht verwendbar: %s", err)
                errors["base"] = "invalid_exp"
            else:
                client = WagoModbus(user_input[CONF_HOST], user_input[CONF_PORT], user_input[CONF_UNIT_ID])
                try:
                    info = await client.device_info()
                except WagoConnectionError:
                    errors["base"] = "cannot_connect"
                    info = {}
                finally:
                    await client.close()
                if not errors:
                    mac = self._mac or (format_mac(info["mac"]) if info.get("mac") else None)
                    unique = mac or f"{user_input[CONF_HOST]}:{user_input[CONF_PORT]}:{user_input[CONF_UNIT_ID]}"
                    await self.async_set_unique_id(unique, raise_on_progress=False)
                    self._abort_if_unique_id_configured()
                    project_id = uuid.uuid4().hex
                    await async_save_project(self.hass, project_id, result, file_name)
                    model = f"{info.get('series', 750)}-{info.get('item', 881)}"
                    return self.async_create_entry(
                        title=f"WAGO {model} ({user_input[CONF_HOST]})",
                        data={
                            CONF_HOST: user_input[CONF_HOST],
                            CONF_PORT: user_input[CONF_PORT],
                            CONF_UNIT_ID: user_input[CONF_UNIT_ID],
                            CONF_MAC: mac,
                            CONF_PROJECT_ID: project_id,
                            CONF_PROJECT_NAME: file_name,
                        },
                        options={OPT_ENABLED: [], OPT_DISABLED_AUTO: [], OPT_SCAN_INTERVAL: DEFAULT_SCAN_INTERVAL},
                    )
        defaults = user_input or {}
        schema = vol.Schema(
            {
                vol.Required(CONF_HOST, default=defaults.get(CONF_HOST, self._host or "")): str,
                vol.Required(CONF_PORT, default=defaults.get(CONF_PORT, DEFAULT_PORT)): vol.All(
                    vol.Coerce(int), vol.Range(min=1, max=65535)
                ),
                vol.Required(CONF_UNIT_ID, default=defaults.get(CONF_UNIT_ID, DEFAULT_UNIT_ID)): vol.All(
                    vol.Coerce(int), vol.Range(min=0, max=255)
                ),
                vol.Optional(CONF_EXP_FILE): EXP_SELECTOR,
                vol.Optional(CONF_EXP_PATH, default=defaults.get(CONF_EXP_PATH, "")): str,
            }
        )
        return self.async_show_form(step_id="user", data_schema=schema, errors=errors, description_placeholders=placeholders)


# ------------------------------------------------------------------------------------------- options

# options form field -> entity category
SELECT_FIELDS = [
    ("lichter", CAT_LIGHT),
    ("merker_bits", CAT_FLAG_BIT),
    ("merker_worte", CAT_FLAG_WORD),
    ("merker_real", CAT_FLAG_REAL),
    ("eingaenge", CAT_INPUT),
    ("ausgaenge", CAT_OUTPUT),
]


class WagoOptionsFlow(OptionsFlow):
    def __init__(self) -> None:
        self._reimport: dict[str, Any] | None = None

    async def async_step_init(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        return self.async_show_menu(step_id="init", menu_options=["entitaeten", "neu_einlesen", "einstellungen"])

    async def async_step_entitaeten(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        project = await async_load_project(self.hass, self.config_entry.data[CONF_PROJECT_ID])
        if project is None:
            return self.async_abort(reason="no_project")
        specs = sorted(specs_of(project), key=lambda s: (not s.used, s.name.lower()))
        opts = dict(self.config_entry.options)
        enabled = set(opts.get(OPT_ENABLED, []))
        disabled = set(opts.get(OPT_DISABLED_AUTO, []))
        if user_input is not None:
            chosen = {k for f, _cat in SELECT_FIELDS for k in user_input.get(f, [])}
            autos = {s.key for s in specs if s.auto}
            opts[OPT_ENABLED] = sorted(chosen - autos)
            opts[OPT_DISABLED_AUTO] = sorted(autos - chosen)
            return self.async_create_entry(data=opts)
        fields: dict[Any, Any] = {}
        for f, cat in SELECT_FIELDS:
            group = [s for s in specs if s.category == cat]
            if not group:
                continue
            current = [s.key for s in group if (s.auto and s.key not in disabled) or s.key in enabled]
            fields[vol.Optional(f, default=current)] = selector.SelectSelector(
                selector.SelectSelectorConfig(
                    options=[selector.SelectOptionDict(value=s.key, label=s.label()) for s in group],
                    multiple=True,
                    mode=selector.SelectSelectorMode.DROPDOWN,
                )
            )
        return self.async_show_form(step_id="entitaeten", data_schema=vol.Schema(fields))

    async def async_step_neu_einlesen(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        errors: dict[str, str] = {}
        if user_input is not None:
            try:
                result, file_name = await _analyse(self.hass, user_input)
            except ProjectError:
                errors["base"] = "invalid_exp"
            else:
                pid = self.config_entry.data[CONF_PROJECT_ID]
                previous = await async_load_project(self.hass, pid)
                diff = await async_save_project(self.hass, pid, result, file_name, previous)
                self.hass.config_entries.async_update_entry(
                    self.config_entry, data={**self.config_entry.data, CONF_PROJECT_NAME: file_name}
                )
                self._reimport = diff
                return await self.async_step_neu_eingelesen()
        schema = vol.Schema(
            {vol.Optional(CONF_EXP_FILE): EXP_SELECTOR, vol.Optional(CONF_EXP_PATH, default=""): str}
        )
        return self.async_show_form(step_id="neu_einlesen", data_schema=schema, errors=errors)

    async def async_step_neu_eingelesen(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        diff = self._reimport or {"added": [], "removed": []}
        if user_input is not None:
            # new automatic entities appear by themselves; saving the options reloads the entry
            return self.async_create_entry(data=dict(self.config_entry.options))
        return self.async_show_form(
            step_id="neu_eingelesen",
            data_schema=vol.Schema({}),
            description_placeholders={
                "added": str(len(diff["added"])),
                "removed": str(len(diff["removed"])),
                "removed_list": ", ".join(diff["removed"][:15]) or "–",
            },
        )

    async def async_step_einstellungen(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        entry = self.config_entry
        if user_input is not None:
            self.hass.config_entries.async_update_entry(
                entry,
                data={
                    **entry.data,
                    CONF_HOST: user_input[CONF_HOST],
                    CONF_PORT: user_input[CONF_PORT],
                    CONF_UNIT_ID: user_input[CONF_UNIT_ID],
                },
            )
            return self.async_create_entry(
                data={
                    **entry.options,
                    OPT_SCAN_INTERVAL: user_input[OPT_SCAN_INTERVAL],
                    OPT_WORD_SWAP: user_input[OPT_WORD_SWAP],
                }
            )
        schema = vol.Schema(
            {
                vol.Required(CONF_HOST, default=entry.data[CONF_HOST]): str,
                vol.Required(CONF_PORT, default=entry.data[CONF_PORT]): vol.All(vol.Coerce(int), vol.Range(min=1, max=65535)),
                vol.Required(CONF_UNIT_ID, default=entry.data.get(CONF_UNIT_ID, DEFAULT_UNIT_ID)): vol.All(
                    vol.Coerce(int), vol.Range(min=0, max=255)
                ),
                vol.Required(
                    OPT_SCAN_INTERVAL, default=entry.options.get(OPT_SCAN_INTERVAL, DEFAULT_SCAN_INTERVAL)
                ): vol.All(vol.Coerce(int), vol.Range(min=1, max=3600)),
                vol.Required(OPT_WORD_SWAP, default=entry.options.get(OPT_WORD_SWAP, False)): bool,
            }
        )
        return self.async_show_form(step_id="einstellungen", data_schema=schema)
