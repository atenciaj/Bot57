# BOT57 · límites en niveles 100x · BTC 5m

Bot **paper/forward** en testnet. Coloca órdenes **LIMIT** en el nivel 100x más
fuerte y espera el fill; no entra a mercado.

## Idea

BOT57 identifica en **BTCUSDT 5m** el pool de liquidación 100x con mayor peso
(`score × cubos`) y deja una orden límite en su borde:

- **LONG** en el borde superior de un pool de longs debajo del precio, dentro del
  rango de las últimas 96 velas de 5 m.
- **SHORT** en el borde inferior de un pool de shorts encima del precio, dentro
  del rango. El SHORT siempre queda por encima del LONG (separación mínima
  0,25 %); si no hay rango o no se cumple, no hay señal.
- Los límites pendientes se **recalculan cada 15 s** contra el mapa 100x actual:
  si el nivel se movió más de 0,12 %, se cancela y se recoloca; si sigue vigente,
  solo se actualizan stop/TP y el plan. Al llenarse, deja de recalcularse.
- Solo coloca la orden cuando el precio está a **≤ 0,6 %** del nivel.
- La orden queda **GTC** esperando; si no se llena en **30 min**, se cancela.
- Al llenarse, el adaptador live coloca el **stop** detrás de la zona y el
  **take profit** en el pool 100x opuesto.
- Puede haber **LONG y SHORT a la vez**, uno por lado, con hedge mode.
- Al ejecutarse el fill, el DESK marca la vela y el precio con `L` o `S` y la hora
  exacta del exchange; `state/live.json` guarda esa hora en `opened_ts`.
- El **rango** se guarda en `state/live.json["range"]` y el DESK lo dibuja como
  banda de fondo; su etiqueta indica `S>L`.

El nivel 100x es **fuente de liquidez**, no apalancamiento. La posición se abre
con 5x como máximo y el stop queda a 0,5–1,2 %, lejos de la liquidación real.

## Reglas añadidas desde la guía de mapas de liquidación

Aplicadas el 7-dic-2026 sobre la guía de extracción y operativa. Las cuatro son
verificables y reversibles por `config.json`:

| Regla | Clave | Qué hace |
|---|---|---|
| Asimetría largos/cortos | `regime` | Lee tendencia en 1 h (EMA 200 + pendiente). Sesgo alcista: solo largos; bajista: solo cortos; neutro: ambos. Falla abierto si no hay datos. |
| Objetivo en niveles bajos | `target_tiers` | El TP puede ser un pool de 50x o 25x, no solo el 100x opuesto. Toma el clúster denso más cercano que cumpla `min_rr`. |
| Coste medido en R | `max_cost_r` | Calcula comisión + slippage de ida y vuelta como fracción del riesgo y descarta la señal si supera el tope. |
| Un pool, una operación | `pool_dedup_pct` | El segundo toque del mismo pool no se opera, aunque pase el cooldown. |

Además: `min_rr` sube de 1,2 a 2,0 y el stop mínimo de 0,15 % a 0,50 %. Con
0,14 % de fricción por ida y vuelta, un stop de 0,2 % convertía el coste en el
70 % del riesgo; a 0,5 % baja al 28 %. Sin clúster denso del lado opuesto ya no
se inventa un objetivo a 1,2R: la señal se descarta.

`python bot57.py --selftest` cubre las cuatro reglas, el objetivo por tiers y la
ausencia de objetivo sintético.

## Archivos

- `bot57.py` — motor de señales, paper trading y estado.
- `testnet57.py` — adaptador live testnet con órdenes LIMIT y hedge.
- `config.json` — riesgo y parámetros.
- `state/paper.json` — posiciones y PnL paper.
- `state/live.json` — posiciones, límites pendientes y estado live.
- `state/testnet57.pid` — PID del loop live.
- `docs/BOT57-OPERATIVA.md` — **documento operativo completo**: qué hace cada ciclo, órdenes, riesgo, redes de seguridad y estadísticas del backtest al final.
- `docs/BOT57-lecciones-mercado-2026-12-14.md` — análisis de las dos últimas operaciones (misma caída, una perdedora y una ganadora): estructura de mercado, MFE/MAE en R, deslizamiento del stop y reglas reutilizables.
- `backtest/touch_ab.py` — A/B reproducible de los toques 100x registrados en `state/hft57_touches.csv` (fills simulados con velas de 1 m, HFT alto/bajo, calidad de zona).
- `liqmap.py` — mapa de pools de liquidación (solo stdlib). Vive **dentro** del repo desde el 2026-12-14; antes se importaba de `../BOT56` y un clon limpio no arrancaba.

## Repositorio publicado

`https://github.com/atenciaj/Bot57` (público, rama `main`, 124 ficheros, ~11 MB).

El panel se publica aparte: **`https://github.com/atenciaj/bot57-desk`** (público,
`main`, 60 ficheros, 5,9 MB). Arranque desde un clon limpio:

```
git clone https://github.com/atenciaj/bot57-desk.git
cd bot57-desk
python DESK/serve.py --port 8766      # o doble clic en "Abrir BOT DESK.vbs"
```

`serve.py` resuelve el bot en este orden: `../BOT57` (árbol de trabajo) → `BOT57/`
dentro del repo → `BOTS/BOT57/` (copia congelada del 10-dic, sin heartbeat). Si
solo existe la congelada, el panel abre en FLAT: no es que el bot esté muerto, es
que está mirando a otro sitio.

Fuera del repo por `.gitignore`: `state/`, `backtest/data/` (133 MB de velas), `.env*`,
`*.db`, `*.log`. Un clon limpio arranca sin dependencias externas; verificado el
2026-12-14 clonando en un directorio temporal:

```
git clone https://github.com/atenciaj/Bot57.git && cd Bot57
python liqmap.py --selftest               # selftest ok
python tests/test_manage57.py             # todo OK
python tests/test_manual57.py             # todo OK (omite el DESK si no está serve.py)
python tests/test_reglas_2026_12_12.py    # FALLOS: ninguno
python tests/test_protector_watch.py      # FALLOS: ninguno
python testnet57.py --check               # sin .env avisa y sale sin tocar nada
```

## Uso

```bash
python bot57.py --scan       # pools 100x y límites propuestos
python bot57.py --once       # un ciclo paper
python bot57.py --paper --loop 60
python bot57.py --status
python bot57.py --selftest

python testnet57.py --check       # claves, hedge, balance
python testnet57.py --once        # un ciclo live testnet
python testnet57.py --loop 15     # loop live / limpieza de límites
python testnet57.py --reset-entries  # cancela límites, cierra posiciones y limpia estado
```

## Salidas en el exchange (stop y objetivo)

| Orden | Tipo | Disparo | Clave |
|---|---|---|---|
| Stop | `STOP_MARKET` | `MARK_PRICE` + `priceProtect` | `stop_working_type` |
| Objetivo | `LIMIT` en reposo en el pool | precio alcanzado, fill maker | `tp_mode: "limit"` |
| Objetivo (alternativa) | `TAKE_PROFIT_MARKET` | `CONTRACT_PRICE` (último negociado) | `tp_mode: "trigger"` |

El stop va contra el precio de marca a propósito: evita que una mecha fina en el
libro saque la posición. El objetivo va como orden límite en reposo en el nivel
del pool: se llena a ese precio exacto, paga comisión maker (0,02 % frente a
0,05 %) y no persigue el precio a mercado cuando salta el disparo. En hedge mode
la reducción se hace por `positionSide`, no por `reduceOnly`.

Con `tp_mode: "trigger"` el objetivo vuelve a ser condicional y se dispara con el
último precio negociado (`CONTRACT_PRICE`), que es lo que conviene si se quiere
capturar la mecha sin depender del fill de una límite. El bot convierte solo los
TP condicionales que encuentre abiertos al arrancar con `tp_mode: "limit"`.

Si el TP del exchange desaparece, el bucle lo repone; si no puede, cierra a
mercado como red de seguridad.

## Prueba de vida

Cada pasada escribe `state/heartbeat57.json` con `ts`, `pid`, `loop` y el número
de posiciones y límites. Si el `ts` se queda viejo con el proceso vivo, el bucle
está atascado; si el proceso no existe, murió. El DESK ya lee ese archivo.

## Parada manual

`taskkill /F` sobre el PID del loop **no ejecuta el bloque `finally`**: el
`state/testnet57.pid` se queda con un PID muerto y el `heartbeat57.json` sigue
diciendo `loop: true`. Después de parar hay que limpiar los dos a mano:

```powershell
taskkill /PID <pid> /F
Remove-Item state\testnet57.pid
'{"ts": <ms>, "pid": 0, "loop": false, "positions": 0, "pending": 0, "stopped_by": "manual"}' | Set-Content state\heartbeat57.json
```

Antes de parar se reconcilia el venue con `python testnet57.py --check` (posiciones
y límites), porque parar el loop deja cualquier posición abierta sin gestión de
TP/stop por software. Con 0 posiciones y 0 límites la parada es limpia.

Parada del 2026-12-12 08:08 (hora local): PID 6644 terminado, venue en 0 posiciones
y 0 límites, balance 5023.94 USDT, PID y heartbeat limpiados. Reanudar con
`BOT57 TESTNET.vbs`.

## Arranque con log

El `.vbs` arranca oculto con `pythonw` y no deja rastro. Para tener log:

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File "C:\Users\joseg\AppData\Local\hermes\profiles\quant\workspace\BOT-PROYECTO\BOT57\start_testnet57.ps1"
```

Escribe `state/testnet57.log` sin búfer y `state/testnet57.err.log`. El PID queda
en `state/testnet57.pid`, así que `Cerrar BOT57 TESTNET.vbs` sigue sirviendo.

Reloj: este PC iba **6 s atrasado** y el venue devolvía `-1021 timestamp outside
recvWindow`. `testnet57.py` corrige el desfase leyendo `/fapi/v1/time` cada 10
minutos y usa `recvWindow` de 10 s. No hace falta tocar el reloj de Windows.

## Riesgo recomendado

| Parámetro | Valor | Por qué |
|---|---:|---|
| Capital | 500 USDT | cuenta de prueba |
| Riesgo por lado | 0,5 % = 2,50 USDT | sobrevive a rachas |
| Riesgo combinado | 1,0 % = 5,00 USDT | LONG + SHORT a la vez |
| Posiciones | 2 | una por lado, nunca dos del mismo lado |
| Apalancamiento | 5x aislado | el stop queda lejos de la liquidación |
| Notional por lado | máx. 500 USDT | margen 100 USDT por lado |
| Stop | 0,50 %–1,20 % | debajo/encima de la mecha y fuera del clúster |
| Objetivo | ≥ 2R | en el pool 100x/50x/25x más cercano que lo cumpla |
| Coste | ≤ 0,35R | comisión y slippage de ida y vuelta sobre el riesgo |
| Parcial | 50 % a 1R | asegura una parte |
| Break-even | tras el parcial | reduce el riesgo a cero |
| Pérdida diaria | 2 % = 10 USDT | corta el día |
| Operaciones/día | 4 | evita sobreoperar |
| Cooldown | 30 min por lado | no reentrar en la misma zona |
| Distancia a zona | máx. 2 % | solo niveles cercanos |
| Aproximación para limit | ≤ 0,6 % | espera el mejor momento |
| Vigencia del límite | 30 min | si no se llena, se cancela |
| Fuerza de zona | ≥ 2 cubos, score ≥ 5 | filtra ruido |

### Por qué no usar 100x de apalancamiento

A 100x, la liquidación está a ~0,5 % del precio. Cualquier ruido de 5 m puede
liquidar la posición antes de que el stop lógico se ejecute. BOT57 usa 100x solo
para **localizar** el nivel; la posición se abre a 5x y el stop queda a 0,15–0,8 %,
muy lejos de la liquidación real.

### LONG y SHORT al mismo tiempo

El motor de BOT57 mantiene dos lados independientes. Para ejecutarlos en
Binance hay que usar **modo hedge** (`dualSidePosition=true`), que es una
propiedad de **toda la cuenta**. No se puede activar en la cuenta actual sin
romper BOT55/BOT56, que operan en one-way.

Para testnet real de BOT57 hacen falta:

- una cuenta/subcuenta testnet separada;
- claves `BINANCE_TESTNET_KEY_BOT57` y `BINANCE_TESTNET_SECRET_BOT57`;
- `positionSide=LONG`/`SHORT` en cada orden;
- un adaptador de órdenes separado (`testnet57.py`).

No uses las claves actuales de BOT55/BOT56. BOT57 no cambia el modo de la
cuenta: si la cuenta BOT57 no está en hedge, se niega a abrir.

## Conectar la cuenta separada

1. Crea una cuenta/subcuenta en <https://demo.binance.com> (Futures →
   Demo Trading) o en el portal histórico <https://testnet.binancefuture.com>.
2. Genera una API key de futuros para ESA cuenta.
3. Rellena `C:\Users\joseg\AppData\Local\hermes\profiles\quant\workspace\BOT-PROYECTO\BOT57\.env` con
   `BINANCE_TESTNET_KEY_BOT57` y `BINANCE_TESTNET_SECRET_BOT57`.
   No las pegues en el chat. También se aceptan en `BOT/.env`, pero el archivo
   separado evita mezclar cuentas.
   Si las claves son de `demo.binance.com`, añade también:
   `BINANCE_FUTURES_BASE_BOT57=https://demo-fapi.binance.com`
4. Comprueba:

```bash
python testnet57.py --check
python testnet57.py --enable-hedge   # solo si check dice hedge mode: False
python testnet57.py --once
python testnet57.py --loop 15
```

`--enable-hedge` solo actúa sobre las claves BOT57. No toca la cuenta de
BOT55/BOT56.

## Modo actual: cuenta compartida en hedge

BOT57 está usando la cuenta testnet que antes compartían BOT55/BOT56:

- BOT55: detenido y con `state/HALT`; ejecución automática en `false`.
- BOT56: detenido y con `state/HALT`.
- Cuenta: `dualSidePosition=true`.
- BOT57 lee las claves compartidas porque `BOT57/.env` tiene
  `BOT57_USE_SHARED_TESTNET=1`.
- La posición LONG y la SHORT pueden convivir; cada una tiene su stop y TP.

Si más adelante quieres volver a BOT56, primero hay que cerrar BOT57, devolver
la cuenta a one-way y quitar los `HALT`. No intentes correr BOT56 en hedge.

## Reglas que faltan antes de dinero real

1. Validar el mapa 100x con histórico de OI; Binance solo publica una ventana
   corta, no un año.
2. Medir al menos 100 señales forward y separar LONG/SHORT.
3. Añadir coste de funding y slippage al PnL.
4. Probar el modo hedge en una cuenta testnet separada.
5. Revisar que el stop se ejecute en huecos y velas rápidas.

## Lectura actual

BOT57 ya no espera una vela de barrido para entrar: selecciona el pool 100x de
mayor peso, coloca un límite en su borde cuando el precio se aproxima y espera
el fill. El fill es la confirmación de la orden; si no llega en 30 minutos, el
límite se cancela y el bot sigue escaneando.

## Barrido de coste y calidad (medido 2026-12-12)

Comando base (12 meses, 5m, 105.120 velas, 2025-12-01 → 2026-11-30):

```
python backtest/backtest57.py --months 2025-12 ... 2026-11 --config <cfg> [flags]
```

Baseline reproducible en 39,6 s por corrida, idéntico al guardado en
`backtest/results/bt_2025-12_2026-11_none.json`.

| Variante | n | acierto | avgR | PF | t |
|---|---|---|---|---|---|
| config actual | 949 | 49,6 % | **−0,152** | 0,75 | −3,96 |
| actual sin costes | 949 | 49,8 % | +0,023 | 1,05 | — |
| min_rr 2,5 | 939 | 49,3 % | −0,168 | 0,73 | — |
| min_rr 3,0 | 930 | 49,8 % | −0,168 | 0,73 | — |
| limit_approach 0,3 % | 971 | 48,3 % | −0,199 | 0,68 | — |
| max_distance_pct 1,0 | 949 | 49,6 % | −0,152 | 0,75 | — |
| sin parcial (target completo) | 934 | 30,5 % | −0,137 | 0,84 | — |
| max_hold 96 velas | 341 | 48,7 % | −0,091 | 0,82 | — |
| **max_cost_r 0,25** | 318 | 51,6 % | −0,048 | 0,91 | — |
| **max_cost_r 0,25 + sin parcial** | 310 | 38,4 % | **+0,062** | 1,09 | **+0,68** |
| idem + fill-through 1 pb | 306 | 37,6 % | +0,027 | 1,04 | — |
| idem + min_rr 2,5 | 310 | 50,6 % | −0,070 | 0,87 | — |

Lectura:

- La fricción medida del sistema es **≈0,175R por operación** (+0,023 sin costes
  frente a −0,152 con costes, mismas 949 operaciones). Con ese coste, el edge
  bruto no cubre nada: la estrategia actual es perdedora de forma significativa
  (t = −3,96).
- La única palanca que mueve el número es **filtrar por coste**: `max_cost_r`
  0,35 → 0,25 elimina dos tercios de las operaciones (949 → 310) y sube el
  resultado a +0,062R. Pero t = +0,68, IC95 bootstrap [−0,116, +0,240], 6 de 12
  meses en positivo y la segunda mitad del año en −0,018R: **no se distingue de
  cero**. Es una hipótesis, no un edge.
- El parcial a 1R (261 de 949 operaciones cerradas en break-even) resta ≈0,11R
  frente a dejar correr al objetivo; también dentro del ruido.
- Resultados crudos: `backtest/results/sweep57_2026-12-12_tanda1.txt` y `_tanda2.txt`;
  trades de la mejor variante en `bt_2025-12_2026-11_cost025_nopartial.json`.

**Lo que este backtest no puede medir:** `pending_recalc_pct` y `loop_seconds`.
El motor coloca la entrada en el nivel y espera el fill; no simula cancelar y
recolocar el límite cuando el nivel se mueve. Bajar el recálculo de 0,12 % a
0,4 % reduce órdenes en el venue (252 límites en 3 h medidas en el log del
2026-12-10), pero su efecto en el PnL solo se puede medir en testnet A/B o
añadiendo ese modo al backtest.

## Referencia única de precio (2026-12-10)

El gráfico del DESK dibujaba velas del mercado **real** (`fapi.binance.com`)
mientras las órdenes viven en **testnet**: dos libros distintos. Medido sobre
2.000 velas de 5 m: el precio de testnet se separa del real con mediana +0,01 %,
pero el 5–95 % cae entre −0,20 % y +0,22 % y hay picos de ±2 %. Con una ventana
de aproximación de 0,6 % y un recálculo a 0,12 %, esa diferencia decide si el
límite se llena o no se toca nunca.

Ahora hay **una sola referencia: el precio del venue donde se ejecuta** (testnet).

- El DESK trae velas, watchlist, quotes y mapa del venue de ejecución y lo marca
  con la etiqueta `TESTNET`. La línea punteada `MARK` es el precio de marca, el
  que dispara stops y liquidaciones, igual que en cualquier exchange de futuros.
- `bot57.py` calcula el mapa con OI real (el histórico de OI **solo existe** en
  el mercado real) y lo **reancla** al precio del venue conservando la geometría:
  `nivel_venue = precio_venue × (1 + distancia_real)`. Nivel, stop, objetivo,
  rango y velas quedan en la misma serie que el gráfico.
- `snap["data_price"]` guarda el precio real de los datos y `snap["basis_pct"]`
  la traslación aplicada, para poder auditar. Se apaga con `venue_align: false`.

Stops siguen en `MARK_PRICE` a propósito (evita mechas finas del libro de
testnet); por eso la línea MARK está a la vista. Si se quiere que el stop se
lea en la misma serie que las velas, se cambia `stop_working_type` a
`CONTRACT_PRICE`.

Medido el 2026-12-10 sobre 3.000 velas de 5 m de testnet para decidirlo:
|mark − último| mediana 0,015 %, p90 0,095 %, p99 0,366 %, máximo 1,98 %; solo el
2,7 % de las velas supera 0,2 % y el 0,7 % supera 0,5 %. Contra un stop de
0,5–1,2 %, la referencia apenas mueve el resultado salvo en esas colas, que son
justo las mechas de libro fino. Se queda en `MARK_PRICE`: es la serie que
liquida y la que protege del ruido. Solo tendría sentido `CONTRACT_PRICE` en un
libro muy fino donde el índice de marca no refleje el mercado.

## Contexto multi-temporal (1m · 15m · 1h · 4h · 1d)

Cada pasada clasifica el precio en las cinco temporalidades y dice qué lado
tiene el camino fácil. Reglas deterministas, sin discreción:

- **Alcista**: ADX(14) ≥ 25, +DI > −DI, EMA50 sube y el precio está por encima.
- **Bajista**: lo mismo al revés.
- **Lateral**: ADX < 25 o señales cruzadas.

El sesgo suma cada temporalidad pesada por jerarquía (1m 0,5 · 15m 1 · 1h 1,5 ·
4h 2 · 1d 2,5) y da un `score` en [−1, 1]: positivo = largos más fáciles,
negativo = cortos. Umbral de sesgo: |score| ≥ 0,25. Todo sale del venue de
ejecución (`venue_klines`), así que la clasificación y las velas son la misma
serie. Vive en `bot57.mtf_context()`, se guarda en `live.json["mtf"]` y el DESK
lo pinta en la tarjeta de BOT57.

`mtf.mode` es `shadow`: se anota y se muestra, pero **no bloquea** señales.
Medido con 12 meses (949 señales, 2025-12 → 2026-11):

| cubeta | n | acierto | R medio | PF |
|---|---:|---:|---:|---:|
| a favor del sesgo | 433 | 51,7 % | −0,110 | 0,81 |
| contra el sesgo | 78 | 42,3 % | −0,262 | 0,62 |
| lateral | 438 | 48,9 % | −0,174 | 0,72 |
| **todo** | 949 | 49,6 % | **−0,152** | **0,75** |
| enforce (descarta contra) | 910 | 50,4 % | −0,141 | 0,77 |

El orden es correcto en las tres cubetas: el lado contra el sesgo pierde casi el
doble que el lado a favor. Pero **las tres siguen negativas**: filtrar mejora
−0,152 → −0,141 y PF 0,75 → 0,77, no arregla la falta de ventaja del 5m. La
diferencia a favor/contra no es significativa con esta muestra (t ≈ 1,0).
Además el backtest ya aplicaba el veto de 1h (`bias_1h`), así que solo el 8 % de
las señales caían en "contra": el margen de mejora era pequeño de entrada.

Conclusión: el contexto sirve para **elegir lado y leer el mercado**, no como
filtro salvador. Se queda en `shadow` hasta que haya una versión de la estrategia
cuya ventaja bruta supere el coste.

## Estadísticas reales (`stats57.py`)

`live.json` guarda lo que el bot cree; el exchange guarda lo que pasó. Para
contar operaciones se usa el exchange:

```bash
python stats57.py --since 2026-12-05                 # resumen + tabla
python stats57.py --since 2026-12-05 --csv state/operaciones.csv
python stats57.py --all                              # incluye pruebas, para auditar
```

- Una **operación** = un ciclo de posición: abre cuando el tamaño pasa de 0 y
  cierra cuando vuelve a 0. Los parciales van dentro de su operación.
- Suma `realizedPnl` y comisiones de `/fapi/v1/userTrades`, no estimaciones.
- Excluye por defecto: `reason=test`, operaciones de menos de 0,005 BTC (pruebas
  manuales y BOT55 en la cuenta compartida) y ciclos one-way (BOT57 solo opera en
  hedge).
- `testnet57._record` ahora reemplaza su estimación por los fills reales de la
  orden de cierre, así que las operaciones nuevas se anotan con el PnL del
  exchange.

Primera medición (12-05 → 12-10): 54 operaciones, 31 positivas (+54,60) y 23
negativas (−30,31), neto +24,29 tras 16,49 de comisiones. El bruto sale de 10
operaciones de +2 USDT o más.

## Colector de liquidaciones (radar, no estrategia)

`colector57.py` escucha las liquidaciones **ejecutadas** del mercado y las guarda.
No usa llaves, no envía órdenes y no cambia el motor de BOT57: es el radar que
dice cuándo el mercado está atravesando una cascada.

```bash
python colector57.py --minutes 3                      # prueba
python colector57.py --venue okx                      # indefinido
python colector57.py --stats --horas 24               # resumen sin red
```

- **Fuente por defecto: OKX** (`liquidation-orders`, SWAP). Desde esta red el
  WebSocket de Binance conecta pero **no entrega ni un evento** (ni siquiera
  `btcusdt@aggTrade`), mientras el REST de Binance responde 200. El feed de
  Binance queda como opción (`--venue binance|both`), no como base.
- **Normalización**: OKX manda `sz` en contratos → `qty = sz × ctVal`
  (`state/okx_instruments.json`, refresco 7 días). `posSide=long` → fila
  `side=SELL` (se liquidó un long). Símbolos unificados a `BTCUSDT`.
- **Guardado**: `state/liquidaciones.db`, tabla `liquidaciones`, PK sha1 de
  (venue, instId, ts, lado, precio, tamaño) e `insert or ignore`: reconectar no
  duplica. WAL, `busy_timeout` 30 s, commit ≤2 s.
- **Rollup de 60 s**: conteo, USD y reparto longs/shorts por símbolo. Si la
  ventana supera `--alert-usd` (3 M por defecto) y `--alert-n` órdenes, manda
  alerta por Telegram cuando hay `TELEGRAM_BOT_TOKEN`/`TELEGRAM_CHAT_ID`.
- **Medido el 2026-12-10, 3 minutos**: 78 liquidaciones, 0,32 M USD, BTC 136 k
  (6 % longs), SOL 70 k, XAU 24 k. Entre los símbolos aparecen perps de acciones
  (`SOXLUSDT`, `SNDKUSDT`) y de private companies (`ANTHROPICUSDT`): el mismo
  radar sirve para "avanciones" sin cambiar una línea.
- **Arranque cómodo**: `Colector 57.vbs` lo lanza sin consola y escribe en
  `state/colector57.log`.

Lo que **no** hace: no entra, no cubre, no sincroniza con las señales del bot.
Primero se junta histórico propio (2–4 semanas) y solo después se decide si el
conteo de cascadas filtra entradas; el backtest de 12 meses ya mostró que el OI
agregado no detecta cascadas (12 eventos a −20 % en un año).

## Colector en el VPS (paquete listo)

Destino final es el VPS de Hostinger, para juntar 2–4 semanas sin depender de
este PC. El paquete está hecho: `colector57-vps.tar.gz` (raíz de BOT57) con
`colector57.py`, `install.sh`, `colector57.service`, `README-VPS.md` y
`.env.example`.

```bash
# en el VPS, tras subir el tar.gz por SFTP
cd /root && tar xzf colector57-vps.tar.gz && cd colector57-deploy
sudo bash install.sh          # /opt/colector57 + venv + servicio systemd
systemctl status colector57
```

Desde este PC los puertos 22, 2222, 65002 y 10022 del VPS dan timeout: hay que
abrir el 22 en el firewall de hPanel antes de poder entrar. Mientras tanto el
colector corre aquí con `Colector 57.vbs`, y su base se puede fusionar con la
del VPS sin duplicar filas (PK sha1 + `insert or ignore`).

## Cierre manual del 2026-12-10

El bucle murió la noche del 9 con un SHORT llenado y **sin stop ni TP en el
exchange** (el `manage()` solo protege lo que está en `state/live.json`, y el
fill ocurrió con el proceso caído). Se cerró a mercado a 47.645,7 desde 49.087,7:
**+14,42 USDT**, registrado en `trades` con motivo `manual: bucle caido`. El
registro quedó además en `stale_pending`.

Lección: si el proceso se cae entre el fill y la promoción, la posición queda
desnuda. Al arrancar conviene mirar `--check` antes de fiarse del estado.

## Panel del DESK sin parpadeo (medido 2026-12-12)

El titileo del panel (`http://127.0.0.1:8766`) no venía del bot ni de la consola:
eran **recreaciones completas de bloques del DOM** en cada refresco. Con
`cache/scratch/desk_removed.js` (CDP, 25 s) se contaron **120 nodos destruidos**
(`#watchlist` 40, `#alerts` 20, `#auditlog` 20, `#legend` 14, `#pools` 14,
`#poolstrip` 8, `#b57mtf` 4). Tras cambiar `innerHTML` por `setList`+`morphNode`
en `DESK/app.js`: **0 nodos destruidos** en 25 s y 1 longtask de 57 ms en 30 s
(antes 4 / 423 ms).

Detalle del arreglo y comandos para reproducirlo: `DESK/DESK.md § Anti-parpadeo
del panel`.

## Reinicio desde el menú del DESK (medido 2026-12-13)

No hay botón *Reiniciar*; se hace **Parar** → **Iniciar** y se probó en vivo con una
posición LONG abierta: `stop` → `detenido (pid 11184) · 1 posición(es) abierta(s) con
su stop en el exchange`; `start` → `iniciado (pid 18036, loop 15s)`; heartbeat
refrescando cada ~15 s con `positions:1`; log `DESK/state/bot57.out` creciendo
(129.043 → 129.178 B en 25 s); venue `--check` con `LONG 0.0020`, `stop_id
1000000326233194` y `tp 28727616937` intactos, balance 5023.83.

Corregido en `DESK/serve.py` para que el ciclo sea fiable:

1. `proc_alive(pid, "python")` valida el ejecutable: antes, si Windows reutilizaba el
   PID, el DESK decía "ya activo" y no arrancaba.
2. `stop_bot57` borra `state/testnet57.pid` y escribe heartbeat neutro
   (`loop:false, stopped_by:"desk"`): `taskkill /F` se salta el `finally` del bot.
3. El bot se lanza con `-u` (sin buffer) y con `loop_seconds` de `config.json`, no con
   un 15 fijo; antes `bot57.out` tardaba en mostrar nada y el bot parecía mudo.

Parar con posición abierta no la deja desnuda (stop y TP están en el exchange), pero
el bot deja de recalcular hasta el siguiente arranque.

## Botón de orden manual en el DESK (medido 2026-12-13)

En la tarjeta de BOT57, bloque **ORDEN MANUAL · MARKET**: input de notional en USDT
(50–500, por defecto 100), preview de la cantidad (`0.0021 BTC @ 47,632.3`), botones
**LONG** / **SHORT** para entrar y **Cerrar L** / **Cerrar S** para salir. Todo pasa
por el modal que exige escribir `CONFIRMAR`; la tarjeta muestra el resultado con su
hora y, si hay algo en cola, `⏳ entrada LONG encolada`.

El DESK **no manda la orden**: escribe `state/manual_order.json` y el bucle del bot la
ejecuta en su siguiente pasada (≤ `loop_seconds`), de modo que la entrada nace con su
stop y su TP puestos y `manage()` la sigue como cualquier otra. Escribir `live.json`
desde `serve.py` rompería el único escritor y `sweep_orphans` cancelaría la protección.
TTL del comando: 120 s.

Reglas del camino manual:

| Pieza | Valor | Dónde |
|---|---|---|
| notional | 50–500 USDT | `MANUAL_MIN/MAX_NOTIONAL` en `serve.py`, revalidado en el bot |
| stop | zona del mapa 100x si existe; si no `min_stop_pct` 0.5% | `_manual_levels` |
| objetivo | `min_rr` 2.0 sobre el stop | `_manual_levels` |
| límites | exige hedge mode, lado libre, bot vivo y latiendo, sin `HALT` | `do_manual` |
| registro | `state/manual_result.json` + fila `manual` en `ledger57.csv` + alerta | `_run_manual` |

Verificación medida (ciclo completo por los botones, no por curl):

1. **LONG 100 USDT** → `manual_result` `ok:true`, `qty 0.002`, `entry 47631.0`,
   `stop 47392.85`, `tp 48107.31`, `risk_usd 0.48`. En el venue: posición `LONG 0.0020
   @ 47631.1`, `STOP_MARKET 47392.90 NEW` (algoId 1000000327576486) y `LIMIT SELL
   48107.40`. `live.json` con `status:"manual"` y ambos ids.
2. **Cerrar L** → `manual_result` `ok:true`, `LONG cerrado a mercado: 0.002 @ 47631.1`;
   venue `positions []`, `openOrders 0`, algo `CANCELED`; `live.json.positions {}`;
   ledger fila `manual` con pnl `+0.0289` USDT y `+0.0606 R`.
3. Fricción medida en un ciclo abrir/cerrar de 0.002 BTC (≈100 USDT): `-0.0383` USDT
   en el ciclo plano y `+0.0289` en el favorable; fees ≈ 0.04 USDT por ida y vuelta
   (0.08R sobre un stop de 0.48 USDT). Con ese coste un edge menor de ~0.1R no paga.

Bug cazado en la primera prueba en vivo (2026-12-13): `setups()` devuelve `side` como
entero ±1 y sin `side_num`, así que `_levels` lo leía como SHORT y colocaba el stop
arriba en un LONG; la posición se cerraba sola al instante. Corregido en
`_manual_levels` (normaliza `side_num`, filtra por `side_name` y exige geometría
`stop < entry < target`), en `_protect` (escribe los niveles recalculados **antes** de
colocar, porque `tp_place` leía el `target` viejo) y con un cinturón en `_run_manual`
que cierra si los niveles no son coherentes. Además el truncado al `stepSize` dejaba
50 USDT en 47.6 (mínimo 50): ahora sube un step.

Pruebas automáticas: `python tests/test_manual57.py` → **29 OK / 0 FALLO** (sin red,
sin tocar `state/`). Cubre niveles, TTL, la cola y el gate `CONFIRMAR`.

## Volume Profile: ¿está el stop dentro de un HVN? (medido 2026-12-13)

Hipótesis a batir: *«el stop de 0,5–1,2 % cae dentro del nodo de volumen y el ruido
del propio nodo lo barre, así que hay que moverlo detrás del HVN»*.

Medición sobre los trades ya simulados (`results/bt_2025-12_2026-11_cost025_nopartial.json`,
310 operaciones, coste 0,25, sin parcial) y las velas 5m de 2025-12 a 2026-11
(105.120 barras). Perfil: bins de 0,1 %, volumen de cada vela repartido uniforme en
`[low, high]`, ventana estrictamente anterior al fill (sin look-ahead).
**HVN = bin con volumen ≥ 0,8 × volumen del POC**; VA70 = valor que acumula el 70 %.

```
python backtest/hvn_stops.py --window 288 --hvn 0.8
for w in 288 864 2016 5760; do for h in 0.8 0.5; do python backtest/hvn_stops.py --window $w --hvn $h; done; done
```

Ventana 24 h (288 velas), HVN 0,8×POC — 303 operaciones con perfil (7 sin histórico previo):

| cohorte | n | % que acaba en stop | avgR |
|---|---|---|---|
| todas | 303 | 57,8 | +0,061 |
| **stop dentro de HVN** | **17** | 52,9 | **+0,306** |
| stop fuera de HVN | 286 | 58,4 | +0,047 |
| stop dentro del VA70 | 117 | 53,8 | +0,247 |
| entry dentro del VA70 | 252 | 57,1 | +0,090 |
| entry fuera del VA70 | 51 | 62,7 | −0,080 |

De los **176 stops**, sólo **9 (5,1 %)** tienen el stop dentro de un HVN y **63 (35,8 %)**
dentro del VA70. Ensanchando la ventana: 19–20 de 176 con 7 días, 23 con 20 días.

Por qué: **el nodo de 24 h mide 0,94 % de ancho y el stop 0,72 %** (ratio 0,8×);
a 20 días el nodo mide 3,52 % y el stop queda dentro el 26 % de las veces. El stop
no está «dentro del nodo» porque el nodo corto es del tamaño del propio stop.

Barrido de 8 combinaciones (ventanas 24 h / 72 h / 7 d / 20 d × HVN 0,8 / 0,5):

- La cohorte «stop en HVN» rinde **igual o mejor**, nunca peor: +0,11 a +0,45 R
  frente a +0,00 a +0,05 R del resto. Dirección **contraria** a la hipótesis.
- Ningún corte llega a z = ±2 (máximo |z| = 1,62 con n=41). No es señal, es muestra.
- «Entry dentro del VA70» separa a favor en 24 h (+0,090 vs −0,080) y 72 h
  (+0,166 vs −0,181, z = −1,65), pero **se invierte** a 20 días (−0,032 vs +0,239):
  dependencia de escala, no edge.

**Veredicto: hipótesis rechazada, no se toca el stop.** El filtro «no operar si el
stop nace en el nodo» habría eliminado las 17 operaciones de +0,306 R. El perfil de
volumen no explica los 178 stops perdidos del backtest; la palanca sigue siendo el
target y la fricción (0,175 R por operación), no la colocación del stop.

## Volume Profile: target en VAH/VAL contra el cubo de OI (medido 2026-12-13)

Segunda palanca, mismo método: mismos 310 trades, misma entrada, mismo stop, **solo
cambia el TP**. Antes de comparar nada, el simulador clona el bucle de salida de
`backtest57.run` y se valida contra el R ya publicado: `max|dR| = 0,00e+00` en
**303/303** operaciones (310/310 en las ventanas largas) → el clon reproduce el motor
bit a bit, así que la diferencia que salga es del target, no del código.

```
python backtest/va_target.py --window 288 --va 0.70
for w in 288 864 2016; do for v in 0.50 0.70 0.85; do python backtest/va_target.py --window $w --va $v; done; done
```

Test pareado (diff = R con TP en VA − R con TP de OI, sobre el mismo trade):

| ventana / VA | n | avgR VA | avgR OI | diff | t | IC95 de la diff |
|---|---|---|---|---|---|---|
| 24 h / 50 % | 264 | −0,099 | +0,049 | **−0,148** | **−2,13** | [−0,285, −0,012] |
| 24 h / 70 % | 292 | −0,015 | +0,064 | −0,078 | −1,14 | [−0,214, +0,057] |
| 24 h / 85 % | 303 | +0,001 | +0,061 | −0,060 | −0,93 | [−0,188, +0,067] |
| 72 h / 50 % | 218 | +0,033 | +0,103 | −0,069 | −0,93 | [−0,216, +0,077] |
| 72 h / 70 % | 249 | +0,019 | +0,093 | −0,074 | −1,06 | [−0,212, +0,064] |
| 72 h / 85 % | 284 | +0,029 | +0,040 | −0,011 | −0,16 | [−0,147, +0,125] |
| 7 d / 50 % | 199 | +0,009 | +0,112 | −0,102 | −1,14 | [−0,278, +0,074] |
| 7 d / 70 % | 239 | +0,065 | +0,082 | −0,018 | −0,21 | [−0,182, +0,147] |
| 7 d / 85 % | 265 | +0,072 | +0,072 | −0,001 | −0,01 | [−0,153, +0,151] |

**El target de OI gana o empata en 9 de 9**: la única diferencia significativa es
contra el VA (−0,148 R, t = −2,13). La razón es aritmética, no estadística:

| | TP = cubo de OI | TP = VAH/VAL |
|---|---|---|
| rr medio | 2,61 | 1,41 |
| % de targets alcanzados | 26,7 % | 50,3 % |
| break-even de acierto con coste 0,226 R | 34,0 % | 50,9 % |
| margen del TP | **−7,3 pts** | **−0,6 pts** |
| avgR global | **+0,064** | **−0,015** |

Duplicar el acierto (26,7 → 50,3 %) no compensa bajar el rr a la mitad: el break-even
sube a 50,9 % y el acierto se queda justo debajo. Con el TP actual el sistema pierde
por acierto (−7,3 pts), no por colocación del target; mover el TP hacia el valor
cambia el déficit de sitio, no lo elimina, y encima recorta el rr.

Variante «VA solo si rr ≥ 2, si no se opera» (9 combinaciones): la mejor es 7 d / 85 %
con cartera de +0,105 R en 265 trades frente a +0,072 R del sistema actual, y la
diferencia pareada en el subconjunto seleccionado es **−0,021 R a favor del OI**
(+0,165 VA vs +0,186 OI, n=169). Elegir esa combinación entre 9 después de ver los
resultados es sobreajuste; el criterio fijado antes (+0,20 R, n ≥ 100, IC95 sin cruzar
cero) **no lo cumple ninguna**.

**Veredicto: rechazada también.** Volume Profile no aporta ni el stop (§ anterior) ni
el target. De las cuatro palancas propuestas, dos están muertas por medición, el filtro
por contexto de valor es inestable (se invierte según la escala) y la única viva sigue
siendo quitar el parcial a 1 R (+0,214 R por operación, ya medido) y bajar la fricción.

## Barrido de configuración completo (`tune57.py`, medido 2026-12-13)

Se midieron **55 variantes** sobre el motor, cada una cambiando **un** parámetro respecto
a la base, con criterio fijado **antes** de mirar el test:

- base = `config.json` + sin parcial + `max_cost_r 0.25` → train n=181, avgR **+0,122** · test n=138, avgR **−0,020**
- TRAIN 2025-12…2026-05 · TEST 2026-06…2026-11 (6 + 6 meses, 105.120 velas 5m)
- promoción: Δtrain ≥ +0,03, Δtest ≥ +0,02, n≥100/50, `mpos_tr` ≥ 4, dd_test ≤ 2× base
- controles: `random` −0,118 (test) y `mirror` −0,501 (test) → el motor distingue señal de azar

| etapa | celdas | mejor Δtrain | mejor Δtest | pasa criterio |
|---|---|---|---|---|
| `sel` (selección) | 24 | +0,135 (`imb0.2`, test −0,114) | +0,001 (`tradesday2`) | 0 de 24 |
| `gest` (gestión) | 18 | +0,032 (`cost0.2`, test −0,048) | +0,114 (`rr3`, train −0,099) | 0 de 18 |
| `ctx` (contexto) | 13 | +0,008 (`mtf_enforce`, test −0,016) | +0,041 (`fund0.005_rec`, n=78) | 0 de 13 |

Una sola celda de las 55 es positiva en los dos tramos a la vez: `tmax5`
(`target_max_distance_pct 5.0`) con Δtrain +0,005 y Δtest +0,018 — dentro del ruido y
por debajo del umbral; en el walk-forward de 12 meses da +0,058, peor que la base.
Fuera de eso el patrón dominante es **train+/test−** (o al revés): `approach1`
+0,162/−0,041, `imb0.2` +0,135/−0,114, `stop0.6_1` −0,617/+0,061. `score7/9/12`,
`buckets3/4`, `maxdist1/1.5`, `cascade_*`, `fund0.01+` y `dailyloss` dan **exactamente**
el resultado de la base: esos filtros no muerden en este registro.

Walk-forward de los 5 finalistas sobre los 12 meses (`wf57.py`, bootstrap mensual 5.000):

| id | n | avgR | sumR | IC95 normal | IC95 mensual |
|---|---|---|---|---|---|
| `base_c025` | 310 | **+0,062** | +19,23 | [−0,116, +0,240] | [−0,123, +0,256] |
| `rr3` | 285 | +0,046 | +12,97 | [−0,168, +0,259] | [−0,148, +0,269] |
| `rr25` | 302 | +0,021 | +6,20 | [−0,172, +0,213] | [−0,168, +0,221] |
| `rr3_c020` | 171 | +0,041 | +7,02 | [−0,206, +0,288] | [−0,102, +0,177] |
| `rr3_tmax5` | 311 | +0,058 | +17,98 | [−0,146, +0,261] | [−0,153, +0,292] |

Los cuatro trimestres de `base_c025`: +0,136 / +0,108 / +0,097 / **−0,137**. Mes a mes va
de −0,515 (2026-10) a +0,613 (2026-04) con ~25 operaciones al mes. **Todos** los IC95
cruzan cero, también el mensual: con esta muestra (310 operaciones, sd ≈ 1 R) el intervalo
es ±0,18 R, así que el sistema no puede demostrar ni +0,06 ni −0,06.

**Veredicto del barrido: la base es la mejor configuración medida y ninguna palanca la
supera fuera de muestra.** El «edge» de +0,062 R es indistinguible de cero.

## Configuración final aplicada (2026-12-14, `rules_version 2026-12-14.1`)

| parámetro | antes | ahora | por qué |
|---|---|---|---|
| `partial_pct` | 50.0 | **0.0** | quitar el parcial a 1 R vale **+0,214 R/op** (medido en 12 meses: −0,152 → +0,062) |
| `max_cost_r` | 0.35 | **0.25** | la fricción se come **0,202 R** de un bruto de **+0,264 R**; por encima de 0,25 R el trade no paga |

Fricción medida sobre las 310 operaciones de la config final (2026-12-14): stop medio
0,72 % del precio → **0,202 R** de coste por trade (mediana 0,207; p10 0,144; p90 0,242).
Edge bruto implícito **+0,264 R** menos fricción **0,202 R** = **+0,062 R** neto: el 77 %
del edge se lo come el coste. Ese es el techo real de esta estrategia con el stop actual,
y por eso `max_cost_r 0.25` (que corta justo por encima del p90) es el ajuste correcto.

Identidad de coste verificada entre backtest y live: backtest `0.0002·2 + 0.0005 + 0.0005
= 0,0014`; live `(0,05·2 + 0,02·2)/100 = 0,0014`. El filtro `max_cost_r` selecciona el
mismo conjunto en los dos sitios.

Comprobado tras el cambio: `--check` OK (hedge mode, cuenta plana, sin huérfanas),
`tests/test_manual57.py` todo OK, bot relanzado con `--loop 15` y evaluando la vela
en curso sin parcial (`part_qty = 0` no ejecuta el bloque, el stop ya no se mueve a BE).

**Lo que esta config no es:** no es un ganador demostrado. Con 310 operaciones y
±0,18 R de intervalo, para detectar +0,20 R harían falta ~600 operaciones (unos 24 meses
a 26/mes). Mientras eso no llegue, BOT57 se queda en **testnet**, no en real.


## Revisión de código y parches de riesgo (medido 2026-12-14)

Auditoría del camino en vivo, sin tocar parámetros. Siete fallos reales corregidos en
`testnet57.py` y `bot57.py`, cada uno con su prueba.

| # | fallo | efecto en vivo | corrección |
|---|---|---|---|
| 1 | el parcial a 1 R estaba **hardcodeado al 50 %**; `partial_pct` no se leía | con `partial_pct: 0.0` el bot seguía cerrando medio trade a 1 R y moviendo el stop a break-even: **−0,214 R/op** frente a la config medida | `_partial_qty()` lee `partial_pct` y `partial_at_r`; con 0 devuelve 0 y el bloque no se ejecuta |
| 2 | al cerrar por stop o TP no se cancelaba la orden contraria | el stop que sobraba cerraba la **siguiente** posición del mismo lado | `algo_cancel`/`tp_cancel` antes de cerrar y `_drop_protection` al detectar cierre externo |
| 3 | cualquier excepción al consultar el stop se leía como «orden perdida» | un corte de red reponía un stop duplicado o cerraba a mercado una posición protegida | `algo_state()`/`tp_state()` devuelven `live`/`gone`/`unknown`; con `unknown` se **reintenta** el ciclo, sin reponer ni liquidar |
| 4 | la cancelación de un límite caducado se daba por hecha | si el DELETE fallaba o la orden ya estaba llena, salía de `pending` y podía llenarse **sin stop** | tras cancelar se **re-consulta la orden**; solo se retira de `pending` si el estado confirma cancelada |
| 5 | `live.json` ilegible se leía como `{}` | al arrancar, el barrido de huérfanos cancelaba los **stops reales** | `load_state()` lanza `StateCorrupt`, **deja el archivo en su sitio**; `--check` y el arranque salen con **código 3** sin tocar nada; el vigía detecta el estado roto, pone stops de emergencia y **no guarda** |
| 6 | los cierres reconstruidos desde el exchange no descontaban la comisión | el PnL del ledger salía bruto y `reason` ponía «target» a cualquier cierre | `pnl = Σ realizedPnl − Σ commission`, columna `fee`, y `reason` se decide comparando con stop y target (`otro` si no encaja) |
| 7 | `filters()` descargaba `exchangeInfo` (~1 MB, 800 símbolos) en cada uso; `snapshot()` no cacheaba | el ciclo gastaba segundos de red por vuelta | caché con TTL: `filters` 1.800 s, mapa **10 s** (con copia, para que nadie mute lo cacheado) |

**Añadido a la guarda del barrido:** antes de cancelar nada, `sweep_orphans()` lee
`/fapi/v2/positionRisk`; si hay posiciones en el exchange que el estado no conoce, o si
la consulta falla, **no barre** y lo avisa.

### Medición de la caché (dos llamadas seguidas, 2026-12-14)

| llamada | 1.ª (red) | 2.ª (caché) | factor |
|---|---|---|---|
| `filters("BTCUSDT")` | 0,540 s | 0,000015 s | ×36.000 |
| `snapshot(cfg)` | 1,740 s | 0,002630 s | ×660 |

Un ciclo pedía el mapa 2–3 veces y los filtros hasta 5: de ~6 s de red a ~2 s.

### Pruebas (todas en verde, 2026-12-14)

```
python tests/test_manage57.py             # 88 comprobaciones: los 21 fallos acumulados
python tests/test_manual57.py             # 29 comprobaciones (incluye 10 del DESK real)
python tests/test_reglas_2026_12_12.py    # FALLOS: ninguno
python tests/test_protector_watch.py      # FALLOS: ninguno
# total 2026-12-14: 148 comprobaciones, 0 fallos
```

`test_manual57.py` busca el panel en `../BOT_DESK_57/DESK`, `../bot57-desk/DESK` y
`../DESK`, en ese orden, y lo dice en la salida (`DESK: usando …`). Antes apuntaba a
una ruta inexistente y las 10 pruebas del DESK se omitían siempre: se quedaba verde
sin haber comprobado nada. La copia canónica es
`https://github.com/atenciaj/bot57-desk`.

`test_manage57.py` usa un exchange simulado (`unittest.mock`) y un `state/` temporal: no
toca red ni el estado del bot. Cubre la terna `live|gone|unknown`, el parcial con
`partial_pct` 0/50, el `SystemExit` de `live.json`, el neto de comisión, el barrido
bloqueado por posición desconocida y que un stop `unknown` ni se repone ni se liquida.

### Dato del ledger que confirma el fallo 6

La fila `2026-12-13 21:18 LONG 47408.5 → 47402.8, r −0,024, reason target` es un cierre
perdedor etiquetado «target»: con la corrección se anota `otro`. No hay ninguna fila
`parcial` en el ledger (4 filas, todas `qty 0.002` cerradas enteras).

### Lo que sigue pendiente

* **`newClientOrderId` + conciliación por ciclo**: si se pierde la respuesta al enviar una
  orden, el bot no la registra. Hoy la red de seguridad es `--check` y el barrido; la
  adopción automática de posiciones huérfanas **no** está implementada (no se pudo probar
  hoy: el límite `max_trades_day 4` ya estaba consumido en testnet).
* **`liqmap` ya viaja dentro del repo** (resuelto el 2026-12-14): se copió desde
  `../BOT56` (idéntico, md5 `a84b62d5`) a `BOT57/liqmap.py`; `bot57.py` y
  `backtest/backtest57.py` lo buscan en la raíz del repo. Solo stdlib, sin
  dependencias. Un clon limpio arranca sin BOT56.
* **paper ≠ live**: `state/paper.json` corre otra estrategia (detect/barrido/rechazo), así
  que sus cifras no son comparables con las del live.

## Segunda ronda de parches de riesgo (2026-12-14, madrugada)

Casos que JAGA reprodujo con un exchange simulado y que la primera ronda **no** cubría.
Todos corregidos en `testnet57.py` / `watch57.py` / `bot57.py`, cada uno con su aserción.

| # | caso | qué pasaba | corrección |
|---|---|---|---|
| 8 | límite caducado con **llenado parcial** | se cancelaba, quedaba `CANCELED` con `executedQty > 0`, se borraba de `pending` y la posición quedaba **sin stop** | manda `executedQty`, no el `status`: si `q > 0` no se hace `pop` y `manage()` la promueve (pone stop) en el mismo ciclo |
| 9 | `_cancel_pending` con **−2011** | el error puede significar «ya se llenó», pero la orden se olvidaba igual | el `except` del `DELETE` re-consulta la orden; si no se puede confirmar cancelada devuelve `False` y `manage()` decide con el estado real |
| 10 | **stop por software** | el cierre cancelaba primero el stop: si el cierre fallaba, la posición quedaba desprotegida | orden invertida: `_close()` **primero**, `algo_cancel`/`tp_cancel` después, solo si el cierre devolvió `True`. Aplicado en los **tres** caminos: `manage()`, cierre manual del DESK (`_run_manual`) y `reset_entries()` |
| 11 | falla reponer el stop **y** el cierre | el `except: pass` borraba la posición de `pending` sin anotarla: se perdía la fila del ledger | `pop` solo si `_close()` funcionó; si el cierre salió, `_record(reason="fill_sin_stop")`; si no, la posición **queda** en `pending` y se reintenta (también en la apertura manual sin stop) |
| 12 | guarda de `sweep_orphans` | comparaba solo el símbolo: con un LONG conocido, canceló el stop de un **SHORT desconocido** | la guarda compara `(symbol, positionSide)`; un lado no inventariado bloquea el barrido |
| 13 | `live.json` corrupto | `SystemExit` no lo captura `except Exception` → el **vigía moría**; y al apartar el archivo el siguiente arranque empezaba con estado vacío | `StateCorrupt` (excepción normal), archivo **intacto**, bot sale con código 3; el vigía valida el JSON por su cuenta, pone stops de emergencia y **no** reescribe `live.json` |
| 14 | caché de `snapshot` con TTL 25 s y ciclo 15 s | en ciclos alternos se decidía con un precio de hasta 25 s | TTL **10 s** < ciclo: cada ciclo trae mapa fresco |
| 15 | `save_state` solo al final de `manage()` | una excepción a mitad dejaba el estado viejo → filas de ledger duplicadas en la pasada siguiente | `save_state` dentro de `try/finally`: se guarda lo que haya avanzado, haya excepción o no |

### Comandos y verificación de esta ronda

```
python tests/test_manage57.py             # 88 OK, 0 FALLOS  (exit 0)
python tests/test_manual57.py             # todo OK
python tests/test_reglas_2026_12_12.py    # FALLOS: ninguno
python tests/test_protector_watch.py      # FALLOS: ninguno
python testnet57.py --check               # claves presentes, hedge True, balance 5024.89011033, 0 pos / 0 límites
```

Dos medidas del test que conviene tener a mano: `snapshot ttl <= ciclo (10 s): 10.0` y
`vigía con estado ilegible: NO sobrescribe live.json: []`.

### El DESK apuntaba a una copia congelada

`BOT_DESK_57/DESK/serve.py` resolvía `BOT57 = ../BOTS/BOT57`, una copia del 10–11 de
diciembre. Con el bot vivo en `BOT-PROYECTO/BOT57` el panel decía **FLAT / pid null** y
`hedge: false` (las claves se buscaban en `BOT_DESK_57/BOT/.env`, inexistente). Ahora
resuelve al bot real y a `BOT-PROYECTO/BOT55/.env` si existen, con la copia como último
recurso. Verificado: `alive true, pid 3076, hedge True, mark 47334.19`,
`min_rr 2.0 / max_cost_r 0.25 / partial_pct 0.0`.

### Tercera pasada: los parches que faltaban fuera de `manage()`

Las pruebas de la segunda ronda parcheaban `_close` y `_record`, que es justo lo que
ocultaba el defecto: el arreglo estaba en `manage()` y en la rama `parcial_fallo`, pero no
en los demás caminos que cierran o sueltan posiciones. Revisados los cinco, cuatro estaban
mal:

| sitio | qué hacía | ahora |
|---|---|---|
| `_promote` (límite llenado sin stop) | `except Exception: pass` al cerrar y `pop` incondicional: un cierre fallido se olvidaba sin fila de ledger | `pop` solo si `_close` devolvió orden; si salió, `_record(fill_sin_stop)`; si no, sigue en `pending` con alerta y se reintenta |
| `_run_manual` cierre del DESK | `_drop_protection` + `tp_cancel` **antes** de `_close`: si el MARKET fallaba, la posición quedaba desnuda | `_close` primero; stop y TP se cancelan solo con el cierre confirmado |
| `_run_manual` apertura manual sin stop | `except: pass` al cerrar y `pop` incondicional del estado | si el cierre de emergencia falla, la posición **se queda** en `live.json` (para que `manage()` y el vigía la vean) y se lanza `RuntimeError` avisando de que sigue abierta |
| `reset_entries` | `algo_cancel` + `tp_cancel` **antes** de `_close` | cerrar primero; las protecciones solo se cancelan si el cierre funcionó; si no, la posición y su stop se quedan y el error se acumula |

Las pruebas nuevas (`tests/test_manage57.py`, 26 aserciones más) ejecutan el código **real**
de `_promote`, `_run_manual` y `reset_entries` con un exchange simulado, en vez de doblar
`_close`/`_record`; y cubren `manage()` de punta a punta con una orden `CANCELED` con
`executedQty = 0.002` (sale de `pending`, se coloca **un** stop en 47424.0 y la posición
queda con `stop_id`). Verificación de la cuenta tras la suite: `0 posiciones / 0 límites`
— los tests no dejaron órdenes reales.








