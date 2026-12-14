#!/usr/bin/env python3
"""BOT56 · mapa propio de pools de liquidación (10x/25x/50x/100x).

Método:
  - Lee velas de Binance y el histórico de open interest (5m).
  - Cada aumento de OI se atribuye a entradas nuevas: si el precio subió, largos;
    si bajó, cortos. El tamaño se pondera por valor de OI y por recencia.
  - Proyecta el precio de liquidación de cada entrada:
        largo:  entrada × (1 − 1/L + mmr)
        corto:  entrada × (1 + 1/L − mmr)
  - Agrupa por cubos de precio y normaliza cada nivel de apalancamiento.
  - Detecta zonas de N cubos consecutivos por encima del umbral.

Es un modelo, no posiciones reales: sirve para comparar con CoinAnk/Coinglass
y para alimentar BOT56, no como verdad absoluta.
"""
from __future__ import annotations

import argparse
import json
import math
import time
import urllib.parse
import urllib.request
from pathlib import Path

BASE = "https://fapi.binance.com"
ROOT = Path(__file__).resolve().parent
STATE = ROOT / "state"
STATE.mkdir(exist_ok=True)
MMR = 0.005
LEVERAGES = (10, 25, 50, 100)


def http(path: str, **params):
    url = BASE + path
    if params:
        url += "?" + urllib.parse.urlencode(params)
    req = urllib.request.Request(url, headers={"User-Agent": "BOT55-liqmap/1.0"})
    with urllib.request.urlopen(req, timeout=25) as resp:
        return json.load(resp)


def klines(symbol: str, interval: str = "5m", limit: int = 500) -> list[list]:
    return http("/fapi/v1/klines", symbol=symbol, interval=interval, limit=limit)


def open_interest(symbol: str, period: str = "5m", limit: int = 500) -> list[dict]:
    return http("/futures/data/openInterestHist", symbol=symbol, period=period, limit=limit)


def project(entry: float, side: str, leverage: int, mmr: float = MMR) -> float:
    frac = 1.0 / leverage - mmr
    return entry * (1 - frac) if side == "long" else entry * (1 + frac)


def smooth(series: list[float], window: int = 3) -> list[float]:
    if window <= 1:
        return series
    half = window // 2
    out = []
    for i in range(len(series)):
        lo, hi = max(0, i - half), min(len(series), i + half + 1)
        out.append(sum(series[lo:hi]) / (hi - lo))
    return out


def build(ks: list[list], oi: list[dict], bucket_pct: float = 0.1,
          half_life_h: float = 12.0, mmr: float = MMR, window: int = 3) -> dict:
    if len(ks) < 10 or len(oi) < 10:
        raise SystemExit("datos insuficientes")
    price = float(ks[-1][4])
    step = 1 + bucket_pct / 100
    by_ts = {int(r["timestamp"]): float(r["sumOpenInterestValue"]) for r in oi}
    scores = {side: {lev: {} for lev in LEVERAGES} for side in ("long", "short")}
    now = time.time() * 1000

    for i in range(1, len(ks)):
        t = int(ks[i][0])
        t_prev = int(ks[i - 1][0])
        v = by_ts.get(t)
        v_prev = by_ts.get(t_prev)
        if v is None or v_prev is None:
            continue
        doi = v - v_prev
        if doi <= 0:
            continue
        ret = float(ks[i][4]) / float(ks[i - 1][4]) - 1
        if abs(ret) < 0.0002:
            continue
        side = "long" if ret > 0 else "short"
        age_h = max(now - t, 0) / 3_600_000
        weight = doi * (0.5 ** (age_h / half_life_h))
        entry = float(ks[i][4])
        for lev in LEVERAGES:
            liq = project(entry, side, lev, mmr)
            k = round(math.log(liq / price) / math.log(step))
            scores[side][lev][k] = scores[side][lev].get(k, 0.0) + weight

    grid = list(range(-120, 121))
    out = {"price": price, "bucket_pct": bucket_pct, "mmr": mmr,
           "ts": int(now), "long": {}, "short": {}}
    for side in ("long", "short"):
        for lev in LEVERAGES:
            raw = [scores[side][lev].get(k, 0.0) for k in grid]
            mx = max(raw) if raw else 0.0
            norm = [v / mx * 100 if mx else 0.0 for v in raw]
            out[side][lev] = [round(v, 1) for v in smooth(norm, window)]
        # "All": el máximo de los tiers normalizados por cubo. No suma USD de
        # niveles distintos; solo muestra dónde hay un muro en cualquier tier.
        out["all"] = out.get("all", {})
        out["all"][side] = [round(max(out[side][lev][i] for lev in LEVERAGES), 1)
                            for i in range(len(grid))]
    out["grid"] = [round(price * step ** k, 8) for k in grid]
    return out


def zones(series: list[float], grid: list[float], min_score: float = 10.0,
          min_len: int = 1, others: list[tuple[int, list[float]]] | None = None) -> list[dict]:
    out = []
    start = None
    for i, v in enumerate(series + [0.0]):
        if v >= min_score and start is None:
            start = i
        elif v < min_score and start is not None:
            end = i - 1
            if end - start + 1 >= min_len:
                z = {
                    "from": grid[start], "to": grid[end],
                    "score": round(sum(series[start:end + 1]) / (end - start + 1), 1),
                    "buckets": end - start + 1,
                }
                if others:
                    # Confluencia de niveles: una zona respaldada por 100x + 50x
                    # (o 25x) es más que un artefacto de un solo apalancamiento.
                    # Se exige solape en al menos 25% de los cubos, no un pico
                    # aislado en el borde.
                    span = end - start + 1
                    need = max(1, math.ceil(span * 0.25))
                    tiers = []
                    overlap = {}
                    for lev, s in others:
                        hit = sum(1 for i in range(start, end + 1) if s[i] >= min_score)
                        overlap[lev] = round(hit / span, 2)
                        if hit >= need:
                            tiers.append(lev)
                    z["tiers"] = 1 + len(tiers)
                    z["tier_ids"] = tiers
                    z["tier_overlap"] = overlap
                out.append(z)
            start = None
    return out


def snapshot(symbol: str = "BTCUSDT", interval: str = "5m", oi_period: str = "5m",
             limit: int = 500, bucket_pct: float = 0.1, min_score: float = 10.0,
             min_len: int = 1, window: int = 3) -> dict:
    ks = klines(symbol, interval, limit)
    oi = open_interest(symbol, oi_period, limit)
    m = build(ks, oi, bucket_pct, window=window)
    price = m["price"]
    result = {"symbol": symbol, "price": price, "ts": m["ts"],
              "bucket_pct": bucket_pct, "mmr": m["mmr"], "pools": {}, "targets": {},
              "all_pools": {},
              "series": {"long_all": m["all"]["long"], "short_all": m["all"]["short"],
                         "long_100": m["long"][100], "short_100": m["short"][100]},
              "grid": m["grid"]}
    for side in ("long", "short"):
        for lev in LEVERAGES:
            others = [(l, m[side][l]) for l in LEVERAGES if l != lev]

            zs = zones(m[side][lev], m["grid"], min_score, min_len, others)
            zs8 = zones(m[side][lev], m["grid"], min_score, 8, others)
            key = f"{side}_{lev}"
            if side == "long":
                zs8 = [z for z in zs8 if z["to"] < price and price - z["to"] <= price * 0.03]
            else:
                zs8 = [z for z in zs8 if z["from"] > price and z["from"] - price <= price * 0.03]
            result["targets"][key] = zs8[:2]
            if side == "long":
                zs = [z for z in zs if z["to"] < price]
                zs.sort(key=lambda z: price - z["to"])
            else:
                zs = [z for z in zs if z["from"] > price]
                zs.sort(key=lambda z: z["from"] - price)
            result["all_pools"][key] = zs
            result["pools"][key] = zs[:4]

    return result


def report(res: dict) -> None:
    print(f"{res['symbol']} · precio {res['price']:.2f} · cubo {res['bucket_pct']}% "
          f"· mmr {res['mmr']*100:.2f}% · {time.strftime('%Y-%m-%d %H:%M UTC', time.gmtime())}\n")
    for side in ("long", "short"):
        print(f"{side.upper()} (pools {'debajo' if side == 'long' else 'encima'} del precio)")
        for lev in LEVERAGES:
            zs = res["pools"][f"{side}_{lev}"]
            if not zs:
                print(f"  {lev:>3}x  sin zonas")
                continue
            for z in zs:
                t = f"  t{z.get('tiers', 1)}" if z.get("tiers") else ""
                print(f"  {lev:>3}x  {z['from']:.2f} – {z['to']:.2f}  "
                      f"score {z['score']:>5.1f}  {z['buckets']:>2} cubos{t}")
            tg = res["targets"][f"{side}_{lev}"]
            print(f"       objetivo 8 cubos: " + ("sí " + ", ".join(f"{z['from']:.0f}–{z['to']:.0f}" for z in tg) if tg else "no"))
        print()


def html(res: dict) -> str:
    price = res["price"]
    step = 1 + res["bucket_pct"] / 100
    grid = res["grid"]
    lo = res["series"]["long_100"]
    sh = res["series"]["short_100"]
    rows = []
    y = 70
    for k in range(-25, 26):
        idx = len(grid) // 2 + k
        p = price * step ** k
        a = lo[idx]
        b = sh[idx]
        if k == 0:
            rows.append(f'<line x1="40" y1="{y+9}" x2="960" y2="{y+9}" stroke="#22d3ee" stroke-width="1.5"/>')
        if a > 1 and p < price:
            rows.append(f'<rect x="{480-a*1.8:.1f}" y="{y}" width="{a*1.8:.1f}" height="14" fill="#f87171" opacity="0.75"/>')
        if b > 1 and p > price:
            rows.append(f'<rect x="520" y="{y}" width="{b*1.8:.1f}" height="14" fill="#34d399" opacity="0.75"/>')
        rows.append(f'<text x="40" y="{y+11}" fill="#8b98a5" font-size="10" font-family="monospace">{p:.0f}</text>')
        y += 22
    return f"""<!doctype html><html><head><meta charset="utf-8"><style>
body{{margin:0;padding:24px;background:#0a0e13;color:#e6edf3;font-family:'Segoe UI',Arial;width:1000px}}
h1{{font-size:19px;margin:0 0 4px}} .sub{{color:#8b98a5;font-size:12px;margin-bottom:8px}}
.leg{{font-size:11px;color:#8b98a5;margin:6px 0 10px}} .r{{color:#f87171}} .g{{color:#34d399}}
</style></head><body>
<h1>BOT56 · mapa propio · {res['symbol']}</h1>
<div class="sub">precio {price:.2f} · cubo {res['bucket_pct']}% · suavizado · modelo OI, no posiciones reales</div>
<div class="leg"><span class="r">■ largos liquidados (debajo)</span> &nbsp; <span class="g">■ cortos liquidados (encima)</span> &nbsp; escala 100x</div>
<svg width="1000" height="{y+10}">{''.join(rows)}</svg>
</body></html>"""


def selftest() -> int:
    assert abs(project(100, "long", 100) - 99.5) < 1e-9
    assert abs(project(100, "long", 50) - 98.5) < 1e-9
    assert abs(project(100, "short", 100) - 100.5) < 1e-9
    series = [0, 20, 20, 20, 20, 20, 20, 20, 20, 5, 0]
    zs = zones(series, list(range(len(series))), 10, 8)
    assert zs and zs[0]["buckets"] == 8, zs
    print("selftest ok: proyección y zonas de 8 cubos")
    return 0


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--symbol", default="BTCUSDT")
    ap.add_argument("--interval", default="5m")
    ap.add_argument("--oi-period", default="5m")
    ap.add_argument("--limit", type=int, default=500)
    ap.add_argument("--bucket", type=float, default=0.1)
    ap.add_argument("--min-score", type=float, default=10.0)
    ap.add_argument("--min-len", type=int, default=1)
    ap.add_argument("--smooth", type=int, default=3)
    ap.add_argument("--json", default="")
    ap.add_argument("--html", default="")
    ap.add_argument("--selftest", action="store_true")
    args = ap.parse_args()
    if args.selftest:
        return selftest()
    res = snapshot(args.symbol, args.interval, args.oi_period, args.limit,
                   args.bucket, args.min_score, args.min_len, args.smooth)
    report(res)
    out = Path(args.json) if args.json else STATE / f"liqmap_{args.symbol}.json"
    out.write_text(json.dumps(res, indent=2, ensure_ascii=False), encoding="utf-8")
    print("json:", out)
    if args.html or True:
        p = Path(args.html) if args.html else STATE / f"liqmap_{args.symbol}.html"
        p.write_text(html(res), encoding="utf-8")
        print("html:", p)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
