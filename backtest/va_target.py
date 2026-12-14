"""Target en VAH/VAL (value area) contra el target de cubo de OI que usa el bot.

Mismos trades, misma entrada, mismo stop: solo cambia el TP.
Primero clona el motor de ejecucion de backtest57.py y verifica que reproduce
bit a bit el R del fichero de resultados; si el clon cuadra, la comparacion vale.

Uso:
    python va_target.py [--window 288] [--va 0.70]
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path

import numpy as np

import backtest57 as bt
from hvn_stops import perfil

ROOT = Path(__file__).resolve().parent
SRC = ROOT / "results" / "bt_2025-12_2026-11_cost025_nopartial.json"
OUT = ROOT / "results" / "va_target.json"

FEE_MAKER = 0.0002
FEE_TAKER = 0.0005
SLIP_STOP = 0.0005
HOLD = 288  # max_hold_bars del backtest


def sim(d: dict, i_fill: int, side: int, entry: float, stop: float, target: float, n: int) -> tuple[float, str, int]:
    """Clon exacto del bucle de salida de backtest57.run (sin parcial)."""
    risk = abs(entry - stop)
    left = 1.0
    realized = 0.0
    reason = "timeout"
    k = i_fill
    while k < min(i_fill + HOLD, n):
        hi, lo = float(d["high"][k]), float(d["low"][k])
        if (side == 1 and lo <= stop) or (side == -1 and hi >= stop):
            px = stop * (1 - side * SLIP_STOP)
            realized += (px - entry) * side * left - px * left * FEE_TAKER
            reason = "stop"
            left = 0.0
            break
        if (side == 1 and hi >= target) or (side == -1 and lo <= target):
            px = target
            realized += (px - entry) * side * left - px * left * FEE_MAKER
            reason = "target"
            left = 0.0
            break
        k += 1
    if left > 0:
        px = float(d["close"][min(k, n - 1)])
        realized += (px - entry) * side * left - px * left * FEE_TAKER
        reason = "timeout"
    return ((realized - entry * FEE_MAKER) / risk, reason, k - i_fill)


def stats(rows, label: str) -> dict:
    if not rows:
        print(f"  {label:38s} n=0")
        return {}
    rs = [x["r"] for x in rows]
    win = 100 * sum(1 for x in rs if x > 0) / len(rs)
    tg = 100 * sum(1 for x in rows if x["reason"] == "target") / len(rows)
    print(f"  {label:38s} n={len(rows):4d} tgt%={tg:5.1f} win%={win:5.1f} avgR={np.mean(rs):+.3f} sumR={np.sum(rs):+8.2f}")
    return {"n": len(rows), "avgR": float(np.mean(rs)), "sumR": float(np.sum(rs)), "tgt": tg, "win": win}


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--window", type=int, default=288)
    ap.add_argument("--va", type=float, default=0.70)
    args = ap.parse_args()

    trades = json.load(open(SRC))["trades"]
    meses = sorted({Path(p).stem.split("-5m-")[1] for p in (ROOT / "data" / "klines").glob("*-5m-202*.csv")})
    meses = [m for m in meses if "2025-12" <= m <= "2026-11"]
    d = bt.load(meses, interval="5m")
    ts = d["ts"]
    n = len(ts)

    va_rows, oi_rows, hy_rows, skip_rows = [], [], [], []
    diff = []
    sin_va = 0
    for t in trades:
        i = int(np.searchsorted(ts, t["ts"]))
        if i >= n or int(ts[i]) != int(t["ts"]):
            i = int(np.searchsorted(ts, t["ts"], side="right")) - 1
        pf = perfil(d, i, args.window, args.va)
        if pf is None:
            continue
        side = 1 if t["side"] == "LONG" else -1
        entry, stop, tgt_oi = float(t["entry"]), float(t["stop"]), float(t["target"])
        risk = abs(entry - stop)

        # --- validacion del clon contra el R ya publicado
        r_clon, why, bars = sim(d, i, side, entry, stop, tgt_oi, n)
        diff.append(abs(r_clon - t["r"]))

        # --- target de value area
        tgt_va = pf["vah"] if side == 1 else pf["val"]
        ok_va = (tgt_va - entry) * side > 0
        if not ok_va:
            sin_va += 1
            continue
        rr_va = abs(tgt_va - entry) / risk

        r_va, why_va, bars_va = sim(d, i, side, entry, stop, tgt_va, n)
        r_oi, _, _ = sim(d, i, side, entry, stop, tgt_oi, n)

        base = {"ts": t["ts"], "side": t["side"], "r": r_oi, "reason": why, "orig": t["r"],
                "r_oi": r_oi, "r_va": r_va, "why_va": why_va, "rr_va": rr_va,
                "rr_oi": abs(tgt_oi - entry) / risk, "dist_va_pct": abs(tgt_va - entry) / entry * 100,
                "dist_oi_pct": abs(tgt_oi - entry) / entry * 100}
        oi_rows.append(base)
        va_rows.append({**base, "r": r_va, "reason": why_va})

        # hibrido: el target VA solo si respeta rr >= 2, si no se descarta el trade
        if rr_va >= 2.0:
            hy_rows.append({**base, "r": r_va, "reason": why_va})
        else:
            skip_rows.append({**base, "r": r_oi, "reason": why, "r_va": r_va})

    print(f"trades con perfil: {len(oi_rows)+sin_va}  sin target VA valido: {sin_va}")
    print(f"validacion del clon: max|dR| = {max(diff):.2e}  coincidencias exactas: "
          f"{sum(1 for x in diff if x < 1e-9)}/{len(diff)}")

    print(f"\n=== comparacion sobre los {len(oi_rows)} trades con target VA valido (ventana {args.window*5//60}h) ===")
    stats(oi_rows, "A  target de cubo de OI (actual)")
    stats(va_rows, "B  target en VAH/VAL (VA70)")
    print(f"  rr medio: OI {np.mean([x['rr_oi'] for x in oi_rows]):.2f}  VA {np.mean([x['rr_va'] for x in oi_rows]):.2f}")
    print(f"  distancia entry->TP: OI {np.mean([x['dist_oi_pct'] for x in oi_rows]):.2f}%  "
          f"VA {np.mean([x['dist_va_pct'] for x in oi_rows]):.2f}%")

    print("\n=== politica C: target VA solo si rr>=2 (si no, no se opera) ===")
    stats(hy_rows, "C  VA filtrado rr>=2")
    if hy_rows:
        stats([{**x, "r": x["r_oi"]} for x in hy_rows], "A' target OI, MISMO subconjunto")
    if skip_rows:
        stats(skip_rows, "   (mismos trades, target OI)")
        print(f"  descartados por rr<2: n={len(skip_rows)}  su avgR con OI era "
              f"{np.mean([x['r'] for x in skip_rows]):+.3f} y con VA {np.mean([x['r_va'] for x in skip_rows]):+.3f}")
        # cartera completa: C en los 70 + no operar en el resto
        tot = [x["r"] for x in hy_rows] + [0.0] * len(skip_rows)
        print(f"  cartera C completa (ceros en los descartados): n={len(tot)} avgR={np.mean(tot):+.3f} "
              f"sumR={np.sum(tot):+.2f}")
        totA = [x["r"] for x in oi_rows]
        print(f"  cartera A completa:                            n={len(totA)} avgR={np.mean(totA):+.3f} "
              f"sumR={np.sum(totA):+.2f}")

    OUT.write_text(json.dumps({"params": vars(args), "rows": oi_rows}, indent=1))
    print(f"\nguardado: {OUT}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
