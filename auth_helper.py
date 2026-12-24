"""
合工大 WebVPN 纯 HTTP 自动登录（CAS AES-ECB 加密 + 轻量化 13MB ONNX 验证码识别）、
本地加密凭据存储与开机自启管理（零 Playwright、零 OpenCV，安装包体积 < 60MB）。
"""

import asyncio
import base64
import ctypes
import ctypes.wintypes
import hashlib
import hmac
import io
import json
import os
import plistlib
import re
import ssl
import subprocess
import sys
import time
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Callable, Optional

import aiohttp
import certifi
import numpy as np
import onnxruntime as ort
from PIL import Image
from yarl import URL

from proxy_core import DirectWebVPNResolver, WEBVPN_BASE_PATH, WEBVPN_DEFAULT_IP, WEBVPN_ORIGIN

SERVICE_URL = "https://webvpn.hfut.edu.cn/login?cas_login=true"
CAS_DIRECT_LOGIN = "https://cas.hfut.edu.cn/cas/login?service=" + urllib.parse.quote(SERVICE_URL, safe="")
CAS_DIRECT_INIT = "https://cas.hfut.edu.cn/cas/checkInitParams"
CAS_DIRECT_VERCODE = "https://cas.hfut.edu.cn/cas/vercode"
AI_VERIFY_URL = f"{WEBVPN_ORIGIN}{WEBVPN_BASE_PATH}/v1/models"
COOKIE_NAME = "wengine_vpn_ticketwebvpn_hfut_edu_cn"
APP_NAME = "HFUT-AI-Proxy"
MAC_LAUNCH_LABEL = "com.hfut.ai-proxy.app"


def get_resource_path(rel_path: str) -> Path:
    if getattr(sys, "frozen", False) and hasattr(sys, "_MEIPASS"):
        return Path(sys._MEIPASS) / rel_path
    return Path(__file__).resolve().parent / rel_path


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
        ctx = ssl.create_default_context(cafile=certifi.where())
        req = urllib.request.Request(
            "https://dns.alidns.com/resolve?name=webvpn.hfut.edu.cn&type=A",
            headers={"Accept": "application/json"},
        )
        with urllib.request.urlopen(req, timeout=4, context=ctx) as resp:
            data = json.loads(resp.read().decode("utf-8"))
            for ans in data.get("Answer") or []:
                if ans.get("type") == 1 and ans.get("data"):
                    return ans["data"]
    except Exception:
        pass
    return WEBVPN_DEFAULT_IP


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


def _linux_autostart_path() -> Path:
    cfg = Path(os.environ.get("XDG_CONFIG_HOME") or (Path.home() / ".config"))
    return cfg / "autostart" / "hfut-ai-proxy.desktop"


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
    elif sys.platform.startswith("linux"):
        desktop_path = _linux_autostart_path()
        if enabled:
            desktop_path.parent.mkdir(parents=True, exist_ok=True)
            if getattr(sys, "frozen", False):
                exec_cmd = f'"{sys.executable}" --minimized'
            else:
                app_py = Path(__file__).resolve().parent / "app.py"
                exec_cmd = f'"{sys.executable}" "{app_py}" --minimized'
            desktop_content = (
                "[Desktop Entry]\n"
                "Type=Application\n"
                "Name=HFUT AI Proxy\n"
                "Comment=HFUT Campus AI WebVPN Local Proxy\n"
                f"Exec={exec_cmd}\n"
                "Icon=hfut-ai-proxy\n"
                "Terminal=false\n"
                "X-GNOME-Autostart-enabled=true\n"
            )
            desktop_path.write_text(desktop_content, encoding="utf-8")
        else:
            if desktop_path.exists():
                desktop_path.unlink()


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
    if sys.platform.startswith("linux"):
        return _linux_autostart_path().exists()
    return False


# --- 纯 Python AES-128-ECB + PKCS7（用于 CAS 密码加密） ---

_AES_SBOX = (
    0x63,0x7C,0x77,0x7B,0xF2,0x6B,0x6F,0xC5,0x30,0x01,0x67,0x2B,0xFE,0xD7,0xAB,0x76,
    0xCA,0x82,0xC9,0x7D,0xFA,0x59,0x47,0xF0,0xAD,0xD4,0xA2,0xAF,0x9C,0xA4,0x72,0xC0,
    0xB7,0xFD,0x93,0x26,0x36,0x3F,0xF7,0xCC,0x34,0xA5,0xE5,0xF1,0x71,0xD8,0x31,0x15,
    0x04,0xC7,0x23,0xC3,0x18,0x96,0x05,0x9A,0x07,0x12,0x80,0xE2,0xEB,0x27,0xB2,0x75,
    0x09,0x83,0x2C,0x1A,0x1B,0x6E,0x5A,0xA0,0x52,0x3B,0xD6,0xB3,0x29,0xE3,0x2F,0x84,
    0x53,0xD1,0x00,0xED,0x20,0xFC,0xB1,0x5B,0x6A,0xCB,0xBE,0x39,0x4A,0x4C,0x58,0xCF,
    0xD0,0xEF,0xAA,0xFB,0x43,0x4D,0x33,0x85,0x45,0xF9,0x02,0x7F,0x50,0x3C,0x9F,0xA8,
    0x51,0xA3,0x40,0x8F,0x92,0x9D,0x38,0xF5,0xBC,0xB6,0xDA,0x21,0x10,0xFF,0xF3,0xD2,
    0xCD,0x0C,0x13,0xEC,0x5F,0x97,0x44,0x17,0xC4,0xA7,0x7E,0x3D,0x64,0x5D,0x19,0x73,
    0x60,0x81,0x4F,0xDC,0x22,0x2A,0x90,0x88,0x46,0xEE,0xB8,0x14,0xDE,0x5E,0x0B,0xDB,
    0xE0,0x32,0x3A,0x0A,0x49,0x06,0x24,0x5C,0xC2,0xD3,0xAC,0x62,0x91,0x95,0xE4,0x79,
    0xE7,0xC8,0x37,0x6D,0x8D,0xD5,0x4E,0xA9,0x6C,0x56,0xF4,0xEA,0x65,0x7A,0xAE,0x08,
    0xBA,0x78,0x25,0x2E,0x1C,0xA6,0xB4,0xC6,0xE8,0xDD,0x74,0x1F,0x4B,0xBD,0x8B,0x8A,
    0x70,0x3E,0xB5,0x66,0x48,0x03,0xF6,0x0E,0x61,0x35,0x57,0xB9,0x86,0xC1,0x1D,0x9E,
    0xE1,0xF8,0x98,0x11,0x69,0xD9,0x8E,0x94,0x9B,0x1E,0x87,0xE9,0xCE,0x55,0x28,0xDF,
    0x8C,0xA1,0x89,0x0D,0xBF,0xE6,0x42,0x68,0x41,0x99,0x2D,0x0F,0xB0,0x54,0xBB,0x16,
)
_AES_RCON = (0x01, 0x02, 0x04, 0x08, 0x10, 0x20, 0x40, 0x80, 0x1B, 0x36)


def _xtime(a: int) -> int:
    return ((a << 1) ^ 0x1B) & 0xFF if (a & 0x80) else (a << 1) & 0xFF


def aes_ecb_encrypt(plaintext: str, key_str: str) -> str:
    key = key_str.encode("utf-8")
    if len(key) != 16:
        raise RuntimeError(f"不支持的 CAS 密钥长度: {len(key)}")
    w = [list(key[i : i + 4]) for i in range(0, 16, 4)]
    for i in range(4, 44):
        t = list(w[i - 1])
        if i % 4 == 0:
            t = [_AES_SBOX[t[(j + 1) % 4]] for j in range(4)]
            t[0] ^= _AES_RCON[i // 4 - 1]
        w.append([w[i - 4][j] ^ t[j] for j in range(4)])

    raw = plaintext.encode("utf-8")
    pad = 16 - (len(raw) % 16)
    raw += bytes([pad] * pad)
    out = bytearray()
    for off in range(0, len(raw), 16):
        s = [[raw[off + r + 4 * c] for c in range(4)] for r in range(4)]
        for c in range(4):
            for r in range(4):
                s[r][c] ^= w[c][r]
        for rnd in range(1, 11):
            s = [[_AES_SBOX[s[r][c]] for c in range(4)] for r in range(4)]
            s[1] = s[1][1:] + s[1][:1]
            s[2] = s[2][2:] + s[2][:2]
            s[3] = s[3][3:] + s[3][:3]
            if rnd < 10:
                for c in range(4):
                    a, b, c2, d = s[0][c], s[1][c], s[2][c], s[3][c]
                    t = a ^ b ^ c2 ^ d
                    s[0][c] ^= t ^ _xtime(a ^ b)
                    s[1][c] ^= t ^ _xtime(b ^ c2)
                    s[2][c] ^= t ^ _xtime(c2 ^ d)
                    s[3][c] ^= t ^ _xtime(d ^ a)
            for c in range(4):
                for r in range(4):
                    s[r][c] ^= w[4 * rnd + c][r]
        for c in range(4):
            for r in range(4):
                out.append(s[r][c])
    return base64.b64encode(bytes(out)).decode("ascii")


# --- 轻量化单模型 ONNX 验证码识别（仅依赖 common_old.onnx + onnxruntime + Pillow + numpy） ---

_OCR_SESSION: Optional[ort.InferenceSession] = None
_OCR_CHARSET: Optional[list[str]] = None


def _get_ocr():
    global _OCR_SESSION, _OCR_CHARSET
    if _OCR_SESSION is None or _OCR_CHARSET is None:
        model_path = get_resource_path("assets/common_old.onnx")
        charset_path = get_resource_path("assets/old_charset.json")
        if not model_path.exists() or not charset_path.exists():
            raise RuntimeError("缺少内置 OCR 模型文件（common_old.onnx / old_charset.json）。")
        ort.set_default_logger_severity(3)
        _OCR_SESSION = ort.InferenceSession(str(model_path), providers=["CPUExecutionProvider"])
        _OCR_CHARSET = json.loads(charset_path.read_text(encoding="utf-8"))
    return _OCR_SESSION, _OCR_CHARSET


def recognize_captcha(img_bytes: bytes) -> str:
    sess, charset = _get_ocr()
    im = Image.open(io.BytesIO(img_bytes))
    target_w = max(1, int(im.size[0] * (64.0 / im.size[1])))
    im = im.resize((target_w, 64), Image.Resampling.BILINEAR).convert("L")
    arr = (np.array(im).astype(np.float32) / 255.0)[None, None, :, :]
    out = sess.run(None, {sess.get_inputs()[0].name: arr})[0]
    preds = np.argmax(out[:, 0, :], axis=1) if out.shape[1] == 1 else np.argmax(out[0, :, :], axis=1)
    chars, prev = [], None
    for idx in preds:
        idx = int(idx)
        if idx != prev and idx != 0 and 0 <= idx < len(charset):
            chars.append(charset[idx])
        prev = idx
    return "".join(chars)


# --- 纯 HTTP 自动登录获取 WebVPN Cookie ---

async def _fetch_webvpn_cookie_async(
    username: str,
    password: str,
    max_attempts: int,
    log: Callable[[str], None],
) -> str:
    webvpn_ip = await asyncio.to_thread(resolve_webvpn_ip)
    ssl_ctx = ssl.create_default_context(cafile=certifi.where())
    connector = aiohttp.TCPConnector(ssl=ssl_ctx, force_close=True, resolver=DirectWebVPNResolver(webvpn_ip))
    timeout = aiohttp.ClientTimeout(total=35, connect=10)
    ua_headers = {
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36"
    }

    async with aiohttp.ClientSession(connector=connector, timeout=timeout, headers=ua_headers) as session:
        # Step 0: 初始化 WebVPN 会话
        try:
            async with session.get(SERVICE_URL, allow_redirects=False):
                pass
        except (asyncio.TimeoutError, aiohttp.ClientError) as e:
            raise RuntimeError(f"连接 WebVPN 网关失败: {e or type(e).__name__}")

        for attempt in range(1, max_attempts + 1):
            log(f"正在连接合工大统一身份认证 (第 {attempt} 次尝试)...")
            loc = ""
            try:
                async with session.get(CAS_DIRECT_LOGIN, allow_redirects=False) as r1:
                    if r1.status in (301, 302, 303) and "ticket=" in (r1.headers.get("Location") or ""):
                        loc = r1.headers["Location"]
                    else:
                        html = await r1.text()
                        m_exec = re.search(r'name=["\']execution["\'][^>]*value=["\']([^"\']+)["\']', html, re.I)
                        if not m_exec:
                            m_exec = re.search(r'value=["\']([^"\']+)["\'][^>]*name=["\']execution["\']', html, re.I)
                        if not m_exec:
                            raise RuntimeError("未能获取 CAS 登录参数 execution，请稍后重试。")
                        execution = m_exec.group(1)
                        sess_cookie = "; ".join(f"{k}={v.value}" for k, v in r1.cookies.items() if k == "SESSION")

                if not loc:
                    async with session.get(CAS_DIRECT_INIT, allow_redirects=False) as r2:
                        init_json = await r2.json(content_type=None)
                        need_captcha = bool(init_json.get("vercode", False))
                        jsess_cookie = r2.cookies.get("JSESSIONID")
                        flav_cookie = r2.cookies.get("LOGIN_FLAVORING")
                        if not jsess_cookie or not flav_cookie:
                            raise RuntimeError("未获取到 CAS 会话密钥 (JSESSIONID / LOGIN_FLAVORING)。")
                        jsess = f"JSESSIONID={jsess_cookie.value}"
                        flavoring = flav_cookie.value

                    code = ""
                    if need_captcha:
                        ts = int(time.time() * 1000)
                        async with session.get(f"{CAS_DIRECT_VERCODE}?timestamp={ts}", headers={"Cookie": jsess}) as r3:
                            img_bytes = await r3.read()
                        code = recognize_captcha(img_bytes).strip()
                        log(f"第 {attempt} 次识别图形验证码: {code}")

                    enc_pwd = aes_ecb_encrypt(password, flavoring)
                    form = {
                        "username": username.strip(),
                        "password": enc_pwd,
                        "execution": execution,
                        "_eventId": "submit",
                        "capcha": code,
                    }
                    cookie_hdr = "; ".join(p for p in (sess_cookie, jsess, f"LOGIN_FLAVORING={flavoring}") if p)
                    async with session.post(
                        CAS_DIRECT_LOGIN,
                        data=form,
                        headers={"Cookie": cookie_hdr},
                        allow_redirects=False,
                    ) as r4:
                        loc = r4.headers.get("Location", "")
                        if r4.status in (401, 200) and "ticket=" not in loc:
                            resp_text = await r4.text()
                            if "密码" in resp_text or "账号" in resp_text or "锁定" in resp_text:
                                if "验证码" not in resp_text:
                                    raise RuntimeError("学号或密码错误（或账号被锁定），请核对后重试。")
                        if "ticket=" not in loc:
                            if attempt == max_attempts:
                                raise RuntimeError("多次识别验证码登录未成功，请确认学号密码或点击「手动粘贴 Cookie」。")
                            log(f"第 {attempt} 次验证码未通过，准备重试...")
                            continue
            except (asyncio.TimeoutError, aiohttp.ClientError) as e:
                if attempt == max_attempts:
                    raise RuntimeError(f"连接统一身份认证超时/异常: {e or type(e).__name__}")
                log(f"第 {attempt} 次连接 CAS 超时（{e or type(e).__name__}），正在重试...")
                continue

            # 用 CAS 票据向 WebVPN 换取已认证会话（限时 12s，避免学校认证后台故障时死等 150s）
            log("CAS 认证通过，正在向 WebVPN 换取会话...")
            try:
                async with session.get(
                    loc,
                    allow_redirects=True,
                    timeout=aiohttp.ClientTimeout(total=12, connect=8),
                ) as r5:
                    r5_url = str(r5.url)
                    r5_html = await r5.text()
                    if "/wengine-vpn/failed" in r5_url:
                        raise RuntimeError("学校 WebVPN 网关连接 CAS 后端失败（wengine-vpn/failed），请稍后再试或使用「手动粘贴 Cookie」。")
                    if 'id="cas-login"' in r5_html and "合肥工业大学WEBVPN系统" in r5_html:
                        raise RuntimeError("学校 WebVPN 换票未激活会话（疑似校方认证网关波动），请稍后再试或使用「手动粘贴 Cookie」。")
            except (asyncio.TimeoutError, aiohttp.ClientError):
                raise RuntimeError("学校 WebVPN 换票响应超时（疑似校方认证网关波动或深夜维护），请稍后再试或使用「手动粘贴 Cookie」。")

            ck = session.cookie_jar.filter_cookies(URL(WEBVPN_ORIGIN)).get(COOKIE_NAME)
            if not ck or not ck.value:
                raise RuntimeError(f"换票后未找到 WebVPN Cookie: {COOKIE_NAME}")

            cookie_header = f"{COOKIE_NAME}={ck.value}"
            # 验证该 Cookie 确实能穿透 WebVPN 到校内 AI 平台（不被 302 踢回 /login）；若上游仅因延迟超时则放行
            try:
                async with session.get(
                    AI_VERIFY_URL,
                    headers={"Cookie": cookie_header},
                    allow_redirects=False,
                    timeout=aiohttp.ClientTimeout(total=15),
                ) as r_check:
                    if 300 <= r_check.status < 400 and "/login" in (r_check.headers.get("Location") or ""):
                        raise RuntimeError("学校 WebVPN 换票未激活会话（CAS 票据未被 WebVPN 接受），请稍后再试或使用「手动粘贴 Cookie」。")
            except (asyncio.TimeoutError, aiohttp.ClientError) as e:
                log(f"换票后健康探活响应较慢（{e or type(e).__name__}），直接保留新 Cookie。")

            return cookie_header

    raise RuntimeError("登录重试次数已耗尽。")


def fetch_webvpn_cookie(
    username: str,
    password: str,
    headed: bool = False,
    max_attempts: int = 5,
    log_cb: Optional[Callable[[str], None]] = None,
) -> str:
    log = log_cb or (lambda msg: print(msg, flush=True))
    if headed:
        import webbrowser

        webbrowser.open(SERVICE_URL)
        raise RuntimeError("已为你打开浏览器登录页面，登录后可从开发者工具复制 wengine_vpn_ticketwebvpn_hfut_edu_cn。")
    return asyncio.run(_fetch_webvpn_cookie_async(username, password, max_attempts, log))
