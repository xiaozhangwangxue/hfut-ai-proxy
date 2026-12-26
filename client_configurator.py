"""
跨平台 AI 客户端一键配置与无损备份/恢复内核（Windows / macOS / Linux 通用）：
支持 7 款客户端的检测、配置写入（自动备份原始文件）与一键恢复原配置：
1. codex            -> ~/.codex/config.toml (wire_api = "chat", experimental_bearer_token)
2. claudecode       -> ~/.claude/settings.json (ANTHROPIC_BASE_URL + ANTHROPIC_AUTH_TOKEN)
3. deepseek_harness -> ~/.dsh/profiles/desktop/cordis.patch.yml + ~/.dsh/.credentials.yaml
4. zcode            -> ~/.zcode/v2/provider_config.json
5. workbuddy        -> ~/.workbuddy/models.json
6. antigravity      -> ~/.gemini/config/plugins/obsidian-prism/llm-profiles.json (BYOK; 如实标注官方 IDE 本体仅支持 Google 登录)
7. cherry_studio    -> cherrystudio://providers/api-keys?v=1&data=... 官方深链唤起 + 手动参数回退
"""

from __future__ import annotations

import base64
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
import webbrowser
from pathlib import Path
from typing import Iterable, Optional
from urllib.parse import quote

import yaml

try:
    import tomllib  # Python 3.11+
except Exception:  # pragma: no cover
    tomllib = None  # type: ignore

HFUT_MODELS: tuple[str, ...] = (
    "DeepSeek-V4.1-Flash",
    "Qwen3.8-Flash",
    "GLM-5.3",
    "GLM-5.3-Flash",
)

DEFAULT_MODEL = "DeepSeek-V4.1-Flash"

CLIENT_DEFS: tuple[dict, ...] = (
    {
        "id": "codex",
        "name": "Codex",
        "config_hint": "~/.codex/config.toml",
        "summary": "写入 model_providers.hfut (wire_api=\"chat\") 并保留原有 MCP / 项目配置",
        "supports_restore": True,
    },
    {
        "id": "claudecode",
        "name": "Claude Code",
        "config_hint": "~/.claude/settings.json",
        "summary": "写入 ANTHROPIC_BASE_URL (无 /v1 后缀) 与 ANTHROPIC_AUTH_TOKEN",
        "supports_restore": True,
    },
    {
        "id": "deepseek_harness",
        "name": "DeepSeek Harness",
        "config_hint": "~/.dsh/profiles/desktop/cordis.patch.yml & .credentials.yaml",
        "summary": "写入 openai-compatible 提供商及加密权限 (0600) 凭据引用",
        "supports_restore": True,
    },
    {
        "id": "zcode",
        "name": "ZCode",
        "config_hint": "~/.zcode/v2/provider_config.json",
        "summary": "写入 schemaVersion=1 自定义 OpenAI 兼容规则与默认模型",
        "supports_restore": True,
    },
    {
        "id": "workbuddy",
        "name": "WorkBuddy",
        "config_hint": "~/.workbuddy/models.json",
        "summary": "写入本地自定义模型列表并触发热加载（/chat/completions）",
        "supports_restore": True,
    },
    {
        "id": "antigravity",
        "name": "Antigravity (obsidian-prism)",
        "config_hint": "~/.gemini/config/plugins/obsidian-prism/llm-profiles.json",
        "summary": "同步 obsidian-prism BYOK（若已安装）；官方 IDE 本体仅支持 Google 授权",
        "supports_restore": True,
    },
    {
        "id": "cherry_studio",
        "name": "Cherry Studio",
        "config_hint": "cherrystudio://providers/api-keys 深链",
        "summary": "通过官方 URL Scheme 深链一键导入提供商，并附手动参数",
        "supports_restore": False,
    },
)

ALL_CLIENT_IDS: tuple[str, ...] = tuple(c["id"] for c in CLIENT_DEFS)


def normalize_openai_base_url(raw_url: str) -> str:
    url = (raw_url or "").strip().rstrip("/")
    if not url:
        raise ValueError("Base URL 不能为空")
    if not re.match(r"^https?://", url, re.IGNORECASE):
        url = f"http://{url}"
    if not url.endswith("/v1"):
        url = f"{url}/v1"
    return url


def normalize_anthropic_base_url(raw_openai_base_url: str) -> str:
    url = normalize_openai_base_url(raw_openai_base_url)
    return re.sub(r"/v1/?$", "", url)


def _atomic_write_bytes(path: Path, data: bytes, mode: Optional[int] = None) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(prefix=f".{path.name}.", suffix=".tmp", dir=str(path.parent))
    tmp_path = Path(tmp_name)
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(data)
            f.flush()
            try:
                os.fsync(f.fileno())
            except Exception:
                pass
        if os.name == "posix":
            target_mode = 0o600 if mode is None else mode
            try:
                os.chmod(tmp_path, target_mode)
            except Exception:
                pass
        for retry in range(3):
            try:
                os.replace(tmp_path, path)
                break
            except PermissionError:
                if retry == 2:
                    raise
                time.sleep(0.05)
    except Exception:
        try:
            tmp_path.unlink(missing_ok=True)
        except Exception:
            pass
        raise


def _atomic_write_text(path: Path, text: str, mode: Optional[int] = 0o600) -> None:
    _atomic_write_bytes(path, text.encode("utf-8"), mode=mode)


def _read_json_dict(path: Path) -> dict:
    if not path.exists():
        return {}
    raw = path.read_text(encoding="utf-8-sig").strip()
    if not raw:
        return {}
    parsed = json.loads(raw)
    if not isinstance(parsed, dict):
        raise ValueError(f"{path} 不是有效的 JSON 对象")
    return parsed


def _toml_str(value: str) -> str:
    cleaned = str(value).replace("\r", "").replace("\n", "")
    escaped = cleaned.replace("\\", "\\\\").replace('"', '\\"')
    return f'"{escaped}"'


def _upsert_codex_toml(orig_text: str, *, base_url: str, api_key: str, model: str) -> str:
    if tomllib is not None and orig_text.strip():
        tomllib.loads(orig_text)

    lines = orig_text.splitlines() if orig_text else []
    header_pat = re.compile(r"^\s*\[[^\]]+\]\s*(?:#.*)?$")
    first_sec = len(lines)
    for i, ln in enumerate(lines):
        if header_pat.match(ln):
            first_sec = i
            break

    top_lines = list(lines[:first_sec])
    rest_lines = list(lines[first_sec:])

    def _set_top_key(k: str, val_literal: str) -> None:
        key_pat = re.compile(rf"^\s*{re.escape(k)}\s*=")
        for idx, ln in enumerate(top_lines):
            if key_pat.match(ln):
                top_lines[idx] = f"{k} = {val_literal}"
                return
        insert_at = 0
        while insert_at < len(top_lines) and top_lines[insert_at].lstrip().startswith("#"):
            insert_at += 1
        top_lines.insert(insert_at, f"{k} = {val_literal}")

    _set_top_key("model", _toml_str(model))
    _set_top_key("model_provider", _toml_str("hfut"))

    filtered_rest: list[str] = []
    skipping_hfut = False
    hfut_sec_pat = re.compile(r"^\s*\[model_providers\.hfut(?:\.[^\]]+)?\]\s*(?:#.*)?$")
    for ln in rest_lines:
        if header_pat.match(ln):
            if hfut_sec_pat.match(ln):
                skipping_hfut = True
                continue
            skipping_hfut = False
        if not skipping_hfut:
            filtered_rest.append(ln)

    while top_lines and top_lines[-1].strip() == "":
        top_lines.pop()
    while filtered_rest and filtered_rest[0].strip() == "":
        filtered_rest.pop(0)
    while filtered_rest and filtered_rest[-1].strip() == "":
        filtered_rest.pop()

    hfut_block = [
        "[model_providers.hfut]",
        'name = "HFUT AI"',
        f"base_url = {_toml_str(base_url)}",
        'wire_api = "chat"',
        f"experimental_bearer_token = {_toml_str(api_key)}",
    ]

    out_sections: list[str] = []
    if top_lines:
        out_sections.append("\n".join(top_lines))
    if filtered_rest:
        out_sections.append("\n".join(filtered_rest))
    out_sections.append("\n".join(hfut_block))
    result = "\n\n".join(out_sections) + "\n"

    if tomllib is not None:
        tomllib.loads(result)
    return result


def build_cherry_studio_deeplink(api_key: str, base_url: str) -> tuple[dict, str]:
    payload = {
        "id": "hfut-ai",
        "name": "HFUT AI",
        "type": "openai",
        "apiKey": api_key,
        "baseUrl": normalize_openai_base_url(base_url),
    }
    raw = json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    b64 = base64.urlsafe_b64encode(raw).decode("ascii")
    deeplink = f"cherrystudio://providers/api-keys?v=1&data={quote(b64, safe='')}"
    return payload, deeplink


def _launch_uri(uri: str) -> tuple[bool, str]:
    try:
        if sys.platform == "darwin":
            subprocess.Popen(["open", uri], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            return True, "macOS open"
        if sys.platform == "win32":
            os.startfile(uri)  # type: ignore[attr-defined]
            return True, "Windows startfile"
        if shutil.which("xdg-open"):
            subprocess.Popen(["xdg-open", uri], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            return True, "xdg-open"
        ok = webbrowser.open(uri)
        return ok, "webbrowser"
    except Exception as exc:
        return False, str(exc or type(exc).__name__)


class ClientConfigurator:
    """统一管理 7 款 AI 客户端的检测、配置写入、快照备份与还原。"""

    def __init__(self, backup_dir: Path, home_dir: Optional[Path] = None) -> None:
        self.backup_dir = Path(backup_dir)
        self.custom_home = Path(home_dir) if home_dir is not None else None
        self.home = self.custom_home if self.custom_home is not None else Path.home()

    def _backup_file(self, client_id: str) -> Path:
        return self.backup_dir / f"{client_id}.json"

    def _paths(self, client_id: str) -> list[Path]:
        use_env = self.custom_home is None
        if client_id == "codex":
            codex_home = Path(os.environ["CODEX_HOME"]).expanduser() if (use_env and os.environ.get("CODEX_HOME")) else (self.home / ".codex")
            return [codex_home / "config.toml"]
        if client_id == "claudecode":
            return [self.home / ".claude" / "settings.json"]
        if client_id == "deepseek_harness":
            dsh_home = Path(os.environ["DSH_HOME"]).expanduser() if (use_env and os.environ.get("DSH_HOME")) else (self.home / ".dsh")
            return [
                dsh_home / "profiles" / "desktop" / "cordis.patch.yml",
                dsh_home / ".credentials.yaml",
            ]
        if client_id == "zcode":
            z_override = os.environ.get("ZCODE_PERSONAL_PROVIDER_CONFIG_FILE") if use_env else None
            z_path = Path(z_override).expanduser() if z_override else (self.home / ".zcode" / "v2" / "provider_config.json")
            return [z_path]
        if client_id == "workbuddy":
            wb_dir = Path(os.environ["WORKBUDDY_CONFIG_DIR"]).expanduser() if (use_env and os.environ.get("WORKBUDDY_CONFIG_DIR")) else (self.home / ".workbuddy")
            return [wb_dir / "models.json"]
        if client_id == "antigravity":
            return [self.home / ".gemini" / "config" / "plugins" / "obsidian-prism" / "llm-profiles.json"]
        if client_id == "cherry_studio":
            return []
        raise ValueError(f"未知客户端 ID: {client_id}")

    def _snapshot_if_needed(self, client_id: str, paths: Iterable[Path], meta: dict) -> bool:
        bpath = self._backup_file(client_id)
        if bpath.exists():
            # 保留最早一次原始配置快照，避免连续二次写入覆盖真实原配置
            return False
        files_snap = []
        for p in paths:
            existed = p.exists() and p.is_file()
            mode = (p.stat().st_mode & 0o777) if existed else None
            raw_b64 = base64.b64encode(p.read_bytes()).decode("ascii") if existed else ""
            files_snap.append(
                {
                    "path": str(p),
                    "existed": existed,
                    "mode": mode,
                    "content_b64": raw_b64,
                }
            )
        snapshot = {
            "version": 1,
            "client_id": client_id,
            "created_at": time.time(),
            "meta": meta,
            "files": files_snap,
        }
        _atomic_write_text(bpath, json.dumps(snapshot, ensure_ascii=False, indent=2), mode=0o600)
        return True

    def _is_installed(self, client_id: str) -> bool:
        use_env = self.custom_home is None
        if client_id == "codex":
            return (self.home / ".codex").exists() or (use_env and bool(shutil.which("codex")))
        if client_id == "claudecode":
            return (self.home / ".claude").exists() or (use_env and bool(shutil.which("claude")))
        if client_id == "deepseek_harness":
            return (self.home / ".dsh").exists() or (use_env and Path("/Applications/DeepSeek Harness.app").exists())
        if client_id == "zcode":
            return (self.home / ".zcode").exists() or (use_env and Path("/Applications/ZCode.app").exists())
        if client_id == "workbuddy":
            return (self.home / ".workbuddy").exists() or (use_env and Path("/Applications/WorkBuddy.app").exists())
        if client_id == "antigravity":
            return (
                (self.home / ".gemini" / "config" / "plugins" / "obsidian-prism").exists()
                or (self.home / ".gemini" / "antigravity").exists()
                or (use_env and (Path("/Applications/Antigravity.app").exists() or Path("/Applications/Antigravity IDE.app").exists()))
            )
        if client_id == "cherry_studio":
            return (
                (self.home / ".config" / "CherryStudio").exists()
                or (self.home / "AppData" / "Roaming" / "CherryStudio").exists()
                or (self.home / "Library" / "Application Support" / "CherryStudio").exists()
                or (use_env and Path("/Applications/Cherry Studio.app").exists())
            )
        return False

    def _inspect_single(self, cdef: dict) -> dict:
        cid = cdef["id"]
        paths = self._paths(cid)
        bfile = self._backup_file(cid)
        configured = False
        current_base = ""
        current_model = ""
        note = ""

        try:
            if cid == "codex" and paths[0].exists() and tomllib is not None:
                data = tomllib.loads(paths[0].read_text(encoding="utf-8"))
                hfut_mp = (data.get("model_providers") or {}).get("hfut")
                if isinstance(hfut_mp, dict):
                    current_base = str(hfut_mp.get("base_url") or "")
                    configured = data.get("model_provider") == "hfut" and bool(current_base)
                    current_model = str(data.get("model") or "")
            elif cid == "claudecode" and paths[0].exists():
                env = (_read_json_dict(paths[0]).get("env") or {})
                base = str(env.get("ANTHROPIC_BASE_URL") or "")
                if base:
                    current_base = base
                    configured = ("127.0.0.1" in base or "172.31.243.207" in base or bool(bfile.exists())) and bool(env.get("ANTHROPIC_AUTH_TOKEN"))
                    current_model = str(env.get("ANTHROPIC_MODEL") or "")
            elif cid == "deepseek_harness" and paths[0].exists():
                items = yaml.safe_load(paths[0].read_text(encoding="utf-8")) or []
                if isinstance(items, list):
                    for item in items:
                        if isinstance(item, dict) and item.get("id") == "llm-pi-ai":
                            oc = (((item.get("config") or {}).get("providers") or {}).get("openai-compatible") or {})
                            current_base = str(oc.get("baseURL") or "")
                            configured = bool(current_base and ("127.0.0.1" in current_base or "172.31.243.207" in current_base or bfile.exists()))
                        if isinstance(item, dict) and item.get("id") == "agent-default-model":
                            current_model = str((item.get("config") or {}).get("model") or "")
            elif cid == "zcode" and paths[0].exists():
                cfg = (_read_json_dict(paths[0]).get("config") or {})
                rules = ((cfg.get("providerConfigRules") or {}).get("providerRules") or [])
                for r in rules:
                    if isinstance(r, dict) and r.get("providerId") == "hfut-ai":
                        rcfg = r.get("config") or {}
                        current_base = str((rcfg.get("api") or {}).get("baseUrl") or "")
                        sel = cfg.get("defaultModelSelection") or {}
                        configured = sel.get("providerId") == "hfut-ai"
                        current_model = str(sel.get("modelId") or "")
                        break
            elif cid == "workbuddy" and paths[0].exists():
                doc = _read_json_dict(paths[0])
                for m in (doc.get("models") or []):
                    if isinstance(m, dict) and (
                        m.get("vendor") == "HFUT AI" or str(m.get("id", "")).startswith("hfut:")
                    ):
                        url = str(m.get("url") or "")
                        current_base = re.sub(r"/chat/completions/?$", "", url)
                        configured = True
                        current_model = str(m.get("name") or "")
                        break
            elif cid == "antigravity":
                prism_dir = paths[0].parent
                if paths[0].exists():
                    doc = _read_json_dict(paths[0])
                    for p in (doc.get("profiles") or []):
                        if isinstance(p, dict) and p.get("id") == "hfut-ai":
                            current_base = str(p.get("baseUrl") or "")
                            current_model = str(p.get("defaultModel") or "")
                            configured = bool(p.get("enabled", True))
                            break
                note = (
                    "Antigravity IDE 官方本体仅使用 Google 账号登录；"
                    + ("检测到 obsidian-prism 插件，可同步写入与恢复其 BYOK 配置。" if prism_dir.exists() else "未检测到 obsidian-prism 插件，将仅做说明展示。")
                )
            elif cid == "cherry_studio":
                if bfile.exists():
                    snap = _read_json_dict(bfile)
                    meta = snap.get("meta") or {}
                    current_base = str(meta.get("base_url") or "")
                    configured = bool(current_base)
                note = "Cherry Studio 使用本地 Chromium 数据库，修改将生成并唤起官方导入深链。"
        except Exception as exc:
            note = f"读取现有配置异常: {exc}"

        return {
            **cdef,
            "installed": self._is_installed(cid),
            "configured": configured,
            "has_backup": bfile.exists(),
            "current_base_url": current_base,
            "current_model": current_model,
            "paths": [str(p) for p in paths],
            "note": note,
        }

    def detect_clients(self) -> dict:
        clients = [self._inspect_single(cdef) for cdef in CLIENT_DEFS]
        return {
            "ok": True,
            "models": list(HFUT_MODELS),
            "default_model": DEFAULT_MODEL,
            "clients": clients,
        }

    def configure_clients(
        self,
        *,
        api_key: str,
        base_url: str,
        client_ids: Optional[list[str]] = None,
        default_model: str = DEFAULT_MODEL,
        launch_external: bool = False,
    ) -> dict:
        key = (api_key or "").strip()
        if not key:
            raise ValueError("请输入校园 AI 平台 API Key（例如 sk-...）")
        norm_base = normalize_openai_base_url(base_url)
        model = (default_model or DEFAULT_MODEL).strip() or DEFAULT_MODEL
        selected_ids = list(dict.fromkeys(client_ids if client_ids else list(ALL_CLIENT_IDS)))

        results: list[dict] = []
        for cid in selected_ids:
            if cid not in ALL_CLIENT_IDS:
                results.append({"id": cid, "ok": False, "error": f"不支持的客户端: {cid}"})
                continue
            try:
                res = self._apply_one(
                    cid,
                    api_key=key,
                    base_url=norm_base,
                    default_model=model,
                    launch_external=launch_external,
                )
                results.append(res)
            except Exception as exc:
                results.append({"id": cid, "ok": False, "error": str(exc or type(exc).__name__)})

        ok_count = sum(1 for r in results if r.get("ok"))
        return {
            "ok": ok_count > 0,
            "base_url": norm_base,
            "default_model": model,
            "results": results,
            "clients": self.detect_clients()["clients"],
        }

    def _apply_one(
        self,
        client_id: str,
        *,
        api_key: str,
        base_url: str,
        default_model: str,
        launch_external: bool,
    ) -> dict:
        paths = self._paths(client_id)
        meta = {"base_url": base_url, "default_model": default_model}

        if client_id == "codex":
            cfg_path = paths[0]
            self._snapshot_if_needed(client_id, paths, meta)
            orig = cfg_path.read_text(encoding="utf-8") if cfg_path.exists() else ""
            updated = _upsert_codex_toml(orig, base_url=base_url, api_key=api_key, model=default_model)
            _atomic_write_text(cfg_path, updated, mode=0o600)
            return {
                "id": client_id,
                "ok": True,
                "message": f"已写入 {cfg_path}（model={default_model}, wire_api=chat）",
            }

        if client_id == "claudecode":
            cfg_path = paths[0]
            self._snapshot_if_needed(client_id, paths, meta)
            doc = _read_json_dict(cfg_path)
            env = doc.get("env")
            if not isinstance(env, dict):
                env = {}
            anthropic_base = normalize_anthropic_base_url(base_url)
            env.pop("ANTHROPIC_API_KEY", None)
            env["ANTHROPIC_BASE_URL"] = anthropic_base
            env["ANTHROPIC_AUTH_TOKEN"] = api_key
            env["ANTHROPIC_MODEL"] = default_model
            env["ANTHROPIC_SMALL_FAST_MODEL"] = "DeepSeek-V4.1-Flash"
            env["ANTHROPIC_DEFAULT_SONNET_MODEL"] = default_model
            env["ANTHROPIC_DEFAULT_OPUS_MODEL"] = default_model
            env["ANTHROPIC_DEFAULT_HAIKU_MODEL"] = "DeepSeek-V4.1-Flash"
            doc["env"] = env
            _atomic_write_text(cfg_path, json.dumps(doc, ensure_ascii=False, indent=2) + "\n", mode=0o600)
            return {
                "id": client_id,
                "ok": True,
                "message": f"已写入 {cfg_path}（ANTHROPIC_BASE_URL={anthropic_base}）",
            }

        if client_id == "deepseek_harness":
            patch_path, creds_path = paths
            self._snapshot_if_needed(client_id, paths, meta)

            items: list = []
            if patch_path.exists():
                loaded = yaml.safe_load(patch_path.read_text(encoding="utf-8"))
                if isinstance(loaded, list):
                    items = loaded
            model_list = [{"id": m, "name": m} for m in HFUT_MODELS]

            def _upsert_patch(pid: str, pkg_name: str, builder) -> None:
                for entry in items:
                    if isinstance(entry, dict) and entry.get("id") == pid:
                        entry["name"] = pkg_name
                        entry.pop("disabled", None)
                        cfg = entry.get("config")
                        if not isinstance(cfg, dict):
                            cfg = {}
                        builder(cfg)
                        entry["config"] = cfg
                        return
                cfg: dict = {}
                builder(cfg)
                items.append({"id": pid, "name": pkg_name, "config": cfg})

            def _build_default(cfg: dict) -> None:
                cfg["provider"] = "openai-compatible"
                cfg["model"] = default_model

            def _build_pi_ai(cfg: dict) -> None:
                provs = cfg.get("providers")
                if not isinstance(provs, dict):
                    provs = {}
                provs["openai-compatible"] = {
                    "apiKeyEnv": "OPENAI_COMPATIBLE_API_KEY",
                    "api": "openai-completions",
                    "baseURL": base_url,
                    "models": model_list,
                }
                cfg["providers"] = provs

            _upsert_patch("agent-default-model", "@deepseek-ai/dsh-agent-default-model", _build_default)
            _upsert_patch("llm-pi-ai", "@deepseek-ai/dsh-llm-pi-ai", _build_pi_ai)
            patch_txt = yaml.safe_dump(items, allow_unicode=True, sort_keys=False)
            _atomic_write_text(patch_path, patch_txt, mode=0o600)

            creds_doc: dict = {}
            if creds_path.exists():
                loaded_c = yaml.safe_load(creds_path.read_text(encoding="utf-8"))
                if isinstance(loaded_c, dict):
                    creds_doc = loaded_c
            creds_doc.setdefault("version", 1)
            if not isinstance(creds_doc.get("records"), dict):
                creds_doc["records"] = {}
            refs = creds_doc.get("refs")
            if not isinstance(refs, dict):
                refs = {}
            refs["OPENAI_COMPATIBLE_API_KEY"] = api_key
            creds_doc["refs"] = refs
            _atomic_write_text(creds_path, yaml.safe_dump(creds_doc, allow_unicode=True, sort_keys=False), mode=0o600)
            return {
                "id": client_id,
                "ok": True,
                "message": f"已写入 {patch_path} 与 0600 凭据文件 {creds_path}",
            }

        if client_id == "zcode":
            cfg_path = paths[0]
            self._snapshot_if_needed(client_id, paths, meta)
            doc = _read_json_dict(cfg_path)
            doc.setdefault("schemaVersion", 1)
            cfg = doc.get("config")
            if not isinstance(cfg, dict):
                cfg = {}
            pcr = cfg.get("providerConfigRules")
            if not isinstance(pcr, dict):
                pcr = {}
            old_rules = [
                r
                for r in (pcr.get("providerRules") or [])
                if not (isinstance(r, dict) and r.get("providerId") == "hfut-ai")
            ]
            old_rules.insert(
                0,
                {
                    "providerId": "hfut-ai",
                    "providerName": "HFUT AI",
                    "config": {
                        "group": "standard-personal",
                        "access": {"type": "api-key", "apiKey": api_key},
                        "api": {"type": "openai-chat-completions", "baseUrl": base_url},
                        "personalModelIds": list(HFUT_MODELS),
                    },
                },
            )
            pcr["providerRules"] = old_rules
            cfg["providerConfigRules"] = pcr
            if not isinstance(cfg.get("modelConfigRules"), dict):
                cfg["modelConfigRules"] = {"providerModelRules": [], "manualProviderModelRules": []}
            cfg["defaultModelSelection"] = {"providerId": "hfut-ai", "modelId": default_model}
            doc["config"] = cfg
            _atomic_write_text(cfg_path, json.dumps(doc, ensure_ascii=False, indent=2) + "\n", mode=0o600)
            return {
                "id": client_id,
                "ok": True,
                "message": f"已写入 {cfg_path}（默认模型 {default_model}）",
            }

        if client_id == "workbuddy":
            cfg_path = paths[0]
            self._snapshot_if_needed(client_id, paths, meta)
            doc = _read_json_dict(cfg_path)
            chat_url = f"{base_url.rstrip('/')}/chat/completions"
            old_models = [
                m
                for m in (doc.get("models") or [])
                if not (
                    isinstance(m, dict)
                    and (m.get("vendor") == "HFUT AI" or str(m.get("id", "")).startswith("hfut:") or m.get("id") in HFUT_MODELS)
                )
            ]
            ordered_models = [default_model] + [m for m in HFUT_MODELS if m != default_model]
            hfut_models = [
                {
                    "id": m,
                    "name": m,
                    "vendor": "HFUT AI",
                    "url": chat_url,
                    "apiKey": api_key,
                    "maxInputTokens": 128000,
                    "maxOutputTokens": 16384,
                    "supportsToolCall": True,
                    "supportsImages": True,
                    "supportsReasoning": True,
                }
                for m in ordered_models
            ]
            doc["models"] = hfut_models + old_models
            old_avail = [a for a in (doc.get("availableModels") or []) if a not in ordered_models]
            doc["availableModels"] = list(ordered_models) + old_avail
            _atomic_write_text(cfg_path, json.dumps(doc, ensure_ascii=False, indent=2) + "\n", mode=0o600)
            return {
                "id": client_id,
                "ok": True,
                "message": f"已写入 {cfg_path}（WorkBuddy 自动热重载生效）",
            }

        if client_id == "antigravity":
            prism_path = paths[0]
            if not (prism_path.exists() or prism_path.parent.exists()):
                return {
                    "id": client_id,
                    "ok": True,
                    "skipped": True,
                    "message": "Antigravity IDE 主程序仅支持 Google OAuth 授权，无本地第三方 Key 主模型文件；且未检测到 obsidian-prism 插件，已跳过。",
                }
            self._snapshot_if_needed(client_id, paths, meta)
            doc = _read_json_dict(prism_path)
            if not doc:
                doc = {
                    "version": 1,
                    "profiles": [],
                    "bindings": {
                        "thought": {"mode": "machine", "profileId": "", "modelOverride": ""},
                        "suggester": {"enabled": False, "profileId": "", "modelOverride": ""},
                        "promptEnhancer": {"enabled": False, "profileId": "", "modelOverride": ""},
                    },
                }
            doc.setdefault("version", 1)
            old_profiles = [
                p
                for p in (doc.get("profiles") or [])
                if not (isinstance(p, dict) and p.get("id") == "hfut-ai")
            ]
            old_profiles.insert(
                0,
                {
                    "id": "hfut-ai",
                    "name": "HFUT AI",
                    "protocol": "openai-compat",
                    "baseUrl": base_url,
                    "apiKey": api_key,
                    "defaultModel": default_model,
                    "timeoutMs": 60000,
                    "useProxy": False,
                    "allowInsecureHttp": True,
                    "enabled": True,
                    "lastUsedAt": 0,
                    "updatedAt": int(time.time() * 1000),
                },
            )
            doc["profiles"] = old_profiles
            _atomic_write_text(prism_path, json.dumps(doc, ensure_ascii=False, indent=2) + "\n", mode=0o600)
            return {
                "id": client_id,
                "ok": True,
                "message": (
                    f"已将 HFUT AI BYOK 配置写入 obsidian-prism ({prism_path})；"
                    "注意 Antigravity IDE 本体主模型仍使用 Google 登录认证。"
                ),
            }

        if client_id == "cherry_studio":
            payload, deeplink = build_cherry_studio_deeplink(api_key=api_key, base_url=base_url)
            self._snapshot_if_needed(client_id, [], meta)
            launched = False
            launch_info = "未主动唤起（请点击深链或复制手动参数）"
            if launch_external:
                launched, launch_info = _launch_uri(deeplink)
            return {
                "id": client_id,
                "ok": True,
                "deeplink": deeplink,
                "manual_payload": {
                    "provider_type": payload["type"],
                    "name": payload["name"],
                    "base_url": payload["baseUrl"],
                    "models": list(HFUT_MODELS),
                },
                "launched": launched,
                "message": (
                    f"已{'唤起 Cherry Studio 导入确认弹窗' if launched else '生成 Cherry Studio 官方深链'}（{launch_info}）。"
                ),
            }

        raise ValueError(f"未知客户端: {client_id}")

    def restore_clients(self, client_ids: Optional[list[str]] = None) -> dict:
        selected_ids = list(dict.fromkeys(client_ids if client_ids else list(ALL_CLIENT_IDS)))
        results: list[dict] = []
        for cid in selected_ids:
            bpath = self._backup_file(cid)
            if not bpath.exists():
                results.append({"id": cid, "ok": False, "skipped": True, "error": "未找到此前的一键配置备份记录"})
                continue
            try:
                snap = _read_json_dict(bpath)
                if cid == "cherry_studio":
                    bpath.unlink(missing_ok=True)
                    results.append(
                        {
                            "id": cid,
                            "ok": True,
                            "message": "已清除 Cherry Studio 导入记录；如需删除提供商，请在 Cherry Studio 设置中移除「HFUT AI」。",
                        }
                    )
                    continue

                restored_paths: list[str] = []
                for entry in snap.get("files") or []:
                    p = Path(entry["path"])
                    if entry.get("existed"):
                        raw = base64.b64decode(entry.get("content_b64") or "")
                        _atomic_write_bytes(p, raw, mode=entry.get("mode"))
                        restored_paths.append(f"已恢复 {p}")
                    else:
                        if p.exists():
                            p.unlink(missing_ok=True)
                            restored_paths.append(f"已移除新建文件 {p}")
                        else:
                            restored_paths.append(f"原文件不存在，无需恢复 ({p})")

                bpath.unlink(missing_ok=True)
                results.append({"id": cid, "ok": True, "message": "；".join(restored_paths)})
            except Exception as exc:
                results.append({"id": cid, "ok": False, "error": f"恢复失败: {exc}"})

        return {
            "ok": any(r.get("ok") for r in results),
            "results": results,
            "clients": self.detect_clients()["clients"],
        }


def open_client_config_dialog(
    parent,
    *,
    backup_dir: Path,
    endpoint_options: list[tuple[str, str]],
    initial_api_key: str = "",
    on_api_key_used=None,
    log_cb=None,
    responsive_entry_binder=None,
) -> None:
    """打开跨平台 AI 客户端一键配置弹窗（支持修改写入、自动备份与一键恢复原配置）。"""
    import threading
    import tkinter as tk
    from tkinter import messagebox, scrolledtext, ttk

    existing = getattr(parent, "_client_cfg_win", None)
    if existing is not None:
        try:
            if existing.winfo_exists():
                existing.deiconify()
                existing.lift()
                existing.focus_force()
                return
        except Exception:
            pass

    cfg = ClientConfigurator(backup_dir=backup_dir)
    win = tk.Toplevel(parent)
    parent._client_cfg_win = win
    win.title("一键配置 AI 客户端 · 修改与备份恢复")
    win.geometry("840x700")
    win.minsize(720, 600)

    ui_font = "PingFang SC" if sys.platform == "darwin" else ("Microsoft YaHei UI" if sys.platform == "win32" else "Sans")
    mono_font = "Menlo" if sys.platform == "darwin" else ("Consolas" if sys.platform == "win32" else "Monospace")

    root_frm = ttk.Frame(win, padding=14)
    root_frm.pack(fill=tk.BOTH, expand=True)

    # 1. API Key 与接入端点参数
    top_box = ttk.LabelFrame(root_frm, text="1. 输入学校 AI 平台 API Key 并选择接入地址", padding=10)
    top_box.pack(fill=tk.X, pady=(0, 8))

    r1 = ttk.Frame(top_box)
    r1.pack(fill=tk.X, pady=(0, 6))
    ttk.Label(r1, text="API Key (sk-...)：", width=16).pack(side=tk.LEFT)
    var_key = tk.StringVar(value=initial_api_key)
    ent_key = ttk.Entry(r1, textvariable=var_key, show="*")
    ent_key.pack(side=tk.LEFT, fill=tk.X, expand=True, padx=(4, 8))
    if responsive_entry_binder:
        responsive_entry_binder(ent_key)
    var_show = tk.BooleanVar(value=False)

    def _toggle_show():
        ent_key.configure(show="" if var_show.get() else "*")

    ttk.Checkbutton(r1, text="显示", variable=var_show, command=_toggle_show).pack(side=tk.LEFT)

    r2 = ttk.Frame(top_box)
    r2.pack(fill=tk.X)
    ttk.Label(r2, text="接入地址 (Base URL)：", width=16).pack(side=tk.LEFT)
    ep_labels = [f"{lbl}  |  {url}" for lbl, url in endpoint_options]
    ep_map = {f"{lbl}  |  {url}": url for lbl, url in endpoint_options}
    var_ep = tk.StringVar(value=ep_labels[0] if ep_labels else "http://127.0.0.1:8790/v1")
    cb_ep = ttk.Combobox(r2, textvariable=var_ep, values=ep_labels, width=42)
    cb_ep.pack(side=tk.LEFT, fill=tk.X, expand=True, padx=(4, 12))

    ttk.Label(r2, text="默认模型：").pack(side=tk.LEFT)
    var_model = tk.StringVar(value=DEFAULT_MODEL)
    cb_model = ttk.Combobox(r2, textvariable=var_model, values=list(HFUT_MODELS), state="readonly", width=20)
    cb_model.pack(side=tk.LEFT, padx=(4, 0))

    # 2. 7 款客户端列表与实时状态
    cli_box = ttk.LabelFrame(root_frm, text="2. 勾选目标客户端（写入前自动保留原文件快照，支持随时无损恢复）", padding=10)
    cli_box.pack(fill=tk.X, pady=(0, 8))

    quick_bar = ttk.Frame(cli_box)
    quick_bar.pack(fill=tk.X, pady=(0, 6))

    var_checks: dict[str, tk.BooleanVar] = {}
    badge_vars: dict[str, tk.StringVar] = {}
    latest_clients: dict[str, dict] = {}
    latest_cherry_deeplink = {"uri": ""}

    for idx, cdef in enumerate(CLIENT_DEFS):
        cid = cdef["id"]
        var_checks[cid] = tk.BooleanVar(value=(cid != "cherry_studio"))
        badge_vars[cid] = tk.StringVar(value="检测中...")
        row = ttk.Frame(cli_box)
        row.pack(fill=tk.X, pady=2)
        ttk.Checkbutton(row, text=cdef["name"], variable=var_checks[cid], width=24).pack(side=tk.LEFT)
        ttk.Label(row, textvariable=badge_vars[cid], font=(ui_font, 9), foreground="#0f766e").pack(side=tk.LEFT, fill=tk.X, expand=True)

    def _refresh_detection() -> None:
        info = cfg.detect_clients()
        for c in info["clients"]:
            cid = c["id"]
            latest_clients[cid] = c
            parts = [
                "已安装" if c["installed"] else "未检测到目录",
                f"已配置 ({c['current_base_url']})" if c["configured"] else "未接管 HFUT",
            ]
            if c["has_backup"]:
                parts.append("可恢复原配置")
            if cid == "antigravity" and c.get("note"):
                parts.append("含 Google 授权说明")
            badge_vars[cid].set(" · ".join(parts) + f"  [{c['config_hint']}]")

    def _select_all(only_installed: bool) -> None:
        for cid, var in var_checks.items():
            if only_installed:
                var.set(bool(latest_clients.get(cid, {}).get("installed")))
            else:
                var.set(True)

    ttk.Button(quick_bar, text="全选 7 款", command=lambda: _select_all(False)).pack(side=tk.LEFT, padx=(0, 6))
    ttk.Button(quick_bar, text="仅选已安装/已有目录", command=lambda: _select_all(True)).pack(side=tk.LEFT, padx=(0, 6))
    ttk.Button(quick_bar, text="刷新检测状态", command=_refresh_detection).pack(side=tk.LEFT)

    # 3. 执行按钮行
    act_bar = ttk.Frame(root_frm)
    act_bar.pack(fill=tk.X, pady=(0, 8))
    btn_apply = ttk.Button(act_bar, text="⚡ 一键写入选中配置（先自动备份）")
    btn_apply.pack(side=tk.LEFT, fill=tk.X, expand=True, padx=(0, 6))
    btn_restore = ttk.Button(act_bar, text="↩ 一键恢复原配置")
    btn_restore.pack(side=tk.LEFT, padx=(0, 6))
    btn_cherry = ttk.Button(act_bar, text="复制 Cherry 深链", state=tk.DISABLED)
    btn_cherry.pack(side=tk.LEFT, padx=(0, 6))
    ttk.Button(act_bar, text="关闭", command=win.destroy).pack(side=tk.LEFT)

    def _append_out(text: str) -> None:
        out_txt.configure(state=tk.NORMAL)
        out_txt.insert(tk.END, text + "\n")
        out_txt.see(tk.END)
        out_txt.configure(state=tk.DISABLED)

    def _copy_cherry() -> None:
        uri = latest_cherry_deeplink["uri"]
        if not uri:
            return
        win.clipboard_clear()
        win.clipboard_append(uri)
        _append_out("[Cherry Studio] 已复制 cherrystudio:// 深链，可粘贴到浏览器地址栏打开完成导入。")

    btn_cherry.configure(command=_copy_cherry)

    # 4. 结果日志窗
    log_frm = ttk.LabelFrame(root_frm, text="执行结果与路径说明", padding=6)
    log_frm.pack(fill=tk.BOTH, expand=True)
    out_txt = scrolledtext.ScrolledText(
        log_frm,
        height=9,
        state=tk.DISABLED,
        font=(mono_font, 10),
        bg="#0f172a",
        fg="#e2e8f0",
        relief=tk.FLAT,
        padx=8,
        pady=8,
    )
    out_txt.pack(fill=tk.BOTH, expand=True)

    def _selected_ids() -> list[str]:
        return [cid for cid, var in var_checks.items() if var.get()]

    def _resolve_base_url() -> str:
        raw = var_ep.get().strip()
        if raw in ep_map:
            return ep_map[raw]
        if "  |  " in raw:
            return raw.split("  |  ", 1)[1].strip()
        return raw

    def _run_apply() -> None:
        key = var_key.get().strip()
        if not key:
            messagebox.showwarning("一键配置 AI 客户端", "请先输入学校的 API Key（如 sk-...）。", parent=win)
            return
        sel = _selected_ids()
        if not sel:
            messagebox.showwarning("一键配置 AI 客户端", "请至少勾选 1 个客户端。", parent=win)
            return
        base_url = _resolve_base_url()
        model = var_model.get().strip() or DEFAULT_MODEL
        if on_api_key_used:
            on_api_key_used(key)
        btn_apply.configure(state=tk.DISABLED)
        btn_restore.configure(state=tk.DISABLED)
        _append_out(f"--- 开始一键配置（端点: {base_url}，默认模型: {model}）---")

        def _worker():
            try:
                res = cfg.configure_clients(
                    api_key=key,
                    base_url=base_url,
                    client_ids=sel,
                    default_model=model,
                    launch_external=True,
                )
            except Exception as exc:
                res = {"ok": False, "error": str(exc), "results": []}

            def _done():
                btn_apply.configure(state=tk.NORMAL)
                btn_restore.configure(state=tk.NORMAL)
                if res.get("error"):
                    _append_out(f"❌ 配置失败: {res['error']}")
                    return
                for item in res.get("results") or []:
                    mark = "✅" if item.get("ok") else "❌"
                    msg = item.get("message") or item.get("error") or ""
                    _append_out(f"{mark} [{item['id']}] {msg}")
                    if log_cb:
                        log_cb(f"[客户端配置] {item['id']}: {msg}")
                    if item.get("id") == "cherry_studio" and item.get("deeplink"):
                        latest_cherry_deeplink["uri"] = item["deeplink"]
                        btn_cherry.configure(state=tk.NORMAL)
                _refresh_detection()

            if win.winfo_exists():
                win.after(0, _done)

        threading.Thread(target=_worker, daemon=True).start()

    def _run_restore() -> None:
        sel = _selected_ids()
        if not sel:
            messagebox.showwarning("恢复原配置", "请先勾选需要恢复原配置的客户端。", parent=win)
            return
        if not messagebox.askyesno(
            "确认恢复原配置",
            "将从自动备份恢复选中客户端写入前的原始文件（新建的配置文件会被移除）。确认继续？",
            parent=win,
        ):
            return
        btn_apply.configure(state=tk.DISABLED)
        btn_restore.configure(state=tk.DISABLED)
        _append_out("--- 开始恢复选中客户端原始配置 ---")

        def _worker():
            res = cfg.restore_clients(client_ids=sel)

            def _done():
                btn_apply.configure(state=tk.NORMAL)
                btn_restore.configure(state=tk.NORMAL)
                for item in res.get("results") or []:
                    mark = "↩ ✅" if item.get("ok") else ("⏭" if item.get("skipped") else "❌")
                    msg = item.get("message") or item.get("error") or ""
                    _append_out(f"{mark} [{item['id']}] {msg}")
                    if log_cb:
                        log_cb(f"[恢复配置] {item['id']}: {msg}")
                _refresh_detection()

            if win.winfo_exists():
                win.after(0, _done)

        threading.Thread(target=_worker, daemon=True).start()

    btn_apply.configure(command=_run_apply)
    btn_restore.configure(command=_run_restore)
    _refresh_detection()
    _append_out("提示：Antigravity IDE 官方本体仅使用 Google 账号登录；若安装过 obsidian-prism 插件，会同步写入其 llm-profiles.json。")

