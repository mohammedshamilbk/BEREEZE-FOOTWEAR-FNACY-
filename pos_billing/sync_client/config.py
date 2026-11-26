# pos_billing/sync_client/config.py
"""
Configuration loader for the branch sync client.

Reads settings from config/sync_config.json and environment variables.
Environment variables take precedence so tests and branch deployments can
override settings without editing files.
"""

from __future__ import annotations

import json
import os
import socket
from dataclasses import asdict, dataclass
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent.parent
CONFIG_DIR = BASE_DIR / "config"
SYNC_CONFIG_PATH = CONFIG_DIR / "sync_config.json"


@dataclass
class SyncConfig:
    enabled: bool = False
    central_url: str = ""
    branch_code: str = "BR-001"
    branch_name: str = "Main Branch"
    device_name: str = ""
    api_key: str = ""
    sync_interval_seconds: int = 15
    batch_size: int = 50
    request_timeout_seconds: int = 10
    base_backoff_seconds: int = 5
    max_backoff_seconds: int = 300

    def is_configured(self) -> bool:
        return bool(self.enabled and self.central_url.strip() and self.api_key.strip() and self.branch_code.strip())


def load_sync_config(config_path: Path | None = None) -> SyncConfig:
    """Load sync configuration from JSON file + environment overrides."""
    path = config_path or SYNC_CONFIG_PATH
    data: dict = {}
    if path.exists():
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except Exception:
            data = {}

    default_device = socket.gethostname() or "pos-terminal-1"

    enabled_raw = os.getenv("POS_SYNC_ENABLED")
    if enabled_raw is not None:
        enabled = enabled_raw.strip().lower() in ("1", "true", "yes", "on")
    else:
        enabled = bool(data.get("enabled", False))

    return SyncConfig(
        enabled=enabled,
        central_url=os.getenv("POS_CENTRAL_URL", data.get("central_url", "")).rstrip("/"),
        branch_code=os.getenv("POS_BRANCH_CODE", data.get("branch_code", "BR-001")).strip() or "BR-001",
        branch_name=os.getenv("POS_BRANCH_NAME", data.get("branch_name", "Main Branch")).strip() or "Main Branch",
        device_name=os.getenv("POS_DEVICE_NAME", data.get("device_name", default_device)).strip() or default_device,
        api_key=os.getenv("POS_API_KEY", data.get("api_key", "")).strip(),
        sync_interval_seconds=max(3, int(os.getenv("POS_SYNC_INTERVAL", data.get("sync_interval_seconds", 15)))),
        batch_size=max(1, min(200, int(os.getenv("POS_SYNC_BATCH_SIZE", data.get("batch_size", 50))))),
        request_timeout_seconds=max(2, int(os.getenv("POS_SYNC_TIMEOUT", data.get("request_timeout_seconds", 10)))),
        base_backoff_seconds=max(1, int(os.getenv("POS_SYNC_BASE_BACKOFF", data.get("base_backoff_seconds", 5)))),
        max_backoff_seconds=max(10, int(os.getenv("POS_SYNC_MAX_BACKOFF", data.get("max_backoff_seconds", 300)))),
    )


def save_sync_config(cfg: SyncConfig, config_path: Path | None = None) -> Path:
    """Persist sync configuration to JSON cleanly."""
    path = config_path or SYNC_CONFIG_PATH
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(asdict(cfg), indent=2), encoding="utf-8")
    return path
