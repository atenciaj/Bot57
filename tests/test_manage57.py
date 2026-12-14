"""Pruebas del camino de gestión de BOT57 (2026-12-14), sin red y sin state/.

Cubren los fallos de riesgo encontrados al revisar la gestión en vivo:

* `partial_pct` de la config no se leía: el bucle cerraba el 50 % a 1R y movía
  el stop a break-even aunque la config dijera 0 (la diferencia medida entre
  −0,152 R y +0,062 R por operación).
* Al cerrar por objetivo, el stop condicional quedaba vivo y podía cerrar la
  siguiente posición del mismo lado.
* Un fallo de red al consultar la condicional se leía como "orden perdida" y
  reponía un stop duplicado (o cerraba a mercado una posición protegida).
* `live.json` ilegible se leía como vacío y el barrido cancelaba stops reales.
* Los cierres anotados desde el exchange no descontaban la comisión.
* Una cancelación de límite fallida se daba por hecha y dejaba la orden viva
  fuera de `pending`, sin stop.
"""
import json
import sys
import tempfile
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT.parent / "DESK"))

import testnet57

C = {"partial_pct": 0.0, "partial_at_r": 1.0, "tp_mode": "limit",
     "limit_timeout_minutes": 30, "stop_working_type": "MARK_PRICE",
     "price_protect": True, "symbol": "BTCUSDT"}
F = {"min_qty": 0.001, "min_notional": 5.0, "step": 0.001, "tick": 0.1,
     "qty_dec": 3, "price_dec": 1}
fails = []


def check(name, got, exp):
    ok = got == exp
    print(f"{'OK  ' if ok else 'FALLO'} {name}: {got} (esperado {exp})")
    if not ok:
        fails.append(name)


def check_true(name, got):
    check(name, bool(got), True)


# ------------------------------------------------- terna de estado del algo
def boom(msg):
    def _f(*a, **k):
        raise RuntimeError(msg)
    return _f


with patch.object(testnet57, "signed", boom('HTTP 400 {"code":-2013,"msg":"Order does not exist."}')):
    check("algo inexistente -> gone", testnet57.algo_state(123), "gone")
with patch.object(testnet57, "signed", boom("timed out")):
    check("algo con timeout -> unknown", testnet57.algo_state(123), "unknown")
with patch.object(testnet57, "signed", return_value={"algoStatus": "NEW", "triggerTime": 0}):
    check("algo vivo -> live", testnet57.algo_state(123), "live")
with patch.object(testnet57, "signed", return_value={"algoStatus": "CANCELED", "triggerTime": 0}):
    check("algo cancelado -> gone", testnet57.algo_state(123), "gone")
check("sin algoId -> gone", testnet57.algo_state(None), "gone")

# ------------------------------------------------------------ estado roto
tmp = Path(tempfile.mkdtemp())
state = tmp / "live.json"
state.write_text('{"positions": {"LONG": {"entry": 1', encoding="utf-8")
try:
    with patch.object(testnet57, "STATE", state):
        testnet57.load_state()
    check("live.json roto aborta", False, True)
except SystemExit:
    check("live.json roto aborta", True, True)
check("live.json apartado", len(list(tmp.glob("live.corrupt.*.json"))), 1)
check("live.json original retirado", state.exists(), False)
# Sin fichero (primer arranque) sí se parte de vacío.
with patch.object(testnet57, "STATE", tmp / "nuevo.json"):
    check("sin fichero arranca vacío", testnet57.load_state()["positions"], {})

# ------------------------------------------------------------------ parcial
P = {"entry": 48000.0, "stop": 47600.0, "target": 48800.0}
check("parcial: pct 0 no cierra nada",
      testnet57._partial_qty(P, {"partial_pct": 0.0}, 1, 48500.0, 0.010, F), 0.0)
check("parcial: 50% a 1R da la mitad",
      testnet57._partial_qty(P, {"partial_pct": 50.0, "partial_at_r": 1.0}, 1, 48400.0, 0.010, F), 0.005)
check("parcial: antes del gatillo no toca",
      testnet57._partial_qty(P, {"partial_pct": 50.0}, 1, 48200.0, 0.010, F), 0.0)
check("parcial: ya ejecutado no repite",
      testnet57._partial_qty(dict(P, partial=True), {"partial_pct": 50.0}, 1, 48600.0, 0.010, F), 0.0)
check("parcial: corto reflejado",
      testnet57._partial_qty({"entry": 48000.0, "stop": 48400.0, "target": 47200.0},
                             {"partial_pct": 50.0}, -1, 47600.0, 0.010, F), 0.005)

# ------------------------------------------- cierre anotado desde el exchange
fills = [{"positionSide": "LONG", "side": "SELL", "qty": "0.002", "price": "48609.0",
          "realizedPnl": "1.2540", "commission": "0.0486", "time": 1797214569679,
          "orderId": 111},
         {"positionSide": "LONG", "side": "SELL", "qty": "0.001", "price": "48610.0",
          "realizedPnl": "0.6280", "commission": "0.0243", "time": 1797214569700,
          "orderId": 112}]
st = {"trades": []}
ledger = []
with patch.object(testnet57, "signed", return_value=fills), \
        patch.object(testnet57, "append_ledger", lambda row: ledger.append(row)), \
        patch.object(testnet57, "alert", lambda *a, **k: None):
    ok = testnet57._record_external(st, "LONG",
                                    {"symbol": "BTCUSDT", "opened_ts": 1797214560000,
                                     "entry": 47981.3, "stop": 47500.0,
                                     "target": 48609.0, "risk_usd": 2.5})
check("cierre externo registrado", ok, True)
check("cierre externo: neto de comisión", st["trades"][0]["pnl"], round(1.882 - 0.0729, 4))
check("cierre externo: fee guardada", st["trades"][0]["fee"], 0.0729)
check("cierre externo: reason target", st["trades"][0]["reason"], "target")
check("cierre externo: una fila de ledger", len(ledger), 1)
st2, led2 = {"trades": []}, []
with patch.object(testnet57, "signed", return_value=[]), \
        patch.object(testnet57, "append_ledger", lambda row: led2.append(row)), \
        patch.object(testnet57, "alert", lambda *a, **k: None):
    ok2 = testnet57._record_external(st2, "LONG", {"symbol": "BTCUSDT",
                                                   "opened_ts": 1, "entry": 1.0})
check("cierre externo sin fills no inventa", ok2, False)
check("cierre externo sin fills: ledger vacío", len(led2), 0)

# ------------------------------------------------- barrido de huérfanos seguro
called = []
with patch.object(testnet57, "signed",
                  side_effect=lambda m, p, q=None: (
                      [{"symbol": "BTCUSDT", "positionSide": "LONG", "positionAmt": "0.002"}]
                      if p == "/fapi/v2/positionRisk" else called.append(p) or [])), \
        patch.object(testnet57, "algo_cancel", lambda a: called.append(("algo", a))):
    testnet57.sweep_orphans({"positions": {}, "pending": {}})
check("barrido no toca nada con posición desconocida",
      [c for c in called if c != "/fapi/v1/positionRisk"], [])

# ---------------------------------- gestión: sin fills no se olvida la posición
def run_manage(st, pos, rec, marks=None):
    with patch.object(testnet57, "load_state", lambda: st), \
            patch.object(testnet57, "save_state", lambda s: None), \
            patch.object(testnet57, "mode", lambda: True), \
            patch.object(testnet57, "bot57") as fake_bot, \
            patch.object(testnet57, "position", lambda n, s: pos), \
            patch.object(testnet57, "mark", lambda s: (marks or {}).get("px", 48000.0)), \
            patch.object(testnet57, "filters", lambda s: F), \
            patch.object(testnet57, "algo_state", lambda a: "live"), \
            patch.object(testnet57, "tp_state", lambda p: "live"), \
            patch.object(testnet57, "stop_place", lambda *a, **k: {"algoId": 1}), \
            patch.object(testnet57, "tp_place", lambda *a, **k: {"orderId": 2}), \
            patch.object(testnet57, "algo_cancel", lambda a: None), \
            patch.object(testnet57, "tp_cancel", lambda p: None), \
            patch.object(testnet57, "_drop_protection", lambda p: None), \
            patch.object(testnet57, "_record_external", lambda s, n, p: rec), \
            patch.object(testnet57, "_close", lambda *a, **k: {"orderId": 9}), \
            patch.object(testnet57, "_record", lambda *a, **k: None):
        fake_bot.cfg.return_value = C
        testnet57.manage()
    return st


proto = {"symbol": "BTCUSDT", "entry": 48000.0, "stop": 47600.0, "target": 48800.0,
         "opened_ts": 1797214560000, "stop_id": 5, "tp_order_id": 6, "risk_usd": 2.5}
s = run_manage({"positions": {"LONG": dict(proto)}, "pending": {}}, None, False)
check("sin fills: la posición sigue en estado", "LONG" in s["positions"], True)
s = run_manage({"positions": {"LONG": dict(proto)}, "pending": {}}, None, False, {"px": 0})
check("sin fills: estado persistido", s["positions"]["LONG"]["reconcile_tries"], 1)
s = run_manage({"positions": {"LONG": dict(proto, reconcile_tries=2)}, "pending": {}}, None, False)
check("sin fills: a la tercera se suelta", "LONG" in s["positions"], False)
s = run_manage({"positions": {"LONG": dict(proto)}, "pending": {}}, None, True)
check("con fills: la posición se retira", "LONG" in s["positions"], False)

# ------------------- cierre por objetivo: el stop condicional no sobrevive
cancels = []
s = {"positions": {"LONG": dict(proto)}, "pending": {}}
with patch.object(testnet57, "load_state", lambda: s), \
        patch.object(testnet57, "save_state", lambda x: None), \
        patch.object(testnet57, "mode", lambda: True), \
        patch.object(testnet57, "bot57") as fake_bot, \
        patch.object(testnet57, "position",
                     lambda n, sym: {"positionAmt": "0.002", "positionSide": n}), \
        patch.object(testnet57, "mark", lambda sym: 48900.0), \
        patch.object(testnet57, "filters", lambda sym: F), \
        patch.object(testnet57, "algo_state", lambda a: "live"), \
        patch.object(testnet57, "tp_state", lambda p: "gone"), \
        patch.object(testnet57, "algo_cancel", lambda a: cancels.append(("algo", a))), \
        patch.object(testnet57, "tp_cancel", lambda p: cancels.append(("tp", p.get("tp_order_id")))), \
        patch.object(testnet57, "stop_place", lambda *a, **k: {"algoId": 7}), \
        patch.object(testnet57, "tp_place", lambda *a, **k: {"orderId": 8}), \
        patch.object(testnet57, "_close", lambda *a, **k: {"orderId": 9}), \
        patch.object(testnet57, "_record", lambda *a, **k: None):
    fake_bot.cfg.return_value = C
    testnet57.manage()
check("objetivo: posición cerrada", "LONG" in s["positions"], False)
check_true("objetivo: stop condicional cancelado", ("algo", 5) in cancels)

# ------------------- stop desconocido por red: ni repone ni liquida
placed = []
s = {"positions": {"LONG": dict(proto)}, "pending": {}}
with patch.object(testnet57, "load_state", lambda: s), \
        patch.object(testnet57, "save_state", lambda x: None), \
        patch.object(testnet57, "mode", lambda: True), \
        patch.object(testnet57, "bot57") as fake_bot, \
        patch.object(testnet57, "position",
                     lambda n, sym: {"positionAmt": "0.002", "positionSide": n}), \
        patch.object(testnet57, "mark", lambda sym: 48000.0), \
        patch.object(testnet57, "filters", lambda sym: F), \
        patch.object(testnet57, "algo_state", lambda a: "unknown"), \
        patch.object(testnet57, "tp_state", lambda p: "live"), \
        patch.object(testnet57, "stop_place", lambda *a, **k: placed.append(a) or {"algoId": 7}), \
        patch.object(testnet57, "_close", lambda *a, **k: placed.append("close") or {"orderId": 9}), \
        patch.object(testnet57, "_record", lambda *a, **k: None):
    fake_bot.cfg.return_value = C
    testnet57.manage()
check("stop desconocido: no repone", placed, [])
check("stop desconocido: no liquida", "LONG" in s["positions"], True)

print()
print("todo OK" if not fails else f"FALLOS: {fails}")
sys.exit(1 if fails else 0)
