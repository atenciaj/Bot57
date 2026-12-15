#!/usr/bin/env python3
"""Backtest de BOT57 sobre datos históricos de Binance Vision.

    python backtest57.py --months 2026-08 --control none
    python backtest57.py --months 2026-08 --control random

Reutiliza la misma lógica de zonas que el bot (liqmap.zones) para que el mapa
del backtest y el del live no puedan divergir. Todo es as-of: en la vela i solo
se usan datos con timestamp <= i.
"""
from __future__ import annotations

import argparse
import datetime as dt
import glob
import json
import math
import random
import statistics
import sys
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parent
BOT = ROOT.parent
sys.path.insert(0, str(BOT))          # liqmap vive en el propio repo, junto a bot57.py
import liqmap  # noqa: E402

MMR = 0.005
LEVS = (10, 25, 50, 100)
GRID = np.arange(-120, 121)
STEP = 1 + 0.05 / 100          # bucket_pct = 0,05 % (el del live)
LOGS = math.log(STEP)


# ----------------------------------------------------------------- datos
def expand_months(spec: list[str]) -> list[str]:
    """["2025-12","2026-11"] → los 12 meses del rango; una lista mayor se usa tal cual."""
    if len(spec) != 2:
        return spec
    y0, m0 = (int(x) for x in spec[0].split("-"))
    y1, m1 = (int(x) for x in spec[1].split("-"))
    out, y, m = [], y0, m0
    while (y, m) <= (y1, m1):
        out.append(f"{y:04d}-{m:02d}")
        m += 1
        if m == 13:
            y, m = y + 1, 1
    return out


def load(months: list[str], interval: str = "5m") -> dict:
    kl_files = sorted(glob.glob(str(ROOT / "data" / "klines" / f"*-{interval}-*.csv")))
    me_files = sorted(glob.glob(str(ROOT / "data" / "metrics" / "*.csv")))
    ts, o, h, l, c, vol, tb = [], [], [], [], [], [], []
    for f in kl_files:
        mon = Path(f).stem.split(f"-{interval}-")[1]
        if mon not in months:
            continue
        with open(f, encoding="utf-8") as fh:
            next(fh)
            for line in fh:
                p = line.rstrip("\n").split(",")
                if len(p) < 11 or not p[0].lstrip("-").isdigit():
                    continue
                ts.append(int(p[0])); o.append(float(p[1])); h.append(float(p[2]))
                l.append(float(p[3])); c.append(float(p[4])); vol.append(float(p[5]))
                tb.append(float(p[9]))
    oi_ts, oi_val = [], []
    for f in me_files:
        mon = Path(f).stem.split("-metrics-")[1][:7]
        if mon not in months:
            continue
        with open(f, encoding="utf-8") as fh:
            next(fh)
            for line in fh:
                p = line.rstrip("\n").split(",")
                if len(p) < 4:
                    continue
                t = dt.datetime.strptime(p[0], "%Y-%m-%d %H:%M:%S").replace(tzinfo=dt.timezone.utc)
                oi_ts.append(int(t.timestamp() * 1000))
                oi_val.append(float(p[3]))
    fu = []
    for f in sorted(glob.glob(str(ROOT / "data" / "funding" / "*.csv"))):
        with open(f, encoding="utf-8") as fh:
            head = fh.readline().rstrip("\n").split(",")
            if head and head[0].lstrip("-").isdigit():
                fh.seek(0)
                ti, ri = 0, len(head) - 1
            else:
                low = [h.lower() for h in head]
                ti = next((i for i, h in enumerate(low) if "time" in h), 0)
                ri = next((i for i, h in enumerate(low) if "rate" in h), len(head) - 1)
            for line in fh:
                q = line.rstrip("\n").split(",")
                if len(q) <= max(ti, ri):
                    continue
                try:
                    fu.append((int(float(q[ti])), float(q[ri])))
                except ValueError:
                    continue
    order = np.argsort(np.array(ts))
    d = {
        "ts": np.array(ts, dtype=np.int64)[order],
        "open": np.array(o)[order], "high": np.array(h)[order],
        "low": np.array(l)[order], "close": np.array(c)[order],
        "vol": np.array(vol)[order], "taker_buy": np.array(tb)[order],
    }
    o = np.argsort(np.array(oi_ts))
    ots = np.array(oi_ts, dtype=np.int64)[o]
    ovals = np.array(oi_val)[o]
    # as-of: para cada vela, el último OI conocido con timestamp <= apertura de la vela
    pos = np.searchsorted(ots, d["ts"], side="right") - 1
    d["oi"] = np.where(pos >= 0, ovals[np.clip(pos, 0, len(ovals) - 1)], np.nan)
    # OI: arrastrar el último valor conocido (as-of) para no perder barras
    last = np.nan
    for i in range(len(d["oi"])):
        if np.isnan(d["oi"][i]):
            d["oi"][i] = last
        else:
            last = d["oi"][i]
    if fu:
        fu.sort()
        fts = np.array([x[0] for x in fu], dtype=np.int64)
        fvl = np.array([x[1] for x in fu])
        posf = np.searchsorted(fts, d["ts"], side="right") - 1
        d["funding"] = np.where(posf >= 0, fvl[np.clip(posf, 0, len(fvl) - 1)], np.nan)
    else:
        d["funding"] = np.full(len(d["ts"]), np.nan)
    return d


# ----------------------------------------------------------------- mapa
class Mapa:
    """Reproduce liqmap.build as-of cada vela, con ventana y semivida."""

    def __init__(self, d: dict, window: int = 500, half_life_h: float = 12.0,
                 attrib: str = "color", min_imb: float = 0.0, weight_imb: bool = False,
                 ghosts: str = "ignore"):
        """attrib: "color" = lado por el signo de la vela (lo que hace el bot hoy);
        "taker" = lado por el desequilibrio del volumen agresivo de esa vela."""
        self.d = d
        self.W = window
        self.hl = half_life_h
        n = len(d["ts"])
        self.n = n
        di = np.zeros(n)
        oi = d["oi"]
        di[1:] = np.diff(oi)
        ret = np.zeros(n)
        ret[1:] = np.diff(d["close"]) / d["close"][:-1]
        vol = np.where(d["vol"] > 0, d["vol"], np.nan)
        self.imb = np.nan_to_num((2 * d["taker_buy"] - d["vol"]) / vol)
        # ghosts: "ignore" = solo deltas positivos (liqmap.build actual);
        # "subtract" = los deltas negativos restan en su mismo cubo (cierre/liquidacion);
        # "expireNN" = positivos, pero descartando entradas de mas de NN horas.
        self.ghosts = ghosts
        self.age_limit_h = float(ghosts.split(":", 1)[1]) if ghosts.startswith("expire") else 0.0
        self.doi = di.copy() if ghosts == "subtract" else np.where(di > 0, di, 0.0)
        self._nz = self.doi != 0
        self.ret = ret
        self.entry = d["close"]
        if attrib == "taker":
            self.side = np.where(self.imb > 0, 1, -1)
            self.wmult = (0.5 + np.abs(self.imb)) if weight_imb else np.ones(n)
            self.valid = (np.abs(self.imb) >= min_imb) & self._nz
        else:
            self.side = np.where(ret > 0, 1, -1)
            self.wmult = np.ones(n)
            self.valid = (np.abs(ret) >= 0.0002) & self._nz
        self.valid[0] = False

    def series_at(self, i: int) -> tuple[dict, np.ndarray] | None:
        lo = max(0, i - self.W + 1)
        js = np.arange(lo, i + 1)
        js = js[self.valid[js]]
        if len(js) < 40:
            return None
        price = float(self.d["close"][i])
        age_h = (self.d["ts"][i] - self.d["ts"][js]) / 3_600_000.0
        if self.age_limit_h:
            keep_age = age_h <= self.age_limit_h
            js, age_h = js[keep_age], age_h[keep_age]
            if len(js) < 40:
                return None
        w = self.doi[js] * (0.5 ** (age_h / self.hl)) * self.wmult[js]
        ent = self.entry[js]
        side = self.side[js]
        out = {}
        for sname, sval in (("long", 1), ("short", -1)):
            m = side == sval
            if not m.any():
                out[sname] = {lev: np.zeros(len(GRID)) for lev in LEVS}
                continue
            for lev in LEVS:
                f = (1 - 1 / lev + MMR) if sval == 1 else (1 + 1 / lev - MMR)
                liq = ent[m] * f
                k = np.round(np.log(liq / price) / LOGS).astype(int)
                keep = (k >= GRID[0]) & (k <= GRID[-1])
                if not keep.any():
                    out.setdefault(sname, {})[lev] = np.zeros(len(GRID))
                    continue
                idx = k[keep] - GRID[0]
                acc = np.bincount(idx, weights=w[m][keep], minlength=len(GRID))
                if self.ghosts == "subtract":
                    np.clip(acc, 0, None, out=acc)
                mx = acc.max()
                out.setdefault(sname, {})[lev] = (acc / mx * 100) if mx > 0 else acc
        return out, GRID

    def grid_prices(self, i: int) -> np.ndarray:
        return self.d["close"][i] * STEP ** GRID


def squeeze_metrics(series: dict, band_pct: float = 3.0) -> dict:
    """Combustible de liquidación 100x a cada lado del precio (imán de liquidez).

    fuel_up   = suma de scores short_100 en (0, band_pct] arriba
    fuel_dn   = suma de scores long_100  en [−band_pct, 0) abajo
    ratio     = fuel_up / max(fuel_dn, 1)
    peak_up_pct / peak_dn_pct = distancia % del primer pico con score >= 50
    """
    try:
        up = series["short"][100]
        dn = series["long"][100]
    except Exception:  # noqa: BLE001
        return {"fuel_up": 0.0, "fuel_dn": 0.0, "ratio": 1.0,
                "peak_up_pct": None, "peak_dn_pct": None}
    k_hi = int(round(band_pct / 100 / math.log(STEP)))
    mu = (GRID >= 1) & (GRID <= k_hi)
    md = (GRID <= -1) & (GRID >= -k_hi)
    fu = float(np.sum(up[mu]))
    fd = float(np.sum(dn[md]))
    pu = [float(GRID[i]) * 0.05 for i in range(len(GRID))
          if 1 <= GRID[i] <= k_hi and up[i] >= 50.0]
    pd = [float(-GRID[i]) * 0.05 for i in range(len(GRID))
          if -k_hi <= GRID[i] <= -1 and dn[i] >= 50.0]
    return {"fuel_up": fu, "fuel_dn": fd, "ratio": fu / max(fd, 1.0),
            "peak_up_pct": (min(pu) if pu else None),
            "peak_dn_pct": (min(pd) if pd else None)}


def zonas_tier(series: dict, side: str, prices, lev: int, min_score=5.0, min_len=2) -> list[dict]:
    others = [(l, series[side][l].tolist()) for l in LEVS if l != lev]
    zs = liqmap.zones(series[side][lev].tolist(), list(prices), min_score, min_len, others)
    for z in zs:
        z["weight"] = float(z.get("score", 0)) * max(1, int(z.get("buckets", 1)))
        z["tier"] = lev
    zs.sort(key=lambda z: z["weight"], reverse=True)
    return zs


def zonas(series: dict, side: str, prices, min_score=5.0, min_len=2) -> list[dict]:
    """Zonas del tier 100x con confluencia de los otros tiers; orden por peso."""
    others = [(lev, series[side][lev].tolist()) for lev in LEVS if lev != 100]
    zs = liqmap.zones(series[side][100].tolist(), list(prices), min_score, min_len, others)
    for z in zs:
        z["weight"] = float(z.get("score", 0)) * max(1, int(z.get("buckets", 1)))
    zs.sort(key=lambda z: z["weight"], reverse=True)
    return zs


# ----------------------------------------------------------------- régimen
def ema(vals: list[float], n: int) -> float:
    k = 2 / (n + 1)
    e = vals[0]
    for v in vals[1:]:
        e = v * k + e * (1 - k)
    return e


def bias_1h(d: dict, i: int, n: int = 200, lb: int = 6) -> int:
    """Sesgo con EMA200 de 1 h usando solo velas cerradas hasta i."""
    hour = d["ts"][i] // 3_600_000
    closes = []
    j = i
    cur = None
    while j >= 0 and len(closes) < n + lb + 2:
        h = int(d["ts"][j] // 3_600_000)
        if cur is None:
            cur = h
            closes.append(float(d["close"][j]))
        elif h != cur:
            cur = h
            closes.append(float(d["close"][j]))
        j -= 12
    closes.reverse()
    if len(closes) < n + lb:
        return 0
    e_now = ema(closes[-n - lb:], n)
    e_then = ema(closes[-n - 2 * lb:-lb], n)
    slope = (e_now / e_then - 1) * 100
    px = closes[-1]
    if px > e_now and slope >= 0:
        return 1
    if px < e_now and slope <= 0:
        return -1
    return 0


# ----------------------------------------------------------------- costes
FEE_MAKER = 0.0002
FEE_TAKER = 0.0005
SLIP_STOP = 0.0005
# penetración mínima del nivel para dar el fill por bueno (pb). 0 = simple toque,
# que es optimista: en un libro real la cola puede no llenarse.
FILL_THROUGH_BP = 0.0


# ----------------------------------------------------------------- motor
def run(d: dict, c: dict, control: str = "none", max_hold_bars: int = 288,
        seed: int = 7, use_partial: bool = True, attrib: str = "color",
        min_imb: float = 0.0, weight_imb: bool = False, cooldown_bars: int = 6,
        daily_limit_r: float = 0.0,
        half_life_h: float = 12.0, verbose: bool = False, ghosts: str = "ignore",
        cascade: str = "off", funding_thr: float = 0.0,
        funding_mode: str = "paying", mtf="none", mtf_mode: str = "off",
        no_regime: bool = False, squeeze: str = "off",
        squeeze_ratio: float = 2.0) -> dict:
    mp = Mapa(d, window=int(c.get("range_lookback", 96)) * 5, half_life_h=half_life_h,
              attrib=attrib, min_imb=min_imb, weight_imb=weight_imb, ghosts=ghosts)
    rnd = random.Random(seed)
    n = len(d["ts"])
    trades = []
    # --- guardia de cascada: caida brusca de OI agregado -> ventana de veto
    lb = int(c.get("cascade_lookback_bars", 12))
    win = int(c.get("cascade_cooldown_bars", 24))
    drop = float(c.get("cascade_oi_drop_pct", 20.0)) / 100.0
    blocked = np.zeros(n, dtype=bool)
    events = 0
    if cascade != "off" and n > lb + 1:
        with np.errstate(invalid="ignore", divide="ignore"):
            shock = np.zeros(n)
            shock[lb:] = (d["oi"][lb:] - d["oi"][:-lb]) / np.abs(d["oi"][:-lb])
        ev = np.flatnonzero(np.nan_to_num(shock, nan=0.0) <= -drop)
        events = int(ev.size)
        for e in ev:
            blocked[e:e + win] = True
    fills_by_pool: dict = {}
    cooldown = {"LONG": None, "SHORT": None}
    daily_r: dict[int, float] = {}
    per_day: dict = {}
    i = 300
    while i < n - 8:
        day = d["ts"][i] // 86_400_000
        s = mp.series_at(i)
        if s is None:
            i += 1
            continue
        series, _grid = s
        price = float(d["close"][i])
        sq = squeeze_metrics(series) if squeeze != "off" else None
        prices = mp.grid_prices(i)
        rng_hi = float(d["high"][i - 96:i].max())
        rng_lo = float(d["low"][i - 96:i].min())
        if (rng_hi - rng_lo) / price * 100 < c["min_range_pct"]:
            i += 1
            continue
        bias = 0 if no_regime else bias_1h(d, i)
        if cascade == "veto" and blocked[i]:
            i += 1
            continue
        for side, name in ((1, "LONG"), (-1, "SHORT")):
            if bias and bias != side:
                continue
            if squeeze == "veto" and sq:
                if side == -1 and sq["ratio"] >= squeeze_ratio:
                    continue
                if side == 1 and sq["ratio"] <= 1.0 / squeeze_ratio:
                    continue
            msc = mtf.score(i, int(d["ts"][i])) if mtf is not None and mtf != "none" else 0.0
            if mtf_mode == "enforce" and mtf not in (None, "none") and abs(msc) >= mtf.thr:
                if side != (1 if msc > 0 else -1):
                    continue
            if funding_thr > 0:
                fv = float(d["funding"][i])
                if np.isfinite(fv) and abs(fv) * 100 > funding_thr:
                    same = (fv > 0) == (side == 1)   # True = este lado paga el funding
                    if (funding_mode == "paying" and not same) or (funding_mode == "receiving" and same):
                        continue
            if cooldown[name] is not None and i - cooldown[name] < cooldown_bars:
                continue
            if per_day.get(day, 0) >= int(c["max_trades_day"]):
                continue
            if daily_limit_r > 0 and daily_r.get(day, 0.0) <= -daily_limit_r:
                continue
            if control == "random":
                dist = rnd.uniform(0.30, 0.60) / 100
                entry = price * (1 - dist) if side == 1 else price * (1 + dist)
                risk_pct = c["min_stop_pct"] / 100
                stop = entry * (1 - risk_pct) if side == 1 else entry * (1 + risk_pct)
                target = entry + side * abs(entry - stop) * c["min_rr"]
                zone = {"from": min(entry, stop), "to": max(entry, stop)}
            else:
                zs = zonas(series, "long" if side == 1 else "short", prices)
                cand, entry, stop, target, zone = None, None, None, None, None
                for z in zs:
                    if z.get("buckets", 0) < c["min_zone_buckets"] or z.get("score", 0) < c["min_zone_score"]:
                        continue
                    if int(z.get("tiers", 1)) < int(c.get("min_zone_tiers", 1)):
                        continue
                    lvl = float(z["to"]) if side == 1 else float(z["from"])
                    dist = (price - lvl) / price if side == 1 else (lvl - price) / price
                    if dist < 0 or dist > c["max_distance_pct"] / 100:
                        continue
                    if not (rng_lo <= lvl <= rng_hi):
                        continue
                    if dist > c["limit_approach_pct"] / 100:
                        continue
                    st = float(z["from"]) * (1 - c["stop_buffer_pct"] / 100) if side == 1 \
                        else float(z["to"]) * (1 + c["stop_buffer_pct"] / 100)
                    if abs(lvl - st) / lvl > c["max_stop_pct"] / 100:
                        continue
                    if abs(lvl - st) / lvl < c["min_stop_pct"] / 100:
                        st = lvl * (1 - side * c["min_stop_pct"] / 100)
                    risk = abs(lvl - st)
                    # objetivo: clúster del lado contrario, nearest con rr >= min_rr
                    opp = "short" if side == 1 else "long"
                    tgt, mejor = None, None
                    cands = []
                    for lev in (100, 50, 25):
                        for zz in zonas_tier(series, opp, prices, lev):
                            if zz.get("buckets", 0) < 2:
                                continue
                            zf, zt = float(zz["from"]), float(zz["to"])
                            if side == 1:
                                if zf <= lvl or (zt - lvl) / lvl > c["target_max_distance_pct"] / 100:
                                    continue
                                rr = (zt - lvl) / risk
                                cands.append((zf - lvl, rr, zt))
                            else:
                                if zt >= lvl or (lvl - zf) / lvl > c["target_max_distance_pct"] / 100:
                                    continue
                                rr = (lvl - zf) / risk
                                cands.append((lvl - zt, rr, zf))
                    cands = [x for x in cands if x[1] >= c["min_rr"]]
                    if cands:
                        cands.sort(key=lambda x: x[0])
                        tgt = cands[0][2]
                    if tgt is None:
                        continue
                    notional = min(c["equity"] * c["risk_per_trade_pct"] / 100 / (risk / lvl),
                                   c["max_notional_per_side"])
                    risk_usd = notional * risk / lvl
                    fric = (FEE_MAKER * 2 + FEE_TAKER + SLIP_STOP)
                    if cascade == "veto_cost" and blocked[i]:
                        fric *= float(c.get("cascade_cost_mult", 3.0))
                    if notional * fric / risk_usd > c["max_cost_r"]:
                        continue
                    entry, stop, target, zone = lvl, st, tgt, z
                    break
                if entry is None:
                    continue
                if control == "mirror":
                    # misma distancia y mismo R:R, pero el nivel reflejado al otro lado
                    dlev = abs(price - entry) / price
                    risk0 = abs(entry - stop)
                    rr0 = abs(target - entry) / risk0
                    entry = price * (1 + dlev) if side == 1 else price * (1 - dlev)
                    stop = entry - side * risk0
                    target = entry + side * risk0 * rr0
                mid_now = (float(zone["from"]) + float(zone["to"])) / 2
                if any(abs(m - mid_now) / mid_now <= c["pool_dedup_pct"] / 100
                       and d["ts"][i] - t0 < c["pool_dedup_hours"] * 3600_000
                       for (nm, m), t0 in fills_by_pool.items() if nm == name):
                    continue
            # ---- buscar fill en las 6 velas siguientes
            through = entry * (1 - side * FILL_THROUGH_BP / 10_000)
            fill = None
            for k in range(i + 1, min(i + 7, n)):
                if side == 1 and d["low"][k] <= through:
                    fill = k
                    break
                if side == -1 and d["high"][k] >= through:
                    fill = k
                    break
            if fill is None:
                i += 1
                continue
            fills_by_pool[(name, (float(zone["from"]) + float(zone["to"])) / 2)] = d["ts"][fill]
            per_day[day] = per_day.get(day, 0) + 1
            cooldown[name] = fill
            # ---- gestión
            risk = abs(entry - stop)
            qty = 1.0
            left = 1.0
            partial = False
            stop_now = stop
            realized = 0.0
            reason = "timeout"
            k = fill
            while k < min(fill + max_hold_bars, n):
                hi, lo = float(d["high"][k]), float(d["low"][k])
                if (side == 1 and lo <= stop_now) or (side == -1 and hi >= stop_now):
                    px = stop_now * (1 - side * SLIP_STOP)
                    gross = (px - entry) * side * left
                    fee = px * left * FEE_TAKER
                    realized += gross - fee
                    reason = "stop" if stop_now != entry else "be"
                    left = 0.0
                    break
                if use_partial and not partial and ((side == 1 and hi >= entry + risk)
                                                    or (side == -1 and lo <= entry - risk)):
                    half = left * 0.5
                    px = entry + side * risk
                    gross = (px - entry) * side * half
                    fee = px * half * FEE_MAKER
                    realized += gross - fee
                    left -= half
                    partial = True
                    stop_now = entry
                if (side == 1 and hi >= target) or (side == -1 and lo <= target):
                    px = target
                    gross = (px - entry) * side * left
                    fee = px * left * FEE_MAKER
                    realized += gross - fee
                    left = 0.0
                    reason = "target"
                    break
                k += 1
            if left > 0:
                px = float(d["close"][min(k, n - 1)])
                gross = (px - entry) * side * left
                fee = px * left * FEE_TAKER
                realized += gross - fee
                reason = "timeout"
            entry_fee = entry * (FEE_MAKER)
            r = (realized - entry_fee) / risk
            daily_r[day] = daily_r.get(day, 0.0) + r
            mk = {}
            for h in (1, 5, 15, 30, 60):
                kk = fill + h
                if kk < n:
                    mk[h] = (float(d["close"][kk]) - entry) * side / entry * 10_000
            trades.append({"mk": mk, "side": name, "entry": entry, "stop": stop, "target": target,
                           "r": r, "reason": reason, "ts": int(d["ts"][fill]),
                           "bars": k - fill, "rr": (target - entry) * side / risk, "mtf": msc})
            i = k + 1 if reason != "timeout" else fill + 1
            break
        else:
            i += 1
    return {"trades": trades, "cascade_events": events, "funding_thr": funding_thr}


def markouts(trades: list[dict]) -> dict:
    """Desplazamiento medio a favor tras el fill (pb). Aísla la calidad de la señal."""
    out = {}
    for h in (1, 5, 15, 30, 60):
        vals = [t["mk"][h] for t in trades if h in t.get("mk", {})]
        if not vals:
            continue
        mu = statistics.mean(vals)
        sd = statistics.pstdev(vals) or 1e-9
        out[h] = {"n": len(vals), "mean_bp": round(mu, 2), "median_bp": round(statistics.median(vals), 2),
                  "t": round(mu / (sd / math.sqrt(len(vals))), 2)}
    return out


def _tf_bars(d: dict, minutes: int):
    """Agrupa las velas base en barras de `minutes` (as-of: solo OHLC agregado)."""
    step = minutes * 60_000
    starts: list[int] = []
    o: list[float] = []
    h: list[float] = []
    l: list[float] = []
    c: list[float] = []
    for i in range(len(d["ts"])):
        b = int(d["ts"][i] // step) * step
        if not starts or starts[-1] != b:
            starts.append(b)
            o.append(float(d["open"][i]))
            h.append(float(d["high"][i]))
            l.append(float(d["low"][i]))
            c.append(float(d["close"][i]))
        else:
            h[-1] = max(h[-1], float(d["high"][i]))
            l[-1] = min(l[-1], float(d["low"][i]))
            c[-1] = float(d["close"][i])
    return starts, o, h, l, c


class MTF:
    """Contexto multi-temporal del backtest, con el mismo clasificador que el live.

    Usa solo la última barra CERRADA de cada temporalidad en el instante i, y
    cachea el estado por barra: el coste no depende del número de señales.
    """

    TF_MIN = {"1m": 1, "5m": 5, "15m": 15, "1h": 60, "4h": 240, "1d": 1440}

    def __init__(self, d: dict, c: dict, base_minutes: int = 5, window: int = 300):
        sys.path.insert(0, str(BOT))
        import bot57  # noqa: E402
        self.bot57 = bot57
        cc = dict(c.get("mtf") or {})
        self.tfs = cc.get("tfs") or {"1m": 0.5, "15m": 1.0, "1h": 1.5, "4h": 2.0, "1d": 2.5}
        self.rules = cc.get("rules") or {}
        self.thr = float(cc.get("bias_threshold", 0.25))
        self.window = window
        self.bars = {}
        for tf, w in self.tfs.items():
            minutes = self.TF_MIN.get(tf)
            if not minutes or minutes < base_minutes:   # 1m no existe en datos de 5m
                continue
            self.bars[tf] = (_tf_bars(d, minutes), minutes, float(w))
        self.cache: dict[str, dict] = {tf: {} for tf in self.bars}

    def _state(self, tf: str, j: int) -> tuple[int, float]:
        hit = self.cache[tf].get(j)
        if hit is not None:
            return hit
        (starts, o, h, l, c), _m, _w = self.bars[tf]
        lo = max(0, j - self.window + 1)
        ks = [[starts[k], o[k], h[k], l[k], c[k], 0.0] for k in range(lo, j + 1)]
        s = self.bot57.tf_state(ks, self.rules)
        val = (int(s["dir"]), float(s["strength"]))
        self.cache[tf][j] = val
        return val

    def score(self, i: int, ts: int) -> float:
        num = den = 0.0
        for tf, (bars, minutes, w) in self.bars.items():
            starts = bars[0]
            step = minutes * 60_000
            j = int(np.searchsorted(starts, ts - step, side="right")) - 1
            if j < 0:
                continue
            dirn, strg = self._state(tf, j)
            num += w * dirn * strg
            den += w
        return (num / den) if den else 0.0


def stats(trades: list[dict]) -> dict:
    if not trades:
        return {"n": 0}
    rs = [t["r"] for t in trades]
    wins = [r for r in rs if r > 0]
    losses = [r for r in rs if r <= 0]
    pf = (sum(wins) / abs(sum(losses))) if losses and sum(losses) != 0 else float("inf")
    return {"n": len(rs), "win%": 100 * len(wins) / len(rs),
            "avgR": statistics.mean(rs), "sumR": sum(rs),
            "pf": pf, "best": max(rs), "worst": min(rs),
            "sides": {s: sum(1 for t in trades if t["side"] == s) for s in ("LONG", "SHORT")},
            "avgR_long": statistics.mean([t["r"] for t in trades if t["side"] == "LONG"]) if any(t["side"] == "LONG" for t in trades) else 0,
            "avgR_short": statistics.mean([t["r"] for t in trades if t["side"] == "SHORT"]) if any(t["side"] == "SHORT" for t in trades) else 0,
            "reasons": {k: sum(1 for t in trades if t["reason"] == k) for k in ("target", "stop", "be", "timeout")}}


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--months", nargs="+", default=["2026-08"])
    ap.add_argument("--control", default="none", choices=["none", "random", "mirror"])
    ap.add_argument("--no-costs", action="store_true")
    ap.add_argument("--attrib", default="color", choices=["color", "taker"])
    ap.add_argument("--tf", default="5m")
    ap.add_argument("--min-imb", type=float, default=0.0)
    ap.add_argument("--weight-imb", action="store_true")
    ap.add_argument("--ghosts", default="ignore",
                    choices=["ignore", "subtract", "expire:24", "expire:36"])
    ap.add_argument("--cascade", default="off", choices=["off", "veto", "veto_cost"])
    ap.add_argument("--cascade-drop", type=float, default=0.0,
                    help="%% de caida de OI para marcar cascada (0 = el del config, 20)")
    ap.add_argument("--funding-thr", type=float, default=0.0,
                    help="veto si |funding| > thr %% (0 = off)")
    ap.add_argument("--funding-mode", default="paying", choices=["paying", "receiving"],
                    help="paying: solo operar cuando el funding lo paga tu lado · receiving: solo cuando lo cobras")
    ap.add_argument("--config", default=str(BOT / "config.json"))
    ap.add_argument("--json", action="store_true")
    ap.add_argument("--no-partial", action="store_true")
    ap.add_argument("--max-hold", type=int, default=288)
    ap.add_argument("--mtf", default="off", choices=["off", "shadow", "enforce"],
                    help="contexto multi-temporal: off = ignorar · shadow = medir · enforce = filtrar el lado")
    ap.add_argument("--mtf-thr", type=float, default=0.0,
                    help="umbral de |score| para considerar sesgo (0 = el del config, 0.25)")
    ap.add_argument("--show", type=int, default=0)
    ap.add_argument("--no-regime", action="store_true",
                    help="A/B: desactiva el filtro de regimen (EMA200 1h) para medir su contribucion")
    ap.add_argument("--squeeze", default="off", choices=["off", "veto"],
                    help="imán de liquidez 100x: veto del lado con demasiado combustible en contra")
    ap.add_argument("--squeeze-ratio", type=float, default=2.0,
                    help="umbral fuel_up/fuel_dn (banda ±3%)")
    ap.add_argument("--fill-through-bp", type=float, default=0.0,
                    help="pb de penetracion del nivel exigidos para dar el fill (0 = simple toque, optimista)")
    ap.add_argument("--daily-loss", action="store_true",
                    help="aplica el limite de perdida diaria del config (daily_loss_pct / risk_per_trade_pct en R)")
    args = ap.parse_args()
    global FEE_MAKER, FEE_TAKER, SLIP_STOP, FILL_THROUGH_BP
    FILL_THROUGH_BP = max(0.0, args.fill_through_bp)
    if args.no_costs:
        FEE_MAKER = FEE_TAKER = SLIP_STOP = 0.0
    c = json.loads(Path(args.config).read_text(encoding="utf-8"))
    daily_limit_r = 0.0
    if args.daily_loss:
        # el limite vive en % de equity; en R es (perdida diaria % / riesgo por operacion %)
        daily_limit_r = (float(c.get("daily_loss_pct", 2.0))
                         / float(c.get("risk_per_trade_pct", 0.5)))
    if args.cascade_drop > 0:
        c["cascade_oi_drop_pct"] = args.cascade_drop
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
    c.setdefault("equity", 500.0)
    c.setdefault("risk_per_trade_pct", 0.5)
    c.setdefault("max_notional_per_side", 500.0)
    c.setdefault("max_cost_r", 0.35)
    c.setdefault("pool_dedup_pct", 0.25)
    c.setdefault("pool_dedup_hours", 24)
    args.months = expand_months(args.months)
    d = load(args.months, interval=args.tf)
    if not len(d["ts"]):
        print("sin datos")
        return 1
    span = (d["ts"][-1] - d["ts"][0]) / 86_400_000
    print(f"datos: {len(d['ts'])} velas 5m · {span:.0f} días · "
          f"{dt.datetime.utcfromtimestamp(d['ts'][0]/1000):%Y-%m-%d} → "
          f"{dt.datetime.utcfromtimestamp(d['ts'][-1]/1000):%Y-%m-%d}")
    res = run(d, c, control=args.control, max_hold_bars=args.max_hold,
              use_partial=not args.no_partial, attrib=args.attrib,
              min_imb=args.min_imb, weight_imb=args.weight_imb, ghosts=args.ghosts,
              cascade=args.cascade, funding_thr=args.funding_thr,
              funding_mode=args.funding_mode, daily_limit_r=daily_limit_r,
              mtf=(MTF(d, c) if args.mtf != "off" else "none"),
              mtf_mode=("enforce" if args.mtf == "enforce" else "shadow"),
              no_regime=args.no_regime, squeeze=args.squeeze,
              squeeze_ratio=args.squeeze_ratio)
    if args.mtf != "off":
        thr = args.mtf_thr if args.mtf_thr > 0 else float((c.get("mtf") or {}).get("bias_threshold", 0.25))
        buckets: dict[str, list[dict]] = {"a favor": [], "contra": [], "lateral": []}
        for t in res["trades"]:
            sc = float(t.get("mtf") or 0.0)
            side = 1 if t["side"] == "LONG" else -1
            key = "lateral" if abs(sc) < thr else ("a favor" if sc * side > 0 else "contra")
            buckets[key].append(t)
        print(f"— contexto MTF (umbral {thr}) — 1m no existe en datos de 5m; 15m/1h/4h/1d")
        for k, tsx in buckets.items():
            s2 = stats(tsx)
            if not s2.get("n"):
                print(f"  {k:8} n=0")
                continue
            print(f"  {k:8} n={s2['n']:4} acierto {s2['win%']:.1f}% · R medio {s2['avgR']:+.3f} "
                  f"· PF {s2['pf']:.2f} · L/S {s2['sides']['LONG']}/{s2['sides']['SHORT']}")
    if args.show:
        for t in res["trades"][:args.show]:
            print(f"  {dt.datetime.utcfromtimestamp(t['ts']/1000):%m-%d %H:%M} {t['side']:5} "
                  f"entry {t['entry']:.0f} stop {t['stop']:.0f} target {t['target']:.0f} "
                  f"rr {t['rr']:.2f} -> {t['r']:+.2f}R ({t['reason']}, {t['bars']} velas)")
    if args.cascade != "off" or args.funding_thr > 0:
        print(f"cascadas detectadas: {res.get('cascade_events')} · funding_thr={args.funding_thr} ({args.funding_mode})")
    st = stats(res["trades"])
    print(f"control={args.control} · {json.dumps(st, ensure_ascii=False)}")
    if len(args.months) > 1:
        por = {}
        for t in res["trades"]:
            m = dt.datetime.utcfromtimestamp(t["ts"] / 1000).strftime("%Y-%m")
            por.setdefault(m, []).append(t["r"])
        lineas = [f"{m}: n={len(v)} avgR={sum(v)/len(v):+.3f}" for m, v in sorted(por.items())]
        print("por mes · " + " | ".join(lineas))
    print("markout (pb a favor tras el fill): " +
          json.dumps(markouts(res["trades"]), ensure_ascii=False))
    if args.json:
        tag = args.control + ("_noregime" if args.no_regime else "")
        if FILL_THROUGH_BP > 0:
            tag += f"_thru{int(FILL_THROUGH_BP)}"
        if daily_limit_r > 0:
            tag += "_dl"
        out = ROOT / "results" / f"bt_{args.months[0]}_{args.months[-1]}_{tag}.json"
        out.parent.mkdir(exist_ok=True)
        out.write_text(json.dumps({"stats": st, "trades": res["trades"]}, ensure_ascii=False), encoding="utf-8")
        print("guardado:", out)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
