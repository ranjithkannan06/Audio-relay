; MultiAudio Inno Setup 6 Script
; Per-machine installation with automated VB-CABLE driver verification

#define MyAppName "MultiAudio"
#define MyAppVersion "1.0.0"
#define MyAppPublisher "MultiAudio"
#define MyAppURL "https://github.com/MultiAudio"
#define MyAppExeName "MultiAudio.exe"

[Setup]
; Unique application identifier
AppId={{D37F02F9-8F8D-4E3F-A49A-38706346FE09}
AppName={#MyAppName}
AppVersion={#MyAppVersion}
AppPublisher={#MyAppPublisher}
AppPublisherURL={#MyAppURL}
AppSupportURL={#MyAppURL}
AppUpdatesURL={#MyAppURL}
DefaultDirName={autopf}\{#MyAppName}
DefaultGroupName={#MyAppName}
DisableProgramGroupPage=yes
PrivilegesRequired=admin
PrivilegesRequiredOverridesAllowed=dialog
ArchitecturesInstallIn64BitMode=x64
OutputDir=Output
OutputBaseFilename=MultiAudio-Setup
Compression=lzma2/max
SolidCompression=yes
WizardStyle=modern
CloseApplications=yes
CloseApplicationsFilter=*.exe
UninstallDisplayIcon={app}\{#MyAppExeName}

[Languages]
Name: "english"; MessagesFile: "compiler:Default.isl"

[Tasks]
Name: "desktopicon"; Description: "{cm:CreateDesktopIcon}"; GroupDescription: "{cm:AdditionalIcons}"; Flags: unchecked
Name: "startwithwindows"; Description: "Start MultiAudio automatically when Windows starts"; GroupDescription: "Additional options:"; Flags: unchecked

[Files]
Source: "dist\{#MyAppExeName}"; DestDir: "{app}"; Flags: ignoreversion

[Icons]
Name: "{group}\{#MyAppName}"; Filename: "{app}\{#MyAppExeName}"
Name: "{group}\{cm:UninstallProgram,{#MyAppName}}"; Filename: "{uninstallexe}"
Name: "{autodesktop}\{#MyAppName}"; Filename: "{app}\{#MyAppExeName}"; Tasks: desktopicon
Name: "{autostartup}\{#MyAppName}"; Filename: "{app}\{#MyAppExeName}"; Parameters: "--minimized"; Tasks: startwithwindows

[Registry]
; Configure startup entry if selected
Root: HKLM; Subkey: "Software\Microsoft\Windows\CurrentVersion\Run"; ValueType: string; ValueName: "{#MyAppName}"; ValueData: """{app}\{#MyAppExeName}"" --minimized"; Flags: uninsdeletevalue; Tasks: startwithwindows
; Ensure startup entry is cleaned up on uninstall even if configured via user settings
Root: HKCU; Subkey: "Software\Microsoft\Windows\CurrentVersion\Run"; ValueType: none; Flags: dontcreatekey uninsdeletevalue; ValueName: "{#MyAppName}"
Root: HKLM; Subkey: "Software\Microsoft\Windows\CurrentVersion\Run"; ValueType: none; Flags: dontcreatekey uninsdeletevalue; ValueName: "{#MyAppName}"

[Run]
Filename: "netsh.exe"; Parameters: "advfirewall firewall add rule name=""{#MyAppName}"" dir=in action=allow program=""{app}\{#MyAppExeName}"" profile=private enable=yes"; Flags: runhidden; StatusMsg: "Configuring Windows Firewall..."
Filename: "{app}\{#MyAppExeName}"; Description: "{cm:LaunchProgram,{#StringChange(MyAppName, '&', '&&')}}"; Flags: nowait postinstall skipifsilent; Check: not NeedRestart

[UninstallRun]
Filename: "netsh.exe"; Parameters: "advfirewall firewall delete rule name=""{#MyAppName}"" program=""{app}\{#MyAppExeName}"""; Flags: runhidden

[UninstallDelete]
Type: filesandordirs; Name: "{app}"

[Code]
var
  DriverPage: TWizardPage;
  DriverCheckBox: TNewCheckBox;
  DriverCheckDone: Boolean;
  DriverMissing: Boolean;
  RestartNeededFlag: Boolean;

// 1. In-place upgrade: detects and closes running MultiAudio process before copying files
function PrepareToInstall(var NeedsRestart: Boolean): String;
var
  ResultCode: Integer;
begin
  Result := '';
  // Close running MultiAudio process before file copying begins
  Exec('taskkill.exe', '/im {#MyAppExeName}', '', SW_HIDE, ewWaitUntilTerminated, ResultCode);
  Sleep(500);
  Exec('taskkill.exe', '/f /im {#MyAppExeName}', '', SW_HIDE, ewWaitUntilTerminated, ResultCode);
  Sleep(300);
end;

// 2. Initialize custom driver installation page
procedure InitializeWizard();
var
  InfoLabel: TNewStaticText;
begin
  DriverCheckDone := False;
  DriverMissing := False;
  RestartNeededFlag := False;

  // Create custom page scheduled after installation
  DriverPage := CreateCustomPage(wpInstalling, 'Virtual Audio Driver Setup', 'MultiAudio Virtual Loopback Driver Requirement');

  InfoLabel := TNewStaticText.Create(DriverPage);
  InfoLabel.Parent := DriverPage.Surface;
  InfoLabel.Left := ScaleX(0);
  InfoLabel.Top := ScaleY(10);
  InfoLabel.Width := DriverPage.SurfaceWidth;
  InfoLabel.WordWrap := True;
  InfoLabel.Caption :=
    'MultiAudio requires the VB-CABLE virtual audio driver to route system audio across multiple output devices.' + #13#10 + #13#10 +
    'The installer detected that the VB-CABLE driver is not currently installed on your computer.' + #13#10 + #13#10 +
    'You can install the driver automatically now by keeping the option below selected:';

  DriverCheckBox := TNewCheckBox.Create(DriverPage);
  DriverCheckBox.Parent := DriverPage.Surface;
  DriverCheckBox.Left := ScaleX(10);
  DriverCheckBox.Top := ScaleY(110);
  DriverCheckBox.Width := DriverPage.SurfaceWidth - ScaleX(20);
  DriverCheckBox.Caption := 'Install the free VB-CABLE virtual audio driver (required)';
  DriverCheckBox.Checked := True;
end;

// Check driver status by executing "{app}\MultiAudio.exe --check-driver"
// Contract with Agent C:
// --check-driver: 0 = installed, 1 = missing
procedure CheckDriverStatus();
var
  CheckCode: Integer;
  AppPath: String;
begin
  if not DriverCheckDone then
  begin
    DriverCheckDone := True;
    AppPath := ExpandConstant('{app}\{#MyAppExeName}');
    if FileExists(AppPath) then
    begin
      if Exec(AppPath, '--check-driver', '', SW_HIDE, ewWaitUntilTerminated, CheckCode) then
      begin
        DriverMissing := (CheckCode = 1);
      end
      else
      begin
        // If execution failed, assume missing to prompt user
        DriverMissing := True;
      end;
    end
    else
    begin
      DriverMissing := True;
    end;
  end;
end;

// Run automatic driver provisioning & check after copying files
procedure RunAutoDriverInstall();
var
  InstallCode: Integer;
  AppPath: String;
begin
  AppPath := ExpandConstant('{app}\{#MyAppExeName}');
  if not FileExists(AppPath) then Exit;

  if ShellExec('runas', AppPath, '--install-driver', ExpandConstant('{app}'), SW_SHOW, ewWaitUntilTerminated, InstallCode) then
  begin
    if InstallCode = 3 then
    begin
      RestartNeededFlag := True;
      DriverMissing := False;
    end
    else if InstallCode = 0 then
    begin
      DriverMissing := False;
    end
    else if (InstallCode = 2) and (not WizardSilent) then
    begin
      MsgBox('The VB-CABLE driver installation did not finish (exit code 2).' + #13#10 +
             'Setup will finish and allow you to retry on the next step or inside MultiAudio.',
             mbInformation, MB_OK);
    end;
  end;
end;

// After copying files: automatically check and install/download VB-CABLE when missing
procedure CurStepChanged(CurStep: TSetupStep);
begin
  if CurStep = ssPostInstall then
  begin
    CheckDriverStatus();
    if DriverMissing then
    begin
      RunAutoDriverInstall();
    end;
  end;
end;

// Skip the driver page if driver is already installed
function ShouldSkipPage(PageID: Integer): Boolean;
begin
  Result := False;
  if PageID = DriverPage.ID then
  begin
    CheckDriverStatus();
    Result := not DriverMissing;
  end;
end;

// If driver checkbox is ticked, execute "{app}\MultiAudio.exe --install-driver" with runas elevation
// Contract with Agent C:
// --install-driver: 0 = installed OK, 2 = failed, 3 = installed, restart required
function NextButtonClick(CurPageID: Integer): Boolean;
var
  InstallCode: Integer;
  AppPath: String;
begin
  Result := True;
  if CurPageID = DriverPage.ID then
  begin
    if DriverCheckBox.Checked then
    begin
      AppPath := ExpandConstant('{app}\{#MyAppExeName}');
      // Execute with runas elevation
      if ShellExec('runas', AppPath, '--install-driver', ExpandConstant('{app}'), SW_SHOW, ewWaitUntilTerminated, InstallCode) then
      begin
        if InstallCode = 3 then
        begin
          // Restart required
          RestartNeededFlag := True;
        end
        else if InstallCode = 2 then
        begin
          MsgBox('The VB-CABLE driver installation reported an error (exit code 2).' + #13#10 +
                 'MultiAudio setup will finish, but you may need to install the driver manually.',
                 mbError, MB_OK);
        end;
      end
      else
      begin
        MsgBox('Could not start the VB-CABLE driver installer with elevated privileges.', mbError, MB_OK);
      end;
    end;
  end;
end;

// If exit code is 3 (restart required), set RestartNeeded in Inno Setup
function NeedRestart(): Boolean;
begin
  Result := RestartNeededFlag;
end;

// Uninstaller:
// 1. Runs "{app}\MultiAudio.exe --restore-default" (exit code 0)
// 2. Removes app files, shortcuts and startup entry
// 3. Displays clear instructions on how the user can uninstall VB-CABLE from Windows Apps & Features if desired (never uninstalls VB-CABLE silently)
// Contract with Agent C:
// --restore-default: 0 = ok
procedure CurUninstallStepChanged(CurUninstallStep: TUninstallStep);
var
  ResultCode: Integer;
  AppPath: String;
begin
  if CurUninstallStep = usUninstall then
  begin
    // Terminate running process if any
    Exec('taskkill.exe', '/f /im {#MyAppExeName}', '', SW_HIDE, ewWaitUntilTerminated, ResultCode);
    Sleep(500);

    // Run restore-default before executable files are deleted
    AppPath := ExpandConstant('{app}\{#MyAppExeName}');
    if FileExists(AppPath) then
    begin
      Exec(AppPath, '--restore-default', '', SW_HIDE, ewWaitUntilTerminated, ResultCode);
    end;

    // Clean up startup registry keys
    RegDeleteValue(HKEY_CURRENT_USER, 'Software\Microsoft\Windows\CurrentVersion\Run', '{#MyAppName}');
    RegDeleteValue(HKEY_LOCAL_MACHINE, 'Software\Microsoft\Windows\CurrentVersion\Run', '{#MyAppName}');
  end
  else if CurUninstallStep = usPostUninstall then
  begin
    if not UninstallSilent then
    begin
      MsgBox('MultiAudio has been successfully uninstalled.' + #13#10 + #13#10 +
             'VB-CABLE Virtual Audio Driver Notice:' + #13#10 +
             'MultiAudio did not remove the VB-CABLE virtual audio driver so that any other applications relying on it continue to function normally.' + #13#10 + #13#10 +
             'If you wish to uninstall VB-CABLE manually:' + #13#10 +
             '1. Open Windows Settings (Win + I).' + #13#10 +
             '2. Navigate to "Apps" -> "Installed apps" (or "Apps & Features").' + #13#10 +
             '3. Find "VB-Audio Virtual Cable" in the list.' + #13#10 +
             '4. Click "Uninstall" and follow the driver uninstallation steps.',
             mbInformation, MB_OK);
    end;
  end;
end;
