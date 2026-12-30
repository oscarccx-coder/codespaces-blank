Option Explicit

Dim shell, fso, baseDir, pythonw, launcher, command
Set shell = CreateObject("WScript.Shell")
Set fso = CreateObject("Scripting.FileSystemObject")

baseDir = fso.GetParentFolderName(WScript.ScriptFullName)
pythonw = baseDir & "\.venv\Scripts\pythonw.exe"
launcher = baseDir & "\launch_apollo.pyw"

If Not fso.FileExists(pythonw) Or Not fso.FileExists(launcher) Then
    MsgBox "Apollo's private Python environment or launcher is missing." & vbCrLf & _
           "Run Setup\01_INSTALL_APOLLO.bat first.", vbExclamation, "Apollo"
    WScript.Quit 1
End If

shell.CurrentDirectory = baseDir
command = Chr(34) & pythonw & Chr(34) & " -E " & Chr(34) & launcher & Chr(34)
On Error Resume Next
shell.Run command, 1, False
If Err.Number <> 0 Then
    MsgBox "Apollo could not be launched: " & Err.Description, vbExclamation, "Apollo"
    WScript.Quit 1
End If
