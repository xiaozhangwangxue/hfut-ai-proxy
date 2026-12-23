"""
本地直连异步流式代理内核：
- 绕过本机 FakeIP 劫持，直连合工大 WebVPN 真实公网 IP
- 将 /v1/chat/completions 的 stream=true 请求转为非流式拉取 + 心跳保活 + 标准 SSE 转换，
  彻底避免 WebVPN 中途截断流式响应
- 当检测到 WebVPN 返回 302 登录重定向时，自动触发回调刷新 Cookie 并重试
"""

import asyncio
import json
import socket
import ssl
import time
from pathlib import Path
from typing import Awaitable, Callable, Optional

import certifi
from aiohttp import ClientError, ClientSession, ClientTimeout, TCPConnector, web
from aiohttp.abc import AbstractResolver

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
    ) -> None:
        self.get_cookie = get_cookie
        self.refresh_cookie_cb = refresh_cookie_cb
        self.tutorial_html_path = tutorial_html_path
        self.log_cb = log_cb or (lambda msg: print(msg, flush=True))
        self.webvpn_ip = webvpn_ip
        self._refresh_lock = asyncio.Lock()
        self._runner: Optional[web.AppRunner] = None
        self._site: Optional[web.TCPSite] = None
        self._session: Optional[ClientSession] = None

    def _log(self, msg: str) -> None:
        try:
            self.log_cb(msg)
        except Exception:
            pass

    async def _try_refresh_cookie(self) -> Optional[str]:
        if not self.refresh_cookie_cb:
            return None
        async with self._refresh_lock:
            self._log("检测到 WebVPN 登录态失效，正在自动刷新 Cookie...")
            return await self.refresh_cookie_cb()

    async def _fetch_non_streaming(
        self, target_url: str, headers: dict, payload_bytes: bytes
    ) -> tuple[int, dict, bytes]:
        assert self._session is not None
        last_err = None
        for attempt in range(2):
            try:
                async with self._session.post(
                    target_url, headers=headers, data=payload_bytes, allow_redirects=False
                ) as upstream:
                    raw = await upstream.read()
                    if (
                        300 <= upstream.status < 400
                        and "/login" in (upstream.headers.get("Location") or "")
                        and attempt == 0
                    ):
                        new_cookie = await self._try_refresh_cookie()
                        if new_cookie:
                            headers = dict(headers)
                            headers["Cookie"] = new_cookie
                            continue
                    resp_headers = {
                        k: v
                        for k, v in upstream.headers.items()
                        if k.lower() not in HOP_BY_HOP and k.lower() != "set-cookie"
                    }
                    return upstream.status, resp_headers, raw
            except (ClientError, asyncio.TimeoutError) as e:
                last_err = e
                if attempt == 0:
                    await asyncio.sleep(0.2)
        raise last_err

    async def _handle_chat_stream_bridge(
        self, request: web.Request, target_url: str, headers: dict, req_json: dict
    ) -> web.StreamResponse:
        include_usage = bool((req_json.get("stream_options") or {}).get("include_usage", True))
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
            elapsed = time.monotonic() - t0
            self._log(f"POST /v1/chat/completions -> {status} ({len(raw)} bytes, {elapsed:.2f}s)")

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

            data = json.loads(raw.decode("utf-8"))
            for ev in build_sse_events(data, include_usage=include_usage):
                await resp.write(ev)
            await resp.write_eof()
            return resp
        except (ConnectionResetError, BrokenPipeError, asyncio.CancelledError):
            task.cancel()
            return web.Response(status=499)
        except Exception as e:
            self._log(f"流式桥接异常: {e}")
            try:
                err_payload = {"error": {"message": str(e), "type": "proxy_error"}}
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
        if path_only in ("/favicon.png", "/assets/app.png") and self.tutorial_html_path:
            icon_png = self.tutorial_html_path.parent / "assets" / "app.png"
            if icon_png.exists():
                return web.Response(body=icon_png.read_bytes(), content_type="image/png")
        if path_only in ("/tutorial", "/help") and self.tutorial_html_path and self.tutorial_html_path.exists():
            html = self.tutorial_html_path.read_text(encoding="utf-8")
            html = html.replace("__BASE_URL__", f"http://{request.host}/v1")
            return web.Response(text=html, content_type="text/html", charset="utf-8")

        cookie = self.get_cookie()
        if not cookie:
            new_cookie = await self._try_refresh_cookie()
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

        if request.method == "POST" and path_only == "/v1/chat/completions" and body:
            try:
                req_json = json.loads(body.decode("utf-8"))
                if req_json.get("stream") is True:
                    return await self._handle_chat_stream_bridge(request, target_url, headers, req_json)
            except Exception:
                pass

        assert self._session is not None
        for attempt in range(2):
            try:
                async with self._session.request(
                    method=request.method,
                    url=target_url,
                    headers=headers,
                    data=body,
                    allow_redirects=False,
                ) as upstream:
                    if (
                        300 <= upstream.status < 400
                        and "/login" in (upstream.headers.get("Location") or "")
                        and attempt == 0
                    ):
                        new_cookie = await self._try_refresh_cookie()
                        if new_cookie:
                            headers["Cookie"] = new_cookie
                            continue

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

                    async for chunk in upstream.content.iter_any():
                        await resp.write(chunk)

                    await resp.write_eof()
                    return resp
            except (ConnectionResetError, BrokenPipeError, asyncio.CancelledError):
                return web.Response(status=499)
            except (ClientError, asyncio.TimeoutError) as e:
                if attempt == 0:
                    await asyncio.sleep(0.2)
                    continue
                return web.json_response({"error": str(e)}, status=502)
            except Exception as e:
                return web.json_response({"error": str(e)}, status=502)

    async def start(self, host: str = "127.0.0.1", port: int = 8787) -> None:
        ssl_ctx = ssl.create_default_context(cafile=certifi.where())
        connector = TCPConnector(
            limit=20,
            keepalive_timeout=8,
            ssl=ssl_ctx,
            resolver=DirectWebVPNResolver(self.webvpn_ip),
        )
        timeout = ClientTimeout(total=None, connect=10, sock_read=180)
        self._session = ClientSession(connector=connector, timeout=timeout)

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
