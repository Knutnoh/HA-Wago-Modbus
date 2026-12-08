"""What does wago_sps offer for an EXP file? Offline, without Home Assistant or a PLC.

    python tools/entity_report.py projekt.exp            # counts only
    python tools/entity_report.py projekt.exp --names    # plus one line per data point and suggestion
"""
from __future__ import annotations

from collections import Counter
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "custom_components" / "wago_sps"))

from wago_core.catalog import project_points  # noqa: E402
from wago_core.devices import DEVICE_TYPES, suggest  # noqa: E402
from wago_core.discovery import discover  # noqa: E402
from wago_core.exp_parser import decode_bytes, parse_exp  # noqa: E402


def main(argv: list[str]) -> int:
    if not argv:
        print(__doc__)
        return 2
    proj = parse_exp(decode_bytes(Path(argv[0]).read_bytes()))
    named = project_points(proj)
    res = discover(proj)
    sugg = suggest(res, named)
    print(f"POUs: {len(proj.pous)}  GVL-Variablen: {len(proj.variables)}  E/A-Kanäle mit Namen: {len(proj.io_channels)}")
    areas = Counter(p.address[1] for p in named)
    print(f"Datenpunkte mit Namen: {len(named)} (Merker {areas['M']}, Eingänge {areas['I']}, Ausgänge {areas['Q']}),"
          f" schreibbar: {sum(p.writable for p in named)}")
    print("Gerätevorschläge:", ", ".join(f"{DEVICE_TYPES[t].label}: {n}" for t, n in Counter(s.type for s in sugg).items()) or "keine")
    print(f"Warnungen: {len(res.warnings)}")
    if "--names" in argv:
        for p in named:
            print(f"  {p.label()}{'  (schreibbar)' if p.writable else ''}")
        for s in sugg:
            print(f"V {s.summary()}" + (f" · {s.area_name}" if s.area_name else ""))
        for w in res.warnings:
            print("WARNUNG", w)
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
