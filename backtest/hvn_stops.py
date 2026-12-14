"""Medicion: los stops del backtest, dentro o fuera de un HVN de Volume Profile.

No toca la estrategia ni el bot. Lee los trades ya simulados
(results/bt_2025-12_2026-11_cost025_nopartial.json) y reconstruye el perfil de
volumen con las velas 5m PREVIAS al fill (sin look-ahead).

Uso:
    python hvn_stops.py [--window 288] [--hvn 0.8] [--va 0.70]
"""
from __future__ import annotations

import argparse
import json
import math
from pathlib import Path

import numpy as np

import backtest57 as bt

ROOT = Path(__file__).resolve().parent
SRC = ROOT / "results" / "bt_2025-12_2026-11_cost025_nopartial.json"
OUT = ROOT / "results" / "hvn_stops.json"
STEP = 0.001  # bins de 0.1%, igual que liqmap
LOG_STEP = math.log1p(STEP)
BUFFER = 0.0008  # buffer del stop del bot (min_stop_pct usa 0.08%)


def bin_of(p: float) -> int:
    return int(math.floor(math.log(p) / LOG_STEP))


def price_of(b: int) -> float:
    return math.exp((b + 0.5) * LOG_STEP)


def perfil(d: dict, i_fill: int, window: int, va: float = 0.70) -> dict | None:
    """Perfil de volumen de las `window` velas anteriores al fill."""
    lo_i = max(0, i_fill - window)
    if i_fill - lo_i < 24:
        return None
    acc: dict[int, float] = {}
    tot = 0.0
    for k in range(lo_i, i_fill):
        hi, lw, v = float(d["high"][k]), float(d["low"][k]), float(d["vol"][k])
        if not v:
            continue
        b_hi, b_lo = bin_of(hi), bin_of(lw)
        n = b_hi - b_lo + 1
        share = v / n
        for b in range(b_lo, b_hi + 1):
            acc[b] = acc.get(b, 0.0) + share
        tot += v
    if len(acc) < 10:
        return None
    bins = sorted(acc)
    vol = np.array([acc[b] for b in bins])
    poc_i = int(np.argmax(vol))
    poc = float(vol[poc_i])

    # value area 70%: crecer desde el POC por el vecino de mayor volumen
    lo, hi = poc_i, poc_i
    inside = float(vol[poc_i])
    objetivo = float(vol.sum()) * va
    while inside < objetivo and (lo > 0 or hi < len(bins) - 1):
        izq = vol[lo - 1] if lo > 0 else -1.0
        der = vol[hi + 1] if hi < len(bins) - 1 else -1.0
        if der >= izq:
            hi += 1
            inside += float(vol[hi])
        else:
            lo -= 1
            inside += float(vol[lo])
    return {
        "bins": bins,
        "vol": vol,
        "poc": price_of(bins[poc_i]),
        "poc_bin": bins[poc_i],
        "poc_vol": poc,
        "val": price_of(bins[lo]),
        "vah": price_of(bins[hi]),
        "tot": tot,
        "dens": acc,
    }


def edge_of_node(pf: dict, price: float, side: int, ratio: float) -> tuple[float, float]:
    """Borde exterior del nodo HVN contiguo que contiene `price`, en la direccion
    del riesgo (side=+1 LONG -> hacia abajo). Devuelve (borde, ancho_pct)."""
    dens, vol = pf["dens"], pf["vol"]
    umbral = ratio * pf["poc_vol"]
    b = bin_of(price)
    bins = pf["bins"]
    # si el precio no esta en el nodo, busca el nodo mas cercano en la direccion del stop
    idx = None
    if b in dens and dens[b] >= umbral:
        idx = bins.index(b)
    else:
        # nodo mas proximo hacia el stop
        cand = [j for j, bb in enumerate(bins) if dens[bb] >= umbral]
        if not cand:
            return (price, 0.0)
        if side == 1:
            cand = [j for j in cand if bins[j] < b] or cand
            idx = max(cand, key=lambda j: bins[j])
        else:
            cand = [j for j in cand if bins[j] > b] or cand
            idx = min(cand, key=lambda j: bins[j])
    j = idx
    if side == 1:
        while j > 0 and dens[bins[j - 1]] >= umbral:
            j -= 1
        borde = price_of(bins[j] - 0.5)
    else:
        while j < len(bins) - 1 and dens[bins[j + 1]] >= umbral:
            j += 1
        borde = price_of(bins[j] + 0.5)
    return (borde, abs(borde - price) / price * 100)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--window", type=int, default=288, help="velas 5m de ventana (288 = 24h)")
    ap.add_argument("--hvn", type=float, default=0.8, help="HVN = vol bin >= hvn * vol POC")
    ap.add_argument("--va", type=float, default=0.70)
    args = ap.parse_args()

    trades = json.load(open(SRC))["trades"]
    meses = sorted({Path(p).stem.split("-5m-")[1] for p in
                    (ROOT / "data" / "klines").glob("*-5m-202*.csv")})
    meses = [m for m in meses if "2025-12" <= m <= "2026-11"]
    print(f"velas: {len(meses)} meses {meses[0]}..{meses[-1]}")
    d = bt.load(meses, interval="5m")
    ts = d["ts"]
    print(f"barras cargadas: {len(ts)}")

    out = []
    sin_perfil = 0
    for t in trades:
        i = int(np.searchsorted(ts, t["ts"]))
        if i >= len(ts) or int(ts[i]) != int(t["ts"]):
            i = int(np.searchsorted(ts, t["ts"], side="right")) - 1
        pf = perfil(d, i, args.window)
        if pf is None:
            sin_perfil += 1
            continue
        side = 1 if t["side"] == "LONG" else -1
        entry, stop, target = float(t["entry"]), float(t["stop"]), float(t["target"])
        sb = bin_of(stop)
        eb = bin_of(entry)
        tb = bin_of(target)
        umbral = args.hvn * pf["poc_vol"]
        in_va = lambda p: pf["val"] <= p <= pf["vah"]
        borde, ancho = edge_of_node(pf, stop, side, args.hvn)
        nuevo_stop = borde * (1 + side * BUFFER)
        out.append({
            "ts": t["ts"], "side": t["side"], "r": t["r"], "reason": t["reason"],
            "entry": entry, "stop": stop, "target": target, "bars": t["bars"],
            "poc": pf["poc"], "val": pf["val"], "vah": pf["vah"],
            "stop_in_hvn": bool(sb in pf["dens"] and pf["dens"][sb] >= umbral),
            "stop_in_va": in_va(stop),
            "entry_in_va": in_va(entry),
            "target_in_hvn": bool(tb in pf["dens"] and pf["dens"][tb] >= umbral),
            "target_in_va": in_va(target),
            "stop_vs_poc_pct": (stop - pf["poc"]) / pf["poc"] * 100,
            "node_edge": borde, "node_width_pct": ancho,
            "stop2": nuevo_stop,
            "risk1": abs(entry - stop), "risk2": abs(entry - nuevo_stop),
        })
    print(f"trades con perfil: {len(out)}  sin perfil: {sin_perfil}")

    def agg(rows, label):
        if not rows:
            print(f"  {label:34s} n=0")
            return
        rs = [x["r"] for x in rows]
        win = 100 * sum(1 for x in rs if x > 0) / len(rs)
        print(f"  {label:34s} n={len(rows):4d} win%={win:5.1f} avgR={np.mean(rs):+.3f} sumR={np.sum(rs):+8.2f}")

    print("\n=== A. donde caen los stops (todas las operaciones) ===")
    agg(out, "total")
    stops = [x for x in out if x["reason"] == "stop"]
    agg(stops, "stops")
    sh = [x for x in stops if x["stop_in_hvn"]]
    agg(sh, "  stop DENTRO de HVN")
    agg([x for x in stops if not x["stop_in_hvn"]], "  stop fuera de HVN")
    agg([x for x in stops if x["stop_in_va"]], "  stop dentro del VA70")
    agg([x for x in stops if not x["stop_in_va"]], "  stop fuera del VA70")

    print("\n=== B. contraste: entries y targets ===")
    agg([x for x in out if x["entry_in_va"]], "entry dentro del VA70")
    agg([x for x in out if not x["entry_in_va"]], "entry fuera del VA70")
    agg([x for x in out if x["target_in_hvn"]], "target dentro de HVN")
    agg([x for x in out if not x["target_in_hvn"]], "target fuera de HVN")

    print("\n=== C. filtro: solo operar si el stop nace FUERA del nodo ===")
    agg([x for x in out if not x["stop_in_hvn"]], "todas las que pasan filtro")
    agg([x for x in out if x["stop_in_hvn"]], "descartadas (stop en nodo)")

    print("\n=== D. coste de mover el stop al borde del nodo ===")
    ens = [x for x in out if x["stop_in_hvn"]]
    if ens:
        w = [x["node_width_pct"] for x in ens]
        r2 = [x["risk2"] for x in ens]
        r1 = [x["risk1"] for x in ens]
        rr1 = [abs(x["target"] - x["entry"]) / x["risk1"] for x in ens]
        rr2 = [abs(x["target"] - x["entry"]) / x["risk2"] for x in ens]
        print(f"  n={len(ens)}  ensanche medio {np.mean(w):.2f}%  (max {np.max(w):.2f}%)")
        print(f"  riesgo +{100*(np.mean(r2)/np.mean(r1)-1):.0f}%  rr {np.mean(rr1):.2f} -> {np.mean(rr2):.2f}")

    print("\n=== E. escala: perfil vs stop ===")
    va_w = [(x["vah"] - x["val"]) / x["poc"] * 100 for x in out]
    st_w = [abs(x["entry"] - x["stop"]) / x["entry"] * 100 for x in out]
    d_poc = [abs(x["stop_vs_poc_pct"]) for x in out]
    nw = [x["node_width_pct"] for x in out]
    print(f"  ancho del VA70      medio {np.mean(va_w):.2f}%  mediana {np.median(va_w):.2f}%")
    print(f"  ancho del HVN       medio {np.mean(nw):.2f}%  mediana {np.median(nw):.2f}%")
    print(f"  distancia stop-POC  medio {np.mean(d_poc):.2f}%  mediana {np.median(d_poc):.2f}%")
    print(f"  tamano del stop     medio {np.mean(st_w):.2f}%  mediana {np.median(st_w):.2f}%")
    print(f"  stop / HVN          medio {np.mean(st_w)/max(np.mean(nw),1e-9):.1f}x")

    OUT.write_text(json.dumps({"params": vars(args), "trades": out}, indent=1))
    print(f"\nguardado: {OUT}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
