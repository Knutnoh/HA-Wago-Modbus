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
from homeassistant.helpers import entity_registry as er  # noqa: E402

from conftest import FIXTURES, ROOT  # noqa: E402
from fake_wago import FakeWago  # noqa: E402

DOMAIN = "wago_sps"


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


async def _setup(hass: HomeAssistant, wago: FakeWago):
    shutil.copy(FIXTURES / "beispiel.exp", hass.config.path("beispiel.exp"))
    result = await hass.config_entries.flow.async_init(DOMAIN, context={"source": config_entries.SOURCE_USER})
    assert result["type"] is data_entry_flow.FlowResultType.FORM
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"],
        {CONF_HOST: "127.0.0.1", CONF_PORT: wago.port, "unit_id": 1, "exp_path": "beispiel.exp"},
    )
    assert result["type"] is data_entry_flow.FlowResultType.CREATE_ENTRY, result
    await hass.async_block_till_done()
    return result["result"]


async def test_setup_creates_automatic_entities(hass: HomeAssistant, wago: FakeWago):
    wago.set_mx(0, 0, True)
    wago.mw[200] = 50
    entry = await _setup(hass, wago)
    assert entry.unique_id == "00:30:de:01:02:03"  # MAC read from register 0x1031
    ents = er.async_entries_for_config_entry(er.async_get(hass), entry.entry_id)
    assert sorted(e.domain for e in ents) == ["light", "light", "sensor"]
    light = next(e for e in ents if e.unique_id.endswith("ARBEITSZIMMER"))
    state = hass.states.get(light.entity_id)
    assert state.state == "on"
    assert state.attributes["brightness"] == 128  # 50 %
    # in operation the integration uses exactly one connection (the config flow's test connection may
    # still be closing for a few milliseconds right after setup, so count from here)
    await hass.async_block_till_done()
    wago.max_parallel = wago._open
    conns = wago.connections
    for _ in range(3):
        await entry.runtime_data.async_refresh()
    await hass.services.async_call("light", "turn_off", {"entity_id": light.entity_id}, blocking=True)
    assert wago.max_parallel == 1 and wago.connections == conns


async def test_light_writes_word_then_bit(hass: HomeAssistant, wago: FakeWago):
    entry = await _setup(hass, wago)
    ents = er.async_entries_for_config_entry(er.async_get(hass), entry.entry_id)
    light = next(e for e in ents if e.unique_id.endswith("ARBEITSZIMMER"))
    wago.requests.clear()
    await hass.services.async_call("light", "turn_on", {"entity_id": light.entity_id, "brightness": 255}, blocking=True)
    writes = [r for r in wago.requests if r[0] in (5, 6)]
    assert writes == [(6, 12488, 1), (5, 12288, 1)]
    assert wago.mw[200] == 100 and wago.get_mx(0, 0)
    await hass.services.async_call("light", "turn_off", {"entity_id": light.entity_id}, blocking=True)
    assert not wago.get_mx(0, 0) and wago.mw[200] == 100
    # the block reports "unknown" (-1): HA keeps the last brightness
    wago.mw[200] = 0xFFFF
    wago.set_mx(0, 0, True)
    await entry.runtime_data.async_refresh()
    await hass.async_block_till_done()
    assert hass.states.get(light.entity_id).attributes["brightness"] == 255


async def test_options_enable_switch_and_reimport(hass: HomeAssistant, wago: FakeWago):
    entry = await _setup(hass, wago)
    result = await hass.config_entries.options.async_init(entry.entry_id)
    result = await hass.config_entries.options.async_configure(result["flow_id"], {"next_step_id": "entitaeten"})
    assert result["type"] is data_entry_flow.FlowResultType.FORM
    result = await hass.config_entries.options.async_configure(
        result["flow_id"],
        {
            "lichter": ["light:OG_BELEUCHTUNG.ARBEITSZIMMER"],  # Flur OG switched off
            "merker_bits": ["switch:SPS_BIT3_IPS_ADRESSE_12290"],
            "merker_real": ["sensor:SPS_REAL500_IPS_ADRESSE_13288"],
        },
    )
    assert result["type"] is data_entry_flow.FlowResultType.CREATE_ENTRY
    await hass.async_block_till_done()
    states = {s.entity_id: s for s in hass.states.async_all() if s.domain in ("switch", "light")}
    switch = next(s for s in states.values() if s.domain == "switch")
    assert switch.name.endswith("Klingel an/aus")
    assert hass.states.get("light.arbeitszimmer_licht") is not None  # area + device "Licht"
    await hass.services.async_call("switch", "turn_on", {"entity_id": switch.entity_id}, blocking=True)
    assert wago.get_mx(0, 2)

    # re-import a changed export: one dimmer renamed -> one new, one removed
    changed = (FIXTURES / "beispiel.exp").read_text(encoding="utf-8").replace("Flur_OG", "Diele")
    with open(hass.config.path("neu.exp"), "w", encoding="utf-8") as f:
        f.write(changed)
    result = await hass.config_entries.options.async_init(entry.entry_id)
    result = await hass.config_entries.options.async_configure(result["flow_id"], {"next_step_id": "neu_einlesen"})
    result = await hass.config_entries.options.async_configure(result["flow_id"], {"exp_path": "neu.exp"})
    assert result["step_id"] == "neu_eingelesen"
    assert result["description_placeholders"]["added"] == "1"
    assert result["description_placeholders"]["removed"] == "1"
    result = await hass.config_entries.options.async_configure(result["flow_id"], {})
    await hass.async_block_till_done()
    from homeassistant.helpers import issue_registry as ir

    assert ir.async_get(hass).async_get_issue(DOMAIN, f"removed_variables_{entry.entry_id}") is not None
    lights = [s for s in hass.states.async_all() if s.domain == "light" and s.state != "unavailable"]
    assert any(s.entity_id == "light.diele_licht" for s in lights)


async def test_dhcp_discovery(hass: HomeAssistant, wago: FakeWago):
    from homeassistant.helpers.service_info.dhcp import DhcpServiceInfo

    info = DhcpServiceInfo(ip="127.0.0.1", hostname="wago-750-881", macaddress="0030de010203")
    result = await hass.config_entries.flow.async_init(DOMAIN, context={"source": config_entries.SOURCE_DHCP}, data=info)
    assert result["type"] is data_entry_flow.FlowResultType.FORM and result["step_id"] == "user"
    shutil.copy(FIXTURES / "beispiel.exp", hass.config.path("beispiel.exp"))
    done = await hass.config_entries.flow.async_configure(
        result["flow_id"], {CONF_HOST: "127.0.0.1", CONF_PORT: wago.port, "unit_id": 1, "exp_path": "beispiel.exp"}
    )
    assert done["result"].unique_id == "00:30:de:01:02:03"
    await hass.async_block_till_done()
    again = await hass.config_entries.flow.async_init(DOMAIN, context={"source": config_entries.SOURCE_DHCP}, data=info)
    assert again["type"] is data_entry_flow.FlowResultType.ABORT and again["reason"] == "already_configured"


async def test_bad_exp_and_unreachable(hass: HomeAssistant, wago: FakeWago):
    with open(hass.config.path("kaputt.exp"), "w", encoding="utf-8") as f:
        f.write("nichts\n")
    shutil.copy(FIXTURES / "beispiel.exp", hass.config.path("beispiel.exp"))
    result = await hass.config_entries.flow.async_init(DOMAIN, context={"source": config_entries.SOURCE_USER})
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {CONF_HOST: "127.0.0.1", CONF_PORT: wago.port, "unit_id": 1, "exp_path": "kaputt.exp"}
    )
    assert result["errors"] == {"base": "invalid_exp"}
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {CONF_HOST: "127.0.0.1", CONF_PORT: 1, "unit_id": 1, "exp_path": "beispiel.exp"}
    )
    assert result["errors"] == {"base": "cannot_connect"}
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {CONF_HOST: "127.0.0.1", CONF_PORT: wago.port, "unit_id": 1, "exp_path": "../x.exp"}
    )
    assert result["errors"] == {"base": "invalid_exp"}
