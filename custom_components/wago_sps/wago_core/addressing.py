"""IEC address (%MX0.5, %MW200, %IX1.3 …) -> Modbus TCP access on a WAGO 750-881.

Source: WAGO 750-881 manual v1.1.2, chapter 12.2.4 "MODBUS Register Mapping" (tables 117-120):

* Register read (FC3/FC4): 0x0000-0x00FF = %IW0-%IW255 (physical inputs), 0x0100-0x01FF = %QW256-%QW511
  (PFC OUT), 0x0200-0x02FF = %QW0-%QW255 (physical outputs, read back), 0x0300-0x03FF = %IW256-%IW511
  (PFC IN), 0x3000-0x5FFF = %MW0-%MW12287 (flags), 0x6000-0x62FC = %IW512-%IW1275,
  0x7000-0x72FC = %QW512-%QW1275.
* Bit access (FC1/FC2/FC5/FC15): 0x3000-0x7FFF = %MX0.0-%MX1279.15. Physical digital channels are numbered
  by channel without the analog modules, so they are read here through the *register* image instead
  (%IXw.b = bit b of input register w), which does not depend on the module order.
* PFC IN area (%IW256-%IW511 / %IX256.0-%IX511.15): variables the PLC program reads and the fieldbus writes
  (registers 0x0300-0x03FF, bits 0x2000-0x2FFF, tables 118/120). Writable, like the flags.
  PFC OUT (%QW256-%QW511 / %QX256.0-%QX511.15, registers 0x0100, bits 0x1000) is written by the program: read only.
* Physical I/O is read only here: the PLC program rewrites its outputs every cycle.
* Limits per request: 125 registers, 2000 coils (register 0x1029, "TooManyRegisters/TooManyBits").

Flag word layout (CODESYS 2.3 on WAGO, little endian): %MBn is byte n%2 of %MW(n//2) (even = low byte),
%MDn covers %MW(2n) (low word) and %MW(2n+1) (high word).
"""
from __future__ import annotations

from dataclasses import dataclass
import re

FLAG_BASE = 0x3000  # 12288
PFC_IN_BITS = 0x2000  # %IX256.0
PFC_OUT_BITS = 0x1000  # %QX256.0
MAX_REGS_PER_READ = 125
MAX_COILS_PER_READ = 2000

# Modbus tables used by the integration
COILS = "coil"  # FC1 read / FC5 write
REGS = "reg"  # FC3 read / FC6, FC16 write

_ADDR_RE = re.compile(r"^%([IQM])([XBWD])(\d+)(?:\.(\d+))?$", re.I)

DTYPE_BITS = {
    "BOOL": 1,
    "BYTE": 8, "SINT": 8, "USINT": 8,
    "WORD": 16, "INT": 16, "UINT": 16,
    "DWORD": 32, "DINT": 32, "UDINT": 32, "REAL": 32,
}
SIGNED = {"SINT", "INT", "DINT"}


@dataclass(frozen=True)
class IecAddress:
    area: str  # I | Q | M
    size: str  # X | B | W | D
    index: int  # word / byte / dword number (for X: the word number)
    bit: int | None = None

    def __str__(self) -> str:
        return f"%{self.area}{self.size}{self.index}" + (f".{self.bit}" if self.bit is not None else "")


def parse_address(text: str) -> IecAddress | None:
    m = _ADDR_RE.match(text.strip())
    if not m:
        return None
    area, size, idx, bit = m.group(1).upper(), m.group(2).upper(), int(m.group(3)), m.group(4)
    if size == "X":
        if bit is None or not 0 <= int(bit) <= 15:
            return None
        return IecAddress(area, size, idx, int(bit))
    if bit is not None:
        return None
    return IecAddress(area, size, idx)


@dataclass(frozen=True)
class ModbusPoint:
    """Where a variable lives on the Modbus side.

    table   COILS or REGS
    address first coil / register
    count   number of registers (1 or 2); coils always 1
    bit     bit inside the (first) register for packed bits, else None
    byte    0 (low) / 1 (high) byte inside the register for 8-bit values, else None
    dtype   IEC type used to decode
    writable  whether the integration may write it (flags %M… and the PFC IN variables %IW/%IX256…511)
    """

    table: str
    address: int
    count: int
    dtype: str
    bit: int | None = None
    byte: int | None = None
    writable: bool = False

    @property
    def key(self) -> str:
        extra = f".{self.bit}" if self.bit is not None else f"b{self.byte}" if self.byte is not None else ""
        return f"{self.table}{self.address}{extra}:{self.dtype}:{self.count}"


def _input_word_register(n: int) -> int | None:
    if 0 <= n <= 255:
        return n
    if 256 <= n <= 511:
        return 0x0300 + (n - 256)
    if 512 <= n <= 1275:
        return 0x6000 + (n - 512)
    return None


def _output_word_register(n: int) -> int | None:
    if 0 <= n <= 255:
        return 0x0200 + n
    if 256 <= n <= 511:
        return 0x0100 + (n - 256)
    if 512 <= n <= 1275:
        return 0x7000 + (n - 512)
    return None


def _flag_word_register(n: int) -> int | None:
    return FLAG_BASE + n if 0 <= n <= 12287 else None


def modbus_point(address: str | IecAddress, dtype: str) -> ModbusPoint | None:
    """Modbus location of a variable declared ``AT <address> : <dtype>``; None if not reachable/supported."""
    a = parse_address(address) if isinstance(address, str) else address
    dtype = dtype.upper()
    if a is None or dtype not in DTYPE_BITS:
        return None
    word_reg = {"I": _input_word_register, "Q": _output_word_register, "M": _flag_word_register}[a.area]
    # flags and the PFC IN variables (%IW256..511) may be written; physical I/O and PFC OUT are read only
    word_no = a.index // 2 if a.size == "B" else 2 * a.index if a.size == "D" else a.index
    writable = a.area == "M" or (a.area == "I" and 256 <= word_no <= 511)
    if a.size == "X":
        if dtype != "BOOL":
            return None
        if a.area == "M":
            if a.index > 1279:
                return None
            return ModbusPoint(COILS, FLAG_BASE + 16 * a.index + a.bit, 1, "BOOL", writable=True)
        if 256 <= a.index <= 511:
            base = PFC_IN_BITS if a.area == "I" else PFC_OUT_BITS
            return ModbusPoint(COILS, base + 16 * (a.index - 256) + a.bit, 1, "BOOL", writable=writable)
        reg = word_reg(a.index)
        return None if reg is None else ModbusPoint(REGS, reg, 1, "BOOL", bit=a.bit)
    bits = DTYPE_BITS[dtype]
    if a.size == "B":
        if bits != 8:
            return None
        reg = word_reg(a.index // 2)
        return None if reg is None else ModbusPoint(REGS, reg, 1, dtype, byte=a.index % 2, writable=writable)
    if a.size == "W":
        reg = word_reg(a.index)
        if reg is None or bits > 16:
            return None
        if bits == 8:  # e.g. "AT %MW402 : SINT" -> low byte of the word
            return ModbusPoint(REGS, reg, 1, dtype, byte=0, writable=writable)
        return ModbusPoint(REGS, reg, 1, dtype, writable=writable)
    if a.size == "D":
        reg = word_reg(2 * a.index)
        reg2 = word_reg(2 * a.index + 1)
        if reg is None or reg2 != reg + 1:
            return None
        if bits == 32:
            return ModbusPoint(REGS, reg, 2, dtype, writable=writable)
        if bits == 16:
            return ModbusPoint(REGS, reg, 1, dtype, writable=writable)
        return None
    return None


def comment_address(comments: list[str]) -> int | None:
    """The Modbus address the user wrote into a comment ("Modbusadresse 12293"), if any."""
    for c in comments:
        m = re.match(r"^\s*Modbus\s*-?\s*adress?e\s*:?\s*(\d+)\s*$", c, re.I)
        if m:
            return int(m.group(1))
    return None


# --------------------------------------------------------------------------------------- decoding


def _to_signed(v: int, bits: int) -> int:
    return v - (1 << bits) if v & (1 << (bits - 1)) else v


def decode(point: ModbusPoint, regs: list[int] | None = None, coil: bool | None = None, word_swap: bool = False):
    """Value of a point from raw coils/registers (registers as unsigned 16-bit values)."""
    import struct

    if point.table == COILS:
        return bool(coil)
    assert regs is not None
    if point.bit is not None:
        return bool((regs[0] >> point.bit) & 1)
    dt = point.dtype
    if point.byte is not None:
        v = (regs[0] >> (8 * point.byte)) & 0xFF
        return _to_signed(v, 8) if dt in SIGNED else v
    if point.count == 1:
        v = regs[0] & 0xFFFF
        return _to_signed(v, 16) if dt in SIGNED else v
    lo, hi = (regs[1], regs[0]) if word_swap else (regs[0], regs[1])
    raw = ((hi & 0xFFFF) << 16) | (lo & 0xFFFF)
    if dt == "REAL":
        return struct.unpack("<f", struct.pack("<I", raw))[0]
    return _to_signed(raw, 32) if dt in SIGNED else raw


def encode(point: ModbusPoint, value, current_word: int | None = None, word_swap: bool = False) -> list[int]:
    """Registers to write for ``value``. 8-bit values need the current word (read-modify-write)."""
    import struct

    dt = point.dtype
    if point.byte is not None:
        v = int(value) & 0xFF
        cur = current_word or 0
        shift = 8 * point.byte
        return [(cur & ~(0xFF << shift) & 0xFFFF) | (v << shift)]
    if point.count == 1:
        return [int(value) & 0xFFFF]
    if dt == "REAL":
        raw = struct.unpack("<I", struct.pack("<f", float(value)))[0]
    else:
        raw = int(value) & 0xFFFFFFFF
    lo, hi = raw & 0xFFFF, (raw >> 16) & 0xFFFF
    return [hi, lo] if word_swap else [lo, hi]


def value_range(dtype: str) -> tuple[float, float]:
    dtype = dtype.upper()
    bits = DTYPE_BITS.get(dtype, 16)
    if dtype == "REAL":
        return (-1e9, 1e9)
    if dtype in SIGNED:
        return (-(1 << (bits - 1)), (1 << (bits - 1)) - 1)
    return (0, (1 << bits) - 1)


DEFAULT_DTYPE = {"X": "BOOL", "B": "BYTE", "W": "INT", "D": "REAL"}


def parse_ref(text: str) -> tuple[str, str] | None:
    """'%MW20' / '%MD5:DINT' / '%MX1.2 : BOOL' -> (address, dtype); None if not usable on the WAGO."""
    raw = (text or "").strip()
    addr, _, dtype = raw.partition(":")
    a = parse_address(addr)
    if a is None:
        return None
    dtype = (dtype.strip() or DEFAULT_DTYPE[a.size]).upper()
    if modbus_point(a, dtype) is None:
        return None
    return str(a), dtype


def ref_point(ref: str) -> ModbusPoint | None:
    parsed = parse_ref(ref)
    return None if parsed is None else modbus_point(*parsed)


def make_ref(address: str, dtype: str) -> str:
    return f"{address}:{dtype.upper()}"
