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
import csv
import datetime as dt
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
LEDGER = ROOT / "state" / "ledger57.csv"
ALERT_STATE = ROOT / "state" / "alerts57.json"
HFT_STATE = ROOT / "state" / "hft57.json"
HFT_TOUCHES = ROOT / "state" / "hft57_touches.csv"
MANUAL_CMD = ROOT / "state" / "manual_order.json"
MANUAL_RESULT = ROOT / "state" / "manual_result.json"
MANUAL_TTL_S = 120

LEDGER_COLS = [
    "ts_open", "ts_close", "side", "entry", "exit", "qty", "pnl", "reason",
    "r_mult", "risk_usd", "stop", "target", "rr", "cost_r", "level",
    "zone_from", "zone_to", "zone_score", "zone_buckets", "zone_tiers",
    "mtf_score", "mtf_state", "regime_bias", "distance_pct", "order_id", "source",
]


def load_env() -> None:
    # Prioridad: variables del proceso; después BOT57/.env; después el .env compartido de BOT55.
    for env in (ROOT / ".env", ROOT.parent / "BOT55" / ".env", ROOT.parent.parent / "BOT" / ".env"):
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


_FILTER_CACHE: dict = {}


def filters(symbol: str, ttl: float = 1800.0) -> dict:
    """Filtros del par, cacheados `ttl` segundos.

    `/fapi/v1/exchangeInfo` pesa ~1 MB y devuelve los ~800 símbolos; pedirlo en
    cada ciclo (y varias veces dentro del mismo ciclo) es la mayor parte del
    tiempo de red del bot. Los filtros de un par cambian como mucho una vez al
    día, así que 30 minutos es conservador.
    """
    now = time.time()
    hit = _FILTER_CACHE.get(symbol)
    if hit and now - hit[0] < ttl:
        return hit[1]
    # Se reutiliza el exchangeInfo público de BOT56.
    try:
        info = json.load(urllib.request.urlopen(
            "https://fapi.binance.com/fapi/v1/exchangeInfo", timeout=20))
        for s in info["symbols"]:
            if s["symbol"] == symbol:
                f = {x["filterType"]: x for x in s["filters"]}
                tick = float(f["PRICE_FILTER"]["tickSize"])
                step = float(f["LOT_SIZE"]["stepSize"])
                out = {"tick": tick, "step": step,
                       "price_dec": max(0, int(round(-math.log10(tick)))),
                       "qty_dec": max(0, int(round(-math.log10(step)))),
                       "min_qty": float(f["LOT_SIZE"]["minQty"]),
                       "min_notional": float(f.get("MIN_NOTIONAL", {}).get("notional", 5))}
                _FILTER_CACHE[symbol] = (now, out)
                return out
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


def tp_state(p: dict) -> str:
    """'live' | 'gone' | 'unknown' para el objetivo (límite en reposo o condicional)."""
    if p.get("tp_order_id"):
        try:
            got = order(p.get("symbol", "BTCUSDT"), p["tp_order_id"])
        except Exception as exc:
            msg = str(exc)
            if any(k in msg for k in ALGO_GONE):
                return "gone"
            print("tp_state desconocido:", p["tp_order_id"], msg[:120])
            return "unknown"
        return "live" if got.get("status") in ("NEW", "PARTIALLY_FILLED") else "gone"
    return algo_state(p.get("tp_id"))


def tp_alive(p: dict) -> bool:
    return tp_state(p) == "live"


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


ALGO_GONE = ("-2011", "-2013", "does not exist", "Unknown order", "Order does not exist")


def algo_state(aid) -> str:
    """'live' | 'gone' | 'unknown'.

    El venue responde -2013 "Order does not exist." a un algoId inexistente
    (medido en testnet el 2026-12-14). Un timeout o un 5xx NO es 'gone':
    tratarlo como ausencia repone un stop duplicado o cierra a mercado una
    posición que estaba bien protegida.
    """
    if not aid:
        return "gone"
    try:
        r = signed("GET", "/fapi/v1/algoOrder", {"algoId": aid})
    except Exception as exc:
        msg = str(exc)
        if any(k in msg for k in ALGO_GONE):
            return "gone"
        print("algo_state desconocido:", aid, msg[:120])
        return "unknown"
    alive = r.get("algoStatus") in ("NEW", "TRIGGERED") and int(r.get("triggerTime") or 0) == 0
    return "live" if alive else "gone"


def algo_exists(aid) -> bool:
    return algo_state(aid) == "live"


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
    # Guarda: si el exchange tiene posiciones abiertas que el estado no conoce
    # (live.json perdido o de otra cuenta), barrer cancelaría sus stops reales.
    try:
        live_pos = [x for x in (signed("GET", "/fapi/v2/positionRisk", {}) or [])
                    if abs(float(x.get("positionAmt") or 0)) > 0]
    except Exception as exc:
        print("sweep cancelado: no se pudo leer posiciones:", str(exc)[:120])
        return
    # La clave es (símbolo, lado): en hedge mode un LONG conocido y un SHORT
    # desconocido del mismo par son dos posiciones distintas, y comparar solo el
    # símbolo dejaba barrer el stop del SHORT.
    known = {(str(p.get("symbol") or ""), str(p.get("side") or nm))
             for nm, p in (st.get("positions") or {}).items()}
    huerfanas = [x for x in live_pos
                 if (x.get("symbol"), x.get("positionSide")) not in known]
    if huerfanas:
        print("sweep cancelado:", len(huerfanas), "posición(es) en el exchange que el estado no conoce:",
              [(x.get("symbol"), x.get("positionSide"), x.get("positionAmt")) for x in huerfanas])
        return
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


def log_hft_touches(sigs: list[dict]) -> None:
    """Registra cada setup (toque de pool) con el índice HFT vigente (A/B).

    Solo escribe CSV; no altera la lógica de entrada ni el estado del bot.
    """
    if not sigs:
        return
    try:
        hf: dict = {}
        if HFT_STATE.exists():
            hf = json.loads(HFT_STATE.read_text())
        nuevo = not HFT_TOUCHES.exists()
        ahora = int(time.time() * 1000)
        with HFT_TOUCHES.open("a", encoding="utf-8") as f:
            if nuevo:
                f.write("ts,bar_ts,lado,entry,stop,target,zone_from,zone_to,"
                        "zone_buckets,zone_score,zone_tier,hft_score,hft_state,"
                        "hft_bar_ts,sq_ratio,sq_up,sq_down,sq_peak_up\n")
            for s in sigs:
                z = s.get("zone") or {}
                sq = s.get("squeeze") or {}
                row = [
                    ahora, int(s.get("bar_ts") or 0), s.get("side_name"),
                    s.get("entry"), s.get("stop"), s.get("target"),
                    round(float(z.get("from") or 0), 2),
                    round(float(z.get("to") or 0), 2),
                    z.get("buckets", ""), z.get("score", ""), z.get("tier", ""),
                    hf.get("score", ""), hf.get("state", ""),
                    hf.get("bar_ts", ""),
                    sq.get("ratio", ""), sq.get("fuel_up", ""),
                    sq.get("fuel_dn", ""), sq.get("peak_up_pct", ""),
                ]
                f.write(",".join("" if x is None else str(x) for x in row) + "\n")
    except Exception as exc:  # noqa: BLE001
        print("hft toques aviso:", str(exc)[:120])


def heartbeat(loop: bool = True, extra: dict | None = None) -> None:
    """Prueba de vida del bucle: si el ts se queda viejo, el proceso murió."""
    try:
        HEARTBEAT.write_text(json.dumps({
            "ts": int(time.time() * 1000), "pid": os.getpid(), "loop": loop,
            **(extra or {})}, ensure_ascii=False), encoding="utf-8")
    except Exception:
        pass


def alert(msg: str, level: str = "info") -> None:
    """Aviso al móvil sin credenciales en el repo: webhook en config.json.

    Desactivado por defecto (`alerts.enabled=false`). Si JAGA pone la URL, se
    manda un POST JSON {"text": ...} — sirve para Telegram (sendMessage),
    Slack/Discord (content) o cualquier endpoint que reciba texto.
    """
    print(f"ALERTA[{level}] {msg}")
    a = (bot57.cfg().get("alerts") or {})
    url = str(a.get("webhook") or "").strip()
    if not a.get("enabled") or not url:
        return
    # Un aviso cada min_interval_s por tipo: no inundar si el bucle reintenta.
    now = time.time()
    try:
        hist = json.loads(ALERT_STATE.read_text(encoding="utf-8"))
    except Exception:
        hist = {}
    if now - float(hist.get(level) or 0) < float(a.get("min_interval_s", 300)):
        return
    hist[level] = now
    try:
        ALERT_STATE.write_text(json.dumps(hist), encoding="utf-8")
    except Exception:
        pass
    try:
        body = json.dumps({"text": f"BOT57 [{level}] {msg}"}).encode("utf-8")
        req = urllib.request.Request(url, data=body, headers={"Content-Type": "application/json"})
        urllib.request.urlopen(req, timeout=10).read()
    except Exception as exc:
        print("alerta no enviada:", str(exc)[:120])


def append_ledger(row: dict) -> None:
    """Una fila por operación con todo lo necesario para estratificar después.

    `state/operaciones.csv` se construyó a mano y no lo escribe ningún script:
    no es auditable. Este ledger sí nace del propio bot, en el punto exacto en
    que el exchange confirma el cierre, y guarda score/tier/zona/mtf — los
    campos que faltaban para poder atribuir el resultado (doc v2 · M4/E3).
    """
    try:
        LEDGER.parent.mkdir(parents=True, exist_ok=True)
        new = not LEDGER.exists() or LEDGER.stat().st_size == 0
        with open(LEDGER, "a", encoding="utf-8", newline="") as fh:
            w = csv.DictWriter(fh, fieldnames=LEDGER_COLS, extrasaction="ignore")
            if new:
                w.writeheader()
            w.writerow({k: row.get(k) for k in LEDGER_COLS})
    except Exception as exc:
        print("ledger aviso:", str(exc)[:120])


def _state_view(st: dict, c: dict) -> dict:
    """Adapta el estado live a la forma que espera bot57.can_open().

    En live no hay contadores: todo se deriva de `st['trades']`, que es lo
    único que sobrevive a un reinicio. Así el tope diario, el cooldown, la
    pérdida diaria y los cortacircuitos cuentan lo mismo que el paper.
    """
    now_ms = int(time.time() * 1000)
    day_start = now_ms - (now_ms % 86_400_000)
    now = dt.datetime.now(dt.timezone.utc)
    week_start = int((now - dt.timedelta(days=now.weekday()))
                     .replace(hour=0, minute=0, second=0, microsecond=0)
                     .timestamp() * 1000)
    trades = list(st.get("trades") or [])

    def ts_of(t: dict) -> int:
        return int(t.get("exit_ts") or t.get("ts") or 0)

    today = [t for t in trades if ts_of(t) >= day_start]
    week = [t for t in trades if ts_of(t) >= week_start]
    cd = {}
    for nm, sd in (("LONG", 1), ("SHORT", -1)):
        stamps = [ts_of(t) for t in trades if int(t.get("side") or 0) == sd]
        if stamps:
            cd[nm] = max(stamps) + int(c.get("cooldown_minutes", 30)) * 60_000
    rh = []
    for t in trades[-int(c.get("rolling_breaker_n", 30)) * 2:]:
        base = float(t.get("risk_usd") or 0)
        if base > 0:
            rh.append(float(t.get("pnl") or 0) / base)
    return {
        **st,
        "cooldowns": cd,
        "trades_today": len(today),
        "realized_today": sum(float(t.get("pnl") or 0) for t in today),
        "realized_week": sum(float(t.get("pnl") or 0) for t in week),
        "week": now.strftime("%G-W%V"),
        "day": now.strftime("%Y-%m-%d"),
        "r_history": rh,
    }


def can_open_live(st: dict, sig: dict, c: dict) -> tuple[bool, str]:
    ok, why = bot57.can_open(_state_view(st, c), sig, c)
    if not ok and why in ("rolling_breaker", "weekly_loss", "daily_loss"):
        alert(f"entrada bloqueada por {why}: {sig.get('side_name')}", level=why)
    return ok, why


class StateCorrupt(RuntimeError):
    """`live.json` existe pero no se puede leer como estado.

    Es una excepción normal, no `SystemExit`: el vigía (`watch57`) la captura y
    pone stops de emergencia en vez de morirse con el bucle.
    """


def load_state() -> dict:
    if STATE.exists():
        try:
            st = json.loads(STATE.read_text(encoding="utf-8"))
            if not isinstance(st, dict):
                raise ValueError("live.json no contiene un objeto")
        except Exception as exc:
            # Estado ilegible NO es estado vacío: con {} el barrido de huérfanos
            # cancelaría los stops reales y el bot olvidaría las posiciones
            # abiertas. El fichero NO se mueve: es la única prueba de qué había,
            # y el vigía lo necesita para reconciliar.
            raise StateCorrupt(
                f"live.json ilegible ({exc}); {STATE.name} se deja intacto. "
                "Reconciliar con --check antes de relanzar.") from exc
    else:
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
        # El estado se valida PRIMERO: un live.json ilegible es un fallo local y
        # debe salir 3 aunque falten claves o red (en un clon sin .env el orden
        # antiguo devolvía 2 y escondía el estado roto).
        st = load_state()
        key, _ = credentials()
        print("claves BOT57: presentes")
        print("base:", base())
        print("hedge mode:", mode())
        print("balance:", account())
        print("posiciones:", [(p["symbol"], p["positionSide"], p["positionAmt"]) for p in positions()])
        print("límites:", [(k, v.get("entry"), v.get("order_id")) for k, v in st.get("pending", {}).items()])
        if not mode():
            print("Para activar hedge SOLO en esta cuenta separada: python testnet57.py --enable-hedge")
        return 0
    except StateCorrupt as exc:
        # Estado ilegible: no es un error de red. Hay que reconciliar a mano.
        print("ESTADO ILEGIBLE:", exc)
        print("live.json NO se ha tocado. Reconciliar posiciones en el exchange antes de relanzar.")
        return 3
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
        "order_id": oid or None, "risk_usd": float(p.get("risk_usd") or 0),
    })
    st["trades"] = st["trades"][-200:]
    append_ledger(_ledger_row(p, side_name, entry, exit_px, qty, pnl, reason, oid, "bot"))
    alert(f"cierre {side_name} por {reason}: {pnl:+.2f} USDT", level="cierre")


def _ledger_row(p: dict, side_name: str, entry: float, exit_px: float, qty: float,
                pnl: float, reason: str, oid, source: str) -> dict:
    z = p.get("zone") or {}
    mtf = p.get("mtf") or {}
    rg = p.get("regime") or {}
    risk_base = float(p.get("risk_usd") or 0)
    zb = z.get("buckets")
    return {
        "ts_open": int(p.get("opened_ts") or p.get("created_ts") or 0),
        "ts_close": int(time.time() * 1000), "side": side_name,
        "entry": entry, "exit": round(float(exit_px or 0), 4), "qty": qty,
        "pnl": round(float(pnl or 0), 4), "reason": reason,
        "r_mult": round(float(pnl) / risk_base, 4) if risk_base else "",
        "risk_usd": risk_base or "", "stop": p.get("stop"), "target": p.get("target"),
        "rr": p.get("rr"), "cost_r": p.get("cost_r"), "level": p.get("level"),
        "zone_from": z.get("from"), "zone_to": z.get("to"), "zone_score": z.get("score"),
        "zone_buckets": (len(zb) if isinstance(zb, (list, tuple)) else int(zb or 0)),
        "zone_tiers": z.get("tiers"),
        "mtf_score": mtf.get("score"), "mtf_state": mtf.get("state"),
        "regime_bias": rg.get("bias"), "distance_pct": p.get("distance_pct"),
        "order_id": oid, "source": source,
    }


def _record_external(st: dict, side_name: str, p: dict) -> bool:
    """Reconstruye un cierre ejecutado por el stop/TP del exchange.

    Devuelve False si no hay fills con los que reconstruirlo: el que llama no
    debe borrar la posición, porque una operación que no llega al ledger no
    existe para la atribución.
    """
    start = int(p.get("opened_ts") or 0)
    if not start:
        return False
    try:
        fills = signed("GET", "/fapi/v1/userTrades", {
            "symbol": p.get("symbol", "BTCUSDT"), "startTime": max(0, start - 5000),
            "limit": 100})
    except Exception as exc:
        print("fills para conciliar:", str(exc)[:120])
        return False
    if not isinstance(fills, list):
        return False
    close_side = "SELL" if side_name == "LONG" else "BUY"
    rows = [x for x in fills
            if x.get("positionSide") == side_name and x.get("side") == close_side
            and int(x.get("time") or 0) >= start - 5000]
    if not rows:
        return False
    qty = sum(float(x.get("qty") or 0) for x in rows)
    if qty <= 0:
        return False
    exit_px = sum(float(x.get("price") or 0) * float(x.get("qty") or 0) for x in rows) / qty
    # Neto de comisiones: la fila del ledger se compara con el backtest, que ya
    # descuenta fee y slippage en los dos lados.
    fee = sum(float(x.get("commission") or 0) for x in rows)
    pnl = sum(float(x.get("realizedPnl") or 0) for x in rows) - fee
    entry = float(p.get("entry") or 0)
    side = 1 if side_name == "LONG" else -1
    stop_px, tgt_px = float(p.get("stop") or 0), float(p.get("target") or 0)
    if stop_px and ((side == 1 and exit_px <= stop_px * 1.001)
                    or (side == -1 and exit_px >= stop_px * 0.999)):
        reason = "stop"
    elif tgt_px and ((side == 1 and exit_px >= tgt_px * 0.999)
                     or (side == -1 and exit_px <= tgt_px * 1.001)):
        reason = "target"
    else:
        reason = "otro"          # cierre manual o liquidación: no es ni stop ni TP
    st.setdefault("trades", []).append({
        "ts": int(time.time() * 1000), "exit_ts": int(time.time() * 1000),
        "symbol": p.get("symbol", "BTCUSDT"), "side": side, "entry": entry,
        "exit": round(exit_px, 4), "qty": round(qty, 8), "pnl": round(pnl, 4),
        "fee": round(fee, 6), "reason": reason, "order_id": rows[-1].get("orderId"),
        "risk_usd": float(p.get("risk_usd") or 0),
    })
    st["trades"] = st["trades"][-200:]
    append_ledger(_ledger_row(p, side_name, entry, exit_px, qty, pnl, reason,
                              rows[-1].get("orderId"), "exchange"))
    print(f"CIERRE EXCHANGE {side_name} {entry} -> {exit_px:.2f} pnl={pnl:+.4f} fee={fee:.4f} ({reason})")
    alert(f"cierre {side_name} por {reason}: {pnl:+.2f} USDT", level="cierre")
    return True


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
    # Los niveles recalculados se escriben ANTES de colocar: `tp_place` lee
    # `p["target"]`, y con un target viejo el objetivo se colocaba invertido
    # (un LONG con TP por debajo del precio se cierra en el acto).
    p.update({"stop": stop, "target": target})
    # Idempotente: si ya hay stop/TP vivos no se duplican. Un segundo cierre del
    # mismo lado se rechaza con -2022 "ReduceOnly Order is rejected".
    if not (p.get("stop_id") and algo_exists(p["stop_id"])):
        try:
            stop_place(name, p, f, amt, stop, c)
        except Exception as exc:
            print(f"_protect {name}: fallo STOP qty={amt} stop={stop} :: {str(exc)[:140]}")
            raise
    if not tp_alive(p):
        try:
            tp_place(name, p, f, amt, c)
        except Exception as exc:
            print(f"_protect {name}: fallo TP qty={amt} target={target} stop_id={p.get('stop_id')} "
                  f"tp_id={p.get('tp_id')} tp_order_id={p.get('tp_order_id')} :: {str(exc)[:140]}")
            try:
                oo = signed("GET", "/fapi/v1/openOrders", {"symbol": p.get("symbol", "BTCUSDT")}) or []
                al = signed("GET", "/fapi/v1/openAlgoOrders", {}) or []
                print(f"   estado al fallar: openOrders={len(oo)} {[(o.get('side'), o.get('type'), o.get('positionSide'), o.get('origQty')) for o in oo]} "
                      f"algo={len(al)} {[(a.get('side'), a.get('orderType'), a.get('positionSide'), a.get('quantity')) for a in al]}")
            except Exception:  # noqa: BLE001
                pass
            raise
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
    # El tope diario, el cooldown, la pérdida diaria y los cortacircuitos se
    # aplicaban en paper y NO en live: por eso el 07-dic hubo 37 operaciones
    # con max_trades_day=4. Ahora manda el mismo can_open() sobre una vista
    # derivada de los trades cerrados.
    ok, why = can_open_live(st, sig, c)
    if not ok:
        print(f"SKIP {side_name} {why}")
        return {"status": "skip", "detail": why}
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
        "level": sig.get("level"), "risk_eff": sig.get("risk_eff"),
        "mtf": sig.get("mtf"), "regime": sig.get("regime"),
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
        # Si el STOP ya está vivo en el exchange, la posición NO está desnuda:
        # cerrar a mercado por un fallo del TP (p. ej. -2022 al intentar un
        # segundo cierre) convierte un error transitorio en una pérdida segura.
        # Se guarda el estado con el stop_id y se reintenta la protección en el
        # ciclo siguiente; solo se liquida si de verdad falta el stop.
        stop_vivo = bool(p.get("stop_id")) and algo_exists(p["stop_id"])
        if stop_vivo:
            print(f"protección parcial {name}: stop vivo, reintento TP; no cierro "
                  f"({str(exc)[:120]})")
            try:
                save_state(st)
            except Exception:  # noqa: BLE001
                pass
            if not p.get("partial_protect_alert"):
                alert(f"stop vivo en {name}, TP falló: reintento ({str(exc)[:80]})", level="warn")
                p["partial_protect_alert"] = True
            return False
        print("fill sin stop/tp, cerrando:", exc)
        if not p.get("no_stop_alerted"):
            alert(f"FILL SIN STOP en {name}: cierro a mercado ({str(exc)[:80]})", level="incidente")
            p["no_stop_alerted"] = True
        qty = abs(float(pos["positionAmt"]))
        # Solo se suelta de `pending` si el cierre se confirma. Con el `except: pass`
        # de antes, un cierre fallido se olvidaba: la posición seguía abierta, sin
        # stop y sin fila de ledger, y el barrido ya no la veía como propia.
        o = None
        try:
            o = _close(p["symbol"], name, qty, f)
        except Exception as exc2:
            print(f"POSICIÓN SIN STOP {name} ({qty:g}): el cierre de emergencia falló:", str(exc2)[:160])
        if o:
            st["pending"].pop(name, None)
            try:
                _record(st, name, p, float(o.get("avgPrice") or 0) or float(p.get("entry") or 0),
                        qty, "fill_sin_stop", o)
            except Exception as exc3:
                print("no se pudo anotar el cierre sin stop:", str(exc3)[:120])
        else:
            print(f"POSICIÓN SIN STOP {name}: queda en pending y se reintenta el próximo ciclo")
            if not p.get("no_stop_retry_alert"):
                alert(f"POSICIÓN SIN STOP en {name}: el cierre falló, reintento en el próximo ciclo",
                      level="incidente")
                p["no_stop_retry_alert"] = True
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
    alert(f"fill {name} {p['entry']} qty={p['qty']} stop={p['stop']} tp={p['target']}", level="fill")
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
    """Cancela un límite en reposo y solo lo olvida si no pudo llenarse.

    Un error al cancelar NO es una cancelación: `-2011` puede significar que la
    orden ya se llenó (y olvidarla deja la posición sin stop) y un timeout deja
    la orden viva. Ante cualquier error se consulta la orden: con ejecución se
    devuelve `False` para que `manage()` la promueva, y si no se puede saber, se
    reintenta el ciclo siguiente.

    Una cancelación con éxito tampoco basta: `DELETE /order` devuelve la orden
    cancelada y puede traer `executedQty > 0` (llenado parcial justo antes de
    cancelar). Manda el `executedQty`, no el estado: con ejecución se devuelve
    `False` y `manage()` la promueve con su stop.
    """
    p = st.get("pending", {}).get(name)
    if not p:
        return False
    try:
        r = signed("DELETE", "/fapi/v1/order", {"symbol": p["symbol"], "orderId": p["order_id"]})
    except Exception as exc:
        msg = str(exc)
        try:
            o = order(p["symbol"], p["order_id"])
        except Exception as exc2:
            print(f"RECALC cancel {name}: no se pudo confirmar ({msg[:80]} / {str(exc2)[:80]}); se reintenta")
            return False
        if float(o.get("executedQty") or 0) > 0:
            print(f"RECALC {name}: {o.get('executedQty')} ejecutado al cancelar; no se olvida")
            return False
        if (o.get("status") or "NEW") == "NEW":
            print(f"RECALC aviso cancel {name}: sigue viva ({msg[:80]})")
            return False
        print(f"RECALC {reason} {name}: ya no estaba viva ({o.get('status')})")
        st["pending"].pop(name, None)
        return True
    # Cancelada: manda la cantidad ejecutada, no el status. Un CANCELED con
    # executedQty > 0 es una posición abierta y sin stop si se olvida aquí.
    q = None
    if isinstance(r, dict) and "executedQty" in r:
        q = float(r.get("executedQty") or 0)
    else:
        try:
            q = float(order(p["symbol"], p["order_id"]).get("executedQty") or 0)
        except Exception as exc:
            print(f"RECALC {reason} {name}: cancelada sin executedQty legible ({str(exc)[:80]})")
            q = 0.0
    if q and q > 0:
        print(f"RECALC {reason} {name}: CANCELED con {q:g} ejecutado; no se olvida, manage() la promueve")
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
    """Un ciclo de gestión de pendientes y posiciones.

    El estado se guarda en `finally`: si el ciclo muere a la mitad (red, dato
    inesperado), lo ya anotado en el ledger no puede quedarse sin su reflejo en
    `live.json`, o la pasada siguiente concilia el mismo cierre otra vez y
    duplica la fila.
    """
    st = load_state()
    if not mode():
        print("HEDGE OFF: no se gestiona")
        return
    changed = False
    c = bot57.cfg()
    timeout_ms = int(c.get("limit_timeout_minutes", 30)) * 60_000
    now = int(time.time() * 1000)
    try:
        for name, p in list(st["pending"].items()):
            try:
                o = order(p["symbol"], p["order_id"])
            except Exception as exc:
                print("pending query:", name, str(exc)[:120])
                continue
            status = o.get("status")
            if status == "FILLED":
                if _promote(st, name, o):
                    # Guardar aquí: si no, en el `finally` no se escribe el
                    # stop_id/tp_order_id recién colocados y el ciclo siguiente
                    # vuelve a promover la misma orden (duplica stop y TP).
                    changed = True
                elif not position(name, p["symbol"]):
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
                if float(o.get("executedQty") or 0) > 0:
                    # Un límite puede morir DESPUÉS de llenar en parte: manda el
                    # executedQty, no el estado. Soltarlo aquí deja la posición
                    # abierta y sin stop.
                    if _promote(st, name, o):
                        changed = True
                    elif not position(name, p["symbol"]):
                        changed = _retire_filled(st, name, p, o) or changed
                    else:
                        print(f"LIMIT {name} {status} con {o.get('executedQty')} ejecutado "
                              "y sin promover; se reintenta")
                else:
                    st["pending"].pop(name, None)
                    changed = True
            elif now - int(p.get("expires_ts") or (int(p.get("created_ts") or now) + timeout_ms)) > 0:
                try:
                    signed("DELETE", "/fapi/v1/order", {"symbol": p["symbol"], "orderId": p["order_id"]})
                except Exception as exc:
                    print("cancel limit:", str(exc)[:120])
                # Tras el intento manda el estado real: una cancelación fallida no
                # autoriza a olvidar la orden, que puede llenarse y quedarse sin
                # stop porque ya salió de `pending`.
                try:
                    o2 = order(p["symbol"], p["order_id"])
                except Exception as exc:
                    print(f"LIMIT {name}: estado desconocido tras cancelar, se reintenta:", str(exc)[:120])
                    continue
                status2 = o2.get("status") or status
                qty2 = float(o2.get("executedQty") or 0)
                if qty2 > 0:
                    # CANCELED con executedQty > 0 es una posición abierta.
                    if _promote(st, name, o2):
                        changed = True
                    elif not position(name, p["symbol"]):
                        changed = _retire_filled(st, name, p, o2) or changed
                    else:
                        print(f"LIMIT {name} con {qty2} ejecutado y sin promover; se reintenta")
                elif status2 == "NEW":
                    print(f"LIMIT {name} sigue viva tras intentar cancelarla; se reintenta")
                else:
                    st["pending"].pop(name, None)
                    changed = True
                    print(f"LIMIT {name} cancelada por timeout")
        for name, p in list(st["positions"].items()):
            pos = position(name, p["symbol"])
            if not pos:
                # La posición la cerró el exchange (stop/TP disparado). Las órdenes
                # propias que quedaron vivas se cancelan aquí: si sobreviven, cuando
                # se abra la siguiente posición del mismo lado la cerrarán a un
                # precio que no le corresponde.
                _drop_protection(p)
                if _record_external(st, name, p):
                    st["positions"].pop(name, None)
                    changed = True
                else:
                    # Sin fills no hay fila en el ledger: se reintenta; a la tercera
                    # se suelta con aviso para que el bot no quede bloqueado.
                    p["reconcile_tries"] = int(p.get("reconcile_tries") or 0) + 1
                    changed = True
                    if p["reconcile_tries"] >= 3:
                        print(f"POSICION {name} cerrada y sin fills; se suelta sin registrar")
                        st["positions"].pop(name, None)
                    else:
                        print(f"POSICION {name} cerrada; sin fills para conciliar (intento {p['reconcile_tries']})")
                continue
            px = mark(p["symbol"])
            side = 1 if name == "LONG" else -1
            f = filters(p["symbol"])
            # Si el exchange perdió la condicional, se repone. Si no se pudo saber
            # (timeout / 5xx), no se toca nada este ciclo: reponer a ciegas deja dos
            # stops vivos y cerrar a mercado liquida una posición bien protegida.
            stop_state = algo_state(p.get("stop_id"))
            stop_hit = (side == 1 and px <= p["stop"]) or (side == -1 and px >= p["stop"])
            if stop_state == "unknown" and not stop_hit:
                print(f"STOP estado desconocido {name}; se reintenta el siguiente ciclo")
                continue
            if stop_state == "gone":
                try:
                    stop_place(name, p, f, abs(float(pos["positionAmt"])), float(p["stop"]), c)
                    print(f"STOP repuesto {name} {p['stop_id']}")
                except Exception as exc:
                    print("stop perdido y no se pudo reponer:", exc)
                    # Sin stop, la posición no se deja abierta: se cierra a mercado.
                    # Solo se suelta si el cierre se confirma y se registra.
                    try:
                        amt1 = abs(float(pos["positionAmt"]))
                        o1 = _close(p["symbol"], name, amt1, f)
                    except Exception as exc2:
                        print(f"SIN STOP {name}: el cierre también falló; se reintenta:",
                              str(exc2)[:120])
                        continue
                    tp_cancel(p)
                    _record(st, name, p, px, amt1, "sin_stop", o1)
                    st["positions"].pop(name, None)
                    changed = True
                    continue
            if str(c.get("tp_mode", "limit")).lower() == "limit" and p.get("tp_id") and not p.get("tp_order_id"):
                algo_cancel(p.get("tp_id"))      # migra el TP condicional a límite en reposo
                p.pop("tp_id", None)
                changed = True
            tp_state_now = tp_state(p)
            if tp_state_now == "gone":
                try:
                    tp_place(name, p, f, abs(float(pos["positionAmt"])), c)
                    print(f"TP repuesto {name} {p.get('tp_order_id') or p.get('tp_id')} ({c.get('tp_mode')})")
                    changed = True
                except Exception as exc:
                    print("TP perdido; queda el stop:", exc)
            if stop_hit:
                amt = abs(float(pos["positionAmt"]))
                try:
                    # Se cierra ANTES de cancelar: si el cierre falla, el stop del
                    # exchange sigue siendo la red. Cancelarlo primero deja la
                    # posición desnuda justo cuando algo va mal.
                    o = _close(p["symbol"], name, amt, f)
                except Exception as exc:
                    print(f"CIERRE {name} por stop falló; el stop sigue vivo:", str(exc)[:120])
                    continue
                tp_cancel(p)                     # que no quede un límite vivo sin posición
                algo_cancel(p.get("stop_id"))    # ya cerramos nosotros
                p.pop("stop_id", None)
                _record(st, name, p, px, amt, "stop", o)
                st["positions"].pop(name, None)
                changed = True
                continue
            # Cerrando por software solo si el TP del exchange ya no existe (red de seguridad).
            if tp_state_now == "gone" and ((side == 1 and px >= p["target"])
                                           or (side == -1 and px <= p["target"])):
                amt = abs(float(pos["positionAmt"]))
                try:
                    o = _close(p["symbol"], name, amt, f)
                except Exception as exc:
                    print(f"CIERRE {name} por objetivo falló; el stop sigue vivo:", str(exc)[:120])
                    continue
                tp_cancel(p)
                algo_cancel(p.get("stop_id"))
                p.pop("stop_id", None)
                _record(st, name, p, px, amt, "target", o)
                st["positions"].pop(name, None)
                changed = True
                continue

            # Parcial a `partial_at_r` según `partial_pct` de la config (0 = sin parcial).
            # Este bloque es la única implementación que corre en vivo: si no lee la
            # config, cambiar `partial_pct` en config.json no tiene ningún efecto.
            amt = abs(float(pos["positionAmt"]))
            part = _partial_qty(p, c, side, px, amt, f)
            if part:
                try:
                    o = _close(p["symbol"], name, part, f)
                    _record(st, name, p, px, part, "parcial", o)
                    time.sleep(0.5)
                    remain = abs(float(position(name, p["symbol"])["positionAmt"]))
                    algo_cancel(p.get("stop_id"))
                    tp_cancel(p)
                    p.update({"qty": remain, "stop": float(p["entry"]), "partial": True,
                              "partial_qty": part})
                    stop_place(name, p, f, remain, float(p["entry"]), c)
                    tp_place(name, p, f, remain, c)
                    print(f"PARCIAL {name} {part} a {px:.2f}; stop BE {p['stop']:.2f}")
                    changed = True
                except Exception as exc:
                    print("partial error:", exc)
                    # El parcial cerró algo pero no se pudo reponer la protección.
                    # Se cierra el resto ANTES de tocar las órdenes: si el cierre
                    # falla, el stop viejo sigue protegiendo la posición. Y no se
                    # suelta del estado sin cierre confirmado ni fila de ledger.
                    try:
                        amt2 = abs(float(position(name, p["symbol"])["positionAmt"]))
                        o2 = _close(p["symbol"], name, amt2, f)
                    except Exception as exc2:
                        print(f"PARCIAL {name}: el cierre de emergencia falló; la posición "
                              f"sigue con su stop:", str(exc2)[:120])
                        changed = True
                        continue
                    algo_cancel(p.get("stop_id"))
                    tp_cancel(p)
                    _record(st, name, p, px, amt2, "parcial_fallo", o2)
                    st["positions"].pop(name, None)
                    changed = True
                    continue
    finally:
        # Guardar aquí y no al final del cuerpo: un ciclo interrumpido no puede
        # dejar el ledger por delante del estado.
        if changed:
            try:
                save_state(st)
            except Exception as exc:
                print("save_state:", str(exc)[:120])


def _pos_amt(name: str, symbol: str) -> float:
    """Cantidad viva de una posición; 0 si no existe o no se puede leer."""
    try:
        row = position(name, symbol) or {}
        return abs(float(row.get("positionAmt") or 0))
    except Exception:
        return 0.0


def _partial_qty(p: dict, c: dict, side: int, px: float, amt: float, f: dict) -> float:
    """Cantidad a cerrar en el parcial; 0 si no toca.

    `partial_pct` 0 desactiva el parcial por completo: no se cierra nada ni se
    mueve el stop a break-even. Es la palanca que el backtest mide como
    diferencia entre −0,152 R y +0,062 R por operación.
    """
    part_pct = float(c.get("partial_pct") or 0.0)
    if part_pct <= 0 or p.get("partial") or amt <= 0:
        return 0.0
    entry = float(p["entry"])
    risk = abs(entry - float(p["stop"]))
    if risk <= 0:
        return 0.0
    trigger = entry + side * risk * float(c.get("partial_at_r") or 1.0)
    if not ((side == 1 and px >= trigger) or (side == -1 and px <= trigger)):
        return 0.0
    part = float(fq(amt * part_pct / 100.0, f))
    if part <= 0 or part < float(f["min_qty"]) or part * px < float(f["min_notional"]):
        return 0.0
    if part >= amt:          # un parcial que cierra todo no es un parcial
        return 0.0
    return part


def _manual_levels(side_name: str, entry: float, c: dict) -> tuple[float, float, str]:
    """Stop y objetivo de una entrada manual, con la misma lógica que el bot.

    Si el mapa 100x tiene una zona vigente para ese lado, se copian sus
    distancias relativas al precio de fill. Si no la hay, stop = `min_stop_pct`
    y objetivo a `min_rr` sobre ese stop. Nunca se abre nada sin stop: un
    stop de respaldo es lo que separa una posición de un incidente.
    """
    side_num = 1 if side_name == "LONG" else -1

    def coherent(entry: float, stop: float, target: float) -> bool:
        """Un LONG necesita stop<entry<target; un SHORT, target<entry<stop."""
        if side_num == 1:
            return stop < entry < target
        return target < entry < stop

    try:
        snap, ks = bot57.snapshot(c)
        for s in bot57.setups(snap, ks, c):
            # `setups()` devuelve `side` como entero (±1) y sin `side_num`:
            # sin normalizarlo, `_levels` interpretaría todo como SHORT.
            if str(s.get("side_name") or "").upper() != side_name:
                continue
            s = dict(s)
            s["side_num"] = side_num
            stop, target = _levels(s, entry)
            stop_pct = abs(stop - entry) / entry * 100
            if stop_pct <= float(c.get("max_stop_pct", 1.2)) and coherent(entry, stop, target):
                return stop, target, "pool"
    except Exception as exc:  # nunca bloquear la orden por un fallo del mapa
        print("manual levels aviso:", str(exc)[:140])
    stop_pct = min(max(float(c.get("min_stop_pct", 0.5)), 0.1),
                   float(c.get("max_stop_pct", 1.2)))
    stop = entry * (1 - side_num * stop_pct / 100)
    target = entry * (1 + side_num * stop_pct / 100 * float(c.get("min_rr", 2.0)))
    return stop, target, "pct"


def _manual_result(res: dict) -> None:
    try:
        MANUAL_RESULT.write_text(json.dumps(res, ensure_ascii=False, indent=1),
                                 encoding="utf-8")
    except Exception as exc:
        print("manual result aviso:", str(exc)[:120])


def _run_manual(cmd: dict, c: dict) -> dict:
    """Ejecuta un comando manual ya validado y devuelve el resultado."""
    kind = str(cmd.get("kind") or "open").lower()
    side_name = str(cmd.get("side") or "").upper()
    if side_name not in ("LONG", "SHORT"):
        raise RuntimeError(f"lado inválido: {side_name!r}")
    if not mode():
        raise RuntimeError("la cuenta no está en hedge mode (dualSidePosition)")
    symbol = c["symbol"]
    f = filters(symbol)

    if kind == "close":
        pos = position(side_name, symbol)
        if not pos or abs(float(pos.get("positionAmt") or 0)) < 1e-12:
            raise RuntimeError(f"no hay posición {side_name} abierta en {symbol}")
        amt = abs(float(pos["positionAmt"]))
        px = float(pos.get("entryPrice") or 0) or mark(symbol)
        st = load_state()
        p = (st.get("positions") or {}).get(side_name) or {
            "symbol": symbol, "side": side_name, "entry": px, "qty": amt,
            "stop": None, "target": None, "risk_usd": 0,
            "opened_ts": int(time.time() * 1000)}
        # Cerrar PRIMERO: si el cierre falla, el stop sigue protegiendo la posición.
        # Cancelar antes dejaba abierta una posición desnuda cuando el MARKET no salía.
        o = _close(symbol, side_name, amt, f)
        if p.get("stop_id") or p.get("tp_id") or p.get("tp_order_id"):
            _drop_protection(p)          # que no quede un stop vivo sin posición
        tp_cancel(p)
        _record(st, side_name, p, px, amt, "manual", o)
        st.get("positions", {}).pop(side_name, None)
        save_state(st)
        filled = float(o.get("avgPrice") or 0) or px
        return {"ok": True, "kind": "close", "side": side_name, "qty": amt,
                "entry": filled, "order_id": o.get("orderId"),
                "detail": f"{side_name} cerrado a mercado: {amt} @ {filled:.1f}"}

    # --- apertura a mercado ---
    if position(side_name, symbol):
        raise RuntimeError(f"ya hay una posición {side_name} abierta en {symbol}")
    notional = float(cmd.get("notional") or 0)
    if notional <= 0:
        raise RuntimeError("falta el tamaño en USDT")
    px_ref = mark(symbol)
    qty = fq(notional / px_ref, f)
    if float(qty) <= 0:
        raise RuntimeError("cantidad por debajo del stepSize del par")
    # El truncado al stepSize puede dejar el notional real justo por debajo del
    # mínimo del par (50 USDT pedidos → 0.001 BTC = 47.6): se sube un step.
    if float(qty) * px_ref < float(f["min_notional"]):
        qty = fq(float(qty) + float(f["step"]), f)
        if float(qty) * px_ref > float(c.get("max_notional_per_side", 500)) * 1.05:
            raise RuntimeError(f"notional por debajo del mínimo ({f['min_notional']} USDT)")
    if float(qty) * px_ref < float(f["min_notional"]):
        raise RuntimeError(f"notional por debajo del mínimo ({f['min_notional']} USDT)")
    st = load_state()
    # Un límite pendiente del mismo lado se cancelaría a sí mismo con la
    # entrada manual: se retira primero para no acabar con dos exposiciones.
    if side_name in (st.get("pending") or {}):
        _cancel_pending(st, side_name, "orden manual en el mismo lado")
        save_state(st)
    prepare(symbol, c)
    o = place({"symbol": symbol, "side": "BUY" if side_name == "LONG" else "SELL",
               "positionSide": side_name, "type": "MARKET",
               "quantity": qty, "newOrderRespType": "RESULT"})
    filled = float(o.get("executedQty") or 0) or float(qty)
    entry = float(o.get("avgPrice") or 0) or mark(symbol)
    stop, target, how = _manual_levels(side_name, entry, c)
    risk = abs(entry - stop) * filled
    st = load_state()
    p = {
        "symbol": symbol, "side": side_name, "side_num": 1 if side_name == "LONG" else -1,
        "qty": filled, "entry": entry, "stop": stop, "target": target,
        "risk_usd": round(risk, 4), "order_id": o.get("orderId"),
        "created_ts": int(time.time() * 1000),
        "opened_ts": int(o.get("updateTime") or time.time() * 1000),
        "status": "manual", "source": "manual",
        "zone": None, "target_zone": None, "level": entry,
        "rr": round(abs(target - entry) / max(abs(entry - stop), 1e-9), 2),
        "cost_r": None, "distance_pct": 0.0,
        "mtf": (st.get("mtf") or None), "regime": None, "partial": False,
    }
    st.setdefault("positions", {})[side_name] = p
    save_state(st)
    pos = position(side_name, symbol)
    if not pos:
        st = load_state()
        st.get("positions", {}).pop(side_name, None)
        save_state(st)
        raise RuntimeError("el exchange no reporta la posición tras el fill")
    try:
        _protect(side_name, p, pos, f)
        # Cinturón de seguridad: si los niveles quedasen invertidos (stop del
        # lado equivocado) la posición se cerraría sola en el exchange. Se
        # comprueba antes de dar la entrada por buena.
        lng = side_name == "LONG"
        if not ((p["stop"] < entry < p["target"]) if lng
                else (p["target"] < entry < p["stop"])):
            raise RuntimeError(f"niveles incoherentes: stop {p['stop']} · "
                               f"entrada {entry} · tp {p['target']}")
    except Exception as exc:
        print("manual sin protección, cerrando:", str(exc)[:160])
        qty = abs(float(pos["positionAmt"]))
        o = None
        try:
            o = _close(symbol, side_name, qty, f)
        except Exception as exc2:
            print(f"MANUAL {side_name}: el cierre de emergencia falló:", str(exc2)[:160])
        st = load_state()
        if o:
            _record(st, side_name, p, float(o.get("avgPrice") or 0) or entry, qty,
                    "manual_sin_stop", o)
            st.get("positions", {}).pop(side_name, None)
        else:
            # La posición sigue abierta y sin stop: no se puede olvidar. Se deja en
            # el estado para que manage() la vea y el vigía le ponga protección.
            st.setdefault("positions", {})[side_name] = p
            alert(f"POSICIÓN SIN STOP {side_name} tras apertura manual: cierre fallido",
                  level="incidente")
        save_state(st)
        if not o:
            raise RuntimeError(f"entrada sin stop y el cierre falló ({str(exc)[:100]}); "
                               f"la posición sigue abierta y sin protección")
        raise RuntimeError(f"entrada sin stop: cerrada a mercado ({str(exc)[:120]})")
    st = load_state()
    st.setdefault("positions", {})[side_name] = p
    save_state(st)
    print(f"MANUAL {side_name} {filled} @ {entry:.1f} stop={stop:.1f} tp={target:.1f} ({how})")
    return {"ok": True, "kind": "open", "side": side_name, "qty": filled,
            "entry": round(entry, 2), "stop": round(stop, 2), "target": round(target, 2),
            "risk_usd": round(risk, 2), "levels": how, "order_id": o.get("orderId"),
            "detail": f"{side_name} {filled} @ {entry:.1f} · stop {stop:.1f} · tp {target:.1f}"}


def process_manual(c: dict) -> None:
    """Lee el comando que dejó BOT DESK y lo ejecuta dentro de este proceso.

    La orden se manda desde el DESK pero la ejecuta el bucle: así la posición
    nace en `state/live.json` con stop y TP ya colocados en el exchange y
    `manage()` la sigue (parcial, cierre, ledger) como cualquier otra. Un
    comando con más de `MANUAL_TTL_S` se descarta: un botón pulsado con el
    bucle parado no debe disparar una orden minutos después.
    """
    if not MANUAL_CMD.exists():
        return
    try:
        cmd = json.loads(MANUAL_CMD.read_text(encoding="utf-8"))
    except Exception as exc:
        cmd = {}
        print("manual cmd ilegible:", str(exc)[:120])
    try:
        MANUAL_CMD.unlink()
    except OSError:
        pass
    res = {"id": str(cmd.get("id") or ""), "ts": int(time.time() * 1000),
           "kind": cmd.get("kind"), "side": cmd.get("side"),
           "notional": cmd.get("notional")}
    age = time.time() - float(cmd.get("ts") or 0) / 1000.0
    try:
        if not cmd or not res["id"]:
            raise RuntimeError("comando vacío")
        if age > MANUAL_TTL_S:
            raise RuntimeError(f"comando caducado ({age:.0f} s): se relanza desde el DESK")
        res.update(_run_manual(cmd, c))
    except Exception as exc:
        res.update({"ok": False, "detail": str(exc)[:240]})
        print("MANUAL ERROR:", res["detail"])
    _manual_result(res)
    alert(f"orden manual {res.get('side')}: {res.get('detail')}",
          level="fill" if res.get("ok") else "incidente")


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
        pos = position(name, p.get("symbol", symbol))
        if not pos:
            algo_cancel(p.get("stop_id"))
            tp_cancel(p)
            st["positions"].pop(name, None)
            continue
        qty = abs(float(pos.get("positionAmt") or 0))
        if qty <= 0:
            algo_cancel(p.get("stop_id"))
            tp_cancel(p)
            st["positions"].pop(name, None)
            continue
        try:
            # Cerrar antes de cancelar: si el MARKET falla, el stop sigue ahí y la
            # posición no se queda sin protección por un reset.
            o = _close(p.get("symbol", symbol), name, qty, f)
            px = float(o.get("avgPrice") or 0)
            if px <= 0:
                px = float(mark(p.get("symbol", symbol)) or p.get("entry") or 0)
            algo_cancel(p.get("stop_id"))
            tp_cancel(p)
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
    ap.add_argument("--manual-open", choices=["LONG", "SHORT"])
    ap.add_argument("--manual-close", choices=["LONG", "SHORT"])
    ap.add_argument("--manual-notional", type=float, default=100.0)
    args = ap.parse_args()
    if args.check:
        return check()
    if args.enable_hedge:
        return enable_hedge()
    if args.reset_entries:
        return reset_entries()
    c = bot57.cfg()
    if args.manual_open or args.manual_close:
        # Prueba desde consola del mismo camino que usa el botón del DESK.
        # Con el bucle vivo se usa el DESK (cola): dos escritores de live.json
        # a la vez se pisan.
        if not mode():
            print("La cuenta NO está en hedge mode. No se envían órdenes.")
            return 2
        cmd = {"id": f"cli-{int(time.time() * 1000)}", "ts": int(time.time() * 1000),
               "kind": "open" if args.manual_open else "close",
               "side": args.manual_open or args.manual_close,
               "notional": args.manual_notional}
        try:
            print(json.dumps(_run_manual(cmd, c), ensure_ascii=False, indent=1))
            return 0
        except Exception as exc:
            print("MANUAL ERROR:", str(exc)[:240])
            return 1
    if not mode():
        print("La cuenta NO está en hedge mode. No se envían órdenes.")
        return 2
    # Estado ilegible = no se arranca: el bucle no podría gestionar nada, cada
    # pasada fallaría y el barrido no debe ejecutarse a ciegas. El vigía pone el
    # stop de emergencia y el fichero se queda donde está, como prueba.
    try:
        st0 = load_state()
    except StateCorrupt as exc:
        print("NO ARRANCA:", exc)
        print("Reconciliar con --check. live.json se deja intacto.")
        return 3
    PIDFILE.parent.mkdir(parents=True, exist_ok=True)
    PIDFILE.write_text(str(os.getpid()), encoding="utf-8")
    print(f"ARRANQUE pid={os.getpid()} tp_mode={c.get('tp_mode')} "
          f"tp_working={c.get('tp_working_type')} stop_working={c.get('stop_working_type')}")
    try:
        sweep_orphans(st0)
    except Exception as exc:
        print("sweep aviso:", str(exc)[:150])
    heartbeat(extra={"tp_mode": c.get("tp_mode")})
    try:
        while True:
            try:
                try:
                    process_manual(c)
                except Exception as exc:
                    print("manual loop aviso:", str(exc)[:150])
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
                if fresh and bar_ts != int(st.get("last_bar", 0)):
                    log_hft_touches(fresh)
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
