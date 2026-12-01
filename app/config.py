"""配置读取：settings.yaml + config/platforms/*.yaml。

平台差异全部外置到 YAML，代码里不出现任何平台 URL / 选择器 / 字段名。
"""
from __future__ import annotations

from typing import Any

import yaml

from .paths import CONFIG_DIR, PLATFORMS_DIR

DEFAULT_SETTINGS: dict[str, Any] = {
    "new_item_days": 7,
    "my_shops": [],
    "batch": {
        "max_keywords_per_platform": 20,
        "min_delay_sec": 3,
        "max_delay_sec": 8,
        "max_batch_minutes": 30,
        "retry_per_page": 1,
    },
    "filter": {
        "price_filter_on": False,
        "price_min": None,
        "price_max": None,
        "exclude_ads": True,
    },
    "server": {"host": "127.0.0.1", "port": 8787},
}

SELECTOR_KEYS = ("item_list", "title", "price", "shop", "sales", "link", "ad_flag", "sign_block")


class ConfigError(RuntimeError):
    pass


def _read_yaml(path) -> dict:
    if not path.exists():
        raise ConfigError(f"配置文件不存在: {path}")
    with path.open("r", encoding="utf-8") as fh:
        data = yaml.safe_load(fh) or {}
    if not isinstance(data, dict):
        raise ConfigError(f"配置文件格式错误: {path}")
    return data


def _deep_defaults(data: dict, defaults: dict) -> dict:
    out = dict(defaults)
    for key, value in data.items():
        if isinstance(value, dict) and isinstance(out.get(key), dict):
            out[key] = _deep_defaults(value, out[key])
        else:
            out[key] = value
    return out


def load_settings() -> dict:
    path = CONFIG_DIR / "settings.yaml"
    if not path.exists():
        # 新克隆下来只有 settings.example.yaml，先按默认值跑起来
        return dict(DEFAULT_SETTINGS)
    return _deep_defaults(_read_yaml(path), DEFAULT_SETTINGS)


def _normalize_platform(cfg: dict, code: str) -> dict:
    cfg = dict(cfg)
    cfg.setdefault("code", code)
    cfg.setdefault("name", code)
    cfg.setdefault("enabled", True)

    search = dict(cfg.get("search") or {})
    search.setdefault("url_template", "")
    search.setdefault("max_pages", 1)
    # take = null 表示第一页筛选后不截断（默认就是这样，见启动提示词 2026-12 规则调整）
    search.setdefault("take", None)
    cfg["search"] = search

    cfg.setdefault("sort_click", None)
    cfg.setdefault("sort_text", None)
    cfg.setdefault("scroll", 0)

    selectors = dict(cfg.get("selectors") or {})
    for key in SELECTOR_KEYS:
        selectors.setdefault(key, None)
    cfg["selectors"] = selectors

    alt = dict(cfg.get("selectors_alt") or {})
    cfg["selectors_alt"] = {k: list(v or []) for k, v in alt.items()}

    cfg.setdefault("item_id", {"source": "url", "regex": None})
    cfg.setdefault("shop_id", {"source": "url", "regex": None})
    return cfg


def list_platforms(only_enabled: bool = False) -> list[dict]:
    platforms: list[dict] = []
    for path in sorted(PLATFORMS_DIR.glob("*.yaml")):
        cfg = _normalize_platform(_read_yaml(path), path.stem)
        if only_enabled and not cfg.get("enabled"):
            continue
        platforms.append(cfg)
    return platforms


def get_platform(code: str) -> dict:
    for cfg in list_platforms():
        if cfg["code"] == code:
            return cfg
    raise ConfigError(f"未知平台: {code}")


def build_search_url(platform: dict, keyword: str, page: int = 1) -> str:
    from urllib.parse import quote_plus

    template = platform["search"].get("url_template") or ""
    if not template:
        raise ConfigError(f"平台 {platform['code']} 没有配置 search.url_template")
    return template.format(kw=quote_plus(keyword), page=page)
