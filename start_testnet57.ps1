$ErrorActionPreference = "Stop"
$py  = "C:\Users\joseg\AppData\Local\hermes\tools\python-3.14.9+20261021-win32-x64\python.exe"
$wd  = "C:\Users\joseg\AppData\Local\hermes\profiles\quant\workspace\BOT-PROYECTO\BOT57"
$out = Join-Path $wd "state\testnet57.log"
$err = Join-Path $wd "state\testnet57.err.log"
$env:PYTHONUNBUFFERED = "1"
$p = Start-Process -FilePath $py -ArgumentList "-u","testnet57.py","--loop","15" `
     -WorkingDirectory $wd -RedirectStandardOutput $out -RedirectStandardError $err `
     -WindowStyle Hidden -PassThru
Start-Sleep -Seconds 22
"pid lanzado: $($p.Id) vivo: $(-not $p.HasExited)"
