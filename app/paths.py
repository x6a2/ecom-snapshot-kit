"""路径常量：所有数据都落在项目目录内，不写用户目录。"""
from __future__ import annotations

import os
from pathlib import Path

APP_DIR = Path(__file__).resolve().parent
PROJECT_ROOT = APP_DIR.parent
CONFIG_DIR = PROJECT_ROOT / "config"
PLATFORMS_DIR = CONFIG_DIR / "platforms"
DATA_DIR = PROJECT_ROOT / "data"
FAILED_DIR = DATA_DIR / "failed"
# 允许用环境变量把库指到别处（自测/临时调试用，绝不污染正式库）
DB_PATH = Path(os.environ["MONITOR_DB"]) if os.environ.get("MONITOR_DB") else DATA_DIR / "monitor.db"
WEB_DIR = PROJECT_ROOT / "web"


def ensure_dirs() -> None:
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    FAILED_DIR.mkdir(parents=True, exist_ok=True)
