"""
Token 用量统计与持久化引擎（CC Switch 风格看板数据源）：
- 记录每次代理请求的模型、输入/输出/思考 Token、耗时、吞吐速率与估算节省费用
- 支持今日 / 近 7 天 / 近 30 天 / 全部多维度聚合统计
- 线程安全写入 JSON 账本文件
"""

import datetime
import json
import threading
import time
from pathlib import Path
from typing import Any, Optional

# 主流云端模型参考价格（美元 / 百万 Token：输入, 输出），仅用于估算校内免费算力等效节省费用
MODEL_PRICING_USD_PER_1M = {
    "deepseek": (0.28, 1.10),
    "qwen": (0.30, 1.20),
    "glm": (0.50, 2.00),
}
USD_TO_CNY = 7.25
MAX_RECORDS = 5000


def estimate_cost_usd(model: str, prompt_tokens: int, completion_tokens: int) -> float:
    m = (model or "").lower()
    in_price, out_price = (0.35, 1.40)
    for k, prices in MODEL_PRICING_USD_PER_1M.items():
        if k in m:
            in_price, out_price = prices
            break
    return (prompt_tokens * in_price + completion_tokens * out_price) / 1_000_000.0


def extract_usage_from_response(data: dict[str, Any]) -> dict[str, Any]:
    """兼容 OpenAI Chat Completions 与 Responses API 的 usage 字段解析。"""
    usage = data.get("usage") or {}
    if not isinstance(usage, dict) or not usage:
        return {}

    prompt_tokens = int(usage.get("prompt_tokens") or usage.get("input_tokens") or 0)
    completion_tokens = int(usage.get("completion_tokens") or usage.get("output_tokens") or 0)
    total_tokens = int(usage.get("total_tokens") or (prompt_tokens + completion_tokens))

    details = usage.get("completion_tokens_details") or usage.get("output_tokens_details") or {}
    reasoning_tokens = int((details or {}).get("reasoning_tokens") or 0)

    tps = usage.get("tokens_per_second")
    ttft_ms = usage.get("time_to_first_token_ms")

    return {
        "model": str(data.get("model") or "unknown"),
        "prompt_tokens": prompt_tokens,
        "completion_tokens": completion_tokens,
        "reasoning_tokens": reasoning_tokens,
        "total_tokens": total_tokens,
        "tokens_per_second": float(tps) if tps is not None else None,
        "ttft_ms": float(ttft_ms) if ttft_ms is not None else None,
    }


def extract_usage_from_sse_bytes(raw: bytes) -> dict[str, Any]:
    """从流式 SSE 字节流尾部抽取最后的 usage 与 model。"""
    if not raw:
        return {}
    tail = raw[-16384:].decode("utf-8", errors="ignore")
    best: dict[str, Any] = {}
    for line in tail.splitlines():
        line = line.strip()
        if not line.startswith("data:") or line == "data: [DONE]":
            continue
        try:
            obj = json.loads(line[5:].strip())
        except Exception:
            continue
        if isinstance(obj, dict) and obj.get("usage"):
            parsed = extract_usage_from_response(obj)
            if parsed:
                best = parsed
        elif isinstance(obj, dict) and isinstance(obj.get("response"), dict) and obj["response"].get("usage"):
            parsed = extract_usage_from_response(obj["response"])
            if parsed:
                best = parsed
    return best


class UsageTracker:
    def __init__(self, stats_file: Path) -> None:
        self.stats_file = stats_file
        self._lock = threading.Lock()
        self._records: list[dict[str, Any]] = []
        self._load()

    def _load(self) -> None:
        with self._lock:
            if self.stats_file.exists():
                try:
                    data = json.loads(self.stats_file.read_text(encoding="utf-8"))
                    if isinstance(data, list):
                        self._records = data[-MAX_RECORDS:]
                except Exception:
                    self._records = []

    def _save_locked(self) -> None:
        self.stats_file.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.stats_file.with_suffix(".tmp")
        tmp.write_text(json.dumps(self._records[-MAX_RECORDS:], ensure_ascii=False), encoding="utf-8")
        tmp.replace(self.stats_file)

    def record(
        self,
        model: str,
        prompt_tokens: int,
        completion_tokens: int,
        reasoning_tokens: int = 0,
        total_tokens: Optional[int] = None,
        elapsed_ms: int = 0,
        status: int = 200,
        tokens_per_second: Optional[float] = None,
        ttft_ms: Optional[float] = None,
        endpoint: str = "/v1/chat/completions",
    ) -> dict[str, Any]:
        total = int(total_tokens if total_tokens is not None else (prompt_tokens + completion_tokens))
        now_ts = time.time()
        dt = datetime.datetime.fromtimestamp(now_ts)
        cost_usd = estimate_cost_usd(model, prompt_tokens, completion_tokens)
        entry = {
            "ts": round(now_ts, 3),
            "date": dt.strftime("%Y-%m-%d"),
            "hour": dt.hour,
            "time_str": dt.strftime("%H:%M:%S"),
            "model": model or "unknown",
            "endpoint": endpoint,
            "prompt_tokens": int(prompt_tokens),
            "completion_tokens": int(completion_tokens),
            "reasoning_tokens": int(reasoning_tokens),
            "total_tokens": total,
            "elapsed_ms": int(elapsed_ms),
            "tps": round(float(tokens_per_second), 1) if tokens_per_second is not None else None,
            "ttft_ms": round(float(ttft_ms), 0) if ttft_ms is not None else None,
            "cost_usd": round(cost_usd, 6),
            "status": int(status),
        }
        with self._lock:
            self._records.append(entry)
            if len(self._records) > MAX_RECORDS:
                self._records = self._records[-MAX_RECORDS:]
            self._save_locked()
        return entry

    def reset(self) -> None:
        with self._lock:
            self._records = []
            self._save_locked()

    def summary(self, range_key: str = "7d") -> dict[str, Any]:
        now = datetime.datetime.now()
        today_str = now.strftime("%Y-%m-%d")
        if range_key == "today":
            cutoff_ts = datetime.datetime(now.year, now.month, now.day).timestamp()
            days_span = 1
        elif range_key == "30d":
            cutoff_ts = (now - datetime.timedelta(days=29)).replace(hour=0, minute=0, second=0, microsecond=0).timestamp()
            days_span = 30
        elif range_key == "all":
            cutoff_ts = 0.0
            days_span = 30
        else:
            range_key = "7d"
            cutoff_ts = (now - datetime.timedelta(days=6)).replace(hour=0, minute=0, second=0, microsecond=0).timestamp()
            days_span = 7

        with self._lock:
            filtered = [r for r in self._records if float(r.get("ts") or 0) >= cutoff_ts]
            today_recs = [r for r in self._records if r.get("date") == today_str]

        def _agg(items: list[dict[str, Any]]) -> dict[str, Any]:
            reqs = len(items)
            ok_reqs = sum(1 for r in items if int(r.get("status", 200)) < 400)
            p_tok = sum(int(r.get("prompt_tokens") or 0) for r in items)
            c_tok = sum(int(r.get("completion_tokens") or 0) for r in items)
            r_tok = sum(int(r.get("reasoning_tokens") or 0) for r in items)
            t_tok = sum(int(r.get("total_tokens") or 0) for r in items)
            cost_usd = sum(float(r.get("cost_usd") or 0.0) for r in items)
            latencies = [int(r.get("elapsed_ms") or 0) for r in items if int(r.get("elapsed_ms") or 0) > 0]
            avg_ms = round(sum(latencies) / len(latencies)) if latencies else 0
            tps_list = [float(r["tps"]) for r in items if r.get("tps") is not None]
            if tps_list:
                avg_tps = round(sum(tps_list) / len(tps_list), 1)
            elif c_tok > 0 and sum(latencies) > 0:
                avg_tps = round(c_tok / (sum(latencies) / 1000.0), 1)
            else:
                avg_tps = 0.0
            return {
                "requests": reqs,
                "success_rate": round((ok_reqs / reqs) * 100, 1) if reqs else 100.0,
                "prompt_tokens": p_tok,
                "completion_tokens": c_tok,
                "reasoning_tokens": r_tok,
                "total_tokens": t_tok,
                "avg_latency_ms": avg_ms,
                "avg_tps": avg_tps,
                "saved_usd": round(cost_usd, 4),
                "saved_cny": round(cost_usd * USD_TO_CNY, 3),
            }

        # 按日期序列补全空天（便于图表展示连续时间轴）
        daily_map: dict[str, dict[str, Any]] = {}
        if range_key == "all" and filtered:
            first_date = datetime.date.fromisoformat(filtered[0]["date"])
            span = min(60, max(7, (now.date() - first_date).days + 1))
        else:
            span = days_span

        for offset in range(span - 1, -1, -1):
            d_str = (now.date() - datetime.timedelta(days=offset)).isoformat()
            daily_map[d_str] = {
                "date": d_str,
                "label": d_str[5:],
                "prompt_tokens": 0,
                "completion_tokens": 0,
                "reasoning_tokens": 0,
                "total_tokens": 0,
                "requests": 0,
            }

        model_map: dict[str, dict[str, Any]] = {}
        hourly = [{"hour": h, "label": f"{h:02d}", "total_tokens": 0, "requests": 0} for h in range(24)]

        for r in filtered:
            d_str = r.get("date") or today_str
            if d_str not in daily_map:
                daily_map[d_str] = {
                    "date": d_str,
                    "label": d_str[5:],
                    "prompt_tokens": 0,
                    "completion_tokens": 0,
                    "reasoning_tokens": 0,
                    "total_tokens": 0,
                    "requests": 0,
                }
            dm = daily_map[d_str]
            dm["prompt_tokens"] += int(r.get("prompt_tokens") or 0)
            dm["completion_tokens"] += int(r.get("completion_tokens") or 0)
            dm["reasoning_tokens"] += int(r.get("reasoning_tokens") or 0)
            dm["total_tokens"] += int(r.get("total_tokens") or 0)
            dm["requests"] += 1

            h = int(r.get("hour") or 0) % 24
            hourly[h]["total_tokens"] += int(r.get("total_tokens") or 0)
            hourly[h]["requests"] += 1

            m = r.get("model") or "unknown"
            if m not in model_map:
                model_map[m] = {
                    "model": m,
                    "requests": 0,
                    "prompt_tokens": 0,
                    "completion_tokens": 0,
                    "reasoning_tokens": 0,
                    "total_tokens": 0,
                    "saved_cny": 0.0,
                }
            mm = model_map[m]
            mm["requests"] += 1
            mm["prompt_tokens"] += int(r.get("prompt_tokens") or 0)
            mm["completion_tokens"] += int(r.get("completion_tokens") or 0)
            mm["reasoning_tokens"] += int(r.get("reasoning_tokens") or 0)
            mm["total_tokens"] += int(r.get("total_tokens") or 0)
            mm["saved_cny"] = round(mm["saved_cny"] + float(r.get("cost_usd") or 0.0) * USD_TO_CNY, 3)

        by_model = sorted(model_map.values(), key=lambda x: x["total_tokens"], reverse=True)
        daily = [daily_map[k] for k in sorted(daily_map.keys())]
        recent = list(reversed(filtered[-25:]))

        return {
            "range": range_key,
            "summary": _agg(filtered),
            "today": _agg(today_recs),
            "daily": daily,
            "hourly": hourly,
            "by_model": by_model,
            "recent": recent,
        }
