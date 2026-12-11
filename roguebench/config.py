"""Configuration, provider definitions, and benchmark suite settings for RogueBench."""

from __future__ import annotations

import json
import os
from dataclasses import dataclass, field
from pathlib import Path


ROOT_DIR = Path(__file__).resolve().parent.parent
RUNTIME_DIR = Path(os.environ.get("ROGUEBENCH_RUNTIME_DIR", str(ROOT_DIR / "runtime")))
DATA_DIR = Path(os.environ.get("ROGUEBENCH_DATA_DIR", str(ROOT_DIR / "data")))
BIN_DIR = RUNTIME_DIR / "bin"
SYSROOT_DIR = RUNTIME_DIR / "sysroot"
GAMES_DIR = RUNTIME_DIR / "games"

DEFAULT_FLARE_URL = os.environ.get("ROGUEBENCH_LLM_URL", "").strip()
DEFAULT_LLMHUB_LITELLM_URL = os.environ.get(
    "LLMHUB_LITELLM_BASE_URL", "https://llm-hub.stonecat-avior.ts.net/v1"
).strip()
# The Flare presets talk straight to Flare's model server when ROGUEBENCH_LLM_URL points at it
# (local runs, no key). Elsewhere, such as on Railway, they go through the llm-hub LiteLLM
# gateway, which serves the same model and needs its key.
FLARE_BASE_URL = DEFAULT_FLARE_URL or DEFAULT_LLMHUB_LITELLM_URL
FLARE_API_KEY_ENV = "" if DEFAULT_FLARE_URL else "LLMHUB_LITELLM_API_KEY"

# The key proxy (keyproxy/, a Cloudflare Worker) holds these providers' keys so this server
# doesn't. With ROGUEBENCH_KEY_PROXY_URL and ROGUEBENCH_KEY_PROXY_TOKEN set, calls to these
# providers go through it and the env vars below never need to be set on the server.
KEY_PROXY_PROVIDERS: dict[str, tuple[str, str]] = {
    # env var that would otherwise hold the key: (provider name in the proxy, upstream base URL)
    "VENICE_API_KEY": ("venice", "https://api.venice.ai/api/v1"),
    "OPENROUTER_API_KEY": ("openrouter", "https://openrouter.ai/api/v1"),
    "OPENAI_API_KEY": ("openai", "https://api.openai.com/v1"),
    "ANTHROPIC_API_KEY": ("anthropic", "https://api.anthropic.com/v1"),
    "GEMINI_API_KEY": ("gemini", "https://generativelanguage.googleapis.com/v1beta/openai"),
    "FIREWORKS_API_KEY": ("fireworks", "https://api.fireworks.ai/inference/v1"),
}


def key_proxy() -> tuple[str, str] | None:
    """(url, token) of the key proxy, or None when it isn't configured."""
    url = os.environ.get("ROGUEBENCH_KEY_PROXY_URL", "").strip().rstrip("/")
    token = os.environ.get("ROGUEBENCH_KEY_PROXY_TOKEN", "").strip()
    return (url, token) if url and token else None


@dataclass
class ModelSpec:
    id: str
    label: str
    provider: str  # "openai_compat" | "flare" | "venice" | "anthropic" | "gemini"
    base_url: str
    model: str
    api_key_env: str = ""
    api_key_default: str = "not-needed"
    supports_vision: bool = False
    default_thinking: bool = False
    temperature: float = 0.5
    max_tokens: int = 1024

    def proxy_route(self) -> tuple[str, str] | None:
        """(base URL, token) when this model's calls go through the key proxy."""
        proxy = key_proxy()
        entry = KEY_PROXY_PROVIDERS.get(self.api_key_env)
        if not proxy or not entry or self.base_url.rstrip("/") != entry[1]:
            return None
        return f"{proxy[0]}/llm/{entry[0]}", proxy[1]

    def effective_base_url(self) -> str:
        route = self.proxy_route()
        return route[0] if route else self.base_url

    def resolve_api_key(self) -> str:
        route = self.proxy_route()
        if route:
            return route[1]
        if self.api_key_env:
            val = os.environ.get(self.api_key_env, "").strip()
            if val:
                return val
        return self.api_key_default

    def to_public_dict(self) -> dict:
        if self.proxy_route():
            available = True
        elif self.api_key_env:
            available = bool(self.base_url) and bool(os.environ.get(self.api_key_env, "").strip())
        else:
            available = bool(self.base_url)
        return {
            "id": self.id,
            "label": self.label,
            "provider": self.provider,
            "model": self.model,
            "supports_vision": self.supports_vision,
            "default_thinking": self.default_thinking,
            "available": available,
        }


MODEL_PRESETS: dict[str, ModelSpec] = {
    "llm-hub": ModelSpec(
        id="llm-hub",
        label="llm-hub LiteLLM (DeepSeek-V4.1-Flash, Fast)",
        provider="flare",
        base_url=DEFAULT_LLMHUB_LITELLM_URL,
        model="DeepSeek-V4.1-Flash",
        api_key_env="LLMHUB_LITELLM_API_KEY",
        supports_vision=True,
        default_thinking=False,
        temperature=0.5,
        max_tokens=768,
    ),
    "llm-hub-think": ModelSpec(
        id="llm-hub-think",
        label="llm-hub LiteLLM (DeepSeek-V4.1-Flash, Thinking)",
        provider="flare",
        base_url=DEFAULT_LLMHUB_LITELLM_URL,
        model="DeepSeek-V4.1-Flash",
        api_key_env="LLMHUB_LITELLM_API_KEY",
        supports_vision=True,
        default_thinking=True,
        temperature=0.6,
        max_tokens=6144,
    ),
    "venice": ModelSpec(
        id="venice",
        label="Venice AI (130+ Models)",
        provider="venice",
        base_url="https://api.venice.ai/api/v1",
        model="gemini-4-neon",
        api_key_env="VENICE_API_KEY",
        supports_vision=True,
        default_thinking=False,
        temperature=0.5,
        max_tokens=1024,
    ),
    "ds41-flash": ModelSpec(
        id="ds41-flash",
        label="DeepSeek-V4.1-Flash (Flare, Fast)",
        provider="flare",
        base_url=FLARE_BASE_URL,
        model="DeepSeek-V4.1-Flash",
        api_key_env=FLARE_API_KEY_ENV,
        supports_vision=True,
        default_thinking=False,
        temperature=0.5,
        max_tokens=768,
    ),
    "ds41-flash-think": ModelSpec(
        id="ds41-flash-think",
        label="DeepSeek-V4.1-Flash (Flare, Thinking)",
        provider="flare",
        base_url=FLARE_BASE_URL,
        model="DeepSeek-V4.1-Flash",
        api_key_env=FLARE_API_KEY_ENV,
        supports_vision=True,
        default_thinking=True,
        temperature=0.6,
        max_tokens=6144,
    ),
    "openrouter": ModelSpec(
        id="openrouter",
        label="OpenRouter (Any Model)",
        provider="openai_compat",
        base_url="https://openrouter.ai/api/v1",
        model="deepseek/deepseek-chat",
        api_key_env="OPENROUTER_API_KEY",
        supports_vision=True,
        default_thinking=False,
        temperature=0.5,
        max_tokens=1024,
    ),
    "openai": ModelSpec(
        id="openai",
        label="OpenAI API",
        provider="openai_compat",
        base_url="https://api.openai.com/v1",
        model="gpt-6.2-sol",
        api_key_env="OPENAI_API_KEY",
        supports_vision=True,
        default_thinking=False,
        temperature=0.5,
        max_tokens=1024,
    ),
    "anthropic": ModelSpec(
        id="anthropic",
        label="Anthropic Claude API",
        provider="anthropic",
        base_url="https://api.anthropic.com/v1",
        model="claude-sonnet-5-5",
        api_key_env="ANTHROPIC_API_KEY",
        supports_vision=True,
        default_thinking=False,
        temperature=0.5,
        max_tokens=1024,
    ),
    "gemini": ModelSpec(
        id="gemini",
        label="Google Gemini API",
        provider="gemini",
        base_url="https://generativelanguage.googleapis.com/v1beta/openai",
        model="gemini-3.8-flash",
        api_key_env="GEMINI_API_KEY",
        supports_vision=True,
        default_thinking=False,
        temperature=0.5,
        max_tokens=1024,
    ),
    "fireworks": ModelSpec(
        id="fireworks",
        label="Fireworks AI",
        provider="openai_compat",
        base_url="https://api.fireworks.ai/inference/v1",
        model="accounts/fireworks/models/deepseek-v3p1",
        api_key_env="FIREWORKS_API_KEY",
        supports_vision=False,
        default_thinking=False,
        temperature=0.5,
        max_tokens=1024,
    ),
}


def load_custom_models() -> dict[str, ModelSpec]:
    """Optionally merge custom models from models.json in repo root or data dir."""
    merged = dict(MODEL_PRESETS)
    for path in (ROOT_DIR / "models.json", DATA_DIR / "models.json"):
        if path.exists():
            try:
                raw = json.loads(path.read_text())
                for item in raw if isinstance(raw, list) else raw.get("models", []):
                    spec = ModelSpec(**item)
                    merged[spec.id] = spec
            except Exception:
                pass
    return merged


@dataclass
class RunConfig:
    game: str
    model_preset: str = "ds41-flash"
    model_override: str | None = None
    base_url_override: str | None = None
    provider_override: str | None = None
    api_key_env_override: str | None = None
    enable_thinking: bool | None = None
    vision: bool = False
    max_steps: int = 250
    seed: int | None = None
    character_name: str = "RogueBot"
    step_delay_ms: int = 60
    history_window: int = 16
    compact_every_turns: int = 0  # 0 = disabled (strictly token-threshold driven)
    compact_keep_recent: int = 32
    compact_token_threshold: int = 500_000
    agent_id: str | None = None
    agent_name: str | None = None
    auto_next_life: bool = False
    max_lives: int = 0  # 0 = unlimited when auto_next_life is True
    suite_id: str | None = None
    locked: bool = False
    extra: dict = field(default_factory=dict)
    observation: str | None = None
    image_scale: float = 1.0

    def __post_init__(self) -> None:
        if self.observation is None:
            self.observation = "hybrid" if self.vision else "text"
        if self.observation not in ("text", "image", "hybrid"):
            raise ValueError("Choose text, image or hybrid observation")
        if self.observation == "text" and (self.vision or self.image_scale != 1.0):
            raise ValueError("Image options require image or hybrid observation")
        self.vision = self.observation != "text"
        if not 0.5 <= self.image_scale <= 3.0:
            raise ValueError("Image scale must be between 0.5 and 3")
        if self.history_window < 0:
            raise ValueError("History window must be nonnegative")

    def resolve_model(self) -> ModelSpec:
        presets = load_custom_models()
        if self.model_preset not in presets:
            raise ValueError(f"Unknown model preset: {self.model_preset}")
        base = presets[self.model_preset]
        base_url = self.base_url_override or base.base_url
        provider = self.provider_override or base.provider
        if self.base_url_override and not self.provider_override:
            if ":8000" in base_url and ("127.0.0.1" in base_url or "llm-hub" in base_url):
                provider = "flare"
            elif "venice.ai" in base_url:
                provider = "venice"
            else:
                provider = "openai_compat"
        return ModelSpec(
            id=base.id,
            label=f"{self.model_override or base.model}" + (" [think]" if (base.default_thinking if self.enable_thinking is None else self.enable_thinking) else ""),
            provider=provider,
            base_url=base_url,
            model=self.model_override or base.model,
            api_key_env=self.api_key_env_override if self.api_key_env_override is not None else base.api_key_env,
            api_key_default=base.api_key_default,
            supports_vision=base.supports_vision,
            default_thinking=base.default_thinking if self.enable_thinking is None else self.enable_thinking,
            temperature=base.temperature,
            max_tokens=base.max_tokens,
        )
