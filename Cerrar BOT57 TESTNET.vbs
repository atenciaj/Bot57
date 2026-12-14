Set sh = CreateObject("WScript.Shell")
Set fso = CreateObject("Scripting.FileSystemObject")
pidFile = "C:\Users\joseg\AppData\Local\hermes\profiles\quant\workspace\BOT-PROYECTO\BOT57\state\testnet57.pid"
If fso.FileExists(pidFile) Then
  Dim f, pid
  Set f = fso.OpenTextFile(pidFile, 1)
  pid = Trim(f.ReadAll)
  f.Close
  If Len(pid) > 0 Then
    sh.Run "taskkill /PID " & pid & " /F", 0, False
  End If
End If
