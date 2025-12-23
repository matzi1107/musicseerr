"""Application configuration derived from environment variables."""
from __future__ import annotations

import os
from dataclasses import dataclass


@dataclass(frozen=True)
class AppConfig:
    lidarr_base_url: str
    lidarr_api_key: str


def _read_env(name: str) -> str:
    value = os.environ.get(name)
    if not value:
        raise RuntimeError(f"Environment variable {name} is required but was not provided.")
    return value


def load_config() -> AppConfig:
    """Load configuration from the environment, failing fast when absent."""
    return AppConfig(
        lidarr_base_url=_read_env("LIDARR_BASE_URL"),
        lidarr_api_key=_read_env("LIDARR_API_KEY"),
    )


APP_CONFIG = load_config()
