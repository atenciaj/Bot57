#!/usr/bin/env python3
"""Descarga el histórico de funding (mensual) de Binance Vision.

    python fetch_funding.py --months 2025-12 2026-11

Guarda `data/funding/BTCUSDT-fundingRate-YYYY-MM.csv`. No repite lo que ya está.
"""
from __future__ import annotations

import argparse
import io
import urllib.error
import urllib.request
import zipfile
from pathlib import Path

BASE = "https://data.binance.vision/data/futures/um/monthly/fundingRate/BTCUSDT"
ROOT = Path(__file__).resolve().parent
OUT = ROOT / "data" / "funding"


def months_between(a: str, b: str) -> list[str]:
    y, m = (int(x) for x in a.split("-"))
    y1, m1 = (int(x) for x in b.split("-"))
    out = []
    while (y, m) <= (y1, m1):
        out.append(f"{y:04d}-{m:02d}")
        m += 1
        if m == 13:
            y, m = y + 1, 1
    return out


def grab(month: str) -> str:
    OUT.mkdir(parents=True, exist_ok=True)
    csv = OUT / f"BTCUSDT-fundingRate-{month}.csv"
    if csv.exists() and csv.stat().st_size > 0:
        return "cache"
    url = f"{BASE}/BTCUSDT-fundingRate-{month}.zip"
    try:
        with urllib.request.urlopen(url, timeout=60) as r:
            blob = r.read()
    except urllib.error.HTTPError as exc:
        return f"HTTP {exc.code}"
    except Exception as exc:                      # red
        return f"error {type(exc).__name__}"
    with zipfile.ZipFile(io.BytesIO(blob)) as z:
        name = z.namelist()[0]
        csv.write_bytes(z.read(name))
    return f"ok {len(blob)//1024} KB"


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--months", nargs=2, default=["2025-12", "2026-11"])
    args = ap.parse_args()
    for mon in months_between(*args.months):
        print(mon, grab(mon))
    files = sorted(OUT.glob("*.csv"))
    print(f"{len(files)} ficheros en {OUT}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
