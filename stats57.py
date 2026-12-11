#!/usr/bin/env python3
"""stats57 · estadísticas de BOT57 con los fills REALES del exchange.

La fuente es /fapi/v1/userTrades (testnet): cada fill trae precio, cantidad,
realizedPnl y comisión. El registro local (live.json) se usa solo para saber qué
operaciones fueron pruebas (reason='test') y cuáles se cerraron a mano, y para
excluir las pruebas del informe.

Una operación = un ciclo de posición: se abre cuando la posición pasa de 0 a ≠0
y se cierra cuando vuelve a 0. Los parciales entran en la misma operación.

    python stats57.py                 # resumen + tabla
    python stats57.py --csv state/operaciones.csv
    python stats57.py --since 2026-12-06
"""
from __future__ import annotations

import argparse
import csv
import datetime as dt
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))


def fills(since_ms: int, symbol: str = "BTCUSDT") -> list[dict]:
    import testnet57 as t
    t.load_env()
    out, cur, end = [], since_ms, int(dt.datetime.now(dt.timezone.utc).timestamp() * 1000)
    while cur < end:
        chunk = t.signed("GET", "/fapi/v1/userTrades",
                         {"symbol": symbol, "startTime": cur,
                          "endTime": min(cur + 7 * 86_400_000, end), "limit": 1000}) or []
        out += chunk
        cur += 7 * 86_400_000
    out.sort(key=lambda x: x["time"])
    return out


def _f(x) -> float:
    try:
        return float(x)
    except Exception:
        return 0.0


def operations(rows: list[dict]) -> list[dict]:
    """Reconstruye ciclos de posición con un libro de posiciones por lado.

    En hedge mode el `positionSide` no dice si el fill abre o cierra (un SHORT
    abre con SELL y cierra con BUY); hay que mirar el `side` del fill. En one-way
    (`BOTH`) lo que manda es el signo del tamaño.
    """
    ops: list[dict] = []
    size: dict[str, float] = {}
    cur: dict[str, dict] = {}

    def is_entry(ps: str, side: str, before: float) -> bool:
        if ps == "LONG":
            return side == "BUY"
        if ps == "SHORT":
            return side == "SELL"
        if before == 0:
            return True
        return (side == "BUY") == (before > 0)

    for r in rows:
        ps = str(r.get("positionSide") or "BOTH")
        side = str(r.get("side") or "BUY")
        qty, px = _f(r["qty"]), _f(r["price"])
        before = size.get(ps, 0.0)
        entry = is_entry(ps, side, before)
        if before == 0:
            cur[ps] = {"side": ps, "qty": 0.0, "entry_notional": 0.0,
                       "exit_notional": 0.0, "exit_qty": 0.0, "pnl": 0.0, "fee": 0.0,
                       "opened": int(r["time"]), "closed": None, "order_ids": set(),
                       "fills": 0, "partials": 0}
        op = cur[ps]
        if entry:
            size[ps] = before + qty
            op["qty"] += qty
            op["entry_notional"] += qty * px
        else:
            closed_qty = min(qty, abs(before))
            size[ps] = before - closed_qty if before > 0 else before + closed_qty
            op["exit_qty"] += closed_qty
            op["exit_notional"] += closed_qty * px
            op["partials"] += 1
            if qty > closed_qty:                       # el resto invertía el lado
                extra = qty - closed_qty
                size[ps] = extra if before > 0 else -extra
                op["qty"] += extra
                op["entry_notional"] += extra * px
        op["pnl"] += _f(r.get("realizedPnl"))
        op["fee"] += _f(r.get("commission"))
        op["fills"] += 1
        op["order_ids"].add(int(r["orderId"]))
        if abs(size.get(ps, 0.0)) < 1e-12:
            op["closed"] = int(r["time"])
            op["entry"] = op["entry_notional"] / op["qty"] if op["qty"] else 0.0
            op["exit"] = op["exit_notional"] / op["exit_qty"] if op["exit_qty"] else 0.0
            op["net"] = op["pnl"] - op["fee"]
            op["result"] = "+" if op["net"] > 0 else "-"
            op["order_ids"] = sorted(op["order_ids"])
            ops.append(op)
            cur.pop(ps, None)
            size.pop(ps, None)
    for ps, op in cur.items():                 # posición aún abierta
        op["entry"] = op["entry_notional"] / op["qty"] if op["qty"] else 0.0
        op["exit"] = op["exit_notional"] / op["exit_qty"] if op["exit_qty"] else None
        op["net"] = op["pnl"] - op["fee"]
        op["result"] = "abierta"
        op["order_ids"] = sorted(op["order_ids"])
        ops.append(op)
    ops.sort(key=lambda o: o["opened"])
    return ops


def local_meta(path: Path) -> dict:
    """Qué order_ids eran prueba y qué operaciones se cerraron a mano."""
    out = {"test_orders": set(), "manual_orders": set()}
    try:
        st = json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return out
    for t in st.get("trades") or []:
        oid = t.get("order_id")
        if not oid:
            continue
        r = str(t.get("reason") or "")
        if r == "test":
            out["test_orders"].add(int(oid))
        elif r.startswith("manual"):
            out["manual_orders"].add(int(oid))
    return out


def summarize(ops: list[dict]) -> dict:
    if not ops:
        return {"n": 0}
    nets = [o["net"] for o in ops]
    win = [o for o in ops if o["net"] > 0]
    loss = [o for o in ops if o["net"] <= 0]
    gp = sum(o["net"] for o in win)
    gl = -sum(o["net"] for o in loss)
    out = {"n": len(ops), "win": len(win), "loss": len(loss),
           "win_pct": len(win) / len(ops) * 100,
           "net": sum(nets), "avg": sum(nets) / len(ops),
           "gross_win": gp, "gross_loss": gl,
           "pf": (gp / gl) if gl > 0 else float("inf"),
           "best": max(nets), "worst": min(nets), "fees": sum(o["fee"] for o in ops)}
    for side in ("LONG", "SHORT"):
        s = [o for o in ops if o["side"] == side]
        if s:
            w = [o for o in s if o["net"] > 0]
            out[side] = {"n": len(s), "win_pct": len(w) / len(s) * 100,
                         "net": sum(o["net"] for o in s),
                         "avg": sum(o["net"] for o in s) / len(s)}
    return out


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--since", default="2026-12-06", help="fecha de inicio (UTC)")
    ap.add_argument("--csv", default="")
    ap.add_argument("--json", action="store_true")
    ap.add_argument("--all", action="store_true", help="incluye también las pruebas")
    ap.add_argument("--min-qty", type=float, default=0.005,
                    help="tamaño mínimo de operación; por debajo es prueba o de otro bot")
    ap.add_argument("--one-way", action="store_true",
                    help="incluye también los ciclos one-way (BOT55/BOT56 o pruebas viejas)")
    args = ap.parse_args()
    since = int(dt.datetime.strptime(args.since, "%Y-%m-%d")
                .replace(tzinfo=dt.timezone.utc).timestamp() * 1000)
    rows = fills(since)
    ops = operations(rows)
    meta = local_meta(ROOT / "state" / "live.json")
    rejected = 0
    kept = []
    tiny = 0
    oneway = 0
    for o in ops:
        ids = set(o["order_ids"])
        is_test = bool(ids & meta["test_orders"])
        if is_test and not args.all:
            rejected += 1
            continue
        if o["qty"] < args.min_qty and not args.all:
            tiny += 1                      # prueba manual o tamaño de otro bot
            continue
        if o["side"] == "BOTH" and not args.one_way:
            oneway += 1                    # BOT57 solo opera en hedge (LONG/SHORT)
            continue
        o["manual"] = bool(ids & meta["manual_orders"])
        kept.append(o)
    s = summarize(kept)
    if args.json:
        print(json.dumps({"ops": kept, "summary": s}, default=str, ensure_ascii=False, indent=1))
    else:
        print(f"BOT57 · operaciones reconstruidas desde fills del exchange "
              f"(desde {args.since})")
        print(f"operaciones: {s['n']} · pruebas excluidas: {rejected} · "
              f"descartadas por tamaño: {tiny} · one-way (otro bot): {oneway} · "
              f"abiertas: {sum(1 for o in kept if o['result'] == 'abierta')}")
        if s["n"]:
            print(f"positivas {s['win']} · negativas {s['loss']} · acierto {s['win_pct']:.1f}%")
            print(f"neto {s['net']:+.2f} USDT (comisiones {s['fees']:.2f}) · media {s['avg']:+.3f} "
                  f"· factor {s['pf']:.2f} · mejor {s['best']:+.2f} · peor {s['worst']:+.2f}")
            for side in ("LONG", "SHORT"):
                if side in s:
                    d = s[side]
                    print(f"  {side:5} n={d['n']:3} acierto {d['win_pct']:.1f}% "
                          f"neto {d['net']:+.2f} media {d['avg']:+.3f}")
        print("\nfecha        lado   entrada    salida     qty      neto   res")
        for o in kept:
            f = dt.datetime.fromtimestamp(o["opened"] / 1000, dt.timezone.utc)
            ex = f"{o['exit']:.1f}" if o["exit"] else "—"
            print(f"{f:%m-%d %H:%M}  {o['side']:5}  {o['entry']:9.1f}  {ex:>9}  "
                  f"{o['qty']:.4f}  {o['net']:+7.2f}   {o['result']}"
                  + ("  (manual)" if o.get("manual") else ""))
    if args.csv:
        path = Path(args.csv)
        if not path.is_absolute():
            path = ROOT / path
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("w", newline="", encoding="utf-8") as fh:
            w = csv.writer(fh)
            w.writerow(["abierta_utc", "cerrada_utc", "lado", "entrada", "salida", "qty",
                        "pnl", "comision", "neto", "resultado", "parciales", "manual", "order_ids"])
            for o in kept:
                f = dt.datetime.fromtimestamp(o["opened"] / 1000, dt.timezone.utc)
                c = (dt.datetime.fromtimestamp(o["closed"] / 1000, dt.timezone.utc)
                     if o["closed"] else "")
                w.writerow([f.strftime("%Y-%m-%d %H:%M:%S"),
                            c.strftime("%Y-%m-%d %H:%M:%S") if c else "",
                            o["side"], round(o["entry"], 2),
                            round(o["exit"], 2) if o["exit"] else "",
                            round(o["qty"], 6), round(o["pnl"], 4), round(o["fee"], 4),
                            round(o["net"], 4), o["result"], o["partials"],
                            "sí" if o.get("manual") else "", " ".join(map(str, o["order_ids"]))])
        print(f"\ncsv: {path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
