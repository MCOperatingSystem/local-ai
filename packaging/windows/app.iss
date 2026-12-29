; Inno Setup: the Windows installer of MCOS AI (built by build.ps1 in CI).
; Installs for the person who runs it, so Windows doesn't ask for an administrator.
#ifndef AppVersion
  #define AppVersion "0.0.0"
#endif

#ifdef Arm64
  #define Arch "arm64"
  #define Suffix "-windows-arm64-setup"
#else
  #define Arch "x64compatible"
  #define Suffix "-windows-setup"
#endif

[Setup]
AppId={{0080CF63-BBEE-5C78-B3DC-615D390968B6}
AppName=MCOS AI
AppVersion={#AppVersion}
AppPublisher=MC OS
AppPublisherURL=https://github.com/MCOperatingSystem/local-ai
DefaultDirName={autopf}\MCOS AI
DisableProgramGroupPage=yes
DisableDirPage=auto
OutputDir=..\..\out
OutputBaseFilename=mcos-local-ai-{#AppVersion}{#Suffix}
Compression=lzma2/max
SolidCompression=yes
ArchitecturesAllowed={#Arch}
ArchitecturesInstallIn64BitMode={#Arch}
PrivilegesRequired=lowest
WizardStyle=modern
UninstallDisplayName=MCOS AI
CloseApplications=force
#ifdef Sign
SignTool=mcos
#endif
RestartApplications=no

[Tasks]
Name: "desktopicon"; Description: "Put MCOS AI on the desktop"; Flags: unchecked

[InstallDelete]
; an update must not leave the older version's files behind
Type: filesandordirs; Name: "{app}\_internal"

[Files]
Source: "..\..\dist\MCOS AI\*"; DestDir: "{app}"; Flags: recursesubdirs createallsubdirs ignoreversion

[Icons]
Name: "{autoprograms}\MCOS AI"; Filename: "{app}\MCOS AI.exe"
Name: "{autodesktop}\MCOS AI"; Filename: "{app}\MCOS AI.exe"; Tasks: desktopicon

[Registry]
; the bridge that games use to reach the AI, from every login on
Root: HKCU; Subkey: "Software\Microsoft\Windows\CurrentVersion\Run"; ValueType: string; ValueName: "MCOS AI"; ValueData: """{app}\MCOS AI.exe"" --bridge"; Flags: uninsdeletevalue

[Run]
Filename: "{app}\MCOS AI.exe"; Parameters: "--bridge"; Flags: nowait
Filename: "{app}\MCOS AI.exe"; Description: "Open MCOS AI"; Flags: nowait postinstall skipifsilent

[Code]
// Once someone asked it for "AI art", MCOS AI can't be installed here again (see block.py)
function InitializeSetup(): Boolean;
begin
  Result := not FileExists(ExpandConstant('{localappdata}\MC OS\blocked\local-ai'));
  if not Result then
    SuppressibleMsgBox('MCOS AI was removed from this computer because it was asked for "AI art". It can''t be installed here again.', mbInformation, MB_OK, IDOK);
end;

// the bridge and the AI runner must not keep the files in use
procedure StopAll();
var
  Code: Integer;
begin
  Exec(ExpandConstant('{sys}\taskkill.exe'), '/F /T /IM "MCOS AI.exe"', '', SW_HIDE, ewWaitUntilTerminated, Code);
end;

function PrepareToInstall(var NeedsRestart: Boolean): String;
begin
  StopAll();
  Result := '';
end;

procedure CurUninstallStepChanged(CurUninstallStep: TUninstallStep);
begin
  if CurUninstallStep = usUninstall then
    StopAll();
end;
