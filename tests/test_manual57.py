"""Pruebas del camino manual de BOT57 (2026-12-13), sin red y sin state/.

Cubre las tres piezas que un botón del DESK pone en juego:

* `_manual_levels`: una entrada manual nace con stop (mapa o porcentaje).
* `process_manual`: lee la cola, descarta comandos caducados y devuelve el
  resultado a `state/manual_result.json`.
* `serve.do_manual`: valida CONFIRMAR, exige el bot vivo y deja el comando
  escrito sin tocar el exchange.
"""
import json
import sys
import tempfile
import time
from pathlib import Path
from unittest.mock import patch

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


def check_true(name, got):
    check(name, bool(got), True)


def _fin():
    # Sale SIEMPRE: sin esto, al omitir el bloque del DESK el módulo seguía
    # ejecutando las líneas siguientes y moría con NameError en `serve`.
    print()
    if fails:
        print("FALLOS:", ", ".join(fails))
        sys.exit(1)
    print("todo OK")
    sys.exit(0)


# ---------------------------------------------------------------- niveles
# Sin mapa disponible (snapshot falla) el respaldo es min_stop_pct y min_rr.
with patch.object(bot57, "snapshot", side_effect=RuntimeError("sin red")):
    stop, target, how = testnet57._manual_levels("LONG", 48000.0, C)
check("largo: origen del respaldo", how, "pct")
check("largo: stop = min_stop_pct", round((48000 - stop) / 48000 * 100, 3),
      round(float(C.get("min_stop_pct", 0.5)), 3))
check("largo: objetivo a min_rr",
      round((target - 48000) / (48000 - stop), 2), round(float(C.get("min_rr", 2.0)), 2))
stop_s, target_s, how_s = testnet57._manual_levels("SHORT", 48000.0, C)
check("corto: stop por encima", stop_s > 48000.0, True)
check("corto: objetivo por debajo", target_s < 48000.0, True)
check_true("stop siempre existe", stop != 48000.0 and stop_s != 48000.0)

# Con un setup vivo del mapa: la geometría debe respetarse aunque `setups()`
# devuelva `side` como entero y sin `side_num` (bug que invertía los niveles).
fake = [{"side": 1, "side_name": "LONG", "entry": 47000.0, "stop": 46800.0,
         "target": 47500.0},
        {"side": -1, "side_name": "SHORT", "entry": 47000.0, "stop": 47200.0,
         "target": 46500.0}]
with patch.object(bot57, "snapshot", return_value=({}, [])), \
        patch.object(bot57, "setups", return_value=fake):
    stop_l, target_l, how_l = testnet57._manual_levels("LONG", 48000.0, C)
    stop_s2, target_s2, how_s2 = testnet57._manual_levels("SHORT", 48000.0, C)
check("mapa: largo usa la zona", how_l, "pool")
check_true("mapa: largo stop<entrada<target", stop_l < 48000.0 < target_l)
check("mapa: corto usa la zona", how_s2, "pool")
check_true("mapa: corto target<entrada<stop", target_s2 < 48000.0 < stop_s2)
check("mapa: stop del largo = -0.43%",
      round((48000.0 - stop_l) / 48000.0 * 100, 3), round(200 / 47000 * 100, 3))

# ---------------------------------------------------------------- cola
tmp = Path(tempfile.mkdtemp())
cmd_path = tmp / "manual_order.json"
res_path = tmp / "manual_result.json"
with patch.object(testnet57, "MANUAL_CMD", cmd_path), \
        patch.object(testnet57, "MANUAL_RESULT", res_path), \
        patch.object(testnet57, "alert", lambda *a, **k: None):
    testnet57.process_manual(C)
    check("sin fichero no hace nada", res_path.exists(), False)

    # Comando caducado: se descarta y se avisa, no se ejecuta.
    cmd_path.write_text(json.dumps({"id": "viejo", "ts": int(time.time() * 1000) - 600_000,
                                    "kind": "open", "side": "LONG", "notional": 50}))
    with patch.object(testnet57, "_run_manual",
                      side_effect=AssertionError("no debe ejecutarse")):
        testnet57.process_manual(C)
    res = json.loads(res_path.read_text(encoding="utf-8"))
    check("caducado: ok false", res.get("ok"), False)
    check("caducado: id", res.get("id"), "viejo")
    check_true("caducado: motivo", "caducado" in str(res.get("detail")))
    check("caducado: comando consumido", cmd_path.exists(), False)

    # Comando válido: se ejecuta y el resultado queda para el DESK.
    cmd_path.write_text(json.dumps({"id": "abc123", "ts": int(time.time() * 1000),
                                    "kind": "close", "side": "SHORT", "notional": 0}))
    with patch.object(testnet57, "_run_manual",
                      return_value={"ok": True, "kind": "close", "side": "SHORT",
                                    "detail": "SHORT cerrado a mercado"}):
        testnet57.process_manual(C)
    res = json.loads(res_path.read_text(encoding="utf-8"))
    check("válido: ok", res.get("ok"), True)
    check("válido: detalle", res.get("detail"), "SHORT cerrado a mercado")
    check("válido: comando consumido", cmd_path.exists(), False)

# ---------------------------------------------------------------- DESK
# El panel vive fuera de este repo. Se buscan sus copias conocidas; en un clon
# limpio sin panel las pruebas se omiten en vez de romper la suite.
_CANDIDATOS = (
    ROOT.parent / "BOT_DESK_57" / "DESK",           # árbol de trabajo (canónica)
    ROOT.parent.parent / "bot57-desk" / "DESK",     # clon del repo del panel
    ROOT.parent.parent / "BOT_DESK_57" / "DESK",
    ROOT.parent / "DESK",                           # copia suelta antigua
)
_DESK = next((p for p in _CANDIDATOS if (p / "serve.py").exists()), None)
if _DESK is None:
    print("OMITIDO: no encuentro DESK/serve.py; se saltan las pruebas del DESK")
    _fin()
sys.path.insert(0, str(_DESK))
try:
    import serve  # noqa: E402
except ImportError as e:
    print(f"OMITIDO: DESK/serve.py en {_DESK} no importa ({e}); se saltan las pruebas")
    _fin()
print(f"DESK: usando {_DESK}")

serve.BOT57 = tmp
serve.MANUAL_CMD = tmp / "manual_order.json"
serve.MANUAL_RESULT = tmp / "manual_result.json"
(tmp / "state").mkdir(exist_ok=True)
(tmp / "state" / "heartbeat57.json").write_text(
    json.dumps({"ts": int(time.time() * 1000), "loop_seconds": 15}), encoding="utf-8")
(tmp / "state" / "live.json").write_text(json.dumps({"positions": {}, "pending": {}}),
                                        encoding="utf-8")
(tmp / "config.json").write_text(json.dumps({"max_notional_per_side": 500.0}), encoding="utf-8")

ORIGIN = f"http://127.0.0.1:{serve.PORT}"
alive = patch.object(serve, "bot57_pid", return_value=4242)
proc = patch.object(serve, "proc_alive", return_value=True)
hedge = patch.object(serve, "signed", return_value={"dualSidePosition": True})
quiet = patch.object(serve, "alert_add", lambda *a, **k: True)
audit = patch.object(serve, "audit_write", lambda *a, **k: None)

with alive, proc, hedge, quiet, audit:
    r = serve.do_manual({"kind": "open", "side": "LONG", "notional": 50}, ORIGIN, "127.0.0.1")
    check("DESK sin CONFIRMAR rechaza", r.get("ok"), False)
    r = serve.do_manual({"kind": "open", "side": "LONG", "notional": 50,
                         "confirm": "CONFIRMAR"}, ORIGIN, "127.0.0.1")
    check("DESK encola la entrada", r.get("ok"), True)
    escrito = json.loads((tmp / "manual_order.json").read_text(encoding="utf-8"))
    check("DESK comando kind", escrito.get("kind"), "open")
    check("DESK comando side", escrito.get("side"), "LONG")
    check("DESK comando notional", escrito.get("notional"), 50.0)
    # Segundo clic inmediato: la cola está ocupada.
    r = serve.do_manual({"kind": "open", "side": "SHORT", "notional": 50,
                         "confirm": "CONFIRMAR"}, ORIGIN, "127.0.0.1")
    check("DESK no admite dos en curso", "en curso" in str(r.get("error")), True)
    (tmp / "manual_order.json").unlink()

    r = serve.do_manual({"kind": "open", "side": "LONG", "notional": 5000,
                         "confirm": "CONFIRMAR"}, ORIGIN, "127.0.0.1")
    check("DESK rechaza tamaño fuera de rango", "fuera de rango" in str(r.get("error")), True)

    r = serve.do_manual({"kind": "close", "side": "LONG", "confirm": "CONFIRMAR"},
                        ORIGIN, "127.0.0.1")
    check("DESK no cierra lo que no existe", "no hay posición" in str(r.get("error")), True)

    r = serve.do_manual({"kind": "open", "side": "LONG", "notional": 50,
                         "confirm": "CONFIRMAR"}, "http://evil.example.com", "1.2.3.4")
    check("DESK rechaza origen ajeno", "origen no permitido" in str(r.get("error")), True)

with patch.object(serve, "bot57_pid", return_value=0), proc:
    r = serve.do_manual({"kind": "open", "side": "LONG", "notional": 50,
                         "confirm": "CONFIRMAR"}, ORIGIN, "127.0.0.1")
    check("DESK exige el bot vivo", "parado" in str(r.get("error")), True)

_fin()
