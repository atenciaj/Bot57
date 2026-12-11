#!/usr/bin/env python3
"""BOT57 · adaptador TESTNET con hedge mode.

Requiere una cuenta/subcuenta testnet SEPARADA de BOT55/BOT56:

    BINANCE_TESTNET_KEY_BOT57=...
    BINANCE_TESTNET_SECRET_BOT57=...

No cambia el modo de la cuenta. Si `dualSidePosition` no es true, se niega a
operar: cambiar el modo afectaría a toda la cuenta, incluida BOT56.

    python testnet57.py --check
    python testnet57.py --once
    python testnet57.py --loop 15
"""
from __future__ import annotations

import argparse
import hashlib
import hmac
import json
import math
import os
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))
import bot57  # noqa: E402

TRADE = "https://testnet.binancefuture.com"


def base() -> str:
    load_env()
    return os.environ.get("BINANCE_FUTURES_BASE_BOT57", TRADE).rstrip("/")
STATE = ROOT / "state" / "live.json"
PIDFILE = ROOT / "state" / "testnet57.pid"
HEARTBEAT = ROOT / "state" / "heartbeat57.json"


def load_env() -> None:
    # Prioridad: variables del proceso; después BOT57/.env; después BOT/.env.
    for env in (ROOT / ".env", ROOT.parent.parent / "BOT" / ".env"):
        if not env.exists():
            continue
        for line in env.read_text(encoding="utf-8", errors="ignore").splitlines():
            line = line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            k, v = line.split("=", 1)
            if k.strip() not in os.environ:
                os.environ[k.strip()] = v.strip()


def credentials() -> tuple[str, str]:
    load_env()
    key = os.environ.get("BINANCE_TESTNET_KEY_BOT57", "")
    sec = os.environ.get("BINANCE_TESTNET_SECRET_BOT57", "")
    shared = os.environ.get("BOT57_USE_SHARED_TESTNET", "0").strip().lower() in ("1", "true", "yes", "si", "sí")
    if not key and shared:
        key = os.environ.get("BINANCE_TESTNET_KEY", "")
        sec = os.environ.get("BINANCE_TESTNET_SECRET", "")
    if not key or not sec:
        raise SystemExit("Faltan BINANCE_TESTNET_KEY_BOT57 / BINANCE_TESTNET_SECRET_BOT57. "
                         "No se usan las claves de BOT55/BOT56 salvo con BOT57_USE_SHARED_TESTNET=1.")
    return key, sec


_OFFSET_MS: dict = {"val": None, "ts": 0.0}


def _server_offset() -> int:
    """Desfase entre el reloj de este PC y el exchange.

    Con 6 s de deriva el venue responde -1021 (timestamp fuera de recvWindow).
    Se lee /fapi/v1/time una vez cada 10 minutos y se corrige el timestamp.
    """
    now = time.time()
    if _OFFSET_MS["val"] is not None and now - float(_OFFSET_MS["ts"]) < 600:
        return int(_OFFSET_MS["val"])
    try:
        with urllib.request.urlopen(f"{base()}/fapi/v1/time", timeout=10) as resp:
            srv = int(json.load(resp)["serverTime"])
        off = srv - int(time.time() * 1000)
    except Exception:
        off = 0
    _OFFSET_MS["val"], _OFFSET_MS["ts"] = off, now
    return int(off)


def signed(method: str, path: str, params: dict | None = None) -> dict:
    key, sec = credentials()
    p = dict(params or {})
    p["timestamp"] = int(time.time() * 1000) + _server_offset()
    p["recvWindow"] = 10000
    qs = urllib.parse.urlencode(p)
    sig = hmac.new(sec.encode(), qs.encode(), hashlib.sha256).hexdigest()
    url = f"{base()}{path}?{qs}&signature={sig}"
    headers = {"X-MBX-APIKEY": key}
    if method.upper() == "POST":
        req = urllib.request.Request(url, data=b"", headers=headers, method="POST")
    else:
        req = urllib.request.Request(url, headers=headers, method=method.upper())
    try:
        with urllib.request.urlopen(req, timeout=20) as resp:
            return json.load(resp)
    except urllib.error.HTTPError as exc:
        body = exc.read().decode("utf-8", "replace")
        raise RuntimeError(f"HTTP {exc.code} {body[:300]}") from exc


def mode() -> bool:
    return bool(signed("GET", "/fapi/v1/positionSide/dual").get("dualSidePosition"))


def account() -> dict:
    rows = signed("GET", "/fapi/v2/balance")
    usdt = next((float(x["balance"]) for x in rows if x.get("asset") == "USDT"), 0.0)
    return {"balance": usdt}


def positions() -> list[dict]:
    rows = signed("GET", "/fapi/v2/positionRisk")
    return [r for r in rows if abs(float(r.get("positionAmt", 0))) > 0]


def position(side: str, symbol: str) -> dict | None:
    for p in positions():
        if p.get("symbol") == symbol and p.get("positionSide") == side:
            return p
    return None


def mark(symbol: str) -> float:
    return float(signed("GET", "/fapi/v1/premiumIndex", {"symbol": symbol})["markPrice"])


def filters(symbol: str) -> dict:
    # Se reutiliza el exchangeInfo público de BOT56.
    try:
        info = json.load(urllib.request.urlopen(
            "https://fapi.binance.com/fapi/v1/exchangeInfo", timeout=20))
        for s in info["symbols"]:
            if s["symbol"] == symbol:
                f = {x["filterType"]: x for x in s["filters"]}
                tick = float(f["PRICE_FILTER"]["tickSize"])
                step = float(f["LOT_SIZE"]["stepSize"])
                return {"tick": tick, "step": step,
                        "price_dec": max(0, int(round(-math.log10(tick)))),
                        "qty_dec": max(0, int(round(-math.log10(step)))),
                        "min_qty": float(f["LOT_SIZE"]["minQty"]),
                        "min_notional": float(f.get("MIN_NOTIONAL", {}).get("notional", 5))}
    except Exception:
        pass
    return {"tick": 0.1, "step": 0.001, "price_dec": 1, "qty_dec": 3,
            "min_qty": 0.001, "min_notional": 5.0}


def fp(px: float, f: dict) -> str:
    return f"{round(px / f['tick']) * f['tick']:.{f['price_dec']}f}"


def fq(q: float, f: dict) -> str:
    return f"{math.floor(q / f['step'] + 1e-9) * f['step']:.{f['qty_dec']}f}"


def place(p: dict) -> dict:
    return signed("POST", "/fapi/v1/order", p)


def order(symbol: str, oid) -> dict:
    return signed("GET", "/fapi/v1/order", {"symbol": symbol, "orderId": oid})


def algo_place(p: dict) -> dict:
    p = dict(p)
    p["algoType"] = "CONDITIONAL"
    p["newOrderRespType"] = "RESULT"
    return signed("POST", "/fapi/v1/algoOrder", p)


def algo_cancel(aid) -> None:
    if not aid:
        return
    try:
        signed("DELETE", "/fapi/v1/algoOrder", {"algoId": aid})
    except Exception:
        pass


def tp_cancel(p: dict) -> None:
    """Cancela el objetivo, sea condicional o límite en reposo."""
    if p.get("tp_order_id"):
        try:
            signed("DELETE", "/fapi/v1/order", {"symbol": p.get("symbol", "BTCUSDT"),
                                                "orderId": p["tp_order_id"]})
        except Exception:
            pass
    algo_cancel(p.get("tp_id"))


def tp_alive(p: dict) -> bool:
    if p.get("tp_order_id"):
        try:
            return order(p.get("symbol", "BTCUSDT"), p["tp_order_id"]).get("status") == "NEW"
        except Exception:
            return False
    return algo_exists(p.get("tp_id"))


def tp_place(name: str, p: dict, f: dict, qty: float, c: dict) -> dict:
    """Objetivo en el pool: límite en reposo (maker) o condicional al último precio."""
    side = "SELL" if name == "LONG" else "BUY"
    # En hedge mode la posición se cierra por positionSide, no por reduceOnly:
    # un BUY con positionSide=SHORT solo puede reducir ese corto.
    if str(c.get("tp_mode", "limit")).lower() == "limit":
        o = place({"symbol": p["symbol"], "side": side, "positionSide": name,
                   "type": "LIMIT", "timeInForce": "GTC", "quantity": fq(float(qty), f),
                   "price": fp(float(p["target"]), f), "newOrderRespType": "RESULT"})
        p.pop("tp_id", None)
        p["tp_order_id"] = o.get("orderId")
        return o
    params = {"symbol": p["symbol"], "side": side, "positionSide": name,
              "type": "TAKE_PROFIT_MARKET", "quantity": fq(float(qty), f),
              "triggerPrice": fp(float(p["target"]), f),
              "workingType": str(c.get("tp_working_type", "CONTRACT_PRICE"))}
    if c.get("price_protect", True):
        params["priceProtect"] = "TRUE"
    o = algo_place(params)
    p.pop("tp_order_id", None)
    p["tp_id"] = o.get("algoId")
    return o


def stop_place(name: str, p: dict, f: dict, qty: float, price: float, c: dict) -> dict:
    params = {"symbol": p["symbol"], "side": "SELL" if name == "LONG" else "BUY",
              "positionSide": name, "type": "STOP_MARKET", "quantity": fq(float(qty), f),
              "triggerPrice": fp(float(price), f),
              "workingType": str(c.get("stop_working_type", "MARK_PRICE"))}
    if c.get("price_protect", True):
        params["priceProtect"] = "TRUE"
    o = algo_place(params)
    p["stop_id"] = o.get("algoId")
    return o


def algo_exists(aid) -> bool:
    if not aid:
        return False
    try:
        r = signed("GET", "/fapi/v1/algoOrder", {"algoId": aid})
        return r.get("algoStatus") in ("NEW", "TRIGGERED") and int(r.get("triggerTime") or 0) == 0
    except Exception:
        return False


def sweep_orphans(st: dict) -> None:
    """Al arrancar, cancela stops/TP/límites que el estado no reconoce.

    Un stop huérfano de un fill anterior no solo ocupa margen: cuando dispara,
    cierra una posición abierta a un nivel que no le corresponde.
    """
    keep: set[int] = set()
    for p in list((st.get("positions") or {}).values()) + list((st.get("pending") or {}).values()):
        for k in ("stop_id", "tp_id", "tp_order_id", "order_id"):
            if p.get(k):
                keep.add(int(p[k]))
    try:
        algos = signed("GET", "/fapi/v1/openAlgoOrders", {}) or []
    except Exception as exc:
        print("sweep algo aviso:", str(exc)[:120])
        algos = []
    for a in algos:
        aid = int(a.get("algoId") or 0)
        if aid and aid not in keep:
            algo_cancel(aid)
            print(f"Huerfano algo cancelado {aid} trig={a.get('triggerPrice')} qty={a.get('quantity')}")
    try:
        orders = signed("GET", "/fapi/v1/openOrders", {}) or []
    except Exception as exc:
        print("sweep orders aviso:", str(exc)[:120])
        orders = []
    for o in orders:
        oid = int(o.get("orderId") or 0)
        if oid and oid not in keep:
            try:
                signed("DELETE", "/fapi/v1/order", {"symbol": o.get("symbol"), "orderId": oid})
                print(f"Huerfana order cancelada {oid} {o.get('side')} {o.get('type')} {o.get('price')}")
            except Exception as exc:
                print(f"huerfana order {oid} no cancelada:", str(exc)[:100])


def heartbeat(loop: bool = True, extra: dict | None = None) -> None:
    """Prueba de vida del bucle: si el ts se queda viejo, el proceso murió."""
    try:
        HEARTBEAT.write_text(json.dumps({
            "ts": int(time.time() * 1000), "pid": os.getpid(), "loop": loop,
            **(extra or {})}, ensure_ascii=False), encoding="utf-8")
    except Exception:
        pass


def load_state() -> dict:
    try:
        st = json.loads(STATE.read_text(encoding="utf-8"))
    except Exception:
        st = {}
    st.setdefault("positions", {})
    st.setdefault("pending", {})
    st.setdefault("last_bar", 0)
    st.setdefault("trades", [])
    return st


def save_state(st: dict) -> None:
    STATE.parent.mkdir(parents=True, exist_ok=True)
    tmp = STATE.with_suffix(".tmp")
    tmp.write_text(json.dumps(st, indent=1, ensure_ascii=False), encoding="utf-8")
    os.replace(tmp, STATE)


def check() -> int:
    try:
        key, _ = credentials()
        print("claves BOT57: presentes")
        print("base:", base())
        print("hedge mode:", mode())
        print("balance:", account())
        print("posiciones:", [(p["symbol"], p["positionSide"], p["positionAmt"]) for p in positions()])
        st = load_state()
        print("límites:", [(k, v.get("entry"), v.get("order_id")) for k, v in st.get("pending", {}).items()])
        if not mode():
            print("Para activar hedge SOLO en esta cuenta separada: python testnet57.py --enable-hedge")
        return 0
    except SystemExit as exc:
        print(str(exc))
        return 2
    except Exception as exc:
        print("check error:", exc)
        return 1


def enable_hedge() -> int:
    """Activa dualSidePosition SOLO en la cuenta cuyas claves BOT57 estén configuradas."""
    try:
        if mode():
            print("hedge mode ya está activo")
            return 0
        print("Activando hedge mode en la cuenta BOT57…")
        signed("POST", "/fapi/v1/positionSide/dual", {"dualSidePosition": "true"})
        print("hedge mode:", mode())
        return 0
    except SystemExit as exc:
        print(str(exc))
        return 2
    except Exception as exc:
        print("enable error:", exc)
        return 1


def _close(symbol: str, side_name: str, qty: float, f: dict) -> dict:
    return place({"symbol": symbol, "side": "SELL" if side_name == "LONG" else "BUY",
                  "positionSide": side_name, "type": "MARKET", "quantity": fq(qty, f)})


def _record(st: dict, side_name: str, p: dict, exit_px: float, qty: float, reason: str,
            order: dict | None = None) -> None:
    entry = float(p.get("entry") or 0)
    exit_px = float(exit_px or entry)
    qty = float(qty or 0)
    side = 1 if side_name == "LONG" else -1
    if order:
        try:
            avg = float(order.get("avgPrice") or 0)
            if avg > 0:
                exit_px = avg
        except Exception:
            pass
    pnl = (exit_px - entry) * qty * side
    # El cierre por software usa el precio de marca como referencia; el número
    # que cuenta es el del exchange. Si hay orderId, se reemplaza por los fills
    # reales (precio medio y realizedPnl neto de comisiones).
    oid = int((order or {}).get("orderId") or 0)
    if oid:
        try:
            fills = signed("GET", "/fapi/v1/userTrades",
                           {"symbol": p.get("symbol", "BTCUSDT"), "orderId": oid, "limit": 100}) or []
            if fills:
                q = sum(float(f.get("qty") or 0) for f in fills)
                if q > 0:
                    exit_px = sum(float(f.get("price") or 0) * float(f.get("qty") or 0)
                                  for f in fills) / q
                pnl = (sum(float(f.get("realizedPnl") or 0) for f in fills)
                       - sum(float(f.get("commission") or 0) for f in fills))
        except Exception:
            pass
    st.setdefault("trades", []).append({
        "ts": int(time.time() * 1000), "exit_ts": int(time.time() * 1000),
        "symbol": p.get("symbol", "BTCUSDT"), "side": side, "entry": entry,
        "exit": round(exit_px, 4), "qty": qty, "pnl": round(pnl, 4), "reason": reason,
        "order_id": oid or None,
    })
    st["trades"] = st["trades"][-200:]


def _record_external(st: dict, side_name: str, p: dict) -> None:
    """Reconstruye un cierre ejecutado por el stop/TP del exchange."""
    start = int(p.get("opened_ts") or 0)
    if not start:
        return
    try:
        fills = signed("GET", "/fapi/v1/userTrades", {
            "symbol": p.get("symbol", "BTCUSDT"), "startTime": max(0, start - 5000),
            "limit": 100})
    except Exception:
        return
    if not isinstance(fills, list):
        return
    close_side = "SELL" if side_name == "LONG" else "BUY"
    rows = [x for x in fills
            if x.get("positionSide") == side_name and x.get("side") == close_side
            and int(x.get("time") or 0) >= start - 5000]
    if not rows:
        return
    qty = sum(float(x.get("qty") or 0) for x in rows)
    if qty <= 0:
        return
    exit_px = sum(float(x.get("price") or 0) * float(x.get("qty") or 0) for x in rows) / qty
    pnl = sum(float(x.get("realizedPnl") or 0) for x in rows)
    entry = float(p.get("entry") or 0)
    side = 1 if side_name == "LONG" else -1
    reason = "stop" if (side == 1 and exit_px <= float(p.get("stop") or exit_px)) or \
                      (side == -1 and exit_px >= float(p.get("stop") or exit_px)) else "target"
    st.setdefault("trades", []).append({
        "ts": int(time.time() * 1000), "exit_ts": int(time.time() * 1000),
        "symbol": p.get("symbol", "BTCUSDT"), "side": side, "entry": entry,
        "exit": round(exit_px, 4), "qty": round(qty, 8), "pnl": round(pnl, 4),
        "reason": reason, "order_id": rows[-1].get("orderId"),
    })
    st["trades"] = st["trades"][-200:]
    print(f"CIERRE EXCHANGE {side_name} {entry} -> {exit_px:.2f} pnl={pnl:+.4f}")


def prepare(symbol: str, c: dict) -> None:
    """Ajusta apalancamiento/margen sin cambiar el modo de posición de la cuenta."""
    for path, params in (
        ("/fapi/v1/leverage", {"symbol": symbol, "leverage": int(c["leverage"])}),
        ("/fapi/v1/marginType", {"symbol": symbol, "marginType": "ISOLATED"}),
    ):
        try:
            signed("POST", path, params)
        except Exception as exc:
            # -4046 = ya está en isolated; -4059 = no se puede cambiar ahora.
            print("prepare aviso:", path, str(exc)[:160])


def _levels(sig: dict, entry: float) -> tuple[float, float]:
    ref = float(sig["entry"])
    stop_pct = abs(ref - float(sig["stop"])) / ref
    target_pct = abs(float(sig["target"]) - ref) / ref
    side = int(sig.get("side_num", 1 if sig.get("side") == "LONG" else -1))
    stop = entry * (1 - stop_pct) if side == 1 else entry * (1 + stop_pct)
    target = entry * (1 + target_pct) if side == 1 else entry * (1 - target_pct)
    return stop, target


def _protect(name: str, p: dict, pos: dict, f: dict, opened_ts: int | None = None) -> None:
    c = bot57.cfg()
    entry = float(pos.get("entryPrice") or p.get("entry"))
    amt = abs(float(pos["positionAmt"]))
    stop, target = _levels(p, entry)
    # Idempotente: si ya hay stop/TP vivos no se duplican. Un segundo cierre del
    # mismo lado se rechaza con -2022 "ReduceOnly Order is rejected".
    if not (p.get("stop_id") and algo_exists(p["stop_id"])):
        stop_place(name, p, f, amt, stop, c)
    if not tp_alive(p):
        tp_place(name, p, f, amt, c)
    p.update({"qty": amt, "entry": entry, "stop": stop, "target": target,
              "partial": False, "opened_ts": int(opened_ts or time.time() * 1000)})


def _drop_protection(p: dict) -> None:
    """Cancela stop/TP propios antes de aplanar: si no, el stop queda huérfano
    y más tarde cierra una posición que no le corresponde."""
    try:
        algo_cancel(p.get("stop_id"))
    except Exception:
        pass
    p.pop("stop_id", None)
    try:
        tp_cancel(p)
    except Exception:
        pass


def open_signal(sig: dict, c: dict) -> dict:
    """Deja una orden LIMIT en el nivel 100x; el fill se confirma en manage()."""
    if not mode():
        raise RuntimeError("La cuenta no está en hedge mode (dualSidePosition=true).")
    symbol = c["symbol"]
    side_name = "LONG" if sig["side"] == 1 else "SHORT"
    if position(side_name, symbol):
        return {"status": "skip", "detail": "posición existente"}
    st = load_state()
    if side_name in st["positions"] or side_name in st["pending"]:
        return {"status": "skip", "detail": "lado ya ocupado"}
    if len(st["positions"]) + len(st["pending"]) >= int(c["max_positions"]):
        return {"status": "skip", "detail": "max_positions"}
    fills = st.setdefault("pool_fills", [])
    if bot57.pool_seen(fills, side_name, sig.get("zone") or {}, c):
        return {"status": "skip", "detail": "pool ya operado"}
    prepare(symbol, c)
    f = filters(symbol)
    qty = fq(float(sig["qty"]), f)
    entry = fp(float(sig["entry"]), f)
    if float(qty) <= 0:
        return {"status": "skip", "detail": "qty mínima"}
    o = signed("POST", "/fapi/v1/order", {
        "symbol": symbol, "side": "BUY" if side_name == "LONG" else "SELL",
        "positionSide": side_name, "type": "LIMIT", "timeInForce": "GTC",
        "quantity": qty, "price": entry, "newOrderRespType": "RESULT"})
    st["pending"][side_name] = {
        "symbol": symbol, "side": side_name, "side_num": int(sig["side"]),
        "qty": float(qty), "entry": float(entry), "stop": float(sig["stop"]),
        "target": float(sig["target"]), "risk_usd": float(sig["risk_usd"]),
        "order_id": o.get("orderId"), "created_ts": int(time.time() * 1000),
        "expires_ts": int(time.time() * 1000) + int(c.get("limit_timeout_minutes", 30)) * 60_000,
        "bar_ts": int(sig.get("bar_ts") or 0), "status": "pending",
        "zone": sig.get("zone"), "target_zone": sig.get("target_zone"),
        "distance_pct": sig.get("distance_pct"),
        "rr": sig.get("rr"), "cost_r": sig.get("cost_r"),
    }
    save_state(st)
    print(f"LIMIT {side_name} {entry} qty={qty} id={o.get('orderId')} status={o.get('status')}")
    if o.get("status") == "FILLED" or float(o.get("executedQty") or 0) > 0:
        st = load_state()
        _promote(st, side_name)
        save_state(st)
    return {"status": "pending", "side": side_name, "entry": float(entry),
            "qty": float(qty), "order_id": o.get("orderId"), "order_status": o.get("status")}


def _promote(st: dict, name: str, o: dict | None = None) -> bool:
    p = st["pending"].get(name)
    if not p:
        return False
    pos = position(name, p["symbol"])
    if not pos:
        return False
    f = filters(p["symbol"])
    fill_ts = int((o or {}).get("updateTime") or (o or {}).get("time") or 0) or None
    try:
        _protect(name, p, pos, f, fill_ts)
    except Exception as exc:
        print("fill sin stop/tp, cerrando:", exc)
        _drop_protection(p)
        try:
            _close(p["symbol"], name, abs(float(pos["positionAmt"])), f)
        except Exception:
            pass
        st["pending"].pop(name, None)
        return False
    st["pending"].pop(name, None)
    st["positions"][name] = p
    try:                       # el pool cuenta como operado solo cuando hay fill
        st["pool_fills"] = bot57.note_pool_fill(
            st.get("pool_fills") or [],
            {"side_name": name, "zone": p.get("zone") or {}, "level": p.get("entry")},
            bot57.cfg())
    except Exception as exc:   # nunca romper la protección por un contador
        print("pool_fills aviso:", exc)
    print(f"FILL {name} entry={p['entry']} stop={p['stop']} target={p['target']} ts={p.get('opened_ts')}")
    return True



def _retire_filled(st: dict, name: str, p: dict, o: dict) -> bool:
    """Un LIMIT puede llenarse y cerrarse antes de que manage() lo proteja.

    Si el exchange reporta FILLED y la cuenta está plana, el registro no se
    puede promover y jamás se retira: queda bloqueando ese lado para siempre.
    Aquí se reconstruye el cierre desde userTrades y se archiva en stale_pending.
    """
    fill_ts = int(o.get("updateTime") or o.get("time") or 0)
    _drop_protection(p)
    if fill_ts:
        p["opened_ts"] = fill_ts
        try:
            _record_external(st, name, p)
        except Exception as exc:
            print("retire aviso record:", str(exc)[:120])
    st.setdefault("stale_pending", []).append(dict(
        p, closed_reason="orden FILLED en el exchange y cuenta plana; registro retirado en manage()",
        closed_ts=int(time.time() * 1000)))
    st["stale_pending"] = st["stale_pending"][-20:]
    st["pending"].pop(name, None)
    print(f"RETIRADO {name}: FILLED sin posición; registro a stale_pending")
    return True


def _cancel_pending(st: dict, name: str, reason: str) -> bool:
    p = st.get("pending", {}).get(name)
    if not p:
        return False
    try:
        signed("DELETE", "/fapi/v1/order", {"symbol": p["symbol"], "orderId": p["order_id"]})
    except Exception as exc:
        msg = str(exc)
        if "-2011" not in msg:
            print(f"RECALC aviso cancel {name}: {msg[:120]}")
            return False
    st["pending"].pop(name, None)
    print(f"RECALC {reason} {name} entry={p.get('entry')} id={p.get('order_id')}")
    return True


def recalc_pending(st: dict, snap: dict, ks: list[list], c: dict) -> list[dict]:
    """Recalcula límites abiertos con los pools actuales; devuelve los que hay que recolocar."""
    desired = {s["side_name"]: s for s in bot57.setups(snap, ks, c, ignore_approach=True)}
    threshold = float(c.get("pending_recalc_pct", 0.12))
    px = float(snap.get("price") or 0)
    to_place = []
    for name, p in list(st.get("pending", {}).items()):
        sig = desired.get(name)
        try:
            o = order(p["symbol"], p["order_id"])
        except Exception as exc:
            print(f"RECALC query {name}: {str(exc)[:120]}")
            continue
        status = o.get("status")
        if status != "NEW":
            # FILLED/PARTIAL/CANCELED los resuelve manage() en la siguiente pasada.
            continue
        if not sig:
            crossed = (name == "LONG" and px <= float(p["entry"])) or \
                      (name == "SHORT" and px >= float(p["entry"]))
            if crossed:
                print(f"RECALC {name}: precio cruzó el límite; se mantiene hasta el fill")
                continue
            _cancel_pending(st, name, "sin nivel 100x vigente")
            continue
        diff = abs(float(sig["entry"]) - float(p["entry"])) / max(float(p["entry"]), 1e-9) * 100
        if diff > threshold:
            if _cancel_pending(st, name, f"nivel cambió {diff:.3f}%"):
                to_place.append(sig)
            continue
        # Mismo nivel: actualizar el plan que se usará si se llena.
        p.update({"stop": sig["stop"], "target": sig["target"], "zone": sig["zone"],
                  "target_zone": sig.get("target_zone"), "range": sig.get("range"),
                  "bar_ts": sig["bar_ts"], "distance_pct": sig.get("distance_pct")})
        print(f"RECALC {name}: nivel vigente {p['entry']} (Δ {diff:.3f}%)")
    return to_place


def manage() -> None:
    st = load_state()
    if not mode():
        print("HEDGE OFF: no se gestiona")
        return
    changed = False
    c = bot57.cfg()
    timeout_ms = int(c.get("limit_timeout_minutes", 30)) * 60_000
    now = int(time.time() * 1000)
    for name, p in list(st["pending"].items()):
        try:
            o = order(p["symbol"], p["order_id"])
        except Exception as exc:
            print("pending query:", name, str(exc)[:120])
            continue
        status = o.get("status")
        if status == "FILLED":
            if not _promote(st, name, o) and not position(name, p["symbol"]):
                changed = _retire_filled(st, name, p, o) or changed
        elif status == "PARTIALLY_FILLED" and float(o.get("executedQty") or 0) > 0:
            # Si entró parcial, se cancela el resto y se protege lo ejecutado.
            try:
                signed("DELETE", "/fapi/v1/order", {"symbol": p["symbol"], "orderId": p["order_id"]})
            except Exception:
                pass
            if _promote(st, name, o):
                changed = True
            elif not position(name, p["symbol"]):
                changed = _retire_filled(st, name, p, o) or changed
        elif status in ("CANCELED", "EXPIRED", "REJECTED"):
            st["pending"].pop(name, None)
            changed = True
        elif now - int(p.get("expires_ts") or (int(p.get("created_ts") or now) + timeout_ms)) > 0:
            try:
                signed("DELETE", "/fapi/v1/order", {"symbol": p["symbol"], "orderId": p["order_id"]})
            except Exception as exc:
                print("cancel limit:", str(exc)[:120])
            if float(o.get("executedQty") or 0) > 0:
                if _promote(st, name, o):
                    changed = True
            else:
                st["pending"].pop(name, None)
                changed = True
                print(f"LIMIT {name} cancelada por timeout")
    for name, p in list(st["positions"].items()):
        pos = position(name, p["symbol"])
        if not pos:
            _record_external(st, name, p)
            st["positions"].pop(name, None)
            changed = True
            continue
        px = mark(p["symbol"])
        side = 1 if name == "LONG" else -1
        f = filters(p["symbol"])
        # Si el exchange perdió una condicional, se repone antes de seguir.
        if not algo_exists(p.get("stop_id")):
            try:
                stop_place(name, p, f, abs(float(pos["positionAmt"])), float(p["stop"]), c)
                print(f"STOP repuesto {name} {p['stop_id']}")
            except Exception as exc:
                print("stop perdido y no se pudo reponer:", exc)
                _drop_protection(p)
                try:
                    _close(p["symbol"], name, abs(float(pos["positionAmt"])), f)
                except Exception:
                    pass
                st["positions"].pop(name, None)
                changed = True
                continue
        if str(c.get("tp_mode", "limit")).lower() == "limit" and p.get("tp_id") and not p.get("tp_order_id"):
            algo_cancel(p.get("tp_id"))      # migra el TP condicional a límite en reposo
            p.pop("tp_id", None)
            changed = True
        if not tp_alive(p):
            try:
                tp_place(name, p, f, abs(float(pos["positionAmt"])), c)
                print(f"TP repuesto {name} {p.get('tp_order_id') or p.get('tp_id')} ({c.get('tp_mode')})")
                changed = True
            except Exception as exc:
                print("TP perdido; queda el stop:", exc)
        if (side == 1 and px <= p["stop"]) or (side == -1 and px >= p["stop"]):
            amt = abs(float(pos["positionAmt"]))
            tp_cancel(p)                     # que no quede un límite vivo sin posición
            o = _close(p["symbol"], name, amt, f)
            _record(st, name, p, px, amt, "stop", o)
            st["positions"].pop(name, None)
            changed = True
            continue
        # Cerrando por software solo si el TP del exchange ya no existe (red de seguridad).
        if not tp_alive(p) and ((side == 1 and px >= p["target"])
                                or (side == -1 and px <= p["target"])):
            amt = abs(float(pos["positionAmt"]))
            f = filters(p["symbol"])
            tp_cancel(p)
            o = _close(p["symbol"], name, amt, f)
            _record(st, name, p, px, amt, "target", o)
            st["positions"].pop(name, None)
            changed = True
            continue

        # Parcial del 50 % a 1R y stop a break-even.
        if not p.get("partial"):
            entry = float(p["entry"])
            risk = abs(entry - float(p["stop"]))
            trigger = entry + side * risk
            reached = (side == 1 and px >= trigger) or (side == -1 and px <= trigger)
            if reached:
                f = filters(p["symbol"])
                amt = abs(float(pos["positionAmt"]))
                part = float(fq(amt * 0.5, f))
                if part > 0 and part >= float(f["min_qty"]) and part * px >= float(f["min_notional"]):
                    try:
                        o = _close(p["symbol"], name, part, f)
                        _record(st, name, p, px, part, "parcial", o)
                        time.sleep(0.5)
                        remain = abs(float(position(name, p["symbol"])["positionAmt"]))
                        algo_cancel(p.get("stop_id"))
                        tp_cancel(p)
                        p.update({"qty": remain, "stop": entry, "partial": True, "partial_qty": part})
                        stop_place(name, p, f, remain, entry, c)
                        tp_place(name, p, f, remain, c)
                        print(f"PARCIAL {name} {part} a {px:.2f}; stop BE {entry:.2f}")
                        changed = True
                    except Exception as exc:
                        print("partial error:", exc)
                        # Si falló la reposición, no dejamos la posición sin stop.
                        try:
                            algo_cancel(p.get("stop_id"))
                            tp_cancel(p)
                            _close(p["symbol"], name, abs(float(position(name, p["symbol"])["positionAmt"])), f)
                        except Exception:
                            pass
                        st["positions"].pop(name, None)
                        changed = True
    if changed:
        save_state(st)


def reset_entries() -> int:
    """Cancela límites, cierra posiciones y deja el estado de entradas limpio."""
    st = load_state()
    c = bot57.cfg()
    symbol = c["symbol"]
    f = filters(symbol)
    errors = []
    for name, p in list(st.get("pending", {}).items()):
        try:
            signed("DELETE", "/fapi/v1/order", {"symbol": p.get("symbol", symbol),
                                                "orderId": p.get("order_id")})
            print(f"RESET límite cancelado {name} {p.get('entry')}")
        except Exception as exc:
            print(f"RESET aviso límite {name}: {exc}")
        st["pending"].pop(name, None)
    for name, p in list(st.get("positions", {}).items()):
        algo_cancel(p.get("stop_id"))
        tp_cancel(p)
        pos = position(name, p.get("symbol", symbol))
        if not pos:
            st["positions"].pop(name, None)
            continue
        qty = abs(float(pos.get("positionAmt") or 0))
        if qty <= 0:
            st["positions"].pop(name, None)
            continue
        try:
            o = _close(p.get("symbol", symbol), name, qty, f)
            px = float(o.get("avgPrice") or 0)
            if px <= 0:
                px = float(mark(p.get("symbol", symbol)) or p.get("entry") or 0)
            _record(st, name, p, px, qty, "reset", o)
            st["positions"].pop(name, None)
            print(f"RESET posición cerrada {name} {qty} a {px}")
        except Exception as exc:
            errors.append(f"close {name}: {exc}")
    if errors:
        save_state(st)
        print("RESET incompleto:", "; ".join(errors))
        return 1
    st["positions"] = {}
    st["pending"] = {}
    st["last_bar"] = 0
    st["range"] = None
    save_state(st)
    print("RESET OK: posiciones y límites eliminados; historial de trades conservado")
    return 0


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--check", action="store_true")
    ap.add_argument("--enable-hedge", action="store_true")
    ap.add_argument("--once", action="store_true")
    ap.add_argument("--loop", type=int, default=0)
    ap.add_argument("--reset-entries", action="store_true")
    args = ap.parse_args()
    if args.check:
        return check()
    if args.enable_hedge:
        return enable_hedge()
    if args.reset_entries:
        return reset_entries()
    c = bot57.cfg()
    if not mode():
        print("La cuenta NO está en hedge mode. No se envían órdenes.")
        return 2
    PIDFILE.parent.mkdir(parents=True, exist_ok=True)
    PIDFILE.write_text(str(os.getpid()), encoding="utf-8")
    print(f"ARRANQUE pid={os.getpid()} tp_mode={c.get('tp_mode')} "
          f"tp_working={c.get('tp_working_type')} stop_working={c.get('stop_working_type')}")
    try:
        sweep_orphans(load_state())
    except Exception as exc:
        print("sweep aviso:", str(exc)[:150])
    heartbeat(extra={"tp_mode": c.get("tp_mode")})
    try:
        while True:
            try:
                manage()
                st = load_state()
                snap, ks = bot57.snapshot(c)
                bar_ts = int(ks[-2][0])
                if bar_ts != int(st.get("last_bar", 0)):
                    print("nueva vela", bar_ts)
                st = load_state()
                refresh = recalc_pending(st, snap, ks, c)
                save_state(st)
                st = load_state()
                fresh = bot57.setups(snap, ks, c)
                by_side = {s["side_name"]: s for s in refresh + fresh}
                ss = [s for s in by_side.values()
                      if s["side_name"] not in st["positions"]
                      and s["side_name"] not in st["pending"]]
                if ss:
                    print("señales", ss)
                    for s in ss:
                        print(open_signal(s, c))
                else:
                    print("sin setup", bar_ts)
                st = load_state()
                st["range"] = snap.get("range")
                st["mtf"] = snap.get("mtf")
                st["last_bar"] = bar_ts
                save_state(st)
                heartbeat(extra={"positions": len(st.get("positions") or {}),
                                 "pending": len(st.get("pending") or {})})
                if args.once:
                    break
                time.sleep(max(args.loop or c["loop_seconds"], 15))
            except Exception as exc:
                print("loop error:", exc)
                if args.once:
                    return 1
                time.sleep(30)
    finally:
        heartbeat(loop=False)
        try:
            if PIDFILE.exists() and PIDFILE.read_text().strip() == str(os.getpid()):
                PIDFILE.unlink()
        except Exception:
            pass
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
