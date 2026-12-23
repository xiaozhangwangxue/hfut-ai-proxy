# 合工大校内 AI 代理助手（Windows 客户端）

面向 Windows 10/11 电脑的独立桌面软件：无需配置 Python 环境，每台电脑安装后直接输入学号和密码即可在本地运行高速代理服务，并在登录成功后自动弹出完整使用教程。

## 核心特性
- **开箱即用**：优先调用 Windows 系统自带的 Microsoft Edge 无头登录，无需额外下载 200MB Chromium。
- **自动识别图形验证码**：内置 `ddddocr` 本地视觉识别 CAS 图形验证码（最多重试 5 次），支持一键切换手动浏览器登录兜底。
- **高稳定流式桥接**：绕过本机代理 FakeIP 劫持，自动将学校 WebVPN 容易截断的 SSE 流式请求转为非流式拉取 + 心跳保活 + 标准 OpenAI SSE 转换（完整兼容 `content`、`reasoning_content`、`tool_calls`、`usage`）。
- **自动保活与每日刷新**：Windows DPAPI（`CryptProtectData`）加密保存密码，每天凌晨 03:00 自动刷新登录态；请求遇到 Cookie 提前失效时自动静默重登并重放请求。
- **开机自启与托盘常驻**：支持最小化到系统托盘后台运行、支持一键勾选「允许局域网设备访问」。

## 源码运行（开发调试）
```powershell
pip install -r requirements.txt
python app.py
```

## 打包为 Windows 安装包（`.exe`）
```powershell
pyinstaller build_windows.spec
iscc installer.iss
```
生成的安装程序位于 `dist_installer\HFUT-AI-Proxy-Setup.exe`，可直接发给其他 Windows 电脑双击安装（免管理员权限，默认安装到 `%LOCALAPPDATA%\HFUT-AI-Proxy`）。
