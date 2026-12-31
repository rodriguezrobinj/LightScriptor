; Instalador de LightScriptor (Inno Setup 6)
; Compilación local:
;   "C:\Program Files (x86)\Inno Setup 6\ISCC.exe" /DAppVersion=0.5.0 /DAppNumericVersion=0.5.0.0 installer\setup.iss

#ifndef AppVersion
  #define AppVersion "0.0.0-dev"
#endif
#ifndef AppNumericVersion
  #define AppNumericVersion "0.0.0.0"
#endif
#ifndef OutputName
  #define OutputName "LightScriptor_" + AppVersion + "_x64-setup"
#endif

#define AppName "LightScriptor"
#define AppPublisher "LightScriptor"
#define AppURL "https://github.com/rodriguezrobinj/LightScriptor"
#define AppExeName "LightScriptor.exe"
#ifndef DistDir
  #define DistDir "..\dist\LightScriptor"
#endif
; tests/test_installer.py compila con /DPrueba: otro identificador, sin accesos directos ni registro. Nunca toca una instalación de verdad
#ifdef Prueba
  #define AppGuid "{{0B9B7D0E-6C1B-4B0E-9C53-PRUEBA000001}"
#else
  #define AppGuid "{{F3F4BAAF-7ADA-40DD-8A83-0BB31ADFEDEA}"
#endif

[Setup]
; Identificador fijo para que nuevas versiones actualicen sobre la anterior sin duplicar entradas
AppId={#AppGuid}
#ifdef Prueba
CreateUninstallRegKey=no
UsePreviousAppDir=no
#endif
AppName={#AppName}
AppVersion={#AppVersion}
AppVerName={#AppName} {#AppVersion}
AppPublisher={#AppPublisher}
AppPublisherURL={#AppURL}
AppSupportURL={#AppURL}/issues
AppUpdatesURL={#AppURL}/releases
VersionInfoVersion={#AppNumericVersion}
VersionInfoDescription=Instalador de {#AppName}
VersionInfoProductName={#AppName}
; ProductVersion solo admite A.B.C.D: «0.5.0-beta.1» o «0.0.0-dev» van en el texto
VersionInfoProductVersion={#AppNumericVersion}
VersionInfoProductTextVersion={#AppVersion}

; Solo Windows 10 y 11 de 64 bits
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
MinVersion=10.0

; Instalación por usuario por defecto (sin UAC), con opción de instalar para todos los usuarios (también vía WinGet)
PrivilegesRequired=lowest
PrivilegesRequiredOverridesAllowed=dialog commandline
DefaultDirName={autopf}\{#AppName}
DefaultGroupName={#AppName}
DisableProgramGroupPage=yes

; Apariencia, licencia e idioma automático
WizardStyle=modern
SetupIconFile=..\icon.ico
UninstallDisplayIcon={app}\{#AppExeName}
UninstallDisplayName={#AppName}
LicenseFile=..\LICENSE
ShowLanguageDialog=no
LanguageDetectionMethod=uilanguage

; Salida en dist\installer\ (ignorado en .gitignore) y compresión sólida LZMA2
OutputDir=..\dist\installer
OutputBaseFilename={#OutputName}
Compression=lzma2/max
SolidCompression=yes
LZMAUseSeparateProcess=yes
; Con /DFirmar y /Sfirma=… (installer\firmar.ps1), Inno firma el instalador y el desinstalador. En local no se firma
#ifdef Firmar
SignTool=firma
SignedUninstaller=yes
#endif

; Actualizaciones limpias aunque el usuario tenga la app abierta
CloseApplications=yes
CloseApplicationsFilter=*.exe,*.dll
RestartApplications=yes
ChangesAssociations=yes

[Languages]
Name: "spanish"; MessagesFile: "compiler:Languages\Spanish.isl"
Name: "english"; MessagesFile: "compiler:Default.isl"

[CustomMessages]
spanish.OpenWithTask=Registrar en el menú «Abrir con…» para archivos PDF, EPUB y Word (.docx)
english.OpenWithTask=Register in the "Open with…" menu for PDF, EPUB and Word (.docx) files
spanish.ProjectTask=Abrir los proyectos (.lncproj) con doble clic
english.ProjectTask=Open projects (.lncproj) with a double click
spanish.ProjectType=Proyecto de LightScriptor
english.ProjectType=LightScriptor project
spanish.DocumentType=Libro para LightScriptor
english.DocumentType=Book for LightScriptor

[Tasks]
Name: "desktopicon"; Description: "{cm:CreateDesktopIcon}"; GroupDescription: "{cm:AdditionalIcons}"; Flags: unchecked
Name: "openwith"; Description: "{cm:OpenWithTask}"; GroupDescription: "{cm:AdditionalIcons}"
Name: "projects"; Description: "{cm:ProjectTask}"; GroupDescription: "{cm:AdditionalIcons}"

[InstallDelete]
; Limpia _internal en actualizaciones para no dejar DLLs antiguas de PySide6, Chromium o PyMuPDF. Con una versión que funciona ya no está:
; ssInstall la apartó en {app}\anterior
Type: filesandordirs; Name: "{app}\_internal"
#ifndef Prueba
; Limpia el ejecutable y accesos directos heredados del nombre anterior («Light Novel Creator» / «PDF a EPUB.exe»)
Type: files; Name: "{app}\PDF a EPUB.exe"
Type: files; Name: "{autoprograms}\Light Novel Creator.lnk"
Type: files; Name: "{autodesktop}\Light Novel Creator.lnk"
#endif

[UninstallDelete]
Type: filesandordirs; Name: "{app}\anterior"

[Files]
; Sin carpeta datos\: así la versión instalada guarda ajustes y cachés en %APPDATA%\LightScriptor
Source: "{#DistDir}\{#AppExeName}"; DestDir: "{app}"; Flags: ignoreversion
Source: "{#DistDir}\*"; DestDir: "{app}"; Excludes: "{#AppExeName},datos\*"; Flags: ignoreversion recursesubdirs createallsubdirs
Source: "..\LICENSE"; DestDir: "{app}"; Flags: ignoreversion

#ifndef Prueba
[Icons]
Name: "{autoprograms}\{#AppName}"; Filename: "{app}\{#AppExeName}"; Comment: "Convertir y editar novelas ligeras en EPUB"
Name: "{autodesktop}\{#AppName}"; Filename: "{app}\{#AppExeName}"; Tasks: desktopicon; Comment: "Convertir y editar novelas ligeras en EPUB"

[Registry]
; Retira las entradas heredadas de «Abrir con…» si el usuario actualiza desde una versión anterior
Root: HKA; Subkey: "Software\Classes\Applications\PDF a EPUB.exe"; Flags: dontcreatekey deletekey
Root: HKA; Subkey: "Software\Classes\LightNovelCreator.Document"; Flags: dontcreatekey deletekey
Root: HKA; Subkey: "Software\Classes\.pdf\OpenWithProgids"; ValueName: "LightNovelCreator.Document"; Flags: dontcreatekey deletevalue
Root: HKA; Subkey: "Software\Classes\.epub\OpenWithProgids"; ValueName: "LightNovelCreator.Document"; Flags: dontcreatekey deletevalue

; Aparece en «Abrir con…» sin reemplazar el lector predeterminado de PDF o EPUB del usuario
Root: HKA; Subkey: "Software\Classes\Applications\{#AppExeName}"; ValueType: string; ValueName: "FriendlyAppName"; ValueData: "{#AppName}"; Flags: uninsdeletekey; Tasks: openwith
Root: HKA; Subkey: "Software\Classes\Applications\{#AppExeName}\DefaultIcon"; ValueType: string; ValueData: """{app}\{#AppExeName}"",0"; Tasks: openwith
Root: HKA; Subkey: "Software\Classes\Applications\{#AppExeName}\shell\open"; ValueType: string; ValueName: "FriendlyAppName"; ValueData: "{#AppName}"; Tasks: openwith
Root: HKA; Subkey: "Software\Classes\Applications\{#AppExeName}\shell\open\command"; ValueType: string; ValueData: """{app}\{#AppExeName}"" ""%1"""; Tasks: openwith
Root: HKA; Subkey: "Software\Classes\Applications\{#AppExeName}\SupportedTypes"; ValueType: string; ValueName: ".pdf"; ValueData: ""; Tasks: openwith
Root: HKA; Subkey: "Software\Classes\Applications\{#AppExeName}\SupportedTypes"; ValueType: string; ValueName: ".epub"; ValueData: ""; Tasks: openwith
Root: HKA; Subkey: "Software\Classes\Applications\{#AppExeName}\SupportedTypes"; ValueType: string; ValueName: ".docx"; ValueData: ""; Tasks: openwith

Root: HKA; Subkey: "Software\Classes\LightScriptor.Document"; ValueType: string; ValueData: "{cm:DocumentType}"; Flags: uninsdeletekey; Tasks: openwith
Root: HKA; Subkey: "Software\Classes\LightScriptor.Document\DefaultIcon"; ValueType: string; ValueData: """{app}\{#AppExeName}"",0"; Tasks: openwith
Root: HKA; Subkey: "Software\Classes\LightScriptor.Document\shell\open\command"; ValueType: string; ValueData: """{app}\{#AppExeName}"" ""%1"""; Tasks: openwith
Root: HKA; Subkey: "Software\Classes\.pdf\OpenWithProgids"; ValueType: string; ValueName: "LightScriptor.Document"; ValueData: ""; Flags: uninsdeletevalue; Tasks: openwith
Root: HKA; Subkey: "Software\Classes\.epub\OpenWithProgids"; ValueType: string; ValueName: "LightScriptor.Document"; ValueData: ""; Flags: uninsdeletevalue; Tasks: openwith
Root: HKA; Subkey: "Software\Classes\.docx\OpenWithProgids"; ValueType: string; ValueName: "LightScriptor.Document"; ValueData: ""; Flags: uninsdeletevalue; Tasks: openwith

; Los proyectos portátiles son de esta aplicación. El mismo identificador que lnc/util/association.py, que lo pone y lo quita
; desde el menú; al desinstalar se borra
Root: HKA; Subkey: "Software\Classes\LightScriptor.Project"; ValueType: string; ValueData: "{cm:ProjectType}"; Flags: uninsdeletekey; Tasks: projects
Root: HKA; Subkey: "Software\Classes\LightScriptor.Project\DefaultIcon"; ValueType: string; ValueData: """{app}\{#AppExeName}"",0"; Tasks: projects
Root: HKA; Subkey: "Software\Classes\LightScriptor.Project\shell\open\command"; ValueType: string; ValueData: """{app}\{#AppExeName}"" ""%1"""; Tasks: projects
Root: HKA; Subkey: "Software\Classes\.lncproj"; ValueType: string; ValueData: "LightScriptor.Project"; Flags: uninsdeletekeyifempty uninsdeletevalue; Tasks: projects
#endif

[Run]
Filename: "{app}\{#AppExeName}"; Description: "{cm:LaunchProgram,{#StringChange(AppName, '&', '&&')}}"; Flags: nowait postinstall skipifsilent

[Code]
{ Una actualización no borra la versión que funciona hasta que la nueva demuestra que arranca. ssInstall aparta la de antes en
  «anterior» (renombrar es inmediato y no ocupa más), ssPostInstall le pregunta a la nueva con --comprobar, y si no contesta bien, o si la
  instalación se queda a medias, vuelve la de antes. }
var
  Kept, Back: Boolean;

function Old(Name: String): String;
begin
  Result := ExpandConstant('{app}\anterior\') + Name;
end;

function Now(Name: String): String;
begin
  Result := ExpandConstant('{app}\') + Name;
end;

{ La aplicación puede tardar un momento en soltar sus archivos }
function Move(Source, Target: String): Boolean;
var
  N: Integer;
begin
  Result := RenameFile(Source, Target);
  for N := 1 to 20 do begin
    if Result then Break;
    Sleep(500);
    Result := RenameFile(Source, Target);
  end;
end;

procedure RestoreOld;
begin
  Kept := False;
  DeleteFile(Now('{#AppExeName}'));
  DelTree(Now('_internal'), True, True, True);
  if Move(Old('{#AppExeName}'), Now('{#AppExeName}')) and Move(Old('_internal'), Now('_internal')) then begin
    DelTree(Now('anterior'), True, True, True);
    Back := True;
    Log('Vuelve la versión anterior');
  end else
    Log('No se pudo devolver la versión anterior: sigue en ' + Now('anterior'));
end;

procedure KeepOld;
begin
  if FileExists(Old('{#AppExeName}')) and DirExists(Old('_internal')) then begin
    { Un corte de luz dejó a medias la vez anterior: la buena es la apartada }
    Kept := True;
    Exit;
  end;
  if not (FileExists(Now('{#AppExeName}')) and DirExists(Now('_internal'))) then Exit;
  DelTree(Now('anterior'), True, True, True);
  ForceDirectories(Now('anterior'));
  if not Move(Now('_internal'), Old('_internal')) then begin
    DelTree(Now('anterior'), True, True, True);
    RaiseException('LightScriptor sigue abierto o hay un programa usando sus archivos. No se ha cambiado nada: ciérralo y vuelve a intentarlo.');
  end;
  Kept := True;
  if not Move(Now('{#AppExeName}'), Old('{#AppExeName}')) then begin
    Kept := False;
    Move(Old('_internal'), Now('_internal'));
    RaiseException('LightScriptor sigue abierto o hay un programa usando sus archivos. No se ha cambiado nada: ciérralo y vuelve a intentarlo.');
  end;
end;

{ La actualización desde la app (/SILENT /RELAUNCH=1) la reabre: la app ya se cerró sola y Restart Manager no la reabriría. [Run] no sirve:
  va antes de ssPostInstall, sin saber aún qué versión queda }
procedure Relaunch;
var
  Code: Integer;
  Params: String;
begin
  if ExpandConstant('{param:relaunch|0}') <> '1' then Exit;
  if Back then Params := '--actualizacion-fallida';
  Exec(Now('{#AppExeName}'), Params, '', SW_SHOW, ewNoWait, Code);
end;

procedure CurStepChanged(CurStep: TSetupStep);
var
  Code: Integer;
begin
  if CurStep = ssInstall then
    KeepOld
  else if (CurStep = ssPostInstall) and Kept then begin
    WizardForm.StatusLabel.Caption := 'Comprobando que la versión nueva arranca…';
    if Exec(Now('{#AppExeName}'), '--comprobar', '', SW_HIDE, ewWaitUntilTerminated, Code) and (Code = 0) then begin
      Kept := False;
      DelTree(Now('anterior'), True, True, True);
    end else begin
      Log('La versión nueva no arranca');
      RestoreOld;
      SuppressibleMsgBox('La versión nueva no arranca en este equipo. Se ha dejado la que ya tenías, con tus libros y ajustes como estaban.',
                         mbError, MB_OK, IDOK);
    end;
  end;
  if CurStep = ssPostInstall then
    Relaunch;
end;

{ Cancelada o fallida a medias: también vuelve la de antes }
procedure DeinitializeSetup;
begin
  if Kept then begin
    RestoreOld;
    Relaunch;
  end;
end;
