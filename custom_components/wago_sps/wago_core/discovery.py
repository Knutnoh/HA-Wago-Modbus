"""Turns a parsed CODESYS project into the list of Home Assistant entities it would create.

Rules
* Eltako dimmer instances (FB_Eltako_EUD12NPN_UC…) in CFC programs become **lights**: the flag bit wired to
  ``xLampenStatus`` (or ``xEIN_Schalter``) is the on/off coil, a flag word wired to ``iHelligkeit_pro``
  (or ``iSollwert_pro``, FB version 2) is the 0..100 % brightness register (-1 = unknown).
* Other flag variables (%M…) become switches (BOOL) and numbers (8/16/32-bit integers). They are offered
  only; the user enables them in the options flow.
* REAL flags (%MD) become sensors; enabled automatically when the program uses the variable.
* Physical I/O (%I…/%Q…) becomes read-only binary sensors / sensors, offered only.
No Home Assistant imports here.
"""
from __future__ import annotations

from dataclasses import asdict, dataclass, field
import re

from .addressing import COILS, ModbusPoint, comment_address, modbus_point, parse_address
from .exp_parser import ExpProject, Variable, parse_cfc, pou_pins, strip_comments

ELTAKO_RE = re.compile(r"^FB_ELTAKO_EUD12NPN_UC(_\d+)?$", re.I)

# Pin order of the known versions, used when the FB itself is not part of the export (library).
FALLBACK_PINS: dict[str, tuple[list[str], list[str]]] = {
    "FB_ELTAKO_EUD12NPN_UC_2": (
        ["xEIN_Taster", "xEIN_Schalter", "xHand_Reset", "iSollwert_pro", "rmaxDimmerZeit_in_sec"],
        ["xOUT", "xLampenStatus", "iHelligkeit_pro"],
    ),
    "FB_ELTAKO_EUD12NPN_UC_1": (
        ["xEIN_Taster", "Merker_in", "xEIN_BWM", "xHand_Reset", "xDimmen_aktiv", "xEIN_Schalter", "xAUS_Schalter",
         "diDimmerWert_in_pro", "rmaxDimmerZeit_in_sec", "uiSekunden", "uiMinuten", "uiStunden"],
        ["xOUT", "Merker_out", "xLampenStatus", "iAktion"],
    ),
}

FLOORS = {
    "KG": "Keller", "UG": "Untergeschoss", "EG": "Erdgeschoss", "OG": "Obergeschoss", "1OG": "1. Obergeschoss",
    "2OG": "2. Obergeschoss", "DG": "Dachgeschoss", "SPB": "Spitzboden", "AUSSEN": "Außen", "GARTEN": "Garten",
}

CAT_LIGHT = "light"
CAT_FLAG_BIT = "flag_bit"
CAT_FLAG_WORD = "flag_word"
CAT_FLAG_REAL = "flag_real"
CAT_INPUT = "input"
CAT_OUTPUT = "output"


@dataclass
class EntitySpec:
    key: str  # stable id inside the config entry (used for unique_id)
    platform: str  # light | switch | number | sensor | binary_sensor
    category: str
    name: str
    points: dict[str, ModbusPoint]  # role -> point ("state", "brightness", "value")
    auto: bool = False  # created without opt-in
    room: str | None = None
    floor: str | None = None
    variables: list[str] = field(default_factory=list)
    iec: list[str] = field(default_factory=list)
    comment: str = ""
    used: bool = False
    pou: str | None = None

    def label(self) -> str:
        """Short line for selection lists in the options flow."""
        addrs = ", ".join(f"{i} → {'Coil' if p.table == COILS else 'Reg'} {p.address}" for i, p in zip(self.iec, self.points.values()))
        flag = " · im Programm benutzt" if self.used else ""
        return f"{self.name} ({self.variables[0] if self.variables else ''}; {addrs}){flag}"

    def to_dict(self) -> dict:
        d = asdict(self)
        d["points"] = {k: asdict(p) for k, p in self.points.items()}
        return d

    @classmethod
    def from_dict(cls, d: dict) -> "EntitySpec":
        d = dict(d)
        d["points"] = {k: ModbusPoint(**p) for k, p in d["points"].items()}
        return cls(**d)


@dataclass
class DiscoveryResult:
    entities: list[EntitySpec]
    warnings: list[str]

    def by_key(self) -> dict[str, EntitySpec]:
        return {e.key: e for e in self.entities}

    def counts(self) -> dict[str, dict[str, int]]:
        """platform -> {"auto": n, "optional": m}"""
        out: dict[str, dict[str, int]] = {}
        for e in self.entities:
            c = out.setdefault(e.platform, {"auto": 0, "optional": 0})
            c["auto" if e.auto else "optional"] += 1
        return out


def pretty(name: str) -> str:
    """'Esszimmer_Ecke' -> 'Esszimmer Ecke'."""
    return re.sub(r"\s+", " ", name.replace("_", " ")).strip()


def floor_of(pou_name: str) -> str | None:
    m = re.match(r"^([A-Za-z0-9]+?)_", pou_name)
    if not m:
        return None
    return FLOORS.get(m.group(1).upper())


def _comment_name(v: Variable) -> str:
    # leave out "Modbusadresse 12293" and the generic channel texts of the PLC configuration ("Ch_1 Digital input")
    parts = [
        c for c in v.comments
        if comment_address([c]) is None and not re.match(r"^\s*Ch_\d+\s+(Digital|Analog)\b", c, re.I)
    ]
    text = " – ".join(p.strip() for p in parts if p.strip())
    text = re.sub(r"\s+schreiben\s*$", "", text, flags=re.I).strip()
    return text


def _used_names(project: ExpProject) -> set[str]:
    words: set[str] = set()
    for pou in project.pous.values():
        src = pou.declaration + "\n" + pou.body
        words.update(w.upper() for w in re.findall(r"[A-Za-z_][A-Za-z0-9_]*", strip_comments(src)))
    return words


def discover(project: ExpProject) -> DiscoveryResult:
    warnings: list[str] = []
    used = _used_names(project)
    # declared variables with an address (GVLs first, then named channels of the PLC configuration)
    addressed: dict[str, Variable] = {}
    for v in project.variables:
        if v.address and not v.constant:
            addressed.setdefault(v.name.upper(), v)
    for v in project.io_channels:
        addressed.setdefault(v.name.upper(), v)

    points: dict[str, ModbusPoint] = {}
    for up, v in addressed.items():
        p = modbus_point(v.address or "", v.type)
        if p is None:
            continue
        points[up] = p
        ca = comment_address(v.comments)
        if ca is not None and ca != p.address:
            warnings.append(f"{v.name}: Kommentar nennt Modbus {ca}, berechnet ist {p.address} ({v.address})")

    entities: list[EntitySpec] = []
    consumed: set[str] = set()

    # ---- Eltako dimmers in CFC programs
    for pou in project.pous.values():
        if not pou.is_cfc:
            continue
        els = parse_cfc(pou.body)
        for box in els.values():
            if box.type != "_BOX" or not ELTAKO_RE.match(box.typename or ""):
                continue
            fb = project.pous.get(box.typename.upper())
            ins, outs = pou_pins(fb) if fb else FALLBACK_PINS.get(box.typename.upper(), ([], []))
            if not ins and not outs:
                warnings.append(f"{pou.name}.{box.instance}: Anschlüsse von {box.typename} unbekannt")
                continue
            in_vars: dict[str, list[str]] = {}
            for i, (src, _idx) in enumerate(box.inputs):
                el = els.get(src)
                if el and el.type == "_INPUT" and i < len(ins) and el.text:
                    in_vars.setdefault(ins[i].upper(), []).append(el.text)
            out_vars: dict[str, list[str]] = {}
            for el in els.values():
                if el.type == "_OUTPUT" and el.text:
                    for src, idx in el.inputs:
                        if src == box.id and idx < len(outs):
                            out_vars.setdefault(outs[idx].upper(), []).append(el.text)

            def pick(cands: list[str], want_bit: bool) -> str | None:
                for name in cands:
                    p = points.get(name.upper())
                    v = addressed.get(name.upper())
                    if not p or not v or not p.writable:
                        continue
                    if want_bit and p.table == COILS:
                        return name
                    if not want_bit and p.table != COILS and p.count == 1 and p.byte is None and v.type in ("INT", "WORD", "UINT"):
                        return name
                return None

            state = pick(out_vars.get("XLAMPENSTATUS", []) + in_vars.get("XEIN_SCHALTER", []), True)
            bright = pick(out_vars.get("IHELLIGKEIT_PRO", []) + in_vars.get("ISOLLWERT_PRO", []), False)
            inst = box.instance or f"Dimmer_{box.id}"
            if not state:
                warnings.append(f"{pou.name}.{inst}: kein Merker-Bit an xLampenStatus/xEIN_Schalter, kein Licht angelegt")
                continue
            pts = {"state": points[state.upper()]}
            variables = [addressed[state.upper()].name]
            iec = [addressed[state.upper()].address or ""]
            if bright:
                pts["brightness"] = points[bright.upper()]
                variables.append(addressed[bright.upper()].name)
                iec.append(addressed[bright.upper()].address or "")
            consumed.update(n.upper() for n in variables)
            name = pretty(inst)
            entities.append(
                EntitySpec(
                    key=f"light:{pou.name.upper()}.{inst.upper()}",
                    platform="light",
                    category=CAT_LIGHT,
                    name=name,
                    points=pts,
                    auto=True,
                    room=name,
                    floor=floor_of(pou.name),
                    variables=variables,
                    iec=iec,
                    comment=f"{box.typename} in {pou.name}",
                    used=True,
                    pou=pou.name,
                )
            )

    # ---- everything else with an address
    for up, v in addressed.items():
        if up in consumed or up not in points:
            continue
        p = points[up]
        a = parse_address(v.address or "")
        is_used = up in used
        name = _comment_name(v) or pretty(v.name)
        common = dict(variables=[v.name], iec=[v.address or ""], comment=" ".join(v.comments), used=is_used)
        if a.area == "M":
            if p.table == COILS:
                entities.append(EntitySpec(f"switch:{up}", "switch", CAT_FLAG_BIT, name, {"value": p}, **common))
            elif p.dtype == "REAL":
                entities.append(EntitySpec(f"sensor:{up}", "sensor", CAT_FLAG_REAL, name, {"value": p}, auto=is_used, **common))
            else:
                entities.append(EntitySpec(f"number:{up}", "number", CAT_FLAG_WORD, name, {"value": p}, **common))
        else:
            cat = CAT_INPUT if a.area == "I" else CAT_OUTPUT
            platform = "binary_sensor" if p.dtype == "BOOL" else "sensor"
            entities.append(EntitySpec(f"{platform}:{up}", platform, cat, name, {"value": p}, **common))

    return DiscoveryResult(entities=entities, warnings=warnings)


def diff_keys(old: list[str], new: list[str]) -> tuple[list[str], list[str]]:
    """(added, removed) keys between two discoveries."""
    o, n = set(old), set(new)
    return sorted(n - o), sorted(o - n)
