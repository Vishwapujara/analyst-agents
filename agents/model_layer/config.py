"""Read config/models.yaml and work out the settings for one agent."""

import os
from dataclasses import dataclass, field
from functools import cache
from pathlib import Path

import yaml
from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parents[2]
CONFIG_PATH = ROOT / "config" / "models.yaml"

load_dotenv(ROOT / ".env")  # API keys live in .env (git-ignored), never in code


class ConfigError(Exception):
    """The model config is wrong or incomplete. Not retryable: fix the config."""


@dataclass(frozen=True)
class ModelSettings:
    agent: str
    profile: str
    provider: str
    model: str
    base_url: str
    api_key: str
    reasoning_style: str | None      # how this provider takes reasoning effort
    reasoning_effort: str | None
    max_tokens: int | None
    timeout_s: float
    provider_order: tuple[str, ...] = ()
    price_input: float = 0.0         # USD per 1M tokens
    price_output: float = 0.0
    tokens_per_minute: int | None = None   # provider limit for this model, if any
    retry: dict = field(default_factory=dict)


@cache
def load_config(path: Path = CONFIG_PATH) -> dict:
    return yaml.safe_load(path.read_text())


def _model_info(cfg: dict, provider: str, model: str) -> dict:
    info = cfg.get("models", {}).get(f"{provider}/{model}")
    if info is None:
        raise ConfigError(f"{provider}/{model} is not listed under 'models' in config/models.yaml "
                          "(add its prices and whether it supports reasoning)")
    return info


def resolve(agent: str, profile: str | None = None, cfg: dict | None = None) -> ModelSettings:
    """Settings for `agent` under `profile` (or MODEL_PROFILE, or the default)."""
    cfg = cfg or load_config()
    profile = profile or os.environ.get("MODEL_PROFILE") or cfg["default_profile"]
    if profile not in cfg["profiles"]:
        raise ConfigError(f"unknown profile '{profile}'; choose one of {sorted(cfg['profiles'])}")

    agent_cfg = cfg.get("agents", {}).get(agent)
    if agent_cfg is None:
        raise ConfigError(f"unknown agent '{agent}'; add it under 'agents' in config/models.yaml")

    choice = dict(cfg["profiles"][profile]["default"])
    choice.update(cfg["profiles"][profile].get(agent, {}))
    choice.update(agent_cfg.get("profiles", {}).get(profile, {}))
    provider, model = choice["provider"], choice["model"]

    prov = cfg["providers"].get(provider)
    if prov is None:
        raise ConfigError(f"unknown provider '{provider}'")

    key_env = prov.get("api_key_env")
    if key_env:
        api_key = os.environ.get(key_env, "")
        if not api_key:
            raise ConfigError(f"{provider} needs an API key: set {key_env} in .env")
    else:
        api_key = "not-needed"   # the client library insists on some value

    order = tuple(prov.get("provider_order") or ())
    if provider == "openrouter" and not order:
        raise ConfigError("pin an upstream provider: set providers.openrouter.provider_order "
                          "in config/models.yaml (evals must use one host)")

    info = _model_info(cfg, provider, model)
    supports_reasoning = bool(info.get("reasoning", False))
    return ModelSettings(
        agent=agent, profile=profile, provider=provider, model=model,
        base_url=prov["base_url"], api_key=api_key,
        reasoning_style=prov.get("reasoning") if supports_reasoning else None,
        reasoning_effort=agent_cfg.get("reasoning_effort") if supports_reasoning else None,
        max_tokens=agent_cfg.get("max_tokens"),
        timeout_s=float(prov.get("timeout_s", 60)),
        provider_order=order,
        price_input=float(info["input"]), price_output=float(info["output"]),
        tokens_per_minute=info.get("tokens_per_minute"),
        retry=cfg.get("retry", {}),
    )
