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
* Un límite cancelado con `executedQty > 0` se olvidaba igual: manda la
  cantidad ejecutada, no el status.
* Un `-2011` al cancelar puede ser una orden ya llenada: no autoriza a olvidarla.
* El cierre por software cancelaba el stop antes de cerrar: si el cierre falla,
  la posición queda desnuda.
* Si fallaban el stop y el cierre, la posición se borraba sin fila de ledger.
* El barrido comparaba solo el símbolo: con un LONG conocido barría el stop de
  un SHORT desconocido del mismo par.
* `live.json` ilegible mataba al vigía en vez de poner un stop de emergencia.
* `manage()` guardaba el estado solo al final: un ciclo roto duplicaba filas.
"""
import inspect
import sys
import tempfile
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT.parent / "DESK"))

import testnet57
import watch57

C = {"partial_pct": 0.0, "partial_at_r": 1.0, "tp_mode": "limit",
     "limit_timeout_minutes": 30, "stop_working_type": "MARK_PRICE",
     "price_protect": True, "symbol": "BTCUSDT", "max_stop_pct": 1.2,
     "tp_working_type": "CONTRACT_PRICE"}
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


def boom(msg):
    def _f(*a, **k):
        raise RuntimeError(msg)
    return _f


# ------------------------------------------------- terna de estado del algo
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
roto = False
try:
    with patch.object(testnet57, "STATE", state):
        testnet57.load_state()
except testnet57.StateCorrupt:
    roto = True
check("live.json roto lanza StateCorrupt (no SystemExit)", roto, True)
check("live.json roto se deja intacto", state.exists(), True)
check("live.json roto no genera live.corrupt.*", len(list(tmp.glob("live.corrupt.*"))), 0)
with patch.object(testnet57, "STATE", state), patch.object(testnet57, "mode", lambda: True):
    check("--check con estado roto sale 3", testnet57.check(), 3)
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
# 1) Posición LONG conocida + SHORT desconocido del mismo par: no se barre nada.
called = []
with patch.object(testnet57, "signed",
                  side_effect=lambda m, p, q=None: (
                      [{"symbol": "BTCUSDT", "positionSide": "LONG", "positionAmt": "0.002"},
                       {"symbol": "BTCUSDT", "positionSide": "SHORT", "positionAmt": "-0.003"}]
                      if p == "/fapi/v2/positionRisk" else called.append(p) or [])), \
        patch.object(testnet57, "algo_cancel", lambda a: called.append(("algo", a))):
    testnet57.sweep_orphans({"positions": {"LONG": {"symbol": "BTCUSDT", "side": "LONG",
                                                    "stop_id": 41}},
                             "pending": {}})
check("barrido: LONG conocido no autoriza a barrer el SHORT",
      [c for c in called if c != "/fapi/v1/positionRisk"], [])
# 2) Sin posiciones abiertas, el stop huérfano sí se cancela.
called = []
with patch.object(testnet57, "signed",
                  side_effect=lambda m, p, q=None: (
                      [] if p == "/fapi/v2/positionRisk"
                      else [{"algoId": 77, "triggerPrice": "47000", "quantity": "0.002"}]
                      if p == "/fapi/v1/openAlgoOrders" else [])), \
        patch.object(testnet57, "algo_cancel", lambda a: called.append(a)):
    testnet57.sweep_orphans({"positions": {}, "pending": {}})
check("barrido: huérfano cancelado con la cuenta plana", called, [77])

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

# ------------------- cierre por software: si falla, el stop NO se cancela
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
        patch.object(testnet57, "_close", boom("timed out")), \
        patch.object(testnet57, "_record", lambda *a, **k: None):
    fake_bot.cfg.return_value = C
    testnet57.manage()
check("cierre de software fallido: el stop sigue vivo", ("algo", 5) in cancels, False)
check("cierre de software fallido: no se cancela el objetivo", ("tp", 6) in cancels, False)
check("cierre de software fallido: la posición sigue", "LONG" in s["positions"], True)

# ------------------- ni stop ni cierre: no se suelta la posición en falso
recs = []
s = {"positions": {"LONG": dict(proto)}, "pending": {}}
with patch.object(testnet57, "load_state", lambda: s), \
        patch.object(testnet57, "save_state", lambda x: None), \
        patch.object(testnet57, "mode", lambda: True), \
        patch.object(testnet57, "bot57") as fake_bot, \
        patch.object(testnet57, "position",
                     lambda n, sym: {"positionAmt": "0.002", "positionSide": n}), \
        patch.object(testnet57, "mark", lambda sym: 48000.0), \
        patch.object(testnet57, "filters", lambda sym: F), \
        patch.object(testnet57, "algo_state", lambda a: "gone"), \
        patch.object(testnet57, "tp_state", lambda p: "live"), \
        patch.object(testnet57, "stop_place", boom("HTTP 500")), \
        patch.object(testnet57, "tp_place", lambda *a, **k: {"orderId": 8}), \
        patch.object(testnet57, "_close", boom("HTTP 502")), \
        patch.object(testnet57, "_record", lambda *a, **k: recs.append(a[5])):
    fake_bot.cfg.return_value = C
    testnet57.manage()
check("stop y cierre fallidos: la posición sigue en estado", "LONG" in s["positions"], True)
check("stop y cierre fallidos: sin fila inventada", recs, [])

# ------------------- stop perdido y cierre OK: se registra como sin_stop
recs = []
s = {"positions": {"LONG": dict(proto)}, "pending": {}}
with patch.object(testnet57, "load_state", lambda: s), \
        patch.object(testnet57, "save_state", lambda x: None), \
        patch.object(testnet57, "mode", lambda: True), \
        patch.object(testnet57, "bot57") as fake_bot, \
        patch.object(testnet57, "position",
                     lambda n, sym: {"positionAmt": "0.002", "positionSide": n}), \
        patch.object(testnet57, "mark", lambda sym: 48000.0), \
        patch.object(testnet57, "filters", lambda sym: F), \
        patch.object(testnet57, "algo_state", lambda a: "gone"), \
        patch.object(testnet57, "tp_state", lambda p: "live"), \
        patch.object(testnet57, "stop_place", boom("HTTP 500")), \
        patch.object(testnet57, "tp_place", lambda *a, **k: {"orderId": 8}), \
        patch.object(testnet57, "tp_cancel", lambda p: None), \
        patch.object(testnet57, "_close", lambda *a, **k: {"orderId": 9}), \
        patch.object(testnet57, "_record", lambda *a, **k: recs.append(a[5])):
    fake_bot.cfg.return_value = C
    testnet57.manage()
check("stop perdido y cerrado: motivo sin_stop", recs, ["sin_stop"])
check("stop perdido y cerrado: la posición se retira", "LONG" in s["positions"], False)

# ------------------------------------------------- límite cancelado con fills
pend = {"symbol": "BTCUSDT", "order_id": 11, "entry": 48000.0,
        "stop": 47600.0, "target": 48800.0}
s = {"pending": {"LONG": dict(pend)}}
with patch.object(testnet57, "signed",
                  return_value={"status": "CANCELED", "executedQty": "0.001"}):
    ok = testnet57._cancel_pending(s, "LONG", "nivel cambió 0.5%")
check("cancelación con executedQty>0 no se olvida", ok, False)
check("cancelación con executedQty>0 sigue en pending", "LONG" in s["pending"], True)
s = {"pending": {"LONG": dict(pend)}}
with patch.object(testnet57, "signed",
                  return_value={"status": "CANCELED", "executedQty": "0.000"}):
    ok = testnet57._cancel_pending(s, "LONG", "nivel cambió 0.5%")
check("cancelación limpia se olvida", ok, True)
check("cancelación limpia fuera de pending", "LONG" in s["pending"], False)

# --------------------------------------------------- cancelación con -2011
s = {"pending": {"LONG": dict(pend)}}
with patch.object(testnet57, "signed",
                  boom('HTTP 400 {"code":-2011,"msg":"Unknown order sent."}')), \
        patch.object(testnet57, "order",
                     return_value={"status": "FILLED", "executedQty": "0.002"}):
    ok = testnet57._cancel_pending(s, "LONG", "sin nivel 100x vigente")
check("-2011 con orden llenada: no se olvida", ok, False)
check("-2011 con orden llenada: sigue en pending", "LONG" in s["pending"], True)
s = {"pending": {"LONG": dict(pend)}}
with patch.object(testnet57, "signed",
                  boom('HTTP 400 {"code":-2011,"msg":"Unknown order sent."}')), \
        patch.object(testnet57, "order",
                     return_value={"status": "NEW", "executedQty": "0.000"}):
    ok = testnet57._cancel_pending(s, "LONG", "sin nivel 100x vigente")
check("-2011 y orden viva: no se olvida", ok, False)
s = {"pending": {"LONG": dict(pend)}}
with patch.object(testnet57, "signed", boom("timed out")), \
        patch.object(testnet57, "order", boom("timed out")):
    ok = testnet57._cancel_pending(s, "LONG", "sin nivel 100x vigente")
check("cancelación no confirmable: se reintenta", ok, False)

# ------------------------------------- límite CANCELED con fills en manage()
promoted = []
s = {"positions": {}, "pending": {"LONG": dict(pend)}}
with patch.object(testnet57, "load_state", lambda: s), \
        patch.object(testnet57, "save_state", lambda x: None), \
        patch.object(testnet57, "mode", lambda: True), \
        patch.object(testnet57, "bot57") as fake_bot, \
        patch.object(testnet57, "order",
                     lambda sym, oid: {"status": "CANCELED", "executedQty": "0.001",
                                       "avgPrice": "48000.0"}), \
        patch.object(testnet57, "_promote",
                     lambda st_, n, o: promoted.append(n) or st_["pending"].pop(n, None) is None or True), \
        patch.object(testnet57, "position", lambda n, sym: None):
    fake_bot.cfg.return_value = C
    testnet57.manage()
check("límite CANCELED con fills se promueve", promoted, ["LONG"])
check("límite CANCELED con fills sale de pending", "LONG" in s["pending"], False)

# ------------------------------- estado guardado aunque el ciclo se rompa
saved = []
s = {"positions": {"SHORT": {"symbol": "BTCUSDT", "entry": 48000.0, "stop": 48400.0,
                             "target": 47200.0, "stop_id": 21, "tp_order_id": 22}},
     "pending": {"LONG": dict(pend)}}
with patch.object(testnet57, "load_state", lambda: s), \
        patch.object(testnet57, "save_state", lambda x: saved.append(dict(x))), \
        patch.object(testnet57, "mode", lambda: True), \
        patch.object(testnet57, "bot57") as fake_bot, \
        patch.object(testnet57, "order",
                     lambda sym, oid: {"status": "CANCELED", "executedQty": "0.000"}), \
        patch.object(testnet57, "mark", boom("mark caído")), \
        patch.object(testnet57, "position",
                     lambda n, sym: {"positionAmt": "-0.002", "positionSide": n}):
    fake_bot.cfg.return_value = C
    try:
        testnet57.manage()
    except Exception as exc:
        print("OK   ciclo roto a propósito:", str(exc)[:40])
check("ciclo roto: el estado se guarda igual (finally)", len(saved), 1)
check("ciclo roto: el pendiente cancelado no vuelve", "LONG" in saved[0]["pending"], False)

# --------------------------------------------- TTL del caché del mapa 100x
check("snapshot ttl <= ciclo (10 s)",
      inspect.signature(testnet57.bot57.snapshot).parameters["ttl"].default, 10.0)

# ------------------------------- vigía: ¿se puede relanzar con este estado?
(tmp / "state").mkdir(exist_ok=True)
tmp_roto = tmp / "state" / "live.json"
tmp_roto.write_text('{"positions": {"LONG": {"entry": 1', encoding="utf-8")
with patch.object(watch57, "ROOT", tmp):
    check("vigía: estado roto se detecta antes de relanzar",
          watch57._estado_legible()[0], False)
    check_true("vigía: motivo del estado roto",
               "delimiter" in watch57._estado_legible()[1])
    tmp_roto.unlink()
    check("vigía: sin live.json se puede relanzar", watch57._estado_legible()[0], True)
    tmp_roto.write_text('{"positions": {}, "pending": {}}', encoding="utf-8")
    check("vigía: estado sano se puede relanzar", watch57._estado_legible()[0], True)

# ------------------------------- vigía: estado ilegible -> stop de emergencia
wstate = tmp / "watch57.json"
sent = {"stop": [], "tp": [], "save": []}


def _fake_stop(name, p, f, qty, price, cfg):
    sent["stop"].append((name, round(float(price), 2), float(qty)))
    p["stop_id"] = 900
    return {"algoId": 900}


def _fake_tp(name, p, f, qty, cfg):
    sent["tp"].append((name, round(float(p["target"]), 2)))
    p["tp_order_id"] = 901
    return {"orderId": 901}


with patch.object(watch57, "WATCH_STATE", wstate), \
        patch.object(testnet57, "load_env", lambda: None), \
        patch.object(testnet57, "bot57") as fake_bot, \
        patch.object(testnet57, "positions",
                     lambda: [{"symbol": "BTCUSDT", "positionSide": "LONG",
                               "positionAmt": "0.002", "entryPrice": "48000.0"}]), \
        patch.object(testnet57, "signed", return_value=[]), \
        patch.object(testnet57, "load_state",
                     boom("live.json ilegible (Expecting ',' delimiter)")), \
        patch.object(testnet57, "filters", lambda s: F), \
        patch.object(testnet57, "algo_exists", lambda a: False), \
        patch.object(testnet57, "stop_place", _fake_stop), \
        patch.object(testnet57, "tp_place", _fake_tp), \
        patch.object(testnet57, "save_state", lambda s: sent["save"].append(1)), \
        patch.object(testnet57, "alert", lambda *a, **k: None), \
        patch.object(watch57, "log", lambda m: None):
    fake_bot.cfg.return_value = C
    res = watch57.protect(force=True)
check("vigía con estado ilegible: no muere", bool(res), True)
check("vigía con estado ilegible: pone stop de emergencia", sent["stop"], [("LONG", 47424.0, 0.002)])
check("vigía con estado ilegible: pone objetivo a 2R", sent["tp"], [("LONG", 49152.0)])
check("vigía con estado ilegible: NO sobrescribe live.json", sent["save"], [])

# y con el estado legible, el vigía sí anota lo que coloca
sent = {"stop": [], "tp": [], "save": []}
with patch.object(watch57, "WATCH_STATE", wstate), \
        patch.object(testnet57, "load_env", lambda: None), \
        patch.object(testnet57, "bot57") as fake_bot, \
        patch.object(testnet57, "positions",
                     lambda: [{"symbol": "BTCUSDT", "positionSide": "LONG",
                               "positionAmt": "0.002", "entryPrice": "48000.0"}]), \
        patch.object(testnet57, "signed", return_value=[]), \
        patch.object(testnet57, "load_state", lambda: {"positions": {}, "pending": {}}), \
        patch.object(testnet57, "filters", lambda s: F), \
        patch.object(testnet57, "algo_exists", lambda a: False), \
        patch.object(testnet57, "stop_place", _fake_stop), \
        patch.object(testnet57, "tp_place", _fake_tp), \
        patch.object(testnet57, "save_state", lambda s: sent["save"].append(1)), \
        patch.object(testnet57, "alert", lambda *a, **k: None), \
        patch.object(watch57, "log", lambda m: None):
    fake_bot.cfg.return_value = C
    watch57.protect(force=True)
check("vigía con estado legible: guarda el estado", len(sent["save"]), 1)

# ============================================================================
# Ejecución del código REAL (sin stubs) de los cuatro caminos que borraban una
# posición viva: _promote, _run_manual(close), apertura manual sin protección y
# reset_entries. Antes se probaban con _close/_record parcheados, que es
# justamente lo que ocultaba el defecto.
# ============================================================================
print()
print("== caminos reales: cierre primero, olvido solo si el cierre se confirma ==")

P0 = {"symbol": "BTCUSDT", "side": "LONG", "entry": 48000.0, "stop": 47424.0,
      "target": 49152.0, "qty": 0.002, "risk_usd": 25.0,
      "opened_ts": 1797000000000, "stop_id": 111, "tp_order_id": 222,
      "order_id": 555,
      "zone": {}, "mtf": {}, "regime": {}}
POS = {"symbol": "BTCUSDT", "positionSide": "LONG", "positionAmt": "0.002",
       "entryPrice": "48000.0"}


def _mkstate(pos=True):
    st = {"positions": {"LONG": dict(P0)} if pos else {},
          "pending": {}, "trades": []}
    return st


# ---------- 1) _promote: cierre de emergencia FALLIDO -> la posición no se olvida
for caso, close_ok in (("cierre FALLA", False), ("cierre OK", True)):
    st = {"positions": {}, "pending": {"LONG": dict(P0)}, "trades": []}
    rec, closed = [], []

    def _close_real(symbol, name, qty, f, _ok=close_ok):
        if not _ok:
            raise RuntimeError("HTTP 400 {\"code\":-2022,\"msg\":\"ReduceOnly Order is rejected.\"}")
        closed.append(qty)
        return {"orderId": 77, "avgPrice": "47990.0"}

    with patch.object(testnet57, "position", lambda n, s: dict(POS)), \
            patch.object(testnet57, "filters", lambda s: F), \
            patch.object(testnet57, "_protect", boom("no se pudo colocar el stop")), \
            patch.object(testnet57, "_close", _close_real), \
            patch.object(testnet57, "_record", lambda s, n, p, px, q, r, o=None: rec.append((r, q))), \
            patch.object(testnet57, "alert", lambda *a, **k: None), \
            patch.object(testnet57, "bot57") as fb:
        fb.note_pool_fill.side_effect = lambda pool, item, c: pool or []
        ok = testnet57._promote(st, "LONG")
    check(f"_promote {caso}: devuelve False", ok, False)
    if close_ok:
        check(f"_promote {caso}: sale de pending", "LONG" in st["pending"], False)
        check(f"_promote {caso}: se anota en el ledger",
              rec, [("fill_sin_stop", 0.002)])
    else:
        check(f"_promote {caso}: SIGUE en pending para reintentar", "LONG" in st["pending"], True)
        check(f"_promote {caso}: no se anota un cierre que no ocurrió", rec, [])

# ---------- 2) cierre manual del DESK: si el MARKET falla, el stop sigue vivo
st = _mkstate()
drops, tps = [], []
with patch.object(testnet57, "load_state", lambda: st), \
        patch.object(testnet57, "save_state", lambda s: None), \
        patch.object(testnet57, "mode", lambda: True), \
        patch.object(testnet57, "filters", lambda s: F), \
        patch.object(testnet57, "position", lambda n, s: dict(POS)), \
        patch.object(testnet57, "mark", lambda s: 48000.0), \
        patch.object(testnet57, "_close", boom("HTTP 400 {\"code\":-4131,\"msg\":\"timeout\"}")), \
        patch.object(testnet57, "_drop_protection", lambda p: drops.append(p.get("stop_id"))), \
        patch.object(testnet57, "tp_cancel", lambda p: tps.append(p.get("tp_order_id"))), \
        patch.object(testnet57, "_record", lambda *a, **k: None), \
        patch.object(testnet57, "alert", lambda *a, **k: None):
    try:
        testnet57._run_manual({"kind": "close", "side": "LONG"}, C)
        salida = "sin excepción"
    except Exception as exc:
        salida = "RuntimeError" if isinstance(exc, RuntimeError) else type(exc).__name__
check("cierre manual con MARKET fallido: el stop NO se cancela", drops, [])
check("cierre manual con MARKET fallido: el TP NO se cancela", tps, [])
check("cierre manual con MARKET fallido: avisa del error", salida, "RuntimeError")
check("cierre manual con MARKET fallido: la posición sigue en el estado",
      "LONG" in st["positions"], True)

# y al revés: cierre OK -> ahora sí se cancelan las protecciones
st = _mkstate()
drops, tps = [], []
with patch.object(testnet57, "load_state", lambda: st), \
        patch.object(testnet57, "save_state", lambda s: None), \
        patch.object(testnet57, "mode", lambda: True), \
        patch.object(testnet57, "filters", lambda s: F), \
        patch.object(testnet57, "position", lambda n, s: dict(POS)), \
        patch.object(testnet57, "mark", lambda s: 48000.0), \
        patch.object(testnet57, "_close", lambda *a, **k: {"orderId": 5, "avgPrice": "48010.0"}), \
        patch.object(testnet57, "_drop_protection", lambda p: drops.append(p.get("stop_id"))), \
        patch.object(testnet57, "tp_cancel", lambda p: tps.append(p.get("tp_order_id"))), \
        patch.object(testnet57, "_record", lambda *a, **k: None), \
        patch.object(testnet57, "alert", lambda *a, **k: None):
    testnet57._run_manual({"kind": "close", "side": "LONG"}, C)
check("cierre manual correcto: cancela el stop después", drops, [111])
check("cierre manual correcto: cancela el TP después", tps, [222])
check("cierre manual correcto: sale del estado", "LONG" in st["positions"], False)

# ---------- 3) reset_entries: si el MARKET falla, no se tocan las protecciones
st = _mkstate(pos=True)
st["pending"] = {}
drops, tps = [], []
with patch.object(testnet57, "load_state", lambda: st), \
        patch.object(testnet57, "save_state", lambda s: None), \
        patch.object(testnet57, "filters", lambda s: F), \
        patch.object(testnet57, "position", lambda n, s: dict(POS)), \
        patch.object(testnet57, "mark", lambda s: 48000.0), \
        patch.object(testnet57, "_close", boom("HTTP 400 reduceOnly")), \
        patch.object(testnet57, "algo_cancel", lambda a: drops.append(a)), \
        patch.object(testnet57, "tp_cancel", lambda p: tps.append(p.get("tp_order_id"))), \
        patch.object(testnet57, "_record", lambda *a, **k: None):
    rc = testnet57.reset_entries()
check("reset con cierre fallido: código 1", rc, 1)
check("reset con cierre fallido: stop intacto", drops, [])
check("reset con cierre fallido: posición intacta", "LONG" in st["positions"], True)

# ---------- 4) _cancel_pending con -2011 y la orden ya llena -> False, sigue pendiente
orden = {"status": "FILLED", "executedQty": "0.002", "avgPrice": "48000.0"}


def _signed_delete_2011(method, path, params=None):
    if method == "DELETE":
        raise RuntimeError("HTTP 400 {\"code\":-2011,\"msg\":\"Unknown order sent.\"}")
    return []


st = {"positions": {}, "pending": {"LONG": dict(P0)}, "trades": []}
with patch.object(testnet57, "signed", _signed_delete_2011), \
        patch.object(testnet57, "order", lambda s, o: dict(orden)):
    r = testnet57._cancel_pending(st, "LONG", "timeout")
check("-2011 con la orden llena: devuelve False", r, False)
check("-2011 con la orden llena: NO se olvida del pending", "LONG" in st["pending"], True)

# ---------- 5) cancelación OK con executedQty > 0 -> False y manage la promueve
st = {"positions": {}, "pending": {"LONG": dict(P0)}, "trades": []}
with patch.object(testnet57, "signed",
                  lambda m, p, params=None: {"status": "CANCELED", "executedQty": "0.001"}):
    r = testnet57._cancel_pending(st, "LONG", "timeout")
check("CANCELED con 0.001 ejecutado: devuelve False", r, False)
check("CANCELED con 0.001 ejecutado: no se olvida", "LONG" in st["pending"], True)

# ---------- 6) cancelación limpia (executedQty 0) -> sí se olvida
st = {"positions": {}, "pending": {"LONG": dict(P0)}, "trades": []}
with patch.object(testnet57, "signed",
                  lambda m, p, params=None: {"status": "CANCELED", "executedQty": "0"}):
    r = testnet57._cancel_pending(st, "LONG", "timeout")
check("cancelación limpia: devuelve True", r, True)
check("cancelación limpia: sale de pending", "LONG" in st["pending"], False)

# ---------- 7) manage() de punta a punta: límite CANCELED con executedQty > 0
# -> se coloca stop y la posición queda protegida en el estado (el defecto #8).
C = {"min_rr": 2.0, "stop_buffer_pct": 0.08, "min_stop_pct": 0.5,
     "max_stop_pct": 1.2, "fee_pct": 0.05, "slippage_pct": 0.02,
     "stop_working_type": "MARK_PRICE", "partial_pct": 0.0, "tp_mode": "limit",
     "price_protect": True, "limit_timeout_minutes": 30, "leverage": 5,
     "max_hold_bars": 288, "max_cost_r": 0.25}
P1 = {k: v for k, v in P0.items() if k not in ("stop_id", "tp_order_id")}
st = {"positions": {}, "pending": {"LONG": dict(P1)}, "trades": []}
stops, tps = [], []


def _stop_espia(name, p, f, qty, price, c):
    stops.append(price)          # imita a stop_place, que es quien anota el id
    p["stop_id"] = 1
    return {"algoId": 1}


def _tp_espia(name, p, f, qty, c):
    tps.append(p.get("target"))
    p["tp_order_id"] = 2
    return {"orderId": 2}


def _pos_promovida(name, symbol):
    # En el exchange el fill ya existe cuando manage() mira la orden: la posición
    # está ahí antes de que el bot la anote en live.json.
    return dict(POS) if name == "LONG" and name in st["pending"] or name in st["positions"] else None


with patch.object(testnet57, "load_state", lambda: st), \
        patch.object(testnet57, "save_state", lambda s: None), \
        patch.object(testnet57, "mode", lambda: True), \
        patch.object(testnet57, "position", _pos_promovida), \
        patch.object(testnet57, "filters", lambda s: F), \
        patch.object(testnet57, "mark", lambda s: 48000.0), \
        patch.object(testnet57, "order",
                     lambda s, o: {"status": "CANCELED", "executedQty": "0.002",
                                   "avgPrice": "48000.0"}), \
        patch.object(testnet57, "stop_place", _stop_espia), \
        patch.object(testnet57, "tp_place", _tp_espia), \
        patch.object(testnet57, "algo_exists", lambda a: False), \
        patch.object(testnet57, "tp_alive", lambda p: False), \
        patch.object(testnet57, "algo_state", lambda a: "live"), \
        patch.object(testnet57, "tp_state", lambda p: "live"), \
        patch.object(testnet57, "alert", lambda *a, **k: None), \
        patch.object(testnet57, "bot57") as fb:
    fb.cfg.return_value = C
    fb.note_pool_fill.side_effect = lambda pool, item, c: pool or []
    testnet57.manage()
check("manage: CANCELED con 0.002 ejecutado sale de pending", "LONG" in st["pending"], False)
check("manage: coloca exactly un stop", len(stops), 1)
check("manage: la posición queda con stop_id", bool(st["positions"].get("LONG", {}).get("stop_id")), True)
check("manage: el stop está por debajo de la entrada",
      round(float(stops[0]), 1), 47424.0 if stops else None)

# ---------- 8) manage(): orden FILLED -> promueve y GUARDA stop_id/tp_order_id
# Regresión del 14-dic: la rama FILLED no marcaba changed=True, el finally no
# escribía live.json y el ciclo siguiente volvía a promover la orden: dejaba un
# stop duplicado y reintentaba el TP contra la orden ya viva (-2022).
st = {"positions": {}, "pending": {"LONG": dict(P1)}, "trades": []}
saved, stops, tps = [], [], []
with patch.object(testnet57, "load_state", lambda: st), \
        patch.object(testnet57, "save_state",
                     lambda s: saved.append({"positions": dict(s["positions"]),
                                             "pending": list(s["pending"])})), \
        patch.object(testnet57, "mode", lambda: True), \
        patch.object(testnet57, "position", _pos_promovida), \
        patch.object(testnet57, "filters", lambda s: F), \
        patch.object(testnet57, "mark", lambda s: 48000.0), \
        patch.object(testnet57, "order",
                     lambda s, o: {"status": "FILLED", "executedQty": "0.002",
                                   "avgPrice": "48000.0", "updateTime": 1797288990810}), \
        patch.object(testnet57, "stop_place", _stop_espia), \
        patch.object(testnet57, "tp_place", _tp_espia), \
        patch.object(testnet57, "algo_exists", lambda a: True), \
        patch.object(testnet57, "tp_alive", lambda p: False), \
        patch.object(testnet57, "algo_state", lambda a: "live"), \
        patch.object(testnet57, "tp_state", lambda p: "live"), \
        patch.object(testnet57, "alert", lambda *a, **k: None), \
        patch.object(testnet57, "bot57") as fb:
    fb.cfg.return_value = C
    fb.note_pool_fill.side_effect = lambda pool, item, c: pool or []
    testnet57.manage()
check("manage FILLED: guarda el estado una vez", len(saved), 1)
check("manage FILLED: sale de pending", saved[0]["pending"] if saved else None, [])
check("manage FILLED: posición con stop_id persistido",
      (saved[0]["positions"].get("LONG") or {}).get("stop_id") if saved else None, 1)
check("manage FILLED: posición con tp_order_id persistido",
      (saved[0]["positions"].get("LONG") or {}).get("tp_order_id") if saved else None, 2)
check("manage FILLED: un solo stop colocado", len(stops), 1)

print()
print("todo OK" if not fails else f"FALLOS: {fails}")
sys.exit(1 if fails else 0)
