#!/usr/bin/env python3
"""Vigía de BOT57 · relanza el bucle si el latido se enfría.

El 10-dic el bucle murió un minuto después de dejar una orden límite en el
exchange. La orden se llenó 8 minutos más tarde y la posición quedó 3 h 12 min
sin stop ni objetivo, mientras el precio cruzaba el objetivo sin nada que
ejecutara. Este proceso es el que evita que eso vuelva a durar horas.

    python watch57.py            # bucle, revisa cada 60 s
    python watch57.py --once     # una sola revisión (para probar)

Reglas:
  - latido más viejo que --stale (240 s) y pid muerto  -> relanza
  - si ya hay un relanzamiento en curso, espera --grace (120 s) antes de insistir
  - si el exchange tiene posición abierta y no hay stop ni objetivo, lo anota en
    el log (datos para auditar; la protección la pone el bucle al arrancar)
"""
from __future__ import annotations

import argparse
import json
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent
STATE = ROOT / "state"
HB = STATE / "heartbeat57.json"
LOG = STATE / "watch57.log"
PID = STATE / "testnet57.pid"
VBS = ROOT / "BOT57 TESTNET.vbs"
PKG_ROOT = ROOT.parent
WATCH_STATE = STATE / "watch57.json"


def log(msg: str) -> None:
    line = f"{time.strftime('%Y-%m-%d %H:%M:%S')} {msg}"
    STATE.mkdir(parents=True, exist_ok=True)
    with open(LOG, "a", encoding="utf-8") as fh:
        fh.write(line + "\n")
    print(line, flush=True)


def pid_alive(pid: int) -> bool:
    if not pid:
        return False
    try:
        out = subprocess.run(["tasklist", "/FI", f"PID eq {pid}", "/FO", "CSV", "/NH"],
                             capture_output=True, text=True, timeout=20).stdout
        return str(pid) in out
    except Exception:
        return False


def heartbeat() -> tuple[float, int]:
    try:
        hb = json.loads(HB.read_text(encoding="utf-8"))
        return time.time() - float(hb.get("ts", 0)) / 1000.0, int(hb.get("pid") or 0)
    except Exception:
        return 1e9, 0


def _estado_legible() -> tuple[bool, str]:
    """¿Se puede leer `state/live.json`? Devuelve (ok, motivo).

    Se comprueba parseando el JSON a mano y no importando `testnet57`: si ese
    import fallara por otra causa (una dependencia del repo ausente), el vigía
    tiene que seguir relanzando el bot, no quedarse quieto.
    """
    path = ROOT / "state" / "live.json"
    try:
        if not path.exists():
            return True, ""
        data = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(data, dict):
            return False, "live.json no contiene un objeto"
        return True, ""
    except Exception as exc:
        return False, str(exc)[:160]


def launch() -> bool:
    """Lanza el bot desprendido del árbol de este proceso (vía WMI)."""
    ok, why = _estado_legible()
    if not ok:
        # Relanzar con live.json ilegible es un bucle de arranques muertos: el
        # bot sale con código 3 en cada intento. Se avisa y se deja el fichero
        # donde está; la protección la pone protect() con plan de emergencia.
        log(f"NO relanzo: live.json ilegible ({why})")
        return False
    cmd = f'wscript.exe "{VBS}"'
    ps = ("Invoke-CimMethod -ClassName Win32_Process -MethodName Create "
          f"-Arguments @{{CommandLine='{cmd}'}} | Select-Object -ExpandProperty ReturnValue")
    try:
        out = subprocess.run(["powershell", "-NoProfile", "-Command", ps],
                             capture_output=True, text=True, timeout=60)
        return "0" in (out.stdout or "")
    except Exception as exc:
        log(f"error al lanzar: {str(exc)[:120]}")
        return False


def unprotected() -> str:
    """Posición abierta sin stop ni objetivo en el exchange (solo informa)."""
    try:
        sys.path.insert(0, str(ROOT))
        import testnet57 as t
        t.load_env()
        pos = [p for p in (t.positions() or []) if abs(float(p.get("positionAmt") or 0)) > 0]
        if not pos:
            return ""
        algos = t.signed("GET", "/fapi/v1/openAlgoOrders", {}) or []
        orders = t.signed("GET", "/fapi/v1/openOrders", {}) or []
        faltan = []
        for p in pos:
            side = p.get("positionSide")
            has_stop = any(a.get("positionSide") == side for a in algos)
            qty = abs(float(p.get("positionAmt") or 0))
            has_tp = any(o.get("positionSide") == side and abs(float(o.get("origQty") or 0) - qty) < 1e-9
                         for o in orders)
            if not has_stop or not has_tp:
                faltan.append(f"{side} sin{'stop' if not has_stop else ''}"
                              f"{'/' if not has_stop and not has_tp else ''}"
                              f"{'objetivo' if not has_tp else ''}")
        return "; ".join(faltan)
    except Exception:
        return ""


def _watch_state() -> dict:
    try:
        return json.loads(WATCH_STATE.read_text(encoding="utf-8"))
    except Exception:
        return {}


def _save_watch_state(d: dict) -> None:
    try:
        STATE.mkdir(parents=True, exist_ok=True)
        WATCH_STATE.write_text(json.dumps(d, indent=1), encoding="utf-8")
    except Exception:
        pass


def _mark(side: str) -> dict:
    """Cuenta ciclos consecutivos del mismo lado sin stop; devuelve {n, since}."""
    d = _watch_state()
    e = d.get("unprotected", {}).get(side)
    if not e:
        e = d.setdefault("unprotected", {}).setdefault(side, {"n": 0, "since": time.time()})
    e["n"] = int(e.get("n") or 0) + 1
    _save_watch_state(d)
    return e


def _clear(side: str) -> None:
    d = _watch_state()
    if d.get("unprotected", {}).pop(side, None) is not None:
        _save_watch_state(d)


def protect(dry: bool = False, force: bool = False) -> str:
    """Pone el stop/TP que falte en el exchange aunque el bucle esté muerto.

    El 10-dic la posición quedó 3 h 12 min sin stop porque `manage()` murió y
    nada más miraba la cuenta. Aquí el vigía actúa por su cuenta:

      - posición con stop vivo           -> nada
      - posición sin stop                -> repone el plan del estado o, si no
                                            hay plan, un stop de emergencia a
                                            `max_stop_pct` con TP a 2R
      - 3 intentos fallidos seguidos     -> cierra a mercado y avisa

    Solo actúa al segundo ciclo seguido del mismo lado (o con --force): así no
    compite con un bucle vivo, que protege en el mismo segundo del fill. Las
    órdenes que coloca se anotan en state/live.json para que `sweep_orphans`
    no las cancele al arrancar como huérfanas.
    """
    sys.path.insert(0, str(ROOT))
    sys.path.insert(0, str(PKG_ROOT))
    import testnet57 as t

    t.load_env()
    c = t.bot57.cfg()
    try:
        pos = [x for x in (t.positions() or []) if abs(float(x.get("positionAmt") or 0)) > 0]
    except Exception as exc:
        log(f"protector: no se pudo leer posiciones: {str(exc)[:120]}")
        return ""
    if not pos:
        for side in list((_watch_state().get("unprotected") or {})):
            _clear(side)
        return ""
    try:
        algos = t.signed("GET", "/fapi/v1/openAlgoOrders", {}) or []
    except Exception as exc:
        log(f"protector: no se pudieron leer las condicionales: {str(exc)[:120]}")
        return ""
    try:
        st = t.load_state()
        estado_ok = True
    except Exception as exc:
        # `live.json` ilegible no puede dejar al vigía de brazos cruzados: usa el
        # plan de emergencia (max_stop_pct, TP a 2R) y NO escribe el estado, que
        # es la única prueba de qué había antes del fallo.
        st = {"positions": {}, "pending": {}}
        estado_ok = False
        log(f"protector: estado ilegible ({str(exc)[:140]}); plan de emergencia, "
            "live.json se deja intacto")
    acts = []
    for row in pos:
        side = row.get("positionSide") or "BOTH"
        amt = abs(float(row.get("positionAmt") or 0))
        entry = float(row.get("entryPrice") or 0)
        stops = [a for a in algos if a.get("positionSide") == side
                 and str(a.get("type") or "").upper().startswith("STOP")]
        p = (st.get("positions") or {}).get(side)
        if stops:
            _clear(side)
            if not p:
                acts.append(f"{side}: stop vivo pero sin plan en el estado (el bucle lo "
                            f"adoptará al arrancar)")
            continue
        e = _mark(side)
        if not force and dry is False and int(e["n"]) < 2 and time.time() - float(e["since"]) < 60:
            acts.append(f"{side}: sin stop, primer aviso (ciclo {e['n']})")
            continue
        if p and p.get("stop"):
            stop, target = t._levels(p, entry)
            origen = "plan"
        else:
            pct = float(c.get("max_stop_pct", 1.2)) / 100.0
            sgn = 1 if float(row.get("positionAmt") or 0) > 0 else -1
            stop = entry * (1 - sgn * pct)
            target = entry + sgn * 2 * abs(entry - stop)
            p = {"symbol": c["symbol"], "side": side, "side_num": sgn, "entry": entry,
                 "stop": stop, "target": target, "qty": amt,
                 "risk_usd": round(amt * abs(entry - stop), 4),
                 "opened_ts": int(time.time() * 1000)}
            origen = "emergencia"
        msg = (f"{side} qty={amt:g} entry={entry:.2f} stop={stop:.2f} "
               f"tp={target:.2f} rr={abs(target-entry)/max(abs(entry-stop),1e-9):.2f} ({origen})")
        if dry:
            acts.append("DRY " + msg)
            continue
        try:
            f = t.filters(c["symbol"])
            if not p.get("stop_id") or not t.algo_exists(p["stop_id"]):
                t.stop_place(side, p, f, amt, stop, c)
            if not t.tp_alive(p):
                t.tp_place(side, p, f, amt, c)
        except Exception as exc:
            log(f"protector FALLO {msg}: {str(exc)[:140]} (intento {e['n']}/3)")
            if int(e["n"]) >= 3:
                try:
                    t.tp_cancel(p)
                    t.algo_cancel(p.get("stop_id"))
                    t._close(c["symbol"], side, amt, t.filters(c["symbol"]))
                    log(f"protector: 3 fallos, {side} cerrado a mercado")
                    t.alert(f"protector cerró {side} a mercado: no se pudo poner stop",
                            level="incidente")
                    (st.get("positions") or {}).pop(side, None)
                    _clear(side)
                except Exception as exc2:
                    log(f"protector: el cierre de emergencia también falló: {str(exc2)[:120]}")
            acts.append(f"{side}: FALLO al proteger ({str(exc)[:60]})")
            continue
        _clear(side)
        p.update({"stop": stop, "target": target, "qty": amt, "entry": entry,
                  "side_num": 1 if float(row.get("positionAmt") or 0) > 0 else -1})
        st.setdefault("positions", {})[side] = p
        acts.append(msg)
        log(f"protector colocó protección: {msg} stop_id={p.get('stop_id')} "
            f"tp={p.get('tp_order_id') or p.get('tp_id')}")
        t.alert(f"protector puso stop a {side} en {stop:.2f} ({origen})", level="incidente")
    if acts and not dry:
        if estado_ok:
            t.save_state(st)
        else:
            log("protector: no se guarda el estado (live.json ilegible); "
                "las órdenes colocadas quedan visibles en el exchange")
    return "; ".join(acts)


def hold_awake() -> bool:
    """Pide a Windows que no se duerma mientras el vigía esté vivo.

    SetThreadExecutionState(ES_CONTINUOUS | ES_SYSTEM_REQUIRED) bloquea la
    suspensión por inactividad. No frena un "Suspender" del menú de inicio ni el
    cierre de tapa, pero sí el que el equipo se duerma solo mientras nadie lo
    toca — que es justo lo que pasó el 10-dic a las 14:58.
    """
    try:
        import ctypes
        ES_CONTINUOUS, ES_SYSTEM_REQUIRED = 0x80000000, 0x00000001
        return bool(ctypes.windll.kernel32.SetThreadExecutionState(
            ES_CONTINUOUS | ES_SYSTEM_REQUIRED))
    except Exception:
        return False


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--stale", type=float, default=150.0, help="segundos de latido para considerar muerto")
    ap.add_argument("--grace", type=float, default=120.0, help="espera tras relanzar antes de insistir")
    ap.add_argument("--interval", type=float, default=60.0)
    ap.add_argument("--once", action="store_true")
    ap.add_argument("--no-protect", action="store_true", help="solo vigila, no pone stops")
    ap.add_argument("--protect-now", action="store_true", help="protege ya, sin esperar 2 ciclos")
    ap.add_argument("--protect-dry", action="store_true", help="informa de lo que pondría")
    args = ap.parse_args()
    age, pid = heartbeat()
    log(f"vigía arrancado · latido {age:.0f}s · pid {pid} · vivo {pid_alive(pid)} · "
        f"equipo despierto: {hold_awake()}")
    last_launch = 0.0
    warned = ""
    while True:
        age, pid = heartbeat()
        alive = pid_alive(pid)
        if age > args.stale and not alive:
            if time.time() - last_launch >= args.grace:
                ok = launch()
                last_launch = time.time()
                log(f"latido de {age:.0f}s y pid {pid} muerto → relanzado {ok}")
            else:
                log(f"sin latido ({age:.0f}s); relanzamiento reciente, espero")
        else:
            if age > args.stale:
                log(f"aviso: latido de {age:.0f}s pero pid {pid} sigue vivo (¿bucle colgado?)")
        u = unprotected()
        if u and u != warned:
            log(f"ALERTA posición sin protección en el exchange: {u}")
            warned = u
        elif not u:
            warned = ""
        if not args.no_protect:
            try:
                r = protect(dry=args.protect_dry, force=args.protect_now)
                if r:
                    log(f"protector: {r}")
            except Exception as exc:
                log(f"protector error: {str(exc)[:150]}")
        if args.once:
            return 0
        time.sleep(args.interval)


if __name__ == "__main__":
    raise SystemExit(main())
