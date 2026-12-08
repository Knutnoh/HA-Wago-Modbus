"""A tiny fake WAGO 750-881 Modbus TCP server for tests. Binds to 127.0.0.1 only.

Implements FC1 (read coils), FC3 (read holding registers), FC5, FC6, FC15, FC16 on the 750-881 map:
coils 0x3000-0x7FFF = %MX0.0-%MX1279.15 (shared memory with the flag words %MW, as on the real PLC),
registers 0x0000-0x00FF (%IW), 0x0200-0x02FF (%QW), 0x0300-0x03FF (PFC IN %IW256..), 0x1022-0x1025 (process
image sizes), 0x1031 (MAC), 0x2010-0x2012 (firmware/series/item), 0x2030 (module list, read as one block),
0x3000-0x5FFF (%MW); PFC IN bits %IX256.0.. as coils 0x2000-0x2FFF.
Other addresses answer with exception 2 (illegal data address).
Counts requests and connections so tests can check the integration's Modbus footprint.
"""
from __future__ import annotations

import asyncio
import struct


class FakeWago:
    def __init__(self) -> None:
        self.mw = [0] * 12288  # flag words %MW0..; %MX are bits inside them
        self.iw = [0] * 256
        self.qw = [0] * 256
        self.pfc_in = [0] * 256  # %IW256..%IW511
        # default node: 1x 750-459 (4 AI), 2x 4 DI, 1x 4 DO
        self.sizes = (0, 64, 4, 8)  # analog out bits, analog in bits, digital out bits, digital in bits
        self.modules = [881, 459, 0x8401, 0x8401, 0x8402]
        self.mac = (0x0030, 0xDE01, 0x0203)
        self.info = (0x000F, 750, 881)  # firmware index, series, item
        self.requests: list[tuple[int, int, int]] = []  # (fc, address, count)
        self.connections = 0
        self.max_parallel = 0
        self._open = 0
        self._writers: set = set()
        self.server: asyncio.base_events.Server | None = None
        self.port = 0

    # ------------------------------------------------------------------ memory helpers
    def set_mx(self, word: int, bit: int, value: bool) -> None:
        if value:
            self.mw[word] |= 1 << bit
        else:
            self.mw[word] &= ~(1 << bit) & 0xFFFF

    def get_mx(self, word: int, bit: int) -> bool:
        return bool((self.mw[word] >> bit) & 1)

    def _read_reg(self, addr: int) -> int | None:
        if 0 <= addr <= 0xFF:
            return self.iw[addr]
        if 0x200 <= addr <= 0x2FF:
            return self.qw[addr - 0x200]
        if 0x300 <= addr <= 0x3FF:
            return self.pfc_in[addr - 0x300]
        if 0x1022 <= addr <= 0x1025:
            return self.sizes[addr - 0x1022]
        if 0x1031 <= addr <= 0x1033:
            return self.mac[addr - 0x1031]
        if 0x2010 <= addr <= 0x2012:
            return self.info[addr - 0x2010]
        if 0x3000 <= addr <= 0x5FFF:
            return self.mw[addr - 0x3000]
        return None

    def _write_reg(self, addr: int, value: int) -> bool:
        if 0x3000 <= addr <= 0x5FFF:
            self.mw[addr - 0x3000] = value & 0xFFFF
            return True
        if 0 <= addr <= 0xFF:
            self.qw[addr] = value & 0xFFFF
            return True
        if 0x300 <= addr <= 0x3FF:
            self.pfc_in[addr - 0x300] = value & 0xFFFF
            return True
        return False

    @staticmethod
    def _coil_ok(addr: int) -> bool:
        return 0x2000 <= addr <= 0x2FFF or (0x3000 <= addr <= 0x7FFF and (addr - 0x3000) // 16 < 12288)

    def _bit_mem(self, addr: int) -> tuple[list[int], int, int]:
        mem, base = (self.pfc_in, 0x2000) if addr < 0x3000 else (self.mw, 0x3000)
        w, b = divmod(addr - base, 16)
        return mem, w, b

    def get_coil(self, addr: int) -> bool:
        mem, w, b = self._bit_mem(addr)
        return bool((mem[w] >> b) & 1)

    def set_coil(self, addr: int, value: bool) -> None:
        mem, w, b = self._bit_mem(addr)
        mem[w] = (mem[w] | (1 << b)) if value else (mem[w] & ~(1 << b) & 0xFFFF)

    # ------------------------------------------------------------------ protocol
    def handle(self, pdu: bytes) -> bytes:
        fc = pdu[0]

        def exc(code: int) -> bytes:
            return bytes([fc | 0x80, code])

        if fc in (1, 3):
            addr, cnt = struct.unpack(">HH", pdu[1:5])
            self.requests.append((fc, addr, cnt))
            if fc == 1:
                if cnt < 1 or cnt > 2000 or not all(self._coil_ok(a) for a in (addr, addr + cnt - 1)):
                    return exc(2)
                bits = [self.get_coil(a) for a in range(addr, addr + cnt)]
                out = bytearray((cnt + 7) // 8)
                for i, b in enumerate(bits):
                    if b:
                        out[i // 8] |= 1 << (i % 8)
                return bytes([1, len(out)]) + bytes(out)
            if cnt < 1 or cnt > 125:
                return exc(3)
            if addr == 0x2030:
                if cnt > len(self.modules):
                    return exc(2)
                return bytes([3, 2 * cnt]) + struct.pack(f">{cnt}H", *self.modules[:cnt])
            vals = [self._read_reg(a) for a in range(addr, addr + cnt)]
            if any(v is None for v in vals):
                return exc(2)
            return bytes([3, 2 * cnt]) + struct.pack(f">{cnt}H", *vals)
        if fc == 5:
            addr, val = struct.unpack(">HH", pdu[1:5])
            self.requests.append((fc, addr, 1))
            if not self._coil_ok(addr):
                return exc(2)
            self.set_coil(addr, val == 0xFF00)
            return pdu[:5]
        if fc == 6:
            addr, val = struct.unpack(">HH", pdu[1:5])
            self.requests.append((fc, addr, 1))
            return pdu[:5] if self._write_reg(addr, val) else exc(2)
        if fc == 16:
            addr, cnt, _n = struct.unpack(">HHB", pdu[1:6])
            vals = struct.unpack(f">{cnt}H", pdu[6 : 6 + 2 * cnt])
            self.requests.append((fc, addr, cnt))
            if not all(0x3000 <= a <= 0x5FFF for a in range(addr, addr + cnt)):
                return exc(2)
            for i, v in enumerate(vals):
                self._write_reg(addr + i, v)
            return pdu[:5]
        if fc == 15:
            addr, cnt, _n = struct.unpack(">HHB", pdu[1:6])
            data = pdu[6:]
            self.requests.append((fc, addr, cnt))
            for i in range(cnt):
                self.set_coil(addr + i, bool(data[i // 8] >> (i % 8) & 1))
            return pdu[:5]
        return exc(1)

    async def _client(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        self.connections += 1
        self._writers.add(writer)
        self._open += 1
        self.max_parallel = max(self.max_parallel, self._open)
        try:
            while True:
                head = await reader.readexactly(7)
                tid, pid, length, unit = struct.unpack(">HHHB", head)
                pdu = await reader.readexactly(length - 1)
                resp = self.handle(pdu)
                writer.write(struct.pack(">HHHB", tid, pid, len(resp) + 1, unit) + resp)
                await writer.drain()
        except (asyncio.IncompleteReadError, ConnectionError):
            pass
        finally:
            self._open -= 1
            self._writers.discard(writer)
            writer.close()

    async def start(self) -> "FakeWago":
        self.server = await asyncio.start_server(self._client, "127.0.0.1", 0)
        self.port = self.server.sockets[0].getsockname()[1]
        return self

    async def stop(self) -> None:
        if self.server:
            self.server.close()
            for w in list(self._writers):
                w.close()
            try:
                # the integration under test may still hold its connection (HA is torn down after this fixture)
                await asyncio.wait_for(self.server.wait_closed(), 2)
            except TimeoutError:
                pass
