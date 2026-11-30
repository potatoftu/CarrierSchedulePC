#define MyAppName "CarrierSchedulePC"
#define MyAppVersion "1.0.0"
#define MyAppPublisher "potatoftu"

[Setup]
AppId={{D226E32E-450A-44B7-9B9B-875A4D6EFAC1}
AppName={#MyAppName}
AppVersion={#MyAppVersion}
AppPublisher={#MyAppPublisher}
DefaultDirName={localappdata}\Programs\CarrierSchedulePC
DefaultGroupName={#MyAppName}
DisableProgramGroupPage=yes
PrivilegesRequired=lowest
ArchitecturesAllowed=x64os
ArchitecturesInstallIn64BitMode=x64os
OutputDir=..\dist-installer
OutputBaseFilename=CarrierSchedulePC-Setup-{#MyAppVersion}
Compression=lzma2
SolidCompression=yes
WizardStyle=modern
UninstallDisplayName={#MyAppName}
Uninstallable=yes

[Tasks]
Name: "desktopicon"; Description: "Tạo biểu tượng ngoài Desktop"; GroupDescription: "Lối tắt:"; Flags: unchecked

[Files]
Source: "..\*.py"; DestDir: "{app}"; Flags: ignoreversion
Source: "..\*.pyw"; DestDir: "{app}"; Flags: ignoreversion
Source: "..\*.xlsx"; DestDir: "{app}"; Flags: onlyifdoesntexist
Source: "..\requirements.txt"; DestDir: "{app}"; Flags: ignoreversion
Source: "install_dependencies.ps1"; DestDir: "{app}"; Flags: ignoreversion
Source: "launch_carrier.vbs"; DestDir: "{app}"; Flags: ignoreversion
Source: "..\README.md"; DestDir: "{app}"; Flags: ignoreversion
Source: "..\BUILD_AND_INSTALL.md"; DestDir: "{app}"; Flags: ignoreversion

[Icons]
Name: "{autodesktop}\CarrierSchedulePC"; Filename: "{sys}\wscript.exe"; Parameters: """{app}\launch_carrier.vbs"" ""{app}"""; WorkingDir: "{app}"; Tasks: desktopicon
Name: "{autoprograms}\CarrierSchedulePC"; Filename: "{sys}\wscript.exe"; Parameters: """{app}\launch_carrier.vbs"" ""{app}"""; WorkingDir: "{app}"

[UninstallDelete]
Type: filesandordirs; Name: "{app}\runtime"

[Code]
procedure CurStepChanged(CurStep: TSetupStep);
var
  ResultCode: Integer;
  PowerShellPath: string;
  ScriptPath: string;
  LogPath: string;
  Params: string;
begin
  if CurStep = ssPostInstall then
  begin
    PowerShellPath := ExpandConstant('{sys}\WindowsPowerShell\v1.0\powershell.exe');
    ScriptPath := ExpandConstant('{app}\install_dependencies.ps1');
    LogPath := ExpandConstant('{%TEMP}') + '\CarrierSchedulePC-setup.log';
    Params := '-NoLogo -NoProfile -ExecutionPolicy Bypass -File "' + ScriptPath +
      '" -InstallDir "' + ExpandConstant('{app}') + '"';

    if not Exec(PowerShellPath, Params, ExpandConstant('{app}'), SW_SHOW,
      ewWaitUntilTerminated, ResultCode) then
      MsgBox('Không thể khởi chạy PowerShell để cài thành phần phụ thuộc. Xem log trong %TEMP%.', mbError, MB_OK)
    else if ResultCode <> 0 then
      MsgBox('Ứng dụng đã được chép nhưng phụ thuộc chưa hoàn tất. Xem log cài đặt trong %TEMP%.', mbError, MB_OK);

    if FileExists(LogPath) then
      Exec(ExpandConstant('{sys}\notepad.exe'), '"' + LogPath + '"',
        ExpandConstant('{app}'), SW_SHOW, ewNoWait, ResultCode);
  end;
end;
