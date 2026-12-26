[Setup]
AppName=合工大校内AI代理助手
AppVersion=1.3.5
AppPublisher=HFUT-AI-Proxy
DefaultDirName={localappdata}\HFUT-AI-Proxy
DefaultGroupName=合工大校内AI代理助手
OutputDir=dist_installer
OutputBaseFilename=HFUT-AI-Proxy-Setup
SetupIconFile=assets\app.ico
UninstallDisplayIcon={app}\HFUT-AI-Proxy.exe
Compression=lzma2/ultra64
SolidCompression=yes
WizardStyle=modern
PrivilegesRequired=lowest

[Languages]
Name: "english"; MessagesFile: "compiler:Default.isl"

[Tasks]
Name: "desktopicon"; Description: "创建桌面快捷方式"; GroupDescription: "附加任务:"

[Files]
Source: "dist\HFUT-AI-Proxy\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs

[Icons]
Name: "{group}\合工大校内AI代理助手"; Filename: "{app}\HFUT-AI-Proxy.exe"
Name: "{autodesktop}\合工大校内AI代理助手"; Filename: "{app}\HFUT-AI-Proxy.exe"; Tasks: desktopicon

[Run]
Filename: "{app}\HFUT-AI-Proxy.exe"; Description: "立即启动 合工大校内AI代理助手"; Flags: nowait postinstall skipifsilent
