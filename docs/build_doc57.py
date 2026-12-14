#!/usr/bin/env python3
"""Genera el documento técnico visual de BOT57 (HTML -> PDF)."""
import json
from pathlib import Path

BOT = Path(r"C:\Users\joseg\AppData\Local\hermes\profiles\quant\workspace\BOT-PROYECTO\BOT57")
OUT = BOT / "docs"
OUT.mkdir(parents=True, exist_ok=True)

c = json.loads((BOT / "config.json").read_text(encoding="utf-8"))
st = json.loads((BOT / "state" / "live.json").read_text(encoding="utf-8"))
tr = st.get("trades") or []
pnl = [float(t["pnl"]) for t in tr]
n = len(tr)
total = sum(pnl)
wins = sum(1 for p in pnl if p > 0)
loss = n - wins
shorts = sum(1 for t in tr if t.get("side") == -1)
longs = n - shorts
span_h = (max(t["exit_ts"] for t in tr) - min(t["ts"] for t in tr)) / 3_600_000 if tr else 0

FRIC = c["fee_pct"] * 2 + c["slippage_pct"] * 2          # 0,14 %
STOPS = [0.15, 0.20, 0.30, 0.50, 0.80, 1.40]
RRS = [1.2, 2.0, 3.0]


def es(x, dec=2):
    return f"{x:.{dec}f}".replace(".", ",")


def cost_r(stop):
    return FRIC / stop


def need_win(stop, rr):
    k = cost_r(stop)
    return (1 + k) / (1 + rr) * 100


# ---------- piezas ----------
def foot(i, total_pages=12):
    return (f'<div class="foot"><span>BOT57 · funcionamiento</span>'
            f'<span>{i:02d} / {total_pages:02d}</span></div>')


def head(kick, title, sub=""):
    s = f'<div class="kick">{kick}</div><h1>{title}</h1>'
    if sub:
        s += f'<div class="sub">{sub}</div>'
    return s


def card(title, body, cls="", style=""):
    return (f'<div class="card {cls}" style="{style}"><div class="ct">{title}</div>'
            f'<div class="cb">{body}</div></div>')


SLIDES = []

# ---------------------------------------------------------------- 1 portada
SLIDES.append(f'''
<div class="slide cover">
  <div class="cover-left">
    <div class="brand">BOT57 <span>· documentación técnica</span></div>
    <h1 class="big">Cómo funciona<br><em>BOT57</em></h1>
    <p class="lead">Bot de niveles de liquidación 100× sobre BTCUSDT en 5 minutos.<br>
    Órdenes límite en el pool, stop fuera del clúster, objetivo en el pool contrario.</p>
    <div class="chips">
      <span class="chip"><b>BTCUSDT</b> · 5m</span>
      <span class="chip"><b>{c["risk_per_trade_pct"]}%</b> riesgo / lado</span>
      <span class="chip"><b>R:R ≥ {es(c["min_rr"], 1)}</b></span>
      <span class="chip"><b>TP</b> límite maker</span>
      <span class="chip testnet">SOLO TESTNET</span>
    </div>
  </div>
  <div class="cover-right">
    <svg viewBox="0 0 440 440" class="hero">
      <defs>
        <linearGradient id="fade" x1="0" y1="0" x2="0" y2="1">
          <stop offset="0" stop-color="#22d3ee" stop-opacity=".22"/>
          <stop offset="1" stop-color="#22d3ee" stop-opacity="0"/>
        </linearGradient>
      </defs>
      <rect x="0" y="0" width="420" height="420" fill="none"/>
      <!-- pools -->
      <rect x="40" y="286" width="340" height="26" fill="#34d399" opacity=".18"/>
      <rect x="40" y="286" width="340" height="26" fill="none" stroke="#34d399" stroke-opacity=".5"/>
      <text x="52" y="304" class="svg-m" fill="#34d399">largos liquidados · 100×</text>
      <rect x="40" y="112" width="340" height="22" fill="#f87171" opacity=".16"/>
      <rect x="40" y="112" width="340" height="22" fill="none" stroke="#f87171" stroke-opacity=".5"/>
      <text x="52" y="128" class="svg-m" fill="#f87171">cortos liquidados · 100×</text>
      <!-- precio -->
      <path d="M40 210 L90 190 L130 226 L170 176 L210 200 L250 150 L290 168 L330 140 L380 156"
            fill="none" stroke="#22d3ee" stroke-width="2.5"/>
      <line x1="40" y1="286" x2="380" y2="286" stroke="#34d399" stroke-dasharray="4 4" opacity=".8"/>
      <line x1="40" y1="112" x2="380" y2="112" stroke="#f87171" stroke-dasharray="4 4" opacity=".8"/>
      <!-- entrada -->
      <circle cx="210" cy="286" r="6" fill="#34d399"/>
      <text x="220" y="280" class="svg-s" fill="#e6edf3">LÍMITE</text>
      <!-- stop -->
      <line x1="150" y1="332" x2="270" y2="332" stroke="#fbbf24" stroke-width="2"/>
      <text x="150" y="352" class="svg-s" fill="#fbbf24">STOP · fuera del clúster</text>
      <!-- tp -->
      <circle cx="290" cy="112" r="6" fill="#f87171"/>
      <text x="300" y="106" class="svg-s" fill="#e6edf3">TP</text>
      <path d="M210 286 L210 120" stroke="#7d8b98" stroke-dasharray="2 5" opacity=".6"/>
      <text x="222" y="252" class="svg-s" fill="#7d8b98">objetivo ≥ 2R</text>
    </svg>
  </div>
</div>''')

# ---------------------------------------------------------------- 2 pipeline
SLIDES.append(f'''
<div class="slide">
  {head("01 · ARQUITECTURA", "Cinco piezas, un solo sentido",
        "Los datos entran por la izquierda y salen como órdenes en testnet. Cada caja es un archivo independiente.")}
  <svg viewBox="0 0 1168 300" class="diag">
    <defs><marker id="ar" markerWidth="10" markerHeight="8" refX="9" refY="4" orient="auto">
      <path d="M0 0 L10 4 L0 8 z" fill="#3f4c58"/></marker></defs>
    {"".join(f'''
    <rect x="{40 + i*228}" y="70" width="188" height="112" rx="12" fill="#0d141b" stroke="{("#22d3ee","#a78bfa","#34d399","#fbbf24","#7d8b98")[i]}" stroke-opacity=".55"/>
    <text x="{40 + i*228 + 16}" y="98" class="svg-k" fill="{("#22d3ee","#a78bfa","#34d399","#fbbf24","#7d8b98")[i]}">{kick}</text>
    <text x="{40 + i*228 + 16}" y="124" class="svg-b" fill="#e6edf3">{name}</text>
    <text x="{40 + i*228 + 16}" y="146" class="svg-s" fill="#7d8b98">{l1}</text>
    <text x="{40 + i*228 + 16}" y="164" class="svg-s" fill="#7d8b98">{l2}</text>
    ''' + (f'<path d="M{232 + i*228} 126 L{258 + i*228} 126" stroke="#3f4c58" stroke-width="1.5" marker-end="url(#ar)"/>' if i < 4 else '')
       for i, (kick, name, l1, l2) in enumerate([
          ("BINANCE", "API pública", "velas 5m · open interest", "sin clave"),
          ("liqmap.py", "modelo de pools", "proyecta 1/L + mmr", "10× 25× 50× 100×"),
          ("bot57.py", "señal y riesgo", "límite · stop · objetivo", "paper incluido"),
          ("testnet57.py", "órdenes reales", "hedge · 5× aislado", "stop + TP en exchange"),
          ("serve.py", "panel BOT DESK", "estado y plan en vivo", "puerto 8766"),
       ]))}
    <path d="M214 210 L214 244 L1078 244" stroke="#1b2732" fill="none"/>
    <text x="470" y="266" class="svg-s" fill="#3f4c58">el panel lee el estado, nunca envía órdenes por su cuenta</text>
  </svg>
  <div class="row3">
    {card("Sin dependencias", '<span class="mono big2">solo stdlib</span><div class="mini">Python 3.11+ · urllib · sqlite · json</div>')}
    {card("Sin dinero real", '<span class="mono big2">testnet</span><div class="mini">claves sin permiso de retiro · 5× aislado</div>')}
    {card("Una sola moneda", '<span class="mono big2">BTCUSDT</span><div class="mini">un par, una temporalidad, un mapa</div>')}
  </div>
  {foot(2)}
</div>''')

# ---------------------------------------------------------------- 3 mapa
proj = [(100, 47300 * (1 - 1/100 + 0.005)), (50, 47300 * (1 - 1/50 + 0.005)),
        (25, 47300 * (1 - 1/25 + 0.005)), (10, 47300 * (1 - 1/10 + 0.005))]
bars = "".join(
    f'<rect x="{760 + i*90}" y="{360 - 40*abs((47300-p)/47300*100)/2.5}" width="46" '
    f'height="{40*abs((47300-p)/47300*100)/2.5}" fill="#34d399" opacity=".55"/>'
    f'<text x="{760 + i*90 + 23}" y="{352 - 40*abs((47300-p)/47300*100)/2.5}" class="svg-s" fill="#34d399" text-anchor="middle">{l}×</text>'
    f'<text x="{760 + i*90 + 23}" y="376" class="svg-m" fill="#7d8b98" text-anchor="middle">{p:,.0f}</text>'
    for i, (l, p) in enumerate(proj))
SLIDES.append(f'''
<div class="slide">
  {head("02 · EL MAPA", "De open interest a niveles de liquidación",
        "Cada aumento de OI se atribuye a entradas nuevas: largos si el precio subió, cortos si bajó.")}
  <div class="two">
    <div>
      <svg viewBox="0 0 620 380" class="diag">
        <rect x="0" y="40" width="620" height="1" fill="#1b2732"/>
        <text x="0" y="26" class="svg-k" fill="#22d3ee">VELAS 5m + OI</text>
        {"".join(f'<rect x="{10+i*22}" y="{250 - 30 - (i*7)%46}" width="14" height="34" fill="{"#34d399" if i%3 else "#f87171"}" opacity=".55"/>' for i in range(24))}
        <text x="0" y="300" class="svg-k" fill="#a78bfa">Δ OI · cada 5 min</text>
        {"".join(f'<rect x="{10+i*22}" y="{358 - 18 - (i*11)%40}" width="14" height="{18 + (i*11)%40}" fill="#a78bfa" opacity=".45"/>' for i in range(24))}
        <path d="M0 190 L620 190" stroke="#1b2732" stroke-dasharray="3 6"/>
      </svg>
      <div class="cap">El OI dice cuánto entró; la vela dice de qué lado.</div>
    </div>
    <div>
      <svg viewBox="0 0 460 380" class="diag">
        <text x="0" y="26" class="svg-k" fill="#22d3ee">PRECIO DE LIQUIDACIÓN</text>
        <text x="0" y="76" class="svg-f">largo: px × (1 − 1/L + mmr)</text>
        <text x="0" y="106" class="svg-f">corto: px × (1 + 1/L − mmr)</text>
        <text x="0" y="140" class="svg-s" fill="#7d8b98">mmr = 0,5 % · L = apalancamiento del pool</text>
        <text x="0" y="196" class="svg-k" fill="#34d399">NIVELES DESDE 47.300</text>
        <text x="0" y="226" class="svg-m" fill="#e6edf3">100×  →  47.063</text>
        <text x="0" y="250" class="svg-m" fill="#e6edf3">50×   →  46.613</text>
        <text x="0" y="274" class="svg-m" fill="#e6edf3">25×   →  45.408</text>
        <text x="0" y="298" class="svg-m" fill="#e6edf3">10×   →  42.522</text>
        <text x="0" y="340" class="svg-s" fill="#fbbf24">el 100× queda a solo −0,5 %: por eso es la zona caliente</text>
      </svg>
    </div>
  </div>
  {foot(3)}
</div>''')

# ---------------------------------------------------------------- 4 zonas densas
SLIDES.append(f'''
<div class="slide">
  {head("03 · ZONAS", "De cubos a una zona que se puede operar",
        "El modelo no devuelve un precio: devuelve una banda con peso. El bot solo opera las densas.")}
  <svg viewBox="0 0 1168 230" class="diag">
    {"".join(f'''<rect x="{40 + i*34}" y="{300 - h*2.3}" width="26" height="{h*2.3}" fill="{col}" opacity=".5"/>''' for i, (h, col) in enumerate([(18,"#34d399"),(26,"#34d399"),(44,"#34d399"),(72,"#34d399"),(88,"#34d399"),(66,"#34d399"),(40,"#34d399"),(22,"#34d399"),(14,"#34d399"),(12,"#34d399"),(10,"#34d399"),(9,"#34d399")]))}
    <path d="M{40+2*34-4} 24 L{40+2*34-4} 310" stroke="#22d3ee" stroke-dasharray="3 4"/>
    <path d="M{40+8*34+30} 24 L{40+8*34+30} 310" stroke="#22d3ee" stroke-dasharray="3 4"/>
    <rect x="{40+2*34-4}" y="24" width="{8*34+34}" height="286" fill="#22d3ee" opacity=".06"/>
    <text x="{40+2*34-4}" y="16" class="svg-s" fill="#22d3ee">from</text>
    <text x="{40+8*34+34}" y="16" class="svg-s" fill="#22d3ee" text-anchor="end">to</text>
    <text x="620" y="80" class="svg-k" fill="#22d3ee">UNA ZONA</text>
    <text x="620" y="108" class="svg-m" fill="#e6edf3">cubos ≥ {c["min_len"]} consecutivos · ancho de cubo {c["bucket_pct"]} %</text>
    <text x="620" y="132" class="svg-m" fill="#e6edf3">peso ≥ {c["min_zone_score"]} · 2 cubos mínimo</text>
    <text x="620" y="176" class="svg-k" fill="#a78bfa">CONFLUENCIA</text>
    <text x="620" y="204" class="svg-m" fill="#e6edf3">si 100× + 50× + 25× se solapan → zona más fiable</text>
    <text x="620" y="226" class="svg-s" fill="#7d8b98">tiers = niveles que confirman la banda</text>
  </svg>
  <div class="row3">
    {card("Largos debajo", '<span class="mono c-green">long_100</span><div class="mini">compran el barrido: el precio cae al pool y rebota</div>')}
    {card("Cortos encima", '<span class="mono c-red">short_100</span><div class="mini">venden el barrido: el precio sube al pool y cae</div>')}
    {card("El bot no adivina", '<span class="mono c-amber">no son órdenes</span><div class="mini">es una estimación con apalancamiento y mmr</div>')}
  </div>
  {foot(4)}
</div>''')

# ---------------------------------------------------------------- 5 anatomia
SLIDES.append(f'''
<div class="slide">
  {head("04 · UNA SEÑAL", "Anatomía de una operación larga",
        "Todo se mide desde el borde del pool: la entrada es el borde, el stop va detrás del clúster y el objetivo en el pool contrario.")}
  <svg viewBox="0 0 1168 400" class="diag">
    <!-- pool cortos (objetivo) -->
    <rect x="80" y="70" width="1000" height="34" fill="#f87171" opacity=".14"/>
    <rect x="80" y="70" width="1000" height="34" fill="none" stroke="#f87171" stroke-opacity=".45"/>
    <text x="96" y="92" class="svg-m" fill="#f87171">pool de cortos · objetivo del largo</text>
    <!-- pool largos (entrada) -->
    <rect x="80" y="292" width="1000" height="40" fill="#34d399" opacity=".14"/>
    <rect x="80" y="292" width="1000" height="40" fill="none" stroke="#34d399" stroke-opacity=".45"/>
    <text x="96" y="316" class="svg-m" fill="#34d399">pool de largos · aquí se compra</text>
    <line x1="80" y1="292" x2="1080" y2="292" stroke="#34d399" stroke-width="2"/>
    <text x="1072" y="288" class="svg-s" fill="#34d399" text-anchor="end">ENTRADA</text>
    <!-- stop -->
    <line x1="80" y1="360" x2="1080" y2="360" stroke="#fbbf24" stroke-width="2"/>
    <text x="1072" y="356" class="svg-s" fill="#fbbf24" text-anchor="end">STOP</text>
    <!-- precio -->
    <path d="M80 200 L200 180 L320 210 L440 150 L560 190 L680 120 L800 150 L920 96 L1040 120"
          fill="none" stroke="#22d3ee" stroke-width="2"/>
    <!-- medidas -->
    <line x1="620" y1="292" x2="620" y2="360" stroke="#7d8b98" stroke-dasharray="3 4"/>
    <text x="628" y="332" class="svg-s" fill="#7d8b98">stop 0,5–1,2 %</text>
    <line x1="900" y1="104" x2="900" y2="292" stroke="#7d8b98" stroke-dasharray="3 4"/>
    <text x="908" y="200" class="svg-s" fill="#7d8b98">objetivo ≥ 2R</text>
    <circle cx="620" cy="292" r="7" fill="#34d399"/>
    <circle cx="900" cy="104" r="7" fill="#f87171"/>
    <text x="80" y="392" class="svg-s" fill="#3f4c58">la distancia entrada→stop es 1R. El objetivo nunca se inventa: si no hay clúster a ≥2R, no hay señal.</text>
  </svg>
  {foot(5)}
</div>''')

# ---------------------------------------------------------------- 6 filtros
filtros = [
    ("01", "TENDENCIA", "EMA 200 de 1 h + pendiente", 'alcista → solo largos<br>bajista → solo cortos', "#a78bfa"),
    ("02", "PROXIMIDAD", f'el precio a ≤ {es(c["limit_approach_pct"], 1)} % del borde', "si está lejos, no se coloca orden", "#22d3ee"),
    ("03", "R:R", f'mínimo {es(c["min_rr"], 1)} : 1', "al pool denso más cercano que lo cumpla", "#34d399"),
    ("04", "COSTE", f'≤ {es(c["max_cost_r"])} R', "comisión + slippage ida y vuelta", "#fbbf24"),
    ("05", "POOL USADO", f'un pool, una vez', f'ventana de {c["pool_dedup_hours"]} h', "#f87171"),
]
SLIDES.append(f'''
<div class="slide">
  {head("05 · FILTROS", "Cinco puertas antes de enviar una orden",
        "Cada una descarta la señal y deja el motivo en el log. Ninguna se puede saltar desde el panel.")}
  <div class="filt">
    {"".join(f'''<div class="fcard" style="--c:{col}">
      <div class="fnum">{num}</div>
      <div class="fname">{name}</div>
      <div class="frule">{rule}</div>
      <div class="fnote">{note}</div>
    </div>''' for num, name, rule, note, col in filtros)}
  </div>
  <div class="note-strip">
    <b>Además:</b> rango de 96 velas ≥ {es(c["min_range_pct"], 1)} % · máximo {c["max_trades_day"]} operaciones al día ·
    pausa de {c["cooldown_minutes"]} min por lado · pérdida diaria {es(c["daily_loss_pct"], 1)} % corta el día
  </div>
  {foot(6)}
</div>''')

# ---------------------------------------------------------------- 7 ciclo
SLIDES.append(f'''
<div class="slide">
  {head("06 · CICLO DE VIDA", "Del límite al cierre, en cuatro estados",
        "El bot deja la orden en el exchange y la vigila cada 15 segundos. El stop y el objetivo viven en Binance, no en el proceso.")}
  <svg viewBox="0 0 1168 320" class="diag">
    <defs><marker id="ar2" markerWidth="10" markerHeight="8" refX="9" refY="4" orient="auto">
      <path d="M0 0 L10 4 L0 8 z" fill="#3f4c58"/></marker></defs>
    <line x1="60" y1="150" x2="1110" y2="150" stroke="#1b2732" stroke-width="2"/>
    {"".join(f'''
    <circle cx="{120 + i*250}" cy="150" r="26" fill="#0d141b" stroke="{col}" stroke-width="2"/>
    <text x="{120 + i*250}" y="156" class="svg-m" fill="{col}" text-anchor="middle">{num}</text>
    <text x="{120 + i*250}" y="104" class="svg-b2" fill="#e6edf3" text-anchor="middle">{name}</text>
    <text x="{120 + i*250}" y="200" class="svg-s" fill="#7d8b98" text-anchor="middle">{l1}</text>
    <text x="{120 + i*250}" y="220" class="svg-s" fill="#7d8b98" text-anchor="middle">{l2}</text>
    ''' + (f'<path d="M{146 + i*250} 150 L{224 + i*250} 150" stroke="#3f4c58" stroke-width="1.5" marker-end="url(#ar2)"/>' if i < 3 else '')
       for i, (num, name, l1, l2, col) in enumerate([
          ("1", "LÍMITE", f'en el borde del pool', f'caduca en {c["limit_timeout_minutes"]} min', "#22d3ee"),
          ("2", "FILL", "la orden se llena", "stop + TP se colocan", "#34d399"),
          ("3", "PARCIAL", f'{c["partial_pct"]} % a {c["partial_at_r"]}R', "stop a break-even", "#fbbf24"),
          ("4", "CIERRE", "TP límite en el pool", "o stop en el exchange", "#f87171"),
       ]))}
    <rect x="60" y="252" width="1050" height="1" fill="#1b2732"/>
    <text x="60" y="284" class="svg-s" fill="#3f4c58">si el precio se aleja del nivel, el límite se recoloca o se cancela · si el TP desaparece, se repone · si no se puede, cierra a mercado</text>
  </svg>
  {foot(7)}
</div>''')

# ---------------------------------------------------------------- 8 riesgo
SLIDES.append(f'''
<div class="slide">
  {head("07 · RIESGO", "El tamaño sale del stop, no del deseo",
        "Primero se mide la distancia de la entrada al stop; de ahí sale la cantidad. Nunca al revés.")}
  <div class="two">
    <div class="formula-box">
      <div class="fk">CANTIDAD</div>
      <div class="feq">qty = <span class="num">riesgo USDT</span> / <span class="num">distancia al stop</span></div>
      <div class="fsub">riesgo = equity × {c["risk_per_trade_pct"]} % = <span class="mono">2,50 USDT</span></div>
      <div class="fsub">tope duro: <span class="mono">{c["max_notional_per_side"]:,.0f} USDT</span> de nocional por lado</div>
      <div class="fex">
        <div><span>stop 0,50 %</span><b>qty 0,0104 · 500 USDT</b></div>
        <div><span>stop 1,20 %</span><b>qty 0,0043 · 208 USDT</b></div>
      </div>
    </div>
    <div class="stack">
      {card("Apalancamiento", '<span class="mono big2">5×</span> <span class="c-mut">aislado por posición</span><div class="mini">la liquidación queda ~10× más lejos que el stop</div>')}
      {card("Combinado", f'<span class="mono big2">{c["max_combined_risk_pct"]} %</span><div class="mini">LONG y SHORT a la vez, 0,5 % cada uno</div>')}
      {card("Freno diario", f'<span class="mono big2">{c["daily_loss_pct"]} %</span><div class="mini">al tocar −10 USDT se deja de abrir hasta el día siguiente</div>')}
    </div>
  </div>
  {foot(8)}
</div>''')

# ---------------------------------------------------------------- 9 coste
rows = "".join(
    f'<tr class="{"on" if abs(s-0.5)<1e-9 else ""}"><td class="mono">{es(s)} %</td>' 
    f'<td><div class="bar"><i style="width:{min(100, cost_r(s)/0.93*100):.0f}%"></i></div></td>'
    f'<td class="mono">{cost_r(s)*100:.0f} %</td>'
    f'<td class="mono">{need_win(s,1.2):.0f} %</td>'
    f'<td class="mono">{need_win(s,2.0):.0f} %</td>'
    f'<td class="mono">{need_win(s,3.0):.0f} %</td></tr>'
    for s in STOPS)
SLIDES.append(f'''
<div class="slide">
  {head("08 · EL COSTE MANDA", "Con stop fino, la comisión se come la ventaja",
        f'Fricción medida: {es(c["fee_pct"])} % de comisión por lado + {es(c["slippage_pct"])} % de slippage por lado = <b class="mono c-amber">{es(FRIC)} % del nocional</b> por ida y vuelta.')}
  <div class="costgrid">
    <table class="cost">
      <thead><tr><th>stop</th><th></th><th>coste / riesgo</th><th>acierto a 1,2R</th><th>a 2R</th><th>a 3R</th></tr></thead>
      <tbody>{rows}</tbody>
    </table>
    <div class="costnote">
      <div class="cn-k">LECTURA</div>
      <p>Con <b>stop de 0,2 %</b> el coste es el <b class="c-red">70 %</b> del riesgo: a 1,2R haría falta acertar el <b>77 %</b>.</p>
      <p>Con <b>stop de 0,5 %</b> baja al <b class="c-green">28 %</b>: el mínimo que usa el bot.</p>
      <p class="cn-f">Por eso: stop mínimo {es(c["min_stop_pct"], 1)} %, R:R mínimo {es(c["min_rr"], 1)} y veto de señales con coste &gt; {es(c["max_cost_r"])} R.</p>
    </div>
  </div>
  <div class="sem">
    <div class="sq red"><b>0,15 %</b><span>coste = 93 % del riesgo</span><em>inviable: exige 88 % de aciertos</em></div>
    <div class="sq amber"><b>0,50 %</b><span>coste = 28 % del riesgo</span><em>mínimo que usa el bot</em></div>
    <div class="sq green"><b>1,40 %</b><span>coste = 10 % del riesgo</span><em>el stop ideal, si el pool lo permite</em></div>
  </div>
  {foot(9)}
</div>''')

# ---------------------------------------------------------------- 10 archivos
SLIDES.append(f'''
<div class="slide">
  {head("09 · ARCHIVOS", "Dónde vive cada cosa",
        "El estado es un JSON legible: se puede auditar a mano sin abrir el código.")}
  <svg viewBox="0 0 1168 330" class="diag">
    <rect x="30" y="40" width="250" height="120" rx="10" fill="#0d141b" stroke="#22d3ee" stroke-opacity=".5"/>
    <text x="46" y="66" class="svg-k" fill="#22d3ee">MOTOR</text>
    <text x="46" y="92" class="svg-m" fill="#e6edf3">bot57.py</text>
    <text x="46" y="116" class="svg-s" fill="#7d8b98">mapa · señal · riesgo</text>
    <text x="46" y="136" class="svg-s" fill="#7d8b98">paper trading</text>

    <rect x="30" y="190" width="250" height="110" rx="10" fill="#0d141b" stroke="#34d399" stroke-opacity=".5"/>
    <text x="46" y="216" class="svg-k" fill="#34d399">EXCHANGE</text>
    <text x="46" y="242" class="svg-m" fill="#e6edf3">testnet57.py</text>
    <text x="46" y="266" class="svg-s" fill="#7d8b98">límite · stop · TP</text>

    <rect x="430" y="110" width="300" height="180" rx="10" fill="#0d141b" stroke="#fbbf24" stroke-opacity=".5"/>
    <text x="446" y="136" class="svg-k" fill="#fbbf24">ESTADO · state/</text>
    <text x="446" y="164" class="svg-m" fill="#e6edf3">live.json</text>
    <text x="446" y="186" class="svg-s" fill="#7d8b98">posiciones · límites · historial</text>
    <text x="446" y="212" class="svg-m" fill="#e6edf3">heartbeat57.json</text>
    <text x="446" y="234" class="svg-s" fill="#7d8b98">prueba de vida cada 15 s</text>
    <text x="446" y="260" class="svg-m" fill="#e6edf3">paper.json</text>
    <text x="446" y="282" class="svg-s" fill="#7d8b98">simulación sin claves</text>

    <rect x="880" y="40" width="258" height="120" rx="10" fill="#0d141b" stroke="#a78bfa" stroke-opacity=".5"/>
    <text x="896" y="66" class="svg-k" fill="#a78bfa">MODELO</text>
    <text x="896" y="92" class="svg-m" fill="#e6edf3">liqmap.py</text>
    <text x="896" y="116" class="svg-s" fill="#7d8b98">proyección de pools</text>

    <rect x="880" y="190" width="258" height="110" rx="10" fill="#0d141b" stroke="#7d8b98" stroke-opacity=".5"/>
    <text x="896" y="216" class="svg-k" fill="#7d8b98">PANEL</text>
    <text x="896" y="242" class="svg-m" fill="#e6edf3">serve.py</text>
    <text x="896" y="266" class="svg-s" fill="#7d8b98">lee estado · pinta</text>

    <defs><marker id="ar3" markerWidth="10" markerHeight="8" refX="9" refY="4" orient="auto">
      <path d="M0 0 L10 4 L0 8 z" fill="#3f4c58"/></marker></defs>
    <path d="M280 100 L424 150" stroke="#3f4c58" stroke-width="1.5" marker-end="url(#ar3)"/>
    <path d="M280 240 L424 250" stroke="#3f4c58" stroke-width="1.5" marker-end="url(#ar3)"/>
    <path d="M880 100 L736 150" stroke="#3f4c58" stroke-width="1.5" marker-end="url(#ar3)"/>
    <path d="M880 240 L736 250" stroke="#3f4c58" stroke-width="1.5" marker-end="url(#ar3)"/>
    <text x="292" y="128" class="svg-s" fill="#3f4c58">escribe</text>
    <text x="292" y="268" class="svg-s" fill="#3f4c58">escribe</text>
    <text x="760" y="128" class="svg-s" fill="#3f4c58">lee</text>
    <text x="760" y="268" class="svg-s" fill="#3f4c58">lee</text>
  </svg>
  {foot(10)}
</div>''')

# ---------------------------------------------------------------- 11 bucle
SLIDES.append(f'''
<div class="slide">
  {head("10 · EL BUCLE", "Cada 15 segundos, siempre en el mismo orden",
        "Gestionar antes de mirar: primero se protege lo abierto, después se buscan señales nuevas.")}
  <svg viewBox="0 0 1168 300" class="diag">
    {"".join(f'''
    <rect x="{40 + (i%3)*380}" y="{40 + (i//3)*120}" width="320" height="88" rx="10"
          fill="#0d141b" stroke="{col}" stroke-opacity=".55"/>
    <text x="{58 + (i%3)*380}" y="{66 + (i//3)*120}" class="svg-k" fill="{col}">{num}</text>
    <text x="{58 + (i%3)*380}" y="{90 + (i//3)*120}" class="svg-m" fill="#e6edf3">{name}</text>
    <text x="{58 + (i%3)*380}" y="{112 + (i//3)*120}" class="svg-s" fill="#7d8b98">{note}</text>
    ''' for i, (num, name, note, col) in enumerate([
        ("01", "manage()", "fills, stops, parciales, TP", "#34d399"),
        ("02", "snapshot()", "velas + OI → pools 100×", "#22d3ee"),
        ("03", "recalc_pending()", "mueve o cancela el límite", "#a78bfa"),
        ("04", "setups()", "filtros + R:R + coste", "#fbbf24"),
        ("05", "open_signal()", "una orden por lado", "#22d3ee"),
        ("06", "save + heartbeat", "estado y prueba de vida", "#7d8b98"),
    ]))}
    <text x="40" y="286" class="svg-s" fill="#3f4c58">si una pasada falla, se registra y se espera 30 s · el stop y el TP siguen en el exchange, no dependen del proceso</text>
  </svg>
  {foot(11)}
</div>''')

# ---------------------------------------------------------------- 12 limites
SLIDES.append(f'''
<div class="slide">
  {head("11 · ALCANCE Y EVIDENCIA", "Lo que el bot no hace, y lo que aún no prueba",
        "Un documento técnico honesto dice también dónde termina.")}
  <div class="row3 tight">
    {card("No predice", '<span class="mono c-red">no adivina</span><div class="mini">el mapa es una estimación con apalancamiento y mmr, no las posiciones reales de nadie</div>')}
    {card("No es dinero real", '<span class="mono c-amber">testnet</span><div class="mini">los fills de prueba son instantáneos: el registro está inflado</div>')}
    {card("No opera contra tendencia", '<span class="mono c-violet">1 sentido</span><div class="mini">si la EMA de 1 h manda, el otro lado queda vetado</div>')}
  </div>
  <div class="ev">
    <div class="ev-k">REGISTRO ACTUAL · TESTNET</div>
    <div class="ev-grid">
      <div><b>{n}</b><span>registros</span></div>
      <div><b>{span_h:.0f} h</b><span>en marcha</span></div>
      <div><b>{shorts}</b><span>cortos</span></div>
      <div><b>{longs}</b><span>largos</span></div>
      <div><b>{wins}</b><span>a favor</span></div>
      <div><b>{loss}</b><span>en contra</span></div>
      <div><b class="c-amber">{f"{total:+.2f}".replace(".", ",")}</b><span>USDT virtuales</span></div>
    </div>
    <div class="ev-note">El parcial del 50 % se cuenta como registro positivo: el acierto real es menor.
    Con este tamaño de muestra no se puede afirmar nada sobre rentabilidad.</div>
  </div>
  {foot(12)}
</div>''')

CSS = """
@page { size: 1280px 720px; margin: 0; }
*{box-sizing:border-box}
html,body{margin:0;padding:0;background:#070b10;-webkit-print-color-adjust:exact;print-color-adjust:exact}
body{font-family:'Segoe UI',system-ui,Arial,sans-serif;color:#e6edf3}
.slide{width:1280px;height:720px;padding:44px 56px 40px;position:relative;overflow:hidden;
  page-break-after:always;break-after:page;background:#070b10}
.slide:last-child{page-break-after:auto}
.kick{font:600 11px/1 'Cascadia Mono',Consolas,monospace;letter-spacing:.22em;color:#22d3ee}
h1{font-size:38px;line-height:1.1;margin:10px 0 0;letter-spacing:-.02em;font-weight:650}
.sub{color:#7d8b98;font-size:14px;margin-top:9px;max-width:1000px;line-height:1.45}
.sub b{color:#e6edf3;font-weight:600}
.take{position:absolute;left:56px;right:56px;bottom:46px;padding-top:12px;border-top:1px solid #131c24;
  color:#8b9aa9;font-size:12.5px;line-height:1.45}
.take:before{content:"→";color:#22d3ee;margin-right:10px;font-family:'Cascadia Mono',monospace}
.foot{position:absolute;left:56px;right:56px;bottom:16px;display:flex;justify-content:space-between;
  color:#33414e;font:10px 'Cascadia Mono',Consolas,monospace;letter-spacing:.12em}
.diag{width:100%;margin-top:18px;display:block}
.mono{font-family:'Cascadia Mono',Consolas,monospace}
.svg-m{font:11px 'Segoe UI',sans-serif;letter-spacing:.02em}
.svg-s{font:10px 'Segoe UI',sans-serif}
.svg-k{font:600 9px 'Cascadia Mono',monospace;letter-spacing:.18em}
.svg-b{font:600 14px 'Segoe UI',sans-serif}
.svg-b2{font:600 12px 'Segoe UI',sans-serif}
.svg-f{font:12px 'Cascadia Mono',monospace;fill:#e6edf3}
.c-green{color:#34d399}.c-red{color:#f87171}.c-amber{color:#fbbf24}.c-violet{color:#a78bfa}.c-mut{color:#7d8b98}
.card{background:#0d141b;border:1px solid #1b2732;border-radius:12px;padding:14px 16px}
.ct{font:600 9.5px 'Cascadia Mono',monospace;letter-spacing:.16em;color:#5b6b7a;text-transform:uppercase}
.cb{margin-top:8px}
.mini{color:#7d8b98;font-size:11.5px;line-height:1.4;margin-top:6px}
.big2{font-size:20px}
.row3{display:grid;grid-template-columns:repeat(3,1fr);gap:14px;margin-top:22px}
.row3 .mini{max-width:320px}
.cap{color:#3f4c58;font-size:11px;margin-top:4px}
.two{display:grid;grid-template-columns:1.05fr 1fr;gap:26px;margin-top:14px}
/* portada */
.cover{display:flex;align-items:center;gap:40px;padding-top:0;padding-bottom:0}
.cover-left{flex:1}
.cover-right{width:520px;flex:0 0 520px}
.brand{font:600 12px 'Cascadia Mono',monospace;letter-spacing:.2em;color:#22d3ee}
.brand span{color:#3f4c58;letter-spacing:.1em}
.big{font-size:62px;line-height:1.02;margin:16px 0 0;letter-spacing:-.035em}
.big em{font-style:normal;color:#22d3ee}
.lead{color:#9aa9b8;font-size:15px;line-height:1.6;margin:18px 0 0;max-width:520px}
.chips{display:flex;flex-wrap:wrap;gap:8px;margin-top:26px}
.chip{font:11px 'Cascadia Mono',monospace;color:#9aa9b8;border:1px solid #1b2732;background:#0d141b;
  border-radius:999px;padding:7px 12px}
.chip b{color:#e6edf3}
.chip.testnet{color:#fbbf24;border-color:#5c4210;background:#1d1405;letter-spacing:.12em}
.hero{width:520px;height:520px}
/* filtros */
.filt{display:grid;grid-template-columns:repeat(5,1fr);gap:12px;margin-top:22px}
.fcard{background:#0d141b;border:1px solid #1b2732;border-top:2px solid var(--c);border-radius:12px;
  padding:16px 14px;min-height:196px;display:flex;flex-direction:column}
.fnum{font:700 26px 'Cascadia Mono',monospace;color:var(--c);opacity:.85}
.fname{font:600 11px 'Cascadia Mono',monospace;letter-spacing:.14em;margin-top:12px;color:#e6edf3}
.frule{font-size:13px;line-height:1.4;margin-top:10px;color:#cbd5e1}
.fnote{font-size:11px;line-height:1.45;color:#6b7987;margin-top:auto;padding-top:12px}
.note-strip{margin-top:20px;border:1px dashed #1f2c38;border-radius:10px;padding:12px 16px;
  color:#7d8b98;font-size:12px;line-height:1.5}
.note-strip b{color:#9aa9b8}
/* riesgo */
.formula-box{background:#0d141b;border:1px solid #1b2732;border-radius:14px;padding:22px 24px}
.fk{font:600 9.5px 'Cascadia Mono',monospace;letter-spacing:.18em;color:#5b6b7a}
.feq{font:15px 'Cascadia Mono',monospace;color:#e6edf3;margin-top:14px;line-height:1.6}
.feq .num{color:#22d3ee}
.fsub{font-size:12px;color:#7d8b98;margin-top:12px}
.fsub .mono{color:#cbd5e1}
.fex{margin-top:20px;border-top:1px solid #16202a;padding-top:14px;display:grid;gap:8px}
.fex div{display:flex;justify-content:space-between;font-size:12px;color:#7d8b98}
.fex b{color:#e6edf3;font-family:'Cascadia Mono',monospace;font-weight:500}
.stack{display:grid;gap:12px}
/* coste */
.costgrid{display:grid;grid-template-columns:1.55fr 1fr;gap:22px;margin-top:20px;align-items:start}
table.cost{width:100%;border-collapse:collapse;font-size:12px}
table.cost th{font:600 9px 'Cascadia Mono',monospace;letter-spacing:.12em;color:#5b6b7a;
  text-align:right;padding:8px 6px;border-bottom:1px solid #1b2732}
table.cost th:first-child,table.cost th:nth-child(2){text-align:left}
table.cost td{padding:7px 6px;border-bottom:1px solid #131c24;text-align:right;color:#9aa9b8}
table.cost td:first-child,table.cost td:nth-child(2){text-align:left;color:#e6edf3}
table.cost tr.on td{background:#0a2229;color:#22d3ee}
table.cost tr.on td.mono{color:#22d3ee}
.bar{height:8px;background:#131c24;border-radius:99px;overflow:hidden;width:180px}
.bar i{display:block;height:100%;background:linear-gradient(90deg,#f87171,#fbbf24);border-radius:99px}
.costnote{background:#0d141b;border:1px solid #1b2732;border-radius:12px;padding:16px 18px}
.cn-k{font:600 9px 'Cascadia Mono',monospace;letter-spacing:.18em;color:#5b6b7a}
.costnote p{font-size:12.5px;line-height:1.5;color:#9aa9b8;margin:12px 0 0}
.costnote b{color:#e6edf3}
.cn-f{border-top:1px solid #16202a;padding-top:12px;color:#6b7987 !important;font-size:11.5px !important}
.sem{display:grid;grid-template-columns:repeat(3,1fr);gap:14px;margin-top:24px}
.sq{border:1px solid #1b2732;border-left:3px solid var(--c);border-radius:10px;background:#0d141b;
  padding:14px 16px;display:flex;flex-direction:column;gap:5px}
.sq b{font:600 18px 'Cascadia Mono',monospace;color:var(--c)}
.sq span{font-size:11.5px;color:#9aa9b8}
.sq em{font-style:normal;font-size:10.5px;color:#6b7987;margin-top:2px}
.sq.red{--c:#f87171}.sq.amber{--c:#fbbf24}.sq.green{--c:#34d399}
/* evidencia */
.tight .fcard{min-height:auto}
.ev{margin-top:26px;background:#0d141b;border:1px solid #1b2732;border-radius:14px;padding:20px 24px}
.ev-k{font:600 9px 'Cascadia Mono',monospace;letter-spacing:.18em;color:#5b6b7a}
.ev-grid{display:grid;grid-template-columns:repeat(7,1fr);gap:10px;margin-top:16px}
.ev-grid div{display:flex;flex-direction:column;gap:4px}
.ev-grid b{font:600 26px 'Cascadia Mono',monospace;color:#e6edf3;letter-spacing:-.02em}
.ev-grid span{font-size:9.5px 'Segoe UI';color:#6b7987;letter-spacing:.06em;text-transform:uppercase}
.ev-note{margin-top:16px;border-top:1px solid #16202a;padding-top:12px;color:#6b7987;font-size:11.5px;line-height:1.5}
"""

TAKES = [
    "",
    "El panel solo lee: ningún botón del DESK puede enviar una orden que el bucle no haya decidido.",
    "El mapa no dice dónde hay órdenes: dice dónde el apalancamiento hace daño.",
    "Una banda con peso, no un precio exacto: por eso la entrada es el borde, no el centro.",
    "Si no hay clúster contrario a 2R, no hay operación: el objetivo es liquidez, no una distancia.",
    "Cinco filtros descartan más señales de las que dejan pasar. Eso es el diseño, no un fallo.",
    "El stop y el objetivo viven en Binance: si el proceso muere, la posición sigue protegida.",
    "El tamaño se calcula desde el stop. Nunca se ajusta para que la operación 'quepa'.",
    "A 1,2R con stop fino harían falta 78 % de aciertos. Por eso el mínimo es 2R y 0,5 %.",
    "Todo el estado es JSON legible: una operación se puede reconstruir a mano.",
    "Primero proteger, luego buscar. Nunca al revés.",
    "Con esta muestra no se puede afirmar rentabilidad: solo que el mecanismo funciona.",
]
SLIDES = [s.replace('<div class="foot">', (f'<div class="take">{TAKES[i]}</div>' if TAKES[i] else "") + '<div class="foot">', 1)
          for i, s in enumerate(SLIDES)]

html = ("<!doctype html><html lang='es'><head><meta charset='utf-8'>"
        "<title>BOT57 · documentación técnica</title><style>" + CSS + "</style></head><body>"
        + "".join(SLIDES) + "</body></html>")

(OUT / "bot57-tecnico.html").write_text(html, encoding="utf-8")
print("html:", (OUT / "bot57-tecnico.html"), len(html), "bytes ·", len(SLIDES), "diapositivas")
