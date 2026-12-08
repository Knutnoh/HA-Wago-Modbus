"""Modbus TCP access to the WAGO with as few requests and connections as possible.

* exactly one TCP connection per config entry, all requests serialised by one asyncio.Lock
  (the 750-881 accepts only a few Modbus TCP connections, and other clients or a Modbus proxy use some)
* points are grouped into block reads (FC1 coils, FC3 registers) of at most 125 registers / 2000 coils,
  neighbouring blocks are merged when the gap is small
* a block that fails with an exception response marks only its own points as unavailable
No Home Assistant imports here.
"""
from __future__ import annotations

import asyncio
import inspect
import logging
from dataclasses import dataclass
from typing import Any, Iterable

from .addressing import COILS, MAX_COILS_PER_READ, MAX_REGS_PER_READ, REGS, ModbusPoint, decode, encode

_LOGGER = logging.getLogger(__name__)


@dataclass(frozen=True)
class ReadBlock:
    table: str
    start: int
    count: int


def plan_reads(points: Iterable[ModbusPoint], max_gap: int | None = None) -> list[ReadBlock]:
    """Minimal list of block reads covering all points.

    By default neighbouring points are merged as long as the block stays within the request limit
    (one request for 125 registers costs about as much as one for a single register). ``max_gap=0`` only
    merges directly adjacent points; that plan is used as fallback when a merged block is refused.
    """
    spans: dict[str, list[tuple[int, int]]] = {COILS: [], REGS: []}
    for p in points:
        spans[p.table].append((p.address, p.address + p.count - 1))
    blocks: list[ReadBlock] = []
    for table, items in spans.items():
        limit = MAX_COILS_PER_READ if table == COILS else MAX_REGS_PER_READ
        gap = limit if max_gap is None else max_gap
        start = end = None
        for a, b in sorted(set(items)):
            if start is None:
                start, end = a, b
            elif a - end - 1 <= gap and max(b, end) - start + 1 <= limit:
                end = max(end, b)
            else:
                blocks.append(ReadBlock(table, start, end - start + 1))
                start, end = a, b
        if start is not None:
            blocks.append(ReadBlock(table, start, end - start + 1))
    return blocks


class WagoConnectionError(Exception):
    """The PLC (or proxy) could not be reached."""


class WagoModbus:
    """Single shared Modbus TCP client for one WAGO controller."""

    def __init__(self, host: str, port: int = 502, unit_id: int = 1, timeout: float = 3.0, word_swap: bool = False):
        self.host = host
        self.port = port
        self.unit_id = unit_id
        self.timeout = timeout
        self.word_swap = word_swap
        self._client = None
        self._unit_kw: str | None = None
        self._lock = asyncio.Lock()
        self.failed_blocks: set[ReadBlock] = set()
        self._split: set[ReadBlock] = set()

    # ----------------------------------------------------------------------------- connection
    async def _ensure(self):
        from pymodbus.client import AsyncModbusTcpClient

        if self._client is not None and self._client.connected:
            return self._client
        if self._client is None:
            # host names (e.g. a proxy add-on) may resolve to IPv6 first while the server only listens on IPv4:
            # try every address, remember the one that answers
            last = None
            for addr in await self._addresses():
                client = AsyncModbusTcpClient(addr, port=self.port, timeout=self.timeout, retries=1)
                if await client.connect():
                    params = inspect.signature(client.read_coils).parameters
                    self._unit_kw = "device_id" if "device_id" in params else "slave"
                    self._client = client
                    return client
                client.close()  # no reconnect loop in the background
                last = addr
            raise WagoConnectionError(f"Keine Verbindung zu {self.host}:{self.port}" + (f" ({last})" if last else ""))
        ok = await self._client.connect()
        if not ok:
            self._client.close()
            self._client = None
            raise WagoConnectionError(f"Keine Verbindung zu {self.host}:{self.port}")
        return self._client

    async def _addresses(self) -> list[str]:
        import socket

        try:
            infos = await asyncio.get_running_loop().getaddrinfo(self.host, self.port, type=socket.SOCK_STREAM)
        except OSError as err:
            raise WagoConnectionError(f"{self.host} nicht auflösbar: {err}") from err
        out: list[str] = []
        for fam, *_rest, sockaddr in sorted(infos, key=lambda i: i[0] != socket.AF_INET):  # IPv4 first
            if sockaddr[0] not in out:
                out.append(sockaddr[0])
        return out

    async def close(self) -> None:
        async with self._lock:
            if self._client is not None:
                self._client.close()
                self._client = None

    def _kw(self) -> dict[str, Any]:
        return {self._unit_kw or "device_id": self.unit_id}

    async def _call(self, fn: str, *args, **kwargs):
        try:
            client = await self._ensure()
            res = await getattr(client, fn)(*args, **kwargs, **self._kw())
        except WagoConnectionError:
            raise
        except Exception as err:  # pymodbus raises ConnectionException/ModbusIOException
            if self._client is not None:
                self._client.close()
            raise WagoConnectionError(f"{fn} fehlgeschlagen: {err}") from err
        return res

    # ----------------------------------------------------------------------------- reading
    async def read_block(self, block: ReadBlock) -> list | None:
        """Raw values of a block, or None when the device answered with an exception (e.g. illegal address)."""
        if block.table == COILS:
            res = await self._call("read_coils", block.start, count=block.count)
            return None if res.isError() else list(res.bits[: block.count])
        res = await self._call("read_holding_registers", block.start, count=block.count)
        return None if res.isError() else list(res.registers[: block.count])

    async def read_points(self, points: Iterable[ModbusPoint]) -> dict[str, Any]:
        """{point.key: value} for all points; points of failed blocks are left out."""
        pts = list({p.key: p for p in points}.values())
        out: dict[str, Any] = {}
        def inside(p: ModbusPoint, b: ReadBlock) -> bool:
            return p.table == b.table and b.start <= p.address and p.address + p.count <= b.start + b.count

        def take(block: ReadBlock, raw: list) -> None:
            for p in pts:
                if inside(p, block):
                    off = p.address - block.start
                    if p.table == COILS:
                        out[p.key] = decode(p, coil=raw[off])
                    else:
                        out[p.key] = decode(p, regs=raw[off : off + p.count], word_swap=self.word_swap)

        async with self._lock:
            todo = [b for b in plan_reads(pts) if b not in self._split]
            for b in self._split:
                if any(inside(p, b) for p in pts):
                    todo.extend(plan_reads([p for p in pts if inside(p, b)], max_gap=0))
            for block in todo:
                raw = await self.read_block(block)
                if raw is not None:
                    self.failed_blocks.discard(block)
                    take(block, raw)
                    continue
                parts = plan_reads([p for p in pts if inside(p, block)], max_gap=0)
                if len(parts) > 1:
                    # a merged block crossed an unmapped gap: read its pieces from now on
                    self._split.add(block)
                    for part in parts:
                        raw = await self.read_block(part)
                        if raw is not None:
                            take(part, raw)
                        else:
                            self._report_failed(part)
                else:
                    self._report_failed(block)
        return out

    def _report_failed(self, block: ReadBlock) -> None:
        if block not in self.failed_blocks:
            _LOGGER.warning("WAGO %s: %s %s..%s nicht lesbar", self.host, block.table, block.start, block.start + block.count - 1)
        self.failed_blocks.add(block)

    # ----------------------------------------------------------------------------- writing
    async def write_point(self, point: ModbusPoint, value) -> None:
        if not point.writable:
            raise ValueError("Physische E/A sind in Home Assistant nur lesbar")
        async with self._lock:
            if point.table == COILS:
                res = await self._call("write_coil", point.address, bool(value))
            elif point.byte is not None:
                # 8-bit flag inside a word: read-modify-write under the lock
                cur = await self._call("read_holding_registers", point.address, count=1)
                if cur.isError():
                    raise WagoConnectionError(f"Register {point.address} nicht lesbar")
                regs = encode(point, value, current_word=cur.registers[0])
                res = await self._call("write_register", point.address, regs[0])
            elif point.count == 1:
                res = await self._call("write_register", point.address, encode(point, value)[0])
            else:
                res = await self._call("write_registers", point.address, encode(point, value, word_swap=self.word_swap))
            if res.isError():
                raise WagoConnectionError(f"Schreiben auf {point.table} {point.address} abgelehnt: {res}")

    async def write_sequence(self, items: list[tuple[ModbusPoint, Any]]) -> None:
        for p, v in items:
            await self.write_point(p, v)

    async def read_raw(self, table: str, start: int, count: int) -> list | None:
        """One block read under the lock (used by the scan); None on an exception response."""
        async with self._lock:
            return await self.read_block(ReadBlock(table, start, count))

    # ----------------------------------------------------------------------------- device info
    async def device_info(self) -> dict[str, Any]:
        """Series/item number, firmware and MAC from the WAGO info registers (read only).

        0x2010 firmware index, 0x2011 series (750), 0x2012 item (881), 0x1031 MAC (3 words).
        Missing values (e.g. a proxy that only forwards some ranges) are left out.
        """
        info: dict[str, Any] = {}
        async with self._lock:
            res = await self._call("read_holding_registers", 0x2010, count=3)
            if not res.isError():
                info["firmware"], info["series"], info["item"] = res.registers[:3]
            res = await self._call("read_holding_registers", 0x1031, count=3)
            if not res.isError():
                mac = b"".join(r.to_bytes(2, "big") for r in res.registers[:3])
                info["mac"] = ":".join(f"{b:02x}" for b in mac)
        return info
