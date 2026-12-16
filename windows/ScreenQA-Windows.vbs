' ScreenQA for Windows - launch without a console window.
' Double-click this file to start the hotkey helper in the background.
'
' Interpreter: uses %USERPROFILE%\.screenqa\pythonw.txt when present
' (written by install-autostart.ps1, points at the pythonw.exe that has
' Pillow installed); otherwise falls back to pythonw on PATH.
'
' Keep this file ASCII-only: WSH reads .vbs using the system ANSI code page.
Set sh = CreateObject("WScript.Shell")
Set fso = CreateObject("Scripting.FileSystemObject")
scriptDir = fso.GetParentFolderName(WScript.ScriptFullName)
script = fso.BuildPath(scriptDir, "screenqa_win.py")

pyw = "pythonw"
cfgDir = fso.BuildPath(sh.ExpandEnvironmentStrings("%USERPROFILE%"), ".screenqa")
cfgFile = fso.BuildPath(cfgDir, "pythonw.txt")
If fso.FileExists(cfgFile) Then
    On Error Resume Next
    candidate = Trim(fso.OpenTextFile(cfgFile, 1).ReadAll)
    If Err.Number = 0 And Len(candidate) > 0 Then
        pyw = candidate
    End If
    On Error GoTo 0
End If

sh.Run """" & pyw & """ """ & script & """", 0, False
