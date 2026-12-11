#!/usr/bin/env python3
"""Diagnóstico: ¿es el coste o es la señal? Base con y sin costes + control espejo."""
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
    c.update(kw)
    for k, v in dict(stop_buffer_pct=0.08, min_zone_buckets=2, min_zone_score=5.0,
                     target_max_distance_pct=3.5, limit_approach_pct=0.6,
                     max_distance_pct=2.0, min_range_pct=0.4, max_trades_day=4,
                     equity=500.0, risk_per_trade_pct=0.5, max_notional_per_side=500.0,
                     max_cost_r=1.0, pool_dedup_pct=0.25, pool_dedup_hours=24).items():
        c.setdefault(k, v)
    return c


def linea(nombre, st):
    if not st.get("n"):
        return f"{nombre:42} sin señales"
    return (f"{nombre:42} n={st['n']:4}  acierto {st['win%']:5.1f}%  avgR {st['avgR']:+.3f}  "
            f"sumR {st['sumR']:+7.1f}  PF {st['pf']:.2f}")


def main():
    meses = bt.expand_months(["2025-12", "2026-11"])
    d = bt.load(meses)
    t0 = time.time()
    print(f"datos: {len(d['ts'])} velas · {meses[0]} → {meses[-1]}\n")
    c = cfg()

    print(linea("base con costes reales", bt.stats(bt.run(d, c)["trades"])))
    bt.FEE_MAKER = bt.FEE_TAKER = bt.SLIP_STOP = 0.0
    print(linea("base SIN costes (coste = 0)", bt.stats(bt.run(d, c)["trades"])))
    bt.FEE_MAKER, bt.FEE_TAKER, bt.SLIP_STOP = 0.0002, 0.0005, 0.0005
    print(linea("control espejo (mismo R:R, nivel opuesto)",
                bt.stats(bt.run(d, c, control="mirror")["trades"])))
    print(linea("control aleatorio (0,3-0,6 %)", bt.stats(bt.run(d, c, control="random")["trades"])))
    print(f"\n{time.time()-t0:.0f}s")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
