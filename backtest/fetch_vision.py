#!/usr/bin/env python3
"""Descarga klines 5m (mensual) y métricas con OI (diario) de Binance Vision.

    python fetch_vision.py --months 2025-12 2026-11

Guarda en backtest/data/ y no repite ficheros ya presentes.
"""
from __future__ import annotations

import argparse
import sys
import time
import urllib.error
import urllib.request
import zipfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

BASE = "https://data.binance.vision/data/futures/um"
ROOT = Path(__file__).resolve().parent
DATA = ROOT / "data"
KL = DATA / "klines"
ME = DATA / "metrics"


def months_between(start: str, end: str) -> list[str]:
    y0, m0 = (int(x) for x in start.split("-"))
    y1, m1 = (int(x) for x in end.split("-"))
    out, y, m = [], y0, m0
    while (y, m) <= (y1, m1):
        out.append(f"{y:04d}-{m:02d}")
        m += 1
        if m == 13:
            y, m = y + 1, 1
    return out


def days_of(month: str) -> list[str]:
    import calendar
    y, m = (int(x) for x in month.split("-"))
    return [f"{month}-{d:02d}" for d in range(1, calendar.monthrange(y, m)[1] + 1)]


def grab(url: str, dest: Path, tries: int = 3) -> str:
    if dest.exists() and dest.stat().st_size > 0:
        return "cache"
    for i in range(tries):
        try:
            with urllib.request.urlopen(url, timeout=60) as r:
                blob = r.read()
            tmp = dest.with_suffix(dest.suffix + ".part")
            tmp.write_bytes(blob)
            tmp.replace(dest)
            return f"ok {len(blob)//1024} KB"
        except urllib.error.HTTPError as exc:
            if exc.code == 404:
                return "404"
            time.sleep(1.5 * (i + 1))
        except Exception:
            time.sleep(1.5 * (i + 1))
    return "fallo"


def unzip_csv(zip_path: Path) -> None:
    csv = zip_path.with_suffix("")
    if csv.exists():
        return
    with zipfile.ZipFile(zip_path) as z:
        z.extract(z.namelist()[0], zip_path.parent)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--months", nargs=2, default=["2025-12", "2026-11"])
    ap.add_argument("--workers", type=int, default=8)
    ap.add_argument("--symbol", default="BTCUSDT")
    ap.add_argument("--interval", default="5m")
    args = ap.parse_args()
    KL.mkdir(parents=True, exist_ok=True)
    ME.mkdir(parents=True, exist_ok=True)

    months = months_between(*args.months)
    print(f"meses: {months[0]} → {months[-1]} ({len(months)})")

    jobs = []
    for mth in months:
        name = f"{args.symbol}-{args.interval}-{mth}.zip"
        jobs.append((f"{BASE}/monthly/klines/{args.symbol}/{args.interval}/{name}", KL / name))
    for mth in months:
        for day in days_of(mth):
            name = f"{args.symbol}-metrics-{day}.zip"
            jobs.append((f"{BASE}/daily/metrics/{args.symbol}/{name}", ME / name))

    print(f"ficheros: {len(jobs)}")
    done = {"ok": 0, "cache": 0, "404": 0, "fallo": 0}
    t0 = time.time()
    with ThreadPoolExecutor(max_workers=args.workers) as ex:
        for i, (url, dest) in enumerate(jobs, 1):
            pass
        results = list(ex.map(lambda j: grab(j[0], j[1]), jobs))
    for r in results:
        done[r.split()[0]] += 1
    print("descarga:", done, f"{time.time()-t0:.0f}s")

    for p in sorted(KL.glob("*.zip")):
        unzip_csv(p)
    for p in sorted(ME.glob("*.zip")):
        unzip_csv(p)
    kls = list(KL.glob("*.csv"))
    mes = list(ME.glob("*.csv"))
    size = sum(p.stat().st_size for p in kls + mes) / 1e6
    print(f"csv: {len(kls)} klines + {len(mes)} metrics = {size:.1f} MB")
    if kls:
        print("primera vela:", kls[0].name, "| última:", kls[-1].name)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
