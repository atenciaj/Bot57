#!/usr/bin/env python3
"""Búsqueda de configuración de BOT57 — train/test, criterio fijado ANTES de mirar.

Diseño (no se cambia después de ver resultados):
  · Base = config.json + sin parcial + max_cost_r 0.25  (el mejor punto ya medido,
    n=310 avgR +0,062 en 12 meses).
  · TRAIN = 2025-12..2026-05 (6 meses). TEST = 2026-06..2026-11 (6 meses).
  · Cada celda cambia UN parámetro respecto a la base (barrido univariante).
  · Criterio de promoción de una palanca:
      (a) avgR_train >= base_train + 0.05 con n_train >= 100
      (b) al menos 4 de 6 meses del train con avgR > 0
      (c) avgR_test >= +0.02 con n_test >= 50
      (d) drawdown en R del test <= 2x el de la base
  · El test se mira UNA vez por celda; las combinaciones se validan con
    walk-forward de 4 bloques de 3 meses.

Uso:  python tune57.py --stage sel|gest|ctx|ctl|combo|all [--jobs N]
Salida: results/tune57_<stage>.csv y .json
"""
from __future__ import annotations

import argparse
import csv
import json
import multiprocessing as mp
import sys
import time
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))
import backtest57 as B  # noqa: E402

TRAIN = ("2025-12", "2026-05")
TEST = ("2026-06", "2026-11")
MONTHS = B.expand_months(["2025-12", "2026-11"])
BASE_OVER = {"max_cost_r": 0.25}
BASE_FLAGS = {"use_partial": False}

D = None          # datos 12m en el worker
SPLIT = None      # índices train/test


# --------------------------------------------------------------- métricas
def _stats(trades):
    if not trades:
        return {"n": 0, "avgR": 0.0, "sumR": 0.0, "pf": 0.0, "win%": 0.0,
                "ic_lo": 0.0, "ic_hi": 0.0, "ddR": 0.0, "months_pos": 0, "months": 0,
                "reasons": {}, "bym": {}}
    r = np.array([t["r"] for t in trades], dtype=float)
    n = r.size
    m = float(r.mean())
    sd = float(r.std(ddof=1)) if n > 1 else 0.0
    se = sd / np.sqrt(n) if n > 1 else 0.0
    win = float((r > 0).mean() * 100)
    pos = float(r[r > 0].sum())
    neg = float(-r[r < 0].sum())
    eq = np.cumsum(r)
    dd = float(np.max(np.maximum.accumulate(eq) - eq)) if n else 0.0
    import collections
    import datetime as dt
    bym = collections.defaultdict(list)
    for t in trades:
        bym[dt.datetime.utcfromtimestamp(t["ts"] / 1000).strftime("%Y-%m")].append(t["r"])
    reasons = collections.Counter(t["reason"] for t in trades)
    return {"n": n, "avgR": m, "sumR": float(r.sum()), "pf": (pos / neg) if neg > 0 else 99.0,
            "win%": win, "ic_lo": m - 1.96 * se, "ic_hi": m + 1.96 * se, "ddR": dd,
            "months_pos": sum(1 for v in bym.values() if sum(v) > 0), "months": len(bym),
            "reasons": dict(reasons),
            "bym": {k: [len(v), round(float(np.mean(v)), 3)] for k, v in sorted(bym.items())}}


def _slice(d, months):
    lo, hi = months
    y0, m0 = (int(x) for x in lo.split("-"))
    y1, m1 = (int(x) for x in hi.split("-"))
    t0 = int(np.datetime64(f"{y0:04d}-{m0:02d}-01T00:00:00", "ms").astype("int64"))
    import calendar
    t1 = int(np.datetime64(f"{y1:04d}-{m1:02d}-{calendar.monthrange(y1, m1)[1]:02d}T23:59:59", "ms").astype("int64"))
    i0, i1 = np.searchsorted(d["ts"], t0), np.searchsorted(d["ts"], t1)
    return {k: v[i0:i1] for k, v in d.items()}, (t0, t1)


# --------------------------------------------------------------- worker
def init_worker():
    global D, SPLIT
    D = B.load(MONTHS)
    SPLIT = {"train": _slice(D, TRAIN), "test": _slice(D, TEST)}


def run_cell(cell):
    """cell = {id, over, flags}. Devuelve métricas train y test + equivalencia CLI."""
    over, flags = cell["over"], dict(cell.get("flags", {}))
    c = json.loads((B.BOT / "config.json").read_text(encoding="utf-8"))
    c.setdefault("stop_buffer_pct", 0.08)
    c.setdefault("min_stop_pct", 0.5)
    c.setdefault("max_stop_pct", 1.2)
    c.setdefault("min_zone_buckets", 2)
    c.setdefault("min_zone_score", 5.0)
    c.setdefault("target_max_distance_pct", 3.5)
    c.setdefault("limit_approach_pct", 0.6)
    c.setdefault("max_distance_pct", 2.0)
    c.setdefault("min_range_pct", 0.4)
    c.setdefault("max_trades_day", 4)
    c.setdefault("max_cost_r", 0.35)
    c.setdefault("pool_dedup_pct", 0.25)
    c.setdefault("pool_dedup_hours", 24)
    c.update(BASE_OVER)
    c.update(over)
    kw = dict(BASE_FLAGS)
    kw.update(flags)
    thru = float(kw.pop("FILL_THROUGH_BP", 0.0))
    use_mtf = kw.pop("mtf", "off")
    kw.pop("mtf_mode", None)
    out = {"id": cell["id"], "over": over, "flags": flags}
    for part in ("train", "test"):
        d, _ = SPLIT[part] if SPLIT is not None else (None, None)
        B.FILL_THROUGH_BP = thru
        if use_mtf != "off":
            kw["mtf"] = B.MTF(d, c)
            kw["mtf_mode"] = "enforce" if use_mtf == "enforce" else "shadow"
        else:
            kw["mtf"] = "none"
        res = B.run(d, c, **kw)
        out[part] = _stats(res["trades"])
    return out


# --------------------------------------------------------------- barridos
def cells_sel():
    out = []
    def add(name, over=None, flags=None):
        o = dict(BASE_OVER); o.update(over or {})
        f = dict(BASE_FLAGS); f.update(flags or {})
        out.append({"id": name, "over": o, "flags": f})
    add("base")
    # señal: taker imbalance como filtro
    for mi in (0.05, 0.10, 0.20):
        add(f"imb{mi}", flags={"attrib": "taker", "min_imb": mi})
    add("taker0", flags={"attrib": "taker"})
    add("wimb", flags={"attrib": "taker", "weight_imb": True})
    add("ghost_sub", flags={"ghosts": "subtract"})
    # fuerza de la zona
    for s in (7.0, 9.0, 12.0):
        add(f"score{s:g}", {"min_zone_score": s})
    for b in (3, 4):
        add(f"buckets{b}", {"min_zone_buckets": b})
    add("tiers2", {"min_zone_tiers": 2})
    # contexto de rango / distancia
    for r in (0.6, 0.8, 1.0):
        add(f"range{r:g}", {"min_range_pct": r})
    for dd in (1.0, 1.5):
        add(f"maxdist{dd:g}", {"max_distance_pct": dd})
    for a in (0.3, 1.0, 1.5):
        add(f"approach{a:g}", {"limit_approach_pct": a})
    # frecuencia
    for t in (2, 3):
        add(f"tradesday{t}", {"max_trades_day": t})
    for p in (0.5, 1.0):
        add(f"dedup{p:g}", {"pool_dedup_pct": p})
    return out


def cells_gest():
    out = []
    def add(name, over=None, flags=None):
        o = dict(BASE_OVER); o.update(over or {})
        f = dict(BASE_FLAGS); f.update(flags or {})
        out.append({"id": name, "over": o, "flags": f})
    add("base")
    for rr in (2.5, 3.0, 3.5):
        add(f"rr{rr:g}", {"min_rr": rr})
    for lo, hi in ((0.6, 1.0), (0.4, 1.5), (0.8, 1.6), (0.3, 1.0)):
        add(f"stop{lo:g}_{hi:g}", {"min_stop_pct": lo, "max_stop_pct": hi})
    for h in (144, 576, 864):
        add(f"hold{h}", flags={"max_hold_bars": h})
    for cr in (0.15, 0.20, 0.30):
        add(f"cost{cr:g}", {"max_cost_r": cr})
    for tm in (2.0, 5.0):
        add(f"tmax{tm:g}", {"target_max_distance_pct": tm})
    add("tbuckets3", {"min_target_buckets": 3})
    add("buf02", {"stop_buffer_pct": 0.02})
    add("buf15", {"stop_buffer_pct": 0.15})
    return out


def cells_ctx():
    out = []
    def add(name, over=None, flags=None):
        o = dict(BASE_OVER); o.update(over or {})
        f = dict(BASE_FLAGS); f.update(flags or {})
        out.append({"id": name, "over": o, "flags": f})
    add("base")
    add("noregime", flags={"no_regime": True})
    add("cascade_veto", flags={"cascade": "veto"})
    add("cascade_cost", flags={"cascade": "veto_cost"})
    for thr in (0.005, 0.01, 0.02):
        add(f"fund{thr:g}_pay", flags={"funding_thr": thr, "funding_mode": "paying"})
        add(f"fund{thr:g}_rec", flags={"funding_thr": thr, "funding_mode": "receiving"})
    add("mtf_enforce", flags={"mtf": "enforce"})
    add("dailyloss", flags={"daily_limit_r": 4.0})
    add("thru1", flags={"FILL_THROUGH_BP": 1.0})
    add("thru2", flags={"FILL_THROUGH_BP": 2.0})
    return out


def cells_ctl():
    out = []
    def add(name, over=None, flags=None):
        o = dict(BASE_OVER); o.update(over or {})
        f = dict(BASE_FLAGS); f.update(flags or {})
        out.append({"id": name, "over": o, "flags": f})
    add("base")
    add("random", flags={"control": "random"})
    add("mirror", flags={"control": "mirror"})
    return out


def cells_combo(names):
    out = []
    def add(name, over=None, flags=None):
        o = dict(BASE_OVER); o.update(over or {})
        f = dict(BASE_FLAGS); f.update(flags or {})
        out.append({"id": name, "over": o, "flags": f})
    add("base")
    for nm, over, flags in names:
        add(nm, over, flags)
    return out


STAGES = {"sel": cells_sel, "gest": cells_gest, "ctx": cells_ctx, "ctl": cells_ctl}


# --------------------------------------------------------------- main
def execute(cells, jobs, tag):
    t0 = time.time()
    if jobs <= 1:
        init_worker()
        rows = [run_cell(c) for c in cells]
    else:
        with mp.Pool(jobs, initializer=init_worker) as pool:
            rows = list(pool.imap_unordered(run_cell, cells, chunksize=1))
    order = {c["id"]: i for i, c in enumerate(cells)}
    rows.sort(key=lambda r: order[r["id"]])
    out = ROOT / "results"
    out.mkdir(exist_ok=True)
    (out / f"tune57_{tag}.json").write_text(json.dumps(rows, ensure_ascii=False, indent=1), encoding="utf-8")
    cols = ["id", "n_tr", "avgR_tr", "ic_lo_tr", "n_te", "avgR_te", "ic_lo_te", "ic_hi_te",
            "sumR_te", "pf_te", "win_te", "ddR_te", "mpos_tr", "mpos_te"]
    with open(out / f"tune57_{tag}.csv", "w", newline="", encoding="utf-8") as fh:
        w = csv.writer(fh)
        w.writerow(cols)
        for r in rows:
            tr, te = r["train"], r["test"]
            w.writerow([r["id"], tr["n"], round(tr["avgR"], 4), round(tr["ic_lo"], 3),
                        te["n"], round(te["avgR"], 4), round(te["ic_lo"], 3), round(te["ic_hi"], 3),
                        round(te["sumR"], 2), round(te["pf"], 3), round(te["win%"], 1),
                        round(te["ddR"], 2), f"{tr['months_pos']}/{tr['months']}",
                        f"{te['months_pos']}/{te['months']}"])
    print(f"{'celda':18s} {'nTR':>4s} {'avgR_TR':>8s} {'nTE':>4s} {'avgR_TE':>8s} "
          f"{'IC95_TE':>17s} {'sumR_TE':>8s} {'PF':>5s} {'dd':>6s} {'m+':>6s}")
    for r in rows:
        tr, te = r["train"], r["test"]
        print(f"{r['id']:18s} {tr['n']:4d} {tr['avgR']:+8.3f} {te['n']:4d} {te['avgR']:+8.3f} "
              f"[{te['ic_lo']:+.3f},{te['ic_hi']:+.3f}] {te['sumR']:+8.2f} {te['pf']:5.2f} "
              f"{te['ddR']:6.2f} {str(te['months_pos'])+'/'+str(te['months']):>6s}")
    print(f"— {len(rows)} celdas en {time.time()-t0:.0f}s → results/tune57_{tag}.csv")
    return rows


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--stage", default="sel")
    ap.add_argument("--jobs", type=int, default=10)
    args = ap.parse_args()
    if args.stage == "combo":
        spec = json.loads((ROOT / "results" / "tune57_combo_spec.json").read_text(encoding="utf-8"))
        names = [(s["id"], s["over"], s["flags"]) for s in spec]
        cells = cells_combo(names)
        execute(cells, args.jobs, "combo")
        return 0
    if args.stage == "all":
        for st in ("sel", "gest", "ctx", "ctl"):
            execute(STAGES[st](), args.jobs, st)
        return 0
    execute(STAGES[args.stage](), args.jobs, args.stage)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
