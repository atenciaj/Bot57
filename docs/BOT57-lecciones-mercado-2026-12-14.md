# BOT57 · Lecciones de mercado: dos SHORT en la misma caída (2026-12-14/15)

Análisis de las dos últimas operaciones de BOT57 en el movimiento bajista del 14–15 de
diciembre de 2026: un trade perdedor y uno ganador en la misma dirección y con la misma
tesis. Sirve como caso de estudio y como método para revisar cualquier operación.

Las horas se muestran en Bogotá (UTC−5); el CSV `state/operaciones.csv` está en UTC.
Datos de velas de 1 minuto y precio de marca tomados de `https://demo-fapi.binance.com`,
el host real del bot (`run_bot24.sh` fija `BINANCE_FUTURES_BOT57`).

## 1. Las dos operaciones

| | Trade 1 (perdedora) | Trade 2 (ganadora) |
|---|---|---|
| Lado | SHORT 0.008 BTC | SHORT 0.008 BTC |
| Entrada | 45367.3 — 17:56:30 | 45814.8 — 19:12:00 |
| Stop / Target | 45594.18 / 44893.6 | 46043.87 / 45291.07 |
| Salida | 45674.5 stop MARKET — 18:22:08 | 45291.1 target BUY LIMIT maker — 22:00:45 |
| Duración | 25 min 38 s | 2 h 48 min |
| PnL neto | **−2.6763 USDT** (comisión 0.2187) | **+4.0438 USDT** (comisión 0.1458) |
| R sobre riesgo real* | **−1.48 R** | **+2.21 R** |
| MFE / MAE (1m) | +1.12 R / 1.82 R | +2.29 R / 0.0 R |

\*Riesgo real = `qty × |entrada − stop|` = 0.008 × ~229 = ~1.82 USDT en ambas (la cantidad
se redondea de 0.0088 a 0.008 por el step 0.001). Sobre el `risk_usd=2.5` nominal del bot
serían −1.07 R y +1.62 R.

Órdenes: trade 1 entrada 28730592847 / salida 28730624803; trade 2 entrada 28730683052 /
salida 28730683421.

## 2. Estructura de mercado

- **Primera caída:** 22:00 → 23:03 UTC, de 46425.6 a 45113.6 = **−1312 pts (−2.83 %)**.
- **Rebote:** 23:03 → 00:33, de 45113.6 a 45815.5 = **+701.9 pts (53.5 % del tramo)**.
- **Segunda caída:** 00:33 → 03:00, de 45815.5 a 45196.7 = **−618.8 pts (−1.35 %)**.

Las dos operaciones fueron SHORT en la misma tendencia bajista. La diferencia fue **en qué
punto de esa estructura entró cada una**.

## 3. Por qué perdió la primera

- Entró en 45367.3 cuando la primera caída ya llevaba −2.83 %: quedó a solo 253.7 pts del
  mínimo (un retroceso del 19.3 % del tramo). Vendió tarde, cerca del suelo del impulso.
- Su stop en 45594.18 estaba a 0.50 % (~1 R). El rebote fue de 701.9 pts, **más de 3 veces
  el stop**: era un movimiento de contracción normal tras una caída de 1312 pts y lo sacó.
- Llegó a estar **+1.12 R a favor** a las 23:03 (mínimo 45113.6). Pero el target estaba a
  2.09 R y **por debajo del mínimo previo** (zona objetivo 44893.6–44938.5, score 6.2,
  tier 25): exigía romper a nuevos mínimos. Nunca se alcanzó; el mínimo posterior fue
  45196.7, todavía 303 pts por encima del target.
- El stop se disparó con **precio de marca** a las 23:22 (máximo de marca 45711.6; justo
  antes había llegado a 45582.8, a 11 pts del stop) y llenó a 45674.5: **0.35 R de
  deslizamiento** (80.3 pts). De ahí −1.35 R de precio y −1.48 R neto.
- Su contexto MTF venía clasificado `side: lateral` (señal mixta); zona de entrada de
  3 buckets / 1 tier / tier None y zona objetivo débil (tier 25).

## 4. Por qué ganó la segunda

- Entró en 45814.8 a las 19:12, en el **techo del rebote** (máximo 45815.5): vendió el
  rebote, no la caída, en la misma zona que había barrido el stop de la primera.
- **MAE 0.0 R**: el máximo posterior fue 45815.5, apenas 0.7 pts sobre la entrada. Su stop
  en 46043.87 quedaba por encima del techo del rebote.
- El target en 45291.07 estaba **por encima del mínimo previo** (45113.6), en una zona de
  más calidad (score 15.9, 2 tiers, tier 100): solo pedía volver a probar los mínimos, no
  romperlos. La segunda caída llegó a 45196.7 a las 03:00 y el TP `BUY LIMIT` llenó como
  maker a 45291.1.
- Su MTF ya venía alineado `side: down` (−0.595); la zona de entrada tenía 6 buckets y
  2 tiers.
- Resultado: +2.29 R bruto, +2.21 R neto, en 2 h 48 min.

## 5. Reglas reutilizables

1. **La dirección no basta; el punto dentro de la caída decide.** Tras un impulso fuerte,
   vender el final del tramo expone a un rebote del 50 %; vender el techo del rebote es
   otra operación.
2. **Un stop de 0.5 % tras una caída de ~2.8 % suele estar dentro del rebote normal.**
   Compara el stop con el tamaño del impulso previo y del rebote esperado.
3. **El target no debe quedar por debajo de un mínimo relevante** si la zona de liquidez
   objetivo está dentro del rango; targets bajo soporte exigen ruptura y se quedan sin
   tocar.
4. **Sin parcial (`partial_pct=0`) un trade que llega a +1 R puede terminar en −1.5 R.**
   Es una observación de una muestra, no una conclusión estadística.
5. **El stop usa MARK_PRICE:** un pico en velas de último precio puede no dispararlo.
   Verifica con `/fapi/v1/markPriceKlines` y mide el deslizamiento respecto al trigger.
6. **Descuenta el deslizamiento del stop** en el resultado real: en velas de 1 minuto del
   testnet puede añadir 0.3–0.4 R.

## 6. Cómo revisar una operación de BOT57

1. Lee `state/operaciones.csv` (UTC) y `state/live.json` (trades) e identifica las órdenes.
2. Confirma en el exchange: `GET /fapi/v1/order?orderId=...` y `/fapi/v1/userTrades`
   (agrega fills por `orderId`; comisión de entrada + salida).
3. Verifica el host real del bot en `/proc/<pid>/environ`:
   `BINANCE_FUTURES_BASE_BOT57=https://demo-fapi.binance.com`. Si no se hereda la variable,
   `testnet57.base()` cae en `https://testnet.binancefuture.com`.
4. Baja `/fapi/v1/klines` (1m y 5m) y `/fapi/v1/markPriceKlines` sobre la ventana.
5. Calcula MFE/MAE en R con `risk = qty × |entry − stop|`, y el deslizamiento del stop
   como `|fill − trigger| / risk`.
6. Compara el contexto registrado en el log: `zone` (buckets/tiers), `target_zone`
   (score/tier), `mtf` (`score`, `side`), `regime`, `distance_pct`, `rr`, `bar`.
7. Revisa si hubo parcial, recuperación de protección o cierre por reconciliación
   (`stale_pending`) en vez de gestión normal.
