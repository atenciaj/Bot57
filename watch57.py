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
WSCRIPT = r"C:\Windows\System32\wscript.exe"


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


def launch() -> bool:
    """Lanza el bot desprendido del árbol de este proceso (vía WMI)."""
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
        if args.once:
            return 0
        time.sleep(args.interval)


if __name__ == "__main__":
    raise SystemExit(main())
