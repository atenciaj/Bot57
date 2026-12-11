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

## Arranque con log

El `.vbs` arranca oculto con `pythonw` y no deja rastro. Para tener log:

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File "C:\Users\joseg\HERMES\BOTS\BOT57\start_testnet57.ps1"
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
3. Rellena `C:\Users\joseg\HERMES\BOTS\BOT57\.env` con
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


