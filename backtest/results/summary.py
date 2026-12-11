import json, glob, os
os.chdir(os.path.dirname(os.path.abspath(__file__)))
rows = []
for f in sorted(glob.glob("attrib_*.json")) + ["bt_2025-12_2026-11_none.json"]:
    if not os.path.exists(f):
        continue
    j = json.load(open(f, encoding="utf-8"))
    s = j.get("stats") if isinstance(j, dict) else None
    if not isinstance(s, dict) and isinstance(j, list) and j and "r" in j[0]:
        rs = [t["r"] for t in j]
        wins = [r for r in rs if r > 0]
        losses = [-r for r in rs if r < 0]
        s = {"n": len(rs), "avgR": sum(rs) / len(rs),
             "pf": (sum(wins) / sum(losses)) if losses else float("inf"),
             "win%": 100.0 * len(wins) / len(rs)}
    if not isinstance(s, dict):
        print("%-48s (formato: %s)" % (f, type(j).__name__))
        continue
    rows.append((os.path.basename(f), s.get("n"), s.get("avgR"), s.get("pf"), s.get("win%")))
for r in rows:
    print("%-48s n=%s avgR=%+.4f pf=%.3f win=%.1f%%" % r)
