; Built by build.py, which passes Version and Out.
[Setup]
AppId={{7B0E6C52-3C1D-4E0B-9B53-6B2B5D0F6A11}
AppName=Glancery
AppVersion={#Version}
AppPublisher=Tinqiao Technology
DefaultDirName={localappdata}\Programs\Glancery
DisableProgramGroupPage=yes
; Always the same folder: an update clears its runtime folder.
DisableDirPage=yes
; For this user only, so no administrator rights are needed.
PrivilegesRequired=lowest
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
; Windows 10 2004 is the first that can keep a window out of screen captures.
MinVersion=10.0.19041
OutputDir={#Out}
OutputBaseFilename=Glancery-{#Version}-setup
SetupIconFile=..\desktop\icons\icon.ico
UninstallDisplayIcon={app}\Glancery.exe
UninstallDisplayName=Glancery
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
en.WebView=Glancery needs the Microsoft Edge WebView2 Runtime, which is missing on this computer. Open Microsoft's download page now?
#ifdef Chinese
zh.Autostart=开机自动启动
zh.WebView=Glancery 需要 Microsoft Edge WebView2 运行时，这台电脑上没有。现在打开微软的下载页吗？
#endif

[Tasks]
Name: "autostart"; Description: "{cm:Autostart}"

[InstallDelete]
; Files of an older version must not mix with the new ones.
Type: filesandordirs; Name: "{app}\runtime"

[Files]
Source: "{#Out}\files\*"; DestDir: "{app}"; Flags: recursesubdirs ignoreversion

[Icons]
Name: "{userprograms}\Glancery"; Filename: "{app}\Glancery.exe"

[Registry]
Root: HKCU; Subkey: "Software\Microsoft\Windows\CurrentVersion\Run"; ValueType: string; ValueName: "Glancery"; ValueData: """{app}\Glancery.exe"""; Tasks: autostart
Root: HKCU; Subkey: "Software\Microsoft\Windows\CurrentVersion\Run"; ValueType: none; ValueName: "Glancery"; Flags: deletevalue; Tasks: not autostart; Check: StartsThisCopy

[Run]
Filename: "{app}\Glancery.exe"; Description: "{cm:LaunchProgram,Glancery}"; Flags: nowait postinstall skipifsilent

[UninstallRun]
Filename: "{app}\Glancery.exe"; Parameters: "--quit"; RunOnceId: "Quit"

[Code]
const
  WebViewKey = 'Microsoft\EdgeUpdate\Clients\{F3017226-FE2A-4295-8BDF-00C3A9A7E4C5}';
  RunKey = 'Software\Microsoft\Windows\CurrentVersion\Run';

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
  if not HasWebView then begin
    if SuppressibleMsgBox(CustomMessage('WebView'), mbConfirmation, MB_YESNO, IDNO) = IDYES then
      ShellExec('open', 'https://developer.microsoft.com/microsoft-edge/webview2/', '', '', SW_SHOW, ewNoWait, Code);
    Result := False;
  end;
end;

function PrepareToInstall(var NeedsRestart: Boolean): String;
var
  Code: Integer;
begin
  Result := '';
  if FileExists(ExpandConstant('{app}\Glancery.exe')) then
    Exec(ExpandConstant('{app}\Glancery.exe'), '--quit', '', SW_HIDE, ewWaitUntilTerminated, Code);
end;

{ Another copy may have its own entry under this name. }
function StartsThisCopy: Boolean;
var
  Command: String;
begin
  Result := RegQueryStringValue(HKCU, RunKey, 'Glancery', Command)
    and (CompareText(Command, '"' + ExpandConstant('{app}\Glancery.exe') + '"') = 0);
end;

procedure CurUninstallStepChanged(Step: TUninstallStep);
begin
  if (Step = usUninstall) and StartsThisCopy then
    RegDeleteValue(HKCU, RunKey, 'Glancery');
end;
