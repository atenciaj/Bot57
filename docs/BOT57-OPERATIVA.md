# BOT57 · Funcionamiento operativo de la estrategia

**Documento operativo completo.** Explica qué hace BOT57 vela a vela, qué decide en cada ciclo de 15 segundos, qué órdenes coloca en el exchange, cuándo las cancela y cómo gestiona el riesgo. La última sección recoge las **estadísticas del backtesting**.

| Campo | Valor |
|---|---|
| Símbolo | BTCUSDT (perpetuo lineal USDT, Binance Futures) |
| Temporalidad de señal | 5 m (velas cerradas) |
| Venue de ejecución | Binance Futures — **testnet** (paper real, no dinero) |
| Capital de referencia | 500 USDT (`equity`) |
| Riesgo por operación | 0,5 % = 2,5 USDT |
| Apalancamiento del exchange | 5x aislado |
| Posiciones simultáneas | 2 (una por lado, hedge mode) |
| Cadencia del bucle | 15 s |
| Versión de este documento | 2026-12-12 |

> El "nivel 100x" **no es apalancamiento del bot**. Es la huella que dejan las órdenes a 100x de otros participantes: el precio donde su liquidación se convierte en compra o venta forzada. BOT57 usa ese nivel como **fuente de liquidez** (dónde hay contrapartida), y él mismo opera con 5x.

---

## 1. La hipótesis

Cuando el precio se acerca al precio de liquidación de un grupo grande de posiciones apalancadas, esas posiciones se cierran a mercado obligatoriamente. Si son largos, la liquidación **vende**; si son cortos, **compra**. Esa orden a mercado necesita contrapartida y deja un movimiento con dirección conocida.

BOT57 apuesta a que, en ese punto, el flujo forzado se agota y el precio vuelve: entra **en contra del barrido** (compra en el nivel donde se liquidan largos, vende donde se liquidan cortos) y busca el pool de liquidez del lado opuesto como objetivo.

La hipótesis tiene tres consecuencias operativas, y todo el código está construido alrededor de ellas:

1. **Necesita un mapa del posicionamiento apalancado**, no un indicador de precio.
2. **Necesita entrar con orden límite en el nivel exacto**: una entrada a mercado destruye el edge porque llega después del barrido.
3. **Vive o muere por el coste**: el objetivo es el clúster de liquidez opuesto, hoy a **≥ ~100 pb** (stop mínimo 0,5 % × RR ≥ 2; ejemplo del 11-dic: 134 pb). La fricción de 14 pb es ~10 % del recorrido al objetivo pero **~28 % del riesgo** con un stop de 0,5 % (y ~70 % con un stop de 0,2 %). El problema central es otro: la señal observada (markout ≈ 1–2 pb a 25 min) es mucho menor que la fricción.

---

## 2. Construcción del mapa de liquidez (`liqmap.py`, compartido con BOT55/56)

El mapa se reconstruye con dos series públicas de Binance:

- **Velas 5 m** (`/fapi/v1/klines`, 500 velas ≈ 41 h).
- **Open interest histórico 5 m** (`/futures/data/openInterestHist`, misma ventana).

Método, paso a paso:

1. **Atribución de cada delta de OI a entradas nuevas.** Si en una vela el OI sube y el precio sube, ese aumento se atribuye a **largos** nuevos; si el OI sube y el precio baja, a **cortos** nuevos. Es un modelo, no posiciones etiquetadas: no se sabe de quién es cada contrato, se infiere el lado por el signo del movimiento.
2. **Proyección del precio de liquidación** de cada entrada, con margen de mantenimiento `MMR = 0,005`:

   ```
   largo:  entrada × (1 − 1/L + MMR)
   corto:  entrada × (1 + 1/L − MMR)
   ```

   | Apalancamiento | Distancia a la liquidación |
   |---:|---:|
   | 10x | 9,50 % |
   | 25x | 3,50 % |
   | 50x | 1,50 % |
   | 100x | **0,50 %** |

   Por eso el nivel 100x cae siempre a media décima de porcentaje del precio: es el más cercano, el más operado y el que deja la huella más fina y más repetida.
3. **Peso por recencia.** Cada delta se descuenta con semivida de **12 h**: `peso = ΔOI × 0,5^(edad_h / 12)`. Lo que se abrió hace 12 h pesa la mitad; lo de hace 2 días, casi nada. El mapa describe el posicionamiento *actual*, no la historia.
4. **Agrupación en cubos** de 0,05 % del precio (`bucket_pct`) y **normalización por tier**: cada nivel de apalancamiento se escala por separado para poder comparar zonas de 100x con zonas de 25x sin que el tamaño bruto de una domine.
5. **Suavizado** de la serie por media móvil de 3 cubos y **detección de zonas**: grupos de cubos consecutivos por encima del umbral. Cada zona lleva `from`, `to`, `buckets` (ancho), `score` (masa normalizada), `tiers` (cuántos apalancamientos coinciden) y `tier_ids`.

Salida útil para BOT57: `pools.long_100`, `pools.short_100` y `all_pools` con los tiers 100/50/25.

### 2.1 Una sola geometría: la del venue

El mapa se calcula con los precios del mercado real (`fapi.binance.com`), pero las órdenes se colocan en el venue donde se ejecuta (testnet), que **se desvía** del real. Medido en este proyecto: mediana +0,01 %, banda 5–95 % entre −0,20 % y +0,22 %, picos de ±2 %.

Con un stop de 0,5 % y un objetivo a ≥ 100 pb, un desvío de 0,20 % desalinea el stop un 40 % y el objetivo un 15–20 %: suficiente para convertir una ganancia en una pérdida. Por eso `align_to_venue()` **traslada la geometría** de las zonas al precio del venue antes de operar:

- `basis_pct` = (precio venue − precio dato) / precio dato, recalculado cada 10 s (`venue_align_ttl`).
- Todas las zonas y el rango se reescriben con ese desplazamiento.
- Se guarda `data_price` en cada zona para poder auditar de dónde venía el nivel.

Con esto, el mapa del backtest y el mapa del bot son **la misma función** (`liqmap.zones`): no hay un mapa "de laboratorio" y otro "de producción".

---

## 3. Cómo se elige el nivel exacto de entrada

Dos niveles por ciclo, uno por lado, y los dos dentro del mismo rango operativo.

**Rango operativo** (`price_range`): mínimo y máximo de las últimas **96 velas 5 m cerradas** (8 h). Si el rango mide menos de **0,4 %** (`min_range_pct`), no hay operativa: sin rango no hay extremos, y sin extremos la reversión no tiene sentido. El rango también se publica en `state/live.json` y el DESK lo dibuja como banda.

**LONG** — borde **superior** de la zona de longs más fuerte que esté **por debajo** del precio.
**SHORT** — borde **inferior** de la zona de shorts más fuerte que esté **por encima** del precio.

Filtros aplicados a cada zona candidata (`max_zones`):

| Filtro | Valor | Qué descarta |
|---|---|---|
| `min_zone_buckets` | 2 cubos | niveles de un solo cubo: ruido del mapa |
| `min_zone_score` | 5,0 | zonas con poca masa |
| `min_zone_tiers` | 1 | zonas sin ningún tier reconocido |
| `max_distance_pct` | 2,0 % | niveles demasiado lejos del precio |
| rango 96 velas | dentro de `low..high` | niveles fuera del rango operativo |
| lado | LONG solo debajo, SHORT solo encima | evita operar el nivel equivocado |

Entre las zonas que pasan, se ordena por **peso = `score` × nº de cubos**: masa y anchura a la vez. Una zona ancha con score medio gana a un pico estrecho con score alto, porque el borde de una zona ancha es donde de verdad hay acumulación.

**Geometría de la orden:**

```
LONG : entry = to   de la zona (borde superior, el más cercano al precio)
       stop  = from de la zona × (1 − 0,08 %)     ← detrás de toda la zona
SHORT: entry = from de la zona (borde inferior)
       stop  = to   de la zona × (1 + 0,08 %)
```

El stop va **detrás de la zona entera**, no a una distancia fija: si el precio atraviesa el pool sin frenar, la idea está rota. Después se acota:

- si la distancia supera `max_stop_pct` 1,2 % → se descarta la señal (el pool es demasiado ancho para este riesgo);
- si queda por debajo de `min_stop_pct` 0,5 % → se **ensancha** hasta 0,5 %.

Ese `min_stop_pct` es una de las reglas del 7-dic-2026, y es puramente económica: con 0,14 % de fricción ida y vuelta, un stop de 0,2 % hace que el coste sea el **70 % del riesgo**; a 0,5 % baja al **28 %**.

### 3.1 Objetivo: liquidez del lado opuesto, nunca un múltiplo de R

El TP no se inventa a 1R o 2R. Se busca el **clúster denso del lado opuesto más cercano** (`_target`) entre los tiers `[100, 50, 25]`:

- tiene que estar a menos de `target_max_distance_pct` 3,5 %;
- tener al menos `min_target_buckets` 2 cubos;
- y dar `rr ≥ min_rr` 2,0.

Si no hay ningún clúster que cumpla, **la señal se descarta**. El código lo dice explícito: un TP inventado a 1,2R no es liquidez, es una distancia arbitraria. En la práctica el R:R medio del backtest salió **2,79**, no 2,0: los objetivos reales del mapa quedan más lejos que el mínimo exigido.

### 3.2 Tamaño y coste

```
risk_eff = (entry − stop) + entry × slip_buffer_pct   (0,12 %)
risk_usd = min(equity × 0,5 %, max_notional × risk_eff / entry)
qty      = risk_usd / risk_eff
notional = qty × entry          (tope 500 USDT)
cost_r   = notional × (0,05 %×2 + 0,02 %×2) / risk_usd
```

**El `slip_buffer_pct` no es cosmética**: en 469 stops del backtest la pérdida media fue **−1,23R** en lugar de −1,00R. El precio de disparo del stop condicional no es el precio de ejecución. Si el riesgo se dimensiona contra la distancia teórica entry→stop, cada stop pierde un 23 % más de lo declarado. Añadiendo la holgura al denominador, la pérdida en stop vuelve a ser 1,00R: con el stop medio de 0,538 %, el tamaño baja **un 18,2 %**. Menos nocional para el mismo riesgo declarado.

`max_cost_r = 0,35` veta la señal si la fricción se come más de un tercio del riesgo. Con `min_stop_pct` a 0,5 % el `cost_r` máximo posible es `0,0014 / 0,005 = 0,28`, así que hoy este veto es un cinturón de seguridad que solo actuaría si alguien bajase el stop mínimo.

**Ejemplo real** (log del 11-dic, SHORT):

```
entry 47577,58 · stop 47878,19 · target 46939,76
risk 300,61 (0,63 %) · risk_usd 2,50 · qty 0,0083 · notional 395,68
rr 2,12 · cost_r 0,222 · distance_pct 0,30
```

Se arriesgan 2,50 USDT para ganar 5,30 si llega al objetivo, con 0,55 USDT de fricción estimada.

---

## 4. Filtros de contexto

### 4.1 Régimen de 1 h — **enforce**

EMA(200) en 1 h sobre las velas del venue, más la pendiente de esa EMA en 6 velas:

- precio > EMA y pendiente ≥ 0 → sesgo **alcista** → solo LONG.
- precio < EMA y pendiente ≤ 0 → sesgo **bajista** → solo SHORT.
- en otro caso → **neutro** → ambos lados.

En modo `enforce` el lado contrario al sesgo **se descarta**. Es una regla del 7-dic-2026. Si la lectura falla (sin datos), el régimen **falla abierto**: no bloquea, anota el error. Un filtro que se cae no debe apagar el bot.

**Nota de coherencia**: el régimen lleva en `enforce` desde el 7-dic sin una medición A/B publicada, mientras que el MTF (abajo) se mantiene en `shadow` con el argumento contrario. Los dos criterios no son el mismo, y el forward del 7 al 11 de dic coincide con una caída sostenida: el régimen empujó **41 de 60 operaciones a SHORT**.

**El A/B ya está medido** (2026-12-12, `--no-regime`):

| | n | R medio | suma R | PF | LONG/SHORT |
|---|---:|---:|---:|---:|---|
| Con régimen (vigente) | 949 | **−0,152** | −144,21 | 0,751 | 481 / 468 |
| Sin régimen | 1141 | −0,180 | −205,70 | 0,704 | 690 / 451 |

Ficheros: `backtest/results/bt_2025-12_2026-11_none.json` y `..._none_noregime.json`.

Lectura: el filtro descarta 192 operaciones cuya pérdida media era peor que la del resto, y mejora el R medio en +0,028. **Pero la diferencia no es significativa** (t = −0,55 sobre el error típico combinado de 0,051), así que el régimen no está demostrado como beneficio: está demostrado como **no dañino**. Ninguno de los dos brazos gana. Por eso se queda en `enforce` —cambiarlo sería repetir el error de decidir por intuición— y por eso el problema del bot no es este filtro: es la señal, que pierde en ambos brazos.

### 4.2 Contexto multi-temporal — **shadow**

Se evalúan 1m, 15m, 1h, 4h y 1d con dos medidas repetibles:

- ADX(14) con +DI/−DI → fuerza y dirección;
- pendiente de EMA(50) → dirección sostenida (no una vela suelta).

Cada temporalidad se clasifica en alcista / bajista / lateral y se suma **ponderada por jerarquía** (1m 0,5 · 15m 1,0 · 1h 1,5 · 4h 2,0 · 1d 2,5) en un score de −1 a +1: positivo = el camino fácil son los largos.

Hoy está en `mode = "shadow"`: **se anota en la señal, en el log y en el DESK, pero no bloquea**. `mtf_gate` devuelve siempre `True` mientras el modo no sea `enforce`. Está en sombra a propósito: es un filtro sin medición propia todavía, y activarlo antes de medirlo sería cambiar la estrategia por intuición.

### 4.3 Asimetría SHORT > LONG

El SHORT nunca puede quedar por debajo del LONG: si el nivel de corto está a menos de **0,25 %** (`min_entry_gap_pct`) del nivel de largo, el SHORT se descarta. Dos órdenes a la misma altura en hedge mode serían un spread cruzado pagando comisión dos veces.

### 4.4 Proximidad para colocar la orden

La orden límite **solo se coloca si el precio está a ≤ 0,6 %** del nivel (`limit_approach_pct`). Si el nivel está a 1,5 %, no se deja una orden esperando: se espera a que el precio se acerque. Esto evita órdenes colgadas durante horas a precios que ya no significan nada.

---

## 5. Ciclo operativo: qué pasa cada 15 segundos

`main()` en `testnet57.py`. Cada iteración, en este orden exacto:

| # | Paso | Qué hace |
|---|---|---|
| 1 | `manage()` | Gestiona lo que ya está vivo en el exchange: promociona fills, protege, mueve a break-even, cierra. |
| 2 | `snapshot()` | Recalcula mapa 100x + precio del venue + régimen + MTF + rango. |
| 3 | `recalc_pending()` | Revisa las órdenes límite en reposo: ¿el nivel sigue vigente? |
| 4 | `setups()` | Genera LONG y SHORT candidatos con todos los filtros de §3 y §4. |
| 5 | `open_signal()` | Coloca la orden en el lado libre, solo si pasa el gate `can_open_live()` — los once controles del §7. |
| 6 | Guarda estado | `range`, `mtf`, `last_bar` en `state/live.json`. |
| 7 | `heartbeat()` | `state/heartbeat57.json` con ts, pid, nº posiciones, nº pendientes. |
| 8 | `sleep` | 15 s. Si hubo excepción: 30 s y sigue. |

Detalle importante: **el paso 1 va antes del 2**. Primero se protege lo que existe, después se busca lo nuevo. Un fallo al leer el mapa no puede dejar una posición sin stop.

### 5.1 Paso 1 — `manage()`

1. **Lee posiciones del exchange** (`/fapi/v2/positionRisk`). Lo que existe allí es la verdad, no lo que diga `live.json`.
2. **Adopta posiciones huérfanas**: si hay una posición en el exchange sin entrada en el estado, la registra (`_record_external`) antes de tocarla.
3. **Protege**: si la posición no tiene stop o TP vivos, los repone (`_protect`).
4. **Parcial**: al alcanzar **1,0R** cierra el **50 %** a mercado y mueve el stop a **break-even**. Un trade que llegó a 1R ya no puede perder.
5. **Cierre**: si el precio tocó stop o TP, cancela la protección restante (`_drop_protection`) y aplana.
6. **Sanea huérfanas**: `sweep_orphans()` cancela órdenes abiertas en el exchange que no pertenecen a ninguna posición ni pendiente del estado.

`_protect` es **idempotente**: si el stop ya existe no lo duplica (el intento devuelve `-2022 ReduceOnly Order is rejected` y se ignora). Antes de aplanar se llama a `_drop_protection` para no dejar stops huérfanos que luego disparen contra nada.

### 5.2 Ciclo de vida de una orden

```
        setup válido
             │
             ▼
   LIMIT GTC en el nivel  ──►  cada 15 s: RECALC
             │                    ├─ Δ nivel ≤ 0,12 %  → sigue (solo actualiza plan)
             │                    ├─ Δ nivel > 0,12 %  → cancela y recoloca
             │                    └─ 30 min sin llenar → cancela
             ▼
          FILLED en el exchange
             │
             ▼
   _promote(): pasa de pending a position
   _levels():  % del papel → precios absolutos sobre el entryPrice real
   _protect(): STOP_MARKET (MARK_PRICE, priceProtect) + TP limit
             │
             ├─ precio llega a 1R → parcial 50 % + stop a break-even
             ├─ precio toca stop  → cierre
             ├─ precio toca TP    → cierre
             └─ bucle caído y vuelve → adopta y protege en el primer ciclo
```

**Recálculo** (`recalc_pending`): cada 15 s se vuelve a calcular el nivel del mapa. Si el nivel se movió más de **0,12 %** (`pending_recalc_pct`), se cancela la orden y se recoloca en el nivel nuevo. Si sigue vigente, no se toca la orden: solo se actualizan stop, TP y plan en el estado. Un pending llenado **deja de recalcularse**. Log real:

```
RECALC SHORT: nivel vigente 47577.6 (Δ 0.042%)
RECALC nivel cambió 0.249% SHORT entry=47696.5 id=28723561033
LIMIT SHORT 47577.6 qty=0.008 id=28723563686 status=NEW
```

**Timeout**: 30 minutos (`limit_timeout_minutes`). Si no se llenó, se cancela y el ciclo vuelve a empezar.

**Retirada**: si el fill llega con el estado ya cambiado (o el precio se fue), `_retire_filled` lo pasa a `stale_pending` con el motivo, en vez de borrarlo. Ese registro es el que permite auditar qué pasó después.

---

## 6. Ejecución en el exchange (`testnet57.py`)

### 6.1 Preparación de la cuenta

- **Hedge mode obligatorio** (`dualSidePosition = true`): permite LONG y SHORT simultáneos en el mismo símbolo. Si no está activo, el bot **se niega a arrancar** y devuelve código 2. Activarlo: `python testnet57.py --enable-hedge` (solo sobre la cuenta cuyas claves estén configuradas).
- `prepare()` fija **leverage 5x** y **ISOLATED**. Avisos tolerados: `-4046` (ya está en isolated) y `-4059` (no se puede cambiar ahora).
- Aviso recurrente en log: `-4067 Position side cannot be changed if there exists open orders`. No bloquea: el cambio de margen se ignora mientras haya órdenes.

### 6.2 Tipos de orden

| Función | Endpoint | Tipo | Detalle |
|---|---|---|---|
| `place()` | `/fapi/v1/order` | LIMIT **GTC** | entrada; `positionSide` LONG/SHORT; precio redondeado al tick (0,1) y qty al step (0,001) |
| `place()` | `/fapi/v1/order` | MARKET | parcial y cierre |
| `algo_place()` | `/fapi/v1/algoOrder` | `algoType CONDITIONAL` | stop, con `MARK_PRICE` y `priceProtect` |
| `tp_place()` | `/fapi/v1/order` | LIMIT | TP en modo maker (`tp_mode = limit`) |

Filtros de instrumento leídos de `exchangeInfo` público (no firmado), con fallback tick 0,1 / step 0,001 / minNotional 5.

**Stop siempre en MARK_PRICE**: si el índice se mueve raro (mecha o hueco en el contrato), el stop no se dispara por un wick del último precio. **TP en modo límite**: paga maker (0,02 % en vez de 0,05 %). Con el objetivo a ~134 pb, esos 3 pb de diferencia son un 2 % del recorrido, pero un 6 % del riesgo con stop de 0,5 %: importa por la vía del riesgo, no por la del edge.

### 6.3 Protección: cómo se reparte

`_levels()` convierte los porcentajes del plan (calculados en papel) a **precios absolutos sobre el `entryPrice` real** que reporta el exchange. Así, si el fill fue 0,05 % peor que el nivel, el stop y el TP conservan la misma distancia en R y no se descuadra el riesgo.

`_protect()` coloca, de forma idempotente:

1. **STOP_MARKET** `reduceOnly` al precio del plan, con `workingType MARK_PRICE`.
2. **TP LIMIT** al objetivo; si `tp_mode` fuese condicional, se usa `algoOrder` con el último precio.

Si el stop no se puede colocar, **se cierra la posición a mercado**: una posición sin stop es un incidente, no una posición. Ese criterio está escrito en el código desde el 10-dic.

### 6.4 Firma y red

Cada llamada privada va firmada con HMAC SHA256, `timestamp` en ms y `recvWindow` de 10 s. Las claves se leen de `.env` (`BOT57/.env`, y como respaldo `BOT55/.env`). El `.env.example` documenta las variables; **el `.env` real no se versiona y no debe copiarse a ningún documento**.

---

## 7. Gestión de riesgo operativa

Once controles, todos verificados en cada señal por `can_open()` (en vivo, a través de `can_open_live()` sobre una vista derivada de `state/trades`, para que sobrevivan a un reinicio):

| Control | Regla | Valor |
|---|---|---|
| Por operación | riesgo fijo sobre distancia al stop | 0,5 % equity = 2,5 USDT |
| Combinado | suma de `risk_usd` de posiciones abiertas + nueva | ≤ 1,0 % equity = 5 USDT |
| Concurrencia | máximo de posiciones | 2 |
| Por lado | una posición por lado en hedge mode | 1 LONG + 1 SHORT |
| Secuencia | cooldown tras cerrar | 30 min |
| Pool | un mismo pool no se opera dos veces | 0,25 % de tolerancia, 24 h |
| Actividad | máximo de operaciones por día | 4 |
| Pérdida diaria | parada del día | 2 % equity = 10 USDT |
| Pérdida semanal | parada de la semana | 5 % equity = 25 USDT |
| Racha | suma de las últimas 30 operaciones cerradas | ≥ −15R |
| Coste | fricción máxima por operación | 0,35R |

`can_open()` devuelve el motivo de rechazo en el log (`SKIP SHORT cooldown`, `SKIP LONG pool_usado`, `SKIP SHORT daily_loss`…). Un trade rechazado deja rastro; no desaparece en silencio.

**Deduplicación de pools** (`pool_seen` / `note_pool_fill`): cada pool operado se guarda con su `mid` y su hora en `pool_fills`. Un nuevo setup a menos de 0,25 % del `mid` de uno ya operado en las últimas 24 h se rechaza. La lista se trunca a los últimos 40 registros. Razón: el segundo toque del mismo pool ya no tiene la misma masa; el primero la consumió.

**R definido**: 1R = distancia entry→stop = `risk_usd`. Todo se reporta en R, y **toda cifra de rentabilidad lleva su coste en R al lado**.

---

## 8. Redes de seguridad y reconciliación

### 8.1 El incidente que definió las reglas (9-10 dic 2026)

El bucle murió un minuto después de dejar una orden límite. La orden se llenó 8 minutos más tarde y la posición quedó **3 h 12 min sin stop ni objetivo**, mientras el precio cruzaba el objetivo sin nada que ejecutara. Se cerró a mercado: SHORT 49.087,7 → 47.645,7, **+14,42 USDT**, motivo `manual: bucle caido`, registrado en `stale_pending`.

Causa raíz: `manage()` solo protege lo que está en `state/live.json`. Si el proceso muere entre el fill y la promoción, la posición existe en el exchange y no en el estado: nadie la protege.

Lo que se añadió después:

1. **`watch57.py`** — vigía independiente. Late cada 60 s; si el heartbeat tiene más de **240 s** y el PID no existe, **relanza el bucle**. Si ya hay un relanzamiento en curso, espera 120 s antes de insistir. **Y protege por su cuenta**: si hay una posición abierta sin stop en el exchange, repone el plan que haya en `state/live.json` o, si no hay plan, coloca un stop de emergencia a `max_stop_pct` (1,2 %) con TP a 2R, lo anota en el estado (para que `sweep_orphans` no lo cancele al arrancar el bucle) y avisa. Si no consigue colocar la protección en tres ciclos seguidos, **cierra a mercado** y lo registra como incidente. Actúa al segundo ciclo consecutivo del mismo lado para no competir con un `manage()` vivo, que protege en el mismo segundo del fill. Banderas: `--no-protect`, `--protect-now`, `--protect-dry`.
2. **`sweep_orphans()`** al arrancar: cancela órdenes abiertas que no pertenecen a nada.
3. **Adopción de posiciones externas** (`_record_external`) antes de gestionar.
4. **Regla de operación**: `--check` al arrancar, siempre. Posiciones huérfanas adoptadas, pendientes sin dueño anulados.

### 8.2 Chequeo de arranque

`python testnet57.py --check` informa: claves presentes, base del endpoint, estado de hedge mode, balance, posiciones abiertas y límites pendientes con su `order_id`. Es la foto que hay que mirar antes de creer cualquier cosa que diga el panel.

El estado en vivo **se reconcilia antes de actuar**: el exchange manda. `live.json` es una caché de trabajo, no la verdad.

---

## 9. Estado, archivos y panel

| Archivo | Contenido |
|---|---|
| `state/live.json` | `positions`, `pending`, `stale_pending`, `pool_fills`, `range`, `mtf`, `last_bar`, `trades` |
| `state/heartbeat57.json` | `{ts, pid, loop, positions, pending}` — lo que lee el vigilante |
| `state/testnet57.pid` | PID del bucle (5 bytes) |
| `state/testnet57.log` | log operativo (crece ~340 KB en 5 días) |
| `state/operaciones.csv` | ledger cerrado: `abierta_utc, cerrada_utc, lado, entrada, salida, qty, pnl, comision, neto, resultado, parciales, manual, order_ids` |
| **`state/ledger57.csv`** | **ledger auditable (26 columnas)**: cliente + zona + contexto de la señal, `r_mult`, `risk_usd`, `source` (`bot` / `exchange`). Lo escribe el propio bot donde el exchange confirma el cierre |
| **`state/alerts57.json`** | marcas de tiempo del último aviso por nivel (throttle de 300 s) |
| **`state/watch57.json`** | contador de ciclos con posición descubierta por lado (evita que el protector pise a un bucle vivo) |
| `state/liquidaciones.db` | base del colector de liquidaciones (1,66 MB) |
| `state/paper.json` | estado del modo papel (`bot57.py --paper`), separado del live |

**Panel**: `BOT_DESK_57/DESK` (`python serve.py --port 8766` → `http://127.0.0.1:8766`) lee `live.json` y `heartbeat57.json`. Marca en la vela la entrada con `L` o `S`, dibuja el rango como banda con la etiqueta `S>L` y muestra `opened_ts` con hora exacta. El DESK es la vista; el exchange es la verdad.

**Estado a 2026-12-12 04:10 UTC**: bucle activo (pid 17500, heartbeat fresco), 0 posiciones, 0 pendientes, `stale_pending` con 10 registros históricos, rango 46.472,2 – 47.551,9 (2,297 % de ancho, 96 velas), contexto MTF −0,36 (bajista).

---

## 10. Arranque, parada y comandos

```bash
# Motor en papel (sin exchange, sin claves)
python bot57.py --scan           # una foto: zonas, tendencia, contexto, rango, setups
python bot57.py --once
python bot57.py --paper --loop 60
python bot57.py --status
python bot57.py --selftest       # cubre las 4 reglas; debe salir OK

# Adaptador testnet (órdenes reales contra el matching engine de prueba)
python testnet57.py --check          # obligatorio al arrancar
python testnet57.py --once
python testnet57.py --loop 15
python testnet57.py --reset-entries  # anula pendientes y limpia el estado
python testnet57.py --enable-hedge   # solo si la cuenta no está en hedge mode

# Vigía: relanza el bucle y protege posiciones descubiertas
python watch57.py --once             # una pasada (solo avisa: hace falta 2 ciclos)
python watch57.py --once --protect-now   # protege ya
python watch57.py --once --protect-dry   # dice qué pondría, sin enviar nada
python watch57.py --no-protect       # solo vigila, no toca el exchange
```

En este PC se usan lanzadores `.vbs` (sin consola): `BOT57 TESTNET.vbs`, `Vigia 57.vbs`, `Colector 57.vbs`, `Cerrar BOT57 TESTNET.vbs`. `start_testnet57.ps1` fija el directorio de trabajo y arranca el bucle oculto.

**Colector de liquidaciones**: `colector57.py` se suscribe a `@forceOrder` (liquidaciones forzadas reales) y las guarda en `state/liquidaciones.db`, clave primaria sha1 + `insert or ignore` para poder fusionar bases sin duplicar. Hoy corre en este PC; el despliegue en VPS está preparado (`colector57-vps.tar.gz` con `install.sh`, `colector57.service`, `README-VPS.md`) pero **los puertos 22/2222/65002/10022 del VPS dan timeout** hasta abrir el 22 en hPanel.

---

## 11. Límites conocidos

- **Un solo símbolo** (BTCUSDT) y una sola temporalidad de señal (5 m). No hay cartera, no hay correlación.
- **El mapa es un modelo**, no posiciones reales: atribuye por signo del precio. En una vela con OI subiendo y precio plano, el lado es una moneda al aire.
- **Semivida fija de 12 h**: si el régimen de apalancamiento cambia (por ejemplo, migración masiva a 20x), el mapa tarda medio día en reflejarlo.
- **Depende de hedge mode**. En one-way mode el bot no arranca: es una decisión, no una limitación técnica.
- **El contexto MTF no filtra** (shadow). Se registra, se mide, no se usa.
- **La fricción en vivo está medida en parte**: el forward da 6,53 pb de comisión real por operación (0,302 USDT sobre 463 USDT de nocional), frente a los 14 pb que asume el backtest. Es comisión de testnet, **no** incluye el coste de las órdenes límite que no se llenan ni el slippage de un libro con liquidez real, y el modelo sigue estimando 0,05 % por lado como si todo fuera taker. El resultado real en un venue con dinero está entre los dos, y no se sabe dónde.
- **El recolector de liquidaciones solo corre con el PC encendido**: `state/liquidaciones.db` tiene 1,66 MB y crece únicamente mientras el proceso vive. Los huecos de datos no son periodos sin liquidaciones, son periodos sin colector. Además el stream `!forceOrder@arr` emite **como máximo una liquidación por símbolo cada 1000 ms**, así que el mapa es una muestra del libro de liquidaciones, no un censo.
- **El backtest no replica tres reglas live**: cooldown, pérdida diaria y concurrencia simultánea LONG+SHORT (ver tabla de paridad en §12.1). La cifra −0,152R describe un sistema ligeramente más permisivo que el que corre.
- **No hay edge demostrado con dinero real.** Ver §12. El bot está en testnet precisamente por eso.

---

## 12. Estadísticas del backtesting

> Todo lo de esta sección está **medido**, no proyectado. Cada tabla indica el fichero de resultados del que sale.

### 12.1 Metodología

| Elemento | Valor |
|---|---|
| Datos | Binance Vision `futures/um`, BTCUSDT 5 m + métricas de OI 5 m |
| Ficheros | 377 · 25 MB |
| Periodo | 2025-12-01 → 2026-11-30 (365 días) |
| Velas | 105.120 (5 m) |
| Motor | `backtest/backtest57.py` — usa `liqmap.zones`, la **misma** función que el bot |
| Regla de tiempo | *as-of*: en la vela *i* solo se usan datos ≤ *i* |
| Fill | el precio toca el nivel en las 6 velas siguientes (30 min, igual que live) |
| Orden intra-vela | **stop antes que objetivo** (peor caso) |
| Costes | entrada maker 0,02 % · salida taker 0,05 % (stop) + 0,05 % slippage · parcial/TP maker 0,02 % |
| Fricción de referencia | 14 pb ida y vuelta |
| Resultado | `backtest/results/bt_2025-12_2026-11_none.json` (regenerado 2026-12-11 22:57) |

**Paridad backtest ↔ live** — lo que es igual y lo que no. Toda decisión de pasar a dinero real depende de que sean el mismo sistema:

| Elemento | Live | Backtest | Estado |
|---|---|---|---|
| Mapa de liquidez `liqmap.zones` | sí | sí (importa `BOT56/liqmap.py`) | ✅ igual |
| Régimen 1 h `enforce` | sí | sí — `bias_1h()` se aplica **incondicionalmente** (líneas 322-326) | ✅ igual, aunque el fichero se llame `_none` (es "sin cascada", no "sin régimen") |
| Cooldown 30 min | sí | sí, pero **fijo en 6 velas** (`cooldown_bars`), no lee `cooldown_minutes` del config | ⚠️ coincide hoy; divergiría si cambia el config |
| 4 operaciones por día | sí (desde 12-dic) | sí — cuenta **aperturas** (`per_day`), el live cuenta **cierres** | ⚠️ misma cifra, distinto criterio |
| Pérdida diaria 2 % | sí | **sí, con `--daily-loss`** (umbral en R: 2,0 / 0,5 = 4R). En la corrida base **no se aplica** y no cambia nada: con 4 operaciones/día y riesgo fijo, el techo de pérdida diaria es ~5R | ⚠️ opcional, sin efecto con el tope de 4 |
| Dedup de pools (0,25 %, 24 h) | sí | sí | ✅ |
| Recálculo del nivel cada 15 s | sí (si Δ > 0,12 %) | **no** — nivel fijo durante las 6 velas | ❌ falta |
| Proximidad ≤ 0,6 % para colocar | sí | sí (`limit_approach_pct`) | ✅ |
| Concurrencia | 1 LONG + 1 SHORT (hedge) | **un trade a la vez** (`break`, `i = k+1`) | ❌ falta |
| Fill | orden en la cola del libro | toque exacto del nivel, o penetración con `--fill-through-bp` | ⚠️ optimista sin la bandera |
| Stop | MARK_PRICE condicional, slippage real | toque exacto + 0,05 % fijo | ⚠️ aproximado |

**Muestra**: §12.2 y §12.3 usan la corrida de **949** operaciones; §12.4 y §12.5 salen de la corrida anterior de **771** (`docs/backtest-12m.md`), que se conserva como referencia histórica. Donde importa, la cifra sobre 949 está indicada al lado.

### 12.2 Prueba base — 949 operaciones

| Métrica | Valor |
|---|---:|
| Operaciones | **949** |
| Acierto | 49,63 % |
| R medio | **−0,15196** |
| R total | **−144,21** |
| Profit factor | **0,7514** |
| Mejor | +3,0015R |
| Peor | −1,2411R |
| Desv. típica de R | 1,182 |
| t-stat | **−3,96** |
| Racha perdedora máxima | 8 |
| Duración media | 50,6 velas (4 h 13 min) · máx 288 |
| R:R medio | 2,79 |

El t-stat de −3,96 no es ruido: con 949 operaciones, la pérdida media es estadísticamente sólida. **La estrategia, tal como está configurada, pierde dinero después de costes.**

**Por lado:**

| Lado | n | Acierto | R medio | R total |
|---|---:|---:|---:|---:|
| LONG | 481 | 50,1 % | −0,1446 | −69,6 |
| SHORT | 468 | 49,1 % | −0,1595 | −74,6 |

**Por motivo de cierre:**

| Motivo | n | R total | R medio |
|---|---:|---:|---:|
| `stop` | 469 | −577,0 | −1,23 |
| `be` (break-even tras parcial) | 261 | +90,1 | +0,345 |
| `target` | 186 | +323,0 | +1,737 |
| `timeout` | 33 | +19,7 | +0,596 |

Lectura: 49,4 % de las operaciones mueren en el stop a −1,23R (el slippage del stop se come 0,23R extra). El parcial a 1R y el break-even son los que sostienen la curva: 261 operaciones que iban ganando y acabaron en cero o poco. Sin esa gestión, el resultado sería bastante peor.

**Por mes:**

| Mes | n | R total | R medio | Acierto |
|---|---:|---:|---:|---:|
| 2025-12 | 100 | −21,62 | −0,216 | 46,0 % |
| 2026-01 | 87 | −13,02 | −0,150 | 48,3 % |
| 2026-02 | 107 | −13,91 | −0,130 | 52,3 % |
| 2026-03 | 108 | −25,68 | −0,238 | 45,4 % |
| 2026-04 | 85 | −6,41 | −0,075 | 51,8 % |
| 2026-05 | 56 | −11,00 | −0,196 | 48,2 % |
| 2026-06 | 79 | −16,09 | −0,204 | 48,1 % |
| 2026-07 | 64 | −13,35 | −0,209 | 48,4 % |
| 2026-08 | 59 | −8,71 | −0,148 | 52,5 % |
| 2026-09 | 61 | −1,27 | −0,021 | 55,7 % |
| 2026-10 | 63 | **−19,41** | −0,308 | 44,4 % |
| 2026-11 | 80 | **+6,26** | +0,078 | 56,2 % |

**11 de 12 meses negativos.** El único positivo (2026-11, +6,26R) no compensa los 150R perdidos en el resto. No hay un régimen donde la estrategia gane de forma consistente: gana en el mes más volátil y pierde en los once siguientes.

### 12.3 La prueba que separa señal de coste

| Prueba | n | Acierto | R medio | R total | PF |
|---|---:|---:|---:|---:|---:|
| Base (con costes) | 949 | 49,6 % | **−0,152** | −144,2 | 0,75 |
| **Base sin costes** | 949 | 49,8 % | **+0,023** | +21,7 | 1,05 |
| Control: niveles aleatorios | 1.181 | 54,0 % | −0,095 | −112,4 | 0,83 |
| Control: espejo (lado invertido) | 1.193 | 20,9 % | −0,788 | −939,8 | 0,19 |

Conclusión de esta tabla, en una línea: **sin costes la estrategia es una moneda al aire** (+0,023R de media, PF 1,05 sobre 949 operaciones), y con costes pierde 0,152R por operación. El edge bruto existe pero es **7 veces menor que la fricción**.

Los controles confirman que el mapa aporta algo (el espejo pierde −0,788R: la dirección importa, no es un generador de ruido), pero ni de lejos lo suficiente para pagar el peaje.

### 12.4 ¿La entrada acierta la dirección? (markout)

Markout = desplazamiento del precio desde el fill, **sin stop ni objetivo**, en puntos básicos. Medido en la corrida de 771 operaciones (`docs/backtest-12m.md`):

| Horizonte | Media (pb) | Mediana (pb) | t |
|---|---:|---:|---:|
| +5 min | +0,66 | +2,11 | 0,87 |
| +25 min | +2,17 | +3,22 | 1,49 |
| +75 min | −0,15 | +3,32 | −0,07 |
| +150 min | −1,77 | +1,64 | −0,61 |
| +5 h | +0,31 | +0,85 | 0,08 |

La reacción inicial es positiva (+2,17 pb a 25 min) pero **no significativa** (t = 1,49) y **7 veces menor que el coste de ida y vuelta (14 pb)**. La señal ve algo; lo que ve es demasiado pequeño.

Sobre la corrida de **949**, a 25 min: media **+0,99 pb**, desviación típica **38,48 pb**. El intervalo de confianza al 95 % de la media es ±2,45 pb, así que **ni siquiera se distingue de cero**, y menos aún de los 14 pb de fricción. El markout además **se agota** antes del horizonte: a 75 min ya es negativo. La entrada no tiene una ventaja direccional medible en un horizonte operativo.

Un aviso de potencia estadística: con sd de 38,5 pb, detectar un edge de 5 pb con 80 % de potencia exigiría **~474 operaciones por grupo**. No es un experimento barato; con 949 ya se ve que la media ronda 1 pb, no 15.

### 12.5 Sensibilidad a parámetros

Sobre la misma muestra, variando una palanca cada vez:

| Variante | n | R medio | PF |
|---|---:|---:|---:|
| stop 1,0-1,6 % · RR ≥ 2 | 368 | −0,032 | 0,94 |
| stop 1,5-2,5 % · RR ≥ 2 | 142 | −0,007 | 0,98 |
| stop 1,0-1,6 % · RR ≥ 3 | 159 | −0,010 | 0,98 |
| stop 1,0-1,6 % · RR ≥ 1,5 | 491 | −0,099 | 0,82 |
| base sin parcial a 1R | 729 | −0,179 | 0,80 |

Patrón claro: **stops más anchos mejoran el resultado** (de −0,152 a −0,032 con stop 1,0-1,6 %), porque reducen el peso del coste fijo sobre el riesgo y evitan que el ruido saque al trade. Pero ninguna variante llega a positivo: ensanchar el stop arregla parte del problema de coste, no el problema de señal. Y el parcial a 1R **mejora** el resultado (−0,152 frente a −0,179): se queda.

#### Escenarios de paridad con el live (12-dic-2026)

Dos banderas nuevas del backtest, medidas sobre los mismos 12 meses:

| Escenario | n | R medio | suma R | PF | t |
|---|---:|---:|---:|---:|---:|
| Base (`none`) | 949 | −0,152 | −144,21 | 0,751 | −3,96 |
| Fill con trade-through **2 pb** | 937 | **−0,178** | −166,75 | 0,715 | −4,62 |
| Límite de pérdida diaria | 949 | −0,152 | −144,21 | 0,751 | −3,96 |
| Trade-through + límite diario | 937 | −0,178 | −166,75 | 0,715 | −4,62 |
| **Sin régimen 1 h** | 1141 | **−0,180** | −205,70 | 0,704 | −5,28 |

Comandos: `--fill-through-bp 2`, `--daily-loss`, `--no-regime`. Ficheros `bt_..._none_thru2.json`, `..._none_dl.json`, `..._none_noregime.json`.

**1. El fill por toque exacto era optimista, y ahora está cuantificado.** Exigir 2 pb de penetración —el precio tiene que atravesar el nivel, no solo rozarlo— quita solo 12 operaciones (1,3 %) pero empeora el R medio un 17 % (−0,026). Interpretación: los fills que se producen justo en el nivel, sin penetrarlo, son mejores que la media; cuando el precio atraviesa, sigue cayendo y el stop se cobra. El sesgo del modelo antiguo existía y era pequeño en R, no en número de operaciones. Con 2 pb el resultado base pasa de −0,152 a −0,178 → **la referencia conservadora correcta es −0,178R**.

**Qué operaciones se pierden**, comparando la composición de salidas del base con la del fill a 2 pb: `target` 186 → 178 (−8), `be` 261 → 248 (−13), `stop` 469 → 474 (+5), `timeout` 33 → 37. La cuenta no cuadra 1:1 con las 12 operaciones que faltan porque el motor opera de una en una: quitar un trade desplaza las velas ocupadas y reencadena los niveles siguientes. La dirección sí es clara: **se van 21 salidas buenas (target o break-even) y entran 5 stops**, y el win % baja de 49,6 a 48,5. El toque exacto seleccionaba precisamente los fills que mejor se comportaban, que es el sesgo clásico de un modelo de cola del libro. Los dos escenarios con `--daily-loss` son idénticos (`n` 937, R −0,178, mismos motivos): confirma que el límite de 4R/día no llega a morder.

**2. El límite de pérdida diaria no cambia una sola operación.** Con `max_trades_day = 4` y riesgo fijo, el techo de pérdida de un día es 4 × 1,24R ≈ 5R, apenas por encima del umbral de 4R (2,0 % / 0,5 %), y el motor opera **un trade a la vez**: cuando se acumulan las pérdidas ya no quedan operaciones que abrir. En vivo sí muerde, porque LONG y SHORT pueden coexistir y cada uno lleva su propio riesgo. La bandera existe para el día en que se implemente la concurrencia.

**3. Concurrencia sigue sin replicarse.** Es la última diferencia de paridad grande: el backtest nunca está largo y corto a la vez, y el live sí (hedge de una posición por lado). Mientras no se replique, el número del backtest describe un bot más simple que el que corre.

**Verificación de que las dos banderas hacen lo que dicen** (2 meses, 2026-10 → 2026-11):

| Corrida | n | win % | R medio | Lectura |
|---|---:|---:|---:|---|
| base | 148 | 52,0 | −0,079 | referencia |
| `--fill-through-bp 50` | 69 | 1,4 | −1,209 | exigir 50 pb de penetración deja solo los fills que atraviesan el nivel: todos acaban en stop. La bandera muerde |
| `--daily-loss` con umbral 1R (config temporal) | 100 | 49,0 | −0,144 | corta 48 operaciones: el mecanismo del límite diario funciona; con el umbral real de 4R no se activa porque el tope de 4/día llega antes |

### 12.6 Forward en testnet (dinero simulado, reglas reales)

Del `state/operaciones.csv`, 2026-12-07 → 2026-12-11:

| Métrica | Valor |
|---|---:|
| Operaciones | **60** |
| Acierto | 56,7 % |
| Neto | **+27,32 USDT** |
| PnL bruto antes de comisión | +45,46 USDT |
| Comisiones pagadas | 18,14 USDT |
| Neto medio | +0,455 USDT (≈ +0,18R) |
| Bruto ganador / bruto perdedor | 61,60 / 34,28 |
| Profit factor | **1,80** |
| t-stat | **1,39** (no significativo) |

Por día: 2026-12-07 +0,86 (37 ops) · 12-08 +1,31 (2) · 12-09 +4,96 (7) · 12-10 **+20,51** (10) · 12-11 −0,32 (4).
Por lado: LONG 19 ops, 68,4 % acierto, +14,05 · SHORT 41 ops, 51,2 %, +13,27.
Dos cierres manuales (incidente del bucle caído y otro) están incluidos en el neto.

> **El forward no es "con las mismas reglas" en toda la muestra.** Las reglas vigentes (stop mínimo 0,5 %, régimen `enforce`, RR ≥ 2) se introdujeron durante el periodo, y el tope de 4 operaciones por día **no se aplicaba**: `open_signal()` de `testnet57.py` no llamaba a `can_open()`, solo comprobaba posiciones, lado ocupado, `max_positions` y pool. Eso explica las 37 operaciones del 07-dic con un tope de 4. Corregido el 12-dic (gate `can_open_live()`); solo las operaciones posteriores son comparables al backtest. Sin el 07-dic, el neto es +26,46 USDT sobre 23 operaciones: una muestra minúscula.

**Fricción real medida**: 18,14 USDT de comisiones en 60 operaciones = **0,302 USDT por operación ≈ 0,12R** con riesgo de 2,5 USDT, frente a los 0,175R que modela el backtest. En puntos básicos, 6,53 pb sobre 463,3 USDT de nocional medio por operación — la mitad de los 14 pb asumidos. Es comisión de **testnet**: no incluye el coste de oportunidad de las órdenes límite no ejecutadas ni el slippage real de un venue con liquidez de verdad, así que no sustituye la prueba en real.

Lectura honesta: 60 operaciones en 5 días, t = 1,39, **un solo día aporta el 75 % del resultado**. No es evidencia de que la estrategia gane: es evidencia de que el adaptador ejecuta bien (fills, protección, parciales, ledger consistente). El forward prueba la **ejecución**, no el **edge**. Además el periodo coincide con un tramo de tendencia bajista donde el régimen en `enforce` filtraba casi todo a SHORT (41 de 60).

### 12.7 Otras pruebas ya realizadas

Del informe `docs/backtest-12m.md` (misma ventana de datos):

- **Fantasmas** (órdenes límite que nunca se llenaron): restarlas (`--ghosts subtract`) o expirarlas a 24 h (`--ghosts expire:24`) no cambia el signo del resultado. Los fills del backtest no son una ilusión de fills imposibles.
- **Cascada de liquidaciones** (`--cascade veto`): vetar entradas cuando hay cascada en curso tampoco lo arregla.
- **Funding** (`--funding-thr 0,006 --funding-mode paying`): filtrar por funding no aporta un edge significativo.
- **Atribución por volumen taker**: el criterio de mejora se fijó **antes** de mirar resultados (markout a 25 min con `taker_buy_volume` por cubo). Añadir esa condición no lleva la media a terreno positivo.
- **Tiers alternativos** (`config_tiers2.json`): variar los tiers de objetivo no cambia la conclusión.
- **4 h**: sobre 63 operaciones el R medio mejoraba +90 pb, pero n = 63 no distingue de ruido.

### 12.8 Veredicto

Las tres puertas para pasar a dinero real:

| Puerta | Estado |
|---|---|
| 1. Backtest con costes reales del venue | ❌ **−0,152R medio, PF 0,75, t = −3,96 sobre 949 ops** — y −0,178R con fill por trade-through, que es la referencia conservadora |
| 2. Muestra suficiente y no ruido | ✅ n suficiente (949) para concluir — y la conclusión es que **el resultado es significativamente negativo** (t = −3,96) |
| 3. Forward en testnet con las mismas reglas | ⚠️ 60 operaciones, 5 días, t = 1,39 — insuficiente para decidir |

**El bot no pasa a dinero real.** No es una opinión: es la puerta 1 con 949 operaciones detrás. El forward positivo no la compensa, porque 60 trades y un día que aporta el 75 % no son una muestra.

Lo que sí queda demostrado y sirve:

1. **El mecanismo de ejecución funciona**: órdenes límite en el nivel, protección idempotente, parciales, adopción de huérfanas, ledger sin huecos, recuperación tras caída del bucle.
2. **El mapa es la pieza correcta y la única que importa**: backtest y live usan la misma función, con la geometría alineada al venue.
3. **El problema está localizado y no es de parámetros**: es la relación entre el tamaño del edge (~2 pb de markout) y el coste (14 pb). Ningún barrido de parámetros cierra esa brecha; solo la cerrarían:
   - **menos coste** — maker en las dos puntas (≤ 0,01 % por lado) o fee negativo;
   - **más señal** — calibrar el volumen taker con las liquidaciones reales del colector (`forceOrder`), no con OI agregado;
   - **otro objetivo** — 3–5 pb con tamaño grande, en vez de 1–3 % con tamaño pequeño.

Las tres son cambios de estrategia, no ajustes. Mientras no se mida una de ellas con la misma disciplina, BOT57 se queda en testnet.

---

## 13. Reproducir las cifras

```bash
# Datos (377 ficheros, 25 MB)
python backtest/fetch_vision.py --months 2025-12 2026-11

# Prueba base y controles
python backtest/backtest57.py --months 2025-12 2026-11
python backtest/backtest57.py --months 2025-12 2026-11 --no-costs
python backtest/backtest57.py --months 2025-12 2026-11 --random
python backtest/backtest57.py --months 2025-12 2026-11 --mirror

# Diagnóstico, barrido y atribución
python backtest/diag57.py
python backtest/sweep57.py
python backtest/attrib57.py

# Variantes del informe
python backtest/backtest57.py --months 2025-12 2026-11 --ghosts subtract
python backtest/backtest57.py --months 2025-12 2026-11 --ghosts expire:24
python backtest/backtest57.py --months 2025-12 2026-11 --config backtest/config_tiers2.json
python backtest/fetch_funding.py --months 2025-12 2026-11
python backtest/backtest57.py --months 2025-12 2026-11 --cascade veto
python backtest/backtest57.py --months 2025-12 2026-11 --funding-thr 0.006 --funding-mode paying

# Escenarios de paridad y A/B (medidos 2026-12-12)
python backtest/backtest57.py --months 2025-12 2026-11 --fill-through-bp 2 --json
python backtest/backtest57.py --months 2025-12 2026-11 --daily-loss --json
python backtest/backtest57.py --months 2025-12 2026-11 --no-regime --json

# Forward
python testnet57.py --check
python stats57.py --since 2026-12-05
```

---

## 14. Cambios del 2026-12-12 (`rules_version` 2026-12-12.1)

Todo lo de esta sección está **implementado y verificado** con dos suites que corren sin red y sin tocar `state/`:

```bash
python tests/test_reglas_2026_12_12.py    # 13/13 — reglas de riesgo
python tests/test_protector_watch.py      # 18/18 — protector del vigía
```

| Cambio | Dónde | Efecto |
|---|---|---|
| **Tope diario, cooldown, pérdida diaria y breakers ahora sí se aplican en vivo** | `testnet57.py` `can_open_live()` en `open_signal()` | Antes el live **no** llamaba a `can_open()`: solo miraba posiciones, lado, `max_positions` y pool. De ahí las 37 operaciones del 07-dic con tope de 4 |
| Estado de riesgo derivado de `state/trades` | `_state_view()` | El tope diario, el cooldown y los breakers sobreviven a un reinicio del bucle |
| Ledger auditable | `state/ledger57.csv`, `append_ledger()` | 26 columnas con zona, score, MTF, régimen, `r_mult` y `source`. Escrito donde el exchange confirma el cierre |
| Breakers nuevos | `can_open()` | Racha: últimas 30 operaciones ≤ −15R (−2,3σ; a −8R disparaba 18 veces al año). Semanal: ≤ −5 % equity |
| Sizing con holgura de slippage | `limit_setup()` | `slip_buffer_pct` 0,12 %; la pérdida en stop pasa de −1,23R a −1,00R. Tamaño −18,2 % con el stop medio |
| Protector independiente | `watch57.py` `protect()` | Repone stop/TP o cierra a mercado si no puede; ya no depende de que el bucle esté vivo |
| Alertas por webhook | `alert()`, `config.json` `alerts` | Desactivadas por defecto y **sin URL en el repo**: se configura en `config.json` local o por entorno. Niveles `fill`, `cierre`, `incidente`, `daily_loss`, `weekly_loss`, `rolling_breaker`, con throttle de 300 s |
| **A/B del régimen 1 h** | `backtest57.py --no-regime` | Medido: 949 ops con régimen (−0,152R) frente a 1141 sin régimen (−0,180R); delta +0,028R a favor del filtro, **t = −0,55 → no significativo**. No se cambia el modo: queda demostrado como no dañino, no como beneficio |
| **Fill por trade-through** | `backtest57.py --fill-through-bp N` | Exigir 2 pb de penetración quita 12 ops (1,3 %) y empeora el R de −0,152 a **−0,178** (−17 %): el fill por toque exacto era optimista. Nueva referencia conservadora |
| **Límite de pérdida diaria en el backtest** | `backtest57.py --daily-loss` | Umbral en R (2,0 % / 0,5 % = 4R). **No cambia ninguna operación** con el tope de 4/día y un trade a la vez; muerde en vivo, donde LONG y SHORT coexisten |
| Etiqueta de fichero en los resultados | `--json` con sufijos `_noregime`, `_thru2`, `_dl` | Los escenarios nuevos no sobrescriben la línea base `bt_..._none.json` |

**Pendiente de ventana de reinicio**: el bucle que corre (pid 17500) sigue ejecutando el código anterior. Nada de lo de arriba está activo en el exchange hasta reiniciarlo.

**Pendiente de medición** (no aplicado a propósito, porque no está medido): el **markout por tramos de 10 pb** (el criterio de potencia ya está calculado: hace falta ~118 ops por grupo) y la **concurrencia LONG+SHORT en el backtest**, que sigue siendo la última diferencia de paridad grande.

**Medido hoy y cerrado**: A/B del régimen (t = −0,55, no significativo → se queda en `enforce` como no dañino), fill con trade-through (referencia conservadora −0,178R) y límite de pérdida diaria en el backtest (sin efecto con el tope de 4/día).

---

*Documento generado el 2026-12-12. Cifras de backtest del fichero `backtest/results/bt_2025-12_2026-11_none.json` (2026-12-11 22:57); markout y sensibilidad de `docs/backtest-12m.md` más el markout sobre 949; forward de `state/operaciones.csv` (2026-12-07 → 2026-12-11) y `stats57.py`. Parámetros vigentes: `config.json` (`rules_version` 2026-12-12.1). Ninguna cifra de este documento es una proyección: todas salen de una ejecución.*
