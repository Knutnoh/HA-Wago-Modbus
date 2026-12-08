"""Integration tests inside Home Assistant (pytest-homeassistant-custom-component), against the fake WAGO.

Skipped when Home Assistant is not installed (e.g. plain Windows Python without a C compiler).
"""
from __future__ import annotations

import shutil

import pytest

pytest.importorskip("homeassistant")
pytest.importorskip("pytest_homeassistant_custom_component")

from homeassistant import config_entries, data_entry_flow  # noqa: E402
from homeassistant.const import CONF_HOST, CONF_PORT  # noqa: E402
from homeassistant.core import HomeAssistant  # noqa: E402
from homeassistant.helpers import device_registry as dr, entity_registry as er  # noqa: E402
from pytest_homeassistant_custom_component.common import MockConfigEntry  # noqa: E402

from conftest import FIXTURES, ROOT  # noqa: E402
from fake_wago import FakeWago  # noqa: E402

DOMAIN = "wago_sps"
FORM = data_entry_flow.FlowResultType.FORM
CREATE = data_entry_flow.FlowResultType.CREATE_ENTRY


@pytest.fixture(autouse=True)
def _custom(enable_custom_integrations, socket_enabled):
    """Load custom_components/, allow sockets (only 127.0.0.1 is used)."""
    import custom_components  # the test plugin's own package shadows ours: add our folder to its path

    ours = str(ROOT / "custom_components")
    if ours not in custom_components.__path__:
        custom_components.__path__.append(ours)
    yield


@pytest.fixture
async def wago():
    fake = await FakeWago().start()
    yield fake
    await fake.stop()


async def _setup(hass: HomeAssistant, wago: FakeWago, exp: bool = True, pick=None):
    """Run the config flow; ``pick`` = suggestion ids to create (None = keep the preselection)."""
    shutil.copy(FIXTURES / "beispiel.exp", hass.config.path("beispiel.exp"))
    result = await hass.config_entries.flow.async_init(DOMAIN, context={"source": config_entries.SOURCE_USER})
    assert result["type"] is FORM
    data = {CONF_HOST: "127.0.0.1", CONF_PORT: wago.port, "unit_id": 1}
    if exp:
        data["exp_path"] = "beispiel.exp"
    result = await hass.config_entries.flow.async_configure(result["flow_id"], data)
    assert result["type"] is FORM and result["step_id"] == "vorschlaege", result
    choice = {} if pick is None else {"vorschlaege": pick}
    result = await hass.config_entries.flow.async_configure(result["flow_id"], choice)
    assert result["type"] is CREATE, result
    await hass.async_block_till_done()
    return result["result"]


async def _add_device(hass, entry, typ: str, name: str, points: dict, area: str | None = None):
    result = await hass.config_entries.options.async_init(entry.entry_id)
    result = await hass.config_entries.options.async_configure(result["flow_id"], {"next_step_id": "geraet_neu"})
    step = {"typ": typ, "name": name}
    if area:
        step["bereich"] = area
    result = await hass.config_entries.options.async_configure(result["flow_id"], step)
    assert result["step_id"] == "geraet_datenpunkte"
    result = await hass.config_entries.options.async_configure(result["flow_id"], points)
    await hass.async_block_till_done()
    return result


def _entity(hass, entry, domain: str):
    ents = [e for e in er.async_entries_for_config_entry(er.async_get(hass), entry.entry_id) if e.domain == domain]
    assert len(ents) == 1, ents
    return ents[0].entity_id


async def test_setup_with_project_suggestions(hass: HomeAssistant, wago: FakeWago):
    wago.set_mx(0, 0, True)
    wago.mw[200] = 50
    entry = await _setup(hass, wago)
    assert entry.unique_id == "00:30:de:01:02:03"  # MAC read from register 0x1031
    ents = er.async_entries_for_config_entry(er.async_get(hass), entry.entry_id)
    # preselected: the 2 wired dimmer blocks; blind, contact, motion and temperature are only offered
    assert sorted(e.domain for e in ents) == ["light", "light"]
    state = hass.states.get("light.arbeitszimmer_licht")  # area (from the export) + device "Licht"
    assert state.state == "on" and state.attributes["brightness"] == 128  # 50 %
    # in operation the integration uses exactly one connection
    await hass.async_block_till_done()
    wago.max_parallel = wago._open
    conns = wago.connections
    for _ in range(3):
        await entry.runtime_data.async_refresh()
    await hass.services.async_call("light", "turn_off", {"entity_id": "light.arbeitszimmer_licht"}, blocking=True)
    assert wago.max_parallel == 1 and wago.connections == conns


async def test_light_writes_word_then_bit(hass: HomeAssistant, wago: FakeWago):
    entry = await _setup(hass, wago, pick=["light:OG_BELEUCHTUNG.ARBEITSZIMMER"])
    light = _entity(hass, entry, "light")
    wago.requests.clear()
    await hass.services.async_call("light", "turn_on", {"entity_id": light, "brightness": 255}, blocking=True)
    writes = [r for r in wago.requests if r[0] in (5, 6)]
    assert writes == [(6, 12488, 1), (5, 12288, 1)]
    assert wago.mw[200] == 100 and wago.get_mx(0, 0)
    await hass.services.async_call("light", "turn_off", {"entity_id": light}, blocking=True)
    assert not wago.get_mx(0, 0) and wago.mw[200] == 100
    # the block reports "unknown" (-1): HA keeps the last brightness
    wago.mw[200] = 0xFFFF
    wago.set_mx(0, 0, True)
    await entry.runtime_data.async_refresh()
    await hass.async_block_till_done()
    assert hass.states.get(light).attributes["brightness"] == 255


async def test_without_project_create_switch_and_errors(hass: HomeAssistant, wago: FakeWago):
    entry = await _setup(hass, wago, exp=False)
    assert er.async_entries_for_config_entry(er.async_get(hass), entry.entry_id) == []
    # physical outputs are refused for writing
    result = await _add_device(hass, entry, "schalter", "Pumpe", {"state": "%QX0.0"})
    assert result["type"] is FORM and result["errors"] == {"state": "not_writable"}
    result = await hass.config_entries.options.async_configure(result["flow_id"], {"state": "%MX5.0", "invertieren": False})
    assert result["type"] is CREATE
    await hass.async_block_till_done()
    switch = _entity(hass, entry, "switch")
    await hass.services.async_call("switch", "turn_on", {"entity_id": switch}, blocking=True)
    assert wago.get_mx(5, 0)
    assert hass.states.get(switch).state == "on"


async def test_scan_lists_io_in_role_choices(hass: HomeAssistant, wago: FakeWago):
    wago.iw[4] = 1  # first digital input (after 4 analog words) is on
    entry = await _setup(hass, wago, exp=False)
    result = await hass.config_entries.options.async_init(entry.entry_id)
    result = await hass.config_entries.options.async_configure(result["flow_id"], {"next_step_id": "geraet_neu"})
    result = await hass.config_entries.options.async_configure(result["flow_id"], {"typ": "bwm", "name": "BWM Flur"})
    sel = result["data_schema"].schema
    options = next(v for k, v in sel.items() if str(k) == "state").config["options"]
    labels = {o["value"]: o["label"] for o in options}
    assert labels["%IX4.0:BOOL"] == "%IX4.0 · Klemme 2 · 4 DI (digital) · Kanal 1 = 1"
    assert "%MX0.0:BOOL" in labels
    result = await hass.config_entries.options.async_configure(result["flow_id"], {"state": "%IX4.0:BOOL"})
    await hass.async_block_till_done()
    sensor = _entity(hass, entry, "binary_sensor")
    state = hass.states.get(sensor)
    assert state.state == "on" and state.attributes["device_class"] == "motion"


async def test_cover_pulses(hass: HomeAssistant, wago: FakeWago):
    entry = await _setup(hass, wago, exp=False)
    await _add_device(hass, entry, "jalousie", "Rollo Küche",
                      {"up": "%MX2.0", "down": "%MX2.1", "modus": "impuls", "impuls_ms": 50})
    cover = _entity(hass, entry, "cover")
    wago.requests.clear()
    await hass.services.async_call("cover", "open_cover", {"entity_id": cover}, blocking=True)
    assert [r for r in wago.requests if r[0] == 5] == [(5, 12320, 1), (5, 12320, 1)]  # set, then reset
    assert not wago.get_mx(2, 0)
    wago.requests.clear()
    await hass.services.async_call("cover", "stop_cover", {"entity_id": cover}, blocking=True)
    assert [r[1] for r in wago.requests if r[0] == 5] == [12320, 12320]  # no stop bit: pulse last direction again


async def test_climate_scaled_setpoint(hass: HomeAssistant, wago: FakeWago):
    entry = await _setup(hass, wago, exp=False)
    wago.mw[61] = 203
    wago.set_mx(6, 0, True)
    await _add_device(hass, entry, "heizung", "Heizung Bad",
                      {"setpoint": "%MW60", "current": "%MW61", "enable": "%MX6.0", "faktor": 0.1})
    climate = _entity(hass, entry, "climate")
    state = hass.states.get(climate)
    assert state.state == "heat" and state.attributes["current_temperature"] == pytest.approx(20.3)
    await hass.services.async_call("climate", "set_temperature", {"entity_id": climate, "temperature": 21.5}, blocking=True)
    assert wago.mw[60] == 215
    await hass.services.async_call("climate", "set_hvac_mode", {"entity_id": climate, "hvac_mode": "off"}, blocking=True)
    assert not wago.get_mx(6, 0)


async def test_door_opener_on_fieldbus_variable(hass: HomeAssistant, wago: FakeWago):
    entry = await _setup(hass, wago, exp=False)
    await _add_device(hass, entry, "tueroeffner", "Haustür", {"state": "%IX256.0", "impuls_ms": 50})
    button = _entity(hass, entry, "button")
    wago.requests.clear()
    await hass.services.async_call("button", "press", {"entity_id": button}, blocking=True)
    assert [r for r in wago.requests if r[0] == 5] == [(5, 0x2000, 1), (5, 0x2000, 1)]
    assert wago.pfc_in[0] == 0


async def test_edit_area_and_delete_device(hass: HomeAssistant, wago: FakeWago):
    from homeassistant.helpers import area_registry as ar

    entry = await _setup(hass, wago, exp=False)
    kueche = ar.async_get(hass).async_create("Küche")
    await _add_device(hass, entry, "schalter", "Steckdose", {"state": "%MX5.1"}, area=kueche.id)
    devreg = dr.async_get(hass)
    dev = next(d for d in dr.async_entries_for_config_entry(devreg, entry.entry_id) if d.name == "Steckdose")
    assert dev.area_id == kueche.id
    dev_id = entry.options["devices"][0]["id"]
    # rename
    result = await hass.config_entries.options.async_init(entry.entry_id)
    result = await hass.config_entries.options.async_configure(result["flow_id"], {"next_step_id": "geraet_bearbeiten"})
    result = await hass.config_entries.options.async_configure(result["flow_id"], {"geraet": dev_id})
    result = await hass.config_entries.options.async_configure(result["flow_id"], {"typ": "schalter", "name": "Kaffee"})
    result = await hass.config_entries.options.async_configure(result["flow_id"], {"state": "%MX5.1:BOOL"})
    await hass.async_block_till_done()
    assert devreg.async_get(dev.id).name == "Kaffee"
    # delete
    result = await hass.config_entries.options.async_init(entry.entry_id)
    result = await hass.config_entries.options.async_configure(result["flow_id"], {"next_step_id": "geraet_bearbeiten"})
    result = await hass.config_entries.options.async_configure(result["flow_id"], {"geraet": dev_id, "loeschen": True})
    await hass.async_block_till_done()
    assert devreg.async_get(dev.id) is None
    assert er.async_entries_for_config_entry(er.async_get(hass), entry.entry_id) == []


async def test_upload_project_later(hass: HomeAssistant, wago: FakeWago):
    entry = await _setup(hass, wago, exp=False)
    result = await hass.config_entries.options.async_init(entry.entry_id)
    result = await hass.config_entries.options.async_configure(result["flow_id"], {"next_step_id": "vorschlaege"})
    assert result["type"] is data_entry_flow.FlowResultType.ABORT and result["reason"] == "no_suggestions"
    result = await hass.config_entries.options.async_init(entry.entry_id)
    result = await hass.config_entries.options.async_configure(result["flow_id"], {"next_step_id": "projekt"})
    result = await hass.config_entries.options.async_configure(result["flow_id"], {"exp_path": "beispiel.exp"})
    assert result["step_id"] == "projekt_eingelesen" and result["description_placeholders"]["suggestions"] == "6"
    result = await hass.config_entries.options.async_configure(result["flow_id"], {})
    assert result["step_id"] == "vorschlaege"
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], {"vorschlaege": ["light:OG_BELEUCHTUNG.FLUR_OG"]}
    )
    await hass.async_block_till_done()
    assert [s.entity_id for s in hass.states.async_all("light")] == ["light.flur_og_licht"]


async def test_rescan(hass: HomeAssistant, wago: FakeWago):
    entry = await _setup(hass, wago, exp=False)
    result = await hass.config_entries.options.async_init(entry.entry_id)
    result = await hass.config_entries.options.async_configure(result["flow_id"], {"next_step_id": "scannen"})
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], {"marker_words": 8, "marker_bit_words": 2}
    )
    assert result["step_id"] == "gescannt"
    assert "8 digitale Eingänge" in result["description_placeholders"]["io"]
    result = await hass.config_entries.options.async_configure(result["flow_id"], {})
    assert result["type"] is CREATE and entry.options["marker_words"] == 8
    await hass.async_block_till_done()
    await entry.runtime_data.async_refresh()
    assert wago._open == 1  # the scan used the integration's own connection, nothing left open


async def test_settings_change_connection(hass: HomeAssistant, wago: FakeWago):
    entry = await _setup(hass, wago, pick=["light:OG_BELEUCHTUNG.ARBEITSZIMMER"])
    result = await hass.config_entries.options.async_init(entry.entry_id)
    result = await hass.config_entries.options.async_configure(result["flow_id"], {"next_step_id": "einstellungen"})
    result = await hass.config_entries.options.async_configure(
        result["flow_id"],
        {CONF_HOST: "127.0.0.1", CONF_PORT: wago.port, "unit_id": 2, "scan_interval": 10, "word_swap": True},
    )
    await hass.async_block_till_done()
    assert entry.data["unit_id"] == 2 and entry.options["scan_interval"] == 10
    assert len(entry.options["devices"]) == 1
    assert hass.states.get("light.arbeitszimmer_licht").state != "unavailable"


async def test_migration_from_v1_keeps_entities(hass: HomeAssistant, wago: FakeWago, hass_storage):
    from wago_core.discovery import discover
    from wago_core.exp_parser import parse_exp

    old = discover(parse_exp((FIXTURES / "beispiel.exp").read_text(encoding="utf-8")))
    hass_storage["wago_sps.p1"] = {
        "version": 1, "minor_version": 1, "key": "wago_sps.p1",
        "data": {"file_name": "beispiel.exp", "entities": [e.to_dict() for e in old.entities], "removed": []},
    }
    entry = MockConfigEntry(
        domain=DOMAIN, version=1, unique_id="00:30:de:01:02:03", title="WAGO",
        data={CONF_HOST: "127.0.0.1", CONF_PORT: wago.port, "unit_id": 1, "mac": "00:30:de:01:02:03",
              "project_id": "p1", "project_name": "beispiel.exp"},
        options={"enabled": ["switch:SPS_BIT3_IPS_ADRESSE_12290"], "disabled_auto": ["light:OG_BELEUCHTUNG.FLUR_OG"]},
    )
    entry.add_to_hass(hass)
    old_light = er.async_get(hass).async_get_or_create(
        "light", DOMAIN, "00:30:de:01:02:03_light:OG_BELEUCHTUNG.ARBEITSZIMMER", config_entry=entry,
        suggested_object_id="arbeitszimmer_licht",
    )
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    assert entry.version == 2
    types = sorted(d["type"] for d in entry.options["devices"])
    assert types == ["licht", "schalter", "sensor"]  # dimmer, enabled flag bit, used REAL counter
    assert hass.states.get(old_light.entity_id) is not None  # same unique id -> same entity
    assert hass.states.get(old_light.entity_id).state in ("on", "off")


async def test_dhcp_discovery(hass: HomeAssistant, wago: FakeWago):
    from homeassistant.helpers.service_info.dhcp import DhcpServiceInfo

    info = DhcpServiceInfo(ip="127.0.0.1", hostname="wago-750-881", macaddress="0030de010203")
    result = await hass.config_entries.flow.async_init(DOMAIN, context={"source": config_entries.SOURCE_DHCP}, data=info)
    assert result["type"] is FORM and result["step_id"] == "user"
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {CONF_HOST: "127.0.0.1", CONF_PORT: wago.port, "unit_id": 1}
    )
    done = await hass.config_entries.flow.async_configure(result["flow_id"], {})
    assert done["result"].unique_id == "00:30:de:01:02:03"
    await hass.async_block_till_done()
    again = await hass.config_entries.flow.async_init(DOMAIN, context={"source": config_entries.SOURCE_DHCP}, data=info)
    assert again["type"] is data_entry_flow.FlowResultType.ABORT and again["reason"] == "already_configured"


async def test_bad_exp_and_unreachable(hass: HomeAssistant, wago: FakeWago):
    with open(hass.config.path("kaputt.exp"), "w", encoding="utf-8") as f:
        f.write("nichts\n")
    result = await hass.config_entries.flow.async_init(DOMAIN, context={"source": config_entries.SOURCE_USER})
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {CONF_HOST: "127.0.0.1", CONF_PORT: wago.port, "unit_id": 1, "exp_path": "kaputt.exp"}
    )
    assert result["errors"] == {"base": "invalid_exp"}
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {CONF_HOST: "127.0.0.1", CONF_PORT: 1, "unit_id": 1, "exp_path": ""}
    )
    assert result["errors"] == {"base": "cannot_connect"}
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {CONF_HOST: "127.0.0.1", CONF_PORT: wago.port, "unit_id": 1, "exp_path": "../x.exp"}
    )
    assert result["errors"] == {"base": "invalid_exp"}
