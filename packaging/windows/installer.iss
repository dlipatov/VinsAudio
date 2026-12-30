#ifndef AppVersion
  #error AppVersion required
#endif
#if VER < EncodeVer(6,2,0) || VER >= EncodeVer(7,0,0)
  #error Review compiler license and installer compatibility before changing the Inno Setup range
#endif
[Setup]
AppId={{1A71F236-309B-43F8-88C9-6FBE9D9B6FE5}
AppName=VINS Audio
AppVersion={#AppVersion}
VersionInfoVersion={#NumericVersion}.0
VersionInfoTextVersion={#AppVersion}
VersionInfoProductTextVersion={#AppVersion}
DefaultDirName={localappdata}\Programs\VinsAudio
DefaultGroupName=VINS Audio
PrivilegesRequired=lowest
DisableProgramGroupPage=yes
DisableDirPage=no
ArchitecturesAllowed=x64
ArchitecturesInstallIn64BitMode=x64
OutputDir=..\..\dist
OutputBaseFilename=VinsAudio-Setup-{#AppVersion}-x64
SetupIconFile=..\..\assets\icons\vins_audio.ico
UninstallDisplayIcon={app}\VinsAudio.exe
Compression=lzma2/fast
SolidCompression=yes
CloseApplications=yes
RestartApplications=no
WizardStyle=modern
MinVersion=10.0
AllowNoIcons=yes
CreateUninstallRegKey=not IsTestInstall

[Languages]
Name: "en"; MessagesFile: "compiler:Default.isl"
Name: "ru"; MessagesFile: "compiler:Languages\Russian.isl"

[Tasks]
Name: "desktopicon"; Description: "{cm:CreateDesktopIcon}"; Flags: unchecked
Name: "startup"; Description: "{cm:Startup}"; Flags: unchecked

[CustomMessages]
en.PortableFolder=Choose another folder. This directory already contains a portable copy of VINS Audio.
ru.PortableFolder=Выберите другую папку. Здесь уже находится переносимая копия VINS Audio.
en.RuntimeRequired=Install or update Microsoft Visual C++ Redistributable x64 (14.44 or later) and restart Setup.%n%nhttps://aka.ms/vc14/vc_redist.x64.exe
ru.RuntimeRequired=Установите или обновите Microsoft Visual C++ Redistributable x64 (14.44 или новее) и запустите установщик снова.%n%nhttps://aka.ms/vc14/vc_redist.x64.exe
en.Startup=Start VINS Audio when I sign in
ru.Startup=Запускать VINS Audio при входе в Windows

[Files]
Source: "..\..\build\standalone\VinsAudio\VinsAudio.exe"; DestName: "VinsRuntimeCheck.exe"; Flags: dontcopy
Source: "..\..\build\standalone\VinsAudio\*"; DestDir: "{app}"; Excludes: "portable.flag"; Flags: ignoreversion recursesubdirs createallsubdirs

[InstallDelete]
#include "ucrt-cleanup.iss"
; Use the system VC++ runtime. Remove only the listed private DLLs.
Type: files; Name: "{app}\_internal\msvcp140.dll"
Type: files; Name: "{app}\_internal\msvcp140_1.dll"
Type: files; Name: "{app}\_internal\vcruntime140.dll"
Type: files; Name: "{app}\_internal\vcruntime140_1.dll"
Type: files; Name: "{app}\_internal\numpy.libs\msvcp140-263139962577ecda4cd9469ca360a746.dll"
Type: files; Name: "{userstartup}\VINS Audio.lnk"; Tasks: not startup; Check: not IsTestInstall
Type: files; Name: "{userdesktop}\VINS Audio.lnk"; Tasks: not desktopicon; Check: not IsTestInstall

[Icons]
Name: "{group}\VINS Audio - Licenses"; Filename: "{app}\THIRD_PARTY_NOTICES.md"; Check: not IsTestInstall
Name: "{group}\VINS Audio"; Filename: "{app}\VinsAudio.exe"; Check: not IsTestInstall
Name: "{userdesktop}\VINS Audio"; Filename: "{app}\VinsAudio.exe"; Tasks: desktopicon; Check: not IsTestInstall
Name: "{userstartup}\VINS Audio"; Filename: "{app}\VinsAudio.exe"; Parameters: "--autostart"; Tasks: startup; Check: not IsTestInstall

[Run]
Filename: "{app}\VinsAudio.exe"; Description: "{cm:LaunchProgram,VINS Audio}"; Flags: nowait postinstall skipifsilent unchecked

[Code]
function PrepareToInstall(var NeedsRestart: Boolean): String;
var
  Code: Integer;
begin
  if FileExists(ExpandConstant('{app}\portable.flag')) then
  begin
    Result := CustomMessage('PortableFolder');
    Exit;
  end;
  Result := CustomMessage('RuntimeRequired');
  if not FileExists(ExpandConstant('{tmp}\VinsRuntimeCheck.exe')) then
    ExtractTemporaryFile('VinsRuntimeCheck.exe');
  if Exec(ExpandConstant('{tmp}\VinsRuntimeCheck.exe'), '--check-runtime',
          '', SW_HIDE, ewWaitUntilTerminated, Code) then
    if Code = 0 then Result := '';
end;

function IsTestInstall: Boolean;
begin
  Result := WizardSilent and (ExpandConstant('{param:VINSTEST|0}') = '1');
end;
