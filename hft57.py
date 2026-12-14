#!/usr/bin/env python3
"""hft57.py · índice de actividad algorítmica (v1, velas de 1 m).

No detecta bots: mide «efervescencia» del mercado con huellas que vienen en las
velas de 1 m de Binance (fapi):
  - intensidad   : nº de operaciones por minuto
  - desequilibrio: |taker comprador - taker vendedor| / volumen
  - tensión      : rango de la vela (high-low)/close
  - volumen      : volumen cotizado (USDT) de la vela

Cada componente se convierte a percentil frente a la MISMA hora UTC de los
últimos 14 días (cubos de 24 h), se promedian y dan un puntaje 0..100.
Histéresis: encendido >= 90, apagado < 70 (igual que la propuesta; a 1 m en
vez de 1 s, que es la granularidad real de BOT57).

Archivos en state/:
  hft57_min.jsonl     features por minuto (base de percentiles, ~14 días)
  hft57.json          último índice publicado (lo lee el DESK)
  hft57_scores.jsonl  serie (bar_ts, score, state) para el overlay
  hft57_touches.csv   cada «toque» registrado por el bot (para el A/B)

Uso:
  python3 hft57.py --backfill 14   # descarga 14 días de velas 1 m
  python3 hft57.py --once          # una actualización
  python3 hft57.py --loop 60       # bucle de 60 s
"""
from __future__ import annotations

import argparse
import bisect
import json
import time
import urllib.parse
import urllib.request
from pathlib import Path

HERE = Path(__file__).resolve().parent
STATE = HERE / "state"
MIN_JSONL = STATE / "hft57_min.jsonl"
OUT = STATE / "hft57.json"
SCORES = STATE / "hft57_scores.jsonl"
BASE = "https://fapi.binance.com"
SYMBOL = "BTCUSDT"
DAYS = 14
COMP = ("n", "imb", "rng", "vol")
ON, OFF = 90.0, 70.0


def http(path: str, **params):
    q = urllib.parse.urlencode(params)
    req = urllib.request.Request(f"{BASE}{path}?{q}",
                                 headers={"User-Agent": "bot57-hft/1.0"})
    with urllib.request.urlopen(req, timeout=20) as r:
        return json.loads(r.read().decode())


def klines_1m(limit: int = 1500, end_ms: int | None = None):
    p = {"symbol": SYMBOL, "interval": "1m", "limit": limit}
    if end_ms:
        p["endTime"] = end_ms
    return http("/fapi/v1/klines", **p)


def feat(k) -> dict:
    h, l, c = float(k[2]), float(k[3]), float(k[4])
    vol = float(k[5])
    qv = float(k[7])
    n = int(k[8])
    tb = float(k[9])
    imb = abs(tb - (vol - tb)) / vol if vol > 0 else 0.0
    rng = (h - l) / c if c else 0.0
    return {"t": int(k[0]), "n": n, "imb": round(imb, 4),
            "rng": round(rng, 6), "vol": round(qv, 1)}


def load_min() -> dict[int, dict]:
    out: dict[int, dict] = {}
    if MIN_JSONL.exists():
        for line in MIN_JSONL.read_text().splitlines():
            try:
                d = json.loads(line)
                out[int(d["t"])] = d
            except Exception:  # noqa: BLE001
                pass
    return out


def save_min(rows: dict[int, dict]) -> None:
    STATE.mkdir(parents=True, exist_ok=True)
    tmp = MIN_JSONL.with_suffix(".tmp")
    with tmp.open("w") as f:
        for t in sorted(rows):
            f.write(json.dumps(rows[t]) + "\n")
    tmp.replace(MIN_JSONL)


def backfill(days: int = DAYS) -> int:
    rows = load_min()
    need_from = int(time.time() * 1000) - days * 86_400_000
    end = None
    for _ in range(days * 2 + 4):
        ks = klines_1m(1500, end)
        if not ks:
            break
        for k in ks:
            r = feat(k)
            if r["t"] >= need_from:
                rows[r["t"]] = r
        oldest = int(ks[0][0])
        if oldest <= need_from or len(ks) < 100:
            break
        end = oldest - 1
        time.sleep(0.25)
    # poda: deja 15 días
    cut = int(time.time() * 1000) - (days + 1) * 86_400_000
    rows = {t: r for t, r in rows.items() if t >= cut}
    save_min(rows)
    return len(rows)


def pct(sorted_vals: list[float], x: float) -> float:
    return 100.0 * bisect.bisect_right(sorted_vals, x) / len(sorted_vals)


def score_bar(cur: dict, rows: dict[int, dict]) -> tuple[float, dict, int] | None:
    hour = (cur["t"] // 3_600_000) % 24
    same = [r for r in rows.values()
            if (r["t"] // 3_600_000) % 24 == hour and r["t"] != cur["t"]
            and abs(r["t"] - cur["t"]) <= DAYS * 86_400_000]
    if len(same) < 120:  # menos de ~5 días de esa hora
        return None
    ps = {}
    for c in COMP:
        vals = sorted(r[c] for r in same)
        ps[c] = round(pct(vals, cur[c]), 1)
    s = round(sum(ps.values()) / len(COMP), 1)
    return s, ps, len(same)


def update() -> dict:
    STATE.mkdir(parents=True, exist_ok=True)
    rows = load_min()
    ks = klines_1m(300)
    now = int(time.time() * 1000)
    for k in ks:
        r = feat(k)
        if int(k[6]) < now:            # solo velas cerradas
            rows[r["t"]] = r
    cut = now - (DAYS + 1) * 86_400_000
    rows = {t: r for t, r in rows.items() if t >= cut}
    save_min(rows)

    closed = [feat(k) for k in ks if int(k[6]) < now]
    if not closed:
        return {"ok": False, "error": "sin vela cerrada"}
    cur = closed[-1]
    res = score_bar(cur, rows)
    if not res:
        return {"ok": False, "error": "base insuficiente (ejecuta --backfill 14)"}
    score, ps, nb = res

    prev = {}
    if OUT.exists():
        try:
            prev = json.loads(OUT.read_text())
        except Exception:  # noqa: BLE001
            prev = {}
    state = "off"
    if score >= ON:
        state = "on"
    elif score < OFF:
        state = "off"
    else:
        state = "on" if prev.get("state") == "on" else "off"

    out = {"ok": True, "ts": now, "bar_ts": cur["t"], "score": score,
           "state": state, "comps": {"n": cur["n"], "imb": cur["imb"],
                                     "rng": cur["rng"], "vol": cur["vol"]},
           "pcts": ps, "baseline_n": nb, "hour_utc": (cur["t"] // 3_600_000) % 24,
           "on": ON, "off": OFF}
    OUT.write_text(json.dumps(out, ensure_ascii=False))

    # serie para el overlay (dedup por bar_ts, últimos 3 días)
    got = {}
    if SCORES.exists():
        for line in SCORES.read_text().splitlines():
            try:
                d = json.loads(line)
                got[int(d["t"])] = d
            except Exception:  # noqa: BLE001
                pass
    got[cur["t"]] = {"t": cur["t"], "score": score, "state": state}
    keep = {t: d for t, d in got.items() if t >= now - 3 * 86_400_000}
    tmp = SCORES.with_suffix(".tmp")
    with tmp.open("w") as f:
        for t in sorted(keep):
            f.write(json.dumps(keep[t]) + "\n")
    tmp.replace(SCORES)
    return out


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--backfill", type=int, metavar="DIAS")
    ap.add_argument("--once", action="store_true")
    ap.add_argument("--loop", type=int, metavar="SEG")
    a = ap.parse_args()
    if a.backfill:
        n = backfill(a.backfill)
        print(f"backfill: {n} minutos en {MIN_JSONL}")
        return 0
    if a.loop:
        while True:
            try:
                r = update()
                print(json.dumps(r, ensure_ascii=False), flush=True)
            except Exception as exc:  # noqa: BLE001
                print("hft57 error:", str(exc)[:160], flush=True)
            time.sleep(max(20, a.loop))
    r = update()
    print(json.dumps(r, ensure_ascii=False))
    return 0 if r.get("ok") else 1


if __name__ == "__main__":
    raise SystemExit(main())
