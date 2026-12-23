<div align="center">
  <img src="assets/app.png" width="108" height="108" alt="HFUT AI Proxy Logo" />
  <h1>HFUT AI Proxy · 合工大校内 AI 代理助手</h1>
  <p><strong>外网直连合肥工业大学校内 AI 平台的桌面级本地 OpenAI 兼容网关</strong></p>
  <p>
    <a href="README.md">简体中文</a> · <a href="README_EN.md">English</a> ·
    <a href="https://github.com/xiaozhangwangxue/hfut-ai-proxy/releases">下载安装包</a> ·
    <a href="https://github.com/xiaozhangwangxue/hfut-ai-proxy/issues">反馈问题</a>
  </p>
  <p>
    <img src="https://img.shields.io/badge/Platform-Windows%2010%2F11-2563EB?style=flat-square" alt="Windows 10/11" />
    <img src="https://img.shields.io/badge/Python-3.12%2B-0EA5E9?style=flat-square" alt="Python 3.12+" />
    <img src="https://img.shields.io/badge/License-MIT-10B981?style=flat-square" alt="MIT License" />
  </p>
</div>

---

## 项目简介

合肥工业大学校内 AI 平台（GPUStack）默认仅限校园网内使用，通过 WebVPN 访问不仅每次需要重新登录、识别图形验证码，且部分客户端直接调用 WebVPN 时容易遇到长连接 SSE 流截断、代理 FakeIP 劫持或 `responses` 接口不兼容问题。

**HFUT AI Proxy** 在你的 Windows 电脑本机启动一个轻量级、高稳定的 OpenAI 兼容代理服务（默认 `http://127.0.0.1:8787/v1`）：

* **开箱即用，零环境依赖**：提供标准 Windows 安装程序 `HFUT-AI-Proxy-Setup.exe` 与免安装便携版，无需提前安装 Python。
* **自动识别验证码登录 WebVPN**：优先调用 Windows 系统自带的 **Microsoft Edge** 与内置 `ddddocr` 视觉模型自动识别图形验证码（支持最多 5 次自动重试及手动浏览器登录兜底）。
* **每天自动保活 + 随时手动刷新**：默认每天凌晨 `03:00` 自动静默刷新 Cookie；唤醒检测到登录态临期或代理请求触发 WebVPN `302` 重定向时也会自动续期；同时支持在主界面或右下角托盘随时手动一键刷新。
* **解决 SSE 流式截断与重连**：内置 DoH 直连解析绕过本机梯子 FakeIP 劫持，并将校内 WebVPN 易断连的流式请求智能桥接为心保活 + 标准 OpenAI SSE 事件流（完整支持 `content`、`reasoning_content`、`tool_calls` 与 `usage`）。
* **登录后自动弹出交互式教程**：首次登录成功自动打开配置向导网页，支持一键复制 Base URL、直达校内平台创建 API Key、常用客户端接入示例。
* **安全与隐私保护**：学号密码通过 Windows 原生 **DPAPI（`CryptProtectData`）** 当前用户级加密保存于本地 `%LOCALAPPDATA%\HFUT-AI-Proxy`，绝不明文落盘，所有通信均直接在本机与学校 WebVPN 之间完成。

---

## 下载与安装

前往 [**GitHub Releases**](https://github.com/xiaozhangwangxue/hfut-ai-proxy/releases) 下载最新版：

| 发行版本 | 文件名 | 适用场景 | 说明 |
| :--- | :--- | :--- | :--- |
| **标准安装包（推荐）** | `HFUT-AI-Proxy-Setup.exe` | 普通 Windows 10/11 用户 | 双击安装到 `%LOCALAPPDATA%\HFUT-AI-Proxy`，免管理员权限，自动创建桌面快捷方式与卸载入口 |
| **绿色便携版** | `HFUT-AI-Proxy-Portable.zip` | U 盘随身携带 / 免安装测试 | 解压后双击目录内 `HFUT-AI-Proxy.exe` 即可运行 |
| **校验文件** | `SHA256SUMS.txt` | 安全校验 | 可用于核对下载安装包完整性 |

---

## 快速上手（3 步接入）

### 第一步：登录并启动本地代理
1. 运行 **合工大校内 AI 代理助手**。
2. 输入你的**合工大学号**与**统一身份认证（CAS）密码**。
3. 点击 **「登录并启动代理（自动弹出教程）」**，等待几秒自动识别验证码登录后，本机服务即在 `http://127.0.0.1:8787/v1` 就绪，并自动在浏览器弹出使用教程。

### 第二步：在学校 AI 平台获取 API Key
1. 在自动弹出的教程页中点击 **「打开学校 AI 平台创建 API Key」**（或在浏览器登录后进入校内 AI 平台）。
2. 在平台左侧或右上角 **「API 密钥」** 页面新建一把 API Key 并复制。

### 第三步：在常用客户端中配置

* **Cherry Studio / ChatBox / NextChat**
  * 提供商类型：`OpenAI`（或 OpenAI 兼容）
  * API 地址（Base URL）：`http://127.0.0.1:8787/v1`（注意不要额外拼接 `/chat/completions`）
  * API 密钥：填写第二步获取的密钥
  * 模型 ID：`DeepSeek-V4.1-Flash`、`Qwen3.8-Flash`、`GLM-5.3`、`GLM-5.3-Flash`

* **OpenAI Codex CLI（`~/.codex/config.toml`）**
  > 校内 GPUStack 平台对 `/v1/responses` 流事件支持不完整，需显式配置 `wire_api = "chat"`：
  ```toml
  [model_providers.hfut]
  name = "HFUT AI"
  base_url = "http://127.0.0.1:8787/v1"
  env_key = "HFUT_API_KEY"
  wire_api = "chat"
  ```

* **VS Code 插件（Cline / Roo Code / Continue）**
  * API Provider 选择 `OpenAI Compatible`，Base URL 填 `http://127.0.0.1:8787/v1`。

* **局域网共享给手机 / 平板**
  * 在主界面勾选 **「允许局域网设备访问 (0.0.0.0)」**，将 Base URL 中的 `127.0.0.1` 替换为该电脑局域网 IP 即可（如提示防火墙弹窗请点击允许）。

---

## 仓库结构

```text
.
├── app.py                  # Tkinter 桌面主界面、系统托盘、每日自动刷新调度
├── auth_helper.py          # CAS 自动登录、ddddocr 验证码识别、DPAPI 加密、开机自启
├── proxy_core.py           # aiohttp 异步流式代理内核、DoH 直连解析、SSE 桥接转换
├── tutorial.html           # 登录后自动弹出的交互式中文配置教程
├── assets/                 # 应用图标（app.png / app.ico）
├── tests/                  # 核心模块单元测试
├── build_windows.spec      # PyInstaller Windows 打包配置
├── installer.iss           # Inno Setup Windows 安装向导脚本
└── .github/workflows/      # GitHub Actions 自动测试、打包与 Release 工作流
```

---

## 从源码运行与打包

```powershell
# 1. 安装依赖（建议使用 Python 3.12）
pip install -r requirements.txt

# 2. 运行单元测试
python -m unittest discover -s tests -v

# 3. 直接运行桌面端
python app.py

# 4. 打包为 Windows 可执行文件与安装向导（需安装 Inno Setup 6）
pyinstaller --noconfirm build_windows.spec
iscc installer.iss
```

---

## 安全与免责声明

* 本项目为方便本校师生在校外合法使用校内开放 AI 资源的开源辅助工具，不提供、不存储任何账号或 API 密钥。
* 密码仅在本地通过当前 Windows 用户 DPAPI 加密保存；详细说明见 [SECURITY.md](SECURITY.md)。
* 本项目采用 [MIT License](LICENSE) 开源。
