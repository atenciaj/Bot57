#!/usr/bin/env python3
"""Barrido de configuraciones sobre los datos ya descargados.

Carga los 12 meses una vez y evalúa variantes de stop/RR, con y sin parcial,
más el control de niveles aleatorios. Todo in-process.
"""
from __future__ import annotations

import json
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))
import backtest57 as bt  # noqa: E402

BASE = ROOT.parent / "config.json"


def cfg(**kw) -> dict:
    c = json.loads(BASE.read_text(encoding="utf-8"))
    for k, v in dict(stop_buffer_pct=0.08, min_zone_buckets=2, min_zone_score=5.0,
                     target_max_distance_pct=3.5, limit_approach_pct=0.6,
                     max_distance_pct=2.0, min_range_pct=0.4, max_trades_day=4,
                     equity=500.0, risk_per_trade_pct=0.5, max_notional_per_side=500.0,
                     max_cost_r=0.35, pool_dedup_pct=0.25, pool_dedup_hours=24).items():
        c.setdefault(k, v)
    c.update(kw)
    return c


def linea(nombre: str, st: dict) -> str:
    if not st.get("n"):
        return f"{nombre:38} sin señales"
    return (f"{nombre:38} n={st['n']:4}  acierto {st['win%']:5.1f}%  "
            f"avgR {st['avgR']:+.3f}  sumR {st['sumR']:+7.1f}  PF {st['pf']:.2f}  "
            f"L/S {st['avgR_long']:+.2f}/{st['avgR_short']:+.2f}")


def main() -> int:
    meses = ["2025-12", "2026-11"]
    meses = bt.expand_months(meses)
    t0 = time.time()
    d = bt.load(meses)
    print(f"datos: {len(d['ts'])} velas · {meses[0]} → {meses[-1]} · {time.time()-t0:.0f}s\n")

    pruebas = [
        ("base (stop 0,5-1,2 · RR 2)", cfg()),
        ("control: niveles aleatorios", cfg(), "random"),
        ("control: aleatorio sin parcial", cfg(), "random", False),
        ("base sin parcial", cfg(), "none", False),
        ("stop 1,0-1,6 · RR 2", cfg(min_stop_pct=1.0, max_stop_pct=1.6)),
        ("stop 1,5-2,5 · RR 2", cfg(min_stop_pct=1.5, max_stop_pct=2.5)),
        ("stop 0,5-1,2 · RR 1,5", cfg(min_rr=1.5)),
        ("stop 1,0-1,6 · RR 1,5", cfg(min_stop_pct=1.0, max_stop_pct=1.6, min_rr=1.5)),
        ("stop 1,0-1,6 · RR 3", cfg(min_stop_pct=1.0, max_stop_pct=1.6, min_rr=3.0)),
        ("solo cortos (bias fijo -1)", cfg(min_stop_pct=1.0, max_stop_pct=1.6)),
    ]
    print(f"{'configuración':38} {'resultado'}")
    print("-" * 118)
    for p in pruebas:
        nombre, c = p[0], p[1]
        control = p[2] if len(p) > 2 else "none"
        parcial = p[3] if len(p) > 3 else True
        st = bt.stats(bt.run(d, c, control=control, use_partial=parcial)["trades"])
        print(linea(nombre, st))
    print(f"\ntiempo total {time.time()-t0:.0f}s")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
