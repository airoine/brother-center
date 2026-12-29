"""Gestion de la configuration utilisateur persistante."""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any

CONFIG_DIR = Path(os.environ.get("XDG_CONFIG_HOME", Path.home() / ".config")) / "brother-center"
CONFIG_FILE = CONFIG_DIR / "config.json"

DEFAULT_SCAN_PROFILES: list[dict[str, Any]] = [
    {
        "id": "admin_gray",
        "name": "Document (200 DPI, Gray, A4)",
        "source": "flatbed",
        "mode": "gray",
        "dpi": 200,
        "page_format": "A4",
    },
    {
        "id": "color_doc",
        "name": "Color Document (300 DPI, A4)",
        "source": "flatbed",
        "mode": "color",
        "dpi": 300,
        "page_format": "A4",
    },
    {
        "id": "adf_batch",
        "name": "Multi-page ADF (300 DPI, Color)",
        "source": "adf",
        "mode": "color",
        "dpi": 300,
        "page_format": "A4",
    },
    {
        "id": "photo_hq",
        "name": "Photo (600 DPI, Color)",
        "source": "flatbed",
        "mode": "color",
        "dpi": 600,
        "page_format": "A4",
    },
]

DEFAULT_CONFIG: dict[str, Any] = {
    "language": "auto",          # "auto" = system locale, or "en", "fr", "es", "de"
    "color_scheme": "system",    # "system", "light", or "dark"
    "printer_name": "",          # Empty = auto-detect (Brother first)
    "printer_ip": "",            # Empty = network auto-detect
    "scanner_device": "",        # Empty = auto-detect (airscan first)
    "auto_refresh_seconds": 60,  # 0 = manual only
    "enable_notifications": True,
    "default_save_dir": str(Path.home() / "Documents"),
    "default_scan_dpi": 300,
    "default_scan_mode": "color",
    "default_scan_format": "A4",
    "scan_profiles": list(DEFAULT_SCAN_PROFILES),
}


def load_config() -> dict[str, Any]:
    cfg = dict(DEFAULT_CONFIG)
    if CONFIG_FILE.exists():
        try:
            with CONFIG_FILE.open("r", encoding="utf-8") as fh:
                data = json.load(fh)
            if isinstance(data, dict):
                cfg.update(data)
        except (OSError, json.JSONDecodeError):
            pass
    return cfg


def save_config(cfg: dict[str, Any]) -> None:
    CONFIG_DIR.mkdir(parents=True, exist_ok=True)
    tmp = CONFIG_FILE.with_suffix(".tmp")
    with tmp.open("w", encoding="utf-8") as fh:
        json.dump(cfg, fh, indent=2, ensure_ascii=False)
    tmp.replace(CONFIG_FILE)
