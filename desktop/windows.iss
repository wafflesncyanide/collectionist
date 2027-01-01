; The Windows installer, made by build.py with Inno Setup. It's for one person, so it doesn't need an administrator.
; People's collections are in AppData\Local\Collectionist, which nothing here touches, so they stay when it's updated or uninstalled.

[Setup]
AppId={{6E0B5C0C-3B0E-4C0B-9F0B-7C1D5E2A9F41}
AppName=Collectionist
AppVersion={#VERSION}
AppPublisher=Collectionist
AppPublisherURL=https://github.com/wafflesncyanide/collectionist
PrivilegesRequired=lowest
DefaultDirName={autopf}\Collectionist
DisableProgramGroupPage=yes
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
MinVersion=10.0.17763
CloseApplications=yes
RestartApplications=no
SetupIconFile=icon.ico
UninstallDisplayIcon={app}\collectionist.exe
WizardStyle=modern
Compression=lzma2
SolidCompression=yes
OutputDir=..\dist
OutputBaseFilename=Collectionist-{#VERSION}-Setup

[Tasks]
Name: desktopicon; Description: "Add an icon to the desktop"; Flags: unchecked

[InstallDelete]
; Parts of an older version that a newer one may not have.
Type: filesandordirs; Name: "{app}\_internal"

[Files]
Source: "..\build\program\collectionist\*"; DestDir: "{app}"; Flags: recursesubdirs createallsubdirs ignoreversion

[Icons]
Name: "{autoprograms}\Collectionist"; Filename: "{app}\collectionist.exe"
Name: "{autodesktop}\Collectionist"; Filename: "{app}\collectionist.exe"; Tasks: desktopicon

[Run]
Filename: "{app}\collectionist.exe"; Description: "Open Collectionist"; Flags: nowait postinstall skipifsilent
