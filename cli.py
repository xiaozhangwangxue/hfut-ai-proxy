#!/usr/bin/env python3
"""
跨平台命令行入口（适用于 macOS / Linux / Windows 无 GUI 服务器或 AI Agent 自动化部署）：
不依赖 tkinter / pystray，直接复用 auth_helper 与 proxy_core。

用法：
  python cli.py login                # 交互或读取环境变量 HFUT_USERNAME / HFUT_PASSWORD 登录并保存 Cookie
  python cli.py refresh              # 使用已保存的凭据刷新 Cookie
  python cli.py serve                # 启动本地代理服务（默认 127.0.0.1:8787，支持 --host / --port / --auto-refresh）
  python cli.py status               # 查看当前数据目录、凭据及 Cookie 状态
"""

import argparse
import asyncio
import datetime
import getpass
import json
import os
import sys
import time
from pathlib import Path

from auth_helper import (
    fetch_webvpn_cookie,
    get_data_dir,
    protect_secret,
    resolve_webvpn_ip,
    unprotect_secret,
)
from proxy_core import ProxyServer

DEFAULT_PORT = 8787


class CliStore:
    def __init__(self) -> None:
        self.data_dir = get_data_dir()
        self.config_file = self.data_dir / "config.json"
        self.cookie_file = self.data_dir / ".cookie"

    def load_config(self) -> dict:
        if self.config_file.exists():
            try:
                return json.loads(self.config_file.read_text(encoding="utf-8"))
            except Exception:
                pass
        return {"username": "", "password_enc": "", "port": DEFAULT_PORT, "last_refresh_ts": 0}

    def save_config(self, cfg: dict) -> None:
        self.config_file.write_text(json.dumps(cfg, ensure_ascii=False, indent=2), encoding="utf-8")
        if sys.platform != "win32":
            os.chmod(self.config_file, 0o600)

    def read_cookie(self) -> str:
        if self.cookie_file.exists():
            return self.cookie_file.read_text(encoding="utf-8").strip()
        return ""

    def write_cookie(self, cookie: str) -> None:
        self.cookie_file.write_text(cookie, encoding="utf-8")
        if sys.platform != "win32":
            os.chmod(self.cookie_file, 0o600)


def cmd_login(args: argparse.Namespace, store: CliStore) -> int:
    cfg = store.load_config()
    username = (args.username or os.environ.get("HFUT_USERNAME") or cfg.get("username") or "").strip()
    password = args.password or os.environ.get("HFUT_PASSWORD") or ""

    if not username:
        username = input("请输入合工大学号: ").strip()
    if not password:
        saved = unprotect_secret(cfg.get("password_enc", ""))
        password = saved if (saved and not args.prompt) else getpass.getpass("请输入 CAS 密码: ")

    if not username or not password:
        print("学号和密码不能为空。", file=sys.stderr)
        return 1

    cookie = fetch_webvpn_cookie(username, password, headed=args.headed, max_attempts=5)
    store.write_cookie(cookie)
    cfg["username"] = username
    cfg["password_enc"] = protect_secret(password)
    cfg["last_refresh_ts"] = time.time()
    cfg["last_refresh_date"] = datetime.date.today().isoformat()
    store.save_config(cfg)
    print(f"登录成功，Cookie 已保存至: {store.cookie_file}")
    return 0


def cmd_refresh(args: argparse.Namespace, store: CliStore) -> int:
    cfg = store.load_config()
    username = (os.environ.get("HFUT_USERNAME") or cfg.get("username") or "").strip()
    password = os.environ.get("HFUT_PASSWORD") or unprotect_secret(cfg.get("password_enc", ""))
    if not username or not password:
        print("未找到已保存凭据，请先执行 `python cli.py login` 或设置 HFUT_USERNAME / HFUT_PASSWORD。", file=sys.stderr)
        return 1

    cookie = fetch_webvpn_cookie(username, password, headed=args.headed, max_attempts=5)
    store.write_cookie(cookie)
    cfg["last_refresh_ts"] = time.time()
    cfg["last_refresh_date"] = datetime.date.today().isoformat()
    store.save_config(cfg)
    print("Cookie 刷新成功。")
    return 0


async def _serve_async(host: str, port: int, auto_refresh: bool, store: CliStore) -> None:
    webvpn_ip = await asyncio.to_thread(resolve_webvpn_ip)
    tutorial_path = Path(__file__).resolve().parent / "tutorial.html"

    async def refresh_cb() -> str | None:
        cfg = store.load_config()
        u = (os.environ.get("HFUT_USERNAME") or cfg.get("username") or "").strip()
        p = os.environ.get("HFUT_PASSWORD") or unprotect_secret(cfg.get("password_enc", ""))
        if not u or not p:
            return None
        cookie = await asyncio.to_thread(fetch_webvpn_cookie, u, p, False, 5)
        store.write_cookie(cookie)
        cfg["last_refresh_ts"] = time.time()
        cfg["last_refresh_date"] = datetime.date.today().isoformat()
        store.save_config(cfg)
        return cookie

    server = ProxyServer(
        get_cookie=store.read_cookie,
        refresh_cookie_cb=refresh_cb,
        tutorial_html_path=tutorial_path,
        webvpn_ip=webvpn_ip,
        stats_file=store.data_dir / "usage_stats.json",
        data_dir=store.data_dir,
    )
    await server.start(host=host, port=port)

    async def _daily_loop() -> None:
        while True:
            await asyncio.sleep(60)
            if not auto_refresh:
                continue
            cfg = store.load_config()
            now = datetime.datetime.now()
            today = now.date().isoformat()
            last_ts = float(cfg.get("last_refresh_ts") or 0)
            if (now.hour == 8 and cfg.get("last_refresh_date") != today) or (time.time() - last_ts >= 22 * 3600):
                try:
                    await refresh_cb()
                    print("[scheduler] 每日定时刷新 Cookie 成功。", flush=True)
                except Exception as e:
                    print(f"[scheduler] 定时刷新失败: {e}", flush=True)

    sched = asyncio.create_task(_daily_loop())
    try:
        while True:
            await asyncio.sleep(3600)
    finally:
        sched.cancel()
        await server.stop()


def cmd_serve(args: argparse.Namespace, store: CliStore) -> int:
    try:
        asyncio.run(_serve_async(args.host, args.port, not args.no_auto_refresh, store))
    except KeyboardInterrupt:
        print("\n代理服务已停止。")
    return 0


def cmd_status(_args: argparse.Namespace, store: CliStore) -> int:
    cfg = store.load_config()
    has_cookie = bool(store.read_cookie())
    has_creds = bool(cfg.get("username") and cfg.get("password_enc"))
    last_ts = float(cfg.get("last_refresh_ts") or 0)
    last_str = datetime.datetime.fromtimestamp(last_ts).isoformat(timespec="seconds") if last_ts else "never"
    print(
        json.dumps(
            {
                "data_dir": str(store.data_dir),
                "has_credentials": has_creds,
                "has_cookie": has_cookie,
                "last_refresh": last_str,
            },
            ensure_ascii=False,
            indent=2,
        )
    )
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description="HFUT AI Proxy CLI (跨平台无头版)")
    sub = parser.add_subparsers(dest="command", required=True)

    p_login = sub.add_parser("login", help="登录合工大 WebVPN 并保存 Cookie")
    p_login.add_argument("--username", help="合工大学号（也可设环境变量 HFUT_USERNAME）")
    p_login.add_argument("--password", help="CAS 密码（也可设环境变量 HFUT_PASSWORD）")
    p_login.add_argument("--headed", action="store_true", help="弹出浏览器手动完成登录")
    p_login.add_argument("--prompt", action="store_true", help="强制交互输入密码")

    p_ref = sub.add_parser("refresh", help="使用已保存凭据刷新 Cookie")
    p_ref.add_argument("--headed", action="store_true", help="弹出浏览器窗口")

    p_srv = sub.add_parser("serve", help="启动本地流式代理服务")
    p_srv.add_argument("--host", default="127.0.0.1", help="监听地址（默认 127.0.0.1，局域网可用 0.0.0.0）")
    p_srv.add_argument("--port", type=int, default=DEFAULT_PORT, help="监听端口（默认 8787）")
    p_srv.add_argument("--no-auto-refresh", action="store_true", help="关闭定时自动刷新")

    sub.add_parser("status", help="查看本地凭据与 Cookie 状态")

    p_cfg = sub.add_parser("configure-clients", help="一键配置 7 款 AI 客户端（修改前自动备份）")
    p_cfg.add_argument("--api-key", required=True, help="校园 AI 平台 API Key (sk-...)")
    p_cfg.add_argument("--base-url", default="", help="接入地址（默认 http://127.0.0.1:8787/v1）")
    p_cfg.add_argument("--model", default="DeepSeek-V4.1-Flash", help="默认模型名")
    p_cfg.add_argument("--clients", nargs="*", default=None, help="指定客户端 ID 列表，留空则配置全部 7 款")
    p_cfg.add_argument("--launch", action="store_true", help="同时尝试唤起 Cherry Studio 深链")

    p_rst = sub.add_parser("restore-clients", help="一键恢复被修改的 AI 客户端原始配置")
    p_rst.add_argument("--clients", nargs="*", default=None, help="指定要恢复的客户端 ID 列表，留空则恢复所有已备份项")

    args = parser.parse_args()
    store = CliStore()

    if args.command == "login":
        return cmd_login(args, store)
    if args.command == "refresh":
        return cmd_refresh(args, store)
    if args.command == "serve":
        return cmd_serve(args, store)
    if args.command == "status":
        return cmd_status(args, store)
    if args.command == "configure-clients":
        from client_configurator import ClientConfigurator

        cfg = store.load_config()
        port = int(cfg.get("port", DEFAULT_PORT))
        base = args.base_url.strip() or f"http://127.0.0.1:{port}/v1"
        res = ClientConfigurator(store.data_dir / "client_backups").configure_clients(
            api_key=args.api_key,
            base_url=base,
            client_ids=args.clients,
            default_model=args.model,
            launch_external=args.launch,
        )
        print(json.dumps(res, ensure_ascii=False, indent=2))
        return 0 if res.get("ok") else 1
    if args.command == "restore-clients":
        from client_configurator import ClientConfigurator

        res = ClientConfigurator(store.data_dir / "client_backups").restore_clients(client_ids=args.clients)
        print(json.dumps(res, ensure_ascii=False, indent=2))
        return 0
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
