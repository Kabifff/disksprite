#define MyAppName "DiskSprite"
#define MyAppVersion "1.5.0"
#define MyAppPublisher "Kabifff"
#define MyAppURL "https://github.com/Kabifff/disksprite"
#define MyAppExeName "DiskSprite.exe"

[Setup]
AppId={{8F3A9C2E-7D41-4E5B-9A12-6C4E8B2D1F90}
AppName={#MyAppName}
AppVersion={#MyAppVersion}
AppPublisher={#MyAppPublisher}
AppPublisherURL={#MyAppURL}
AppSupportURL={#MyAppURL}
DefaultDirName={autopf}\{#MyAppName}
DefaultGroupName={#MyAppName}
PrivilegesRequired=admin
OutputDir=dist
OutputBaseFilename=DiskSprite-Setup
Compression=lzma2
SolidCompression=yes
WizardStyle=modern
#if FileExists("LICENSE")
LicenseFile=LICENSE
#endif
#if FileExists("disksprite.ico")
SetupIconFile=disksprite.ico
UninstallDisplayIcon={app}\{#MyAppExeName}
#endif

[Languages]
Name: "english"; MessagesFile: "compiler:Default.isl"

[Tasks]
Name: "desktopicon"; Description: "{cm:CreateDesktopIcon}"; GroupDescription: "{cm:AdditionalIcons}"; Flags: unchecked

[Files]
Source: "dist\{#MyAppExeName}"; DestDir: "{app}"; Flags: ignoreversion

[Icons]
Name: "{group}\{#MyAppName}"; Filename: "{app}\{#MyAppExeName}"
Name: "{group}\Uninstall {#MyAppName}"; Filename: "{uninstallexe}"
Name: "{autodesktop}\{#MyAppName}"; Filename: "{app}\{#MyAppExeName}"; Tasks: desktopicon

[Run]
Filename: "{app}\{#MyAppExeName}"; Description: "{cm:LaunchProgram,{#StringChange(MyAppName, '&', '&&')}}"; Flags: nowait postinstall skipifsilent