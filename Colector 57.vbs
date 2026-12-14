Set sh = CreateObject("WScript.Shell")
sh.CurrentDirectory = "C:\Users\joseg\AppData\Local\hermes\profiles\quant\workspace\BOT-PROYECTO\BOT57"
sh.Run "cmd /c ""C:\Users\joseg\AppData\Local\hermes\tools\python-3.14.9+20261021-win32-x64\python.exe"" -u colector57.py --venue okx >> state\colector57.log 2>&1", 0, False
