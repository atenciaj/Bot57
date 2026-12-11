#!/usr/bin/env python3
"""Colector de liquidaciones ejecutadas · solo lectura, sin llaves.

Fuentes (públicas):
    okx       wss://ws.okx.com:8443/ws/v5/public  canal liquidation-orders (SWAP)
    binance   wss://fstream.binance.com/ws/!forceOrder@arr
    both      las dos a la vez (cada fila lleva su venue)

Normaliza a: ts (ms), symbol (BTCUSDT), side (SELL = se liquidó un LONG),
price, qty (monedas, no contratos), notional (USD).

    python colector57.py --minutes 3         # prueba corta
    python colector57.py                     # indefinido (Ctrl+C)
    python colector57.py --stats --horas 24  # resumen de la base, sin red
"""
from __future__ import annotations

import argparse
import asyncio
import datetime as dt
import hashlib
import json
import os
import sqlite3
import time
import urllib.parse
import urllib.request
from pathlib import Path

import websockets

ROOT = Path(__file__).resolve().parent
STATE = ROOT / "state"
OKX_WS = "wss://ws.okx.com:8443/ws/v5/public"
BN_WS = "wss://fstream.binance.com/ws/!forceOrder@arr"
UA = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64)"}

DDL = """
create table if not exists liquidaciones (
    id       text primary key,
    ts       integer not null,
    symbol   text    not null,
    side     text    not null,
    price    real    not null,
    qty      real    not null,
    notional real    not null,
    raw      text,
    venue    text not null default 'binance'
);
create index if not exists ix_liq_ts on liquidaciones(ts);
create index if not exists ix_liq_sym on liquidaciones(symbol, ts);
"""
COLS = "(id, ts, symbol, side, price, qty, notional, raw, venue)"


def log(msg: str) -> None:
    print(f"{dt.datetime.now():%H:%M:%S} {msg}", flush=True)


def env_load() -> None:
    for p in (ROOT / ".env", ROOT.parent.parent / "BOT" / ".env"):
        if not p.exists():
            continue
        for line in p.read_text(encoding="utf-8", errors="ignore").splitlines():
            line = line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            k, v = line.split("=", 1)
            if k.startswith("TELEGRAM_") and not os.environ.get(k.strip()):
                os.environ[k.strip()] = v.strip()


def tg(text: str) -> bool:
    token, chat = os.environ.get("TELEGRAM_BOT_TOKEN"), os.environ.get("TELEGRAM_CHAT_ID")
    if not token or not chat:
        return False
    data = urllib.parse.urlencode({"chat_id": chat, "text": text,
                                  "disable_web_page_preview": "true"}).encode()
    try:
        req = urllib.request.Request(f"https://api.telegram.org/bot{token}/sendMessage", data=data)
        with urllib.request.urlopen(req, timeout=15) as r:
            return bool(json.load(r).get("ok"))
    except Exception:  # noqa: BLE001
        return False


def open_db(path: Path) -> sqlite3.Connection:
    path.parent.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(path, timeout=30)
    con.execute("pragma journal_mode=wal")
    con.execute("pragma synchronous=normal")
    con.execute("pragma busy_timeout=30000")
    con.executescript(DDL)
    cols = {r[1] for r in con.execute("pragma table_info(liquidaciones)")}
    if "venue" not in cols:
        con.execute("alter table liquidaciones add column venue text not null default 'binance'")
    con.commit()
    return con


# --------------------------------------------------------------- instrumentos OKX
def okx_contracts(refresh_days: float = 7.0) -> dict[str, float]:
    """instId → tamaño de contrato en monedas (ctVal). Cacheado en state/."""
    cache = STATE / "okx_instruments.json"
    if cache.exists() and (time.time() - cache.stat().st_mtime) < refresh_days * 86400:
        try:
            return json.loads(cache.read_text(encoding="utf-8"))
        except json.JSONDecodeError:
            pass
    url = "https://www.okx.com/api/v5/public/instruments?instType=SWAP"
    try:
        req = urllib.request.Request(url, headers=UA)
        with urllib.request.urlopen(req, timeout=20) as r:
            data = json.load(r)["data"]
        ct = {x["instId"]: float(x["ctVal"]) for x in data if x.get("ctVal")}
        cache.write_text(json.dumps(ct), encoding="utf-8")
        return ct
    except Exception as exc:  # noqa: BLE001
        log(f"aviso: sin ctVal de OKX ({type(exc).__name__}); qty en contratos")
        return {}


def sym_of(inst_id: str) -> str:
    """BTC-USDT-SWAP → BTCUSDT"""
    return inst_id.replace("-SWAP", "").replace("-", "")


# --------------------------------------------------------------------- parsers
def parse_binance(msg: dict) -> dict | None:
    if msg.get("e") != "forceOrder":
        return None
    o = msg.get("o") or {}
    sym, side = o.get("s"), o.get("S")
    px, qty = o.get("ap") or o.get("p"), o.get("z") or o.get("l") or o.get("q")
    ts = o.get("T") or msg.get("E")
    if not (sym and side in ("BUY", "SELL") and px and qty and ts):
        return None
    try:
        px, qty, ts = float(px), float(qty), int(ts)
    except (TypeError, ValueError):
        return None
    if px <= 0 or qty <= 0:
        return None
    rid = hashlib.sha1(f"bn|{sym}|{ts}|{side}|{px}|{qty}".encode()).hexdigest()[:20]
    return {"id": rid, "ts": ts, "symbol": sym, "side": side, "price": px, "qty": qty,
            "notional": px * qty, "venue": "binance",
            "raw": json.dumps(o, separators=(",", ":"))}


def parse_okx(msg: dict, ct: dict[str, float]) -> list[dict]:
    """Una notificación OKX trae varios `details`; devuelve 0..n filas."""
    arg = msg.get("arg") or {}
    if arg.get("channel") != "liquidation-orders":
        return []
    out = []
    for d in msg.get("data") or []:
        inst = d.get("instId") or ""
        if not inst.endswith("-USDT-SWAP"):
            continue
        cv = ct.get(inst, 1.0)
        for x in d.get("details") or []:
            try:
                px = float(x["bkPx"])
                sz = float(x["sz"])
                ts = int(x["ts"])
            except (KeyError, TypeError, ValueError):
                continue
            pos = (x.get("posSide") or "").lower()
            if pos in ("long", "short"):
                side = "SELL" if pos == "long" else "BUY"
            else:
                side = "SELL" if (x.get("side") or "").lower() == "sell" else "BUY"
            qty = sz * cv
            if px <= 0 or qty <= 0:
                continue
            rid = hashlib.sha1(f"okx|{inst}|{ts}|{side}|{px}|{sz}".encode()).hexdigest()[:20]
            out.append({"id": rid, "ts": ts, "symbol": sym_of(inst), "side": side,
                        "price": px, "qty": qty, "notional": px * qty, "venue": "okx",
                        "raw": json.dumps(x, separators=(",", ":"))})
    return out


# ---------------------------------------------------------------------- rollup
class Rollup:
    """Ventana móvil: cuánto, de qué lado y en qué símbolos."""

    def __init__(self, seconds: int = 60) -> None:
        self.win = seconds
        self.t0 = time.time()
        self.n = 0
        self.usd = 0.0
        self.long = 0.0
        self.short = 0.0
        self.syms: dict[str, float] = {}
        self.last: dict = {}

    def add(self, row: dict) -> None:
        self.n += 1
        self.usd += row["notional"]
        if row["side"] == "SELL":
            self.long += row["notional"]
        else:
            self.short += row["notional"]
        self.syms[row["symbol"]] = self.syms.get(row["symbol"], 0.0) + row["notional"]

    def flush(self) -> str | None:
        if time.time() - self.t0 < self.win:
            return None
        if not self.n:
            self.t0 = time.time()
            return None
        top = sorted(self.syms.items(), key=lambda kv: -kv[1])[:3]
        linea = (f"{self.n:4d} liq · ${self.usd/1000:8.1f}k · "
                 f"longs ${self.long/1000:.1f}k / shorts ${self.short/1000:.1f}k · "
                 + " · ".join(f"{s} ${v/1000:.1f}k" for s, v in top))
        self.last = {"n": self.n, "usd": self.usd, "long": self.long,
                     "short": self.short, "top": top}
        self.t0, self.n, self.usd, self.long, self.short, self.syms = (
            time.time(), 0, 0.0, 0.0, 0.0, {})
        return linea


# ------------------------------------------------------------------- ingestion
class Sink:
    def __init__(self, db: sqlite3.Connection, roll: Rollup, symbols: set[str],
                 alert_usd: float, alert_n: int, win: int) -> None:
        self.db, self.roll = db, roll
        self.symbols, self.alert_usd, self.alert_n, self.win = symbols, alert_usd, alert_n, win
        self.buf: list[tuple] = []
        self.last_flush = time.time()
        self.n_total = 0

    def push(self, row: dict) -> None:
        if self.symbols and row["symbol"] not in self.symbols:
            return
        self.buf.append((row["id"], row["ts"], row["symbol"], row["side"], row["price"],
                         row["qty"], row["notional"], row["raw"], row["venue"]))
        self.roll.add(row)
        self.n_total += 1
        if row["notional"] >= 50_000:
            log(f"  {row['venue']:7s} {row['symbol']:10s} "
                f"{'LONG' if row['side'] == 'SELL' else 'SHORT':5s} "
                f"${row['notional']/1000:7.1f}k @ {row['price']:,.4f}")

    def tick(self) -> None:
        if self.buf and (len(self.buf) >= 25 or time.time() - self.last_flush >= 2):
            self.db.executemany(f"insert or ignore into liquidaciones {COLS} values "
                                "(?,?,?,?,?,?,?,?,?)", self.buf)
            self.db.commit()
            self.buf.clear()
            self.last_flush = time.time()
        linea = self.roll.flush()
        if not linea:
            return
        log(linea)
        snap = self.roll.last
        if snap["usd"] >= self.alert_usd and snap["n"] >= self.alert_n:
            top = ", ".join(f"{s} ${v/1000:.0f}k" for s, v in snap["top"])
            txt = (f"⚡ Cascada de liquidaciones\n{snap['n']} órdenes · "
                   f"${snap['usd']/1e6:.2f}M en {self.win}s\n"
                   f"longs ${snap['long']/1e6:.2f}M · shorts ${snap['short']/1e6:.2f}M\n{top}")
            log("  ALERTA → Telegram" if tg(txt) else "  ALERTA (sin Telegram configurado)")

    def close(self) -> None:
        if self.buf:
            self.db.executemany(f"insert or ignore into liquidaciones {COLS} values "
                                "(?,?,?,?,?,?,?,?,?)", self.buf)
            self.db.commit()
            self.buf.clear()


async def feed_okx(sink: Sink, stop_at: float) -> None:
    ct = okx_contracts()
    attempts = 0
    while time.time() < stop_at:
        try:
            async with websockets.connect(OKX_WS, ping_interval=20, close_timeout=5,
                                          max_queue=4000) as ws:
                await ws.send(json.dumps({"op": "subscribe", "args": [
                    {"channel": "liquidation-orders", "instType": "SWAP"}]}))
                log(f"conectado a OKX · liquidation-orders SWAP · {len(ct)} contratos con ctVal")
                attempts, last_ping, idle = 0, time.time(), 0.0
                while time.time() < stop_at:
                    try:
                        raw = await asyncio.wait_for(ws.recv(), timeout=1.0)
                    except asyncio.TimeoutError:
                        raw = None
                    if raw is None:
                        if time.time() - last_ping > 15:      # OKX exige ping aplicativo
                            await ws.send("ping")
                            last_ping, idle = time.time(), 0.0
                        idle += 1.0
                        if idle >= 120:
                            raise RuntimeError("120 s sin datos de OKX")
                    else:
                        idle = 0.0
                        if raw == "pong":
                            continue
                        try:
                            msg = json.loads(raw)
                        except json.JSONDecodeError:
                            continue
                        if msg.get("event"):
                            if msg["event"] == "error":
                                log(f"  OKX error: {msg}")
                            continue
                        for ev in (msg if isinstance(msg, list) else [msg]):
                            for row in parse_okx(ev, ct):
                                sink.push(row)
                    sink.tick()
        except Exception as exc:  # noqa: BLE001
            attempts += 1
            espera = min(30, 2 ** attempts)
            log(f"OKX desconectado ({type(exc).__name__}: {exc}) · reintento en {espera}s")
            await asyncio.sleep(espera)


async def feed_binance(sink: Sink, stop_at: float) -> None:
    attempts, idle = 0, 0.0
    while time.time() < stop_at:
        try:
            async with websockets.connect(BN_WS, ping_interval=20, close_timeout=5,
                                          max_queue=4000) as ws:
                log("conectado a Binance · !forceOrder@arr")
                attempts, idle = 0, 0.0
                while time.time() < stop_at:
                    try:
                        raw = await asyncio.wait_for(ws.recv(), timeout=1.0)
                    except asyncio.TimeoutError:
                        raw = None
                    if raw is None:
                        idle += 1.0
                        if idle == 60:
                            log("  aviso: 60 s sin eventos de Binance (feed mudo)")
                        if idle >= 180:
                            raise RuntimeError("180 s sin eventos de Binance")
                    else:
                        idle = 0.0
                        msg = json.loads(raw)
                        for ev in (msg if isinstance(msg, list) else [msg]):
                            row = parse_binance(ev)
                            if row:
                                sink.push(row)
                    sink.tick()
        except Exception as exc:  # noqa: BLE001
            attempts += 1
            espera = min(30, 2 ** attempts)
            log(f"Binance desconectado ({type(exc).__name__}: {exc}) · reintento en {espera}s")
            await asyncio.sleep(espera)


async def run(db: sqlite3.Connection, minutes: float, alert_usd: float, alert_n: int,
              symbols: set[str], win: int, venue: str) -> Sink:
    sink = Sink(db, Rollup(win), symbols, alert_usd, alert_n, win)
    stop_at = time.time() + minutes * 60 if minutes > 0 else float("inf")
    tareas = []
    if venue in ("okx", "both"):
        tareas.append(feed_okx(sink, stop_at))
    if venue in ("binance", "both"):
        tareas.append(feed_binance(sink, stop_at))
    await asyncio.gather(*tareas)
    sink.close()
    return sink


def stats(db: sqlite3.Connection, horas: int = 24) -> None:
    cut = int((time.time() - horas * 3600) * 1000)
    tot = db.execute("select count(*), coalesce(sum(notional),0) from liquidaciones where ts >= ?",
                     (cut,)).fetchone()
    print(f"\nventana {horas} h · {tot[0]} liquidaciones · ${tot[1]/1e6:.2f}M")
    print(f"{'símbolo':12s}{'n':>6s}{'USD':>14s}{'longs%':>8s}")
    for s, n, usd, lng in db.execute(
            "select symbol, count(*), sum(notional), "
            "100.0*sum(case when side='SELL' then notional else 0 end)/sum(notional) "
            "from liquidaciones where ts >= ? group by symbol order by 3 desc limit 10", (cut,)):
        print(f"{s:12s}{n:6d}{usd:14,.0f}{lng:8.1f}")
    for v, n, usd in db.execute(
            "select venue, count(*), sum(notional) from liquidaciones where ts >= ? "
            "group by venue", (cut,)):
        print(f"venue {v}: {n} filas · ${usd/1e6:.2f}M")
    fila = db.execute("select min(ts), max(ts) from liquidaciones").fetchone()
    if fila[0]:
        a = dt.datetime.fromtimestamp(fila[0] / 1000, dt.timezone.utc)
        b = dt.datetime.fromtimestamp(fila[1] / 1000, dt.timezone.utc)
        print(f"rango en base: {a:%Y-%m-%d %H:%M} → {b:%Y-%m-%d %H:%M} UTC")


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--minutes", type=float, default=0, help="0 = indefinido")
    ap.add_argument("--venue", default="okx", choices=["okx", "binance", "both"])
    ap.add_argument("--db", default=str(STATE / "liquidaciones.db"))
    ap.add_argument("--alert-usd", type=float, default=3_000_000, help="USD en la ventana para alertar")
    ap.add_argument("--alert-n", type=int, default=10)
    ap.add_argument("--window", type=int, default=60, help="segundos por rollup")
    ap.add_argument("--symbols", default="", help="filtro: BTCUSDT,ETHUSDT (vacío = todos)")
    ap.add_argument("--stats", action="store_true")
    ap.add_argument("--horas", type=int, default=24)
    args = ap.parse_args()
    env_load()
    db = open_db(Path(args.db))
    if args.stats:
        stats(db, args.horas)
        return 0
    syms = {s.strip().upper() for s in args.symbols.split(",") if s.strip()}
    try:
        sink = asyncio.run(run(db, args.minutes, args.alert_usd, args.alert_n,
                               syms, args.window, args.venue))
        log(f"fin · {sink.n_total} liquidaciones en esta sesión")
    except KeyboardInterrupt:
        log("cortado por el usuario")
    stats(db, 24)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
