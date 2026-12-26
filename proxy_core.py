"""
本地直连异步流式代理内核：
- 绕过本机 FakeIP 劫持，直连合工大 WebVPN 真实公网 IP
- 将 /v1/chat/completions 的 stream=true 请求转为非流式拉取 + 心跳保活 + 标准 SSE 转换
- 当检测到 WebVPN 返回 302 登录重定向时，单飞并发保护自动刷新 Cookie 并重试
- 内置 Token 用量统计（UsageTracker）与 /api/stats、/api/stats/reset 接口
"""

import asyncio
import ipaddress
import json
import socket
import ssl
import time
from pathlib import Path
from typing import Awaitable, Callable, Optional

import certifi
from aiohttp import ClientError, ClientSession, ClientTimeout, DummyCookieJar, TCPConnector, web
from aiohttp.abc import AbstractResolver

from client_configurator import ClientConfigurator
from usage_stats import UsageTracker, extract_usage_from_response, extract_usage_from_sse_bytes

WEBVPN_ORIGIN = "https://webvpn.hfut.edu.cn"
WEBVPN_HOST = "webvpn.hfut.edu.cn"
WEBVPN_DEFAULT_IP = "120.209.180.217"
WEBVPN_BASE_PATH = "/http/77726476706e69737468656265737421a1a013d2746126022a5bc7fec802"

HOP_BY_HOP = {
    "host",
    "content-length",
    "connection",
    "keep-alive",
    "proxy-authenticate",
    "proxy-authorization",
    "te",
    "trailers",
    "transfer-encoding",
    "upgrade",
    "accept-encoding",
    "content-encoding",
    "cookie",
}


class DirectWebVPNResolver(AbstractResolver):
    def __init__(self, target_ip: str = WEBVPN_DEFAULT_IP) -> None:
        self.target_ip = target_ip

    async def resolve(self, host: str, port: int = 0, family: int = socket.AF_INET):
        if host == WEBVPN_HOST and self.target_ip:
            return [
                {
                    "hostname": host,
                    "host": self.target_ip,
                    "port": port,
                    "family": socket.AF_INET,
                    "proto": 0,
                    "flags": socket.AI_NUMERICHOST,
                }
            ]
        loop = asyncio.get_running_loop()
        infos = await loop.getaddrinfo(host, port, family=family, type=socket.SOCK_STREAM)
        return [
            {
                "hostname": host,
                "host": info[4][0],
                "port": info[4][1],
                "family": info[0],
                "proto": info[2],
                "flags": socket.AI_NUMERICHOST,
            }
            for info in infos
        ]

    async def close(self) -> None:
        pass


def build_sse_events(data: dict, include_usage: bool = True) -> list[bytes]:
    """将完整 chat.completion JSON 转换为标准 OpenAI chat.completion.chunk SSE 事件列表。"""
    events: list[bytes] = []
    chunk_id = data.get("id") or f"chatcmpl-{int(time.time())}"
    created = data.get("created") or int(time.time())
    model = data.get("model") or ""
    sys_fp = data.get("system_fingerprint")

    def emit(obj: dict) -> None:
        if sys_fp is not None and "system_fingerprint" not in obj:
            obj["system_fingerprint"] = sys_fp
        events.append(f"data: {json.dumps(obj, ensure_ascii=False)}\n\n".encode("utf-8"))

    for ch in data.get("choices") or []:
        idx = ch.get("index", 0)
        msg = ch.get("message") or {}
        role = msg.get("role") or "assistant"
        finish_reason = ch.get("finish_reason") or "stop"

        emit(
            {
                "id": chunk_id,
                "object": "chat.completion.chunk",
                "created": created,
                "model": model,
                "choices": [{"index": idx, "delta": {"role": role, "content": ""}, "finish_reason": None}],
            }
        )

        reasoning = msg.get("reasoning_content")
        if reasoning is None:
            reasoning = msg.get("reasoning")
        if reasoning:
            for i in range(0, len(reasoning), 128):
                emit(
                    {
                        "id": chunk_id,
                        "object": "chat.completion.chunk",
                        "created": created,
                        "model": model,
                        "choices": [
                            {
                                "index": idx,
                                "delta": {"reasoning_content": reasoning[i : i + 128]},
                                "finish_reason": None,
                            }
                        ],
                    }
                )

        content = msg.get("content")
        if content:
            for i in range(0, len(content), 128):
                emit(
                    {
                        "id": chunk_id,
                        "object": "chat.completion.chunk",
                        "created": created,
                        "model": model,
                        "choices": [{"index": idx, "delta": {"content": content[i : i + 128]}, "finish_reason": None}],
                    }
                )

        for tc_idx, tc in enumerate(msg.get("tool_calls") or []):
            fn = tc.get("function") or {}
            emit(
                {
                    "id": chunk_id,
                    "object": "chat.completion.chunk",
                    "created": created,
                    "model": model,
                    "choices": [
                        {
                            "index": idx,
                            "delta": {
                                "tool_calls": [
                                    {
                                        "index": tc_idx,
                                        "id": tc.get("id"),
                                        "type": tc.get("type", "function"),
                                        "function": {"name": fn.get("name", ""), "arguments": ""},
                                    }
                                ]
                            },
                            "finish_reason": None,
                        }
                    ],
                }
            )
            args = fn.get("arguments") or ""
            if args:
                for i in range(0, len(args), 256):
                    emit(
                        {
                            "id": chunk_id,
                            "object": "chat.completion.chunk",
                            "created": created,
                            "model": model,
                            "choices": [
                                {
                                    "index": idx,
                                    "delta": {
                                        "tool_calls": [
                                            {"index": tc_idx, "function": {"arguments": args[i : i + 256]}}
                                        ]
                                    },
                                    "finish_reason": None,
                                }
                            ],
                        }
                    )

        emit(
            {
                "id": chunk_id,
                "object": "chat.completion.chunk",
                "created": created,
                "model": model,
                "choices": [{"index": idx, "delta": {}, "finish_reason": finish_reason}],
            }
        )

    usage = data.get("usage")
    if include_usage and usage:
        emit(
            {
                "id": chunk_id,
                "object": "chat.completion.chunk",
                "created": created,
                "model": model,
                "choices": [],
                "usage": usage,
            }
        )

    events.append(b"data: [DONE]\n\n")
    return events


class ProxyServer:
    def __init__(
        self,
        get_cookie: Callable[[], str],
        refresh_cookie_cb: Optional[Callable[[], Awaitable[Optional[str]]]] = None,
        tutorial_html_path: Optional[Path] = None,
        log_cb: Optional[Callable[[str], None]] = None,
        webvpn_ip: str = WEBVPN_DEFAULT_IP,
        stats_file: Optional[Path] = None,
        on_stats_updated: Optional[Callable[[dict], None]] = None,
        data_dir: Optional[Path] = None,
    ) -> None:
        self.get_cookie = get_cookie
        self.refresh_cookie_cb = refresh_cookie_cb
        self.tutorial_html_path = tutorial_html_path
        self.log_cb = log_cb or (lambda msg: print(msg, flush=True))
        self.webvpn_ip = webvpn_ip
        self.on_stats_updated = on_stats_updated
        self.tracker = UsageTracker(stats_file) if stats_file else None
        self.data_dir = (
            Path(data_dir)
            if data_dir
            else (Path(stats_file).parent if stats_file else (Path.home() / ".config" / "HFUT-AI-Proxy"))
        )
        self.port = 8787
        self._refresh_lock = asyncio.Lock()
        self._inference_sem = asyncio.Semaphore(2)
        self._last_refresh_fail_ts = 0.0
        self._runner: Optional[web.AppRunner] = None
        self._site: Optional[web.TCPSite] = None
        self._session: Optional[ClientSession] = None

    def _log(self, msg: str) -> None:
        try:
            self.log_cb(msg)
        except Exception:
            pass

    def _record_usage_json(self, raw: bytes, fallback_model: str, elapsed_ms: int, status: int, endpoint: str) -> None:
        if not self.tracker or status != 200:
            return
        try:
            data = json.loads(raw.decode("utf-8"))
        except Exception:
            return
        if not isinstance(data, dict):
            return
        parsed = extract_usage_from_response(data)
        if not parsed:
            return
        self.tracker.record(
            model=parsed["model"] if parsed["model"] != "unknown" else fallback_model,
            prompt_tokens=parsed["prompt_tokens"],
            completion_tokens=parsed["completion_tokens"],
            reasoning_tokens=parsed["reasoning_tokens"],
            total_tokens=parsed["total_tokens"],
            elapsed_ms=elapsed_ms,
            status=status,
            tokens_per_second=parsed.get("tokens_per_second"),
            ttft_ms=parsed.get("ttft_ms"),
            endpoint=endpoint,
        )
        if self.on_stats_updated:
            try:
                self.on_stats_updated(self.tracker.summary("today"))
            except Exception:
                pass

    def _record_usage_sse(self, tail_bytes: bytes, fallback_model: str, elapsed_ms: int, status: int, endpoint: str) -> None:
        if not self.tracker or status != 200:
            return
        parsed = extract_usage_from_sse_bytes(tail_bytes)
        if not parsed:
            return
        self.tracker.record(
            model=parsed["model"] if parsed["model"] != "unknown" else fallback_model,
            prompt_tokens=parsed["prompt_tokens"],
            completion_tokens=parsed["completion_tokens"],
            reasoning_tokens=parsed["reasoning_tokens"],
            total_tokens=parsed["total_tokens"],
            elapsed_ms=elapsed_ms,
            status=status,
            tokens_per_second=parsed.get("tokens_per_second"),
            ttft_ms=parsed.get("ttft_ms"),
            endpoint=endpoint,
        )
        if self.on_stats_updated:
            try:
                self.on_stats_updated(self.tracker.summary("today"))
            except Exception:
                pass

    async def _try_refresh_cookie(self, stale_cookie: str = "") -> Optional[str]:
        if not self.refresh_cookie_cb:
            return None
        async with self._refresh_lock:
            # 1) 若并发请求在排队期间已经成功更新了 Cookie，直接复用不再重复踢号重登
            latest = self.get_cookie()
            if latest and stale_cookie and latest != stale_cookie:
                return latest
            # 2) 若 20 秒内刚失败过一次，不再短时间内重复轰炸学校 CAS
            if (time.monotonic() - self._last_refresh_fail_ts) < 20.0:
                return None

            self._log("检测到 WebVPN 登录态失效，正在自动刷新 Cookie...")
            new_ck = await self.refresh_cookie_cb()
            if not new_ck:
                self._last_refresh_fail_ts = time.monotonic()
            else:
                self._last_refresh_fail_ts = 0.0
            return new_ck

    async def _fetch_non_streaming(
        self, target_url: str, headers: dict, payload_bytes: bytes
    ) -> tuple[int, dict, bytes]:
        assert self._session is not None
        last_err = None
        req_headers = dict(headers)
        async with self._inference_sem:
            for attempt in range(4):
                try:
                    async with self._session.post(
                        target_url, headers=req_headers, data=payload_bytes, allow_redirects=False
                    ) as upstream:
                        raw = await upstream.read()
                        if (
                            300 <= upstream.status < 400
                            and "/login" in (upstream.headers.get("Location") or "")
                        ):
                            if attempt == 0:
                                new_cookie = await self._try_refresh_cookie(req_headers.get("Cookie", ""))
                                if new_cookie:
                                    req_headers["Cookie"] = new_cookie
                                    continue
                            err_json = json.dumps(
                                {
                                    "error": {
                                        "message": "WebVPN 会话已失效且自动续期未完成，请稍后重试或点击「手动粘贴 Cookie」。",
                                        "type": "webvpn_auth_error",
                                        "code": 401,
                                    }
                                },
                                ensure_ascii=False,
                            ).encode("utf-8")
                            return 401, {"Content-Type": "application/json"}, err_json

                        if upstream.status == 429 and attempt < 3:
                            retry_after = float(upstream.headers.get("Retry-After") or "1")
                            delay = min(5.0, max(0.5, retry_after)) + (0.25 * attempt)
                            self._log(f"学校 AIO 网关限流 (429)，{delay:.1f}s 后自动重试...")
                            await asyncio.sleep(delay)
                            continue

                        resp_headers = {
                            k: v
                            for k, v in upstream.headers.items()
                            if k.lower() not in HOP_BY_HOP and k.lower() != "set-cookie"
                        }
                        return upstream.status, resp_headers, raw
                except (ClientError, asyncio.TimeoutError) as e:
                    last_err = e
                    if attempt < 2:
                        await asyncio.sleep(0.3)
                        continue
                    raise
        raise last_err

    async def _handle_chat_stream_bridge(
        self, request: web.Request, target_url: str, headers: dict, req_json: dict
    ) -> web.StreamResponse:
        include_usage = bool((req_json.get("stream_options") or {}).get("include_usage", True))
        req_model = str(req_json.get("model") or "unknown")
        upstream_json = dict(req_json)
        upstream_json["stream"] = False
        upstream_json.pop("stream_options", None)
        upstream_body = json.dumps(upstream_json, ensure_ascii=False).encode("utf-8")

        resp = web.StreamResponse(
            status=200,
            headers={
                "Content-Type": "text/event-stream; charset=utf-8",
                "Cache-Control": "no-cache, no-transform",
                "Access-Control-Allow-Origin": "*",
                "X-Accel-Buffering": "no",
            },
        )
        await resp.prepare(request)

        t0 = time.monotonic()
        task = asyncio.create_task(self._fetch_non_streaming(target_url, headers, upstream_body))

        try:
            while not task.done():
                done, _ = await asyncio.wait({task}, timeout=2.0)
                if not done:
                    await resp.write(b": keepalive\n\n")

            status, _, raw = await task
            elapsed_ms = int((time.monotonic() - t0) * 1000)
            self._log(f"POST /v1/chat/completions -> {status} ({len(raw)} bytes, {elapsed_ms / 1000:.2f}s)")

            if status != 200:
                err_msg = raw.decode("utf-8", errors="replace")
                err_payload = {
                    "error": {
                        "message": f"Upstream HTTP {status}: {err_msg}",
                        "type": "upstream_error",
                        "code": status,
                    }
                }
                await resp.write(f"data: {json.dumps(err_payload, ensure_ascii=False)}\n\n".encode("utf-8"))
                await resp.write(b"data: [DONE]\n\n")
                await resp.write_eof()
                return resp

            self._record_usage_json(raw, req_model, elapsed_ms, status, "/v1/chat/completions")
            data = json.loads(raw.decode("utf-8"))
            for ev in build_sse_events(data, include_usage=include_usage):
                await resp.write(ev)
            await resp.write_eof()
            return resp
        except (ConnectionResetError, BrokenPipeError, asyncio.CancelledError):
            task.cancel()
            return web.Response(status=499)
        except Exception as e:
            self._log(f"流式桥接异常: {e or type(e).__name__}")
            try:
                err_payload = {"error": {"message": str(e or type(e).__name__), "type": "proxy_error"}}
                await resp.write(f"data: {json.dumps(err_payload, ensure_ascii=False)}\n\n".encode("utf-8"))
                await resp.write(b"data: [DONE]\n\n")
                await resp.write_eof()
            except Exception:
                pass
            return resp

    async def handle_request(self, request: web.Request) -> web.StreamResponse:
        if request.method == "OPTIONS":
            return web.Response(
                status=204,
                headers={
                    "Access-Control-Allow-Origin": "*",
                    "Access-Control-Allow-Methods": "GET, POST, PUT, DELETE, OPTIONS",
                    "Access-Control-Allow-Headers": "*",
                    "Access-Control-Max-Age": "86400",
                },
            )

        path_only = request.raw_path.split("?")[0]
        if path_only in ("/health", "/_health"):
            return web.json_response(
                {
                    "ok": True,
                    "has_cookie": bool(self.get_cookie()),
                    "webvpn_ip": self.webvpn_ip,
                }
            )
        if path_only == "/api/stats":
            range_key = request.query.get("range", "7d")
            if self.tracker:
                return web.json_response(self.tracker.summary(range_key))
            return web.json_response({"range": range_key, "summary": {}, "today": {}, "daily": [], "hourly": [], "by_model": [], "recent": []})
        if path_only == "/api/stats/reset" and request.method == "POST":
            if self.tracker:
                self.tracker.reset()
                if self.on_stats_updated:
                    try:
                        self.on_stats_updated(self.tracker.summary("today"))
                    except Exception:
                        pass
            return web.json_response({"ok": True})

        if path_only.startswith("/api/clients"):
            peer = request.transport.get_extra_info("peername") if request.transport else None
            peer_ip = peer[0] if isinstance(peer, tuple) and peer else "127.0.0.1"
            try:
                is_local = ipaddress.ip_address(peer_ip.split("%", 1)[0]).is_loopback
            except ValueError:
                is_local = peer_ip == "localhost"
            if not is_local:
                return web.json_response({"ok": False, "error": "安全限制：仅允许本机回环访问客户端配置接口。"}, status=403)

            cfg = ClientConfigurator(backup_dir=self.data_dir / "client_backups")
            if path_only == "/api/clients" and request.method == "GET":
                data = await asyncio.to_thread(cfg.detect_clients)
                default_url = f"http://127.0.0.1:{self.port}/v1"
                data["default_base_url"] = default_url
                data["endpoint_options"] = [{"label": "本机代理直连 · 推荐", "url": default_url}]
                return web.json_response(data)

            if path_only == "/api/clients/apply" and request.method == "POST":
                try:
                    req_data = await request.json()
                except Exception:
                    return web.json_response({"ok": False, "error": "JSON 请求体格式错误。"}, status=400)
                if not isinstance(req_data, dict):
                    return web.json_response({"ok": False, "error": "请求体须为 JSON 对象。"}, status=400)
                try:
                    res = await asyncio.to_thread(
                        cfg.configure_clients,
                        api_key=str(req_data.get("api_key") or ""),
                        base_url=str(req_data.get("base_url") or f"http://127.0.0.1:{self.port}/v1"),
                        client_ids=req_data.get("clients") if isinstance(req_data.get("clients"), list) else None,
                        default_model=str(req_data.get("default_model") or "DeepSeek-V4.1-Flash"),
                        launch_external=bool(req_data.get("launch_external", True)),
                    )
                    return web.json_response(res)
                except ValueError as exc:
                    return web.json_response({"ok": False, "error": str(exc)}, status=400)

            if path_only == "/api/clients/restore" and request.method == "POST":
                try:
                    req_data = await request.json()
                except Exception:
                    req_data = {}
                cids = req_data.get("clients") if (isinstance(req_data, dict) and isinstance(req_data.get("clients"), list)) else None
                res = await asyncio.to_thread(cfg.restore_clients, cids)
                return web.json_response(res)

            return web.json_response({"ok": False, "error": f"未知接口: {path_only}"}, status=404)

        if path_only in ("/favicon.png", "/assets/app.png") and self.tutorial_html_path:
            icon_png = self.tutorial_html_path.parent / "assets" / "app.png"
            if icon_png.exists():
                return web.Response(body=icon_png.read_bytes(), content_type="image/png")
        if path_only in ("/tutorial", "/help", "/stats", "/clients", "/") and self.tutorial_html_path and self.tutorial_html_path.exists():
            html = self.tutorial_html_path.read_text(encoding="utf-8")
            html = html.replace("__BASE_URL__", f"http://{request.host}/v1")
            return web.Response(text=html, content_type="text/html", charset="utf-8")

        cookie = self.get_cookie()
        if not cookie:
            new_cookie = await self._try_refresh_cookie("")
            cookie = new_cookie or ""
        if not cookie:
            return web.json_response(
                {"error": "尚未登录 WebVPN，请先在软件界面输入学号和密码登录。"},
                status=503,
            )

        path_qs = request.raw_path
        target_path = f"{WEBVPN_BASE_PATH}/v1" if path_qs == "/" else f"{WEBVPN_BASE_PATH}{path_qs}"
        target_url = f"{WEBVPN_ORIGIN}{target_path}"

        headers = {k: v for k, v in request.headers.items() if k.lower() not in HOP_BY_HOP}
        headers["Origin"] = WEBVPN_ORIGIN
        headers["Referer"] = f"{WEBVPN_ORIGIN}{WEBVPN_BASE_PATH}/"
        headers["Cookie"] = cookie
        headers["Accept-Encoding"] = "identity"

        body = await request.read() if request.can_read_body else None
        req_model = "unknown"
        if body:
            try:
                parsed_req = json.loads(body.decode("utf-8"))
                if isinstance(parsed_req, dict):
                    req_model = str(parsed_req.get("model") or "unknown")
                    if request.method == "POST" and path_only == "/v1/chat/completions" and parsed_req.get("stream") is True:
                        return await self._handle_chat_stream_bridge(request, target_url, headers, parsed_req)
            except Exception:
                pass

        assert self._session is not None
        t0 = time.monotonic()
        for attempt in range(2):
            try:
                async with self._session.request(
                    method=request.method,
                    url=target_url,
                    headers=headers,
                    data=body,
                    allow_redirects=False,
                ) as upstream:
                    if 300 <= upstream.status < 400 and "/login" in (upstream.headers.get("Location") or ""):
                        if attempt == 0:
                            new_cookie = await self._try_refresh_cookie(headers.get("Cookie", ""))
                            if new_cookie:
                                headers["Cookie"] = new_cookie
                                continue
                        return web.json_response(
                            {
                                "error": {
                                    "message": "WebVPN 会话已失效且自动续期未完成，请稍后重试或点击「手动粘贴 Cookie」。",
                                    "type": "webvpn_auth_error",
                                    "code": 401,
                                }
                            },
                            status=401,
                        )

                    self._log(f"{request.method} {path_qs} -> {upstream.status}")
                    resp_headers = {
                        k: v
                        for k, v in upstream.headers.items()
                        if k.lower() not in HOP_BY_HOP and k.lower() != "set-cookie"
                    }
                    resp_headers["Access-Control-Allow-Origin"] = "*"
                    resp_headers["Cache-Control"] = "no-cache, no-transform"

                    resp = web.StreamResponse(
                        status=upstream.status,
                        reason=upstream.reason,
                        headers=resp_headers,
                    )
                    await resp.prepare(request)

                    captured = bytearray()
                    async for chunk in upstream.content.iter_any():
                        if len(captured) < 262144:
                            captured.extend(chunk)
                        else:
                            captured = bytearray((bytes(captured) + chunk)[-32768:])
                        await resp.write(chunk)

                    await resp.write_eof()

                    if upstream.status == 200 and path_only in ("/v1/chat/completions", "/v1/responses"):
                        elapsed_ms = int((time.monotonic() - t0) * 1000)
                        ct = (upstream.headers.get("Content-Type") or "").lower()
                        if "event-stream" in ct:
                            self._record_usage_sse(bytes(captured), req_model, elapsed_ms, upstream.status, path_only)
                        else:
                            self._record_usage_json(bytes(captured), req_model, elapsed_ms, upstream.status, path_only)
                    return resp
            except (ConnectionResetError, BrokenPipeError, asyncio.CancelledError):
                return web.Response(status=499)
            except (ClientError, asyncio.TimeoutError) as e:
                if attempt == 0:
                    await asyncio.sleep(0.2)
                    continue
                return web.json_response({"error": str(e or type(e).__name__)}, status=502)
            except Exception as e:
                return web.json_response({"error": str(e or type(e).__name__)}, status=502)

    async def start(self, host: str = "127.0.0.1", port: int = 8787) -> None:
        self.port = port
        ssl_ctx = ssl.create_default_context(cafile=certifi.where())
        connector = TCPConnector(
            limit=20,
            force_close=True,
            ssl=ssl_ctx,
            resolver=DirectWebVPNResolver(self.webvpn_ip),
        )
        timeout = ClientTimeout(total=None, connect=10, sock_read=180)
        self._session = ClientSession(connector=connector, timeout=timeout, cookie_jar=DummyCookieJar())

        app = web.Application(client_max_size=64 * 1024 * 1024)
        app.router.add_route("*", "/{tail:.*}", self.handle_request)
        self._runner = web.AppRunner(app, access_log=None)
        await self._runner.setup()
        self._site = web.TCPSite(self._runner, host, port)
        await self._site.start()
        self._log(f"本地代理服务已启动: http://{host}:{port}/v1")

    async def stop(self) -> None:
        if self._runner:
            await self._runner.cleanup()
            self._runner = None
            self._site = None
        if self._session:
            await self._session.close()
            self._session = None
