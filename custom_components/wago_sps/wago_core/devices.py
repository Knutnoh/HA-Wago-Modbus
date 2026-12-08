"""Device types the user can create in the UI, and suggestions from a CODESYS export.

Suggestions are only a head start for any project: well-known function blocks (Eltako dimmer blocks) are
recognised by their wiring, everything else by German/English words in variable names and comments
("Licht", "light", "BWM", "motion", "Fenster", "window", "Rollo_…_Auf/Ab", "blind_…_up/down", …).
The user can always create any device by hand from the scanned data points.

A device = type + name + area + data points per role ("state" -> "%MX0.0:BOOL") + options.
Every device becomes one Home Assistant device with one main entity. No Home Assistant imports here.
"""
from __future__ import annotations

from dataclasses import asdict, dataclass, field
import re
from typing import Any

from .addressing import COILS, ModbusPoint, parse_ref, ref_point
from .catalog import CatalogPoint
from .discovery import DiscoveryResult, pretty


@dataclass(frozen=True)
class Role:
    key: str
    kind: str  # "bit" | "num"
    required: bool = True
    write: bool = False  # the integration writes it -> must be a flag / PFC IN variable


@dataclass(frozen=True)
class DeviceType:
    key: str
    label: str
    platform: str
    roles: tuple[Role, ...]
    options: tuple[str, ...] = ()


T_LICHT = "licht"
T_SCHALTER = "schalter"
T_BWM = "bwm"
T_KONTAKT = "kontakt"
T_BINAER = "binaer"
T_TEMPERATUR = "temperatur"
T_SENSOR = "sensor"
T_WERT = "wert"
T_HEIZUNG = "heizung"
T_JALOUSIE = "jalousie"
T_TUEROEFFNER = "tueroeffner"

DEVICE_TYPES: dict[str, DeviceType] = {
    t.key: t
    for t in (
        DeviceType(T_LICHT, "Licht (Schalten / Dimmen)", "light",
                   (Role("state", "bit", write=True), Role("brightness", "num", False, True))),
        DeviceType(T_SCHALTER, "Schalter / Steckdose / Pumpe", "switch", (Role("state", "bit", write=True),),
                   ("invertieren",)),
        DeviceType(T_BWM, "Bewegungsmelder / Präsenz", "binary_sensor", (Role("state", "bit"),), ("invertieren",)),
        DeviceType(T_KONTAKT, "Fenster- / Türkontakt", "binary_sensor", (Role("state", "bit"),),
                   ("geraeteklasse", "invertieren")),
        DeviceType(T_BINAER, "Zustand (an/aus, nur Anzeige)", "binary_sensor", (Role("state", "bit"),),
                   ("invertieren",)),
        DeviceType(T_TEMPERATUR, "Temperatur", "sensor", (Role("value", "num"),), ("faktor",)),
        DeviceType(T_SENSOR, "Messwert / Zähler (nur Anzeige)", "sensor", (Role("value", "num"),),
                   ("faktor", "einheit")),
        DeviceType(T_WERT, "Einstellwert (Zahl)", "number", (Role("value", "num", write=True),),
                   ("faktor", "einheit", "minimum", "maximum")),
        DeviceType(T_HEIZUNG, "Heizung / Raumregler", "climate",
                   (Role("setpoint", "num", write=True), Role("current", "num", False),
                    Role("enable", "bit", False, True), Role("valve", "bit", False)),
                   ("faktor", "minimum", "maximum")),
        DeviceType(T_JALOUSIE, "Jalousie / Rollladen", "cover",
                   (Role("up", "bit", write=True), Role("down", "bit", write=True), Role("stop", "bit", False, True),
                    Role("position", "num", False, True), Role("position_ist", "num", False)),
                   ("modus", "impuls_ms", "position_invertieren")),
        DeviceType(T_TUEROEFFNER, "Türöffner / Taster (Impuls)", "button", (Role("state", "bit", write=True),),
                   ("impuls_ms",)),
    )
}

DEFAULT_OPTIONS: dict[str, Any] = {
    "invertieren": False,
    "geraeteklasse": "window",
    "faktor": 1.0,
    "einheit": "",
    "minimum": None,
    "maximum": None,
    "modus": "impuls",
    "impuls_ms": 500,
    "position_invertieren": False,
}


@dataclass
class DeviceSpec:
    id: str
    type: str
    name: str
    roles: dict[str, str]  # role -> "%MX0.0:BOOL"
    area_id: str | None = None  # chosen in the UI
    area_name: str | None = None  # suggested from the export (room); HA creates the area if needed
    options: dict[str, Any] = field(default_factory=dict)

    @property
    def dtype(self) -> DeviceType:
        return DEVICE_TYPES[self.type]

    def opt(self, key: str) -> Any:
        v = self.options.get(key)
        return DEFAULT_OPTIONS.get(key) if v is None else v

    def points(self) -> dict[str, ModbusPoint]:
        out = {}
        for role, ref in self.roles.items():
            if ref and (p := ref_point(ref)) is not None:
                out[role] = p
        return out

    def to_dict(self) -> dict:
        return asdict(self)

    @classmethod
    def from_dict(cls, d: dict) -> "DeviceSpec":
        return cls(**{k: v for k, v in d.items() if k in cls.__dataclass_fields__})

    def summary(self) -> str:
        refs = ", ".join(r.split(":")[0] for r in self.roles.values() if r)
        return f"{self.name} – {DEVICE_TYPES[self.type].label} ({refs})"


def validate(dtype: DeviceType, roles: dict[str, str]) -> tuple[dict[str, str], dict[str, str]]:
    """(normalised roles, errors per role). Errors are translation keys."""
    clean: dict[str, str] = {}
    errors: dict[str, str] = {}
    for r in dtype.roles:
        raw = (roles.get(r.key) or "").strip()
        if not raw:
            if r.required:
                errors[r.key] = "required"
            continue
        parsed = parse_ref(raw)
        if parsed is None:
            errors[r.key] = "invalid_address"
            continue
        ref = f"{parsed[0]}:{parsed[1]}"
        p = ref_point(ref)
        if (r.kind == "bit") != (parsed[1] == "BOOL"):
            errors[r.key] = "wrong_kind_bit" if r.kind == "bit" else "wrong_kind_num"
        elif r.write and not p.writable:
            errors[r.key] = "not_writable"
        else:
            clean[r.key] = ref
    return clean, errors


# ------------------------------------------------------------------------------------------ suggestions

# name/comment patterns (German and English); the first matching type whose first role fits the point wins
_PATTERNS: list[tuple[str, str]] = [
    (T_TUEROEFFNER, r"t(ue|ü)r_?(ö|oe)ffner|door_?opener|summer|buzzer|gate_?open"),
    (T_BWM, r"bwm|bewegung|pr(ae|ä)senz|motion|\bpir\b|occupancy"),
    (T_KONTAKT, r"fenster|window|t(ue|ü)r_?kontakt|door_?contact|reed|kontakt"),
    (T_HEIZUNG, r"heiz\w*_?soll|soll\w*_?(temp|heiz)|setpoint|raum_?soll"),
    (T_TEMPERATUR, r"temp"),
    (T_LICHT, r"licht|lampe|leuchte|beleuchtung|light|lamp"),
    (T_SCHALTER, r"steckdose|socket|outlet|pumpe|pump|l(ue|ü)fter|ventilator|\bfan\b"),
]
_COVER_RE = re.compile(
    r"^(?P<base>.*?(rollo|roll_?lade|rollade|jalousie|raff|markise|beschattung|blind|shutter|awning|shade).*?)[_ ]?"
    r"(?P<dir>auf|ab|hoch|runter|oben|unten|stop|stopp|up|down|open|close)$",
    re.I,
)
_UP = ("auf", "hoch", "oben", "up", "open")
_DOWN = ("ab", "runter", "unten", "down", "close")


def _slug(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", "_", text.lower()).strip("_")


def suggest(discovery: DiscoveryResult | None, points: list[CatalogPoint]) -> list[DeviceSpec]:
    """Devices that look obvious from the export: Eltako dimmers, motion detectors, contacts, blinds, …"""
    out: list[DeviceSpec] = []
    taken: set[str] = set()
    if discovery is not None:
        for e in discovery.entities:
            if e.platform != "light":
                continue
            roles = {r: f"{iec}:{p.dtype}" for (r, p), iec in zip(e.points.items(), e.iec)}
            out.append(DeviceSpec(id=e.key, type=T_LICHT, name="Licht", roles=roles, area_name=e.room))
            taken.update(r.split(":")[0].upper() for r in roles.values())

    named = [p for p in points if p.name and p.address not in taken]
    # blinds: pairs of bits "<name>_Auf" / "<name>_Ab"
    covers: dict[str, dict[str, CatalogPoint]] = {}
    for p in named:
        if p.kind != "bit":
            continue
        m = _COVER_RE.match(p.name)
        if m:
            d = m.group("dir").lower()
            role = "up" if d in _UP else "down" if d in _DOWN else "stop"
            covers.setdefault(m.group("base").rstrip("_ "), {})[role] = p
    for base, parts in covers.items():
        if "up" in parts and "down" in parts and all(x.writable for x in parts.values()):
            out.append(DeviceSpec(id=f"jalousie:{_slug(base)}", type=T_JALOUSIE, name=pretty(base),
                                  roles={r: x.ref for r, x in parts.items()}))
            taken.update(x.address for x in parts.values())

    for p in named:
        if p.address in taken:
            continue
        text = f"{p.name} {p.comment}"
        for t, pat in _PATTERNS:
            if not re.search(pat, text, re.I):
                continue
            dt = DEVICE_TYPES[t]
            role = dt.roles[0]
            if role.kind != p.kind or (role.write and not p.writable):
                continue
            out.append(DeviceSpec(id=f"{t}:{_slug(p.name)}", type=t, name=pretty(p.comment or p.name),
                                  roles={role.key: p.ref}))
            taken.add(p.address)
            break
    return out


def point_options(points: list[CatalogPoint], kind: str, write: bool) -> list[CatalogPoint]:
    return [p for p in points if p.kind == kind and (p.writable or not write)]


def is_coil(ref: str) -> bool:
    p = ref_point(ref)
    return bool(p and p.table == COILS)
