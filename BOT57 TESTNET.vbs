Set sh = CreateObject("WScript.Shell")
sh.CurrentDirectory = "C:\Users\joseg\HERMES\BOTS\BOT57"
sh.Run "C:\Users\joseg\AppData\Local\hermes\tools\python-3.14.9+20261021-win32-x64\pythonw.exe testnet57.py --loop 15", 0, False
