"""Catalogue of the data points a device can use: read from the PLC (scan) and/or the CODESYS export.

Scan (Modbus, read only, WAGO 750-881 manual v1.1.2 ch. 12.2.5.4):
* 0x1022 / 0x1023  word-based (analog) outputs / inputs in the process image, in bits (/16 = words)
* 0x1024 / 0x1025  digital outputs / inputs in the process image, in bits
* 0x2030           one word per plugged module (first word = the controller). Digital modules carry a code:
                   bit 15 = digital, bits 8..14 = size in bits, bit 0 = input, bit 1 = output; analog modules
                   carry their item number (e.g. 459 for 750-459).
* In the word image (%IW/%QW) the analog words come first, the digital channels follow packed into words
  (WAGO process image rule), so digital input k is %IX(analog_words + k//16).(k%16).
* Flags: a configurable range of %MW (values read once) and the %MX bits inside the first words.
Without an export the points carry generic names ("Klemme 3 · Kanal 2"); with an export the variable
names and comments are added. No Home Assistant imports here.
"""
from __future__ import annotations

from dataclasses import asdict, dataclass, field
from typing import Any

from .addressing import COILS, REGS, make_ref, modbus_point, ref_point
from .exp_parser import ExpProject

REG_ANALOG_OUT = 0x1022
REG_ANALOG_IN = 0x1023
REG_DIGITAL_OUT = 0x1024
REG_DIGITAL_IN = 0x1025
REG_MODULES = 0x2030

SRC_PROJECT = "projekt"
SRC_SCAN = "scan"

DEFAULT_MARKER_WORDS = 128  # %MW0..%MW127 (2 requests)
DEFAULT_MARKER_BIT_WORDS = 32  # %MX0.0..%MX31.15 (bits of the first 32 words, no extra request)


@dataclass
class CatalogPoint:
    address: str  # IEC address, e.g. "%MX0.3"
    dtype: str  # BOOL, INT, WORD, REAL …
    name: str = ""  # variable name from the export
    comment: str = ""
    group: str = ""  # where it comes from: "Klemme 2 · 750-4xx 4 DI", "Merker", …
    source: str = SRC_SCAN
    value: Any = None  # value seen during the scan
    used: bool = False  # referenced by the PLC program (export only)

    @property
    def ref(self) -> str:
        return make_ref(self.address, self.dtype)

    @property
    def kind(self) -> str:
        return "bit" if self.dtype == "BOOL" else "num"

    @property
    def writable(self) -> bool:
        p = ref_point(self.ref)
        return bool(p and p.writable)

    def title(self) -> str:
        """Human name: comment / variable name / group."""
        return self.comment or self.name or self.group or self.address

    def label(self) -> str:
        parts = [self.address]
        if self.name:
            parts.append(self.name)
        if self.comment and self.comment != self.name:
            parts.append(self.comment)
        elif not self.name and self.group:
            parts.append(self.group)
        text = " · ".join(parts)
        if self.dtype not in ("BOOL", "INT"):
            text += f" [{self.dtype}]"
        if self.value is not None:
            v = self.value
            text += f" = {int(v) if isinstance(v, bool) else round(v, 2) if isinstance(v, float) else v}"
        return text

    def sort_key(self) -> tuple:
        # named points first, then I/O, then flags with a value, then the rest; inside by address
        rank = 0 if self.name else 1 if self.address[1] in "IQ" else 2 if self.value not in (None, 0, False) else 3
        return (rank, _addr_order(self.address))

    def to_dict(self) -> dict:
        return asdict(self)

    @classmethod
    def from_dict(cls, d: dict) -> "CatalogPoint":
        return cls(**{k: v for k, v in d.items() if k in cls.__dataclass_fields__})


def _addr_order(address: str) -> tuple:
    import re

    m = re.match(r"%([IQM])([XBWD])(\d+)(?:\.(\d+))?", address)
    if not m:
        return (9, 0, 0)
    area = "IQM".index(m.group(1))
    idx = int(m.group(3))
    word = idx // 2 if m.group(2) == "B" else 2 * idx if m.group(2) == "D" else idx
    return (area, word, int(m.group(4) or 0))


# ------------------------------------------------------------------------------------------ modules


def decode_module(code: int) -> dict[str, Any]:
    """One word of register 0x2030 -> {"digital", "bits", "input", "output", "item", "text"}."""
    if code & 0x8000:
        bits = (code >> 8) & 0x7F
        inp, out = bool(code & 1), bool(code & 2)
        kind = "DI" if inp and not out else "DO" if out and not inp else "DIO"
        return {"digital": True, "bits": bits, "input": inp, "output": out, "item": None,
                "text": f"{bits} {kind} (digital)"}
    return {"digital": False, "bits": 0, "input": False, "output": False, "item": code, "text": f"750-{code}"}


@dataclass
class IoLayout:
    analog_in_words: int = 0
    analog_out_words: int = 0
    digital_in_bits: int = 0
    digital_out_bits: int = 0
    modules: list[int] = field(default_factory=list)  # raw words of 0x2030 without the controller

    def to_dict(self) -> dict:
        return asdict(self)

    def describe(self) -> str:
        return (
            f"{len(self.modules)} Klemmen, {self.digital_in_bits} digitale Eingänge, {self.digital_out_bits} digitale "
            f"Ausgänge, {self.analog_in_words} Eingangsworte, {self.analog_out_words} Ausgangsworte"
        )


def io_points(layout: IoLayout) -> list[CatalogPoint]:
    """Generic points for the physical process image, with module/channel names where the order is known."""
    pts: list[CatalogPoint] = []
    di_mod: list[str] = []  # per digital input bit: module text
    do_mod: list[str] = []
    for pos, code in enumerate(layout.modules, start=1):
        m = decode_module(code)
        if not m["digital"]:
            continue
        for ch in range(m["bits"]):
            text = f"Klemme {pos} · {m['text']} · Kanal {ch + 1}"
            if m["input"]:
                di_mod.append(text)
            if m["output"]:
                do_mod.append(text)
    for k in range(layout.digital_in_bits):
        w, b = divmod(k, 16)
        group = di_mod[k] if k < len(di_mod) else f"Digitaler Eingang {k + 1}"
        pts.append(CatalogPoint(f"%IX{layout.analog_in_words + w}.{b}", "BOOL", group=group))
    for k in range(layout.digital_out_bits):
        w, b = divmod(k, 16)
        group = do_mod[k] if k < len(do_mod) else f"Digitaler Ausgang {k + 1}"
        pts.append(CatalogPoint(f"%QX{layout.analog_out_words + w}.{b}", "BOOL", group=group))
    for n in range(layout.analog_in_words):
        pts.append(CatalogPoint(f"%IW{n}", "INT", group=f"Analoger Eingang (Wort {n})"))
    for n in range(layout.analog_out_words):
        pts.append(CatalogPoint(f"%QW{n}", "INT", group=f"Analoger Ausgang (Wort {n})"))
    return pts


def marker_points(words: int, bit_words: int) -> list[CatalogPoint]:
    pts = [CatalogPoint(f"%MW{n}", "INT", group="Merkerwort") for n in range(words)]
    pts += [CatalogPoint(f"%MX{w}.{b}", "BOOL", group="Merkerbit") for w in range(bit_words) for b in range(16)]
    return pts


async def read_layout(client) -> IoLayout:
    """Process image sizes and module list (read only)."""
    layout = IoLayout()
    sizes = await client.read_raw(REGS, REG_ANALOG_OUT, 4)
    if sizes:
        ao, ai, do, di = sizes[:4]
        layout.analog_out_words, layout.analog_in_words = ao // 16, ai // 16
        layout.digital_out_bits, layout.digital_in_bits = do, di
    words = await client.read_raw(REGS, REG_MODULES, 65)
    if words is None:
        # the controller may refuse more words than modules are plugged: find the largest accepted count
        lo, hi = 0, 64
        while lo < hi:
            mid = (lo + hi + 1) // 2
            got = await client.read_raw(REGS, REG_MODULES, mid)
            if got is not None:
                lo, words = mid, got
            else:
                hi = mid - 1
    if words:
        mods = list(words[1:])
        while mods and mods[-1] == 0:
            mods.pop()
        layout.modules = mods
    return layout


async def read_values(client, points: list[CatalogPoint], word_swap: bool = False) -> None:
    """Fill ``value`` of the points (one block read per 125 registers / 2000 coils)."""
    mp = {p.ref: modbus_point(p.address, p.dtype) for p in points}
    values = await client.read_points([m for m in mp.values() if m is not None])
    for p in points:
        m = mp.get(p.ref)
        if m is not None and m.key in values:
            p.value = values[m.key]


async def scan(client, marker_words: int = DEFAULT_MARKER_WORDS, marker_bit_words: int = DEFAULT_MARKER_BIT_WORDS):
    """(layout, points with values) of the connected PLC. Only reads."""
    layout = await read_layout(client)
    pts = io_points(layout) + marker_points(marker_words, min(marker_bit_words, marker_words or marker_bit_words))
    await read_values(client, pts)
    return layout, pts


# ------------------------------------------------------------------------------------------ export


def project_points(project: ExpProject) -> list[CatalogPoint]:
    """Every variable of the export that has an address the integration can reach."""
    import re

    from .discovery import _comment_name, _used_names

    used = _used_names(project)
    out: dict[str, CatalogPoint] = {}
    for v in list(project.variables) + list(project.io_channels):
        if not v.address or v.constant or modbus_point(v.address, v.type) is None:
            continue
        cp = CatalogPoint(
            address=v.address.upper(),
            dtype=v.type.upper(),
            name=v.name,
            comment=_comment_name(v),
            group=v.gvl or ("SPS-Konfiguration" if re.match(r"^%[IQ]", v.address, re.I) else ""),
            source=SRC_PROJECT,
            used=v.name.upper() in used,
        )
        out.setdefault(cp.ref, cp)
    return list(out.values())


def merge(scanned: list[CatalogPoint], named: list[CatalogPoint]) -> list[CatalogPoint]:
    """Scan points with names from the export; points only in the export are kept as well."""
    by_ref = {p.ref: CatalogPoint(**asdict(p)) for p in scanned}
    for n in named:
        p = by_ref.get(n.ref)
        if p is None:
            by_ref[n.ref] = CatalogPoint(**asdict(n))
        else:
            p.name, p.comment, p.used, p.source = n.name, n.comment, n.used, SRC_PROJECT
            if n.group and not p.group.startswith("Klemme"):
                p.group = n.group
    return sorted(by_ref.values(), key=CatalogPoint.sort_key)
