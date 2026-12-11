#!/usr/bin/env python3
"""BOT57 en 4 horas: ¿el mismo nivel mueve más que el coste?

Criterio fijado antes de mirar: markout a +5 velas (20 h) > 14 pb y R neto > 0.
Una vela de 4 h = 240 min, así que la espera máxima se mide en velas (24 = 4 días).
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
HOLD = 24          # 24 velas de 4 h = 4 días
COOL = 1           # 4 h


def cfg(**kw) -> dict:
    c = json.loads(BASE.read_text(encoding="utf-8"))
    for k, v in dict(stop_buffer_pct=0.08, min_zone_buckets=2, min_zone_score=5.0,
                     target_max_distance_pct=3.5, limit_approach_pct=0.6,
                     max_distance_pct=2.0, min_range_pct=0.4, max_trades_day=4,
                     equity=500.0, risk_per_trade_pct=0.5, max_notional_per_side=500.0,
                     max_cost_r=1.0, pool_dedup_pct=0.25, pool_dedup_hours=24).items():
        c.setdefault(k, v)
    c.update(kw)
    return c


def fila(nombre, tr):
    st = bt.stats(tr)
    mk = bt.markouts(tr)
    if not st.get("n"):
        return f"{nombre:36} sin señales"
    m20, m80 = mk.get(5, {}), mk.get(20, {})
    return (f"{nombre:36} n={st['n']:4} acierto {st['win%']:5.1f}%  R {st['avgR']:+.3f}  "
            f"PF {st['pf']:.2f}  mk20h {m20.get('mean_bp', 0):+7.2f} pb "
            f"(t {m20.get('t', 0):+.2f})  med {m20.get('median_bp', 0):+6.2f}")


def main() -> int:
    import argparse
    ap = argparse.ArgumentParser()
    ap.add_argument("--from", dest="m0", default="2025-12")
    ap.add_argument("--to", dest="m1", default="2026-11")
    ap.add_argument("--approach", type=float, default=None,
                    help="%% máximo de distancia para colocar el límite (0,6 en el bot)")
    a = ap.parse_args()
    meses = bt.expand_months([a.m0, a.m1])
    d = bt.load(meses, interval="4h")
    print(f"datos 4h: {len(d['ts'])} velas · {meses[0]} → {meses[-1]} · "
          f"coste de referencia 14 pb · espera máx {HOLD} velas")
    t0 = time.time()
    ap_prox = a.approach if a.approach is not None else 0.6
    pruebas = [
        (f"semivida 12 h · aprox {ap_prox} %", cfg(limit_approach_pct=ap_prox), False, True, "none", 12.0),
        (f"semivida 48 h · aprox {ap_prox} %", cfg(limit_approach_pct=ap_prox), False, True, "none", 48.0),
        (f"semivida 96 h · aprox {ap_prox} %", cfg(limit_approach_pct=ap_prox), False, True, "none", 96.0),
        (f"semivida 48 h · aprox {ap_prox} · sin parcial", cfg(limit_approach_pct=ap_prox), False, False, "none", 48.0),
        (f"semivida 48 h · aprox {ap_prox} · aleatorio", cfg(limit_approach_pct=ap_prox), False, True, "random", 48.0),
    ]
    print(f"{'configuración':36} resultado")
    print("-" * 128)
    for p in pruebas:
        nombre, c = p[0], p[1]
        noparc = len(p) > 3 and p[3] is False
        ctrl = p[4] if len(p) > 4 else "none"
        hl = p[5] if len(p) > 5 else 12.0
        tr = bt.run(d, c, control=ctrl, max_hold_bars=HOLD, use_partial=not noparc,
                    cooldown_bars=COOL, half_life_h=hl)["trades"]
        print(fila(nombre, tr))

    # bruto: sin costes, para ver si hay señal antes del peaje
    bt.FEE_MAKER = bt.FEE_TAKER = bt.SLIP_STOP = 0.0
    tr = bt.run(d, cfg(limit_approach_pct=ap_prox), max_hold_bars=HOLD,
                cooldown_bars=COOL, half_life_h=48.0)["trades"]
    print(fila(f"semivida 48 h · aprox {ap_prox} % · SIN costes", tr))
    print(f"\n{time.time()-t0:.0f}s")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
