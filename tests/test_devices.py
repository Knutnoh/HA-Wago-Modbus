"""Scan, catalogue, device types and suggestions (no Home Assistant needed)."""
from __future__ import annotations

import pytest

from fake_wago import FakeWago
from wago_core.addressing import COILS, REGS, modbus_point, parse_ref
from wago_core.catalog import decode_module, io_points, IoLayout, merge, project_points, scan
from wago_core.devices import DEVICE_TYPES, T_BWM, T_JALOUSIE, T_KONTAKT, T_LICHT, T_TEMPERATUR, suggest, validate
from wago_core.discovery import discover
from wago_core.exp_parser import parse_exp
from wago_core.modbus_io import WagoModbus


@pytest.fixture
async def wago():
    fake = await FakeWago().start()
    yield fake
    await fake.stop()


def test_parse_ref_defaults_and_types():
    assert parse_ref("%mx1.2") == ("%MX1.2", "BOOL")
    assert parse_ref("%MW20") == ("%MW20", "INT")
    assert parse_ref(" %MD5 : DINT ") == ("%MD5", "DINT")
    assert parse_ref("%MD5") == ("%MD5", "REAL")
    assert parse_ref("%MW5:REAL") is None  # 32 bit in one word
    assert parse_ref("Licht") is None


def test_pfc_in_is_writable_physical_io_is_not():
    p = modbus_point("%IX256.3", "BOOL")
    assert (p.table, p.address, p.writable) == (COILS, 0x2003, True)
    w = modbus_point("%IW257", "INT")
    assert (w.table, w.address, w.writable) == (REGS, 0x0301, True)
    assert not modbus_point("%QX256.0", "BOOL").writable  # PFC OUT: written by the program
    assert modbus_point("%QX256.0", "BOOL").address == 0x1000
    assert not modbus_point("%QX0.0", "BOOL").writable
    assert not modbus_point("%IW0", "INT").writable


def test_decode_module():
    assert decode_module(0x8401) == {"digital": True, "bits": 4, "input": True, "output": False, "item": None,
                                     "text": "4 DI (digital)"}
    assert decode_module(0x8202)["text"] == "2 DO (digital)"
    assert decode_module(459)["text"] == "750-459"


def test_io_points_follow_analog_first_rule():
    layout = IoLayout(analog_in_words=4, digital_in_bits=8, digital_out_bits=4, modules=[459, 0x8401, 0x8401, 0x8402])
    pts = {p.address: p for p in io_points(layout)}
    assert pts["%IX4.0"].group == "Klemme 2 · 4 DI (digital) · Kanal 1"
    assert pts["%IX4.7"].group == "Klemme 3 · 4 DI (digital) · Kanal 4"
    assert pts["%QX0.3"].group == "Klemme 4 · 4 DO (digital) · Kanal 4"
    assert "%IW3" in pts and "%IW4" not in pts


async def test_scan_reads_layout_and_values(wago):
    wago.iw[4] = 0b0101  # analog words 0..3, digital inputs start in %IW4
    wago.iw[1] = 215
    wago.mw[7] = 42
    wago.set_mx(1, 2, True)
    client = WagoModbus("127.0.0.1", wago.port)
    try:
        layout, points = await scan(client, marker_words=16, marker_bit_words=4)
    finally:
        await client.close()
    assert (layout.analog_in_words, layout.digital_in_bits, layout.digital_out_bits) == (4, 8, 4)
    by = {p.address: p for p in points}
    assert by["%IX4.0"].value is True and by["%IX4.1"].value is False and by["%IX4.2"].value is True
    assert by["%IW1"].value == 215 and by["%MW7"].value == 42 and by["%MX1.2"].value is True
    assert len([p for p in points if p.address.startswith("%MX")]) == 64
    # a scan only reads
    assert all(fc in (1, 3) for fc, _a, _c in wago.requests)
    assert len(wago.requests) <= 12  # sizes, module list (searching its length), I/O, flags


async def test_scan_with_short_module_list(wago):
    wago.modules = [881, 0x8401]
    wago.sizes = (0, 0, 0, 4)
    client = WagoModbus("127.0.0.1", wago.port)
    try:
        layout, points = await scan(client, marker_words=0, marker_bit_words=0)
    finally:
        await client.close()
    assert layout.modules == [0x8401]
    assert [p.address for p in points] == ["%IX0.0", "%IX0.1", "%IX0.2", "%IX0.3"]


def test_merge_names_scan_points(beispiel_text):
    named = project_points(parse_exp(beispiel_text))
    by = {p.address: p for p in named}
    assert by["%MX0.2"].comment == "Klingel an/aus"
    assert by["%IX0.2"].name == "Fenster_Bad" and by["%IX0.2"].group == "IP_Symcon_Variablen"
    assert "%MW300" not in by  # constant
    layout = IoLayout(digital_in_bits=4, modules=[0x8401])
    merged = {p.address: p for p in merge(io_points(layout), named)}
    assert merged["%IX0.2"].name == "Fenster_Bad" and merged["%IX0.2"].group.startswith("Klemme 1")
    assert merged["%IX0.1"].name == ""  # scanned only


def test_suggestions(beispiel_text):
    proj = parse_exp(beispiel_text)
    named = project_points(proj)
    sugg = {s.id: s for s in suggest(discover(proj), named)}
    light = sugg["light:OG_BELEUCHTUNG.ARBEITSZIMMER"]
    assert light.type == T_LICHT and light.area_name == "Arbeitszimmer" and light.name == "Licht"
    assert light.roles == {"state": "%MX0.0:BOOL", "brightness": "%MW200:INT"}
    cover = next(s for s in sugg.values() if s.type == T_JALOUSIE)
    assert cover.roles == {"up": "%MX2.0:BOOL", "down": "%MX2.1:BOOL"} and cover.name == "Rollo Kueche"
    kinds = {s.type: s for s in sugg.values()}
    assert kinds[T_KONTAKT].roles == {"state": "%IX0.2:BOOL"}
    assert kinds[T_BWM].roles == {"state": "%IX0.3:BOOL"} and kinds[T_BWM].name == "Bewegungsmelder Flur"
    assert kinds[T_TEMPERATUR].roles == {"value": "%MW50:INT"}
    assert len(sugg) == 6


def test_validate_roles():
    cover = DEVICE_TYPES[T_JALOUSIE]
    roles, errors = validate(cover, {"up": "%MX2.0", "down": "%QX0.1", "stop": "", "position": "%MX3.0"})
    assert roles == {"up": "%MX2.0:BOOL"}
    assert errors == {"down": "not_writable", "position": "wrong_kind_num"}
    _, errors = validate(DEVICE_TYPES[T_LICHT], {"state": "", "brightness": "%MW9.1"})
    assert errors == {"state": "required", "brightness": "invalid_address"}
    roles, errors = validate(DEVICE_TYPES[T_BWM], {"state": "%IX0.3"})  # read only is fine for sensors
    assert not errors and roles == {"state": "%IX0.3:BOOL"}
