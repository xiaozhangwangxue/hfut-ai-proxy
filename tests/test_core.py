import json
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import auth_helper  # noqa: E402
import cli  # noqa: E402
import linux_entry  # noqa: E402
import proxy_core  # noqa: E402
import usage_stats  # noqa: E402


class TestCore(unittest.TestCase):
    def test_cli_module_imports(self):
        self.assertTrue(callable(cli.main))
        self.assertEqual(cli.DEFAULT_PORT, 8787)
        self.assertIn("serve", linux_entry.CLI_COMMANDS)

    def test_usage_tracker_record_and_summary(self):
        import tempfile

        with tempfile.TemporaryDirectory() as tmp:
            stats_path = Path(tmp) / "usage_stats.json"
            tracker = usage_stats.UsageTracker(stats_path)
            tracker.record(
                model="DeepSeek-V4.1-Flash",
                prompt_tokens=1200,
                completion_tokens=450,
                reasoning_tokens=150,
                elapsed_ms=900,
                tokens_per_second=82.5,
            )
            summary = tracker.summary("today")
            self.assertEqual(summary["summary"]["requests"], 1)
            self.assertEqual(summary["summary"]["prompt_tokens"], 1200)
            self.assertEqual(summary["summary"]["completion_tokens"], 450)
            self.assertEqual(summary["summary"]["reasoning_tokens"], 150)
            self.assertEqual(summary["summary"]["total_tokens"], 1650)
            self.assertEqual(len(summary["by_model"]), 1)
            self.assertGreater(summary["summary"]["saved_cny"], 0)

            tracker_reloaded = usage_stats.UsageTracker(stats_path)
            self.assertEqual(tracker_reloaded.summary("all")["summary"]["total_tokens"], 1650)
            tracker_reloaded.reset()
            self.assertEqual(tracker_reloaded.summary("all")["summary"]["requests"], 0)

    def test_429_retry_backoff_in_proxy(self):
        import asyncio
        from aiohttp import web

        calls = 0

        async def run_test():
            nonlocal calls

            async def mock_upstream(_request):
                nonlocal calls
                calls += 1
                if calls == 1:
                    return web.json_response({"error": "rate_limit"}, status=429, headers={"Retry-After": "0.1"})
                return web.json_response(
                    {
                        "id": "chatcmpl-ok",
                        "model": "DeepSeek-V4.1-Flash",
                        "choices": [{"index": 0, "message": {"role": "assistant", "content": "ok"}, "finish_reason": "stop"}],
                        "usage": {"prompt_tokens": 5, "completion_tokens": 2, "total_tokens": 7},
                    }
                )

            upstream_app = web.Application()
            upstream_app.router.add_post("/v1/chat/completions", mock_upstream)
            runner = web.AppRunner(upstream_app)
            await runner.setup()
            site = web.TCPSite(runner, "127.0.0.1", 29880)
            await site.start()

            srv = proxy_core.ProxyServer(get_cookie=lambda: "ck=1")
            await srv.start("127.0.0.1", 29881)
            try:
                status, _, raw = await srv._fetch_non_streaming(
                    "http://127.0.0.1:29880/v1/chat/completions",
                    {"Content-Type": "application/json"},
                    b'{"model":"DeepSeek-V4.1-Flash","messages":[{"role":"user","content":"hi"}]}',
                )
                self.assertEqual(status, 200)
                self.assertEqual(calls, 2)
                self.assertIn(b"chatcmpl-ok", raw)
            finally:
                await srv.stop()
                await runner.cleanup()

        asyncio.run(run_test())

    def test_secret_roundtrip(self):
        plain = "sample_secret_!@#"
        token = auth_helper.protect_secret(plain)
        self.assertNotEqual(token, plain)
        self.assertEqual(auth_helper.unprotect_secret(token), plain)

    def test_aes_ecb_encrypt_known_vector(self):
        # Verified OpenSSL AES-128-ECB PKCS7 Base64 vector for "hello" with key "0123456789abcdef"
        out = auth_helper.aes_ecb_encrypt("hello", "0123456789abcdef")
        self.assertEqual(out, "Z0x+8454yr2c7JwSWCOmOQ==")

    def test_ocr_model_loads(self):
        sess, charset = auth_helper._get_ocr()
        self.assertIsNotNone(sess)
        self.assertGreater(len(charset), 8000)

    def test_build_sse_events_complete(self):
        sample = {
            "id": "chatcmpl-123",
            "created": 1700000000,
            "model": "DeepSeek-V4.1-Flash",
            "choices": [
                {
                    "index": 0,
                    "message": {
                        "role": "assistant",
                        "reasoning_content": "step1",
                        "content": "hello",
                        "tool_calls": [
                            {
                                "id": "call_1",
                                "type": "function",
                                "function": {"name": "search", "arguments": '{"q":"test"}'},
                            }
                        ],
                    },
                    "finish_reason": "tool_calls",
                }
            ],
            "usage": {"prompt_tokens": 1, "completion_tokens": 2, "total_tokens": 3},
        }
        events = proxy_core.build_sse_events(sample)
        self.assertEqual(events[-1], b"data: [DONE]\n\n")
        for ev in events[:-1]:
            self.assertTrue(ev.startswith(b"data: "))
            self.assertTrue(ev.endswith(b"\n\n"))
            json.loads(ev[6:-2].decode("utf-8"))

    def test_cookiejar_302_not_poisoned(self):
        import asyncio
        from aiohttp import web

        async def run_test():
            ck_holder = {"ck": "wengine_vpn_ticketwebvpn_hfut_edu_cn=EXPIRED"}
            seen = []

            async def mock_upstream(request):
                seen.append(request.headers.get("Cookie", ""))
                if "REFRESHED_OK" not in seen[-1]:
                    return web.Response(
                        status=302,
                        headers={
                            "Location": "https://webvpn.hfut.edu.cn/login",
                            "Set-Cookie": "wengine_vpn_ticketwebvpn_hfut_edu_cn=BAD_JAR_COOKIE; Path=/",
                        },
                    )
                return web.json_response({"choices": [], "usage": {"prompt_tokens": 1, "completion_tokens": 1, "total_tokens": 2}})

            async def refresh_cb():
                ck_holder["ck"] = "wengine_vpn_ticketwebvpn_hfut_edu_cn=REFRESHED_OK"
                return ck_holder["ck"]

            app = web.Application()
            app.router.add_post("/v1/chat/completions", mock_upstream)
            runner = web.AppRunner(app)
            await runner.setup()
            await web.TCPSite(runner, "127.0.0.1", 29882).start()

            srv = proxy_core.ProxyServer(get_cookie=lambda: ck_holder["ck"], refresh_cookie_cb=refresh_cb)
            await srv.start("127.0.0.1", 29883)
            try:
                status, _, _ = await srv._fetch_non_streaming(
                    "http://127.0.0.1:29882/v1/chat/completions",
                    {"Content-Type": "application/json", "Cookie": ck_holder["ck"]},
                    b"{}",
                )
                self.assertEqual(status, 200)
                self.assertEqual(len(seen), 2)
                self.assertNotIn("BAD_JAR_COOKIE", seen[1])
                self.assertIn("REFRESHED_OK", seen[1])
            finally:
                await srv.stop()
                await runner.cleanup()

        asyncio.run(run_test())

    def test_daily_refresh_at_8am_and_client_configurator(self):
        import tempfile
        import client_configurator

        app_src = (ROOT / "app.py").read_text("utf-8")
        cli_src = (ROOT / "cli.py").read_text("utf-8")
        self.assertIn("now.hour == 8", app_src)
        self.assertIn("now.hour == 8", cli_src)
        self.assertNotIn("now.hour == 3", app_src)
        self.assertNotIn("now.hour == 3", cli_src)

        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp) / "home"
            bdir = Path(tmp) / "backups"
            (home / ".claude").mkdir(parents=True)
            (home / ".claude" / "settings.json").write_text('{"env":{"OTHER":"1"}}', encoding="utf-8")
            cc = client_configurator.ClientConfigurator(backup_dir=bdir, home_dir=home)
            res = cc.configure_clients(api_key="sk-proxy-test", base_url="http://127.0.0.1:8787/v1", launch_external=False)
            self.assertTrue(res["ok"])
            self.assertEqual(
                json.loads((home / ".claude" / "settings.json").read_text("utf-8"))["env"]["ANTHROPIC_BASE_URL"],
                "http://127.0.0.1:8787",
            )
            cc.restore_clients()
            self.assertEqual(
                json.loads((home / ".claude" / "settings.json").read_text("utf-8")),
                {"env": {"OTHER": "1"}},
            )
            self.assertFalse((home / ".codex" / "config.toml").exists())

    def test_proxy_http_clients_api_roundtrip(self):
        import asyncio
        import tempfile
        from unittest.mock import patch
        from aiohttp import ClientSession

        async def run_test():
            with tempfile.TemporaryDirectory() as tmp:
                home = Path(tmp) / "fake_home"
                (home / ".workbuddy").mkdir(parents=True)
                srv = proxy_core.ProxyServer(get_cookie=lambda: "ck=1", data_dir=Path(tmp))
                await srv.start("127.0.0.1", 29884)
                try:
                    with patch("pathlib.Path.home", return_value=home):
                        async with ClientSession() as cli_sess:
                            async with cli_sess.get("http://127.0.0.1:29884/api/clients") as r:
                                self.assertEqual(r.status, 200)
                                g = await r.json()
                                self.assertTrue(g["ok"])
                            async with cli_sess.post(
                                "http://127.0.0.1:29884/api/clients/apply",
                                json={"api_key": "sk-api-rt", "clients": ["workbuddy"], "launch_external": False},
                            ) as r:
                                self.assertEqual(r.status, 200)
                                a = await r.json()
                                self.assertTrue(a["ok"])
                            wb = json.loads((home / ".workbuddy" / "models.json").read_text("utf-8"))
                            self.assertEqual(wb["models"][0]["id"], "DeepSeek-V4.1-Flash")
                            self.assertEqual(wb["models"][0]["vendor"], "HFUT AI")
                            self.assertEqual(wb["models"][0]["url"], "http://127.0.0.1:29884/v1/chat/completions")
                            async with cli_sess.post(
                                "http://127.0.0.1:29884/api/clients/restore",
                                json={"clients": ["workbuddy"]},
                            ) as r:
                                self.assertEqual(r.status, 200)
                                rst = await r.json()
                                self.assertTrue(rst["ok"])
                            self.assertFalse((home / ".workbuddy" / "models.json").exists())
                finally:
                    await srv.stop()

        asyncio.run(run_test())


if __name__ == "__main__":
    unittest.main()
