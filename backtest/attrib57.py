#!/usr/bin/env python3
"""Compara la atribución de lado del mapa: color de vela (actual) vs volumen taker.

Criterio de decisión fijado antes de mirar resultados:
    el markout a +25 min debe superar el coste de ida y vuelta (14 pb).
Si no lo supera, se abandona la hipótesis; no se toca el R:R para maquillarlo.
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


def cfg() -> dict:
    c = json.loads(BASE.read_text(encoding="utf-8"))
    for k, v in dict(stop_buffer_pct=0.08, min_zone_buckets=2, min_zone_score=5.0,
                     target_max_distance_pct=3.5, limit_approach_pct=0.6,
                     max_distance_pct=2.0, min_range_pct=0.4, max_trades_day=4,
                     equity=500.0, risk_per_trade_pct=0.5, max_notional_per_side=500.0,
                     max_cost_r=1.0, pool_dedup_pct=0.25, pool_dedup_hours=24).items():
        c.setdefault(k, v)
    return c


def fila(nombre: str, tr: list[dict]) -> str:
    st = bt.stats(tr)
    mk = bt.markouts(tr)
    if not st.get("n"):
        return f"{nombre:34} sin señales"
    m25, m75 = mk.get(5, {}), mk.get(15, {})   # 5 velas = 25 min · 15 velas = 75 min
    return (f"{nombre:34} n={st['n']:4}  R {st['avgR']:+.3f}  PF {st['pf']:.2f}  "
            f"mk25m {m25.get('mean_bp', 0):+6.2f} pb (t {m25.get('t', 0):+.2f}, "
            f"med {m25.get('median_bp', 0):+5.2f})  mk75m {m75.get('mean_bp', 0):+6.2f}")


def main() -> int:
    meses = bt.expand_months(["2025-12", "2026-11"])
    d = bt.load(meses)
    c = cfg()
    print(f"datos: {len(d['ts'])} velas · {meses[0]} → {meses[-1]}")
    print(f"imb medio |taker_buy*2 - vol| / vol: "
          f"{abs((2*d['taker_buy']-d['vol'])/d['vol']).mean():.3f}\n")
    t0 = time.time()

    variantes = [
        ("color de vela (actual)", dict(attrib="color")),
        ("taker, todos los cubos", dict(attrib="taker")),
        ("taker, |imb| >= 0,05", dict(attrib="taker", min_imb=0.05)),
        ("taker, |imb| >= 0,10", dict(attrib="taker", min_imb=0.10)),
        ("taker, |imb| >= 0,20", dict(attrib="taker", min_imb=0.20)),
        ("taker ponderado por |imb|", dict(attrib="taker", weight_imb=True)),
    ]
    print(f"{'variante':34} {'resultado'}")
    print("-" * 132)
    out = ROOT / "results"
    out.mkdir(exist_ok=True)
    for nombre, kw in variantes:
        tr = bt.run(d, c, **kw)["trades"]
        print(fila(nombre, tr))
        tag = nombre.replace(" ", "_").replace(",", "").replace("|", "").replace(">", "")
        (out / f"attrib_{tag}.json").write_text(json.dumps(tr, ensure_ascii=False), encoding="utf-8")
    print(f"\n{time.time()-t0:.0f}s · coste de ida y vuelta de referencia: 14 pb")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
