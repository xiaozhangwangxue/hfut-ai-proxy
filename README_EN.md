<div align="center">
  <img src="assets/app.png" width="108" height="108" alt="HFUT AI Proxy Logo" />
  <h1>HFUT AI Proxy</h1>
  <p><strong>Local OpenAI-Compatible Desktop Bridge for HFUT Campus AI Platform via WebVPN</strong></p>
  <p>
    <a href="README.md">简体中文</a> · <a href="README_EN.md">English</a> ·
    <a href="https://github.com/xiaozhangwangxue/hfut-ai-proxy/releases">Download Releases</a> ·
    <a href="https://github.com/xiaozhangwangxue/hfut-ai-proxy/issues">Issues</a>
  </p>
  <p>
    <img src="https://img.shields.io/badge/Platform-Windows%20%7C%20macOS%20%7C%20Linux-2563EB?style=flat-square" alt="Windows, macOS and Linux" />
    <img src="https://img.shields.io/badge/Python-3.11%2B-0EA5E9?style=flat-square" alt="Python 3.11+" />
    <img src="https://img.shields.io/badge/License-MIT-10B981?style=flat-square" alt="MIT License" />
  </p>
</div>

---

## Overview

HFUT's internal AI platform (GPUStack) is only accessible inside the campus network. Connecting through WebVPN normally requires manual re-login, solving image captchas, and suffers from premature SSE stream truncation and local FakeIP proxy hijacking.

**HFUT AI Proxy** runs a lightweight, reliable local OpenAI-compatible gateway (`http://127.0.0.1:8787/v1`) directly on your Windows PC:

* **Ultra-Light Zero-Dependency Installers (< 100 MB)**: Uses pure HTTP CAS authentication + a single 13 MB ONNX OCR model (**no Playwright, no OpenCV, no browser download required**).
* **Automatic WebVPN Login & Captcha OCR**: Pure async HTTP CAS flow with AES-128-ECB encryption and local ONNX captcha recognition (up to 5 retries, plus manual cookie fallback).
* **Daily Auto-Refresh & One-Click Manual Refresh**: Refreshes the WebVPN session daily at `08:00`, automatically recovers on wakeup if stale, and auto-renews seamlessly if upstream returns a `302` login redirect.
* **Stable SSE Streaming Bridge**: Uses DoH resolution to bypass local TUN/FakeIP hijacking and bridges streaming `/v1/chat/completions` requests with keepalive heartbeats and full OpenAI SSE chunk conversion (`content`, `reasoning_content`, `tool_calls`, `usage`, `[DONE]`).
* **Interactive Setup Guide on First Login**: Automatically opens the built-in setup tutorial in your browser right after login with one-click Base URL copy and client snippets.
* **One-Click AI Client Configurator (Modify & Restore)**: Built into the GUI, web console, and `cli.py` (`configure-clients` / `restore-clients`) for **Codex / Claude Code / DeepSeek Harness / ZCode / WorkBuddy / Antigravity (obsidian-prism) / Cherry Studio** with automatic pre-edit backups and one-click restore.
* **Local-Only Encrypted Credentials**: Stores credentials locally encrypted via Windows DPAPI (`CryptProtectData`).

---

## Download & Installation

Download the latest release from [**GitHub Releases**](https://github.com/xiaozhangwangxue/hfut-ai-proxy/releases):

| Package | File | Platform &amp; Best For | Notes |
| :--- | :--- | :--- | :--- |
| **Windows Installer (Recommended)** | `HFUT-AI-Proxy-Setup.exe` | Windows 10/11 PCs | Installs to `%LOCALAPPDATA%\HFUT-AI-Proxy` without admin privileges; includes desktop shortcut &amp; uninstaller |
| **Windows Portable ZIP** | `HFUT-AI-Proxy-Windows-Portable.zip` | Windows Portable / USB | Extract and double-click `HFUT-AI-Proxy.exe` |
| **macOS DMG** | `HFUT-AI-Proxy-macOS-arm64.dmg` | macOS (Apple Silicon) | Drag `HFUT-AI-Proxy.app` into Applications (run `xattr -cr /Applications/HFUT-AI-Proxy.app` if Gatekeeper prompts for ad-hoc signature) |
| **Linux DEB Package** | `HFUT-AI-Proxy-linux-amd64.deb` | Ubuntu / Debian (x86_64) | `sudo dpkg -i HFUT-AI-Proxy-linux-amd64.deb`; supports both GUI and headless `hfut-ai-proxy serve` |
| **Linux Portable Tarball** | `HFUT-AI-Proxy-Linux-x86_64.tar.gz` | Any Linux (x86_64) | Extract and run `./install.sh` (rootless install to `~/.local` + `systemd --user` unit) |
| **Checksums** | `SHA256SUMS.txt` | Integrity verification | SHA-256 hashes for all artifacts |

---

## Quick Start

1. Launch **HFUT AI Proxy**, enter your HFUT student ID and CAS password, and click **Login & Start Proxy**.
2. Once logged in, the local server starts at `http://127.0.0.1:8787/v1` and opens the interactive tutorial page in your browser.
3. Generate an API Key on the campus AI platform portal, then configure your client:
   * **Cherry Studio / ChatBox / NextChat**: OpenAI provider with Base URL `http://127.0.0.1:8787/v1`
   * **Codex CLI (`~/.codex/config.toml`)**:
     ```toml
     [model_providers.hfut]
     name = "HFUT AI"
     base_url = "http://127.0.0.1:8787/v1"
     env_key = "HFUT_API_KEY"
     wire_api = "chat"
     ```
   * **Available Models**: `DeepSeek-V4.1-Flash`, `Qwen3.8-Flash`, `GLM-5.3`, `GLM-5.3-Flash`

---

## Repository Layout

```text
.
├── app.py                  # Tkinter GUI, system tray integration, daily refresh scheduler
├── cli.py                  # Cross-platform headless CLI (for macOS / Linux / AI Agent setup)
├── auth_helper.py          # CAS login, ddddocr captcha OCR, Windows DPAPI & autostart
├── proxy_core.py           # aiohttp async proxy core, DoH resolver, SSE bridge
├── tutorial.html           # Built-in interactive setup guide opened after login
├── assets/                 # App icons (app.png / app.ico)
├── tests/                  # Core unit tests
├── build_windows.spec      # PyInstaller spec
├── installer.iss           # Inno Setup script
└── .github/workflows/      # GitHub Actions CI, smoke test, and tag release workflow
```

---

## For AI Agents (Automated Deployment Playbook)

Users can ask an AI coding agent (**Codex / Claude Code / Antigravity / OpenClaw**) to deploy this repo automatically:

> Follow the "For AI Agents" section in `https://github.com/xiaozhangwangxue/hfut-ai-proxy` to deploy the local proxy on my machine and verify `/health` and `/v1/models` (ask me to enter credentials locally rather than hardcoding them).

1. **Choose Entrypoint by Platform**:
   * **Windows Desktop**: Download `HFUT-AI-Proxy-Setup.exe` from Releases, or install deps and run `python app.py` (reuses pre-installed Microsoft Edge; no Chromium download needed).
   * **macOS / Linux / Headless Servers (no `_tkinter`)**: Use **`cli.py`**:
     ```bash
     git clone https://github.com/xiaozhangwangxue/hfut-ai-proxy.git && cd hfut-ai-proxy
     python3 -m venv .venv && source .venv/bin/activate
     pip install -r requirements.txt
     ```
2. **Authenticate Safely (Never Hardcode Credentials)**:
   ```bash
   python cli.py login    # or HFUT_USERNAME=... HFUT_PASSWORD=... python cli.py login
   ```
3. **Run & Persist Service**:
   * Start directly: `python cli.py serve --host 127.0.0.1 --port 8787` (includes built-in daily 08:00 refresh and automatic 302 cookie renewal).
   * Persist on macOS with `launchd` (`LaunchAgents`) or on Linux with `systemd --user` running `.venv/bin/python cli.py serve`.
4. **Verify Deployment**:
   ```bash
   curl -sS http://127.0.0.1:8787/health      # Expect {"ok": true, "has_cookie": true, ...}
   curl -sS -i http://127.0.0.1:8787/v1/models  # Expect upstream 401 JSON (without key) or 200 (with key)
   ```
   * Never decode the WebVPN URL into internal `172.31.x.x` IP; always point clients to `http://127.0.0.1:8787/v1`.
   * When configuring **Codex CLI** (`~/.codex/config.toml`), always set `wire_api = "chat"`.

---

## Build from Source

```powershell
pip install -r requirements.txt
python -m unittest discover -s tests -v
python app.py

# Package Windows EXE & Setup Installer
pyinstaller --noconfirm build_windows.spec
iscc installer.iss
```

---

## Changelog

### v1.3.5 (2026-12-26)
* **Daily Auto-Refresh Updated to `08:00` AM**: Aligned both desktop GUI and headless `cli.py serve` daily WebVPN session refresh from `03:00` to `08:00`.
* **Fix WebVPN `HTTP 302` CookieJar Poisoning**: Configured `aiohttp.ClientSession` with `DummyCookieJar()` so stale `Set-Cookie` headers returned on `302` redirects no longer pollute subsequent requests after refresh.
* **Fix macOS Button Click Unresponsiveness**: Switched macOS builds to Python 3.14 + Tcl/Tk `9.0.5`, reorganized main action buttons into two non-crushed rows, and added responsive entry focus bindings.
* **One-Click AI Client Configurator (Modify & Restore)**: Added GUI dialog, web view, local `/api/clients*` endpoints, and CLI subcommands (`configure-clients` / `restore-clients`) for **Codex, Claude Code, DeepSeek Harness, ZCode, WorkBuddy, Antigravity (obsidian-prism), and Cherry Studio** with automatic pre-edit backups.

---

## Security & License

* Credentials are encrypted locally per Windows user via DPAPI; see [SECURITY.md](SECURITY.md).
* Released under the [MIT License](LICENSE).
