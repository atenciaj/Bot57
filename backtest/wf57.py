#!/usr/bin/env python3
"""Walk-forward y bootstrap por bloques para las configuraciones finalistas de BOT57.

Lee un JSON con una lista de configuraciones candidatas:
    [{"id":"base",  "over":{...}, "flags":{...}}, ...]
las corre sobre TODOS los meses disponibles, y reporta:
  · por mes: n, avgR, sumR
  · por bloque trimestral: lo mismo
  · global: n, avgR, IC95 normal y IC95 bootstrap mensual (5000 remuestreos de meses)
  · comparación base vs candidata mes a mes (signo y delta)

Uso: python wf57.py --spec results/finalistas.json [--months 2025-12 2026-11] [--jobs 6]
"""
from __future__ import annotations

import argparse
import json
import multiprocessing as mp
import sys
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))
import backtest57 as B  # noqa: E402

D = None
MONTHS = ["2025-12", "2026-11"]


def init_worker():
    global D
    D = B.load(B.expand_months(MONTHS))


def run_one(spec):
    over = dict(spec.get("over", {}))
    flags = dict(spec.get("flags", {}))
    c = json.loads((B.BOT / "config.json").read_text(encoding="utf-8"))
    for k, v in {"stop_buffer_pct": 0.08, "min_stop_pct": 0.5, "max_stop_pct": 1.2,
                 "min_zone_buckets": 2, "min_zone_score": 5.0, "target_max_distance_pct": 3.5,
                 "limit_approach_pct": 0.6, "max_distance_pct": 2.0, "min_range_pct": 0.4,
                 "max_trades_day": 4, "max_cost_r": 0.35, "pool_dedup_pct": 0.25,
                 "pool_dedup_hours": 24}.items():
        c.setdefault(k, v)
    c.update(over)
    thru = float(flags.pop("FILL_THROUGH_BP", 0.0))
    use_mtf = flags.pop("mtf", "off")
    flags.pop("mtf_mode", None)
    B.FILL_THROUGH_BP = thru
    if use_mtf != "off":
        flags["mtf"] = B.MTF(D, c)
        flags["mtf_mode"] = "enforce" if use_mtf == "enforce" else "shadow"
    else:
        flags["mtf"] = "none"
    res = B.run(D, c, **flags)
    tr = res["trades"]
    import collections
    import datetime as dt
    bym = collections.defaultdict(list)
    for t in tr:
        bym[dt.datetime.utcfromtimestamp(t["ts"] / 1000).strftime("%Y-%m")].append(t["r"])
    months = {k: {"n": len(v), "avgR": float(np.mean(v)), "sumR": float(np.sum(v))}
              for k, v in sorted(bym.items())}
    r = np.array([t["r"] for t in tr], dtype=float)
    # bootstrap de meses (bloques de 30 días aprox.)
    keys = sorted(months)
    if keys:
        rng = np.random.default_rng(7)
        M = np.array([[months[k]["sumR"], months[k]["n"]] for k in keys], dtype=float)
        sums = M[:, 0]
        ns = M[:, 1]
        draws = rng.integers(0, len(keys), size=(5000, len(keys)))
        boot = sums[draws].sum(axis=1) / np.maximum(ns[draws].sum(axis=1), 1)
        ic_m = (float(np.percentile(boot, 2.5)), float(np.percentile(boot, 97.5)))
    else:
        ic_m = (0.0, 0.0)
    n = r.size
    m = float(r.mean()) if n else 0.0
    se = float(r.std(ddof=1) / np.sqrt(n)) if n > 1 else 0.0
    blocks = {}
    for i in range(0, len(keys), 3):
        grp = keys[i:i + 3]
        rr = np.concatenate([[months[k]["sumR"]] for k in grp])
        nn = sum(months[k]["n"] for k in grp)
        blocks[f"{grp[0]}..{grp[-1]}"] = {"n": nn, "sumR": float(rr.sum()),
                                          "avgR": float(rr.sum() / nn) if nn else 0.0}
    return {"id": spec["id"], "n": n, "avgR": m, "sumR": float(r.sum()),
            "ic_norm": [m - 1.96 * se, m + 1.96 * se], "ic_month": list(ic_m),
            "months": months, "blocks": blocks,
            "reasons": dict(collections.Counter(t["reason"] for t in tr))}


def main():
    global MONTHS
    ap = argparse.ArgumentParser()
    ap.add_argument("--spec", required=True)
    ap.add_argument("--months", nargs=2, default=MONTHS)
    ap.add_argument("--jobs", type=int, default=6)
    ap.add_argument("--tag", default="wf")
    a = ap.parse_args()
    MONTHS = list(a.months)
    specs = json.loads(Path(a.spec).read_text(encoding="utf-8"))
    with mp.Pool(min(a.jobs, len(specs)), initializer=init_worker) as pool:
        rows = pool.map(run_one, specs)
    (ROOT / "results" / f"{a.tag}.json").write_text(json.dumps(rows, indent=1), encoding="utf-8")
    hdr = f"{'id':20s} {'n':>4s} {'avgR':>7s} {'sumR':>8s} {'IC95_normal':>18s} {'IC95_mensual':>18s}"
    print(hdr)
    for r in rows:
        print(f"{r['id']:20s} {r['n']:4d} {r['avgR']:+7.3f} {r['sumR']:+8.2f} "
              f"[{r['ic_norm'][0]:+.3f},{r['ic_norm'][1]:+.3f}] "
              f"[{r['ic_month'][0]:+.3f},{r['ic_month'][1]:+.3f}]")
    keys = sorted({k for r in rows for k in r["months"]})
    def fmt(v):
        if not v:
            return "—"
        return "%3d %+.3f" % (v["n"], v["avgR"])
    print("\nmes       " + "".join("%16s" % r["id"][:14] for r in rows))
    for k in keys:
        line = "%-9s " % k
        for r in rows:
            line += "%16s" % fmt(r["months"].get(k))
        print(line)
    print("\nbloques   " + "".join("%16s" % r["id"][:14] for r in rows))
    bkeys = sorted({k for r in rows for k in r["blocks"]})
    for k in bkeys:
        line = "%-9s " % k
        for r in rows:
            line += "%16s" % fmt(r["blocks"].get(k))
        print(line)
    print(f"\n→ results/{a.tag}.json")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
