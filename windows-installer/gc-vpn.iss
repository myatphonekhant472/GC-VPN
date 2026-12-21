; GC Bridge Windows installer (Inno Setup 6).
; Built in CI by .github/workflows/gc-vpn-windows.yml:
;   ISCC.exe /DAppVersion=1.0.3 windows-installer\gc-vpn.iss
; SourceDir defaults to the Flutter Windows Release folder; override with
; /DSourceDir=<path> for a local build. Unsigned for now, so SmartScreen
; shows "unknown publisher" (More info -> Run anyway).

#ifndef AppVersion
  #define AppVersion "1.0.3"
#endif
#ifndef SourceDir
  #define SourceDir "..\fork\build\windows\x64\runner\Release"
#endif

#define AppName "GC Bridge"
#define AppPublisher "GC IT Solutions"
#define AppExeName "GCBridge.exe"

[Setup]
; Keep this AppId stable across versions so upgrades replace the old install.
AppId={{3ED067DD-98E8-4E1A-B292-931469D9C1EE}
AppName={#AppName}
AppVersion={#AppVersion}
AppPublisher={#AppPublisher}
AppPublisherURL=https://it.gcworld.me/gc-vpn
AppSupportURL=https://t.me/Arcade2028
DefaultDirName={autopf}\{#AppName}
DefaultGroupName={#AppName}
DisableProgramGroupPage=yes
OutputDir=..\dist
OutputBaseFilename=GC-Bridge-Windows-Setup-{#AppVersion}
SetupIconFile=..\assets\gc-vpn-icon.ico
UninstallDisplayIcon={app}\{#AppExeName}
Compression=lzma2/ultra64
SolidCompression=yes
WizardStyle=modern
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
PrivilegesRequired=admin
CloseApplications=yes
RestartApplications=no
VersionInfoVersion={#AppVersion}.0
VersionInfoCompany={#AppPublisher}
VersionInfoDescription={#AppName} Setup

[Languages]
Name: "english"; MessagesFile: "compiler:Default.isl"

[Tasks]
Name: "desktopicon"; Description: "{cm:CreateDesktopIcon}"; GroupDescription: "{cm:AdditionalIcons}"; Flags: unchecked

[InstallDelete]
; Upgrades from GC VPN (<=1.0.4): remove the old-named exe + engine so
; only GCBridge.exe / GCBridgeCore.exe remain. Same AppId = in-place
; upgrade, existing folder and settings are kept.
Type: files; Name: "{app}\HiddifyCoreEngine.exe"
Type: files; Name: "{app}\GCVPN.exe"
Type: files; Name: "{app}\GCVPNCore.exe"

[Files]
; Whole Release folder: GCBridge.exe, flutter DLLs, data\, and the core
; helpers (GCBridgeCore.exe, plus HiddifyAdmin.exe / HiddifyCore.exe whose
; filenames the core DLL looks up by exact name) the TUN mode needs.
Source: "{#SourceDir}\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs

[Icons]
Name: "{group}\{#AppName}"; Filename: "{app}\{#AppExeName}"; IconFilename: "{app}\{#AppExeName}"
Name: "{group}\{cm:UninstallProgram,{#AppName}}"; Filename: "{uninstallexe}"
Name: "{autodesktop}\{#AppName}"; Filename: "{app}\{#AppExeName}"; IconFilename: "{app}\{#AppExeName}"; Tasks: desktopicon

[Run]
Filename: "{app}\{#AppExeName}"; Description: "{cm:LaunchProgram,{#StringChange(AppName, '&', '&&')}}"; Flags: nowait postinstall skipifsilent
