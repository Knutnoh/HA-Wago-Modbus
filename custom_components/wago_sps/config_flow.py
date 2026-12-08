"""Config flow (connection, PLC scan, optional EXP), DHCP discovery and options (create/edit devices, …)."""
from __future__ import annotations

from pathlib import Path
import logging
from typing import Any
import uuid

import voluptuous as vol

from homeassistant.config_entries import ConfigEntry, ConfigFlow, ConfigFlowResult, OptionsFlow
from homeassistant.const import CONF_HOST, CONF_NAME, CONF_PORT
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers import device_registry as dr, selector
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
    OPT_DEVICES,
    OPT_MARKER_BIT_WORDS,
    OPT_MARKER_WORDS,
    OPT_SCAN_INTERVAL,
    OPT_WORD_SWAP,
)
from .project import (
    ProjectError,
    analyse_exp,
    async_load,
    async_save_export,
    async_save_scan,
    catalog,
    suggestions,
)
from .wago_core.catalog import DEFAULT_MARKER_BIT_WORDS, DEFAULT_MARKER_WORDS, IoLayout, scan
from .wago_core.devices import DEFAULT_OPTIONS, DEVICE_TYPES, DeviceSpec, point_options, validate
from .wago_core.modbus_io import WagoConnectionError, WagoModbus

try:  # HA >= 2025.1
    from homeassistant.helpers.service_info.dhcp import DhcpServiceInfo
except ImportError:  # pragma: no cover
    from homeassistant.components.dhcp import DhcpServiceInfo

_LOGGER = logging.getLogger(__name__)

EXP_SELECTOR = selector.FileSelector(selector.FileSelectorConfig(accept=".exp,.EXP"))
CONF_TYPE = "typ"
CONF_AREA = "bereich"
CONF_DEVICE = "geraet"
CONF_DELETE = "loeschen"
CONF_SUGGESTIONS = "vorschlaege"


async def _read_exp(hass: HomeAssistant, user_input: dict[str, Any]) -> tuple[bytes, str] | None:
    """Bytes and file name of the export (upload or path below the config folder); None if none given."""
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
    return None


async def _analyse(hass: HomeAssistant, user_input: dict[str, Any]):
    """(file name, named points, suggestions, warnings) or None when no file was given."""
    got = await _read_exp(hass, user_input)
    if got is None:
        return None
    data, name = got
    named, sugg, warnings = await hass.async_add_executor_job(analyse_exp, data)
    return name, named, sugg, warnings


def _suggestion_selector(items: list[DeviceSpec]) -> selector.SelectSelector:
    return selector.SelectSelector(
        selector.SelectSelectorConfig(
            options=[selector.SelectOptionDict(value=s.id, label=_suggestion_label(s)) for s in items],
            multiple=True,
            mode=selector.SelectSelectorMode.LIST,
        )
    )


def _suggestion_label(s: DeviceSpec) -> str:
    where = f" · {s.area_name}" if s.area_name else ""
    return f"{s.summary()}{where}"


class WagoConfigFlow(ConfigFlow, domain=DOMAIN):
    VERSION = 2

    def __init__(self) -> None:
        self._host: str | None = None
        self._mac: str | None = None
        self._pending: dict[str, Any] | None = None
        self._suggestions: list[DeviceSpec] = []

    @staticmethod
    @callback
    def async_get_options_flow(config_entry: ConfigEntry) -> OptionsFlow:
        return WagoOptionsFlow()

    async def async_step_dhcp(self, discovery_info: DhcpServiceInfo) -> ConfigFlowResult:
        """A device with WAGO's MAC prefix 00:30:DE showed up in DHCP."""
        self._mac = format_mac(discovery_info.macaddress)
        await self.async_set_unique_id(self._mac)
        # do not rewrite the host: the entry may deliberately point to the modbus proxy
        self._abort_if_unique_id_configured()
        self._host = discovery_info.ip
        self.context["title_placeholders"] = {"host": discovery_info.ip}
        return await self.async_step_user()

    async def async_step_user(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        errors: dict[str, str] = {}
        if user_input is not None:
            export = None
            try:
                export = await _analyse(self.hass, user_input)
            except ProjectError as err:
                _LOGGER.info("EXP nicht verwendbar: %s", err)
                errors["base"] = "invalid_exp"
            if not errors:
                client = WagoModbus(user_input[CONF_HOST], user_input[CONF_PORT], user_input[CONF_UNIT_ID])
                try:
                    info = await client.device_info()
                    layout, points = await scan(client)
                except WagoConnectionError:
                    errors["base"] = "cannot_connect"
                finally:
                    await client.close()
            if not errors:
                mac = self._mac or (format_mac(info["mac"]) if info.get("mac") else None)
                unique = mac or f"{user_input[CONF_HOST]}:{user_input[CONF_PORT]}:{user_input[CONF_UNIT_ID]}"
                await self.async_set_unique_id(unique, raise_on_progress=False)
                self._abort_if_unique_id_configured()
                project_id = uuid.uuid4().hex
                await async_save_scan(self.hass, project_id, layout, points)
                file_name = None
                if export:
                    file_name, named, self._suggestions, warnings = export
                    await async_save_export(self.hass, project_id, file_name, named, self._suggestions, warnings)
                model = f"{info.get('series', 750)}-{info.get('item', 881)}"
                self._pending = {
                    "title": f"WAGO {model} ({user_input[CONF_HOST]})",
                    "data": {
                        CONF_HOST: user_input[CONF_HOST],
                        CONF_PORT: user_input[CONF_PORT],
                        CONF_UNIT_ID: user_input[CONF_UNIT_ID],
                        CONF_MAC: mac,
                        CONF_PROJECT_ID: project_id,
                        CONF_PROJECT_NAME: file_name,
                    },
                    "layout": layout,
                }
                return await self.async_step_vorschlaege()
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
        return self.async_show_form(step_id="user", data_schema=schema, errors=errors)

    async def async_step_vorschlaege(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """Scan result, and the devices suggested from the export (all preselected)."""
        assert self._pending is not None
        if user_input is not None:
            chosen = set(user_input.get(CONF_SUGGESTIONS, []))
            devices = [s.to_dict() for s in self._suggestions if s.id in chosen]
            return self.async_create_entry(
                title=self._pending["title"],
                data=self._pending["data"],
                options={
                    OPT_DEVICES: devices,
                    OPT_SCAN_INTERVAL: DEFAULT_SCAN_INTERVAL,
                    OPT_WORD_SWAP: False,
                    OPT_MARKER_WORDS: DEFAULT_MARKER_WORDS,
                    OPT_MARKER_BIT_WORDS: DEFAULT_MARKER_BIT_WORDS,
                },
            )
        layout: IoLayout = self._pending["layout"]
        fields: dict[Any, Any] = {}
        if self._suggestions:
            # wired function blocks are certain, name matches are only offered
            preselect = [s.id for s in self._suggestions if s.id.startswith("light:")]
            fields[vol.Optional(CONF_SUGGESTIONS, default=preselect)] = _suggestion_selector(
                self._suggestions
            )
        return self.async_show_form(
            step_id="vorschlaege",
            data_schema=vol.Schema(fields),
            description_placeholders={"io": layout.describe(), "count": str(len(self._suggestions))},
        )


# ------------------------------------------------------------------------------------------- options


def _role_field_selector(points, kind: str, write: bool) -> selector.SelectSelector:
    opts = point_options(points, kind, write)
    return selector.SelectSelector(
        selector.SelectSelectorConfig(
            options=[selector.SelectOptionDict(value=p.ref, label=p.label()) for p in opts],
            custom_value=True,
            mode=selector.SelectSelectorMode.DROPDOWN,
        )
    )


def _option_field(key: str, current: Any) -> tuple[Any, Any]:
    default = DEFAULT_OPTIONS.get(key) if current is None else current
    if key in ("invertieren", "position_invertieren"):
        return vol.Optional(key, default=bool(default)), selector.BooleanSelector()
    if key == "geraeteklasse":
        return vol.Optional(key, default=default), selector.SelectSelector(
            selector.SelectSelectorConfig(
                options=["window", "door", "garage_door", "opening"], translation_key="geraeteklasse"
            )
        )
    if key == "modus":
        return vol.Optional(key, default=default), selector.SelectSelector(
            selector.SelectSelectorConfig(options=["impuls", "dauer"], translation_key="modus")
        )
    if key == "impuls_ms":
        return vol.Optional(key, default=int(default)), selector.NumberSelector(
            selector.NumberSelectorConfig(min=50, max=10000, step=50, unit_of_measurement="ms",
                                          mode=selector.NumberSelectorMode.BOX)
        )
    if key == "faktor":
        return vol.Optional(key, default=float(default)), selector.NumberSelector(
            selector.NumberSelectorConfig(step="any", mode=selector.NumberSelectorMode.BOX)
        )
    if key == "einheit":
        return vol.Optional(key, default=default or ""), selector.TextSelector()
    # minimum / maximum: optional numbers
    marker = vol.Optional(key, description={"suggested_value": default}) if default is not None else vol.Optional(key)
    return marker, selector.NumberSelector(selector.NumberSelectorConfig(step="any", mode=selector.NumberSelectorMode.BOX))


class WagoOptionsFlow(OptionsFlow):
    def __init__(self) -> None:
        self._draft: dict[str, Any] = {}
        self._editing: DeviceSpec | None = None
        self._new_suggestions: list[DeviceSpec] = []
        self._info: dict[str, str] = {}

    # ------------------------------------------------------------------ helpers
    def _devices(self) -> list[DeviceSpec]:
        return [DeviceSpec.from_dict(d) for d in self.config_entry.options.get(OPT_DEVICES, [])]

    def _save_devices(self, devices: list[DeviceSpec]) -> ConfigFlowResult:
        return self.async_create_entry(data={**self.config_entry.options, OPT_DEVICES: [d.to_dict() for d in devices]})

    async def _catalog(self):
        return catalog(await async_load(self.hass, self.config_entry.data[CONF_PROJECT_ID]))

    # ------------------------------------------------------------------ menu
    async def async_step_init(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        menu = ["geraet_neu"]
        if self._devices():
            menu.append("geraet_bearbeiten")
        menu += ["vorschlaege", "projekt", "scannen", "einstellungen"]
        return self.async_show_menu(step_id="init", menu_options=menu)

    # ------------------------------------------------------------------ create / edit
    async def async_step_geraet_neu(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        spec = self._editing
        if user_input is not None:
            self._draft = {
                "type": user_input[CONF_TYPE],
                "name": user_input[CONF_NAME].strip(),
                "area_id": user_input.get(CONF_AREA) or None,
            }
            return await self.async_step_geraet_datenpunkte()
        schema = vol.Schema(
            {
                vol.Required(CONF_TYPE, default=spec.type if spec else "licht"): selector.SelectSelector(
                    selector.SelectSelectorConfig(
                        options=[selector.SelectOptionDict(value=k, label=t.label) for k, t in DEVICE_TYPES.items()],
                        mode=selector.SelectSelectorMode.DROPDOWN,
                    )
                ),
                vol.Required(CONF_NAME, default=spec.name if spec else ""): str,
                (vol.Optional(CONF_AREA, description={"suggested_value": spec.area_id}) if spec and spec.area_id
                 else vol.Optional(CONF_AREA)): selector.AreaSelector(),
            }
        )
        return self.async_show_form(step_id="geraet_neu", data_schema=schema)

    async def async_step_geraet_datenpunkte(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        dtype = DEVICE_TYPES[self._draft["type"]]
        spec = self._editing if self._editing and self._editing.type == dtype.key else None
        errors: dict[str, str] = {}
        if user_input is not None:
            roles, errors = validate(dtype, {r.key: user_input.get(r.key, "") for r in dtype.roles})
            if not errors:
                options = {k: user_input.get(k) for k in dtype.options}
                devices = self._devices()
                new = DeviceSpec(
                    id=self._editing.id if self._editing else f"{dtype.key}:{uuid.uuid4().hex[:8]}",
                    type=dtype.key,
                    name=self._draft["name"],
                    roles=roles,
                    area_id=self._draft["area_id"],
                    area_name=self._editing.area_name if self._editing else None,
                    options=options,
                )
                if self._editing:
                    devices = [new if d.id == new.id else d for d in devices]
                    self._apply_area(new)
                else:
                    devices.append(new)
                return self._save_devices(devices)
        points = await self._catalog()
        fields: dict[Any, Any] = {}
        current = dict(spec.roles) if spec else {}
        if user_input:
            current.update({k: v for k, v in user_input.items() if isinstance(v, str)})
        for r in dtype.roles:
            cur = current.get(r.key)
            marker = vol.Required if r.required else vol.Optional
            key = marker(r.key, description={"suggested_value": cur}) if cur else marker(r.key)
            fields[key] = _role_field_selector(points, r.kind, r.write)
        for k in dtype.options:
            marker, sel = _option_field(k, (spec.options.get(k) if spec else None))
            fields[marker] = sel
        return self.async_show_form(
            step_id="geraet_datenpunkte",
            data_schema=vol.Schema(fields),
            errors=errors,
            description_placeholders={"typ": dtype.label, "name": self._draft["name"]},
        )

    def _apply_area(self, spec: DeviceSpec) -> None:
        """Editing an existing device moves it to the chosen area right away."""
        from .entity import device_identifier

        if not spec.area_id:
            return
        registry = dr.async_get(self.hass)
        dev = registry.async_get_device(identifiers={(DOMAIN, device_identifier(self.config_entry, spec))})
        if dev is not None and dev.area_id != spec.area_id:
            registry.async_update_device(dev.id, area_id=spec.area_id)

    async def async_step_geraet_bearbeiten(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        devices = self._devices()
        if user_input is not None:
            spec = next(d for d in devices if d.id == user_input[CONF_DEVICE])
            if user_input.get(CONF_DELETE):
                return self._save_devices([d for d in devices if d.id != spec.id])
            self._editing = spec
            return await self.async_step_geraet_neu()
        schema = vol.Schema(
            {
                vol.Required(CONF_DEVICE): selector.SelectSelector(
                    selector.SelectSelectorConfig(
                        options=[selector.SelectOptionDict(value=d.id, label=d.summary()) for d in devices],
                        mode=selector.SelectSelectorMode.DROPDOWN,
                    )
                ),
                vol.Optional(CONF_DELETE, default=False): selector.BooleanSelector(),
            }
        )
        return self.async_show_form(step_id="geraet_bearbeiten", data_schema=schema)

    # ------------------------------------------------------------------ suggestions from the export
    async def async_step_vorschlaege(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        have = {d.id for d in self._devices()}
        data = await async_load(self.hass, self.config_entry.data[CONF_PROJECT_ID])
        open_ = [s for s in suggestions(data) if s.id not in have]
        if user_input is not None:
            chosen = set(user_input.get(CONF_SUGGESTIONS, []))
            return self._save_devices(self._devices() + [s for s in open_ if s.id in chosen])
        if not open_:
            return self.async_abort(reason="no_suggestions")
        schema = vol.Schema({vol.Optional(CONF_SUGGESTIONS, default=[]): _suggestion_selector(open_)})
        return self.async_show_form(step_id="vorschlaege", data_schema=schema,
                                    description_placeholders={"count": str(len(open_))})

    # ------------------------------------------------------------------ export upload
    async def async_step_projekt(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        errors: dict[str, str] = {}
        if user_input is not None:
            try:
                export = await _analyse(self.hass, user_input)
                if export is None:
                    raise ProjectError("keine Datei")
            except ProjectError:
                errors["base"] = "invalid_exp"
            else:
                file_name, named, sugg, warnings = export
                pid = self.config_entry.data[CONF_PROJECT_ID]
                await async_save_export(self.hass, pid, file_name, named, sugg, warnings)
                have = {d.id for d in self._devices()}
                self._info = {"named": str(len(named)), "suggestions": str(len([s for s in sugg if s.id not in have]))}
                return await self.async_step_projekt_eingelesen()
        schema = vol.Schema({vol.Optional(CONF_EXP_FILE): EXP_SELECTOR, vol.Optional(CONF_EXP_PATH, default=""): str})
        return self.async_show_form(step_id="projekt", data_schema=schema, errors=errors)

    async def async_step_projekt_eingelesen(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        if user_input is not None:
            if self._info.get("suggestions", "0") != "0":
                return await self.async_step_vorschlaege()
            return self.async_create_entry(data=dict(self.config_entry.options))
        return self.async_show_form(step_id="projekt_eingelesen", data_schema=vol.Schema({}),
                                    description_placeholders=self._info)

    # ------------------------------------------------------------------ scan
    async def async_step_scannen(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        errors: dict[str, str] = {}
        opts = self.config_entry.options
        if user_input is not None:
            coordinator = getattr(self.config_entry, "runtime_data", None)
            client = getattr(coordinator, "client", None)
            own = client is None
            if own:
                d = self.config_entry.data
                client = WagoModbus(d[CONF_HOST], d[CONF_PORT], d.get(CONF_UNIT_ID, DEFAULT_UNIT_ID))
            try:
                layout, points = await scan(client, user_input[OPT_MARKER_WORDS], user_input[OPT_MARKER_BIT_WORDS])
            except WagoConnectionError:
                errors["base"] = "cannot_connect"
            else:
                await async_save_scan(self.hass, self.config_entry.data[CONF_PROJECT_ID], layout, points)
                self._info = {"io": layout.describe(), "points": str(len(points))}
                self._draft = {OPT_MARKER_WORDS: user_input[OPT_MARKER_WORDS],
                               OPT_MARKER_BIT_WORDS: user_input[OPT_MARKER_BIT_WORDS]}
                return await self.async_step_gescannt()
            finally:
                if own:
                    await client.close()
        schema = vol.Schema(
            {
                vol.Required(OPT_MARKER_WORDS, default=opts.get(OPT_MARKER_WORDS, DEFAULT_MARKER_WORDS)): vol.All(
                    vol.Coerce(int), vol.Range(min=0, max=12288)
                ),
                vol.Required(
                    OPT_MARKER_BIT_WORDS, default=opts.get(OPT_MARKER_BIT_WORDS, DEFAULT_MARKER_BIT_WORDS)
                ): vol.All(vol.Coerce(int), vol.Range(min=0, max=1280)),
            }
        )
        return self.async_show_form(step_id="scannen", data_schema=schema, errors=errors)

    async def async_step_gescannt(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        if user_input is not None:
            return self.async_create_entry(data={**self.config_entry.options, **self._draft})
        return self.async_show_form(step_id="gescannt", data_schema=vol.Schema({}), description_placeholders=self._info)

    # ------------------------------------------------------------------ connection
    async def async_step_einstellungen(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        entry = self.config_entry
        if user_input is not None:
            options = {
                **entry.options,
                OPT_SCAN_INTERVAL: user_input[OPT_SCAN_INTERVAL],
                OPT_WORD_SWAP: user_input[OPT_WORD_SWAP],
            }
            # data and options in one update, so the entry reloads once with both
            self.hass.config_entries.async_update_entry(
                entry,
                data={
                    **entry.data,
                    CONF_HOST: user_input[CONF_HOST],
                    CONF_PORT: user_input[CONF_PORT],
                    CONF_UNIT_ID: user_input[CONF_UNIT_ID],
                },
                options=options,
            )
            return self.async_create_entry(data=options)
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
