Option Explicit
Dim shell, fso, appDir, runtimeDir, pythonw, scriptPath, env
Set shell = CreateObject("WScript.Shell")
Set fso = CreateObject("Scripting.FileSystemObject")
If WScript.Arguments.Count < 1 Then WScript.Quit 2
appDir = fso.GetAbsolutePathName(WScript.Arguments(0))
runtimeDir = fso.BuildPath(appDir, "runtime\python")
pythonw = fso.BuildPath(runtimeDir, "pythonw.exe")
scriptPath = fso.BuildPath(appDir, "Schedule_GUI.pyw")
If Not fso.FileExists(pythonw) Then
  shell.Run "notepad.exe """ & shell.ExpandEnvironmentStrings("%TEMP%") & "\CarrierSchedulePC-setup.log""", 1, False
  WScript.Quit 1
End If
Set env = shell.Environment("Process")
env("PATH") = runtimeDir & ";" & env("PATH")
env("PLAYWRIGHT_BROWSERS_PATH") = fso.BuildPath(appDir, "runtime\playwright-browsers")
shell.CurrentDirectory = appDir
shell.Run """" & pythonw & """ """ & scriptPath & """", 0, False
