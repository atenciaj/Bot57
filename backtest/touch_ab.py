#!/usr/bin/env python3
"""A/B de los toques 100x registrados por BOT57 (`state/hft57_touches.csv`).

Para cada toque simula, con velas de 1 minuto del host del bot:
  - fill del límite en el nivel de entrada (dentro de `--horizon-hours`);
  - salida por stop o target (conservador: si en la misma vela toca ambos,
    cuenta el stop);
  - R neto con `--fees-r` de coste por ida y vuelta (por defecto 0.08 R, que
    son ~0.02 % maker por lado sobre un stop de 0.5 %).

Agrupa por tercios de `hft_score`, por `hft_state`, por `zone_buckets` y por
`zone_score`, y además hace una pasada deduplicada (primer toque por nivel y
lado en ventana de 30 min) para no contar 6 veces el mismo setup en velas
consecutivas.

Uso:
  python3 backtest/touch_ab.py
  python3 backtest/touch_ab.py --csv state/hft57_touches.csv --horizon-hours 6
"""

from __future__ import annotations

import argparse
import csv
import json
import statistics as stt
import urllib.parse
import urllib.request
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parent
BOT = ROOT.parent
DEFAULT_CSV = BOT / "state" / "hft57_touches.csv"
DEFAULT_OUT = ROOT / "results" / "touch_ab.json"
DEFAULT_HOST = "https://demo-fapi.binance.com"


def http_get(host: str, path: str, params: dict) -> list:
    url = host.rstrip("/") + path + "?" + urllib.parse.urlencode(params)
    req = urllib.request.Request(url, headers={"User-Agent": "bot57-touch-ab/1.0"})
    with urllib.request.urlopen(req, timeout=30) as r:
        return json.loads(r.read().decode())


def klines_1m(host: str, start_ms: int, end_ms: int) -> list[list]:
    """Descarga velas de 1 m en bloques de 1500 (la API limita a 1500)."""
    out: list[list] = []
    cursor = start_ms
    while cursor < end_ms:
        chunk = http_get(host, "/fapi/v1/klines", {
            "symbol": "BTCUSDT", "interval": "1m",
            "startTime": cursor, "endTime": end_ms, "limit": 1500})
        if not chunk:
            break
        out.extend(chunk)
        nxt = int(chunk[-1][0]) + 60_000
        if nxt <= cursor:
            break
        cursor = nxt
    return out


def simular(row: dict, kl: list[list], horizon_ms: int, fees_r: float) -> dict | None:
    ts = int(row["ts"])
    side = row["lado"]
    entry = float(row["entry"])
    stop = float(row["stop"])
    target = float(row["target"])
    seg = [k for k in kl if k[0] >= ts - 60_000 and k[0] <= ts + horizon_ms]
    if not seg:
        return None
    f_ts = None
    for k in seg:
        hi, lo = float(k[2]), float(k[3])
        if side == "SHORT" and hi >= entry:
            f_ts = k[0]
            break
        if side == "LONG" and lo <= entry:
            f_ts = k[0]
            break
    if f_ts is None:
        return {"fill": False}
    risk = abs(entry - stop)
    if risk <= 0:
        return None
    for k in seg:
        if k[0] <= f_ts:
            continue
        hi, lo = float(k[2]), float(k[3])
        if side == "SHORT":
            hit_stop, hit_tgt = hi >= stop, lo <= target
        else:
            hit_stop, hit_tgt = lo <= stop, hi >= target
        if hit_stop:
            return {"fill": True, "reason": "stop", "r": -1.0 - fees_r}
        if hit_tgt:
            return {"fill": True, "reason": "target",
                    "r": abs(target - entry) / risk - fees_r}
    last = float(seg[-1][4])
    r = (entry - last) / risk if side == "SHORT" else (last - entry) / risk
    return {"fill": True, "reason": "timeout", "r": r - fees_r}


def mostrar(nombre: str, grupo: list[dict]) -> dict:
    n = len(grupo)
    if not n:
        print(f"{nombre:30s} n=  0")
        return {"n": 0}
    w = sum(1 for x in grupo if x["r"] > 0)
    avg = sum(x["r"] for x in grupo) / n
    c = Counter(x["reason"] for x in grupo)
    print(f"{nombre:30s} n={n:3d} win={w/n*100:4.1f}% avgR={avg:+.3f} "
          f"target={c['target']} stop={c['stop']} timeout={c['timeout']}")
    return {"n": n, "win_pct": round(w / n * 100, 1),
            "avg_r": round(avg, 3), **dict(c)}


def deduplicar(rows: list[dict], pct: float, minutos: float) -> list[dict]:
    uniq: list[dict] = []
    for x in sorted(rows, key=lambda r: int(r["ts"])):
        dup = False
        for y in uniq:
            if (y["lado"] == x["lado"]
                    and abs(float(y["entry"]) - float(x["entry"])) / float(x["entry"]) < pct / 100
                    and abs(int(y["ts"]) - int(x["ts"])) < minutos * 60_000):
                dup = True
                break
        if not dup:
            uniq.append(x)
    return uniq


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--csv", default=str(DEFAULT_CSV))
    ap.add_argument("--host", default=DEFAULT_HOST)
    ap.add_argument("--horizon-hours", type=float, default=6.0)
    ap.add_argument("--fees-r", type=float, default=0.08)
    ap.add_argument("--dedup-pct", type=float, default=0.3)
    ap.add_argument("--dedup-min", type=float, default=30.0)
    ap.add_argument("--json", action="store_true", help="escribe en results/touch_ab.json")
    args = ap.parse_args()

    rows = list(csv.DictReader(open(args.csv, encoding="utf-8")))
    if not rows:
        print("sin toques en", args.csv)
        return 1
    t0 = min(int(r["bar_ts"]) for r in rows) - 3_600_000
    t1 = max(int(r["ts"]) for r in rows) + int(args.horizon_hours * 3_600_000) + 300_000
    kl = klines_1m(args.host, t0, t1)
    print(f"toques={len(rows)} · velas 1m={len(kl)} · host={args.host}")

    filled = []
    for r in rows:
        o = simular(r, kl, int(args.horizon_hours * 3_600_000), args.fees_r)
        if o and o.get("fill"):
            filled.append({**r, "r": o["r"], "reason": o["reason"],
                           "hft": float(r.get("hft_score") or 0),
                           "zb": int(float(r.get("zone_buckets") or 0)),
                           "zs": float(r.get("zone_score") or 0)})
    print(f"fills simulados={len(filled)} · sin fill={len(rows) - len(filled)}")
    if len(filled) < 30:
        print("AVISO: muestra pequeña (<30 fills); las diferencias son indicativas, no concluyentes.")

    out: dict = {"toques": len(rows), "fills": len(filled), "host": args.host,
                 "fees_r": args.fees_r, "grupos": {}}
    print()
    out["grupos"]["todos"] = mostrar("TODOS", filled)

    fs = sorted(filled, key=lambda x: x["hft"])
    k = max(1, len(fs) // 3)
    for nombre, g in (("HFT bajo", fs[:k]), ("HFT medio", fs[k:2 * k]), ("HFT alto", fs[2 * k:])):
        out["grupos"][nombre.lower().replace(" ", "_")] = mostrar(nombre, g)

    for state in ("on", "off"):
        g = [x for x in filled if x.get("hft_state") == state]
        if g:
            out["grupos"][f"estado_{state}"] = mostrar(f"HFT estado {state}", g)

    if filled:
        med_b = stt.median([float(x["zb"]) for x in filled])
        med_s = stt.median([float(x["zs"]) for x in filled])
        out["grupos"]["buckets_altos"] = mostrar(
            f"zone_buckets>{med_b:.0f}", [x for x in filled if float(x["zb"]) > med_b])
        out["grupos"]["buckets_bajos"] = mostrar(
            f"zone_buckets<={med_b:.0f}", [x for x in filled if float(x["zb"]) <= med_b])
        out["grupos"]["score_alto"] = mostrar(
            f"zone_score>{med_s:.1f}", [x for x in filled if float(x["zs"]) > med_s])
        out["grupos"]["score_bajo"] = mostrar(
            f"zone_score<={med_s:.1f}", [x for x in filled if float(x["zs"]) <= med_s])

    uniq = deduplicar(filled, args.dedup_pct, args.dedup_min)
    print()
    out["grupos"]["dedup"] = mostrar("DEDUP primer toque", uniq)
    us = sorted(uniq, key=lambda x: x["hft"])
    k = max(1, len(us) // 3)
    for nombre, g in (("HFT bajo", us[:k]), ("HFT medio", us[k:2 * k]), ("HFT alto", us[2 * k:])):
        out["grupos"]["dedup_" + nombre.lower().replace(" ", "_")] = mostrar("DEDUP " + nombre, g)

    if args.json:
        DEFAULT_OUT.parent.mkdir(parents=True, exist_ok=True)
        DEFAULT_OUT.write_text(json.dumps(out, ensure_ascii=False, indent=1), encoding="utf-8")
        print("\nJSON:", DEFAULT_OUT)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
