#!/usr/bin/env python3
"""
合工大校内 AI 平台 · 本地代理桌面端（Windows / 跨平台可用）
功能：
1. 输入学号密码，自动调用本地 Edge 浏览器 + ddddocr 识别验证码登录 WebVPN
2. 本机启动高速流式兼容代理（http://127.0.0.1:8787/v1，可选允许局域网访问）
3. 登录成功后自动在默认浏览器弹出完整使用教程（含一键复制 Base URL 与各客户端配置）
4. 支持 Windows DPAPI 加密保存密码、系统托盘后台常驻、开机自启动、每天自动刷新 Cookie
"""

import argparse
import asyncio
import datetime
import json
import os
import socket
import sys
import threading
import time
import webbrowser
from pathlib import Path
import tkinter as tk
from tkinter import messagebox, scrolledtext, simpledialog, ttk

from auth_helper import (
    COOKIE_NAME,
    SERVICE_URL,
    fetch_webvpn_cookie,
    get_data_dir,
    is_autostart_enabled,
    protect_secret,
    resolve_webvpn_ip,
    set_autostart,
    unprotect_secret,
)
from proxy_core import ProxyServer

APP_TITLE = "合工大校内 AI 代理助手"
DEFAULT_PORT = 8787


def get_resource_path(rel_path: str) -> Path:
    if getattr(sys, "frozen", False) and hasattr(sys, "_MEIPASS"):
        return Path(sys._MEIPASS) / rel_path
    return Path(__file__).resolve().parent / rel_path


def get_lan_ip() -> str:
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.connect(("223.5.5.5", 80))
        ip = s.getsockname()[0]
        s.close()
        return ip
    except Exception:
        return "127.0.0.1"


class HFUTProxyApp:
    def __init__(self, start_minimized: bool = False) -> None:
        self.data_dir = get_data_dir()
        self.config_file = self.data_dir / "config.json"
        self.cookie_file = self.data_dir / ".cookie"
        self.stats_file = self.data_dir / "usage_stats.json"
        self.tutorial_html = get_resource_path("tutorial.html")

        self.config = self._load_config()
        self._cookie_lock = threading.Lock()
        self._refresh_busy = threading.Lock()
        self._loop: asyncio.AbstractEventLoop | None = None
        self._server: ProxyServer | None = None
        self._server_thread: threading.Thread | None = None
        self._tray_icon = None
        self._stop_event = threading.Event()
        self._tutorial_opened_this_session = False
        self._last_auto_attempt_ts = 0.0
        self._session_api_key = ""

        if sys.platform == "win32":
            try:
                import ctypes

                ctypes.windll.shcore.SetProcessDpiAwareness(1)
            except Exception:
                pass

        self.root = tk.Tk()
        self.root.title(APP_TITLE)
        self.root.geometry("640x690")
        self.root.minsize(600, 630)
        self.root.protocol("WM_DELETE_WINDOW", self._on_close_window)
        self._apply_window_icon()
        self._setup_macos_integration()

        self._build_ui()
        self._start_proxy_loop()
        self._start_scheduler()
        self._init_tray()

        if start_minimized:
            self.root.after(100, self._hide_to_tray)

        # 若已有保存的凭据但 Cookie 不存在或过期太久，启动后自动静默刷新一次
        if self.config.get("username") and self.config.get("password_enc"):
            last_ts = float(self.config.get("last_refresh_ts") or 0)
            if not self._read_cookie() or (time.time() - last_ts > 18 * 3600):
                self.root.after(800, lambda: self.trigger_login_async(open_tutorial=False))

    def _load_config(self) -> dict:
        if self.config_file.exists():
            try:
                return json.loads(self.config_file.read_text(encoding="utf-8"))
            except Exception:
                pass
        return {
            "username": "",
            "password_enc": "",
            "port": DEFAULT_PORT,
            "allow_lan": False,
            "auto_refresh": True,
            "last_refresh_ts": 0,
            "last_refresh_date": "",
        }

    def _save_config(self) -> None:
        self.config_file.write_text(json.dumps(self.config, ensure_ascii=False, indent=2), encoding="utf-8")
        if sys.platform != "win32":
            try:
                os.chmod(self.config_file, 0o600)
            except Exception:
                pass

    def _read_cookie(self) -> str:
        with self._cookie_lock:
            if self.cookie_file.exists():
                return self.cookie_file.read_text(encoding="utf-8").strip()
            return ""

    def _write_cookie(self, cookie_val: str) -> None:
        with self._cookie_lock:
            self.cookie_file.write_text(cookie_val, encoding="utf-8")
            if sys.platform != "win32":
                try:
                    os.chmod(self.cookie_file, 0o600)
                except Exception:
                    pass

    def _bind_responsive_entry(self, entry: ttk.Entry, readonly_select: bool = False) -> None:
        """确保跨平台窗口回焦与第一次点击即立刻响应光标和全选快捷键。"""

        def _on_click(_event):
            if self.root.focus_displayof() is None:
                self.root.focus_force()
            entry.focus_set()
            if readonly_select:
                self.root.after(10, lambda: entry.selection_range(0, tk.END))

        def _select_all(_event):
            entry.selection_range(0, tk.END)
            entry.icursor(tk.END)
            return "break"

        entry.bind("<Button-1>", _on_click, add="+")
        entry.bind("<Command-a>", _select_all)
        entry.bind("<Control-a>", _select_all)

    def _build_ui(self) -> None:
        style = ttk.Style()
        try:
            if sys.platform == "win32":
                style.theme_use("vista")
            elif sys.platform == "darwin":
                style.theme_use("aqua")
            elif sys.platform.startswith("linux"):
                style.theme_use("clam")
        except Exception:
            pass

        ui_font = "PingFang SC" if sys.platform == "darwin" else ("Microsoft YaHei UI" if sys.platform == "win32" else "Sans")
        mono_font = "Menlo" if sys.platform == "darwin" else ("Consolas" if sys.platform == "win32" else "Monospace")

        main = ttk.Frame(self.root, padding=18)
        main.pack(fill=tk.BOTH, expand=True)

        header_row = ttk.Frame(main)
        header_row.pack(fill=tk.X, pady=(0, 12))
        png_path = get_resource_path("assets/app.png")
        if png_path.exists():
            try:
                from PIL import Image, ImageTk

                self._header_logo = ImageTk.PhotoImage(Image.open(png_path).convert("RGBA").resize((46, 46), Image.Resampling.LANCZOS))
                ttk.Label(header_row, image=self._header_logo).pack(side=tk.LEFT, padx=(0, 12))
            except Exception:
                pass

        title_col = ttk.Frame(header_row)
        title_col.pack(side=tk.LEFT, fill=tk.X, expand=True)
        ttk.Label(title_col, text="合工大校内 AI 平台 · 本地代理助手", font=(ui_font, 15, "bold")).pack(anchor=tk.W)
        ttk.Label(
            title_col,
            text="无需校园网 · 自动识别验证码 · 本地 OpenAI 兼容网关",
            foreground="#64748b",
            font=(ui_font, 10),
        ).pack(anchor=tk.W, pady=(2, 0))

        # 账号表单
        form = ttk.LabelFrame(main, text="统一身份认证 (CAS) 凭据", padding=12)
        form.pack(fill=tk.X, pady=(0, 10))

        ttk.Label(form, text="学号：").grid(row=0, column=0, sticky=tk.W, pady=4)
        self.var_user = tk.StringVar(value=self.config.get("username", ""))
        self.entry_user = ttk.Entry(form, textvariable=self.var_user, width=32)
        self.entry_user.grid(row=0, column=1, sticky=tk.EW, padx=(8, 0), pady=4)
        self._bind_responsive_entry(self.entry_user)

        ttk.Label(form, text="密码：").grid(row=1, column=0, sticky=tk.W, pady=4)
        saved_pwd = unprotect_secret(self.config.get("password_enc", ""))
        self.var_pass = tk.StringVar(value=saved_pwd)
        self.entry_pass = ttk.Entry(form, textvariable=self.var_pass, show="*", width=32)
        self.entry_pass.grid(row=1, column=1, sticky=tk.EW, padx=(8, 0), pady=4)
        self.entry_pass.bind("<Return>", lambda _e: self.on_login_click())
        self._bind_responsive_entry(self.entry_pass)

        self.var_show_pwd = tk.BooleanVar(value=False)
        ttk.Checkbutton(
            form,
            text="显示密码",
            variable=self.var_show_pwd,
            command=lambda: self.entry_pass.configure(show="" if self.var_show_pwd.get() else "*"),
        ).grid(row=1, column=2, padx=(8, 0))
        form.columnconfigure(1, weight=1)

        # 服务选项
        opts = ttk.LabelFrame(main, text="代理服务与自动化设置", padding=12)
        opts.pack(fill=tk.X, pady=(0, 10))

        port_row = ttk.Frame(opts)
        port_row.pack(fill=tk.X, pady=(0, 6))
        ttk.Label(port_row, text="监听端口：").pack(side=tk.LEFT)
        self.var_port = tk.StringVar(value=str(self.config.get("port", DEFAULT_PORT)))
        ttk.Entry(port_row, textvariable=self.var_port, width=8).pack(side=tk.LEFT, padx=(4, 16))

        self.var_lan = tk.BooleanVar(value=bool(self.config.get("allow_lan", False)))
        ttk.Checkbutton(
            port_row,
            text="允许局域网设备访问 (0.0.0.0)",
            variable=self.var_lan,
            command=self._on_network_option_changed,
        ).pack(side=tk.LEFT)

        chk_row = ttk.Frame(opts)
        chk_row.pack(fill=tk.X)
        self.var_daily = tk.BooleanVar(value=bool(self.config.get("auto_refresh", True)))
        ttk.Checkbutton(
            chk_row,
            text="每天早上 08:00 自动刷新登录态",
            variable=self.var_daily,
            command=self._save_options_only,
        ).pack(side=tk.LEFT, padx=(0, 16))

        self.var_autostart = tk.BooleanVar(value=is_autostart_enabled())
        ttk.Checkbutton(
            chk_row,
            text="开机自动启动并最小化",
            variable=self.var_autostart,
            command=self._on_autostart_toggle,
        ).pack(side=tk.LEFT)

        # 操作按钮区（分两行防止窄窗体挤压隐藏按钮）
        btns_row1 = ttk.Frame(main)
        btns_row1.pack(fill=tk.X, pady=(0, 6))

        self.btn_login = ttk.Button(btns_row1, text="登录并启动代理（自动弹出教程）", command=self.on_login_click)
        self.btn_login.pack(side=tk.LEFT, fill=tk.X, expand=True, padx=(0, 6))

        ttk.Button(btns_row1, text="手动粘贴 Cookie", command=self.on_manual_cookie_click).pack(
            side=tk.LEFT, fill=tk.X, expand=True
        )

        btns_row2 = ttk.Frame(main)
        btns_row2.pack(fill=tk.X, pady=(0, 10))
        ttk.Button(btns_row2, text="一键配置客户端", command=self.open_client_config_dialog).pack(
            side=tk.LEFT, fill=tk.X, expand=True, padx=(0, 6)
        )
        ttk.Button(btns_row2, text="Token 统计", command=self.open_stats).pack(
            side=tk.LEFT, fill=tk.X, expand=True, padx=(0, 6)
        )
        ttk.Button(btns_row2, text="使用教程", command=self.open_tutorial).pack(
            side=tk.LEFT, fill=tk.X, expand=True
        )

        # 当前状态与 Base URL 一键复制
        status_box = ttk.LabelFrame(main, text="当前服务状态与今日 Token 统计", padding=10)
        status_box.pack(fill=tk.X, pady=(0, 10))

        ui_font = "PingFang SC" if sys.platform == "darwin" else ("Microsoft YaHei UI" if sys.platform == "win32" else "Sans")
        mono_font = "Menlo" if sys.platform == "darwin" else ("Consolas" if sys.platform == "win32" else "Monospace")
        self.var_status = tk.StringVar(value="正在启动本地代理服务...")
        ttk.Label(status_box, textvariable=self.var_status, foreground="#0f766e", font=(ui_font, 11, "bold")).pack(
            anchor=tk.W
        )

        self.var_stats = tk.StringVar(value="今日统计：0 次请求 · 输入 0 · 输出 0 · 合计 0 Tokens")
        ttk.Label(status_box, textvariable=self.var_stats, foreground="#2563eb", font=(ui_font, 9)).pack(
            anchor=tk.W, pady=(4, 0)
        )

        url_row = ttk.Frame(status_box)
        url_row.pack(fill=tk.X, pady=(6, 0))
        self.var_url = tk.StringVar(value=self._current_base_url())
        self.entry_url = ttk.Entry(url_row, textvariable=self.var_url, state="readonly")
        self.entry_url.pack(side=tk.LEFT, fill=tk.X, expand=True, padx=(0, 8))
        self._bind_responsive_entry(self.entry_url, readonly_select=True)
        ttk.Button(url_row, text="复制 Base URL", command=self.copy_base_url).pack(side=tk.LEFT)

        # 运行日志（深色极客终端风）
        log_box = ttk.LabelFrame(main, text="运行日志", padding=8)
        log_box.pack(fill=tk.BOTH, expand=True)
        self.log_text = scrolledtext.ScrolledText(
            log_box,
            height=10,
            state=tk.DISABLED,
            font=(mono_font, 10),
            bg="#0f172a",
            fg="#e2e8f0",
            insertbackground="#38bdf8",
            relief=tk.FLAT,
            padx=8,
            pady=8,
        )
        self.log_text.pack(fill=tk.BOTH, expand=True)

    def _current_port(self) -> int:
        try:
            p = int(self.var_port.get().strip())
            if 1024 <= p <= 65535:
                return p
        except Exception:
            pass
        return DEFAULT_PORT

    def _current_base_url(self) -> str:
        port = self._current_port()
        if self.var_lan.get():
            return f"http://{get_lan_ip()}:{port}/v1 (本机亦可用 http://127.0.0.1:{port}/v1)"
        return f"http://127.0.0.1:{port}/v1"

    def log(self, msg: str) -> None:
        ts = datetime.datetime.now().strftime("%H:%M:%S")
        line = f"[{ts}] {msg}\n"

        def _append():
            self.log_text.configure(state=tk.NORMAL)
            self.log_text.insert(tk.END, line)
            self.log_text.see(tk.END)
            self.log_text.configure(state=tk.DISABLED)

        try:
            self.root.after(0, _append)
        except Exception:
            pass

    def _update_status(self, text: str) -> None:
        def _set():
            self.var_status.set(text)
            self.var_url.set(self._current_base_url())

        try:
            self.root.after(0, _set)
        except Exception:
            pass

    def _save_options_only(self) -> None:
        self.config["port"] = self._current_port()
        self.config["allow_lan"] = bool(self.var_lan.get())
        self.config["auto_refresh"] = bool(self.var_daily.get())
        self._save_config()

    def _on_autostart_toggle(self) -> None:
        try:
            set_autostart(bool(self.var_autostart.get()))
            self.log("已" + ("开启" if self.var_autostart.get() else "关闭") + "开机自启动。")
        except Exception as e:
            messagebox.showerror(APP_TITLE, f"设置开机自启失败：{e}")
            self.var_autostart.set(is_autostart_enabled())

    def _on_network_option_changed(self) -> None:
        self._save_options_only()
        self._restart_proxy_server()

    def _start_proxy_loop(self) -> None:
        def _runner():
            self._loop = asyncio.new_event_loop()
            asyncio.set_event_loop(self._loop)
            self._loop.run_until_complete(self._boot_server())
            self._loop.run_forever()

        self._server_thread = threading.Thread(target=_runner, daemon=True)
        self._server_thread.start()

    async def _async_refresh_cookie_cb(self) -> str | None:
        user = self.config.get("username", "").strip()
        pwd = unprotect_secret(self.config.get("password_enc", ""))
        if not user or not pwd:
            return None
        try:
            cookie_val = await asyncio.to_thread(fetch_webvpn_cookie, user, pwd, False, 5, self.log)
            self._write_cookie(cookie_val)
            self.config["last_refresh_ts"] = time.time()
            self.config["last_refresh_date"] = datetime.date.today().isoformat()
            self._save_config()
            self._refresh_status_label()
            return cookie_val
        except Exception as e:
            err_text = str(e).strip() or type(e).__name__
            self.log(f"自动续期 Cookie 失败: {err_text}")
            return None

    def _on_stats_updated(self, summary: dict) -> None:
        s = summary.get("summary") or summary.get("today") or {}
        reqs = int(s.get("requests") or 0)
        pt = int(s.get("prompt_tokens") or 0)
        ct = int(s.get("completion_tokens") or 0)
        tt = int(s.get("total_tokens") or 0)
        cny = float(s.get("saved_cny") or 0.0)

        def _fmt(n: int) -> str:
            if n >= 1_000_000:
                return f"{n / 1_000_000:.2f}M"
            if n >= 1_000:
                return f"{n / 1_000:.1f}K"
            return str(n)

        text = f"今日统计：{reqs} 次请求 · 输入 {_fmt(pt)} · 输出 {_fmt(ct)} · 合计 {_fmt(tt)} Tokens · 约省 ¥{cny:.2f}"
        try:
            self.root.after(0, lambda: self.var_stats.set(text))
        except Exception:
            pass

    async def _boot_server(self) -> None:
        webvpn_ip = await asyncio.to_thread(resolve_webvpn_ip)
        self.log(f"已解析 WebVPN 公网地址: {webvpn_ip}")
        self._server = ProxyServer(
            get_cookie=self._read_cookie,
            refresh_cookie_cb=self._async_refresh_cookie_cb,
            tutorial_html_path=self.tutorial_html,
            log_cb=self.log,
            webvpn_ip=webvpn_ip,
            stats_file=self.stats_file,
            on_stats_updated=self._on_stats_updated,
            data_dir=self.data_dir,
        )
        if self._server.tracker:
            self._on_stats_updated(self._server.tracker.summary("today"))
        host = "0.0.0.0" if self.config.get("allow_lan") else "127.0.0.1"
        port = int(self.config.get("port", DEFAULT_PORT))
        try:
            await self._server.start(host=host, port=port)
            self._refresh_status_label()
        except OSError as e:
            self._update_status(f"端口 {port} 启动失败（可能已有实例在运行）: {e}")
            self.log(f"端口绑定失败: {e}")

    def _restart_proxy_server(self) -> None:
        if not self._loop or not self._server:
            return

        async def _restart():
            if self._server:
                await self._server.stop()
            host = "0.0.0.0" if self.var_lan.get() else "127.0.0.1"
            port = self._current_port()
            try:
                await self._server.start(host=host, port=port)
                self._refresh_status_label()
            except OSError as e:
                self._update_status(f"端口 {port} 绑定失败: {e}")

        asyncio.run_coroutine_threadsafe(_restart(), self._loop)

    def _refresh_status_label(self) -> None:
        has_cookie = bool(self._read_cookie())
        port = self._current_port()
        if has_cookie:
            last_ts = float(self.config.get("last_refresh_ts") or 0)
            t_str = datetime.datetime.fromtimestamp(last_ts).strftime("%m-%d %H:%M") if last_ts else "刚刚"
            self._update_status(f"运行中（已登录，最近刷新 {t_str}）· http://127.0.0.1:{port}/v1")
        else:
            self._update_status(f"代理待命（请先登录获取学校 WebVPN 凭据）· 端口 {port}")

    def on_manual_cookie_click(self) -> None:
        webbrowser.open(SERVICE_URL)
        val = simpledialog.askstring(
            APP_TITLE,
            "已在浏览器打开 WebVPN 登录页。\n请登录后从开发者工具复制 wengine_vpn_ticketwebvpn_hfut_edu_cn 的值粘贴到此处：",
            parent=self.root,
        )
        if not val:
            return
        val = val.strip()
        cookie_val = val if val.startswith(f"{COOKIE_NAME}=") else f"{COOKIE_NAME}={val}"
        self._write_cookie(cookie_val)
        self.config["last_refresh_ts"] = time.time()
        self.config["last_refresh_date"] = datetime.date.today().isoformat()
        self._save_config()
        self.log("已手动写入 WebVPN Cookie，本地代理已就绪。")
        self._refresh_status_label()
        self.open_tutorial()

    def on_login_click(self, headed: bool = False) -> None:
        user = self.var_user.get().strip()
        pwd = self.var_pass.get()
        if not user or not pwd:
            messagebox.showwarning(APP_TITLE, "请输入学号和密码。")
            return

        self.config["username"] = user
        self.config["password_enc"] = protect_secret(pwd)
        self.config["port"] = self._current_port()
        self.config["allow_lan"] = bool(self.var_lan.get())
        self.config["auto_refresh"] = bool(self.var_daily.get())
        self._save_config()

        self.trigger_login_async(headed=headed, open_tutorial=True)

    def trigger_login_async(self, headed: bool = False, open_tutorial: bool = True) -> None:
        if not self._refresh_busy.acquire(blocking=False):
            self.log("正在登录刷新中，请稍候...")
            return

        self._last_auto_attempt_ts = time.time()

        user = self.config.get("username", "").strip()
        pwd = unprotect_secret(self.config.get("password_enc", ""))
        self.root.after(0, lambda: self.btn_login.configure(state=tk.DISABLED))

        def _worker():
            try:
                cookie_val = fetch_webvpn_cookie(user, pwd, headed=headed, max_attempts=5, log_cb=self.log)
                self._write_cookie(cookie_val)
                self.config["last_refresh_ts"] = time.time()
                self.config["last_refresh_date"] = datetime.date.today().isoformat()
                self._save_config()
                self.log("登录成功！Cookie 已保存，本地代理已就绪。")
                self._refresh_status_label()

                if open_tutorial or not self._tutorial_opened_this_session:
                    self._tutorial_opened_this_session = True
                    self.root.after(200, self.open_tutorial)
            except Exception as e:
                self.log(f"登录失败: {e}")
                if open_tutorial:
                    self.root.after(0, lambda err=str(e): messagebox.showerror(APP_TITLE, f"登录失败：\n{err}"))
            finally:
                self._refresh_busy.release()
                self.root.after(0, lambda: self.btn_login.configure(state=tk.NORMAL))

        threading.Thread(target=_worker, daemon=True).start()

    def open_tutorial(self) -> None:
        port = self._current_port()
        url = f"http://127.0.0.1:{port}/tutorial"
        try:
            webbrowser.open(url)
            self.log(f"已在浏览器打开控制台与使用教程: {url}")
        except Exception:
            if self.tutorial_html.exists():
                webbrowser.open(self.tutorial_html.as_uri())

    def open_stats(self) -> None:
        port = self._current_port()
        url = f"http://127.0.0.1:{port}/stats#stats"
        try:
            webbrowser.open(url)
            self.log(f"已在浏览器打开 Token 统计看板: {url}")
        except Exception:
            self.open_tutorial()

    def open_client_config_dialog(self) -> None:
        from client_configurator import open_client_config_dialog

        port = self._current_port()
        options = [
            ("本机代理直连 · 推荐（稳定不断连，Node 客户端不超时）", f"http://127.0.0.1:{port}/v1"),
        ]

        def _remember(k: str) -> None:
            self._session_api_key = k

        open_client_config_dialog(
            self.root,
            backup_dir=self.data_dir / "client_backups",
            endpoint_options=options,
            initial_api_key=self._session_api_key,
            on_api_key_used=_remember,
            log_cb=self.log,
            responsive_entry_binder=self._bind_responsive_entry,
        )

    def copy_base_url(self) -> None:
        port = self._current_port()
        url = f"http://127.0.0.1:{port}/v1"
        self.root.clipboard_clear()
        self.root.clipboard_append(url)
        self.log(f"已复制 Base URL: {url}")

    def _start_scheduler(self) -> None:
        def _loop():
            while not self._stop_event.wait(60):
                if not self.config.get("auto_refresh", True):
                    continue
                if not self.config.get("username") or not self.config.get("password_enc"):
                    continue
                now_ts = time.time()
                # 失败或刚登录后 15 分钟内不重复触发后台自动重试
                if (now_ts - self._last_auto_attempt_ts) < 900:
                    continue
                now = datetime.datetime.now()
                today = now.date().isoformat()
                last_date = self.config.get("last_refresh_date", "")
                last_ts = float(self.config.get("last_refresh_ts") or 0)
                if last_ts <= 0:
                    continue
                due_daily = now.hour == 8 and last_date != today
                due_stale = (now_ts - last_ts) >= 22 * 3600
                if due_daily or due_stale:
                    self._last_auto_attempt_ts = now_ts
                    self.log("触发定时自动刷新学校 WebVPN 登录态...")
                    self.trigger_login_async(headed=False, open_tutorial=False)

        threading.Thread(target=_loop, daemon=True).start()

    def _setup_macos_integration(self) -> None:
        if sys.platform != "darwin":
            return
        try:
            self.root.createcommand("::tk::mac::ReopenApplication", self._show_from_tray)
            self.root.createcommand("::tk::mac::Quit", self.quit_app)
        except Exception:
            pass
        menubar = tk.Menu(self.root)
        action_menu = tk.Menu(menubar, tearoff=0)
        action_menu.add_command(label="打开使用教程", command=self.open_tutorial)
        action_menu.add_command(label="复制 Base URL", command=self.copy_base_url)
        action_menu.add_command(label="立即刷新登录态", command=lambda: self.trigger_login_async(open_tutorial=False))
        action_menu.add_separator()
        action_menu.add_command(label="退出代理", command=self.quit_app)
        menubar.add_cascade(label="操作", menu=action_menu)
        self.root.configure(menu=menubar)

    def _apply_window_icon(self) -> None:
        ico_path = get_resource_path("assets/app.ico")
        png_path = get_resource_path("assets/app.png")
        if sys.platform == "win32" and ico_path.exists():
            try:
                self.root.iconbitmap(str(ico_path))
            except Exception:
                pass
        if png_path.exists():
            try:
                from PIL import Image, ImageTk

                self._tk_icon = ImageTk.PhotoImage(Image.open(png_path))
                self.root.iconphoto(True, self._tk_icon)
            except Exception:
                pass

    def _init_tray(self) -> None:
        if sys.platform != "win32":
            return
        try:
            import pystray
            from PIL import Image, ImageDraw

            png_path = get_resource_path("assets/app.png")
            if png_path.exists():
                img = Image.open(png_path).convert("RGBA").resize((64, 64), Image.Resampling.LANCZOS)
            else:
                img = Image.new("RGBA", (64, 64), (37, 99, 235, 255))
                draw = ImageDraw.Draw(img)
                draw.rounded_rectangle([10, 10, 54, 54], radius=12, fill=(255, 255, 255, 255))
                draw.text((19, 22), "AI", fill=(37, 99, 235, 255))

            menu = pystray.Menu(
                pystray.MenuItem("显示主界面", lambda: self.root.after(0, self._show_from_tray), default=True),
                pystray.MenuItem("打开使用教程", lambda: self.root.after(0, self.open_tutorial)),
                pystray.MenuItem("复制 Base URL", lambda: self.root.after(0, self.copy_base_url)),
                pystray.MenuItem("立即刷新登录态", lambda: self.trigger_login_async(open_tutorial=False)),
                pystray.Menu.SEPARATOR,
                pystray.MenuItem("退出代理", lambda: self.root.after(0, self.quit_app)),
            )
            self._tray_icon = pystray.Icon("HFUT-AI-Proxy", img, APP_TITLE, menu)
            threading.Thread(target=self._tray_icon.run, daemon=True).start()
        except Exception as e:
            self.log(f"系统托盘初始化跳过: {e}")

    def _hide_to_tray(self) -> None:
        if self._tray_icon is not None or sys.platform == "darwin":
            self.root.withdraw()
        else:
            self.root.iconify()

    def _show_from_tray(self) -> None:
        self.root.deiconify()
        self.root.lift()
        self.root.focus_force()

    def _on_close_window(self) -> None:
        if self._tray_icon is not None or sys.platform == "darwin":
            self._hide_to_tray()
        else:
            self.quit_app()

    def quit_app(self) -> None:
        self._stop_event.set()
        if self._tray_icon is not None:
            try:
                self._tray_icon.stop()
            except Exception:
                pass
        if self._loop and self._server:
            try:
                fut = asyncio.run_coroutine_threadsafe(self._server.stop(), self._loop)
                fut.result(timeout=2)
                self._loop.call_soon_threadsafe(self._loop.stop)
            except Exception:
                pass
        self.root.destroy()

    def run(self) -> None:
        self.root.mainloop()


def main() -> None:
    parser = argparse.ArgumentParser(description=APP_TITLE)
    parser.add_argument("--minimized", action="store_true", help="启动时最小化到托盘")
    parser.add_argument("--smoke-test", action="store_true", help="打包后自检核心依赖是否完整")
    args = parser.parse_args()

    if args.smoke_test:
        import traceback

        try:
            import tkinter  # noqa: F401
            import yaml  # noqa: F401
            import certifi
            from PIL import ImageTk  # noqa: F401
            import auth_helper
            import client_configurator

            assert len(client_configurator.ALL_CLIENT_IDS) == 7

            if sys.platform == "win32":
                import pystray  # noqa: F401

            assert Path(certifi.where()).exists(), "certifi CA bundle missing"
            enc = auth_helper.aes_ecb_encrypt("hello", "0123456789abcdef")
            assert len(enc) > 0
            auth_helper._get_ocr()
            assert get_resource_path("tutorial.html").exists(), "tutorial.html missing"
            assert get_resource_path("assets/app.ico").exists(), "app.ico missing"
            assert get_resource_path("assets/app.png").exists(), "app.png missing"
            assert get_resource_path("assets/common_old.onnx").exists(), "common_old.onnx missing"
            assert get_resource_path("assets/old_charset.json").exists(), "old_charset.json missing"
            (Path.cwd() / "smoke_ok.txt").write_text("OK", encoding="utf-8")
        except Exception:
            (Path.cwd() / "smoke_err.txt").write_text(traceback.format_exc(), encoding="utf-8")
            raise SystemExit(1)
        return

    app = HFUTProxyApp(start_minimized=args.minimized)
    app.run()


if __name__ == "__main__":
    main()
