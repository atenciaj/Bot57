#!/usr/bin/env bash
# Instala el colector de liquidaciones de BOT57 como servicio systemd.
# Uso:  sudo bash install.sh
set -euo pipefail

DEST=/opt/colector57
SRC="$(cd "$(dirname "$0")" && pwd)"

echo "== dependencias del sistema =="
if command -v apt-get >/dev/null 2>&1; then
  apt-get update -qq
  DEBIAN_FRONTEND=noninteractive apt-get install -y python3 python3-venv python3-pip >/dev/null
elif command -v dnf >/dev/null 2>&1; then
  dnf install -y python3 python3-pip >/dev/null
fi

echo "== copiando a $DEST =="
mkdir -p "$DEST/state"
cp "$SRC/colector57.py" "$DEST/"
[ -f "$SRC/.env" ] && cp "$SRC/.env" "$DEST/.env" || true

echo "== venv + websockets =="
[ -d "$DEST/venv" ] || python3 -m venv "$DEST/venv"
"$DEST/venv/bin/pip" install -q --upgrade pip
"$DEST/venv/bin/pip" install -q websockets

echo "== servicio =="
cp "$SRC/colector57.service" /etc/systemd/system/
systemctl daemon-reload
systemctl enable --now colector57
sleep 8

systemctl --no-pager --lines=0 status colector57 || true
echo "== primeras líneas del log =="
journalctl -u colector57 -n 15 --no-pager || true
echo
echo "Listo. Comprobar base:  $DEST/venv/bin/python $DEST/colector57.py --stats --horas 24"
