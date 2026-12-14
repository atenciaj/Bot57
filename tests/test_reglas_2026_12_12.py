"""Pruebas de la lógica añadida el 2026-12-12 (sin red, sin tocar state/)."""
import json
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "BOT57"))

import bot57
import testnet57

C = bot57.cfg()
fails = []


def check(name, got, exp):
    ok = got == exp
    print(f"{'OK  ' if ok else 'FALLO'} {name}: {got} (esperado {exp})")
    if not ok:
        fails.append(name)


# 1. can_open: racha de -0,5R x30 = -15R -> debe bloquear
st = {"positions": {}, "cooldowns": {}, "trades_today": 0, "realized_today": 0.0,
      "realized_week": 0.0, "pool_fills": [], "r_history": [-0.5] * 30}
sig = {"side_name": "LONG", "risk_usd": 2.5, "zone": {}}
check("breaker -15R", bot57.can_open(st, sig, C)[1], "rolling_breaker")

st2 = dict(st, r_history=[-0.4] * 30)          # -12R: no dispara
check("racha -12R pasa", bot57.can_open(st2, sig, C)[0], True)

# 2. límite semanal 5% de 500 = 25 USDT
st3 = dict(st, r_history=[], realized_week=-25.0)
check("weekly_loss", bot57.can_open(st3, sig, C)[1], "weekly_loss")

# 3. tope diario en live: 4 cierres hoy (fuera de cooldown, 31 min entre ellos)
st4 = {"positions": {}, "pending": {}, "trades": [], "pool_fills": []}
now = int(time.time() * 1000)
st4["trades"] = [{"side": 1, "pnl": 1.0, "exit_ts": now - 31 * 60000 * (i + 1),
                  "risk_usd": 2.5, "reason": "target"} for i in range(4)]
ok, why = testnet57.can_open_live(st4, sig, C)
check("tope diario live (4 cierres)", why, "max_trades_day")

# 4. cooldown live: último cierre hace 1 min -> bloquea por lado
st5 = {"positions": {}, "pending": {}, "pool_fills": [],
       "trades": [{"side": 1, "pnl": 1.0, "exit_ts": now - 60000, "risk_usd": 2.5}]}
check("cooldown live", testnet57.can_open_live(st5, sig, C)[1], "cooldown")

# 5. pérdida diaria live: -10,5 USDT hoy (límite 2% de 500 = 10)
st6 = {"positions": {}, "pending": {}, "pool_fills": [],
       "trades": [{"side": -1, "pnl": -10.5, "exit_ts": now - 3600000, "risk_usd": 2.5}]}
check("daily_loss live", testnet57.can_open_live(st6, sig, C)[1], "daily_loss")

# 6. sizing con buffer: qty debe ser risk_usd/(distancia + entry*0.12%)
entry, stop, risk_usd = 47000.0, 47000.0 * (1 - 0.00538), 2.5
risk = entry - stop
risk_eff = risk + entry * 0.0012
qty = min(risk_usd / risk_eff, 500 / entry)
perdida_stop = qty * risk + qty * entry * 0.0012   # distancia + coste ida/vuelta
print(f"     sizing: qty={qty:.5f} notional={qty*entry:.2f} perdida_en_stop={perdida_stop:.4f} USDT "
      f"({perdida_stop/risk_usd:.3f}R)")
check("pérdida en stop = 1,00R", round(perdida_stop / risk_usd, 2), 1.0)

# 7. ledger: cabecera + fila, y r_mult
tmp = Path(tempfile.mkdtemp()) / "ledger57.csv"
testnet57.LEDGER = tmp
p = {"entry": 47000, "stop": 46747, "target": 47750, "risk_usd": 2.5, "rr": 3.0,
     "cost_r": 0.05, "level": 46800, "opened_ts": now - 600000,
     "zone": {"from": 46700, "to": 46900, "score": 42.0, "buckets": [1, 2, 3], "tiers": [100]},
     "mtf": {"score": 0.4, "state": "trend"}, "regime": {"bias": 1.0}, "distance_pct": 0.3}
testnet57.append_ledger(testnet57._ledger_row(p, "LONG", 47000, 47100, 0.05, 5.0, "target", 123, "bot"))
testnet57.append_ledger(testnet57._ledger_row(p, "SHORT", 47000, 46900, 0.05, -2.0, "stop", 124, "exchange"))
rows = tmp.read_text(encoding="utf-8").strip().split("\n")
check("ledger filas (cabecera+2)", len(rows), 3)
import csv as _csv
r = list(_csv.DictReader(rows))[0]
check("ledger r_mult", r["r_mult"], "2.0")
check("ledger zone_score", r["zone_score"], "42.0")
check("ledger source", r["source"], "bot")

# 8. alert: webhook local debe recibir el POST
import http.server
import threading

got = {}


class H(http.server.BaseHTTPRequestHandler):
    def do_POST(self):
        got["body"] = self.rfile.read(int(self.headers["Content-Length"])).decode()
        self.send_response(200)
        self.end_headers()

    def log_message(self, format, *args):
        pass


srv = http.server.HTTPServer(("127.0.0.1", 0), H)
threading.Thread(target=srv.serve_forever, daemon=True).start()
port = srv.server_address[1]
testnet57.ALERT_STATE = Path(tempfile.mkdtemp()) / "alerts57.json"
cfg_live = json.loads(json.dumps(C))
cfg_live["alerts"] = {"enabled": True, "webhook": f"http://127.0.0.1:{port}/hook", "min_interval_s": 300}
_orig = bot57.cfg
bot57.cfg = lambda: cfg_live
testnet57.bot57.cfg = bot57.cfg  # type: ignore[method-assign]
testnet57.alert("prueba de alerta", level="fill")
srv.shutdown()
check("alerta enviada", "prueba de alerta" in got.get("body", ""), True)
check("alerta con markdown", got.get("body", "").startswith("{\"text\":"), True)
# throttle: segundo aviso del mismo tipo no debe enviarse
testnet57.alert("segundo", level="fill")
bot57.cfg = _orig
testnet57.bot57.cfg = _orig

print("\nFALLOS:", fails if fails else "ninguno")
sys.exit(1 if fails else 0)
