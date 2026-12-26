; rsh Inno Setup script.
; Build: pwsh -File packaging\build-inno.ps1
; Requires Inno Setup 6 (ISCC.exe).

#ifndef Version
  #define Version "1.4.10"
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
UninstallDisplayName=rsh {#Version}
UninstallDisplayIcon={app}\rsh-gui.exe
AppPublisherURL=https://github.com/kandequandoushi-sudo/agentssh
AppSupportURL=https://github.com/kandequandoushi-sudo/agentssh/issues
AppUpdatesURL=https://github.com/kandequandoushi-sudo/agentssh/releases
VersionInfoVersion={#Version}.0
VersionInfoProductName=rsh
VersionInfoDescription=rsh installer
CloseApplications=yes
RestartApplications=no
UsePreviousAppDir=no
UsePreviousTasks=no
SetupLogging=yes
AllowNoIcons=yes

[Languages]
Name: "chinesesimplified"; MessagesFile: "ChineseSimplified.isl"

[Tasks]
Name: "desktopicon"; Description: "创建桌面快捷方式"; GroupDescription: "快捷方式与 PATH："
Name: "addtopath"; Description: "将 rsh 加入用户 PATH（推荐，智能体才能直接调用 rsh）"; GroupDescription: "快捷方式与 PATH："

[Files]
Source: "..\build\pyi\rsh.exe"; DestDir: "{app}"; Flags: ignoreversion
Source: "..\build\pyi\rsh-gui.exe"; DestDir: "{app}"; Flags: ignoreversion
Source: "path-add.ps1"; DestDir: "{app}\tools"; Flags: ignoreversion
Source: "path-remove.ps1"; DestDir: "{app}\tools"; Flags: ignoreversion
Source: "stop-old-daemon.ps1"; DestDir: "{app}\tools"; Flags: ignoreversion
Source: "stop-old-daemon.ps1"; Flags: dontcopy
Source: "uninstall-old.ps1"; Flags: dontcopy
Source: "..\..\LICENSE"; DestDir: "{app}\docs"; Flags: ignoreversion
Source: "..\..\docs\SOURCE.txt"; DestDir: "{app}\docs"; Flags: ignoreversion
Source: "..\..\README.md"; DestDir: "{app}\docs"; Flags: ignoreversion
Source: "..\..\docs\README.txt"; DestDir: "{app}\docs"; Flags: ignoreversion
Source: "..\..\docs\SECURITY.md"; DestDir: "{app}\docs"; Flags: ignoreversion
Source: "..\..\docs\CHANGELOG.md"; DestDir: "{app}\docs"; Flags: ignoreversion
Source: "..\..\docs\THIRD_PARTY_NOTICES.md"; DestDir: "{app}\docs"; Flags: ignoreversion
Source: "..\..\docs\AGENT_USAGE.md"; DestDir: "{app}\docs"; Flags: ignoreversion
Source: "..\..\docs\AGENT_GUIDE.md"; DestDir: "{app}\docs"; Flags: ignoreversion
Source: "..\..\docs\说明.md"; DestDir: "{app}\docs"; Flags: ignoreversion

[InstallDelete]
; 清理旧版自制安装器留下的开始菜单组，避免出现两套快捷方式。
Type: filesandordirs; Name: "{autoprograms}\rsh 远程 SSH"
Type: filesandordirs; Name: "{userprograms}\rsh 远程 SSH"
; 清理旧版本可能残留的 rsh 开始菜单组，确保只保留本次安装创建的入口。
Type: filesandordirs; Name: "{autoprograms}\rsh"
Type: filesandordirs; Name: "{userprograms}\rsh"
Type: files; Name: "{userdesktop}\rsh 启动器.lnk"

[Icons]
Name: "{group}\rsh 启动器"; Filename: "{app}\rsh-gui.exe"; WorkingDir: "{app}"; Comment: "rsh 远程 SSH 启动器"
Name: "{group}\卸载 rsh"; Filename: "{uninstallexe}"
Name: "{autodesktop}\rsh 启动器"; Filename: "{app}\rsh-gui.exe"; WorkingDir: "{app}"; Tasks: desktopicon

[Run]
Filename: "{app}\rsh-gui.exe"; Description: "启动 rsh 启动器"; Flags: nowait postinstall skipifsilent

[UninstallDelete]
Type: files; Name: "{app}\rsh.cmd"
Type: files; Name: "{app}\rsh-gui.cmd"
Type: files; Name: "{app}\rsh_mcp.cmd"
Type: files; Name: "{app}\启动rsh.cmd"
; 卸载时彻底清理开始菜单入口，避免开始菜单继续搜到或残留空文件夹。
Type: filesandordirs; Name: "{autoprograms}\rsh"
Type: filesandordirs; Name: "{userprograms}\rsh"
Type: filesandordirs; Name: "{autoprograms}\rsh 远程 SSH"
Type: filesandordirs; Name: "{userprograms}\rsh 远程 SSH"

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

procedure RemoveOldInstallations();
var
  ResultCode: Integer;
  ScriptPath: string;
begin
  // 卸载注册表中所有同 AppId 的旧版 rsh（不限于默认目录，
  // 也覆盖旧版按当前用户安装到任意目录的情况），确保升级后只剩一套程序与卸载项。
  ScriptPath := ExpandConstant('{tmp}\uninstall-old.ps1');
  ExtractTemporaryFile('uninstall-old.ps1');
  Exec(
    ExpandConstant('{sys}\WindowsPowerShell\v1.0\powershell.exe'),
    '-NoProfile -ExecutionPolicy Bypass -File "' + ScriptPath + '" -CurrentAppDir "' + ExpandConstant('{app}') + '"',
    '', SW_HIDE, ewWaitUntilTerminated, ResultCode);
  Log('Old installation removal exit code: ' + IntToStr(ResultCode));
  Sleep(500);
end;

function PrepareToInstall(var NeedsRestart: Boolean): String;
begin
  // Runs before the old rsh.exe is replaced (or removed on uninstall-side
  // upgrade), so the old daemon/launcher is no longer holding the files.
  StopOldDaemon();
  Sleep(300);
  RemoveOldInstallations();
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

var
  KeepUserData: Boolean;

function InitializeUninstall(): Boolean;
var
  Answer: Integer;
begin
  // 静默卸载（包括升级时自动卸载旧版本）默认保留用户数据；
  // 交互式卸载则先询问是否保留已保存的设备 IP、用户名和密码。
  KeepUserData := True;
  if not UninstallSilent then
  begin
    Answer := MsgBox(
      '是否保留用户数据（已保存的设备 IP、用户名和密码）？' + #13#10#13#10 +
      '是：保留用户数据（devices.json、vault.json、known_hosts、日志等），重新安装后可继续使用。' + #13#10 +
      '否：同时删除所有已保存的设备 IP、用户名、加密密码、known_hosts 和日志。' + #13#10 +
      '取消：暂不卸载。',
      mbConfirmation, MB_YESNOCANCEL);
    if Answer = IDCANCEL then
    begin
      Result := False;
      Exit;
    end;
    KeepUserData := (Answer = IDYES);
  end;
  Result := True;
end;

procedure CurUninstallStepChanged(CurUninstallStep: TUninstallStep);
var
  UserDataDir: string;
begin
  if CurUninstallStep = usUninstall then
  begin
    // Stop the launcher/daemon before removing files so the user is not left
    // with an orphaned rsh.exe serving from a half-deleted directory.
    StopOldDaemonFromApp();
    Sleep(300);
    RunPowerShellScript('path-remove.ps1', '-Dir "' + ExpandConstant('{app}') + '"');
    if not KeepUserData then
    begin
      UserDataDir := GetEnv('USERPROFILE');
      if UserDataDir <> '' then
      begin
        UserDataDir := UserDataDir + '\.rsh';
        // 旧源码安装可能把 %USERPROFILE%\.rsh\bin 写进 PATH；既然选择删除
        // 用户数据（整个 .rsh），一并移除这条 PATH，避免留下失效路径。
        RunPowerShellScript('path-remove.ps1', '-Dir "' + UserDataDir + '\bin"');
        Log('Removing user data directory: ' + UserDataDir);
        if DirExists(UserDataDir) and not DelTree(UserDataDir, True, True, True) then
          Log('Warning: failed to completely remove user data directory: ' + UserDataDir);
      end
      else
        Log('Warning: USERPROFILE is empty; user data not removed');
    end;
  end;
end;
