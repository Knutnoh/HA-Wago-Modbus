"""Block reads and writes against a local fake WAGO (127.0.0.1 only, never the real PLC)."""
from __future__ import annotations

import asyncio

import pytest

from fake_wago import FakeWago
from wago_core.addressing import modbus_point
from wago_core.discovery import discover
from wago_core.exp_parser import parse_exp
from wago_core.modbus_io import WagoConnectionError, WagoModbus


@pytest.fixture
async def wago():
    fake = await FakeWago().start()
    yield fake
    await fake.stop()


def _all_points(res):
    return [p for e in res.entities for p in e.points.values()]


async def test_read_all_points_in_few_requests(wago, beispiel_text):
    res = discover(parse_exp(beispiel_text))
    wago.set_mx(0, 0, True)  # Arbeitszimmer an
    wago.mw[200] = 42  # Helligkeit 42 %
    wago.mw[52] = 0x6400  # %MB105 = 100 (high byte)
    wago.mw[402] = 0x00FE  # SINT -2
    wago.mw[1000], wago.mw[1001] = 0x0000, 0x4120  # REAL 10.0, low word first
    wago.iw[0] = 0b101  # %IX0.0 and %IX0.2
    wago.qw[0] = 0b1  # %QX0.0
    client = WagoModbus("127.0.0.1", wago.port)
    try:
        vals = await client.read_points(_all_points(res))
    finally:
        await client.close()
    by = res.by_key()
    light = by["light:OG_BELEUCHTUNG.ARBEITSZIMMER"]
    assert vals[light.points["state"].key] is True
    assert vals[light.points["brightness"].key] == 42
    assert vals[by["number:SPS_BYTE105_IPS_ADRESSE_12340"].points["value"].key] == 100
    assert vals[by["number:SPS_SINT402_IPS_ADRESSE_12690"].points["value"].key] == -2
    assert vals[by["sensor:SPS_REAL500_IPS_ADRESSE_13288"].points["value"].key] == pytest.approx(10.0)
    assert vals[by["binary_sensor:FENSTER_BAD"].points["value"].key] is True
    assert vals[by["binary_sensor:TA_ARBEITSZIMMER"].points["value"].key] is True
    assert vals[by["binary_sensor:BEL_ARBEITSZIMMER"].points["value"].key] is True
    assert len(vals) == len({p.key for p in _all_points(res)})
    # one coil read, few register reads, one connection
    reads = [r for r in wago.requests if r[0] in (1, 3)]
    assert len([r for r in reads if r[0] == 1]) == 1
    assert len(reads) <= 7  # 1 coil block + 6 register blocks for 19 points
    assert wago.connections == 1


async def test_writes(wago):
    client = WagoModbus("127.0.0.1", wago.port)
    try:
        await client.write_point(modbus_point("%MX1.3", "BOOL"), True)
        assert wago.get_mx(1, 3)
        await client.write_point(modbus_point("%MW200", "INT"), -1)
        assert wago.mw[200] == 0xFFFF
        wago.mw[52] = 0x00AB
        await client.write_point(modbus_point("%MB105", "BYTE"), 0x12)
        assert wago.mw[52] == 0x12AB  # low byte untouched
        await client.write_point(modbus_point("%MD500", "REAL"), 10.0)
        assert (wago.mw[1000], wago.mw[1001]) == (0x0000, 0x4120)
        with pytest.raises(ValueError):
            await client.write_point(modbus_point("%QX0.0", "BOOL"), True)
    finally:
        await client.close()
    assert wago.connections == 1


async def test_concurrent_users_share_one_connection(wago):
    client = WagoModbus("127.0.0.1", wago.port)
    pts = [modbus_point(f"%MW{n}", "INT") for n in range(0, 600, 7)]
    try:
        await asyncio.gather(*(client.read_points(pts) for _ in range(5)), client.write_point(pts[0], 3))
    finally:
        await client.close()
    assert wago.max_parallel == 1 and wago.connections == 1


async def test_illegal_block_only_hides_its_points(wago):
    client = WagoModbus("127.0.0.1", wago.port)
    ok = modbus_point("%MW10", "INT")
    bad = modbus_point("%IW600", "INT")  # input area (2) – not served by the fake -> exception 2
    try:
        vals = await client.read_points([ok, bad])
    finally:
        await client.close()
    assert ok.key in vals and bad.key not in vals


async def test_merged_block_across_gap_is_split(wago):
    client = WagoModbus("127.0.0.1", wago.port)
    a = modbus_point("%IW200", "INT")
    b = modbus_point("%QW256", "INT")  # reg 0x100 (PFC OUT) – the fake does not serve it
    wago.iw[200] = 5
    try:
        first = await client.read_points([a, b])
        n = len(wago.requests)
        second = await client.read_points([a, b])
    finally:
        await client.close()
    assert first == second == {a.key: 5}
    assert len(wago.requests) - n == 2  # no more failing merged read


async def test_device_info(wago):
    client = WagoModbus("127.0.0.1", wago.port)
    try:
        info = await client.device_info()
    finally:
        await client.close()
    assert info == {"firmware": 15, "series": 750, "item": 881, "mac": "00:30:de:01:02:03"}


async def test_unreachable():
    client = WagoModbus("127.0.0.1", 1, timeout=0.5)  # nothing listens on port 1
    with pytest.raises(WagoConnectionError):
        await client.read_points([modbus_point("%MW0", "INT")])
    await client.close()


async def test_reconnect_after_server_restart(wago):
    client = WagoModbus("127.0.0.1", wago.port, timeout=1)
    p = modbus_point("%MW5", "INT")
    wago.mw[5] = 9
    try:
        assert (await client.read_points([p]))[p.key] == 9
        port = wago.port
        await wago.stop()
        with pytest.raises(WagoConnectionError):
            await client.read_points([p])
        wago2 = FakeWago()
        wago2.mw[5] = 11
        wago2.server = await asyncio.start_server(wago2._client, "127.0.0.1", port)
        try:
            assert (await client.read_points([p]))[p.key] == 11
        finally:
            await wago2.stop()
    finally:
        await client.close()


async def test_host_name_falls_back_to_ipv4(wago):
    """'localhost' may resolve to ::1 first; the fake (like many proxies) only listens on IPv4."""
    client = WagoModbus("localhost", wago.port)
    try:
        info = await client.device_info()
    finally:
        await client.close()
    assert info["item"] == 881


async def test_unknown_host_fails_fast():
    client = WagoModbus("nichtda.invalid", 502)
    with pytest.raises(WagoConnectionError):
        await client.device_info()
    await client.close()
