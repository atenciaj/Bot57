# Backtest 12 meses · BOT57

Datos: Binance Vision, `futures/um`, BTCUSDT 5m + métricas con OI cada 5 min.
Periodo: **2025-12-01 → 2026-11-30** (105.120 velas, 365 días).

Motor: `backtest57.py`. Reutiliza `liqmap.zones` (la misma función que el bot)
para que el mapa del backtest y el del live no puedan divergir. Todo es as-of:
en la vela *i* solo se usan datos con timestamp ≤ *i*. El límite se considera
llenado si el precio toca el nivel en las 6 velas siguientes (30 min, como el
live); el stop se evalúa antes que el objetivo dentro de cada vela.

## Resultado principal

| Prueba | n | acierto | R medio | R total | PF |
|---|---:|---:|---:|---:|---:|
| Base (stop 0,5-1,2 % · R:R ≥ 2) | 771 | 49,7 % | **−0,178** | −137,2 | 0,71 |
| Base **sin costes** | 771 | 49,7 % | **+0,003** | +2,6 | 1,01 |
| Control: niveles aleatorios | 1.181 | 54,0 % | −0,095 | −112,4 | 0,83 |
| Control: nivel espejo (misma geometría, lado opuesto) | 1.024 | 18,2 % | −0,843 | −863,1 | 0,17 |

**Sin costes el sistema es una moneda al aire** (+0,003R, PF 1,01). Con costes
reales pierde 0,18R por operación. El coste por operación, medido en R, es de
~0,24R en las perdedoras: 0,02 % + 0,05 % de comisión, 0,05 % de slippage en el
stop, sobre un riesgo del 0,5 %.

Por meses: 11 de 12 negativos (solo 2026-09 con +0,029). Peor: 2026-10 (−0,543).

## Markout: ¿el nivel predice algo?

Desplazamiento del precio a favor desde el fill, en puntos base, sin stop ni objetivo:

| horizonte | media | mediana | t |
|---|---:|---:|---:|
| +5 min | +0,66 pb | +2,11 pb | 0,87 |
| +25 min | +2,17 pb | +3,22 pb | 1,49 |
| +75 min | −0,15 pb | +3,32 pb | −0,07 |
| +150 min | −1,77 pb | +1,64 pb | −0,61 |
| +5 h | +0,31 pb | +0,85 pb | 0,08 |

La reacción existe y es positiva al principio (mediana +3,2 pb a los 25 minutos),
pero **no es estadísticamente significativa y es 7 veces menor que el coste de
ida y vuelta (14 pb)**. No hay información suficiente para pagar la ejecución.

## Sensibilidad (exploratoria, no validación)

| Configuración | n | R medio | PF |
|---|---:|---:|---:|
| stop 1,0-1,6 % · R:R 2 | 368 | −0,032 | 0,94 |
| stop 1,5-2,5 % · R:R 2 | 142 | −0,007 | 0,98 |
| stop 1,0-1,6 % · R:R 3 | 159 | −0,010 | 0,98 |
| stop 1,0-1,6 % · R:R 1,5 | 491 | −0,099 | 0,82 |
| base sin parcial | 729 | −0,179 | 0,80 |

Ampliar el stop mejora porque diluye el coste (mismo coste absoluto sobre un
riesgo mayor), no porque la señal mejore: en el mejor caso queda en tablas. Con
esta rejilla se pueden fabricar celdas positivas cambiando varios parámetros a la
vez, pero eso es sobreajuste, no evidencia.

## Conclusión

La hipótesis, tal como está implementada, **no supera el coste de ejecución**. El
mapa aporta algo de dirección (el control espejo es mucho peor: −0,843R), pero la
magnitud es de pocos puntos base y el coste de ida y vuelta es de 14 pb.

Para que esto cambie hace falta una de tres, y ninguna es un parámetro:

1. **Menos coste**: ejecución maker en todo el ciclo, o comisiones por debajo de
   0,01 % por lado.
2. **Más señal**: sustituir la atribución por color de vela por volumen taker y
   calibrar contra liquidaciones reales (`forceOrder`).
3. **Otro objetivo**: dejar de usar R:R ≥ 2 con stop de 0,5 %. El markout sugiere
   que el movimiento típico son 3-5 pb, así que un objetivo realista estaría a esa
   escala, no a 1-3 %.

## Segunda prueba: atribución por volumen taker

Cambio de método, no de parámetros: en vez de suponer el lado por el color de la
vela (*si subió, fueron largos*), se usa el desequilibrio del volumen agresivo de
esa misma vela (`taker_buy_volume` de los klines). Criterio fijado **antes** de
mirar resultados: el markout a 25 min debe superar el coste de ida y vuelta (14 pb).

| Atribución | n | R medio | PF | markout 25 min | t | mediana | markout 75 min |
|---|---:|---:|---:|---:|---:|---:|---:|
| Color de vela (la del bot) | 771 | −0,178 | 0,71 | +2,17 pb | 1,49 | +3,22 | −0,15 |
| Taker, todos los cubos | 961 | **−0,082** | **0,86** | +2,04 pb | 1,64 | +3,24 | **+2,00** |
| Taker, \|imb\| ≥ 0,05 | 909 | −0,093 | 0,84 | +1,38 pb | 1,06 | +3,60 | +1,97 |
| Taker, \|imb\| ≥ 0,10 | 850 | −0,142 | 0,77 | +1,63 pb | 1,19 | +2,93 | −1,36 |
| Taker, \|imb\| ≥ 0,20 | 654 | −0,160 | 0,73 | −1,08 pb | −0,65 | +2,14 | −1,00 |
| Taker ponderado por \|imb\| | 944 | −0,118 | 0,80 | +1,84 pb | 1,46 | +3,50 | +2,76 |

Qué dicen los números:

- **No pasa el criterio.** La mejor variante da 2,2 pb de markout contra 14 pb de
  coste. Ni acercándose.
- **Pero el taker sí aporta**: el R medio mejora de −0,178 a −0,082 (PF 0,71 → 0,86)
  y, sobre todo, el nivel **deja de deshacerse a los 75 minutos** (−0,15 pb con
  color de vela, +2,00 pb con taker). El nivel aguanta el doble, sigue siendo
  demasiado pequeño.
- **Filtrar por desequilibrio grande empeora** (≥ 0,10 y ≥ 0,20 pierden la señal):
  los cubos con |imb| moderado son los que llevan la información.
- Con seis variantes probadas, un t de 1,6 es ruido. No hay nada que celebrar.

Conclusión de esta vía: la atribución por volumen taker **es mejor método y
debería quedarse**, pero no cambia la decisión: sigue sin haber 14 pb de señal.

## Tercera prueba: el barrido como continuación

La hipótesis contraria: la cascada **atraviesa** el nivel y sigue. Sin entrada ni
stop: solo se mide el desplazamiento posterior al barrido, firmado en la dirección
del barrido. Barrido = la vela atraviesa el borde del pool y cierra del otro lado.
Deduplicado 24 h por nivel. 1.930 eventos en 12 meses.

| horizonte | media pb | mediana | t | % a favor | % supera 14 pb | n |
|---|---:|---:|---:|---:|---:|---:|
| 5 min | −0,29 | −1,65 | −0,60 | 45 % | 17 % | 1.930 |
| 15 min | −0,93 | −2,89 | −1,12 | 44 % | 23 % | 1.930 |
| 25 min | −1,79 | −3,13 | −1,74 | 45 % | 27 % | 1.930 |
| 75 min | **−4,05** | −4,83 | **−2,33** | 46 % | 34 % | 1.930 |
| 150 min | −4,31 | −4,36 | −1,98 | 47 % | 37 % | 1.930 |
| 300 min | −3,61 | −4,36 | −1,30 | 48 % | 41 % | 1.930 |

Por profundidad del barrido (cuartiles, markout a 75 min): −1,00 · −2,26 · −9,09
(t −2,65) · −3,84 pb. Ningún grupo muestra continuación; el más profundo tampoco.

**El signo es negativo en todos los horizontes**: tras barrer un pool, el precio
tiende a volver, no a seguir. Es exactamente lo que decía la hipótesis original
del bot, medida desde el otro lado.

## Cuarta prueba: 4 horas sobre 6 años

El nivel de liquidación no depende de la temporalidad (un 100× siempre está a
±0,5 %), pero el movimiento que produce sí. Se repite todo con velas de 4 h y
OI agregado: 13.676 velas, **2020-09 → 2026-11**.

| Configuración (semivida 12 h) | n | acierto | R medio | t | PF | markout 20 h |
|---|---:|---:|---:|---:|---:|---:|
| aprox 0,4 % | 38 | 55 % | +0,011 | 0,05 | 1,02 | +90 pb |
| **aprox 0,6 % (la del bot)** | **63** | **61,9 %** | **+0,155** | **0,95** | **1,33** | **+90 pb (t 2,34)** |
| aprox 0,8 % | 67 | 60 % | +0,150 | 0,96 | 1,32 | +78 pb |
| aprox 1,2 % | 73 | 59 % | +0,146 | 0,99 | 1,32 | +85 pb |
| stop mínimo 0,7 % | 60 | 58 % | +0,081 | 0,53 | 1,17 | +101 pb |
| R:R ≥ 2,5 | 62 | — | +0,218 | 1,32 | 1,50 | +96 pb |
| semivida 48 h · aprox 0,6 % | 249 | 53 % | −0,073 | — | 0,88 | +27 pb |
| semivida 48 h · aleatorio | 3.974 | 47 % | −0,167 | — | 0,75 | +16 pb |

Lectura:

- **El problema de escala desaparece**: el markout a 20 horas es de **+90 pb**
  contra 14 pb de coste, seis veces el peaje. En 5 minutos era siete veces menor.
- **El signo aguanta** al mover la aproximación (0,4-1,2 %), el stop y el R:R:
  todas las variantes quedan planas o positivas.
- **La semivida importa**: 12 h (la del bot) gana a 48 h y a 96 h. En 4 h el mapa
  solo debe mirar el OI de las últimas horas; la liquidez de hace días ya no vale.
- **Pero no está demostrado**: 63 operaciones, t = 0,95, y harían falta ~278 para
  t = 2. El resultado positivo se concentra en 2023 (+12,3R de los +9,8 totales);
  2021 y 2024 restan. Con 1 operación al mes en un solo par, validar esto pidiendo
  más años es inviable: hay que ampliar a más símbolos.

## Quinta prueba: niveles fantasma y confluencia de tiers (2026-12-09)

Dos objeciones al mapa que salieron de la investigación pública (2026) y que se
pueden probar con los mismos datos: (a) los niveles **fantasma** —`liqmap.build`
ignora los deltas negativos de OI, así que un nivel del que ya salió el dinero
sigue computando hasta que la semivida lo diluye—, y (b) la **confluencia de
tiers** (100×/50×/25× en el mismo cubo), que en la literatura de 2026 predice la
propagación de una cascada mejor que un solo bucket.

Base de esta corrida: 949 operaciones, no 771, porque el `config.json` actual
reparte los objetivos con `target_tiers: [100, 50, 25]` y `target_max_distance_pct:
3.5` (el reparto que se reconcilió con el live después de escribir la tabla de
arriba). Se compara todo contra esa base, no contra la de diciembre.

| Variante | n | R medio | PF | Δ R medio |
|---|---:|---:|---:|---:|
| Base (`--ghosts ignore`, config actual) | 949 | −0,152 | 0,75 | — |
| Deltas negativos restan en su cubo (`--ghosts subtract`) | 657 | −0,147 | 0,75 | **+0,005** |
| Caducidad dura 24 h (`--ghosts expire:24`) | 913 | −0,146 | 0,76 | **+0,006** |
| Caducidad dura 36 h (`--ghosts expire:36`) | 942 | −0,147 | 0,76 | **+0,006** |
| `min_zone_tiers: 2` (confluencia obligatoria) | 573 | −0,170 | 0,72 | **−0,019** |

Lectura:

- **Los fantasmas son un defecto real de código con efecto nulo en el resultado.**
  Corregirlos quita un 31 % de las operaciones (el mapa se queda sin niveles que
  ya no existen, que es lo correcto) y mejora 5 milésimas de R. No es la causa de
  la pérdida: la causa sigue siendo la fricción.
- **La confluencia de tiers no se sostiene en nuestros datos.** Exigir dos tiers
  en el mismo cubo quita el 40 % de las señales y empeora el R medio de −0,152 a
  −0,170. El knob `min_zone_tiers` existe y se queda en 1.
- Ninguna de las dos variantes se acerca a cruzar el cero. Se implementan porque
  son gratis de re-probar (`--ghosts`, `min_zone_tiers`), no porque prometan.

## Sexta prueba: guardia de cascada y funding como contexto (2026-12-10)

Dos ideas más de la investigación, ambas ya implementadas en el harness
(`--cascade`, `--funding-thr/--funding-mode`, `fetch_funding.py`):

- **Guardia de cascada**: si el OI agregado cae ≥20 % en 60 min (12 velas de 5m),
  no abrir posiciones nuevas durante 2 h. Es la forma barata de proteger el
  arranque de una liquidación en cadena.
- **Funding como contexto**: el histórico de `fapi/v1/fundingRate` se descarga de
  Binance Vision (`fetch_funding.py`, 1.095 puntos en 12 meses). Se prueba vetar
  según si el funding lo paga tu lado (`paying`) o lo cobras (`receiving`).

| Variante | n | R medio | PF |
|---|---:|---:|---:|
| Base | 949 | −0,152 | 0,75 |
| Cascada −20 % OI/60 min · veto 2 h | 948 | −0,151 | 0,75 |
| Cascada −10 % OI/60 min · veto 2 h | 948 | −0,149 | 0,76 |
| Funding `paying` ≥ 0,003 % | 771 | −0,146 | 0,76 |
| Funding `paying` ≥ 0,006 % | 888 | **−0,136** | **0,77** |
| Funding `receiving` ≥ 0,004 % | 789 | −0,161 | 0,74 |
| Funding `receiving` ≥ 0,006 % | 847 | −0,178 | 0,71 |

Lectura:

- **La guardia de cascada casi nunca dispara**: 12 eventos a −20 % y 13 a −10 %
  en un año. El OI agregado de BTC no se derrumba 20 % en una hora ni en los días
  malos; el umbral correcto para detectar una cascada no está en el OI, está en
  las **liquidaciones ejecutadas**. Por eso el detector real es `colector57.py`
  (feed `forceOrder`/`liquidation-orders`), no esta regla.
- **El funding de 2026 está pinzado**: mediana 0,0037 % por 8 h, máximo 0,0100 %
  (≈4 % anualizado), mínimo −0,0152 %. Los flujos de cash-and-carry lo comprimen,
  así que no queda margen para un umbral "extremo". La única variante que mejora
  es `paying` (operar solo cuando el funding lo paga tu lado): −0,136 vs −0,152,
  +0,016R con 60 operaciones menos. Sigue siendo negativo y con t≈0: es un
  candidato a `shadow`, no una regla.

## Qué queda demostrado


| Hipótesis | Signo | Magnitud | ¿Paga 14 pb? |
|---|---|---|---|
| Rebote en el nivel (BOT57) | positivo | +2,2 pb a 25 min | No |
| Continuación tras el barrido | negativo (revierte) | −4,1 pb a 75 min | No |
| Niveles aleatorios (control) | nulo | −9,5 pb neto | No |

El fenómeno es real y consistente en las dos direcciones, pero su tamaño es de
**2 a 4 puntos base** y operar cuesta **14**. Ni la hipótesis ni su contraria
sobreviven al peaje. No es un problema de parámetros: es de escala.

## Reproducir

```bash
python backtest/fetch_vision.py --months 2025-12 2026-11   # 377 ficheros, 25 MB
python backtest/backtest57.py --months 2025-12 2026-11
python backtest/diag57.py                                  # costes vs señal
python backtest/sweep57.py                                 # rejilla de sensibilidad
python backtest/attrib57.py                                # color de vela vs taker
python backtest/backtest57.py --months 2025-12 2026-11 --ghosts subtract     # deltas negativos
python backtest/backtest57.py --months 2025-12 2026-11 --ghosts expire:24    # caducidad 24 h
python backtest/backtest57.py --months 2025-12 2026-11 --config backtest/config_tiers2.json  # confluencia ≥2 tiers
python backtest/fetch_funding.py --months 2025-12 2026-11                     # funding 8 h
python backtest/backtest57.py --months 2025-12 2026-11 --cascade veto         # guardia de cascada
python backtest/backtest57.py --months 2025-12 2026-11 --cascade veto --cascade-drop 10
python backtest/backtest57.py --months 2025-12 2026-11 --funding-thr 0.006 --funding-mode paying
python backtest/backtest57.py --months 2025-12 2026-11 --funding-thr 0.004 --funding-mode receiving
```
