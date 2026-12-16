' launcher.vbs - Fully silent background launcher for FaceAttend Offline Appliance
' Starts PHP 8.2 (Port 8000) and Python 3.11 AI Agent (Port 8765) with 0 terminal windows

Set WshShell = CreateObject("WScript.Shell")
Set fso = CreateObject("Scripting.FileSystemObject")

' Get absolute folder path
baseFolder = fso.GetParentFolderName(WScript.ScriptFullName) & "\"
bundledFolder = baseFolder & "bundled\"

' 1. Start Laravel Management & Live Reception Hub (Port 8080) Silently
WshShell.CurrentDirectory = baseFolder & "backend"
phpCmd = "cmd /c " & Chr(34) & Chr(34) & bundledFolder & "php-8.2\php.exe" & Chr(34) & " " & Chr(34) & baseFolder & "backend\artisan" & Chr(34) & " serve --host=0.0.0.0 --port=8080" & Chr(34)
WshShell.Run phpCmd, 0, False

' 2. Start Python AI Vision Agent (Port 8765) Silently
WshShell.CurrentDirectory = baseFolder & "agent"
pyCmd = "cmd /c " & Chr(34) & Chr(34) & bundledFolder & "python-3.11-embed\python.exe" & Chr(34) & " " & Chr(34) & baseFolder & "agent\main.py" & Chr(34) & Chr(34)
WshShell.Run pyCmd, 0, False




