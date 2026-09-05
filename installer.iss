#define MyAppName "UAVRC EMMC UFS Tool"
#ifndef MyAppVersion
#define MyAppVersion "1.2.23"
#endif
#define MyAppPublisher "Wu Entropy Alliance (UAVRC)"
; 默认与 app\main.py 的 APP_VERSION 一致；build_installer.ps1 会以 /D 覆盖
#ifndef MyAppExeName
#define MyAppExeName "UAVRC_EMMC_UFS_Tool_v1.2.23.exe"
#endif
#ifndef MyAppDirName
#define MyAppDirName "UAVRC_EMMC_UFS_Tool_v1.2.23"
#endif
; 与客户端 CreateMutex 名称一致（无 Global\ 前缀）
#define MyAppMutex "UAVRC_EMMC_UFS_Tool"

[Setup]
AppId={{A8B2F73A-8ED3-46D6-B95C-CC0FAE030B45}
AppName={#MyAppName}
AppVersion={#MyAppVersion}
AppPublisher={#MyAppPublisher}
AppMutex={#MyAppMutex}
DefaultDirName={autopf}\{#MyAppName}
DefaultGroupName={#MyAppName}
DisableProgramGroupPage=yes
OutputDir=dist
OutputBaseFilename=UAVRC_EMMC_UFS_Tool_Setup_v{#MyAppVersion}
Compression=lzma
SolidCompression=yes
WizardStyle=modern
SetupIconFile=assets\uavrc_logo.ico
UninstallDisplayIcon={app}\{#MyAppExeName}
ArchitecturesInstallIn64BitMode=x64compatible
; 复制文件前二次处理占用；主流程用自定义双文字按钮
CloseApplications=yes
CloseApplicationsFilter=*.exe,*.dll
RestartApplications=no

[Languages]
Name: "chinesesimp"; MessagesFile: "compiler:Default.isl"

[Messages]
chinesesimp.ApplicationsFound=安装程序检测到以下程序正在使用需要更新的文件。建议关闭 {#MyAppName}，或勾选由安装程序关闭后继续。
chinesesimp.ApplicationsFound2=安装程序检测到以下程序仍在运行。请关闭 {#MyAppName} 或勾选由安装程序关闭后继续，否则可能安装失败。
chinesesimp.CloseApplications=由安装程序关闭上述应用程序(&A)
chinesesimp.DontCloseApplications=不要关闭（可能导致安装失败，不推荐）(&D)

[Tasks]
Name: "desktopicon"; Description: "创建桌面快捷方式"; GroupDescription: "附加任务:"; Flags: unchecked

[Files]
; onedir：安装整个目录，避免 onefile 每次启动解压到 TEMP
; MiPi 完整工具包改为桌面按需下载（GET /addons/manifest），Setup 不再携带官方 EXE
Source: "dist\{#MyAppDirName}\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs

[Icons]
Name: "{autoprograms}\{#MyAppName}"; Filename: "{app}\{#MyAppExeName}"
Name: "{autodesktop}\{#MyAppName}"; Filename: "{app}\{#MyAppExeName}"; Tasks: desktopicon

[Run]
Filename: "{app}\{#MyAppExeName}"; Description: "启动 {#MyAppName}"; Flags: nowait postinstall skipifsilent

[Code]
{ 仅匹配主程序 UAVRC_EMMC_UFS_Tool_v*，排除本 Setup（UAVRC_EMMC_UFS_Tool_Setup_v*），
  否则通配 UAVRC_EMMC_UFS_Tool* 会把安装程序自己判成「客户端在运行」导致无法安装。 }
function IsClientRunning(): Boolean;
var
  ResultCode: Integer;
  Ps: String;
  Args: String;
begin
  { Inno Pascal：无参函数也必须写 ()，否则会 Type Mismatch }
  Ps := ExpandConstant('{sys}\WindowsPowerShell\v1.0\powershell.exe');
  Args :=
    '-NoProfile -ExecutionPolicy Bypass -Command ' +
    '"$p = @(Get-Process -ErrorAction SilentlyContinue | Where-Object { ' +
    '$_.ProcessName -like ''UAVRC_EMMC_UFS_Tool_v*'' -and ' +
    '$_.ProcessName -notlike ''*_Setup_*'' }); ' +
    'if ($p.Count -gt 0) { exit 0 } else { exit 1 }"';
  if not Exec(Ps, Args, '', SW_HIDE, ewWaitUntilTerminated, ResultCode) then
  begin
    Result := False;
    Exit;
  end;
  Result := (ResultCode = 0);
end;

procedure KillClientProcesses();
var
  ResultCode: Integer;
  Ps: String;
  Args: String;
begin
  Ps := ExpandConstant('{sys}\WindowsPowerShell\v1.0\powershell.exe');
  Args :=
    '-NoProfile -ExecutionPolicy Bypass -Command ' +
    '"Get-Process -ErrorAction SilentlyContinue | Where-Object { ' +
    '$_.ProcessName -like ''UAVRC_EMMC_UFS_Tool_v*'' -and ' +
    '$_.ProcessName -notlike ''*_Setup_*'' } | ' +
    'Stop-Process -Force -ErrorAction SilentlyContinue; Start-Sleep -Milliseconds 800"';
  Exec(Ps, Args, '', SW_HIDE, ewWaitUntilTerminated, ResultCode);
  Exec(
    ExpandConstant('{sys}\taskkill.exe'),
    '/F /IM "{#MyAppExeName}" /T',
    '', SW_HIDE, ewWaitUntilTerminated, ResultCode
  );
end;

{ 设计令牌（BGR）：对齐 docs/DESKTOP_UI_SPEC.md / app/ui/theme.py }
const
  ClCanvas = $F8F6F5;       { #F5F6F8 }
  ClCard = $FFFFFF;         { #FFFFFF }
  ClText = $271811;         { #111827 }
  ClMuted = $80726B;        { #6B7280 }
  ClBorder = $EBE7E5;       { #E5E7EB }
  ClPrimary = $EB6325;      { #2563EB }

var
  CloseClientForm: TSetupForm;
  CloseClientBtnPrimary: TBitmapButton;
  CloseClientBtnGhost: TBitmapButton;
  CloseClientChoice: Integer;

procedure PaintCloseClientButton(Btn: TBitmapButton; const Caption: String; Primary: Boolean);
var
  C: TCanvas;
  Bg, Fg, Bd: TColor;
  Tw, Th, Rx: Integer;
  R: TRect;
  Bw, Bh: Integer;
begin
  if Primary then
  begin
    Bg := ClPrimary;
    Fg := clWhite;
    Bd := Bg;
  end
  else
  begin
    Bg := ClCard;
    Fg := ClText;
    Bd := ClBorder;
  end;

  { TBitmapButton 四周留 2px 焦点框，位图略小于控件 }
  Bw := Btn.Width - 4;
  Bh := Btn.Height - 4;
  if Bw < 8 then Bw := Btn.Width;
  if Bh < 8 then Bh := Btn.Height;
  Btn.Bitmap.Width := Bw;
  Btn.Bitmap.Height := Bh;
  Btn.BackColor := ClCard;
  C := Btn.Bitmap.Canvas;
  R.Left := 0;
  R.Top := 0;
  R.Right := Bw;
  R.Bottom := Bh;
  C.Brush.Color := ClCard;
  C.FillRect(R);
  C.Brush.Color := Bg;
  C.Pen.Color := Bd;
  C.Pen.Width := 1;
  Rx := ScaleX(10);
  C.RoundRect(0, 0, Bw - 1, Bh - 1, Rx * 2, Rx * 2);
  C.Brush.Style := bsClear;
  C.Font.Name := 'Microsoft YaHei UI';
  C.Font.Size := 9;
  if Primary then
    C.Font.Style := [fsBold]
  else
    C.Font.Style := [];
  C.Font.Color := Fg;
  Tw := C.TextWidth(Caption);
  Th := C.TextHeight(Caption);
  C.TextOut((Bw - Tw) div 2, (Bh - Th) div 2, Caption);
  Btn.Caption := Caption;
end;

procedure RefreshCloseClientButtons();
begin
  if CloseClientBtnPrimary <> nil then
    PaintCloseClientButton(CloseClientBtnPrimary, '自动关闭客户端并安装', True);
  if CloseClientBtnGhost <> nil then
    PaintCloseClientButton(CloseClientBtnGhost, '取消安装', False);
end;

procedure CloseClientPrimaryClick(Sender: TObject);
begin
  CloseClientChoice := mrOk;
  if CloseClientForm <> nil then
    CloseClientForm.Close;
end;

procedure CloseClientGhostClick(Sender: TObject);
begin
  CloseClientChoice := mrCancel;
  if CloseClientForm <> nil then
    CloseClientForm.Close;
end;

{ 返回 True=继续安装；False=用户取消。排版/主次按钮对齐桌面 DESKTOP_UI_SPEC。 }
function AskCloseClientOrCancel(): Boolean;
var
  Form: TSetupForm;
  Accent: TPanel;
  TitleLbl: TNewStaticText;
  BodyLbl: TNewStaticText;
  Divider: TPanel;
  Footer: TPanel;
  BtnCancel: TNewButton;
  Pad, Gap, BtnH, PrimaryW, GhostW: Integer;
begin
  CloseClientBtnPrimary := nil;
  CloseClientBtnGhost := nil;
  CloseClientChoice := mrCancel;

  { 较宽松的对话框：标题 + 说明 + 底栏主/次按钮 }
  Form := CreateCustomForm(ScaleX(440), ScaleY(260), False, True);
  CloseClientForm := Form;
  try
    Form.Caption := '{#MyAppName} 安装';
    Form.Color := ClCanvas;
    Form.Font.Name := 'Microsoft YaHei UI';
    Form.Font.Size := 9;
    Form.CenterOnShow := True;

    Pad := ScaleX(20);
    Gap := ScaleX(10);
    BtnH := ScaleY(34);
    PrimaryW := ScaleX(188);
    GhostW := ScaleX(96);

    { 顶栏主色细条，呼应产品主色 }
    Accent := TPanel.Create(Form);
    Accent.Parent := Form;
    Accent.Left := 0;
    Accent.Top := 0;
    Accent.Width := Form.ClientWidth;
    Accent.Height := ScaleY(4);
    Accent.BevelOuter := bvNone;
    Accent.Color := ClPrimary;
    Accent.ParentBackground := False;

    TitleLbl := TNewStaticText.Create(Form);
    TitleLbl.Parent := Form;
    TitleLbl.Left := Pad;
    TitleLbl.Top := ScaleY(28);
    TitleLbl.Width := Form.ClientWidth - Pad * 2;
    TitleLbl.Height := ScaleY(28);
    TitleLbl.AutoSize := False;
    TitleLbl.Caption := '检测到客户端正在运行';
    TitleLbl.Font.Name := 'Microsoft YaHei UI';
    TitleLbl.Font.Size := 12;
    TitleLbl.Font.Style := [fsBold];
    TitleLbl.Font.Color := ClText;

    BodyLbl := TNewStaticText.Create(Form);
    BodyLbl.Parent := Form;
    BodyLbl.Left := Pad;
    BodyLbl.Top := TitleLbl.Top + TitleLbl.Height + ScaleY(8);
    BodyLbl.Width := Form.ClientWidth - Pad * 2;
    BodyLbl.Height := ScaleY(88);
    BodyLbl.WordWrap := True;
    BodyLbl.AutoSize := False;
    BodyLbl.Font.Name := 'Microsoft YaHei UI';
    BodyLbl.Font.Size := 9;
    BodyLbl.Font.Color := ClMuted;
    BodyLbl.Caption :=
      '「{#MyAppName}」当前仍在运行。在线更新时客户端通常保持打开。'#13#10#13#10 +
      '请先保存工作，然后选择关闭客户端并继续安装；或取消本次安装。';

    Footer := TPanel.Create(Form);
    Footer.Parent := Form;
    Footer.Left := 0;
    Footer.Top := Form.ClientHeight - ScaleY(68);
    Footer.Width := Form.ClientWidth;
    Footer.Height := ScaleY(68);
    Footer.BevelOuter := bvNone;
    Footer.Color := ClCard;
    Footer.ParentBackground := False;

    Divider := TPanel.Create(Form);
    Divider.Parent := Form;
    Divider.Left := 0;
    Divider.Top := Footer.Top;
    Divider.Width := Form.ClientWidth;
    Divider.Height := ScaleY(1);
    Divider.BevelOuter := bvNone;
    Divider.Color := ClBorder;
    Divider.ParentBackground := False;

    { 自绘主/次按钮：蓝底主 CTA + 白底描边取消，悬停变色（TBitmapButton 可键盘聚焦） }
    CloseClientBtnPrimary := TBitmapButton.Create(Form);
    CloseClientBtnPrimary.Parent := Form;
    CloseClientBtnPrimary.Width := PrimaryW;
    CloseClientBtnPrimary.Height := BtnH;
    CloseClientBtnPrimary.Left := Form.ClientWidth - Pad - PrimaryW;
    CloseClientBtnPrimary.Top := Footer.Top + (Footer.Height - BtnH) div 2;
    CloseClientBtnPrimary.Cursor := crHand;
    CloseClientBtnPrimary.OnClick := @CloseClientPrimaryClick;

    CloseClientBtnGhost := TBitmapButton.Create(Form);
    CloseClientBtnGhost.Parent := Form;
    CloseClientBtnGhost.Width := GhostW;
    CloseClientBtnGhost.Height := BtnH;
    CloseClientBtnGhost.Left := CloseClientBtnPrimary.Left - Gap - GhostW;
    CloseClientBtnGhost.Top := CloseClientBtnPrimary.Top;
    CloseClientBtnGhost.Cursor := crHand;
    CloseClientBtnGhost.OnClick := @CloseClientGhostClick;

    RefreshCloseClientButtons();

    { 屏外系统按钮：Esc=取消；Enter 由主 TBitmapButton 聚焦处理 }
    BtnCancel := TNewButton.Create(Form);
    BtnCancel.Parent := Form;
    BtnCancel.Left := -ScaleX(1900);
    BtnCancel.Top := 0;
    BtnCancel.Width := ScaleX(80);
    BtnCancel.Height := ScaleY(24);
    BtnCancel.Caption := 'Cancel';
    BtnCancel.ModalResult := mrCancel;
    BtnCancel.Cancel := True;

    Form.ActiveControl := CloseClientBtnPrimary;
    Form.ShowModal();
    Result := (CloseClientChoice = mrOk);
  finally
    CloseClientForm := nil;
    CloseClientBtnPrimary := nil;
    CloseClientBtnGhost := nil;
    Form.Free();
  end;
end;

function InitializeSetup(): Boolean;
begin
  Result := True;
  if not IsClientRunning() then
    Exit;

  if not AskCloseClientOrCancel() then
  begin
    Result := False;
    Exit;
  end;

  KillClientProcesses();
  Sleep(500);
  if IsClientRunning() then
  begin
    MsgBox(
      '仍无法关闭正在运行的客户端。请在任务管理器中结束「UAVRC_EMMC_UFS_Tool」相关进程后重试安装。',
      mbError,
      MB_OK
    );
    Result := False;
  end;
end;
