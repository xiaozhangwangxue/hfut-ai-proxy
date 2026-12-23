"""
合工大 WebVPN 自动登录（CAS + ddddocr 图形验证码识别）、本地加密凭据存储与开机自启管理。
支持 Windows (DPAPI + 注册表 + Edge) 与 macOS (硬件绑定加密 + LaunchAgent + Chrome/Edge/自动下载 Chromium)。
"""

import base64
import ctypes
import ctypes.wintypes
import hashlib
import hmac
import json
import os
import plistlib
import re
import subprocess
import sys
import urllib.request
from pathlib import Path
from typing import Callable, Optional

LOGIN_URL = "https://webvpn.hfut.edu.cn/login?cas_login=true"
COOKIE_NAME = "wengine_vpn_ticketwebvpn_hfut_edu_cn"
APP_NAME = "HFUT-AI-Proxy"
MAC_LAUNCH_LABEL = "com.hfut.ai-proxy.app"


def get_data_dir() -> Path:
    if sys.platform == "win32":
        base = Path(os.environ.get("LOCALAPPDATA") or Path.home() / "AppData" / "Local")
    elif sys.platform == "darwin":
        base = Path.home() / "Library" / "Application Support"
    else:
        base = Path.home() / ".config"
    data_dir = base / APP_NAME
    data_dir.mkdir(parents=True, exist_ok=True)
    if sys.platform != "win32":
        try:
            os.chmod(data_dir, 0o700)
        except Exception:
            pass
    return data_dir


def resolve_webvpn_ip() -> str:
    """通过阿里 DoH 查询 webvpn.hfut.edu.cn 真实 IP，避免被本地代理 FakeIP 劫持。"""
    try:
        req = urllib.request.Request(
            "https://dns.alidns.com/resolve?name=webvpn.hfut.edu.cn&type=A",
            headers={"Accept": "application/json"},
        )
        with urllib.request.urlopen(req, timeout=4) as resp:
            data = json.loads(resp.read().decode("utf-8"))
            for ans in data.get("Answer") or []:
                if ans.get("type") == 1 and ans.get("data"):
                    return ans["data"]
    except Exception:
        pass
    return "120.209.180.217"


# --- 本地加密凭据存储（Windows DPAPI / macOS & Linux 机器密钥流加密） ---

class _DATA_BLOB(ctypes.Structure):
    _fields_ = [
        ("cbData", ctypes.wintypes.DWORD),
        ("pbData", ctypes.POINTER(ctypes.c_char)),
    ]


def _get_posix_machine_key() -> bytes:
    hw_id = ""
    if sys.platform == "darwin":
        try:
            out = subprocess.check_output(
                ["ioreg", "-rd1", "-c", "IOPlatformExpertDevice"],
                text=True,
                timeout=3,
                stderr=subprocess.DEVNULL,
            )
            m = re.search(r'"IOPlatformUUID"\s*=\s*"([^"]+)"', out)
            if m:
                hw_id = m.group(1)
        except Exception:
            pass
    elif Path("/etc/machine-id").exists():
        hw_id = Path("/etc/machine-id").read_text(encoding="utf-8", errors="ignore").strip()

    seed = f"{APP_NAME}:{hw_id}:{os.getuid()}:{Path.home()}".encode("utf-8")
    return hashlib.sha256(seed).digest()


def _xor_keystream(key: bytes, nonce: bytes, length: int) -> bytes:
    blocks = []
    counter = 0
    while sum(len(b) for b in blocks) < length:
        blocks.append(hashlib.sha256(key + nonce + counter.to_bytes(4, "big")).digest())
        counter += 1
    return b"".join(blocks)[:length]


def protect_secret(plain_text: str) -> str:
    if not plain_text:
        return ""
    raw = plain_text.encode("utf-8")
    if sys.platform == "win32":
        crypt32 = ctypes.windll.crypt32
        kernel32 = ctypes.windll.kernel32
        in_blob = _DATA_BLOB(len(raw), ctypes.create_string_buffer(raw, len(raw)))
        out_blob = _DATA_BLOB()
        if not crypt32.CryptProtectData(ctypes.byref(in_blob), APP_NAME, None, None, None, 0, ctypes.byref(out_blob)):
            raise ctypes.WinError()
        try:
            encrypted = ctypes.string_at(out_blob.pbData, out_blob.cbData)
            return "dpapi:" + base64.b64encode(encrypted).decode("ascii")
        finally:
            kernel32.LocalFree(out_blob.pbData)

    key = _get_posix_machine_key()
    nonce = os.urandom(16)
    stream = _xor_keystream(key, nonce, len(raw))
    ct = bytes(a ^ b for a, b in zip(raw, stream))
    mac = hmac.new(key, nonce + ct, hashlib.sha256).digest()[:16]
    return "hk1:" + base64.b64encode(nonce + mac + ct).decode("ascii")


def unprotect_secret(token: str) -> str:
    if not token:
        return ""
    if token.startswith("b64:"):
        return base64.b64decode(token[4:]).decode("utf-8")
    if token.startswith("hk1:"):
        blob = base64.b64decode(token[4:])
        if len(blob) < 32:
            return ""
        nonce, mac, ct = blob[:16], blob[16:32], blob[32:]
        key = _get_posix_machine_key()
        expected = hmac.new(key, nonce + ct, hashlib.sha256).digest()[:16]
        if not hmac.compare_digest(mac, expected):
            return ""
        stream = _xor_keystream(key, nonce, len(ct))
        return bytes(a ^ b for a, b in zip(ct, stream)).decode("utf-8")
    if token.startswith("dpapi:"):
        if sys.platform != "win32":
            return ""
        raw = base64.b64decode(token[6:])
        crypt32 = ctypes.windll.crypt32
        kernel32 = ctypes.windll.kernel32
        in_blob = _DATA_BLOB(len(raw), ctypes.create_string_buffer(raw, len(raw)))
        out_blob = _DATA_BLOB()
        if not crypt32.CryptUnprotectData(ctypes.byref(in_blob), None, None, None, None, 0, ctypes.byref(out_blob)):
            return ""
        try:
            plain = ctypes.string_at(out_blob.pbData, out_blob.cbData)
            return plain.decode("utf-8")
        finally:
            kernel32.LocalFree(out_blob.pbData)
    return token


# --- 开机自启（Windows 注册表 / macOS LaunchAgent） ---

def _mac_plist_path() -> Path:
    return Path.home() / "Library" / "LaunchAgents" / f"{MAC_LAUNCH_LABEL}.plist"


def set_autostart(enabled: bool) -> None:
    if sys.platform == "win32":
        import winreg

        key_path = r"Software\Microsoft\Windows\CurrentVersion\Run"
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, key_path, 0, winreg.KEY_SET_VALUE) as key:
            if enabled:
                if getattr(sys, "frozen", False):
                    cmd = f'"{sys.executable}" --minimized'
                else:
                    app_py = Path(__file__).resolve().parent / "app.py"
                    cmd = f'"{sys.executable}" "{app_py}" --minimized'
                winreg.SetValueEx(key, APP_NAME, 0, winreg.REG_SZ, cmd)
            else:
                try:
                    winreg.DeleteValue(key, APP_NAME)
                except FileNotFoundError:
                    pass
    elif sys.platform == "darwin":
        plist_path = _mac_plist_path()
        if enabled:
            plist_path.parent.mkdir(parents=True, exist_ok=True)
            if getattr(sys, "frozen", False):
                prog_args = [sys.executable, "--minimized"]
            else:
                app_py = Path(__file__).resolve().parent / "app.py"
                prog_args = [sys.executable, str(app_py), "--minimized"]
            payload = {
                "Label": MAC_LAUNCH_LABEL,
                "ProgramArguments": prog_args,
                "RunAtLoad": True,
                "WorkingDirectory": str(get_data_dir()),
            }
            plist_path.write_bytes(plistlib.dumps(payload))
        else:
            if plist_path.exists():
                plist_path.unlink()


def is_autostart_enabled() -> bool:
    if sys.platform == "win32":
        import winreg

        key_path = r"Software\Microsoft\Windows\CurrentVersion\Run"
        try:
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, key_path, 0, winreg.KEY_READ) as key:
                winreg.QueryValueEx(key, APP_NAME)
                return True
        except FileNotFoundError:
            return False
    if sys.platform == "darwin":
        return _mac_plist_path().exists()
    return False


# --- 自动识别验证码并登录获取 WebVPN Cookie ---

def _install_playwright_chromium(log: Callable[[str], None]) -> None:
    from playwright._impl._driver import compute_driver_executable

    log("未检测到本地 Chrome/Edge，正在自动下载轻量无头浏览器组件（仅首次需要）...")
    driver_exe, driver_cli = compute_driver_executable()
    proc = subprocess.run(
        [driver_exe, driver_cli, "install", "chromium"],
        capture_output=True,
        text=True,
        check=False,
    )
    if proc.returncode != 0:
        raise RuntimeError(f"自动安装 Chromium 失败：{proc.stderr or proc.stdout}")
    log("无头浏览器组件安装完成。")


def _launch_browser(playwright_obj, headless: bool, log: Callable[[str], None]):
    """优先复用系统已安装的浏览器（Windows 优先 Edge，macOS 优先 Chrome），若无则自动装 Playwright Chromium。"""
    channels = ("chrome", "msedge", None) if sys.platform == "darwin" else ("msedge", "chrome", None)
    last_err = None
    for channel in channels:
        try:
            kwargs = {"headless": headless}
            if channel:
                kwargs["channel"] = channel
            return playwright_obj.chromium.launch(**kwargs)
        except Exception as e:
            last_err = e

    # 若均未找到（如全新 Mac 未安装 Chrome/Edge），自动安装一次 Playwright Chromium 再试
    try:
        _install_playwright_chromium(log)
        return playwright_obj.chromium.launch(headless=headless)
    except Exception as e:
        raise RuntimeError(f"无法启动浏览器（可先安装 Chrome 或 Edge）: {last_err or e}")


def fetch_webvpn_cookie(
    username: str,
    password: str,
    headed: bool = False,
    max_attempts: int = 5,
    log_cb: Optional[Callable[[str], None]] = None,
) -> str:
    from playwright.sync_api import sync_playwright

    log = log_cb or (lambda msg: print(msg, flush=True))
    ocr = None

    with sync_playwright() as p:
        browser = _launch_browser(p, headless=not headed, log=log)
        try:
            context = browser.new_context()
            page = context.new_page()

            log("正在打开合工大 WebVPN 统一身份认证页面...")
            page.goto(LOGIN_URL, wait_until="domcontentloaded", timeout=30000)
            page.wait_for_load_state("networkidle", timeout=15000)

            user_sel = 'input#username:visible, input[name="username"]:visible'
            pass_sel = 'input#pwd:visible, input[type="password"]:visible'
            captcha_input_sel = 'input#capcha:visible, input[name="capcha"]:visible, input[placeholder*="验证码"]:visible'
            captcha_img_sel = 'img#code-page:visible, img[src*="vercode" i]:visible'
            submit_sel = 'input#sb2:visible, button:visible:has-text("登录")'

            page.wait_for_selector(user_sel, timeout=15000)

            for attempt in range(1, max_attempts + 1):
                page.fill(user_sel, username)
                page.fill(pass_sel, password)

                if page.locator(captcha_input_sel).count() > 0 and page.locator(captcha_img_sel).count() > 0:
                    if ocr is None:
                        import ddddocr

                        ocr = ddddocr.DdddOcr(show_ad=False)
                    img_bytes = page.locator(captcha_img_sel).first.screenshot()
                    code = ocr.classification(img_bytes).strip()
                    log(f"第 {attempt} 次识别图形验证码: {code}")
                    page.fill(captcha_input_sel, code)

                page.locator(submit_sel).first.click()
                try:
                    page.wait_for_url(
                        lambda url: url.startswith("https://webvpn.hfut.edu.cn/")
                        and "/cas/login" not in url
                        and "cas_login=true" not in url
                        and not url.rstrip("/").endswith("/login"),
                        timeout=60000 if headed else 15000,
                    )
                    break
                except Exception:
                    body_text = page.locator("body").inner_text(timeout=3000)
                    if "密码错误" in body_text or "用户名或密码" in body_text or "锁定" in body_text:
                        raise RuntimeError("学号或密码错误（或账号被锁定），请核对后重试。")
                    if attempt == max_attempts:
                        raise RuntimeError("多次识别验证码登录未成功，请检查学号密码或点击「手动浏览器登录」。")
                    log(f"第 {attempt} 次提交未跳转（可能验证码识别偏差），正在重试...")
                    page.goto(LOGIN_URL, wait_until="networkidle", timeout=30000)

            cookies = context.cookies("https://webvpn.hfut.edu.cn")
            for c in cookies:
                if c.get("name") == COOKIE_NAME and c.get("value"):
                    return f"{COOKIE_NAME}={c['value']}"
        finally:
            browser.close()

    raise RuntimeError(f"已跳转到 WebVPN 但未找到 Cookie: {COOKIE_NAME}")
