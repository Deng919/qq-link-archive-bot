Option Explicit
Dim shell, files, root, exe, python, command
Set shell = CreateObject("WScript.Shell")
Set files = CreateObject("Scripting.FileSystemObject")
root = files.GetParentFolderName(WScript.ScriptFullName)
exe = root & "\dist\0.2.2\QQMessageRelay\QQMessageRelay.exe"
If files.FileExists(exe) Then
    command = Chr(34) & exe & Chr(34)
Else
    python = root & "\.venv\Scripts\pythonw.exe"
    If Not files.FileExists(python) Then python = "D:\CodexTools\python\Scripts\pythonw.exe"
    If Not files.FileExists(python) Then
        MsgBox "Python not found. Install this project in .venv or build the desktop app.", 16, "QQ Message Relay"
        WScript.Quit 1
    End If
    command = Chr(34) & python & Chr(34) & " " & Chr(34) & root & "\launch_desktop.pyw" & Chr(34)
End If
command = command & " --config " & Chr(34) & root & "\data\desktop-settings.json" & Chr(34)
shell.CurrentDirectory = root
shell.Run command, 1, False
