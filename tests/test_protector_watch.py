"""Pruebas del protector de watch57.py con el exchange simulado (no envía nada)."""
import json
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT.parent))

import bot57
import testnet57 as t
import watch57

fails = []


def check(name, got, exp):
    ok = got == exp
    print(f"{'OK  ' if ok else 'FALLO'} {name}: {got!r} (esperado {exp!r})")
    if not ok:
        fails.append(name)


TMP = Path(tempfile.mkdtemp())
watch57.WATCH_STATE = TMP / "watch57.json"
watch57.LOG = TMP / "watch57.log"

# --- exchange simulado -------------------------------------------------------
EX = {"pos": [], "algos": [], "placed": [], "closed": [], "fail": False}
ST = {"positions": {}, "pending": {}, "trades": [], "pool_fills": []}

t.positions = lambda: EX["pos"]
t.signed = lambda m, p, q=None: EX["algos"] if p.endswith("openAlgoOrders") else []
t.load_state = lambda: ST
t.save_state = lambda st: ST.update(st)
t.algo_exists = lambda aid: bool(aid) and any(a.get("algoId") == aid for a in EX["algos"])


def _stop_place(name, p, f, qty, price, c):
    if EX["fail"]:
        raise RuntimeError("-2021 Order would immediately trigger")
    a = {"algoId": 900 + len(EX["placed"]), "positionSide": name, "type": "STOP_MARKET",
         "triggerPrice": price}
    EX["algos"].append(a)
    EX["placed"].append(("stop", name, qty, round(price, 2)))
    p["stop_id"] = a["algoId"]
    return a


def _tp_place(name, p, f, qty, c):
    EX["placed"].append(("tp", name, qty, round(float(p["target"]), 2)))
    p["tp_order_id"] = 500 + len(EX["placed"])
    return {"orderId": p["tp_order_id"]}


t.stop_place = _stop_place
t.tp_place = _tp_place
t.tp_alive = lambda p: bool(p.get("tp_order_id"))
t.tp_cancel = lambda p: p.pop("tp_order_id", None)
t.algo_cancel = lambda aid: None
t._close = lambda sym, name, qty, f: EX["closed"].append((name, qty)) or {"orderId": 1}
t.filters = lambda sym: {"min_qty": 0.001, "min_notional": 5}
t.alert = lambda msg, level="info": print(f"     ALERTA[{level}] {msg}")
t.load_env = lambda: None

# --- 1. sin posiciones: no hace nada ----------------------------------------
check("sin posición", watch57.protect(force=True), "")

# --- 2. posición sin stop y sin plan: stop de emergencia a max_stop_pct -----
EX["pos"] = [{"symbol": "BTCUSDT", "positionSide": "LONG", "positionAmt": "0.01",
              "entryPrice": "47000"}]
r = watch57.protect(force=True)
placed = [x for x in EX["placed"]]
check("coloca stop y tp", [x[0] for x in placed], ["stop", "tp"])
stop_px = placed[0][3]
check("stop a 1,2%", stop_px, round(47000 * (1 - 0.012), 2))
check("tp a 2R", placed[1][3], round(47000 + 2 * (47000 - 47000 * 0.988), 2))
check("anota stop_id en el estado", bool(ST["positions"]["LONG"].get("stop_id")), True)
check("anota risk_usd", round(ST["positions"]["LONG"]["risk_usd"], 2), 5.64)

# --- 3. ya hay stop vivo: no duplica ---------------------------------------
n = len(EX["placed"])
check("con stop vivo no duplica", watch57.protect(force=True), "")
check("nada colocado", len(EX["placed"]), n)

# --- 4. plan en el estado: usa los niveles del bot, no la emergencia --------
EX["pos"] = [{"symbol": "BTCUSDT", "positionSide": "SHORT", "positionAmt": "-0.02",
              "entryPrice": "47100"}]
EX["algos"] = []
ST["positions"]["SHORT"] = {"symbol": "BTCUSDT", "side": "SHORT", "side_num": -1,
                            "entry": 47000, "stop": 47430, "target": 46200,
                            "qty": 0.02, "risk_usd": 8.6}
watch57.protect(force=True)
sh = [x for x in EX["placed"] if x[1] == "SHORT" and x[0] == "stop"]
check("usa el stop del plan (0,91%)", sh[-1][3], round(47100 * (1 + 430 / 47000), 2))

# --- 5. fallo persistente: al tercer intento cierra a mercado ---------------
EX["pos"] = [{"symbol": "BTCUSDT", "positionSide": "LONG", "positionAmt": "0.03",
              "entryPrice": "46000"}]
EX["algos"] = []
ST["positions"].pop("SHORT", None)
ST["positions"].pop("LONG", None)
watch57._clear("LONG")
EX["fail"] = True
for i in (1, 2):
    r = watch57.protect(force=True)
    check(f"intento {i} falla y no cierra", EX["closed"], [])
r = watch57.protect(force=True)
check("3º intento cierra a mercado", EX["closed"], [("LONG", 0.03)])
check("estado limpio tras cierre", "LONG" in ST["positions"], False)
EX["fail"] = False

# --- 6. primer ciclo sin force: avisa pero no coloca -----------------------
EX["pos"] = [{"symbol": "BTCUSDT", "positionSide": "SHORT", "positionAmt": "-0.01",
              "entryPrice": "45500"}]
EX["algos"] = []
EX["placed"].clear()
watch57._clear("SHORT")
r = watch57.protect()
check("primer ciclo solo avisa", "primer aviso" in r, True)
check("no colocó nada", EX["placed"], [])
# segundo ciclo (60 s después lo simula el contador n=2)
r = watch57.protect()
check("segundo ciclo sí coloca", [x[0] for x in EX["placed"]], ["stop", "tp"])

# --- 7. dry no envía nada ---------------------------------------------------
EX["pos"] = [{"symbol": "BTCUSDT", "positionSide": "LONG", "positionAmt": "0.01",
              "entryPrice": "44000"}]
EX["algos"] = []
EX["placed"].clear()
watch57._clear("LONG")
r = watch57.protect(dry=True, force=True)
check("dry informa", r.startswith("DRY LONG"), True)
check("dry no envía", EX["placed"], [])

print("\nFALLOS:", fails if fails else "ninguno")
sys.exit(1 if fails else 0)
