<div align="center">
  <img src="assets/app.png" width="108" height="108" alt="HFUT AI Proxy Logo" />
  <h1>HFUT AI Proxy · 合工大校内 AI 代理助手</h1>
  <p><strong>外网直连合肥工业大学校内 AI 平台的桌面级本地 OpenAI 兼容网关（支持 Windows / macOS / Linux）</strong></p>
  <p>
    <a href="README.md">简体中文</a> · <a href="README_EN.md">English</a> ·
    <a href="https://github.com/xiaozhangwangxue/hfut-ai-proxy/releases">下载安装包</a> ·
    <a href="https://github.com/xiaozhangwangxue/hfut-ai-proxy/issues">反馈问题</a>
  </p>
  <p>
    <img src="https://img.shields.io/badge/Platform-Windows%20%7C%20macOS%20%7C%20Linux-2563EB?style=flat-square" alt="Windows, macOS and Linux" />
    <img src="https://img.shields.io/badge/Python-3.11%2B-0EA5E9?style=flat-square" alt="Python 3.11+" />
    <img src="https://img.shields.io/badge/License-MIT-10B981?style=flat-square" alt="MIT License" />
  </p>
</div>

---

## 项目简介

合肥工业大学校内 AI 平台（GPUStack）默认仅限校园网内使用，通过 WebVPN 访问不仅每次需要重新登录、识别图形验证码，且部分客户端直接调用 WebVPN 时容易遇到长连接 SSE 流截断、代理 FakeIP 劫持或 `responses` 接口不兼容问题。

**HFUT AI Proxy** 在你的 Windows 电脑本机启动一个轻量级、高稳定的 OpenAI 兼容代理服务（默认 `http://127.0.0.1:8787/v1`）：

* **极简轻量，开箱即用**：纯 HTTP 直连登录 + 轻量化单模型 ONNX 验证码识别（**零 Playwright、零浏览器依赖**，安装包体积大幅压缩至 100 MB 以内），无需提前安装 Python。
* **自动识别验证码登录 WebVPN**：纯异步协议直连合工大 CAS 完成密码 AES 加密与图形验证码识别（支持最多 5 次自动重试及手动粘贴 Cookie 兜底）。
* **每天自动保活 + 随时手动刷新**：默认每天早上 `08:00` 自动静默刷新 Cookie；唤醒检测到登录态临期或代理请求触发 WebVPN `302` 重定向时也会自动续期；同时支持在主界面或右下角托盘随时手动一键刷新。
* **解决 SSE 流式截断与重连**：内置 DoH 直连解析绕过本机梯子 FakeIP 劫持，并将校内 WebVPN 易断连的流式请求智能桥接为心保活 + 标准 OpenAI SSE 事件流（完整支持 `content`、`reasoning_content`、`tool_calls` 与 `usage`）。
* **登录后自动弹出交互式教程**：首次登录成功自动打开配置向导网页，支持一键复制 Base URL、直达校内平台创建 API Key、常用客户端接入示例。
* **7 款 AI 客户端一键配置与备份恢复**：桌面端「一键配置客户端」、网页端「一键配置客户端」与 CLI (`configure-clients` / `restore-clients`) 均支持输入 API Key 后一键写入 **Codex / Claude Code / DeepSeek Harness / ZCode / WorkBuddy / Antigravity (obsidian-prism) / Cherry Studio** 配置，写入前自动备份原始文件，随时支持一键恢复。
* **安全与隐私保护**：学号密码通过 Windows 原生 **DPAPI（`CryptProtectData`）** 当前用户级加密保存于本地 `%LOCALAPPDATA%\HFUT-AI-Proxy`，绝不明文落盘，所有通信均直接在本机与学校 WebVPN 之间完成。

---

## 下载与安装

前往 [**GitHub Releases**](https://github.com/xiaozhangwangxue/hfut-ai-proxy/releases) 下载最新版：

| 发行版本 | 文件名 | 适用平台与场景 | 说明 |
| :--- | :--- | :--- | :--- |
| **Windows 标准安装包（推荐）** | `HFUT-AI-Proxy-Setup.exe` | Windows 10/11 | 双击安装到 `%LOCALAPPDATA%\HFUT-AI-Proxy`，免管理员权限，自动创建桌面快捷方式与卸载入口 |
| **Windows 绿色便携版** | `HFUT-AI-Proxy-Windows-Portable.zip` | Windows U 盘 / 免安装 | 解压后双击目录内 `HFUT-AI-Proxy.exe` 即可运行 |
| **macOS 安装镜像** | `HFUT-AI-Proxy-macOS-arm64.dmg` | macOS (Apple Silicon M1–M4) | 打开 DMG 后将 `HFUT-AI-Proxy.app` 拖入「应用程序」即可（若首次提示无法验证开发者，执行 `xattr -cr /Applications/HFUT-AI-Proxy.app` 或右键「打开」） |
| **Linux DEB 安装包** | `HFUT-AI-Proxy-linux-amd64.deb` | Ubuntu / Debian (x86_64) | `sudo dpkg -i HFUT-AI-Proxy-linux-amd64.deb`，同时支持桌面 GUI 与命令行 `hfut-ai-proxy serve` |
| **Linux 通用压缩包** | `HFUT-AI-Proxy-Linux-x86_64.tar.gz` | 任意 Linux 发行版 (x86_64) | 解压后运行 `./install.sh`，免 root 安装至 `~/.local` 并生成 `systemd --user` 后台服务 |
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
├── cli.py                  # 跨平台无头 CLI 入口（供 macOS / Linux / AI Agent 部署）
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

## AI Agent 自动化部署指南

如果你希望让 **Codex / Claude Code / Antigravity / OpenClaw** 等 AI Agent 自动帮你完成部署，可以直接把本仓库地址发给它，并附带下面这句指令：

> 请阅读 `https://github.com/xiaozhangwangxue/hfut-ai-proxy` 的 README「AI Agent 自动化部署指南」，按当前操作系统帮我部署好本地代理服务，并在完成后用 `/health` 与 `/v1/models` 验证连通性（账号密码由我自行在本地安全输入或通过环境变量传入，不要写入代码库）。

### 给 AI Agent 的执行步骤（Playbook）

1. **判断运行平台与部署模式**：
   * **Windows 桌面环境（推荐给普通用户）**：
     * 优先引导下载最新 Release 中的 `HFUT-AI-Proxy-Setup.exe`（或 `HFUT-AI-Proxy-Portable.zip`）；
     * 如需从源码启动：创建 Python 3.12 虚拟环境，`pip install -r requirements.txt`，直接运行 `python app.py`（默认优先复用系统自带 Microsoft Edge，无需运行 `playwright install`）。
   * **macOS / Linux / 无桌面或无 `_tkinter` 环境**：
     * 必须使用无头入口 **`cli.py`**（不依赖 `tkinter` 与 `pystray`，且无需下载任何浏览器）：
       ```bash
       git clone https://github.com/xiaozhangwangxue/hfut-ai-proxy.git
       cd hfut-ai-proxy
       python3 -m venv .venv && source .venv/bin/activate
       pip install -r requirements.txt
       ```
2. **安全注入学号密码并获取 Cookie**：
   * **安全红线**：严禁将学号、密码、Cookie 或 API Key 硬编码进任何代码或提交到 Git。
   * 由用户通过交互提示或临时环境变量完成一次登录：
     ```bash
     # 方式 A：交互式安全输入（推荐）
     python cli.py login

     # 方式 B：通过临时环境变量（注意不要写入 shell 历史或提交文件）
     HFUT_USERNAME="学号" HFUT_PASSWORD="密码" python cli.py login
     ```
   * 如遇极少数图形验证码连续 5 次识别失败，改用 `python cli.py login --headed` 由用户手动完成。
3. **启动常驻本地服务与每日自动刷新**：
   * 前台验证启动：`python cli.py serve --host 127.0.0.1 --port 8787`（`cli.py serve` 已内置每日 `08:00` 自动刷新及 302 过期无感续期）。
   * **macOS 后台常驻**：可生成 `~/Library/LaunchAgents/com.hfut.ai-proxy.local.plist` 执行 `.venv/bin/python cli.py serve` 并 `launchctl load`。
   * **Linux 后台常驻**：可创建 `systemd --user` 服务执行 `.venv/bin/python cli.py serve`。
   * **Windows 后台常驻**：`app.py` / `HFUT-AI-Proxy.exe` 界面内置一键勾选「开机自动启动并最小化」，无需手写计划任务。
4. **端到端验收检查（部署后必跑）**：
   ```bash
   # 1) 检查代理健康状态与 Cookie 就绪状态（预期返回 {"ok": true, "has_cookie": true, ...}）
   curl -sS http://127.0.0.1:8787/health

   # 2) 验证请求能穿透 WebVPN 到达校内平台（未带 Key 时预期返回平台标准 401 JSON；带 Key 时返回 200 模型列表）
   curl -sS -i http://127.0.0.1:8787/v1/models
   ```
5. **帮用户配置下游 AI 客户端时的注意事项**：
   * Base URL **必须**填写本软件提供的本地代理地址 `http://127.0.0.1:8787/v1`（**切勿**将 WebVPN 路径解码成校内内网 IP `172.31.x.x` 直接配置，校外网络无法直连校内 IP 会报 `UND_ERR_CONNECT_TIMEOUT`）。
   * 不要在 Base URL 末尾手动追加 `/chat/completions`。
   * 如果接入 **Codex CLI**（`~/.codex/config.toml`），必须加上 `wire_api = "chat"`，否则默认走 `/v1/responses` 会因校内平台缺少完成事件而反复重连。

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

## 版本更新说明 (Changelog)

### v1.3.5 (2026-12-26)
* **统一每日自动刷新时间为早 `08:00`**：桌面端与无头 CLI (`cli.py serve`) 的每日自动保活触发时间均从凌晨 `03:00` 调整为早上 `08:00`。
* **修复 WebVPN `HTTP 302` CookieJar 污染问题**：为 `ProxyServer` 的 `aiohttp.ClientSession` 启用 `DummyCookieJar()`，防止 302 跳转返回的失效 `Set-Cookie` 覆盖刷新后的有效登录票据。
* **修复 macOS 客户端按钮点击无响应**：macOS 版切换 Python 3.14 + Tcl/Tk `9.0.5` 构建，按钮区改为双排防挤压布局，并为输入框补全回焦与快捷键响应绑定。
* **新增 7 款 AI 客户端一键配置与无损备份恢复**：支持在桌面端弹窗、网页控制台或 `cli.py`（`configure-clients` / `restore-clients`）输入 API Key 一键写入 **Codex / Claude Code / DeepSeek Harness / ZCode / WorkBuddy / Antigravity (obsidian-prism) / Cherry Studio**，写入前自动保留原配置快照并支持随时一键还原。

---

## 安全与免责声明

* 本项目为方便本校师生在校外合法使用校内开放 AI 资源的开源辅助工具，不提供、不存储任何账号或 API 密钥。
* 密码仅在本地通过当前 Windows 用户 DPAPI 加密保存；详细说明见 [SECURITY.md](SECURITY.md)。
* 本项目采用 [MIT License](LICENSE) 开源。
