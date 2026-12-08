"""Parser, address map and classification (no Home Assistant needed)."""
from __future__ import annotations

import pytest

from wago_core.addressing import COILS, REGS, decode, encode, modbus_point, parse_address
from wago_core.discovery import discover, diff_keys
from wago_core.exp_parser import parse_exp
from wago_core.modbus_io import ReadBlock, plan_reads


# ------------------------------------------------------------------------------------ addresses
@pytest.mark.parametrize(
    ("addr", "dtype", "table", "modbus", "count", "bit", "byte"),
    [
        ("%MX0.0", "BOOL", COILS, 12288, 1, None, None),
        ("%MX0.5", "BOOL", COILS, 12293, 1, None, None),  # comment in the user's project: 12293
        ("%MX1.15", "BOOL", COILS, 12319, 1, None, None),
        ("%MW200", "INT", REGS, 12488, 1, None, None),
        ("%MB105", "BYTE", REGS, 12340, 1, None, 1),  # %MB105 = high byte of %MW52
        ("%MB104", "BYTE", REGS, 12340, 1, None, 0),
        ("%MD500", "REAL", REGS, 13288, 2, None, None),
        ("%MW402", "SINT", REGS, 12690, 1, None, 0),
        ("%IX0.4", "BOOL", REGS, 0, 1, 4, None),  # bit 4 of input register 0 (%IW0)
        ("%IW3", "INT", REGS, 3, 1, None, None),
        ("%QX2.1", "BOOL", REGS, 0x202, 1, 1, None),  # output image read back at 0x0200 + word
        ("%QW1", "WORD", REGS, 0x201, 1, None, None),
    ],
)
def test_modbus_point(addr, dtype, table, modbus, count, bit, byte):
    p = modbus_point(addr, dtype)
    assert p is not None
    assert (p.table, p.address, p.count, p.bit, p.byte) == (table, modbus, count, bit, byte)
    assert p.writable == addr.startswith("%M")


def test_unsupported_addresses():
    assert parse_address("%MX0.16") is None
    assert modbus_point("%MX0.1", "INT") is None
    assert modbus_point("%MW1", "REAL") is None
    assert modbus_point("%MW1", "STRING") is None
    assert modbus_point("%IW2000", "INT") is None


def test_decode_encode_roundtrip():
    p = modbus_point("%MD500", "REAL")
    regs = encode(p, 1234.5)
    assert decode(p, regs=regs) == pytest.approx(1234.5)
    assert decode(p, regs=encode(p, -2.25, word_swap=True), word_swap=True) == pytest.approx(-2.25)
    i = modbus_point("%MW200", "INT")
    assert decode(i, regs=[0xFFFF]) == -1
    assert encode(i, -1) == [0xFFFF]
    b = modbus_point("%MB105", "BYTE")
    assert encode(b, 0x12, current_word=0xAB34) == [0x1234]
    assert decode(b, regs=[0x1234]) == 0x12
    s = modbus_point("%MW402", "SINT")
    assert decode(s, regs=[0x00FE]) == -2
    d = modbus_point("%MD510", "DINT")
    assert decode(d, regs=encode(d, -70000)) == -70000


def test_plan_reads_merges_and_limits():
    pts = [modbus_point(f"%MX{w}.{b}", "BOOL") for w in range(4) for b in range(16)]
    pts += [modbus_point(f"%MW{n}", "WORD") for n in range(100, 400)]
    pts += [modbus_point("%MD500", "REAL"), modbus_point("%IX0.1", "BOOL")]
    blocks = plan_reads(pts)
    assert ReadBlock(COILS, 12288, 64) in blocks
    assert all(b.count <= 125 for b in blocks if b.table == REGS)
    covered = set()
    for b in blocks:
        covered.update((b.table, a) for a in range(b.start, b.start + b.count))
    for p in pts:
        assert all((p.table, a) in covered for a in range(p.address, p.address + p.count))
    # 300 words + 2 + 1 need at least 3 + 1 + 1 register reads
    assert len([b for b in blocks if b.table == REGS]) <= 6


# ------------------------------------------------------------------------------------ parser
def test_parse_beispiel(beispiel_text):
    proj = parse_exp(beispiel_text)
    assert set(proj.pous) == {"FB_ELTAKO_EUD12NPN_UC_2", "OG_BELEUCHTUNG", "PLC_PRG"}
    assert proj.pous["OG_BELEUCHTUNG"].is_cfc
    gvl = {v.name: v for v in proj.gvls["IP_Symcon_Variablen"]}
    assert "SPS_Alt" not in gvl  # inside a multi-line comment
    v = gvl["SPS_Bit3_IPS_Adresse_12290"]
    assert (v.address, v.type, v.comments) == ("%MX0.2", "BOOL", ["Modbusadresse 12290", "Klingel an/aus"])
    assert gvl["SPS_BYTE105_IPS_Adresse_12340"].init == "100"
    assert gvl["K_Max"].constant
    assert gvl["xIntern"].address is None
    names = [c.name for c in proj.io_channels]
    assert names == ["TA_Arbeitszimmer", "BEL_Arbeitszimmer"]  # unnamed channel skipped


def test_discover_beispiel(beispiel_text):
    res = discover(parse_exp(beispiel_text))
    by = res.by_key()
    light = by["light:OG_BELEUCHTUNG.ARBEITSZIMMER"]
    assert light.auto and light.floor == "Obergeschoss" and light.room == "Arbeitszimmer"
    assert light.points["state"].address == 12288 and light.points["brightness"].address == 12488
    flur = by["light:OG_BELEUCHTUNG.FLUR_OG"]
    assert flur.name == "Flur OG" and "brightness" not in flur.points
    assert res.counts() == {
        "light": {"auto": 2, "optional": 0},
        "switch": {"auto": 0, "optional": 5},
        "number": {"auto": 0, "optional": 6},
        "sensor": {"auto": 1, "optional": 1},
        "binary_sensor": {"auto": 0, "optional": 4},
    }
    # bit/word used by the dimmer are not offered again
    assert "switch:SPS_BIT1_IPS_ADRESSE_12288" not in by
    assert "number:SPS_INT200_IPS_ADRESSE_12488" not in by
    assert by["switch:SPS_BIT3_IPS_ADRESSE_12290"].name == "Klingel an/aus"
    assert by["sensor:SPS_REAL500_IPS_ADRESSE_13288"].auto  # used in PLC_PRG
    assert not by["sensor:SPS_REAL506_IPS_ADRESSE_13300"].auto
    assert by["binary_sensor:BEL_ARBEITSZIMMER"].category == "output"
    assert by["binary_sensor:TA_ARBEITSZIMMER"].name == "TA Arbeitszimmer"  # not "Ch_1 Digital input"
    assert by["switch:SPS_BIT4_IPS_ADRESSE_12291"].used
    assert any("13999" in w for w in res.warnings)
    # (de)serialisation for the HA store
    from wago_core.discovery import EntitySpec

    assert EntitySpec.from_dict(light.to_dict()) == light


def test_reimport_diff(beispiel_text):
    old = discover(parse_exp(beispiel_text))
    changed = beispiel_text.replace("_INSTANCENAME: Flur_OG", "_INSTANCENAME: Diele").replace(
        "\txIntern : BOOL;", "\tSPS_Bit20 AT %MX1.3 : BOOL; (*Neu*)"
    )
    new = discover(parse_exp(changed))
    added, removed = diff_keys([e.key for e in old.entities], [e.key for e in new.entities])
    assert added == ["light:OG_BELEUCHTUNG.DIELE", "switch:SPS_BIT20"]
    assert removed == ["light:OG_BELEUCHTUNG.FLUR_OG"]


# ------------------------------------------------------------------------------------ private project
def test_private_project_counts(private_text):
    """The user's real export: only counts are checked/printed, never names or contents."""
    proj = parse_exp(private_text)
    res = discover(proj)
    counts = res.counts()
    assert counts["light"]["auto"] == 13
    lights = [e for e in res.entities if e.platform == "light"]
    # every dimmer coil agrees with the "Modbusadresse" comment of its bit (checked in discover -> warnings)
    assert not [w for w in res.warnings if "Kommentar nennt" in w]
    assert all(12288 <= e.points["state"].address < 12288 + 64 for e in lights)
    print("Entitäten (auto/optional):", counts)
