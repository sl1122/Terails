from __future__ import annotations

import json
import os
import re
from dataclasses import dataclass, field, asdict
from pathlib import Path
from typing import Any


import sys

if getattr(sys, "frozen", False):
    PROJECT_ROOT = Path(sys.executable).resolve().parent
else:
    PROJECT_ROOT = Path(__file__).resolve().parent.parent
STATE_DIR = Path.home() / ".terails"
CONFIG_PATH = STATE_DIR / "config.json"


PROVIDER_PRESETS: list[dict[str, Any]] = [
    {
        "id": "deepseek",
        "name": "DeepSeek",
        "base_url": "https://api.deepseek.com/v1",
        "models": ["deepseek-chat", "deepseek-reasoner"],
        "env_key": "DEEPSEEK_API_KEY",
    },
    {
        "id": "openai",
        "name": "OpenAI",
        "base_url": "https://api.openai.com/v1",
        "models": ["gpt-4.1-mini", "gpt-4.1", "o4-mini"],
        "env_key": "OPENAI_API_KEY",
    },
    {
        "id": "gemini",
        "name": "Google Gemini",
        "base_url": "https://generativelanguage.googleapis.com/v1beta/openai/",
        "models": ["gemini-2.5-flash", "gemini-2.5-pro"],
        "env_key": "GEMINI_API_KEY",
    },
    {
        "id": "siliconflow",
        "name": "硅基流动 SiliconFlow",
        "base_url": "https://api.siliconflow.cn/v1",
        "models": ["Qwen/Qwen2.5-72B-Instruct", "deepseek-ai/DeepSeek-V3"],
        "env_key": "SILICONFLOW_API_KEY",
    },
    {
        "id": "dashscope",
        "name": "阿里云百炼 DashScope",
        "base_url": "https://dashscope.aliyuncs.com/compatible-mode/v1",
        "models": ["qwen-max", "qwen-plus"],
        "env_key": "DASHSCOPE_API_KEY",
    },
    {
        "id": "openrouter",
        "name": "OpenRouter",
        "base_url": "https://openrouter.ai/api/v1",
        "models": ["anthropic/claude-3.7-sonnet", "google/gemini-2.5-pro"],
        "env_key": "OPENROUTER_API_KEY",
    },
    {
        "id": "ollama",
        "name": "Ollama (本地模型)",
        "base_url": "http://127.0.0.1:11434/v1",
        "models": ["qwen2.5:14b", "deepseek-r1:14b"],
        "env_key": "",
    },
    {
        "id": "custom",
        "name": "自定义 OpenAI 兼容接口",
        "base_url": "",
        "models": [],
        "env_key": "TERAILS_API_KEY",
    },
]


@dataclass
class ProviderEntry:
    id: str
    name: str
    base_url: str
    model: str
    api_key: str = ""

    def to_public(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "name": self.name,
            "base_url": self.base_url,
            "model": self.model,
            "has_key": bool(self.api_key) or self.id == "ollama",
        }


@dataclass
class TerailsConfig:
    last_workspace: str = ""
    output_root: str = field(default_factory=lambda: str(STATE_DIR / "outputs"))
    theme: str = "dark"
    active_provider_id: str = "deepseek"
    providers: list[dict[str, Any]] = field(default_factory=list)
    default_author_info: str = ""
    auto_attach_author: bool = False

    def ensure_defaults(self) -> None:
        if not self.providers:
            self.providers = [
                asdict(
                    ProviderEntry(
                        id=p["id"],
                        name=p["name"],
                        base_url=p["base_url"],
                        model=(p["models"][0] if p["models"] else ""),
                        api_key="",
                    )
                )
                for p in PROVIDER_PRESETS[:4]
            ]

    def get_active_provider(self) -> ProviderEntry:
        self.ensure_defaults()
        for raw in self.providers:
            if raw.get("id") == self.active_provider_id:
                return ProviderEntry(**raw)
        return ProviderEntry(**self.providers[0])

    def effective_api_key(self) -> str:
        active = self.get_active_provider()
        if active.api_key.strip():
            return active.api_key.strip()
        if active.id == "ollama":
            return "ollama"
        for p in PROVIDER_PRESETS:
            if p["id"] == active.id and p["env_key"]:
                val = os.environ.get(p["env_key"], "").strip()
                if val:
                    return val
        return os.environ.get("TERAILS_API_KEY", "").strip()

    @property
    def llm_base_url(self) -> str:
        return self.get_active_provider().base_url

    @property
    def llm_model(self) -> str:
        return self.get_active_provider().model

    def to_public_dict(self) -> dict[str, Any]:
        self.ensure_defaults()
        active = self.get_active_provider()
        return {
            "last_workspace": self.last_workspace,
            "output_root": self.output_root,
            "default_author_info": self.default_author_info,
            "auto_attach_author": bool(self.auto_attach_author),
            "theme": self.theme,
            "active_provider_id": active.id,
            "active_model": active.model,
            "active_base_url": active.base_url,
            "has_api_key": bool(self.effective_api_key()),
            "providers": [ProviderEntry(**raw).to_public() for raw in self.providers],
            "presets": PROVIDER_PRESETS,
        }


def _config_file() -> Path:
    override = os.environ.get("TERAILS_CONFIG_PATH")
    return Path(override) if override else CONFIG_PATH


def load_config() -> TerailsConfig:
    cfg = TerailsConfig()
    path = _config_file()
    if not os.environ.get("TERAILS_CONFIG_PATH") and not path.exists():
        legacy = Path.home() / ".meridian" / "config.json"
        if legacy.exists():
            try:
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text(legacy.read_text(encoding="utf-8"), encoding="utf-8")
            except OSError:
                pass
    if path.exists():
        try:
            raw = json.loads(path.read_text(encoding="utf-8"))
            for k in ("last_workspace", "output_root", "theme", "active_provider_id", "providers", "default_author_info", "auto_attach_author"):
                if k in raw:
                    setattr(cfg, k, raw[k])
        except (OSError, json.JSONDecodeError):
            pass
    cfg.ensure_defaults()
    # 运行时自动感知系统环境变量中的 API Key（免手工重复填 Key，且不落盘覆盖用户配置）
    if not os.environ.get("TERAILS_CONFIG_PATH"):
        preset_env = {p["id"]: p.get("env_key", "") for p in PROVIDER_PRESETS}
        for raw in cfg.providers:
            if not raw.get("api_key"):
                ek = preset_env.get(raw.get("id", ""), "")
                if ek and os.environ.get(ek, "").strip():
                    raw["api_key"] = os.environ[ek].strip()
    return cfg


def save_config(cfg: TerailsConfig) -> TerailsConfig:
    cfg.ensure_defaults()
    path = _config_file()
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(asdict(cfg), ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(tmp, path)
    return cfg


def upsert_provider(
    provider_id: str,
    name: str,
    base_url: str,
    model: str,
    api_key: str = "",
    activate: bool = True,
) -> TerailsConfig:
    cfg = load_config()
    found = False
    for raw in cfg.providers:
        if raw.get("id") == provider_id:
            if name:
                raw["name"] = name
            if base_url:
                raw["base_url"] = base_url.strip()
            if model:
                raw["model"] = model.strip()
            if api_key.strip():
                raw["api_key"] = api_key.strip()
            found = True
            break
    if not found:
        cfg.providers.append(
            asdict(ProviderEntry(provider_id, name or provider_id, base_url.strip(), model.strip(), api_key.strip()))
        )
    if activate:
        cfg.active_provider_id = provider_id
    return save_config(cfg)


def import_providers_from_env() -> dict[str, Any]:
    """一键从本机系统环境变量导入已配置的各大模型 API Key。"""
    cfg = load_config()
    imported: list[str] = []
    for preset in PROVIDER_PRESETS:
        env_key = preset.get("env_key") or ""
        if not env_key:
            continue
        val = os.environ.get(env_key, "").strip()
        if val:
            upsert_provider(
                preset["id"],
                preset["name"],
                preset["base_url"],
                preset["models"][0] if preset["models"] else "",
                api_key=val,
                activate=False,
            )
            imported.append(preset["name"])
    return {"ok": True, "imported": imported, "config": load_config().to_public_dict()}


def import_providers_from_text(raw_text: str) -> dict[str, Any]:
    """支持一键粘贴 JSON 或 .env 文本批量导入多家模型 API 配置。"""
    text = (raw_text or "").strip()
    if not text:
        raise ValueError("导入内容不能为空。")

    imported: list[str] = []
    # 1. 尝试 JSON 格式（支持单个对象或 {"providers": [...]} 或列表）
    if text.startswith("{") or text.startswith("["):
        data = json.loads(text)
        entries = data.get("providers", [data]) if isinstance(data, dict) else data
        for idx, item in enumerate(entries):
            if not isinstance(item, dict):
                continue
            pid = str(item.get("id") or item.get("provider") or f"imported_{idx + 1}").lower()
            name = str(item.get("name") or pid)
            base_url = str(item.get("base_url") or item.get("baseUrl") or item.get("url") or "")
            model = str(item.get("model") or "")
            key = str(item.get("api_key") or item.get("apiKey") or item.get("key") or "")
            if base_url or key:
                upsert_provider(pid, name, base_url, model, key, activate=(idx == 0))
                imported.append(name)
        return {"ok": True, "imported": imported, "config": load_config().to_public_dict()}

    # 2. 尝试 .env 键值对格式（如 DEEPSEEK_API_KEY=sk-xxx）
    env_pairs: dict[str, str] = {}
    for line in text.splitlines():
        m = re.match(r"^\s*(?:export\s+)?([A-Za-z0-9_]+)\s*=\s*['\"]?([^'\"\r\n]+)['\"]?\s*$", line)
        if m:
            env_pairs[m.group(1).upper()] = m.group(2).strip()

    for preset in PROVIDER_PRESETS:
        ek = preset.get("env_key") or ""
        if ek and ek in env_pairs:
            upsert_provider(
                preset["id"],
                preset["name"],
                preset["base_url"],
                preset["models"][0] if preset["models"] else "",
                api_key=env_pairs[ek],
                activate=(len(imported) == 0),
            )
            imported.append(preset["name"])

    if not imported:
        raise ValueError("未能从文本中识别出标准 JSON 或常见 *_API_KEY=.env 格式。")
    return {"ok": True, "imported": imported, "config": load_config().to_public_dict()}
