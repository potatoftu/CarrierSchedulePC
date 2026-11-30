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
ArchitecturesAllowed=x64
ArchitecturesInstallIn64BitMode=x64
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
Source: "..\README.md"; DestDir: "{app}"; Flags: ignoreversion
Source: "..\BUILD_AND_INSTALL.md"; DestDir: "{app}"; Flags: ignoreversion

[Icons]
Name: "{autoprograms}\CarrierSchedulePC"; Filename: "{app}\runtime\python\pythonw.exe"; Parameters: """{app}\Schedule_GUI.pyw"""; WorkingDir: "{app}"
Name: "{autodesktop}\CarrierSchedulePC"; Filename: "{app}\runtime\python\pythonw.exe"; Parameters: """{app}\Schedule_GUI.pyw"""; WorkingDir: "{app}"; Tasks: desktopicon

[UninstallDelete]
Type: filesandordirs; Name: "{app}\runtime"

[Code]
procedure CurStepChanged(CurStep: TSetupStep);
var
  ResultCode: Integer;
  PowerShellPath: string;
  ScriptPath: string;
  Params: string;
begin
  if CurStep = ssPostInstall then
  begin
    PowerShellPath := ExpandConstant('{sys}\WindowsPowerShell\v1.0\powershell.exe');
    ScriptPath := ExpandConstant('{app}\install_dependencies.ps1');
    Params := '-NoLogo -NoProfile -ExecutionPolicy Bypass -File "' + ScriptPath +
      '" -InstallDir "' + ExpandConstant('{app}') + '"';

    if not Exec(PowerShellPath, Params, ExpandConstant('{app}'), SW_SHOW,
      ewWaitUntilTerminated, ResultCode) then
    begin
      MsgBox('Không thể khởi chạy PowerShell để cài các thành phần cần thiết. Hãy kiểm tra Windows PowerShell rồi chạy lại installer.', mbError, MB_OK);
      Abort;
    end;

    if ResultCode <> 0 then
    begin
      MsgBox('Cài đặt chưa hoàn tất (mã lỗi ' + IntToStr(ResultCode) + '). Hãy kiểm tra cửa sổ PowerShell và thử chạy lại installer. File log nếu có: %TEMP%\CarrierSchedulePC-setup.log', mbError, MB_OK);
      Abort;
    end;
  end;
end;
