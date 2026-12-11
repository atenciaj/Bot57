#!/usr/bin/env python3
"""BOT57 en 4 h · comprobación final: significancia, estabilidad y por año."""
from __future__ import annotations

import json
import math
import statistics
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))
import backtest57 as bt  # noqa: E402

BASE = ROOT.parent / "config.json"
HOLD, COOL, HL = 24, 1, 12.0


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


def tstat(vals):
    if len(vals) < 3:
        return 0.0
    sd = statistics.pstdev(vals) or 1e-9
    return statistics.mean(vals) / (sd / math.sqrt(len(vals)))


def main() -> int:
    d = bt.load(bt.expand_months(["2020-09", "2026-11"]), interval="4h")
    print(f"datos 4h: {len(d['ts'])} velas · 2020-09 → 2026-11\n")

    tr = bt.run(d, cfg(), max_hold_bars=HOLD, cooldown_bars=COOL, half_life_h=HL)["trades"]
    st = bt.stats(tr)
    rs = [t["r"] for t in tr]
    print(f"config del bot en 4h: n={st['n']} · acierto {st['win%']:.1f} % · "
          f"R medio {st['avgR']:+.3f} (t {tstat(rs):+.2f}) · sumR {st['sumR']:+.1f} · PF {st['pf']:.2f}")
    print(f"  desviación por operación: {statistics.pstdev(rs):.2f}R · "
          f"para t=2 harían falta ~{int((2*statistics.pstdev(rs)/max(st['avgR'],1e-9))**2)} operaciones")

    print("\npor año:")
    por = {}
    for t in tr:
        y = bt.dt.datetime.utcfromtimestamp(t["ts"] / 1000).strftime("%Y")
        por.setdefault(y, []).append(t["r"])
    for y, v in sorted(por.items()):
        print(f"  {y}  n={len(v):3}  R medio {statistics.mean(v):+.3f}  sumR {sum(v):+6.2f}")

    print("\nestabilidad (semivida 12 h, espera 4 días):")
    print(f"{'variante':30} {'n':>4} {'R medio':>9} {'t':>6} {'PF':>5} {'mk20h':>8} {'t(mk)':>6}")
    for nombre, kw in [
        ("aprox 0,4 %", dict(limit_approach_pct=0.4)),
        ("aprox 0,6 % (bot)", dict()),
        ("aprox 0,8 %", dict(limit_approach_pct=0.8)),
        ("aprox 1,2 %", dict(limit_approach_pct=1.2)),
        ("stop mínimo 0,7 %", dict(min_stop_pct=0.7)),
        ("R:R 2,5", dict(min_rr=2.5)),
        ("sin filtro de tendencia", dict()),
    ]:
        c2 = cfg(**kw)
        t2 = bt.run(d, c2, max_hold_bars=HOLD, cooldown_bars=COOL, half_life_h=HL)["trades"]
        s2 = bt.stats(t2)
        mk = bt.markouts(t2).get(5, {})
        if not s2.get("n"):
            print(f"{nombre:30} sin señales")
            continue
        print(f"{nombre:30} {s2['n']:>4} {s2['avgR']:>+9.3f} {tstat([x['r'] for x in t2]):>+6.2f} "
              f"{s2['pf']:>5.2f} {mk.get('mean_bp', 0):>+8.2f} {mk.get('t', 0):>+6.2f}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
