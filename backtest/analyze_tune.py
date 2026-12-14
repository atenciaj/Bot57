#!/usr/bin/env python3
"""Lee los CSV de tune57.py y aplica el criterio fijado de promoción.

Niveles:
  A(confirmada)  : avgR_tr >= base_tr + 0.03  y  avgR_te >= base_te + 0.02
                   con n_tr>=100, n_te>=50, mpos_tr>=4 y ddR_te <= 2*base_dd
  B(prometedora) : mejora solo en train (se descarta como palanca; solo se anota)

Salida: tabla por etapa + results/finalistas.json con las combinaciones a validar
(parejas y tríos de palancas A compatibles entre sí).
"""
from __future__ import annotations

import csv
import itertools
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
RES = ROOT / "results"

STAGE_FILES = ["tune57_sel.csv", "tune57_gest.csv", "tune57_ctx.csv"]


def load(path):
    rows = {}
    with open(path, newline="", encoding="utf-8") as fh:
        for r in csv.DictReader(fh):
            for k in list(r):
                if k not in ("id", "mpos_tr", "mpos_te"):
                    r[k] = float(r[k])
            rows[r["id"]] = r
    return rows


def main():
    all_rows = {}
    base = None
    for f in STAGE_FILES:
        p = RES / f
        if not p.exists():
            print(f"(falta {f}: etapa no ejecutada)")
            continue
        d = load(p)
        if "base" in d:
            base = d["base"]
        all_rows[f] = d
    if base is None:
        print("sin fila base, abortando")
        return 1
    print(f"BASE  n_tr={base['n_tr']:.0f} avgR_tr={base['avgR_tr']:+.3f} | "
          f"n_te={base['n_te']:.0f} avgR_te={base['avgR_te']:+.3f} "
          f"IC95te=[{base['ic_lo_te']:+.3f},{base['ic_hi_te']:+.3f}] dd={base['ddR_te']:.1f} "
          f"mpos {base['mpos_tr']} / {base['mpos_te']}\n")

    A, B = [], []
    for f, d in all_rows.items():
        print(f"=== {f}")
        for cid, r in d.items():
            if cid == "base":
                continue
            dtr = r["avgR_tr"] - base["avgR_tr"]
            dte = r["avgR_te"] - base["avgR_te"]
            ok = (dtr >= 0.03 and dte >= 0.02 and r["n_tr"] >= 100 and r["n_te"] >= 50
                  and r["mpos_tr"] >= 4 and r["ddR_te"] <= 2 * base["ddR_te"] + 1e-9)
            tag = "A" if ok else ("B" if dtr >= 0.03 else ".")
            if tag == "A":
                A.append((cid, f, r))
            elif tag == "B":
                B.append((cid, f, r))
            print(f"  {tag} {cid:14s} Δtr {dtr:+.3f} Δte {dte:+.3f} | n {r['n_tr']:.0f}/{r['n_te']:.0f}"
                  f" avgR_te {r['avgR_te']:+.3f} dd {r['ddR_te']:.1f} mpos {r['mpos_tr']}/{r['mpos_te']}")
        print()

    print(f"PALANCAS CONFIRMADAS (A): {[x[0] for x in A]}")
    print(f"SOLO TRAIN (B, descartadas): {[x[0] for x in B]}")
    if not A:
        print("\nNinguna palanca supera el criterio → la base es la mejor configuración medida.")
        (RES / "finalistas.json").write_text(json.dumps(
            [{"id": "base", "over": {"max_cost_r": 0.25}, "flags": {"use_partial": False}}], indent=1),
            encoding="utf-8")
        return 0

    # combinaciones: parejas y tríos de palancas A, sin tocar el mismo parámetro dos veces
    import tune57 as T
    def cells_of(stage):
        return {c["id"]: c for c in T.STAGES[stage]()}

    def over_of(cid):
        for f, d in all_rows.items():
            if cid in d:
                st = Path(f).stem.split("_")[1]
                c = cells_of(st).get(cid)
                return c["over"], c["flags"]
        return {}, {}

    spec = [{"id": "base", "over": {"max_cost_r": 0.25}, "flags": {"use_partial": False}}]
    items = []
    for cid, f, r in A:
        o, fl = over_of(cid)
        items.append((cid, o, fl))
    for k in (2, 3):
        for combo in itertools.combinations(items, k):
            ov, fl, nm = {}, {}, "+".join(c[0] for c in combo)
            conflict = False
            for cid, o, f2 in combo:
                for key in o:
                    if key in ov and ov[key] != o[key]:
                        conflict = True
                ov.update(o)
                fl.update(f2)
            if conflict:
                continue
            spec.append({"id": nm, "over": ov, "flags": fl})
    (RES / "finalistas.json").write_text(json.dumps(spec, indent=1), encoding="utf-8")
    print(f"\n→ {len(spec)} configuraciones en results/finalistas.json (base + {len(items)} palancas + combos)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
