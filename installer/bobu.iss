; Built by build.py, which passes Version and Out.
[Setup]
AppId={{7B0E6C52-3C1D-4E0B-9B53-6B2B5D0F6A11}
AppName=Bobu
AppVersion={#Version}
AppPublisher=Tinqiao Technology
DefaultDirName={localappdata}\Programs\Bobu
DisableProgramGroupPage=yes
; Always the same folder: an update clears its runtime folder.
DisableDirPage=yes
; For this user only, so no administrator rights are needed.
PrivilegesRequired=lowest
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
; Nobody has tried it on anything older.
MinVersion=10.0.19041
OutputDir={#Out}
OutputBaseFilename=Bobu-{#Version}-setup
SetupIconFile=..\desktop\icons\icon.ico
UninstallDisplayIcon={app}\Bobu.exe
UninstallDisplayName=Bobu
LicenseFile=..\LICENSE
Compression=lzma2/max
SolidCompression=yes
WizardStyle=modern
; The island is told to quit below.
CloseApplications=no
ShowLanguageDialog=auto

[Languages]
Name: "en"; MessagesFile: "compiler:Default.isl"
#if FileExists(CompilerPath + "Languages\ChineseSimplified.isl")
  #define Chinese
Name: "zh"; MessagesFile: "compiler:Languages\ChineseSimplified.isl"
#endif

[CustomMessages]
en.Autostart=Start with Windows
en.WebView=Bobu needs the Microsoft Edge WebView2 Runtime, which is missing on this computer. Open Microsoft's download page now?
#ifdef Chinese
zh.Autostart=开机自动启动
zh.WebView=Bobu 需要 Microsoft Edge WebView2 运行时，这台电脑上没有。现在打开微软的下载页吗？
#endif

[Tasks]
; Only asked the first time. Afterwards it is changed in the menu of the island, and an update keeps that.
Name: "autostart"; Description: "{cm:Autostart}"; Check: FirstTime

[InstallDelete]
; Files of an older version must not mix with the new ones.
Type: filesandordirs; Name: "{app}\runtime"

[Files]
Source: "{#Out}\files\*"; DestDir: "{app}"; Flags: recursesubdirs ignoreversion

[Icons]
Name: "{userprograms}\Bobu"; Filename: "{app}\Bobu.exe"

[Registry]
Root: HKCU; Subkey: "Software\Microsoft\Windows\CurrentVersion\Run"; ValueType: string; ValueName: "Bobu"; ValueData: """{app}\Bobu.exe"""; Tasks: autostart

[Run]
Filename: "{app}\Bobu.exe"; Description: "{cm:LaunchProgram,Bobu}"; Flags: nowait postinstall skipifsilent

[UninstallRun]
Filename: "{app}\Bobu.exe"; Parameters: "--quit"; RunOnceId: "Quit"

[Code]
const
  WebViewKey = 'Microsoft\EdgeUpdate\Clients\{F3017226-FE2A-4295-8BDF-00C3A9A7E4C5}';
  RunKey = 'Software\Microsoft\Windows\CurrentVersion\Run';

var
  Update: Boolean;

function HasWebView: Boolean;
var
  Found: String;
begin
  Result := (RegQueryStringValue(HKLM, 'SOFTWARE\WOW6432Node\' + WebViewKey, 'pv', Found)
    or RegQueryStringValue(HKCU, 'Software\' + WebViewKey, 'pv', Found)) and (Found <> '') and (Found <> '0.0.0.0');
end;

function InitializeSetup: Boolean;
var
  Code: Integer;
begin
  Result := True;
  { Asked once, before there are new files. The folder is always the same. }
  Update := FileExists(ExpandConstant('{localappdata}\Programs\Bobu\Bobu.exe'));
  if not HasWebView then begin
    if SuppressibleMsgBox(CustomMessage('WebView'), mbConfirmation, MB_YESNO, IDNO) = IDYES then
      ShellExec('open', 'https://developer.microsoft.com/microsoft-edge/webview2/', '', '', SW_SHOW, ewNoWait, Code);
    Result := False;
  end;
end;

function FirstTime: Boolean;
begin
  Result := not Update;
end;

function PrepareToInstall(var NeedsRestart: Boolean): String;
var
  Code: Integer;
begin
  Result := '';
  if FileExists(ExpandConstant('{app}\Bobu.exe')) then
    Exec(ExpandConstant('{app}\Bobu.exe'), '--quit', '', SW_HIDE, ewWaitUntilTerminated, Code);
end;

{ Another copy may have its own entry under this name. }
function StartsThisCopy: Boolean;
var
  Command: String;
begin
  Result := RegQueryStringValue(HKCU, RunKey, 'Bobu', Command)
    and (CompareText(Command, '"' + ExpandConstant('{app}\Bobu.exe') + '"') = 0);
end;

{ What WebView2 keeps to draw the island, about 40 MB and nothing of the user. Its processes may take a moment to end. }
procedure RemoveCache;
var
  Folder: String;
  I: Integer;
begin
  Folder := ExpandConstant('{localappdata}\tools.bobu.desktop');
  for I := 1 to 20 do begin
    if not DirExists(Folder + '\EBWebView') or DelTree(Folder + '\EBWebView', True, True, True) then
      Break;
    Sleep(250);
  end;
  { Only if nothing else is in it. }
  RemoveDir(Folder);
end;

procedure CurUninstallStepChanged(Step: TUninstallStep);
begin
  if (Step = usUninstall) and StartsThisCopy then
    RegDeleteValue(HKCU, RunKey, 'Bobu');
  if Step = usPostUninstall then
    RemoveCache;
end;
