; rsh Inno Setup script.
; Build: pwsh -File packaging\build-inno.ps1
; Requires Inno Setup 6 (ISCC.exe).

#ifndef Version
  #define Version "1.4.4"
#endif

[Setup]
AppId={{B1198E88-162F-47A9-ACC1-327062C0DE9C}
AppName=rsh
AppVersion={#Version}
AppVerName=rsh {#Version}
AppPublisher=rsh Project
AppCopyright=Copyright (C) 2026 agentssh contributors
DefaultDirName={autopf}\rsh
DefaultGroupName=rsh
DisableDirPage=no
DisableWelcomePage=no
DisableProgramGroupPage=yes
LicenseFile=..\..\LICENSE
OutputDir=..\dist-inno
OutputBaseFilename=rsh-setup-{#Version}
Compression=lzma2/ultra64
SolidCompression=yes
WizardStyle=modern light windows11
WizardSizePercent=100
WizardBackImageFile=wizard-bg.png
WizardBackColor=#ffffff
WizardImageFile=rsh-side.png
WizardSmallImageFile=rsh-logo-small.png
SetupIconFile=rsh.ico
PrivilegesRequired=admin
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
UninstallDisplayIcon={app}\rsh-gui.exe
VersionInfoVersion={#Version}.0
VersionInfoProductName=rsh
VersionInfoDescription=rsh installer
CloseApplications=yes
RestartApplications=no
UsePreviousAppDir=no
UsePreviousTasks=yes
SetupLogging=yes
AllowNoIcons=yes

[Languages]
Name: "chinesesimplified"; MessagesFile: "ChineseSimplified.isl"

[Tasks]
Name: "desktopicon"; Description: "创建桌面快捷方式"; GroupDescription: "快捷方式与 PATH："
Name: "addtopath"; Description: "将 rsh 加入用户 PATH（推荐，智能体才能直接调用 rsh）"; GroupDescription: "快捷方式与 PATH："; Flags: checkedonce

[Files]
Source: "..\build\pyi\rsh.exe"; DestDir: "{app}"; Flags: ignoreversion
Source: "..\build\pyi\rsh-gui.exe"; DestDir: "{app}"; Flags: ignoreversion
Source: "path-add.ps1"; DestDir: "{app}\tools"; Flags: ignoreversion
Source: "path-remove.ps1"; DestDir: "{app}\tools"; Flags: ignoreversion
Source: "stop-old-daemon.ps1"; DestDir: "{app}\tools"; Flags: ignoreversion
Source: "stop-old-daemon.ps1"; Flags: dontcopy
Source: "..\..\LICENSE"; DestDir: "{app}\docs"; Flags: ignoreversion
Source: "..\..\SOURCE.txt"; DestDir: "{app}\docs"; Flags: ignoreversion
Source: "..\..\README.md"; DestDir: "{app}\docs"; Flags: ignoreversion
Source: "..\..\README.txt"; DestDir: "{app}\docs"; Flags: ignoreversion
Source: "..\..\SECURITY.md"; DestDir: "{app}\docs"; Flags: ignoreversion
Source: "..\..\CHANGELOG.md"; DestDir: "{app}\docs"; Flags: ignoreversion
Source: "..\..\THIRD_PARTY_NOTICES.md"; DestDir: "{app}\docs"; Flags: ignoreversion
Source: "..\..\AGENT_USAGE.md"; DestDir: "{app}\docs"; Flags: ignoreversion
Source: "..\..\AGENT_GUIDE.md"; DestDir: "{app}\docs"; Flags: ignoreversion
Source: "..\..\说明.md"; DestDir: "{app}\docs"; Flags: ignoreversion

[InstallDelete]
; 清理旧版自制安装器留下的开始菜单组，避免出现两套快捷方式。
Type: filesandordirs; Name: "{autoprograms}\rsh 远程 SSH"

[Icons]
Name: "{group}\rsh 启动器"; Filename: "{app}\rsh-gui.exe"; WorkingDir: "{app}"
Name: "{group}\卸载 rsh"; Filename: "{uninstallexe}"
Name: "{autodesktop}\rsh 启动器"; Filename: "{app}\rsh-gui.exe"; WorkingDir: "{app}"; Tasks: desktopicon

[Run]
Filename: "{app}\rsh-gui.exe"; Description: "启动 rsh 启动器"; Flags: nowait postinstall skipifsilent

[UninstallDelete]
Type: files; Name: "{app}\rsh.cmd"
Type: files; Name: "{app}\rsh-gui.cmd"
Type: files; Name: "{app}\rsh_mcp.cmd"
Type: files; Name: "{app}\启动rsh.cmd"

[Code]
procedure InitializeWizard();
begin
  // 标题与正文配色向 Proteus 安装向导的蓝白风格靠拢。
  WizardForm.PageNameLabel.Font.Name := 'Microsoft YaHei UI';
  WizardForm.PageNameLabel.Font.Size := 13;
  WizardForm.PageNameLabel.Font.Style := [fsBold];
  WizardForm.PageNameLabel.Font.Color := StrToColor('#1B5FA8');
  WizardForm.PageDescriptionLabel.Font.Name := 'Microsoft YaHei UI';
  WizardForm.PageDescriptionLabel.Font.Size := 10;
  WizardForm.PageDescriptionLabel.Font.Color := StrToColor('#44546A');
  WizardForm.WelcomeLabel1.Font.Name := 'Microsoft YaHei UI';
  WizardForm.WelcomeLabel1.Font.Size := 18;
  WizardForm.WelcomeLabel1.Font.Style := [fsBold];
  WizardForm.WelcomeLabel1.Font.Color := StrToColor('#1B5FA8');
  WizardForm.WelcomeLabel2.Font.Name := 'Microsoft YaHei UI';
  WizardForm.WelcomeLabel2.Font.Size := 10;
  WizardForm.WelcomeLabel2.Font.Color := StrToColor('#2B3440');
  WizardForm.FinishedHeadingLabel.Font.Name := 'Microsoft YaHei UI';
  WizardForm.FinishedHeadingLabel.Font.Size := 18;
  WizardForm.FinishedHeadingLabel.Font.Style := [fsBold];
  WizardForm.FinishedHeadingLabel.Font.Color := StrToColor('#1B5FA8');
  WizardForm.FinishedLabel.Font.Name := 'Microsoft YaHei UI';
  WizardForm.FinishedLabel.Font.Size := 10;
  WizardForm.FinishedLabel.Font.Color := StrToColor('#2B3440');
end;

procedure CurPageChanged(CurPageID: Integer);
begin
  // 自定义样式会在切页时重置页面大字颜色，这里按页重新着色。
  if CurPageID = wpWelcome then
    WizardForm.WelcomeLabel1.Font.Color := StrToColor('#1B5FA8')
  else if CurPageID = wpFinished then
    WizardForm.FinishedHeadingLabel.Font.Color := StrToColor('#1B5FA8');
end;

procedure CreateWrapper(const FileName, Body: string);
begin
  SaveStringToFile(ExpandConstant('{app}\' + FileName), Body, False);
end;

procedure CreateWrappers();
begin
  CreateWrapper('rsh.cmd', '@echo off' + #13#10 + '"%~dp0rsh.exe" %*' + #13#10);
  CreateWrapper('rsh-gui.cmd', '@echo off' + #13#10 + 'start "" "%~dp0rsh-gui.exe"' + #13#10);
  CreateWrapper('rsh_mcp.cmd', '@echo off' + #13#10 + '"%~dp0rsh.exe" mcp %*' + #13#10);
  CreateWrapper('启动rsh.cmd', '@echo off' + #13#10 + 'start "" "%~dp0rsh-gui.exe"' + #13#10);
end;

function RunPowerShellScript(const ScriptName, Args: string): Boolean;
var
  ResultCode: Integer;
  ScriptPath: string;
begin
  ScriptPath := ExpandConstant('{app}\tools\' + ScriptName);
  Result := Exec(
    ExpandConstant('{sys}\WindowsPowerShell\v1.0\powershell.exe'),
    '-NoProfile -ExecutionPolicy Bypass -File "' + ScriptPath + '" ' + Args,
    '', SW_HIDE, ewWaitUntilTerminated, ResultCode) and (ResultCode = 0);
end;

procedure StopOldDaemon();
var
  ResultCode: Integer;
  ScriptPath: string;
begin
  ScriptPath := ExpandConstant('{tmp}\stop-old-daemon.ps1');
  ExtractTemporaryFile('stop-old-daemon.ps1');
  Exec(
    ExpandConstant('{sys}\WindowsPowerShell\v1.0\powershell.exe'),
    '-NoProfile -ExecutionPolicy Bypass -File "' + ScriptPath + '"',
    '', SW_HIDE, ewWaitUntilTerminated, ResultCode);
end;

procedure StopOldDaemonFromApp();
begin
  // During uninstall ExtractTemporaryFile is not allowed; the installed copy
  // under {app}\tools is still on disk at usUninstall, so run that one.
  if FileExists(ExpandConstant('{app}\tools\stop-old-daemon.ps1')) then
    RunPowerShellScript('stop-old-daemon.ps1', '');
end;

procedure RemoveLegacyPerUserInstall();
var
  LegacyDir, Uninstaller: string;
  ResultCode, I: Integer;
begin
  // 1.4.3 及更早版本装在当前用户目录；升级到 Program Files 时先把旧版
  // 干净卸载，避免“应用和功能”出现两条记录、旧目录残留和陈旧 PATH。
  LegacyDir := ExpandConstant('{localappdata}\Programs\rsh');
  Uninstaller := LegacyDir + '\unins000.exe';
  if not FileExists(Uninstaller) then
    Exit;
  Log('Migrating legacy per-user installation: ' + LegacyDir);
  Exec(Uninstaller, '/VERYSILENT /SUPPRESSMSGBOXES /NORESTART', '', SW_HIDE, ewWaitUntilTerminated, ResultCode);
  Log('Legacy uninstaller exit code: ' + IntToStr(ResultCode));
  for I := 1 to 120 do
  begin
    if not FileExists(Uninstaller) then
      Break;
    Sleep(250);
  end;
  Sleep(500);
end;

function PrepareToInstall(var NeedsRestart: Boolean): String;
begin
  // Runs before the old rsh.exe is replaced (or removed on uninstall-side
  // upgrade), so the old daemon/launcher is no longer holding the files.
  StopOldDaemon();
  Sleep(300);
  RemoveLegacyPerUserInstall();
  Result := '';
end;

procedure CurStepChanged(CurStep: TSetupStep);
begin
  if CurStep = ssPostInstall then
  begin
    CreateWrappers();
    if WizardIsTaskSelected('addtopath') then
      RunPowerShellScript('path-add.ps1', '-Dir "' + ExpandConstant('{app}') + '"');
  end;
end;

procedure CurUninstallStepChanged(CurUninstallStep: TUninstallStep);
begin
  if CurUninstallStep = usUninstall then
  begin
    // Stop the launcher/daemon before removing files so the user is not left
    // with an orphaned rsh.exe serving from a half-deleted directory.
    StopOldDaemonFromApp();
    Sleep(300);
    RunPowerShellScript('path-remove.ps1', '-Dir "' + ExpandConstant('{app}') + '"');
  end;
end;
