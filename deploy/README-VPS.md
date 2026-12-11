# Colector 57 en el VPS

Paquete listo para subir. No necesita claves de exchange: solo abre un WebSocket
público de OKX y escribe en SQLite.

## 1. Subir

Con el gestor de archivos de hPanel, FileZilla o cualquier SFTP, sube el
`colector57-vps.tar.gz` a `/root/` del VPS y descomprime:

```bash
cd /root && tar xzf colector57-vps.tar.gz && cd colector57-deploy
```

(El VPS necesita el puerto 22 abierto en el firewall de hPanel. Desde este PC
los puertos 22, 2222, 65002 y 10022 dan timeout.)

## 2. Instalar

```bash
sudo bash install.sh
```

Eso crea `/opt/colector57`, el venv con `websockets`, y el servicio
`colector57` que arranca solo y se reinicia si cae.

## 3. Comprobar

```bash
systemctl status colector57
journalctl -u colector57 -f
/opt/colector57/venv/bin/python /opt/colector57/colector57.py --stats --horas 24
```

## 4. Alertas por Telegram (opcional)

Crea `/opt/colector57/.env` con:

```
TELEGRAM_BOT_TOKEN=...
TELEGRAM_CHAT_ID=...
```

y `systemctl restart colector57`.

## 5. Traer la base al PC

La base es `state/liquidaciones.db` (`/opt/colector57/state/`). Se puede copiar
encima de la local sin romper nada: la clave primaria es un sha1 de
(venue, instId, ts, lado, precio, tamaño) con `insert or ignore`, así que
reconectar o fusionar no duplica filas.

## Notas

- Fuente por defecto OKX. El WebSocket de Binance conecta desde este tipo de red
  pero no entrega eventos, así que no se usa.
- Discos: la base crece poco (~85 filas por día en calma, algunos MB al mes).
- El log sale por journald; no escribe archivo propio.
