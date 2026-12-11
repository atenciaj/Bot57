#!/usr/bin/env python3
"""Estudio de eventos: ¿qué hace el precio DESPUÉS de barrer un pool?

Hipótesis contraria a BOT57: la cascada continúa, no rebota. No hay entrada,
stop ni objetivo: se mide solo el desplazamiento posterior al barrido, firmado
en la dirección del barrido. Si no supera el coste de ida y vuelta (14 pb), la
hipótesis muere sin necesidad de diseñar una estrategia.

    python sweep_continuation.py --months 2025-12 2026-11
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import math
import statistics
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))
import backtest57 as bt  # noqa: E402

COSTE_PB = 14.0
HORIZONTES = (1, 3, 5, 15, 30, 60)


def eventos(d: dict, c: dict, dedup_h: float = 24.0, require_close: bool = True) -> list[dict]:
    mp = bt.Mapa(d, window=int(c.get("range_lookback", 96)) * 5)
    n = len(d["ts"])
    out = []
    vistos: dict = {}
    i = 300
    while i < n - 61:
        s = mp.series_at(i - 1)          # mapa as-of la vela anterior
        if s is None:
            i += 1
            continue
        series, _ = s
        prices = mp.grid_prices(i - 1)
        px_prev = float(d["close"][i - 1])
        hi, lo, cl = float(d["high"][i]), float(d["low"][i]), float(d["close"][i])
        ev = None
        # barrido hacia abajo: atraviesa un pool de largos y cierra por debajo
        if cl < px_prev:
            for z in bt.zonas(series, "long", prices):
                if z.get("buckets", 0) < c["min_zone_buckets"] or z.get("score", 0) < c["min_zone_score"]:
                    continue
                nivel = float(z["to"])
                if nivel >= px_prev:
                    continue
                if not (lo < nivel):
                    continue
                if require_close and not (cl < nivel):
                    continue
                ev = {"side": -1, "nivel": nivel, "zone": z}
                break
        # barrido hacia arriba: atraviesa un pool de cortos y cierra por encima
        if ev is None and cl > px_prev:
            for z in bt.zonas(series, "short", prices):
                if z.get("buckets", 0) < c["min_zone_buckets"] or z.get("score", 0) < c["min_zone_score"]:
                    continue
                nivel = float(z["from"])
                if nivel <= px_prev:
                    continue
                if not (hi > nivel):
                    continue
                if require_close and not (cl > nivel):
                    continue
                ev = {"side": 1, "nivel": nivel, "zone": z}
                break
        if ev is None:
            i += 1
            continue
        key = (ev["side"], round(ev["nivel"], 1))
        if any(abs(k[1] - key[1]) / key[1] <= 0.0025 and d["ts"][i] - t < dedup_h * 3600_000
               for k, t in vistos.items() if k[0] == key[0]):
            i += 1
            continue
        vistos[key] = d["ts"][i]
        mk = {}
        for h in HORIZONTES:
            if i + h < n:
                mk[h] = (float(d["close"][i + h]) - cl) * ev["side"] / cl * 10_000
            elif h == 1:
                mk[h] = 0.0
        out.append({"ts": int(d["ts"][i]), "side": ev["side"], "nivel": ev["nivel"],
                    "cierre": cl, "pen": abs(cl - ev["nivel"]) / ev["nivel"] * 100,
                    "mk": mk, "peso": ev["zone"].get("weight", 0)})
        i += 1
    return out


def resumen(evs: list[dict], etiqueta: str) -> dict:
    print(f"\n{etiqueta} · eventos: {len(evs)}")
    if not evs:
        return {}
    por_lado = {1: [e for e in evs if e["side"] == 1], -1: [e for e in evs if e["side"] == -1]}
    print(f"{'horizonte':>10} {'media pb':>9} {'mediana':>8} {'t':>6} {'%>0':>6} {'%>14pb':>7} {'n':>6}")
    filas = {}
    for h in HORIZONTES:
        vals = [e["mk"][h] for e in evs if h in e["mk"]]
        if len(vals) < 30:
            continue
        mu = statistics.mean(vals)
        sd = statistics.pstdev(vals) or 1e-9
        t = mu / (sd / math.sqrt(len(vals)))
        pos = 100 * sum(1 for v in vals if v > 0) / len(vals)
        paga = 100 * sum(1 for v in vals if v > COSTE_PB) / len(vals)
        print(f"{h*5:>8} min {mu:>9.2f} {statistics.median(vals):>8.2f} {t:>6.2f} "
              f"{pos:>5.0f}% {paga:>6.0f}% {len(vals):>6}")
        filas[h] = {"mean": round(mu, 2), "median": round(statistics.median(vals), 2),
                    "t": round(t, 2), "pos%": round(pos, 1), "paga%": round(paga, 1), "n": len(vals)}
    # ¿la profundidad del barrido predice la continuación?
    pen = sorted(e["pen"] for e in evs)
    cortes = [pen[int(len(pen)*q)] for q in (0.25, 0.5, 0.75)]
    print(f"  profundidad del barrido (cuartiles): {cortes[0]:.2f} % · {cortes[1]:.2f} % · {cortes[2]:.2f} %")
    for k, (lo, hi) in enumerate([(0, cortes[0]), (cortes[0], cortes[1]),
                                  (cortes[1], cortes[2]), (cortes[2], 99)]):
        sub = [e for e in evs if lo <= e["pen"] < hi and 15 in e["mk"]]
        if len(sub) < 30:
            continue
        mu = statistics.mean(e["mk"][15] for e in sub)
        sd = statistics.pstdev([e["mk"][15] for e in sub]) or 1e-9
        print(f"  Q{k+1} ({lo:.2f}-{hi:.2f} %) n={len(sub):4} · markout 75 min {mu:+6.2f} pb "
              f"(t {mu/(sd/math.sqrt(len(sub))):+.2f})")
    for lado, nombre in ((1, "barridos alcistas"), (-1, "barridos bajistas")):
        sub = por_lado[lado]
        if len(sub) < 30:
            print(f"  {nombre}: n={len(sub)} (pocos)")
            continue
        vals = [e["mk"][15] for e in sub if 15 in e["mk"]]
        mu = statistics.mean(vals)
        sd = statistics.pstdev(vals) or 1e-9
        print(f"  {nombre}: n={len(sub)} · markout 75 min {mu:+.2f} pb "
              f"(t {mu/(sd/math.sqrt(len(vals))):+.2f})")
    return filas


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--months", nargs="+", default=["2025-12", "2026-11"])
    ap.add_argument("--json", action="store_true")
    ap.add_argument("--no-close-filter", action="store_true")
    args = ap.parse_args()
    meses = bt.expand_months(args.months)
    c = json.loads((ROOT.parent / "config.json").read_text(encoding="utf-8"))
    c.setdefault("min_zone_buckets", 2)
    c.setdefault("min_zone_score", 5.0)
    c.setdefault("range_lookback", 96)
    d = bt.load(meses)
    print(f"datos: {len(d['ts'])} velas · {meses[0]} → {meses[-1]} · coste de referencia {COSTE_PB} pb")

    evs = eventos(d, c, require_close=not args.no_close_filter)
    res = resumen(evs, "barrido = ruptura con cierre (la cascada continúa)")
    if args.json:
        out = ROOT / "results" / f"sweep_events_{meses[0]}_{meses[-1]}.json"
        out.parent.mkdir(exist_ok=True)
        out.write_text(json.dumps({"resumen": res, "eventos": evs[:5000]}, ensure_ascii=False),
                       encoding="utf-8")
        print("\nguardado:", out)
    if evs:
        a = dt.datetime.utcfromtimestamp(evs[0]["ts"] / 1000)
        b = dt.datetime.utcfromtimestamp(evs[-1]["ts"] / 1000)
        print(f"periodo de eventos: {a:%Y-%m-%d} → {b:%Y-%m-%d}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
