import json
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import auth_helper  # noqa: E402
import cli  # noqa: E402
import proxy_core  # noqa: E402


class TestCore(unittest.TestCase):
    def test_cli_module_imports(self):
        self.assertTrue(callable(cli.main))
        self.assertEqual(cli.DEFAULT_PORT, 8787)

    def test_secret_roundtrip(self):
        plain = "sample_secret_!@#"
        token = auth_helper.protect_secret(plain)
        self.assertNotEqual(token, plain)
        self.assertEqual(auth_helper.unprotect_secret(token), plain)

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


if __name__ == "__main__":
    unittest.main()
