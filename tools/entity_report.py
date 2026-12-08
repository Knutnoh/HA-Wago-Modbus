"""Which entities would wago_sps create for an EXP file? Offline, without Home Assistant or a PLC.

    python tools/entity_report.py projekt.exp            # counts only
    python tools/entity_report.py projekt.exp --names    # plus one line per entity
"""
from __future__ import annotations

from collections import Counter
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "custom_components" / "wago_sps"))

from wago_core.discovery import discover  # noqa: E402
from wago_core.exp_parser import decode_bytes, parse_exp  # noqa: E402

LABELS = {
    "light": "Licht",
    "switch": "Schalter",
    "number": "Zahl",
    "sensor": "Sensor",
    "binary_sensor": "Binärsensor",
}


def main(argv: list[str]) -> int:
    if not argv:
        print(__doc__)
        return 2
    proj = parse_exp(decode_bytes(Path(argv[0]).read_bytes()))
    res = discover(proj)
    print(f"POUs: {len(proj.pous)}  GVL-Variablen: {len(proj.variables)}  E/A-Kanäle mit Namen: {len(proj.io_channels)}")
    print(f"{'Typ':<12} {'automatisch':>11} {'wählbar':>8}")
    for platform, c in res.counts().items():
        print(f"{LABELS.get(platform, platform):<12} {c['auto']:>11} {c['optional']:>8}")
    by_cat = Counter(e.category for e in res.entities)
    print("Kategorien:", ", ".join(f"{k}={v}" for k, v in sorted(by_cat.items())))
    lights = [e for e in res.entities if e.platform == "light"]
    print(f"Lichter mit Helligkeitswort: {sum('brightness' in e.points for e in lights)} von {len(lights)}")
    print(f"im Programm benutzt (wählbar): {sum(e.used and not e.auto for e in res.entities)}")
    print(f"Warnungen: {len(res.warnings)}")
    if "--names" in argv:
        for e in res.entities:
            pts = ", ".join(f"{r}={p.table}{p.address}" for r, p in e.points.items())
            print(f"{'A' if e.auto else '-'} {e.platform:<13} {e.name} [{e.floor or ''}] {pts}")
        for w in res.warnings:
            print("WARNUNG", w)
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
