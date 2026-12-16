; Inno Setup recipe for UpdraftSetup.exe. Built by packaging/build.ps1, which passes Version and Icon.
; Installs for the current user only, so it never asks for administrator rights.

[Setup]
AppId={{8E2B6E0E-6C2F-4C7B-9A54-2F1B7C9D4E31}
AppName=Updraft
AppVersion={#Version}
AppPublisher=Updraft
DefaultDirName={localappdata}\Programs\Updraft
PrivilegesRequired=lowest
DisableProgramGroupPage=yes
OutputDir=..\dist
OutputBaseFilename=UpdraftSetup
SetupIconFile={#Icon}
UninstallDisplayIcon={app}\Updraft.exe
Compression=lzma2
SolidCompression=yes
WizardStyle=modern
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible

[Tasks]
Name: desktopicon; Description: "Put an Updraft icon on the desktop"; Flags: unchecked

[InstallDelete]
; files of an older version must not mix with the new ones
Type: filesandordirs; Name: "{app}\_internal"

[Files]
Source: "..\dist\Updraft\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs

[Icons]
Name: "{autoprograms}\Updraft"; Filename: "{app}\Updraft.exe"
Name: "{autoprograms}\Updraft Settings"; Filename: "{app}\Updraft.exe"; Parameters: "--settings"
Name: "{autodesktop}\Updraft"; Filename: "{app}\Updraft.exe"; Tasks: desktopicon

[Run]
Filename: "{app}\Updraft.exe"; Description: "Start Updraft"; Flags: nowait postinstall skipifsilent

[UninstallRun]
Filename: "{sys}\taskkill.exe"; Parameters: "/IM Updraft.exe /T /F"; Flags: runhidden; RunOnceId: "StopUpdraft"
